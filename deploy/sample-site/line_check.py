"""The line's check: follow the simulated machine's values as far as the line reaches (A-23).

The line (``docs/ROADMAP.md`` §4) joins the parts between a controller and a decision, one
step at a time. Each step adds a stage here, and CI's real-stack job runs every stage on every
change. A stage compares what Forge holds with what the machine's schedule says the value was,
so the right answer comes from the schedule and from neither Forge nor this check's author.

Stage 1 (FB-372): forge-ot is connected to the simulated machine and trusts its clock,
judged at least three times; and it holds the machine's signals, each equal to the
schedule's value at the time it is stamped with, and each current.

Stage 2 (FB-373): forge-ot's records reach the hub over the module's link. On the session
the link holds, what forge-ot says it sent is what the hub says it received, none refused;
nothing piles up on the link and it does not keep failing; and over a few seconds records
arrive when the schedule says the machine made parts, and none when it says nothing changed.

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
from dataclasses import dataclass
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


def controller_differences(get: Get, probes: int) -> list[str]:
    """What stands between forge-ot and its controllers, in forge-ot's own words.

    forge-ot holds a controller's clock to its tolerance class and delivers nothing from one
    it refuses, while its tags still show the last values. So the values alone prove nothing:
    the link to the controller must be up and its clock judged, ``probes`` times at least.
    """
    status = get("/api/v1/ot/control/status", {}).get("connections") or {}
    links = status.get("connections") or {}
    if not links:
        return ["forge-ot has no connection to a controller"]
    found = []
    for name, link in links.items():
        gate = link.get("clock_gate") or {}
        if name in (status.get("clock_refused") or []):
            found.append(f"forge-ot refuses {name} for its clock: {gate.get('cause')}")
        elif not link.get("connected"):
            found.append(f"forge-ot is not connected to {name}: {link.get('connection_state')}")
        elif int(link.get("probes") or 0) < probes:
            found.append(
                f"forge-ot has read {name}'s clock {link.get('probes') or 0} time(s); "
                f"it is judged after {probes}"
            )
    return found


def stage_1(
    get: Get,
    *,
    site: Path = SITE,
    wait: float = 90.0,
    probes: int = 3,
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
            found = controller_differences(get, probes) + differences(rows, tags, schedule, clock())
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
    state, mode = machine_schedule.STATES[held["state"]], machine_schedule.MODES[held["mode"]]
    return (
        f"stage 1 holds: forge-ot trusts {schedule.machine}'s clock and has its six signals, each "
        f"as the schedule gives it: {state}, {mode}, {held['total']} made, "
        f"{held['rejects']} rejected"
    )


#: The most records the link sends in one call: how far the hub's count may be ahead of the
#: module's between two looks.
LINK_BATCH = 100


def _link(get: Get) -> dict[str, Any]:
    module = get("/v1/info", {}).get("ot_module") or {}
    return module.get("hub_link") or {"state": "absent", "cause": "the hub hosts no forge-ot"}


def _session(get: Get, session_id: str | None) -> dict[str, Any] | None:
    served = get("/v1/ingest/stats", {}).get("grpc") or {}
    for session in served.get("sessions", []):
        if session.get("adapter_id") == "forge-ot" and session.get("session_id") == session_id:
            return session
    return None


@dataclass(frozen=True)
class Look:
    """Both ends of forge-ot's link at one moment, and what differs between them."""

    found: tuple[str, ...]  # empty when the two ends agree
    session_id: str | None = None
    received: int = 0  # the hub's count on that session
    failures: int = 0  # the link's count of calls that failed, over its life
    last_failure: str | None = None


def link_differences(get: Get) -> Look:
    """Look at the module's end of the link, the hub's, and the module's again.

    The two ends are compared within one session: the link counts what it sent on the
    session it holds, and the hub counts what it received on it. What the hub has that the
    link does not count as sent may only be the batch being sent at that moment.
    """
    before = _link(get)
    if before.get("state") != "linked":
        why = before.get("cause") or before.get("last_failure") or "no cause given"
        return Look((f"forge-ot's link is {before.get('state')}: {why}",))
    session = _session(get, before.get("session_id"))
    after = _link(get)
    if after.get("session_id") != before.get("session_id"):
        return Look(("forge-ot's link registered again while it was looked at",))
    if session is None:
        return Look(("the hub has no session for forge-ot's link",))
    found = []
    received = int(session.get("records_received") or 0)
    low, high = before["session_sent"], after["session_sent"] + after["sending"]
    if not low <= received <= high:
        found.append(
            f"on this session the hub received {received}; forge-ot had sent {low} before that "
            f"look, and {after['session_sent']} after it with {after['sending']} being sent"
        )
    if after["sent"] < len(SIGNAL):
        found.append(
            f"forge-ot has sent {after['sent']} records; each of the six signals sends one"
        )
    stats = session.get("stats") or {}
    refused = {name: stats[name] for name in ("rejected", "failed") if stats.get(name)}
    if session.get("parse_rejected"):
        refused["parse_rejected"] = session["parse_rejected"]
    if refused:
        found.append(f"the hub did not take every record: {refused}")
    if session.get("clock_state") != "OK":
        found.append(f"the hub holds forge-ot's clock as {session.get('clock_state')}")
    if session.get("last_error"):
        found.append(f"the hub's last error for the session: {session['last_error']}")
    if after.get("dropped_full"):
        found.append(f"forge-ot's link dropped {after['dropped_full']} records for want of room")
    if after["waiting"] > LINK_BATCH:
        found.append(
            f"{after['waiting']} records wait on forge-ot's link: a link that keeps up holds "
            "less than a batch"
        )
    return Look(
        tuple(found),
        session_id=after["session_id"],
        received=received,
        failures=int(after.get("failures") or 0),
        last_failure=after.get("last_failure"),
    )


def stage_2(
    get: Get,
    *,
    site: Path = SITE,
    wait: float = 90.0,
    window: float = 6.0,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    sleep: Callable[[float], None] = time.sleep,
) -> str:
    """forge-ot's records reach the hub over its link. Returns one line saying what it saw."""
    schedule = machine_schedule.load(site / "schedule.json")
    deadline = time.monotonic() + wait

    def settled() -> Look:
        """Look until the two ends agree, or say what differs when the time is up."""
        while True:
            try:
                look = link_differences(get)
            except (OSError, ValueError, KeyError, TypeError) as error:
                look = Look((f"the hub did not answer: {type(error).__name__}: {error}",))
            if not look.found:
                return look
            if time.monotonic() >= deadline:
                raise LineBroken(
                    "stage 2: forge-ot's records do not reach the hub:\n  "
                    + "\n  ".join(look.found)
                )
            sleep(2.0)

    while True:  # one window, seen from one session at both ends
        first = settled()
        began = clock()
        sleep(window)
        second = link_differences(get)
        ended = clock()
        if second.session_id == first.session_id or time.monotonic() >= deadline:
            break
    found = list(second.found)
    arrived = second.received - first.received
    failed = second.failures - first.failures
    seconds = int((ended - began).total_seconds())
    if failed > 0:
        found.append(
            f"forge-ot's link failed {failed} time(s) in {seconds} s: {second.last_failure}"
        )
    inside = timedelta(seconds=1)
    made = (
        machine_schedule.signals_at(schedule, ended - inside).total
        - machine_schedule.signals_at(schedule, began + inside).total
    )
    around = {
        machine_schedule.signals_at(schedule, began + timedelta(seconds=offset))
        for offset in range(-3, seconds + 4)
    }
    if not found and made >= 2 and arrived < 1:
        found.append(
            f"the machine made {made} parts in {seconds} s and no record arrived at the hub"
        )
    if not found and len(around) == 1 and arrived:
        found.append(
            f"nothing changed on the machine for {seconds} s and {arrived} records arrived"
        )
    if found:
        raise LineBroken(
            "stage 2: forge-ot's records do not reach the hub as the schedule says:\n  "
            + "\n  ".join(found)
        )
    doing = f"made {made} parts" if made > 0 else "changed nothing"
    return (
        f"stage 2 holds: forge-ot's records reach the hub over its link: {second.received} "
        f"received on its session, none refused; {arrived} arrived in {seconds} s while the "
        f"machine {doing}"
    )


STAGES = (stage_1, stage_2)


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
