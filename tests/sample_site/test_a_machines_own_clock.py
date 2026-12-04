"""A controller whose clock is not Forge's, on the real wire (FB-389 part 2).

The simulated machine keeps a clock of its own, 300 s ahead of Forge's, and stamps its
values with it. Before FB-389 forge-ot refused such a machine after three readings and
delivered nothing (PR 219). Now the offset is taken off every value, each value's time is
judged between the readings of the clock taken either side of it, and when the clock is set
while the machine runs, the values around the step are marked as not reliably ordered and
never placed wrongly (O-4, laws L-1, L-2, L-4 and L-6 of
``docs/decisions/ordering-events-across-clocks.md``).

The truth is known here, as it never is in a plant: the machine's clock is Forge's plus an
offset the test sets, so every stored time can be held to the moment the value was made.
"""

from __future__ import annotations

import re
import time
from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any

import line_check

from forge_core.clock import TimeDoubt
from tests.sample_site.conftest import Running, over

OFFSET = 300.0  # the machine's clock is five minutes ahead of Forge's
STEP = 0.4  # and is then set forward by this much while it runs
EXECUTE = 20  # seconds into the machine's day: making parts, two a second


class MachineClock:
    """Forge's clock plus an offset the test sets: the machine's own clock."""

    def __init__(self, offset: float) -> None:
        self.offset = offset
        #: The first moment of the machine's time that the new offset stamped, once set.
        self.set_from: datetime | None = None

    def __call__(self) -> datetime:
        return datetime.now(UTC) + timedelta(seconds=self.offset)

    def set_forward(self, by: float) -> None:
        # Every stamp before this moment is below it in the machine's time, and every stamp
        # after it is at or above it: forward, so no stamp could be either.
        self.set_from = datetime.now(UTC) + timedelta(seconds=self.offset + by)
        self.offset += by

    def truth(self, as_sent: datetime) -> datetime:
        """When a value the machine stamped ``as_sent`` was made, in Forge's time."""
        if self.set_from is None or as_sent < self.set_from:
            return as_sent - timedelta(seconds=OFFSET)
        return as_sent - timedelta(seconds=OFFSET + STEP)


def _link(hub) -> dict[str, Any]:
    return hub.get("/api/v1/ot/control/status").json()["connections"]["connections"]["PACK01"]


def _until(hub, condition: str, *, within: float = 10.0) -> dict[str, Any]:
    deadline = time.monotonic() + within
    while time.monotonic() < deadline:
        link = _link(hub)
        if link["clock_state"] == condition:
            return link
        time.sleep(0.05)
    raise AssertionError(f"PACK01's clock was never {condition}: {_link(hub)['clock']}")


def test_a_machine_ahead_of_forge_then_set_while_running_is_ordered_honestly(
    hosted, site_at
) -> None:
    clock = MachineClock(OFFSET)
    site = site_at(EXECUTE - int(OFFSET))  # making parts by the machine's own clock
    with (
        Running(site=site, clock=clock) as machine,
        hosted(machine.endpoint, site=site, link=True) as hub,
    ):
        # Five minutes ahead and steady: trusted, its offset noted (the owner, on PR 219)
        line_check.stage_1(over(hub), site=site, wait=30, clock=clock)
        link = _link(hub)
        assert link["clock_state"] == "STEADY" and link["clock_refusals"] == 0
        assert abs(link["clock"]["offset_seconds"] - OFFSET) < 0.05
        time.sleep(3)

        clock.set_forward(STEP)
        link = _until(hub, "WIDE")  # a fault, said at once (O-5, L-4)
        moved = re.search(r"moved ([+-][0-9.]+) s", link["clock"]["cause"])
        assert moved is not None and abs(float(moved.group(1)) - STEP) < 0.01, link["clock"]
        assert link["connected"]  # and nothing stops (O-6)
        link = _until(hub, "STEADY")  # steady again, at its new offset
        assert abs(link["clock"]["offset_seconds"] - (OFFSET + STEP)) < 0.05
        time.sleep(3)
        # what the store holds and what the hub says of it, read with nothing stored in between
        for _ in range(50):
            info = over(hub)("/v1/info", {})
            stored = [
                record
                for record in hub.record_store.records
                if record.timestamp.source_clock == "device:PACK01"
            ]
            after = over(hub)("/v1/info", {})
            if after["record_store"]["stored"] == info["record_store"]["stored"]:
                break
        else:
            raise AssertionError("the store was never read between two equal statuses")

    assert len(stored) >= 10, f"only {len(stored)} records from the machine were stored"
    for record in stored:
        stamp = record.timestamp
        assert stamp.source_time_as_sent is not None and stamp.time_quality is not None
        truth = clock.truth(stamp.source_time_as_sent)
        missed = abs((stamp.source_time - truth).total_seconds())
        # L-2: the true time is within the stored time plus or minus its margin
        assert missed <= stamp.source_uncertainty_seconds + 1e-6, (
            f"{record.source.tag_path} stored {stamp.source_time.isoformat()}, made "
            f"{truth.isoformat()}: {missed:.6f} s off, margin {stamp.source_uncertainty_seconds}"
        )
    before = [r for r in stored if clock.truth(r.timestamp.source_time_as_sent) < _step(clock)]
    after = [r for r in stored if r not in before]
    reliable = [r for r in stored if r.timestamp.time_quality.synchronized]
    # The values whose time lies between the last reading before the step and the first
    # after it cannot be placed to the class's 10 ms: they are marked, not placed wrongly.
    # The values the machine held when forge-ot connected were stamped before its clock was
    # first read: no pair of readings brackets them, so they are not called reliable (L-6).
    earliest = min(r.timestamp.source_time_as_sent for r in stored)
    held = [r for r in stored if r.timestamp.source_time_as_sent == earliest]
    assert held and not any(r.timestamp.time_quality.synchronized for r in held)
    # The values made between the last reading before the step and the first after it
    # cannot be placed to the class's 10 ms: they are marked, never placed wrongly (L-1, L-6).
    around = [r for r in stored if r not in held and not r.timestamp.time_quality.synchronized]
    assert around, "no value was marked across the step"
    # A stored margin is the judgement's plus the tag's sampling bound (one-clock record
    # P-6: a polled value happened within one scan before its stamp; 1 s for these tags).
    assert all(_judged(r) >= STEP / 2 for r in around)
    assert any(r in reliable for r in before) and any(r in reliable for r in after)
    assert all(_judged(r) <= 0.010 for r in reliable)  # the class's 10 ms (T0)
    # Each marked value says why, with a reason of the governed list, and a reliable one gives
    # none (FB-420): the values held at the start were stamped before the first reading; the
    # values around the step were stamped by a clock that moved between two readings.
    assert {r.timestamp.time_quality.doubt for r in held} == {TimeDoubt.BEFORE_READINGS}
    assert {r.timestamp.time_quality.doubt for r in around} == {TimeDoubt.MOVED}
    assert all(r.timestamp.time_quality.doubt is None for r in reliable)
    # The hub says how many values it stored as not reliable, by module, clock and reason,
    # and says plainly that the alert and the issue for them are not built (FB-420, the
    # owner's decision of 2026-12-02). The count is the store's own: it is what was stored.
    counted = info["record_store"]["not_reliable"]
    by = {
        one["reason"]: one["count"]
        for one in counted["by"]
        if (one["adapter_id"], one["source_clock"]) == ("forge-ot", "device:PACK01")
    }
    assert by == Counter(r.timestamp.time_quality.doubt.value for r in [*held, *around])
    assert set(by) == {"before-readings", "moved"} and counted["stored"] == sum(by.values())
    assert counted["alert_and_issue"].startswith("not built")
    # and forge-ot's own count, by the same codes, is never below what the hub stored
    sent = info["ot_module"]["not_reliable"]
    assert all(sent.get(reason, 0) >= count for reason, count in by.items()), (sent, by)


SAMPLING_BOUND = 1.0  # the scan class of the sample site's tags


def _judged(record: Any) -> float:
    """The margin of the judgement alone: the stored margin less the sampling bound."""
    return record.timestamp.source_uncertainty_seconds - SAMPLING_BOUND


def _step(clock: MachineClock) -> datetime:
    assert clock.set_from is not None
    return clock.set_from - timedelta(seconds=OFFSET + STEP)
