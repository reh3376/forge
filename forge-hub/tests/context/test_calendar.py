"""A site's shift calendar and its reader (FB-375).

A value's shift is worked out from its time, its margin and one version of the site's
calendar; it is not stored on a record. These are the examples. The laws have their
exhaustive check in ``test_calendar_exhaustive.py``.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from pydantic import ValidationError

from forge_hub.context.calendar import (
    Calendars,
    NoCalendarError,
    NotCoveredError,
    ShiftCalendar,
)

ZONE = "America/Chicago"  # its clocks change on 8 March and 1 November 2026, at 02:00
THREE = [
    {"name": "day", "start": "06:00", "end": "14:00"},
    {"name": "late", "start": "14:00", "end": "22:00"},
    {"name": "night", "start": "22:00", "end": "06:00"},
]


def document(**changes: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "site": "sample01",
        "version": 1,
        "timezone": ZONE,
        "patterns": [{"from": "2026-01-01", "shifts": THREE}],
    }
    return {**base, **changes}


def calendar(**changes: Any) -> ShiftCalendar:
    return ShiftCalendar.model_validate_json(json.dumps(document(**changes)))


def refused(**changes: Any) -> str:
    """Why a document is refused, in the hub's words."""
    with pytest.raises(ValidationError) as caught:
        calendar(**changes)
    return str(caught.value)


def local(text: str) -> datetime:
    """A wall-clock time of the site, as an instant (winter time: six hours behind UTC)."""
    return (datetime.fromisoformat(text) + timedelta(hours=6)).replace(tzinfo=UTC)


class TestTheReader:
    def test_an_instant_falls_in_the_shift_that_runs_then(self) -> None:
        shift = calendar().shift_at(local("2026-12-07T10:00:00"))
        assert shift is not None
        assert (shift.name, shift.date) == ("day", date(2026, 12, 7))
        assert (shift.start, shift.end) == (
            local("2026-12-07T06:00:00"),
            local("2026-12-07T14:00:00"),
        )

    def test_a_shift_belongs_to_the_date_it_starts_on(self) -> None:
        early = calendar().shift_at(local("2026-12-07T01:00:00"))
        assert early is not None and (early.name, early.date) == ("night", date(2026, 12, 6))

    def test_a_shift_ends_where_the_next_begins(self) -> None:
        held = calendar()
        last = held.shift_at(local("2026-12-07T05:59:59.999999"))
        first = held.shift_at(local("2026-12-07T06:00:00"))
        assert last is not None and first is not None
        assert (last.name, first.name) == ("night", "day") and last.end == first.start

    def test_a_time_with_no_shift_planned_says_so(self) -> None:
        weekdays = [
            {"name": "day", "start": "06:00", "end": "14:00", "days": ["mon", "tue", "wed"]},
        ]
        held = calendar(patterns=[{"from": "2026-01-01", "shifts": weekdays}])
        assert held.shift_at(local("2026-12-07T10:00:00")) is not None  # a Monday
        assert held.shift_at(local("2026-12-07T15:00:00")) is None  # after the shift
        assert held.shift_at(local("2026-12-10T10:00:00")) is None  # a Thursday

    def test_an_exception_gives_one_date_its_own_shifts(self) -> None:
        """The owner's example: the day shift of one date really started at 05:30. The night
        shift before it is corrected with it, or the two would run at the same time."""
        moved = calendar(
            version=2,
            exceptions=[
                {"date": "2026-12-05", "shifts": [*THREE[:2], {**THREE[2], "end": "05:30"}]},
                {"date": "2026-12-06", "shifts": [{**THREE[0], "start": "05:30"}, *THREE[1:]]},
            ],
        )
        at = local("2026-12-06T05:45:00")
        was, now = calendar().shift_at(at), moved.shift_at(at)
        assert was is not None and now is not None
        assert (was.name, was.date) == ("night", date(2026, 12, 5))
        assert (now.name, now.date) == ("day", date(2026, 12, 6))
        # the day after is the pattern's again
        after = moved.shift_at(local("2026-12-07T05:45:00"))
        assert after is not None and after.name == "night"

    def test_an_exception_with_no_shifts_plans_none(self) -> None:
        held = calendar(exceptions=[{"date": "2026-12-25", "shifts": []}])
        assert held.shift_at(local("2026-12-25T10:00:00")) is None
        # the night shift that started the evening before still runs into the morning
        morning = held.shift_at(local("2026-12-25T03:00:00"))
        assert morning is not None and morning.date == date(2026, 12, 24)

    def test_a_pattern_is_in_force_from_its_date(self) -> None:
        two = [
            {"name": "day", "start": "06:00", "end": "18:00"},
            {"name": "night", "start": "18:00", "end": "06:00"},
        ]
        held = calendar(
            patterns=[
                {"from": "2026-01-01", "shifts": THREE},
                {"from": "2027-01-01", "shifts": two},
            ]
        )
        before = held.shift_at(local("2026-12-31T15:00:00"))
        after = held.shift_at(local("2027-01-01T15:00:00"))
        assert before is not None and after is not None
        assert (before.name, after.name) == ("late", "day")

    def test_an_instant_before_the_calendar_begins_is_refused(self) -> None:
        with pytest.raises(NotCoveredError, match="begins on 2026-01-01"):
            calendar().shift_at(local("2025-12-31T10:00:00"))
        with pytest.raises(NotCoveredError, match="begins on 2026-01-01"):
            calendar().shift_of(local("2026-01-01T00:00:00"), timedelta(seconds=1))

    def test_an_instant_with_no_zone_is_refused(self) -> None:
        with pytest.raises(ValueError, match="must say its zone"):
            calendar().shift_at(datetime(2026, 12, 7, 10, 0, 0))  # noqa: DTZ001

    def test_the_night_the_clocks_change_is_shorter_or_longer(self) -> None:
        held = calendar()
        spring = next(i for i in held.instances_on(date(2026, 3, 7)) if i.name == "night")
        autumn = next(i for i in held.instances_on(date(2026, 10, 31)) if i.name == "night")
        assert spring.end - spring.start == timedelta(hours=7)
        assert autumn.end - autumn.start == timedelta(hours=9)

    def test_a_boundary_in_the_hour_the_clocks_skip_is_the_moment_they_change(self) -> None:
        """On 8 March 2026 the site's clocks go from 02:00 to 03:00, so 02:30 does not
        exist. A shift that ends at 02:30 ends when the clocks change, and the next begins
        then: no instant is in both and none is in neither."""
        shifts = [
            {"name": "a", "start": "01:30", "end": "02:30"},
            {"name": "b", "start": "02:30", "end": "09:00"},
            {"name": "c", "start": "09:00", "end": "01:30"},
        ]
        held = calendar(patterns=[{"from": "2026-01-01", "shifts": shifts}])
        a, b, _ = held.instances_on(date(2026, 3, 8))
        change = datetime(2026, 3, 8, 8, 0, 0, tzinfo=UTC)  # 02:00 winter time, 03:00 summer
        assert a.end == change == b.start
        assert a.end - a.start == timedelta(minutes=30)
        assert b.end - b.start == timedelta(hours=6)

    def test_a_time_that_occurs_twice_is_its_first_occurrence(self) -> None:
        """On 1 November 2026 the site's clocks go from 02:00 back to 01:00, so 01:30
        occurs twice. A boundary at 01:30 is the first of the two."""
        shifts = [
            {"name": "a", "start": "22:00", "end": "01:30"},
            {"name": "b", "start": "01:30", "end": "22:00"},
        ]
        held = calendar(patterns=[{"from": "2026-01-01", "shifts": shifts}])
        (b,) = [i for i in held.instances_on(date(2026, 11, 1)) if i.name == "b"]
        assert b.start == datetime(2026, 11, 1, 6, 30, 0, tzinfo=UTC)  # 01:30 summer time
        assert b.end - b.start == timedelta(hours=21, minutes=30)


class TestATimeWithAMargin:
    """Law S-3: one shift only when the whole margin lies in it."""

    def test_the_owners_example(self) -> None:
        """The counter changes at 05:59:59.6 with a margin of one second; the day shift
        starts at 06:00. It is in the night shift, and that cannot be said for certain."""
        held = calendar()
        at = local("2026-12-07T05:59:59.600000")
        exact = held.shift_of(at, timedelta(0))
        assert exact.certain and exact.shift is not None and exact.shift.name == "night"
        within = held.shift_of(at, timedelta(seconds=1))
        assert not within.certain and within.shift is None
        assert [c.name for c in within.candidates] == ["night", "day"]
        assert not within.none_planned

    def test_a_margin_that_stays_inside_one_shift_is_certain(self) -> None:
        answer = calendar().shift_of(local("2026-12-07T10:00:00"), timedelta(hours=3))
        assert answer.certain and answer.shift is not None and answer.shift.name == "day"
        assert answer.candidates == () and not answer.none_planned

    def test_a_margin_that_reaches_the_first_instant_of_the_next_shift_is_not_certain(
        self,
    ) -> None:
        held = calendar()
        just = held.shift_of(local("2026-12-07T13:59:59"), timedelta(seconds=1))
        assert not just.certain and [c.name for c in just.candidates] == ["day", "late"]
        short = held.shift_of(local("2026-12-07T13:59:59"), timedelta(microseconds=999_999))
        assert short.certain

    def test_a_margin_that_reaches_a_time_with_no_shift_says_so(self) -> None:
        weekdays = [{"name": "day", "start": "06:00", "end": "14:00"}]
        held = calendar(patterns=[{"from": "2026-01-01", "shifts": weekdays}])
        edge = held.shift_of(local("2026-12-07T13:59:59"), timedelta(seconds=5))
        assert not edge.certain and edge.none_planned
        assert [c.name for c in edge.candidates] == ["day"]
        nowhere = held.shift_of(local("2026-12-07T18:00:00"), timedelta(minutes=5))
        assert nowhere.certain and nowhere.shift is None

    def test_a_long_margin_names_every_shift_it_touches(self) -> None:
        answer = calendar().shift_of(local("2026-12-07T10:00:00"), timedelta(hours=10))
        assert not answer.certain
        assert [(c.name, c.date.day) for c in answer.candidates] == [
            ("night", 6),
            ("day", 7),
            ("late", 7),
        ]

    def test_a_negative_margin_is_refused(self) -> None:
        with pytest.raises(ValueError, match="cannot be negative"):
            calendar().shift_of(local("2026-12-07T10:00:00"), timedelta(seconds=-1))


class TestADocumentThatIsRefused:
    """What is wrong is refused where it enters, with its cause; nothing is corrected."""

    def test_two_shifts_that_would_run_at_the_same_time(self) -> None:
        overlapping = [
            {"name": "a", "start": "06:00", "end": "14:00"},
            {"name": "b", "start": "13:00", "end": "20:00"},
        ]
        cause = refused(patterns=[{"from": "2026-01-01", "shifts": overlapping}])
        assert "shift 'a' and shift 'b' would run at the same time" in cause

    def test_a_shift_that_runs_into_the_next_days_first_shift(self) -> None:
        into = [
            {"name": "day", "start": "06:00", "end": "18:00"},
            {"name": "night", "start": "18:00", "end": "07:00"},
        ]
        cause = refused(patterns=[{"from": "2026-01-01", "shifts": into}])
        assert "shift 'night' and shift 'day' of the next day" in cause

    def test_it_is_looked_at_for_the_days_a_shift_really_runs_on(self) -> None:
        """A night shift on Fridays only may run into Saturday morning when no shift starts
        on Saturday, and not when one does."""
        friday = {"name": "night", "start": "22:00", "end": "07:00", "days": ["fri"]}
        weekdays = ["mon", "tue", "wed", "thu", "fri"]
        day = {"name": "day", "start": "06:00", "end": "14:00", "days": weekdays}
        calendar(patterns=[{"from": "2026-01-01", "shifts": [day, friday]}])
        every = {**day, "days": [*weekdays, "sat"]}
        cause = refused(patterns=[{"from": "2026-01-01", "shifts": [every, friday]}])
        assert "the pattern from 2026-01-01, fri" in cause

    def test_an_exception_that_runs_into_the_shift_before_it(self) -> None:
        cause = refused(
            exceptions=[
                {"date": "2026-12-06", "shifts": [{**THREE[0], "start": "05:30"}, *THREE[1:]]}
            ]
        )
        assert "2026-12-05: shift 'night' and shift 'day' of the next day" in cause

    def test_two_patterns_whose_shifts_meet_at_the_change(self) -> None:
        cause = refused(
            patterns=[
                {"from": "2026-01-01", "shifts": THREE},
                {"from": "2027-01-01", "shifts": [{"name": "x", "start": "05:00", "end": "9:00"}]},
            ]
        )
        assert "would run at the same time" in cause or "valid time" in cause

    def test_two_shifts_of_one_day_with_one_name(self) -> None:
        twins = [
            {"name": "day", "start": "06:00", "end": "10:00"},
            {"name": "day", "start": "10:00", "end": "14:00"},
        ]
        assert "two shifts are named 'day'" in refused(
            patterns=[{"from": "2026-01-01", "shifts": twins}]
        )

    @pytest.mark.parametrize(
        ("changes", "cause"),
        [
            ({"timezone": "Mars/Olympus"}, "is not known"),
            ({"version": 0}, "greater than or equal to 1"),
            ({"version": "1"}, "valid integer"),
            ({"version": True}, "valid integer"),
            ({"site": ""}, "at least 1 character"),
            ({"site": " sample01"}, "begins or ends with a space"),
            ({"patterns": []}, "at least 1 item"),
            ({"owner": "someone"}, "Extra inputs are not permitted"),
            (
                {
                    "patterns": [
                        {"from": "2027-01-01", "shifts": THREE},
                        {"from": "2026-01-01", "shifts": THREE},
                    ]
                },
                "not in the order of the dates",
            ),
            (
                {
                    "exceptions": [
                        {"date": "2026-12-25", "shifts": []},
                        {"date": "2026-12-25", "shifts": THREE},
                    ]
                },
                "one date has two exceptions",
            ),
            ({"exceptions": [{"date": "2025-12-25", "shifts": []}]}, "before the first pattern"),
        ],
    )
    def test_a_document_that_is_not_a_calendar(self, changes: dict[str, Any], cause: str) -> None:
        assert cause in refused(**changes)

    @pytest.mark.parametrize(
        ("shift", "cause"),
        [
            ({"name": "", "start": "06:00", "end": "14:00"}, "at least 1 character"),
            ({"name": "day ", "start": "06:00", "end": "14:00"}, "begins or ends with a space"),
            ({"name": "day", "start": "06:00+01:00", "end": "14:00"}, "carry no zone"),
            ({"name": "day", "start": "25:00", "end": "14:00"}, "valid time"),
            ({"name": "day", "start": "06:00", "end": "14:00", "days": []}, "no day of the week"),
            ({"name": "day", "start": "06:00", "end": "14:00", "days": ["monday"]}, "Input should"),
            ({"name": "day", "start": "06:00", "end": "14:00", "length": 8}, "Extra inputs"),
        ],
    )
    def test_a_shift_that_is_not_a_shift(self, shift: dict[str, Any], cause: str) -> None:
        assert cause in refused(patterns=[{"from": "2026-01-01", "shifts": [shift]}])

    def test_a_shift_from_a_time_to_the_same_time_is_the_whole_day(self) -> None:
        whole = [{"name": "all", "start": "06:00", "end": "06:00"}]
        held = calendar(patterns=[{"from": "2026-01-01", "shifts": whole}])
        (instance,) = held.instances_on(date(2026, 12, 7))
        assert instance.end - instance.start == timedelta(hours=24)


class TestAVersion:
    """Law S-2: a version's answer depends on its document alone."""

    def test_the_hash_is_the_documents_and_not_its_spelling(self) -> None:
        plain = calendar()
        respelt = ShiftCalendar.model_validate_json(
            json.dumps(
                {
                    "patterns": [
                        {
                            "shifts": [
                                {**shift, "days": ["sun", "sat", "fri", "thu", "wed", "tue", "mon"]}
                                for shift in THREE
                            ],
                            "from": "2026-01-01",
                        }
                    ],
                    "exceptions": [],
                    "timezone": ZONE,
                    "version": 1,
                    "site": "sample01",
                },
                indent=4,
            )
        )
        assert plain.hash == respelt.hash and plain.hash.startswith("sha256:")

    @pytest.mark.parametrize(
        "changes",
        [
            {"site": "sample02"},
            {"version": 2},
            {"timezone": "Europe/Berlin"},
            {"patterns": [{"from": "2026-01-02", "shifts": THREE}]},
            {"patterns": [{"from": "2026-01-01", "shifts": THREE[:2]}]},
            {"exceptions": [{"date": "2026-12-25", "shifts": []}]},
        ],
    )
    def test_any_other_document_has_another_hash(self, changes: dict[str, Any]) -> None:
        assert calendar(**changes).hash != calendar().hash

    def test_a_calendar_cannot_be_changed_once_read(self) -> None:
        held = calendar()
        with pytest.raises(ValidationError, match="frozen"):
            held.version = 9  # type: ignore[misc]


def write(directory: Any, name: str, text: str | dict[str, Any]) -> None:
    body = text if isinstance(text, str) else json.dumps(text)
    (directory / name).write_text(body, encoding="utf-8")


class TestTheVersionsAHubHolds:
    def test_every_version_of_a_directory_is_held_and_the_newest_is_the_one_asked(
        self, tmp_path: Any
    ) -> None:
        write(tmp_path, "shifts.v1.json", document())
        write(
            tmp_path,
            "shifts.v2.json",
            document(version=2, exceptions=[{"date": "2026-12-25", "shifts": []}]),
        )
        held = Calendars.load(tmp_path)
        assert held.refused == [] and held.sites == ["sample01"]
        assert held.get().version == 2 and held.get("sample01", 1).version == 1
        described = held.describe()
        assert described["sites"]["sample01"]["newest_version"] == 2
        assert sorted(described["sites"]["sample01"]["versions"]) == ["1", "2"]
        assert described["cause"] is None and described["source"] == str(tmp_path)

    def test_a_document_that_is_refused_is_named_with_its_cause_and_the_others_go_on(
        self, tmp_path: Any
    ) -> None:
        write(tmp_path, "good.json", document())
        write(tmp_path, "not-json.json", "{")
        write(tmp_path, "no-zone.json", document(version=2, timezone="Mars/Olympus"))
        held = Calendars.load(tmp_path)
        assert held.get().version == 1
        causes = {refusal.file: refusal.cause for refusal in held.refused}
        assert set(causes) == {"not-json.json", "no-zone.json"}
        assert "is not known" in causes["no-zone.json"]
        assert "Mars/Olympus" not in causes["not-json.json"]

    def test_a_file_the_hash_form_refuses_is_named_with_that_cause(self, tmp_path: Any) -> None:
        """The calendar's own JSON reader takes a key written twice and ``NaN``. The file is
        read by the hash form's strict reader first, so neither is ever hashed (FB-478)."""
        good = json.dumps(document())
        write(tmp_path, "good.json", good)
        write(tmp_path, "twice.json", good.replace('"version": 1', '"version": 9, "version": 2', 1))
        write(tmp_path, "nan.json", json.dumps(document(version=3))[:-1] + ', "margin": NaN}')
        held = Calendars.load(tmp_path)
        assert held.get().version == 1
        causes = {refusal.file: refusal.cause for refusal in held.refused}
        assert "duplicate-key" in causes["twice.json"]
        assert "non-number" in causes["nan.json"]

    def test_documents_that_differ_and_claim_one_version_are_all_refused(
        self, tmp_path: Any
    ) -> None:
        write(tmp_path, "a.json", document())
        write(tmp_path, "b.json", document(exceptions=[{"date": "2026-12-25", "shifts": []}]))
        write(tmp_path, "other.json", document(version=2))
        held = Calendars.load(tmp_path)
        assert sorted(refusal.file for refusal in held.refused) == ["a.json", "b.json"]
        assert all("nothing says which is that version" in r.cause for r in held.refused)
        assert held.get().version == 2
        with pytest.raises(NoCalendarError, match="has no calendar version 1") as caught:
            held.get(version=1)
        assert caught.value.missing == "version"

    def test_the_same_document_twice_is_held_once(self, tmp_path: Any) -> None:
        write(tmp_path, "a.json", document())
        write(tmp_path, "copy.json", json.dumps(document(), indent=2))
        held = Calendars.load(tmp_path)
        assert held.get().version == 1
        assert [(r.file, r.cause) for r in held.refused] == [
            ("copy.json", "it is the same document as a.json")
        ]

    def test_a_hub_with_no_calendar_says_why(self, tmp_path: Any) -> None:
        for held, cause in (
            (Calendars(), "was given no place to read a shift calendar from"),
            (Calendars.load(tmp_path), "holds no shift calendar"),
            (Calendars.load(tmp_path / "absent"), "the calendar directory does not exist"),
        ):
            with pytest.raises(NoCalendarError, match=cause) as caught:
                held.get()
            assert caught.value.missing == "calendar"
            assert cause in held.describe()["cause"]

    def test_a_site_or_a_version_the_hub_does_not_hold(self) -> None:
        held = Calendars.of(calendar(), calendar(site="sample02"))
        with pytest.raises(NoCalendarError, match="name one of sample01, sample02") as caught:
            held.get()
        assert caught.value.missing == "site"
        with pytest.raises(NoCalendarError, match="holds no calendar of site 'elsewhere'"):
            held.get("elsewhere")
        assert held.get("sample02").site == "sample02"
