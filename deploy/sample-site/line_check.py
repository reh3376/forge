"""The line's check: follow the simulated machine's values as far as the line reaches (A-23).

The line (``docs/ROADMAP.md`` §4) joins the parts between a controller and a decision, one
step at a time. Each step adds a stage here, and CI's real-stack job runs every stage on every
change. A stage compares what Forge holds with what the machine's schedule says the value was,
so the right answer comes from the schedule and from neither Forge nor this check's author.

Stage 1 (FB-372): forge-ot holds the simulated machine's signals, each equal to the
schedule's value at the time it is stamped with, and each current.

Standard library only: it runs on a bare CI runner. ``--hub`` is the hub's address.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import machine_schedule

if TYPE_CHECKING:
    from collections.abc import Callable

    Get = Callable[[str, dict[str, str]], Any]

SITE = Path(__file__).resolve().parent
#: The last part of a tag's path, and the signal of the schedule it carries.
SIGNAL = {
    "StateCurrent": "state",
    "UnitModeCurrent": "mode",
    "ProdProcessedCount": "total",
    "ProdDefectiveCount": "rejects",
    "MachDesignSpeed": "design_speed",
    "PlannedProduction": "planned",
}
COUNTS = ("total", "rejects")
#: How far a value's stamp may be from the moment the machine read its schedule, in seconds:
#: forge-ot corrects a stamp by the clock offset it measured, and that estimate moves.
STAMP_SLACK = 2
#: How old a value may be, in seconds, and still be what the machine publishes now.
CURRENT_WITHIN = 8


class LineBroken(Exception):  # noqa: N818  (it names what was found, not an error class)
    """A stage does not hold. The message says what differs."""


def sample_tags(site: Path = SITE) -> dict[str, str]:
    """Each tag path of the sample site, with the signal it carries."""
    tags = {}
    for file in sorted((site / "ot" / "tags").glob("*.tags.json")):
        for tag in json.loads(file.read_text(encoding="utf-8")):
            signal = SIGNAL.get(tag["path"].rsplit("/", 1)[-1])
            if signal is not None:
                tags[tag["path"]] = signal
    if sorted(tags.values()) != sorted(SIGNAL.values()):
        raise LineBroken(f"the sample site's tags carry {sorted(tags.values())}; six were expected")
    return tags


def _around(schedule: machine_schedule.Schedule, moment: datetime, slack: int) -> list[Any]:
    return [
        machine_schedule.signals_at(schedule, moment + timedelta(seconds=offset))
        for offset in range(-slack, slack + 1)
    ]


def differences(
    rows: list[dict[str, Any]],
    tags: dict[str, str],
    schedule: machine_schedule.Schedule,
    now: datetime,
) -> list[str]:
    """What differs between the values forge-ot holds and the schedule. Empty when none does."""
    found = []
    by_path = {row["path"]: row for row in rows}
    for path, signal in tags.items():
        name = path.rsplit("/", 1)[-1]
        row = by_path.get(path)
        if row is None or row.get("quality") != "GOOD":
            found.append(f"{name}: quality {row.get('quality') if row else 'no answer'}")
            continue
        if not row.get("source_timestamp"):
            found.append(f"{name}: no source time")
            continue
        stamp = datetime.fromisoformat(row["source_timestamp"].replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            found.append(f"{name}: a source time with no time zone ({row['source_timestamp']})")
            continue
        value = row["value"]
        at_stamp = [getattr(s, signal) for s in _around(schedule, stamp, STAMP_SLACK)]
        current = [getattr(s, signal) for s in _around(schedule, now, CURRENT_WITHIN)]
        if signal in COUNTS:
            if not at_stamp[0] <= value <= at_stamp[-1]:
                found.append(
                    f"{name}: {value} at {stamp.isoformat()}; the schedule gives "
                    f"{at_stamp[0]} to {at_stamp[-1]} around that time"
                )
            elif not current[0] <= value <= current[-1]:
                found.append(
                    f"{name}: {value} is not current; "
                    f"the machine is at {current[0]} to {current[-1]}"
                )
        elif value not in at_stamp:
            found.append(
                f"{name}: {value!r} at {stamp.isoformat()}; "
                f"the schedule gives {sorted(set(at_stamp))}"
            )
        elif value not in current:
            found.append(
                f"{name}: {value!r} is not current; the machine is at {sorted(set(current))}"
            )
    return found


def stage_1(
    get: Get,
    *,
    site: Path = SITE,
    wait: float = 90.0,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    sleep: Callable[[float], None] = time.sleep,
) -> str:
    """forge-ot holds the simulated machine's signals. Returns one line saying what it saw."""
    schedule = machine_schedule.load(site / "schedule.json")
    tags = sample_tags(site)
    deadline = time.monotonic() + wait
    found = ["never asked"]
    while True:
        try:
            rows = get("/api/v1/ot/objects/values", {"paths": ",".join(tags)})
            found = differences(rows, tags, schedule, clock())
        except (OSError, ValueError, KeyError, TypeError) as error:
            found = [f"the hub did not answer: {type(error).__name__}: {error}"]
        if not found:
            break
        if time.monotonic() >= deadline:
            raise LineBroken(
                "stage 1: forge-ot does not hold the simulated machine's signals:\n  "
                + "\n  ".join(found)
            )
        sleep(2.0)
    held = {tags[row["path"]]: row["value"] for row in rows if row["path"] in tags}
    return (
        f"stage 1 holds: forge-ot has {schedule.machine}'s six signals, each as the schedule gives "
        f"it: {machine_schedule.STATES[held['state']]}, {machine_schedule.MODES[held['mode']]}, "
        f"{held['total']} made, {held['rejects']} rejected"
    )


STAGES = (stage_1,)


def over_http(hub: str) -> Get:
    def get(path: str, query: dict[str, str]) -> Any:
        url = f"{hub.rstrip('/')}{path}?{urllib.parse.urlencode(query)}"
        with urllib.request.urlopen(url, timeout=10) as answer:
            return json.loads(answer.read().decode("utf-8"))

    return get


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--hub", default="http://localhost:8000", help="the hub's address")
    parser.add_argument("--wait", type=float, default=90.0, help="seconds to wait for a stage")
    options = parser.parse_args(arguments)
    get = over_http(options.hub)
    try:
        for stage in STAGES:
            print(stage(get, wait=options.wait), flush=True)
    except LineBroken as broken:
        print(f"the line is broken: {broken}", file=sys.stderr)
        return 1
    print(f"the line holds as far as it reaches: {len(STAGES)} of 9 steps")
    return 0


if __name__ == "__main__":
    sys.exit(main())
