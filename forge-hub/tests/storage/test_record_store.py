"""The hub's record store keeps its promises (FB-374).

Without a database: what a value is in a row, that no field of the record is left out of
it, the memory store's promises, and how the TimescaleDB store behaves toward a database
that is down, behind, or refuses a record. The same promises against a real database are
in ``test_record_store_database.py``.
"""

from __future__ import annotations

import asyncio
import math
from datetime import UTC, datetime, timedelta, timezone
from typing import Any
from uuid import UUID, uuid4

import pytest
from tests.record_samples import T0, TAG, VALUES, full_record, same

from forge_core.clock import TimeDoubt, TimeQuality
from forge_core.models.contextual_record import (
    ContextualRecord,
    QualityCode,
    RecordLineage,
    RecordSource,
    RecordTimestamp,
    RecordValue,
)
from forge_hub.storage.record_store import (
    ALERT_AND_ISSUE,
    COLUMNS,
    LATEST,
    NAMES,
    READ_AGAIN_WINDOW,
    FirstRecords,
    MemoryRecordStore,
    ReadRefusedError,
    RecordUnreadableError,
    StoreUnavailableError,
    TimescaleRecordStore,
    asked,
    decode_value,
    encode_value,
    from_row,
    to_row,
)


def through_a_row(record: ContextualRecord) -> ContextualRecord:
    return from_row(dict(zip(NAMES, to_row(record), strict=True)))


# -- what a value is ---------------------------------------------------------------------


@pytest.mark.parametrize("raw", [*VALUES, math.nan], ids=repr)
def test_a_value_comes_back_as_what_it_was(raw: Any) -> None:
    kind, text = encode_value(raw)
    assert same(decode_value(kind, text), raw)


def test_look_alikes_stay_apart() -> None:
    """The text "42" is not the number 42, and ``true`` is not "true" or 1."""
    encoded = {repr(raw): encode_value(raw) for raw in VALUES}
    assert len(set(encoded.values())) == len(VALUES)


@pytest.mark.parametrize("raw", [object(), {1, 2}, datetime(2026, 1, 1, tzinfo=UTC), {"a": {1}}])
def test_a_value_with_no_stored_form_is_refused(raw: Any) -> None:
    with pytest.raises(ValueError, match=r"no stored form|not JSON"):
        encode_value(raw)


@pytest.mark.parametrize(
    ("kind", "text"),
    [("decimal", "1"), (None, "1"), ("bool", "yes"), ("int", None), ("int", "1.5"), ("bytes", "?")],
)
def test_a_stored_value_that_is_none_is_refused(kind: str | None, text: str | None) -> None:
    with pytest.raises(ValueError):
        decode_value(kind, text)


@pytest.mark.parametrize(
    ("raw", "said"),
    [
        ({1: "a"}, "a key of type int"),
        ({"a": [1, {"b": (1, 2)}]}, "a part of type tuple"),
        ([{"when": datetime(2026, 1, 1, tzinfo=UTC)}], "a part of type datetime"),
    ],
    ids=["a number for a key", "a tuple", "a date"],
)
def test_a_value_json_would_not_give_back_as_it_was_is_refused(raw: Any, said: str) -> None:
    """``{1: "a"}`` would come back as ``{"1": "a"}``: refused, not changed."""
    with pytest.raises(ValueError, match=f"not JSON: it holds {said}"):
        encode_value(raw)


def test_a_text_no_column_takes_is_kept_escaped_and_given_back() -> None:
    padded = "LOT-17\x00\x00\x00\x00"
    kind, text = encode_value(padded)
    assert (kind, "\x00" in text) == ("str-escaped", False)
    assert decode_value(kind, text) == padded
    assert encode_value("LOT-17")[0] == "str"


# -- what the database cannot keep is refused by name, before any store is asked ---------------


def _with(path: tuple[str, ...], value: Any) -> ContextualRecord:
    data = full_record().model_dump()
    at = data
    for key in path[:-1]:
        at = at[key]
    at[path[-1]] = value
    return ContextualRecord.model_validate(data)


UNKEEPABLE = [
    (("source", "tag_path"), "A\x00B", "tag_path holds a character the database cannot keep"),
    (("context", "operator_id"), "op \ud800", "operator_id holds a character"),
    (("value", "engineering_units"), "kg\x00", "engineering_units holds a character"),
    (
        ("timestamp", "source_time"),
        datetime.max.replace(tzinfo=UTC),
        "time is not a time the database can keep",
    ),
    (
        ("context", "event_timestamp"),
        datetime.min.replace(tzinfo=UTC),
        "event_timestamp is not a time the database can keep",
    ),
]


@pytest.mark.parametrize(
    ("path", "value", "said"), UNKEEPABLE, ids=[".".join(path) for path, _, _ in UNKEEPABLE]
)
async def test_what_the_database_cannot_keep_is_refused_the_same_by_both_stores(
    path: tuple[str, ...], value: Any, said: str
) -> None:
    """The database kept the last moment of year 9999 as "infinity" and could not give it
    back, and refused a NUL that the memory store took: the tests above the store rested on
    a stand-in that was kinder than the database. Both now refuse, by the field's name."""
    bad, good = _with(path, value), full_record(5, 5)
    database = Database()
    for store in (MemoryRecordStore(), a_store(database)):
        stored = await store.write_batch([bad, good])
        assert stored.new == (good.record_id,)
        assert [one.record_id for one in stored.refused] == [bad.record_id]
        assert said in stored.refused[0].cause
    assert database.statements == 1, "the database was asked about a record that has no row"


# -- no field of the record is left out ----------------------------------------------------


def _leaves(data: dict[str, Any], above: tuple[str, ...] = ()) -> list[tuple[str, ...]]:
    found = []
    for key, value in data.items():
        path = (*above, key)
        if isinstance(value, dict) and key != "extra" and path != ("value", "raw"):
            found += _leaves(value, path)
        else:
            found.append(path)
    return found


def _another(path: tuple[str, ...], value: Any) -> Any:
    if path == ("value", "quality"):
        return QualityCode.BAD
    if path[-1] == "accuracy_class":
        return "T1"
    if path[-1] == "doubt":
        return TimeDoubt.REPEATED if value != TimeDoubt.REPEATED else TimeDoubt.MOVED
    if isinstance(value, bool):
        return not value
    if isinstance(value, int | float):
        return value + 1.5 if isinstance(value, float) else value + 1
    if isinstance(value, str):
        return value + "-other"
    if isinstance(value, datetime):
        return value + timedelta(seconds=1)
    if isinstance(value, UUID):
        return uuid4()
    if isinstance(value, list):
        return [*value, "more"]
    if isinstance(value, dict):
        return {**value, "more": 1}
    raise AssertionError(f"no other value for {'.'.join(path)}: {value!r}")


FULL = full_record()
LEAVES = _leaves(FULL.model_dump())


def test_the_walk_reaches_every_field_of_the_record() -> None:
    assert len(LEAVES) == 39  # one more column than fields: a value is a kind and a text
    assert all(value is not None for value in to_row(FULL)), "a column the full record leaves empty"
    assert len(to_row(FULL)) == len(COLUMNS)


@pytest.mark.parametrize("path", LEAVES, ids=".".join)
def test_no_field_of_the_record_is_left_out_of_its_row(path: tuple[str, ...]) -> None:
    """Change one field, and the row changes and gives the changed record back.

    This is what migration 011 and then 013 were written for: a field added to the record
    and not to the table was dropped at the database with no word. A new field now fails
    here, by name, until the table, ``to_row`` and ``from_row`` carry it.
    """
    data = FULL.model_dump()
    at = data
    for key in path[:-1]:
        at = at[key]
    at[path[-1]] = _another(path, at[path[-1]])
    if path == ("timestamp", "time_quality", "synchronized"):
        at["doubt"] = None  # one fact in two fields: a reliable time gives no reason (FB-420)
    changed = ContextualRecord.model_validate(data)
    assert changed != FULL
    assert to_row(changed) != to_row(FULL), f"{'.'.join(path)} is not in the row"
    assert through_a_row(changed) == changed


def test_a_record_with_only_what_it_must_have_comes_back_whole() -> None:
    bare = ContextualRecord(
        source=RecordSource(adapter_id="a", system="s"),
        timestamp=RecordTimestamp(source_time=T0),
        value=RecordValue(raw=None, quality=QualityCode.GOOD),
        lineage=RecordLineage(
            schema_ref="forge://schemas/ot/v1", adapter_id="a", adapter_version="1"
        ),
    )
    assert through_a_row(bare) == bare


def test_a_row_without_its_receipt_time_is_not_read_as_a_record() -> None:
    """A time is never invented: a row from before migration 013 is refused by name."""
    row = dict(zip(NAMES, to_row(FULL), strict=True)) | {"ingestion_time": None}
    with pytest.raises(RecordUnreadableError, match=rf"{FULL.record_id}.*ingestion time"):
        from_row(row)


def test_a_row_marked_not_reliable_with_no_reason_is_not_read_as_a_record() -> None:
    """A reason is never invented either: a row from before migration 014 says not reliable
    and gives none, and is refused by name (FB-420)."""
    assert FULL.timestamp.time_quality.synchronized is False
    row = dict(zip(NAMES, to_row(FULL), strict=True)) | {"time_doubt": None}
    with pytest.raises(RecordUnreadableError, match=rf"{FULL.record_id}.*no reason.*014"):
        from_row(row)


def reliable(seconds: float) -> ContextualRecord:
    one = full_record(seconds)
    quality = TimeQuality(synchronized=True, accuracy_class="T1")
    return one.model_copy(
        update={"timestamp": one.timestamp.model_copy(update={"time_quality": quality})}
    )


async def test_the_store_counts_what_it_newly_stores_as_not_reliable_by_reason() -> None:
    """Until the alert and the issue exist, the hub's status says how many values it stored
    as not reliable, by module, clock and reason, and says plainly that they are not built
    (FB-420, the owner's decision of 2026-12-02)."""
    store = MemoryRecordStore()
    moved = [full_record(n) for n in range(3)]  # the sample's time is not reliable: moved
    early = full_record(9)
    early.timestamp.time_quality = TimeQuality(
        synchronized=False, accuracy_class="T1", doubt=TimeDoubt.ROOM_FULL
    )
    await store.write_batch([*moved, reliable(20), early])
    await store.write_batch([*moved, reliable(21)])  # sent again: held already, counted once
    assert store.describe()["not_reliable"]["stored"] == 4
    twice = full_record(30)
    await store.write_batch([twice, twice])  # twice in one batch: stored once, counted once
    assert store.describe()["not_reliable"]["stored"] == 5
    store = MemoryRecordStore()
    await store.write_batch([*moved, reliable(20), early])
    counted = store.describe()["not_reliable"]
    assert counted["stored"] == 4
    assert counted["by"] == [
        {"adapter_id": "forge-ot", "source_clock": "device:PACK01", "reason": "moved", "count": 3},
        {
            "adapter_id": "forge-ot",
            "source_clock": "device:PACK01",
            "reason": "room-full",
            "count": 1,
        },
    ]
    assert counted["since"] and counted["alert_and_issue"] == ALERT_AND_ISSUE
    assert "not built" in ALERT_AND_ISSUE and "FB-420" in ALERT_AND_ISSUE


# -- the memory store's promises -------------------------------------------------------------


async def test_each_record_is_kept_once() -> None:
    store = MemoryRecordStore()
    batch = [full_record(n, n) for n in range(5)]
    first = await store.write_batch(batch)
    again = await store.write_batch([*batch, full_record(9, 9)])
    assert (len(first.new), first.already_held) == (5, 0)
    assert (len(again.new), again.already_held) == (1, 5)
    assert len(store.records) == 6
    said = store.describe()
    counted = said.pop("not_reliable")  # the sample's time is not reliable: each new one counts
    assert (counted["stored"], [one["count"] for one in counted["by"]]) == (6, [6])
    assert said | {"since": None, "last_stored_at": None} == {
        "name": "memory",
        "state": "ready",
        "cause": None,
        "since": None,
        "stored": 6,
        "already_held": 5,
        "read_again": 0,
        "refused": 0,
        "failures": 0,
        "last_failure": None,
        "last_failure_at": None,
        "last_stored_at": None,
    }


async def test_a_history_is_in_the_order_of_the_times_read_whatever_order_it_arrived_in() -> None:
    store = MemoryRecordStore()
    records = [full_record(n, n) for n in range(10)]
    await store.write_batch(records[6:])  # what is new first, as a link sends it
    await store.write_batch(records[:6][::-1])  # then what waited, even backwards
    await store.write_batch([full_record(3, "other tag", tag="another/tag")])
    back, more = await store.history(TAG, T0, T0 + timedelta(seconds=10), limit=100)
    assert [r.value.raw for r in back] == list(range(10))
    assert back == records
    assert more is False


async def test_a_history_cut_short_says_so_and_its_ends_are_as_said() -> None:
    store = MemoryRecordStore()
    await store.write_batch([full_record(n, n) for n in range(10)])
    back, more = await store.history(
        TAG, T0 + timedelta(seconds=2), T0 + timedelta(seconds=8), limit=4
    )
    assert ([r.value.raw for r in back], more) == ([2, 3, 4, 5], True)  # from start, not before end
    back, more = await store.history(
        TAG, T0 + timedelta(seconds=8), T0 + timedelta(seconds=99), limit=4
    )
    assert ([r.value.raw for r in back], more) == ([8, 9], False)
    assert (await store.latest(TAG)).value.raw == 9
    assert await store.latest("no/such/tag") is None
    assert await store.history("no/such/tag", T0, T0 + timedelta(hours=1), limit=5) == ([], False)


async def test_a_reader_who_goes_on_from_where_it_stopped_gets_every_record_once() -> None:
    """Following ``more`` by the last record's time alone passed records over whenever more
    of them shared one time than a page holds. The place to go on from is a time and an id."""
    store = MemoryRecordStore()
    records = [full_record(0, n) for n in range(5)] + [full_record(1, n) for n in range(5, 8)]
    await store.write_batch(records)
    got, start, after, pages = [], T0, None, 0
    while True:
        page, more = await store.history(
            TAG, start, T0 + timedelta(seconds=10), limit=2, after=after
        )
        got += page
        pages += 1
        if not more:
            break
        start, after = page[-1].timestamp.source_time, page[-1].record_id
    assert pages == 4
    assert sorted(r.record_id.int for r in got) == sorted(r.record_id.int for r in records)
    assert len({r.record_id for r in got}) == len(records)


def test_what_a_read_may_ask_for() -> None:
    with pytest.raises(ReadRefusedError, match="tag path holds a character"):
        asked("A\x00B", T0, T0 + timedelta(seconds=1))
    with pytest.raises(ReadRefusedError, match="start carries no time zone"):
        asked(TAG, T0.replace(tzinfo=None), T0 + timedelta(seconds=1))
    # "until the year 9999", in a zone that puts it past the calendar's end: until the end
    far = datetime(9999, 12, 31, 23, 59, 59, tzinfo=timezone(timedelta(hours=-12)))
    assert asked(TAG, T0, far) == (T0, LATEST)


async def test_a_read_the_store_cannot_be_asked_is_refused_not_answered_with_nothing() -> None:
    store = MemoryRecordStore()
    with pytest.raises(ReadRefusedError):
        await store.history("A\x00B", T0, T0 + timedelta(seconds=1), limit=1)
    with pytest.raises(ReadRefusedError):
        await store.latest("A\x00B")


async def test_a_record_with_no_stored_form_costs_only_itself() -> None:
    store = MemoryRecordStore()
    bad = full_record(1, object())
    stored = await store.write_batch([full_record(0, 0), bad, full_record(2, 2)])
    assert len(stored.new) == 2
    assert [(one.record_id, one.cause) for one in stored.refused] == [
        (bad.record_id, "a value of type object has no stored form")
    ]


async def test_a_store_that_cannot_be_reached_takes_nothing_and_says_so() -> None:
    store = MemoryRecordStore()
    await store.open()
    store.unavailable = "the database is down"
    for call in (
        store.write_batch([full_record()]),
        store.history(TAG, T0, T0 + timedelta(seconds=1), limit=1),
        store.latest(TAG),
        store.reach(),
    ):
        with pytest.raises(StoreUnavailableError, match="the database is down"):
            await call
    said = store.describe()
    assert (said["state"], said["cause"], said["failures"]) == (
        "unreachable",
        "the database is down",
        4,
    )
    store.unavailable = None
    assert len((await store.write_batch([full_record()])).new) == 1
    assert store.describe()["state"] == "ready"
    assert len(store.records) == 1


# -- the TimescaleDB store toward a database that is down, behind, or refuses ----------------


class DataRefusedError(Exception):
    sqlstate = "22021"


class DeadlockError(Exception):
    sqlstate = "40P01"


#: What the stand-in for a database refuses, as a database refuses data it cannot take.
UNWELCOME = "a value this database refuses"


class Database:
    """As much of a database as the store's own decisions need. The SQL is proved on a real one."""

    def __init__(self) -> None:
        self.down: str | None = None
        self.keyed = self.shaped = True
        self.rows: dict[tuple[Any, Any], tuple[Any, ...]] = {}
        self.opened = 0
        self.statements = 0
        self.terminated = 0
        self.deadlocks = 0
        self.stalls = False
        self.order: list[Any] = []
        self.asked_about: list[tuple[Any, ...]] = []
        self.refuses_the_read = False

    async def connect(self, **_settings: Any) -> Database:
        self.opened += 1
        self._reach()
        return self

    def _reach(self) -> None:
        if self.down is not None:
            raise OSError(self.down)

    def acquire(self, timeout: float | None = None) -> Database:
        return self

    async def __aenter__(self) -> Database:
        self._reach()
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None

    async def close(self) -> None:
        return None

    def terminate(self) -> None:
        self.terminated += 1

    async def fetchrow(self, sql: str, *_args: Any) -> dict[str, bool]:
        if self.stalls:
            await asyncio.sleep(3600)
        return {"keyed": self.keyed, "shaped": self.shaped}

    async def fetchval(self, _sql: str) -> int:
        if self.stalls:
            await asyncio.sleep(3600)
        return 1

    async def fetch(self, sql: str, *columns: Any) -> list[dict[str, Any]]:
        self.statements += 1
        if sql.startswith("(SELECT"):
            return self._last_said(columns)
        assert sql.startswith("INSERT")
        rows = list(zip(*columns, strict=True))
        if any(row[7] == UNWELCOME for row in rows):
            raise DataRefusedError("this value is not welcome")  # all or nothing, as a statement is
        if self.deadlocks:
            self.deadlocks -= 1
            raise DeadlockError("deadlock detected")
        self.order += [row[1] for row in rows]
        # as the real database answers: a row that is in the statement twice is stored once
        # (proved on a real TimescaleDB, where the double first disagreed, FB-420)
        new = []
        for row in rows:
            if (row[1], row[0]) not in self.rows:
                self.rows[row[1], row[0]] = row
                new.append(row)
        return [{"record_id": row[1]} for row in new]


def _last_said_by_the_double(self: Database, asked: tuple[Any, ...]) -> list[dict[str, Any]]:
    """What the store's read of a tag's last word gets back: for each tag asked about, its
    two newest rows by arrival within the two times given. The statement itself is proved on
    a real database (``test_record_store_database.py``)."""
    if self.refuses_the_read:
        raise DataRefusedError("this question is not welcome")
    self.asked_about += [tuple(asked[n : n + 3]) for n in range(0, len(asked), 3)]
    name = {column: NAMES.index(column) for column in NAMES}
    found = []
    for i, (tag, low, high) in enumerate(self.asked_about[-(len(asked) // 3) :]):
        of_tag = (row for row in self.rows.values() if row[name["tag_path"]] == tag)
        near = sorted(
            (row for row in of_tag if low <= row[0] <= high),
            key=lambda row: (
                row[name["ingestion_time"]] is not None,
                row[name["ingestion_time"]] or low,
                row[name["spoke_time"]] is not None,
                row[name["spoke_time"]] or low,
            ),
            reverse=True,
        )
        for row in near[:2]:
            found.append(
                {"i": i}
                | {
                    column: row[name[column]]
                    for column in (
                        "record_id", "source_clock", "source_time_as_sent", "time", "raw_kind",
                        "raw_value", "quality", "ingestion_time", "spoke_time",
                    )
                }
            )  # fmt: skip
    return found


Database._last_said = _last_said_by_the_double  # type: ignore[attr-defined]


def a_store(database: Database, clock: list[float] | None = None) -> TimescaleRecordStore:
    return TimescaleRecordStore(
        "postgresql://forge:s3cret%2Fpart@not-used/forge_ts",
        connect=database.connect,
        retry_seconds=5.0,
        answer_seconds=0.3,
        check_seconds=0.1,
        secrets=("s3cret/part",),
        clock=(lambda: clock[0]) if clock is not None else (lambda: 0.0),
    )


async def test_the_store_toward_a_database_counts_what_it_newly_stores_as_not_reliable() -> None:
    """The same count as the memory store's, from the rows the database took (FB-420)."""
    store = a_store(Database())
    await store.open()
    doubted = [full_record(n) for n in range(4)]  # the sample's time is not reliable: moved
    await store.write_batch([*doubted, reliable(10), reliable(11)])
    await store.write_batch([*doubted[:2], reliable(12)])  # two come again: held, not counted
    assert store.describe()["not_reliable"]["stored"] == 4
    twice = full_record(30)
    await store.write_batch([twice, twice])  # twice in one batch: stored once, counted once
    assert (await store.write_batch([twice])).already_held == 1
    assert store.describe()["not_reliable"]["stored"] == 5
    store = a_store(Database())
    await store.write_batch([*doubted, reliable(10), reliable(11)])
    await store.write_batch([reliable(12)])
    counted = store.describe()["not_reliable"]
    assert counted["by"] == [
        {"adapter_id": "forge-ot", "source_clock": "device:PACK01", "reason": "moved", "count": 4}
    ]
    assert (counted["stored"], store.describe()["stored"]) == (4, 7)
    assert counted["alert_and_issue"] == ALERT_AND_ISSUE


async def test_a_database_that_is_down_at_the_start_is_not_replaced_by_memory() -> None:
    database, clock = Database(), [0.0]
    database.down = "connection refused"
    store = a_store(database, clock)
    await store.open()  # never raises: the hub starts and says what it cannot do
    assert store.describe()["state"] == "unreachable"
    assert "connection refused" in store.describe()["cause"]
    with pytest.raises(StoreUnavailableError, match="connection refused"):
        await store.write_batch([full_record()])
    assert database.opened == 1, "asked again at once: whoever asks in between is told the cause"
    clock[0] = 6.0
    database.down = None
    stored = await store.write_batch([full_record()])
    assert (len(stored.new), database.opened, store.describe()["state"]) == (1, 2, "ready")


@pytest.mark.parametrize("missing", ["keyed", "shaped"])
async def test_a_table_that_is_behind_is_not_written_to(missing: str) -> None:
    database = Database()
    setattr(database, missing, False)
    store = a_store(database)
    with pytest.raises(StoreUnavailableError, match=r"not at migration 014.*run the migrations"):
        await store.write_batch([full_record()])
    assert database.rows == {}


async def test_a_database_that_goes_away_takes_nothing_and_comes_back_by_itself() -> None:
    database = Database()
    store = a_store(database)
    batch = [full_record(n, n) for n in range(3)]
    await store.write_batch(batch[:1])
    database.down = "server closed the connection"
    with pytest.raises(StoreUnavailableError, match=r"the write failed.*server closed"):
        await store.write_batch(batch)
    assert store.describe()["state"] == "unreachable"
    database.down = None
    stored = await store.write_batch(batch)
    assert (len(stored.new), stored.already_held) == (2, 1)  # sent again, kept once
    assert (store.describe()["state"], store.describe()["failures"]) == ("ready", 1)


async def test_a_record_the_database_refuses_costs_only_itself() -> None:
    database = Database()
    store = a_store(database)
    bad = full_record(1, UNWELCOME)
    stored = await store.write_batch([full_record(0, 0), bad, full_record(2, 2)])
    assert len(stored.new) == 2
    assert [one.record_id for one in stored.refused] == [bad.record_id]
    assert "the database refused it: DataRefusedError" in stored.refused[0].cause
    assert stored.already_held == 0
    assert store.describe()["state"] == "ready", "a refused record is not an outage"
    assert database.statements == 4  # the batch, then each record alone


async def test_a_store_that_fails_part_of_the_way_says_what_it_kept() -> None:
    """Each record alone, and the database goes away between two of them.

    What was stored by then is held already when the batch comes again, so the store names
    it: whatever is done once with a newly stored record is done with these now.
    """

    class GoesAway(Database):
        async def fetch(self, sql: str, *columns: Any) -> list[dict[str, Any]]:
            if self.statements == 2:  # the batch, the first record alone, and then
                self.down = "the database went away"
                self._reach()
            return await super().fetch(sql, *columns)

    database = GoesAway()
    store = a_store(database)
    # the store writes in the order of the ids: the record the database refuses comes last
    batch = sorted((full_record(n, n) for n in range(3)), key=lambda one: one.record_id.int)
    batch[2].value.raw = UNWELCOME
    with pytest.raises(StoreUnavailableError, match="went away") as failed:
        await store.write_batch(batch)
    assert failed.value.stored == (batch[0].record_id,)
    assert store.describe()["stored"] == 1
    assert store.describe()["not_reliable"]["stored"] == 1  # the one stored, and no other
    database.down = None
    database.statements = 99  # the fault does not come again
    again = await store.write_batch(batch)
    assert (len(again.new), again.already_held, len(again.refused)) == (1, 1, 1)
    # counted when it was newly stored, once: not again as held, and never the refused one
    assert store.describe()["not_reliable"]["stored"] == 2


async def test_a_secret_is_never_part_of_a_cause() -> None:
    """A password with a slash in it broke the address apart, and the fault that said so
    carried its first half onto the hub's open info route (found by review, FB-374)."""
    database = Database()
    database.down = (
        "could not connect to postgresql://forge:s3cret%2Fpart@db:5432/forge_ts "
        "(password s3cret/part refused)"
    )
    store = a_store(database)
    await store.open()
    cause = store.describe()["cause"]
    assert "s3cret" not in cause and "forge:" not in cause
    assert "postgresql://***@db:5432/forge_ts" in cause and "(password *** refused)" in cause
    with pytest.raises(StoreUnavailableError) as failed:
        await store.reach()
    assert "s3cret" not in str(failed.value)


async def test_a_database_that_stalls_is_answered_for_within_the_limit_and_leaves_no_pool() -> None:
    database, clock = Database(), [0.0]
    database.stalls = True
    store = a_store(database, clock)
    began = asyncio.get_running_loop().time()
    await store.open()
    assert asyncio.get_running_loop().time() - began < 1.0
    said = store.describe()
    assert said["state"] == "unreachable" and "no answer from the database within" in said["cause"]
    assert (database.opened, database.terminated) == (1, 1), "a pool was left open"
    clock[0] = 10.0
    with pytest.raises(StoreUnavailableError, match=r"no answer from the database within 0\.1 s"):
        await store.reach()  # the check health makes has the shorter limit
    assert (database.opened, database.terminated) == (2, 2)


async def test_a_caller_who_stops_waiting_leaves_no_pool_and_a_cause() -> None:
    """Health gives a check three seconds and then stops waiting for it."""
    database = Database()
    database.stalls = True
    store = TimescaleRecordStore("postgresql://not-used", connect=database.connect)
    check = asyncio.create_task(store.reach())
    await asyncio.sleep(0.05)
    check.cancel()
    with pytest.raises(asyncio.CancelledError):
        await check
    assert (database.opened, database.terminated) == (1, 1)
    said = store.describe()
    assert (said["state"], said["cause"]) == (
        "unreachable",
        "the database did not answer while the store was opened",
    )


async def test_a_deadlock_is_tried_again_and_is_not_an_outage() -> None:
    database = Database()
    store = a_store(database)
    database.deadlocks = 1
    stored = await store.write_batch([full_record(n, n) for n in range(3)])
    assert (len(stored.new), store.describe()["state"], store.describe()["failures"]) == (
        3,
        "ready",
        0,
    )
    database.deadlocks = 2
    with pytest.raises(StoreUnavailableError, match="given up twice for another writer"):
        await store.write_batch([full_record(9, 9)])


async def test_every_writer_takes_the_tables_locks_in_one_order() -> None:
    """Two writers with the same records in opposite orders deadlocked on a real database."""
    database = Database()
    batch = [full_record(n, n) for n in range(6)]
    await a_store(database).write_batch(batch[::-1])
    assert database.order == sorted(database.order, key=lambda one: one.int)


async def test_a_fault_that_is_not_the_records_is_never_counted_as_a_refusal() -> None:
    """Anything the store does not know for a fault of the data keeps the batch with its sender."""

    class Unknown(Database):
        async def fetch(self, sql: str, *columns: Any) -> list[dict[str, Any]]:
            raise RuntimeError("something else")

    store = a_store(Unknown())
    with pytest.raises(StoreUnavailableError, match="RuntimeError: something else"):
        await store.write_batch([full_record()])


# -- a value read again at a start (FB-419) ---------------------------------------------------
#
# A module that starts reports every tag once, as it stands. The first record of a tag in a
# session is held already when it says what the store holds as that tag's last word
# (``docs/decisions/one-observation-stored-once.md``). Each test runs on both stores: the
# memory store, and the database store over the double. A new ``FirstRecords`` is a start.

SIGNAL = "SMP/sample01/Packaging/Filler01/Status.StateCurrent"
_ARRIVED = [0]


def stated(
    raw: Any,
    stamp: float = 10,
    *,
    quality: QualityCode = QualityCode.GOOD,
    judged_ms: float = 0.0,
    tag: str = SIGNAL,
    sent_by_source: bool = True,
    same_moment_as: ContextualRecord | None = None,
) -> ContextualRecord:
    """A record as a session sends one: what the controller said (its stamp, the value, the
    quality), a time judged by that session, and its place in the order of arrival."""
    _ARRIVED[0] += 1
    one = full_record(stamp, raw, tag=tag)
    time = one.timestamp
    time.source_time = T0 + timedelta(seconds=stamp, milliseconds=judged_ms)
    time.source_time_as_sent = T0 + timedelta(seconds=stamp + 300) if sent_by_source else None
    time.ingestion_time = T0 + timedelta(days=1, seconds=_ARRIVED[0])  # the hub's receipt
    time.spoke_time = time.ingestion_time - timedelta(milliseconds=5)  # the module's send time
    if same_moment_as is not None:
        time.ingestion_time = same_moment_as.timestamp.ingestion_time
        time.spoke_time = same_moment_as.timestamp.spoke_time
    one.value.quality = quality
    return one


def read_again(first: ContextualRecord, judged_ms: float = 0.3) -> ContextualRecord:
    """What a later start reads for the same thing said: a new record, a new id, a time
    judged again, marked as stamped before the new session's first reading of the clock."""
    stamp = (first.timestamp.source_time_as_sent - T0).total_seconds() - 300
    again = stated(first.value.raw, stamp, quality=first.value.quality, judged_ms=judged_ms)
    again.timestamp.time_quality = TimeQuality(
        synchronized=False, accuracy_class="T0", doubt=TimeDoubt.BEFORE_READINGS
    )
    return again


@pytest.fixture(params=["memory", "database"])
async def store(request: pytest.FixtureRequest) -> Any:
    one = MemoryRecordStore() if request.param == "memory" else a_store(Database())
    await one.open()
    return one


def answer(stored: Any) -> tuple[int, int, int]:
    return len(stored.new), stored.already_held, len(stored.refused)


async def test_a_value_read_again_at_a_start_is_held_already(store: Any) -> None:
    said = stated("Running")
    assert answer(await store.take([said], FirstRecords())) == (1, 0, 0)
    assert answer(await store.take([read_again(said)], FirstRecords())) == (0, 1, 0)
    assert answer(await store.take([read_again(said, 0.6)], FirstRecords())) == (0, 1, 0)
    account = store.describe()
    # one record stored; the two later starts were each answered held already, and never written
    assert (account["stored"], account["already_held"], account["read_again"]) == (1, 2, 2)


async def test_what_was_said_while_forge_was_stopped_is_stored(store: Any) -> None:
    await store.take([stated("Running")], FirstRecords())
    for new in (
        stated("Stopped", 500),  # another value
        stated("Stopped", 900),  # the same value, a newer stamp from the controller
        stated("Stopped", 900, quality=QualityCode.BAD),  # the same value and stamp, gone bad
    ):
        assert answer(await store.take([new], FirstRecords())) == (1, 0, 0), new.value


async def test_a_tags_last_word_is_the_record_that_arrived_last(store: Any) -> None:
    """A server that loses its device keeps the device's stamp: GOOD, BAD and GOOD again all
    carry it, and their judged times do not say which came last. The order they arrived in
    does. The return to GOOD is something the machine did, and is stored."""
    good = stated(1.0)
    bad = stated(1.0, quality=QualityCode.BAD, judged_ms=-0.2)  # judged a little EARLIER
    assert answer(await store.take([good, bad], FirstRecords())) == (2, 0, 0)
    back = read_again(good, 0.1)
    assert answer(await store.take([back], FirstRecords())) == (1, 0, 0)
    assert answer(await store.take([read_again(back)], FirstRecords())) == (0, 1, 0)


async def test_only_the_first_record_of_a_tag_in_a_session_is_looked_at(store: Any) -> None:
    """Later in a session the module reports a tag only when it changed, so nothing later is
    compared: A, B and A again under one coarse stamp are three things the machine did."""
    session = FirstRecords()
    for said in (stated("A"), stated("B"), stated("A")):
        assert answer(await store.take([said], session)) == (1, 0, 0)
    assert answer(await store.take([stated("A"), stated("B"), stated("A")], FirstRecords())) == (
        2,
        1,
        0,
    )  # a start: the standing A is held, and what follows it in the batch is stored


async def test_the_same_record_sent_again_gets_the_answer_it_got(store: Any) -> None:
    """A batch that was not taken comes again whole. The first record of its tag is the same
    record, and it was held: it is held again, though the table's last word has moved on."""
    said = stated("Running")
    await store.take([said], FirstRecords())
    session = FirstRecords()
    batch = [read_again(said), stated("Stopped", 60)]
    assert answer(await store.take(batch, session)) == (1, 1, 0)
    assert answer(await store.take(batch, session)) == (0, 2, 0)  # one by the rule, one by its key
    assert session.held == {batch[0].record_id}
    assert store.describe()["read_again"] == 2  # answered so twice, stored never
    # a first record that WAS stored and comes again is the write's to answer, by its key
    stored_first = stated("Starting", 120, tag="SMP/other")
    other = FirstRecords()
    assert answer(await store.take([stored_first], other)) == (1, 0, 0)
    assert answer(await store.take([stored_first], other)) == (0, 1, 0)
    assert other.held == set() and store.describe()["read_again"] == 2


async def test_two_records_that_arrived_at_one_moment_and_differ_decide_nothing(
    store: Any,
) -> None:
    """When it cannot be told which came last, the record is stored: a second copy is
    tolerable, a loss is not."""
    good = stated(1.0)
    bad = stated(1.0, quality=QualityCode.BAD, same_moment_as=good)
    await store.write_batch([good, bad])  # written with no session: one moment for both
    assert answer(await store.take([read_again(good)], FirstRecords())) == (1, 0, 0)


async def test_a_record_no_row_can_hold_is_refused_by_name_and_costs_only_itself(
    store: Any,
) -> None:
    said = stated("Running")
    await store.take([said], FirstRecords())
    odd = stated(7, tag="SMP/odd")
    odd.timestamp.source_time = LATEST + timedelta(hours=1)
    stored = await store.take([odd, read_again(said)], FirstRecords())
    assert answer(stored) == (0, 1, 1)
    assert "time is not a time the database can keep" in stored.refused[0].cause


async def test_a_copy_judged_further_off_than_the_window_is_stored_once(store: Any) -> None:
    said = stated("Running")
    await store.take([said], FirstRecords())
    hours = READ_AGAIN_WINDOW.total_seconds() / 3600
    near = read_again(said, (hours * 3600 - 1) * 1000)
    far = read_again(said, (hours * 3600 + 1) * 1000)
    assert answer(await store.take([near], FirstRecords())) == (0, 1, 0)
    assert answer(await store.take([far], FirstRecords())) == (1, 0, 0)
    assert answer(await store.take([read_again(far, 0.2)], FirstRecords())) == (0, 1, 0)  # no third


async def test_a_reading_with_no_stamp_from_its_source_is_its_own_reading(store: Any) -> None:
    """Forge's own read time stands in for the stamp: read at another time, it is another
    reading, though the value is the same."""
    await store.take([stated(3, 10, sent_by_source=False)], FirstRecords())
    later = stated(3, 700, sent_by_source=False)
    assert answer(await store.take([later], FirstRecords())) == (1, 0, 0)


@pytest.mark.parametrize("raw", [*VALUES, math.nan], ids=repr)
async def test_every_kind_of_value_read_again_is_held(store: Any, raw: Any) -> None:
    said = stated(raw)
    assert answer(await store.take([said], FirstRecords())) == (1, 0, 0)
    assert answer(await store.take([read_again(said)], FirstRecords())) == (0, 1, 0)


async def test_what_looks_alike_is_another_thing_said(store: Any) -> None:
    await store.take([stated(42)], FirstRecords())
    assert answer(await store.take([stated("42")], FirstRecords())) == (1, 0, 0)


async def test_records_with_no_session_are_written_as_before(store: Any) -> None:
    """``write_batch`` compares nothing: a pull, a subscription and what the hub derives."""
    said = stated("Running")
    await store.write_batch([said])
    assert answer(await store.write_batch([read_again(said)])) == (1, 0, 0)
    assert store.describe()["read_again"] == 0


async def test_the_database_is_asked_about_each_tag_within_its_own_two_times() -> None:
    """A setpoint last changed long ago stands beside a count that changed a moment ago. One
    range for the batch would reach across the whole table (measured: a second for 600 old
    values); each tag's look is bounded around its own record's time."""
    database = Database()
    store = a_store(database)
    await store.open()
    old, new = stated(1, -400 * 86400, tag="SMP/setpoint"), stated(2, 10, tag="SMP/count")
    await store.take([old, new], FirstRecords())
    assert database.asked_about == [
        (
            "SMP/setpoint",
            *(old.timestamp.source_time + by for by in (-READ_AGAIN_WINDOW, READ_AGAIN_WINDOW)),
        ),
        (
            "SMP/count",
            *(new.timestamp.source_time + by for by in (-READ_AGAIN_WINDOW, READ_AGAIN_WINDOW)),
        ),
    ]
    asked_before = len(database.asked_about)
    await store.take([stated(3, 20, tag="SMP/count")], FirstRecords())  # one tag: one look
    assert len(database.asked_about) == asked_before + 1


async def test_a_session_is_asked_about_a_tag_once() -> None:
    database = Database()
    store = a_store(database)
    await store.open()
    session = FirstRecords()
    await store.take([stated("A")], session)
    statements = database.statements
    await store.take([stated("B", 20), stated("C", 30)], session)  # normal running
    assert database.statements == statements + 1  # the insert, and no read


async def test_a_read_the_database_refuses_keeps_the_batch_with_its_sender() -> None:
    """Only a row the table can hold is asked about, so a refused question is a fault of the
    store. It is not answered as taken, and it says why."""
    database = Database()
    store = a_store(database)
    await store.open()
    database.refuses_the_read = True
    with pytest.raises(StoreUnavailableError, match="what each tag said last could not be read"):
        await store.take([stated("Running")], FirstRecords())
    assert store.describe()["state"] == "unreachable"
    assert database.rows == {}
