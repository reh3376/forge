"""A module's link to its hub: one session and one outbox (FB-373, the line's step 2).

A module builds records. This takes each one to the hub over ``forge.v1.AdapterService``,
the only way anything reaches a hub (A-1, D-12 M-1). It registers the module, keeps the
session alive, sends what waits in batches, and holds on to what it could not send.

**The promise:** a record offered to the link is delivered to the hub, is still waiting, or is
counted as dropped. It is never lost in silence, and what is delivered is delivered in the
order it was offered.

**Store and forward, as far as it goes today.** While the hub cannot be reached, or does not
answer, or refuses, what is offered waits; when the hub answers again what waited goes up
first, in order, and then what is new. Every call has a deadline, so a hub that goes silent
is seen (D-15 T-8). The link has one client for its life: a refusal keeps the clock
measurement the refused answer carried, so the next attempt proves the clock again, and a
session is given up only when the hub says it no longer knows it. After any call that failed
the link asks Health, and is answered, before it sends a batch again (or registers again, when
the hub no longer knows its session): the batch then carries a reading of the module's clock
the hub has just answered, never one held over the failure, which the hub would count as no
reading at all once it had grown old (FB-520).

**A refusal of the module's admission ends the attempts.** When the hub refuses the module
under a cause of the governed list ``admission-refusals`` whose reaction is ``stop`` (the
agreement it presents is incomplete or names no release the hub holds, its manifest does not
decode, its specs are missing, unreadable, changed, not approved or not the ones it presents, or
its manifest is not held to them), asking again cannot make it good: the link stops, says so
with the cause on its status, and waits for an operator to restart the module (D-15 Q-13, D-18
AD-8). The link obeys the reaction the hub's answer carries (FB-164), and uses the list's own
reaction, as ``forge_core.admission`` holds it, only for an answer that carries none. What waits
stays waiting and is shown. The release agreed at the last Register is on the status (Q-3).

What this is not yet: the transport contract's own build (D-15, FB-164, FB-386). The outbox
is in memory, so what waits is lost with the process. A batch that failed is sent again, so
a record can arrive twice; the hub's store keeps it once, by its id and its time (FB-374), and
a value this module reads again at a start is held already too (FB-419). What waited goes
up before what is new; the contract's order for live data (live first, the backlog beside
it, replayed records marked) is not built.
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import logging
from collections import deque
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Protocol

from forge_core import admission
from forge_core.clock import REFUSAL_CAUSE_HEADER, ClockRefusedError, utc_now
from forge_core.link.session_label import label
from forge_core.link.spoke_client import RegistrationRefusedError, SpokeClient

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable
    from datetime import datetime

    from forge_core.agreement import Presentation
    from forge_core.link.spoke_client import TransportChannel
    from forge_core.models.adapter import AdapterManifest
    from forge_core.models.contextual_record import ContextualRecord

logger = logging.getLogger(__name__)

#: How many records may wait. A full outbox drops the oldest and counts it (D-15 T-6).
OUTBOX_LIMIT = 10_000
#: How many records go up in one call: the hub's own batch size.
BATCH_SIZE = 100
#: With nothing to send, the session and the clock measurement are kept alive this often.
KEEPALIVE_SECONDS = 30.0
#: After a failure the next attempt waits this long, doubling up to the longest.
RETRY_SECONDS = (1.0, 30.0)
#: How long the hub has to answer any one call (D-15 T-8: every call has a deadline). A
#: silent hub is seen within this. The number becomes the data class's own with FB-164.
CALL_SECONDS = 10.0
#: On a proper stop, how long what still waits is given to go up before the goodbye.
DRAIN_SECONDS = 2.0


def channel_options() -> list[tuple[str, int]]:
    """How the channel under a link dials again: by the link's own retry bounds.

    A channel left to itself waits up to two minutes before it dials a hub it lost, however
    often the link asks. After an outage the link would then stay down long after the hub
    was back. The delay grows and is capped, as the link's own is (D-15 T-6).
    """
    shortest, longest = (int(seconds * 1000) for seconds in RETRY_SECONDS)
    return [
        ("grpc.initial_reconnect_backoff_ms", shortest),
        ("grpc.min_reconnect_backoff_ms", shortest),
        ("grpc.max_reconnect_backoff_ms", longest),
    ]


class LinkState(StrEnum):
    CONNECTING = "connecting"  # no session yet
    LINKED = "linked"  # a session, and the last call was answered
    UNREACHABLE = "unreachable"  # the last call got no answer; it is tried again
    # the hub answered no; the cause is kept, and it is tried again, unless the cause is one a
    # module stops for (a refusal of its admission, D-18 AD-8): then it waits for an operator
    REFUSED = "refused"
    CLOSED = "closed"


class _Session(StrEnum):
    """How far the module's one session with the hub has come."""

    NONE = "none"  # Register is owed
    REGISTERED = "registered"  # the hub knows it; Configure and Start are owed
    READY = "ready"  # records may go up


class LinkTimeoutError(TimeoutError):
    """The hub gave no answer to a call within the link's deadline."""


class LinkClosingError(RuntimeError):
    """A call the link did not make because it is closing: its goodbye was its last call."""


class Client(Protocol):
    """What the link needs of the module's client (``SpokeClient`` is one)."""

    async def register(self, manifest: AdapterManifest) -> str: ...
    async def configure(self, params: dict[str, str]) -> None: ...
    async def start(self) -> None: ...
    async def stream_records(self, records: AsyncIterator[ContextualRecord]) -> int: ...
    async def health(self) -> dict[str, Any]: ...
    async def stop(self, graceful: bool = True) -> int: ...


@dataclass
class LinkCounts:
    offered: int = 0
    sent: int = 0
    dropped_full: int = 0
    batches: int = 0
    failures: int = 0
    registrations: int = 0


async def _each(records: list[ContextualRecord]) -> AsyncIterator[ContextualRecord]:
    for record in records:
        yield record


def refusal_cause(error: BaseException) -> str | None:
    """The cause the hub named when it refused a call, whatever transport carried it."""
    if isinstance(error, ClockRefusedError | RegistrationRefusedError):
        return error.cause
    trailing = getattr(error, "trailing_metadata", None)
    if callable(trailing):
        with contextlib.suppress(Exception):
            for key, value in trailing() or ():
                if key == REFUSAL_CAUSE_HEADER:
                    return str(value)
    return None


def _whole(value: object, name: str) -> int:
    if type(value) is not int or value < 1:
        raise ValueError(f"{name} is a whole number, 1 or more; got {value!r}")
    return value


class ModuleLink:
    """One module's session with its hub, and the records waiting to go up.

    ``offer`` takes a record and never waits. ``run`` is the one task that sends: whoever
    makes the link runs it and cancels or ``close``s it.
    """

    def __init__(
        self,
        manifest: AdapterManifest,
        channel: TransportChannel,
        *,
        outbox_limit: int | None = None,
        batch_size: int | None = None,
        keepalive_seconds: float | None = None,
        retry_seconds: tuple[float, float] | None = None,
        call_seconds: float | None = None,
        clock: Callable[[], datetime] = utc_now,
        client: Callable[[], Client] | None = None,
        presenting: Presentation | None = None,
        pause: Callable[[float], Awaitable[None]] | None = None,
    ) -> None:
        self.manifest = manifest
        self.channel = channel
        self.counts = LinkCounts()
        self._limit = _whole(OUTBOX_LIMIT if outbox_limit is None else outbox_limit, "outbox_limit")
        self._batch_size = _whole(BATCH_SIZE if batch_size is None else batch_size, "batch_size")
        self._keepalive = KEEPALIVE_SECONDS if keepalive_seconds is None else keepalive_seconds
        self._retry_min, self._retry_max = RETRY_SECONDS if retry_seconds is None else retry_seconds
        self._call_seconds = CALL_SECONDS if call_seconds is None else call_seconds
        self._clock = clock
        self._pause = pause or self._wait
        # One client for the link's life: it carries the clock measurement from call to call,
        # refused calls included, which is what readmits a module refused for its clock. It
        # presents the module's agreement at every Register (FB-164).
        if client is None:
            if presenting is None:
                msg = "a link presents the module's agreement at Register: pass presenting"
                raise ValueError(msg)
            self._client: Client = SpokeClient(channel=channel, now=clock, presenting=presenting)
        else:
            self._client = client()
        self._session = _Session.NONE
        self._session_id: str | None = None
        self._session_sent = 0
        self._state = LinkState.CONNECTING
        self._waiting: deque[ContextualRecord] = deque()
        self._in_flight: list[ContextualRecord] = []
        self._work = asyncio.Event()
        self._closing = asyncio.Event()
        self._last_failure: str | None = None
        self._last_failure_at: datetime | None = None
        self._last_sent_at: datetime | None = None
        #: The cause the hub named on the last refusal, kept for the status.
        self._refusal_cause: str | None = None
        #: Set when the hub refused the module for a cause it stops for (D-15 Q-13, D-18
        #: AD-8): the link tries no more, and waits for an operator to restart the module.
        self._waits_for_operator = False
        #: The reaction the hub's last refusal told, as told (cut short), and the one acted on:
        #: ``stop``, ``register``, ``retry`` (none told, and the cause is not one the module
        #: stops for) or None before any refusal.
        self._reaction_told: str | None = None
        self._reaction: str | None = None

    # -- the module's side ---------------------------------------------------------------

    def offer(self, record: ContextualRecord) -> None:
        """Take a record to send. Never waits; a full outbox drops its oldest and counts it."""
        self.counts.offered += 1
        self._waiting.append(record)
        self._make_room()
        self._work.set()

    def status(self) -> dict[str, Any]:
        """The link as it stands: for the module's status, its health and the line's check."""
        return {
            "state": self._state.value,
            # the session by its label, as the hub shows it: its id is the only proof of the
            # session and never leaves the link (FB-459)
            "session": label(self._session_id) if self._session_id else None,
            "offered": self.counts.offered,
            "sent": self.counts.sent,
            "session_sent": self._session_sent,
            "sending": len(self._in_flight),
            "waiting": len(self._waiting) + len(self._in_flight),
            "dropped_full": self.counts.dropped_full,
            "batches": self.counts.batches,
            "failures": self.counts.failures,
            "registrations": self.counts.registrations,
            "last_failure": self._last_failure,
            "last_failure_at": self._last_failure_at.isoformat() if self._last_failure_at else None,
            "refusal_cause": self._refusal_cause,
            "waits_for_operator": self._waits_for_operator,
            # the release the hub agreed at the last accepted Register (Q-3, FB-164): none after a
            # refusal, since an agreement is made again at each Register
            "agreed": getattr(self._client, "agreed", None),
            # the reaction the hub's last refusal told, as told, and the reaction acted on
            "reaction_told": self._reaction_told,
            "reaction": self._reaction,
            "last_sent_at": self._last_sent_at.isoformat() if self._last_sent_at else None,
            "outbox_limit": self._limit,
            "call_seconds": self._call_seconds,
        }

    # -- the one task that sends ---------------------------------------------------------

    async def run(self) -> None:
        delay = self._retry_min
        while not self._closing.is_set():
            try:
                await self._have_a_session()
                if self._state in (LinkState.REFUSED, LinkState.UNREACHABLE):
                    # The last call failed: nothing is sent until a call is answered (FB-520). A
                    # refused module proves its clock again by asking, each ask a probe; and the
                    # Health completes a time exchange, so the batch that follows carries a
                    # reading the hub has just answered, never one held over the failure. A
                    # Health that fails is a failed call like any other.
                    await self._call("Health", self._client.health())
                batch = self._take()
                if not batch:
                    self._become(LinkState.LINKED)
                    if not await self._work_within(self._keepalive):
                        await self._call("Health", self._client.health())
                    continue
                await self._call("Ingest", self._client.stream_records(_each(batch)))
                self._delivered(batch)
                delay = self._retry_min
            except asyncio.CancelledError:
                self._put_back()
                raise
            except Exception as error:
                self._put_back()
                if self._closing.is_set():
                    # the link closed while this call was out, or before it was made: what it
                    # carried waits again, and the state and the failures stay as close set them
                    return
                self._failed(error)
                if self._waits_for_operator:
                    return  # refused for its admission: no retry until the module restarts
                await self._pause(delay)
                delay = min(delay * 2, self._retry_max)

    async def close(self, *, drain_seconds: float | None = None) -> None:
        """Let what waits go up for a moment, say goodbye to the hub, and stop.

        What still waits afterwards is shown on the status; it is not sent later.
        """
        patience = DRAIN_SECONDS if drain_seconds is None else drain_seconds
        loop = asyncio.get_running_loop()
        until = loop.time() + patience
        while (
            self._state is LinkState.LINKED
            and (self._waiting or self._in_flight)
            and loop.time() < until
        ):
            await asyncio.sleep(0.01)
        self._closing.set()
        self._work.set()
        if self._session is not _Session.NONE:
            # the goodbye, the link's last call: the hub ends the session at it (FB-459), and
            # the link's task makes no call after it (_call)
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self._client.stop(), timeout=self._call_seconds)
        self._session = _Session.NONE
        self._state = LinkState.CLOSED

    # -- internals -----------------------------------------------------------------------

    async def _call(self, name: str, call: Awaitable[Any]) -> Any:
        """One call to the hub, with its deadline: a hub that says nothing is a failure.

        Once the link is closing it makes no call: the call is not begun, and the link's task
        ends (FB-459). A call already out when the link began closing is answered as it comes.
        """
        if self._closing.is_set():
            if inspect.iscoroutine(call):
                call.close()  # never begun: nothing of it reached the hub
            raise LinkClosingError(f"the link is closing: {name} is not made")
        try:
            return await asyncio.wait_for(call, timeout=self._call_seconds)
        except TimeoutError as error:
            raise LinkTimeoutError(
                f"the hub gave no answer to {name} within {self._call_seconds:g} s"
            ) from error

    async def _have_a_session(self) -> None:
        """Take the session as far as it has not come: Register, then Configure and Start.

        A step that fails is the only step repeated. A session the hub accepted is never
        left behind for a second Register to be refused over.
        """
        if self._session is _Session.NONE:
            self._session_id = await self._call("Register", self._client.register(self.manifest))
            self._session = _Session.REGISTERED
            self._session_sent = 0
            self.counts.registrations += 1
        if self._session is _Session.REGISTERED:
            await self._call("Configure", self._client.configure({}))
            await self._call("Start", self._client.start())
            self._session = _Session.READY
            if self._become(LinkState.LINKED):
                logger.info(
                    "%s is linked to its hub (session %s)",
                    self.manifest.adapter_id,
                    label(self._session_id or ""),
                )

    def _become(self, state: LinkState) -> bool:
        """The link's state as its task sees it. Once the link is closing only ``close`` sets
        it: an answer that comes after does not open a closed link again. True when set."""
        if self._closing.is_set():
            return False
        self._state = state
        return True

    def _take(self) -> list[ContextualRecord]:
        """The next batch, out of the outbox while it is being sent."""
        while self._waiting and len(self._in_flight) < self._batch_size:
            self._in_flight.append(self._waiting.popleft())
        if not self._waiting:
            self._work.clear()
        return list(self._in_flight)

    def _delivered(self, batch: list[ContextualRecord]) -> None:
        self._in_flight.clear()
        self.counts.sent += len(batch)
        self._session_sent += len(batch)
        self.counts.batches += 1
        self._last_sent_at = self._clock()
        # a batch the hub took after the goodbye is counted as sent; the link stays closed
        self._become(LinkState.LINKED)

    def _put_back(self) -> None:
        """A batch that was not delivered waits again, ahead of what came after it."""
        if not self._in_flight:
            return
        self._waiting.extendleft(reversed(self._in_flight))
        self._in_flight.clear()
        self._make_room()
        self._work.set()

    def _make_room(self) -> None:
        while len(self._waiting) > self._limit:
            self._waiting.popleft()
            self.counts.dropped_full += 1

    def _failed(self, error: Exception) -> None:
        cause = refusal_cause(error)
        refused = cause is not None or str(error).startswith("Registration re")
        self.counts.failures += 1
        self._last_failure = f"{cause}: {error}" if cause else f"{type(error).__name__}: {error}"
        self._last_failure_at = self._clock()
        self._refusal_cause = cause if refused else None
        self._become(LinkState.REFUSED if refused else LinkState.UNREACHABLE)
        # the reaction the hub's answer carries, coerced where the answer was read (a reaction
        # this module does not know is stop: it fails closed); the list's own only when it
        # carries none
        told = getattr(error, "reaction", None)
        self._reaction_told = getattr(error, "reaction_told", None)
        stops = told == admission.STOP if told else admission.stops(cause)
        if stops:
            self._reaction = admission.STOP
        elif told:
            self._reaction = told  # register: it registers again
        else:
            self._reaction = "retry" if refused else None
        if self._reaction_told is not None and self._reaction_told != told:
            self._last_failure += (
                f" (the hub told the reaction {self._reaction_told!r}, which this module does not "
                "know: it stops and waits for an operator)"
            )
        if stops:
            self._waits_for_operator = True
            logger.error(
                "%s: the hub refused the module (%s); it tries no more and waits for an "
                "operator (D-18 AD-8)",
                self.manifest.adapter_id,
                self._last_failure,
            )
            return
        named = (cause or "").upper()
        if named.startswith("SESSION_") and named != "SESSION_ACTIVE":
            # the hub no longer knows this session: begin again, with the same client
            self._session = _Session.NONE
            self._session_id = None
        logger.warning("%s: link to the hub: %s", self.manifest.adapter_id, self._last_failure)

    async def _work_within(self, seconds: float) -> bool:
        """Wait for a record, at most ``seconds``. True when there is one.

        A closed link does not wait (FB-459): ``close`` wakes this wait, but an answer that
        came after it (a Start, say) may have put the link back here with the wake-up taken,
        and the task would then sit out a whole keepalive."""
        if self._closing.is_set():
            return False
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._work.wait(), timeout=seconds)
        return bool(self._waiting) and not self._closing.is_set()

    async def _wait(self, seconds: float) -> None:
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._closing.wait(), timeout=seconds)
