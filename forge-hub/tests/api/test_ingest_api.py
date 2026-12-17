"""What the hub took in, on its REST API: ``GET /v1/ingest/stats`` (FB-053, FB-089).

A module sends records only over gRPC (A-1): the REST ingest, ``POST /v1/records``, is retired
(FB-123), and what its tests proved is proved where the records come in now, on the gRPC path
(``forge-hub/tests/link``) and on :class:`IngestPipeline` (``forge-hub/tests/ingest``). These
tests send records over gRPC to the hub app's own link server and read what the hub says of them.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime
from unittest.mock import patch

import pytest
from httpx import ASGITransport, AsyncClient
from tests.admission_specs import LINK_SERVER, register_over_grpc, running, specs_stating
from tests.contract_releases import releases_for_tests

from forge_core.models.adapter import (
    AdapterCapabilities,
    AdapterManifest,
    DataContract,
    TimeGovernance,
)
from forge_core.models.contextual_record import (
    ContextualRecord,
    QualityCode,
    RecordContext,
    RecordLineage,
    RecordSource,
    RecordTimestamp,
    RecordValue,
)
from forge_hub.api.main import create_app
from forge_hub.ingest.pipeline import IngestPipeline, InMemoryRecordSink
from forge_hub.storage.config import StorageConfig


def _manifest(adapter_id: str = "forge-wms") -> AdapterManifest:
    # Every manifest declares its time governance, or the hub refuses it (D-18, FB-093).
    return AdapterManifest(
        adapter_id=adapter_id,
        name=f"Test {adapter_id}",
        version="1.0.0",
        tier="MES_MOM",
        protocol="grpc",
        capabilities=AdapterCapabilities(read=True, subscribe=True),
        data_contract=DataContract(
            schema_ref=f"forge://schemas/{adapter_id}/v1",
            context_fields=["event_type", "equipment_id"],
        ),
        time_governance=TimeGovernance(
            time_source="hub-ntp",
            sync_protocol="ntp",
            source_timestamp_origin="server",
            tolerance_class="it-lan",
        ),
    )


def _record() -> ContextualRecord:
    """A forge-wms record stamped by its source and by its server, a second apart."""
    return ContextualRecord(
        source=RecordSource(adapter_id="forge-wms", system="forge-wms-prod", tag_path="a.b"),
        timestamp=RecordTimestamp(
            source_time=datetime(2026, 6, 1, 12, 0, 0, tzinfo=UTC),
            server_time=datetime(2026, 6, 1, 12, 0, 1, tzinfo=UTC),
        ),
        value=RecordValue(raw=1, data_type="int64", quality=QualityCode.GOOD),
        context=RecordContext(equipment_id="E1", extra={"event_type": "x"}),
        lineage=RecordLineage(
            schema_ref="forge://schemas/forge-wms/v1",
            adapter_id="forge-wms",
            adapter_version="1.0.0",
        ),
    )


@pytest.fixture()
def sink() -> InMemoryRecordSink:
    return InMemoryRecordSink()


@pytest.fixture()
async def hub(sink: InMemoryRecordSink, tmp_path):
    """The app running with its link server, on approved specs that state the manifest (D-18),
    and a client of its REST API."""
    with patch.dict(os.environ, LINK_SERVER):
        app = create_app(
            storage_config=StorageConfig(),
            ingest_pipeline=IngestPipeline(fallback_sink=sink),
            spec_source=specs_stating(tmp_path, _manifest()),
            release_source=releases_for_tests(),
        )
    transport = ASGITransport(app=app)
    async with running(app), AsyncClient(transport=transport, base_url="http://test") as client:
        yield app, client


async def test_ingest_stats_show_what_came_over_grpc_and_the_measured_clock_offsets(
    hub, sink: InMemoryRecordSink
) -> None:
    """/v1/ingest/stats carries the pipeline's counters, the link's sessions, and the clock
    offsets the hub measured per adapter and link (FB-089)."""
    app, client = hub
    await register_over_grpc(app, _manifest(), [_record()])
    assert len(sink) == 1

    body = (await client.get("/v1/ingest/stats")).json()
    assert body["pipeline"]["fallback_sink"] == "InMemoryRecordSink"
    assert body["pipeline"]["stats"]["persisted"] == 1
    assert body["pipeline"]["stats"]["batches"] == 1
    sessions = body["grpc"]["sessions"]
    assert [(s["adapter_id"], s["stats"]["persisted"]) for s in sessions] == [("forge-wms", 1)]

    offsets = body["pipeline"]["clock_offsets"]
    links = offsets["adapters"]["forge-wms"]
    assert {"server", "source"} <= set(links)
    assert links["source"]["last_seconds"] == -1.0 and links["source"]["within_tolerance"] is True
    # a server stamp from June against today's hub clock: far outside any tolerance
    assert links["server"]["within_tolerance"] is False and offsets["breaches"] >= 1
    assert offsets["tolerance_seconds"] > 0

    log = (await client.get("/v1/adapters/forge-wms/ingest-log")).json()
    assert [(row["batch_size"], row["persisted"]) for row in log] == [(1, 1)]
    # the log and the statistics name the batch's session by its label (FB-459)
    assert log[0]["session_id"] == sessions[0]["session"]


async def test_ingest_stats_of_a_hub_without_its_link_server_say_so() -> None:
    with patch.dict(os.environ, {"FORGE_GRPC_ENABLED": "false"}):
        app = create_app(storage_config=StorageConfig())
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        body = (await client.get("/v1/ingest/stats")).json()
    assert body["grpc"] is None
    assert body["pipeline"]["stats"]["batches"] == 0
