"""A module that comes back is not refused for its own session (FB-459), on the real thing.

The hub app with its own link server on a free port, and the real ``ModuleLink`` over a real
gRPC channel to it, as ``tests/admission_specs.py`` builds them. Before FB-459 a module that
said goodbye and started again was refused ``SESSION_ACTIVE`` for 90 s, and so was one whose
Register the hub answered after the module stopped waiting (measured on 2026-12-06: 91 s and
102 s). Now a goodbye ends the session (D-15 T-8), and a session no call has used is replaced
by a Register of the same instance. What does not change: a second instance is refused, and an
unused session is not replaced by a caller presenting another instance. The laws over every
sequence in a bound are ``test_session_laws.py``.
"""

from __future__ import annotations

import asyncio
import os
import time
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import pytest
from httpx import ASGITransport, AsyncClient
from tests.admission_specs import (
    LINK_SERVER,
    TEST_INSTANCE,
    presenting_for,
    register_over_grpc,
    running,
    specs_of,
)
from tests.contract_releases import releases_for_tests
from tests.samples import module_manifest

from forge_core.link.grpc_channel import GrpcChannel
from forge_core.link.module_link import ModuleLink
from forge_core.link.spoke_client import RegistrationRefusedError, SpokeClient
from forge_hub.api.main import create_app
from forge_hub.link.hub_server import SESSION_ACTIVE, SESSION_ENDED, SESSION_REPLACED
from forge_hub.storage.adapter_registry import InMemoryAdapterRegistryStore
from forge_hub.storage.config import StorageConfig

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from fastapi import FastAPI

MODULE = "forge-mes"
#: How long a link is given to be linked: the hub answers in milliseconds; the window is 90 s.
LINKED_WITHIN = 5.0


@pytest.fixture()
def app() -> FastAPI:
    with patch.dict(os.environ, LINK_SERVER):
        return create_app(
            storage_config=StorageConfig(),
            adapter_registry_store=InMemoryAdapterRegistryStore(),
            spec_source=specs_of(MODULE),
            release_source=releases_for_tests(),
        )


class Linked:
    """A module's link to the running hub app, with its task and its channel."""

    def __init__(self, link: ModuleLink, task: asyncio.Task[None], channel: GrpcChannel) -> None:
        self.link, self.task, self.channel = link, task, channel
        self.took = 0.0

    def status(self) -> dict[str, Any]:
        return self.link.status()

    async def goodbye(self) -> None:
        """The module stops properly: what waits goes up, the link says goodbye, and ends."""
        await self.link.close(drain_seconds=0)
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)
        await self.channel.close()


def _presenting(app: FastAPI, instance: str) -> Any:
    admissions = app.state.adapter_registry.admissions
    return presenting_for(
        MODULE, admissions.specs, instance_id=instance, releases=admissions.releases
    )


async def _link(app: FastAPI, instance: str = TEST_INSTANCE) -> Linked:
    """Start a module's link and wait until it is linked, or until :data:`LINKED_WITHIN`."""
    channel = GrpcChannel(f"localhost:{app.state.grpc_server.port}")
    await channel.connect()
    link = ModuleLink(
        module_manifest(MODULE),
        channel,
        presenting=_presenting(app, instance),
        retry_seconds=(0.1, 0.1),
    )
    started = time.perf_counter()
    linked = Linked(link, asyncio.create_task(link.run()), channel)
    while link.status()["state"] != "linked" and time.perf_counter() - started < LINKED_WITHIN:
        await asyncio.sleep(0.005)
    linked.took = time.perf_counter() - started
    return linked


async def _register(app: FastAPI, instance: str) -> str:
    """One Register over the app's link server and no call after it; the session id."""
    channel = GrpcChannel(f"localhost:{app.state.grpc_server.port}")
    await channel.connect()
    try:
        client = SpokeClient(channel=channel, presenting=_presenting(app, instance))
        return await client.register(module_manifest(MODULE))
    finally:
        await channel.close()


@pytest.fixture()
async def hub(app: FastAPI) -> AsyncIterator[tuple[FastAPI, AsyncClient]]:
    async with (
        running(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        yield app, client


async def _sessions(client: AsyncClient) -> dict[str, Any]:
    return (await client.get("/v1/info")).json()["link_sessions"]


async def _state(client: AsyncClient) -> str:
    return next(a["state"] for a in (await client.get("/v1/adapters")).json())


async def test_a_module_that_says_goodbye_and_starts_again_is_admitted_at_once(hub) -> None:
    app, client = hub
    first = await _link(app)
    assert first.status()["state"] == "linked"
    await first.goodbye()
    # the goodbye ended the session: none is open, the event says so with the instance, and the
    # module stays in the registry, stopped
    sessions = await _sessions(client)
    assert sessions["open"] == []
    assert [(e["cause"], e["instance_id"]) for e in sessions["recent"]] == [
        (SESSION_ENDED, TEST_INSTANCE)
    ]
    assert await _state(client) == "STOPPED"

    again = await _link(app)
    status = again.status()
    # admitted at its first Register: no refusal, no wait for the window
    assert (status["state"], status["registrations"], status["failures"]) == ("linked", 1, 0)
    assert again.took < LINKED_WITHIN
    assert await _state(client) == "REGISTERED"
    assert (await _sessions(client))["refusals"] == {}
    await again.goodbye()


async def test_a_module_whose_register_answer_it_never_saw_is_admitted_at_once(hub) -> None:
    """The hub opened the session and the module never saw the answer: it made no call on it,
    and registers again as the same instance."""
    app, client = hub
    await _register(app, TEST_INSTANCE)
    assert [s["used"] for s in (await _sessions(client))["open"]] == [False]

    module = await _link(app)
    status = module.status()
    assert (status["state"], status["registrations"], status["failures"]) == ("linked", 1, 0)
    sessions = await _sessions(client)
    assert len(sessions["open"]) == 1 and sessions["open"][0]["used"] is True
    replaced = [e for e in sessions["recent"] if e["cause"] == SESSION_REPLACED]
    assert len(replaced) == 1 and "never used" in replaced[0]["message"]
    assert sessions["refusals"] == {SESSION_REPLACED: 1}
    await module.goodbye()


async def test_a_second_instance_is_still_refused(hub) -> None:
    app, client = hub
    module = await _link(app)
    assert module.status()["state"] == "linked"
    with pytest.raises(RegistrationRefusedError) as refused:
        await _register(app, "second-instance")
    assert refused.value.cause == SESSION_ACTIVE
    sessions = await _sessions(client)
    assert [s["instance_id"] for s in sessions["open"]] == [TEST_INSTANCE]
    assert [(e["cause"], e["instance_id"]) for e in sessions["recent"]] == [
        (SESSION_ACTIVE, "second-instance")
    ]
    assert module.status()["state"] == "linked"  # the running module is untouched
    await module.goodbye()


async def test_a_stranger_with_another_instance_cannot_replace_an_unused_session(hub) -> None:
    app, client = hub
    session_id = await _register(app, TEST_INSTANCE)
    with pytest.raises(RegistrationRefusedError) as refused:
        await _register(app, "a-stranger")
    assert refused.value.cause == SESSION_ACTIVE
    sessions = await _sessions(client)
    assert [(s["instance_id"], s["used"]) for s in sessions["open"]] == [(TEST_INSTANCE, False)]
    # the hub's own event says what held the Register out: an unused session; the refused
    # caller was told its age only
    assert sessions["recent"][-1]["message"].endswith("instance test-instance, never used")
    assert "never used" not in str(refused.value)

    # the module itself, as the same instance, still replaces it
    again = await register_over_grpc(app, module_manifest(MODULE))
    assert again != session_id
    assert [s["instance_id"] for s in (await _sessions(client))["open"]] == [TEST_INSTANCE]


async def test_after_a_goodbye_the_module_is_not_admitted_until_it_registers_again(hub) -> None:
    """FB-459 (found by review): the goodbye ends the module's admission with its session. The
    registry keeps it, stopped, with no agreement; the asking doors refuse it ``not-admitted``,
    saying it said goodbye, as they refuse a module after the hub's restart. Its next Register
    admits it again. Before, a module that had said goodbye stayed admitted, with its old
    agreement, until the hub restarted."""
    app, client = hub
    first = await _link(app)
    assert first.status()["state"] == "linked"
    await first.goodbye()

    listed = (await client.get("/v1/adapters")).json()
    assert [(a["state"], a["admitted"], a["instance_id"]) for a in listed] == [
        ("STOPPED", False, None)
    ]
    assert (await client.get(f"/v1/adapters/{MODULE}/health")).json()["agreement"] is None
    admission = (await client.get("/v1/info")).json()["admission"]
    assert (admission["admitted"], admission["agreements"]) == ([], {})
    for door, body in (
        ("write", {"tag_path": "mes.x", "value": 1}),
        ("collect", {}),
        ("subscriptions", {"tags": []}),
    ):
        refused = await client.post(f"/v1/adapters/{MODULE}/{door}", json=body)
        assert refused.status_code == 409, (door, refused.text)
        detail = refused.json()["detail"]
        assert detail["cause"] == "not-admitted" and "said goodbye" in detail["message"], detail

    again = await _link(app)
    assert again.status()["state"] == "linked"
    listed = (await client.get("/v1/adapters")).json()
    assert [(a["admitted"], a["instance_id"]) for a in listed] == [(True, TEST_INSTANCE)]
    await again.goodbye()
