"""The ingest pipeline on a record store: a batch is taken or it is not (FB-374)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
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
from forge_hub.storage.record_store import MemoryRecordStore, StoreUnavailableError

T0 = datetime(2026, 11, 30, 12, 0, 0, tzinfo=UTC)


def records(count: int, *, first: int = 0, raw: Any = None) -> list[ContextualRecord]:
    return [
        ContextualRecord(
            source=RecordSource(adapter_id="forge-ot", system="sample", tag_path="a/tag"),
            timestamp=RecordTimestamp(source_time=T0 + timedelta(seconds=n)),
            value=RecordValue(
                raw=n if raw is None else raw, data_type="int32", quality=QualityCode.GOOD
            ),
            lineage=RecordLineage(
                schema_ref="forge://schemas/ot/v1", adapter_id="forge-ot", adapter_version="1"
            ),
        )
        for n in range(first, first + count)
    ]


class Curation:
    """Stands where the curation engine does, and remembers what it was handed."""

    def __init__(self) -> None:
        self.handed: list[list[ContextualRecord]] = []

    async def on_ingested(self, _source: str, batch: list[ContextualRecord]) -> tuple[dict, list]:
        self.handed.append(list(batch))
        return {"product": len(batch)}, []


@pytest.fixture
def store() -> MemoryRecordStore:
    return MemoryRecordStore()


@pytest.fixture
def curation() -> Curation:
    return Curation()


@pytest.fixture
def pipeline(store: MemoryRecordStore, curation: Curation) -> IngestPipeline:
    return IngestPipeline(fallback_sink=store, curation=curation)


async def test_a_batch_sent_again_is_kept_once_and_not_curated_again(
    pipeline: IngestPipeline, store: MemoryRecordStore, curation: Curation
) -> None:
    batch = records(5)
    first = await pipeline.ingest(batch, adapter_id="forge-ot")
    again = await pipeline.ingest([*batch, *records(2, first=5)], adapter_id="forge-ot")
    assert (first.persisted, first.already_held, first.failed) == (5, 0, 0)
    assert (again.persisted, again.already_held, again.failed) == (2, 5, 0)
    assert len(store.records) == 7
    assert [len(batch) for batch in curation.handed] == [5, 2]
    held = await pipeline.ingest(batch, adapter_id="forge-ot")  # nothing new at all
    assert (held.persisted, held.already_held, held.curated) == (0, 5, {})
    assert len(curation.handed) == 2
    assert pipeline.stats.to_dict()["persisted"] == 7


async def test_a_store_that_cannot_be_reached_takes_nothing(
    pipeline: IngestPipeline, store: MemoryRecordStore, curation: Curation
) -> None:
    store.unavailable = "the database is down"
    with pytest.raises(StoreUnavailableError, match="the database is down"):
        await pipeline.ingest(records(3), adapter_id="forge-ot")
    with pytest.raises(StoreUnavailableError):
        await pipeline.persist(records(1))
    assert store.records == []
    assert curation.handed == []
    assert pipeline.stats.to_dict()["batches"] == 0, "a batch not taken is not a batch ingested"
    store.unavailable = None
    outcome = await pipeline.ingest(records(3), adapter_id="forge-ot")
    assert (outcome.persisted, len(store.records)) == (3, 3)


async def test_a_record_the_store_refuses_is_counted_with_its_cause(
    pipeline: IngestPipeline, store: MemoryRecordStore, curation: Curation
) -> None:
    good, bad = records(2), records(1, first=9, raw=object())
    outcome = await pipeline.ingest([good[0], *bad, good[1]], adapter_id="forge-ot")
    assert (outcome.accepted, outcome.persisted, outcome.failed) == (3, 2, 1)
    assert outcome.errors == [
        f"record {bad[0].record_id}: a value of type object has no stored form"
    ]
    assert [len(batch) for batch in curation.handed] == [2]


async def test_the_same_record_twice_in_one_batch_is_one_record(
    pipeline: IngestPipeline, store: MemoryRecordStore, curation: Curation
) -> None:
    """Found by review: both copies were counted as stored and both handed to curation."""
    one, other = records(2)
    outcome = await pipeline.ingest([one, other, one], adapter_id="forge-ot")
    assert (outcome.persisted, outcome.already_held, outcome.failed) == (2, 1, 0)
    assert outcome.by_engine == {"postgresql": 2}
    assert [len(batch) for batch in curation.handed] == [2]
    assert len(store.records) == 2
    stats = pipeline.stats.to_dict()
    assert (stats["persisted"], stats["already_held"]) == (2, 1)


async def test_a_sink_that_only_counts_has_what_it_took_curated(curation: Curation) -> None:
    """A sink that answers "two of three" and no more: the two are curated (found by
    review: for a time none were)."""

    class TakesTwo:
        async def write_batch(self, batch: list[ContextualRecord]) -> int:
            return 2

    pipeline = IngestPipeline(fallback_sink=TakesTwo(), curation=curation)
    outcome = await pipeline.ingest(records(3), adapter_id="forge-ot")
    assert (outcome.persisted, outcome.failed) == (2, 1)
    assert [len(batch) for batch in curation.handed] == [2]


async def test_what_a_failing_store_kept_is_counted_as_stored(curation: Curation) -> None:
    class KeepsOne(MemoryRecordStore):
        async def write_batch(self, batch: Any) -> Any:
            kept = await super().write_batch(list(batch)[:1])
            raise StoreUnavailableError("the database went away", stored=kept.new)

    store = KeepsOne()
    pipeline = IngestPipeline(fallback_sink=store, curation=curation)
    with pytest.raises(StoreUnavailableError):
        await pipeline.ingest(records(3), adapter_id="forge-ot")
    assert pipeline.stats.to_dict()["persisted"] == 1 == len(store.records)
    assert [len(batch) for batch in curation.handed] == [1]  # curated now, once


async def test_curated_records_that_cannot_be_stored_do_not_undo_the_batch(
    store: MemoryRecordStore,
) -> None:
    """The records themselves are stored; what was to be made of them is counted as not."""

    class Failing(Curation):
        async def on_ingested(
            self, source: str, batch: list[ContextualRecord]
        ) -> tuple[dict, list]:
            raise StoreUnavailableError("the database went away")

    pipeline = IngestPipeline(fallback_sink=store, curation=Failing())
    outcome = await pipeline.ingest(records(2), adapter_id="forge-ot")
    assert (outcome.persisted, len(store.records)) == (2, 2)
    assert outcome.curation_errors == ["curated records not stored: the database went away"]
