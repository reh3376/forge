"""The shift calendar's laws, checked over every calendar in a bound (FB-375).

  S-1  under one calendar version, an instant falls in at most one shift;
  S-2  a version's answer depends on its document alone, and documents that differ and
       claim one version are all refused;
  S-3  an instant with a margin is given one shift only when its whole margin lies in it.

The bound: every calendar of two shifts whose boundaries lie on a grid that includes the
hours the clocks change in, in five time zones (two with an hour's change, one with half an
hour's, one that once skipped a whole day, one with none); every calendar of three shifts on
a coarser grid; two shifts on some days of the week only; and every exception of one or two
shifts on one date of a three-shift calendar. ``FORGE_CALENDAR_DEPTH=2`` runs the three-shift
family in every zone.

The skill ``.claude/skills/verify-shift-calendar`` says how to run it and how to read a
failure.
"""

from __future__ import annotations

import itertools
import json
import os
import random
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError

from forge_hub.context.calendar import (
    DAYS,
    Calendars,
    ShiftAnswer,
    ShiftCalendar,
    ShiftInstance,
)

DEPTH = int(os.environ.get("FORGE_CALENDAR_DEPTH", "1"))

#: Each zone with the dates its clocks change on in the year looked at.
ZONES: dict[str, int] = {
    "America/Chicago": 2026,  # 02:00 becomes 03:00 in March, 02:00 becomes 01:00 in November
    "Europe/Berlin": 2026,  # 02:00 becomes 03:00, and 03:00 becomes 02:00
    "Australia/Lord_Howe": 2026,  # half an hour each way
    "Pacific/Apia": 2011,  # 30 December 2011 did not exist there
    "Asia/Kolkata": 2026,  # no change
}
FINE = ("00:00", "01:30", "02:00", "02:30", "03:00", "06:00", "14:00", "22:00")
COARSE = ("00:00", "02:30", "06:00", "14:00", "22:00")
DAY = timedelta(days=1)


def changes(zone: str, year: int) -> list[date]:
    """The local dates of a year on which the zone's offset from UTC changes."""
    tz, found = ZoneInfo(zone), []
    at = datetime(year, 1, 1, 12, tzinfo=UTC)
    before = at.astimezone(tz).utcoffset()
    while at.year == year:
        at += DAY
        offset = at.astimezone(tz).utcoffset()
        if offset != before:
            found.append(at.astimezone(tz).date())
            before = offset
    return found


def windows(zone: str) -> list[tuple[date, date]]:
    """A plain week, and three days either side of each change of the zone's clocks."""
    year = ZONES[zone]
    spans = [(date(year, 6, 8), date(year, 6, 15))]
    spans += [(day - 3 * DAY, day + 3 * DAY) for day in changes(zone, year)]
    return spans


def document(zone: str, shifts: list[dict[str, Any]], **more: Any) -> dict[str, Any]:
    start = f"{ZONES[zone] - 1}-01-01"
    return {
        "site": "s",
        "version": 1,
        "timezone": zone,
        "patterns": [{"from": start, "shifts": shifts}],
        **more,
    }


def read(doc: dict[str, Any]) -> ShiftCalendar | None:
    """The calendar a document is, or None when the hub refuses it."""
    try:
        return ShiftCalendar.model_validate_json(json.dumps(doc))
    except ValidationError:
        return None


def all_instances(calendar: ShiftCalendar, first: date, last: date) -> list[ShiftInstance]:
    found: list[ShiftInstance] = []
    day = first - 2 * DAY
    while day <= last + 2 * DAY:
        if day >= calendar.begins:
            found.extend(calendar.instances_on(day))
        day += DAY
    return sorted(found, key=lambda instance: instance.start)


def assert_at_most_one_shift_at_any_instant(calendar: ShiftCalendar, zone: str) -> None:
    """S-1 on the real reader: the shifts of every window, in the order they start, never
    run into each other; and at the instants around every boundary ``shift_at`` gives the
    one shift that holds it, whatever dates it had to look at."""
    for first, last in windows(zone):
        instances = all_instances(calendar, first, last)
        for earlier, later in itertools.pairwise(instances):
            assert later.start >= earlier.end, (calendar.model_dump_json(), earlier, later)
        for instance in instances:
            for boundary in (instance.start, instance.end):
                for step in (-timedelta(microseconds=1), timedelta(0), timedelta(minutes=17)):
                    at = boundary + step
                    holders = [i for i in instances if i.holds(at)]
                    assert len(holders) <= 1
                    if first - DAY <= at.astimezone(ZoneInfo(zone)).date() <= last + DAY:
                        assert calendar.shift_at(at) == (holders[0] if holders else None)


def held_on_the_wall_clock(shifts: list[dict[str, Any]], weekday: int, minute: int) -> int:
    """How many shifts hold a wall-clock minute of a plain week, counted the simple way: a
    shift holds a minute of the day it starts on from its start, and a minute of the day
    after up to its end."""
    count = 0
    for shift in shifts:
        days = shift.get("days", DAYS)
        start, end = (time.fromisoformat(shift[k]) for k in ("start", "end"))
        begins, ends = start.hour * 60 + start.minute, end.hour * 60 + end.minute
        over = ends <= begins
        if DAYS[weekday] in days and begins <= minute < (1440 if over else ends):
            count += 1
        if over and DAYS[(weekday - 1) % 7] in days and minute < ends:
            count += 1
    return count


def two_at_once_on_the_wall_clock(shifts: list[dict[str, Any]]) -> bool:
    return any(
        held_on_the_wall_clock(shifts, weekday, minute) > 1
        for weekday in range(7)
        for minute in range(0, 1440, 15)
    )


def pairs(grid: tuple[str, ...]) -> list[tuple[str, str]]:
    return list(itertools.product(grid, repeat=2))


# -- S-1 ---------------------------------------------------------------------------------


@pytest.mark.parametrize("zone", sorted(ZONES))
def test_two_shifts_every_day(zone: str) -> None:
    """Every calendar of two shifts on the fine grid: it is refused exactly when the two
    would share a wall-clock time, and when it is taken no instant is in both."""
    taken = 0
    for (a, b), (c, d) in itertools.product(pairs(FINE), repeat=2):
        shifts = [{"name": "p", "start": a, "end": b}, {"name": "q", "start": c, "end": d}]
        calendar = read(document(zone, shifts))
        assert (calendar is None) == two_at_once_on_the_wall_clock(shifts), shifts
        if calendar is not None:
            taken += 1
            assert_at_most_one_shift_at_any_instant(calendar, zone)
    assert taken > 100


@pytest.mark.parametrize("zone", sorted(ZONES) if DEPTH > 1 else ["America/Chicago"])
def test_three_shifts_every_day(zone: str) -> None:
    taken = 0
    for bounds in itertools.product(pairs(COARSE), repeat=3):
        shifts = [{"name": f"s{n}", "start": a, "end": b} for n, (a, b) in enumerate(bounds)]
        calendar = read(document(zone, shifts))
        assert (calendar is None) == two_at_once_on_the_wall_clock(shifts), shifts
        if calendar is not None:
            taken += 1
            assert_at_most_one_shift_at_any_instant(calendar, zone)
    assert taken > 20


def test_two_shifts_on_some_days_of_the_week() -> None:
    """A shift that starts on some days only meets the next day's shifts only on those
    days: a night shift on Fridays may run into a Saturday on which nothing starts."""
    zone = "America/Chicago"
    sets = (list(DAYS), list(DAYS[:5]), list(DAYS[5:]), ["fri"])
    taken = 0
    for (a, b), (c, d) in itertools.product(pairs(COARSE), repeat=2):
        for first, second in itertools.product(sets, repeat=2):
            shifts = [
                {"name": "p", "start": a, "end": b, "days": first},
                {"name": "q", "start": c, "end": d, "days": second},
            ]
            calendar = read(document(zone, shifts))
            assert (calendar is None) == two_at_once_on_the_wall_clock(shifts), shifts
            if calendar is not None:
                taken += 1
                if taken % 7 == 0:  # one in seven goes through the windows as well
                    assert_at_most_one_shift_at_any_instant(calendar, zone)
    assert taken > 1000


def test_an_exception_on_one_date() -> None:
    """Every exception of one or two shifts on one date of a three-shift calendar, on a
    plain date and on the two dates the clocks change: taken or refused, no instant of the
    days around it is in two shifts."""
    zone = "America/Chicago"
    three = [
        {"name": "day", "start": "06:00", "end": "14:00"},
        {"name": "late", "start": "14:00", "end": "22:00"},
        {"name": "night", "start": "22:00", "end": "06:00"},
    ]
    taken = refused = 0
    for day in (date(2026, 6, 10), *changes(zone, 2026)):
        ones = [[{"name": "x", "start": a, "end": b}] for a, b in pairs(COARSE)]
        twos = [
            [{"name": "x", "start": a, "end": b}, {"name": "y", "start": c, "end": d}]
            for (a, b), (c, d) in itertools.product(pairs(COARSE), repeat=2)
        ]
        for shifts in ([], *ones, *twos):
            doc = document(zone, three, exceptions=[{"date": day.isoformat(), "shifts": shifts}])
            calendar = read(doc)
            if calendar is None:
                refused += 1
                continue
            taken += 1
            instances = all_instances(calendar, day - DAY, day + DAY)
            for earlier, later in itertools.pairwise(instances):
                assert later.start >= earlier.end, (doc, earlier, later)
    assert taken > 20 and refused > 1000


@pytest.mark.parametrize("zone", sorted(ZONES))
def test_a_later_time_on_the_wall_clock_is_never_an_earlier_instant(zone: str) -> None:
    """What S-1 rests on. Through every minute of the days around each change of the
    clocks: a wall-clock time that exists once is that instant; one that occurs twice is
    its first occurrence; one the clocks skip is the moment they change; and the instants
    never go backwards."""
    tz = ZoneInfo(zone)
    calendar = read(document(zone, [{"name": "all", "start": "00:00", "end": "00:00"}]))
    assert calendar is not None
    for first, last in windows(zone):
        previous: datetime | None = None
        day = first
        while day <= last:
            for minute in range(0, 1440, 5):
                instant = calendar._instant(day, timedelta(minutes=minute))
                wall = datetime.combine(day, time(0)) + timedelta(minutes=minute)
                back = instant.astimezone(tz).replace(tzinfo=None)
                if back != wall:
                    # skipped: it is the first instant after the change, so the instant
                    # before it has another offset and the wall clock reads later than asked
                    assert back > wall
                    before = (instant - timedelta(seconds=1)).astimezone(tz)
                    assert before.utcoffset() != instant.astimezone(tz).utcoffset()
                else:
                    # exists: and when it occurs twice this is the earlier of the two
                    again = wall.replace(tzinfo=tz, fold=1).astimezone(UTC)
                    assert instant <= again
                assert previous is None or instant >= previous, (zone, day, minute)
                previous = instant
            day += DAY


def test_the_check_catches_a_reader_that_reads_a_skipped_time_by_the_old_offset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The plain way to turn a wall-clock time into an instant puts 02:30 of the night the
    clocks go forward after 03:15 of the same night. Two shifts that never meet on the wall
    clock then share half an hour, and the check sees it."""

    def plain(self: ShiftCalendar, day: date, since_midnight: timedelta) -> datetime:
        wall = datetime.combine(day, time(0)) + since_midnight
        return wall.replace(tzinfo=ZoneInfo(self.timezone)).astimezone(UTC)

    monkeypatch.setattr(ShiftCalendar, "_instant", plain)
    shifts = [
        {"name": "p", "start": "01:30", "end": "02:30"},
        {"name": "q", "start": "03:00", "end": "06:00"},
    ]
    calendar = read(document("America/Chicago", shifts))
    assert calendar is not None  # on the wall clock the two never meet
    with pytest.raises(AssertionError):
        assert_at_most_one_shift_at_any_instant(calendar, "America/Chicago")


# -- S-3 ---------------------------------------------------------------------------------

MARGINS = (
    timedelta(0),
    timedelta(microseconds=1),
    timedelta(seconds=0.4),
    timedelta(seconds=1),
    timedelta(seconds=90),
    timedelta(hours=3),
    timedelta(hours=30),
)
AROUND = (
    -timedelta(seconds=90),
    -timedelta(seconds=1),
    -timedelta(microseconds=1),
    timedelta(0),
    timedelta(microseconds=1),
    timedelta(seconds=1),
    timedelta(seconds=90),
)
CALENDARS = {
    "three shifts": [
        {"name": "day", "start": "06:00", "end": "14:00"},
        {"name": "late", "start": "14:00", "end": "22:00"},
        {"name": "night", "start": "22:00", "end": "06:00"},
    ],
    "weekdays, with gaps": [
        {"name": "day", "start": "06:00", "end": "14:00", "days": list(DAYS[:5])},
        {"name": "night", "start": "22:00", "end": "02:30", "days": ["fri", "sat"]},
    ],
    "boundaries in the changing hours": [
        {"name": "a", "start": "01:30", "end": "02:30"},
        {"name": "b", "start": "02:30", "end": "09:00"},
        {"name": "c", "start": "09:00", "end": "01:30"},
    ],
}


def key(instance: ShiftInstance | None) -> tuple[str, date] | None:
    return None if instance is None else (instance.name, instance.date)


def assert_the_margin_law(calendar: ShiftCalendar, zone: str) -> int:
    """Around every boundary of every window, for every margin: what the margin touches is
    worked out from ``shift_at`` alone (at its first instant and at every boundary inside
    it), and ``shift_of`` must say exactly that. Returns how many cases were looked at."""
    checked = 0
    for first_day, last_day in windows(zone):
        instances = all_instances(calendar, first_day - 2 * DAY, last_day + 2 * DAY)
        boundaries = sorted({b for i in instances for b in (i.start, i.end)})
        inner = all_instances(calendar, first_day, last_day)
        for boundary in sorted({b for i in inner for b in (i.start, i.end)}):
            for step, margin in itertools.product(AROUND, MARGINS):
                at = boundary + step
                first, last = at - margin, at + margin
                touched = {key(calendar.shift_at(first))}
                touched |= {key(calendar.shift_at(b)) for b in boundaries if first < b <= last}
                answer = calendar.shift_of(at, margin)
                checked += 1
                if len(touched) == 1:
                    assert answer.certain, (zone, at, margin, touched)
                    assert key(answer.shift) == next(iter(touched))
                    assert answer.candidates == () and not answer.none_planned
                else:
                    assert not answer.certain and answer.shift is None, (zone, at, margin)
                    assert {key(c) for c in answer.candidates} == touched - {None}
                    assert answer.none_planned == (None in touched)
                    starts = [c.start for c in answer.candidates]
                    assert starts == sorted(starts)
                if margin == timedelta(0):
                    assert answer.certain and answer.shift == calendar.shift_at(at)
    return checked


@pytest.mark.parametrize("zone", sorted(ZONES))
@pytest.mark.parametrize("name", sorted(CALENDARS))
def test_one_shift_only_when_the_whole_margin_lies_in_it(zone: str, name: str) -> None:
    calendar = read(document(zone, CALENDARS[name]))
    assert calendar is not None
    assert assert_the_margin_law(calendar, zone) > 500


def test_the_check_catches_a_reader_that_forgets_the_margin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The reader that would have stamped a shift on a record: it answers for the instant
    and says it is certain."""

    def forgets(self: ShiftCalendar, instant: datetime, margin: timedelta) -> ShiftAnswer:
        return ShiftAnswer(certain=True, shift=self.shift_at(instant))

    monkeypatch.setattr(ShiftCalendar, "shift_of", forgets)
    calendar = read(document("America/Chicago", CALENDARS["three shifts"]))
    assert calendar is not None
    with pytest.raises(AssertionError):
        assert_the_margin_law(calendar, "America/Chicago")


# -- S-2 ---------------------------------------------------------------------------------


def respelt(doc: Any, rng: random.Random) -> Any:
    """The same document, its keys and its days of the week in another order."""
    if isinstance(doc, dict):
        items = [(k, respelt(v, rng)) for k, v in doc.items()]
        rng.shuffle(items)
        return dict(items)
    if isinstance(doc, list):
        out = [respelt(v, rng) for v in doc]
        if out and all(isinstance(v, str) and v in DAYS for v in out):
            rng.shuffle(out)
        return out
    return doc


def family() -> list[dict[str, Any]]:
    """Calendars that differ from one another in one thing each."""
    base = CALENDARS["three shifts"]
    docs = [document("America/Chicago", shifts) for shifts in CALENDARS.values()]
    docs += [document(zone, base) for zone in ZONES if zone != "America/Chicago"]
    docs += [document("America/Chicago", base, version=n) for n in (2, 3)]
    docs += [document("America/Chicago", base, site=site) for site in ("t", "u")]
    docs += [
        document("America/Chicago", base, exceptions=[{"date": f"2026-12-{n:02d}", "shifts": []}])
        for n in (24, 25)
    ]
    docs += [
        document("America/Chicago", [{**base[0], "end": end}, *base[1:]])
        for end in ("13:00", "13:59:59", "13:59:59.999999")
    ]
    docs += [
        document("America/Chicago", [{**base[0], "days": days}, *base[1:]])
        for days in (list(DAYS[:5]), list(DAYS[:6]), ["mon"])
    ]
    return docs


def test_a_versions_answer_depends_on_its_document_alone() -> None:
    """The hash is the document's and not its spelling; no two documents that differ share
    one; and two readings of one document answer alike at every instant asked."""
    rng = random.Random(375)
    calendars = [read(doc) for doc in family()]
    assert all(calendar is not None for calendar in calendars)
    hashes = [calendar.hash for calendar in calendars if calendar is not None]
    assert len(set(hashes)) == len(hashes)
    for doc, calendar in zip(family(), calendars, strict=True):
        assert calendar is not None
        for _ in range(5):
            again = read(respelt(doc, rng))
            assert again is not None and again.hash == calendar.hash
            for first, last in windows(doc["timezone"]):
                at = datetime.combine(first, time(0), tzinfo=UTC)
                while at.date() <= last:
                    assert again.shift_at(at) == calendar.shift_at(at)
                    at += timedelta(hours=1, minutes=13)


def test_documents_that_claim_one_version(tmp_path: Any) -> None:
    """Every pair of documents of the family, written as one site and version: held when
    they are the same document, and both refused when they differ."""
    docs = [{**doc, "site": "s", "version": 1} for doc in family()]
    hashes = [calendar.hash for calendar in map(read, docs) if calendar is not None]
    assert len(hashes) == len(docs)
    rng = random.Random(375)
    for n, ((a, hash_a), (b, hash_b)) in enumerate(
        itertools.combinations_with_replacement(list(zip(docs, hashes, strict=True)), 2)
    ):
        directory = tmp_path / str(n)
        directory.mkdir()
        (directory / "a.json").write_text(json.dumps(a), encoding="utf-8")
        (directory / "b.json").write_text(json.dumps(respelt(b, rng)), encoding="utf-8")
        held = Calendars.load(directory)
        if hash_a == hash_b:
            assert held.get("s", 1).hash == hash_a
            assert [r.file for r in held.refused] == ["b.json"]
        else:
            assert held.sites == [] and sorted(r.file for r in held.refused) == ["a.json", "b.json"]
