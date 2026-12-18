"""The hub's pulls, the write readback and the curation route, each held to the module's agreed
release (FB-428 part 2; the design record's §3.4; laws H-1 and H-4 at these doors).

* **A pull** (collect, backfill, a subscription) reads each record under the release the module
  agreed, fixed when the pull opens. A record that holds a value the release does not define is
  not a transport fault when the release carries ``value-not-in-release``: the module's callback
  is kept, the refusal is noted at the pull's own door, and the route answers 409 with the cause
  and the message (a subscription ends with the cause in its ``last_error``). The pull ends at
  that record (skipping it and taking the rest is FB-441's). On a session agreed on 1.0.0 the pull
  does what it did before.
* **A readback** the agreed release cannot carry is "readback not taken" with the refusal's text;
  the write's outcome is the module's.
* **The curation route** holds each record to the agreed release of each module it names; the first
  refusal is noted at the door ``curate`` and refuses the whole request (409); nothing is curated.

On the real hub app with its own link server on a free port, and a stand-in module serving the
pulls and the write over a real gRPC channel of its own.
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
    first_release_only,
    releases_for_tests,
    releases_with_scratch,
)
from tests.samples import sample_record

from forge_core.clock import TimeDoubt, TimeQuality
from forge_core.link.grpc_channel import GrpcChannel
from forge_core.link.proto_bridge import contextual_record_to_proto
from forge_core.link.spoke_callback import CALLBACK_PARAM
from forge_core.link.spoke_client import SpokeClient
from forge_core.models.adapter import (
    AdapterCapabilities,
    AdapterManifest,
    DataContract,
    TimeGovernance,
)
from forge_core.proto_gen.forge.v1 import adapter_service_pb2 as service_msg
from forge_core.proto_gen.forge.v1 import adapter_service_pb2_grpc as service_grpc
from forge_hub.api.main import create_app
from forge_hub.storage.adapter_registry import InMemoryAdapterRegistryStore
from forge_hub.storage.config import StorageConfig
from forge_hub.storage.record_store import MemoryRecordStore

if TYPE_CHECKING:
    from pathlib import Path

    from fastapi import FastAPI

    from forge_core.releases import ReleaseSource

MES = "forge-mes"
CAUSE = "value-not-in-release"
QUALITY = "forge.v1.RecordValue.quality"
DOUBT = "forge.v1.TimeQuality.doubt"
SCHEMA = "forge://schemas/forge-mes/v0.1.0"


def _manifest() -> AdapterManifest:
    return AdapterManifest(
        adapter_id=MES,
        name="Test forge-mes",
        version="0.1.0",
        tier="MES_MOM",
        protocol="grpc",
        capabilities=AdapterCapabilities(read=True, write=True),
        data_contract=DataContract(schema_ref=SCHEMA),
        time_governance=TimeGovernance(
            time_source="hub-ntp",
            sync_protocol="ntp",
            source_timestamp_origin="server",
            tolerance_class="it-lan",
        ),
    )


def _record(n: int, *, quality: int | None = None, doubt: str | None = None) -> Any:
    record = sample_record().model_copy(deep=True)
    record.record_id = record.record_id.__class__(int=record.record_id.int + 700 + n)
    record.source.adapter_id = record.lineage.adapter_id = MES
    record.source.system = MES
    record.source.tag_path = f"line/{n}"
    record.lineage.schema_ref = SCHEMA
    if doubt is not None:
        mark = TimeQuality(synchronized=False, doubt=TimeDoubt(LACKED_DOUBT))
        record.timestamp = record.timestamp.model_copy(update={"time_quality": mark})
    message = contextual_record_to_proto(record)
    if quality is not None:
        message.value.quality = quality
    if doubt is not None:
        message.timestamp.time_quality.doubt = doubt
    return message


class StandIn(service_grpc.AdapterServiceServicer):
    """A stand-in module: each pull hands over its records; a write is made and read back."""

    def __init__(self, records: list[Any], readback: Any = None) -> None:
        self.records = records
        self.readback = readback
        self.writes = 0

    async def Collect(self, request, context):  # noqa: N802
        for record in self.records:
            yield record

    async def Backfill(self, request, context):  # noqa: N802
        for record in self.records:
            yield record

    async def Subscribe(self, request, context):  # noqa: N802
        await context.send_initial_metadata((("subscription-id", "sub-1"),))
        for record in self.records:
            yield record
        await asyncio.sleep(5)

    async def Write(self, request, context):  # noqa: N802
        self.writes += 1
        answer = service_msg.WriteResponse(success=True, message="written")
        if self.readback is not None:
            answer.readback.CopyFrom(self.readback)
        return answer


async def _stand_in(module: StandIn) -> tuple[grpc.aio.Server, int]:
    server = grpc.aio.server()
    service_grpc.add_AdapterServiceServicer_to_server(module, server)
    port = server.add_insecure_port("localhost:0")
    await server.start()
    return server, port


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


async def _registered(app: FastAPI, releases: ReleaseSource, port: int) -> GrpcChannel:
    admissions = app.state.adapter_registry.admissions
    channel = GrpcChannel(f"localhost:{app.state.grpc_server.port}")
    await channel.connect()
    client = SpokeClient(
        channel=channel, presenting=presenting_for(MES, admissions.specs, releases=releases)
    )
    await client.register(_manifest())
    await client.configure({CALLBACK_PARAM: f"localhost:{port}"})
    await client.start()
    return channel


BODIES = {
    "collect": {},
    "backfill": {"start_time": "2026-01-01T00:00:00Z", "end_time": "2026-12-31T00:00:00Z"},
    "subscriptions": {"tags": []},
}
DOORS = {"collect": "collect", "backfill": "backfill", "subscriptions": "subscription"}


async def _pull(app: FastAPI, client: AsyncClient, pull: str) -> tuple[int, Any]:
    answer = await client.post(f"/v1/adapters/{MES}/{pull}", json=BODIES[pull])
    if pull != "subscriptions" or answer.status_code != 200:
        return answer.status_code, answer.json()
    for _ in range(100):  # the subscription reads in the background
        shown = (await client.get("/v1/subscriptions")).json()["subscriptions"][0]
        if shown["last_error"]:
            break
        await asyncio.sleep(0.05)
    return answer.status_code, shown


CASES = [
    pytest.param(releases_for_tests, {"quality": 0}, QUALITY, "0", id="quality unset"),
    pytest.param(
        releases_with_scratch,
        {"doubt": LACKED_DOUBT},
        DOUBT,
        repr(LACKED_DOUBT),
        id="a doubt the agreed release lacks",
    ),
]


@pytest.mark.parametrize("pull", list(BODIES))
@pytest.mark.parametrize(("releases", "bad", "field", "shown"), CASES)
async def test_a_pulled_value_outside_the_release_is_refused_by_its_cause(
    pull: str, releases, bad: dict[str, Any], field: str, shown: str, tmp_path: Path
) -> None:
    held = releases()
    module = StandIn([_record(1), _record(2, **bad), _record(3)])
    server, port = await _stand_in(module)
    app, store = _hub(tmp_path, held)
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    try:
        async with running(app), AsyncClient(transport=transport, base_url="http://hub") as c:
            channel = await _registered(app, held, port)
            try:
                status, said = await _pull(app, c, pull)
                if pull == "subscriptions":
                    assert status == 200 and said["last_error"].startswith(f"{CAUSE}: {field}")
                    assert shown in said["last_error"]
                else:
                    # before FB-428 part 2: 502, a transport fault, and the callback dropped
                    assert status == 409, said
                    assert said["detail"]["cause"] == CAUSE
                    assert said["detail"]["message"].startswith(f"{CAUSE}: {field}")
                stored = {record.source.tag_path for record in store.records}
                assert "line/2" not in stored and "line/3" not in stored  # it ends there
                last = app.state.adapter_registry.admissions.last_refusal(MES)
                assert (last.cause, last.door) == (CAUSE, DOORS[pull])
                assert field in last.detail and shown in last.detail
                dispatcher = app.state.write_dispatcher
                assert MES in dispatcher._channels  # the module's callback is kept
            finally:
                await channel.close()
    finally:
        await server.stop(grace=0.2)


class LongStandIn(StandIn):
    """A module with a long queue: it goes on handing records over until its stream is ended."""

    def __init__(self, bad: Any) -> None:
        super().__init__([])
        self.first = [_record(1), bad]
        self.more = _record(3)
        self.yielded = self.open = self.ended = 0

    async def _stream(self) -> Any:
        self.open += 1
        try:
            for record in self.first:
                self.yielded += 1
                yield record
            for _ in range(60_000):
                self.yielded += 1
                yield self.more
        finally:
            self.open -= 1
            self.ended += 1

    async def Collect(self, request, context):  # noqa: N802
        async for record in self._stream():
            yield record

    async def Backfill(self, request, context):  # noqa: N802
        async for record in self._stream():
            yield record

    async def Subscribe(self, request, context):  # noqa: N802
        await context.send_initial_metadata((("subscription-id", "sub-1"),))
        async for record in self._stream():
            yield record


@pytest.mark.parametrize("pull", list(BODIES))
async def test_a_pull_that_ends_at_a_record_ends_the_modules_stream(
    pull: str, tmp_path: Path
) -> None:
    """Found by the gate-2 review. The hub keeps the module's callback when it refuses a pulled
    record (its writes still work), and nothing then told the module's stream to stop: the
    module went on handing records over until the connection's window was full (about 11,000
    of them, each handed over once and read by nobody) and its stream stayed open. When the hub
    stops reading a pull, for any reason, it ends the call."""
    held = releases_for_tests()
    module = LongStandIn(_record(2, quality=0))
    server, port = await _stand_in(module)
    app, _store = _hub(tmp_path, held)
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    try:
        async with running(app), AsyncClient(transport=transport, base_url="http://hub") as c:
            channel = await _registered(app, held, port)
            try:
                status, said = await _pull(app, c, pull)
                assert status == (200 if pull == "subscriptions" else 409), said
                for _ in range(60):  # the module learns its stream has ended
                    if module.open == 0:
                        break
                    await asyncio.sleep(0.05)
                assert (module.open, module.ended) == (0, 1), (
                    f"the module's stream is still open after {module.yielded} records"
                )
                assert module.yielded < 60_002  # it did not hand its whole queue over
                assert MES in app.state.write_dispatcher._channels  # the callback is kept
            finally:
                await channel.close()
    finally:
        await server.stop(grace=0.2)


@pytest.mark.parametrize(
    "hub_holds",
    [first_release_only, releases_for_tests],
    ids=["a hub that holds 1.0.0 alone", "a hub that also holds 1.1.0"],
)
@pytest.mark.parametrize("pull", list(BODIES))
async def test_a_pull_on_the_first_release_does_what_it_did(
    pull: str, hub_holds: Any, tmp_path: Path
) -> None:
    """1.0.0 does not carry the cause: the pull is answered as before (a transport fault), never
    named ``value-not-in-release``, and the record is not stored; also on a hub that holds 1.1.0
    as well, whose module agreed 1.0.0."""
    module = StandIn([_record(1), _record(2, quality=0), _record(3)])
    server, port = await _stand_in(module)
    app, store = _hub(tmp_path, hub_holds())
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    try:
        async with running(app), AsyncClient(transport=transport, base_url="http://hub") as c:
            channel = await _registered(app, first_release_only(), port)
            try:
                status, said = await _pull(app, c, pull)
                text = str(said)
                assert CAUSE not in text
                assert "forge.v1.RecordValue.quality is not a defined code: 0" in text
                if pull != "subscriptions":
                    assert status == 502
                assert "line/2" not in {r.source.tag_path for r in store.records}
                admissions = app.state.adapter_registry.admissions
                assert CAUSE not in admissions.describe()["refusals"]
            finally:
                await channel.close()
    finally:
        await server.stop(grace=0.2)


@pytest.mark.parametrize(("releases", "bad", "field", "shown"), CASES)
async def test_a_readback_outside_the_release_is_not_taken_and_the_write_stands(
    releases, bad: dict[str, Any], field: str, shown: str, tmp_path: Path
) -> None:
    held = releases()
    module = StandIn([], readback=_record(9, **bad))
    server, port = await _stand_in(module)
    app, _ = _hub(tmp_path, held)
    try:
        async with (
            running(app),
            AsyncClient(transport=ASGITransport(app=app), base_url="http://hub") as c,
        ):
            channel = await _registered(app, held, port)
            try:
                answer = await c.post(
                    f"/v1/adapters/{MES}/write",
                    json={"tag_path": "line/9", "value": 1, "confirm": True},
                )
                assert answer.status_code == 200, answer.text
                body = answer.json()
                assert body["success"] is True and body["readback"] is None
                assert body["message"].startswith(f"written; readback not taken: {field}")
                assert shown in body["message"]
                (target,) = (await c.get("/v1/writes")).json()["targets"]
                assert (target["succeeded"], target["readbacks_not_taken"]) == (1, 1)
                assert module.writes == 1
            finally:
                await channel.close()
    finally:
        await server.stop(grace=0.2)


async def test_the_curation_route_holds_each_record_to_the_named_modules_release(
    tmp_path: Path,
) -> None:
    from forge_core.link.reader import read_record

    held = releases_with_scratch()
    module = StandIn([])
    server, port = await _stand_in(module)
    app, store = _hub(tmp_path, held)
    try:
        async with (
            running(app),
            AsyncClient(transport=ASGITransport(app=app), base_url="http://hub") as c,
        ):
            channel = await _registered(app, held, port)
            try:
                made = await c.post(
                    "/curation/products",
                    json={"name": "p", "description": "d", "owner": "o", "schema_ref": SCHEMA},
                )
                product = made.json()["product_id"]
                good = read_record(_record(1)).model_dump(mode="json")
                lacking = read_record(_record(2, doubt=LACKED_DOUBT)).model_dump(mode="json")
                answer = await c.post(
                    "/curation/curate", json={"product_id": product, "records": [good, lacking]}
                )
                # before FB-428 part 2: curated, the doubt the agreement cannot carry stored
                assert answer.status_code == 409, answer.text
                detail = answer.json()["detail"]
                assert detail["cause"] == CAUSE and DOUBT in detail["message"]
                assert store.records == []  # nothing curated
                last = app.state.adapter_registry.admissions.last_refusal(MES)
                assert (last.cause, last.door) == (CAUSE, "curate")
                answer = await c.post(
                    "/curation/curate", json={"product_id": product, "records": [good]}
                )
                assert answer.status_code == 200, answer.text
                no_quality = dict(good)
                no_quality["value"] = {k: v for k, v in good["value"].items() if k != "quality"}
                answer = await c.post(
                    "/curation/curate", json={"product_id": product, "records": [no_quality]}
                )
                assert answer.status_code == 422  # the model's, as before
            finally:
                await channel.close()
    finally:
        await server.stop(grace=0.2)


@pytest.mark.parametrize(("releases", "bad", "field", "shown"), CASES)
async def test_a_write_made_through_the_dispatcher_reads_its_readback_under_the_agreement(
    releases, bad: dict[str, Any], field: str, shown: str, tmp_path: Path
) -> None:
    """A write made the way the hosted forge-ot's MES changeover makes it: through the hub's
    dispatcher, with no release handed in. The dispatcher resolves the module's agreed release
    itself, where it asks whether the module may be written to, so the readback is read under it
    for every caller: one the agreement cannot carry is not taken, naming the field, and the
    write's outcome is the module's."""
    held = releases()
    module = StandIn([], readback=_record(10, **bad))
    server, port = await _stand_in(module)
    app, _ = _hub(tmp_path, held)
    try:
        async with running(app):
            channel = await _registered(app, held, port)
            try:
                outcome = await app.state.write_dispatcher.write(MES, "line/10", 1, confirm=True)
                # before: the readback of a doubt the image knows was taken on the scratch
                # release, outside the agreement
                assert outcome.success is True and outcome.readback is None
                assert outcome.message.startswith(f"written; readback not taken: {field}")
                assert shown in outcome.message
                target = app.state.write_dispatcher.target_for(MES)
                assert (target.succeeded, target.failed, target.readbacks_not_taken) == (1, 0, 1)
                assert module.writes == 1  # sent once
            finally:
                await channel.close()
    finally:
        await server.stop(grace=0.2)
