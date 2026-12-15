"""A module's last clock reading grows old (FB-520).

The hub's gate on a module's clock takes each Register, Health and Ingest as a probe carrying the
module's last measurement. A request that repeats a measurement the hub has already judged is
not a new probe: a module measures at its heartbeat and sends several streams in between, each
carrying the same reading a few seconds old. Until FB-520 that had no end: a module whose time
exchange had stopped kept sending records on its last good reading for as long as it liked
(found by the gate-2 review of FB-517: one good Health, then six Ingest streams repeating that
reading, all taken). A reading the hub read long ago is not a reading of the clock now.

The owner's definition (2026-12-15): the hub takes a module's records only while it holds a
recent, good reading of that module's clock. Every request, and every batch of a stream, is
judged against that. Three probes in a row that are not good, of any mix, refuse the module;
three good ones in a row clear it.

Here, on the real hub app with its own link server and requests sent over a real gRPC channel,
the hub on its own one-second spacing and on a clock the test moves forward: a reading is
current for three of the module's declared probe intervals (the approved FACTS spec's
``clock_probe_interval_seconds``, 30 s, so 90 s), by the hub's own clock from when the hub first
judged it. After that a request, or a batch of a stream held open, that brings nothing newer
carries no measurement, and three in a row refuse the module as a clock the hub could not read
(one-clock record P-5). And the module's own link, whose calls the hub's slow store leaves
unanswered, asks Health before it sends again, so its reading never grows old for that. The laws
over every sequence in a bound: ``test_clock_judgement_laws.py``.
"""

from __future__ import annotations

import asyncio
import inspect
import os
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any
from unittest.mock import patch
from uuid import uuid4

import grpc
import pytest
from httpx import ASGITransport, AsyncClient
from tests.admission_specs import LINK_SERVER, presenting_for, running, specs_for_id, specs_of
from tests.contract_releases import releases_for_tests
from tests.samples import module_manifest

from forge_core.clock import (
    CLOCK_OK,
    CLOCK_OUT_OF_TOLERANCE,
    CLOCK_UNREADABLE,
    SpokeClockGates,
    utc_now,
)
from forge_core.link.grpc_channel import GrpcChannel
from forge_core.link.module_link import ModuleLink
from forge_core.link.proto_bridge import contextual_record_to_proto
from forge_core.link.serialization import spoke_time_to_headers
from forge_core.link.spoke_client import RegistrationRefusedError, SpokeClient
from forge_core.models.adapter import SpokeTime
from forge_core.models.contextual_record import (
    ContextualRecord,
    QualityCode,
    RecordLineage,
    RecordSource,
    RecordTimestamp,
    RecordValue,
)
from forge_core.proto_gen.forge.v1 import adapter_service_pb2 as service_msg
from forge_core.proto_gen.forge.v1 import adapter_service_pb2_grpc as service_grpc
from forge_hub.admission import SpecSource
from forge_hub.api.main import create_app
from forge_hub.ingest.pipeline import IngestPipeline
from forge_hub.link.hub_ingest import HubIngestServicer
from forge_hub.storage.adapter_registry import InMemoryAdapterRegistryStore
from forge_hub.storage.config import StorageConfig
from forge_hub.storage.record_store import MemoryRecordStore

if TYPE_CHECKING:
    from pathlib import Path

    from forge_core.models.adapter import AdapterManifest

MODULE = "forge-mes"
#: The module's spec declares a probe every 30 s; a reading is current for three of them.
GOOD_FOR = timedelta(seconds=90)
#: Requests the test sends this far apart are each a probe: over the hub's one-second spacing.
SPACED = timedelta(seconds=2)
#: The hub app takes a stream's records this many at a time (the servicer's default).
BATCH: int = inspect.signature(HubIngestServicer).parameters["batch_size"].default
#: The counters of the gate a request may move.
COUNTERS = (
    "consecutive_good",
    "consecutive_unreadable",
    "consecutive_out_of_tolerance",
    "consecutive_not_good",
)


class Hub:
    """The hub app, its records in ``store``, on a clock the test moves forward.

    The gate keeps the hub's own spacing (at most one probe a second): a stream's first batch,
    judged a moment after the stream began, is no second probe, as on a plant."""

    def __init__(
        self,
        *,
        specs: SpecSource | None = None,
        store: MemoryRecordStore | None = None,
        ahead: timedelta = timedelta(0),
    ) -> None:
        self.ahead = ahead
        self.store = store if store is not None else MemoryRecordStore()
        pipeline = IngestPipeline(
            fallback_sink=self.store,
            gates=SpokeClockGates(store=self.store.clock_judgements()),
            clock=self.now,
        )
        with patch.dict(os.environ, LINK_SERVER):
            self.app = create_app(
                storage_config=StorageConfig(),
                adapter_registry_store=InMemoryAdapterRegistryStore(),
                spec_source=specs if specs is not None else specs_of(MODULE),
                release_source=releases_for_tests(),
                record_store=self.store,
                ingest_pipeline=pipeline,
            )
        self.gates = pipeline.gates

    def now(self) -> datetime:
        return utc_now() + self.ahead

    def passes(self, time: timedelta) -> None:
        self.ahead += time

    def counted(self, adapter_id: str = MODULE) -> dict[str, int]:
        gate = self.gates.describe_gate(adapter_id)
        assert gate is not None
        return {name: gate[name] for name in COUNTERS}

    async def health(self, adapter_id: str = MODULE) -> dict[str, Any]:
        async with AsyncClient(transport=ASGITransport(app=self.app), base_url="http://t") as http:
            answer = await http.get(f"/v1/adapters/{adapter_id}/health")
        assert answer.status_code == 200, answer.text
        return answer.json()


def _record(hub: Hub, adapter_id: str, n: int) -> ContextualRecord:
    """The ``n``-th record a module builds, stamped now by the one clock."""
    return ContextualRecord(
        record_id=uuid4(),
        source=RecordSource(adapter_id=adapter_id, system=adapter_id, tag_path="mes.step"),
        timestamp=RecordTimestamp(source_time=hub.now()),
        value=RecordValue(raw=float(n), quality=QualityCode.GOOD, data_type="float64"),
        lineage=RecordLineage(
            schema_ref="forge://schemas/forge-mes/v0.1.0",
            adapter_id=adapter_id,
            adapter_version="0.1.0",
        ),
    )


class Module:
    """A module that registered properly and then sends what the test says, as its bytes go on
    the wire: a Health that reports a measurement, an Ingest stream that carries one."""

    def __init__(self, adapter_id: str = MODULE, manifest: AdapterManifest | None = None) -> None:
        self.adapter_id = adapter_id
        self.manifest = manifest if manifest is not None else module_manifest(adapter_id)
        self.sent = 0

    async def to(self, hub: Hub) -> None:
        port = hub.app.state.grpc_server.port
        self.hub = hub
        self.link = GrpcChannel(f"localhost:{port}")
        await self.link.connect()
        admissions = hub.app.state.adapter_registry.admissions
        presenting = presenting_for(self.adapter_id, admissions.specs, releases=admissions.releases)
        self.client = SpokeClient(channel=self.link, presenting=presenting, now=hub.now)
        self.raw = grpc.aio.insecure_channel(f"localhost:{port}")
        self.stub = service_grpc.AdapterServiceStub(self.raw)

    async def registered(self, hub: Hub) -> None:
        await self.to(hub)
        await self.client.register(self.manifest)
        await self.client.configure({})
        await self.client.start()
        self.session = self.client.session_id

    def measure(self, offset: float = 0.002) -> SpokeTime:
        """A measurement of the module's clock against the hub's, taken now."""
        now = self.hub.now()
        return SpokeTime(
            transmit_time=now, offset_seconds=offset, round_trip_seconds=0.001, measured_at=now
        )

    async def health(self, reading: SpokeTime) -> None:
        request = service_msg.HealthRequest(adapter_id=self.adapter_id, session_id=self.session)
        request.spoke_time.transmit_time.FromDatetime(self.hub.now())
        request.spoke_time.offset_seconds = reading.offset_seconds
        request.spoke_time.round_trip_seconds = reading.round_trip_seconds
        request.spoke_time.measured_at.FromDatetime(reading.measured_at)
        await self.stub.Health(request, timeout=5)

    def _metadata(self, reading: SpokeTime) -> list[tuple[str, str]]:
        sent = reading.model_copy(update={"transmit_time": self.hub.now()})
        return [
            ("x-forge-adapter-id", self.adapter_id),
            ("x-forge-session-id", self.session),
            *spoke_time_to_headers(sent),
        ]

    def _next(self) -> Any:
        self.sent += 1
        return contextual_record_to_proto(_record(self.hub, self.adapter_id, self.sent))

    async def send(self, reading: SpokeTime, records: int = 1) -> str:
        """One Ingest stream of ``records`` records carrying ``reading``; "taken", or the cause
        it was refused for."""

        async def stream():
            for _ in range(records):
                yield self._next()

        try:
            await self.stub.Ingest(stream(), metadata=self._metadata(reading), timeout=5)
        except grpc.aio.AioRpcError as refused:
            return dict(refused.trailing_metadata() or ()).get("x-forge-refusal-cause", "refused")
        return "taken"

    def open_stream(self, reading: SpokeTime) -> OpenStream:
        return OpenStream(self, reading)

    async def close(self) -> None:
        await self.raw.close()
        await self.link.close()


class OpenStream:
    """One Ingest stream held open, carrying the report it began with: each ``batch`` puts one
    batch of records on it, which the hub judges and takes, or refuses."""

    def __init__(self, module: Module, reading: SpokeTime) -> None:
        self.module = module
        self.queue: asyncio.Queue[int | None] = asyncio.Queue()

        async def stream():
            while (records := await self.queue.get()) is not None:
                for _ in range(records):
                    yield module._next()

        async def answer() -> str:
            try:
                await module.stub.Ingest(stream(), metadata=module._metadata(reading), timeout=60)
            except grpc.aio.AioRpcError as refused:
                return dict(refused.trailing_metadata() or ()).get(
                    "x-forge-refusal-cause", refused.code().name
                )
            return "taken"

        self.answer = asyncio.get_running_loop().create_task(answer())

    async def records(self, count: int) -> None:
        """``count`` records on the stream, fewer than a batch: the hub buffers them."""
        hub = self.module.hub
        servicer = hub.app.state.grpc_server._servicer
        state = servicer._state[self.module.session]
        before = len(state.buffer)
        await self.queue.put(count)
        for _ in range(500):
            if len(state.buffer) >= before + count:
                return
            await asyncio.sleep(0.01)
        pytest.fail("the hub did not buffer the records")

    async def batch(self) -> str:
        """One batch on the stream: "taken" once the hub has stored it, or the cause the stream
        was refused for."""
        store = self.module.hub.store
        before = len(store.records)
        await self.queue.put(BATCH)
        for _ in range(500):
            if self.answer.done():
                return await self.answer
            if len(store.records) >= before + BATCH:
                return "taken"
            await asyncio.sleep(0.01)
        raise AssertionError("the hub neither took the batch nor refused the stream")

    async def end(self) -> str:
        await self.queue.put(None)
        return await asyncio.wait_for(self.answer, 10)


async def test_a_module_that_stops_measuring_is_refused() -> None:
    """The fault as found: one good reading, then streams that repeat it for ever."""
    hub, module = Hub(), Module()
    async with running(hub.app):
        await module.registered(hub)
        reading = module.measure()
        await module.health(reading)
        # the module's heartbeat has died; it goes on sending records with that reading
        for _ in range(3):
            hub.passes(SPACED)
            assert await module.send(reading) == "taken"  # a few seconds old: not a new probe
        assert hub.gates.state(MODULE) == CLOCK_OK and len(hub.store.records) == 3

        hub.passes(GOOD_FOR + timedelta(seconds=1))  # three of its probe intervals, and no new one
        answers = []
        for _ in range(6):
            answers.append(await module.send(reading))
            hub.passes(SPACED)
        # before FB-520: six times "taken", the gate OK, nine records stored
        assert answers == ["taken", "taken", *["clock_unreadable"] * 4]
        assert hub.gates.state(MODULE) == CLOCK_UNREADABLE
        assert len(hub.store.records) == 5  # nothing of the refused streams

        shown = await hub.health()
        assert shown["state"] == "DEGRADED" and shown["clock_state"] == CLOCK_UNREADABLE
        assert "no measurement newer than the one the hub judged at" in shown["error_message"]
        assert "90 s" in shown["error_message"]  # how long a reading is current for this module

        # it measures again: three new readings bring it back, as they bring back any clock
        for _ in range(3):
            hub.passes(SPACED)
            await module.health(module.measure())
        assert hub.gates.refusal(MODULE) is None
        assert await module.send(module.measure()) == "taken"
        await module.close()


async def test_a_reading_repeated_while_it_is_current_is_not_a_probe() -> None:
    """What an honest module does between two heartbeats is untouched: at the limit a repeated
    reading still is not a probe, for or against the module."""
    hub, module = Hub(), Module()
    async with running(hub.app):
        await module.registered(hub)
        reading = module.measure()
        await module.health(reading)
        before = hub.counted()
        hub.passes(GOOD_FOR - timedelta(seconds=5))
        for _ in range(10):
            assert await module.send(reading) == "taken"
        assert hub.counted() == before
        assert hub.gates.state(MODULE) == CLOCK_OK
        # and a new reading makes the next ninety seconds current again
        fresh = module.measure()
        await module.health(fresh)
        hub.passes(GOOD_FOR - timedelta(seconds=5))
        assert await module.send(fresh) == "taken"
        assert hub.counted()["consecutive_unreadable"] == 0
        await module.close()


async def test_one_old_reading_after_a_silence_refuses_nothing() -> None:
    """A module back from a long silence sends the reading it last sent once more, and then
    measures: one request with no new reading is one probe, and three in a row are needed. Its
    stream's batch, judged a moment after the stream began, is no second probe."""
    hub, module = Hub(), Module()
    async with running(hub.app):
        await module.registered(hub)
        reading = module.measure()
        await module.health(reading)
        hub.passes(timedelta(hours=2))
        assert await module.send(reading) == "taken"
        assert hub.counted()["consecutive_unreadable"] == 1
        hub.passes(SPACED)
        await module.health(module.measure())
        assert hub.gates.state(MODULE) == CLOCK_OK
        assert hub.counted()["consecutive_unreadable"] == 0
        assert hub.counted()["consecutive_not_good"] == 0
        await module.close()


async def test_a_busy_module_whose_exchange_stopped_is_refused() -> None:
    """The fault in its realistic form: a stream every 5 s, each repeating the module's last
    reading. A reading's age runs from when the hub first judged it, not from the last request
    that repeated it: at 92, 97 and 102 s it is old, and the third refuses the module. (A hub
    whose age started again at each repeat took every stream for ever: the laws' ``rec31``.)"""
    hub, module = Hub(), Module()
    async with running(hub.app):
        await module.registered(hub)
        reading = module.measure()
        await module.health(reading)
        hub.passes(SPACED)  # off the five-second beat, so no stream comes at the limit itself
        answers = []
        for _ in range(24):  # every 5 s, from 7 s to 122 s
            hub.passes(timedelta(seconds=5))
            answers.append(await module.send(reading))
        assert answers == ["taken"] * 19 + ["clock_unreadable"] * 5
        assert hub.gates.state(MODULE) == CLOCK_UNREADABLE and len(hub.store.records) == 19
        await module.close()


async def test_a_stream_held_open_is_judged_at_each_batch() -> None:
    """Found by the gate-2 review of FB-520's first round: the hub probed a module's clock where
    a stream began, and never again while it was held open (1,700 records over two hours on one
    reading, the gate OK). Each batch is judged by the stream's report, at the hub's clock when
    the batch is taken: once the reading has grown old a batch is a probe with no measurement,
    batches inside one second count once, and the third such probe refuses the stream. Nothing of
    the refused batch, nor of anything after it, is stored."""
    hub, module = Hub(), Module()
    async with running(hub.app):
        await module.registered(hub)
        reading = module.measure()
        await module.health(reading)  # the hub judges it: a good probe
        stream = module.open_stream(reading)  # begun while it is current: not a probe
        hub.passes(timedelta(seconds=30))
        assert await stream.batch() == "taken"  # 30 s old: current, no probe
        assert hub.counted()["consecutive_unreadable"] == 0

        hub.passes(timedelta(seconds=61))  # 91 s after the hub judged it: grown old
        assert await stream.batch() == "taken"
        assert hub.counted()["consecutive_unreadable"] == 1  # a probe with no measurement
        assert await stream.batch() == "taken"  # in the same second: not counted again
        assert hub.counted()["consecutive_unreadable"] == 1
        hub.passes(SPACED)
        assert await stream.batch() == "taken"
        assert hub.counted()["consecutive_unreadable"] == 2
        hub.passes(SPACED)
        assert await stream.batch() == "clock_unreadable"  # the third: refused, not taken
        assert await stream.end() == "clock_unreadable"
        assert hub.gates.state(MODULE) == CLOCK_UNREADABLE
        assert len(hub.store.records) == 4 * BATCH  # nothing of the refused batch

        # what comes after is refused where its stream begins, and nothing of it is stored
        assert await module.send(reading, records=BATCH) == "clock_unreadable"
        assert len(hub.store.records) == 4 * BATCH
        shown = await hub.health()
        assert "no measurement newer than the one the hub judged at" in shown["error_message"]
        await module.close()


async def test_a_batch_brings_no_reading_of_its_own() -> None:
    """Found by the gate-2 review of FB-520's second round: each batch was judged by the report
    its stream began with, and after a Health had brought a newer reading that older report
    looked new again. It was counted as a good probe, which ended the run of probes that were
    not good: a module whose every Health said its clock was out of its class was never refused
    while it held a stream open (3,000 records in two minutes), where the code before refused it
    at the third Health. A batch brings nothing new: it is judged by the newest reading the hub
    holds, and while that is current it is no probe at all."""
    hub, module = Hub(), Module()
    async with running(hub.app):
        await module.registered(hub)
        good = module.measure()
        await module.health(good)
        stream = module.open_stream(good)  # begun on a good reading
        assert await stream.batch() == "taken"
        answers = []
        for _ in range(3):  # the clock goes half a second out; the stream stays open
            hub.passes(SPACED)
            await module.health(module.measure(0.5))  # a new reading each time, out of it-lan
            answers.append(hub.gates.state(MODULE))
            hub.passes(SPACED)
            answers.append(await stream.batch())
        assert answers[:4] == [CLOCK_OK, "taken", CLOCK_OK, "taken"]
        # the third Health refuses, as with no stream open, and the stream's next batch is refused
        assert answers[4:] == [CLOCK_OUT_OF_TOLERANCE, "clock_out_of_tolerance"]
        assert len(hub.store.records) == 3 * BATCH  # nothing after the clock was refused
        gate = hub.gates.describe_gate(MODULE)
        assert gate["consecutive_out_of_tolerance"] == 3 and gate["consecutive_good"] == 0
        # the hub's newest reading is the last Health's, never the stream's older one again
        assert gate["last_offset_seconds"] == pytest.approx(-0.5)
        await stream.end()
        await module.close()


async def test_the_hubs_own_flush_judges_nothing() -> None:
    """Found by the same review: the hub's shutdown flush took what an open stream had buffered
    and judged it like a batch. When that was the third probe that was not good, the hub's own
    stop refused the module, dropped the buffered records unstored, and the stream's end was
    still answered as taken (the record store's first law; BACKLOG FB-511's loss by a new way).
    A batch is judged where the module's records arrive, on its own stream; the hub's periodic
    and shutdown flush take what is buffered and count nothing against anybody."""
    hub, module = Hub(), Module()
    async with running(hub.app):
        await module.registered(hub)
        reading = module.measure()
        await module.health(reading)
        stream = module.open_stream(reading)
        hub.passes(GOOD_FOR + timedelta(seconds=1))  # the reading has grown old
        assert await stream.batch() == "taken"
        hub.passes(SPACED)
        assert await stream.batch() == "taken"
        assert hub.counted()["consecutive_unreadable"] == 2  # one more would refuse
        await stream.records(BATCH // 2)  # fewer than a batch: buffered, not yet taken
        hub.passes(SPACED)
        servicer = hub.app.state.grpc_server._servicer
        assert await servicer.flush_all() == BATCH // 2  # the stop's flush: stored
        assert hub.gates.state(MODULE) == CLOCK_OK and hub.counted()["consecutive_unreadable"] == 2
        assert await stream.end() == "taken"
        assert len(hub.store.records) == 2 * BATCH + BATCH // 2  # every record answered is stored
        await module.close()


async def test_a_stream_shorter_than_its_reading_is_untouched() -> None:
    """A stream that ends inside its reading's ninety seconds is judged at every batch and moves
    no counter: each batch repeats a reading that is current, which is no probe."""
    hub, module = Hub(), Module()
    async with running(hub.app):
        await module.registered(hub)
        reading = module.measure()
        await module.health(reading)
        before = hub.counted()
        stream = module.open_stream(reading)
        for seconds in (10, 30, 40):  # at 10, 40 and 80 s
            hub.passes(timedelta(seconds=seconds))
            assert await stream.batch() == "taken"
            assert hub.counted() == before
        assert await stream.end() == "taken"
        assert hub.gates.state(MODULE) == CLOCK_OK and len(hub.store.records) == 3 * BATCH
        await module.close()


async def test_the_reading_is_current_for_three_of_the_intervals_its_approved_spec_declares(
    tmp_path: Path,
) -> None:
    """A module whose approved FACTS spec declares a probe every 10 s: its reading is current for
    30 s, taken from the spec at admission and declared at Register, never from a manifest (one
    that declares another interval is refused at Register). A gate restored from the store before
    the module registers in a new process has no declared interval: nothing is shown until its
    Register declares it."""
    adapter_id = "forge-ten"

    def ten(facts: dict[str, Any]) -> None:
        facts["time_governance"]["clock_probe_interval_seconds"] = 10

    manifest = specs_for_id(tmp_path / "specs", adapter_id, change=ten)
    assert manifest.time_governance is not None
    other = manifest.model_copy(deep=True)
    assert other.time_governance is not None
    other.time_governance.clock_probe_interval_seconds = 60
    manifest.time_governance.clock_probe_interval_seconds = 10  # held to its spec
    store = MemoryRecordStore()

    hub = Hub(specs=SpecSource(tmp_path / "specs"), store=store)
    async with running(hub.app):
        stranger = Module(adapter_id, other)
        await stranger.to(hub)
        with pytest.raises(RegistrationRefusedError) as refused:
            await stranger.client.register(other)
        assert refused.value.cause == "manifest-does-not-match"
        assert "time_governance.clock_probe_interval_seconds" in str(refused.value)
        await stranger.close()

        module = Module(adapter_id, manifest)
        await module.registered(hub)
        assert hub.gates.describe_gate(adapter_id)["reading_good_for_seconds"] == 30.0
        reading = module.measure()
        await module.health(reading)
        hub.passes(timedelta(seconds=29))
        assert await module.send(reading) == "taken"  # inside its 30 s: current, no probe
        assert hub.counted(adapter_id)["consecutive_unreadable"] == 0
        hub.passes(timedelta(seconds=2))  # 31 s: grown old (with 90 s it would be current)
        assert await module.send(reading) == "taken"
        assert hub.counted(adapter_id)["consecutive_unreadable"] == 1
        for answer in ("taken", "clock_unreadable"):
            hub.passes(SPACED)
            assert await module.send(reading) == answer
        assert hub.gates.state(adapter_id) == CLOCK_UNREADABLE
        await module.close()

    # the hub starts again over the same store: the refusal is kept, the interval is not
    again = Hub(specs=SpecSource(tmp_path / "specs"), store=store, ahead=hub.ahead)
    async with running(again.app):
        assert again.gates.state(adapter_id) == CLOCK_UNREADABLE
        shown = await again.health(adapter_id)
        assert shown["clock_gate"]["reading_good_for_seconds"] is None  # nothing declared yet
        module = Module(adapter_id, manifest)
        await module.to(again)
        with pytest.raises(Exception, match="CLOCK_UNREADABLE"):
            await module.client.register(manifest)  # refused, and its interval declared
        assert again.gates.describe_gate(adapter_id)["reading_good_for_seconds"] == 30.0
        await module.close()


# ---- the module's own link, its calls left unanswered by a slow store -------------------------

#: The module's deadline for a call, compressed: ten seconds on a plant.
CALL_REAL = 0.4
#: The store answers a batch after the module's deadline has passed.
SLOW_REAL = 0.6
#: What one slow batch costs on the plant's clock: two store calls of 5.5 s, each in its limit.
STORE_SECONDS = timedelta(seconds=11)


async def test_an_honest_link_whose_calls_time_out_keeps_its_reading_current() -> None:
    """Found by the gate-2 review of FB-520's first round: the hub's store answered each batch
    after the module's deadline. The link called the hub unreachable and sent the batch again with
    no Health between, so no exchange completed and every retry carried the same reading; past
    ninety seconds it was refused ``CLOCK_UNREADABLE``, the hub's slowness shown as the module's
    clock fault. Now the link asks Health after any call that failed, before it sends again: the
    Health completes an exchange, the batch carries a reading the hub has just answered, the gate
    stays OK, nothing is counted against the module, and the outbox drains once the store is
    quick again. On the real hub app, the real ``ModuleLink`` and ``SpokeClient`` over gRPC; the
    hub's clock and the module's are one clock the test moves by what each wait costs. A plant's
    clock never jumps inside a time exchange, so the test's jump for a slow batch waits for the
    Health in flight: a jump between its T1 and T2 would read as an offset of half the jump."""
    hub = Hub()
    slow = False
    take = hub.store.take
    exchange = asyncio.Lock()  # held by a Health while it is out, and by a jump of the clock

    async def slow_take(records: Any, firsts: Any) -> Any:
        if slow:
            async with exchange:
                hub.passes(STORE_SECONDS)
            await asyncio.sleep(SLOW_REAL)
        return await take(records, firsts)

    def client_on(channel: GrpcChannel) -> Any:
        """The link's one client, as the link makes it, its Health one exchange the clock's jump
        does not land inside."""
        admissions = hub.app.state.adapter_registry.admissions
        presenting = presenting_for(MODULE, admissions.specs, releases=admissions.releases)
        # Built once first: SpokeClient.register takes T1 before it builds the agreement, so a
        # first build (about 30 ms here) would read as an offset of half that, outside it-lan's
        # 10 ms. That is a fault of the client's own, not this test's subject.
        presenting.wire()
        client = SpokeClient(channel=channel, now=hub.now, presenting=presenting)
        health = client.health

        async def whole_health() -> dict[str, Any]:
            async with exchange:
                return await health()

        client.health = whole_health  # type: ignore[method-assign]
        return client

    async def pause(seconds: float) -> None:  # the link's back-off, on the one clock
        hub.passes(timedelta(seconds=seconds))
        await asyncio.sleep(0.01)

    async def until(condition: Any, limit: float) -> bool:
        loop = asyncio.get_running_loop()
        end = loop.time() + limit
        while loop.time() < end:
            if condition():
                return True
            await asyncio.sleep(0.02)
        return False

    with patch.object(hub.store, "take", slow_take):
        async with running(hub.app):
            channel = GrpcChannel(f"localhost:{hub.app.state.grpc_server.port}")
            await channel.connect()
            link = ModuleLink(
                module_manifest(MODULE),
                channel,
                clock=hub.now,
                call_seconds=CALL_REAL,
                pause=pause,
                client=lambda: client_on(channel),
            )
            task = asyncio.create_task(link.run())
            try:
                for n in range(3):
                    link.offer(_record(hub, MODULE, n))
                assert await until(lambda: link.status()["sent"] >= 3, 10)

                slow = True  # every batch is answered after the module's deadline
                start = hub.ahead
                for n in range(3, 8):
                    link.offer(_record(hub, MODULE, n))
                states: list[str] = []
                loop = asyncio.get_running_loop()
                end = loop.time() + 30
                while loop.time() < end and hub.ahead - start < timedelta(seconds=250):
                    states.append(hub.gates.state(MODULE))
                    counted = hub.counted()
                    # nothing is counted against the module: no probe that was not good
                    assert counted["consecutive_not_good"] == 0, hub.gates.describe_gate(MODULE)
                    await asyncio.sleep(0.02)
                assert hub.ahead - start >= timedelta(seconds=250), "the plant's clock stood"
                # the link felt the slowness: its calls failed, and it said so
                assert link.status()["failures"] >= 3
                assert link.status()["state"] == "unreachable"
                # before: CLOCK_UNREADABLE past ninety seconds, three requests counted against it
                assert set(states) == {CLOCK_OK}
                assert hub.gates.refused_requests(MODULE) == {}

                slow = False  # the store is quick again
                assert await until(lambda: link.status()["waiting"] == 0, 20)
                assert link.status()["state"] == "linked" and hub.gates.state(MODULE) == CLOCK_OK
                assert hub.gates.refused_requests(MODULE) == {}
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                await channel.close()
