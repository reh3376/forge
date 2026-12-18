"""A session id never leaves the link between a module and its hub (FB-459).

A session id is the only proof of a session on a link without certificates (FB-292). Before
this, the hosted forge-ot's status on ``/v1/info`` showed it in full, as did the hub's ingest
statistics, its write-back targets and its ingest log, and several log lines. Since a goodbye
ends a session, a reader of any of them could say the running module's goodbye and register in
its place (found by review: the registry ended with a stranger's instance as forge-ot).
Everything shown now carries the session's label (``forge_core.link.session_label``): the
first 12 hex characters of the SHA-256 of the id, which proves nothing and matches a module's
status with the hub's.

On the real hub app, with its link server, the hosted forge-ot linked over it, and a module
(forge-mes) that has configured a write-back callback and sent a batch: no response of any GET
route the app serves, nor the CLI's output, nor the log of a Register, a batch and a goodbye
holds the id of an open session or any 16 characters of one in a row; and with what the status
pages show, a Stop cannot be sent under a running module's session.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import grpc
import grpc.aio
import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from starlette.routing import Mount
from tests.admission_specs import LINK_SERVER, presenting_for, running, specs_of
from tests.api.test_ot_host import write_config, write_tags
from tests.contract_releases import releases_for_tests
from tests.samples import make_record_batch, module_manifest
from typer.testing import CliRunner

from forge_core.clock import REFUSAL_CAUSE_HEADER
from forge_core.link.grpc_channel import GrpcChannel
from forge_core.link.session_label import is_label, label
from forge_core.link.spoke_callback import CALLBACK_PARAM, WriteDispatcher
from forge_core.link.spoke_client import InMemoryChannel, SpokeClient
from forge_core.proto_gen.forge.v1 import adapter_service_pb2 as service_msg
from forge_core.proto_gen.forge.v1 import adapter_service_pb2_grpc as service_grpc
from forge_hub.api.main import create_app
from forge_hub.cli.main import app as cli
from forge_hub.link.hub_server import SESSION_UNKNOWN
from forge_hub.storage.adapter_registry import InMemoryAdapterRegistryStore
from forge_hub.storage.config import StorageConfig

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from fastapi import FastAPI

#: The routes not walked, and why: each asks the hub's infrastructure (its databases, cache and
#: broker, at the addresses configured) whether it can be reached, which this test must not
#: touch; neither carries anything of a session.
NOT_WALKED = {"/v1/health": "asks the infrastructure", "/readyz": "asks the infrastructure"}
WINDOW = 16  # no 16 characters of an id in a row


class Spoke:
    async def write(self, adapter_id, session_id, tag_path, value, confirm):
        return {"success": True, "message": "written"}

    async def discover(self, adapter_id, session_id):
        return {"tags": [{"tag_path": "mes.x", "data_type": "number"}]}


@pytest.fixture()
def app(tmp_path, monkeypatch) -> FastAPI:
    for name, value in LINK_SERVER.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("FORGE_OT_CONTROL_CONFIG", str(write_config(tmp_path)))
    monkeypatch.setenv("FORGE_OT_TAGS_DIR", str(write_tags(tmp_path)))
    monkeypatch.setenv("FORGE_OT_INSTANCE_ID", "forge-ot-test-1")

    async def callback(url: str) -> InMemoryChannel:
        return InMemoryChannel(Spoke())  # the module's callback, in this process

    return create_app(
        storage_config=StorageConfig(),
        adapter_registry_store=InMemoryAdapterRegistryStore(),
        write_dispatcher=WriteDispatcher(channel_factory=callback),
        spec_source=specs_of("forge-mes", "forge-ot"),
        release_source=releases_for_tests(),
    )


def _parts(session_id: str) -> list[str]:
    return [session_id[i : i + WINDOW] for i in range(len(session_id) - WINDOW + 1)]


def _leaks(text: str, session_ids: list[str]) -> list[str]:
    """Every part of a session id found in ``text``."""
    return [part for sid in session_ids for part in _parts(sid) if part in text]


def _get_paths(app: FastAPI) -> list[str]:
    """Every GET route the app serves, its path parameters filled in, mounted apps included."""
    paths: list[str] = []

    def walk(routes: list[Any], prefix: str) -> None:
        for route in routes:
            if isinstance(route, Mount):
                walk(route.routes, prefix + route.path)
            elif "GET" in (getattr(route, "methods", None) or ()):
                path = prefix + route.path
                if "{adapter_id}" in path:
                    paths.extend(path.replace("{adapter_id}", m) for m in ("forge-ot", "forge-mes"))
                else:
                    paths.append(path)

    walk(app.routes, "")
    filled = []
    for path in paths:
        while "{" in path:
            start, end = path.index("{"), path.index("}")
            path = path[:start] + "x" + path[end + 1 :]
        filled.append(path)
    return filled


async def _linked(app: FastAPI) -> None:
    host = app.state.ot_module
    for _ in range(500):
        if host.link is not None and host.link.status()["state"] == "linked":
            return
        await asyncio.sleep(0.01)
    raise AssertionError("forge-ot did not link")


async def _a_module_with_a_batch(app: FastAPI) -> tuple[SpokeClient, GrpcChannel]:
    """forge-mes registers over the link, advertises a write-back callback and sends a batch."""
    admissions = app.state.adapter_registry.admissions
    channel = GrpcChannel(f"localhost:{app.state.grpc_server.port}")
    await channel.connect()
    client = SpokeClient(
        channel=channel,
        presenting=presenting_for("forge-mes", admissions.specs, releases=admissions.releases),
    )
    await client.register(module_manifest("forge-mes"))
    await client.configure({CALLBACK_PARAM: "mes-backend:50052"})
    await client.start()
    base = datetime.now(UTC) - timedelta(seconds=5)

    async def batch() -> AsyncIterator[Any]:
        for record in make_record_batch(count=2, adapter="forge-mes", base_time=base):
            yield record

    assert (await client.stream_records(batch())).sent == 2
    return client, channel


async def test_no_page_the_hub_serves_shows_a_session_id(app, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    async with (
        running(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as rest,
    ):
        await _linked(app)
        client, channel = await _a_module_with_a_batch(app)
        try:
            servicer = app.state.grpc_server._servicer
            live = list(servicer._sessions)
            assert len(live) == 2 and all(len(sid) == 43 for sid in live)
            log = caplog.text
            assert f"session {label(client._session_id)}" in log  # the log names it by label
            assert _leaks(log, live) == [], "a log line holds a session id"

            # every GET route
            walked = 0
            shown: dict[str, str] = {}
            for path in _get_paths(app):
                if path in NOT_WALKED:
                    continue
                answer = await rest.get(path)
                walked += 1
                assert _leaks(answer.text, live) == [], f"{path} shows a session id"
                shown[path] = answer.text
            assert walked >= 20 and set(NOT_WALKED) <= set(_get_paths(app))

            # the labels are what is shown, and they match on both ends
            info = (await rest.get("/v1/info")).json()
            hosted = info["ot_module"]["hub_link"]
            assert "session_id" not in hosted and is_label(hosted["session"])
            stats = (await rest.get("/v1/ingest/stats")).json()["grpc"]["sessions"]
            assert {s["session"] for s in stats} == {label(sid) for sid in live}
            assert hosted["session"] in {s["session"] for s in stats}
            targets = (await rest.get("/v1/writes")).json()["targets"]
            assert [t["session"] for t in targets] == [label(client._session_id)]
            logged = (await rest.get("/v1/adapters/forge-mes/ingest-log")).json()
            assert [row["session_id"] for row in logged] == [label(client._session_id)]

            # the CLI, over what the hub answers
            answers = {
                path: await rest.get(path)
                for path in (
                    "/v1/adapters",
                    "/v1/info",
                    "/v1/adapters/forge-ot/health",
                    "/v1/adapters/forge-mes/health",
                )
            }

            def get(url: str, **_: Any) -> httpx.Response:
                path = "/" + url.split("/", 3)[3]
                got = answers[path]
                return httpx.Response(got.status_code, content=got.content, request=got.request)

            with pytest.MonkeyPatch.context() as patch:
                patch.setattr(httpx, "get", get)
                for words in (
                    ["adapter", "list"],
                    ["adapter", "admission"],
                    ["adapter", "status", "forge-ot"],
                    ["adapter", "status", "forge-mes"],
                ):
                    said = CliRunner().invoke(cli, words)
                    assert said.exit_code == 0, said.output
                    assert _leaks(said.output, live) == [], f"forge {' '.join(words)}"

            # with what the status pages show, no Stop can be sent under a running session
            labels = {hosted["session"], *(s["session"] for s in stats)}
            stub_channel = grpc.aio.insecure_channel(f"localhost:{app.state.grpc_server.port}")
            stub = service_grpc.AdapterServiceStub(stub_channel)
            try:
                for module in ("forge-ot", "forge-mes"):
                    for shown_session in labels:
                        request = service_msg.StopRequest(
                            adapter_id=module, session_id=shown_session, graceful=True
                        )
                        with pytest.raises(grpc.aio.AioRpcError) as refused:
                            await stub.Stop(request, timeout=5)
                        cause = dict(refused.value.trailing_metadata() or ()).get(
                            REFUSAL_CAUSE_HEADER
                        )
                        assert cause == SESSION_UNKNOWN
            finally:
                await stub_channel.close()
            assert sorted(servicer._sessions) == sorted(live)
            assert app.state.ot_module.link.status()["state"] == "linked"
        finally:
            await client.stop()
            await channel.close()
        # the goodbye's log lines too
        assert _leaks(caplog.text, live) == [], "a log line holds a session id"
