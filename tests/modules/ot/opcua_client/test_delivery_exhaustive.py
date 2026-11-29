"""Every sequence, within a bound, of what can happen to a subscription's values (FB-329).

The promise of ``forge_ot.opcua_client.delivery``: a value handed to a delivery is never
lost in silence. It reaches the callback once, in the order it arrived, one at a time, or it
is counted as dropped with the reason.

This drives the real ``Delivery`` on a real event loop with a callback whose ending the test
decides, and after every step compares what the delivery did with ``Promise``, a statement
of the promise that shares no code with it. Five deliveries that break the promise must each
be caught. How to read a failure: ``.claude/skills/verify-ot-subscription-delivery``.
"""

from __future__ import annotations

import asyncio
import itertools
import os
from typing import TYPE_CHECKING

import pytest

from forge_ot.opcua_client.delivery import Delivery, DeliveryStats
from forge_ot.opcua_client.types import DataValue, QualityCode

if TYPE_CHECKING:
    from collections.abc import Iterator

LIMIT = 2  # values that may wait; small, so that a full queue is reached within the depth
STEPS = ("value", "ok", "fails", "end")
DEPTH = int(os.environ.get("FORGE_OT_DELIVERY_DEPTH", "9"))
SEQUENCES = {6: 141, 7: 322, 8: 849, 9: 1998, 10: 5237, 11: 12538}


class Promise:
    """What must be true after each step, written from the steps alone."""

    def __init__(self) -> None:
        self.waiting: list[int] = []
        self.in_callback: int | None = None
        self.ended = False
        self.called: list[int] = []  # the order the callback was called in
        self.delivered: list[int] = []
        self.failed: list[int] = []
        self.dropped_full: list[int] = []
        self.dropped_ended: list[int] = []
        self.handed = 0

    def can(self, step: str) -> bool:
        if step in ("ok", "fails"):
            return self.in_callback is not None
        if step == "end":
            return not self.ended
        return True

    def apply(self, step: str) -> None:
        if step == "value":
            self.handed += 1
            if self.ended:
                self.dropped_ended.append(self.handed)
                return
            if len(self.waiting) >= LIMIT:
                self.dropped_full.append(self.waiting.pop(0))
            self.waiting.append(self.handed)
        elif step == "ok":
            self.delivered.append(self.in_callback)
            self.in_callback = None
        elif step == "fails":
            self.failed.append(self.in_callback)
            self.in_callback = None
        elif step == "end":
            self.ended = True
            if self.in_callback is not None:
                self.dropped_ended.append(self.in_callback)
                self.in_callback = None
            self.dropped_ended += self.waiting
            self.waiting = []
        if not self.ended and self.in_callback is None and self.waiting:
            self.in_callback = self.waiting.pop(0)
            self.called.append(self.in_callback)


class World:
    """The real delivery, a callback that ends when the test says, and the loop they run on."""

    def __init__(self, loop: asyncio.AbstractEventLoop, delivery: type[Delivery]) -> None:
        self.loop = loop
        self.called: list[int] = []
        self.ended_ok: list[int] = []
        self.gates: dict[int, asyncio.Future] = {}
        self.stats = DeliveryStats()
        self.handed = 0
        asyncio.set_event_loop(loop)
        self.delivery = delivery(self._callback, self.stats, limit=LIMIT)
        self.task = loop.create_task(self.delivery.run())
        self.settle()

    async def _callback(self, node_id: str, value: DataValue) -> None:
        self.called.append(value.value)
        self.gates[value.value] = self.loop.create_future()
        await self.gates[value.value]
        self.ended_ok.append(value.value)

    def settle(self) -> None:
        async def turns() -> None:
            for _ in range(8):
                await asyncio.sleep(0)

        self.loop.run_until_complete(turns())

    def open_gate(self) -> asyncio.Future | None:
        return next((g for g in self.gates.values() if not g.done()), None)

    def step(self, step: str) -> None:
        gate = self.open_gate()
        if step == "value":
            self.handed += 1
            self.delivery.hand(
                "ns=2;s=Unit1.State", DataValue(value=self.handed, quality=QualityCode.GOOD)
            )
        elif step == "ok" and gate is not None:
            gate.set_result(None)
        elif step == "fails" and gate is not None:
            gate.set_exception(RuntimeError("the callback failed"))
        elif step == "end":  # as the client does: end the delivery, then cancel its task
            self.delivery.end()
            self.task.cancel()
        self.settle()

    def close(self) -> None:
        self.task.cancel()
        for gate in self.gates.values():
            gate.cancel()
        self.settle()


def difference(world: World, promise: Promise) -> str | None:
    s = world.stats
    in_callback = [v for v, g in world.gates.items() if not g.done()]
    if len(in_callback) > 1:
        return f"{len(in_callback)} values in the callback at once: {in_callback}"
    if world.called != promise.called:
        return f"the callback was called with {world.called}; promised {promise.called}"
    if world.ended_ok != promise.delivered:
        return f"the callback ended well for {world.ended_ok}; promised {promise.delivered}"
    got = {
        "handed": s.handed,
        "delivered": s.delivered,
        "failed": s.failed,
        "dropped_full": s.dropped_full,
        "dropped_ended": s.dropped_ended,
        "waiting": world.delivery.waiting,
    }
    want = {
        "handed": promise.handed,
        "delivered": len(promise.delivered),
        "failed": len(promise.failed),
        "dropped_full": len(promise.dropped_full),
        "dropped_ended": len(promise.dropped_ended),
        "waiting": len(promise.waiting),
    }
    if got != want:
        wrong = {k: (got[k], want[k]) for k in got if got[k] != want[k]}
        return "counted (got, promised): " + ", ".join(f"{k} {v}" for k, v in wrong.items())
    accounted = s.delivered + s.failed + s.dropped + world.delivery.waiting + len(in_callback)
    if accounted != s.handed:
        return f"{s.handed} values handed and {accounted} accounted for"
    if bool(s.failed) != bool(s.last_failure):
        return f"{s.failed} failures and the last cause is {s.last_failure!r}"
    return None


def sequences(depth: int) -> Iterator[tuple[str, ...]]:
    """Every sequence of steps of that length in which each step can happen."""
    for steps in itertools.product(STEPS, repeat=depth):
        promise = Promise()
        for step in steps:
            if not promise.can(step):
                break
            promise.apply(step)
        else:
            yield steps


def broken(
    steps: tuple[str, ...], delivery: type[Delivery], loop: asyncio.AbstractEventLoop
) -> str | None:
    world, promise = World(loop, delivery), Promise()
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
    asyncio.set_event_loop(None)
    made.close()


def test_every_sequence_keeps_the_promise(loop: asyncio.AbstractEventLoop) -> None:
    count = 0
    for steps in sequences(DEPTH):
        count += 1
        found = broken(steps, Delivery, loop)
        assert found is None, found
    assert count == SEQUENCES[DEPTH], (
        f"{count} sequences of {DEPTH} steps; {SEQUENCES[DEPTH]} were explored before. "
        "The steps or the promise changed: update SEQUENCES only after confirming the "
        "change was meant."
    )


# ---- deliveries that break the promise: each must be caught ---------------------------------


class NewestFirst(Delivery):
    def _next(self):
        return self._waiting.pop()


class DropsInSilence(Delivery):
    def _drop_for_room(self) -> None:
        self._waiting.popleft()


class DropsTheNewest(Delivery):
    def hand(self, node_id, value) -> None:
        if not self._ended and len(self._waiting) >= self._limit:
            self.stats.handed += 1
            self.stats.dropped_full += 1
            return
        super().hand(node_id, value)


class AFailureStopsDelivery(Delivery):
    async def _give(self, node_id, value) -> None:
        result = self._callback(node_id, value)
        await result
        self.stats.delivered += 1


class NeverWaitsForTheCallback(Delivery):
    """The fault FB-329 was: the callback is called and what it returns is never awaited."""

    async def _give(self, node_id, value) -> None:
        result = self._callback(node_id, value)
        result.close()
        self.stats.delivered += 1


class DeliversAfterTheEnd(Delivery):
    def end(self) -> None:
        self._wake.set()


BROKEN = (
    NewestFirst,
    DropsInSilence,
    DropsTheNewest,
    AFailureStopsDelivery,
    NeverWaitsForTheCallback,
    DeliversAfterTheEnd,
)


@pytest.mark.parametrize("delivery", BROKEN, ids=lambda d: d.__name__)
def test_a_delivery_that_breaks_the_promise_is_caught(
    delivery: type[Delivery], loop: asyncio.AbstractEventLoop
) -> None:
    for steps in sequences(min(DEPTH, 7)):
        found = broken(steps, delivery, loop)
        if found is not None:
            assert found.startswith("after ["), found
            return
    pytest.fail(f"{delivery.__name__} kept the promise on every sequence: the check cannot fail")
