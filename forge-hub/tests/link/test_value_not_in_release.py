"""The hub's Ingest door, the second check, fail closed (FB-428 part 2; the design record's §3.3,
laws H-1 and H-4 at the Ingest door).

A module holds its own records to the agreed release before it sends them, so a record that holds
a value the agreed release does not define and still reaches the hub comes from a module that did
not keep its agreement. Where the session's agreed release carries the cause
``value-not-in-release`` (read from the release: 1.1.0 carries it, 1.0.0 does not), the hub refuses
the stream under it: the cause in the trailer, FAILED_PRECONDITION and the message in the details
at the gRPC door; the same error in process. Nothing of the refused stream's open batch is stored;
the refusal is noted in the admission record under the door ``ingest`` with the field and the
value, put on the module's health and announced. In a session agreed on 1.0.0 each door does what
it did before: the gRPC door ends the stream INTERNAL, the in-process door skips the record and
counts it, and no answer names the cause.

On the real hub app with its own link server on a free port; the record is sent past the link,
by a raw stub, as a module that does not keep its agreement would send it.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import grpc
import pytest
from httpx import ASGITransport, AsyncClient
from tests.admission_specs import LINK_SERVER, presenting_for, running, specs_of
from tests.contract_releases import (
    LACKED_DOUBT,
    SCRATCH_RELEASE,
    first_release_only,
    releases_for_tests,
    releases_with_scratch,
)
from tests.samples import module_manifest, sample_record

from forge_core.clock import TimeDoubt, TimeQuality, utc_now
from forge_core.link.codes import ValueRefusedError
from forge_core.link.grpc_channel import GrpcChannel
from forge_core.link.proto_bridge import contextual_record_to_proto
from forge_core.link.serialization import pydantic_to_proto, spoke_time_to_headers
from forge_core.link.spoke_client import InMemoryChannel, SpokeClient
from forge_core.models.adapter import SpokeTime
from forge_core.proto_gen.forge.v1 import adapter_service_pb2_grpc as service_grpc
from forge_hub.api.main import create_app
from forge_hub.storage.adapter_registry import InMemoryAdapterRegistryStore
from forge_hub.storage.config import StorageConfig
from forge_hub.storage.record_store import MemoryRecordStore

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from fastapi import FastAPI

    from forge_core.releases import ReleaseSource

MES = "forge-mes"
CAUSE = "value-not-in-release"
QUALITY = "forge.v1.RecordValue.quality"
DOUBT = "forge.v1.TimeQuality.doubt"


def _hub(releases: ReleaseSource, *, batch: int | None = None) -> tuple[FastAPI, MemoryRecordStore]:
    store = MemoryRecordStore()
    with patch.dict(os.environ, LINK_SERVER):
        app = create_app(
            storage_config=StorageConfig(),
            adapter_registry_store=InMemoryAdapterRegistryStore(),
            spec_source=specs_of(MES),
            release_source=releases,
            record_store=store,
        )
    app.state.batch_size_for_tests = batch
    return app, store


async def _registered(app: FastAPI, releases: ReleaseSource) -> tuple[GrpcChannel, str]:
    """forge-mes registered, configured and started over the real channel, holding ``releases``:
    its session id. The servicer's batches are made small when the test asks."""
    admissions = app.state.adapter_registry.admissions
    presenting = presenting_for(MES, admissions.specs, releases=releases)
    channel = GrpcChannel(f"localhost:{app.state.grpc_server.port}")
    await channel.connect()
    client = SpokeClient(channel=channel, presenting=presenting)
    session = await client.register(module_manifest(MES))
    await client.configure({})
    await client.start()
    if app.state.batch_size_for_tests:
        app.state.grpc_server._servicer._batch_size = app.state.batch_size_for_tests
    return channel, session


def _headers(session: str) -> list[tuple[str, str]]:
    now = utc_now()
    reading = SpokeTime(
        transmit_time=now, offset_seconds=0.002, round_trip_seconds=0.001, measured_at=now
    )
    return [
        ("x-forge-adapter-id", MES),
        ("x-forge-session-id", session),
        *spoke_time_to_headers(reading),
    ]


def _record(n: int, *, quality: int | None = None, doubt: str | None = None) -> Any:
    """A forge-mes record as a proto message: its quality a number when given (0: unset), its
    time marked not reliable for ``doubt`` when given."""
    record = sample_record().model_copy(deep=True)
    record.record_id = record.record_id.__class__(int=record.record_id.int + 500 + n)
    record.source.adapter_id = record.lineage.adapter_id = MES
    record.source.system = MES
    record.source.tag_path = f"line/{n}"
    record.lineage.schema_ref = "forge://schemas/forge-mes/v0.1.0"
    if doubt is not None:
        quality_mark = TimeQuality(synchronized=False, doubt=TimeDoubt(LACKED_DOUBT))
        record.timestamp = record.timestamp.model_copy(update={"time_quality": quality_mark})
    message = contextual_record_to_proto(record)
    if quality is not None:
        message.value.quality = quality
    if doubt is not None:
        message.timestamp.time_quality.doubt = doubt
    return message


async def _send(port: int, session: str, *records: Any) -> tuple[str, dict[str, str], str]:
    """One Ingest stream by a raw stub: "taken" or the status it ended with, its trailer and
    its details."""

    async def stream() -> AsyncIterator[Any]:
        for record in records:
            yield record

    async with grpc.aio.insecure_channel(f"localhost:{port}") as raw:
        stub = service_grpc.AdapterServiceStub(raw)
        try:
            await stub.Ingest(stream(), metadata=_headers(session), timeout=10)
        except grpc.aio.AioRpcError as ended:
            trailer = {k: v for k, v in (ended.trailing_metadata() or ()) if isinstance(v, str)}
            return ended.code().name, trailer, ended.details() or ""
    return "taken", {}, ""


async def _info(app: FastAPI) -> dict[str, Any]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://hub") as client:
        return (await client.get("/v1/info")).json()


def _stored(store: MemoryRecordStore) -> list[str]:
    return [record.source.tag_path for record in store.records]


CASES = [
    pytest.param({"quality": 0}, QUALITY, "0", id="quality unset"),
    pytest.param({"quality": 5}, QUALITY, "5", id="quality one past the last"),
    pytest.param({"doubt": "drifted"}, DOUBT, "'drifted'", id="a doubt no release has"),
]


@pytest.mark.parametrize(("bad", "field", "shown"), CASES)
async def test_the_grpc_door_refuses_the_stream_under_the_cause(
    bad: dict[str, Any], field: str, shown: str
) -> None:
    app, store = _hub(releases_for_tests())
    async with running(app):
        channel, session = await _registered(app, releases_for_tests())
        try:
            port = app.state.grpc_server.port
            code, trailer, details = await _send(port, session, _record(1), _record(2, **bad))
            # before FB-428 part 2: INTERNAL, no trailer, and the module sent it again for ever
            assert (code, trailer.get("x-forge-refusal-cause")) == ("FAILED_PRECONDITION", CAUSE)
            assert details.startswith(f"{CAUSE}: {field}") and shown in details
            assert _stored(store) == []  # nothing of the refused stream
            info = await _info(app)
            record = info["admission"]
            assert record["refusals"] == {CAUSE: 1}
            (instance,) = record["by_instance"][MES].values()
            last = instance["last"]
            assert (last["cause"], last["door"]) == (CAUSE, "ingest")
            assert field in last["detail"] and shown in last["detail"]
            health = app.state.adapter_registry.get_health(MES)
            assert health is not None and health.refusals.get(CAUSE) == 1
            assert str(health.last_refusal).startswith(f"{CAUSE}: {field}")
            assert str(health.error_message).startswith(f"{CAUSE}: {field}")
            assert "nothing of it is stored" in details  # true here: one batch, none stored
            # While the refusal is in force the module is not shown healthy (found by the gate-2
            # review: it was HEALTHY, its last healthy moment the refusal's own).
            assert (health.state.value, health.last_healthy) == ("DEGRADED", None)
            # A module that did not stop and then sends a stream the hub takes: the refusal is
            # no longer in force, and is not left on its health for the rest of the session.
            assert (await _send(port, session, _record(3)))[0] == "taken"
            # read where an operator reads it: the registry's health, which the hub tells
            after = app.state.adapter_registry.get_health(MES)
            assert after is not None and after.state.value != "DEGRADED"
            assert after.error_message is None and after.last_refusal is None
            assert after.refusals.get(CAUSE) == 1  # the count stays: it is a count
        finally:
            await channel.close()


async def test_the_in_process_door_raises_the_same_error() -> None:
    app, store = _hub(releases_for_tests())
    async with running(app):
        channel, session = await _registered(app, releases_for_tests())
        try:
            servicer = app.state.grpc_server._servicer
            good, bad = pydantic_to_proto(_as_model(_record(1))), _form(_record(2, quality=0))

            async def stream() -> AsyncIterator[dict[str, Any]]:
                yield good
                yield bad

            with pytest.raises(ValueRefusedError) as refused:
                await InMemoryChannel(servicer).send_stream(
                    "Collect", stream(), metadata=_headers(session)
                )
            assert refused.value.cause == CAUSE and refused.value.field == QUALITY
            assert str(refused.value).startswith(f"{CAUSE}: {QUALITY}")
            assert _stored(store) == []
            (shown,) = [s for s in servicer.snapshot()["sessions"] if s["adapter_id"] == MES]
            assert shown["buffered"] == 0 and shown["parse_rejected"] == 0
            last = app.state.adapter_registry.admissions.last_refusal(MES)
            assert (last.cause, last.door) == (CAUSE, "ingest")
        finally:
            await channel.close()


def _as_model(message: Any) -> Any:
    from forge_core.link.reader import read_record

    return read_record(message)


def _form(message: Any) -> dict[str, Any]:
    """A proto message's dict form, its coded numbers as they are (the reader would refuse it)."""
    from google.protobuf.json_format import MessageToDict

    good = pydantic_to_proto(_as_model(_record(99)))
    good["record_id"] = message.record_id
    good["source"]["tag_path"] = message.source.tag_path
    as_dict = MessageToDict(message, preserving_proto_field_name=True, use_integers_for_enums=True)
    good["value"]["quality"] = as_dict["value"].get("quality", 0)
    return good


async def test_a_session_agreed_on_the_scratch_release_refuses_a_doubt_its_list_lacks() -> None:
    """The list check itself, not only the compiled twin: the image knows ``moved``; the scratch
    release the two sides agreed does not carry it."""
    app, store = _hub(releases_with_scratch())
    async with running(app):
        channel, session = await _registered(app, releases_with_scratch())
        try:
            agreed = app.state.adapter_registry.admission(MES).agreement.release
            assert agreed == SCRATCH_RELEASE
            port = app.state.grpc_server.port
            code, trailer, details = await _send(
                port, session, _record(1), _record(2, doubt=LACKED_DOUBT)
            )
            assert (code, trailer.get("x-forge-refusal-cause")) == ("FAILED_PRECONDITION", CAUSE)
            assert f"'{LACKED_DOUBT}'" in details and DOUBT in details
            assert _stored(store) == []
            # the same record on the tree's newest release is taken
            assert (await _send(port, session, _record(3, doubt=None)))[0] == "taken"
        finally:
            await channel.close()


# -- a session agreed on 1.0.0 is never told the cause -----------------------------------------


@pytest.mark.parametrize(
    "hub_holds",
    [first_release_only, releases_for_tests],
    ids=["a hub that holds 1.0.0 alone", "a hub that also holds 1.1.0"],
)
@pytest.mark.parametrize(("bad", "field", "shown"), CASES)
async def test_a_session_on_the_first_release_is_never_told_the_cause(
    bad: dict[str, Any], field: str, shown: str, hub_holds: Any
) -> None:
    """1.0.0 does not carry ``value-not-in-release``: the gRPC door ends the stream INTERNAL with
    no cause, as before; nothing of it is stored, nothing is noted under the cause. Whether the
    cause is told is read from the release the SESSION agreed, not from what the hub holds: a
    hub upgraded before its module holds 1.1.0 too, and its module that holds 1.0.0 alone is
    still never told (found by the gate-2 review: a hub that decided by the newest release it
    held passed every test, since no test paired the two)."""
    app, store = _hub(hub_holds())
    async with running(app):
        channel, session = await _registered(app, first_release_only())
        try:
            assert app.state.adapter_registry.admission(MES).agreement.release == "1.0.0"
            port = app.state.grpc_server.port
            code, trailer, _ = await _send(port, session, _record(1), _record(2, **bad))
            assert code == "INTERNAL" and CAUSE not in trailer.values()
            assert _stored(store) == []
            assert CAUSE not in (await _info(app))["admission"]["refusals"]
        finally:
            await channel.close()


@pytest.mark.parametrize(
    "hub_holds",
    [first_release_only, releases_for_tests],
    ids=["a hub that holds 1.0.0 alone", "a hub that also holds 1.1.0"],
)
async def test_the_in_process_door_on_the_first_release_skips_and_counts_as_before(
    hub_holds: Any,
) -> None:
    app, store = _hub(hub_holds())
    async with running(app):
        channel, session = await _registered(app, first_release_only())
        try:
            servicer = app.state.grpc_server._servicer
            bad, good = _form(_record(2, quality=0)), pydantic_to_proto(_as_model(_record(3)))

            async def stream() -> AsyncIterator[dict[str, Any]]:
                yield bad
                yield good

            answer = await InMemoryChannel(servicer).send_stream(
                "Collect", stream(), metadata=_headers(session)
            )
            assert answer is not None and answer["success"] is True
            (shown,) = [s for s in servicer.snapshot()["sessions"] if s["adapter_id"] == MES]
            assert shown["parse_rejected"] == 1 and CAUSE not in shown["last_error"]
            assert _stored(store) == ["line/3"]
        finally:
            await channel.close()


# -- a stream longer than one batch (FB-510) ------------------------------------------------


async def test_a_refused_stream_longer_than_a_batch_keeps_what_was_stored_before_it() -> None:
    """With batches of two, a stream of five whose fourth record holds a value outside the
    release: the first batch was stored before the refusal (FB-510: a refusal mid-stream leaves
    the earlier batches stored), the third record, buffered, is not; the refused record and the
    fifth never are."""
    app, store = _hub(releases_for_tests(), batch=2)
    async with running(app):
        channel, session = await _registered(app, releases_for_tests())
        try:
            port = app.state.grpc_server.port
            records = [_record(1), _record(2), _record(3), _record(4, quality=0), _record(5)]
            code, trailer, said = await _send(port, session, *records)
            assert (code, trailer.get("x-forge-refusal-cause")) == ("FAILED_PRECONDITION", CAUSE)
            assert _stored(store) == ["line/1", "line/2"]  # FB-510, as for every refusal
            # What the hub says is true (found by the gate-2 review: it said "nothing of it is
            # stored" of a stream whose first batch was): it says how many were stored before.
            assert "nothing of it is stored" not in said
            assert "2 of its records were stored before this one" in said
            last = app.state.adapter_registry.admissions.last_refusal(MES)
            assert "2 of its records were stored before this one" in last.detail
            (shown,) = [
                s
                for s in app.state.grpc_server._servicer.snapshot()["sessions"]
                if s["adapter_id"] == MES
            ]
            assert shown["buffered"] == 0 and shown["records_received"] == 0
        finally:
            await channel.close()
