"""REST pull from a spoke: POST /v1/adapters/{id}/backfill and /subscriptions (FB-061).

The module is admitted by gRPC Register on the app's own link server (A-1, FB-123)."""

from __future__ import annotations

import asyncio
import json
import os
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import patch

import pytest
from httpx import ASGITransport, AsyncClient
from tests.admission_specs import LINK_SERVER, register_over_grpc, running, specs_of
from tests.contract_releases import releases_for_tests
from tests.samples import module_manifest_path

from forge_core.link.serialization import pydantic_to_proto
from forge_core.link.spoke_callback import CALLBACK_PARAM, WriteDispatcher
from forge_core.link.spoke_client import InMemoryChannel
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
from forge_hub.api.main import create_app
from forge_hub.storage.config import StorageConfig
from forge_hub.storage.record_store import MemoryRecordStore

MANIFEST_PATH = module_manifest_path("forge-mes")
MANIFEST = json.loads(MANIFEST_PATH.read_text())
SCHEMA_REF = MANIFEST["data_contract"]["schema_ref"]
T0 = datetime(2026, 6, 1, 12, tzinfo=UTC)


def record(i: int) -> ContextualRecord:
    return ContextualRecord(
        source=RecordSource(
            adapter_id="forge-mes", system="forge-mes", tag_path="mes.backend.batch"
        ),
        timestamp=RecordTimestamp(source_time=T0 + timedelta(seconds=i)),
        value=RecordValue(raw={"i": i}, quality=QualityCode.GOOD, data_type="object"),
        context=RecordContext(area="distillery01", extra={"event_type": "audit.update"}),
        lineage=RecordLineage(
            schema_ref=SCHEMA_REF, adapter_id="forge-mes", adapter_version="0.1.0"
        ),
    )


class FakeSpoke:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.queues: dict[str, asyncio.Queue[ContextualRecord | None]] = {}
        self.seq = 0
        self.queued = [record(i) for i in range(4)]

    async def backfill(self, adapter_id, session_id, tags, start, end, max_records):
        self.calls.append({"tags": tags, "start": start, "end": end, "max_records": max_records})
        for i in range(max_records or 7):
            yield pydantic_to_proto(record(i))

    async def collect(self, adapter_id, session_id, max_batch_size):
        self.calls.append({"collect": max_batch_size})
        n = max_batch_size or len(self.queued)
        taken, self.queued = self.queued[:n], self.queued[n:]
        for rec in taken:
            yield pydantic_to_proto(rec)

    async def subscribe(self, adapter_id, session_id, tags):
        self.seq += 1
        sid = f"sub-{self.seq}"
        queue: asyncio.Queue[ContextualRecord | None] = asyncio.Queue()
        self.queues[sid] = queue
        yield {"subscription_id": sid}
        while (item := await queue.get()) is not None:
            yield pydantic_to_proto(item)

    async def unsubscribe(self, adapter_id, session_id, subscription_id):
        queue = self.queues.pop(subscription_id, None)
        if queue is None:
            return {"success": False, "message": "unknown"}
        queue.put_nowait(None)
        return {"success": True, "message": "ended"}


@pytest.fixture()
def spoke() -> FakeSpoke:
    return FakeSpoke()


@pytest.fixture()
def app(spoke: FakeSpoke):
    async def factory(url: str):
        return InMemoryChannel(spoke)

    with patch.dict(os.environ, LINK_SERVER):
        # forge-mes's module spec awaits the owner's approval: the hub is given approved copies
        application = create_app(
            storage_config=StorageConfig(),
            spec_source=specs_of("forge-mes"),
            release_source=releases_for_tests(),
        )
        dispatcher: WriteDispatcher = application.state.write_dispatcher
        dispatcher._channel_factory = factory
        return application


@pytest.fixture()
async def client(app):
    # the lifespan's end closes the subscriptions
    transport = ASGITransport(app=app)
    async with running(app), AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


async def _register(app) -> None:
    """forge-mes admitted at gRPC Register, with the write-back address its session advertises
    on Configure."""
    await register_over_grpc(app, AdapterManifest.model_validate(MANIFEST))
    app.state.write_dispatcher.register_callback(
        "forge-mes", "sess-1", {CALLBACK_PARAM: "mes-backend:50052"}
    )


async def wait_for(predicate, *, timeout: float = 3.0) -> None:
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(0.01)


async def test_backfill_endpoint_replays_and_logs(client, app, spoke) -> None:
    body = {
        "start_time": T0.isoformat(),
        "end_time": (T0 + timedelta(hours=1)).isoformat(),
        "tags": ["mes.backend"],
        "max_records": 7,
        "batch_size": 3,
    }
    resp = await client.post("/v1/adapters/forge-mes/backfill", json=body)
    assert resp.status_code == 409  # not admitted yet (D-18)
    assert resp.json()["detail"]["cause"] == "not-admitted"

    await _register(app)
    resp = await client.post("/v1/adapters/forge-mes/backfill", json=body)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert (data["received"], data["persisted"], data["batches"]) == (7, 7, 3)
    assert data["mode"] == "backfill" and data["completed_at"]
    assert spoke.calls[0]["tags"] == ["mes.backend"] and spoke.calls[0]["start"] == T0
    assert len(app.state.ingest_pipeline.fallback_sink) == 7

    log = (await client.get("/v1/adapters/forge-mes/ingest-log")).json()
    assert [row["session_id"] for row in log] == ["backfill"] * 3
    assert sum(row["persisted"] for row in log) == 7

    bad = await client.post(
        "/v1/adapters/forge-mes/backfill",
        json={**body, "end_time": (T0 - timedelta(hours=1)).isoformat()},
    )
    assert bad.status_code == 422

    app.state.write_dispatcher.forget("sess-1")
    resp = await client.post("/v1/adapters/forge-mes/backfill", json=body)
    assert resp.status_code == 409 and CALLBACK_PARAM in resp.json()["detail"]


async def test_collect_endpoint_pulls_the_spoke_queue(client, app, spoke) -> None:
    early = await client.post("/v1/adapters/forge-mes/collect", json={})
    assert early.status_code == 409 and early.json()["detail"]["cause"] == "not-admitted"
    await _register(app)

    resp = await client.post(
        "/v1/adapters/forge-mes/collect", json={"max_records": 3, "batch_size": 2}
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert (data["received"], data["persisted"], data["batches"]) == (3, 3, 2)
    assert data["mode"] == "collect" and data["completed_at"]
    assert spoke.calls[0] == {"collect": 3} and len(spoke.queued) == 1
    log = (await client.get("/v1/adapters/forge-mes/ingest-log")).json()
    assert [row["session_id"] for row in log] == ["collect"] * 2

    rest = (await client.post("/v1/adapters/forge-mes/collect", json={})).json()
    assert rest["received"] == 1 and spoke.queued == []
    assert len(app.state.ingest_pipeline.fallback_sink) == 4

    app.state.write_dispatcher.forget("sess-1")
    assert (await client.post("/v1/adapters/forge-mes/collect", json={})).status_code == 409


async def test_subscription_endpoints_stream_into_the_pipeline(client, app, spoke) -> None:
    early = await client.post("/v1/adapters/forge-mes/subscriptions", json={})
    assert early.status_code == 409 and early.json()["detail"]["cause"] == "not-admitted"
    await _register(app)

    opened = await client.post(
        "/v1/adapters/forge-mes/subscriptions", json={"tags": ["mes.backend"]}
    )
    assert opened.status_code == 200, opened.text
    sid = opened.json()["subscription_id"]
    assert sid == "sub-1" and opened.json()["active"] is True

    listed = (await client.get("/v1/adapters/forge-mes/subscriptions")).json()
    assert [s["subscription_id"] for s in listed] == [sid]
    assert (await client.get("/v1/subscriptions")).json()["active"] == 1

    spoke.queues[sid].put_nowait(record(1))
    spoke.queues[sid].put_nowait(record(2))
    sink = app.state.ingest_pipeline.fallback_sink
    await wait_for(lambda: len(sink) == 2)

    closed = await client.delete(f"/v1/adapters/forge-mes/subscriptions/{sid}")
    assert closed.status_code == 200, closed.text
    assert closed.json()["active"] is False and closed.json()["persisted"] == 2
    assert sid not in spoke.queues
    assert (await client.get("/v1/adapters/forge-mes/subscriptions")).json() == []
    assert (await client.delete(f"/v1/adapters/forge-mes/subscriptions/{sid}")).status_code == 404

    log = (await client.get("/v1/ingest/log")).json()
    assert log[0]["session_id"] == f"subscription:{sid}" and log[0]["persisted"] == 2


# -- on a record store that cannot be reached (FB-374) ----------------------------------------


@pytest.fixture()
def store() -> MemoryRecordStore:
    return MemoryRecordStore()


@pytest.fixture()
def stored_app(spoke: FakeSpoke, store: MemoryRecordStore):
    async def factory(url: str):
        return InMemoryChannel(spoke)

    with patch.dict(os.environ, LINK_SERVER):
        application = create_app(
            storage_config=StorageConfig(),
            record_store=store,
            spec_source=specs_of("forge-mes"),
            release_source=releases_for_tests(),
        )
        application.state.write_dispatcher._channel_factory = factory
        return application


@pytest.fixture()
async def stored_client(stored_app):
    # the lifespan's end closes the subscriptions
    transport = ASGITransport(app=stored_app)
    async with running(stored_app), AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


async def test_a_pull_the_hub_cannot_store_says_so_with_the_cause(
    stored_client, stored_app, store: MemoryRecordStore
) -> None:
    """Found by review: with the store down these answered a bare 500."""
    await _register(stored_app)
    store.unavailable = "the database is stopped"
    window = {
        "start_time": T0.isoformat(),
        "end_time": (T0 + timedelta(hours=1)).isoformat(),
        "max_records": 4,
        "batch_size": 2,
    }
    for route, body in (("collect", {"max_records": 3}), ("backfill", window)):
        answer = await stored_client.post(f"/v1/adapters/forge-mes/{route}", json=body)
        assert answer.status_code == 503, (route, answer.text)
        assert answer.json()["detail"] == {
            "cause": "STORAGE_UNAVAILABLE",
            "message": "the database is stopped",
        }


async def test_a_subscription_keeps_what_it_could_not_store_and_stores_it_afterwards(
    stored_client, stored_app, spoke: FakeSpoke, store: MemoryRecordStore
) -> None:
    """Found by review: the first flush that met a store that was down ended the
    subscription's flusher for good, the status went on saying it was active with no
    error, and what was sent after the store came back sat in the buffer."""
    await _register(stored_app)
    opened = await stored_client.post(
        "/v1/adapters/forge-mes/subscriptions", json={"tags": ["mes.backend"]}
    )
    sid = opened.json()["subscription_id"]
    handle = stored_app.state.subscriptions.get("forge-mes", sid)

    store.unavailable = "the database is stopped"
    spoke.queues[sid].put_nowait(record(201))
    spoke.queues[sid].put_nowait(record(202))
    await wait_for(lambda: handle.last_error is not None, timeout=5.0)
    said = handle.to_dict()
    assert said["last_error"] == "not stored: the database is stopped"
    assert (said["active"], said["buffered"], said["dropped"]) == (True, 2, 0)
    assert not handle.flusher.done(), "the flusher ended with the outage"

    store.unavailable = None
    spoke.queues[sid].put_nowait(record(203))
    spoke.queues[sid].put_nowait(record(204))
    await wait_for(lambda: len(store.records) == 4, timeout=5.0)
    said = handle.to_dict()
    assert (said["buffered"], said["last_error"], said["persisted"]) == (0, None, 4)
    # what waited went in ahead of what came after it
    assert [one.value.raw["i"] for one in store.arrivals] == [201, 202, 203, 204]
