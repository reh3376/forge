"""D3.12 — Hub API integration verification.

Proves the Hub API correctly handles the adapter lifecycle:
  register → health → ingest → list → query

A module registers and sends records over gRPC (A-1; the REST register and the REST ingest are
retired, FB-123): each test registers at the app's own link server and reads the result on the
REST API. Uses FastAPI's TestClient for synchronous HTTP testing against the real application,
and the client's event loop for the module's side — no external services required.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from forge_core.link.spoke_client import RegistrationRefusedError
from forge_core.models.adapter import (
    AdapterManifest,
    AdapterTier,
    DataContract,
    TimeGovernance,
)
from forge_core.models.contextual_record import (
    ContextualRecord,
    QualityCode,
    RecordLineage,
    RecordSource,
    RecordTimestamp,
    RecordValue,
)
from forge_hub.api.main import create_app
from forge_wms.adapter import ForgeWmsAdapter
from tests.admission_specs import LINK_SERVER, approved_specs, register_over_grpc, specs_stating
from tests.contract_releases import releases_for_tests
from tests.samples import module_manifest

if TYPE_CHECKING:
    from fastapi import FastAPI

# ── Fixtures ─────────────────────────────────────────────────────


def _test_adapter(adapter_id: str) -> AdapterManifest:
    """A module of the test's own, on approved specs that state what it states."""
    return AdapterManifest(
        adapter_id=adapter_id,
        name=f"Test {adapter_id}",
        version="0.1.0",
        protocol="rest",
        tier=AdapterTier.MES_MOM,
        data_contract=DataContract(
            schema_ref=f"forge://schemas/{adapter_id}/v0.1.0",
        ),
        # a bare reading carries no timestamp: the hub's read time may stand in
        # (FB-088), declared in the FACTS time_governance section (FB-090)
        time_governance=TimeGovernance(
            time_source="hub-ntp",
            sync_protocol="ntp",
            source_timestamp_origin="forge",
            tolerance_class="it-lan",
        ),
    )


@pytest.fixture()
def hub_app(tmp_path):
    """Create the Hub API app with default (non-connecting) config and its link server on a free
    port.

    The hub admits a module only on approved specs, with its manifest held to them (D-18,
    FB-256): it is given approved copies of forge-wms's and forge-mes's (forge-mes's module
    spec awaits the owner's approval), and specs for the test's own two modules.
    """
    approved_specs(tmp_path, "forge-wms", "forge-mes")
    specs = specs_stating(tmp_path, _test_adapter("adapter-a"), _test_adapter("adapter-b"))
    with patch.dict(os.environ, LINK_SERVER):
        return create_app(spec_source=specs, release_source=releases_for_tests())


@pytest.fixture()
def client(hub_app):
    """The app running (its lifespan, and so its link server), ended when the test ends."""
    with TestClient(hub_app, raise_server_exceptions=False) as test_client:
        yield test_client


def register(
    client: TestClient,
    app: FastAPI,
    manifest: AdapterManifest,
    records: list[ContextualRecord] | None = None,
) -> str:
    """Register at the app's gRPC Register, and send ``records`` on the session, from the
    client's event loop: as a module does (A-1)."""
    assert client.portal is not None, "the client runs the app"
    return client.portal.call(register_over_grpc, app, manifest, records or [])


@pytest.fixture()
def forge_wms_manifest() -> AdapterManifest:
    """Forge WMS's manifest: the module's own, which the hub holds to its approved spec."""
    return module_manifest("forge-wms")


async def _wms_records(events: list[dict[str, Any]]) -> list[ContextualRecord]:
    """What the real forge-wms module builds from these events and sends to its hub."""
    adapter = ForgeWmsAdapter()
    await adapter.configure(
        {
            "graphql_url": "http://localhost:3020/graphql",
            "rabbitmq_url": "amqp://guest:guest@localhost:5672",
            "azure_tenant_id": "t",
            "azure_client_id": "c",
            "azure_client_secret": "s",
        }
    )
    adapter.inject_records(events)
    return [record async for record in adapter.collect()]


def wms_records(client: TestClient, events: list[dict[str, Any]]) -> list[ContextualRecord]:
    assert client.portal is not None
    return client.portal.call(_wms_records, events)


# ═══════════════════════════════════════════════════════════════════
# 1. Liveness & Readiness
# ═══════════════════════════════════════════════════════════════════


class TestHealthEndpoints:
    def test_healthz_returns_alive(self, client: TestClient):
        resp = client.get("/healthz")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "alive"
        assert data["service"] == "forge-hub-api"

    def test_platform_info(self, client: TestClient):
        resp = client.get("/v1/info")
        assert resp.status_code == 200
        data = resp.json()
        assert data["platform"] == "forge"
        assert data["version"] == "0.1.0"


# ═══════════════════════════════════════════════════════════════════
# 2. Adapter Registration
# ═══════════════════════════════════════════════════════════════════


class TestAdapterRegistration:
    def test_register_adapter(
        self,
        client: TestClient,
        hub_app: FastAPI,
        forge_wms_manifest: AdapterManifest,
    ):
        session_id = register(client, hub_app, forge_wms_manifest)
        assert session_id
        adapters = client.get("/v1/adapters").json()
        assert [(a["adapter_id"], a["admitted"]) for a in adapters] == [("forge-wms", True)]

    def test_list_after_register(
        self,
        client: TestClient,
        hub_app: FastAPI,
        forge_wms_manifest: AdapterManifest,
    ):
        register(client, hub_app, forge_wms_manifest)
        resp = client.get("/v1/adapters")
        assert resp.status_code == 200
        adapters = resp.json()
        assert len(adapters) >= 1
        ids = [a["adapter_id"] for a in adapters]
        assert "forge-wms" in ids

    def test_adapter_health_after_register(
        self,
        client: TestClient,
        hub_app: FastAPI,
        forge_wms_manifest: AdapterManifest,
    ):
        register(client, hub_app, forge_wms_manifest)
        resp = client.get("/v1/adapters/forge-wms/health")
        assert resp.status_code == 200
        health = resp.json()
        assert health["adapter_id"] == "forge-wms"
        assert health["state"] == "REGISTERED"

    def test_unknown_adapter_returns_404(self, client: TestClient):
        resp = client.get("/v1/adapters/nonexistent/health")
        assert resp.status_code == 404


# ═══════════════════════════════════════════════════════════════════
# 3. Record Ingestion (gRPC, read back on REST)
# ═══════════════════════════════════════════════════════════════════


class TestRecordIngestion:
    def test_ingest_succeeds_for_registered_adapter(
        self,
        client: TestClient,
        hub_app: FastAPI,
        forge_wms_manifest: AdapterManifest,
        barrel_event: dict[str, Any],
    ):
        register(client, hub_app, forge_wms_manifest, wms_records(client, [barrel_event]))
        log = client.get("/v1/adapters/forge-wms/ingest-log").json()
        assert [(row["accepted"], row["rejected"]) for row in log] == [(1, 0)]

    def test_ingest_fails_for_unknown_adapter(
        self,
        client: TestClient,
        hub_app: FastAPI,
        forge_wms_manifest: AdapterManifest,
    ):
        """A module the hub has no spec for is refused at Register, with the cause, and so
        never has a session to send records on (D-18)."""
        unknown = forge_wms_manifest.model_copy(update={"adapter_id": "unknown-adapter"})
        with pytest.raises(RegistrationRefusedError) as refused:
            register(client, hub_app, unknown)
        assert refused.value.cause == "no-facts-spec"
        assert client.get("/v1/adapters").json() == []
        assert client.get("/v1/ingest/log").json() == []

    def test_ingest_batch(
        self,
        client: TestClient,
        hub_app: FastAPI,
        forge_wms_manifest: AdapterManifest,
        barrel_events: list[dict[str, Any]],
    ):
        records = wms_records(client, barrel_events)
        register(client, hub_app, forge_wms_manifest, records)
        log = client.get("/v1/adapters/forge-wms/ingest-log").json()
        assert [(row["batch_size"], row["accepted"]) for row in log] == [(len(barrel_events),) * 2]


# ═══════════════════════════════════════════════════════════════════
# 4. Multi-Adapter Registration
# ═══════════════════════════════════════════════════════════════════


def _reading(adapter_id: str) -> ContextualRecord:
    return ContextualRecord(
        source=RecordSource(adapter_id=adapter_id, system=adapter_id, tag_path="test"),
        timestamp=RecordTimestamp(source_time=datetime.now(UTC)),
        value=RecordValue(raw={"data": "test"}, data_type="object", quality=QualityCode.GOOD),
        lineage=RecordLineage(
            schema_ref=f"forge://schemas/{adapter_id}/v0.1.0",
            adapter_id=adapter_id,
            adapter_version="0.1.0",
        ),
    )


class TestMultiAdapterFlow:
    def test_register_multiple_adapters(self, client: TestClient, hub_app: FastAPI):
        """Register WMS and MES adapters, verify both appear."""
        register(client, hub_app, module_manifest("forge-wms"))
        register(client, hub_app, module_manifest("forge-mes"))

        resp = client.get("/v1/adapters")
        ids = {a["adapter_id"] for a in resp.json()}
        assert "forge-wms" in ids
        assert "forge-mes" in ids

    def test_ingestion_isolated_by_adapter(self, client: TestClient, hub_app: FastAPI):
        """Records ingested for one adapter shouldn't affect another."""
        register(client, hub_app, _test_adapter("adapter-b"))
        register(client, hub_app, _test_adapter("adapter-a"), [_reading("adapter-a")])

        log = client.get("/v1/ingest/log").json()
        assert [(row["adapter_id"], row["accepted"]) for row in log] == [("adapter-a", 1)]

        # adapter-b health should still be REGISTERED (unaffected)
        health = client.get("/v1/adapters/adapter-b/health").json()
        assert health["state"] == "REGISTERED"
