"""The endpoints that drive a spoke sit behind the hub's auth once it is enabled (FB-063)."""

from __future__ import annotations

import os
from unittest.mock import patch

import pytest
from httpx import ASGITransport, AsyncClient
from tests.admission_specs import specs_stating

from forge_core.link.spoke_callback import CALLBACK_PARAM, WriteDispatcher
from forge_core.link.spoke_client import InMemoryChannel
from forge_core.models.adapter import (
    AdapterCapabilities,
    AdapterManifest,
    DataContract,
    TimeGovernance,
)
from forge_hub.admission import Door
from forge_hub.api.main import create_app
from forge_hub.gateway.auth import configure_auth
from forge_hub.gateway.models import AuthConfig
from forge_hub.storage.config import StorageConfig

OPS = {"X-API-Key": "ops-key"}
VIEW = {"X-API-Key": "view-key"}


class FakeSpoke:
    async def write(self, adapter_id, session_id, tag_path, value, confirm):
        return {"success": True, "message": "ok", "readback": None}

    async def discover(self, adapter_id, session_id):
        return {"tags": [{"tag_path": "mes.changeover.cooker.request", "data_type": "object"}]}

    async def subscribe(self, adapter_id, session_id, tags):
        yield {"subscription_id": "sub-1"}

    async def unsubscribe(self, adapter_id, session_id, subscription_id):
        return {"success": True, "message": "ended"}


MANIFEST = AdapterManifest(
    adapter_id="forge-mes",
    name="MES",
    version="0.1.0",
    tier="MES_MOM",
    protocol="grpc",
    capabilities=AdapterCapabilities(read=True, write=True),
    data_contract=DataContract(schema_ref="forge://schemas/forge-mes/v0.1.0"),
    time_governance=TimeGovernance(
        time_source="hub-ntp",
        sync_protocol="ntp",
        source_timestamp_origin="server",
        tolerance_class="it-lan",
    ),
)


@pytest.fixture()
def app(tmp_path):
    env = {
        "FORGE_GRPC_ENABLED": "false",
        "FORGE_AUTH_ENABLED": "true",
        "FORGE_API_KEYS": "ops-key:ops:operator,view-key:viewer:viewer",
    }
    with patch.dict(os.environ, env):
        application = create_app(
            storage_config=StorageConfig(), spec_source=specs_stating(tmp_path, MANIFEST)
        )
    dispatcher: WriteDispatcher = application.state.write_dispatcher

    async def factory(url: str):
        return InMemoryChannel(FakeSpoke())

    dispatcher._channel_factory = factory
    # admitted by the app's own decision, on approved specs that state its manifest (D-18)
    registry = application.state.adapter_registry
    registry.register(registry.admissions.admit(MANIFEST, Door.REST_REGISTER))
    dispatcher.register_callback("forge-mes", "sess-1", {CALLBACK_PARAM: "mes-backend:50052"})
    yield application
    # The gateway config is process-global: put the kill-switch back for other tests.
    configure_auth(AuthConfig(enabled=False))


@pytest.fixture()
async def client(app):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        yield ac
    await app.state.subscriptions.close()


async def test_write_path_requires_the_adapters_write_scope(client) -> None:
    body = {"tag_path": "mes.changeover.cooker.request", "value": {"requestedBy": "ot"}}
    assert (await client.post("/v1/adapters/forge-mes/write", json=body)).status_code == 401
    denied = await client.post("/v1/adapters/forge-mes/write", json=body, headers=VIEW)
    assert denied.status_code == 403 and "adapters:write" in denied.json()["detail"]
    allowed = await client.post("/v1/adapters/forge-mes/write", json=body, headers=OPS)
    assert allowed.status_code == 200 and allowed.json()["success"] is True

    backfill = {"start_time": "2026-06-01T00:00:00Z", "end_time": "2026-06-02T00:00:00Z"}
    assert (await client.post("/v1/adapters/forge-mes/backfill", json=backfill)).status_code == 401
    assert (
        await client.post("/v1/adapters/forge-mes/backfill", json=backfill, headers=VIEW)
    ).status_code == 403

    assert (await client.post("/v1/adapters/forge-mes/subscriptions", json={})).status_code == 401
    opened = await client.post("/v1/adapters/forge-mes/subscriptions", json={}, headers=OPS)
    assert opened.status_code == 200
    sid = opened.json()["subscription_id"]
    assert (await client.delete(f"/v1/adapters/forge-mes/subscriptions/{sid}")).status_code == 401
    assert (
        await client.delete(f"/v1/adapters/forge-mes/subscriptions/{sid}", headers=VIEW)
    ).status_code == 403
    assert (
        await client.delete(f"/v1/adapters/forge-mes/subscriptions/{sid}", headers=OPS)
    ).status_code == 200


async def test_registering_and_ingesting_need_their_scopes(client) -> None:
    """Both change state, so each names its permission and asks for it at one check point,
    as the routes that drive a spoke do (role security built in; D-18, FB-256)."""
    body = MANIFEST.model_dump(mode="json")
    assert (await client.post("/v1/adapters/register", json=body)).status_code == 401
    denied = await client.post("/v1/adapters/register", json=body, headers=VIEW)
    assert denied.status_code == 403 and "adapters:register" in denied.json()["detail"]
    assert (await client.post("/v1/adapters/register", json=body, headers=OPS)).status_code == 200
    reading = {"tag": "t", "value": 1, "timestamp": "2026-12-01T00:00:00Z"}
    batch = {"adapter_id": "forge-mes", "records": [reading]}
    assert (await client.post("/v1/records", json=batch)).status_code == 401
    denied = await client.post("/v1/records", json=batch, headers=VIEW)
    assert denied.status_code == 403 and "records:write" in denied.json()["detail"]
    assert (await client.post("/v1/records", json=batch, headers=OPS)).status_code == 200


async def test_reads_stay_open(client) -> None:
    # Read endpoints keep the behaviour they had (FB-007 tracks protecting the rest of the API).
    assert (await client.get("/v1/adapters")).status_code == 200
    assert (await client.get("/v1/adapters/forge-mes/tags")).status_code == 200
    assert (await client.get("/v1/writes")).json()["token_param"] == "grpc_callback_token"
    assert (await client.get("/v1/adapters/forge-mes/subscriptions")).status_code == 200


async def test_context_writes_need_context_write_and_schema_writes_need_schemas_write(
    client,
) -> None:
    """The hub-served services (FB-001) guard their state changes with a scope each."""
    equipment = {"equipment_id": "COOK-01", "name": "Cooker 1", "site": "WHK", "area": "Cook"}
    assert (await client.post("/v1/context/equipment", json=equipment)).status_code == 401
    denied = await client.post("/v1/context/equipment", json=equipment, headers=VIEW)
    assert denied.status_code == 403 and "context:write" in denied.json()["detail"]
    # Operators run the plant: equipment, batches and modes are theirs to set.
    allowed = await client.post("/v1/context/equipment", json=equipment, headers=OPS)
    assert allowed.status_code == 201
    mode = {"equipment_id": "COOK-01", "mode": "PRODUCTION", "source": "test"}
    assert (await client.post("/v1/context/modes", json=mode, headers=VIEW)).status_code == 403
    assert (await client.post("/v1/context/modes", json=mode, headers=OPS)).status_code == 201
    assert (await client.delete("/v1/context/equipment/COOK-01", headers=VIEW)).status_code == 403
    assert (await client.delete("/v1/context/equipment/COOK-01", headers=OPS)).status_code == 204

    schema = {
        "schema_id": "forge://schemas/test/A",
        "name": "A",
        "schema_type": "adapter_output",
        "schema_json": {"type": "object"},
    }
    assert (await client.post("/v1/schemas", json=schema)).status_code == 401
    denied = await client.post("/v1/schemas", json=schema, headers=VIEW)
    assert denied.status_code == 403 and "schemas:write" in denied.json()["detail"]
    # Schema changes stay with admin until the role model lands (D-1, FB-007).
    assert (await client.post("/v1/schemas", json=schema, headers=OPS)).status_code == 403
    deleted = await client.delete("/v1/schemas/forge://schemas/test/A", headers=OPS)
    assert deleted.status_code == 403


async def test_hub_served_reads_and_computations_stay_open(client) -> None:
    # Reads, enrichment, shift resolution, compatibility checks and diffs take any
    # authenticated caller; FB-007 tracks the rest of the API's protection.
    assert (await client.get("/v1/schemas", headers=VIEW)).status_code == 200
    assert (await client.get("/v1/context/equipment?site=WHK", headers=VIEW)).status_code == 200
    enrich = await client.post("/v1/context/enrich", json={"equipment_id": "X"}, headers=VIEW)
    assert enrich.status_code == 200
    # The shift route is reached by any authenticated caller; this hub was given no calendar
    # to answer from, and says that (FB-375), which is not a refusal of the caller.
    shift = {"at": "2026-06-01T10:00:00Z"}
    resolved = await client.post("/v1/context/shifts/resolve", json=shift, headers=VIEW)
    assert resolved.status_code == 503 and "shift calendar" in resolved.text
    # Without a credential the hub still says who may call once auth is on.
    assert (await client.get("/v1/schemas")).status_code == 200


async def test_info_reports_that_authentication_is_on(client) -> None:
    """FB-291: authentication's state is on the API, never silent."""
    info = (await client.get("/v1/info", headers={"X-API-Key": "view-key"})).json()
    assert info["auth"]["enabled"] is True
    assert info["auth"]["anonymous_administrator"] is False
    assert info["auth"]["api_keys"] == 2


async def test_an_ambiguous_flag_stops_the_hub_before_it_serves() -> None:
    """FB-291: ``FORGE_AUTH_ENABLED=enabled`` used to mean off; now the hub refuses to start."""
    from forge_core.coerce import AmbiguousValueError

    env = {"FORGE_GRPC_ENABLED": "false", "FORGE_AUTH_ENABLED": "enabled"}
    with (
        patch.dict(os.environ, env),
        pytest.raises(AmbiguousValueError, match="FORGE_AUTH_ENABLED"),
    ):
        create_app(storage_config=StorageConfig())
    configure_auth(AuthConfig(enabled=False))
