"""Step 3 of the line on the real parts, in one process (FB-374, A-23).

The simulated machine, forge-ot hosted in the hub's own app, the module's link, and a record
store that keeps the database's promises: the line's check reads the machine's records back
through the hub and compares them with the machine's schedule. Then stage 3 is shown what it
must catch, one fault at a time, on answers made from the schedule itself.
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any

import line_check
import machine_schedule
import pytest

from forge_hub.storage.record_store import MemoryRecordStore
from tests.sample_site.conftest import SITE, Running, over

EXECUTE = 20  # seconds into the machine's day: it makes parts for three more minutes
SCHEDULE = machine_schedule.load(SITE / "schedule.json")
#: A moment at which the sample site's machine has been making parts for a minute and a half.
NOW = SCHEDULE.epoch + timedelta(days=400, seconds=100)
TAGS = line_check.sample_tags()


def test_the_hub_keeps_the_machines_records_and_gives_them_back(hosted, site_at) -> None:
    site = site_at(EXECUTE)
    with Running(site=site) as machine, hosted(machine.endpoint, site=site, link=True) as hub:
        get = over(hub)
        line_check.stage_1(get, site=site, wait=30)
        line_check.stage_2(get, site=site, wait=30, window=3)
        said = line_check.stage_3(get, site=site, wait=30, store="memory")
        assert said.startswith(
            "stage 3 holds: the hub keeps its records in memory and gives them back as the "
            "schedule has them"
        ), said
        assert "of 6 signals" in said

        # what a restart of the hub must not lose is asked for by name
        kept = line_check.remembered(get, site)
        assert set(kept) == set(TAGS)
        again = line_check.stage_3(get, site=site, wait=30, kept=kept)
        assert re.search(r"the \d+ records remembered before the hub restarted are still", again)
        assert sum(len(ones) for ones in kept.values()) > len(TAGS)  # more than the newest

        # the records are the store's, read through the hub: all of each one
        count = next(path for path, signal in TAGS.items() if signal == "total")
        newest = hub.get("/v1/records/latest", params={"tag_path": count}).json()["record"]
        assert newest["value"]["raw_kind"] == "int" and newest["value"]["quality"] == "GOOD"
        assert newest["source"]["adapter_id"] and newest["source"]["connection_id"] == "PACK01"
        stamp = newest["timestamp"]
        assert stamp["source_clock"] == "device:PACK01"
        assert stamp["source_offset_seconds"] is not None  # the offset noted, and kept
        assert stamp["source_time_as_sent"] and stamp["ingestion_time"] > stamp["source_time"]


def test_a_hub_with_no_store_is_caught(hosted, site_at, monkeypatch: pytest.MonkeyPatch) -> None:
    """The fault step 3 was written for: every record in memory, and nothing said."""
    from forge_hub.api import main

    monkeypatch.setattr(
        "tests.sample_site.conftest.create_app",
        lambda **given: main.create_app(release_source=given["release_source"]),
    )
    site = site_at(EXECUTE)
    with Running(site=site) as machine, hosted(machine.endpoint, site=site, link=True) as hub:
        line_check.stage_2(over(hub), site=site, wait=30, window=1)
        with pytest.raises(line_check.LineBroken, match="built with no record store"):
            line_check.stage_3(over(hub), site=site, wait=0)


# -- what stage 3 must catch, on answers made from the schedule ---------------------------------


def _records(signal: str, *, first: int = 60, last: int = 0) -> list[dict[str, Any]]:
    """A signal's records as a hub would give them: one a second, each the schedule's value."""
    found = []
    for back in range(first, last - 1, -1):
        at = NOW - timedelta(seconds=back)
        found.append(
            {
                "record_id": f"{signal}-{back}",
                "timestamp": {"source_time": at.isoformat()},
                "value": {
                    "raw": getattr(machine_schedule.signals_at(SCHEDULE, at), signal),
                    "quality": "GOOD",
                },
            }
        )
    return found


def _hub(
    held: dict[str, list[dict[str, Any]]],
    store: dict[str, Any] | None = None,
    *,
    sent: int | None = None,
    session_began: datetime | None = None,
) -> Any:
    count = sum(len(records) for records in held.values())
    said = (
        {
            "name": "timescaledb",
            "state": "ready",
            "cause": None,
            "since": (NOW - timedelta(minutes=10)).isoformat(),
            "stored": count,
            "already_held": 0,
            "refused": 0,
        }
        if store is None
        else store
    )
    link = {"sent": count if sent is None else sent, "session_id": "s"}
    sessions = (
        [{"adapter_id": "forge-ot", "session_id": "s", "created_at": session_began.isoformat()}]
        if session_began is not None
        else []
    )

    def get(route: str, query: dict[str, str]) -> Any:
        if route == "/v1/info":
            return {"record_store": said or None, "ot_module": {"hub_link": link}}
        if route == "/v1/ingest/stats":
            return {"grpc": {"sessions": sessions}}
        records = held[TAGS[query["tag_path"]]]
        if route == "/v1/records/latest":
            return {"record": records[-1] if records else None}
        start, end = (line_check._moment(query[key]) for key in ("start", "end"))
        inside = [
            r for r in records if start <= line_check._moment(r["timestamp"]["source_time"]) < end
        ]
        return {"records": inside, "more": False}

    return get


def _good() -> dict[str, list[dict[str, Any]]]:
    return {signal: _records(signal) for signal in TAGS.values()}


def _stage_3(
    held: dict[str, Any],
    said: dict[str, Any] | None = None,
    *,
    sent: int | None = None,
    session_began: datetime | None = None,
    **more: Any,
) -> str:
    """Stage 3 against a hub that holds ``held`` and says ``said`` of its store."""
    return line_check.stage_3(
        _hub(held, said, sent=sent, session_began=session_began),
        wait=0,
        clock=lambda: NOW,
        sleep=lambda _: None,
        **more,
    )


def test_stage_3_holds_on_a_store_that_gives_the_schedule_back() -> None:
    said = _stage_3(_good(), store="timescaledb")
    assert said.startswith("stage 3 holds: the hub keeps its records in timescaledb"), said
    assert "360 records of 6 signals read in the last 120 s"  # up to now, not at it in said


def _wrong_value(held: dict[str, Any]) -> None:
    held["total"][30]["value"]["raw"] += 100


def _bad_quality(held: dict[str, Any]) -> None:
    held["state"][5]["value"]["quality"] = "BAD"


def _twice(held: dict[str, Any]) -> None:
    held["rejects"].insert(10, dict(held["rejects"][10]))


def _out_of_order(held: dict[str, Any]) -> None:
    held["total"][10], held["total"][11] = held["total"][11], held["total"][10]


def _nothing(held: dict[str, Any]) -> None:
    for records in held.values():
        records.clear()


def _stale(held: dict[str, Any]) -> None:
    del held["total"][-20:]


def _one_signal(held: dict[str, Any]) -> None:
    """A hub that stores the part count and nothing else (found by review)."""
    for signal, records in held.items():
        if signal != "total":
            records.clear()


def _under_new_ids(held: dict[str, Any]) -> None:
    """Every value stored twice, the second time under another id (found by review)."""
    for records in held.values():
        records[:] = sorted(
            records + [r | {"record_id": r["record_id"] + "-again"} for r in records],
            key=lambda r: r["timestamp"]["source_time"],
        )


@pytest.mark.parametrize(
    ("spoil", "said"),
    [
        (_wrong_value, r"total: the store holds \d+ \(GOOD\) at .*the schedule gives"),
        (_bad_quality, r"state: the store holds 6 \(BAD\)"),
        (_twice, "rejects: 1 records are in the store twice"),
        (_out_of_order, "total: its history is not in the order of the times read"),
        (_nothing, "the store's newest record: StateCurrent: quality no answer"),
        (_stale, r"the store's newest record: ProdProcessedCount: \d+ is not current"),
        (_one_signal, "the store's newest record: UnitModeCurrent: quality no answer"),
        (_under_new_ids, r"total: 60 records share the time of another"),
    ],
    ids=[
        "a wrong value",
        "a bad quality",
        "a record twice",
        "out of order",
        "nothing",
        "stale",
        "one signal only",
        "each value twice under new ids",
    ],
)
def test_stage_3_catches_a_store_that_does_not_give_the_schedule_back(spoil, said: str) -> None:
    held = _good()
    spoil(held)
    with pytest.raises(line_check.LineBroken, match=said):
        _stage_3(held)


@pytest.mark.parametrize(
    ("store", "wanted", "said"),
    [
        ({}, None, "built with no record store: its records are in memory"),
        (
            {"name": "memory", "state": "ready", "cause": None},
            "timescaledb",
            "keeps its records in memory, not in timescaledb",
        ),
        (
            {"name": "timescaledb", "state": "unreachable", "cause": "connection refused"},
            "timescaledb",
            "the hub's record store is unreachable: connection refused",
        ),
    ],
    ids=["no store", "another store", "unreachable"],
)
def test_stage_3_catches_a_store_that_is_not_the_one_named(
    store: dict[str, Any], wanted: str | None, said: str
) -> None:
    with pytest.raises(line_check.LineBroken, match=said):
        _stage_3(_good(), store, store=wanted)


def test_stage_3_catches_a_value_read_again_and_stored_again() -> None:
    """Every start of forge-ot reports each signal as it stands. A hub that stores that
    standing value again has one thing the controller said in two records (FB-419). Before,
    the check caught it only when the two judged times were equal to the microsecond."""
    held = _good()
    for records in held.values():
        for record in records:  # as a real record has it: the controller's own stamp
            record["timestamp"] |= {
                "source_clock": "device:PACK01",
                "source_time_as_sent": record["timestamp"]["source_time"],
            }
    assert "stage 3 holds" in _stage_3(held)
    state = held["state"]
    newest = state[-1]
    again = {
        "record_id": "read-again",
        "timestamp": newest["timestamp"]
        | {
            "source_time": (
                line_check._moment(newest["timestamp"]["source_time"]) - timedelta(microseconds=300)
            ).isoformat()
        },
        "value": dict(newest["value"]),
    }
    state.insert(-1, again)  # judged a third of a millisecond earlier, by another start
    with pytest.raises(
        line_check.LineBroken,
        match="state: its newest record is in the store 2 times: a value read again",
    ):
        _stage_3(held)


def test_stage_3_catches_a_record_lost_in_a_restart() -> None:
    held = _good()
    kept = line_check.remembered(_hub(held))
    assert "still held" in _stage_3(held, kept=kept)
    lost = next(path for path, signal in TAGS.items() if signal == "rejects")
    kept[lost] = [{"record_id": "gone", "source_time": kept[lost][0]["source_time"]}]
    with pytest.raises(
        line_check.LineBroken,
        match="1 of the 1 records of ProdDefectiveCount held before the hub restarted are gone",
    ):
        _stage_3(held, kept=kept)


def test_stage_3_catches_a_restart_that_kept_only_the_newest_of_each_signal() -> None:
    """Asking after the six newest records alone let a hub through that had lost the rest
    (found by review). What is remembered is the last minute of every signal."""
    before = _good()
    kept = line_check.remembered(_hub(before), seconds=120, clock=lambda: NOW)
    assert all(len(ones) == 61 for ones in kept.values())
    after = {signal: records[-1:] for signal, records in before.items()}
    after["total"] = before["total"]  # so that nothing else is wrong with it
    with pytest.raises(line_check.LineBroken, match="60 of the 61 records of StateCurrent"):
        _stage_3(after, kept=kept, sent=0)


def test_stage_3_catches_a_hub_that_took_records_it_did_not_store() -> None:
    """What forge-ot's link says it sent is held to what the store says it holds."""
    with pytest.raises(
        line_check.LineBroken,
        match=r"link sent 400 records and the store accounts for 366 .*did not store",
    ):
        _stage_3(_good(), sent=400)
    assert _stage_3(_good(), sent=300).startswith("stage 3 holds")  # sent again counts once


def test_stage_3_catches_a_hole_left_by_a_database_outage() -> None:
    """Records read while the database was down must be in the store when it is back."""
    outage = (NOW - timedelta(seconds=40), NOW - timedelta(seconds=20))
    held = _good()
    said = _stage_3(held, outage=outage)
    assert "the database was down for 20 s while the machine made 40 parts" in said
    assert "the 21 counts read in that time are in the store, with no hole" in said

    lost = _good()
    lost["total"] = [r for r in lost["total"] if not 20 <= int(r["record_id"][6:]) <= 40]
    with pytest.raises(line_check.LineBroken, match="the part count rises by 44 between"):
        _stage_3(lost, outage=outage)

    # found by review: four counts in five lost, a rise of ten each time
    thinned = _good()
    thinned["total"] = [r for r in thinned["total"] if int(r["record_id"][6:]) % 5 == 0]
    with pytest.raises(line_check.LineBroken, match="the part count rises by 10 between"):
        _stage_3(thinned, outage=outage)

    # found by review: a hole that begins before the outage and ends inside it
    early = _good()
    early["total"] = [r for r in early["total"] if not 22 <= int(r["record_id"][6:]) <= 55]
    with pytest.raises(line_check.LineBroken, match="the part count rises by 70 between"):
        _stage_3(early, outage=outage)


def test_a_restart_just_before_an_outage_is_not_taken_for_the_outages_hole() -> None:
    """Found on the real stack (FB-389 part 2): the hub restarted, forge-ot inside it trusted
    the machine's clock within seconds, the database was stopped soon after, and the gap of
    the restart, when nothing read the machine, fell inside the ten seconds before the stop
    that the outage pass looks at. Only the counts of the module's current session count."""
    outage = (NOW - timedelta(seconds=40), NOW - timedelta(seconds=20))
    restarted = _good()  # nothing read for five seconds while the hub restarted
    restarted["total"] = [r for r in restarted["total"] if not 48 <= int(r["record_id"][6:]) <= 52]
    began = NOW - timedelta(seconds=47.5)
    said = _stage_3(restarted, outage=outage, session_began=began)
    assert "with no hole" in said
    with pytest.raises(line_check.LineBroken, match="the part count rises by"):
        _stage_3(restarted, outage=outage)  # a hub that says nothing of its session
    # a hole inside the session is still the outage's
    lost = _good()
    lost["total"] = [r for r in lost["total"] if not 30 <= int(r["record_id"][6:]) <= 34]
    with pytest.raises(line_check.LineBroken, match="the part count rises by"):
        _stage_3(lost, outage=outage, session_began=began)


def test_a_session_that_began_after_the_database_stopped_cannot_hold_the_outage() -> None:
    """Found by the attack on FB-389 part 2: counts read before such a session were left
    out and the pass still said "with no hole". It says it cannot hold the outage."""
    outage = (NOW - timedelta(seconds=40), NOW - timedelta(seconds=20))
    for began_back in (30, 15):  # during the outage, and after it
        with pytest.raises(line_check.LineBroken, match="the outage cannot be held"):
            _stage_3(_good(), outage=outage, session_began=NOW - timedelta(seconds=began_back))


def test_an_outage_in_which_the_machine_made_nothing_is_said_to_prove_little() -> None:
    held = _good()
    idle = (NOW - timedelta(seconds=30), NOW - timedelta(seconds=30))
    said = _stage_3(held, outage=idle)
    assert "it made too few for this run to show more than that the hub recovered" in said


def test_the_wait_for_parts_is_read_from_the_schedule() -> None:
    assert 0 <= line_check.until_making(20) < 600
    with pytest.raises(line_check.LineBroken, match="no 100000 s of making parts"):
        line_check.until_making(100_000, limit=5)
    assert datetime.now(UTC).tzinfo is UTC


# -- a planned stop and start of the hub, on the real wire (FB-419) ----------------------------


def _said_more_than_once(store: MemoryRecordStore) -> list[str]:
    """The signals with one thing the controller said in more than one record."""
    said = Counter(
        (
            record.source.tag_path,
            record.timestamp.source_time_as_sent,
            repr(record.value.raw),
            record.value.quality,
        )
        for record in store.records
    )
    return sorted({key[0].rsplit(".", 1)[-1] for key, count in said.items() if count > 1})


def test_a_hub_that_starts_again_stores_no_standing_value_again(hosted, site_at) -> None:
    """The hub is stopped and started over the records it holds, twice, while the machine
    runs. Each start reads every signal once, as it stands: what the store already holds as
    a signal's last word is held already, what the machine did meanwhile is stored, and the
    line's check holds after each start."""
    site = site_at(EXECUTE)
    store = MemoryRecordStore()
    with Running(site=site) as machine:
        for start in (1, 2, 3):
            with hosted(machine.endpoint, site=site, link=True, store=store) as hub:
                said = line_check.stage_3(over(hub), site=site, wait=30, store="memory")
                assert said.startswith("stage 3 holds"), said
            assert _said_more_than_once(store) == [], f"after start {start}"
    # The store's own account, read once every hub has stopped: read through a running hub
    # it is a moment older than the store it is compared with, since the machine goes on
    # making parts and a hub that stops stores what its module still sends (FB-469).
    account = store.describe()
    # The state and the mode stand still while the machine makes parts: each was read again
    # at the second and at the third start, answered as held already, and never written.
    assert account["read_again"] >= 4, account
    assert account["stored"] == len(store.records)


class StoresAgain(MemoryRecordStore):
    """The store as it was before FB-419: a value read again at a start is a new record."""

    async def take(self, records: Any, firsts: Any) -> Any:
        return await self.write_batch(records)


def test_the_lines_check_catches_a_hub_that_stores_a_standing_value_again(hosted, site_at) -> None:
    """The cheap signal that would have shown the fault at once: on the real wire, a hub
    without the rule is caught by stage 3 at its second start."""
    site = site_at(EXECUTE)
    store = StoresAgain()
    with Running(site=site) as machine:
        with hosted(machine.endpoint, site=site, link=True, store=store) as hub:
            line_check.stage_3(over(hub), site=site, wait=30, store="memory")
        with (
            hosted(machine.endpoint, site=site, link=True, store=store) as hub,
            pytest.raises(line_check.LineBroken, match="its newest record is in the store 2 times"),
        ):
            line_check.stage_3(over(hub), site=site, wait=8, store="memory")
    assert _said_more_than_once(store) != []
