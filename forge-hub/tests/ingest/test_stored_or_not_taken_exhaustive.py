"""Exhaustive: what the hub's pipeline answers as taken is in its store, once (FB-374).

The promise, in four statements:

1. A batch the pipeline answers is stored: each record of it is newly stored or was held
   already. A batch it could not store is never answered: it raises, and the sender keeps it,
   whether the store kept none of it or part of it.
2. The store holds each record once, however often it is sent.
3. A record is handed to curation once, when it is first stored, and never when it comes again.
4. When the store can be reached again and the sender has sent what it kept, the store holds
   every record that was built, each once, in the order of the times read.

Every sequence of ``DEPTH`` steps is played against the real ``IngestPipeline`` on a store
that keeps the database's promises, and on one that stores part of a batch before it fails
and says which part: the promise is checked after every step. Five pipelines and stores that
break it must each be caught. The check found the fifth in the pipeline as it was first
written: a record stored just before a store failed was held already when its batch came
again, and so was never handed to curation.

The steps: ``send`` (the module reads one more value and sends the oldest two of what it
holds), ``again`` (an answer was lost on the way: it sends once more what the hub took last),
``down`` and ``up`` (the store cannot be reached, and can).
"""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from itertools import product
from typing import Any

import pytest

from forge_core.models.contextual_record import (
    ContextualRecord,
    QualityCode,
    RecordLineage,
    RecordSource,
    RecordTimestamp,
    RecordValue,
)
from forge_hub.ingest.pipeline import IngestPipeline
from forge_hub.storage.record_store import (
    MemoryRecordStore,
    Stored,
    StoreUnavailableError,
    to_row,
)

STEPS = ("send", "again", "down", "up")
DEPTH = int(os.getenv("FORGE_RECORD_STORE_DEPTH", "6"))
BATCH = 2
T0 = datetime(2026, 11, 30, 12, 0, 0, tzinfo=UTC)
TAG = "a/tag"


def record(n: int) -> ContextualRecord:
    return ContextualRecord(
        source=RecordSource(adapter_id="forge-ot", system="sample", tag_path=TAG),
        timestamp=RecordTimestamp(source_time=T0 + timedelta(seconds=n)),
        value=RecordValue(raw=n, data_type="int32", quality=QualityCode.GOOD),
        lineage=RecordLineage(
            schema_ref="forge://schemas/ot/v1", adapter_id="forge-ot", adapter_version="1"
        ),
    )


class Curation:
    def __init__(self) -> None:
        self.handed: list[Any] = []

    async def on_ingested(self, _source: str, batch: list[ContextualRecord]) -> tuple[dict, list]:
        self.handed += [one.record_id for one in batch]
        return {}, []


class HalfStore(MemoryRecordStore):
    """Stores the first record of a batch and then fails, and says which it stored.

    A store may fail part of the way through a batch. It then says what it kept, because
    that is held already when the batch comes again.
    """

    says_what_it_kept = True

    async def write_batch(self, records: Any) -> Stored:
        if self.unavailable is None or not records:
            return await super().write_batch(records)
        cause, self.unavailable = self.unavailable, None
        kept = await super().write_batch(list(records)[:1])
        self.unavailable = cause
        self._reach_failed(cause)
        raise StoreUnavailableError(cause, stored=kept.new if self.says_what_it_kept else ())

    def _reach_failed(self, cause: str) -> None:
        self._account.failed(cause)


def broken_promise(
    store: MemoryRecordStore, curation: Curation, built: list[Any], taken: list[Any]
) -> str | None:
    held = [one.record_id for one in store.arrivals]
    if len(held) != len(set(held)):
        return f"the store holds a record twice ({len(held)} rows, {len(set(held))} records)"
    if not set(taken) <= set(held):
        return f"{len(set(taken) - set(held))} records were answered as taken and are not stored"
    if not set(held) <= set(built):
        return "the store holds a record nobody built"
    if sorted(curation.handed, key=str) != sorted(held, key=str):
        return (
            f"curation was handed {len(curation.handed)} records for the {len(held)} stored: "
            "each is handed over once, when it is first stored"
        )
    return None


async def play(
    sequence: tuple[str, ...],
    pipeline_type: type[IngestPipeline] = IngestPipeline,
    store_type: type[MemoryRecordStore] = MemoryRecordStore,
) -> str | None:
    """One sequence against the real pipeline. Returns what broke the promise, or None."""
    store, curation = store_type(), Curation()
    pipeline = pipeline_type(fallback_sink=store, curation=curation)
    built: list[ContextualRecord] = []
    waiting: list[ContextualRecord] = []
    taken: list[ContextualRecord] = []

    async def send(batch: list[ContextualRecord]) -> str | None:
        """What a module's link does with the hub's answer: taken, or still the module's."""
        try:
            outcome = await pipeline.ingest(list(batch), adapter_id="forge-ot")
        except StoreUnavailableError:
            return None
        if outcome.persisted + outcome.already_held != len(batch):
            return (
                f"a batch of {len(batch)} was answered with {outcome.persisted} stored and "
                f"{outcome.already_held} held already"
            )
        for one in batch:
            if one in waiting:
                waiting.remove(one)
                taken.append(one)
        return None

    for number, step in enumerate(sequence, start=1):
        problem = None
        if step == "down":
            store.unavailable = "the database is down"
        elif step == "up":
            store.unavailable = None
        elif step == "send":
            built.append(record(len(built)))
            waiting.append(built[-1])
            problem = await send(waiting[:BATCH])
        elif taken:  # again
            problem = await send(taken[-BATCH:])
        problem = problem or broken_promise(
            store, curation, [b.record_id for b in built], [t.record_id for t in taken]
        )
        if problem:
            return f"step {number} ({step}): {problem}"

    store.unavailable = None  # the store returns, and the module sends what it kept
    while waiting:
        if problem := await send(waiting[:BATCH]):
            return f"at the end: {problem}"
    back, more = await store.history(TAG, T0, T0 + timedelta(days=1), limit=len(built) + 1)
    if more or [one.record_id for one in back] != [one.record_id for one in built]:
        return f"at the end: the store holds {len(back)} of the {len(built)} built, or out of order"
    return broken_promise(
        store, curation, [b.record_id for b in built], [t.record_id for t in taken]
    )


@pytest.mark.parametrize(
    "store_type", [MemoryRecordStore, HalfStore], ids=["a store", "half a batch"]
)
async def test_what_is_answered_as_taken_is_stored_once(
    store_type: type[MemoryRecordStore],
) -> None:
    sequences = list(product(STEPS, repeat=DEPTH))
    assert len(sequences) == len(STEPS) ** DEPTH
    for sequence in sequences:
        problem = await play(sequence, store_type=store_type)
        assert problem is None, f"{' '.join(sequence)}: {problem}"


# -- able to fail ---------------------------------------------------------------------------


class Swallows(IngestPipeline):
    """The pipeline as it was: a store that cannot be reached is counted, and answered."""

    async def _write(
        self, records: Any, outcome: Any, firsts: Any = None
    ) -> list[ContextualRecord]:
        try:
            return await super()._write(records, outcome, firsts)
        except StoreUnavailableError:
            outcome.failed += len(records)
            return []


class CuratesWhatComesAgain(IngestPipeline):
    async def _write(
        self, records: Any, outcome: Any, firsts: Any = None
    ) -> list[ContextualRecord]:
        await super()._write(records, outcome, firsts)
        return list(records)


class KeepsTwice(MemoryRecordStore):
    """The table as it was: no key, so a record that comes again is a new row."""

    async def write_batch(self, records: Any) -> Stored:
        self._reach()
        for one in records:
            row = to_row(one)
            self._rows[(row[1], row[0], len(self._rows))] = row  # type: ignore[index]
        return Stored(tuple(one.record_id for one in records))


class KeepsHalfAndDoesNotSay(HalfStore):
    says_what_it_kept = False


class SaysStoredWithoutStoring(MemoryRecordStore):
    """The writer as it was toward its caller: an answer whatever happened."""

    async def write_batch(self, records: Any) -> Stored:
        if self.unavailable is not None:
            return Stored(tuple(one.record_id for one in records))
        return await super().write_batch(records)


@pytest.mark.parametrize(
    ("pipeline_type", "store_type", "said"),
    [
        (Swallows, MemoryRecordStore, "was answered with 0 stored and 0 held already"),
        (CuratesWhatComesAgain, MemoryRecordStore, "curation was handed"),
        (IngestPipeline, KeepsTwice, "holds a record twice"),
        (IngestPipeline, SaysStoredWithoutStoring, "answered as taken and are not stored"),
        (IngestPipeline, KeepsHalfAndDoesNotSay, "curation was handed"),
    ],
    ids=["swallows an outage", "curates again", "keeps twice", "says stored", "keeps half unsaid"],
)
async def test_a_pipeline_or_store_that_breaks_the_promise_is_caught(
    pipeline_type: type[IngestPipeline], store_type: type[MemoryRecordStore], said: str
) -> None:
    found = [
        problem
        for sequence in product(STEPS, repeat=4)
        if (problem := await play(sequence, pipeline_type, store_type)) is not None
    ]
    assert found, "no sequence of four steps shows the fault"
    assert any(said in problem for problem in found), found[:3]
