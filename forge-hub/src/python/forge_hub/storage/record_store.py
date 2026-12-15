"""The hub's record store: the one door a record goes in by and comes back out by (FB-374).

Before this the running hub kept every record in memory. The TimescaleDB writer existed
and had only ever met a double, and it was written so that nothing could be learnt from
it: a failed write returned ``0``, a database that could not be opened became memory for
the life of the process, a failed read returned an empty list, the same record could be
stored twice, and of a record's times only one was kept.

What holds here:

* **A write is taken or it is not.** ``write_batch`` returns what became of every record
  (:class:`Stored`: newly stored, already held, or refused for a cause that will not
  change), or it raises :class:`StoreUnavailableError` and nothing of the batch counts as
  taken. Whoever sent the batch keeps it and sends it again (transport contract T-5, T-6).
* **Each record id is kept once** (T-5). The key is ``(record_id, time)``; a record that
  comes again is counted as already held, never stored twice.
* **What is read back is what was stored**: every field of the record and every kind of
  value. ``COLUMNS``, :func:`to_row` and :func:`from_row` are the one description of how a
  record lies in a row, used in both directions; a test changes each field of the record
  in turn and fails when the row does not change with it.
* **A read that fails says so.** An empty history means there is none.
* **No memory in place of a database.** A store that cannot be reached is unreachable,
  with its cause and since when, until it can be reached again.

:class:`MemoryRecordStore` keeps the same promises without a database, for the tests of
what stands on a store. It is never chosen because a database failed.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from functools import partial
from typing import TYPE_CHECKING, Any, Protocol, TypeVar
from urllib.parse import quote

from forge_core.clock import TimeQuality, utc_now
from forge_core.models.contextual_record import (
    ContextualRecord,
    QualityCode,
    RecordContext,
    RecordLineage,
    RecordSource,
    RecordTimestamp,
    RecordValue,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Mapping, Sequence
    from uuid import UUID

    from forge_core.clock import ClockJudgementStore

logger = logging.getLogger(__name__)

T = TypeVar("T")

#: The first migration at which the table can keep these promises: each record once, every
#: field of it, and since FB-420 why its time is not reliable when it is not.
MIGRATION = "014"
#: What the hub's status says beside its count of values stored as not reliable, until the
#: alert and the issue the owner required exist (2026-12-01, deferred on 2026-12-02).
ALERT_AND_ISSUE = (
    "not built: no alert is raised and no issue is kept for data stored as not reliable "
    "until the hub's alarm pipeline exists (FB-420)"
)
TABLE = "forge_ts.contextual_records"
UNIQUE_KEY = "uq_fts_cr_record_time"


class StoreUnavailableError(Exception):
    """The store took nothing and gave nothing: it cannot be reached, or is not fit to use.

    The message is the cause. A batch that met this is not taken: it is still its sender's
    to send again. ``stored`` names the records of the batch that were stored before the
    fault, if any were: they are held already when the batch comes again, so whatever is
    done once with a newly stored record is done with these now (FB-374).
    """

    def __init__(self, cause: str, *, stored: tuple[UUID, ...] = ()) -> None:
        super().__init__(cause)
        self.stored = stored


class RecordUnreadableError(Exception):
    """A stored row is not a record. The message names the row and why."""


class ReadRefusedError(ValueError):
    """What was asked for is not something a store can be asked. The message is the cause."""


class _TryAgainError(Exception):
    """The database gave up one statement for another's sake (a deadlock): not an outage."""


@dataclass(frozen=True)
class Refused:
    """A record the store will never take as it is, and why."""

    record_id: UUID
    cause: str


@dataclass(frozen=True)
class Stored:
    """What became of every record of one batch that the store took."""

    new: tuple[UUID, ...] = ()
    already_held: int = 0
    refused: tuple[Refused, ...] = ()


#: How far the time of a value read again may lie from the time of the record it repeats.
#: Two sessions judge one stamp by their own readings of the controller's clock, so the two
#: times differ by the noise of those readings, or by however far the clock was set while
#: Forge was not reading it. Two hours covers a clock set by an hour.
READ_AGAIN_WINDOW = timedelta(hours=2)


@dataclass
class FirstRecords:
    """What one session of a module has sent first for each tag (FB-419).

    A module that starts reports every tag once, as it stands, whether or not it changed:
    the one place a value is read again. So the first record of a tag in a session is
    compared with the last record the table holds for that tag, and is held already when
    the two say the same (``docs/decisions/one-observation-stored-once.md``). The first
    record is known by its id: a batch that is sent again brings the same record, and the
    answer it was given stands for the session.
    """

    #: For each tag, the id of the first record of that tag in the session.
    of_tag: dict[str, UUID] = field(default_factory=dict)
    #: The first records answered as held already. Sent again, they are held again.
    held: set[UUID] = field(default_factory=set)


class RecordStore(Protocol):
    """Where the hub keeps records and reads them from."""

    name: str

    async def open(self) -> None: ...

    async def close(self) -> None: ...

    async def write_batch(self, records: Sequence[ContextualRecord]) -> Stored: ...

    async def take(self, records: Sequence[ContextualRecord], firsts: FirstRecords) -> Stored: ...

    async def history(
        self,
        tag_path: str,
        start: datetime,
        end: datetime,
        *,
        limit: int,
        after: UUID | None = None,
    ) -> tuple[list[ContextualRecord], bool]: ...

    async def latest(self, tag_path: str) -> ContextualRecord | None: ...

    async def reach(self) -> None: ...

    def clock_judgements(self) -> ClockJudgementStore: ...

    def describe(self) -> dict[str, Any]: ...


# ---------------------------------------------------------------------------
# A value in a row
# ---------------------------------------------------------------------------


class ValueKind(StrEnum):
    """What a stored value is. The text beside it is read by this, never guessed.

    The text ``"42"`` and the number ``42`` are different values; so are ``true`` and
    ``"true"``. A value that is not a number (a failed sensor) is a float like any other.
    """

    NULL = "null"
    BOOL = "bool"
    INT = "int"
    FLOAT = "float"
    STR = "str"
    #: A text the database cannot keep as it is (it holds a NUL, as a controller's padded
    #: string does, or half a surrogate pair): kept escaped, and given back as it was.
    ESCAPED = "str-escaped"
    BYTES = "bytes"
    JSON = "json"


def keepable(text: str) -> bool:
    """True when a database text column can hold ``text`` as it is."""
    if "\x00" in text:
        return False
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _not_json(raw: Any) -> str | None:
    """Why ``raw`` would not come back from JSON as it went in, or None when it would.

    JSON has text keys only, and no tuple, set or date: ``{1: "a"}`` comes back as
    ``{"1": "a"}``. Such a value is refused, not changed.
    """
    waiting = [raw]
    while waiting:
        part = waiting.pop()
        if isinstance(part, dict):
            for key in part:
                if not isinstance(key, str):
                    return f"a key of type {type(key).__name__}"
            waiting.extend(part.values())
        elif isinstance(part, list):
            waiting.extend(part)
        elif part is not None and not isinstance(part, bool | int | float | str):
            return f"a part of type {type(part).__name__}"
    return None


def encode_value(raw: Any) -> tuple[str, str | None]:
    """A value as its kind and its text. Raises ValueError for one that has no text."""
    if raw is None:
        return ValueKind.NULL.value, None
    if isinstance(raw, bool):  # before int: True is an int
        return ValueKind.BOOL.value, "true" if raw else "false"
    if isinstance(raw, int):
        return ValueKind.INT.value, str(raw)
    if isinstance(raw, float):
        return ValueKind.FLOAT.value, repr(raw)
    if isinstance(raw, str):
        if keepable(raw):
            return ValueKind.STR.value, raw
        return ValueKind.ESCAPED.value, json.dumps(raw)
    if isinstance(raw, bytes | bytearray):
        return ValueKind.BYTES.value, base64.b64encode(bytes(raw)).decode("ascii")
    if isinstance(raw, dict | list):
        if (why := _not_json(raw)) is not None:
            msg = f"the value is not JSON: it holds {why}"
            raise ValueError(msg)
        try:
            return ValueKind.JSON.value, json.dumps(raw)
        except (TypeError, ValueError, RecursionError) as exc:
            msg = f"the value is not JSON: {exc}"
            raise ValueError(msg) from exc
    msg = f"a value of type {type(raw).__name__} has no stored form"
    raise ValueError(msg)


def decode_value(kind: str | None, text: str | None) -> Any:
    """The value a kind and a text stand for. Raises ValueError for a pair that is none."""
    try:
        which = ValueKind(kind)
    except ValueError:
        msg = f"unknown value kind {kind!r}"
        raise ValueError(msg) from None
    if which is ValueKind.NULL:
        return None
    if text is None:
        msg = f"a {which.value} value with no text"
        raise ValueError(msg)
    if which is ValueKind.BOOL:
        if text not in ("true", "false"):
            msg = f"{text!r} is not a boolean"
            raise ValueError(msg)
        return text == "true"
    if which is ValueKind.INT:
        return int(text)
    if which is ValueKind.FLOAT:
        return float(text)
    if which is ValueKind.STR:
        return text
    if which is ValueKind.ESCAPED:
        back = json.loads(text)
        if not isinstance(back, str):
            msg = "an escaped text that is not a text"
            raise ValueError(msg)
        return back
    if which is ValueKind.BYTES:
        return base64.b64decode(text.encode("ascii"), validate=True)
    return json.loads(text)


# ---------------------------------------------------------------------------
# A record in a row: one description, both directions
# ---------------------------------------------------------------------------

#: Every column a record is kept in, in the order of :func:`to_row`, with its type.
COLUMNS: tuple[tuple[str, str], ...] = (
    ("time", "timestamptz"),
    ("record_id", "uuid"),
    ("adapter_id", "text"),
    ("system", "text"),
    ("tag_path", "text"),
    ("connection_id", "text"),
    ("raw_kind", "text"),
    ("raw_value", "text"),
    ("engineering_units", "text"),
    ("quality", "text"),
    ("data_type", "text"),
    ("equipment_id", "text"),
    ("area", "text"),
    ("site", "text"),
    ("batch_id", "text"),
    ("lot_id", "text"),
    ("recipe_id", "text"),
    ("operating_mode", "text"),
    ("shift_id", "text"),
    ("operator_id", "text"),
    ("event_type", "text"),
    ("event_timestamp", "timestamptz"),
    ("work_order_id", "text"),
    ("context_extra", "text"),
    ("schema_ref", "text"),
    ("adapter_version", "text"),
    ("lineage_adapter_id", "text"),
    ("transformation_chain", "text"),
    ("server_time", "timestamptz"),
    ("ingestion_time", "timestamptz"),
    ("spoke_time", "timestamptz"),
    ("source_clock", "text"),
    ("source_time_as_sent", "timestamptz"),
    ("source_offset_seconds", "float8"),
    ("source_uncertainty_seconds", "float8"),
    ("time_synchronized", "bool"),
    ("time_clock_failure", "bool"),
    ("time_leap_seconds_known", "bool"),
    ("time_accuracy_class", "text"),
    ("time_doubt", "text"),
)
NAMES: tuple[str, ...] = tuple(name for name, _ in COLUMNS)
_TIME, _RECORD_ID, _TAG = NAMES.index("time"), NAMES.index("record_id"), NAMES.index("tag_path")
_KIND, _VALUE, _QUALITY = NAMES.index("raw_kind"), NAMES.index("raw_value"), NAMES.index("quality")
_RECEIVED, _SENT = NAMES.index("ingestion_time"), NAMES.index("spoke_time")
_AS_SENT = NAMES.index("source_time_as_sent")
_ADAPTER, _CLOCK = NAMES.index("adapter_id"), NAMES.index("source_clock")
_SYNCHRONIZED, _DOUBT = NAMES.index("time_synchronized"), NAMES.index("time_doubt")

#: The times a row can hold, with a day to spare at each end: the database keeps the last
#: moment of year 9999 as "infinity" and gives it back as no time at all.
EARLIEST = datetime(1, 1, 2, tzinfo=UTC)
LATEST = datetime(9999, 12, 30, tzinfo=UTC)


def _in_utc(moment: datetime) -> datetime | None:
    """``moment`` in UTC, or None when it is not a moment a row can hold."""
    if moment.tzinfo is None:
        return None
    try:
        utc = moment.astimezone(UTC)
    except (OverflowError, ValueError):
        return None
    return utc if EARLIEST < utc < LATEST else None


def _fit_for_a_row(row: tuple[Any, ...]) -> None:
    """Refuse, by the field's name, what the database would refuse or would change.

    Checked here, before any store is asked, so that the database and the memory store
    refuse the same records for the same cause.
    """
    for (name, kind), value in zip(COLUMNS, row, strict=True):
        if value is None:
            continue
        if kind == "text" and not keepable(value):
            msg = f"{name} holds a character the database cannot keep"
            raise ValueError(msg)
        if kind == "timestamptz" and _in_utc(value) is None:
            msg = f"{name} is not a time the database can keep: {value!r}"
            raise ValueError(msg)


def to_row(record: ContextualRecord) -> tuple[Any, ...]:
    """A record as its row, in the order of ``COLUMNS``. Raises ValueError for a record
    with a part that has no stored form."""
    stamp, value, context, lineage = (
        record.timestamp,
        record.value,
        record.context,
        record.lineage,
    )
    kind, text = encode_value(value.raw)
    try:
        extra = json.dumps(context.extra) if context.extra else None
    except (TypeError, ValueError) as exc:
        msg = f"the context's extra fields are not JSON: {exc}"
        raise ValueError(msg) from exc
    quality = stamp.time_quality
    row = (
        stamp.source_time,
        record.record_id,
        record.source.adapter_id,
        record.source.system,
        record.source.tag_path,
        record.source.connection_id,
        kind,
        text,
        value.engineering_units,
        value.quality.value,
        value.data_type,
        context.equipment_id,
        context.area,
        context.site,
        context.batch_id,
        context.lot_id,
        context.recipe_id,
        context.operating_mode,
        context.shift_id,
        context.operator_id,
        context.event_type,
        context.event_timestamp,
        context.work_order_id,
        extra,
        lineage.schema_ref,
        lineage.adapter_version,
        lineage.adapter_id,
        json.dumps(list(lineage.transformation_chain)),
        stamp.server_time,
        stamp.ingestion_time,
        stamp.spoke_time,
        stamp.source_clock,
        stamp.source_time_as_sent,
        stamp.source_offset_seconds,
        stamp.source_uncertainty_seconds,
        quality.synchronized if quality is not None else None,
        quality.clock_failure if quality is not None else None,
        quality.leap_seconds_known if quality is not None else None,
        quality.accuracy_class if quality is not None else None,
        quality.doubt.value if quality is not None and quality.doubt is not None else None,
    )
    _fit_for_a_row(row)
    return row


def asked(tag_path: str, start: datetime, end: datetime) -> tuple[datetime, datetime]:
    """What a read asks for, as a store can be asked it. Raises ReadRefusedError.

    The two ends come back in UTC. An end beyond what a row can hold is the last moment
    one can, so "until the year 9999" means until the end; no record lies beyond it.
    """
    if not keepable(tag_path):
        msg = "the tag path holds a character no stored tag path can"
        raise ReadRefusedError(msg)
    ends = []
    for name, moment, edge in (("start", start, EARLIEST), ("end", end, LATEST)):
        if moment.tzinfo is None:
            msg = f"{name} carries no time zone"
            raise ReadRefusedError(msg)
        ends.append(_in_utc(moment) or edge)
    return ends[0], ends[1]


def from_row(row: Mapping[str, Any]) -> ContextualRecord:
    """The record a row stands for. Raises RecordUnreadableError for a row that is none."""
    try:
        if row["ingestion_time"] is None:
            # a time is never invented: a row from before migration 013 has no receipt time
            msg = "it has no ingestion time (written before migration 013)"
            raise ValueError(msg)
        quality = None
        if row["time_accuracy_class"] is not None:
            if row["time_synchronized"] is False and row["time_doubt"] is None:
                # A reason is never invented. Migration 014 is not applied over such a row
                # and no writer since stores one, so this row was put there by something else.
                msg = (
                    "it is marked not reliable with no reason, which nothing at migration 014 "
                    "or later stores"
                )
                raise ValueError(msg)
            quality = TimeQuality(
                synchronized=row["time_synchronized"],
                clock_failure=row["time_clock_failure"],
                leap_seconds_known=row["time_leap_seconds_known"],
                accuracy_class=row["time_accuracy_class"],
                doubt=row["time_doubt"],
            )
        return ContextualRecord(
            record_id=row["record_id"],
            source=RecordSource(
                adapter_id=row["adapter_id"],
                system=row["system"],
                tag_path=row["tag_path"],
                connection_id=row["connection_id"],
            ),
            timestamp=RecordTimestamp(
                source_time=row["time"],
                server_time=row["server_time"],
                ingestion_time=row["ingestion_time"],
                spoke_time=row["spoke_time"],
                source_clock=row["source_clock"],
                source_uncertainty_seconds=row["source_uncertainty_seconds"],
                source_time_as_sent=row["source_time_as_sent"],
                source_offset_seconds=row["source_offset_seconds"],
                time_quality=quality,
            ),
            value=RecordValue(
                raw=decode_value(row["raw_kind"], row["raw_value"]),
                engineering_units=row["engineering_units"],
                quality=QualityCode(row["quality"]),
                data_type=row["data_type"],
            ),
            context=RecordContext(
                equipment_id=row["equipment_id"],
                area=row["area"],
                site=row["site"],
                batch_id=row["batch_id"],
                lot_id=row["lot_id"],
                recipe_id=row["recipe_id"],
                operating_mode=row["operating_mode"],
                shift_id=row["shift_id"],
                operator_id=row["operator_id"],
                event_type=row["event_type"],
                event_timestamp=row["event_timestamp"],
                work_order_id=row["work_order_id"],
                extra=json.loads(row["context_extra"]) if row["context_extra"] else {},
            ),
            lineage=RecordLineage(
                schema_ref=row["schema_ref"],
                adapter_id=row["lineage_adapter_id"],
                adapter_version=row["adapter_version"],
                transformation_chain=json.loads(row["transformation_chain"] or "[]"),
            ),
        )
    except Exception as exc:
        msg = f"stored record {row.get('record_id')} cannot be read: {exc}"
        raise RecordUnreadableError(msg) from exc


def _encoded(
    records: Sequence[ContextualRecord],
) -> tuple[list[tuple[Any, ...]], list[Refused]]:
    """The rows of the records that have one, and the records that have none."""
    rows: list[tuple[Any, ...]] = []
    refused: list[Refused] = []
    for record in records:
        try:
            rows.append(to_row(record))
        except ValueError as exc:
            refused.append(Refused(record.record_id, str(exc)))
    return rows, refused


# ---------------------------------------------------------------------------
# A value read again (FB-419)
# ---------------------------------------------------------------------------


def _says(
    clock: str | None, as_sent: datetime | None, time: datetime, kind: Any, value: Any, quality: Any
) -> tuple[Any, ...]:
    """What a record says: the source clock, the stamp (as the source sent it; Forge's own
    read time when it sent none), the value's kind and text, and the quality."""
    return (clock, as_sent if as_sent is not None else time, str(kind), value, str(quality))


def _said(row: Sequence[Any]) -> tuple[Any, ...]:
    """What a record says, as its row holds it."""
    return _says(row[_CLOCK], row[_AS_SENT], row[_TIME], row[_KIND], row[_VALUE], row[_QUALITY])


def _to_look_at(
    records: Sequence[ContextualRecord], firsts: FirstRecords
) -> tuple[list[tuple[Any, ...]], set[UUID]]:
    """Of ``records``, in the order they arrived: the rows of those that are the first of
    their tag in the session and have no answer yet, and the ids already answered as held.

    Only a record that has a row is looked at. One that has none goes on to the write, which
    refuses it by name."""
    look: list[tuple[Any, ...]] = []
    asked: set[UUID] = set()
    held: set[UUID] = set()
    for record in records:
        record_id, tag = record.record_id, record.source.tag_path
        if record_id in firsts.held:
            held.add(record_id)
        elif (
            tag is not None
            and record_id not in asked
            and firsts.of_tag.setdefault(tag, record_id) == record_id
        ):
            asked.add(record_id)
            try:
                look.append(to_row(record))
            except ValueError:
                continue
    return look, held


@dataclass(frozen=True)
class _Held:
    """One of a tag's newest records, as far as the look needs it."""

    arrived: tuple[Any, Any]  # the hub's receipt time, then the module's send time
    says: tuple[Any, ...]
    record_id: UUID


def _last_word(newest: Sequence[_Held]) -> _Held | None:
    """A tag's last record, from its newest records by arrival, newest first. None when
    that cannot be told: there is no record, or the two newest arrived at one moment and say
    different things. Then nothing is concluded, and the record is stored."""
    if not newest:
        return None
    if (
        len(newest) > 1
        and newest[0].arrived == newest[1].arrived
        and newest[0].says != newest[1].says
    ):
        return None
    return newest[0]


async def _take(store: Any, records: Sequence[ContextualRecord], firsts: FirstRecords) -> Stored:
    """What both stores do with the records of one session of a module (FB-419).

    The first record of a tag in the session is held already when it says what the store
    holds as that tag's last word, and so is such a record sent again. Everything else goes
    to ``write_batch``, the one way a store writes."""
    look, held = _to_look_at(records, firsts)
    for row, last in zip(look, await store._last_said(look), strict=True):
        # A record that is itself the tag's last word was stored and has come again: that
        # is the write's to answer, by its id and time, as it always was.
        if last is not None and last.says == _said(row) and last.record_id != row[_RECORD_ID]:
            firsts.held.add(row[_RECORD_ID])
            held.add(row[_RECORD_ID])
    kept = [record for record in records if record.record_id not in held]
    again = len(records) - len(kept)
    stored = await store.write_batch(kept)
    store._account.held_again(again)
    return Stored(stored.new, stored.already_held + again, stored.refused)


def _last_said_statement(count: int) -> str:
    """One read for ``count`` tags: for each, its two newest records by arrival among those
    within the window of the incoming record's time. Each tag's look is bounded by its own
    two times, so the database leaves out every chunk outside them: one range for a whole
    batch reads every chunk when one standing value is old (measured, FB-419)."""
    return " UNION ALL ".join(
        f"(SELECT {i} AS i, record_id, source_clock, source_time_as_sent, time, raw_kind, "
        f"raw_value, quality, ingestion_time, spoke_time FROM {TABLE} "
        f"WHERE tag_path = ${3 * i + 1}::text AND time >= ${3 * i + 2}::timestamptz "
        f"AND time <= ${3 * i + 3}::timestamptz "
        "ORDER BY ingestion_time DESC NULLS LAST, spoke_time DESC NULLS LAST LIMIT 2)"
        for i in range(count)
    )


#: The most tags one read asks about: three values each, far inside the driver's limit.
_LOOK_AT_ONCE = 1000


async def _fetch(statement: str, values: Sequence[Any], conn: Any) -> list[Any]:
    return await conn.fetch(statement, *values)


# ---------------------------------------------------------------------------
# What a store says about itself
# ---------------------------------------------------------------------------


class StoreState(StrEnum):
    CLOSED = "closed"
    READY = "ready"
    UNREACHABLE = "unreachable"


class _Account:
    """What a store has done and how it stands, for status, health and the API."""

    def __init__(self, name: str, now: Callable[[], datetime]) -> None:
        self.name = name
        self._now = now
        self.state = StoreState.CLOSED
        self.cause: str | None = None
        self.since: datetime | None = None
        self.stored = 0
        self.already_held = 0
        self.refused = 0
        self.failures = 0
        self.last_failure: str | None = None
        self.last_failure_at: datetime | None = None
        self.last_stored_at: datetime | None = None
        #: Records newly stored as not reliable since this hub started, by module, clock and
        #: reason (FB-420). Kept in memory: the lasting fact is the reason on each record. A
        #: curated copy of a marked record is a record too and is counted (FB-445).
        self.not_reliable: Counter[tuple[str, str | None, str]] = Counter()
        self.counting_since = now()
        #: Of the records held already, those that were a value read again at a module's
        #: start and never written (FB-419). The rest were held by their id and time.
        self.read_again = 0
        #: Called when the store answers after it could not, or first answers: the hub's clock
        #: judgements, kept in this store's database, are read or written then (FB-460).
        self.listeners: list[Callable[[], None]] = []

    def reached(self) -> None:
        if self.state is not StoreState.READY:
            self.state, self.cause, self.since = StoreState.READY, None, self._now()
            for listener in list(self.listeners):
                listener()

    def failed(self, cause: str) -> None:
        self.failures += 1
        self.last_failure, self.last_failure_at = cause, self._now()
        if self.state is not StoreState.UNREACHABLE:
            self.since = self.last_failure_at
        self.state, self.cause = StoreState.UNREACHABLE, cause

    def took(self, stored: Stored, rows: Sequence[tuple[Any, ...]] = ()) -> None:
        """Account for a batch; ``rows`` are the rows it was written from, so that what was
        newly stored as not reliable is counted once, by its reason."""
        self.stored += len(stored.new)
        self.already_held += stored.already_held
        self.refused += len(stored.refused)
        if stored.new:
            self.last_stored_at = self._now()
        doubted = [row for row in rows if row[_SYNCHRONIZED] is False]
        if doubted:  # none in normal running: one look at each row, and nothing more
            # as many times as it was newly stored: a record that is in the batch twice is
            # stored once and counted once (found on a real database, FB-420)
            new = Counter(stored.new)
            for row in doubted:
                if new[row[_RECORD_ID]] > 0:
                    new[row[_RECORD_ID]] -= 1
                    self.not_reliable[row[_ADAPTER], row[_CLOCK], row[_DOUBT]] += 1

    def held_again(self, count: int) -> None:
        """``count`` records were values read again: held already, and never written."""
        self.already_held += count
        self.read_again += count

    def describe(self) -> dict[str, Any]:
        def text(at: datetime | None) -> str | None:
            return at.isoformat() if at is not None else None

        return {
            "name": self.name,
            "state": self.state.value,
            "cause": self.cause,
            "since": text(self.since),
            "stored": self.stored,
            "already_held": self.already_held,
            "read_again": self.read_again,
            "refused": self.refused,
            "failures": self.failures,
            "last_failure": self.last_failure,
            "last_failure_at": text(self.last_failure_at),
            "last_stored_at": text(self.last_stored_at),
            "not_reliable": {
                "since": text(self.counting_since),
                "stored": sum(self.not_reliable.values()),
                "by": [
                    {"adapter_id": adapter, "source_clock": clock, "reason": reason, "count": n}
                    for (adapter, clock, reason), n in sorted(
                        self.not_reliable.items(),
                        key=lambda one: (one[0][0], one[0][1] or "", one[0][2]),
                    )
                ],
                "alert_and_issue": ALERT_AND_ISSUE,
            },
        }


# ---------------------------------------------------------------------------
# TimescaleDB
# ---------------------------------------------------------------------------

_INSERT = (
    f"INSERT INTO {TABLE} ({', '.join(NAMES)}) "
    "SELECT * FROM unnest("
    + ", ".join(f"${n}::{kind}[]" for n, (_, kind) in enumerate(COLUMNS, start=1))
    + ") ON CONFLICT (record_id, time) DO NOTHING RETURNING record_id"
)
_SELECT = f"SELECT {', '.join(NAMES)} FROM {TABLE} "
_ORDER = "ORDER BY time ASC, record_id ASC LIMIT $4"
_HISTORY = _SELECT + "WHERE tag_path = $1 AND time >= $2 AND time < $3 " + _ORDER
#: The same, going on from the record a reader stopped at: its time and its id.
_HISTORY_AFTER = (
    _SELECT + "WHERE tag_path = $1 AND time < $3 "
    "AND (time > $2 OR (time = $2 AND record_id > $5)) " + _ORDER
)
_LATEST = _SELECT + "WHERE tag_path = $1 ORDER BY time DESC, record_id DESC LIMIT 1"
_FIT = (
    "SELECT to_regclass($1) IS NOT NULL AS keyed, EXISTS ("
    "SELECT 1 FROM information_schema.columns WHERE table_schema = 'forge_ts' "
    "AND table_name = 'contextual_records' AND column_name = 'time_doubt') AS shaped"
)


def _state(error: BaseException) -> str:
    state = getattr(error, "sqlstate", None)
    return state if isinstance(state, str) else ""


def _is_the_records_fault(error: BaseException) -> bool:
    """True when the database refused the data itself (SQLSTATE classes 22 and 23).

    Anything else, known or not, is the store's fault: the batch stays with its sender.
    """
    return _state(error)[:2] in ("22", "23")


_ADDRESS = re.compile(r"://[^/@\s]*@")


class TimescaleRecordStore:
    """Records in ``forge_ts.contextual_records``, over one pool of its own.

    The pool is opened on the running loop, by ``open`` or by the first use, and a failed
    attempt is tried again no sooner than ``retry_seconds`` later: whoever asks in between
    is told the cause at once. Nothing here waits without a limit: a write or a read is
    answered within ``answer_seconds``, which is shorter than a module's deadline for its
    hub, so the hub answers "not stored" before the module stops listening; the check that
    health makes is answered within ``check_seconds``, which is shorter than health's own.

    ``secrets`` are never shown: a cause is what a fault said, with them taken out.
    """

    name = "timescaledb"

    def __init__(
        self,
        dsn: str,
        *,
        min_size: int = 1,
        max_size: int = 10,
        connect_seconds: float = 5.0,
        command_seconds: float = 5.0,
        answer_seconds: float = 6.0,
        check_seconds: float = 2.0,
        retry_seconds: float = 2.0,
        secrets: Sequence[str] = (),
        connect: Callable[..., Any] | None = None,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] = utc_now,
    ) -> None:
        self._dsn = dsn
        self._sizes = (min_size, max_size)
        self._connect_seconds = connect_seconds
        self._command_seconds = command_seconds
        self._answer_seconds = answer_seconds
        self._check_seconds = check_seconds
        self._retry_seconds = retry_seconds
        self._secrets = tuple(
            form for secret in secrets if secret for form in (secret, quote(secret, safe=""))
        )
        self._connect = connect
        self._clock = clock
        self._pool: Any | None = None
        self._lock = asyncio.Lock()
        self._next_try = 0.0
        self._account = _Account(self.name, now)

    def _said(self, error: BaseException) -> str:
        """What a fault said, without an address's credentials or a secret in it."""
        text = f"{type(error).__name__}: {error}".strip().rstrip(":")
        if isinstance(error, TimeoutError) and not str(error):
            text = "the database did not answer in time"
        for secret in self._secrets:
            text = text.replace(secret, "***")
        return _ADDRESS.sub("://***@", text)

    # -- the pool ------------------------------------------------------------

    async def open(self) -> None:
        """Try the database once, so that the first state shown is a true one."""
        try:
            await self._within(self._answer_seconds, "the opening", self._ready())
        except StoreUnavailableError as exc:
            logger.error("The record store cannot be reached: %s", exc)

    async def close(self) -> None:
        pool, self._pool = self._pool, None
        self._account.state = StoreState.CLOSED
        if pool is not None:
            try:
                await asyncio.wait_for(pool.close(), timeout=self._command_seconds)
            except Exception:
                pool.terminate()

    async def _within(self, seconds: float, what: str, work: Awaitable[T]) -> T:
        """``work``, or StoreUnavailableError when it has no answer within ``seconds``."""
        try:
            async with asyncio.timeout(seconds):
                return await work
        except TimeoutError as exc:
            cause = f"{what} had no answer from the database within {seconds:g} s"
            self._account.failed(cause)
            raise StoreUnavailableError(cause) from exc

    async def _ready(self) -> Any:
        if self._pool is not None:
            return self._pool
        async with self._lock:
            if self._pool is not None:
                return self._pool
            if self._clock() < self._next_try:
                raise StoreUnavailableError(self._account.cause or "not opened yet")
            opened: list[Any] = []
            try:
                pool = await self._open_pool(opened)
                await self._fit(pool)
            except BaseException as exc:
                # Whatever was opened is closed again, also when whoever asked stopped
                # waiting: a database that stalls must not leave a pool behind each time.
                for one in opened:
                    one.terminate()
                self._next_try = self._clock() + self._retry_seconds
                if not isinstance(exc, Exception):
                    self._account.failed("the database did not answer while the store was opened")
                    raise
                cause = str(exc) if isinstance(exc, StoreUnavailableError) else self._said(exc)
                self._account.failed(cause)
                raise StoreUnavailableError(cause) from exc
            self._pool = pool
            self._account.reached()
            logger.info("The record store is ready (%s)", self.name)
            return pool

    async def _open_pool(self, opened: list[Any]) -> Any:
        connect = self._connect
        if connect is None:
            import asyncpg

            connect = asyncpg.create_pool
        low, high = self._sizes
        making = connect(
            dsn=self._dsn,
            min_size=low,
            max_size=high,
            timeout=self._connect_seconds,
            command_timeout=self._command_seconds,
        )
        if hasattr(making, "terminate"):  # a pool not yet open: closable if the wait is cut
            opened.append(making)
        pool = await making
        if pool is not making:
            opened.append(pool)
        return pool

    async def _fit(self, pool: Any) -> None:
        """The table can keep each id once and every field: it is at migration 014."""
        async with pool.acquire(timeout=self._connect_seconds) as conn:
            row = await conn.fetchrow(_FIT, f"forge_ts.{UNIQUE_KEY}")
        if not (row["keyed"] and row["shaped"]):
            msg = (
                f"{TABLE} is not at migration {MIGRATION} (it cannot keep each record once "
                "or every field of one): run the migrations"
            )
            raise StoreUnavailableError(msg)

    async def _run(
        self, what: str, work: Callable[[Any], Awaitable[T]], *, within: float | None = None
    ) -> T:
        """``work`` on a connection, within a limit. A fault of the store's is
        StoreUnavailableError; a fault of the data's (classes 22 and 23) comes out as it is."""

        async def on_a_connection() -> T:
            pool = await self._ready()
            async with pool.acquire(timeout=self._connect_seconds) as conn:
                return await work(conn)

        seconds = self._answer_seconds if within is None else within
        try:
            result = await self._within(seconds, what, on_a_connection())
        except StoreUnavailableError:
            raise
        except Exception as exc:
            if _is_the_records_fault(exc):
                raise
            if _state(exc)[:2] == "40":  # a deadlock or a failed serialisation: not an outage
                raise _TryAgainError(self._said(exc)) from exc
            cause = f"{what} failed: {self._said(exc)}"
            self._account.failed(cause)
            raise StoreUnavailableError(cause) from exc
        self._account.reached()
        return result

    # -- writing -------------------------------------------------------------

    async def write_batch(self, records: Sequence[ContextualRecord]) -> Stored:
        rows, refused = _encoded(records)
        # One order for every writer: two batches that hold the same records then take
        # the table's locks in the same order, and neither waits on the other for ever.
        rows.sort(key=lambda row: (row[1].int, row[0]))
        new: list[UUID] = []
        if rows:
            try:
                new = await self._insert_all(rows)
            except StoreUnavailableError:
                raise
            except Exception:
                # The database refused something in the batch, and a batch is all or
                # nothing. Each record alone, so that one bad record costs only itself.
                for row in rows:
                    try:
                        new += await self._insert_all([row])
                    except StoreUnavailableError as exc:
                        # some of the batch is stored: the batch is not taken, and it says which
                        self._account.took(Stored(new=tuple(new)), rows)
                        raise StoreUnavailableError(str(exc), stored=tuple(new)) from exc
                    except Exception as exc:
                        refused.append(
                            Refused(row[1], f"the database refused it: {self._said(exc)}")
                        )
        refused_by_database = len(refused) - (len(records) - len(rows))
        stored = Stored(
            new=tuple(new),
            already_held=len(rows) - len(new) - refused_by_database,
            refused=tuple(refused),
        )
        self._account.took(stored, rows)
        for one in stored.refused:
            logger.error("Record %s refused by the record store: %s", one.record_id, one.cause)
        return stored

    async def take(self, records: Sequence[ContextualRecord], firsts: FirstRecords) -> Stored:
        """Store the records of one session of a module, in the order they arrived: a value
        the module reads again at a start is held already (:class:`FirstRecords`, FB-419)."""
        return await _take(self, records, firsts)

    async def _last_said(self, rows: Sequence[tuple[Any, ...]]) -> list[_Held | None]:
        """For each row, what the table holds as its tag's last word, or None."""
        answers: list[_Held | None] = []
        for start in range(0, len(rows), _LOOK_AT_ONCE):
            part = rows[start : start + _LOOK_AT_ONCE]
            asked: list[Any] = []
            for row in part:
                asked += [row[_TAG], row[_TIME] - READ_AGAIN_WINDOW, row[_TIME] + READ_AGAIN_WINDOW]
            statement = _last_said_statement(len(part))
            try:
                found = await self._read(partial(_fetch, statement, asked))
            except ReadRefusedError as exc:
                # Only a row the table can hold is asked about, so the database refusing the
                # question is a fault of this store. The batch is not taken, and says why.
                cause = f"what each tag said last could not be read: {exc}"
                self._account.failed(cause)
                raise StoreUnavailableError(cause) from exc
            newest: dict[int, list[_Held]] = {}
            for one in found:
                says = _says(
                    one["source_clock"],
                    one["source_time_as_sent"],
                    one["time"],
                    one["raw_kind"],
                    one["raw_value"],
                    one["quality"],
                )
                newest.setdefault(one["i"], []).append(
                    _Held((one["ingestion_time"], one["spoke_time"]), says, one["record_id"])
                )
            answers += [_last_word(newest.get(i, ())) for i in range(len(part))]
        return answers

    async def _insert_all(self, rows: Sequence[tuple[Any, ...]]) -> list[UUID]:
        """One statement for ``rows``, once more when the database gave it up for another."""
        try:
            return await self._run("the write", lambda conn: self._insert(conn, rows))
        except _TryAgainError:
            try:
                return await self._run("the write", lambda conn: self._insert(conn, rows))
            except _TryAgainError as exc:
                cause = f"the write was given up twice for another writer: {exc}"
                self._account.failed(cause)
                raise StoreUnavailableError(cause) from exc

    @staticmethod
    async def _insert(conn: Any, rows: Sequence[tuple[Any, ...]]) -> list[UUID]:
        columns = [list(column) for column in zip(*rows, strict=True)]
        return [row["record_id"] for row in await conn.fetch(_INSERT, *columns)]

    # -- reading -------------------------------------------------------------

    async def _read(self, work: Callable[[Any], Awaitable[T]]) -> T:
        try:
            return await self._run("the read", work)
        except StoreUnavailableError:
            raise
        except _TryAgainError as exc:
            raise StoreUnavailableError(f"the read was given up: {exc}") from exc
        except Exception as exc:  # the database refused what was asked (class 22)
            msg = f"the database refused the read: {self._said(exc)}"
            raise ReadRefusedError(msg) from exc

    async def history(
        self,
        tag_path: str,
        start: datetime,
        end: datetime,
        *,
        limit: int,
        after: UUID | None = None,
    ) -> tuple[list[ContextualRecord], bool]:
        """A tag's records from ``start`` up to ``end``, oldest first, at most ``limit``.

        The second value says whether there were more: a history cut short says so. To go
        on, ask again with ``start`` the last record's time and ``after`` its id: records
        are in the order of their time and then their id, so none is given twice and none
        is passed over, however many share one time.
        """
        since, until = asked(tag_path, start, end)
        if after is None:
            rows = await self._read(
                lambda conn: conn.fetch(_HISTORY, tag_path, since, until, limit + 1)
            )
        else:
            rows = await self._read(
                lambda conn: conn.fetch(_HISTORY_AFTER, tag_path, since, until, limit + 1, after)
            )
        return [from_row(row) for row in rows[:limit]], len(rows) > limit

    async def latest(self, tag_path: str) -> ContextualRecord | None:
        asked(tag_path, EARLIEST, LATEST)
        row = await self._read(lambda conn: conn.fetchrow(_LATEST, tag_path))
        return from_row(row) if row is not None else None

    async def reach(self) -> None:
        """Ask the database one thing, so that the state shown is the state now."""
        try:
            await self._run(
                "the check", lambda conn: conn.fetchval("SELECT 1"), within=self._check_seconds
            )
        except _TryAgainError as exc:
            raise StoreUnavailableError(f"the check was given up: {exc}") from exc

    def clock_judgements(self) -> ClockJudgementStore:
        """The hub's clock judgements in this database, over this store's connections and time
        limits (FB-460, ``forge_ts.clock_judgements``)."""
        from forge_hub.storage.clock_judgements import DatabaseClockJudgements

        return DatabaseClockJudgements(self, self._account._now)

    def describe(self) -> dict[str, Any]:
        return self._account.describe()


# ---------------------------------------------------------------------------
# Memory, with the same promises
# ---------------------------------------------------------------------------


class MemoryRecordStore:
    """The store's promises without a database, for tests of what stands on a store.

    A record goes in as its row and comes out of its row, so the path a record takes is
    the database's, and what the database would refuse is refused before either store is
    asked. ``unavailable`` set to a cause makes every call fail as a database that cannot
    be reached does.
    """

    name = "memory"

    def __init__(self, *, now: Callable[[], datetime] = utc_now) -> None:
        self._rows: dict[tuple[UUID, datetime], tuple[Any, ...]] = {}
        #: The hub's clock judgements, a row per module as the database keeps them (FB-460).
        self.judgement_rows: dict[str, tuple[Any, ...]] = {}
        self._account = _Account(self.name, now)
        self.unavailable: str | None = None

    def another_connection(self) -> MemoryRecordStore:
        """The same records and kept judgements, as a hub process started after this one would
        reach them: its own state, its own listeners and its own ``unavailable``."""
        other = MemoryRecordStore(now=self._account._now)
        other._rows, other.judgement_rows = self._rows, self.judgement_rows
        return other

    def clock_judgements(self) -> ClockJudgementStore:
        """The hub's clock judgements beside these records, kept as the database keeps them."""
        from forge_hub.storage.clock_judgements import MemoryStoreClockJudgements

        return MemoryStoreClockJudgements(self, self._account._now)

    async def open(self) -> None:
        self._account.reached()

    async def close(self) -> None:
        self._account.state = StoreState.CLOSED

    def _reach(self) -> None:
        if self.unavailable is not None:
            self._account.failed(self.unavailable)
            raise StoreUnavailableError(self.unavailable)
        self._account.reached()

    async def write_batch(self, records: Sequence[ContextualRecord]) -> Stored:
        self._reach()
        rows, refused = _encoded(records)
        new: list[UUID] = []
        for row in rows:
            key = (row[1], _in_utc(row[0]))
            if key not in self._rows:
                self._rows[key] = row  # type: ignore[index]
                new.append(row[1])
        stored = Stored(tuple(new), len(rows) - len(new), tuple(refused))
        self._account.took(stored, rows)
        return stored

    async def take(self, records: Sequence[ContextualRecord], firsts: FirstRecords) -> Stored:
        """As the database store takes them (FB-419)."""
        self._reach()
        return await _take(self, records, firsts)

    async def _last_said(self, rows: Sequence[tuple[Any, ...]]) -> list[_Held | None]:
        """For each row, what the store holds as its tag's last word: of the tag's rows
        within the window of the row's time, the one that arrived last, as the database
        orders them (the hub's receipt, then the module's send time, a missing one last)."""
        answers: list[_Held | None] = []
        for row in rows:
            at = _in_utc(row[_TIME])
            near = sorted(
                (
                    held
                    for held in self._rows.values()
                    if held[_TAG] == row[_TAG]
                    and abs(_in_utc(held[_TIME]) - at) <= READ_AGAIN_WINDOW
                ),
                key=lambda held: (
                    held[_RECEIVED] is not None,
                    held[_RECEIVED] or EARLIEST,
                    held[_SENT] is not None,
                    held[_SENT] or EARLIEST,
                ),
                reverse=True,
            )
            answers.append(
                _last_word(
                    [
                        _Held((held[_RECEIVED], held[_SENT]), _said(held), held[_RECORD_ID])
                        for held in near[:2]
                    ]
                )
            )
        return answers

    def _of(self, tag_path: str) -> list[tuple[Any, ...]]:
        index = NAMES.index("tag_path")
        return sorted(
            (row for row in self._rows.values() if row[index] == tag_path),
            key=lambda row: (row[0], row[1].int),
        )

    async def history(
        self,
        tag_path: str,
        start: datetime,
        end: datetime,
        *,
        limit: int,
        after: UUID | None = None,
    ) -> tuple[list[ContextualRecord], bool]:
        since, until = asked(tag_path, start, end)
        self._reach()
        rows = [
            row
            for row in self._of(tag_path)
            if row[0] < until
            and (
                row[0] >= since
                if after is None
                else row[0] > since or (row[0] == since and row[1].int > after.int)
            )
        ]
        return [from_row(dict(zip(NAMES, row, strict=True))) for row in rows[:limit]], (
            len(rows) > limit
        )

    async def latest(self, tag_path: str) -> ContextualRecord | None:
        asked(tag_path, EARLIEST, LATEST)
        self._reach()
        rows = self._of(tag_path)
        return from_row(dict(zip(NAMES, rows[-1], strict=True))) if rows else None

    async def reach(self) -> None:
        self._reach()

    @property
    def arrivals(self) -> list[ContextualRecord]:
        """Everything held, in the order each record first arrived."""
        return [from_row(dict(zip(NAMES, row, strict=True))) for row in self._rows.values()]

    @property
    def records(self) -> list[ContextualRecord]:
        """Everything held, oldest first."""
        rows = sorted(self._rows.values(), key=lambda row: (row[0], row[1].int))
        return [from_row(dict(zip(NAMES, row, strict=True))) for row in rows]

    def describe(self) -> dict[str, Any]:
        return self._account.describe()
