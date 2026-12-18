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

Stage 3 (FB-374): the hub keeps what it receives and gives it back. Its store is the one
named (``--record-store``) and can be reached; each signal's records come back once, in the
order of the times they were read, each value the schedule's at its own time; and the store
is as current as the machine. ``--remember`` and ``--kept`` hold a restart of the hub to it:
what was held before is held after. ``--outage`` holds a stop of the hub's database to it:
the part count in the store has no hole across the time the database was down.

Stage 7 (FB-375): each record names where it belongs, and the hub knows the site's shifts.
Every record of the sample machine carries the machine and the area its tag declares and
the site its module declares, read from the site's own files and never from the shape of a
tag path; forge-ot refused no tag definition; the hub counts no record as missing a context
field; and the hub holds the newest version of the site's shift calendar and gives, for the
time and the margin of each signal's newest record, a shift of that calendar that the
answer's own times bear out. A shift is not stored on a record: it is asked for.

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
from functools import partial
from itertools import pairwise
from pathlib import Path
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
import machine_schedule

if TYPE_CHECKING:
    from collections.abc import Callable

    #: Ask the hub: a path and a query; with a third argument, that body is posted.
    Get = Callable[..., Any]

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
    """What differs between the values forge-ot holds and the schedule. Empty when none does.

    The schedule runs on the machine's own clock, so a value is held to it at the stamp the
    machine sent, ``source_timestamp_as_sent``, where forge-ot gives one: its
    ``source_timestamp`` is the same moment in Forge's time (FB-389). ``now`` is the
    machine's time too.
    """
    found = []
    by_path = {row["path"]: row for row in rows}
    for path, signal in tags.items():
        name = path.rsplit("/", 1)[-1]
        row = by_path.get(path)
        if row is None or row.get("quality") != "GOOD":
            found.append(f"{name}: quality {row.get('quality') if row else 'no answer'}")
            continue
        sent = row.get("source_timestamp_as_sent") or row.get("source_timestamp")
        if not sent:
            found.append(f"{name}: no source time")
            continue
        stamp = datetime.fromisoformat(sent.replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            found.append(f"{name}: a source time with no time zone ({sent})")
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

    forge-ot reads each controller's clock and judges every value's time between two of its
    readings (FB-389). It delivers nothing from a controller whose clock it cannot read, and
    marks every value from one whose clock is in fault as not reliably ordered, while the
    tags still show the last values. So the values alone prove nothing: the link to the
    controller must be up and its clock steady, read ``probes`` times at least.
    """
    status = get("/api/v1/ot/control/status", {}).get("connections") or {}
    links = status.get("connections") or {}
    if not links:
        return ["forge-ot has no connection to a controller"]
    found = []
    for name, link in links.items():
        clock = link.get("clock") or {}
        state = link.get("clock_state")
        if name in (status.get("clock_refused") or []):
            found.append(f"forge-ot cannot read {name}'s clock: {clock.get('cause')}")
        elif not link.get("connected"):
            found.append(f"forge-ot is not connected to {name}: {link.get('connection_state')}")
        elif state != "STEADY":
            found.append(f"forge-ot holds {name}'s clock as {state}: {clock.get('cause')}")
        elif int(link.get("clock_samples") or 0) < probes:
            found.append(
                f"forge-ot has read {name}'s clock {link.get('clock_samples') or 0} time(s); "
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
    if module.get("admitted") is False:
        # forge-ot was refused at its mount: the hub says why, and so does the check (FB-164)
        return {
            "state": "absent",
            "cause": (
                f"the hub refused forge-ot at its mount ({module.get('cause')}, instance "
                f"{module.get('instance_id') or 'not presented'}): {module.get('refusal')}"
            ),
        }
    return module.get("hub_link") or {"state": "absent", "cause": "the hub hosts no forge-ot"}


def _session_began(get: Get) -> datetime | None:
    """When forge-ot's link registered the session it holds now, by the hub's clock."""
    session = _session(get, _link(get).get("session"))
    created = (session or {}).get("created_at")
    return _moment(created) if created else None


def _session(get: Get, shown: str | None) -> dict[str, Any] | None:
    """The hub's session for forge-ot's link: both ends show it by its label, never its id
    (FB-459)."""
    served = get("/v1/ingest/stats", {}).get("grpc") or {}
    for session in served.get("sessions", []):
        if session.get("adapter_id") == "forge-ot" and session.get("session") == shown:
            return session
    return None


@dataclass(frozen=True)
class Look:
    """Both ends of forge-ot's link at one moment, and what differs between them."""

    found: tuple[str, ...]  # empty when the two ends agree
    session: str | None = None  # the session's label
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
    session = _session(get, before.get("session"))
    after = _link(get)
    if after.get("session") != before.get("session"):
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
    if after.get("withheld"):
        # an honest module holds no value outside its agreement: a record its link withheld is a
        # fault of the module or of the release it agreed (FB-428), never part of a good run
        found.append(
            f"forge-ot's link withheld {after['withheld']} records its agreement could not "
            f"carry: {after.get('last_withheld')}"
        )
    if after["waiting"] > LINK_BATCH:
        found.append(
            f"{after['waiting']} records wait on forge-ot's link: a link that keeps up holds "
            "less than a batch"
        )
    return Look(
        tuple(found),
        session=after["session"],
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
        if second.session == first.session or time.monotonic() >= deadline:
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


#: How many parts the count may rise between two records of it that follow each other.
#: The machine publishes its count twice a second and makes two parts a second, so one
#: record follows the last by a part, or two or three when publications run together;
#: more than this and records are missing.
JUMP = 4
#: How many of the counts the machine published must be in the store: at least one for
#: every this many parts made.
PARTS_A_COUNT = 3


def _moment(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def _at(record: dict[str, Any]) -> datetime:
    return _moment(record["timestamp"]["source_time"])


def _history(get: Get, path: str, start: datetime, end: datetime) -> list[dict[str, Any]]:
    """All of a tag's records from ``start`` up to ``end``, as the hub gives them.

    A history cut short names the place to go on from, a time and a record id; following
    it gives every record once, however many share one time.
    """
    records: list[dict[str, Any]] = []
    query = {"tag_path": path, "start": start.isoformat(), "end": end.isoformat()}
    while True:
        page = get("/v1/records", query | {"limit": "5000"})
        records += page["records"]
        if not page["more"]:
            return records
        onward = page.get("next")
        if not onward or not page["records"]:
            raise LineBroken(
                f"stage 3: the hub's history of {path} is cut short and names no way on"
            )
        query = query | {"start": onward["start"], "after": onward["after"]}


def history_differences(
    held: dict[str, list[dict[str, Any]]], schedule: machine_schedule.Schedule
) -> list[str]:
    """What differs between the records the hub's store gave back and the schedule.

    ``held`` is each signal's records as read. Each record is in the store once: no id
    twice, and no two records of one signal read at one time. A signal's records are in
    the order of the times they were read, and each value is the schedule's at its own time.
    """
    found = []
    for signal, records in held.items():
        ids = [record["record_id"] for record in records]
        if len(set(ids)) != len(ids):
            found.append(f"{signal}: {len(ids) - len(set(ids))} records are in the store twice")
        times = [_at(record) for record in records]
        if len(set(times)) != len(times):
            found.append(
                f"{signal}: {len(times) - len(set(times))} records share the time of another: "
                "a value read once is in the store more than once"
            )
        if times != sorted(times):
            found.append(f"{signal}: its history is not in the order of the times read")
        for record, stamp in zip(records, times, strict=True):
            value = record["value"]["raw"]
            around = [getattr(s, signal) for s in _around(schedule, stamp, STAMP_SLACK)]
            agrees = around[0] <= value <= around[-1] if signal in COUNTS else value in around
            if record["value"]["quality"] != "GOOD" or not agrees:
                found.append(
                    f"{signal}: the store holds {value!r} ({record['value']['quality']}) at "
                    f"{stamp.isoformat()}; the schedule gives {sorted(set(around))} around then"
                )
                break  # one is enough to say what is wrong with a signal
    return found


def _holes(counts: list[dict[str, Any]], since: datetime, *, across: bool) -> list[str]:
    """Where the part count rose by more than a record or three make: records are missing.

    Every pair of counts that follow each other and were read since ``since``; with
    ``across``, also the pair that reaches over ``since`` from before it.
    """
    found = []
    for before, after in pairwise(counts):
        if _at(after) < since or (not across and _at(before) < since):
            continue
        rise = after["value"]["raw"] - before["value"]["raw"]
        if rise > JUMP:
            found.append(
                f"the part count rises by {rise} between {before['timestamp']['source_time']} "
                f"and {after['timestamp']['source_time']}: records read in between are missing"
            )
    return found[:3]


def _account_differences(info: dict[str, Any]) -> list[str]:
    """What forge-ot's link says it sent against what the store says it holds."""
    link = (info.get("ot_module") or {}).get("hub_link")
    store = info["record_store"]
    if not link:
        return [
            "the hub does not say what forge-ot's link sent: "
            "its count cannot be held to the store's"
        ]
    held = store["stored"] + store["already_held"] + store["refused"]
    if link["sent"] > held:
        return [
            f"forge-ot's link sent {link['sent']} records and the store accounts for {held} "
            f"({store['stored']} stored, {store['already_held']} held already, "
            f"{store['refused']} refused): the hub took records it did not store"
        ]
    return []


#: How far around a signal's newest record its copies are looked for: two starts judge one
#: stamp by their own readings of the controller's clock, a fraction of a millisecond apart.
READ_AGAIN = timedelta(seconds=5)


def _said(record: dict[str, Any]) -> tuple[Any, ...] | None:
    """What a record says: the clock that stamped it, the stamp as that clock sent it, its
    value and its quality. None when the source sent no stamp."""
    stamp = record["timestamp"]
    sent = stamp.get("source_time_as_sent")
    if sent is None:
        return None
    value = record["value"]
    return (stamp.get("source_clock"), sent, repr(value["raw"]), value["quality"])


def _read_again_differences(get: Get, tags: dict[str, str], info: dict[str, Any]) -> list[str]:
    """No signal's newest record is in the store more than once (FB-419).

    A module that starts reports every signal once, as it stands, whether or not it changed.
    The hub answers such a value as held already when it is what the signal said last. A hub
    that stores it again shows here after any restart: one stamp from the controller, one
    value and one quality, in more than one record. It can only show once the module has
    reported its signals, so the check waits for its link to have sent one record a signal.
    """
    link = (info.get("ot_module") or {}).get("hub_link") or {}
    if link and link.get("sent", 0) < len(tags):
        return [
            f"forge-ot's link has sent {link.get('sent', 0)} records since it started, fewer "
            f"than its {len(tags)} signals: not every signal has been reported as it stands"
        ]
    found = []
    for path, signal in tags.items():
        newest = get("/v1/records/latest", {"tag_path": path})["record"]
        if newest is None or (said := _said(newest)) is None:
            continue
        at = _at(newest)
        near = _history(get, path, at - READ_AGAIN, at + READ_AGAIN)
        copies = sum(1 for record in near if _said(record) == said)
        if copies > 1:
            found.append(
                f"{signal}: its newest record is in the store {copies} times: a value read "
                "again at a start was stored again"
            )
    return found


def _newest_differences(
    get: Get, tags: dict[str, str], schedule: machine_schedule.Schedule, now: datetime
) -> list[str]:
    """Each signal's newest record in the store is what the machine says now.

    Every signal has one, the six that never change among them, and a store that is
    behind the machine shows here: stage 1's rule, asked of the store.
    """
    rows = []
    for path in tags:
        record = get("/v1/records/latest", {"tag_path": path})["record"]
        if record is not None:
            rows.append(
                {
                    "path": path,
                    "value": record["value"]["raw"],
                    "quality": record["value"]["quality"],
                    "source_timestamp": record["timestamp"]["source_time"],
                    "source_timestamp_as_sent": record["timestamp"].get("source_time_as_sent"),
                }
            )
    return [f"the store's newest record: {one}" for one in differences(rows, tags, schedule, now)]


def stage_3(
    get: Get,
    *,
    site: Path = SITE,
    wait: float = 90.0,
    back: float = 120.0,
    store: str | None = None,
    kept: dict[str, list[dict[str, str]]] | None = None,
    outage: tuple[datetime, datetime] | None = None,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    sleep: Callable[[float], None] = time.sleep,
) -> str:
    """The hub keeps what it receives, and gives it back. Returns one line saying what it saw.

    ``store`` names where the records must be kept (the stack's hub: ``timescaledb``).
    ``kept`` is what a run before a restart of the hub remembered: each of those records is
    still held. ``outage`` is a time during which the hub's database was stopped: the part
    count the store holds has no hole across it.
    """
    schedule = machine_schedule.load(site / "schedule.json")
    tags = sample_tags(site)
    deadline = time.monotonic() + wait
    while True:
        found: list[str] = []
        held: dict[str, list[dict[str, Any]]] = {}
        try:
            info = get("/v1/info", {})
            said = info.get("record_store")
            if said is None:
                found.append("the hub was built with no record store: its records are in memory")
            elif store is not None and said["name"] != store:
                found.append(f"the hub keeps its records in {said['name']}, not in {store}")
            elif said["state"] != "ready":
                found.append(f"the hub's record store is {said['state']}: {said['cause']}")
            if not found:
                end = clock()
                start = end - timedelta(seconds=back)
                floor = _moment(said["since"]) if said.get("since") else start
                across = outage is not None
                if outage is not None:
                    floor = outage[0] - timedelta(seconds=10)
                    start = min(start, floor - timedelta(seconds=10))
                    began = _session_began(get)
                    if began is not None and began > outage[0]:
                        # The module's session began after the database stopped: what it read
                        # before cannot be told from what a restart missed, so the outage
                        # cannot be held (found by the attack on FB-389 part 2).
                        found.append(
                            f"forge-ot's link registered again at {began.isoformat()}, after "
                            f"the database stopped at {outage[0].isoformat()}: the outage "
                            "cannot be held"
                        )
                    elif began is not None and began > floor:
                        # The hub restarted just before: its gap is the restart's, held with
                        # --kept; every pair read since the session began is the outage's.
                        floor, across = began, False
                held = {signal: _history(get, path, start, end) for path, signal in tags.items()}
                found += history_differences(held, schedule)
                found += _newest_differences(get, tags, schedule, end)
                found += _read_again_differences(get, tags, info)
                found += _account_differences(info)
                found += _holes(held["total"], floor, across=across)
                for path, ones in (kept or {}).items():
                    times = [_moment(one["source_time"]) for one in ones]
                    still = _history(get, path, min(times), max(times) + timedelta(seconds=1))
                    gone = {one["record_id"] for one in ones} - {r["record_id"] for r in still}
                    if gone:
                        found.append(
                            f"{len(gone)} of the {len(ones)} records of "
                            f"{path.rsplit('/', 1)[-1]} held before the hub restarted are gone"
                        )
                if outage is not None:
                    made = (
                        machine_schedule.signals_at(schedule, outage[1]).total
                        - machine_schedule.signals_at(schedule, outage[0]).total
                    )
                    read = [r for r in held["total"] if outage[0] <= _at(r) <= outage[1]]
                    if made >= PARTS_A_COUNT and len(read) * PARTS_A_COUNT < made:
                        found.append(
                            f"the machine made {made} parts while the database was down, and "
                            f"the store holds {len(read)} counts read in that time"
                        )
        except (OSError, ValueError, KeyError, TypeError) as error:
            found.append(f"the hub did not answer: {type(error).__name__}: {error}")
        if not found:
            break
        if time.monotonic() >= deadline:
            raise LineBroken(
                "stage 3: the hub does not keep its records and give them back:\n  "
                + "\n  ".join(found)
            )
        sleep(2.0)
    count = sum(len(records) for records in held.values())
    line = (
        f"stage 3 holds: the hub keeps its records in {said['name']} and gives them back as the "
        f"schedule has them: {count} records of {len(held)} signals read in the last "
        f"{int((end - start).total_seconds())} s, each once and in the order of the times read, "
        "the newest of each signal what the machine says now, and none sent that is not stored"
    )
    if kept:
        line += (
            f"; the {sum(len(ones) for ones in kept.values())} records remembered before the "
            "hub restarted are still held"
        )
    if outage is not None:
        down = int((outage[1] - outage[0]).total_seconds())
        line += f"; the database was down for {down} s while the machine made {made} parts: " + (
            f"the {len(read)} counts read in that time are in the store, with no hole"
            if made >= PARTS_A_COUNT
            else "it made too few for this run to show more than that the hub recovered"
        )
    return line


def remembered(
    get: Get,
    site: Path = SITE,
    *,
    seconds: float = 60.0,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> dict[str, list[dict[str, str]]]:
    """What the store holds of each signal now, to ask for again after a restart: its
    records of the last minute, and its newest whenever that was read."""
    now = clock()
    found = {}
    for path in sample_tags(site):
        records = _history(get, path, now - timedelta(seconds=seconds), now)
        newest = get("/v1/records/latest", {"tag_path": path})["record"]
        if newest is not None and newest["record_id"] not in {r["record_id"] for r in records}:
            records.append(newest)
        if records:
            found[path] = [
                {"record_id": r["record_id"], "source_time": r["timestamp"]["source_time"]}
                for r in records
            ]
    return found


def until_making(seconds: int, site: Path = SITE, *, limit: int = 900) -> int:
    """How long from now until the machine makes parts for ``seconds`` without a stop."""
    schedule = machine_schedule.load(site / "schedule.json")
    now = datetime.now(UTC)

    def makes(at: datetime) -> bool:
        return (
            machine_schedule.signals_at(schedule, at + timedelta(seconds=1)).total
            > machine_schedule.signals_at(schedule, at).total
        )

    for delay in range(limit):
        begin = now + timedelta(seconds=delay + 2)
        if all(makes(begin + timedelta(seconds=second)) for second in range(seconds)):
            return delay
    raise LineBroken(f"the schedule has no {seconds} s of making parts in the next {limit} s")


# -- stage 7: each record names where it belongs, and the hub knows the site's shifts ------

#: An instant far from any change of the clocks, at which the calendar is read the plain way.
PLAIN_INSTANT = datetime(2026, 1, 15, 18, 0, 0, tzinfo=UTC)
WEEK = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def declared(site: Path = SITE) -> tuple[str, dict[str, tuple[str, str]]]:
    """What the site's files declare: its name, and each tag's machine and area."""
    control = json.loads((site / "ot" / "ot-control.json").read_text(encoding="utf-8"))
    places = {}
    for file in sorted((site / "ot" / "tags").glob("*.tags.json")):
        for tag in json.loads(file.read_text(encoding="utf-8")):
            places[tag["path"]] = (tag.get("equipment_id"), tag.get("area"))
    return control["site"], places


def newest_calendar(site: Path = SITE) -> dict[str, Any]:
    """The newest version of the site's shift calendar, as its files have it."""
    documents = [
        json.loads(file.read_text(encoding="utf-8"))
        for file in sorted((site / "calendar").glob("*.json"))
    ]
    if not documents:
        raise LineBroken("stage 7: the sample site has no shift calendar")
    return max(documents, key=lambda document: document["version"])


def plain_shift(calendar: dict[str, Any], instant: datetime) -> tuple[str, str] | None:
    """The shift of an instant by the plainest reading of a calendar: its name and its date.

    It reads the wall clock only, so it is right far from a change of the clocks and on a
    date with no exception, which is where it is used.
    """
    local = instant.astimezone(ZoneInfo(calendar["timezone"]))
    today, minute = local.date(), local.hour * 60 + local.minute
    in_force = [p for p in calendar["patterns"] if p["from"] <= today.isoformat()][-1]
    for shift in in_force["shifts"]:
        days = shift.get("days", WEEK)
        start, end = (int(shift[k][:2]) * 60 + int(shift[k][3:5]) for k in ("start", "end"))
        over = end <= start
        if WEEK[today.weekday()] in days and start <= minute < (1440 if over else end):
            return shift["name"], today.isoformat()
        if over and WEEK[(today.weekday() - 1) % 7] in days and minute < end:
            return shift["name"], (today - timedelta(days=1)).isoformat()
    return None


def shift_differences(
    get: Get, calendar: dict[str, Any], at: datetime, margin: float, what: str
) -> list[str]:
    """What the hub says of an instant's shift, held to the calendar and to its own times."""
    said = get("/v1/context/shifts/resolve", {}, {"at": at.isoformat(), "margin_seconds": margin})
    found = []
    if (said["site"], said["calendar_version"]) != (calendar["site"], calendar["version"]):
        found.append(
            f"the hub answers by version {said['calendar_version']} of site {said['site']}; "
            f"the site's newest calendar is version {calendar['version']} of {calendar['site']}"
        )
    names = {s["name"] for p in calendar["patterns"] for s in p["shifts"]}
    names |= {s["name"] for e in calendar.get("exceptions", []) for s in e["shifts"]}
    zone = ZoneInfo(calendar["timezone"])
    first, last = at - timedelta(seconds=margin), at + timedelta(seconds=margin)

    def wrong(shift: dict[str, Any]) -> str | None:
        start, end = _moment(shift["start"]), _moment(shift["end"])
        if shift["name"] not in names:
            return f"shift {shift['name']!r} is not in the calendar"
        if not start < end:
            return f"shift {shift['name']!r} ends before it starts"
        if shift["date"] != start.astimezone(zone).date().isoformat():
            return f"shift {shift['name']!r} of {shift['date']} starts on another date"
        if not (start <= last and end > first):
            return f"shift {shift['name']!r} of {shift['date']} does not run then"
        return None

    if said["certain"]:
        shift = said["shift"]
        if shift is not None:
            problem = wrong(shift)
            if problem is None and not (
                _moment(shift["start"]) <= first and last < _moment(shift["end"])
            ):
                problem = f"the hub is certain of shift {shift['name']!r}, and the margin leaves it"
            if problem:
                found.append(problem)
    else:
        if margin == 0:
            found.append("the hub is not certain of the shift of an instant with no margin")
        if len(said["candidates"]) + bool(said["none_planned"]) < 2:
            found.append("the hub is not certain, and names fewer than two possibilities")
        found += [problem for problem in map(wrong, said["candidates"]) if problem]
    return [f"{what}: {one}" for one in found]


def stage_7(
    get: Get,
    *,
    site: Path = SITE,
    wait: float = 90.0,
    back: float = 120.0,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    sleep: Callable[[float], None] = time.sleep,
) -> str:
    """Each record names where it belongs, and the hub knows the site's shifts.

    Returns one line saying what it saw. What is right comes from the site's own files: its
    tags, its module's configuration and its shift calendar.
    """
    site_name, places = declared(site)
    tags = sample_tags(site)
    calendar = newest_calendar(site)
    deadline = time.monotonic() + wait
    while True:
        found: list[str] = []
        seen = asked = 0
        try:
            info = get("/v1/info", {})
            refused = ((info.get("ot_module") or {}).get("tags_refused") or {}).get("count")
            if refused is None:
                found.append("forge-ot's status does not say how many tag definitions it refused")
            elif refused:
                first = info["ot_module"]["tags_refused"]["first"][0]
                found.append(
                    f"forge-ot refused {refused} tag definition(s); the first, "
                    f"{first['path']}: {first['cause']}"
                )
            holds = (info.get("shift_calendar") or {}).get("sites", {}).get(calendar["site"])
            if holds is None:
                cause = (info.get("shift_calendar") or {}).get("cause")
                found.append(f"the hub holds no shift calendar of site {calendar['site']}: {cause}")
            end = clock()
            start = end - timedelta(seconds=back)
            for path in tags:
                expected = (*places[path], site_name)
                name = path.rsplit("/", 1)[-1]
                newest = get("/v1/records/latest", {"tag_path": path})["record"]
                if newest is None:
                    found.append(f"{name}: the store holds no record")
                    continue
                for record in (newest, *_history(get, path, start, end)):
                    seen += 1
                    context = record["context"]
                    carried = (context["equipment_id"], context["area"], context["site"])
                    if carried != expected:
                        found.append(
                            f"{name}: a record names machine, area and site {carried}; "
                            f"its tag and its module declare {expected}"
                        )
                        break
                    if context.get("shift_id") is not None:
                        found.append(f"{name}: a record carries the shift {context['shift_id']!r}")
                        break
                if holds is not None:
                    margin = newest["timestamp"].get("source_uncertainty_seconds") or 0.0
                    found += shift_differences(get, calendar, _at(newest), margin, name)
                    asked += 1
            missing = get("/v1/ingest/stats", {})["pipeline"]["stats"]["missing_context"]
            if missing:
                found.append(
                    f"the hub counts {missing} record(s) as missing a context field that "
                    "their module's spec requires"
                )
            if holds is not None:
                found += shift_differences(get, calendar, PLAIN_INSTANT, 0.0, "a plain instant")
                said = get(
                    "/v1/context/shifts/resolve",
                    {},
                    {"at": PLAIN_INSTANT.isoformat(), "margin_seconds": 0.0},
                )["shift"]
                plain = plain_shift(calendar, PLAIN_INSTANT)
                if (None if said is None else (said["name"], said["date"])) != plain:
                    found.append(
                        f"at {PLAIN_INSTANT.isoformat()} the hub gives {said}; the calendar, "
                        f"read plainly, gives {plain}"
                    )
        except (OSError, ValueError, KeyError, TypeError, IndexError) as error:
            found.append(f"the hub did not answer: {type(error).__name__}: {error}")
        if not found:
            break
        if time.monotonic() >= deadline:
            raise LineBroken(
                "stage 7: a record does not name where it belongs, or the hub does not know "
                "the site's shifts:\n  " + "\n  ".join(found[:8])
            )
        sleep(2.0)
    return (
        f"stage 7 holds: {seen} records of {len(tags)} signals each name the machine and area "
        f"their tag declares and the site {site_name!r}, none read from a tag path and none "
        "counted as missing context; the hub holds version "
        f"{calendar['version']} of the site's shift calendar and gave the shift of {asked} "
        "records' times with their margins, none stored on a record"
    )


STAGES = (stage_1, stage_2, stage_3, stage_7)


def over_http(hub: str) -> Get:
    def get(path: str, query: dict[str, str], body: dict[str, Any] | None = None) -> Any:
        url = f"{hub.rstrip('/')}{path}?{urllib.parse.urlencode(query)}"
        request: Any = url
        if body is not None:
            request = urllib.request.Request(
                url,
                data=json.dumps(body).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
        with urllib.request.urlopen(request, timeout=10) as answer:
            return json.loads(answer.read().decode("utf-8"))

    return get


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--hub", default="http://localhost:8000", help="the hub's address")
    parser.add_argument("--wait", type=float, default=90.0, help="seconds to wait for a stage")
    parser.add_argument("--record-store", help="where the hub must keep its records")
    parser.add_argument("--remember", help="write the newest record of each signal to this file")
    parser.add_argument("--kept", help="a file --remember wrote: those records are still held")
    parser.add_argument("--outage", help="FROM,TO: when the hub's database was stopped")
    parser.add_argument(
        "--until-making",
        type=int,
        help="only wait until the machine makes parts for this many seconds, then stop",
    )
    options = parser.parse_args(arguments)
    if options.until_making is not None:
        delay = until_making(options.until_making)
        print(f"the machine makes parts for {options.until_making} s from {delay} s from now")
        time.sleep(delay)
        return 0
    get = over_http(options.hub)
    kept = json.loads(Path(options.kept).read_text(encoding="utf-8")) if options.kept else None
    outage = None
    if options.outage:
        begin, _, finish = options.outage.partition(",")
        outage = (_moment(begin), _moment(finish))
    stages = (
        stage_1,
        stage_2,
        partial(stage_3, store=options.record_store, kept=kept, outage=outage),
        stage_7,
    )
    try:
        for stage in stages:
            print(stage(get, wait=options.wait), flush=True)
        if options.remember:
            Path(options.remember).write_text(json.dumps(remembered(get)), encoding="utf-8")
    except LineBroken as broken:
        print(f"the line is broken: {broken}", file=sys.stderr)
        return 1
    print(f"the line holds as far as it reaches: {len(STAGES)} of 9 steps")
    return 0


if __name__ == "__main__":
    sys.exit(main())
