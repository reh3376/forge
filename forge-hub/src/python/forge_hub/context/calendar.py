"""A site's shift calendar: versioned site data, and a reader that is a pure function (FB-375).

A value's shift is not stored on its record. It is worked out from the value's time, its
margin and one version of the site's calendar, when it is asked for or when a figure is
computed (the owner, 2026-12-07, decision 9 of
``docs/decisions/objective-and-order-of-work.md``). A corrected calendar is therefore a new
version, and rewrites no record.

A calendar version is one document: the site, a version number, the time zone, dated
patterns (the shifts of a week in the site's local time, in force from a date) and dated
exceptions (one date's shifts, whatever the pattern says). A shift belongs to the local date
it starts on.

Laws (``.claude/skills/verify-shift-calendar``):

  S-1  under one version, an instant falls in at most one shift;
  S-2  a version's answer depends on its document alone, and documents that differ and
       claim one version are all refused;
  S-3  an instant with a margin is given one shift only when its whole margin lies in it.
"""

from __future__ import annotations

import datetime as dt
import itertools
import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PrivateAttr,
    ValidationError,
    field_serializer,
    model_validator,
)

from forge_core import c14n

if TYPE_CHECKING:
    from pathlib import Path

logger = logging.getLogger(__name__)

#: The days of a week, as a calendar names them, Monday first.
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
Day = Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]

_DAY = dt.timedelta(days=1)


class NotCoveredError(LookupError):
    """The instant lies before the first day the calendar says anything about."""


class NoCalendarError(LookupError):
    """There is no calendar to answer with: none is loaded, or not that site or version.

    ``missing`` says which: ``calendar`` (nothing is loaded), ``site`` or ``version``.
    """

    def __init__(self, message: str, *, missing: Literal["calendar", "site", "version"]) -> None:
        super().__init__(message)
        self.missing = missing


class _Document(BaseModel):
    """Part of a calendar document: closed, strict and never changed once read."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)


class Shift(_Document):
    """One shift of a day, in the site's local time. It ends on the next day when its end
    is at or before its start, so a shift from 06:00 to 06:00 is the whole day."""

    name: str = Field(min_length=1)
    start: dt.time
    end: dt.time
    #: the days of the week it starts on; every day when the document says nothing
    days: frozenset[Day] = frozenset(DAYS)

    @model_validator(mode="after")
    def _is_plain(self) -> Shift:
        if self.name != self.name.strip():
            msg = f"the shift's name {self.name!r} begins or ends with a space"
            raise ValueError(msg)
        if self.start.tzinfo is not None or self.end.tzinfo is not None:
            msg = f"shift {self.name!r}: its times are the site's local times and carry no zone"
            raise ValueError(msg)
        if not self.days:
            msg = f"shift {self.name!r} starts on no day of the week"
            raise ValueError(msg)
        return self

    @field_serializer("days")
    def _days_in_order(self, days: frozenset[str]) -> list[str]:
        return [day for day in DAYS if day in days]

    def span(self) -> tuple[dt.timedelta, dt.timedelta]:
        """Its start and its end as time since the midnight that begins its date."""
        start = _since_midnight(self.start)
        end = _since_midnight(self.end)
        return start, end if end > start else end + _DAY


class Pattern(_Document):
    """The shifts of a week, in force from a local date until the next pattern's date."""

    since: dt.date = Field(alias="from")
    shifts: tuple[Shift, ...]


class DayException(_Document):
    """One local date's shifts, whatever the pattern in force says. None means no shift
    starts on that date."""

    date: dt.date
    shifts: tuple[Shift, ...]


@dataclass(frozen=True)
class ShiftInstance:
    """One shift on one date: its name, the local date it belongs to, and when it runs."""

    name: str
    date: dt.date
    start: dt.datetime  # UTC
    end: dt.datetime  # UTC, not included

    def holds(self, instant: dt.datetime) -> bool:
        return self.start <= instant < self.end

    def describe(self) -> dict[str, str]:
        return {
            "name": self.name,
            "date": self.date.isoformat(),
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
        }


@dataclass(frozen=True)
class ShiftAnswer:
    """The shift of an instant that is known to within a margin (law S-3).

    ``certain`` with a ``shift``: the whole margin lies in that shift. ``certain`` with no
    shift: the calendar plans none anywhere in the margin. Not ``certain``: the margin
    touches each of ``candidates``, and, when ``none_planned`` is set, a time with no shift.
    """

    certain: bool
    shift: ShiftInstance | None
    candidates: tuple[ShiftInstance, ...] = ()
    none_planned: bool = False


class ShiftCalendar(_Document):
    """One version of a site's shift calendar, and the reader over it."""

    site: str = Field(min_length=1)
    version: int = Field(ge=1)
    timezone: str = Field(min_length=1)
    patterns: tuple[Pattern, ...] = Field(min_length=1)
    exceptions: tuple[DayException, ...] = ()

    _zone: ZoneInfo = PrivateAttr()
    _days: dict[dt.date, tuple[Shift, ...]] = PrivateAttr()
    _hash: str = PrivateAttr()

    @model_validator(mode="after")
    def _is_one_calendar(self) -> ShiftCalendar:
        if self.site != self.site.strip():
            msg = f"the site {self.site!r} begins or ends with a space"
            raise ValueError(msg)
        try:
            zone = ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, ValueError, OSError) as error:
            msg = f"the time zone {self.timezone!r} is not known"
            raise ValueError(msg) from error
        starts = [pattern.since for pattern in self.patterns]
        if any(later <= earlier for earlier, later in itertools.pairwise(starts)):
            msg = "the patterns are not in the order of the dates they are in force from"
            raise ValueError(msg)
        dates = [exception.date for exception in self.exceptions]
        if len(set(dates)) != len(dates):
            msg = "one date has two exceptions"
            raise ValueError(msg)
        early = [day for day in dates if day < starts[0]]
        if early:
            msg = f"the exception of {min(early)} is before the first pattern ({starts[0]})"
            raise ValueError(msg)
        problem = _two_shifts_at_once(self)
        if problem is not None:
            raise ValueError(problem)
        # What the reader works from, set once the document is known to be a calendar.
        self._zone = zone
        self._days = {exception.date: exception.shifts for exception in self.exceptions}
        document = self.model_dump(mode="json", by_alias=True)
        self._hash = "sha256:" + c14n.of_value(document).digest
        return self

    # -- what a version is -------------------------------------------------------------

    @property
    def hash(self) -> str:
        """The document's fingerprint: two answers with one hash come from one calendar."""
        return self._hash

    @property
    def begins(self) -> dt.date:
        """The first local date the calendar says anything about."""
        return self.patterns[0].since

    # -- the reader -------------------------------------------------------------------

    def shifts_on(self, day: dt.date) -> tuple[Shift, ...]:
        """The shifts that start on a local date: its exception, else the pattern in force."""
        if day < self.begins:
            msg = f"the calendar of site {self.site!r}, version {self.version}, begins on "
            raise NotCoveredError(msg + f"{self.begins}; {day} is before it")
        if day in self._days:
            return self._days[day]
        in_force = [pattern for pattern in self.patterns if pattern.since <= day][-1]
        name = DAYS[day.weekday()]
        return tuple(shift for shift in in_force.shifts if name in shift.days)

    def instances_on(self, day: dt.date) -> list[ShiftInstance]:
        """The shifts that start on a local date, each with when it runs, in order."""
        found = []
        for shift in self.shifts_on(day):
            start, end = shift.span()
            begins, ends = self._instant(day, start), self._instant(day, end)
            if ends > begins:  # a shift that a change of the clocks empties holds no instant
                found.append(ShiftInstance(shift.name, day, begins, ends))
        return sorted(found, key=lambda instance: instance.start)

    def shift_at(self, instant: dt.datetime) -> ShiftInstance | None:
        """The shift an instant falls in, or None when the calendar plans none then."""
        instant = _aware(instant)
        day = instant.astimezone(self._zone).date()
        if day < self.begins:
            self.shifts_on(day)  # says why
        for start in (day - _DAY, day):  # a shift runs into the day after it starts, at most
            if start < self.begins:
                continue
            for instance in self.instances_on(start):
                if instance.holds(instant):
                    return instance
        return None

    def shift_of(self, instant: dt.datetime, margin: dt.timedelta) -> ShiftAnswer:
        """The shift of an instant known to within plus or minus ``margin`` (law S-3)."""
        if margin < dt.timedelta(0):
            msg = f"a margin cannot be negative: {margin}"
            raise ValueError(msg)
        instant = _aware(instant)
        first, last = instant - margin, instant + margin
        day = first.astimezone(self._zone).date()
        if day < self.begins:
            self.shifts_on(day)  # says why
        touched: list[ShiftInstance] = []
        end_day = last.astimezone(self._zone).date()
        start = max(day - _DAY, self.begins)
        while start <= end_day:
            touched.extend(i for i in self.instances_on(start) if i.start <= last and i.end > first)
            start += _DAY
        touched.sort(key=lambda instance: instance.start)
        # is there a time with no shift between ``first`` and ``last``, both included?
        reached, none_planned = first, False
        for instance in touched:
            if instance.start > reached:
                none_planned = True
            reached = max(reached, instance.end)
        if reached <= last:
            none_planned = True
        if len(touched) + none_planned == 1:
            return ShiftAnswer(certain=True, shift=touched[0] if touched else None)
        return ShiftAnswer(
            certain=False, shift=None, candidates=tuple(touched), none_planned=none_planned
        )

    def _instant(self, day: dt.date, since_midnight: dt.timedelta) -> dt.datetime:
        """The instant of a wall-clock time of the site, counted from a date's midnight.

        One rule, so that a later wall-clock time is never an earlier instant (law S-1): a
        time that occurs twice when the clocks go back is its first occurrence, and a time
        the clocks skip is the moment they change.
        """
        wall = dt.datetime.combine(day, dt.time(0)) + since_midnight
        as_first = wall.replace(tzinfo=self._zone, fold=0).astimezone(dt.UTC)
        if as_first.astimezone(self._zone).replace(tzinfo=None) == wall:
            return as_first
        # The clocks skip this wall-clock time. Read with the offset before the change it
        # lands after the change, and with the offset after it lands before: the change is
        # between the two, at the first second that has the later offset.
        before = wall.replace(tzinfo=self._zone, fold=1).astimezone(dt.UTC)
        later = as_first.astimezone(self._zone).utcoffset()
        low, high = int(before.timestamp()), int(as_first.timestamp())
        while high - low > 1:
            middle = (low + high) // 2
            offset = dt.datetime.fromtimestamp(middle, dt.UTC).astimezone(self._zone).utcoffset()
            if offset == later:
                high = middle
            else:
                low = middle
        return dt.datetime.fromtimestamp(high, dt.UTC)


def _since_midnight(at: dt.time) -> dt.timedelta:
    return dt.timedelta(
        hours=at.hour, minutes=at.minute, seconds=at.second, microseconds=at.microsecond
    )


def _aware(instant: dt.datetime) -> dt.datetime:
    """An instant is a time in UTC. One with no zone is refused, never guessed (one clock)."""
    if instant.tzinfo is None or instant.utcoffset() is None:
        msg = f"an instant must say its zone: {instant.isoformat()} does not"
        raise ValueError(msg)
    return instant.astimezone(dt.UTC)


def _two_shifts_at_once(calendar: ShiftCalendar) -> str | None:
    """Two shifts of a calendar that would share an instant, or None (law S-1).

    It is decided on the site's wall clock, where a calendar is written: two shifts that do
    not share a wall-clock time share no instant, on any date and across any change of the
    clocks, because :meth:`ShiftCalendar._instant` never puts a later wall-clock time at an
    earlier instant. Every way two shifts can meet is looked at once: the shifts of one day;
    a day and the day after it, for each day of the week of each pattern; the last day of a
    pattern and the first of the next; and each exception with the days around it.
    """
    days = {exception.date: exception.shifts for exception in calendar.exceptions}

    def plain(pattern: Pattern, weekday: int) -> tuple[Shift, ...]:
        return tuple(shift for shift in pattern.shifts if DAYS[weekday] in shift.days)

    def on(day: dt.date) -> tuple[Shift, ...] | None:
        if day < calendar.patterns[0].since:
            return None
        if day in days:
            return days[day]
        in_force = [pattern for pattern in calendar.patterns if pattern.since <= day][-1]
        return plain(in_force, day.weekday())

    def clash(today: tuple[Shift, ...], tomorrow: tuple[Shift, ...], what: str) -> str | None:
        names = [shift.name for shift in today]
        twice = sorted({name for name in names if names.count(name) > 1})
        if twice:
            return f"{what}: two shifts are named {twice[0]!r}"
        spans = [(shift.name, *shift.span(), "") for shift in today]
        spans += [
            (shift.name, start + _DAY, end + _DAY, " of the next day")
            for shift in tomorrow
            for start, end in (shift.span(),)
        ]
        for n, (name, start, end, when) in enumerate(spans):
            for other, begins, ends, then in spans[n + 1 :]:
                if when and then:
                    continue  # two shifts of the next day are looked at as that day's own
                if start < ends and begins < end:
                    return (
                        f"{what}: shift {name!r}{when} and shift {other!r}{then} "
                        "would run at the same time"
                    )
        return None

    for pattern in calendar.patterns:
        for weekday in range(7):
            problem = clash(
                plain(pattern, weekday),
                plain(pattern, (weekday + 1) % 7),
                f"the pattern from {pattern.since}, {DAYS[weekday]}",
            )
            if problem:
                return problem
    around = {pattern.since - _DAY for pattern in calendar.patterns[1:]}
    for exception in calendar.exceptions:
        around.update((exception.date - _DAY, exception.date))
    for day in sorted(around):
        today = on(day)
        if today is None:
            continue
        problem = clash(today, on(day + _DAY) or (), f"{day}")
        if problem:
            return problem
    return None


# -- the versions a hub holds -------------------------------------------------------------


@dataclass(frozen=True)
class CalendarRefusal:
    """A calendar document that was not taken, and why."""

    file: str
    cause: str

    def describe(self) -> dict[str, str]:
        return {"file": self.file, "cause": self.cause}


@dataclass
class Calendars:
    """The calendar versions a hub holds, by site and version, and each document refused.

    ``source`` is where they were read from; None means the hub was given no place to read
    a calendar from, which :meth:`get` then says.
    """

    source: str | None = None
    refused: list[CalendarRefusal] = field(default_factory=list)
    _held: dict[str, dict[int, ShiftCalendar]] = field(default_factory=dict)

    @classmethod
    def of(cls, *calendars: ShiftCalendar, source: str = "given") -> Calendars:
        """The calendars given, as a hub holds them. For a caller that already has them."""
        held = cls(source=source)
        for calendar in calendars:
            held._held.setdefault(calendar.site, {})[calendar.version] = calendar
        return held

    @classmethod
    def load(cls, directory: Path) -> Calendars:
        """Read every calendar document of a directory: one ``.json`` file per version.

        A document is taken, or it is refused with its cause and the others go on. Documents
        that claim one site and version and differ are all refused: nothing says which is
        that version (law S-2).
        """
        held = cls(source=str(directory))
        if not directory.is_dir():
            held._refuse(directory.name, "the calendar directory does not exist")
            return held
        read: dict[tuple[str, int], list[tuple[str, ShiftCalendar]]] = {}
        for file in sorted(directory.glob("*.json")):
            try:
                # Read by the hash form's strict reader, which refuses what the model's own
                # JSON reader takes (a key written twice, NaN), then validated from the
                # canonical bytes: the model is strict, so it is built from JSON, and the
                # JSON it is built from is the document that was accepted.
                calendar = ShiftCalendar.model_validate_json(c14n.read_path(file).canonical)
            except c14n.Refused as refused:
                held._refuse(file.name, f"the hash form refuses the file: {refused}")
                continue
            except ValidationError as error:
                held._refuse(file.name, _why_invalid(error))
                continue
            except (OSError, UnicodeDecodeError) as error:
                held._refuse(file.name, f"the file cannot be read: {error}")
                continue
            read.setdefault((calendar.site, calendar.version), []).append((file.name, calendar))
        for (site, version), documents in read.items():
            names = ", ".join(name for name, _ in documents)
            if len({calendar.hash for _, calendar in documents}) > 1:
                for name, _ in documents:
                    held._refuse(
                        name,
                        f"version {version} of site {site!r} is claimed by documents that "
                        f"differ ({names}): nothing says which is that version",
                    )
                continue
            for name, _ in documents[1:]:
                held._refuse(name, f"it is the same document as {documents[0][0]}")
            held._held.setdefault(site, {})[version] = documents[0][1]
        return held

    def _refuse(self, file: str, cause: str) -> None:
        self.refused.append(CalendarRefusal(file=file, cause=cause))
        logger.warning("shift calendar document %s is refused: %s", file, cause)

    @property
    def sites(self) -> list[str]:
        return sorted(self._held)

    def get(self, site: str | None = None, version: int | None = None) -> ShiftCalendar:
        """One version of one site's calendar: the newest version when none is named, and
        the only site when none is named and the hub holds one."""
        if not self._held:
            raise NoCalendarError(self._why_none(), missing="calendar")
        if site is None:
            if len(self._held) > 1:
                msg = f"the hub holds calendars of {len(self._held)} sites; name one of "
                raise NoCalendarError(msg + ", ".join(self.sites), missing="site")
            site = self.sites[0]
        versions = self._held.get(site)
        if versions is None:
            msg = f"the hub holds no calendar of site {site!r}; it holds "
            raise NoCalendarError(msg + ", ".join(self.sites), missing="site")
        if version is None:
            return versions[max(versions)]
        if version not in versions:
            held = ", ".join(str(number) for number in sorted(versions))
            msg = f"site {site!r} has no calendar version {version}; it has {held}"
            raise NoCalendarError(msg, missing="version")
        return versions[version]

    def _why_none(self) -> str:
        if self.source is None:
            return "the hub was given no place to read a shift calendar from"
        if self.refused:
            last = self.refused[-1]
            return (
                f"no shift calendar could be taken from {self.source}: {len(self.refused)} "
                f"refused, the last {last.file}: {last.cause}"
            )
        return f"{self.source} holds no shift calendar"

    def describe(self) -> dict[str, Any]:
        """For the hub's status and health: what is held, and each document refused."""
        return {
            "source": self.source,
            "sites": {
                site: {
                    "timezone": versions[max(versions)].timezone,
                    "newest_version": max(versions),
                    "versions": {str(n): versions[n].hash for n in sorted(versions)},
                }
                for site, versions in sorted(self._held.items())
            },
            "refused": [refusal.describe() for refusal in self.refused],
            "cause": self._why_none() if not self._held else None,
        }


def _why_invalid(error: ValidationError) -> str:
    """A validation error in a line: where and what, without the values it was given."""
    problems = [
        f"{'.'.join(str(part) for part in problem['loc']) or 'the document'}: {problem['msg']}"
        for problem in error.errors(include_url=False, include_input=False)[:3]
    ]
    more = len(error.errors()) - len(problems)
    return "; ".join(problems) + (f"; and {more} more" if more > 0 else "")
