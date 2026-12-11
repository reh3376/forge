"""What a refusal may write, and where (the adversarial review of FB-256).

An id comes from outside, so a refusal must not let a caller grow the hub, break its answers or
change what it says of a module it admitted:

* A. only a module name is kept as it was sent; any other id is kept short and in ASCII, so a
  lone surrogate or four megabytes cannot break ``/v1/info`` or fill the hub's memory;
* B. a refusal writes to the registry only for a module the registry knows; for any other id
  it lives in the bounded admission record alone, and its health is read from there;
* C. a refusal never changes the health or the state of a module admitted in this process;
* D. the curation service takes records only of modules admitted in this process;
* E. a record names its session's module as its lineage too, at every door that ingests.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import pytest
from httpx import ASGITransport, AsyncClient
from tests.admission_specs import specs_for_id

from forge_core.link.grpc_channel import GrpcChannel
from forge_core.link.module_link import ModuleLink
from forge_core.link.serialization import pydantic_to_proto
from forge_core.link.spoke_callback import CALLBACK_PARAM
from forge_core.link.spoke_client import InMemoryChannel, RegistrationRefusedError, SpokeClient
from forge_core.models.contextual_record import (
    ContextualRecord,
    QualityCode,
    RecordContext,
    RecordLineage,
    RecordSource,
    RecordTimestamp,
    RecordValue,
)
from forge_hub import admission as hub_admission
from forge_hub.admission import SpecSource
from forge_hub.api.main import create_app
from forge_hub.ingest.pipeline import IngestPipeline, InMemoryRecordSink
from forge_hub.storage.adapter_registry import InMemoryAdapterRegistryStore
from forge_hub.storage.config import StorageConfig

if TYPE_CHECKING:
    from pathlib import Path

    from fastapi import FastAPI

    from forge_core.models.adapter import AdapterManifest


def _env(monkeypatch: pytest.MonkeyPatch, grpc: bool = False) -> None:
    for name in ("FORGE_AUTH_ENABLED", "FORGE_API_KEYS", "FORGE_OT_TAGS_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("FORGE_OT_CONTROL_CONFIG", "")
    monkeypatch.setenv("FORGE_GRPC_ENABLED", "true" if grpc else "false")
    monkeypatch.setenv("FORGE_GRPC_PORT", "0")


def _hub(folder: Path, sink: InMemoryRecordSink, store: Any = None) -> FastAPI:
    return create_app(
        storage_config=StorageConfig(),
        ingest_pipeline=IngestPipeline(fallback_sink=sink),
        adapter_registry_store=store or InMemoryAdapterRegistryStore(),
        spec_source=SpecSource(folder),
    )


def _client(app: FastAPI) -> AsyncClient:
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    return AsyncClient(transport=transport, base_url="http://hub")


def a_record(manifest: AdapterManifest, n: int = 0, *, source: str = "", lineage: str = ""):
    return ContextualRecord(
        source=RecordSource(
            adapter_id=source or manifest.adapter_id, system="s", tag_path=f"line/{n}"
        ),
        timestamp=RecordTimestamp(source_time=datetime(2026, 12, 1, 12, n, tzinfo=UTC)),
        value=RecordValue(raw=float(n), quality=QualityCode.GOOD, data_type="float64"),
        context=RecordContext(lot_id="L-1"),
        lineage=RecordLineage(
            schema_ref=manifest.data_contract.schema_ref,
            adapter_id=lineage or manifest.adapter_id,
            adapter_version=manifest.version,
        ),
    )


def _registry_size(app: FastAPI) -> tuple[int, int, int, int]:
    registry = app.state.adapter_registry
    return (
        len(registry._health),
        len(registry._state),
        len(registry._dirty),
        len(registry._adapters),
    )


async def _until(done, seconds: float = 5.0) -> bool:
    loop = asyncio.get_running_loop()
    end = loop.time() + seconds
    while not done() and loop.time() < end:
        await asyncio.sleep(0.01)
    return done()


# ---------------------------------------------------------------------------
# A. an id that is not a module name
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("door", ["records", "register"])
async def test_a_lone_surrogate_is_refused_and_the_hub_still_answers(
    door: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A lone surrogate is valid JSON; the hub refused it with a 500 and then answered every
    caller's /v1/info with a 500, since the id it kept could not be written as UTF-8."""
    _env(monkeypatch)
    manifest = specs_for_id(tmp_path, "mod-a")
    app = _hub(tmp_path, InMemoryRecordSink())
    async with app.router.lifespan_context(app), _client(app) as client:
        if door == "records":
            body = '{"adapter_id": "evil\\ud800", "records": []}'
            answer = await client.post("/v1/records", content=body, headers=_JSON)
            assert (answer.status_code, answer.json()["detail"]["cause"]) == (409, "not-admitted")
        else:
            text = json.dumps({**manifest.model_dump(mode="json"), "adapter_id": "EVIL"})
            text = text.replace("EVIL", "evil\\ud800")
            answer = await client.post("/v1/adapters/register", content=text, headers=_JSON)
            assert (answer.status_code, answer.json()["detail"]["cause"]) == (403, "no-facts-spec")
        assert "evil\\\\ud800" in answer.text  # shown in its ASCII spelling
        info = await client.get("/v1/info")
        assert info.status_code == 200
        assert list(info.json()["admission"]["last_refusal"]) == ["'evil\\ud800'"]
        assert (await client.get("/v1/health")).status_code == 200


_JSON = {"content-type": "application/json"}


async def test_four_megabytes_of_id_are_kept_as_a_short_spelling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _env(monkeypatch)
    app = _hub(tmp_path, InMemoryRecordSink())
    huge = "x" * 4_000_000
    async with app.router.lifespan_context(app), _client(app) as client:
        answer = await client.post("/v1/records", json={"adapter_id": huge, "records": []})
        assert answer.status_code == 409 and len(answer.content) < 1000
        assert "(4000000 characters)" in answer.json()["detail"]["message"]
        info = await client.get("/v1/info")
        assert info.status_code == 200 and len(info.content) < 10_000
    assert _registry_size(app) == (0, 0, 0, 0)


# ---------------------------------------------------------------------------
# B. a refusal of an id the registry does not know lives in the bounded record alone
# ---------------------------------------------------------------------------


async def test_invented_ids_at_rest_grow_nothing_but_the_bounded_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _env(monkeypatch)
    monkeypatch.setattr(hub_admission, "KEPT_MODULES", 5)
    manifest = specs_for_id(tmp_path, "mod-a")
    app = _hub(tmp_path, InMemoryRecordSink())
    record = app.state.adapter_registry.admissions
    async with app.router.lifespan_context(app), _client(app) as client:
        for n in range(20):
            await client.post("/v1/records", json={"adapter_id": f"x{n}", "records": []})
            invented = {**manifest.model_dump(mode="json"), "adapter_id": f"y{n}"}
            await client.post("/v1/adapters/register", json=invented)
        assert _registry_size(app) == (0, 0, 0, 0)
        assert len(record.describe()["last_refusal"]) == 5 and record.modules_not_kept == 35
        # the health of a refused id is read from the record while it holds it, else none
        kept = await client.get("/v1/adapters/y19/health")
        assert kept.status_code == 200
        assert (kept.json()["state"], kept.json()["refusals"]) == (
            "DEGRADED",
            {"no-facts-spec": 1},
        )
        assert kept.json()["last_refusal"].startswith("no-facts-spec:")
        assert (await client.get("/v1/adapters/x0/health")).status_code == 404  # dropped
        assert (await client.get("/v1/adapters/never-seen/health")).status_code == 404
        assert len((await client.get("/v1/adapters")).json()) == 0


async def test_invented_ids_at_grpc_register_grow_nothing_but_the_bounded_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _env(monkeypatch, grpc=True)
    manifest = specs_for_id(tmp_path, "mod-a")
    app = _hub(tmp_path, InMemoryRecordSink())
    async with app.router.lifespan_context(app):
        channel = GrpcChannel(f"localhost:{app.state.grpc_server.port}")
        await channel.connect()
        try:
            for n in range(20):
                invented = manifest.model_copy(update={"adapter_id": f"invented-{n}"})
                with pytest.raises(RegistrationRefusedError):
                    await SpokeClient(channel=channel).register(invented)
        finally:
            await channel.close()
        servicer = app.state.grpc_server._servicer
        assert not hasattr(servicer, "_refused_registrations")
        assert _registry_size(app) == (0, 0, 0, 0)
        refusals = app.state.adapter_registry.admissions.describe()["refusals"]
        assert refusals == {"no-facts-spec": 20}


# ---------------------------------------------------------------------------
# C. a refusal never touches a module admitted in this process
# ---------------------------------------------------------------------------


async def test_a_stranger_refused_at_rest_under_an_admitted_id_changes_nothing_of_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _env(monkeypatch)
    manifest = specs_for_id(tmp_path, "mod-a")
    store = InMemoryAdapterRegistryStore()
    app = _hub(tmp_path, InMemoryRecordSink(), store)
    async with app.router.lifespan_context(app), _client(app) as client:
        body = manifest.model_dump(mode="json")
        assert (await client.post("/v1/adapters/register", json=body)).status_code == 200
        before = (await client.get("/v1/adapters/mod-a/health")).json()
        stored = [r.state for r in await store.list_adapters()]
        stranger = manifest.model_copy(deep=True)
        stranger.capabilities.write = True
        answer = await client.post("/v1/adapters/register", json=stranger.model_dump(mode="json"))
        assert answer.json()["detail"]["cause"] == "capability-not-granted"
        assert (await client.get("/v1/adapters/mod-a/health")).json() == before
        assert before["state"] == "REGISTERED" and before["last_refusal"] is None
        assert [r.state for r in await store.list_adapters()] == stored
        last = (await client.get("/v1/info")).json()["admission"]["last_refusal"]["mod-a"]
        assert (last["cause"], last["door"]) == ("capability-not-granted", "rest-register")


async def test_a_stranger_refused_at_grpc_under_a_linked_module_changes_nothing_of_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _env(monkeypatch, grpc=True)
    manifest = specs_for_id(tmp_path, "mod-a")
    store = InMemoryAdapterRegistryStore()
    app = _hub(tmp_path, InMemoryRecordSink(), store)
    registry = app.state.adapter_registry
    async with app.router.lifespan_context(app):
        port = app.state.grpc_server.port
        channel = GrpcChannel(f"localhost:{port}")
        await channel.connect()
        link = ModuleLink(manifest, channel, retry_seconds=(0.02, 0.05))
        task = asyncio.create_task(link.run())
        try:
            assert await _until(lambda: link.status()["state"] == "linked")
            before = registry.get_health("mod-a")
            stored = [r.state for r in await store.list_adapters()]
            stranger = manifest.model_copy(update={"version": "9.9.9"})
            other = GrpcChannel(f"localhost:{port}")
            await other.connect()
            with pytest.raises(RegistrationRefusedError, match="manifest-does-not-match"):
                await SpokeClient(channel=other).register(stranger)
            await other.close()
            assert registry.get_health("mod-a") == before and before.last_refusal is None
            assert [r.state for r in await store.list_adapters()] == stored
            assert link.status()["state"] == "linked"
            assert registry.admissions.last_refusal("mod-a").door == "grpc-register"
        finally:
            await link.close(drain_seconds=0)
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            await channel.close()


# ---------------------------------------------------------------------------
# D. the curation service takes records only of admitted modules
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("named", ["source", "lineage"])
async def test_curation_refuses_a_record_of_a_module_not_admitted(
    named: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _env(monkeypatch)
    manifest = specs_for_id(tmp_path, "mod-a")
    sink = InMemoryRecordSink()
    app = _hub(tmp_path, sink)
    async with app.router.lifespan_context(app), _client(app) as client:
        assert (
            await client.post("/v1/adapters/register", json=manifest.model_dump(mode="json"))
        ).status_code == 200
        made = await client.post(
            "/curation/products",
            json={"name": "p", "description": "d", "owner": "o", "schema_ref": _SCHEMA},
        )
        product = made.json()["product_id"]
        ghost = a_record(manifest, **{named: "ghost-module"}).model_dump(mode="json")
        answer = await client.post(
            "/curation/curate", json={"product_id": product, "records": [ghost]}
        )
        assert (answer.status_code, answer.json()["detail"]["cause"]) == (409, "not-admitted")
        assert sink.records == []
        assert app.state.curation_engine.runs == 0
        info = (await client.get("/v1/info")).json()["admission"]
        assert info["last_refusal"]["ghost-module"]["door"] == "curate"
        good = a_record(manifest).model_dump(mode="json")
        answer = await client.post(
            "/curation/curate", json={"product_id": product, "records": [good]}
        )
        assert answer.status_code == 200 and {r.source.adapter_id for r in sink.records} == {
            "mod-a"
        }


_SCHEMA = "forge://schemas/curated/v1"


# ---------------------------------------------------------------------------
# E. a record's lineage names its session's module, at every door that ingests
# ---------------------------------------------------------------------------


async def test_rest_ingest_refuses_a_record_whose_lineage_names_another_module(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _env(monkeypatch)
    manifest = specs_for_id(tmp_path, "mod-a")
    sink = InMemoryRecordSink()
    app = _hub(tmp_path, sink)
    async with app.router.lifespan_context(app), _client(app) as client:
        await client.post("/v1/adapters/register", json=manifest.model_dump(mode="json"))
        record = a_record(manifest, lineage="mod-b").model_dump(mode="json")
        answer = await client.post("/v1/records", json={"adapter_id": "mod-a", "records": [record]})
        assert (answer.json()["accepted"], answer.json()["rejected"]) == (0, 1)
        assert "lineage.adapter_id" in answer.json()["errors"][0] and sink.records == []


async def test_grpc_ingest_refuses_a_record_whose_lineage_names_another_module(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _env(monkeypatch, grpc=True)
    manifest = specs_for_id(tmp_path, "mod-a")
    sink = InMemoryRecordSink()
    app = _hub(tmp_path, sink)
    async with app.router.lifespan_context(app):
        channel = GrpcChannel(f"localhost:{app.state.grpc_server.port}")
        await channel.connect()
        link = ModuleLink(manifest, channel, retry_seconds=(0.02, 0.05))
        task = asyncio.create_task(link.run())
        try:
            assert await _until(lambda: link.status()["state"] == "linked")
            link.offer(a_record(manifest, 1, lineage="mod-b"))
            link.offer(a_record(manifest, 2))
            assert await _until(lambda: link.status()["sent"] == 2)
            assert [(r.source.adapter_id, r.lineage.adapter_id) for r in sink.records] == [
                ("mod-a", "mod-a")
            ]
        finally:
            await link.close(drain_seconds=0)
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            await channel.close()


@pytest.mark.parametrize("pull", ["backfill", "collect", "subscriptions"])
async def test_a_pull_refuses_a_record_whose_lineage_names_another_module(
    pull: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _env(monkeypatch)
    manifest = specs_for_id(tmp_path, "mod-a")
    sink = InMemoryRecordSink()
    app = _hub(tmp_path, sink)
    records = [a_record(manifest, 1, lineage="mod-b"), a_record(manifest, 2)]

    class Module:
        async def backfill(self, *args: Any):
            for record in records:
                yield pydantic_to_proto(record)

        async def collect(self, *args: Any):
            for record in records:
                yield pydantic_to_proto(record)

        async def subscribe(self, *args: Any):
            yield {"subscription_id": "s"}
            for record in records:
                yield pydantic_to_proto(record)
            await asyncio.sleep(0.5)

        async def unsubscribe(self, *args: Any):
            return {"success": True, "message": "ended"}

    async def channel(url: str) -> InMemoryChannel:
        return InMemoryChannel(Module())

    app.state.write_dispatcher._channel_factory = channel
    async with app.router.lifespan_context(app), _client(app) as client:
        await client.post("/v1/adapters/register", json=manifest.model_dump(mode="json"))
        app.state.write_dispatcher.register_callback("mod-a", "s1", {CALLBACK_PARAM: "m:1"})
        window = {"start_time": "2026-12-01T00:00:00Z", "end_time": "2026-12-02T00:00:00Z"}
        body = window if pull == "backfill" else {}
        answer = await client.post(f"/v1/adapters/mod-a/{pull}", json=body)
        assert answer.status_code == 200
        assert await _until(lambda: len(sink.records) >= 1)
        await asyncio.sleep(0.1)
        assert [(r.source.adapter_id, r.lineage.adapter_id) for r in sink.records] == [
            ("mod-a", "mod-a")
        ]
