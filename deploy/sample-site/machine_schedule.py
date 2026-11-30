"""The simulated machine's day, as data, and what it publishes at any moment (FB-372).

The machine is a function of the clock and nothing else. Its state, mode, counts and planned
signal at a time follow from the schedule alone. So a restart changes nothing, a counter
never steps back, and the right answer for any window (the counts, the time in each state,
and from them OEE) can be worked out from the schedule by anyone, without the machine and
without Forge. That is what the line's check compares Forge with.

Standard library only: the check of the line imports this on a bare CI runner.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

#: PackML's states by code: OPC 30050 release 1.01, Annex B, Table B.1 (read 2026-11-30).
#: The state framework's library model replaces this table when it is built (FB-337).
STATES = {
    1: "Clearing",
    2: "Stopped",
    3: "Starting",
    4: "Idle",
    5: "Suspended",
    6: "Execute",
    7: "Stopping",
    8: "Aborting",
    9: "Aborted",
    10: "Holding",
    11: "Held",
    12: "Unholding",
    13: "Suspending",
    14: "Unsuspending",
    15: "Resetting",
    16: "Completing",
    17: "Complete",
}
EXECUTE = 6
#: PackML's unit modes by code: OPC 30050 release 1.01, section 6.5.2, Table 12 (read
#: 2026-11-30). Code 0 is "Invalid" there and is no mode a machine is in; a server's own
#: modes start at 4.
MODES = {1: "Produce", 2: "Maintenance", 3: "Manual"}

_MS_PER_MINUTE = 60_000


class ScheduleError(ValueError):
    """The schedule is not one a machine can follow. The message is the cause."""


@dataclass(frozen=True)
class Segment:
    """One stretch of the machine's day: how long, in which state and mode, planned or not."""

    seconds: int
    state: int
    mode: int
    planned: bool
    parts_per_minute: int = 0  # made while in Execute
    rejects_per_thousand: int = 0  # of the parts made in this stretch


@dataclass(frozen=True)
class Schedule:
    machine: str
    epoch: datetime  # the counters are zero here, and the first segment begins
    design_speed: int  # parts per minute the machine is rated for
    segments: tuple[Segment, ...]

    @property
    def period_ms(self) -> int:
        return sum(s.seconds for s in self.segments) * 1000


@dataclass(frozen=True)
class Signals:
    """What the machine's controller publishes at one moment."""

    state: int
    mode: int
    planned: bool
    total: int  # parts made since the epoch
    rejects: int  # of those, rejected
    design_speed: int


def _whole(value: object, what: str, low: int, high: int | None = None) -> int:
    if type(value) is not int:  # a bool is not a number
        raise ScheduleError(f"{what} is a whole number; got {value!r}")
    if value < low or (high is not None and value > high):
        limit = f"from {low} to {high}" if high is not None else f"{low} or more"
        raise ScheduleError(f"{what} is {limit}; got {value}")
    return value


def parse(document: object) -> Schedule:
    """A schedule from its JSON document, checked once. Refuses with the cause."""
    if not isinstance(document, dict):
        raise ScheduleError("the schedule is a JSON object")
    known = {"machine", "epoch", "design_speed", "segments"}
    if set(document) != known:
        raise ScheduleError(
            f"the schedule has exactly the fields {sorted(known)}; got {sorted(document)}"
        )
    machine = document["machine"]
    if not isinstance(machine, str) or not machine:
        raise ScheduleError(f"machine is a name; got {machine!r}")
    try:
        epoch = datetime.fromisoformat(str(document["epoch"]))
    except ValueError as error:
        raise ScheduleError(f"epoch is a time: {error}") from error
    if epoch.tzinfo is None:
        raise ScheduleError("epoch states its time zone")
    design_speed = _whole(document["design_speed"], "design_speed", 1)
    raw = document["segments"]
    if not isinstance(raw, list) or not raw:
        raise ScheduleError("segments is a list with at least one stretch")
    segments = []
    for n, item in enumerate(raw, start=1):
        where = f"segment {n}"
        fields = {"seconds", "state", "mode", "planned"}
        optional = {"parts_per_minute", "rejects_per_thousand"}
        if not isinstance(item, dict) or not fields <= set(item) <= fields | optional:
            raise ScheduleError(f"{where} has {sorted(fields)} and may have {sorted(optional)}")
        state = _whole(item["state"], f"{where}: state", 1)
        if state not in STATES:
            raise ScheduleError(f"{where}: state {state} is not a PackML state")
        mode = _whole(item["mode"], f"{where}: mode", 1)
        if mode not in MODES:
            raise ScheduleError(f"{where}: mode {mode} is not a PackML unit mode")
        if type(item["planned"]) is not bool:
            raise ScheduleError(f"{where}: planned is true or false; got {item['planned']!r}")
        speed = _whole(
            item.get("parts_per_minute", 0), f"{where}: parts_per_minute", 0, design_speed
        )
        if speed and state != EXECUTE:
            raise ScheduleError(f"{where}: parts are made only in Execute, not in {STATES[state]}")
        segments.append(
            Segment(
                seconds=_whole(item["seconds"], f"{where}: seconds", 1),
                state=state,
                mode=mode,
                planned=item["planned"],
                parts_per_minute=speed,
                rejects_per_thousand=_whole(
                    item.get("rejects_per_thousand", 0), f"{where}: rejects_per_thousand", 0, 1000
                ),
            )
        )
    return Schedule(machine, epoch.astimezone(UTC), design_speed, tuple(segments))


def load(path: Path | str) -> Schedule:
    try:
        return parse(json.loads(Path(path).read_text(encoding="utf-8")))
    except json.JSONDecodeError as error:
        raise ScheduleError(f"{path} is not JSON: {error}") from error


def _made(segment: Segment, ms: int) -> tuple[int, int]:
    """Parts made and parts rejected in ``ms`` of a segment, scaled so both stay whole numbers."""
    made = segment.parts_per_minute * ms
    return made, made * segment.rejects_per_thousand


def signals_at(schedule: Schedule, moment: datetime) -> Signals:
    """What the machine publishes at ``moment``. The same moment always gives the same answer."""
    if moment.tzinfo is None:
        raise ScheduleError("a moment states its time zone")
    elapsed = int((moment - schedule.epoch).total_seconds() * 1000)
    if elapsed < 0:
        raise ScheduleError(f"{moment.isoformat()} is before the schedule's epoch")
    periods, into = divmod(elapsed, schedule.period_ms)
    made = rejected = 0
    for segment in schedule.segments:  # one whole period
        a, b = _made(segment, segment.seconds * 1000)
        made, rejected = made + a, rejected + b
    made, rejected = made * periods, rejected * periods
    current = schedule.segments[-1]
    for segment in schedule.segments:
        length = segment.seconds * 1000
        a, b = _made(segment, min(into, length))
        made, rejected = made + a, rejected + b
        if into < length:
            current = segment
            break
        into -= length
    return Signals(
        state=current.state,
        mode=current.mode,
        planned=current.planned,
        total=made // _MS_PER_MINUTE,
        rejects=rejected // (_MS_PER_MINUTE * 1000),
        design_speed=schedule.design_speed,
    )
