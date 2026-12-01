"""Exhaustive: a judged time holds the truth, and no two values are ordered wrongly (FB-389).

The laws of ``docs/decisions/ordering-events-across-clocks.md``, signed 2026-12-01:

* **L-2** The true time of a value lies within its stored time plus or minus its margin, for
  every clock whose rate stays within the drift bound.
* **L-1** Forge says one value came first only when their margins do not overlap, and is then
  never wrong. (It follows from L-2; it is checked on its own all the same.)
* **L-3, the waiting half** A value is never judged before a reading of its clock taken after
  the value arrived.

Every sequence of ``DEPTH`` intervals between readings is played against the real
``ClockJudge``. In each interval the clock does one of six things (holds steady, drifts fast or
slow at exactly the bound, is set forward or back in the middle of the interval, or the reading
that ends the interval is missing), and the reading that ends it errs to one side or the other
by nearly all of its own uncertainty. Values occur early and late in every interval, and arrive
at once or two and a half intervals late. A truth model knows the clock's offset at every
instant; after the run every value that was judged is held to L-2, every pair to L-1.

A second world has a server whose time is coarse: a reading can be up to its granularity stale.

Six broken judges, each the shape of a fault the review of 2026-11-30 found or one the design
rules out, must each be caught.
"""

from __future__ import annotations

import os
from bisect import bisect_right
from datetime import UTC, datetime, timedelta
from itertools import combinations, pairwise, product

import pytest

from forge_core.clock_judgement import DRIFT_BOUND, ClockJudge, Judgement, Reading

DEPTH = int(os.getenv("FORGE_CLOCK_JUDGEMENT_DEPTH", "4"))
EPOCH = datetime(2026, 12, 1, tzinfo=UTC)
INTERVAL = 1.0  # seconds between readings: the signed default (O-8)
HALF_TRIP = 0.0005  # half of a 1 ms round trip
TOLERANCE = 0.010  # T0
START = 0.3  # the clock starts 0.3 s ahead
STEP = 0.4  # the size of a step, either way
EARLY, LATE = 0.2, 0.7  # where in an interval values occur
DELAYS = (0.0, 2.5 * INTERVAL)  # how late a value arrives
SLACK = 1e-9  # floating point, nothing more

BEHAVIOURS = (
    "steady",
    "fast",
    "slow",
    "set forward",
    "set back",
    "set forward late",
    "set back late",
    "missing",
)
#: Where a step falls: the middle of the interval, or late: inside the exchange of the reading
#: that ends it, after the server may already have read its clock for that reading.
SET = {"set forward": STEP, "set back": -STEP, "set forward late": STEP, "set back late": -STEP}
ERRORS = (-0.9, 0.9)  # a reading errs by this share of its own uncertainty
GRANULAR = 0.2  # the coarse world: a server whose time is good to 0.2 s


def at(seconds: float) -> datetime:
    return EPOCH + timedelta(seconds=seconds)


class Truth:
    """A clock's true offset at every instant, for one sequence of behaviours."""

    def __init__(self, behaviours: tuple[str, ...]) -> None:
        self.behaviours = behaviours

    def offset(self, t: float) -> float:
        value = START
        for k, behaviour in enumerate(self.behaviours):
            begin = k * INTERVAL
            if t <= begin:
                break
            span = min(t, begin + INTERVAL) - begin
            if behaviour == "fast":
                value += DRIFT_BOUND * span
            elif behaviour == "slow":
                value -= DRIFT_BOUND * span
            elif behaviour in SET:
                when = INTERVAL - HALF_TRIP / 2 if behaviour.endswith("late") else INTERVAL / 2
                if t > begin + when:
                    value += SET[behaviour]
        return value


def play(
    behaviours: tuple[str, ...],
    errors: tuple[float, ...],
    judge_type: type[ClockJudge] = ClockJudge,
    *,
    granularity: float = 0.0,
    declared: float | None = None,
) -> str | None:
    """One sequence against a judge. Returns what broke a law, or None."""
    truth = Truth(behaviours)
    judge = judge_type(
        "device:PACK01",
        tolerance_seconds=TOLERANCE,
        drift_bound=DRIFT_BOUND,
    )
    stated = granularity if declared is None else declared

    def reading(t: float, error: float) -> Reading:
        # The server reads its clock somewhere in the exchange: ``error`` says where, and the
        # offset Forge computes is the clock there less the middle of the exchange.
        measured = truth.offset(t + error * HALF_TRIP) + error * HALF_TRIP
        if granularity:
            # a coarse server: its time is up to its granularity old, never newer
            measured -= granularity * (0.5 - error / 1.8)
        return Reading(
            sent=at(t - HALF_TRIP),
            clock=at(t + measured),
            received=at(t + HALF_TRIP),
            granularity_seconds=stated,
        )

    values = []  # (occurred, stamp, arrived)
    for k in range(len(behaviours)):
        for share, delay in product((EARLY, LATE, INSIDE), DELAYS):
            occurred = (k + share) * INTERVAL
            values.append((occurred, occurred + truth.offset(occurred), occurred + delay))

    judged: list[tuple[float, Judgement]] = []
    waiting = list(values)
    judge.observe(reading(0.0, ERRORS[0]))
    last_reading = 0.0
    last_sample = ERRORS[0] * HALF_TRIP  # when the server read its clock for that reading
    for k, (behaviour, error) in enumerate(zip(behaviours, errors, strict=True)):
        now = (k + 1) * INTERVAL
        if behaviour != "missing":
            judge.observe(reading(now, error))
            last_reading = now
            last_sample = now + error * HALF_TRIP
        still = []
        for occurred, stamp, arrived in waiting:
            if arrived > now:
                still.append((occurred, stamp, arrived))
                continue
            answer = judge.judge(at(stamp), at(arrived))
            if answer is None:
                still.append((occurred, stamp, arrived))
                continue
            if last_reading < arrived:
                return (
                    f"interval {k}: a value that arrived at {arrived:.2f} s was judged with no "
                    "reading after it"
                )
            judged.append((occurred, answer))
        waiting = still

    # What no reading after it will judge: released as a clock that could no longer be read
    # leaves it. Its margin holds the truth for a clock that kept within the drift bound
    # after its last reading was taken (the server read its clock then, which can be before
    # the middle of the exchange), L-2's own precondition; it is never reliable.
    last_steady = all(step <= last_sample for step in step_times(behaviours))
    for occurred, stamp, arrived in waiting:
        answer = judge.judge_without_next(at(stamp), at(arrived), "the clock was not read again")
        if answer is None:
            return "a value waiting on a clock that was read could not be released"
        if answer.reliable:
            return "a value released without a reading after it was marked reliable"
        if last_steady and occurred > last_reading:
            judged.append((occurred, answer))

    for occurred, answer in judged:
        stored = (answer.source_time - EPOCH).total_seconds()
        if abs(stored - occurred) > answer.margin_seconds + SLACK:
            return (
                f"L-2: a value that occurred at {occurred:.2f} s was stored at {stored:.6f} s "
                f"with a margin of {answer.margin_seconds:.6f} s (reliable={answer.reliable})"
            )
        if answer.reliable and answer.margin_seconds > TOLERANCE + SLACK:
            return "a value was marked reliable with a margin wider than its class"
    for (true_a, a), (true_b, b) in combinations(judged, 2):
        stored_a = (a.source_time - EPOCH).total_seconds()
        stored_b = (b.source_time - EPOCH).total_seconds()
        if stored_a + a.margin_seconds < stored_b - b.margin_seconds and true_a > true_b:
            return f"L-1: values at {true_a:.2f} s and {true_b:.2f} s were ordered wrongly"
        if stored_b + b.margin_seconds < stored_a - a.margin_seconds and true_b > true_a:
            return f"L-1: values at {true_b:.2f} s and {true_a:.2f} s were ordered wrongly"
    return None


#: A value that happens, and can arrive, inside the exchange of the reading that ends its
#: interval: after a late step, before the middle of that reading.
INSIDE = 1 - HALF_TRIP / (4 * INTERVAL)


def step_times(behaviours: tuple[str, ...]) -> list[float]:
    return [
        k * INTERVAL + (INTERVAL - HALF_TRIP / 2 if b.endswith("late") else INTERVAL / 2)
        for k, b in enumerate(behaviours)
        if b in SET
    ]


def one_step_between_readings(behaviours: tuple[str, ...], errors: tuple[float, ...]) -> bool:
    """At most one step between the moments the server read its clock for two readings in a
    row. A clock set and set again between two readings (out and back) shows the same offset
    to both: no reader can see it, and the design does not claim to (the record's "an unseen
    step", singular). Without late steps every sequence is inside this."""
    samples = [ERRORS[0] * HALF_TRIP] + [
        (k + 1) * INTERVAL + e * HALF_TRIP
        for k, (b, e) in enumerate(zip(behaviours, errors, strict=True))
        if b != "missing"
    ]
    steps = step_times(behaviours)
    bounds = [*samples, float("inf")]
    return all(sum(1 for s in steps if begin < s <= end) <= 1 for begin, end in pairwise(bounds))


def sequences(depth: int):
    for behaviours in product(BEHAVIOURS, repeat=depth):
        for errors in product(ERRORS, repeat=depth):
            if one_step_between_readings(behaviours, errors):
                yield behaviours, errors


def test_the_sequences_are_all_there() -> None:
    """Every combination is played but those with two steps between two readings."""
    every = list(product(product(BEHAVIOURS, repeat=DEPTH), product(ERRORS, repeat=DEPTH)))
    played = set(sequences(DEPTH))
    assert len(every) == (len(BEHAVIOURS) * len(ERRORS)) ** DEPTH
    for behaviours, errors in every:
        if (behaviours, errors) not in played:
            assert not one_step_between_readings(behaviours, errors)
    assert len(played) > len(every) // 2


def test_every_value_holds_the_truth_and_no_pair_is_ordered_wrongly() -> None:
    for behaviours, errors in sequences(DEPTH):
        problem = play(behaviours, errors)
        assert problem is None, f"{behaviours} {errors}: {problem}"


def test_a_server_whose_time_is_coarse_is_judged_honestly() -> None:
    for behaviours, errors in sequences(min(DEPTH, 3)):
        problem = play(behaviours, errors, granularity=GRANULAR)
        assert problem is None, f"{behaviours} {errors}: {problem}"


def test_a_clock_slewed_by_ntp_stays_reliable_and_a_tighter_bound_cries_wolf() -> None:
    """The drift bound decides what counts as a step, not whether a margin is honest.

    NTP slews a clock at up to 500 ppm (RFC 5905, MAXFREQ). Read once a second (the default,
    O-8) the clock moves half a millisecond between readings, inside their own uncertainty,
    and any bound sees it as steady. Read every 30 s it moves 15 ms: at the 500 ppm bound the
    slewed clock is reliable; at 100 ppm, the first prototype's floor, it is taken for a clock
    that was set, and marked not reliable. Neither breaks a law; the second raises a fault
    that is not there.
    """

    def reliable_share(drift_bound: float, interval: float) -> float:
        judge = ClockJudge("server:PACK01", tolerance_seconds=0.05, drift_bound=drift_bound)
        for k in range(6):
            t = k * interval
            offset = START + DRIFT_BOUND * t
            judge.observe(Reading(at(t - HALF_TRIP), at(t + offset), at(t + HALF_TRIP)))
        times = [(k + 0.5) * interval for k in range(5)]
        answers = [judge.judge(at(t + START + DRIFT_BOUND * t), at(t)) for t in times]
        return sum(1 for one in answers if one is not None and one.reliable) / len(answers)

    assert reliable_share(DRIFT_BOUND, 1.0) == reliable_share(100e-6, 1.0) == 1.0
    assert reliable_share(DRIFT_BOUND, 30.0) == 1.0
    assert reliable_share(100e-6, 30.0) == 0.0


def test_a_steady_clock_is_reliable() -> None:
    """Not only honest: useful. A steady clock five minutes off is reliable at T0."""
    judge = ClockJudge("server:PACK01", tolerance_seconds=TOLERANCE)
    for k in range(4):
        t = k * INTERVAL
        judge.observe(Reading(at(t - HALF_TRIP), at(t + 300.0), at(t + HALF_TRIP)))
    answer = judge.judge(at(1.5 + 300.0), at(1.5))
    assert answer is not None and answer.reliable
    assert abs((answer.source_time - EPOCH).total_seconds() - 1.5) <= answer.margin_seconds
    assert answer.margin_seconds < 0.003


# -- able to fail ---------------------------------------------------------------------------


class WaitsInTheClocksTime(ClockJudge):
    """Waits for a reading after the value's stamp, in the clock's own time, not after the
    value arrived: after a clock is set back, a new stamp looks old and is judged at once."""

    def judge(self, stamp: datetime, received: datetime) -> Judgement | None:
        last = self._points[-1] if self._points else None
        if last is None or last.at + last.offset < stamp.timestamp():
            return None
        return super().judge(stamp, datetime.fromtimestamp(last.sent, tz=UTC))


class WaitsForTheMiddleOfAReading(ClockJudge):
    """The rule part 1 shipped: a value is judged once a reading whose middle came after it
    arrived exists. The server may read its clock early in that exchange, before the value
    was stamped; a step between the two is then unseen (found by the attack on FB-389 part 2)."""

    def judge(self, stamp: datetime, received: datetime) -> Judgement | None:
        s, arrived = stamp.timestamp(), received.timestamp()
        if not self._points or self._points[-1].at < arrived:
            return None
        found = []
        last = min(bisect_right(self._ats, arrived) - 1, len(self._points) - 2)
        for j in range(last, -1, -1):
            a, b = self._points[j], self._points[j + 1]
            if (
                a.at + min(a.offset, b.offset) - a.uncertainty
                <= s
                <= b.at + max(a.offset, b.offset) + b.uncertainty
            ):
                found.append(self._bracket(s, a, b))
        if not found:
            return self._older_than_kept(stamp, s)
        return self._verdict(stamp, found)


class Overlap(ClockJudge):
    """The rule the first build of C had: where two readings that agree overlap, not their
    span. It holds only for a clock that ran on without a step between them; a step smaller
    than the readings' own uncertainty is unseen, and a coarse server makes that large."""

    def _bracket(self, s, a, b):
        one = super()._bracket(s, a, b)
        if not one.agree:
            return one
        low = max(a.offset - a.uncertainty, b.offset - b.uncertainty)
        high = min(a.offset + a.uncertainty, b.offset + b.uncertainty)
        if low > high:
            return one
        return type(one)(low, high, True, one.moved, one.apart)


class FirstPairOnly(ClockJudge):
    """Takes the first pair of readings that could hold a stamp: after a step back, the
    stamp repeats a time the clock had already used, and the earlier pair is the wrong one."""

    def judge(self, stamp: datetime, received: datetime) -> Judgement | None:
        s, arrived = stamp.timestamp(), received.timestamp()
        if not self._points or self._points[-1].at < arrived:
            return None
        for a, b in zip(self._points, self._points[1:], strict=False):
            if a.at > arrived:
                break
            if (
                a.at + min(a.offset, b.offset) - a.uncertainty
                <= s
                <= b.at + max(a.offset, b.offset) + b.uncertainty
            ):
                one = self._bracket(s, a, b)
                offset, margin = (one.low + one.high) / 2, (one.high - one.low) / 2
                return Judgement(stamp - timedelta(seconds=offset), offset, margin, one.agree)
        return None


class LiveEstimate(ClockJudge):
    """The first design (B): correct by the clock as last read when the value arrives, with
    that reading's own margin. A step between two readings is stored wrong, unannounced."""

    def judge(self, stamp: datetime, received: datetime) -> Judgement | None:
        before = [p for p in self._points if p.at <= received.timestamp()]
        if not before:
            return None
        last = before[-1]
        return Judgement(
            stamp - timedelta(seconds=last.offset), last.offset, last.uncertainty, True
        )


@pytest.mark.parametrize(
    ("judge_type", "world", "said"),
    [
        (WaitsInTheClocksTime, {}, "interval"),  # L-3: judged with no reading after it
        (WaitsForTheMiddleOfAReading, {}, "L-2"),
        (Overlap, {"granularity": GRANULAR}, "L-2"),
        (FirstPairOnly, {}, "L-2"),
        (LiveEstimate, {}, "L-2"),
        (ClockJudge, {"granularity": GRANULAR, "declared": 0.0}, "L-2"),
    ],
    ids=[
        "waits in the clock's time",
        "waits for the middle of a reading",
        "the overlap of two readings",
        "the first pair only",
        "a live estimate (design B)",
        "a coarse server taken as fine",
    ],
)
def test_a_judge_that_breaks_a_law_is_caught(judge_type, world: dict, said: str) -> None:
    found = [
        problem
        for behaviours, errors in sequences(3)
        if (problem := play(behaviours, errors, judge_type, **world)) is not None
    ]
    assert found, "no sequence of three intervals shows the fault"
    assert any(problem.startswith(said) for problem in found), found[:3]
