"""A value's time, judged between the readings of its clock around it (FB-389).

The design and its laws are in ``docs/decisions/ordering-events-across-clocks.md``, signed by
the owner on 2026-12-01. In short: Forge never states a wrong order of two events (L-1), and
the true time of a value lies within its stored time plus or minus its margin (L-2), for every
clock whose rate stays within the drift bound.

Why a value is judged *after* the fact. At the moment a value is read, Forge cannot know
whether the clock that stamped it was set since it was last read. A live estimate is then
wrong by the whole step while claiming a margin of milliseconds; an adversarial review of the
first design showed up to 6,234 pairs of events put in the wrong order that way. So a value
waits for the first reading of its clock taken after the value arrived, and is judged by the
reading before it and the reading after it:

* two readings that agree within what the clock can drift bound the clock across the value,
  and the value gets an honest margin;
* two that do not agree mean something happened between them (the clock was set, slewed
  faster than the bound, or misread); and more than one pair of readings that could hold the
  stamp means the clock was set back and repeated its own times. Either way the value is kept,
  with a margin that covers every possibility, and marked not reliable for sequence. Nothing
  is ever dropped for its clock (O-6).

The wait is in Forge's time, never in the clock's own: after a clock is set back, a stamp can
look older than the last reading and still be newer.

A reading is one exchange with the clock: Forge's time when the request left, the clock's
time, Forge's time when the answer came. Its own uncertainty is half the round trip plus the
granularity of the time the server gives (a ``CurrentTime`` refreshed once a second is good to
a second). This module judges; it does not read a clock, and it holds no clock but the one it
is given readings of.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any

from forge_core.clock import require_utc

#: NTP's own limit on how fast it slews a clock (RFC 5905, Appendix A: ``MAXFREQ 500e-6``).
#: A bound of 100 parts per million broke the margin under an ordinary NTP slew.
DRIFT_BOUND = 500e-6
#: Readings in a row without a time before a clock is unreadable, and with one before it is
#: readable again (the signed one-clock record, P-5).
UNREADABLE_AFTER = 3
#: How long readings are kept: a value can be judged only while the readings around it are.
KEEP_SECONDS = 3600.0


class Condition(StrEnum):
    """What can be said of a clock now. A closed list."""

    #: Never read: nothing of its values is delivered and nothing is written (L-3).
    UNREAD = "UNREAD"
    #: Its last readings agree and give margins within its class.
    STEADY = "STEADY"
    #: Its readings disagree, or give margins wider than its class: a fault, shown and
    #: alarmed until fixed; its values are kept and marked not reliable (O-5, O-6).
    WIDE = "WIDE"
    #: Three readings in a row without a time: its values are not delivered (O-4).
    UNREADABLE = "UNREADABLE"


class Doubt(StrEnum):
    """Why a value's time is not reliable for sequence: a closed list, so that values stored
    as not reliable can be counted, alarmed and followed up by cause (FB-420)."""

    #: Two readings either side of it disagree: the clock was set, slewed or misread.
    MOVED = "the clock moved between two readings"
    #: The clock repeated the stamp's time after it was set back: more than one stretch could
    #: hold it.
    REPEATED = "the clock repeated a time after it was set back"
    #: The readings agree, but the margin is wider than the clock's class.
    TOO_WIDE = "the margin is wider than the class"
    #: Stamped before the oldest reading kept: whether the clock was set before is not known.
    BEFORE_READINGS = "stamped before the clock's oldest kept reading"
    #: The stamp puts the value after it reached Forge: not the clock read.
    AFTER_ARRIVAL = "the stamp puts the value after its arrival"
    #: Let go before a reading after it came (the clock could not be read, a full room, a
    #: module that stopped, a collect).
    NO_READING_AFTER = "judged without a reading after it"
    #: The value's other stamp shows another clock stamped it than the one read.
    OTHER_CLOCK = "stamped by another clock than the one read"


@dataclass(frozen=True)
class Reading:
    """One exchange with a clock, in Forge's time and the clock's."""

    sent: datetime  # Forge's time when the request left
    clock: datetime  # the clock's own time, as it answered
    received: datetime  # Forge's time when the answer came
    granularity_seconds: float = 0.0  # how coarse the server's time is

    def __post_init__(self) -> None:
        for name in ("sent", "clock", "received"):
            require_utc(getattr(self, name), field=f"reading {name}")
        if self.received < self.sent:
            msg = "a reading's answer came before its request left"
            raise ValueError(msg)
        if self.granularity_seconds < 0:
            msg = "a granularity is not negative"
            raise ValueError(msg)

    @property
    def at(self) -> float:
        """The middle of the exchange, in Forge's time (seconds since the epoch)."""
        return (self.sent.timestamp() + self.received.timestamp()) / 2

    @property
    def offset_seconds(self) -> float:
        """The clock minus Forge, at the middle of the exchange (the FB-089 sign)."""
        return self.clock.timestamp() - self.at

    @property
    def uncertainty_seconds(self) -> float:
        round_trip = self.received.timestamp() - self.sent.timestamp()
        return round_trip / 2 + self.granularity_seconds


@dataclass(frozen=True)
class Judgement:
    """A value's time, as far as Forge knows it."""

    source_time: datetime  # in Forge's time: the stamp less the offset
    offset_seconds: float  # the offset taken off (the clock minus Forge)
    margin_seconds: float  # the true time is within source_time plus or minus this
    reliable: bool  # reliable for sequence: one pair of readings, agreeing, within the class
    cause: str | None = None  # why it is not reliable
    doubt: Doubt | None = None  # the same, as one of a closed list


@dataclass(frozen=True)
class _Point:
    at: float  # Forge's time, seconds since the epoch
    offset: float
    uncertainty: float
    sent: float  # Forge's time when its request left: the server read its clock after this


@dataclass(frozen=True)
class _Bracket:
    low: float  # the least the offset can be
    high: float  # the most
    agree: bool  # the two readings can both be true of one clock that drifts within the bound
    moved: float  # how far the offset moved between them
    apart: float  # how far apart they were, in Forge's time


def _seconds(moment: datetime) -> float:
    return require_utc(moment, field="time").timestamp()


class ClockJudge:
    """Judges the values one clock stamped, by the readings of that clock.

    ``tolerance_seconds`` is the class the clock is held to (T0: 10 ms). ``drift_bound`` is the
    fastest the clock may run fast or slow; tighter than NTP's 500 ppm only for a clock
    declared to be disciplined more tightly.
    """

    def __init__(
        self,
        clock_id: str,
        *,
        tolerance_seconds: float,
        drift_bound: float = DRIFT_BOUND,
        keep_seconds: float = KEEP_SECONDS,
    ) -> None:
        if tolerance_seconds <= 0 or drift_bound < 0 or keep_seconds <= 0:
            msg = "a tolerance and a keep time are positive, a drift bound is not negative"
            raise ValueError(msg)
        self.clock_id = clock_id
        self.tolerance_seconds = tolerance_seconds
        self.drift_bound = drift_bound
        self.keep_seconds = keep_seconds
        self._points: list[_Point] = []
        #: The Forge time of each reading, for finding the one before a value's arrival.
        self._ats: list[float] = []
        #: The Forge time each reading's request left. Only a reading whose request left after
        #: a value arrived was surely taken after it: the server can read its clock anywhere in
        #: the exchange, so a reading in flight when the value arrived may have read it before
        #: the value was stamped (found by the attack on FB-389 part 2).
        self._sents: list[float] = []
        #: For each pair of readings (j, j + 1): the latest clock time any pair up to it can
        #: have stamped. A search back stops where this falls below a stamp: no earlier pair
        #: can hold it. Dropping old readings keeps it high, which only searches more.
        self._reach: list[float] = []
        self._missed = 0
        self._good = 0
        self._unreadable = False
        self._cause_missed: str | None = None
        self._condition = Condition.UNREAD
        self._since: datetime | None = None
        self._cause: str | None = None

    # -- readings ---------------------------------------------------------------

    def observe(self, reading: Reading) -> Condition:
        """Take one reading of the clock. Returns the clock's condition after it."""
        point = _Point(
            reading.at,
            reading.offset_seconds,
            reading.uncertainty_seconds,
            reading.sent.timestamp(),
        )
        if self._points and point.at <= self._points[-1].at:
            msg = "readings are taken in order of Forge's time"
            raise ValueError(msg)
        if self._points:
            high = self._span(self._points[-1], point)[1]
            self._reach.append(max(high, self._reach[-1]) if self._reach else high)
        self._points.append(point)
        self._ats.append(point.at)
        self._sents.append(point.sent)
        cutoff = point.at - self.keep_seconds
        while len(self._points) > 2 and self._points[1].at < cutoff:
            del self._points[0]
            del self._ats[0]
            del self._sents[0]
            del self._reach[0]
        self._missed = 0
        self._good += 1
        if self._unreadable and self._good >= UNREADABLE_AFTER:
            self._unreadable = False
        return self._judge_condition(reading.received)

    def missed(self, cause: str, at: datetime) -> Condition:
        """A probe that brought no time: no value, a timeout, an error (FB-411)."""
        self._missed += 1
        self._good = 0
        self._cause_missed = cause
        if self._missed >= UNREADABLE_AFTER:
            self._unreadable = True
        return self._judge_condition(at)

    # -- a value ----------------------------------------------------------------

    def judge(self, stamp: datetime, received: datetime) -> Judgement | None:
        """The time of a value the clock stamped ``stamp`` and that reached Forge at
        ``received``, or None while no reading taken after it exists (it waits): a reading
        whose request left after the value arrived."""
        s, arrived = _seconds(stamp), _seconds(received)
        if not self._points or self._points[-1].sent < arrived:
            return None
        found = self._candidates(s, arrived)
        if not found:
            return self._no_later_than(self._older_than_kept(stamp, s), received)
        return self._no_later_than(self._verdict(stamp, found), received)

    def judge_without_next(
        self, stamp: datetime, received: datetime, cause: str
    ) -> Judgement | None:
        """The time of a value no reading after it will judge, or None if the clock was
        never read.

        For a value that waited when the clock could no longer be read, when its waiting
        room was full, or that was asked for before the next reading. It is never reliable
        and ``cause`` says why. Its margin reaches from the readings before it by the drift
        bound: it holds the truth for a clock that kept within the bound, which is all
        Forge can know without a reading after the value (L-2's own precondition).
        """
        s, arrived = _seconds(stamp), _seconds(received)
        if not self._points:
            return None
        found = self._candidates(s, arrived)
        last = self._points[max(0, bisect_right(self._ats, arrived) - 1)]
        if s >= last.at + last.offset - last.uncertainty:
            after = max(0.0, s - last.offset - last.at) + last.uncertainty
            found.append(
                _Bracket(
                    last.offset - last.uncertainty - self.drift_bound * after,
                    last.offset + last.uncertainty + self.drift_bound * after,
                    True,
                    0.0,
                    0.0,
                )
            )
        judged = self._older_than_kept(stamp, s) if not found else self._verdict(stamp, found)
        judged = self._no_later_than(judged, received)
        # Never reliable, and the caller's cause first: it says why it went without a reading
        # after it (the clock could not be read, the room was full, the module stopped).
        said = cause if judged.cause is None else f"{cause}; {judged.cause}"
        return Judgement(
            judged.source_time,
            judged.offset_seconds,
            judged.margin_seconds,
            False,
            said,
            Doubt.NO_READING_AFTER,
        )

    def _no_later_than(self, judged: Judgement, received: datetime) -> Judgement:
        """A value cannot have happened after it reached Forge. A judged time whose whole
        margin lies after the arrival was not stamped by the clock read, or by one within the
        drift bound (a clock set back before the value, a stamp from another clock): it is
        not reliable, and its margin reaches back to the arrival (found by the attack on
        FB-389 part 2: a stamp an hour ahead was stored an hour after it arrived, its margin
        near zero and its cause "older than kept")."""
        late = (judged.source_time - received).total_seconds() - judged.margin_seconds
        if late <= 0:
            return judged
        return Judgement(
            judged.source_time,
            judged.offset_seconds,
            judged.margin_seconds + late,
            False,
            f"the stamp puts the value {late:.3f} s after it reached Forge: it was not made by "
            "the clock read",
            Doubt.AFTER_ARRIVAL,
        )

    def _candidates(self, s: float, arrived: float) -> list[_Bracket]:
        """Every pair of readings, the first taken no later than the value arrived, whose
        clock times can hold the stamp, whichever offset held: after a step back a pair's
        span repeats times the clock had already used."""
        found: list[_Bracket] = []
        # The pairs up to the first reading whose request left after the value arrived: the
        # readings in flight when it arrived pair with it too (L-3, the waiting half).
        last = min(bisect_left(self._sents, arrived) - 1, len(self._points) - 2)
        for j in range(last, -1, -1):
            if self._reach[j] < s:
                break  # no pair up to here can have stamped it
            a, b = self._points[j], self._points[j + 1]
            low, high = self._span(a, b)
            if low <= s <= high:
                found.append(self._bracket(s, a, b))
        return found

    def _span(self, a: _Point, b: _Point) -> tuple[float, float]:
        """The clock times the clock can have shown between readings ``a`` and ``b``: from the
        start of ``a``'s exchange to the end of ``b``'s, at any offset either reading allows,
        widened by the drift across the pair. Each offset is taken with its own uncertainty:
        a clock set just after the server read it for ``a`` shows ``b``'s offset from inside
        ``a``'s exchange (found when the proof gained steps inside an exchange, FB-389 part 2)."""
        drift = self.drift_bound * (b.at - a.at)
        low = (a.at - a.uncertainty) + min(a.offset - a.uncertainty, b.offset - b.uncertainty)
        high = (b.at + b.uncertainty) + max(a.offset + a.uncertainty, b.offset + b.uncertainty)
        return low - drift, high + drift

    def _verdict(self, stamp: datetime, found: list[_Bracket]) -> Judgement:
        low = min(one.low for one in found)
        high = max(one.high for one in found)
        offset, margin = (low + high) / 2, (high - low) / 2
        cause, doubt = None, None
        if len(found) > 1:
            doubt = Doubt.REPEATED
            cause = (
                f"the clock repeated this time: it was set back, and the stamp could belong to "
                f"{len(found)} stretches of its readings"
            )
        elif not found[0].agree:
            doubt = Doubt.MOVED
            cause = (
                f"the clock moved {found[0].moved:+.6f} s between two readings "
                f"{found[0].apart:.3f} s apart, more than it can drift: it was set, slewed "
                "or misread"
            )
        elif margin > self.tolerance_seconds:
            doubt = Doubt.TOO_WIDE
            cause = (
                f"the margin is {margin * 1000:.3f} ms, wider than the class's "
                f"{self.tolerance_seconds * 1000:g} ms"
            )
        return Judgement(
            source_time=stamp - timedelta(seconds=offset),
            offset_seconds=offset,
            margin_seconds=margin,
            reliable=cause is None,
            cause=cause,
            doubt=doubt,
        )

    def _bracket(self, s: float, a: _Point, b: _Point) -> _Bracket:
        """What the offset can be for a value stamped ``s`` between readings ``a`` and ``b``.

        The span of both readings' windows, each widened by the drift over its distance from
        the value: not where the two overlap. The overlap would hold only for a clock that ran
        on without a step between them, and a step smaller than the readings' own uncertainty
        cannot be seen (with a coarse server, up to the sum of their granularities). Whichever
        side of an unseen step the value fell, the span holds it. Readings that do not agree
        show a step that is seen; the span is the same, and the value is not reliable.
        """
        moved, apart = b.offset - a.offset, b.at - a.at
        agree = abs(moved) <= a.uncertainty + b.uncertainty + self.drift_bound * apart
        if agree:
            # Where the value lies in Forge's time, about: the stamp less reading a's offset.
            # The true offset can differ from that by an unseen step (up to both readings'
            # uncertainty) and the drift across the pair, so each distance is taken at its
            # longest.
            guess = s - a.offset
            slack = a.uncertainty + b.uncertainty + self.drift_bound * apart
            from_a = max(0.0, guess - a.at + slack)
            from_b = max(0.0, b.at - guess + slack)
        else:
            # A step between them: the stamp says nothing sure of where the value lies in the
            # pair, so it can be anywhere in it (found when the proof gained steps inside an
            # exchange, FB-389 part 2: a guess by a's offset put it a step's length wrong).
            from_a = from_b = apart + a.uncertainty + b.uncertainty
        low = min(
            a.offset - a.uncertainty - self.drift_bound * from_a,
            b.offset - b.uncertainty - self.drift_bound * from_b,
        )
        high = max(
            a.offset + a.uncertainty + self.drift_bound * from_a,
            b.offset + b.uncertainty + self.drift_bound * from_b,
        )
        return _Bracket(low, high, agree, moved, apart)

    def _older_than_kept(self, stamp: datetime, s: float) -> Judgement:
        """A stamp before every reading kept: bounded from the oldest one, never reliable."""
        oldest = self._points[0]
        back = max(0.0, oldest.at - (s - oldest.offset))
        margin = oldest.uncertainty + self.drift_bound * back
        return Judgement(
            source_time=stamp - timedelta(seconds=oldest.offset),
            offset_seconds=oldest.offset,
            margin_seconds=margin,
            reliable=False,
            doubt=Doubt.BEFORE_READINGS,
            cause=(
                f"the stamp is {back:.3f} s older than the clock's oldest kept reading: whether "
                "the clock was set before it is not known"
            ),
        )

    # -- the clock's condition ----------------------------------------------------

    def _judge_condition(self, at: datetime) -> Condition:
        if self._unreadable:
            condition, cause = (
                Condition.UNREADABLE,
                f"{UNREADABLE_AFTER} readings in a row brought no time: {self._cause_missed}",
            )
        elif not self._points:
            condition, cause = Condition.UNREAD, None
        elif len(self._points) == 1:
            only = self._points[0]
            wide = only.uncertainty > self.tolerance_seconds
            condition = Condition.WIDE if wide else Condition.STEADY
            cause = self._too_wide(only.uncertainty) if wide else None
        else:
            a, b = self._points[-2], self._points[-1]
            middle = (a.at + b.at) / 2
            bracket = self._bracket(middle + (a.offset + b.offset) / 2, a, b)
            margin = (bracket.high - bracket.low) / 2
            if not bracket.agree:
                condition = Condition.WIDE
                cause = (
                    f"the clock moved {bracket.moved:+.6f} s between its last two readings "
                    f"{bracket.apart:.3f} s apart, more than it can drift"
                )
            elif margin > self.tolerance_seconds:
                condition, cause = Condition.WIDE, self._too_wide(margin)
            else:
                condition, cause = Condition.STEADY, None
        if condition is not self._condition:
            self._since = at
        self._condition, self._cause = condition, cause
        return condition

    def _too_wide(self, margin: float) -> str:
        return (
            f"the margin is {margin * 1000:.3f} ms, wider than the class's "
            f"{self.tolerance_seconds * 1000:g} ms: readings too far apart, or the server's "
            "time too coarse"
        )

    @property
    def condition(self) -> Condition:
        return self._condition

    def describe(self) -> dict[str, Any]:
        """The measured part of the clock's time-contract entry (O-2, O-9)."""
        last = self._points[-1] if self._points else None
        interval = None
        if len(self._points) > 1:
            gaps = sorted(b.at - a.at for a, b in zip(self._points, self._points[1:], strict=False))
            interval = gaps[len(gaps) // 2]
        return {
            "clock_id": self.clock_id,
            "condition": self._condition.value,
            "since": self._since.isoformat() if self._since is not None else None,
            "cause": self._cause,
            "offset_seconds": last.offset if last is not None else None,
            "reading_uncertainty_seconds": last.uncertainty if last is not None else None,
            "reading_interval_seconds": interval,
            "readings_kept": len(self._points),
            "tolerance_seconds": self.tolerance_seconds,
            "drift_bound": self.drift_bound,
            "last_reading_at": (
                datetime.fromtimestamp(last.at, tz=UTC).isoformat() if last is not None else None
            ),
        }
