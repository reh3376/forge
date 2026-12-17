"""The hub's side of the link on a record store: what counts as received (FB-374).

A stream counts as received on its session when the hub answers it as taken, and not
before. Found by review: the hub counted a stream it then refused, in part or in whole,
and the module sent it again, so the hub's count ran ahead of the module's.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import pytest
from tests.admission_specs import hub_admissions, mes_agreement
from tests.samples import module_manifest_path

from forge_core.link.serialization import pydantic_to_proto
from forge_core.models.adapter import AdapterManifest
from forge_core.models.contextual_record import (
    ContextualRecord,
    QualityCode,
    RecordContext,
    RecordLineage,
    RecordSource,
    RecordTimestamp,
    RecordValue,
)
from forge_hub.ingest.pipeline import IngestPipeline
from forge_hub.link.hub_ingest import HubIngestServicer
from forge_hub.storage.record_store import MemoryRecordStore, Stored, StoreUnavailableError


def servicer_on_approved_specs(*args: Any, **kwargs: Any) -> HubIngestServicer:
    """The hub's servicer, deciding on approved copies of forge-mes's specs (D-18,
    FB-256): forge-mes's module spec awaits the owner's approval."""
    return HubIngestServicer(*args, admissions=hub_admissions("forge-mes"), **kwargs)


def record(i: int) -> dict[str, Any]:
    return pydantic_to_proto(
        ContextualRecord(
            source=RecordSource(
                adapter_id="forge-mes", system="forge-mes", tag_path="mes.backend.step"
            ),
            timestamp=RecordTimestamp(source_time=datetime(2026, 6, 1, 12, i, tzinfo=UTC)),
            value=RecordValue(raw={"id": f"s{i}"}, data_type="object", quality=QualityCode.GOOD),
            context=RecordContext(
                batch_id="B-1",
                equipment_id="MASH-TUN-01",
                recipe_id="R-1",
                extra={
                    "entity_type": "StepExecution",
                    "event_type": "step.started",
                    "production_order_id": "PO-1",
                    "event_timestamp": "2026-06-01T12:00:00Z",
                },
            ),
            lineage=RecordLineage(
                schema_ref="forge://schemas/forge-mes/v0.1.0",
                adapter_id="forge-mes",
                adapter_version="0.1.0",
            ),
        )
    )


#: Three records as a module holds them: sent again, each is the record it was.
RECORDS = [record(i) for i in range(3)]


class FailsOnce(MemoryRecordStore):
    """Cannot be reached for one write, the ``on``-th."""

    def __init__(self, on: int) -> None:
        super().__init__()
        self.on, self.writes = on, 0

    async def write_batch(self, records: Any) -> Stored:
        self.writes += 1
        if self.writes == self.on:
            raise StoreUnavailableError("the database is down")
        return await super().write_batch(records)


async def session(servicer: HubIngestServicer) -> str:
    manifest = AdapterManifest.model_validate(
        json.loads(module_manifest_path("forge-mes").read_text())
    )
    registered = await servicer.register(
        pydantic_to_proto(manifest), agreement=mes_agreement(manifest.adapter_id)
    )
    assert registered["accepted"], registered
    sid = registered["session_id"]
    await servicer.configure("forge-mes", sid, {"graphql_url": "http://mes/graphql"})
    assert (await servicer.start("forge-mes", sid))["success"]
    return sid


async def stream(servicer: HubIngestServicer, sid: str, count: int) -> str:
    await servicer.begin_ingest(sid)
    for one in RECORDS[:count]:
        await servicer.receive_record(sid, one)
    return await servicer.end_of_stream(sid)


async def test_a_stream_stored_in_part_and_then_refused_does_not_count_as_received() -> None:
    """The hub stores a stream as it comes, two records at a time here. The second write
    fails: the hub refuses the stream, the module sends all of it again, and the count is
    what the module sent, once."""
    store = FailsOnce(on=2)
    servicer = servicer_on_approved_specs(IngestPipeline(fallback_sink=store), batch_size=2)
    sid = await session(servicer)
    with pytest.raises(StoreUnavailableError):
        await stream(servicer, sid, 3)
    assert servicer._sessions[sid].records_received == 0, "a refused stream was counted"
    assert len(store.records) == 2  # what was stored before the fault stays stored

    said = await stream(servicer, sid, 3)  # the module sends it again, whole
    assert servicer._sessions[sid].records_received == 3
    assert len(store.records) == 3
    assert said == "accepted=3 rejected=0 persisted=1 failed=0 already_held=2"
    stats = servicer.session_state(sid).stats.to_dict()
    assert (stats["persisted"], stats["already_held"]) == (3, 2)  # 3 stored; 2 came again


async def test_a_stream_whose_module_stopped_waiting_is_not_counted_and_leaves_nothing() -> None:
    """A module gives its hub ten seconds. A stream cut off there never reaches its end:
    nothing of it counts, and what it left in the hub's buffer is not carried into the
    stream that comes again."""
    store = MemoryRecordStore()
    servicer = servicer_on_approved_specs(IngestPipeline(fallback_sink=store), batch_size=100)
    sid = await session(servicer)
    await servicer.begin_ingest(sid)
    await servicer.receive_record(sid, RECORDS[0])
    await servicer.receive_record(sid, RECORDS[1])  # ... and the module stops waiting

    said = await stream(servicer, sid, 3)
    assert servicer._sessions[sid].records_received == 3
    assert said == "accepted=3 rejected=0 persisted=3 failed=0"
    assert len(store.records) == 3


async def test_an_answer_names_what_came_again_only_when_something_did() -> None:
    store = MemoryRecordStore()
    servicer = servicer_on_approved_specs(IngestPipeline(fallback_sink=store), batch_size=100)
    sid = await session(servicer)
    assert await stream(servicer, sid, 2) == "accepted=2 rejected=0 persisted=2 failed=0"
    assert await stream(servicer, sid, 2) == (
        "accepted=2 rejected=0 persisted=0 failed=0 already_held=2"
    )
    assert servicer._sessions[sid].records_received == 4  # sent twice, and taken twice
    assert len(store.records) == 2  # kept once


async def test_a_session_stops_though_the_store_is_down() -> None:
    """Found by review: with records left in the hub's buffer by a stream that was never
    answered, and the store down, Stop failed and the session went on."""
    store = MemoryRecordStore()
    servicer = servicer_on_approved_specs(IngestPipeline(fallback_sink=store), batch_size=100)
    sid = await session(servicer)
    await servicer.begin_ingest(sid)
    await servicer.receive_record(sid, RECORDS[0])  # ... and the module stopped waiting
    store.unavailable = "the database is down"
    stopped = await servicer.stop("forge-mes", sid)
    assert (stopped["success"], stopped["records_flushed"]) == (True, 0)
    assert store.records == []
