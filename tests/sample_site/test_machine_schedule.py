"""The simulated machine's schedule and what it publishes at any moment (FB-372).

The line's check takes the right answer from ``signals_at``, so what that function promises is
held here over a whole period of the sample schedule, moment by moment.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import machine_schedule as ms
import pytest

from tests.sample_site.conftest import SITE

SCHEDULE = ms.load(SITE / "schedule.json")
PERIOD = timedelta(milliseconds=SCHEDULE.period_ms)
STEP = timedelta(milliseconds=100)
START = SCHEDULE.epoch + 7 * PERIOD  # a period well away from the epoch


def _moments():
    moment = START
    while moment <= START + PERIOD:
        yield moment
        moment += STEP


def test_the_sample_schedule_is_a_ten_minute_day_with_every_kind_of_loss() -> None:
    assert SCHEDULE.machine == "Filler01" and SCHEDULE.period_ms == 600_000
    states = {s.state for s in SCHEDULE.segments}
    assert {ms.EXECUTE, 11, 2} <= states  # running, held, stopped
    assert any(not s.planned for s in SCHEDULE.segments)  # time that is not planned
    speeds = {s.parts_per_minute for s in SCHEDULE.segments if s.state == ms.EXECUTE}
    assert max(speeds) == SCHEDULE.design_speed and min(speeds) < SCHEDULE.design_speed
    assert any(s.rejects_per_thousand for s in SCHEDULE.segments)


def test_the_same_moment_always_gives_the_same_answer() -> None:
    moment = START + timedelta(seconds=123.456)
    assert ms.signals_at(SCHEDULE, moment) == ms.signals_at(SCHEDULE, moment)
    elsewhere = moment.astimezone(datetime.now().astimezone().tzinfo)
    assert ms.signals_at(SCHEDULE, elsewhere) == ms.signals_at(SCHEDULE, moment)


def test_over_a_whole_period_the_counters_never_step_back_and_move_only_in_execute() -> None:
    before = ms.signals_at(SCHEDULE, START)
    checked = 0
    for moment in _moments():
        now = ms.signals_at(SCHEDULE, moment)
        assert now.total >= before.total and now.rejects >= before.rejects, moment
        assert 0 <= now.rejects <= now.total, moment
        if now.total > before.total:
            # a part is finished in Execute, or at the instant Execute ends
            earlier = ms.signals_at(SCHEDULE, moment - STEP)
            assert ms.EXECUTE in (now.state, earlier.state), moment
        assert now.state in ms.STATES and now.mode in ms.MODES
        assert now.design_speed == SCHEDULE.design_speed
        before, checked = now, checked + 1
    assert checked == 6001


def test_a_period_makes_what_its_segments_say() -> None:
    """628 parts and 21.68 rejects a period, from the schedule's own arithmetic."""
    made = sum(s.seconds * s.parts_per_minute for s in SCHEDULE.segments) / 60
    rejected = (
        sum(s.seconds * s.parts_per_minute * s.rejects_per_thousand for s in SCHEDULE.segments)
        / 60_000
    )
    assert (made, round(rejected, 2)) == (628, 21.68)
    first, last = ms.signals_at(SCHEDULE, SCHEDULE.epoch), ms.signals_at(SCHEDULE, START)
    assert (first.total, first.rejects) == (0, 0)
    assert (last.total, last.rejects) == (7 * 628, int(7 * 21.68))
    after_fifty = ms.signals_at(SCHEDULE, SCHEDULE.epoch + 50 * PERIOD)
    assert (after_fifty.total, after_fifty.rejects) == (31_400, 1_084)


def test_every_period_is_the_same_day() -> None:
    for seconds in (0, 4.9, 5, 204.9, 205, 238, 393, 420, 570, 599.9):
        one = ms.signals_at(SCHEDULE, START + timedelta(seconds=seconds))
        next_one = ms.signals_at(SCHEDULE, START + PERIOD + timedelta(seconds=seconds))
        assert (one.state, one.mode, one.planned) == (
            next_one.state,
            next_one.mode,
            next_one.planned,
        )
        assert next_one.total - one.total == 628


def _document(**changes: object) -> dict:
    document = json.loads((SITE / "schedule.json").read_text(encoding="utf-8"))
    document.update(changes)
    return document


def _segment(**changes: object) -> dict:
    document = _document()
    document["segments"][1].update(changes)  # the first Execute stretch
    return document


@pytest.mark.parametrize(
    ("document", "cause"),
    [
        ([], "the schedule is a JSON object"),
        (_document(extra=1), "exactly the fields"),
        (_document(machine=""), "machine is a name"),
        (_document(epoch="2026-01-01T00:00:00"), "epoch states its time zone"),
        (_document(epoch="yesterday"), "epoch is a time"),
        (_document(design_speed=0), "design_speed is 1 or more"),
        (_document(design_speed=True), "design_speed is a whole number"),
        (_document(segments=[]), "at least one stretch"),
        (_segment(seconds=0), "seconds is 1 or more"),
        (_segment(seconds=1.5), "seconds is a whole number"),
        (_segment(state=18), "state 18 is not a PackML state"),
        (_segment(mode=9), "mode 9 is not a PackML unit mode"),
        (_segment(planned="yes"), "planned is true or false"),
        (_segment(parts_per_minute=121), "parts_per_minute is from 0 to 120"),
        (_segment(state=11), "parts are made only in Execute, not in Held"),
        (_segment(rejects_per_thousand=1001), "rejects_per_thousand is from 0 to 1000"),
        (_segment(colour="red"), "may have"),
    ],
)
def test_a_schedule_no_machine_can_follow_is_refused_with_the_cause(document, cause) -> None:
    with pytest.raises(ms.ScheduleError, match=cause):
        ms.parse(document)


def test_a_moment_the_schedule_cannot_place_is_refused() -> None:
    with pytest.raises(ms.ScheduleError, match="before the schedule's epoch"):
        ms.signals_at(SCHEDULE, SCHEDULE.epoch - timedelta(seconds=1))
    with pytest.raises(ms.ScheduleError, match="states its time zone"):
        ms.signals_at(SCHEDULE, datetime(2026, 6, 1))  # noqa: DTZ001  (the refusal under test)
    assert ms.signals_at(SCHEDULE, datetime(2026, 6, 1, tzinfo=UTC)).state in ms.STATES
