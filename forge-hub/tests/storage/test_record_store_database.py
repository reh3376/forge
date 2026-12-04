"""The record store's promises against a real TimescaleDB (FB-374).

The store's SQL had only ever met a double, which is how a writer that dropped most of a
record's times and stored a record twice passed every test it had. These run against a
database at migration 014 when one is named, and say plainly when none is.
"""

from __future__ import annotations

import asyncio
import math
import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from tests.record_samples import T0, VALUES, full_record, same

from forge_core.clock import TimeDoubt
from forge_core.models.contextual_record import ContextualRecord, QualityCode
from forge_hub.storage.record_store import READ_AGAIN_WINDOW, FirstRecords, TimescaleRecordStore

DSN = os.getenv("FORGE_TEST_TIMESCALE_DSN", "")

pytestmark = pytest.mark.skipif(
    not DSN,
    reason=(
        "needs a TimescaleDB at migration 014: set FORGE_TEST_TIMESCALE_DSN "
        "(.claude/skills/verify-hub-record-store says how to start one on a free port)"
    ),
)


@pytest.fixture
async def store():
    one = TimescaleRecordStore(DSN, retry_seconds=0.1)
    await one.open()
    assert one.describe()["state"] == "ready", one.describe()["cause"]
    yield one
    await one.close()


@pytest.fixture
def tag() -> str:
    return f"SMP/test/{uuid4().hex}/Value"  # the database is kept between tests


async def test_every_kind_of_value_and_every_field_comes_back(store, tag: str) -> None:
    sent = [full_record(n, raw, tag=tag) for n, raw in enumerate([*VALUES, math.nan])]
    stored = await store.write_batch(sent)
    assert (len(stored.new), stored.already_held, stored.refused) == (len(sent), 0, ())
    back, more = await store.history(tag, T0, T0 + timedelta(hours=1), limit=len(sent))
    assert more is False
    assert [one.record_id for one in back] == [one.record_id for one in sent]
    for was, now in zip(sent, back, strict=True):
        assert same(now.value.raw, was.value.raw), (was.value.raw, now.value.raw)
        assert now.model_dump(exclude={"value": {"raw"}}) == was.model_dump(
            exclude={"value": {"raw"}}
        )


async def test_each_record_is_kept_once(store, tag: str) -> None:
    batch = [full_record(n, n, tag=tag) for n in range(5)]
    first = await store.write_batch(batch)
    again = await store.write_batch([*batch, full_record(9, 9, tag=tag)])
    twice = full_record(20, 20, tag=tag)
    within = await store.write_batch([twice, twice])  # the same record twice in one batch
    assert (len(first.new), first.already_held) == (5, 0)
    assert (len(again.new), again.already_held) == (1, 5)
    assert (len(within.new), within.already_held) == (1, 1)
    back, _more = await store.history(tag, T0, T0 + timedelta(hours=1), limit=100)
    assert [one.value.raw for one in back] == [0, 1, 2, 3, 4, 9, 20]
    # each is counted as not reliable when it is newly stored, by its reason, and once (FB-420)
    counted = store.describe()["not_reliable"]
    assert (counted["stored"], [one["reason"] for one in counted["by"]]) == (7, ["moved"])
    assert {one.timestamp.time_quality.doubt for one in back} == {TimeDoubt.MOVED}


async def test_what_no_row_can_hold_is_refused_and_costs_only_itself(store, tag: str) -> None:
    """A text padded by a controller is kept and given back. A record with a field no row
    can hold (a NUL in an identifier, a time at the calendar's edge) is refused by name,
    before the database is asked, and the records beside it are stored."""
    padded = full_record(0, "LOT-17\x00\x00\x00\x00", tag=tag)
    bad_id = full_record(1, 1, tag=tag)
    bad_id.context.operator_id = "op\x00"
    bad_time = full_record(2, 2, tag=tag)
    bad_time.context.event_timestamp = datetime.max.replace(tzinfo=UTC)
    good = full_record(3, 3, tag=tag)
    stored = await store.write_batch([padded, bad_id, bad_time, good])
    assert len(stored.new) == 2
    assert [(one.record_id, one.cause.split(" ")[0]) for one in stored.refused] == [
        (bad_id.record_id, "operator_id"),
        (bad_time.record_id, "event_timestamp"),
    ]
    assert store.describe()["state"] == "ready"
    back, _more = await store.history(tag, T0, T0 + timedelta(hours=1), limit=10)
    assert [one.value.raw for one in back] == ["LOT-17\x00\x00\x00\x00", 3]


async def test_two_writers_with_the_same_records_do_not_wait_on_each_other(store, tag: str) -> None:
    """Found by review: opposite orders deadlocked, and a reachable database was called
    unreachable. Every writer now takes the table's locks in one order."""
    batch = [full_record(n, n, tag=tag) for n in range(200)]
    other = TimescaleRecordStore(DSN, retry_seconds=0.1)
    await other.open()
    try:
        for _round in range(5):
            answers = await asyncio.gather(
                store.write_batch(batch), other.write_batch(batch[::-1]), return_exceptions=True
            )
            assert not [one for one in answers if isinstance(one, Exception)], answers
    finally:
        await other.close()
    back, _more = await store.history(tag, T0, T0 + timedelta(hours=1), limit=500)
    assert len(back) == 200


async def test_a_reader_who_goes_on_from_where_it_stopped_gets_every_record_once(
    store, tag: str
) -> None:
    records = [full_record(0, n, tag=tag) for n in range(5)] + [
        full_record(1, n, tag=tag) for n in range(5, 8)
    ]
    await store.write_batch(records)
    got, start, after = [], T0, None
    while True:
        page, more = await store.history(
            tag, start, T0 + timedelta(seconds=9), limit=2, after=after
        )
        got += page
        if not more:
            break
        start, after = page[-1].timestamp.source_time, page[-1].record_id
    assert sorted(one.record_id.int for one in got) == sorted(one.record_id.int for one in records)
    assert len(got) == len(records)


async def test_a_history_is_in_the_order_of_the_times_read(store, tag: str) -> None:
    records = [full_record(n, n, tag=tag) for n in range(10)]
    await store.write_batch(records[6:])  # what is new first, as a link sends it
    await store.write_batch(records[:6][::-1])  # then what waited
    back, more = await store.history(tag, T0, T0 + timedelta(seconds=10), limit=100)
    assert ([one.value.raw for one in back], more) == (list(range(10)), False)
    cut, more = await store.history(
        tag, T0 + timedelta(seconds=2), T0 + timedelta(seconds=8), limit=4
    )
    assert ([one.value.raw for one in cut], more) == ([2, 3, 4, 5], True)
    assert (await store.latest(tag)).value.raw == 9
    assert await store.latest(f"{tag}/none") is None
    assert await store.history(f"{tag}/none", T0, T0 + timedelta(hours=1), limit=5) == ([], False)


# -- a value read again at a start (FB-419), on the real database --------------------------


_ARRIVED = [0]


def stated(tag: str, raw: object, stamp: float = 10, **change: object) -> ContextualRecord:
    """A record as a session sends one: what the controller said, a time judged by that
    session, and its place in the order of arrival."""
    _ARRIVED[0] += 1
    one = full_record(stamp, raw, tag=tag)
    time = one.timestamp
    time.source_time = T0 + timedelta(seconds=stamp, milliseconds=float(change.get("judged_ms", 0)))
    time.ingestion_time = datetime.now(UTC) + timedelta(seconds=_ARRIVED[0])  # the hub's receipt
    time.spoke_time = time.ingestion_time - timedelta(milliseconds=5)
    if "quality" in change:
        one.value.quality = change["quality"]  # type: ignore[assignment]
    return one


def answer(stored: object) -> tuple[int, int]:
    return len(stored.new), stored.already_held  # type: ignore[attr-defined]


async def test_a_value_read_again_at_a_start_is_held_already(store, tag: str) -> None:
    """Each ``FirstRecords`` is a start. The statement that asks what each tag said last is
    the one thing the double cannot prove."""
    said = stated(tag, "Running")
    assert answer(await store.take([said], FirstRecords())) == (1, 0)
    assert answer(await store.take([stated(tag, "Running", judged_ms=0.3)], FirstRecords())) == (
        0,
        1,
    )
    # what the machine did meanwhile is stored: another value, and the same value gone bad
    assert answer(await store.take([stated(tag, "Stopped", 500)], FirstRecords())) == (1, 0)
    bad = stated(tag, "Stopped", 500, quality=QualityCode.BAD, judged_ms=-0.2)
    assert answer(await store.take([bad], FirstRecords())) == (1, 0)
    # the last word is the record that arrived last, though it was judged earlier: the
    # return to GOOD under the same stamp is stored, and read again it is held
    assert answer(
        await store.take([stated(tag, "Stopped", 500, judged_ms=0.1)], FirstRecords())
    ) == (1, 0)
    assert answer(
        await store.take([stated(tag, "Stopped", 500, judged_ms=0.4)], FirstRecords())
    ) == (0, 1)
    back, _more = await store.history(tag, T0, T0 + timedelta(hours=1), limit=100)
    assert len(back) == 4
    assert store.describe()["read_again"] == 2


async def test_the_same_record_sent_again_and_a_whole_start_at_once(store, tag: str) -> None:
    """A start's first batch carries every tag's standing value: one read asks about all of
    them, each within its own two hours, however far apart their last changes lie."""
    tags = [f"{tag}/{n}" for n in range(40)]
    first = [stated(one, n, -n * 86400) for n, one in enumerate(tags)]  # last changed n days ago
    assert answer(await store.take(first, FirstRecords())) == (40, 0)
    session = FirstRecords()
    again = [stated(one, n, -n * 86400, judged_ms=0.3) for n, one in enumerate(tags)]
    again[7] = stated(tags[7], "changed", 20)  # one of them changed while the hub was stopped
    assert answer(await store.take(again, session)) == (1, 39)
    assert answer(await store.take(again, session)) == (0, 40)  # the batch comes again whole
    assert len(session.held) == 39


async def test_every_kind_of_value_read_again_is_held_and_a_far_copy_is_stored(
    store, tag: str
) -> None:
    for n, raw in enumerate([*VALUES, math.nan]):
        one = f"{tag}/{n}"
        assert answer(await store.take([stated(one, raw)], FirstRecords())) == (1, 0), raw
        assert answer(await store.take([stated(one, raw, judged_ms=0.3)], FirstRecords())) == (
            0,
            1,
        ), raw
    said = stated(tag, 1)
    await store.take([said], FirstRecords())
    hours = READ_AGAIN_WINDOW.total_seconds() / 3600
    near = stated(tag, 1, judged_ms=(hours * 3600 - 1) * 1000)
    far = stated(tag, 1, judged_ms=(hours * 3600 + 1) * 1000)
    assert answer(await store.take([near], FirstRecords())) == (0, 1)
    assert answer(await store.take([far], FirstRecords())) == (1, 0)
