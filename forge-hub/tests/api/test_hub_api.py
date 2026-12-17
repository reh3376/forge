"""Tests for the Forge Hub API (forge_hub.api.main).

Uses ASGI transport (no network) to test all REST endpoints.
gRPC is disabled in tests to avoid port binding.

Test categories:
1. Health endpoints (/healthz, /readyz, /v1/health)
2. Adapter registry (/v1/adapters), with modules registered at gRPC Register
3. The retired REST register and REST ingest (FB-123)
4. Platform info (/v1/info)
5. Curation mount (/curation/healthz)
6. Context Engine and Schema Registry served by the hub (FB-001)

A module registers and sends records only over gRPC (A-1): the tests that need a module admitted
run the app with its link server and register it there (``tests.admission_specs``).
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from tests.admission_specs import (
    LINK_SERVER,
    admitted_as_stated,
    register_over_grpc,
    running,
    specs_stating,
)
from tests.contract_releases import releases_for_tests

from forge_core.models.adapter import (
    AdapterCapabilities,
    AdapterManifest,
    AdapterState,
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
from forge_hub import fxts as hub_fxts
from forge_hub.api.main import _AdapterRegistry, create_app
from forge_hub.storage.config import StorageConfig

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


#: The modules these tests register, each on approved specs that state what its manifest
#: states: the hub admits a module only so (D-18, FB-256).
REGISTERED = ("forge-wms", "forge-mes", "forge-cmms", "forge-integ-erp-netsuite")


@pytest.fixture()
def app(tmp_path):
    """Create a test Hub API app with gRPC disabled."""
    specs = specs_stating(tmp_path, *(_manifest(aid) for aid in REGISTERED))
    with patch.dict(os.environ, {"FORGE_GRPC_ENABLED": "false"}):
        return create_app(
            storage_config=StorageConfig(), spec_source=specs, release_source=releases_for_tests()
        )


@pytest.fixture()
async def client(app):
    """Async test client using ASGI transport."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


@pytest.fixture()
async def hub(tmp_path):
    """The app running with its link server, and a client of its REST API: for the tests that
    register a module, which a module does only at gRPC Register (A-1, FB-123)."""
    specs = specs_stating(tmp_path, *(_manifest(aid) for aid in REGISTERED))
    with patch.dict(os.environ, LINK_SERVER):
        application = create_app(
            storage_config=StorageConfig(), spec_source=specs, release_source=releases_for_tests()
        )
    transport = ASGITransport(app=application)
    async with running(application), AsyncClient(transport=transport, base_url="http://t") as ac:
        yield application, ac


def _make_manifest(adapter_id: str = "forge-wms") -> dict:
    """Build a minimal adapter manifest for testing."""
    return AdapterManifest(
        adapter_id=adapter_id,
        name=f"Test {adapter_id}",
        version="1.0.0",
        type="INGESTION",
        tier="MES_MOM",
        protocol="grpc",
        capabilities=AdapterCapabilities(
            read=True,
            write=False,
            subscribe=True,
            backfill=True,
            discover=True,
        ),
        data_contract=DataContract(
            schema_ref=f"forge://schemas/{adapter_id}/v1",
            output_format="contextual_record",
            context_fields=["event_type", "equipment_id"],
        ),
        connection_params=[],
        auth_methods=["bearer_token"],
        health_check_interval_ms=15000,
        # the module declares that Forge's read time may stand in for a source stamp
        # (FB-088), in the FACTS time_governance section (FB-090)
        time_governance=TimeGovernance(
            time_source="hub-ntp",
            sync_protocol="ntp",
            source_timestamp_origin="forge",
            tolerance_class="it-lan",
        ),
    ).model_dump(mode="json")


def _manifest(adapter_id: str = "forge-wms") -> AdapterManifest:
    return AdapterManifest.model_validate(_make_manifest(adapter_id))


# ---------------------------------------------------------------------------
# Health Endpoints
# ---------------------------------------------------------------------------


class TestHealthEndpoints:
    @pytest.mark.asyncio
    async def test_healthz_returns_alive(self, client):
        resp = await client.get("/healthz")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "alive"
        assert data["service"] == "forge-hub-api"

    @pytest.mark.asyncio
    async def test_v1_health_returns_components(self, client):
        """v1/health probes infrastructure — in tests, all will be unreachable."""
        resp = await client.get("/v1/health")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] in ("healthy", "degraded", "unhealthy")
        assert "uptime_seconds" in data
        # Every compose-stack component is probed (RabbitMQ and the object store since FB-006),
        # and every hub says whether it has read its kept clock judgements (FB-460).
        assert set(data["components"]) == {
            "postgres",
            "timescaledb",
            "neo4j",
            "redis",
            "kafka",
            "rabbitmq",
            "object-store",
            "clock-judgements",
        }

    @pytest.mark.asyncio
    async def test_readyz_returns_status(self, client):
        resp = await client.get("/readyz")
        # In tests without infra, this could be 200 or 503
        assert resp.status_code in (200, 503)


# ---------------------------------------------------------------------------
# Adapter Registry
# ---------------------------------------------------------------------------


class TestAdapterRegistry:
    @pytest.mark.asyncio
    async def test_list_empty(self, client):
        resp = await client.get("/v1/adapters")
        assert resp.status_code == 200
        assert resp.json() == []

    @pytest.mark.asyncio
    async def test_a_module_registered_at_grpc_register_is_listed_as_admitted(self, hub):
        app, client = hub
        session_id = await register_over_grpc(app, _manifest("forge-wms"))
        assert session_id
        adapters = (await client.get("/v1/adapters")).json()
        assert [(a["adapter_id"], a["admitted"]) for a in adapters] == [("forge-wms", True)]

    @pytest.mark.asyncio
    async def test_list_after_register(self, hub):
        app, client = hub
        await register_over_grpc(app, _manifest("forge-mes"))

        resp = await client.get("/v1/adapters")
        assert resp.status_code == 200
        adapters = resp.json()
        assert len(adapters) >= 1
        ids = [a["adapter_id"] for a in adapters]
        assert "forge-mes" in ids

    @pytest.mark.asyncio
    async def test_adapter_health_not_found(self, client):
        resp = await client.get("/v1/adapters/nonexistent/health")
        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_adapter_health_after_register(self, hub):
        app, client = hub
        await register_over_grpc(app, _manifest("forge-integ-erp-netsuite"))

        resp = await client.get("/v1/adapters/forge-integ-erp-netsuite/health")
        assert resp.status_code == 200
        data = resp.json()
        assert data["adapter_id"] == "forge-integ-erp-netsuite"
        assert data["state"] == "REGISTERED"

    @pytest.mark.asyncio
    async def test_register_multiple_adapters(self, hub):
        app, client = hub
        for aid in ["forge-wms", "forge-mes", "forge-cmms"]:
            await register_over_grpc(app, _manifest(aid))

        resp = await client.get("/v1/adapters")
        assert len(resp.json()) == 3


# ---------------------------------------------------------------------------
# The REST register and the REST ingest are retired (FB-123)
# ---------------------------------------------------------------------------


class TestRetiredRoutes:
    @pytest.mark.asyncio
    async def test_the_rest_register_and_the_rest_ingest_are_gone(self, app, client):
        """A module registers and sends records only over gRPC (A-1). No route is left at
        ``POST /v1/adapters/register``; ``/v1/records`` answers only the read."""
        register = await client.post("/v1/adapters/register", json=_make_manifest("forge-wms"))
        assert register.status_code == 404
        ingest = await client.post(
            "/v1/records", json={"adapter_id": "forge-wms", "records": [{"value": 1}]}
        )
        assert ingest.status_code == 405 and ingest.headers["allow"] == "GET"
        served = _served(app)
        assert ("POST", "/v1/adapters/register") not in served
        assert ("POST", "/v1/records") not in served
        assert {("GET", "/v1/records"), ("GET", "/v1/records/latest")} <= served
        assert app.state.adapter_registry.list_all() == []


# ---------------------------------------------------------------------------
# Platform Info
# ---------------------------------------------------------------------------


class TestPlatformInfo:
    @pytest.mark.asyncio
    async def test_info_endpoint(self, client):
        resp = await client.get("/v1/info")
        assert resp.status_code == 200
        data = resp.json()
        assert data["platform"] == "forge"
        assert data["version"] == "0.1.0"
        assert "grpc_port" in data
        assert "grpc_enabled" in data

    @pytest.mark.asyncio
    async def test_info_reflects_adapter_count(self, hub):
        app, client = hub
        for aid in ["forge-wms", "forge-mes"]:
            await register_over_grpc(app, _manifest(aid))

        resp = await client.get("/v1/info")
        assert resp.json()["adapters_registered"] == 2
        assert resp.json()["admission"]["admitted"] == ["forge-mes", "forge-wms"]


# ---------------------------------------------------------------------------
# Curation Mount
# ---------------------------------------------------------------------------


class TestCurationMount:
    @pytest.mark.asyncio
    async def test_curation_healthz(self, client):
        """Verify the curation sub-app is mounted."""
        resp = await client.get("/curation/healthz")
        assert resp.status_code == 200
        data = resp.json()
        assert data["service"] == "forge-curation"


# ---------------------------------------------------------------------------
# Curation on ingest (FB-009)
# ---------------------------------------------------------------------------


def _temperature(value: float, minute: int) -> ContextualRecord:
    """A forge-wms record, as the module sends it over gRPC."""
    return ContextualRecord(
        source=RecordSource(adapter_id="forge-wms", system="forge-wms", tag_path="temp"),
        timestamp=RecordTimestamp(source_time=datetime(2026, 6, 1, 12, minute, tzinfo=UTC)),
        value=RecordValue(raw=value, data_type="float64", quality=QualityCode.GOOD),
        context=RecordContext(equipment_id="FERM-01", extra={"event_type": "reading"}),
        lineage=RecordLineage(
            schema_ref="forge://schemas/forge-wms/v1",
            adapter_id="forge-wms",
            adapter_version="1.0.0",
        ),
    )


class TestCurationOnIngest:
    @pytest.mark.asyncio
    async def test_ingested_records_curate_the_published_products_they_feed(self, hub):
        """Records a module sends over gRPC curate the products they feed, through the hub
        app's one pipeline (FB-009); sent over REST until FB-123."""
        app, client = hub
        created = await client.post(
            "/curation/products",
            json={
                "name": "Temperatures",
                "description": "5-minute averages",
                "owner": "reh3376",
                "schema_ref": "forge://schemas/curation/Temperatures/v1",
                "source_adapters": ["forge-wms"],
            },
        )
        product_id = created.json()["product_id"]
        assert (await client.put(f"/curation/products/{product_id}/publish")).status_code == 200

        await register_over_grpc(
            app, _manifest("forge-wms"), [_temperature(70.0, 0), _temperature(74.0, 1)]
        )
        log = (await client.get("/v1/adapters/forge-wms/ingest-log")).json()
        assert [(row["accepted"], row["persisted"]) for row in log] == [(2, 2)]

        window = await client.get(f"/curation/products/{product_id}/curated")
        assert window.json()["count"] == 1
        assert window.json()["records"][0]["value"]["raw"] == 72.0
        assert app.state.curation_engine.describe()["products"] == {product_id: 1}
        assert (await client.get("/v1/info")).status_code == 200


# ---------------------------------------------------------------------------
# Context Engine and Schema Registry served by the hub (FB-001)
# ---------------------------------------------------------------------------

FATS_SPECS = sorted(hub_fxts.specs_dir("fats").glob("*.json"))


def _served(app) -> set[tuple[str, str]]:
    """Every (METHOD, path) the hub's OpenAPI document declares.

    The OpenAPI document is the hub's published contract and names paths the
    way FATS does (``{schema_id}``, no converter); reading it also keeps the
    test independent of how FastAPI nests included routers internally.
    """
    paths = app.openapi()["paths"]
    return {(method.upper(), path) for path, operations in paths.items() for method in operations}


class TestHubServedServices:
    @pytest.mark.asyncio
    async def test_schema_registry_answers_under_the_hub(self, client):
        body = {
            "schema_id": "forge://schemas/forge-mes/Lot",
            "name": "Lot",
            "schema_type": "adapter_output",
            "schema_json": {"type": "object", "properties": {"lot_id": {"type": "string"}}},
        }
        created = await client.post("/v1/schemas", json=body)
        assert created.status_code == 201, created.text
        assert created.json()["latest_version"] == 1

        listed = await client.get("/v1/schemas")
        assert listed.json()["total"] == 1
        fetched = await client.get("/v1/schemas/forge://schemas/forge-mes/Lot")
        assert fetched.status_code == 200 and fetched.json()["name"] == "Lot"
        versions = await client.get("/v1/schemas/forge://schemas/forge-mes/Lot/versions")
        assert [v["version"] for v in versions.json()] == [1]
        assert (await client.delete("/v1/schemas/forge://schemas/forge-mes/Lot")).status_code == 204
        assert (await client.get("/v1/schemas/forge://schemas/forge-mes/Lot")).status_code == 404

    @pytest.mark.asyncio
    async def test_context_engine_answers_under_the_hub(self, client):
        equipment = {
            "equipment_id": "COOK-01",
            "name": "Cooker 1",
            "site": "WHK-Main",
            "area": "Cooking",
            "equipment_type": "cooker",
        }
        assert (await client.post("/v1/context/equipment", json=equipment)).status_code == 201
        mode = {"equipment_id": "COOK-01", "mode": "PRODUCTION", "source": "test"}
        assert (await client.post("/v1/context/modes", json=mode)).status_code == 201
        bad_mode = {"equipment_id": "COOK-01", "mode": "production"}
        assert (await client.post("/v1/context/modes", json=bad_mode)).status_code == 422

        enriched = await client.post("/v1/context/enrich", json={"equipment_id": "COOK-01"})
        assert enriched.status_code == 200, enriched.text
        data = enriched.json()
        assert data["site"] == "WHK-Main" and data["area"] == "Cooking"
        assert data["operating_mode"] == "PRODUCTION"
        assert "site" in data["fields_added"]

        listed = await client.get("/v1/context/equipment", params={"site": "WHK-Main"})
        assert [e["equipment_id"] for e in listed.json()] == ["COOK-01"]
        assert (await client.delete("/v1/context/equipment/COOK-01")).status_code == 204
        assert (await client.get("/v1/context/equipment/COOK-01")).status_code == 404

    @pytest.mark.asyncio
    async def test_services_are_isolated_per_app(self, app, client):
        """Each hub app owns its stores: nothing leaks between two apps."""
        body = {
            "schema_id": "forge://schemas/test/A",
            "name": "A",
            "schema_type": "adapter_output",
            "schema_json": {"type": "object"},
        }
        assert (await client.post("/v1/schemas", json=body)).status_code == 201
        with patch.dict(os.environ, {"FORGE_GRPC_ENABLED": "false"}):
            other = create_app(storage_config=StorageConfig())
        async with AsyncClient(transport=ASGITransport(app=other), base_url="http://t") as ac:
            assert (await ac.get("/v1/schemas")).json()["total"] == 0

    @pytest.mark.asyncio
    async def test_the_factory_stores_back_the_served_registries(self):
        """With a storage factory, the hub persists through its stores (FB-005)."""
        from forge_hub.context.equipment import InMemoryEquipmentStore
        from forge_hub.context.models import Equipment
        from forge_hub.ingest import IngestPipeline
        from forge_hub.registry.models import SchemaMetadata, SchemaType
        from forge_hub.registry.store import InMemorySchemaStore
        from forge_hub.storage.adapter_registry import InMemoryAdapterRegistryStore
        from forge_hub.storage.factory import StorageFactory

        schemas = InMemorySchemaStore()
        seeded = SchemaMetadata(
            schema_id="forge://schemas/seeded/A", name="A", schema_type=SchemaType.ADAPTER_OUTPUT
        )
        seeded.add_version({"type": "object"})
        await schemas.save(seeded)
        equipment = InMemoryEquipmentStore()
        await equipment.save(Equipment(equipment_id="SEED-01", name="Seeded", site="WHK"))

        factory = MagicMock(spec=StorageFactory)
        factory.schema_store.return_value = schemas
        factory.equipment_store.return_value = equipment
        with patch.dict(os.environ, {"FORGE_GRPC_ENABLED": "false"}):
            app = create_app(
                storage_config=StorageConfig(),
                storage_factory=factory,
                ingest_pipeline=IngestPipeline(),
                adapter_registry_store=InMemoryAdapterRegistryStore(),
            )
        factory.schema_store.assert_called_once_with()
        factory.equipment_store.assert_called_once_with()
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as ac:
            listed = await ac.get("/v1/schemas")
            assert [s["schema_id"] for s in listed.json()["schemas"]] == [
                "forge://schemas/seeded/A"
            ]
            found = await ac.get("/v1/context/equipment/SEED-01")
            assert found.status_code == 200 and found.json()["site"] == "WHK"

    @pytest.mark.asyncio
    async def test_info_names_the_served_services(self, client):
        services = (await client.get("/v1/info")).json()["services"]
        assert services == {
            "context": "/v1/context",
            "schemas": "/v1/schemas",
            "curation": "/curation",
        }

    def test_every_fats_spec_names_a_route_the_hub_serves(self, app):
        """A FATS spec declares an endpoint that MUST exist; the hub serves all 26 (the specs
        of the REST register and the REST ingest went with their routes, FB-123)."""
        served = _served(app)
        missing = []
        for spec_file in FATS_SPECS:
            spec = json.loads(spec_file.read_text())
            if (spec["method"], spec["endpoint"]) not in served:
                missing.append(f"{spec['method']} {spec['endpoint']} ({spec_file.name})")
        assert missing == []
        assert len(FATS_SPECS) == 26

    def test_every_context_and_registry_route_has_a_fats_spec(self, app):
        declared = set()
        for spec_file in FATS_SPECS:
            spec = json.loads(spec_file.read_text())
            declared.add((spec["method"], spec["endpoint"]))
        hub_served = {
            (method, path)
            for method, path in _served(app)
            if path.startswith(("/v1/context", "/v1/schemas"))
        }
        assert hub_served <= declared, sorted(hub_served - declared)
        assert len(hub_served) == 21


# ---------------------------------------------------------------------------
# _AdapterRegistry (unit tests)
# ---------------------------------------------------------------------------


#: The unit tests' manifests declare their time governance: a hub refuses one that does not.
GOVERNED = TimeGovernance(
    time_source="hub-ntp",
    sync_protocol="ntp",
    source_timestamp_origin="forge",
    tolerance_class="it-lan",
)


class TestAdapterRegistryUnit:
    def test_register_and_list(self, tmp_path):
        reg = _AdapterRegistry()
        manifest = AdapterManifest(
            adapter_id="test-1",
            name="Test One",
            version="1.0.0",
            type="INGESTION",
            tier="MES_MOM",
            protocol="grpc",
            capabilities=AdapterCapabilities(
                read=True,
                write=False,
                subscribe=False,
                backfill=False,
                discover=False,
            ),
            data_contract=DataContract(
                schema_ref="forge://schemas/test/v1",
                output_format="contextual_record",
                context_fields=["event_type"],
            ),
            connection_params=[],
            auth_methods=[],
            health_check_interval_ms=10000,
            time_governance=GOVERNED,
        )
        reg.register(admitted_as_stated(tmp_path, manifest))
        items = reg.list_all()
        assert len(items) == 1
        assert items[0].adapter_id == "test-1"
        assert items[0].state == "REGISTERED"
        assert items[0].admitted is True

    def test_get_health_unknown(self):
        reg = _AdapterRegistry()
        assert reg.get_health("nonexistent") is None

    def test_get_manifest_unknown(self):
        reg = _AdapterRegistry()
        assert reg.get_manifest("nonexistent") is None

    def test_register_sets_health(self, tmp_path):
        reg = _AdapterRegistry()
        manifest = AdapterManifest(
            adapter_id="test-2",
            name="Test Two",
            version="1.0.0",
            type="INGESTION",
            tier="MES_MOM",
            protocol="rest",
            capabilities=AdapterCapabilities(
                read=True,
                write=False,
                subscribe=False,
                backfill=False,
                discover=False,
            ),
            data_contract=DataContract(
                schema_ref="forge://schemas/test/v1",
                output_format="contextual_record",
                context_fields=[],
            ),
            connection_params=[],
            auth_methods=[],
            health_check_interval_ms=10000,
            time_governance=GOVERNED,
        )
        reg.register(admitted_as_stated(tmp_path, manifest))
        health = reg.get_health("test-2")
        assert health is not None
        assert health.adapter_id == "test-2"
        assert health.state == AdapterState.REGISTERED
