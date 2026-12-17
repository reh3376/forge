"""REST write-back: POST /v1/adapters/{id}/write, /tags, /v1/writes (FB-054).

A module is admitted by gRPC Register on the app's own link server (A-1, FB-123)."""

from __future__ import annotations

import os
from typing import Any
from unittest.mock import patch

import pytest
from httpx import ASGITransport, AsyncClient
from tests.admission_specs import LINK_SERVER, register_over_grpc, running, specs_stating
from tests.contract_releases import releases_for_tests

from forge_core.link.spoke_callback import CALLBACK_PARAM, WriteDispatcher
from forge_core.link.spoke_client import InMemoryChannel
from forge_core.models.adapter import (
    AdapterCapabilities,
    AdapterManifest,
    DataContract,
    TimeGovernance,
)
from forge_hub.api.main import create_app
from forge_hub.storage.config import StorageConfig


def _manifest(adapter_id: str = "forge-mes", *, write: bool = True) -> AdapterManifest:
    return AdapterManifest(
        adapter_id=adapter_id,
        name=f"Test {adapter_id}",
        version="0.1.0",
        tier="MES_MOM",
        protocol="grpc",
        capabilities=AdapterCapabilities(read=True, write=write),
        data_contract=DataContract(schema_ref=f"forge://schemas/{adapter_id}/v0.1.0"),
        time_governance=TimeGovernance(
            time_source="hub-ntp",
            sync_protocol="ntp",
            source_timestamp_origin="server",
            tolerance_class="it-lan",
        ),
    )


class FakeSpoke:
    def __init__(self) -> None:
        self.writes: list[dict[str, Any]] = []
        self.down = False
        self.readback: Any = None

    async def write(self, adapter_id, session_id, tag_path, value, confirm):
        if self.down:
            raise ConnectionError("unreachable")
        self.writes.append({"tag_path": tag_path, "value": value, "confirm": confirm})
        answer = {"success": value != "bad", "message": "ok" if value != "bad" else "refused"}
        if self.readback is not None:
            answer["readback"] = self.readback
        return answer

    async def discover(self, adapter_id, session_id):
        return {"tags": [{"tag_path": "mes.changeover.cooker.request", "data_type": "object"}]}


@pytest.fixture()
def spoke() -> FakeSpoke:
    return FakeSpoke()


@pytest.fixture()
def app(spoke: FakeSpoke, tmp_path):
    async def factory(url: str):
        return InMemoryChannel(spoke)

    # the hub admits a module only on approved specs its manifest is held to (D-18): a writer,
    # and a module whose spec grants no write
    specs = specs_stating(tmp_path, _manifest("forge-mes"), _manifest("forge-wms", write=False))
    with patch.dict(os.environ, LINK_SERVER):
        application = create_app(
            storage_config=StorageConfig(), spec_source=specs, release_source=releases_for_tests()
        )
        # Use the app's own capability gate but an in-memory channel.
        default: WriteDispatcher = application.state.write_dispatcher
        default._channel_factory = factory
        return application


@pytest.fixture()
async def client(app):
    transport = ASGITransport(app=app)
    async with running(app), AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


def _callback(app, adapter_id: str = "forge-mes") -> None:
    """The write-back address the module's session advertises on Configure."""
    app.state.write_dispatcher.register_callback(
        adapter_id, "sess-1", {CALLBACK_PARAM: "mes-backend:50052"}
    )


async def _register_with_callback(app, adapter_id="forge-mes", *, write=True) -> None:
    await register_over_grpc(app, _manifest(adapter_id, write=write))
    _callback(app, adapter_id)


async def test_write_round_trip_and_stats(client, app, spoke: FakeSpoke) -> None:
    await _register_with_callback(app)
    resp = await client.post(
        "/v1/adapters/forge-mes/write",
        json={"tag_path": "mes.changeover.cooker.request", "value": {"requestedBy": "ot"}},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["success"] is True and body["message"] == "ok"
    assert body["readback"] is None
    assert spoke.writes == [
        {
            "tag_path": "mes.changeover.cooker.request",
            "value": {"requestedBy": "ot"},
            "confirm": False,
        }
    ]

    resp = await client.post(
        "/v1/adapters/forge-mes/write", json={"tag_path": "mes.x", "value": "bad", "confirm": True}
    )
    assert resp.status_code == 200
    assert resp.json()["success"] is False and resp.json()["message"] == "refused"

    stats = (await client.get("/v1/writes")).json()
    target = stats["targets"][0]
    assert target["adapter_id"] == "forge-mes"
    assert (target["writes"], target["succeeded"], target["failed"]) == (2, 1, 1)

    tags = (await client.get("/v1/adapters/forge-mes/tags")).json()
    assert tags["tags"][0]["tag_path"] == "mes.changeover.cooker.request"


async def test_error_mapping(client, app, spoke: FakeSpoke) -> None:
    # a module not admitted in this process gets no writes (D-18)
    resp = await client.post("/v1/adapters/ghost/write", json={"tag_path": "t", "value": 1})
    assert resp.status_code == 409 and resp.json()["detail"]["cause"] == "not-admitted"

    # registered but never advertised a callback
    await register_over_grpc(app, _manifest("forge-mes"))
    resp = await client.post("/v1/adapters/forge-mes/write", json={"tag_path": "t", "value": 1})
    assert resp.status_code == 409
    assert CALLBACK_PARAM in resp.json()["detail"]

    # read-only adapter with a callback
    await _register_with_callback(app, "forge-wms", write=False)
    resp = await client.post("/v1/adapters/forge-wms/write", json={"tag_path": "t", "value": 1})
    assert resp.status_code == 403

    # spoke unreachable: the registered module advertises its callback
    _callback(app)
    spoke.down = True
    resp = await client.post("/v1/adapters/forge-mes/write", json={"tag_path": "t", "value": 1})
    assert resp.status_code == 502
    assert "unreachable" in resp.json()["detail"]


async def test_a_write_the_module_made_is_answered_as_made_whatever_its_readback(
    client, app, spoke: FakeSpoke
) -> None:
    """The plant write path (FB-428, the owner's Q-3; found by the gate-2 review, and already so
    before): a readback the hub reads and cannot show as JSON (a byte value that is not text)
    made the route answer a server error for a write the module had made, and ``GET /v1/writes``
    with it until the next write. An operator told a write failed may send it again."""
    from tests.samples import sample_record

    from forge_core.link.serialization import pydantic_to_proto

    await _register_with_callback(app)
    readback = pydantic_to_proto(sample_record())
    readback["value"] = {"bytes_value": b"\x00\xff\x10\x80", "quality": 1, "data_type": "bytes"}
    spoke.readback = readback
    resp = await client.post(
        "/v1/adapters/forge-mes/write",
        json={"tag_path": "Line1/Recipe/Blob", "value": "x", "confirm": True},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["success"] is True and body["readback"] is None
    assert body["message"].startswith("ok; readback not taken: ")
    stats = await client.get("/v1/writes")
    assert stats.status_code == 200, stats.text
    (target,) = stats.json()["targets"]
    assert (target["writes"], target["succeeded"], target["failed"]) == (1, 1, 0)
    assert target["readbacks_not_taken"] == 1
    assert len(spoke.writes) == 1  # sent once
