"""One clock: every stamp Forge makes is UTC and timezone-aware.

Owner's principle (2026-10-18, ``docs/PRINCIPLES.md`` "One clock, governed by
the hub"): records from different sources only reconcile if their timestamps
come from the same master time, so Forge never stores a naive datetime and
never guesses what a naive one meant. This module is the single source of
Forge's own stamps (:func:`utc_now`) and the single check that keeps naive
datetimes out of its models (:func:`require_utc`, :class:`OneClockModel`).
The hub-side receipt stamp (FB-087), the measured clock offsets (FB-089), the
rule that a source stamp is never invented (FB-088) and the time exchange with
the hub above (FB-092) build on it.
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import logging
import os
from collections import deque
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Literal, Protocol

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationInfo,
    field_validator,
    model_validator,
)

if TYPE_CHECKING:
    from forge_core.models.contextual_record import RecordTimestamp


def utc_now() -> datetime:
    """The current time on this process's clock, UTC and timezone-aware."""
    return datetime.now(UTC)


def require_utc(value: datetime, *, field: str = "datetime") -> datetime:
    """Return ``value`` in UTC, or raise ``ValueError`` if it is naive.

    A naive datetime names no instant: it could sit at any offset, so reading
    it as UTC is a guess and the one-clock invariant forbids guessing. An aware
    datetime in another offset is the same instant and is normalised to UTC so
    every stored stamp reads the same way.
    """
    if value.tzinfo is None or value.utcoffset() is None:
        msg = f"{field} must be timezone-aware (one clock: UTC); got naive {value.isoformat()}"
        raise ValueError(msg)
    return value.astimezone(UTC)


class OneClockModel(BaseModel):
    """Base for models whose datetime fields must be timezone-aware.

    Every ``datetime`` value on any field, optional ones included, passes
    through :func:`require_utc` after parsing: a naive value fails validation
    (an ISO string without an offset included) and an aware one is stored in
    UTC. Subclasses add fields and configuration as usual.
    """

    @field_validator("*", mode="after")
    @classmethod
    def _one_clock(cls, value: Any, info: ValidationInfo) -> Any:
        if isinstance(value, datetime):
            return require_utc(value, field=info.field_name or "datetime")
        return value


# ---------------------------------------------------------------------------
# Clock-offset measurement (one clock, FB-089)
# ---------------------------------------------------------------------------

logger = logging.getLogger(__name__)

#: Environment variable holding the process-wide clock tolerance in seconds.
CLOCK_TOLERANCE_ENV = "FORGE_CLOCK_TOLERANCE_SECONDS"
#: Provisional: D-9 fixes the tolerance per link class (IEC 61850-5 time-performance
#: classes are the candidates). Until then one process-wide tolerance applies to
#: every link; 1 s catches an unsynchronised host without tripping on WAN latency.
DEFAULT_CLOCK_TOLERANCE_SECONDS = 1.0
#: Rolling window per (adapter, link): the last N samples.
DEFAULT_CLOCK_WINDOW = 256

#: The links an offset is measured on, each "measured clock - governing clock":
#: ``spoke``: the spoke's clock against the hub. Two-way from the four-timestamp exchange
#: once the spoke reports one (FB-092, ``observe_exchange``); until then one-way from each
#: record (``spoke_time - ingestion_time``), which carries the build-to-receipt delay;
#: ``server``: the source system's server clock against the hub (``server_time -
#: ingestion_time`` from records, or the OPC-UA probe's direct read of ``CurrentTime``);
#: ``source``: the source clock against its server (``source_time - server_time``).
SPOKE_LINK = "spoke"
SERVER_LINK = "server"
SOURCE_LINK = "source"
CLOCK_LINKS: tuple[str, ...] = (SPOKE_LINK, SERVER_LINK, SOURCE_LINK)


def clock_tolerance_seconds() -> float:
    """The configured clock tolerance: ``FORGE_CLOCK_TOLERANCE_SECONDS`` or the default."""
    raw = os.environ.get(CLOCK_TOLERANCE_ENV, "").strip()
    if not raw:
        return DEFAULT_CLOCK_TOLERANCE_SECONDS
    try:
        value = float(raw)
    except ValueError:
        logger.warning(
            "%s=%r is not a number; using %ss",
            CLOCK_TOLERANCE_ENV,
            raw,
            DEFAULT_CLOCK_TOLERANCE_SECONDS,
        )
        return DEFAULT_CLOCK_TOLERANCE_SECONDS
    if value <= 0:
        logger.warning(
            "%s=%r must be positive; using %ss",
            CLOCK_TOLERANCE_ENV,
            raw,
            DEFAULT_CLOCK_TOLERANCE_SECONDS,
        )
        return DEFAULT_CLOCK_TOLERANCE_SECONDS
    return value


#: One-clock record P-8: the tolerance of each link class, in seconds. T1, T0, it-lan,
#: it-wan and edge-mqtt are the values the owner approved (Q-1, 2026-11-03). T2 to T5 are
#: IEC 61850-5's own figures for the finer classes the record leaves to devices that
#: report PTP synchronisation; a round-trip probe cannot resolve them, so such a device is
#: judged by its own synchronisation report when its reader exists (P-5).
TOLERANCE_CLASS_SECONDS: dict[str, float] = {
    "T0": 0.010,
    "T1": 0.001,
    "T2": 0.0001,
    "T3": 0.000025,
    "T4": 0.000004,
    "T5": 0.000001,
    "it-lan": 0.010,
    "it-wan": 0.100,
    "edge-mqtt": 0.500,
}


def tolerance_for_class(tolerance_class: str) -> float:
    """The tolerance in seconds of a declared link class (one-clock record P-8)."""
    try:
        return TOLERANCE_CLASS_SECONDS[tolerance_class]
    except KeyError:
        msg = (
            f"unknown tolerance class {tolerance_class!r}; the one-clock record's classes "
            f"are {sorted(TOLERANCE_CLASS_SECONDS)}"
        )
        raise ValueError(msg) from None


@dataclass(frozen=True)
class ClockSample:
    """One reading of a remote clock against Forge's own, NTP style (one-clock record P-2).

    ``sent_at`` (T1) and ``received_at`` (T4) are Forge's clock around the exchange;
    ``server_time`` (T3) is the clock read. The offset is taken at the round trip's
    midpoint so the transit delay cancels, and half the round trip bounds the error
    from path asymmetry. ``service`` names the exchange (``CurrentTime``, ``ReadRequest``).
    """

    sent_at: datetime
    server_time: datetime
    received_at: datetime
    service: str = ""

    @property
    def round_trip_seconds(self) -> float:
        return (self.received_at - self.sent_at).total_seconds()

    @property
    def offset_seconds(self) -> float:
        """``server_time - midpoint``: positive means the measured clock is ahead."""
        midpoint = self.sent_at + (self.received_at - self.sent_at) / 2
        return (self.server_time - midpoint).total_seconds()

    @property
    def uncertainty_seconds(self) -> float:
        return abs(self.round_trip_seconds) / 2


#: Receives every :class:`ClockSample` a connection measures.
ClockSink = Callable[[ClockSample], None]

#: gRPC metadata header that carries T1 on ``Ingest``, whose request is a stream of
#: records and so has no field of its own for it (FB-092). An RFC 3339 UTC timestamp.
SPOKE_TRANSMIT_TIME_HEADER = "x-forge-spoke-transmit-time"


@dataclass(frozen=True)
class TimeExchange:
    """One hub <-> spoke time exchange: NTP's four timestamps (one-clock record P-9, FB-092).

    ``t1`` the spoke's clock when it sent the request, ``t2`` the hub's clock when the
    request arrived, ``t3`` the hub's clock when it answered, ``t4`` the spoke's clock
    when the answer arrived. By RFC 5905 the offset is ``((t2 - t1) + (t3 - t4)) / 2``
    and the round trip ``(t4 - t1) - (t3 - t2)``: the time the hub spent on the request
    drops out, and half the round trip bounds the error from an asymmetric path.
    """

    t1: datetime
    t2: datetime
    t3: datetime
    t4: datetime

    @property
    def offset_seconds(self) -> float:
        """Hub clock minus spoke clock: what the spoke adds to its clock to read hub time."""
        return ((self.t2 - self.t1) + (self.t3 - self.t4)).total_seconds() / 2

    @property
    def round_trip_seconds(self) -> float:
        return ((self.t4 - self.t1) - (self.t3 - self.t2)).total_seconds()

    @property
    def uncertainty_seconds(self) -> float:
        return abs(self.round_trip_seconds) / 2


class ClockReader(Protocol):
    """A way to read the clock a connection pulls from (one-clock record P-2).

    One reader per protocol: OPC UA ``ServerStatus.CurrentTime`` (the supervisor's probe)
    and the response-header tap exist; Logix ``WallClockTime`` (``pycomm3``), the S7 clock
    (``snap7``) and a Modbus register map implement the same surface when those drivers
    land; Sparkplug's publish stamp is measured one-way by its ingest adapter. ``None``
    means the party answered without a clock value (FB-093 makes that a refusal).
    """

    async def read_clock(self) -> ClockSample | None: ...


#: IEC 61850-5 time-performance classes (one-clock record P-8), or undeclared.
AccuracyClass = Literal["T0", "T1", "T2", "T3", "T4", "T5", "unspecified"]


class TimeDoubt(StrEnum):
    """Why a value's time is not reliable for sequence, as its record says it (FB-420).

    The codes are those of the governed list ``forge-core/contract/lists/time-doubts.list.json``
    and no others: a test holds this class to the list, and a new reason is a release of the
    list, approved by the owner. They travel on the wire as ``TimeQuality.doubt``.
    """

    #: The clock moved between the two readings either side of the value: set, slewed, misread.
    MOVED = "moved"
    #: The clock repeated the stamp's time after it was set back.
    REPEATED = "repeated"
    #: The readings agree, but the margin is wider than the clock's class.
    TOO_WIDE = "too-wide"
    #: The stamp puts the value after it reached Forge: not the clock that was read.
    AFTER_ARRIVAL = "after-arrival"
    #: The value's other stamp shows another clock than the one read.
    OTHER_CLOCK = "other-clock"
    #: Let go because the clock became unreadable after it.
    CLOCK_UNREADABLE = "clock-unreadable"
    #: Stamped before the clock's first reading kept: nothing brackets it (at every start).
    BEFORE_READINGS = "before-readings"
    #: Let go because the module's waiting room was full.
    ROOM_FULL = "room-full"
    #: Let go because the module stopped before the clock's next reading.
    MODULE_STOPPED = "module-stopped"
    #: Asked for by a collect before the clock's next reading.
    COLLECTED_EARLY = "collected-early"


class TimeQuality(BaseModel):
    """IEC 61850 ``TimeQuality`` in Forge's words (one-clock record P-3).

    ``synchronized``: the stamping clock was inside its tolerance when the value was
    stamped; ``clock_failure``: the clock could not be read (FB-093's state);
    ``leap_seconds_known``: the clock accounts for leap seconds; ``accuracy_class``:
    the class the connection declared (P-8), ``unspecified`` until FB-090's FACTS
    section carries it; ``doubt``: why the time is not reliable for sequence (FB-420).
    None means Forge does not know. Proto message ``TimeQuality``.

    A reason is given exactly when the time is marked not reliable: a mark with no reason,
    or a reason beside a reliable or unjudged time, cannot be built.
    """

    synchronized: bool | None = None
    clock_failure: bool | None = None
    leap_seconds_known: bool | None = None
    accuracy_class: AccuracyClass = "unspecified"
    doubt: TimeDoubt | None = None

    @model_validator(mode="after")
    def _a_reason_exactly_when_not_reliable(self) -> TimeQuality:
        if self.synchronized is False and self.doubt is None:
            msg = "a time marked not reliable says why: doubt is missing"
            raise ValueError(msg)
        if self.synchronized is not False and self.doubt is not None:
            msg = f"a reason ({self.doubt.value}) is given only for a time marked not reliable"
            raise ValueError(msg)
        return self


#: NTP's clock-discipline weight: each new sample moves the estimate an eighth of the way.
ESTIMATE_WEIGHT = 0.125


class ClockOffsetStats(BaseModel):
    """Rolling statistics of one measured clock against its governing clock."""

    link: str
    clock_id: str | None = Field(
        default=None,
        description=(
            "The clock measured, when named (server:WHK01, device:WHK01; one-clock record "
            "P-2); None for a series derived from records' stamps and keyed by link alone."
        ),
    )
    samples: int
    window: int
    last_seconds: float
    mean_seconds: float
    min_seconds: float
    max_seconds: float
    max_abs_seconds: float
    tolerance_seconds: float
    within_tolerance: bool = Field(description="The last sample is inside tolerance.")
    breaches: int = Field(description="Samples outside tolerance since the tracker started.")
    measured_at: datetime
    round_trip_seconds: float | None = Field(
        default=None,
        description=(
            "Round trip of a two-way measurement: a direct probe (OPC-UA CurrentTime) or the "
            "hub-spoke exchange (FB-092). None for a one-way series derived from records."
        ),
    )
    estimate_seconds: float = Field(
        description=(
            "The current offset estimate the correction uses (one-clock record P-2): the "
            "samples filtered by an exponentially weighted mean, NTP's 1/8 weight."
        ),
    )
    estimate_uncertainty_seconds: float | None = Field(
        default=None,
        description="Half the last round trip, the error bound from path asymmetry (P-2).",
    )


class _OffsetWindow:
    """The last ``window`` samples of one (adapter, link) pair."""

    def __init__(
        self, link: str, window: int, tolerance: float, clock_id: str | None = None
    ) -> None:
        self.link = link
        self.clock_id = clock_id
        self.window = window
        self.tolerance = tolerance
        self._samples: deque[float] = deque(maxlen=window)
        self.breaches = 0
        self.breached = False
        self.last_at: datetime | None = None
        self.round_trip: float | None = None
        self.estimate: float | None = None

    def observe(self, seconds: float, at: datetime, round_trip: float | None) -> ClockOffsetStats:
        self._samples.append(seconds)
        self.last_at = at
        self.round_trip = round_trip
        self.estimate = (
            seconds
            if self.estimate is None
            else self.estimate + ESTIMATE_WEIGHT * (seconds - self.estimate)
        )
        within = abs(seconds) <= self.tolerance
        if not within:
            self.breaches += 1
        self.breached = not within
        return self.stats()

    def stats(self) -> ClockOffsetStats:
        samples = list(self._samples)
        assert samples and self.last_at is not None  # only after observe()
        return ClockOffsetStats(
            link=self.link,
            clock_id=self.clock_id,
            samples=len(samples),
            window=self.window,
            last_seconds=samples[-1],
            mean_seconds=sum(samples) / len(samples),
            min_seconds=min(samples),
            max_seconds=max(samples),
            max_abs_seconds=max(abs(s) for s in samples),
            tolerance_seconds=self.tolerance,
            within_tolerance=not self.breached,
            breaches=self.breaches,
            measured_at=self.last_at,
            round_trip_seconds=self.round_trip,
            estimate_seconds=self.estimate if self.estimate is not None else samples[-1],
            estimate_uncertainty_seconds=(
                abs(self.round_trip) / 2 if self.round_trip is not None else None
            ),
        )


class ClockOffsetTracker:
    """Rolling clock-offset statistics per adapter and link, with a tolerance alert.

    Every sample is recorded as the ``forge.clock.offset`` OpenTelemetry metric;
    a sample outside tolerance counts on ``forge.clock.out_of_tolerance``, logs a
    warning when the pair enters breach (and an info line when it recovers) and
    calls ``on_breach``. Measuring and alerting is this class's whole job;
    refusing the party is :class:`ClockGate` (FB-093), on the tolerance of the link's
    declared class (D-9, P-8).

    A series is keyed by adapter, link and the clock measured (``clock_id``, FB-094
    step 2): a record's stamps feed the unnamed per-link series (``stats``); a probe
    or a response-header tap names the clock it read (``server:WHK01``,
    ``device:WHK01``), so a server relaying several PLCs holds one series per clock
    it can read and one for itself (``clocks``).
    """

    def __init__(
        self,
        *,
        tolerance_seconds: float | None = None,
        window: int = DEFAULT_CLOCK_WINDOW,
        on_breach: Callable[[str, ClockOffsetStats], None] | None = None,
    ) -> None:
        self.tolerance_seconds = (
            tolerance_seconds if tolerance_seconds is not None else clock_tolerance_seconds()
        )
        self.window = window
        self._on_breach = on_breach
        self._windows: dict[tuple[str, str, str | None], _OffsetWindow] = {}
        #: Adapters whose spoke link is measured two-way by the exchange (FB-092): their
        #: records no longer feed that series, the exchange does.
        self._two_way: set[str] = set()

    def observe(
        self,
        adapter_id: str,
        link: str,
        seconds: float,
        at: datetime,
        *,
        round_trip: float | None = None,
        clock_id: str | None = None,
        tolerance_seconds: float | None = None,
    ) -> ClockOffsetStats:
        """Record one offset sample (``measured clock - governing clock``, seconds).

        ``clock_id`` names the clock a probe or tap read (``server:WHK01``); a sample
        derived from a record's stamps leaves it None and feeds the per-link series.
        ``tolerance_seconds`` is the tolerance of the link's declared class (one-clock
        record P-8, FB-093); a series measured without one keeps the tracker's own.
        """
        from forge_core import telemetry

        key = (adapter_id, link, clock_id)
        window = self._windows.get(key)
        if window is None:
            window = self._windows[key] = _OffsetWindow(
                link, self.window, tolerance_seconds or self.tolerance_seconds, clock_id
            )
        elif tolerance_seconds is not None:
            window.tolerance = tolerance_seconds
        was_breached = window.breached
        stats = window.observe(seconds, at, round_trip)
        telemetry.record_clock_offset(adapter_id, link, seconds, clock_id=clock_id)
        if not stats.within_tolerance:
            telemetry.record_clock_breach(adapter_id, link, clock_id=clock_id)
            if not was_breached:
                logger.warning(
                    "Clock offset out of tolerance: %s %s clock is %+.3fs from its hub "
                    "(tolerance %.3fs); the one-clock invariant is not met",
                    adapter_id,
                    clock_id or link,
                    seconds,
                    window.tolerance,
                )
                if self._on_breach is not None:
                    self._on_breach(adapter_id, stats)
        elif was_breached:
            logger.info(
                "Clock offset back inside tolerance: %s %s clock is %+.3fs from its hub",
                adapter_id,
                link,
                seconds,
            )
        return stats

    def observe_exchange(
        self,
        adapter_id: str,
        *,
        offset_seconds: float,
        round_trip_seconds: float,
        at: datetime,
        tolerance_seconds: float | None = None,
    ) -> ClockOffsetStats:
        """Record the spoke's clock from a completed time exchange (P-9, FB-092).

        ``offset_seconds`` is what the spoke reports, hub clock minus spoke clock by
        RFC 5905; the series keeps "measured clock - governing clock", so it stores
        the negative. From its first exchange on, the adapter's spoke link is the
        two-way series and its records stop feeding it. ``tolerance_seconds`` is the
        tolerance of the class the spoke declared (P-8): a two-way measurement can be
        held to it, where the one-way one could only be held to the provisional value.
        """
        if adapter_id not in self._two_way:
            self._two_way.add(adapter_id)
            # the one-way samples carried the transit delay: they are not this series
            self._windows.pop((adapter_id, SPOKE_LINK, None), None)
        return self.observe(
            adapter_id,
            SPOKE_LINK,
            -offset_seconds,
            at,
            round_trip=round_trip_seconds,
            tolerance_seconds=tolerance_seconds,
        )

    def measured_two_way(self, adapter_id: str) -> bool:
        """The adapter's spoke link comes from the exchange, not from its records."""
        return adapter_id in self._two_way

    def observe_record(self, adapter_id: str, ts: RecordTimestamp) -> dict[str, ClockOffsetStats]:
        """Measure every link a received record's timestamps allow.

        Called by the ingest pipeline after the hub stamped receipt (FB-087), so
        ``ingestion_time`` is the hub clock and ``spoke_time`` the spoke's. The spoke
        link is measured this way, one-way, only until the spoke reports an exchange
        (FB-092): the two-way value replaces it.
        """
        at = ts.ingestion_time
        observed: dict[str, ClockOffsetStats] = {}
        if ts.spoke_time is not None and adapter_id not in self._two_way:
            seconds = (ts.spoke_time - at).total_seconds()
            observed[SPOKE_LINK] = self.observe(adapter_id, SPOKE_LINK, seconds, at)
        if ts.server_time is not None:
            seconds = (ts.server_time - at).total_seconds()
            observed[SERVER_LINK] = self.observe(adapter_id, SERVER_LINK, seconds, at)
            seconds = (ts.source_time - ts.server_time).total_seconds()
            observed[SOURCE_LINK] = self.observe(adapter_id, SOURCE_LINK, seconds, at)
        return observed

    def stats(self, adapter_id: str) -> dict[str, ClockOffsetStats]:
        """Current statistics of the series derived from records, keyed by link."""
        return {
            link: window.stats()
            for (aid, link, clock_id), window in self._windows.items()
            if aid == adapter_id and clock_id is None and window.last_at is not None
        }

    def clocks(self, adapter_id: str) -> dict[str, ClockOffsetStats]:
        """Current statistics of the clocks read by name (probe, tap), keyed by clock_id."""
        return {
            clock_id: window.stats()
            for (aid, _link, clock_id), window in self._windows.items()
            if aid == adapter_id and clock_id is not None and window.last_at is not None
        }

    def clock(self, adapter_id: str, clock_id: str) -> ClockOffsetStats | None:
        """The current statistics of one named clock, or None when it was never read."""
        return self.clocks(adapter_id).get(clock_id)

    def adapters(self) -> list[str]:
        return sorted({aid for aid, _link, _clock in self._windows})

    @property
    def breaches(self) -> int:
        """Samples outside tolerance across every adapter and link."""
        return sum(w.breaches for w in self._windows.values())

    def describe(self) -> dict[str, Any]:
        return {
            "tolerance_seconds": self.tolerance_seconds,
            "window": self.window,
            "breaches": self.breaches,
            "adapters": {
                aid: {link: s.model_dump(mode="json") for link, s in self.stats(aid).items()}
                for aid in self.adapters()
            },
            "clocks": {
                aid: {cid: s.model_dump(mode="json") for cid, s in clocks.items()}
                for aid in self.adapters()
                if (clocks := self.clocks(aid))
            },
        }


# ---------------------------------------------------------------------------
# Fail closed on a clock (one clock, FB-093; D-9 step 5)
# ---------------------------------------------------------------------------

#: One-clock record P-5 (owner, Q-4): three consecutive probes in, three out.
FAIL_CLOSED_PROBES = 3
#: A module's reading of its clock is current for this many of its declared probe intervals,
#: by the hub's clock from when the hub first judged it (FB-520): the number of probes P-5
#: gives a clock that cannot be read. After that a request that brings nothing newer carries
#: no measurement.
READING_GOOD_FOR_PROBES = FAIL_CLOSED_PROBES
#: The probe interval a gate is held to until its module's spec declares one at a Register:
#: the FACTS default (``time_governance.clock_probe_interval_seconds``).
DEFAULT_PROBE_INTERVAL_SECONDS = 30.0
#: The states of a gated clock. ``OK`` delivers; in the other two the party behind the
#: clock delivers nothing (P-5). The lower-case form of a refused state is the cause it
#: is counted under on ``AdapterHealth.refusals``.
CLOCK_OK = "OK"
CLOCK_UNREADABLE = "CLOCK_UNREADABLE"
CLOCK_OUT_OF_TOLERANCE = "CLOCK_OUT_OF_TOLERANCE"
CLOCK_REFUSED_STATES: tuple[str, ...] = (CLOCK_UNREADABLE, CLOCK_OUT_OF_TOLERANCE)
#: The closed set of a gated clock's states: the one it delivers in, then the two it is refused
#: in. A kept judgement names one of them (:class:`ClockJudgement`, FB-460).
CLOCK_STATES: tuple[str, ...] = (CLOCK_OK, *CLOCK_REFUSED_STATES)
ClockState = Literal["OK", "CLOCK_UNREADABLE", "CLOCK_OUT_OF_TOLERANCE"]


class ClockRefusedError(ValueError):
    """A party is refused because its clock cannot be trusted (one-clock record P-5).

    ``cause`` is the refusal's key on ``AdapterHealth.refusals``: ``clock_unreadable`` or
    ``clock_out_of_tolerance``. The message names the clock, what was measured and the
    tolerance class it was held to; a refusal is never silent (owner, 2026-11-03).
    """

    def __init__(self, message: str, *, cause: str) -> None:
        super().__init__(message)
        self.cause = cause


@dataclass(frozen=True)
class ClockGateTransition:
    """One change of a gated clock's state: refused, refused for another cause, or cleared."""

    clock_id: str
    previous: str
    state: str
    cause: str
    at: datetime

    @property
    def refused(self) -> bool:
        return self.state in CLOCK_REFUSED_STATES

    @property
    def refusal_cause(self) -> str:
        """The key this refusal is counted under (``clock_unreadable``, ...)."""
        return self.state.lower()


class ClockJudgement(OneClockModel):
    """The hub's judgement of one module's clock, as it is kept beyond the hub's process (FB-460).

    One-clock record P-5: a refusal clears only after three consecutive good probes. A-25 HS-6:
    nothing that must outlive a hub's process lives only in its memory. So each change of a
    gate's state is kept as this value, and a gate is restored from it at the next start, never
    from loose values: the module, the state (one of :data:`CLOCK_STATES`), its cause, the
    tolerance class the clock was held to, and since when the state holds (for a refusal, since
    the refusal began; for a trusted clock, since it was cleared). The counters are not kept: a
    kept refusal needs three good probes counted by the process that reads it.

    A value from outside (a row of the hub's store) is coerced to this once, strictly, and
    refused when it is not in form: an unknown state or class, an empty name or cause, a time
    with no zone.
    """

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    module_id: str = Field(min_length=1)
    state: ClockState
    cause: str = Field(min_length=1)
    tolerance_class: str
    since: datetime

    @field_validator("tolerance_class")
    @classmethod
    def _a_class_of_the_record(cls, value: str) -> str:
        tolerance_for_class(value)  # one of the one-clock record's classes (P-8), or refused
        return value

    @property
    def refused(self) -> bool:
        return self.state in CLOCK_REFUSED_STATES


class JudgementStoreError(Exception):
    """The store of the hub's clock judgements gave no answer, or refused what was asked.

    The message is the cause, shown on the hub's status as it is (FB-460): a store that cannot
    be reached, or a kept judgement that is not in form, named by its module.
    """


class ClockJudgementStore(Protocol):
    """Where a hub keeps its judgement of each module's clock (FB-460): one per module.

    ``read`` gives every kept judgement, each coerced to :class:`ClockJudgement`; ``write`` keeps
    the judgements of one round, all or none, each replacing its module's last, and writing a
    judgement already kept changes nothing. Both raise :class:`JudgementStoreError` when the
    store cannot answer. ``on_answering`` sets
    (or, with None, clears) the one call the store makes when it answers again after it could
    not, so that what was not kept is written then.
    """

    name: str

    async def read(self) -> list[ClockJudgement]: ...

    async def write(self, judgements: Sequence[ClockJudgement]) -> None: ...

    def on_answering(self, listener: Callable[[], None] | None) -> None: ...


class MemoryClockJudgements:
    """Kept judgements in this process's memory: the store of a hub that keeps its records in
    memory (the conformance kit's, a test's). It always answers. A hub with a record store keeps
    them in that store's database instead (``forge_hub.storage.clock_judgements``)."""

    name = "memory"

    def __init__(self) -> None:
        self.kept: dict[str, ClockJudgement] = {}

    async def read(self) -> list[ClockJudgement]:
        return [self.kept[module_id] for module_id in sorted(self.kept)]

    async def write(self, judgements: Sequence[ClockJudgement]) -> None:
        for judgement in judgements:
            self.kept[judgement.module_id] = judgement

    def on_answering(self, listener: Callable[[], None] | None) -> None:
        """Never called: memory does not stop answering."""


class ClockGate:
    """Fail closed on one clock: three consecutive probes that are not good in, three good out.

    One-clock record P-5, approved by the owner (Q-4, 2026-11-03), and the owner's definition of
    2026-12-15 (FB-520): three probes in a row that are not good, of any mix, refuse the clock;
    three good ones in a row clear it. A probe is *unreadable* (the clock gave no value), *out of
    tolerance* (its offset exceeds the tolerance of the link's declared class, P-8) or *good*.
    From ``OK``, three consecutive probes that are not good enter the state of the last one's
    kind: ``CLOCK_UNREADABLE`` or ``CLOCK_OUT_OF_TOLERANCE``. A clock that alternates between
    the two is never good, and is refused like one that stays in either. A refused clock moves
    to the other refused state only on three consecutive probes of that kind, so a mix does not
    make its state flap; three consecutive good probes clear either state. The gate only
    decides; whoever owns the link stops it, raises the alarm and shows the cause (``observe``
    returns the transition to act on).
    """

    def __init__(
        self,
        clock_id: str,
        *,
        tolerance_class: str,
        tolerance_seconds: float | None = None,
        threshold: int = FAIL_CLOSED_PROBES,
    ) -> None:
        self.clock_id = clock_id
        self.tolerance_class = tolerance_class
        self.tolerance_seconds = (
            tolerance_seconds
            if tolerance_seconds is not None
            else tolerance_for_class(tolerance_class)
        )
        self.threshold = threshold
        self.state = CLOCK_OK
        self.cause: str | None = None
        self.since: datetime | None = None
        self.entries = 0
        self.last_offset_seconds: float | None = None
        #: Consecutive probes of each kind: each kind's run is ended by a probe of any other.
        self._unreadable = 0
        self._out_of_tolerance = 0
        self._good = 0
        #: The run of consecutive probes that were not good, by kind (FB-520): ended only by a
        #: good probe. From ``OK``, a run as long as the threshold refuses the clock.
        self._not_good: dict[str, int] = dict.fromkeys(CLOCK_REFUSED_STATES, 0)

    @property
    def refused(self) -> bool:
        return self.state in CLOCK_REFUSED_STATES

    @property
    def not_good(self) -> int:
        """How many consecutive probes, of either kind, were not good."""
        return sum(self._not_good.values())

    def observe(
        self, offset_seconds: float | None, at: datetime, *, detail: str = ""
    ) -> ClockGateTransition | None:
        """Judge one probe; returns the transition when the state changed, else None.

        ``offset_seconds`` is the probe's measured offset, or None when the clock could
        not be read (``detail`` says why: no value, the probe failed, the probe is off).
        """
        self.last_offset_seconds = offset_seconds
        if offset_seconds is None:
            kind = CLOCK_UNREADABLE
            self._unreadable += 1
            self._out_of_tolerance = 0
            in_a_row = self._unreadable
        elif abs(offset_seconds) > self.tolerance_seconds:
            kind = CLOCK_OUT_OF_TOLERANCE
            self._out_of_tolerance += 1
            self._unreadable = 0
            in_a_row = self._out_of_tolerance
        else:
            return self._good_probe(offset_seconds, at)
        self._good = 0
        self._not_good[kind] += 1
        if self.state == CLOCK_OK:
            # any mix: a clock that is not good is refused, whichever way it is not
            if self.not_good < self.threshold:
                return None
        elif self.state == kind or in_a_row < self.threshold:
            # refused already: it moves to the other state only on a run of that kind
            return None
        return self._enter(kind, self._cause_of(kind, offset_seconds, detail), at)

    def _cause_of(self, kind: str, offset_seconds: float | None, detail: str) -> str:
        """How many consecutive probes were not good and of which kinds, and the last one's
        fact: why there was no value, or the offset against the class."""
        unreadable = self._not_good[CLOCK_UNREADABLE]
        out = self._not_good[CLOCK_OUT_OF_TOLERANCE]
        of_both = (
            f"at the last of {unreadable + out} consecutive probes that were not good "
            f"({unreadable} could not be read, {out} outside tolerance class "
            f"{self.tolerance_class})"
        )
        if kind == CLOCK_UNREADABLE:
            run = of_both if out else f"for {unreadable} consecutive probes"
            return f"clock {self.clock_id} could not be read {run}" + (
                f" ({detail})" if detail else ""
            )
        run = of_both if unreadable else f"after {out} consecutive probes"
        return (
            f"clock {self.clock_id} is {offset_seconds:+.6f} s from Forge's clock {run}; "
            f"tolerance class {self.tolerance_class} allows {self.tolerance_seconds:g} s"
        )

    def _good_probe(self, offset_seconds: float, at: datetime) -> ClockGateTransition | None:
        self._good += 1
        self._unreadable = self._out_of_tolerance = 0
        self._not_good = dict.fromkeys(self._not_good, 0)
        if self.refused and self._good >= self.threshold:
            previous, self.state = self.state, CLOCK_OK
            self.cause, self.since = None, None
            cause = (
                f"clock {self.clock_id} is back inside tolerance class {self.tolerance_class} "
                f"({offset_seconds:+.6f} s) after {self._good} consecutive good probes"
            )
            return ClockGateTransition(self.clock_id, previous, CLOCK_OK, cause, at)
        return None

    def _enter(self, state: str, cause: str, at: datetime) -> ClockGateTransition:
        previous, self.state = self.state, state
        self.cause = cause
        if previous == CLOCK_OK:
            self.since = at
            self.entries += 1
        return ClockGateTransition(self.clock_id, previous, state, cause, at)

    def hold_to(self, kept: ClockJudgement) -> bool:
        """Take up a kept judgement of this clock: the stricter of it and this gate's own wins.

        FB-460, read at a hub's start or once its store answers. A kept refusal makes a trusted
        gate refused, with the kept state, cause and since. A gate this process has refused
        keeps its own (newer) state and cause, and the refusal holds since the earlier of the
        two. Either way the good probes counted so far no longer count: three more are needed,
        counted by this process (P-5). A kept trusted judgement changes nothing. True when the
        gate's state changed.
        """
        if not kept.refused:
            return False
        self._good = 0
        if self.refused:
            if self.since is None or kept.since < self.since:
                self.since = kept.since
            return False
        self.state, self.cause, self.since = kept.state, kept.cause, kept.since
        return True

    def describe(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "cause": self.cause,
            "since": self.since.isoformat() if self.since is not None else None,
            "tolerance_class": self.tolerance_class,
            "tolerance_seconds": self.tolerance_seconds,
            "threshold_probes": self.threshold,
            "consecutive_unreadable": self._unreadable,
            "consecutive_out_of_tolerance": self._out_of_tolerance,
            # FB-520: the run of probes that were not good, of either kind; three refuse
            "consecutive_not_good": self.not_good,
            "consecutive_good": self._good,
            "last_offset_seconds": self.last_offset_seconds,
            "entries": self.entries,
        }


# ---------------------------------------------------------------------------
# The hub's gate on each spoke's clock (one clock, FB-093 hub half; D-9 P-5, P-9)
# ---------------------------------------------------------------------------

#: gRPC metadata headers that carry the spoke's last completed exchange on ``Ingest``,
#: beside its T1 (``SPOKE_TRANSMIT_TIME_HEADER``): the offset (hub clock minus spoke
#: clock, seconds), the round trip (seconds) and the spoke's T4 of that exchange
#: (RFC 3339 UTC). ``Register`` and ``Health`` carry the same three in ``SpokeTime``.
SPOKE_OFFSET_HEADER = "x-forge-spoke-offset-seconds"
SPOKE_ROUND_TRIP_HEADER = "x-forge-spoke-round-trip-seconds"
SPOKE_MEASURED_AT_HEADER = "x-forge-spoke-measured-at"
#: Trailing metadata of a refused ``Register`` or ``Ingest``: the refusal's cause, the
#: key it is counted under on ``AdapterHealth.refusals`` (``clock_out_of_tolerance``).
REFUSAL_CAUSE_HEADER = "x-forge-refusal-cause"
#: The record refuses a probe cadence under 1 s (FB-090's ``facts:time-governed``), so
#: the hub counts at most one probe a second for a spoke: a burst of requests is one
#: probe, and a sub-second network transient cannot refuse a spoke or readmit one.
SPOKE_PROBE_MIN_INTERVAL_SECONDS = 1.0


def spoke_clock_id(adapter_id: str) -> str:
    """The name of a spoke's own clock as the hub gates it (``spoke:forge-mes``)."""
    return f"spoke:{adapter_id}"


@dataclass(frozen=True)
class SpokeProbe:
    """What one request told the hub about the spoke's clock.

    ``fresh``: it carried a measurement the hub had not seen (it belongs on the series);
    ``counted``: the gate judged it as a probe; ``transition``: the gate changed state.
    """

    fresh: bool = False
    counted: bool = False
    transition: ClockGateTransition | None = None


class _SpokeGate:
    def __init__(self, gate: ClockGate) -> None:
        self.gate = gate
        self.last_probe_at: datetime | None = None
        self.last_measured_at: datetime | None = None
        #: The hub's clock when it first judged the reading ``last_measured_at`` names, and the
        #: probe interval the module's spec declares: a reading repeated for longer than
        #: ``reading_good_for_seconds`` is no measurement of the clock now (FB-520).
        self.reading_judged_at: datetime | None = None
        #: None until a Register declares it (a gate restored from the store before its module
        #: registers in this process): the FACTS default holds meanwhile, and none is shown.
        self.probe_interval_seconds: float | None = None
        self.last_round_trip_seconds: float | None = None
        self.refused_requests: dict[str, int] = {}
        #: The judgement as it stands after the gate's last change of state in this process, or
        #: as kept and taken up; None while there is neither (FB-460).
        self.judgement: ClockJudgement | None = None
        #: What the hub's store holds for the module, as far as this process knows: the
        #: judgement read at the start, then each one written. None: nothing, or not read yet.
        self.kept: ClockJudgement | None = None
        #: The gate's standing came from the store when the hub read it.
        self.restored = False

    @property
    def reading_good_for_seconds(self) -> float:
        """How long a reading the hub judged stays current for this module: three of the probe
        intervals its spec declares, or of the FACTS default before it declares one."""
        interval = self.probe_interval_seconds
        return READING_GOOD_FOR_PROBES * (
            interval if interval is not None else DEFAULT_PROBE_INTERVAL_SECONDS
        )

    @property
    def unkept(self) -> bool:
        """The gate's last change is not kept (yet): the store does not hold it."""
        return self.judgement is not None and self.judgement != self.kept


class SpokeClockGates:
    """Fail closed on every spoke's clock, as its own requests report it (FB-093, hub half).

    One-clock record P-5 applied to the hub-to-spoke link of P-9. The hub cannot probe a
    spoke: the spoke opens every call. So each Register, Health and Ingest request is the
    probe. It either carries the spoke's last two-way measurement of its clock against
    the hub's (``SpokeTime``, or the three headers on ``Ingest``) or it does not:

    * a measurement outside the tolerance of the class the spoke declared (P-8) is an
      *out of tolerance* probe;
    * a request with no measurement is an *unreadable* probe. A spoke that does not implement
      the exchange is refused at runtime (owner, 2026-11-17: "this should never occur"; the
      module requirements make the exchange a core requirement). A first Register cannot
      carry one and is not counted;
    * three probes in a row that are not good, of any mix, refuse the spoke, in the state of
      the last one's kind (the owner, 2026-12-15, FB-520): :class:`ClockGate`;
    * three good probes in a row clear either state.

    A measurement already judged is not a new probe while it is current, and at most one
    probe is counted per ``min_probe_interval_seconds``. A reading is current for
    ``READING_GOOD_FOR_PROBES`` of the probe intervals the spoke's spec declares, by the
    hub's clock from when the hub first judged it (FB-520): a spoke measures at its
    heartbeat and sends several streams in between, each carrying the same reading a few
    seconds old; one that repeats a reading for longer has stopped measuring, and a request
    that brings nothing newer then carries no measurement. Every batch of a stream is judged
    too, by the report its stream began with, at the hub's clock when the batch is taken (the
    servicer asks): a stream held open is not judged only where it began. While a spoke is
    refused the hub refuses its Register and its Ingest and keeps answering its Health;
    Register and Health still return the hub's time, so the spoke goes on measuring and is
    readmitted by its own reports. The gates only decide: the servicer refuses, records and
    announces.

    **The judgements outlive the hub's process** (FB-460; A-25 HS-6, row 16, HS-L6). The gates
    own a :class:`ClockJudgementStore`, handed to them as data: the record store's database for
    a hub that has one, memory otherwise. Each change of a gate's state takes effect in memory
    at once (fail closed) and is written in the background (:meth:`keep`): no Register, Health
    or probe waits on the store. One that could not be written is shown as not kept and written
    again at the module's next probe and when the store answers again. The hub reads what is
    kept at its start, before anything is judged by it (:meth:`settle`): a module with a kept
    refusal is refused, with that cause and since, until three good probes counted by this
    process. Until the read succeeds nothing is written (a write must not hide what was kept),
    and the hub takes no record of any module (:meth:`unread`); a batch waits on the read alone
    (:meth:`read`). When it succeeds, a kept refusal is applied to a gate made meanwhile
    (:meth:`ClockGate.hold_to`). A change made outside a module's own request (at a read, or
    when a write lands or fails) is told through ``on_change``, which the servicer sets.
    """

    def __init__(
        self,
        *,
        store: ClockJudgementStore | None = None,
        now: Callable[[], datetime] = utc_now,
        min_probe_interval_seconds: float = SPOKE_PROBE_MIN_INTERVAL_SECONDS,
        threshold: int = FAIL_CLOSED_PROBES,
    ) -> None:
        self.min_probe_interval_seconds = min_probe_interval_seconds
        self.threshold = threshold
        self._gates: dict[str, _SpokeGate] = {}
        #: Where the judgements are kept: a hub's record store hands its own; without one, memory.
        self.store: ClockJudgementStore = store if store is not None else MemoryClockJudgements()
        self._now = now
        #: Whether the kept judgements have been read in this process, and when; or since when
        #: they have not been, and why.
        self.judgements_read = False
        self._read_at: datetime | None = None
        self._unread_since = now()
        self._unread_cause = "the hub has not asked its store yet"
        #: The last write that failed: its cause and when.
        self._write_failure: tuple[str, datetime] | None = None
        #: The one read in flight, and the one keeping in flight (the read, then the writes).
        self._reading: asyncio.Task[None] | None = None
        self._keeping: asyncio.Task[None] | None = None
        #: Told of each module whose standing changed outside its own request; set by whoever
        #: announces a module's health (the servicer). The modules waiting to be told.
        self.on_change: Callable[[str], Awaitable[None] | None] | None = None
        self._to_tell: set[str] = set()
        self.store.on_answering(self._answering)

    def declare(
        self,
        adapter_id: str,
        tolerance_class: str,
        probe_interval_seconds: float | None = None,
    ) -> ClockGate:
        """The gate of ``adapter_id`` on the class and the probe interval its spec declares.

        Created at the spoke's first Register and kept across its sessions, so a refused
        spoke does not shed the refusal by registering again; a spec that declares another
        class or another interval is held to the new one from the next probe. The interval
        says how long a reading stays current (FB-520); without one the FACTS default holds.
        """
        entry = self._gates.get(adapter_id)
        if entry is None:
            gate = ClockGate(
                spoke_clock_id(adapter_id),
                tolerance_class=tolerance_class,
                threshold=self.threshold,
            )
            entry = self._gates[adapter_id] = _SpokeGate(gate)
        elif entry.gate.tolerance_class != tolerance_class:
            entry.gate.tolerance_class = tolerance_class
            entry.gate.tolerance_seconds = tolerance_for_class(tolerance_class)
        if probe_interval_seconds is not None:
            entry.probe_interval_seconds = probe_interval_seconds
        return entry.gate

    def probe(
        self,
        adapter_id: str,
        at: datetime,
        *,
        offset_seconds: float | None = None,
        round_trip_seconds: float | None = None,
        measured_at: datetime | None = None,
        first_contact: bool = False,
        not_taken: str | None = None,
    ) -> SpokeProbe:
        """Judge one request of ``adapter_id`` as a probe of its clock.

        ``offset_seconds`` is what the spoke reports, hub clock minus spoke clock by
        RFC 5905, with ``round_trip_seconds`` and ``measured_at`` (its T4); all None when
        the request carried no measurement. ``first_contact`` marks a Register, which is
        not counted as unreadable when it carries none. ``not_taken`` is why a measurement
        the request did report was not taken (a number that is not finite, FB-517): such a
        request carries none, and the cause of a refusal that follows says what came.
        """
        entry = self._gates.get(adapter_id)
        if entry is None:
            return SpokeProbe()
        measured = offset_seconds is not None and round_trip_seconds is not None
        #: A reading grown old: how long before this request the hub judged it, and when.
        old: tuple[float, datetime] | None = None
        judged_at = entry.reading_judged_at  # set together with last_measured_at
        if (
            measured
            and measured_at is not None
            and measured_at == entry.last_measured_at
            and judged_at is not None
        ):
            age = (at - judged_at).total_seconds()
            if age <= entry.reading_good_for_seconds:
                return SpokeProbe()  # the measurement the hub already has: not a new probe
            # FB-520: the reading has grown old, and the request brings nothing newer. It
            # carries no measurement of the clock now; when the hub judged it stays as it is.
            measured, old = False, (age, judged_at)
        if measured:
            entry.last_measured_at = measured_at
            entry.reading_judged_at = at
            entry.last_round_trip_seconds = round_trip_seconds
        elif first_contact:
            return SpokeProbe()
        return self._count(
            adapter_id,
            entry,
            at,
            offset_seconds if measured else None,
            old=old,
            not_taken=not_taken,
        )

    def batch(self, adapter_id: str, at: datetime) -> SpokeProbe:
        """Judge a batch of a stream of ``adapter_id``: it brings no reading of its own (FB-520).

        The report a stream carries is judged where the stream begins. A batch taken later is
        the module still delivering, with nothing new: it is judged by the newest reading the
        hub holds, by the hub's clock. While that reading is current the batch is no probe;
        once it has grown old, or when the hub holds none, the batch is a probe with no
        measurement, at most one a second like any other. Nothing of the stream's own report is
        presented again: an older reading judged again after a newer one would look new, count
        as a good probe, and end a run of probes that were not good (found by the gate-2 review:
        a clock out of its class at every Health was never refused while a stream stayed open).
        """
        entry = self._gates.get(adapter_id)
        if entry is None:
            return SpokeProbe()
        old: tuple[float, datetime] | None = None
        judged_at = entry.reading_judged_at
        if judged_at is not None:
            age = (at - judged_at).total_seconds()
            if age <= entry.reading_good_for_seconds:
                return SpokeProbe()  # the hub holds a recent reading: the batch is no probe
            old = (age, judged_at)
        return self._count(adapter_id, entry, at, None, old=old, not_taken=None)

    def _count(
        self,
        adapter_id: str,
        entry: _SpokeGate,
        at: datetime,
        offset_seconds: float | None,
        *,
        old: tuple[float, datetime] | None,
        not_taken: str | None,
    ) -> SpokeProbe:
        """Count one probe, at most one a second: ``offset_seconds`` is the new reading it
        brought, or None when it brought no measurement (none at all, one not taken, or one
        grown ``old``)."""
        measured = offset_seconds is not None
        if (
            entry.last_probe_at is not None
            and (at - entry.last_probe_at).total_seconds() < self.min_probe_interval_seconds
        ):
            return SpokeProbe(fresh=measured)
        entry.last_probe_at = at
        if offset_seconds is None:
            detail = "its requests carried no time-exchange measurement"
            if old is not None:
                # the time the hub judged it, by the hub's clock: an age would go stale as the
                # cause is shown (FB-520)
                age, judged = old
                detail = (
                    f"its requests carried no measurement newer than the one the hub judged at "
                    f"{judged.isoformat()}, {age:.0f} s before; a reading is current for "
                    f"{entry.reading_good_for_seconds:g} s, {READING_GOOD_FOR_PROBES} of its "
                    "declared probe intervals"
                )
            elif not_taken:
                detail += f"; the last one reported was not taken: {not_taken}"
            transition = entry.gate.observe(None, at, detail=detail)
        else:
            # the gate judges "measured clock minus governing clock"; the spoke reports
            # the hub's clock minus its own
            transition = entry.gate.observe(-offset_seconds, at)
        if transition is not None:
            # in effect now, whatever becomes of the write (fail closed); the caller starts the
            # keeping, in the background. The standing is this process's own from here on.
            entry.judgement = self._judged(adapter_id, entry.gate, transition)
            entry.restored = False
        return SpokeProbe(fresh=measured, counted=True, transition=transition)

    @staticmethod
    def _judged(
        adapter_id: str, gate: ClockGate, transition: ClockGateTransition | None = None
    ) -> ClockJudgement:
        """The gate's judgement as it stands: a refusal with its cause and since, or the
        clearing ``transition`` that made the clock trusted again."""
        if gate.refused:
            # a refused gate has its cause and since from the moment it is refused
            return ClockJudgement.model_validate(
                {
                    "module_id": adapter_id,
                    "state": gate.state,
                    "cause": gate.cause,
                    "tolerance_class": gate.tolerance_class,
                    "since": gate.since,
                }
            )
        if transition is None:  # pragma: no cover - a trusted gate is judged only at a clearing
            msg = f"the clock of {adapter_id} is trusted and was not cleared: nothing to keep"
            raise ValueError(msg)
        return ClockJudgement(
            module_id=adapter_id,
            state=CLOCK_OK,
            cause=transition.cause,
            tolerance_class=gate.tolerance_class,
            since=transition.at,
        )

    # -- the judgements kept beyond this process (FB-460) -----------------------------------------

    def unkept(self, adapter_id: str) -> bool:
        """The last change of ``adapter_id``'s gate is not kept yet."""
        entry = self._gates.get(adapter_id)
        return entry is not None and entry.unkept

    def not_kept(self) -> list[str]:
        """Every module whose gate's last change is not kept, by id."""
        return sorted(aid for aid, entry in self._gates.items() if entry.unkept)

    def unread(self) -> str | None:
        """Why no record of any module may be taken yet: the kept judgements are not read. None
        once they are. A batch is refused with this as its cause, and its module keeps it."""
        if self.judgements_read:
            return None
        return (
            f"the hub has not read its kept clock judgements (since "
            f"{self._unread_since.isoformat()}): {self._unread_cause}; it takes no record of any "
            "module until it has (FB-460)"
        )

    async def read(self) -> None:
        """Read what is kept, once. Returns at once when it is read.

        One read is in flight at a time, shared by every caller and shielded from a caller's
        cancellation; it is bounded by the store's own time limits. A batch waits on this, and on
        nothing the hub writes (law 5). A read that fails leaves the judgements not read, with its
        cause on :meth:`unread`, and is tried again at the next call. Once it succeeds, what is
        not kept is kept in the background (:meth:`keep`).
        """
        if self.judgements_read:
            return
        task = self._reading
        if task is None or task.done():
            task = asyncio.get_running_loop().create_task(
                self._read_once(), name="forge-clock-judgements-read"
            )
            self._reading = task
            task.add_done_callback(self._ended)
        await asyncio.shield(task)

    def keep(self) -> None:
        """Keep what is not kept, in the background. No request awaits it (law 5).

        One task at a time: it reads first if the judgements are not read yet, then writes every
        change not kept in one statement, each gate's judgement as it stands when the statement
        is sent, and goes round again while something changed meanwhile. It stops at the first
        answer the store does not give: what is not kept is shown so, and is written at the
        module's next probe and when the store answers again.
        """
        task = self._keeping
        if task is None or task.done():
            task = asyncio.get_running_loop().create_task(
                self._keep(), name="forge-clock-judgements-keep"
            )
            self._keeping = task
            task.add_done_callback(self._ended)

    @property
    def settling(self) -> asyncio.Task[None] | None:
        """The keeping in flight, if any: one a probe or the store's answering started."""
        return self._keeping

    async def settle(self) -> None:
        """Read, then keep until nothing is pending or the store fails: the hub's start, its stop
        and tests. No request calls this. With everything read and kept it asks the store
        nothing."""
        await self.read()
        if self.judgements_read and self.not_kept():
            self.keep()
        task = self._keeping
        if task is not None and not task.done():
            await asyncio.shield(task)

    async def close(self) -> None:
        """At the hub's stop, after its link has stopped: what is not kept is written once more,
        in one statement, and the store is no longer listened to. Whatever is still not kept is
        lost with this process, and the log says so.

        A round in flight is not waited for: it is cancelled, as the store's own time limit
        cancels one, and what it carried goes again with everything else in one statement
        (writing a judgement kept already changes nothing). So the stop is at most one read and
        one write, however many modules are pending."""
        self.on_change = None  # the link has stopped: there is nobody to tell
        keeping = self._keeping
        if keeping is not None and not keeping.done():
            keeping.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await keeping
        await self.settle()
        self.store.on_answering(None)
        if self.unread() is not None or self.not_kept():
            logger.error(
                "The hub stops with clock judgements not kept: %s (FB-460)",
                self.unread() or f"not written: {', '.join(self.not_kept())}",
            )

    def _ended(self, task: asyncio.Task[None]) -> None:
        if self._keeping is task:
            self._keeping = None
        if self._reading is task:
            self._reading = None
        if not task.cancelled() and (error := task.exception()) is not None:
            logger.error("Keeping the hub's clock judgements failed: %r", error, exc_info=error)

    def _answering(self) -> None:
        """The store answers again: read, if not read, and write what is not kept."""
        if not self.judgements_read or self.not_kept():
            self.keep()

    async def _read_once(self) -> None:
        try:
            kept = await self.store.read()
        except JudgementStoreError as exc:
            self._unread_cause = str(exc)
            return
        self._take_up(kept)
        if self.not_kept() or self._to_tell:
            self.keep()  # what changed is written and told in the background

    async def _keep(self) -> None:
        await self.read()
        while self.judgements_read:
            await self._tell()
            pending = [
                (aid, judgement)
                for aid in self.not_kept()
                if (judgement := self._gates[aid].judgement) is not None
            ]
            if not pending:
                return
            # the gates' judgements as they stand now, in one statement: a change that lands
            # while it is out stays not kept and goes in the next round
            try:
                await self.store.write([judgement for _aid, judgement in pending])
            except JudgementStoreError as exc:
                self._wrote_not([aid for aid, _j in pending], str(exc))
                self._to_tell.update(aid for aid, _j in pending)
                await self._tell()
                return
            for aid, judgement in pending:
                self._gates[aid].kept = judgement
            self._to_tell.update(aid for aid, _j in pending)
            if self._write_failure is not None and not self.not_kept():
                logger.info("Every clock judgement is kept again (FB-460)")
                self._write_failure = None
        await self._tell()

    async def _tell(self) -> None:
        """Announce each module whose standing changed outside its own request: at a read, or
        when a write landed or failed. The gates only decide: ``on_change`` announces."""
        told, self._to_tell = sorted(self._to_tell), set()
        if self.on_change is None:
            return
        for adapter_id in told:
            try:
                said = self.on_change(adapter_id)
                if inspect.isawaitable(said):
                    await said
            except Exception:
                logger.exception("Announcing the clock judgement of %s failed", adapter_id)

    def _wrote_not(self, modules: list[str], cause: str) -> None:
        if self._write_failure is None or self._write_failure[0] != cause:
            # once per cause: a store that is down is retried at every probe
            logger.error(
                "The clock judgements of %s are not kept, and are written again when the store "
                "answers: %s (FB-460)",
                ", ".join(modules),
                cause,
            )
        self._write_failure = (cause, self._now())

    def _take_up(self, kept: list[ClockJudgement]) -> None:
        """The judgements read: each is the standing of its module's gate, or, for a gate made
        while they were not read, held against it (the stricter wins). Every module this changes
        is told: each with a kept refusal, and each gate made while they were not read, whose
        ``kept`` is known from now on."""
        self._to_tell.update(self._gates)
        for judgement in kept:
            adapter_id = judgement.module_id
            entry = self._gates.get(adapter_id)
            if entry is None:
                gate = ClockGate(
                    spoke_clock_id(adapter_id),
                    tolerance_class=judgement.tolerance_class,
                    threshold=self.threshold,
                )
                gate.hold_to(judgement)
                entry = self._gates[adapter_id] = _SpokeGate(gate)
                entry.judgement, entry.kept, entry.restored = judgement, judgement, True
                if judgement.refused:
                    self._to_tell.add(adapter_id)
                    logger.warning(
                        "Spoke %s stays refused, %s since %s: kept by the hub before this start "
                        "(%s). Three good probes clear it (FB-460)",
                        adapter_id,
                        judgement.state,
                        judgement.since.isoformat(),
                        judgement.cause,
                    )
                continue
            entry.kept = judgement
            if not judgement.refused:
                continue  # this process's own judgement stands
            if entry.gate.hold_to(judgement):
                entry.judgement, entry.restored = judgement, True
                self._to_tell.add(adapter_id)
                logger.error(
                    "Spoke %s is refused by the hub's kept judgement, read after it was admitted "
                    "in this process: %s since %s (%s). Its Register and Ingest are refused until "
                    "three good probes (FB-460)",
                    adapter_id,
                    judgement.state,
                    judgement.since.isoformat(),
                    judgement.cause,
                )
            else:  # refused here too: its own state stands, since the earlier of the two
                entry.judgement = self._judged(adapter_id, entry.gate)
        self.judgements_read, self._read_at = True, self._now()
        self._unread_cause = ""
        logger.info(
            "The hub read %d kept clock judgements, %d of them refusals (FB-460)",
            len(kept),
            sum(1 for judgement in kept if judgement.refused),
        )

    def describe_judgements(self) -> dict[str, Any]:
        """Whether the kept judgements are read, since when or why not; what is not kept; and
        every module refused by its gate, also one that has not called this process yet."""
        failure = self._write_failure
        not_kept = self.not_kept()
        return {
            "store": self.store.name,
            # no record of any module is taken until they are read
            "read": self.judgements_read,
            "read_at": self._read_at.isoformat() if self._read_at is not None else None,
            "not_read_since": None if self.judgements_read else self._unread_since.isoformat(),
            "not_read_because": None if self.judgements_read else self._unread_cause,
            "not_kept": len(not_kept),
            "not_kept_modules": not_kept,
            "last_write_failure": (
                {"cause": failure[0], "at": failure[1].isoformat()} if failure is not None else None
            ),
            "refused": {
                aid: {
                    "state": entry.gate.state,
                    "cause": entry.gate.cause,
                    "since": entry.gate.since.isoformat() if entry.gate.since else None,
                    "restored": entry.restored,
                }
                for aid, entry in sorted(self._gates.items())
                if entry.gate.refused
            },
        }

    def state(self, adapter_id: str) -> str:
        entry = self._gates.get(adapter_id)
        return entry.gate.state if entry is not None else CLOCK_OK

    def refusal(self, adapter_id: str) -> ClockRefusedError | None:
        """The refusal ``adapter_id`` is under, or None while its clock is trusted."""
        entry = self._gates.get(adapter_id)
        if entry is None or not entry.gate.refused:
            return None
        gate = entry.gate
        return ClockRefusedError(f"{gate.state}: {gate.cause}", cause=gate.state.lower())

    def note_refused(self, adapter_id: str, cause: str) -> None:
        """Count one request of ``adapter_id`` refused under ``cause``."""
        entry = self._gates.get(adapter_id)
        if entry is not None:
            entry.refused_requests[cause] = entry.refused_requests.get(cause, 0) + 1

    def refused_requests(self, adapter_id: str) -> dict[str, int]:
        entry = self._gates.get(adapter_id)
        return dict(entry.refused_requests) if entry is not None else {}

    def describe_gate(self, adapter_id: str) -> dict[str, Any] | None:
        entry = self._gates.get(adapter_id)
        if entry is None:
            return None
        return {
            "clock_id": entry.gate.clock_id,
            **entry.gate.describe(),
            "last_round_trip_seconds": entry.last_round_trip_seconds,
            "last_probe_at": (
                entry.last_probe_at.isoformat() if entry.last_probe_at is not None else None
            ),
            "refused_requests": dict(entry.refused_requests),
            # FB-520: when the hub last judged a new reading of the module's clock, by the hub's
            # clock, and how long one stays current for it (three of its declared probe
            # intervals; None until a Register of the module declares its interval)
            "last_reading_at": (
                entry.reading_judged_at.isoformat() if entry.reading_judged_at is not None else None
            ),
            "reading_good_for_seconds": (
                entry.reading_good_for_seconds if entry.probe_interval_seconds is not None else None
            ),
            # FB-460: whether the standing came from the hub's store when it was read (until
            # this process changes it); whether the store holds it: False while its last change
            # is not written (lost with the process; written again at the next probe and when
            # the store answers), True once read with nothing pending, None (not known) before
            # the read with nothing pending; and whether the hub has read what is kept
            "restored": entry.restored,
            "kept": False if entry.unkept else (True if self.judgements_read else None),
            "judgements_read": self.judgements_read,
        }

    def refused(self) -> dict[str, str]:
        """Every refused spoke with the state it is in."""
        return {aid: e.gate.state for aid, e in self._gates.items() if e.gate.refused}

    def describe(self) -> dict[str, Any]:
        return {
            "min_probe_interval_seconds": self.min_probe_interval_seconds,
            "threshold_probes": self.threshold,
            "refused": self.refused(),
            "judgements": self.describe_judgements(),
            "spokes": {aid: self.describe_gate(aid) for aid in sorted(self._gates)},
        }


# ---------------------------------------------------------------------------
# Source stamps are never invented (one clock, FB-088; D-9 step 1)
# ---------------------------------------------------------------------------

#: ``source_clock`` when Forge's own read time stands in for a stamp the protocol does
#: not carry: the one-clock record's origin ``forge`` (P-4), allowed by the owner (Q-3).
FORGE_CLOCK = "forge"
#: The origins a connection may declare for the clock that stamps its values (P-4):
#: ``device`` (the PLC, or a PLC-embedded server), ``server`` (the host that stamps at
#: poll: Kepware, Ignition, an IT system's own server), ``edge`` (a Sparkplug edge node)
#: or ``forge`` (nothing on the wire carries a stamp; Forge's read time is the only one).
SOURCE_TIMESTAMP_ORIGINS: tuple[str, ...] = ("device", "server", "edge", FORGE_CLOCK)
#: The shape of ``RecordTimestamp.source_clock``: ``forge`` or ``<origin>:<name>``.
SOURCE_CLOCK_PATTERN = r"^(forge|(device|server|edge):\S+)$"
#: The cause an adapter counts a refused stampless value under (``AdapterHealth.refusals``).
SOURCE_STAMP_MISSING = "source_stamp_missing"


class SourceStampMissingError(ValueError):
    """A value arrived without a source timestamp and nothing may stand in for it.

    Forge never invents a source time (FB-088, the first step of the signed one-clock
    record). A connection whose protocol carries no stamp declares
    ``source_timestamp_origin: forge``; then Forge's own read time is recorded as the
    stamp, marked ``source_clock=forge`` with the poll bound as its uncertainty.
    Without that declaration the value is refused. The refusal is never silent (owner,
    2026-11-03): the adapter counts it on its health (``refusals``, ``last_refusal``,
    ``records_failed``), names the cause, goes DEGRADED, and the hub shows it on the
    API, the CLI and forge-display.
    """

    cause = SOURCE_STAMP_MISSING

    def __init__(
        self,
        *,
        adapter_id: str,
        connection: str | None = None,
        tag_path: str | None = None,
        detail: str | None = None,
    ) -> None:
        self.adapter_id = adapter_id
        self.connection = connection
        self.tag_path = tag_path
        where = ", ".join(
            part
            for part in (
                f"connection {connection}" if connection else "",
                f"tag {tag_path}" if tag_path else "",
            )
            if part
        )
        super().__init__(
            f"{adapter_id}: a value{' on ' + where if where else ''} arrived without a source "
            f"timestamp{' (' + detail + ')' if detail else ''}; the connection does not declare "
            "source_timestamp_origin: forge, and Forge does not invent one (one clock, FB-088)"
        )


TIME_GOVERNANCE_CONFLICT = "time_governance_conflict"


class TimeGovernanceConflictError(ValueError):
    """A connection parameter contradicts the spoke's FACTS ``time_governance`` declaration.

    The FACTS section is the governed declaration (one-clock record P-7, FB-090): the
    owner approved its hash. A ``source_timestamp_origin`` parameter naming a different
    origin would move the declaration out from under governance, so the adapter refuses
    the configuration rather than let either side win silently (owner, 2026-11-03). A
    parameter that repeats the declaration is accepted; the parameter itself retires once
    registration refuses a manifest without the section (FB-093).
    """

    cause = TIME_GOVERNANCE_CONFLICT

    def __init__(self, *, adapter_id: str, declared: str, configured: str) -> None:
        self.adapter_id = adapter_id
        self.declared = declared
        self.configured = configured
        super().__init__(
            f"{adapter_id}: the connection parameters declare source_timestamp_origin: "
            f"{configured}, but the FACTS time_governance declaration says {declared}; the "
            "governed declaration stands and the configuration is refused (one clock, FB-090)"
        )


@dataclass(frozen=True)
class SourceStamp:
    """The resolved source stamp of one value: what goes on ``RecordTimestamp`` (P-3)."""

    source_time: datetime
    source_clock: str | None
    source_uncertainty_seconds: float | None
    source_time_as_sent: datetime | None = None
    source_offset_seconds: float | None = None
    time_quality: TimeQuality | None = None

    def timestamp_fields(self) -> dict[str, Any]:
        """The ``RecordTimestamp`` keyword arguments this stamp fills."""
        return {
            "source_time": self.source_time,
            "source_time_as_sent": self.source_time_as_sent,
            "source_clock": self.source_clock,
            "source_offset_seconds": self.source_offset_seconds,
            "source_uncertainty_seconds": self.source_uncertainty_seconds,
            "time_quality": self.time_quality,
        }


def source_clock_name(origin: str | None, connection: str | None = None) -> str | None:
    """``RecordTimestamp.source_clock`` for a declared origin.

    ``forge`` stays ``forge``; ``device``, ``server`` and ``edge`` name the connection
    (``device:WHK01``) and give None when there is no connection name to attach. None
    stays None (the connection has not declared its origin). Any other origin is a
    configuration error and raises ``ValueError``.
    """
    if origin is None:
        return None
    if origin not in SOURCE_TIMESTAMP_ORIGINS:
        msg = f"source_timestamp_origin must be one of {SOURCE_TIMESTAMP_ORIGINS}; got {origin!r}"
        raise ValueError(msg)
    if origin == FORGE_CLOCK:
        return FORGE_CLOCK
    return f"{origin}:{connection}" if connection else None


def resolve_source_stamp(
    stamp: datetime | None,
    *,
    origin: str | None,
    read_at: datetime,
    poll_bound_seconds: float | None = None,
    adapter_id: str,
    connection: str | None = None,
    tag_path: str | None = None,
    detail: str | None = None,
    sampling_bound_seconds: float | None = None,
) -> SourceStamp:
    """The source stamp of one value, never invented (FB-088).

    ``stamp`` is what the source sent: None when it sent nothing, or something that
    did not parse (``detail`` says which). With a stamp, that is the source time and
    ``source_clock`` names the declared origin's clock (None while undeclared; a
    connection declared ``forge`` that nevertheless sends stamps keeps them, the
    declaration-against-wire check is FB-094's). Nothing is corrected here: a stamp of a
    controller's clock is corrected and judged by the module that reads that clock
    (``forge_core.clock_judgement``, FB-389), which says what the time is worth and, when
    it is not reliable, why (FB-420). The estimate this function once took was left with
    no caller by FB-389 and is gone (FB-416).
    Without a stamp, only a connection declared ``origin: forge`` may stand in:
    ``read_at``, Forge's own clock when it read the value, becomes the source time,
    ``source_clock`` is ``forge`` and ``poll_bound_seconds`` is recorded as the
    uncertainty. Anything else raises :class:`SourceStampMissingError`, which the
    adapter counts on its health.

    Two bounds (one-clock record P-6): ``sampling_bound_seconds`` is how far a stamp
    the source applied at poll may sit from the occurrence (an OT tag's scan or poll
    interval; None for an event the source stamped at the instant), and goes on every
    stamped value, added to the clock's bound once corrected; ``poll_bound_seconds`` is
    the bound on Forge's own read time when it stands in.
    """
    if stamp is not None:
        # passed through as it came: RecordTimestamp is the one-clock gate (a naive stamp
        # fails there with the field named)
        clock_name = source_clock_name(origin, connection) if origin != FORGE_CLOCK else None
        return SourceStamp(stamp, clock_name, sampling_bound_seconds, source_time_as_sent=stamp)
    if origin == FORGE_CLOCK:
        return SourceStamp(read_at, FORGE_CLOCK, poll_bound_seconds)
    source_clock_name(origin, connection)  # an unknown origin is a configuration error
    raise SourceStampMissingError(
        adapter_id=adapter_id, connection=connection, tag_path=tag_path, detail=detail
    )
