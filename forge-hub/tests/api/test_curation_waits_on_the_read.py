"""The curation door waits on the read of the kept clock judgements too (FB-460, the gate-2
review's item 6).

Curated records are made of a module's records and stored under its id. Found by the review's
blast radius on the commit before this: with the judgements not read while the store took
records (a row the hub cannot read; a database at migration 014; the moment after an outage),
``POST /curation/curate`` curated an admitted module's records and stored them (HTTP 200, the
store from 1 record to 2), past the read every other door waits on. ``IngestPipeline.persist`` now
waits on it as ``ingest`` does; the route answers 503 ``STORAGE_UNAVAILABLE`` with the cause, as it
does for a store that cannot take the records.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from unittest.mock import patch
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from tests.admission_specs import LINK_SERVER, register_over_grpc, running, specs_of
from tests.contract_releases import releases_for_tests
from tests.samples import module_manifest

from forge_core.clock import ClockJudgement, SpokeClockGates
from forge_core.models.contextual_record import (
    ContextualRecord,
    QualityCode,
    RecordLineage,
    RecordSource,
    RecordTimestamp,
    RecordValue,
)
from forge_hub.api.main import create_app
from forge_hub.ingest.pipeline import IngestPipeline
from forge_hub.storage.adapter_registry import InMemoryAdapterRegistryStore
from forge_hub.storage.clock_judgements import to_row
from forge_hub.storage.config import StorageConfig
from forge_hub.storage.record_store import MemoryRecordStore, StoreUnavailableError

if TYPE_CHECKING:
    from fastapi import FastAPI

MODULE = "forge-mes"
T0 = datetime(2026, 12, 14, 8, tzinfo=UTC)
NOT_READ = "the hub has not read its kept clock judgements"


def _record(n: int = 0) -> ContextualRecord:
    return ContextualRecord(
        record_id=uuid4(),
        source=RecordSource(adapter_id=MODULE, system=MODULE, tag_path="mes.backend.step"),
        timestamp=RecordTimestamp(source_time=T0 + timedelta(seconds=n)),
        value=RecordValue(raw=float(n), quality=QualityCode.GOOD, data_type="float64"),
        lineage=RecordLineage(
            schema_ref="forge://schemas/forge-mes/v0.1.0", adapter_id=MODULE, adapter_version="0.1"
        ),
    )


def _unreadable(database: MemoryRecordStore) -> None:
    """A kept row the hub cannot read: the store answers for records, the read is refused."""
    database.judgement_rows[MODULE] = (MODULE, "OK", "x", "no-such-class", T0, T0)


def _put_right(database: MemoryRecordStore) -> None:
    trusted = ClockJudgement(
        module_id=MODULE,
        state="OK",
        cause="put right (the test)",
        tolerance_class="it-lan",
        since=T0,
    )
    database.judgement_rows[MODULE] = to_row(trusted, T0)


async def test_persist_stores_nothing_before_the_read() -> None:
    database = MemoryRecordStore()
    _unreadable(database)
    pipeline = IngestPipeline(
        fallback_sink=database, gates=SpokeClockGates(store=database.clock_judgements())
    )
    with pytest.raises(StoreUnavailableError, match=NOT_READ) as refused:
        await pipeline.persist([_record()])
    assert "'forge-mes'" in str(refused.value)  # the row's own cause, named
    assert database.records == []
    _put_right(database)  # an operator puts the row right; the next call reads
    assert await pipeline.persist([_record(1)]) == 1
    assert len(database.records) == 1


def _hub_over(store: MemoryRecordStore) -> FastAPI:
    with patch.dict(os.environ, LINK_SERVER):
        return create_app(
            storage_config=StorageConfig(),
            adapter_registry_store=InMemoryAdapterRegistryStore(),
            spec_source=specs_of(MODULE),
            release_source=releases_for_tests(),
            record_store=store,
        )


async def test_the_curation_route_curates_nothing_before_the_read() -> None:
    database = MemoryRecordStore()
    _unreadable(database)
    app = _hub_over(database.another_connection())
    async with running(app):
        await register_over_grpc(app, module_manifest(MODULE))  # admitted, as before the read
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://hub") as http:
            made = await http.post(
                "/curation/products",
                json={
                    "name": "p",
                    "description": "d",
                    "owner": "o",
                    "schema_ref": "forge://schemas/curated/v1",
                },
            )
            product = made.json()["product_id"]
            body = {"product_id": product, "records": [_record().model_dump(mode="json")]}
            refused = await http.post("/curation/curate", json=body)
            assert refused.status_code == 503
            detail = refused.json()["detail"]
            assert detail["cause"] == "STORAGE_UNAVAILABLE"
            assert detail["message"].startswith(NOT_READ)
            assert database.records == []

            _put_right(database)
            body = {"product_id": product, "records": [_record(1).model_dump(mode="json")]}
            taken = await http.post("/curation/curate", json=body)
            assert taken.status_code == 200, taken.text
            assert len(database.records) == taken.json()["output_count"] >= 1
