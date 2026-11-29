"""The alarm engine against the proven state machine, over every sequence in a bound (FB-335).

The promise: for one condition (a tag and an alarm type) the engine holds one alarm at most;
that alarm is in the state the state machine gives for what happened to it, and returns to
the state the machine keeps for it while it is suppressed, shelved or out of service; and an
event is recorded exactly when the alarm changed. The engine turns samples of the condition
into the machine's events; it decides no state itself.

This drives the real ``AlarmEngine`` with samples and operator actions and, after every step,
compares it with ``Promise``, which asks the real ``AlarmStateMachine`` (proved on its own by
``test_state_machine_exhaustive.py``) and shares no code with the engine. Four engines that
break the promise must each be caught, the fault FB-335 was among them. How to read a
failure: ``.claude/skills/verify-ot-alarm-state-machine``.
"""

from __future__ import annotations

import asyncio
import itertools
import os
from typing import TYPE_CHECKING

import pytest

from forge_ot.alarming.engine import AlarmEngine
from forge_ot.alarming.models import (
    AlarmAction,
    AlarmConfig,
    AlarmInstance,
    AlarmState,
    AlarmType,
    ThresholdConfig,
)
from forge_ot.alarming.state_machine import AlarmStateMachine, InvalidTransitionError

if TYPE_CHECKING:
    from collections.abc import Iterator

TAG, KEY = "Unit1/Temperature", "Unit1/Temperature:HI"
SAMPLES = ("high", "low")  # the condition holds, or it does not
OPERATOR = {
    "acknowledge": AlarmAction.ACKNOWLEDGE,
    "shelve": AlarmAction.SHELVE,
    "unshelve": AlarmAction.UNSHELVE,
    "suppress": AlarmAction.SUPPRESS,
    "disable": AlarmAction.DISABLE,
    "enable": AlarmAction.ENABLE,
    "reset": AlarmAction.RESET,
}
STEPS = (*SAMPLES, *OPERATOR)
DEPTH = int(os.environ.get("FORGE_OT_ALARM_ENGINE_DEPTH", "5"))
SEQUENCES = {4: 577, 5: 4569, 6: 36265, 7: 288105}
ACTIVE = (AlarmState.ACTIVE_UNACK, AlarmState.ACTIVE_ACK)
PUT_AWAY = (AlarmState.SUPPRESSED, AlarmState.SHELVED, AlarmState.OUT_OF_SERVICE)


class Promise:
    """What must be true after each step: the state machine's word, and nothing of the engine."""

    def __init__(self) -> None:
        self.machine = AlarmStateMachine()
        self.alarm: AlarmInstance | None = None
        self.events = 0

    def says_it_holds(self) -> bool:
        alarm = self.alarm
        if alarm is None:
            return False
        said = alarm._state_before_admin if alarm.state in PUT_AWAY else alarm.state
        return said in ACTIVE

    def can(self, step: str) -> bool:
        return step == "high" or self.alarm is not None  # with no alarm only a high sample acts

    def apply(self, step: str) -> None:
        if step == "high":
            if self.alarm is None:
                self.alarm = AlarmInstance()
            if not self.says_it_holds():
                self._ask(AlarmAction.TRIGGER)
        elif step == "low":
            if self.says_it_holds():
                self._ask(AlarmAction.CLEAR)
        elif self.alarm is not None:
            self._ask(OPERATOR[step])

    def _ask(self, action: AlarmAction) -> None:
        assert self.alarm is not None
        try:
            self.machine.transition(self.alarm, action)
        except InvalidTransitionError:
            return
        self.events += 1
        if self.alarm.state is AlarmState.NORMAL:
            self.alarm = None


class World:
    """The real engine with one configured alarm, driven on one event loop."""

    def __init__(self, loop: asyncio.AbstractEventLoop, engine: type[AlarmEngine]) -> None:
        self.loop = loop
        self.engine = engine(max_active_per_area=1000)
        config = AlarmConfig(
            tag_path=TAG, thresholds=[ThresholdConfig(AlarmType.HI, setpoint=10.0)]
        )
        loop.run_until_complete(self.engine.register_config(config))

    def step(self, step: str) -> None:
        e = self.engine
        if step in SAMPLES:
            self.loop.run_until_complete(e.process_tag_value(TAG, 12.0 if step == "high" else 5.0))
            return
        alarm_id = e._tag_alarm_index.get(KEY)
        if alarm_id is None:
            return
        act = {
            "acknowledge": lambda: e.acknowledge_alarm(alarm_id, operator="an operator"),
            "shelve": lambda: e.shelve_alarm(alarm_id, reason="maintenance"),
            "unshelve": lambda: e.unshelve_alarm(alarm_id),
            "suppress": lambda: e.suppress_alarm(alarm_id, reason="by design"),
            "disable": lambda: e.disable_alarm(alarm_id),
            "enable": lambda: e.enable_alarm(alarm_id),
            "reset": lambda: e.reset_alarm(alarm_id, operator="an operator"),
        }[step]
        self.loop.run_until_complete(act())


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
    return None


def sequences(depth: int) -> Iterator[tuple[str, ...]]:
    """Every sequence of steps of that length in which each step can act."""
    for steps in itertools.product(STEPS, repeat=depth):
        promise = Promise()
        for step in steps:
            if not promise.can(step):
                break
            promise.apply(step)
        else:
            yield steps


def broken(
    steps: tuple[str, ...], engine: type[AlarmEngine], loop: asyncio.AbstractEventLoop
) -> str | None:
    world, promise = World(loop, engine), Promise()
    for n, step in enumerate(steps, start=1):
        world.step(step)
        promise.apply(step)
        found = difference(world, promise)
        if found is not None:
            return f"after [{', '.join(steps[:n])}]: {found}"
    return None


@pytest.fixture
def loop() -> Iterator[asyncio.AbstractEventLoop]:
    made = asyncio.new_event_loop()
    yield made
    made.close()


def test_every_sequence_keeps_the_promise(loop: asyncio.AbstractEventLoop) -> None:
    count = 0
    for steps in sequences(DEPTH):
        count += 1
        found = broken(steps, AlarmEngine, loop)
        assert found is None, found
    assert count == SEQUENCES[DEPTH], (
        f"{count} sequences of {DEPTH} steps; {SEQUENCES[DEPTH]} were explored before. "
        "The steps or the promise changed: update SEQUENCES only after confirming the "
        "change was meant."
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


BROKEN = (
    APutAwayAlarmGetsASecond,
    EverySampleIsAnEvent,
    KeepsAnAlarmThatIsOver,
    ClearsWithoutAsking,
)


@pytest.mark.parametrize("engine", BROKEN, ids=lambda e: e.__name__)
def test_an_engine_that_breaks_the_promise_is_caught(
    engine: type[AlarmEngine], loop: asyncio.AbstractEventLoop
) -> None:
    for steps in sequences(min(DEPTH, 5)):
        found = broken(steps, engine, loop)
        if found is not None:
            assert found.startswith("after ["), found
            return
    pytest.fail(f"{engine.__name__} kept the promise on every sequence: the check cannot fail")
