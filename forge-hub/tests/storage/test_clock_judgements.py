"""The hub's clock judgements in its record store's database (FB-460), without a database.

One description of a judgement in a row (``to_row``, ``from_row``), used by the database and by
memory alike; a row not in form refused by its module and cause; the memory store answering as
the database does, and calling the gates when it answers again; the statement that writes a row
changing nothing when the judgement is kept already. Against a real TimescaleDB:
``test_clock_judgements_database.py``.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from forge_core.clock import CLOCK_STATES, ClockJudgement, JudgementStoreError
from forge_hub.storage import clock_judgements as kept_in
from forge_hub.storage.clock_judgements import COLUMNS, JUDGED, from_row, to_row
from forge_hub.storage.record_store import MemoryRecordStore, TimescaleRecordStore

T = datetime(2026, 12, 14, 8, tzinfo=UTC)


def judgement(**changed: object) -> ClockJudgement:
    fields: dict[str, object] = {
        "module_id": "forge-mes",
        "state": "CLOCK_OUT_OF_TOLERANCE",
        "cause": "the clock was 0.25 s off (the test)",
        "tolerance_class": "it-lan",
        "since": T,
    }
    return ClockJudgement.model_validate(fields | changed)


def test_a_judgement_and_its_row_are_one_description_both_ways() -> None:
    one = judgement()
    row = to_row(one, T + timedelta(seconds=1))
    assert len(row) == len(COLUMNS) and COLUMNS[: len(JUDGED)] == JUDGED
    assert dict(zip(COLUMNS, row, strict=True))["written_at"] == T + timedelta(seconds=1)
    assert from_row(dict(zip(COLUMNS, row, strict=True))) == one
    assert kept_in.STATES == CLOCK_STATES


@pytest.mark.parametrize(
    ("column", "value", "said"),
    [
        ("state", "MAYBE", "state"),
        ("tolerance_class", "it-moon", "tolerance_class"),
        ("cause", "", "cause"),
        ("since", datetime(2026, 12, 14, 8), "since"),  # noqa: DTZ001 - a time with no zone
        ("since", None, "since"),
    ],
)
def test_a_row_not_in_form_is_refused_by_its_module_and_cause(
    column: str, value: object, said: str
) -> None:
    row = dict(zip(COLUMNS, to_row(judgement(), T), strict=True)) | {column: value}
    with pytest.raises(JudgementStoreError) as refused:
        from_row(row)
    message = str(refused.value)
    assert message.startswith(
        "the kept clock judgement of module 'forge-mes' in forge_ts.clock_judgements cannot be "
        "read, and the hub reads none until it can: "
    )
    assert said in message


def test_a_row_without_a_column_is_refused() -> None:
    row = dict(zip(COLUMNS, to_row(judgement(), T), strict=True))
    del row["cause"]
    with pytest.raises(JudgementStoreError, match="the column 'cause' is missing"):
        from_row(row)


async def test_memory_keeps_them_as_the_database_does() -> None:
    database = MemoryRecordStore()
    store = database.clock_judgements()
    assert store.name == "memory" and await store.read() == []
    await store.write([judgement()])
    written = database.judgement_rows["forge-mes"]
    await store.write([judgement()])  # kept already: nothing changes, not even when written
    assert database.judgement_rows["forge-mes"] is written
    await store.write([judgement(state="OK", cause="cleared (the test)")])
    assert [one.state for one in await store.read()] == ["OK"]
    # another hub process, by a connection of its own, reads what this one kept
    assert await database.another_connection().clock_judgements().read() == [
        judgement(state="OK", cause="cleared (the test)")
    ]


async def test_memory_that_does_not_answer_says_so_and_calls_back_when_it_does() -> None:
    database = MemoryRecordStore()
    store = database.clock_judgements()
    heard: list[str] = []
    store.on_answering(lambda: heard.append("answers"))
    await database.open()
    assert heard == ["answers"]  # it first answers when opened
    database.unavailable = "the database does not answer"
    for call in (store.read(), store.write([judgement(), judgement(module_id="forge-wms")])):
        with pytest.raises(JudgementStoreError, match="the database does not answer"):
            await call
    assert database.judgement_rows == {}  # a round is kept whole, or not at all
    database.unavailable = None
    await database.reach()  # the store's health check: it answers again
    assert heard == ["answers", "answers"]
    await database.reach()
    assert heard == ["answers", "answers"]  # only a change to answering is told
    store.on_answering(None)
    database.unavailable = "down again"
    with pytest.raises(Exception, match="down again"):
        await database.reach()
    database.unavailable = None
    await database.reach()
    assert heard == ["answers", "answers"]  # no longer listened to


def test_writing_a_judgement_kept_already_changes_no_row() -> None:
    statement = kept_in._UPSERT
    assert statement.startswith(
        "INSERT INTO forge_ts.clock_judgements (module_id, state, cause, tolerance_class, "
        "since, written_at) VALUES ($1, $2, $3, $4, $5, $6) ON CONFLICT (module_id) DO UPDATE SET"
    )
    assert statement.endswith(
        "WHERE (clock_judgements.state, clock_judgements.cause, clock_judgements.tolerance_class, "
        "clock_judgements.since) IS DISTINCT FROM (EXCLUDED.state, EXCLUDED.cause, "
        "EXCLUDED.tolerance_class, EXCLUDED.since)"
    )


def test_the_database_store_rides_on_the_record_stores_connections() -> None:
    """No setting and no pool of its own (FB-509): its calls are the record store's."""
    records = TimescaleRecordStore("postgresql://nobody@127.0.0.1:1/none")
    store = records.clock_judgements()
    assert store.name == "timescaledb" and store._store is records  # type: ignore[attr-defined]


async def test_the_database_store_says_when_the_table_is_not_there() -> None:
    """Asked of a database at migration 014: the cause names the migration, and the record
    store itself is not called unreachable for it."""

    class Connection:
        async def fetchval(self, statement: str, *args: object) -> bool:
            assert statement == "SELECT to_regclass($1) IS NOT NULL" and args == (kept_in.TABLE,)
            return False

    class Records:
        _account = type("Account", (), {"listeners": []})()

        async def _run(self, what: str, work):  # type: ignore[no-untyped-def]
            return await work(Connection())

    store = kept_in.DatabaseClockJudgements(Records(), now=lambda: T)  # type: ignore[arg-type]
    with pytest.raises(JudgementStoreError) as refused:
        await store.read()
    assert str(refused.value) == (
        "forge_ts.clock_judgements is not in the database: it is not at migration 015; run the "
        "migrations"
    )


async def test_a_round_of_several_is_one_call_kept_whole() -> None:
    database = MemoryRecordStore()
    store = database.clock_judgements()
    await store.write([judgement(), judgement(module_id="forge-wms", state="CLOCK_UNREADABLE")])
    assert {m: row[1] for m, row in database.judgement_rows.items()} == {
        "forge-mes": "CLOCK_OUT_OF_TOLERANCE",
        "forge-wms": "CLOCK_UNREADABLE",
    }


async def test_the_database_store_writes_a_round_in_one_transaction_within_one_call() -> None:
    """One bounded call of the record store's, holding one transaction: all kept, or none."""
    done: list[str] = []

    class Transaction:
        async def __aenter__(self) -> None:
            done.append("begin")

        async def __aexit__(self, *exc: object) -> None:
            done.append("commit" if exc[0] is None else "roll back")

    class Connection:
        def transaction(self) -> Transaction:
            return Transaction()

        async def executemany(self, statement: str, rows: list[tuple[object, ...]]) -> None:
            assert statement == kept_in._UPSERT
            done.append(f"{len(rows)} rows: {[row[0] for row in rows]}")

    class Records:
        _account = type("Account", (), {"listeners": []})()
        calls = 0

        async def _run(self, what: str, work):  # type: ignore[no-untyped-def]
            Records.calls += 1
            assert what == "the write of the clock judgements of forge-mes, forge-wms"
            return await work(Connection())

    store = kept_in.DatabaseClockJudgements(Records(), now=lambda: T)  # type: ignore[arg-type]
    await store.write([judgement(), judgement(module_id="forge-wms")])
    assert Records.calls == 1
    assert done == ["begin", "2 rows: ['forge-mes', 'forge-wms']", "commit"]
