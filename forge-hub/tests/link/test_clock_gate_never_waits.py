"""Law 5 of the hub's clock judgements (FB-460, the gate-2 review): no Register, Health or probe of
an Ingest waits on the hub's store, and a batch waits for the read alone.

Found by the review on the code before it: a request that carried a change not kept awaited the
whole keeping (the read, then every pending module's write in turn). With a store answering in
5.5 s, inside its own limit of 6 s, a Health took 11.0 s and a batch of a module with nothing
pending 16.5 s, past the module's deadline of 10 s, and the module's link called its hub
unreachable. The owner's decision: the link does not depend on the database. A change of a gate's
state is in effect at once and is written in the background; a batch waits for one shared,
bounded read, and never for a write.

Here the store's read and its write each wait on an event the test holds, and each test says what
returned while what was held: on the real servicer and gRPC door, and on the real hub app with
its link server and the real module client and link. The laws over every sequence in a bound are
``test_clock_judgement_laws.py``.
"""

from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from unittest.mock import patch
from uuid import uuid4

from tests.admission_specs import (
    LINK_SERVER,
    hub_admissions,
    mes_agreement,
    presenting_for,
    running,
    specs_of,
)
from tests.contract_releases import releases_for_tests
from tests.samples import module_manifest

from forge_core.clock import REFUSAL_CAUSE_HEADER, ClockRefusedError, SpokeClockGates, utc_now
from forge_core.link.grpc_channel import GrpcChannel
from forge_core.link.module_link import ModuleLink
from forge_core.link.proto_bridge import contextual_record_to_proto
from forge_core.link.serialization import pydantic_to_proto, spoke_time_to_headers
from forge_core.link.spoke_client import SpokeClient
from forge_core.models.adapter import SpokeTime
from forge_core.models.contextual_record import (
    ContextualRecord,
    QualityCode,
    RecordLineage,
    RecordSource,
    RecordTimestamp,
    RecordValue,
)
from forge_hub.api.main import create_app
from forge_hub.ingest.pipeline import IngestPipeline
from forge_hub.link.grpc_server import ForgeAdapterServiceServicer
from forge_hub.link.hub_ingest import HubIngestServicer
from forge_hub.storage.adapter_registry import InMemoryAdapterRegistryStore
from forge_hub.storage.clock_judgements import MemoryStoreClockJudgements
from forge_hub.storage.config import StorageConfig
from forge_hub.storage.record_store import MemoryRecordStore

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Sequence

    from fastapi import FastAPI

    from forge_core.clock import ClockJudgement

MODULE = "forge-mes"
MODULES = ("forge-mes", "forge-wms", "forge-cmms")
T0 = datetime(2026, 12, 14, 8, tzinfo=UTC)
#: How long a call is given to show that it did not wait: the store itself is held for good.
AT_ONCE = 0.5
#: The hub counts at most one probe a second: the module's real requests come this far apart.
APART = 1.05


class Held(MemoryRecordStore):
    """Records as memory keeps them, and clock judgements whose read and write each wait until
    the test lets them go (both let go to begin with)."""

    def __init__(self) -> None:
        super().__init__()
        self.reading, self.writing = asyncio.Event(), asyncio.Event()
        self.reading.set()
        self.writing.set()
        self.reads = 0
        self.rounds: list[list[str]] = []

    def clock_judgements(self) -> HeldJudgements:  # type: ignore[override]
        return HeldJudgements(self, self._account._now)


class HeldJudgements(MemoryStoreClockJudgements):
    async def read(self) -> list[ClockJudgement]:
        store: Held = self._store  # type: ignore[assignment]
        store.reads += 1
        await store.reading.wait()
        return await super().read()

    async def write(self, judgements: Sequence[ClockJudgement]) -> None:
        store: Held = self._store  # type: ignore[assignment]
        store.rounds.append([one.module_id for one in judgements])
        await store.writing.wait()
        await super().write(judgements)


def _record(n: int, module: str = MODULE) -> ContextualRecord:
    return ContextualRecord(
        record_id=uuid4(),
        source=RecordSource(adapter_id=module, system=module, tag_path=f"{module}.x"),
        timestamp=RecordTimestamp(source_time=T0 + timedelta(seconds=n)),
        value=RecordValue(raw=float(n), quality=QualityCode.GOOD, data_type="float64"),
        lineage=RecordLineage(
            schema_ref=f"forge://schemas/{module}/v0.1.0", adapter_id=module, adapter_version="0.1"
        ),
    )


async def _spin() -> None:
    """Let what was started in the background run as far as it can."""
    for _ in range(20):
        await asyncio.sleep(0)


# -- the real servicer behind the real Ingest door, the hub's clock moved by the test ------------


class Context:
    def __init__(self, metadata: dict[str, str]) -> None:
        self._metadata = metadata
        self.cause: str | None = None

    def auth_context(self) -> dict[str, list[bytes]]:
        return {}

    def invocation_metadata(self) -> list[tuple[str, str]]:
        return list(self._metadata.items())

    def set_code(self, code: Any) -> None:
        pass

    def set_details(self, details: str) -> None:
        pass

    def set_trailing_metadata(self, trailer: Any) -> None:
        self.cause = dict(trailer).get(REFUSAL_CAUSE_HEADER)


class Hub:
    def __init__(self, store: Held) -> None:
        self.store = store
        self.now = T0
        self.gates = SpokeClockGates(store=store.clock_judgements())
        self.pipeline = IngestPipeline(
            fallback_sink=store, gates=self.gates, clock=lambda: self.now
        )
        self.servicer = HubIngestServicer(self.pipeline, admissions=hub_admissions(MODULE))
        self.door = ForgeAdapterServiceServicer(self.servicer)
        self.measured = 0
        self.sent = 0

    def spoke_time(self, offset: float | None) -> SpokeTime:
        if offset is None:
            return SpokeTime(transmit_time=self.now)
        self.measured += 1
        return SpokeTime(
            transmit_time=self.now,
            offset_seconds=offset,
            round_trip_seconds=0.004,
            measured_at=T0 + timedelta(microseconds=self.measured),
        )

    async def register(self, offset: float | None = None) -> dict[str, Any]:
        self.now += timedelta(seconds=1.5)
        manifest = pydantic_to_proto(module_manifest(MODULE))
        answer = await self.servicer.register(
            manifest, agreement=mes_agreement(MODULE), spoke_time=self.spoke_time(offset)
        )
        if answer["accepted"]:
            sid = answer["session_id"]
            await self.servicer.configure(MODULE, sid, {})
            await self.servicer.start(MODULE, sid)
        return answer

    async def health(self, sid: str, offset: float | None) -> None:
        self.now += timedelta(seconds=1.5)
        await self.servicer.health(MODULE, sid, spoke_time=self.spoke_time(offset))

    async def ingest(self, sid: str, offset: float | None = -0.002) -> tuple[bool, str | None]:
        self.now += timedelta(seconds=1.5)
        self.sent += 1
        headers = dict(spoke_time_to_headers(self.spoke_time(offset)))
        context = Context({"x-forge-adapter-id": MODULE, "x-forge-session-id": sid, **headers})

        async def one() -> AsyncIterator[Any]:
            yield contextual_record_to_proto(_record(self.sent))

        answer = await self.door.Ingest(one(), context)
        return answer.success, context.cause


async def test_register_health_and_an_ingests_probe_return_while_the_read_hangs() -> None:
    """The judgements not read, the read held: a module registers, is refused by three Health
    probes (a change not kept, which starts the keeping), registers again and opens an Ingest;
    each returns while the read still hangs."""
    store = Held()
    store.reading.clear()
    hub = Hub(store)
    first = await asyncio.wait_for(hub.register(), AT_ONCE)
    assert first["accepted"]
    sid = first["session_id"]
    for _ in range(3):
        await asyncio.wait_for(hub.health(sid, -0.25), AT_ONCE)
    assert hub.gates.refusal(MODULE) is not None and hub.gates.unkept(MODULE)
    await _spin()  # the keeping runs, in the background, and its read hangs
    assert hub.gates.settling is not None and not hub.gates.settling.done()
    again = await asyncio.wait_for(hub.register(-0.25), AT_ONCE)
    assert again["refusal_cause"] == "clock_out_of_tolerance"
    taken, cause = await asyncio.wait_for(hub.ingest(sid), AT_ONCE)
    assert (taken, cause) == (False, "clock_out_of_tolerance")
    assert store.reads == 1 and store.rounds == [] and not hub.gates.judgements_read
    store.reading.set()
    await hub.gates.settling  # type: ignore[misc]
    assert store.rounds == [[MODULE]] and not hub.gates.unkept(MODULE)


async def test_a_batch_is_taken_while_a_write_hangs() -> None:
    store = Held()
    hub = Hub(store)
    await hub.gates.settle()
    sid = (await hub.register())["session_id"]
    store.writing.clear()
    for _ in range(3):  # refused, then cleared: changes whose writes are held
        await asyncio.wait_for(hub.health(sid, -0.25), AT_ONCE)
    for _ in range(3):
        await asyncio.wait_for(hub.health(sid, -0.002), AT_ONCE)
    assert hub.gates.state(MODULE) == "OK" and hub.gates.unkept(MODULE)
    await _spin()
    assert store.rounds and hub.gates.settling is not None
    taken, cause = await asyncio.wait_for(hub.ingest(sid), AT_ONCE)
    assert (taken, cause) == (True, None) and len(store.records) == 1
    store.writing.set()
    await hub.gates.settling
    assert not hub.gates.not_kept()


async def test_a_batch_waits_while_the_read_hangs_and_is_answered_when_it_is_let_go() -> None:
    store = Held()
    store.reading.clear()
    hub = Hub(store)
    sid = (await hub.register())["session_id"]
    batch = asyncio.ensure_future(hub.ingest(sid))
    await asyncio.sleep(AT_ONCE)
    assert not batch.done() and store.reads == 1  # it waits on the read, and on nothing else
    store.writing.clear()  # a write held changes nothing for it
    store.reading.set()
    assert await asyncio.wait_for(batch, AT_ONCE) == (True, None)
    assert len(store.records) == 1 and store.rounds == []


# -- the real hub app, its link server, and the module's real client and link -------------------


async def _keeping_done(gates: SpokeClockGates) -> None:
    """Wait for the keeping the hub started, if one is in flight."""
    while (task := gates.settling) is not None and not task.done():
        await task


def _hub_over(store: Held, modules: tuple[str, ...] = MODULES) -> FastAPI:
    with patch.dict(os.environ, LINK_SERVER):
        return create_app(
            storage_config=StorageConfig(),
            adapter_registry_store=InMemoryAdapterRegistryStore(),
            spec_source=specs_of(*modules),
            release_source=releases_for_tests(),
            record_store=store,
        )


async def _client(app: FastAPI, module: str, skew: dict[str, timedelta]) -> SpokeClient:
    channel = GrpcChannel(f"localhost:{app.state.grpc_server.port}")
    await channel.connect()
    admissions = app.state.adapter_registry.admissions
    client = SpokeClient(
        channel=channel,
        presenting=presenting_for(module, admissions.specs, releases=admissions.releases),
        now=lambda: utc_now() + skew["now"],
    )
    await client.register(module_manifest(module))
    await client.configure({})
    await client.start()
    return client


async def test_three_modules_refused_at_once_are_answered_while_their_writes_hang() -> None:
    """Probe 2 of the review: three clocks out of their class at once, the writes held. Every
    Health is answered at once; the writes go when the store answers, in rounds."""
    store = Held()
    app = _hub_over(store)
    skew = {"now": timedelta(0)}
    async with running(app):
        clients = [await _client(app, module, skew) for module in MODULES]
        store.writing.clear()
        skew["now"] = timedelta(seconds=1)
        for _ in range(4):
            await asyncio.sleep(APART)
            await asyncio.wait_for(
                asyncio.gather(*(client.health() for client in clients)), AT_ONCE
            )
        gates = app.state.ingest_pipeline.gates
        assert set(gates.refused()) == set(MODULES)
        assert gates.not_kept() == sorted(MODULES) and store.rounds  # held, not lost
        store.writing.set()
        await _keeping_done(gates)
        assert {module: store.judgement_rows[module][1] for module in MODULES} == dict.fromkeys(
            MODULES, "CLOCK_OUT_OF_TOLERANCE"
        )
        for client in clients:
            await client.close()


async def test_the_module_link_stays_linked_while_the_store_hangs() -> None:
    """Probe 5 of the review: the real link, with a deadline of one second for each call, while
    the hub's read and write hang for good. Its Health is answered, so it is never unreachable;
    the hub refuses its clock all the same."""
    store = Held()
    store.unavailable = "the database does not answer (the test)"
    app = _hub_over(store, (MODULE,))
    skew = {"now": timedelta(0)}
    async with running(app):
        channel = GrpcChannel(f"localhost:{app.state.grpc_server.port}")
        await channel.connect()
        admissions = app.state.adapter_registry.admissions
        link = ModuleLink(
            module_manifest(MODULE),
            channel,
            presenting=presenting_for(MODULE, admissions.specs, releases=admissions.releases),
            retry_seconds=(0.3, 1.2),
            keepalive_seconds=APART,
            call_seconds=1.0,
            clock=lambda: utc_now() + skew["now"],
        )
        task = asyncio.create_task(link.run())
        while link.status()["state"] != "linked":
            await asyncio.sleep(0.05)
        store.unavailable = None
        store.reading.clear()
        store.writing.clear()
        skew["now"] = timedelta(seconds=1)
        gates = app.state.ingest_pipeline.gates
        for _ in range(60):
            if gates.refusal(MODULE) is not None:
                break
            await asyncio.sleep(0.1)
        await asyncio.sleep(2 * APART)  # more Health calls while the store still hangs
        status = link.status()
        assert gates.refusal(MODULE) is not None and gates.unkept(MODULE)
        assert (status["state"], status["failures"]) == ("linked", 0), status
        assert store.reads >= 1 and not gates.judgements_read  # the read hangs all along
        store.reading.set()
        store.writing.set()
        await link.close(drain_seconds=0)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await channel.close()


async def test_the_stop_writes_every_pending_change_in_one_statement() -> None:
    """Probe 4 of the review: three modules refused while the store did not answer; it answers,
    nothing asks it, and the hub stops: one read and one write, not one write per module."""
    store = Held()
    app = _hub_over(store)
    skew = {"now": timedelta(0)}
    async with running(app):
        clients = [await _client(app, module, skew) for module in MODULES]
        store.unavailable = "the database does not answer (the test)"
        skew["now"] = timedelta(seconds=1)
        for _ in range(4):
            await asyncio.sleep(APART)
            await asyncio.gather(*(client.health() for client in clients))
        gates = app.state.ingest_pipeline.gates
        await _keeping_done(gates)
        assert gates.not_kept() == sorted(MODULES)
        store.unavailable = None
        rounds = len(store.rounds)
        for client in clients:
            await client.close()
    assert store.rounds[rounds:] == [sorted(MODULES)]
    assert {module: store.judgement_rows[module][1] for module in MODULES} == dict.fromkeys(
        MODULES, "CLOCK_OUT_OF_TOLERANCE"
    )


async def test_an_ingest_refused_for_the_clock_still_says_so_at_once() -> None:
    """The refusal of a refused module's Ingest asks the store nothing either."""
    store = Held()
    hub = Hub(store)
    await hub.gates.settle()
    sid = (await hub.register())["session_id"]
    store.reading.clear()
    store.writing.clear()
    for _ in range(3):
        await asyncio.wait_for(hub.health(sid, None), AT_ONCE)
    assert hub.gates.state(MODULE) == "CLOCK_UNREADABLE"
    try:
        await asyncio.wait_for(hub.servicer.begin_ingest(sid), AT_ONCE)
    except ClockRefusedError as refused:
        assert refused.cause == "clock_unreadable"
    else:  # pragma: no cover - the refusal is the point
        raise AssertionError("the Ingest of a refused module was not refused")
    store.writing.set()
    await hub.gates.settling  # type: ignore[misc]
