"""The hub's own alarms, listed and acknowledged (FB-420 part 1).

The ISA-18.2 engine moved into forge-core so the hub can raise alarms of its own
(``docs/decisions/unreliable-data-alerts.md``). Each route names the permission it needs and
asks for it at the one check point, and an acknowledgement records the signed-in person, not
a name the caller types (FB-369).
"""

from __future__ import annotations

import os
from unittest.mock import patch

from httpx import ASGITransport, AsyncClient

from forge_core.alarming import AlarmEngine
from forge_core.alarming.models import AlarmType
from forge_hub.api.main import create_app
from forge_hub.gateway.auth import configure_auth
from forge_hub.gateway.models import AuthConfig
from forge_hub.storage.config import StorageConfig

ADMIN = {"X-API-Key": "admin-key"}
VIEW = {"X-API-Key": "view-key"}


def an_app(**env: str):
    with patch.dict(os.environ, {"FORGE_GRPC_ENABLED": "false", **env}):
        return create_app(storage_config=StorageConfig(), alarm_engine=AlarmEngine())


async def raise_one(app) -> str:
    return await app.state.alarm_engine.trigger_alarm(
        name="RELIABILITY device:PACK01",
        tag_path="reliability/device:PACK01",
        priority="HIGH",
        description="the clock moved +0.4 s between two readings",
        alarm_type=AlarmType.COMMUNICATION,
    )


async def test_the_hubs_alarms_are_listed_and_acknowledged_once() -> None:
    app = an_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://hub") as hub:
        assert (await hub.get("/v1/alarms")).json() == {"alarms": []}
        alarm_id = await raise_one(app)
        (listed,) = (await hub.get("/v1/alarms")).json()["alarms"]
        assert listed["alarm_id"] == alarm_id and listed["state"] == "ACTIVE_UNACK"
        acked = await hub.post(f"/v1/alarms/{alarm_id}/acknowledge")
        assert acked.status_code == 200
        assert acked.json()["alarm"]["state"] == "ACTIVE_ACK"
        assert acked.json()["alarm"]["ack_operator"]  # the signed-in person, never empty
        again = await hub.post(f"/v1/alarms/{alarm_id}/acknowledge")
        assert again.status_code == 409 and "ACTIVE_ACK" in again.json()["detail"]
        assert (await hub.post("/v1/alarms/nope/acknowledge")).status_code == 404


async def test_each_alarm_route_names_its_permission() -> None:
    app = an_app(
        FORGE_AUTH_ENABLED="true",
        FORGE_API_KEYS="admin-key:alice:admin,view-key:victor:viewer",
    )
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://hub") as hub:
            alarm_id = await raise_one(app)
            assert (await hub.get("/v1/alarms")).status_code == 401
            denied = await hub.get("/v1/alarms", headers=VIEW)
            assert denied.status_code == 403 and "alarms:read" in denied.json()["detail"]
            denied = await hub.post(f"/v1/alarms/{alarm_id}/acknowledge", headers=VIEW)
            assert denied.status_code == 403 and "alarms:acknowledge" in denied.json()["detail"]
            acked = await hub.post(f"/v1/alarms/{alarm_id}/acknowledge", headers=ADMIN)
            assert acked.status_code == 200 and acked.json()["alarm"]["ack_operator"] == "alice"
    finally:
        configure_auth(AuthConfig(enabled=False))  # the gateway config is process-global
