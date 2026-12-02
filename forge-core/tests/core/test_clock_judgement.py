"""A clock's judge, by example: its conditions, what it says, and what it refuses (FB-389).

The laws are held exhaustively in ``test_clock_judgement_exhaustive.py``.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from forge_core.clock_judgement import (
    UNREADABLE_AFTER,
    ClockJudge,
    Condition,
    Doubt,
    Reading,
)

EPOCH = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)
T0 = 0.010


def at(seconds: float) -> datetime:
    return EPOCH + timedelta(seconds=seconds)


def reading(t: float, offset: float, *, half_trip: float = 0.0005, grain: float = 0.0) -> Reading:
    return Reading(at(t - half_trip), at(t + offset), at(t + half_trip), grain)


def a_judge(**settings) -> ClockJudge:
    return ClockJudge("server:PACK01", tolerance_seconds=T0, **settings)


def test_a_clock_never_read_is_unread_and_its_values_wait() -> None:
    judge = a_judge()
    assert judge.condition is Condition.UNREAD
    assert judge.judge(at(1.3), at(1.0)) is None
    judge.observe(reading(0.0, 0.3))
    assert judge.condition is Condition.STEADY
    assert judge.judge(at(1.3), at(1.0)) is None, "no reading after the value yet"
    judge.observe(reading(1.5, 0.3))
    answer = judge.judge(at(1.3), at(1.0))
    assert answer is not None and answer.reliable
    assert abs((answer.source_time - EPOCH).total_seconds() - 1.0) <= answer.margin_seconds


@pytest.mark.parametrize(
    "cause",
    ["the server answered without a time", "TimeoutError: no answer in 2 s", "the session is gone"],
)
def test_a_clock_that_brings_no_time_three_times_is_unreadable_whatever_the_cause(
    cause: str,
) -> None:
    """Found by review: a probe that timed out restarted the connection and was never
    counted, so a clock that never answered was never judged unreadable (FB-411)."""
    judge = a_judge()
    judge.observe(reading(0.0, 0.3))
    for n in range(UNREADABLE_AFTER - 1):
        assert judge.missed(cause, at(1.0 + n)) is Condition.STEADY
    assert judge.missed(cause, at(9.0)) is Condition.UNREADABLE
    said = judge.describe()
    assert said["condition"] == "UNREADABLE" and cause in said["cause"]
    assert said["since"] == at(9.0).isoformat()


def test_an_unreadable_clock_is_readable_again_after_three_readings() -> None:
    judge = a_judge()
    for n in range(UNREADABLE_AFTER):
        judge.missed("no time", at(float(n)))
    assert judge.condition is Condition.UNREADABLE
    for n in range(UNREADABLE_AFTER - 1):
        assert judge.observe(reading(10.0 + n, 0.3)) is Condition.UNREADABLE
    assert judge.observe(reading(10.0 + UNREADABLE_AFTER, 0.3)) is Condition.STEADY


def test_a_clock_set_between_readings_is_wide_and_its_values_are_not_reliable() -> None:
    judge = a_judge()
    judge.observe(reading(0.0, 0.3))
    judge.observe(reading(1.0, 0.3))
    assert judge.condition is Condition.STEADY
    assert judge.observe(reading(2.0, 3600.3)) is Condition.WIDE  # set an hour forward
    said = judge.describe()
    assert "moved +3600.000000 s between its last two readings 1.000 s apart" in said["cause"]
    before = judge.judge(at(1.4 + 0.3), at(1.4))
    after = judge.judge(at(1.8 + 3600.3), at(1.8))
    for answer, truth in ((before, 1.4), (after, 1.8)):
        assert answer is not None and not answer.reliable
        assert "more than it can drift" in answer.cause
        assert abs((answer.source_time - EPOCH).total_seconds() - truth) <= answer.margin_seconds
    judge.observe(reading(3.0, 3600.3))
    assert judge.condition is Condition.STEADY  # steady again at its new offset
    again = judge.judge(at(2.5 + 3600.3), at(2.5))
    assert again is not None and again.reliable


def test_a_server_whose_time_is_coarse_is_wide_against_a_fine_class() -> None:
    """A server whose clock time is refreshed once a second (FB-401) is honest to a second,
    and a second is wider than T0's 10 ms: a fault, and values not reliable."""
    judge = a_judge()
    judge.observe(reading(0.0, 0.0, grain=1.0))
    judge.observe(reading(1.0, -0.4, grain=1.0))
    assert judge.condition is Condition.WIDE
    assert "wider than the class's 10 ms" in judge.describe()["cause"]
    answer = judge.judge(at(0.5), at(0.5))
    assert answer is not None and not answer.reliable and answer.margin_seconds >= 1.0


def test_a_stamp_older_than_every_reading_kept_is_never_reliable() -> None:
    judge = a_judge(keep_seconds=5.0)
    for n in range(12):
        judge.observe(reading(float(n), 0.3))
    answer = judge.judge(at(1.0 + 0.3), at(10.5))  # a reading after it exists
    assert answer is not None and not answer.reliable
    assert "older than the clock's oldest kept reading" in answer.cause
    assert abs((answer.source_time - EPOCH).total_seconds() - 1.0) <= answer.margin_seconds


def test_a_value_waits_for_a_reading_whose_request_left_after_it_arrived() -> None:
    """Found by the attack on FB-389 part 2: a reading in flight when a value arrived may
    have read its clock before the value was stamped. The value waits for the next one."""
    judge = a_judge()
    judge.observe(reading(0.0, 300.0, half_trip=0.005))
    # in flight from 0.995 to 1.005; the server read its clock at 0.9951, before a 9 ms step
    judge.observe(Reading(at(0.995), at(0.9951 + 300.0), at(1.005)))
    stamp, arrived = at(0.9953 + 300.009), at(0.996)
    assert judge.judge(stamp, arrived) is None  # the reading in flight does not judge it
    judge.observe(reading(2.0, 300.009, half_trip=0.005))
    answer = judge.judge(stamp, arrived)
    assert answer is not None
    assert abs((answer.source_time - EPOCH).total_seconds() - 0.9953) <= answer.margin_seconds


def test_a_stamp_ahead_of_its_arrival_is_marked_and_its_margin_reaches_back() -> None:
    """Found by the attack on FB-389 part 2: a stamp an hour ahead of the clock read was
    stored an hour after the value arrived, with a margin near zero."""
    judge = a_judge()
    for n in range(3):
        judge.observe(reading(float(n), 0.0))
    answer = judge.judge(at(1.4 + 3600.0), at(1.5))
    assert answer is not None and not answer.reliable
    assert answer.doubt is Doubt.AFTER_ARRIVAL
    assert (answer.source_time - at(1.5)).total_seconds() <= answer.margin_seconds


def test_a_value_released_without_a_reading_after_it_says_why_first() -> None:
    judge = a_judge(keep_seconds=5.0)
    for n in range(12):
        judge.observe(reading(float(n), 0.3))
    answer = judge.judge_without_next(at(1.3), at(11.6), "the clock could not be read")
    assert answer is not None and not answer.reliable
    assert answer.cause.startswith("the clock could not be read; the stamp is")
    assert answer.doubt is Doubt.NO_READING_AFTER


def test_every_value_not_reliable_says_why_in_one_of_a_closed_list() -> None:
    """FB-420 counts them by cause: the judge names each."""
    judge = a_judge()
    judge.observe(reading(0.0, 0.3))
    judge.observe(reading(1.0, 0.3))
    judge.observe(reading(2.0, 3600.3))
    moved = judge.judge(at(1.4 + 0.3), at(1.4))
    assert moved is not None and moved.doubt is Doubt.MOVED
    steady = a_judge()
    steady.observe(reading(0.0, 0.3))
    steady.observe(reading(1.0, 0.3))
    fine = steady.judge(at(0.5 + 0.3), at(0.5))
    assert fine is not None and fine.reliable and fine.doubt is None


def test_what_the_judge_says_of_its_clock() -> None:
    judge = a_judge()
    for n in range(4):
        judge.observe(reading(float(n), -0.3))
    said = judge.describe()
    assert said | {"since": None, "last_reading_at": None} == {
        "clock_id": "server:PACK01",
        "condition": "STEADY",
        "since": None,
        "cause": None,
        "offset_seconds": pytest.approx(-0.3, abs=1e-6),
        "reading_uncertainty_seconds": pytest.approx(0.0005, abs=1e-6),
        "reading_interval_seconds": pytest.approx(1.0, abs=1e-6),
        "readings_kept": 4,
        "tolerance_seconds": T0,
        "drift_bound": 500e-6,
        "last_reading_at": None,
    }


@pytest.mark.parametrize(
    ("settings", "said"),
    [
        ({"tolerance_seconds": 0.0}, "positive"),
        ({"tolerance_seconds": T0, "drift_bound": -1e-6}, "not negative"),
        ({"tolerance_seconds": T0, "keep_seconds": 0.0}, "positive"),
    ],
)
def test_a_judge_with_settings_that_mean_nothing_is_refused(settings: dict, said: str) -> None:
    with pytest.raises(ValueError, match=said):
        ClockJudge("server:PACK01", **settings)


def test_a_reading_that_cannot_be_is_refused() -> None:
    with pytest.raises(ValueError, match="answer came before its request left"):
        Reading(at(1.0), at(1.0), at(0.9))
    with pytest.raises(ValueError, match="granularity is not negative"):
        Reading(at(0.0), at(0.0), at(0.1), -0.1)
    with pytest.raises(ValueError, match="timezone"):
        Reading(at(0.0).replace(tzinfo=None), at(0.0), at(0.1))
    judge = a_judge()
    judge.observe(reading(1.0, 0.0))
    with pytest.raises(ValueError, match="in order"):
        judge.observe(reading(0.5, 0.0))
