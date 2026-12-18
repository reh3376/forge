"""Each side keeps its agreement, over the real wire (FB-428 part 2; working principle 1; laws
H-2 and H-4 end to end).

On the real hub app with its own link server on a free port, and the real ``ModuleLink`` of a
module that holds the same releases as its hub:

* a record whose time doubt the agreed release does not carry is withheld by the link, shown on
  its status, and the records around it are stored; the hub refuses nothing, and the link stays
  linked (the real link is never refused under the new cause);
* the same record sent past the link (a raw stub) refuses the stream with the trailer
  ``value-not-in-release``, stores nothing of it, and shows on ``/v1/info`` and the module's
  health;
* a link that meets that refusal (its module does not keep its agreement: its check is taken
  out here) says goodbye and stops; the hub holds no session for it and has ended its
  admission;
* a session agreed on 1.0.0 is never told the cause.

The scratch release is derived from the tree's newest; its ``time-doubts`` lacks ``moved``.
"""

from __future__ import annotations

import asyncio
import os
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import grpc
import pytest
from httpx import ASGITransport, AsyncClient
from tests.admission_specs import LINK_SERVER, presenting_for, running, specs_stating
from tests.contract_releases import (
    LACKED_DOUBT,
    SCRATCH_RELEASE,
    first_release_only,
    releases_with_scratch,
    scratch_release,
)
from tests.samples import sample_record

from forge_core.clock import TimeDoubt, TimeQuality, utc_now
from forge_core.link import spoke_client
from forge_core.link.grpc_channel import GrpcChannel
from forge_core.link.module_link import ModuleLink
from forge_core.link.proto_bridge import contextual_record_to_proto
from forge_core.link.serialization import spoke_time_to_headers
from forge_core.models.adapter import (
    AdapterCapabilities,
    AdapterManifest,
    DataContract,
    SpokeTime,
    TimeGovernance,
)
from forge_core.proto_gen.forge.v1 import adapter_service_pb2_grpc as service_grpc
from forge_hub.api.main import create_app
from forge_hub.storage.adapter_registry import InMemoryAdapterRegistryStore
from forge_hub.storage.config import StorageConfig
from forge_hub.storage.record_store import MemoryRecordStore

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable
    from pathlib import Path

    from fastapi import FastAPI

    from forge_core.models.contextual_record import ContextualRecord
    from forge_core.releases import ReleaseSource

MES = "forge-mes"
CAUSE = "value-not-in-release"
DOUBT = "forge.v1.TimeQuality.doubt"
SCHEMA = "forge://schemas/forge-mes/v0.1.0"


def _manifest() -> AdapterManifest:
    return AdapterManifest(
        adapter_id=MES,
        name="Test forge-mes",
        version="0.1.0",
        tier="MES_MOM",
        protocol="grpc",
        capabilities=AdapterCapabilities(read=True),
        data_contract=DataContract(schema_ref=SCHEMA),
        time_governance=TimeGovernance(
            time_source="hub-ntp",
            sync_protocol="ntp",
            source_timestamp_origin="server",
            tolerance_class="it-lan",
        ),
    )


def record(n: int, doubt: str | None = None) -> ContextualRecord:
    made = sample_record().model_copy(deep=True)
    made.record_id = made.record_id.__class__(int=made.record_id.int + 30_000 + n)
    made.source.adapter_id = made.lineage.adapter_id = MES
    made.source.system = MES
    made.source.tag_path = f"wire/{n}"
    made.lineage.schema_ref = SCHEMA
    if doubt is not None:
        mark = TimeQuality(synchronized=False, doubt=TimeDoubt(doubt))
        made.timestamp = made.timestamp.model_copy(update={"time_quality": mark})
    return made


def _hub(tmp_path: Path, releases: ReleaseSource) -> tuple[FastAPI, MemoryRecordStore]:
    store = MemoryRecordStore()
    with patch.dict(os.environ, LINK_SERVER):
        app = create_app(
            storage_config=StorageConfig(),
            adapter_registry_store=InMemoryAdapterRegistryStore(),
            spec_source=specs_stating(tmp_path, _manifest()),
            release_source=releases,
            record_store=store,
        )
    return app, store


async def _until(done: Callable[[], bool], seconds: float = 10.0) -> None:
    async with asyncio.timeout(seconds):
        while not done():
            await asyncio.sleep(0.02)


async def _info(app: FastAPI) -> dict[str, Any]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://hub") as client:
        return (await client.get("/v1/info")).json()


def _stored(store: MemoryRecordStore) -> list[str]:
    return sorted(r.source.tag_path for r in store.records)


async def _linked(app: FastAPI, releases: ReleaseSource) -> tuple[ModuleLink, Any, GrpcChannel]:
    channel = GrpcChannel(f"localhost:{app.state.grpc_server.port}")
    await channel.connect()
    admissions = app.state.adapter_registry.admissions
    link = ModuleLink(
        _manifest(),
        channel,
        presenting=presenting_for(MES, admissions.specs, releases=releases),
        retry_seconds=(0.05, 0.1),
    )
    task = asyncio.create_task(link.run())
    await _until(lambda: link.status()["state"] == "linked")
    return link, task, channel


async def _ended(link: ModuleLink, task: Any, channel: GrpcChannel) -> None:
    await link.close(drain_seconds=0)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    await channel.close()


async def test_the_link_withholds_what_the_agreement_cannot_carry_and_the_rest_is_stored(
    tmp_path: Path,
) -> None:
    app, store = _hub(tmp_path, releases_with_scratch())
    async with running(app):
        link, task, channel = await _linked(app, releases_with_scratch())
        try:
            assert link.status()["held_to"] == scratch_release().wire()
            for one in (record(1), record(2, LACKED_DOUBT), record(3, "too-wide")):
                link.offer(one)
            await _until(lambda: link.status()["sent"] == 2 and link.status()["withheld"] == 1)
            status = link.status()
            assert _stored(store) == ["wire/1", "wire/3"]
            assert status["state"] == "linked" and status["failures"] == 0
            assert status["withheld_by_cause"] == {CAUSE: 1}
            last = status["last_withheld"]
            assert (last["field"], last["value"]) == (DOUBT, repr(LACKED_DOUBT))
            assert status["offered"] == (
                status["sent"] + status["waiting"] + status["dropped_full"] + status["withheld"]
            )
            # the hub was never asked to take it, and refused nothing
            assert CAUSE not in (await _info(app))["admission"]["refusals"]
            assert app.state.adapter_registry.admission(MES).agreement.release == SCRATCH_RELEASE
        finally:
            await _ended(link, task, channel)


def _headers(session: str) -> list[tuple[str, str]]:
    now = utc_now()
    reading = SpokeTime(
        transmit_time=now, offset_seconds=0.001, round_trip_seconds=0.001, measured_at=now
    )
    return [
        ("x-forge-adapter-id", MES),
        ("x-forge-session-id", session),
        *spoke_time_to_headers(reading),
    ]


async def _past_the_link(app: FastAPI, session: str, *records: Any) -> tuple[str, dict[str, str]]:
    async def stream() -> AsyncIterator[Any]:
        for one in records:
            yield contextual_record_to_proto(one)

    async with grpc.aio.insecure_channel(f"localhost:{app.state.grpc_server.port}") as raw:
        try:
            await service_grpc.AdapterServiceStub(raw).Ingest(
                stream(), metadata=_headers(session), timeout=10
            )
        except grpc.aio.AioRpcError as ended:
            return ended.code().name, dict(ended.trailing_metadata() or ())
    return "taken", {}


async def test_the_same_record_past_the_link_refuses_the_stream_by_its_cause(
    tmp_path: Path,
) -> None:
    app, store = _hub(tmp_path, releases_with_scratch())
    async with running(app):
        link, task, channel = await _linked(app, releases_with_scratch())
        try:
            session = link._session_id
            assert session is not None
            code, trailer = await _past_the_link(
                app, session, record(4), record(5, LACKED_DOUBT), record(6)
            )
            assert (code, trailer.get("x-forge-refusal-cause")) == ("FAILED_PRECONDITION", CAUSE)
            assert _stored(store) == []
            info = (await _info(app))["admission"]
            assert info["refusals"] == {CAUSE: 1}
            last = info["last_refusal"][MES]
            assert (last["cause"], last["door"]) == (CAUSE, "ingest")
            assert DOUBT in last["detail"] and repr(LACKED_DOUBT) in last["detail"]
            health = app.state.adapter_registry.get_health(MES)
            assert health is not None and health.refusals == {CAUSE: 1}
            assert str(health.last_refusal).startswith(f"{CAUSE}: {DOUBT}")
            assert str(health.error_message).startswith(f"{CAUSE}: {DOUBT}")
        finally:
            await _ended(link, task, channel)


async def test_a_link_that_meets_the_refusal_says_goodbye_and_stops(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A module that does not keep its agreement (its check taken out, as a module built before
    FB-428's second part would send): the hub refuses its stream, and the link says goodbye and
    stops; the hub holds no session for it and its admission has ended."""
    monkeypatch.setattr(spoke_client, "held_to_release", lambda model, release: model)
    app, store = _hub(tmp_path, releases_with_scratch())
    async with running(app):
        link, task, channel = await _linked(app, releases_with_scratch())
        try:
            link.offer(record(7, LACKED_DOUBT))
            await asyncio.wait_for(task, timeout=10)  # it stops by itself
            status = link.status()
            assert (status["state"], status["refusal_cause"]) == ("refused", CAUSE)
            assert DOUBT in status["last_failure"] and repr(LACKED_DOUBT) in status["last_failure"]
            assert status["waits_for_operator"] is True and status["reaction"] == "stop"
            assert status["session"] is None and status["agreed"] is None
            assert status["held_to"] is None and status["waiting"] == 1  # back in the outbox
            assert _stored(store) == []
            servicer = app.state.grpc_server._servicer
            assert [s for s in servicer.snapshot()["sessions"] if s["adapter_id"] == MES] == []
            assert app.state.adapter_registry.admission(MES) is None  # its goodbye ended it
            last = app.state.adapter_registry.admissions.last_refusal(MES)
            assert (last.cause, last.door) == (CAUSE, "ingest")
            health = app.state.adapter_registry.get_health(MES)
            assert health is not None and str(health.last_refusal).startswith(CAUSE)
        finally:
            await _ended(link, task, channel)


async def test_a_session_agreed_on_the_first_release_is_never_told_the_cause(
    tmp_path: Path,
) -> None:
    """The hub holds 1.0.0 alone and its module every release: they agree 1.0.0, which does not
    carry ``value-not-in-release``. A record whose quality is not set, sent past the link, ends
    the stream as before (INTERNAL, no cause in the trailer), nothing of it is stored, and no
    answer, status or health names the cause."""
    app, store = _hub(tmp_path, first_release_only())
    async with running(app):
        link, task, channel = await _linked(app, releases_with_scratch())
        try:
            assert link.status()["held_to"]["name"] == "1.0.0"
            message = record(8)
            session = link._session_id
            assert session is not None

            async def stream() -> AsyncIterator[Any]:
                unset = contextual_record_to_proto(message)
                unset.value.quality = 0
                yield unset

            async with grpc.aio.insecure_channel(f"localhost:{app.state.grpc_server.port}") as r:
                with pytest.raises(grpc.aio.AioRpcError) as ended:
                    await service_grpc.AdapterServiceStub(r).Ingest(
                        stream(), metadata=_headers(session), timeout=10
                    )
            trailer = dict(ended.value.trailing_metadata() or ())
            assert ended.value.code().name == "INTERNAL" and CAUSE not in trailer.values()
            assert _stored(store) == []
            assert CAUSE not in str(await _info(app))
            health = app.state.adapter_registry.get_health(MES)
            assert CAUSE not in str(health)
            # the real link is linked on 1.0.0, and every record it can build goes up
            link.offer(record(9, LACKED_DOUBT))
            await _until(lambda: link.status()["sent"] == 1)
            assert _stored(store) == ["wire/9"] and link.status()["withheld"] == 0
        finally:
            await _ended(link, task, channel)
