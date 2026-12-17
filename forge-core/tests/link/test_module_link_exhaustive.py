"""A module's link to its hub against its promise, over every sequence in a bound (FB-373).

The promise: a record offered to the link is delivered to the hub, is still waiting, is
counted as dropped, or is counted as withheld because the release agreed at Register cannot
carry it (FB-428); it is never lost in silence. What is delivered is delivered in the order
it was offered. A batch the hub did not take waits again ahead of what came after it, and a
full outbox drops its oldest record and counts it. That holds whatever way the hub fails to
take a batch: it cannot be reached, it no longer knows the session, it refuses the module's
clock, or it is down long enough that the Health asked after the batch gets no answer either;
and it holds when the link is stopped with a batch at the hub. And a link whose last call
failed asks Health, and is answered, before anything is sent again (FB-520): the Health
completes a time exchange, so the batch carries a reading of the module's clock the hub has
just answered. A Register answered stands for it where the hub no longer knows the session.

A withheld record leaves its batch, is never counted sent and is never sent again. A stream
the hub refuses ``value-not-in-release`` (whose reaction is ``stop``) while the session is open
puts the batch back in the outbox, and the link says goodbye and stops: it holds no session,
waits for an operator and sends nothing more (D-15 T-8).

This drives the real ``ModuleLink`` on a real event loop with a hub the test answers for:
each batch the link sends waits until the test says what the hub did with it. After every
step the link is compared with ``Promise``, which states what must be true and shares no code
with the link. Thirteen links that break the promise must each be caught. How to read a
failure: ``.claude/skills/verify-module-link``.
"""

from __future__ import annotations

import asyncio
import os
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest

from forge_core.clock import REFUSAL_CAUSE_HEADER, ClockRefusedError
from forge_core.link.codes import ValueRefusedError
from forge_core.link.module_link import LinkState, ModuleLink, _Session
from forge_core.link.spoke_client import Streamed, Withheld

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Iterator

BATCH, LIMIT = 2, 3  # small, so a full outbox and a second batch are reached in a few steps
#: A record is offered. The hub takes the batch being sent. The module's client withholds the
#: batch's first record, which the agreed release cannot carry, and the hub takes the rest
#: (withhold). The hub refuses the stream ``value-not-in-release`` (refuse-value): the link
#: says goodbye and stops. Or the hub does not take it: it cannot be reached (fail), it no
#: longer knows the session (forget), it refuses the clock (refuse), or it is down for two
#: calls, the batch and the Health the link asks next (down).
NOT_TAKEN = ("fail", "forget", "refuse", "down")
STEPS = ("offer", "take", "withhold", "refuse-value", *NOT_TAKEN)
DEPTH = int(os.environ.get("FORGE_MODULE_LINK_DEPTH", "6"))
SEQUENCES = {6: 7890, 7: 45263, 8: 262018}
VALUE_NOT_IN_RELEASE = "value-not-in-release"


class Promise:
    """What must be true after each step, from the steps alone."""

    def __init__(self) -> None:
        self.offered = 0
        self.waiting: list[int] = []
        self.at_the_hub: list[int] = []  # the batch being sent now
        self.delivered: list[int] = []
        self.dropped = 0
        self.withheld = 0
        self.batches = 0
        self.failures = 0
        self.registrations = 1
        #: the hub refused a stream under a stop cause: the link said goodbye and sends no more
        self.stopped = False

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
        elif step == "withhold":  # the first is withheld; the rest is taken, as one batch
            self.withheld += 1
            rest = self.at_the_hub[1:]
            self.delivered += rest
            self.batches += 1 if rest else 0
            self.at_the_hub = []
        elif step == "refuse-value":  # it waits again, and the link stops
            self.waiting = self.at_the_hub + self.waiting
            self.at_the_hub = []
            self.failures += 1
            self.stopped = True
        else:  # not taken, for whatever reason: it waits again, ahead of what came after it
            self.waiting = self.at_the_hub + self.waiting
            self.at_the_hub = []
            self.failures += 1
            if step == "forget":  # the module registers again; this hub refuses it once first
                self.failures += 1
                self.registrations += 1
            if step == "down":  # the Health asked after the batch gets no answer either
                self.failures += 1
        self._make_room()
        if not self.at_the_hub and self.waiting and not self.stopped:  # it sends when it can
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
    """The module's client, answered by the test: every batch waits for the test's word.

    It notes every batch the link sends after a call that failed with no exchange answered in
    between: a Health, or a Register where the session is gone (each completes a time
    exchange, so the batch carries a reading of the clock the hub has just answered)."""

    def __init__(self) -> None:
        self.at_the_hub: list[int] | None = None
        self.delivered: list[int] = []
        self.sessions = 0
        self._refuse_the_next_register = False
        self._fail_the_next_health = False
        self._answer: asyncio.Future[str] | None = None
        #: A call failed, and no Health or Register has been answered since.
        self._owed = False
        #: The batches sent while an answer was owed: the promise says none.
        self.sent_unanswered: list[list[int]] = []
        #: Records the client withheld, which the agreement cannot carry; and each batch that
        #: held one again: the promise says none.
        self.unagreed: set[int] = set()
        self.sent_unagreed: list[list[int]] = []
        #: Goodbyes the link said.
        self.goodbyes = 0

    async def register(self, manifest: Any) -> str:
        if self._refuse_the_next_register:
            self._refuse_the_next_register = False
            self._owed = True
            raise RuntimeError("Registration rejected: the hub is not ready for it yet")
        self.sessions += 1
        self._owed = False
        return f"session-{self.sessions}"

    async def configure(self, params: dict[str, str]) -> None:
        return None

    async def start(self) -> None:
        return None

    async def health(self) -> dict[str, Any]:
        if self._fail_the_next_health:
            self._fail_the_next_health = False
            self._owed = True
            raise ConnectionError("the hub did not answer the Health either")
        self._owed = False
        return {}

    async def stop(self, graceful: bool = True) -> int:
        self.goodbyes += 1
        return 0

    async def stream_records(self, records: AsyncIterator[int]) -> Streamed:
        batch = [record async for record in records]
        if self._owed:
            self.sent_unanswered.append(batch)
        if self.unagreed.intersection(batch):
            self.sent_unagreed.append(batch)
        self.at_the_hub = batch
        self._answer = asyncio.get_running_loop().create_future()
        try:
            answer = await self._answer
        finally:
            self.at_the_hub = None
        if answer == "withhold":  # the client held the first back: it never reached the hub
            first, rest = batch[0], batch[1:]
            self.unagreed.add(first)
            self.delivered += rest
            withheld = Withheld(
                record=first,  # type: ignore[arg-type]
                index=0,
                cause=VALUE_NOT_IN_RELEASE,
                field="forge.v1.TimeQuality.doubt",
                shown="'moved'",
                why="not a value of time-doubts in release 1.2.0",
            )
            return Streamed(sent=len(rest), withheld=(withheld,))
        if answer != "take":
            self._owed = True
        if answer == "refuse-value":
            raise ValueRefusedError("refused", cause=VALUE_NOT_IN_RELEASE)
        if answer in ("fail", "down"):
            self._fail_the_next_health = answer == "down"
            raise ConnectionError("the hub did not answer")
        if answer == "forget":
            self._refuse_the_next_register = True
            raise HubRefusedError("SESSION_UNKNOWN")
        if answer == "refuse":
            raise ClockRefusedError("Ingest refused", cause="CLOCK_OUT_OF_TOLERANCE")
        self.delivered += batch
        return Streamed(sent=len(batch))

    def answer(self, step: str) -> None:
        assert self._answer is not None and not self._answer.done()
        self._answer.set_result(step)


async def _settle() -> None:
    for _ in range(32):
        await asyncio.sleep(0)


async def _at_once(_: float) -> None:
    await asyncio.sleep(0)


def difference(link: ModuleLink, hub: Hub, promise: Promise) -> str | None:
    status = link.status()
    if hub.sent_unanswered:
        return (
            f"the link sent {hub.sent_unanswered[0]} after a call that failed, with no Health "
            "answered in between"
        )
    if hub.sent_unagreed:
        return f"the link sent {hub.sent_unagreed[0]}, which holds a record it withheld"
    said = (hub.goodbyes, status["waits_for_operator"], status["session"] is None)
    if promise.stopped and said != (1, True, True):
        return f"refused value-not-in-release: (goodbyes, waits, no session) is {said}"
    if not promise.stopped and (hub.goodbyes, status["waits_for_operator"]) != (0, False):
        return f"the link said goodbye {hub.goodbyes} time(s), waits={status['waits_for_operator']}"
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
        "withheld": (status["withheld"], promise.withheld),
        "batches": (status["batches"], promise.batches),
        "failures": (status["failures"], promise.failures),
        "registrations": (status["registrations"], promise.registrations),
    }
    wrong = {name: pair for name, pair in counted.items() if pair[0] != pair[1]}
    if wrong:
        return f"counted (got, promised): {wrong}"
    return _unaccounted(status)


def _unaccounted(status: dict[str, Any]) -> str | None:
    accounted = status["sent"] + status["waiting"] + status["dropped_full"] + status["withheld"]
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

    def _delivered(self, batch: list[Any], answer: Streamed) -> None:
        super()._delivered(batch, answer)
        self.counts.sent -= len(batch)


class SendsAgainWhatTheHubTook(ModuleLink):
    def _delivered(self, batch: list[Any], answer: Streamed) -> None:
        kept = list(self._in_flight)
        super()._delivered(batch, answer)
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


async def _each(records: list[Any]) -> AsyncIterator[Any]:
    for record in records:
        yield record


class SendsRightAfterAFailedCall(ModuleLink):
    """The link before FB-520's second round: only a refused link asked Health before it sent
    again; one that got no answer sent the batch again at once, every retry carrying a reading
    held over the failure, which the hub counts as none once it has grown old."""

    async def run(self) -> None:
        delay = self._retry_min
        while not self._closing.is_set():
            try:
                await self._have_a_session()
                if self._state is LinkState.REFUSED:
                    await self._call("Health", self._client.health())
                batch = self._take()
                if not batch:
                    self._become(LinkState.LINKED)
                    if not await self._work_within(self._keepalive):
                        await self._call("Health", self._client.health())
                    continue
                answer = await self._call("Ingest", self._client.stream_records(_each(batch)))
                self._delivered(batch, answer)
                delay = self._retry_min
            except asyncio.CancelledError:
                self._put_back()
                raise
            except Exception as error:
                self._put_back()
                if self._closing.is_set():
                    return
                self._failed(error)
                if self._waits_for_operator:
                    return
                await self._pause(delay)
                delay = min(delay * 2, self._retry_max)


class CountsAWithheldRecordAsSent(ModuleLink):
    def _delivered(self, batch: list[Any], answer: Streamed) -> None:
        super()._delivered(batch, Streamed(sent=len(batch)))


class StopsWithoutGoodbye(ModuleLink):
    """Refused under a stop cause while its session is open, it stops and says nothing: the hub's
    session and the module's admission stand until they are stale."""

    async def _goodbye(self) -> None:
        self._session = _Session.NONE
        self._session_id = None


class SendsARecordTheAgreementCannotCarry(ModuleLink):
    """A withheld record goes back in the outbox, and is sent with the next batch."""

    def _delivered(self, batch: list[Any], answer: Streamed) -> None:
        super()._delivered(batch, answer)
        self.counts.withheld -= len(answer.withheld)
        self._waiting.extendleft(reversed([item.record for item in answer.withheld]))
        self._work.set()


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
    SendsRightAfterAFailedCall,
    CountsAWithheldRecordAsSent,
    StopsWithoutGoodbye,
    SendsARecordTheAgreementCannotCarry,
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
