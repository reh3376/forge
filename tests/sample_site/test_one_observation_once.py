"""One observation, stored once, in every sequence (FB-419, laws K-1 to K-3).

``docs/decisions/one-observation-stored-once.md``: the stored history of a signal is what
the machine did, not how often Forge looked at it. Here one signal's controller is played
through forge-ot's real registry, adapter and judge into the hub's real servicer, pipeline
and store, over every sequence of what can happen in planned running:

- ``c`` the value changes (between two values, so it also returns to an earlier one);
- ``q`` the quality changes and the device keeps its stamp (a server that loses its device
  and finds it again);
- ``S`` a planned stop and start of the hub with its module: an empty registry, a new
  session, and the signal reported once as it stands;
- ``u`` the hub's store cannot be reached for the next batch, which the module sends again.

After every sequence the store holds, for the signal and in the order they arrived, exactly
what the controller said and Forge saw, each once. Faults that are to be prevented (a hub
that stops unplanned, a controller clock that is set) are not played: FB-450.
"""

from __future__ import annotations

import asyncio
import itertools
import os
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from forge_core.clock_judgement import Reading
from forge_core.link.serialization import pydantic_to_proto
from forge_hub.admission import Admissions, SpecSource
from forge_hub.ingest.pipeline import IngestPipeline
from forge_hub.link.hub_ingest import HubIngestServicer
from forge_hub.storage.record_store import MemoryRecordStore, StoreUnavailableError
from forge_ot.adapter import OTModuleAdapter
from forge_ot.control import ControlDependencies
from forge_ot.opcua_client.types import QualityCode
from forge_ot.tag_engine.models import StandardTag
from forge_ot.tag_engine.registry import TagRegistry
from tests.admission_specs import agreement_for
from tests.contract_releases import releases_for_tests

PV, NAME = "SITE/LINE01/Machine01/State", "LINE01"
T = datetime(2026, 6, 1, 8, tzinfo=UTC)
AHEAD = timedelta(seconds=300)  # the controller's clock, ahead of Forge's
STEP = 5.0  # Forge's seconds between two actions
ACTIONS = "cqSu"
DEPTH = int(os.environ.get("FORGE_ONE_OBSERVATION_DEPTH", "6"))


def at(seconds: float) -> datetime:
    return T + timedelta(seconds=seconds)


class Line:
    """One controller with one signal, and Forge reading it: a hub with forge-ot, started and
    stopped over a store that outlives them."""

    def __init__(self) -> None:
        self.store = MemoryRecordStore()
        self.t = 0.0
        self.value, self.quality, self.stamp = 0, QualityCode.GOOD, at(0) + AHEAD
        self.said: list[tuple[datetime, Any, str]] = []  # what Forge saw the controller say
        self.unreachable_once = False
        self.out: list[Any] = []

    def _saw(self) -> None:
        self.said.append((self.stamp, self.value, self.quality.value))

    async def start(self) -> None:
        self.registry = TagRegistry()
        await self.registry.register(
            StandardTag(path=PV, opcua_node_id="ns=2;s=x", connection_name=NAME)
        )
        self.adapter = OTModuleAdapter(
            registry=self.registry,
            control=ControlDependencies(
                write_dispatcher=AsyncMock(),
                plc_client_factory=lambda spec: SimpleNamespace(name=spec.name),
            ),
        )
        connection = {
            "name": NAME,
            "endpoint": "opc.tcp://h:4840",
            "source_timestamp_origin": "device",
        }
        await self.adapter.configure(
            {
                "control_config": {
                    "site": "site01",
                    "mqtt": {"mode": "none"},
                    "connections": [connection],
                    "connection_poll_seconds": 0,
                }
            }
        )
        self.judge = self.adapter.control_runtime.connections.judge(NAME)
        self.adapter.send_records_to(self.out.append)
        # the hub on the specs it carries and the test run's copy of the tree's contract
        # release; the module presents its agreement as its SDK does (FB-164)
        self.hub = HubIngestServicer(
            IngestPipeline(fallback_sink=self.store),
            batch_size=100,
            admissions=Admissions(releases=releases_for_tests()),
        )
        registered = await self.hub.register(
            pydantic_to_proto(self.adapter.manifest),
            agreement=agreement_for(self.adapter.adapter_id, SpecSource()),
        )
        assert registered["accepted"], registered
        self.session = registered["session_id"]
        await self.hub.configure(self.adapter.adapter_id, self.session, {})
        assert (await self.hub.start(self.adapter.adapter_id, self.session))["success"]
        await self._reading()  # the first readings come before anything is subscribed
        first = not self.said
        await self._deliver()  # the subscription's first delivery: the signal as it stands
        if first:
            self._saw()

    async def stop(self) -> None:
        await self.adapter.stop()
        await self._send()
        await self.hub.stop(self.adapter.adapter_id, self.session)

    async def _reading(self) -> None:
        self.judge.observe(Reading(at(self.t), at(self.t) + AHEAD, at(self.t)))
        await self.adapter._release(NAME)

    async def _deliver(self) -> None:
        """The server hands the value to forge-ot; the registry says whether it changed."""
        self.t += 0.1
        changed = await self.registry.update_value(
            PV,
            self.value,
            self.quality,
            timestamp=at(self.t),
            source_timestamp=self.stamp,
            server_timestamp=self.stamp,
        )
        if changed:
            await self.adapter._on_tag_change(PV)
        self.t += 0.5
        await self._reading()  # a reading after it arrived: it is judged and released
        await self._send()

    async def _send(self) -> None:
        """The module's link: what waits goes up as one stream; a stream that is not taken
        is sent again, the same records."""
        batch, self.out[:] = list(self.out), []
        if not batch:
            return
        if self.unreachable_once:
            self.unreachable_once = False
            self.store.unavailable = "the database is down"
            with pytest.raises(StoreUnavailableError):
                await self._stream(batch)
            self.store.unavailable = None
        await self._stream(batch)

    async def _stream(self, batch: list[Any]) -> None:
        await self.hub.begin_ingest(self.session)
        for record in batch:
            await self.hub.receive_record(self.session, pydantic_to_proto(record))
        await self.hub.end_of_stream(self.session)

    async def act(self, action: str) -> None:
        self.t += STEP
        if action == "c":
            self.value, self.stamp = 1 - self.value, at(self.t) + AHEAD
            await self._deliver()
            self._saw()
        elif action == "q":
            good = self.quality is QualityCode.GOOD
            self.quality = QualityCode.BAD if good else QualityCode.GOOD  # the stamp is kept
            await self._deliver()
            self._saw()
        elif action == "S":
            await self.stop()
            await self.start()
        else:
            self.unreachable_once = True

    def held(self) -> list[tuple[datetime, Any, str]]:
        ordered = sorted(
            (r for r in self.store.records if r.source.tag_path == PV),
            key=lambda r: (r.timestamp.ingestion_time, r.timestamp.spoke_time),
        )
        return [
            (r.timestamp.source_time_as_sent, r.value.raw, r.value.quality.value) for r in ordered
        ]


async def faults(depth: int, *, store: type[MemoryRecordStore] | None = None) -> list[str]:
    found = []
    for steps in itertools.product(ACTIONS, repeat=depth):
        line = Line()
        if store is not None:
            line.store = store()
        await line.start()
        for action in steps:
            await line.act(action)
        await line.stop()
        if line.held() != line.said:
            found.append(
                f"{''.join(steps)!r}: the controller said {len(line.said)} things and the store "
                f"holds {len(line.held())}: said {[(v, q) for _, v, q in line.said]}, "
                f"held {[(v, q) for _, v, q in line.held()]}"
            )
    return found


def test_the_store_holds_what_the_machine_did_each_once_in_every_sequence() -> None:
    """Every sequence of ``DEPTH`` actions (6: 4,096; ``FORGE_ONE_OBSERVATION_DEPTH`` goes
    deeper)."""
    found = asyncio.run(faults(DEPTH))
    assert not found, f"{len(found)} sequences; the first: {found[0]}"


# ---- the check can fail: a store without the rule, and one that holds too much -----------


class StoresAgain(MemoryRecordStore):
    """The store as it was: a value read again at a start is a new record."""

    async def take(self, records: Any, firsts: Any) -> Any:
        return await self.write_batch(records)


class HoldsAnyEqual(MemoryRecordStore):
    """A shape the design dropped: a record is held when the store holds any record that says
    the same, not only when it is the first of its tag in a session and repeats the tag's
    last word. A return to an earlier statement under one stamp is then taken for a value
    read again, and lost."""

    async def take(self, records: Any, firsts: Any) -> Any:
        said = {
            (r.timestamp.source_time_as_sent, repr(r.value.raw), r.value.quality)
            for r in self.records
        }
        fresh = [
            r
            for r in records
            if (r.timestamp.source_time_as_sent, repr(r.value.raw), r.value.quality) not in said
        ]
        return await self.write_batch(fresh)


@pytest.mark.parametrize(
    ("store", "sequence", "what"),
    [
        (StoresAgain, "cS", "said 2 things and the store holds 3"),
        (HoldsAnyEqual, "qq", "said 3 things and the store holds 2"),
    ],
    ids=["a value read again is stored again", "a return under one stamp is lost"],
)
def test_the_check_catches_a_store_that_breaks_the_law(
    store: type[MemoryRecordStore], sequence: str, what: str
) -> None:
    found = asyncio.run(faults(2, store=store))
    assert any(one.startswith(f"'{sequence}'") and what in one for one in found), found
