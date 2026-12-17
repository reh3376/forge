"""The hub's clock judgements against a real TimescaleDB (FB-460).

What memory cannot prove: migration 015 up and down, the statement that keeps a judgement once
(written twice, the row and its ``written_at`` unchanged), what comes back is what was written,
and the table holding the state to its closed set and no field empty, as the hub's coercion does.
They run against a database at migration 015 when one is named, and say plainly when none is.
"""

from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from forge_core.clock import ClockJudgement, JudgementStoreError
from forge_hub.storage.clock_judgements import COLUMNS, TABLE, from_row
from forge_hub.storage.record_store import TimescaleRecordStore

DSN = os.getenv("FORGE_TEST_TIMESCALE_DSN", "")

pytestmark = pytest.mark.skipif(
    not DSN,
    reason=(
        "needs a TimescaleDB at migration 015: set FORGE_TEST_TIMESCALE_DSN "
        "(.claude/skills/verify-hub-record-store says how to start one on a free port)"
    ),
)

T = datetime(2026, 12, 14, 8, tzinfo=UTC)


@pytest.fixture
async def records():
    one = TimescaleRecordStore(DSN, retry_seconds=0.1)
    await one.open()
    assert one.describe()["state"] == "ready", one.describe()["cause"]
    yield one
    await one.close()


@pytest.fixture
def module() -> str:
    return f"forge-test-{uuid4().hex[:12]}"  # the database is kept between tests


def judgement(module: str, **changed: object) -> ClockJudgement:
    fields: dict[str, object] = {
        "module_id": module,
        "state": "CLOCK_OUT_OF_TOLERANCE",
        "cause": "the clock was 0.25 s off (the test)",
        "tolerance_class": "it-lan",
        "since": T,
    }
    return ClockJudgement.model_validate(fields | changed)


async def _row(module: str) -> dict[str, object] | None:
    import asyncpg

    conn = await asyncpg.connect(DSN)
    try:
        row = await conn.fetchrow(f"SELECT * FROM {TABLE} WHERE module_id = $1", module)
    finally:
        await conn.close()
    return dict(row) if row is not None else None


async def test_a_judgement_is_kept_once_and_read_back_as_written(records, module: str) -> None:
    store = records.clock_judgements()
    await store.write([judgement(module)])
    first = await _row(module)
    assert first is not None and set(first) == set(COLUMNS)
    await asyncio.sleep(0.01)
    await store.write([judgement(module)])  # kept already: the row does not change
    assert await _row(module) == first
    cleared = judgement(module, state="OK", cause="cleared (the test)", since=T + timedelta(1))
    await store.write([cleared])
    again = await _row(module)
    assert again is not None and again["written_at"] > first["written_at"]
    back = [one for one in await store.read() if one.module_id == module]
    assert back == [cleared]
    assert records.describe()["state"] == "ready"


async def test_a_round_of_several_modules_is_kept_in_one_statement(records, module: str) -> None:
    store = records.clock_judgements()
    other = f"{module}-b"
    await store.write([judgement(module), judgement(other, state="CLOCK_UNREADABLE")])
    assert (await _row(module))["state"] == "CLOCK_OUT_OF_TOLERANCE"  # type: ignore[index]
    assert (await _row(other))["state"] == "CLOCK_UNREADABLE"  # type: ignore[index]
    assert (await _row(module))["written_at"] == (await _row(other))["written_at"]  # type: ignore[index]


async def test_the_table_holds_the_state_to_its_closed_set(module: str) -> None:
    import asyncpg

    conn = await asyncpg.connect(DSN)
    try:
        insert = f"INSERT INTO {TABLE} ({', '.join(COLUMNS)}) VALUES ($1, $2, $3, $4, $5, $6)"
        for state, cause, tolerance in (
            ("MAYBE", "a cause", "it-lan"),
            ("CLOCK_UNREADABLE", "", "it-lan"),
            ("CLOCK_UNREADABLE", "a cause", ""),
        ):
            transaction = conn.transaction()
            await transaction.start()
            try:
                with pytest.raises(asyncpg.exceptions.CheckViolationError):
                    await conn.execute(insert, module, state, cause, tolerance, T, T)
            finally:
                await transaction.rollback()
        # a row the table takes and the hub cannot read: a class the one-clock record does not
        # have. Read in a transaction that is taken back, so it is never left for a hub to meet.
        transaction = conn.transaction()
        await transaction.start()
        try:
            await conn.execute(insert, module, "CLOCK_UNREADABLE", "a cause", "it-moon", T, T)
            row = await conn.fetchrow(f"SELECT * FROM {TABLE} WHERE module_id = $1", module)
            with pytest.raises(JudgementStoreError, match=f"module '{module}'.*tolerance_class"):
                from_row(dict(row))
        finally:
            await transaction.rollback()
    finally:
        await conn.close()


@pytest.mark.skipif(
    not (os.getenv("TIMESCALE_HOST") and os.getenv("TIMESCALE_PORT")),
    reason=(
        "takes migration 015 back (and 016 after it, the head) and up again through the "
        "migration runner, which reaches the database by TIMESCALE_HOST and TIMESCALE_PORT: set "
        "them as the skill says"
    ),
)
async def test_migration_015_up_and_down(records) -> None:
    from forge_hub.storage.migrations.run import run_alembic

    store = records.clock_judgements()
    # back past 015: 016 (FB-428, the record table's default quality) is the head above it
    await asyncio.to_thread(run_alembic, "downgrade", "timescale", 2)
    try:
        with pytest.raises(JudgementStoreError, match="not at migration 015"):
            await store.read()
        await records.reach()  # the records' store is not called unreachable for it
        assert records.describe()["state"] == "ready"
    finally:
        await asyncio.to_thread(run_alembic, "upgrade", "timescale")
    assert isinstance(await store.read(), list)
