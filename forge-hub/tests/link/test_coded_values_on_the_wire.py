"""No value is read into an unset code, on the real hub app over a real gRPC channel (FB-428
part 1; the design record's §3.2; working principle 1).

Before FB-428 the hub read a record whose quality was not set as GOOD and stored it so, and read
a manifest whose tier was not set as OT, so a module whose spec says OT was admitted on a manifest
that named no tier. Here, on the hub app with its own link server on a free port:

* a record whose quality is unset, or a number no member names, is not stored. In a session agreed
  on release 1.0.0, which does not carry the cause ``value-not-in-release``, the gRPC door still
  ends the stream as an internal error (FB-441), and the in-process door skips the record and
  counts it ``parse_rejected``, as any record it cannot read is, and takes the rest of the stream;
  a session agreed on a release that carries the cause is refused under it
  (``test_value_not_in_release.py``, FB-428's second part). The hub here holds 1.0.0 alone;
* a Register whose manifest's tier is unset is refused ``manifest-unreadable`` for forge-ot, whose
  spec says OT, with the field named; the same manifest with its tier is admitted.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import grpc
import pytest
from tests.admission_specs import LINK_SERVER, presenting_for, running, specs_of
from tests.contract_releases import first_release_only
from tests.samples import module_manifest, sample_record

from forge_core.clock import utc_now
from forge_core.link.grpc_channel import GrpcChannel
from forge_core.link.proto_bridge import contextual_record_to_proto, manifest_to_proto
from forge_core.link.serialization import pydantic_to_proto, spoke_time_to_headers
from forge_core.link.spoke_client import InMemoryChannel, SpokeClient
from forge_core.models.adapter import SpokeTime
from forge_core.proto_gen.forge.v1 import adapter_service_pb2 as service_msg
from forge_core.proto_gen.forge.v1 import adapter_service_pb2_grpc as service_grpc
from forge_hub.api.main import create_app
from forge_hub.storage.adapter_registry import InMemoryAdapterRegistryStore
from forge_hub.storage.config import StorageConfig
from forge_hub.storage.record_store import MemoryRecordStore
from forge_ot.adapter import OTModuleAdapter

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from fastapi import FastAPI

MES = "forge-mes"


def _hub(*modules: str) -> tuple[FastAPI, MemoryRecordStore]:
    store = MemoryRecordStore()
    with patch.dict(os.environ, LINK_SERVER):
        app = create_app(
            storage_config=StorageConfig(),
            adapter_registry_store=InMemoryAdapterRegistryStore(),
            spec_source=specs_of(*modules),
            # a hub from before FB-428's second part: its sessions are agreed on 1.0.0
            release_source=first_release_only(),
            record_store=store,
        )
    return app, store


async def _registered(app: FastAPI, adapter_id: str = MES) -> tuple[GrpcChannel, str]:
    """A module registered, configured and started over the real channel: its session id."""
    admissions = app.state.adapter_registry.admissions
    presenting = presenting_for(adapter_id, admissions.specs, releases=admissions.releases)
    channel = GrpcChannel(f"localhost:{app.state.grpc_server.port}")
    await channel.connect()
    client = SpokeClient(channel=channel, presenting=presenting)
    session = await client.register(module_manifest(adapter_id))
    await client.configure({})
    await client.start()
    return channel, session


def _headers(session: str) -> list[tuple[str, str]]:
    """The stream's module, session and a good measurement of the module's clock."""
    now = utc_now()
    reading = SpokeTime(
        transmit_time=now, offset_seconds=0.002, round_trip_seconds=0.001, measured_at=now
    )
    return [
        ("x-forge-adapter-id", MES),
        ("x-forge-session-id", session),
        *spoke_time_to_headers(reading),
    ]


def _record(quality: int) -> Any:
    record = sample_record().model_copy(deep=True)
    record.record_id = record.record_id.__class__(int=record.record_id.int + quality + 100)
    record.source.adapter_id = record.lineage.adapter_id = MES
    record.source.system = MES
    record.lineage.schema_ref = "forge://schemas/forge-mes/v0.1.0"
    message = contextual_record_to_proto(record)
    message.value.quality = quality
    return message


async def _send(port: int, session: str, *records: Any) -> str:
    """One Ingest stream over the real channel: "taken", or the status it ended with."""

    async def stream() -> AsyncIterator[Any]:
        for record in records:
            yield record

    async with grpc.aio.insecure_channel(f"localhost:{port}") as raw:
        stub = service_grpc.AdapterServiceStub(raw)
        try:
            await stub.Ingest(stream(), metadata=_headers(session), timeout=10)
        except grpc.aio.AioRpcError as ended:
            return ended.code().name
    return "taken"


@pytest.mark.parametrize("quality", [0, 5, 99], ids=["unset", "one past the last", "99"])
async def test_a_record_whose_quality_is_not_defined_is_not_stored(quality: int) -> None:
    app, store = _hub(MES)
    async with running(app):
        channel, session = await _registered(app)
        try:
            port = app.state.grpc_server.port
            # before FB-428: "taken", and the record stored as GOOD
            assert await _send(port, session, _record(quality)) == "INTERNAL"
            assert store.records == []
            assert await _send(port, session, _record(1)) == "taken"  # a quality: GOOD
            (stored,) = store.records
            assert stored.value.quality.value == "GOOD"
        finally:
            await channel.close()


async def test_the_in_process_door_skips_and_counts_it() -> None:
    app, store = _hub(MES)
    async with running(app):
        channel, session = await _registered(app)
        try:
            servicer = app.state.grpc_server._servicer
            unset = pydantic_to_proto(sample_record())
            unset["value"]["quality"] = 0
            unset["record_id"] = "01234567-89ab-cdef-0123-000000000001"
            good = pydantic_to_proto(sample_record())
            for form in (unset, good):
                form["source"]["adapter_id"] = form["lineage"]["adapter_id"] = MES
                form["lineage"]["schema_ref"] = "forge://schemas/forge-mes/v0.1.0"

            async def stream() -> AsyncIterator[dict[str, Any]]:
                yield unset
                yield good

            answer = await InMemoryChannel(servicer).send_stream(
                "Collect", stream(), metadata=_headers(session)
            )
            assert answer is not None and answer["success"] is True
            (shown,) = [s for s in servicer.snapshot()["sessions"] if s["adapter_id"] == MES]
            # before FB-428: both stored, the unset one as GOOD, and nothing counted
            assert shown["parse_rejected"] == 1
            assert "forge.v1.RecordValue.quality is not a defined code: 0" in shown["last_error"]
            (stored,) = store.records
            assert str(stored.record_id) == good["record_id"]
        finally:
            await channel.close()


async def _register_raw(app: FastAPI, tier: int | None) -> tuple[Any, dict[str, str]]:
    """forge-ot's Register over a raw stub, with the manifest its code sends, its tier set to
    ``tier`` (None: as forge-ot sends it)."""
    admissions = app.state.adapter_registry.admissions
    wire = presenting_for("forge-ot", admissions.specs, releases=admissions.releases).wire()
    request = service_msg.RegisterRequest(
        manifest=manifest_to_proto(OTModuleAdapter.manifest),
        releases=[service_msg.ContractRelease(**release) for release in wire["releases"]],
        kind=wire["kind"],
        instance_id=wire["instance_id"],
        facts_spec_hash=wire["facts_spec_hash"],
        module_spec_hash=wire["module_spec_hash"],
    )
    if tier is not None:
        request.manifest.tier = tier
    async with grpc.aio.insecure_channel(f"localhost:{app.state.grpc_server.port}") as raw:
        stub = service_grpc.AdapterServiceStub(raw)
        call = stub.Register(request, timeout=10)
        answer = await call
        trailer = {key: value for key, value in (await call.trailing_metadata() or ())}
    return answer, trailer


async def test_a_register_whose_tier_is_unset_is_refused_manifest_unreadable() -> None:
    app, _ = _hub("forge-ot")
    async with running(app):
        answer, trailer = await _register_raw(app, tier=0)
        # before FB-428: accepted, the tier read as OT, forge-ot's spec's own
        assert not answer.accepted
        assert answer.cause == "manifest-unreadable"
        assert trailer.get("x-forge-refusal-cause") == "manifest-unreadable"
        assert "forge.v1.AdapterManifest.tier is not a defined code: 0" in answer.message

        answer, _ = await _register_raw(app, tier=None)  # the manifest as forge-ot sends it
        assert answer.accepted, answer.message


# --------------------------------------------------------------------------------------------
# The hub's pulls (found by the gate-2 review: no run held them, so a pull that read an unset
# quality as GOOD again passed every test)
# --------------------------------------------------------------------------------------------


class _ModuleThatServesPulls(service_grpc.AdapterServiceServicer):
    """A stand-in module: each pull hands over a good record, one with no quality, a good one."""

    def __init__(self, records: list[Any]) -> None:
        self.records = records

    async def Collect(self, request, context):  # noqa: N802
        for record in self.records:
            yield record

    async def Backfill(self, request, context):  # noqa: N802
        for record in self.records:
            yield record

    async def Subscribe(self, request, context):  # noqa: N802
        for record in self.records:
            yield record


def _pulled(index: int, quality: int) -> Any:
    message = _record(1)
    record_id = sample_record().record_id
    message.record_id = str(type(record_id)(int=record_id.int + 200 + index))
    message.value.quality = quality
    return message


@pytest.mark.parametrize("pull", ["collect", "backfill", "subscriptions"])
async def test_a_pulled_record_whose_quality_is_not_defined_is_never_stored(pull: str) -> None:
    """Before FB-428 a pull stored it as GOOD. Now it is refused, by name. The pull ends there,
    as it does today for any record it cannot read (FB-441, FB-394): what this holds is that the
    refused record is never stored, on every pull."""
    import asyncio

    from httpx import ASGITransport, AsyncClient

    from forge_core.link.spoke_callback import CALLBACK_PARAM

    records = [_pulled(1, 1), _pulled(2, 0), _pulled(3, 1)]
    refused = records[1].record_id
    server = grpc.aio.server()
    service_grpc.add_AdapterServiceServicer_to_server(_ModuleThatServesPulls(records), server)
    port = server.add_insecure_port("localhost:0")
    await server.start()
    app, store = _hub(MES)
    body = {
        "collect": {},
        "backfill": {"start_time": "2026-01-01T00:00:00Z", "end_time": "2026-12-31T00:00:00Z"},
        "subscriptions": {"tags": []},
    }[pull]
    try:
        async with (
            running(app),
            AsyncClient(
                transport=ASGITransport(app=app, raise_app_exceptions=False), base_url="http://hub"
            ) as client,
        ):
            channel, _session = await _registered(app)
            app.state.write_dispatcher.register_callback(
                MES, "session", {CALLBACK_PARAM: f"localhost:{port}"}
            )
            answer = await client.post(f"/v1/adapters/{MES}/{pull}", json=body)
            said = answer.text
            if pull == "subscriptions":
                for _ in range(50):  # the subscription reads in the background
                    shown = (await client.get("/v1/subscriptions")).json()["subscriptions"][0]
                    if shown["last_error"]:
                        break
                    await asyncio.sleep(0.05)
                said = str(shown["last_error"])
            assert "forge.v1.RecordValue.quality is not a defined code: 0" in said
            assert refused not in {str(record.record_id) for record in store.records}
            assert all(record.value.quality.value == "GOOD" for record in store.records)
            await channel.close()
    finally:
        await server.stop(grace=0.2)
