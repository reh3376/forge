"""Where the hub keeps its judgement of each module's clock: the record store's database (FB-460).

The hub's gate on each module's clock (one-clock record P-5, FB-093's hub half) lived in its
process's memory. A hub that started again had no gate for a module, and took up its records
before its own probes refused it once more: measured on 2026-12-06, 35 records stored from a
clock 12 ms off in a class that allows 10, and a clock that cannot be read cleared at its
first Register with no good probe at all. A-25 HS-6: nothing that must outlive a hub's process
lives only in its memory. Row 16 of that record: the refusal stands until three good probes.

So the judgements are kept in ``forge_ts.clock_judgements`` (migration 015), one row per module:
the fields of :class:`~forge_core.clock.ClockJudgement` and when the row was written. The state
is held to its closed set by the database too. The shipped hub's one durable store is its record
store's database, so the rows are read and written over the record store's own connections and
within its own time limits: no setting of their own, and no pool without a limit (FB-509). The
hub writes in the background, never while a request waits, and each round of changes is one
statement in one transaction: all kept, or none.

:func:`to_row` and :func:`from_row` are the one description of a judgement in a row, used by the
database and by memory alike. A row that is not in form is refused by its module and cause: the
hub then has not read its judgements, says why on its status and health, and takes no record of
any module until the row is put right. Nothing the hub writes can be such a row (the table's
checks and the type's coercion are the same rules); one that is there was put there otherwise.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

from forge_core.clock import CLOCK_STATES, ClockJudgement, JudgementStoreError

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from datetime import datetime

    from forge_hub.storage.record_store import MemoryRecordStore, TimescaleRecordStore

#: The table, and the first migration at which it is there.
TABLE = "forge_ts.clock_judgements"
MIGRATION = "015"
#: Every column of a row, in the order of :func:`to_row`.
COLUMNS: tuple[str, ...] = ("module_id", "state", "cause", "tolerance_class", "since", "written_at")
#: The columns that are the judgement; ``written_at`` is when the row was written.
JUDGED = COLUMNS[:5]
#: The states the table's check holds a row to: those of the gate, in its order.
STATES = CLOCK_STATES


def to_row(judgement: ClockJudgement, written_at: datetime) -> tuple[Any, ...]:
    """A judgement as its row, in the order of ``COLUMNS``."""
    return (
        judgement.module_id,
        judgement.state,
        judgement.cause,
        judgement.tolerance_class,
        judgement.since,
        written_at,
    )


def from_row(row: Mapping[str, Any]) -> ClockJudgement:
    """The judgement a row stands for, coerced once and strictly. Raises JudgementStoreError,
    naming the module, for a row that is not one."""
    try:
        return ClockJudgement.model_validate({name: row[name] for name in JUDGED})
    except (ValidationError, KeyError) as exc:
        module = row.get("module_id")
        msg = (
            f"the kept clock judgement of module {module!r} in {TABLE} cannot be read, and the "
            f"hub reads none until it can: {_first_problem(exc)}"
        )
        raise JudgementStoreError(msg) from exc


def _first_problem(error: Exception) -> str:
    if isinstance(error, ValidationError):
        first = error.errors()[0]
        where = ".".join(str(part) for part in first["loc"])
        return f"{where}: {first['msg']}"
    return f"the column {error} is missing"


_SELECT = f"SELECT {', '.join(COLUMNS)} FROM {TABLE} ORDER BY module_id"
#: Writing a judgement already kept changes nothing, ``written_at`` included.
_UPSERT = (
    f"INSERT INTO {TABLE} ({', '.join(COLUMNS)}) VALUES ($1, $2, $3, $4, $5, $6) "
    "ON CONFLICT (module_id) DO UPDATE SET "
    + ", ".join(f"{name} = EXCLUDED.{name}" for name in COLUMNS[1:])
    + f" WHERE ({', '.join(f'clock_judgements.{name}' for name in JUDGED[1:])}) "
    f"IS DISTINCT FROM ({', '.join(f'EXCLUDED.{name}' for name in JUDGED[1:])})"
)


class DatabaseClockJudgements:
    """The judgements in the record store's database, over its connections and time limits."""

    name = "timescaledb"

    def __init__(self, store: TimescaleRecordStore, now: Callable[[], datetime]) -> None:
        self._store = store
        self._now = now
        self._listener: Callable[[], None] | None = None

    async def read(self) -> list[ClockJudgement]:
        async def rows_or_none(conn: Any) -> list[Any] | None:
            # asked first, so that a table not there is said as such and is not the record
            # store's outage: its records can be kept all the same
            if not await conn.fetchval("SELECT to_regclass($1) IS NOT NULL", TABLE):
                return None
            return list(await conn.fetch(_SELECT))

        rows = await self._ask("the read of the kept clock judgements", rows_or_none)
        if rows is None:
            msg = (
                f"{TABLE} is not in the database: it is not at migration {MIGRATION}; run the "
                "migrations"
            )
            raise JudgementStoreError(msg)
        return [from_row(dict(row)) for row in rows]

    async def write(self, judgements: Sequence[ClockJudgement]) -> None:
        """One round, in one transaction within one bounded call: all kept, or none."""
        at = self._now()
        rows = [to_row(judgement, at) for judgement in judgements]

        async def all_or_none(conn: Any) -> None:
            async with conn.transaction():
                await conn.executemany(_UPSERT, rows)

        modules = ", ".join(judgement.module_id for judgement in judgements)
        await self._ask(f"the write of the clock judgements of {modules}", all_or_none)

    async def _ask(self, what: str, work: Callable[[Any], Any]) -> Any:
        from forge_hub.storage.record_store import StoreUnavailableError

        try:
            return await self._store._run(what, work)
        except StoreUnavailableError as exc:
            raise JudgementStoreError(str(exc)) from exc
        except Exception as exc:  # the database refused it (classes 22, 23, 40): it says why
            msg = f"the database refused {what}: {self._store._said(exc)}"
            raise JudgementStoreError(msg) from exc

    def on_answering(self, listener: Callable[[], None] | None) -> None:
        _listen(self._store._account, self, listener)


class MemoryStoreClockJudgements:
    """The judgements beside a :class:`MemoryRecordStore`'s records, as the database keeps
    them: a row of :func:`to_row`, read back through :func:`from_row`, and no answer while the
    store gives none (its ``unavailable``)."""

    name = "memory"

    def __init__(self, store: MemoryRecordStore, now: Callable[[], datetime]) -> None:
        self._store = store
        self._now = now
        self._listener: Callable[[], None] | None = None

    def _reach(self) -> None:
        from forge_hub.storage.record_store import StoreUnavailableError

        try:
            self._store._reach()
        except StoreUnavailableError as exc:
            raise JudgementStoreError(str(exc)) from exc

    async def read(self) -> list[ClockJudgement]:
        self._reach()
        rows = self._store.judgement_rows
        return [from_row(dict(zip(COLUMNS, rows[module], strict=True))) for module in sorted(rows)]

    async def write(self, judgements: Sequence[ClockJudgement]) -> None:
        """One round: all kept, or none (the store is asked before anything changes)."""
        self._reach()
        at = self._now()
        for judgement in judgements:
            row = to_row(judgement, at)
            held = self._store.judgement_rows.get(judgement.module_id)
            if held is None or held[: len(JUDGED)] != row[: len(JUDGED)]:
                self._store.judgement_rows[judgement.module_id] = row

    def on_answering(self, listener: Callable[[], None] | None) -> None:
        _listen(self._store._account, self, listener)


def _listen(account: Any, owner: Any, listener: Callable[[], None] | None) -> None:
    """Set the one listener of ``owner`` on the record store's account, or clear it."""
    if owner._listener is not None and owner._listener in account.listeners:
        account.listeners.remove(owner._listener)
    owner._listener = listener
    if listener is not None:
        account.listeners.append(listener)
