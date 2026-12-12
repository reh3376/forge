"""D3.12 — Hub API integration verification.

Proves the Hub API correctly handles the adapter lifecycle:
  register → health → ingest → list → query

Uses FastAPI's TestClient for synchronous HTTP testing against the
real application — no external services required.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from forge_core.models.adapter import (
    AdapterManifest,
    AdapterTier,
    DataContract,
    TimeGovernance,
)
from forge_hub.api.main import create_app
from tests.admission_specs import approved_specs, specs_stating
from tests.samples import module_manifest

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
    """Create the Hub API app with default (non-connecting) config.

    The hub admits a module only on approved specs, with its manifest held to them (D-18,
    FB-256): it is given approved copies of forge-wms's and forge-mes's (forge-mes's module
    spec awaits the owner's approval), and specs for the test's own two modules.
    """
    # gRPC disabled to avoid port conflicts in tests
    import os

    approved_specs(tmp_path, "forge-wms", "forge-mes")
    specs = specs_stating(tmp_path, _test_adapter("adapter-a"), _test_adapter("adapter-b"))
    os.environ["FORGE_GRPC_ENABLED"] = "false"
    app = create_app(spec_source=specs)
    yield app
    os.environ.pop("FORGE_GRPC_ENABLED", None)


@pytest.fixture()
def client(hub_app) -> TestClient:
    return TestClient(hub_app, raise_server_exceptions=False)


@pytest.fixture()
def forge_wms_manifest() -> dict[str, Any]:
    """Forge WMS adapter manifest as a dict (matching API payload): the module's own, which the
    hub holds to its approved spec."""
    return module_manifest("forge-wms").model_dump(mode="json")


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
        forge_wms_manifest: dict,
    ):
        resp = client.post("/v1/adapters/register", json=forge_wms_manifest)
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "registered"
        assert data["adapter_id"] == "forge-wms"

    def test_list_after_register(
        self,
        client: TestClient,
        forge_wms_manifest: dict,
    ):
        client.post("/v1/adapters/register", json=forge_wms_manifest)
        resp = client.get("/v1/adapters")
        assert resp.status_code == 200
        adapters = resp.json()
        assert len(adapters) >= 1
        ids = [a["adapter_id"] for a in adapters]
        assert "forge-wms" in ids

    def test_adapter_health_after_register(
        self,
        client: TestClient,
        forge_wms_manifest: dict,
    ):
        client.post("/v1/adapters/register", json=forge_wms_manifest)
        resp = client.get("/v1/adapters/forge-wms/health")
        assert resp.status_code == 200
        health = resp.json()
        assert health["adapter_id"] == "forge-wms"
        assert health["state"] == "REGISTERED"

    def test_unknown_adapter_returns_404(self, client: TestClient):
        resp = client.get("/v1/adapters/nonexistent/health")
        assert resp.status_code == 404


# ═══════════════════════════════════════════════════════════════════
# 3. Record Ingestion (REST)
# ═══════════════════════════════════════════════════════════════════


class TestRecordIngestion:
    def test_ingest_succeeds_for_registered_adapter(
        self,
        client: TestClient,
        forge_wms_manifest: dict,
        barrel_event: dict[str, Any],
    ):
        client.post("/v1/adapters/register", json=forge_wms_manifest)
        resp = client.post(
            "/v1/records",
            json={
                "adapter_id": "forge-wms",
                "records": [barrel_event],
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["accepted"] == 1
        assert data["rejected"] == 0

    def test_ingest_fails_for_unknown_adapter(
        self,
        client: TestClient,
        barrel_event: dict[str, Any],
    ):
        resp = client.post(
            "/v1/records",
            json={
                "adapter_id": "unknown-adapter",
                "records": [barrel_event],
            },
        )
        assert resp.status_code == 409  # not admitted in this process (D-18)
        assert resp.json()["detail"]["cause"] == "not-admitted"

    def test_ingest_batch(
        self,
        client: TestClient,
        forge_wms_manifest: dict,
        barrel_events: list[dict[str, Any]],
    ):
        client.post("/v1/adapters/register", json=forge_wms_manifest)
        resp = client.post(
            "/v1/records",
            json={
                "adapter_id": "forge-wms",
                "records": barrel_events,
            },
        )
        assert resp.status_code == 200
        assert resp.json()["accepted"] == len(barrel_events)


# ═══════════════════════════════════════════════════════════════════
# 4. Multi-Adapter Registration
# ═══════════════════════════════════════════════════════════════════


class TestMultiAdapterFlow:
    def test_register_multiple_adapters(self, client: TestClient):
        """Register WMS and MES adapters, verify both appear."""
        wms = module_manifest("forge-wms").model_dump(mode="json")
        mes = module_manifest("forge-mes").model_dump(mode="json")

        client.post("/v1/adapters/register", json=wms)
        client.post("/v1/adapters/register", json=mes)

        resp = client.get("/v1/adapters")
        ids = {a["adapter_id"] for a in resp.json()}
        assert "forge-wms" in ids
        assert "forge-mes" in ids

    def test_ingestion_isolated_by_adapter(self, client: TestClient):
        """Records ingested for one adapter shouldn't affect another."""
        for aid in ("adapter-a", "adapter-b"):
            client.post("/v1/adapters/register", json=_test_adapter(aid).model_dump(mode="json"))

        # Ingest for adapter-a
        resp = client.post(
            "/v1/records",
            json={
                "adapter_id": "adapter-a",
                "records": [{"data": "test"}],
            },
        )
        assert resp.json()["accepted"] == 1

        # adapter-b health should still be REGISTERED (unaffected)
        health = client.get("/v1/adapters/adapter-b/health").json()
        assert health["state"] == "REGISTERED"
