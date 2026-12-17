"""Tests for the forge-curation FastAPI service."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from httpx import ASGITransport, AsyncClient
from tests.admission_specs import admitted, curation_admission, curation_refusal
from tests.samples import module_manifest

from forge_core.models.contextual_record import (
    ContextualRecord,
    QualityCode,
    RecordContext,
    RecordLineage,
    RecordSource,
    RecordTimestamp,
    RecordValue,
)
from forge_hub.admission import SpecSource
from forge_hub.curation.quality import QualityMonitor
from forge_hub.curation.registry import DataProductRegistry
from forge_hub.curation.service import create_curation_app


@pytest.fixture()
def app() -> object:
    """Create a test FastAPI app."""
    registry = DataProductRegistry()
    monitor = QualityMonitor()
    # the hub's admission: forge-wms, whose records these tests curate, is admitted (FB-256)
    wms = admitted(module_manifest("forge-wms"), SpecSource())
    test_app = create_curation_app(
        registry=registry,
        quality_monitor=monitor,
        admitted=curation_admission(wms),
        refused=curation_refusal,
    )
    test_app.state.registry = registry
    test_app.state.monitor = monitor
    return test_app


@pytest.fixture()
async def client(app: object) -> AsyncClient:
    """Create an async test client."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


def _make_record_dict() -> dict:
    """Create a serializable ContextualRecord dict."""
    return ContextualRecord(
        source=RecordSource(
            adapter_id="forge-wms",
            system="forge-wms-prod",
            tag_path="Area1/Fermenter3/Temperature",
        ),
        timestamp=RecordTimestamp(
            source_time=datetime.now(UTC),
            ingestion_time=datetime.now(UTC),
        ),
        value=RecordValue(
            raw=78.4,
            engineering_units="°F",
            quality=QualityCode.GOOD,
            data_type="float64",
        ),
        context=RecordContext(
            equipment_id="FERM-003",
            batch_id="B2026-0405-003",
            lot_id="L2026-0405",
        ),
        lineage=RecordLineage(
            schema_ref="forge://schemas/forge-wms/v0.1.0",
            adapter_id="forge-wms",
            adapter_version="0.1.0",
            transformation_chain=["collect"],
        ),
    ).model_dump(mode="json")


class TestHealthEndpoint:
    async def test_healthz(self, client: AsyncClient) -> None:
        response = await client.get("/healthz")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "healthy"
        assert data["service"] == "forge-curation"


class TestProductEndpoints:
    async def test_create_product(self, client: AsyncClient) -> None:
        response = await client.post(
            "/products",
            json={
                "name": "Production Context",
                "description": "Test product",
                "owner": "reh3376",
                "schema_ref": "forge://schemas/production-context/v1",
            },
        )
        assert response.status_code == 201
        data = response.json()
        assert data["name"] == "Production Context"
        assert data["status"] == "DRAFT"
        assert data["product_id"].startswith("dp-")

    async def test_list_products(self, client: AsyncClient) -> None:
        await client.post(
            "/products",
            json={
                "name": "A",
                "description": "...",
                "owner": "o",
                "schema_ref": "forge://schemas/test/v1",
            },
        )
        await client.post(
            "/products",
            json={
                "name": "B",
                "description": "...",
                "owner": "o",
                "schema_ref": "forge://schemas/test/v1",
            },
        )
        response = await client.get("/products")
        assert response.status_code == 200
        assert len(response.json()) == 2

    async def test_get_product(self, client: AsyncClient) -> None:
        create = await client.post(
            "/products",
            json={
                "name": "Test",
                "description": "...",
                "owner": "o",
                "schema_ref": "forge://schemas/test/v1",
            },
        )
        pid = create.json()["product_id"]
        response = await client.get(f"/products/{pid}")
        assert response.status_code == 200
        assert response.json()["name"] == "Test"

    async def test_get_product_not_found(self, client: AsyncClient) -> None:
        response = await client.get("/products/dp-nonexistent")
        assert response.status_code == 404

    async def test_publish_product(self, client: AsyncClient) -> None:
        create = await client.post(
            "/products",
            json={
                "name": "Test",
                "description": "...",
                "owner": "o",
                "schema_ref": "forge://schemas/test/v1",
            },
        )
        pid = create.json()["product_id"]
        response = await client.put(f"/products/{pid}/publish")
        assert response.status_code == 200
        assert response.json()["status"] == "PUBLISHED"

    async def test_publish_non_draft_fails(self, client: AsyncClient) -> None:
        create = await client.post(
            "/products",
            json={
                "name": "Test",
                "description": "...",
                "owner": "o",
                "schema_ref": "forge://schemas/test/v1",
            },
        )
        pid = create.json()["product_id"]
        await client.put(f"/products/{pid}/publish")
        response = await client.put(f"/products/{pid}/publish")
        assert response.status_code == 400


class TestCurateEndpoint:
    async def test_curate_records(self, client: AsyncClient) -> None:
        # Create product first
        create = await client.post(
            "/products",
            json={
                "name": "Test",
                "description": "...",
                "owner": "o",
                "schema_ref": "forge://schemas/test/v1",
            },
        )
        pid = create.json()["product_id"]

        # Curate records
        records = [_make_record_dict() for _ in range(5)]
        response = await client.post(
            "/curate",
            json={
                "product_id": pid,
                "records": records,
            },
        )
        assert response.status_code == 200
        data = response.json()
        assert data["input_count"] == 5
        assert data["output_count"] >= 1
        assert "normalize" in data["steps_applied"]

    @pytest.mark.parametrize("named", ["source", "lineage"])
    async def test_records_of_a_module_not_admitted_are_refused_before_anything_is_curated(
        self, client: AsyncClient, app: object, named: str
    ) -> None:
        """FB-256: a record whose source or lineage names a module the hub has not admitted in
        this process is refused, with its cause, before the product's pipeline runs."""
        create = await client.post(
            "/products",
            json={
                "name": "T",
                "description": "...",
                "owner": "o",
                "schema_ref": "forge://schemas/test/v1",
            },
        )
        pid = create.json()["product_id"]
        record = _make_record_dict()
        record[named]["adapter_id"] = "ghost-module"
        response = await client.post("/curate", json={"product_id": pid, "records": [record]})
        assert response.status_code == 409
        assert response.json()["detail"]["cause"] == "not-admitted"
        assert "ghost-module" in response.json()["detail"]["message"]
        assert app.state.curation_engine.runs == 0
        assert app.state.curation_engine.curated(pid) == []

    async def test_a_record_without_a_quality_is_refused_before_anything_is_curated(
        self, client: AsyncClient, app: object
    ) -> None:
        """FB-428: the record model has no default quality, so a record the route is given
        without one is refused with the field named, never curated as GOOD (found by its
        design review: the route stored the output of such a record as GOOD)."""
        create = await client.post(
            "/products",
            json={
                "name": "T",
                "description": "...",
                "owner": "o",
                "schema_ref": "forge://schemas/test/v1",
            },
        )
        pid = create.json()["product_id"]
        record = _make_record_dict()
        del record["value"]["quality"]
        response = await client.post("/curate", json={"product_id": pid, "records": [record]})
        assert response.status_code == 422
        located = [error["loc"] for error in response.json()["detail"]]
        assert ["body", "records", 0, "value", "quality"] in located
        assert app.state.curation_engine.runs == 0
        assert app.state.curation_engine.curated(pid) == []

    async def test_curate_unknown_product(self, client: AsyncClient) -> None:
        response = await client.post(
            "/curate",
            json={
                "product_id": "dp-nonexistent",
                "records": [_make_record_dict()],
            },
        )
        assert response.status_code == 404


class TestLineageEndpoint:
    async def test_get_lineage(self, client: AsyncClient) -> None:
        # Create product and curate
        create = await client.post(
            "/products",
            json={
                "name": "Test",
                "description": "...",
                "owner": "o",
                "schema_ref": "forge://schemas/test/v1",
            },
        )
        pid = create.json()["product_id"]

        records = [_make_record_dict() for _ in range(3)]
        await client.post(
            "/curate",
            json={
                "product_id": pid,
                "records": records,
            },
        )

        response = await client.get(f"/products/{pid}/lineage")
        assert response.status_code == 200
        lineage = response.json()
        assert len(lineage) >= 1
        assert lineage[0]["product_id"] == pid
        assert len(lineage[0]["steps"]) >= 1


class TestQualityEndpoint:
    async def test_no_quality_report(self, client: AsyncClient) -> None:
        response = await client.get("/products/dp-test/quality")
        assert response.status_code == 404


class TestCurationSpec:
    """Each product carries how it is curated; /curate runs that, not a fixed pipeline (FB-009)."""

    async def test_spec_round_trips_and_drives_curate(self, client: AsyncClient) -> None:
        created = await client.post(
            "/products",
            json={
                "name": "Peaks",
                "description": "...",
                "owner": "o",
                "schema_ref": "forge://schemas/curation/Peaks/v1",
                "source_adapters": ["forge-wms"],
                "curation": {"functions": ["max"], "time_window": "1hr", "normalize": False},
            },
        )
        assert created.status_code == 201, created.text
        product_id = created.json()["product_id"]
        spec = (await client.get(f"/products/{product_id}")).json()["curation"]
        assert spec == {
            "normalize": False,
            "time_window": "1hr",
            "group_by": ["equipment_id"],
            "functions": ["max"],
            "on_ingest": True,
        }

        curated = await client.post(
            "/curate", json={"product_id": product_id, "records": [_make_record_dict()]}
        )
        assert curated.status_code == 200, curated.text
        assert curated.json()["steps_applied"] == ["time_bucket_1hr", "aggregate_max"]

        window = await client.get(f"/products/{product_id}/curated")
        assert window.json()["count"] == 1
        assert window.json()["records"][0]["source"]["tag_path"].endswith("/max")
        assert (await client.get("/products/dp-nope/curated")).status_code == 404

    async def test_default_spec_when_omitted(self, client: AsyncClient) -> None:
        created = await client.post(
            "/products",
            json={
                "name": "A",
                "description": "...",
                "owner": "o",
                "schema_ref": "forge://schemas/t/v1",
            },
        )
        assert created.json()["curation"]["functions"] == ["AVG"]
        assert created.json()["curation"]["time_window"] == "5min"

    async def test_bad_spec_is_a_400(self, client: AsyncClient) -> None:
        created = await client.post(
            "/products",
            json={
                "name": "A",
                "description": "...",
                "owner": "o",
                "schema_ref": "forge://schemas/t/v1",
                "curation": {"time_window": "7min"},
            },
        )
        assert created.status_code == 400 and "unknown time_window" in created.text
