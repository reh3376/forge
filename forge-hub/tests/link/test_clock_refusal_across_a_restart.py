"""A clock refusal outlives the hub's process (FB-460), on the real thing.

The hub app with its own link server on a free port, and a module's real client over a real gRPC
channel to it, as ``tests/admission_specs.py`` builds them; the hub's records and its judgements
kept in one store that a second hub app reaches by a connection of its own, as a hub that starts
again reaches its database. Measured on 2026-12-06 before FB-460: forge-ot, refused for a clock
12 ms from the hub in a class that allows 10, was admitted by a second hub over the same store,
which stored 35 records from that clock before its own probes refused it again; and a module
refused for a clock that cannot be read was admitted at its first Register with no good probe at
all. Here both stay refused on the second hub and nothing of theirs is stored until three good
probes; and a hub that starts with its store not answering admits a module's Register and takes
none of its records until the store answers and the judgements are read. The laws over every
sequence in a bound are ``test_clock_judgement_laws.py``. Run with ``-s`` to read each account.
"""

from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from unittest.mock import patch
from uuid import uuid4

import grpc
import pytest
from httpx import ASGITransport, AsyncClient
from tests.admission_specs import LINK_SERVER, presenting_for, running, specs_of
from tests.contract_releases import releases_for_tests
from tests.samples import module_manifest

from forge_core.clock import ClockJudgement, ClockRefusedError, utc_now
from forge_core.link.grpc_channel import GrpcChannel
from forge_core.link.spoke_client import SpokeClient
from forge_core.models.contextual_record import (
    ContextualRecord,
    QualityCode,
    RecordLineage,
    RecordSource,
    RecordTimestamp,
    RecordValue,
)
from forge_hub.api import main
from forge_hub.api.main import create_app
from forge_hub.storage.adapter_registry import InMemoryAdapterRegistryStore
from forge_hub.storage.clock_judgements import to_row
from forge_hub.storage.config import StorageConfig
from forge_hub.storage.record_store import MemoryRecordStore

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from fastapi import FastAPI

MODULE = "forge-mes"
OUT, UNREADABLE = "CLOCK_OUT_OF_TOLERANCE", "CLOCK_UNREADABLE"
#: The hub counts at most one probe a second: the module's requests come this far apart.
APART = 1.05
#: The measured clock: 12 ms from the hub's, in a class (it-lan) that allows 10.
SKEW = timedelta(milliseconds=12)


def hub_over(store: MemoryRecordStore) -> FastAPI:
    """The hub app, its records and clock judgements in ``store``."""
    with patch.dict(os.environ, LINK_SERVER):
        return create_app(
            storage_config=StorageConfig(),
            adapter_registry_store=InMemoryAdapterRegistryStore(),
            spec_source=specs_of(MODULE),
            release_source=releases_for_tests(),
            record_store=store,
        )


class Module:
    """forge-mes as its process holds itself: its clock (the test sets how far it is off) and
    whether it takes part in the time exchange at all; its client is made anew for each hub."""

    def __init__(self, skew: timedelta = timedelta(0), *, measures: bool = True) -> None:
        self.skew = skew
        self.measures = measures
        self.client: SpokeClient | None = None
        self.channel: GrpcChannel | None = None
        self.sent = 0

    def now(self) -> datetime:
        return utc_now() + self.skew

    async def to(self, app: FastAPI) -> SpokeClient:
        await self.close()
        self.channel = GrpcChannel(f"localhost:{app.state.grpc_server.port}")
        await self.channel.connect()
        admissions = app.state.adapter_registry.admissions
        presenting = presenting_for(MODULE, admissions.specs, releases=admissions.releases)
        client = SpokeClient(channel=self.channel, presenting=presenting, now=self.now)
        module = self

        def complete(t1: datetime, response: dict[str, Any] | None) -> None:
            # a module that does not measure its clock carries no measurement on any request
            if module.measures:
                SpokeClient._complete_exchange(client, t1, response)

        client._complete_exchange = complete  # type: ignore[method-assign]
        self.client = client
        return client

    async def register(self) -> bool:
        """One Register; True when admitted (and then configured and started)."""
        assert self.client is not None
        try:
            await self.client.register(module_manifest(MODULE))
        except ClockRefusedError:
            return False
        await self.client.configure({})
        await self.client.start()
        return True

    async def until_admitted(self, at_most: int = 8) -> int:
        """Register every second and a little until admitted; how many Registers it took."""
        for attempt in range(1, at_most + 1):
            await asyncio.sleep(APART)
            if await self.register():
                return attempt
        pytest.fail(f"not admitted after {at_most} Registers")

    async def until_refused(self, app: FastAPI, at_most: int = 15) -> int:
        """A Health every second and a little until the hub refuses the module's clock. A clock
        12 ms off is measured over the link with the link's own noise, and now and then comes
        in under 10: that probe is good, and three bad ones in a row are counted again."""
        assert self.client is not None
        for attempt in range(1, at_most + 1):
            await asyncio.sleep(APART)
            await self.client.health()
            if gates(app).refusal(MODULE) is not None:
                return attempt
        pytest.fail(f"not refused after {at_most} probes")

    async def send(self, n: int) -> None:
        assert self.client is not None
        records = [self.record() for _ in range(n)]

        async def each() -> AsyncIterator[ContextualRecord]:
            for record in records:
                yield record

        await self.client.stream_records(each())

    def record(self) -> ContextualRecord:
        self.sent += 1
        return ContextualRecord(
            record_id=uuid4(),
            source=RecordSource(adapter_id=MODULE, system=MODULE, tag_path="mes.backend.step"),
            timestamp=RecordTimestamp(
                source_time=datetime(2026, 12, 14, 8, tzinfo=UTC) + timedelta(seconds=self.sent)
            ),
            value=RecordValue(raw=float(self.sent), quality=QualityCode.GOOD, data_type="float64"),
            lineage=RecordLineage(
                schema_ref="forge://schemas/forge-mes/v0.1.0",
                adapter_id=MODULE,
                adapter_version="0.1.0",
            ),
        )

    async def close(self) -> None:
        if self.channel is not None:
            await self.channel.close()
            self.channel = None


def gates(app: FastAPI) -> Any:
    return app.state.ingest_pipeline.gates


def stored(database: MemoryRecordStore) -> int:
    return len(database.records)


@pytest.fixture()
def database() -> MemoryRecordStore:
    """The store's database: every hub app reaches it by a connection of its own."""
    return MemoryRecordStore()


async def keeping_done(app: FastAPI) -> None:
    """Wait for the keeping the hub started in the background, if one is in flight."""
    while (task := gates(app).settling) is not None and not task.done():
        await task


async def _adapter_health(app: FastAPI, module: str = MODULE) -> dict[str, Any]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        answer = await http.get(f"/v1/adapters/{module}/health")
    assert answer.status_code == 200, answer.text
    return answer.json()


def _status(monkeypatch: pytest.MonkeyPatch, health: dict[str, Any]) -> str:
    """What ``forge adapter status`` prints for the module, from the route's answer."""
    import httpx
    from typer.testing import CliRunner

    from forge_hub.cli.main import app as cli

    class Answer:
        status_code = 200

        def json(self) -> dict[str, Any]:
            return health

    with monkeypatch.context() as patched:
        patched.setattr(httpx, "get", lambda *a, **k: Answer())
        return CliRunner().invoke(cli, ["adapter", "status", MODULE]).output


async def _info(app: FastAPI) -> dict[str, Any]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        return (await http.get("/v1/info")).json()


def _with_its_checks(monkeypatch: pytest.MonkeyPatch, store: MemoryRecordStore) -> Any:
    """The hub app and its health checks by name, each asked alone: ``/v1/health`` would ask
    the infrastructure on this machine too."""
    checks: dict[str, Any] = {}

    class Recorder(main.HealthOrchestrator):
        def register(self, name: str, check: Any) -> None:
            checks[name] = check
            super().register(name, check)

    monkeypatch.setattr(main, "HealthOrchestrator", Recorder)
    return hub_over(store), checks


async def test_a_clock_out_of_its_class_stays_refused_on_the_next_hub(
    database, monkeypatch
) -> None:
    module = Module(SKEW)
    first = hub_over(database.another_connection())
    async with running(first):
        await module.to(first)
        assert await module.register()  # a first Register carries no measurement
        probes = await module.until_refused(first)
        await keeping_done(first)  # the change is written in the background
        refused = gates(first).describe_gate(MODULE)
        assert refused["state"] == OUT and refused["kept"] is True
        print(f"\nfirst hub: refused after {probes} probes: {refused['cause']}")
    assert database.judgement_rows[MODULE][1] == OUT  # kept in the store

    second = hub_over(database.another_connection())
    async with running(second):
        await module.to(second)
        # before FB-460 this Register was admitted and the module's backlog stored
        assert not await module.register()
        gate = gates(second).describe_gate(MODULE)
        assert gate["state"] == OUT and gate["restored"] is True
        # the same refusal: its cause, and since when it holds
        assert (gate["cause"], gate["since"]) == (refused["cause"], refused["since"])
        print(f"second hub: still refused at its first Register: {gate['state']}")
        print(f"records stored from that clock: {stored(database)}")
        assert stored(database) == 0

        module.skew = timedelta(0)  # the module's clock is put right
        attempts = await module.until_admitted()
        # never before three good probes: the first Register reports the exchange made before
        # the fix (out of its class, unless the link's noise brought it under 10 ms)
        assert attempts in (3, 4)
        assert stored(database) == 0
        await module.send(3)
        print(f"admitted after {attempts} Registers; records stored now: {stored(database)}")
        assert stored(database) == 3
        await keeping_done(second)
        assert database.judgement_rows[MODULE][1] == "OK"  # the clearing is kept too
        # the standing is this process's own now: neither the route nor the CLI says it came
        # from the store (the gate-2 review, item 5)
        health = await _adapter_health(second)
        assert health["clock_gate"]["restored"] is False and health["clock_gate"]["kept"] is True
        assert "Clock Judgement" not in _status(monkeypatch, health)
    await module.close()


async def test_a_clock_that_cannot_be_read_stays_refused_on_the_next_hub(database) -> None:
    module = Module(measures=False)  # its requests carry no measurement
    first = hub_over(database.another_connection())
    async with running(first):
        await module.to(first)
        assert await module.register()
        probes = await module.until_refused(first)
        assert gates(first).state(MODULE) == UNREADABLE
        print(f"\nfirst hub: refused after {probes} probes with no measurement")

    second = hub_over(database.another_connection())
    async with running(second):
        await module.to(second)
        # before FB-460: admitted at its first Register, with no good probe at all
        assert not await module.register()
        assert gates(second).state(MODULE) == UNREADABLE
        print(f"second hub: still refused at its first Register; stored: {stored(database)}")
        assert stored(database) == 0

        module.measures = True  # the module takes part in the exchange again
        attempts = await module.until_admitted()
        # the first carries no measurement yet (not counted); then three good probes
        assert attempts == 4
        await module.send(2)
        print(f"admitted after {attempts} Registers; records stored now: {stored(database)}")
        assert stored(database) == 2
    await module.close()


async def test_a_hub_whose_store_does_not_answer_serves_the_link_and_takes_no_record(
    database, monkeypatch
) -> None:
    store = database.another_connection()
    store.unavailable = "the database does not answer (the test)"
    app, checks = _with_its_checks(monkeypatch, store)
    module = Module()
    async with running(app):
        await module.to(app)
        assert await module.register()  # Register is decided as before: the link is served
        with pytest.raises(grpc.aio.AioRpcError) as refused:
            await module.send(2)
        assert refused.value.code() == grpc.StatusCode.UNAVAILABLE
        assert refused.value.details().startswith(
            "STORAGE_UNAVAILABLE: the hub has not read its kept clock judgements"
        )
        assert stored(database) == 0
        info = (await _info(app))["clock_judgements"]
        assert info["read"] is False and "does not answer" in info["not_read_because"]
        component = await checks["clock-judgements"]()
        assert component.status.value == "unreachable"
        assert component.message.startswith("the hub has not read its kept clock judgements")
        print(f"\nstore not answering: module admitted, records refused: {refused.value.details()}")

        store.unavailable = None
        # the store's health check asks it, it answers, and the read follows
        assert (await checks["record-store"]()).status.value == "ok"
        await keeping_done(app)
        assert (await _info(app))["clock_judgements"]["read"] is True
        assert (await checks["clock-judgements"]()).status.value == "ok"
        await module.send(2)  # sent again by its module, and taken
        print(f"store answering: judgements read; records stored now: {stored(database)}")
        assert stored(database) == 2
    await module.close()


async def test_a_kept_refusal_read_late_refuses_a_module_in_session(database) -> None:
    """A module admitted while the judgements could not be read, then found refused by the
    read: refused as one refused mid-session is, from the batch the read came with."""
    kept = ClockJudgement(
        module_id=MODULE,
        state=OUT,
        cause="kept by the hub before this one (the test)",
        tolerance_class="it-lan",
        since=utc_now() - timedelta(hours=1),
    )
    database.judgement_rows[MODULE] = to_row(kept, kept.since)
    store = database.another_connection()
    store.unavailable = "the database does not answer (the test)"
    app = hub_over(store)
    module = Module()
    async with running(app):
        await module.to(app)
        assert await module.register()  # not known yet: decided as before
        assert gates(app).state(MODULE) == "OK"
        store.unavailable = None  # it answers again, and nothing has asked it yet
        # the batch asks first: the read finds the refusal, and the batch is refused for it
        with pytest.raises(ClockRefusedError) as refused:
            await module.send(2)
        assert refused.value.cause == "clock_out_of_tolerance"
        assert stored(database) == 0
        gate = gates(app).describe_gate(MODULE)
        assert gate["state"] == OUT and gate["restored"] is True and gate["kept"] is True
        assert gate["since"] == kept.since.isoformat()
        await module.client.health()  # still answered, and it says why
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
            health = (await http.get(f"/v1/adapters/{MODULE}/health")).json()
        assert health["state"] == "DEGRADED" and health["clock_state"] == OUT
        assert health["clock_gate"]["restored"] is True
        # three good probes, counted by this process, readmit it
        for _ in range(3):
            await asyncio.sleep(APART)
            await module.client.health()
        assert gates(app).state(MODULE) == "OK"
        await module.send(2)
        assert stored(database) == 2
    await module.close()


# -- what an operator sees, with no further request of the module (the gate-2 review) -------------


def _kept_refusal(database: MemoryRecordStore, state: str = OUT) -> ClockJudgement:
    kept = ClockJudgement(
        module_id=MODULE,
        state=state,  # type: ignore[arg-type]
        cause="kept by the hub before this one (the test)",
        tolerance_class="it-lan",
        since=utc_now() - timedelta(hours=1),
    )
    database.judgement_rows[MODULE] = to_row(kept, kept.since)
    return kept


async def test_before_the_read_a_module_shows_that_nothing_is_known(database, monkeypatch) -> None:
    """Item 4: while the hub has not read its judgements, a gate with nothing to keep is not
    known to be kept, and the CLI says no record of the module is taken until the read."""
    store = database.another_connection()
    store.unavailable = "the database does not answer (the test)"
    app, checks = _with_its_checks(monkeypatch, store)
    module = Module()
    async with running(app):
        await module.to(app)
        assert await module.register()
        await asyncio.sleep(APART)
        await module.client.health()
        gate = (await _adapter_health(app))["clock_gate"]
        assert (gate["kept"], gate["judgements_read"], gate["restored"]) == (None, False, False)
        said = _status(monkeypatch, await _adapter_health(app))
        assert (
            "Clock Judgement:  the hub takes none of this module's records until it has read "
            "its kept clock judgements"
        ) in said
        assert "not kept" not in said

        store.unavailable = None
        assert (await checks["record-store"]()).status.value == "ok"  # it answers: the read
        await keeping_done(app)
        gate = (await _adapter_health(app))["clock_gate"]  # told: no request of the module
        assert (gate["kept"], gate["judgements_read"]) == (True, True)
        assert "Clock Judgement" not in _status(monkeypatch, await _adapter_health(app))
    await module.close()


async def test_a_refusal_read_late_is_shown_with_no_further_request(database, monkeypatch) -> None:
    """Item 2: the store answers again, found by its health check; the read applies a kept
    refusal to a module in session that sends nothing. The registry is told at once."""
    _kept_refusal(database)
    store = database.another_connection()
    store.unavailable = "the database does not answer (the test)"
    app, checks = _with_its_checks(monkeypatch, store)
    module = Module()
    async with running(app):
        await module.to(app)
        assert await module.register()
        assert (await _adapter_health(app))["state"] != "DEGRADED"
        store.unavailable = None
        assert (await checks["record-store"]()).status.value == "ok"
        await keeping_done(app)
        health = await _adapter_health(app)
        assert (health["state"], health["clock_state"]) == ("DEGRADED", OUT)
        assert health["last_refusal"].startswith(f"{OUT}: kept by the hub before this one")
        gate = health["clock_gate"]
        assert (gate["restored"], gate["kept"], gate["judgements_read"]) == (True, True, True)
        said = _status(monkeypatch, health)
        assert f"Clock:            {OUT} since" in said
        assert "Clock Judgement:  from the hub's store at its start; kept" in said
    await module.close()


async def test_a_write_that_lands_is_shown_with_no_further_request(database, monkeypatch) -> None:
    """Item 2: a refusal entered while the store did not answer is shown not kept; when the
    store answers the write lands, and the registry is told without a request of the module."""
    store = database.another_connection()
    app, checks = _with_its_checks(monkeypatch, store)
    module = Module()
    async with running(app):
        await module.to(app)
        assert await module.register()
        store.unavailable = "the database stops answering (the test)"
        module.skew = timedelta(milliseconds=80)
        await module.until_refused(app)
        await keeping_done(app)
        gate = (await _adapter_health(app))["clock_gate"]
        assert (gate["state"], gate["kept"]) == (OUT, False)
        component = await checks["clock-judgements"]()
        assert component.status.value == "degraded" and MODULE in component.message
        store.unavailable = None
        assert (await checks["record-store"]()).status.value == "ok"
        await keeping_done(app)
        assert database.judgement_rows[MODULE][1] == OUT
        assert (await _adapter_health(app))["clock_gate"]["kept"] is True
        assert (await checks["clock-judgements"]()).status.value == "ok"
    await module.close()


async def test_a_kept_refusal_is_seen_before_its_module_registers(database, monkeypatch) -> None:
    """Item 3: a module refused by what the hub read at its start, which has not called this
    process: named on the hub's status and its component, and its health route answers for it.
    The adapters' list stays the registry's."""
    kept = _kept_refusal(database, UNREADABLE)
    app, checks = _with_its_checks(monkeypatch, database.another_connection())
    async with running(app):
        refused = (await _info(app))["clock_judgements"]["refused"]
        assert refused == {
            MODULE: {
                "state": UNREADABLE,
                "cause": kept.cause,
                "since": kept.since.isoformat(),
                "restored": True,
            }
        }
        component = await checks["clock-judgements"]()
        assert component.status.value == "ok"  # the keeping is fine: the module's own health
        assert f"refused for their clocks: {MODULE} ({UNREADABLE} since" in component.message
        health = await _adapter_health(app)
        assert (health["state"], health["clock_state"]) == ("DEGRADED", UNREADABLE)
        assert health["error_message"] == health["last_refusal"] == f"{UNREADABLE}: {kept.cause}"
        assert health["clock_gate"]["restored"] is True
        said = _status(monkeypatch, health)
        assert f"Clock:            {UNREADABLE} since" in said
        assert "from the hub's store at its start" in said
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
            assert MODULE not in [
                one["adapter_id"] for one in (await http.get("/v1/adapters")).json()
            ]
            assert (await http.get("/v1/adapters/forge-nobody/health")).status_code == 404
