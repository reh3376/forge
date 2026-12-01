"""A module's link to its hub against its promise, over every sequence in a bound (FB-373).

The promise: a record offered to the link is delivered to the hub, is still waiting, or is
counted as dropped; it is never lost in silence. What is delivered is delivered in the order
it was offered. A batch the hub did not take waits again ahead of what came after it, and a
full outbox drops its oldest record and counts it. That holds whatever way the hub fails to
take a batch: it cannot be reached, it no longer knows the session, or it refuses the
module's clock; and it holds when the link is stopped with a batch at the hub.

This drives the real ``ModuleLink`` on a real event loop with a hub the test answers for:
each batch the link sends waits until the test says what the hub did with it. After every
step the link is compared with ``Promise``, which states what must be true and shares no code
with the link. Nine links that break the promise must each be caught. How to read a failure:
``.claude/skills/verify-module-link``.
"""

from __future__ import annotations

import asyncio
import os
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest

from forge_core.clock import REFUSAL_CAUSE_HEADER, ClockRefusedError
from forge_core.link.module_link import ModuleLink

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Iterator

BATCH, LIMIT = 2, 3  # small, so a full outbox and a second batch are reached in a few steps
#: A record is offered. The hub takes the batch being sent. Or it does not: it cannot be
#: reached (fail), it no longer knows the session (forget), it refuses the clock (refuse).
NOT_TAKEN = ("fail", "forget", "refuse")
STEPS = ("offer", "take", *NOT_TAKEN)
DEPTH = int(os.environ.get("FORGE_MODULE_LINK_DEPTH", "6"))
SEQUENCES = {6: 1813, 7: 8101, 8: 36489, 9: 165469}


class Promise:
    """What must be true after each step, from the steps alone."""

    def __init__(self) -> None:
        self.offered = 0
        self.waiting: list[int] = []
        self.at_the_hub: list[int] = []  # the batch being sent now
        self.delivered: list[int] = []
        self.dropped = 0
        self.batches = 0
        self.failures = 0
        self.registrations = 1

    def can(self, step: str) -> bool:
        return step == "offer" or bool(self.at_the_hub)

    def apply(self, step: str) -> None:
        if step == "offer":
            self.offered += 1
            self.waiting.append(self.offered)
        elif step == "take":
            self.delivered += self.at_the_hub
            self.batches += 1
            self.at_the_hub = []
        else:  # not taken, for whatever reason: it waits again, ahead of what came after it
            self.waiting = self.at_the_hub + self.waiting
            self.at_the_hub = []
            self.failures += 1
            if step == "forget":  # the module registers again; this hub refuses it once first
                self.failures += 1
                self.registrations += 1
        self._make_room()
        if not self.at_the_hub and self.waiting:  # the link sends whenever it can
            self.at_the_hub, self.waiting = self.waiting[:BATCH], self.waiting[BATCH:]

    def stop(self) -> None:
        """The link is stopped: the batch at the hub was not taken, and nothing more is sent."""
        self.waiting = self.at_the_hub + self.waiting
        self.at_the_hub = []
        self._make_room()

    def _make_room(self) -> None:
        while len(self.waiting) > LIMIT:  # a full outbox drops its oldest, and counts it
            self.waiting.pop(0)
            self.dropped += 1


class HubRefusedError(Exception):
    """A call the hub refused, the cause in the call's trailer as the transport gives it."""

    def __init__(self, cause: str) -> None:
        super().__init__(f"refused: {cause}")
        self._cause = cause

    def trailing_metadata(self) -> tuple[tuple[str, str], ...]:
        return ((REFUSAL_CAUSE_HEADER, self._cause),)


class Hub:
    """The module's client, answered by the test: every batch waits for the test's word."""

    def __init__(self) -> None:
        self.at_the_hub: list[int] | None = None
        self.delivered: list[int] = []
        self.sessions = 0
        self._refuse_the_next_register = False
        self._answer: asyncio.Future[str] | None = None

    async def register(self, manifest: Any) -> str:
        if self._refuse_the_next_register:
            self._refuse_the_next_register = False
            raise RuntimeError("Registration rejected: the hub is not ready for it yet")
        self.sessions += 1
        return f"session-{self.sessions}"

    async def configure(self, params: dict[str, str]) -> None:
        return None

    async def start(self) -> None:
        return None

    async def health(self) -> dict[str, Any]:
        return {}

    async def stop(self, graceful: bool = True) -> int:
        return 0

    async def stream_records(self, records: AsyncIterator[int]) -> int:
        batch = [record async for record in records]
        self.at_the_hub = batch
        self._answer = asyncio.get_running_loop().create_future()
        try:
            answer = await self._answer
        finally:
            self.at_the_hub = None
        if answer == "fail":
            raise ConnectionError("the hub did not answer")
        if answer == "forget":
            self._refuse_the_next_register = True
            raise HubRefusedError("SESSION_UNKNOWN")
        if answer == "refuse":
            raise ClockRefusedError("Ingest refused", cause="CLOCK_OUT_OF_TOLERANCE")
        self.delivered += batch
        return len(batch)

    def answer(self, step: str) -> None:
        assert self._answer is not None and not self._answer.done()
        self._answer.set_result(step)


async def _settle() -> None:
    for _ in range(16):
        await asyncio.sleep(0)


async def _at_once(_: float) -> None:
    await asyncio.sleep(0)


def difference(link: ModuleLink, hub: Hub, promise: Promise) -> str | None:
    status = link.status()
    if (hub.at_the_hub or []) != promise.at_the_hub:
        return f"the hub is being sent {hub.at_the_hub or []}; promised {promise.at_the_hub}"
    if hub.delivered != promise.delivered:
        return f"the hub took {hub.delivered}; promised {promise.delivered}"
    counted = {
        "offered": (status["offered"], promise.offered),
        "sent": (status["sent"], len(promise.delivered)),
        "waiting": (status["waiting"], len(promise.waiting) + len(promise.at_the_hub)),
        "sending": (status["sending"], len(promise.at_the_hub)),
        "dropped_full": (status["dropped_full"], promise.dropped),
        "batches": (status["batches"], promise.batches),
        "failures": (status["failures"], promise.failures),
        "registrations": (status["registrations"], promise.registrations),
    }
    wrong = {name: pair for name, pair in counted.items() if pair[0] != pair[1]}
    if wrong:
        return f"counted (got, promised): {wrong}"
    return _unaccounted(status)


def _unaccounted(status: dict[str, Any]) -> str | None:
    accounted = status["sent"] + status["waiting"] + status["dropped_full"]
    if accounted != status["offered"]:
        return f"{status['offered']} records offered and {accounted} accounted for"
    return None


def sequences(depth: int) -> Iterator[tuple[str, ...]]:
    """Every sequence of that length in which each step can act."""

    def extend(prefix: tuple[str, ...]) -> Iterator[tuple[str, ...]]:
        if len(prefix) == depth:
            yield prefix
            return
        promise = Promise()
        for step in prefix:
            promise.apply(step)
        for step in STEPS:
            if promise.can(step):
                yield from extend((*prefix, step))

    yield from extend(())


async def broken(steps: tuple[str, ...], link_class: type[ModuleLink]) -> str | None:
    hub, promise = Hub(), Promise()
    link = link_class(
        manifest=SimpleNamespace(adapter_id="a-module"),  # this hub reads no more of it
        channel=None,
        outbox_limit=LIMIT,
        batch_size=BATCH,
        keepalive_seconds=3600,
        call_seconds=3600,
        client=lambda: hub,
        pause=_at_once,
    )
    sending = asyncio.create_task(link.run())
    told = "before any step"
    try:
        await _settle()
        offered = 0
        for n, step in enumerate(steps, start=1):
            if step == "offer":
                offered += 1
                link.offer(offered)
            else:
                hub.answer(step)
            await _settle()
            promise.apply(step)
            told = f"after [{', '.join(steps[:n])}]"
            found = difference(link, hub, promise)
            if found is not None:
                return f"{told}: {found}"
    finally:
        sending.cancel()
        await asyncio.gather(sending, return_exceptions=True)
    # Stopped with a batch at the hub: it waits again by the same rule, and nothing is lost.
    promise.stop()
    status = link.status()
    got = (status["sending"], status["waiting"], status["dropped_full"])
    promised = (0, len(promise.waiting), promise.dropped)
    if got != promised:
        return f"{told}, then stopped: (in flight, waiting, dropped) is {got}; promised {promised}"
    found = _unaccounted(status)
    return f"{told}, then stopped: {found}" if found else None


def test_every_sequence_keeps_the_promise() -> None:
    async def every() -> int:
        count = 0
        for steps in sequences(DEPTH):
            count += 1
            found = await broken(steps, ModuleLink)
            assert found is None, found
        return count

    count = asyncio.run(every())
    assert count == SEQUENCES.get(DEPTH), (
        f"{count} sequences of {DEPTH} steps; {SEQUENCES.get(DEPTH)} were explored before. The "
        "steps or the promise changed: update SEQUENCES only after confirming the change was meant."
    )


# ---- links that break the promise: each must be caught ------------------------------------------


class LosesABatchTheHubDidNotTake(ModuleLink):
    def _put_back(self) -> None:
        self._in_flight.clear()


class PutsAFailedBatchBehindWhatWaits(ModuleLink):
    def _put_back(self) -> None:
        self._waiting.extend(self._in_flight)
        self._in_flight.clear()
        self._make_room()
        self._work.set()


class DropsTheNewest(ModuleLink):
    def _make_room(self) -> None:
        while len(self._waiting) > self._limit:
            self._waiting.pop()
            self.counts.dropped_full += 1


class DropsWithoutCounting(ModuleLink):
    def _make_room(self) -> None:
        while len(self._waiting) > self._limit:
            self._waiting.popleft()


class CountsABatchBeforeTheHubTookIt(ModuleLink):
    def _take(self) -> list[Any]:
        batch = super()._take()
        self.counts.sent += len(batch)
        return batch

    def _delivered(self, batch: list[Any]) -> None:
        super()._delivered(batch)
        self.counts.sent -= len(batch)


class SendsAgainWhatTheHubTook(ModuleLink):
    def _delivered(self, batch: list[Any]) -> None:
        kept = list(self._in_flight)
        super()._delivered(batch)
        self._waiting.extendleft(reversed(kept[:1]))
        self._work.set()


class ANewSessionDropsARecord(ModuleLink):
    """Registering again, it lets go of a record that waited, and counts nothing."""

    async def _have_a_session(self) -> None:
        before = self.counts.registrations
        await super()._have_a_session()
        if before and self.counts.registrations > before and self._waiting:
            self._waiting.popleft()


class ASecondClockRefusalEmptiesTheOutbox(ModuleLink):
    refused_in_a_row = 0

    def _failed(self, error: Exception) -> None:
        clock = isinstance(error, ClockRefusedError)
        self.refused_in_a_row = self.refused_in_a_row + 1 if clock else 0
        super()._failed(error)
        if self.refused_in_a_row >= 2:
            self._waiting.clear()


class LosesTheBatchAtTheHubWhenItIsStopped(ModuleLink):
    async def run(self) -> None:
        try:
            await super().run()
        except asyncio.CancelledError:
            for _ in range(min(self._batch_size, len(self._waiting))):
                self._waiting.popleft()
            raise


BROKEN = (
    LosesABatchTheHubDidNotTake,
    PutsAFailedBatchBehindWhatWaits,
    DropsTheNewest,
    DropsWithoutCounting,
    CountsABatchBeforeTheHubTookIt,
    SendsAgainWhatTheHubTook,
    ANewSessionDropsARecord,
    ASecondClockRefusalEmptiesTheOutbox,
    LosesTheBatchAtTheHubWhenItIsStopped,
)


@pytest.mark.parametrize("link", BROKEN, ids=lambda link: link.__name__)
def test_a_link_that_breaks_the_promise_is_caught(link: type[ModuleLink]) -> None:
    async def first() -> str | None:
        for steps in sequences(7):  # each is met within its first few dozen sequences
            found = await broken(steps, link)
            if found is not None:
                return found
        return None

    found = asyncio.run(first())
    assert found is not None, f"{link.__name__} kept the promise on every sequence"
    assert found.startswith(("after [", "before any step")), found
