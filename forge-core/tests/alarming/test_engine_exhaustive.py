"""The alarm engine against the proven state machine, over every sequence in a bound.

The promise (FB-335): for one condition (a tag and an alarm type) the engine holds one alarm at
most; that alarm is in the state the state machine gives for what happened to it, and returns
to the state the machine keeps for it while it is suppressed, shelved or out of service; and an
event is recorded exactly when the alarm changed. The engine turns samples of the condition
into the machine's events; it decides no state itself.

The promise about time (FB-330): a shelved alarm always has an end. No operation acts on an
alarm that is shelved past its end, on either clock: the time shown (the wall clock) or the
duration asked (the steady clock), whichever is first. A shelve is ended by time once, as the
machine's UNSHELVE, by the engine under its own name, and a wake-up that was set for an
earlier shelve ends nothing.

This drives the real ``AlarmEngine`` with samples, operator actions, time that passes, a wall
clock that is corrected, and the engine's own wake-up. After every step it compares the engine
with ``Promise``, which asks the real ``AlarmStateMachine`` (proved on its own by
``test_state_machine_exhaustive.py``) and shares no code with the engine. Twelve engines that
break the promise must each be caught, the faults FB-335 and FB-330 were among them. How to
read a failure: ``.claude/skills/verify-alarm-state-machine``.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest

from forge_core.alarming.engine import SERVICE, SHELVE_ENDED, AlarmEngine
from forge_core.alarming.models import (
    AlarmAction,
    AlarmConfig,
    AlarmInstance,
    AlarmState,
    AlarmType,
    ThresholdConfig,
)
from forge_core.alarming.state_machine import AlarmStateMachine, InvalidTransitionError

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Iterator

    from forge_core.alarming.models import AlarmEvent

TAG, KEY = "Unit1/Temperature", "Unit1/Temperature:HI"
OPERATOR = {
    "acknowledge": AlarmAction.ACKNOWLEDGE,
    "shelve": AlarmAction.SHELVE,
    "unshelve": AlarmAction.UNSHELVE,
    "suppress": AlarmAction.SUPPRESS,
    "disable": AlarmAction.DISABLE,
    "enable": AlarmAction.ENABLE,
    "reset": AlarmAction.RESET,
}
#: Every shelve in this check lasts an hour; time is counted in halves of it. A time step moves
#: the steady clock and the wall clock by so many halves: "back" and "forward" are a correction
#: of the wall clock alone.
SHELVE_MINUTES = 60
HALF = timedelta(minutes=SHELVE_MINUTES / 2)
TIME = {"half": (1, 1), "pass": (2, 2), "back": (0, -2), "forward": (0, 2)}
WAKE = "wake"  # the engine's own wake-up runs
STEADY_START, WALL_START = 1000.0, datetime(2026, 1, 1, tzinfo=UTC)

#: The steps each run takes. The order only decides which sequence is tried first.
ALPHABETS: dict[str, tuple[str, ...]] = {
    "every operator action": ("high", "low", *OPERATOR),
    "shelving and time": (
        "shelve",
        *TIME,
        WAKE,
        "unshelve",
        "low",
        "high",
        "acknowledge",
        "reset",
    ),
    "everything": ("high", "low", *OPERATOR, *TIME, WAKE),
}
DEPTHS = {"every operator action": 5, "shelving and time": 5, "everything": 4}
EXTRA = int(os.environ.get("FORGE_OT_ALARM_ENGINE_EXTRA_DEPTH", "0"))
SEQUENCES: dict[tuple[str, int], int] = {
    ("every operator action", 5): 4569,
    ("every operator action", 6): 36265,
    ("shelving and time", 5): 1906,
    ("shelving and time", 6): 15486,
    ("everything", 4): 707,
    ("everything", 5): 6779,
}
ACTIVE = (AlarmState.ACTIVE_UNACK, AlarmState.ACTIVE_ACK)
PUT_AWAY = (AlarmState.SUPPRESSED, AlarmState.SHELVED, AlarmState.OUT_OF_SERVICE)


class Promise:
    """What must be true after each step: the state machine's word, and nothing of the engine."""

    def __init__(self) -> None:
        self.machine = AlarmStateMachine()
        self.alarm: AlarmInstance | None = None
        self.events = 0
        self.ended_by_time = 0
        self.clock = 0  # the steady clock, in halves of a shelve
        self.wall = 0  # the wall clock, the same
        self.end: tuple[int, int] | None = None  # where each clock stands when the shelve is over

    def says_it_holds(self) -> bool:
        alarm = self.alarm
        if alarm is None:
            return False
        said = alarm._state_before_admin if alarm.state in PUT_AWAY else alarm.state
        return said in ACTIVE

    def can(self, step: str) -> bool:
        if step in TIME or step == WAKE:
            return self.end is not None  # time matters, and a wake-up is set, while a shelve stands
        return step == "high" or self.alarm is not None  # with no alarm only a high sample acts

    def apply(self, step: str) -> None:
        if step in TIME:  # time passing is not an operation: nothing looks at the alarm yet
            self.clock += TIME[step][0]
            self.wall += TIME[step][1]
            return
        self._end_a_shelve_whose_time_is_up()  # what every operation, and the wake-up, does first
        if step == WAKE:
            return
        if step == "high":
            if self.alarm is None:
                self.alarm = AlarmInstance()
            if not self.says_it_holds():
                self._ask(AlarmAction.TRIGGER)
        elif step == "low":
            if self.says_it_holds():
                self._ask(AlarmAction.CLEAR)
        elif self.alarm is not None and self._ask(OPERATOR[step]) and step == "shelve":
            self.end = (self.clock + 2, self.wall + 2)

    def _end_a_shelve_whose_time_is_up(self) -> None:
        if self.end is not None and (self.clock >= self.end[0] or self.wall >= self.end[1]):
            self._ask(AlarmAction.UNSHELVE)
            self.ended_by_time += 1

    def _ask(self, action: AlarmAction) -> bool:
        assert self.alarm is not None
        try:
            self.machine.transition(self.alarm, action)
        except InvalidTransitionError:
            return False
        self.events += 1
        if self.alarm.state is not AlarmState.SHELVED:
            self.end = None
        if self.alarm.state is AlarmState.NORMAL:
            self.alarm = None
        return True


class World:
    """The real engine with one configured alarm and two clocks the test moves, on one loop."""

    def __init__(self, loop: asyncio.AbstractEventLoop, engine: type[AlarmEngine]) -> None:
        self.loop = loop
        self.clock = 0
        self.wall = 0
        self.engine = engine(
            max_active_per_area=1000,
            clock=lambda: STEADY_START + HALF.total_seconds() * self.clock,
            wall_clock=lambda: WALL_START + HALF * self.wall,
        )
        config = AlarmConfig(
            tag_path=TAG, thresholds=[ThresholdConfig(AlarmType.HI, setpoint=10.0)]
        )
        loop.run_until_complete(self.engine.register_config(config))

    def step(self, step: str) -> None:
        e = self.engine
        if step in TIME:
            self.clock += TIME[step][0]
            self.wall += TIME[step][1]
            return
        if step == WAKE:
            self.loop.run_until_complete(e.end_due_shelves())
            return
        if step in ("high", "low"):
            self.loop.run_until_complete(e.process_tag_value(TAG, 12.0 if step == "high" else 5.0))
            return
        alarm_id = e._tag_alarm_index.get(KEY)
        if alarm_id is None:
            return
        act = {
            "acknowledge": lambda: e.acknowledge_alarm(alarm_id, operator="an operator"),
            "shelve": lambda: e.shelve_alarm(
                alarm_id, duration_minutes=SHELVE_MINUTES, reason="maintenance"
            ),
            "unshelve": lambda: e.unshelve_alarm(alarm_id),
            "suppress": lambda: e.suppress_alarm(alarm_id, reason="by design"),
            "disable": lambda: e.disable_alarm(alarm_id),
            "enable": lambda: e.enable_alarm(alarm_id),
            "reset": lambda: e.reset_alarm(alarm_id, operator="an operator"),
        }[step]
        self.loop.run_until_complete(act())

    def close(self) -> None:
        self.engine.close()


def _halves(end: tuple[float, datetime] | None) -> str:
    """An end as the halves of a shelve each clock stands at, for a readable difference."""
    if end is None:
        return "none"
    steady = (end[0] - STEADY_START) / HALF.total_seconds()
    return f"(steady clock {steady:g}, wall clock {(end[1] - WALL_START) / HALF:g})"


def difference(world: World, promise: Promise) -> str | None:
    engine = world.engine
    alarms = list(engine._instances.values())
    if len(alarms) > 1:
        return f"{len(alarms)} alarms for one condition: {[a.state.name for a in alarms]}"
    got = alarms[0] if alarms else None
    want = promise.alarm

    def told(alarm: AlarmInstance | None) -> str:
        if alarm is None:
            return "no alarm"
        kept = alarm._state_before_admin if alarm.state in PUT_AWAY else None
        return alarm.state.name + (f" (returns to {kept.name})" if kept else "")

    if told(got) != told(want):
        return f"the engine has {told(got)}; the state machine gives {told(want)}"
    indexed = engine._tag_alarm_index.get(KEY)
    if indexed != (got.alarm_id if got else None):
        return f"the index names {indexed!r}; the alarm is {got.alarm_id if got else None!r}"
    if len(engine._journal) != promise.events:
        return f"{len(engine._journal)} events recorded; the alarm changed {promise.events} time(s)"

    # A shelve: one exactly while the alarm is SHELVED, with the end it was given (FB-330).
    promised = (
        None
        if promise.end is None
        else (
            STEADY_START + HALF.total_seconds() * promise.end[0],
            WALL_START + HALF * promise.end[1],
        )
    )
    shelved = {a: (s.ends_at, s.until) for a, s in engine._shelves.items()}
    if shelved != ({} if promised is None or got is None else {got.alarm_id: promised}):
        ends = [_halves(end) for end in shelved.values()]
        return f"the engine's shelves end at {ends}; the promised end is {_halves(promised)}"
    if engine._next_end != promised:
        return (
            f"the engine waits for {_halves(engine._next_end)}; the next end is {_halves(promised)}"
        )
    by_time = sum(
        1 for event in engine._journal if (event.operator, event.detail) == (SERVICE, SHELVE_ENDED)
    )
    if by_time != promise.ended_by_time:
        return (
            f"{by_time} shelve(s) ended by time, by the engine's own name; "
            f"{promise.ended_by_time} had their time up"
        )
    return None


def sequences(steps: tuple[str, ...], depth: int) -> Iterator[tuple[str, ...]]:
    """Every sequence of that length, from those steps, in which each step can act."""

    def extend(prefix: tuple[str, ...]) -> Iterator[tuple[str, ...]]:
        if len(prefix) == depth:
            yield prefix
            return
        promise = Promise()
        for step in prefix:
            promise.apply(step)
        for step in steps:
            if promise.can(step):
                yield from extend((*prefix, step))

    yield from extend(())


def broken(
    steps: tuple[str, ...], engine: type[AlarmEngine], loop: asyncio.AbstractEventLoop
) -> str | None:
    world, promise = World(loop, engine), Promise()
    try:
        for n, step in enumerate(steps, start=1):
            world.step(step)
            promise.apply(step)
            found = difference(world, promise)
            if found is not None:
                return f"after [{', '.join(steps[:n])}]: {found}"
        return None
    finally:
        world.close()


@pytest.fixture
def loop() -> Iterator[asyncio.AbstractEventLoop]:
    made = asyncio.new_event_loop()
    yield made
    made.close()


@pytest.mark.parametrize("alphabet", ALPHABETS)
def test_every_sequence_keeps_the_promise(alphabet: str, loop: asyncio.AbstractEventLoop) -> None:
    depth = DEPTHS[alphabet] + EXTRA
    count = 0
    for steps in sequences(ALPHABETS[alphabet], depth):
        count += 1
        found = broken(steps, AlarmEngine, loop)
        assert found is None, found
    assert count == SEQUENCES.get((alphabet, depth)), (
        f"{count} sequences of {depth} steps of '{alphabet}'; "
        f"{SEQUENCES.get((alphabet, depth))} were explored before. The steps or the promise "
        "changed: update SEQUENCES only after confirming the change was meant."
    )


# ---- engines that break the promise: each must be caught --------------------------------------


class APutAwayAlarmGetsASecond(AlarmEngine):
    """The fault FB-335 was: a condition that returns while its alarm is put away is a new alarm."""

    def _existing(self, dedup_key: str) -> AlarmInstance | None:
        found = super()._existing(dedup_key)
        return None if found is not None and found.state in PUT_AWAY else found


class EverySampleIsAnEvent(AlarmEngine):
    """Forgets what a put-away alarm keeps: each sample is given to the machine as news."""

    @staticmethod
    def _holds(inst: AlarmInstance) -> bool:
        return inst.state in ACTIVE


class KeepsAnAlarmThatIsOver(AlarmEngine):
    def _remove_instance(self, inst: AlarmInstance) -> None:
        return None


class ClearsWithoutAsking(AlarmEngine):
    """Decides by itself that a condition which no longer holds ends the alarm."""

    async def _sample(self, inst: AlarmInstance, *, holds: bool):
        if not holds:
            super()._remove_instance(inst)
            return None
        return await super()._sample(inst, holds=holds)


class NeverEndsAShelve(AlarmEngine):
    """The fault FB-330 was: a shelve lasts until a person ends it."""

    async def _end_due_shelves(self) -> list[AlarmEvent]:
        return []


class EndsAShelveEarly(AlarmEngine):
    @staticmethod
    def _time_is_up(ends_at: float, until: datetime, clock: float, wall: datetime) -> bool:
        return clock >= ends_at - HALF.total_seconds() or wall >= until


class TrustsOnlyTheSteadyClock(AlarmEngine):
    """A shelve outlasts the time people were shown when the wall clock is corrected forward."""

    @staticmethod
    def _time_is_up(ends_at: float, until: datetime, clock: float, wall: datetime) -> bool:
        return clock >= ends_at


class TrustsOnlyTheWallClock(AlarmEngine):
    """A shelve outlasts the duration asked when the wall clock is corrected back."""

    @staticmethod
    def _time_is_up(ends_at: float, until: datetime, clock: float, wall: datetime) -> bool:
        return wall >= until


class AnOldWakeUpEndsALaterShelve(AlarmEngine):
    """A wake-up that names its alarm: the one set for an earlier shelve ends the next."""

    def __init__(self, **settings: Any) -> None:
        super().__init__(**settings)
        self._named: list[tuple[str, float]] = []

    async def _shelve(self, alarm_id: str, seconds: float, reason: str) -> bool:
        done = await super()._shelve(alarm_id, seconds, reason)
        if done:
            self._named.append((alarm_id, self._clock() + seconds))
        return done

    async def _end_due_shelves(self) -> list[AlarmEvent]:
        ended = await super()._end_due_shelves()
        for alarm_id, at in self._named:
            if self._clock() >= at and alarm_id in self._shelves:
                self._shelves[alarm_id] = replace(self._shelves[alarm_id], ends_at=self._clock())
                self._find_next_end()
                ended += await super()._end_due_shelves()
        return ended


class EndsAShelveWithoutAskingTheMachine(AlarmEngine):
    """Decides by itself that an alarm comes off the shelf active, whatever its condition did."""

    def _move(self, inst: AlarmInstance, action: AlarmAction):
        if action is AlarmAction.UNSHELVE:
            inst._state_before_admin = AlarmState.ACTIVE_UNACK
        return super()._move(inst, action)


class ARefusedShelveMovesTheEnd(AlarmEngine):
    async def _shelve(self, alarm_id: str, seconds: float, reason: str) -> bool:
        done = await super()._shelve(alarm_id, seconds, reason)
        if not done and alarm_id in self._shelves:
            self._shelves[alarm_id] = replace(
                self._shelves[alarm_id],
                ends_at=self._clock() + seconds,
                until=self._wall_clock() + timedelta(seconds=seconds),
            )
            self._find_next_end()
        return done


class ActsBeforeEndingWhatIsDue(AlarmEngine):
    """An operation that arrives after the end still meets a shelved alarm."""

    @contextlib.asynccontextmanager
    async def _turn(self) -> AsyncIterator[list[AlarmEvent]]:
        async with self._lock:
            try:
                yield []
                await self._end_due_shelves()
            finally:
                self._set_wakeup()


BROKEN: tuple[tuple[type[AlarmEngine], str], ...] = (
    (APutAwayAlarmGetsASecond, "every operator action"),
    (EverySampleIsAnEvent, "every operator action"),
    (KeepsAnAlarmThatIsOver, "every operator action"),
    (ClearsWithoutAsking, "every operator action"),
    (NeverEndsAShelve, "shelving and time"),
    (EndsAShelveEarly, "shelving and time"),
    (TrustsOnlyTheSteadyClock, "shelving and time"),
    (TrustsOnlyTheWallClock, "shelving and time"),
    (AnOldWakeUpEndsALaterShelve, "shelving and time"),
    (EndsAShelveWithoutAskingTheMachine, "shelving and time"),
    (ARefusedShelveMovesTheEnd, "shelving and time"),
    (ActsBeforeEndingWhatIsDue, "shelving and time"),
)


@pytest.mark.parametrize(
    ("engine", "alphabet"), BROKEN, ids=lambda value: getattr(value, "__name__", "")
)
def test_an_engine_that_breaks_the_promise_is_caught(
    engine: type[AlarmEngine], alphabet: str, loop: asyncio.AbstractEventLoop
) -> None:
    for steps in sequences(ALPHABETS[alphabet], DEPTHS[alphabet]):
        found = broken(steps, engine, loop)
        if found is not None:
            assert found.startswith("after ["), found
            return
    pytest.fail(f"{engine.__name__} kept the promise on every sequence: the check cannot fail")
