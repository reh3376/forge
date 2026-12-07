"""The waiting room's laws, against every sequence in a bound (FB-389 part 2).

A value a controller's clock stamped waits in forge-ot's adapter for a reading of that clock
taken after it arrived (``docs/decisions/ordering-events-across-clocks.md`` §5). The room is
where a value could be lost, reordered or judged too soon, so its laws are held here on the
adapter's real code, its connection manager and the real judge:

- **W-1** (L-6, O-6): no value is lost for its clock's sake. Every value with a stamp is
  delivered once, or still waits for a reading after it; a value with no stamp is refused at
  once and counted (FB-088), never held.
- **W-2**: the values of one connection are delivered in the order they arrived.
- **W-3** (L-3's waiting half, on the wiring): a record marked reliable was judged after a
  reading of its clock taken after the value arrived. A value let go before such a reading
  (a full room, a clock become unreadable) is marked not reliable.
- **W-4**: once a reading is taken after every arrival, or the module stops, nothing waits.
- **W-5** (L-2, on the wiring): each record's true time lies within its stored time plus or
  minus its margin.

Every sequence of ``DEPTH`` steps over four actions: a value with a stamp arrives, a value
with none arrives, the clock is read, a reading brings no time (three in a row make the clock
unreadable, which releases what waits; three readings bring it back). The room holds two, so
a third value fills it. Each sequence starts with a reading, as the first readings before a
subscription make sure of (FB-412), and ends with one. ``FORGE_WAITING_ROOM_DEPTH`` goes
deeper (7: 16,384 sequences, about a minute).
"""

from __future__ import annotations

import asyncio
import itertools
import os
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from forge_core.clock_judgement import Reading
from forge_ot import adapter as adapter_module
from forge_ot.adapter import OTModuleAdapter
from forge_ot.control import ControlDependencies
from forge_ot.tag_engine.models import StandardTag
from forge_ot.tag_engine.registry import TagRegistry

PV = "WH/WHK01/Cooker01/TIT_2010/PV"
NAME = "WHK01"
T = datetime(2026, 6, 1, 8, tzinfo=UTC)
AHEAD = timedelta(seconds=300)
STEP = 0.25  # Forge's seconds between two actions
ACTIONS = "vbrm"  # a value with a stamp, one with none, a reading, a reading with no time
DEPTH = int(os.environ.get("FORGE_WAITING_ROOM_DEPTH", "6"))


def at(seconds: float) -> datetime:
    return T + timedelta(seconds=seconds)


class Played:
    """What one sequence did, for the laws to be checked against."""

    def __init__(self) -> None:
        self.arrived: dict[float, float] = {}  # value -> Forge's time it arrived
        self.stampless: list[float] = []
        self.delivered: list[tuple[float, float | None, object]] = []  # value, last reading, rec
        self.refused_without_stamp = 0
        self.waiting_at_end = 0


async def play(
    sequence: str, kind: type[OTModuleAdapter] = OTModuleAdapter, *, end: str = "r"
) -> Played:
    registry = TagRegistry()
    await registry.register(StandardTag(path=PV, opcua_node_id="ns=2;s=x", connection_name=NAME))
    adapter = kind(
        registry=registry,
        control=ControlDependencies(
            write_dispatcher=AsyncMock(),
            plc_client_factory=lambda spec: SimpleNamespace(name=spec.name),
        ),
    )
    connection = {"name": NAME, "endpoint": "opc.tcp://h:4840", "source_timestamp_origin": "device"}
    await adapter.configure(
        {
            "control_config": {
                "site": "site01",
                "mqtt": {"mode": "none"},
                "connections": [connection],
                "connection_poll_seconds": 0,
            }
        }
    )
    judge = adapter.control_runtime.connections.judge(NAME)
    played = Played()
    last_reading: list[float | None] = [None]

    def take(record) -> None:
        played.delivered.append((record.value.raw, last_reading[0], record))

    adapter.send_records_to(take)

    async def after(before) -> None:  # as the connection manager does after each reading
        await adapter._release(NAME)
        if judge.condition is not before:
            cause = judge.describe()["cause"]
            await adapter._on_clock_state(NAME, before, judge.condition, cause)

    async def read(t: float) -> None:
        before = judge.condition
        judge.observe(Reading(at(t), at(t) + AHEAD, at(t)))
        last_reading[0] = t
        await after(before)

    async def miss(t: float) -> None:
        before = judge.condition
        judge.missed("the server answered without a time", at(t))
        await after(before)

    t, n = 0.0, 0
    await read(t)
    for action in sequence + ("r" if end == "r" else ""):
        t += STEP
        if action in "vb":
            n += 1
            value = float(n)
            stamp = at(t - 0.1) + AHEAD if action == "v" else None
            if stamp is None:
                played.stampless.append(value)
            else:
                played.arrived[value] = t
            await registry.update_value(
                PV, value, timestamp=at(t), source_timestamp=stamp, server_timestamp=stamp
            )
            await adapter._on_tag_change(PV)
        elif action == "r":
            await read(t)
        else:
            await miss(t)
    if end == "s":
        await adapter.stop()  # the module stops: what waits goes, marked
    played.refused_without_stamp = (await adapter.health()).refusals.get("source_stamp_missing", 0)
    played.waiting_at_end = len(adapter._waiting.get(NAME, ()))
    return played


def broken_laws(sequence: str, played: Played) -> list[str]:
    found = []
    values = [value for value, _, _ in played.delivered]
    if sorted(values) != sorted(played.arrived) or len(set(values)) != len(values):
        lost = sorted(set(played.arrived) - set(values))
        found.append(f"W-1: delivered {values}, offered {sorted(played.arrived)}, lost {lost}")
    if played.refused_without_stamp != len(played.stampless):
        found.append(
            f"W-1: {len(played.stampless)} values came with no stamp and "
            f"{played.refused_without_stamp} were refused"
        )
    if values != sorted(values):
        found.append(f"W-2: delivered in the order {values}")
    for value, last_reading, record in played.delivered:
        arrived = played.arrived.get(value)
        read_after = arrived is not None and last_reading is not None and last_reading > arrived
        if record.timestamp.time_quality.synchronized and not read_after:
            found.append(f"W-3: value {value} marked reliable with no reading after it arrived")
        made = at(arrived - 0.1) if arrived is not None else None
        if made is not None:
            missed = abs((record.timestamp.source_time - made).total_seconds())
            if missed > record.timestamp.source_uncertainty_seconds + 1e-9:
                found.append(f"W-5: value {value} stored {missed:.6f} s from when it was made")
    if played.waiting_at_end:
        found.append(f"W-4: {played.waiting_at_end} values still wait at the end")
    return found


async def counterexamples(kind: type[OTModuleAdapter], depth: int, *, first: bool) -> list[str]:
    found = []
    for steps in itertools.product(ACTIONS, repeat=depth):
        for end in "rs":  # a last reading, or the module stopping
            sequence = "".join(steps)
            broken = broken_laws(sequence, await play(sequence, kind, end=end))
            if broken:
                found.append(f"{sequence + end!r}: {broken[0]}")
                if first:
                    return found
    return found


@pytest.fixture(autouse=True)
def a_small_room(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(adapter_module, "WAITING_LIMIT", 2)


def test_the_waiting_room_keeps_its_laws_in_every_sequence() -> None:
    found = asyncio.run(counterexamples(OTModuleAdapter, DEPTH, first=False))
    assert not found, f"{len(found)} sequences break a law; the first: {found[0]}"


# ---- the check can fail: each broken room must be caught ---------------------------------


class StamplessValuesWait(OTModuleAdapter):
    """The first wiring: a value with no stamp waited, and held back every value behind it."""

    def _snapshot(self, tag, tag_value):
        clock = self._clock_for(tag)
        if clock is None or clock.origin == "forge":
            return None
        return adapter_module._Waiting(
            tag.path, clock.connection, tag, tag_value.model_copy(), None, clock
        )


class AFullRoomDrops(OTModuleAdapter):
    async def _release_one(self, room, cause):
        room.popleft()


class ReleasesNewestFirst(OTModuleAdapter):
    """The real release, but from the newest end of the room. It differs from the real one
    in the order alone: a value let go early still says why (FB-420)."""

    async def _release(self, connection, *, without_next=None):
        room = self._waiting.get(connection)
        while room:
            judgement = self._judge(room[-1], without_next=without_next)
            if judgement is None:
                return
            await self._deliver(room.pop(), judgement, released=without_next)


class JudgesAtOnce(OTModuleAdapter):
    """Shape B of the record: a value judged as it arrives, from what is known then."""

    def _judge(self, waiting, *, without_next=None, count=True):
        judge = self.control_runtime.connections.judge(waiting.connection)
        stamp = waiting.value.source_timestamp
        if stamp is None:
            return None
        found = judge.judge_without_next(stamp, waiting.value.timestamp, "at once")
        return replace(found, reliable=True, cause=None) if found is not None else None


@pytest.mark.parametrize(
    ("kind", "law"),
    [
        (StamplessValuesWait, "W-1"),
        (AFullRoomDrops, "W-1"),
        (ReleasesNewestFirst, "W-2"),
        (JudgesAtOnce, "W-3"),
    ],
    ids=["stampless values wait", "a full room drops", "newest first", "judged at once"],
)
def test_the_check_catches_a_broken_room(kind: type[OTModuleAdapter], law: str) -> None:
    found = asyncio.run(counterexamples(kind, 5, first=True))
    assert found, f"{kind.__name__} was not caught"
    assert law in found[0], found[0]
