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

The REST register and the REST ingest are retired (FB-123). Their attacks that still have a door
are made at it: an id that is not a module name, or of four megabytes, at the curation service
(a body that names a module, as the REST ingest's did); invented ids at a REST door that asks
for an admission and at gRPC Register. A module is admitted for a test by gRPC Register.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import pytest
from httpx import ASGITransport, AsyncClient
from tests.admission_specs import presenting_for, register_over_grpc, running, specs_for_id
from tests.contract_releases import offer_of, releases_for_tests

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

    from forge_core.agreement import Offer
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
        release_source=releases_for_tests(),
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


def _curate_body(manifest: AdapterManifest, adapter_id: str) -> dict[str, Any]:
    """A request to the curation service for one record that names ``adapter_id`` as its source
    and its lineage: a body from outside that names a module, as the REST ingest's did."""
    record = a_record(manifest, source=adapter_id, lineage=adapter_id).model_dump(mode="json")
    return {"product_id": "any", "records": [record]}


async def test_a_lone_surrogate_is_refused_and_the_hub_still_answers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A lone surrogate is valid JSON; the hub refused it with a 500 and then answered every
    caller's /v1/info with a 500, since the id it kept could not be written as UTF-8. Made at
    the REST ingest until FB-123, at the curation service now: the door that still takes a
    module's id in a body. (gRPC Register cannot carry one: a protobuf string is UTF-8.)"""
    _env(monkeypatch)
    manifest = specs_for_id(tmp_path, "mod-a")
    app = _hub(tmp_path, InMemoryRecordSink())
    async with running(app), _client(app) as client:
        body = json.dumps(_curate_body(manifest, "EVIL")).replace("EVIL", "evil\\ud800")
        answer = await client.post("/curation/curate", content=body, headers=_JSON)
        assert (answer.status_code, answer.json()["detail"]["cause"]) == (409, "not-admitted")
        assert "evil\\\\ud800" in answer.text  # shown in its ASCII spelling
        info = await client.get("/v1/info")
        assert info.status_code == 200
        assert list(info.json()["admission"]["last_refusal"]) == ["'evil\\ud800'"]
        assert (await client.get("/v1/health")).status_code == 200


_JSON = {"content-type": "application/json"}


async def test_four_megabytes_of_id_are_kept_as_a_short_spelling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Made at the REST ingest until FB-123, at the curation service now."""
    _env(monkeypatch)
    manifest = specs_for_id(tmp_path, "mod-a")
    app = _hub(tmp_path, InMemoryRecordSink())
    huge = "x" * 4_000_000
    async with running(app), _client(app) as client:
        answer = await client.post("/curation/curate", json=_curate_body(manifest, huge))
        assert answer.status_code == 409 and len(answer.content) < 1000
        assert "(4000000 characters)" in answer.json()["detail"]["message"]
        info = await client.get("/v1/info")
        assert info.status_code == 200 and len(info.content) < 10_000
    assert _registry_size(app) == (0, 0, 0, 0)


# ---------------------------------------------------------------------------
# B. a refusal of an id the registry does not know lives in the bounded record alone
# ---------------------------------------------------------------------------


async def test_invented_ids_at_a_rest_door_and_at_register_grow_nothing_but_the_bounded_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Invented ids at a REST door that asks for an admission (collect; the REST ingest until
    FB-123) and at gRPC Register (the REST register until FB-123)."""
    _env(monkeypatch, grpc=True)
    monkeypatch.setattr(hub_admission, "KEPT_MODULES", 5)
    manifest = specs_for_id(tmp_path, "mod-a")
    app = _hub(tmp_path, InMemoryRecordSink())
    record = app.state.adapter_registry.admissions
    async with running(app), _client(app) as client:
        for n in range(20):
            await client.post(f"/v1/adapters/x{n}/collect", json={})
            invented = manifest.model_copy(update={"adapter_id": f"y{n}"})
            with pytest.raises(RegistrationRefusedError):
                await register_over_grpc(app, invented)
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
    async with running(app):
        channel = GrpcChannel(f"localhost:{app.state.grpc_server.port}")
        await channel.connect()
        try:
            for n in range(20):
                invented = manifest.model_copy(update={"adapter_id": f"invented-{n}"})
                with pytest.raises(RegistrationRefusedError):
                    # each presents an agreement in form; its specs are not the hub's
                    presenting = presenting_for(invented.adapter_id, SpecSource(tmp_path))
                    await SpokeClient(channel=channel, presenting=presenting).register(invented)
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


async def test_a_stranger_refused_at_grpc_under_a_linked_module_changes_nothing_of_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The one register door a stranger can try (the REST register's twin went with it,
    FB-123)."""
    _env(monkeypatch, grpc=True)
    manifest = specs_for_id(tmp_path, "mod-a")
    store = InMemoryAdapterRegistryStore()
    app = _hub(tmp_path, InMemoryRecordSink(), store)
    registry = app.state.adapter_registry
    async with running(app):
        port = app.state.grpc_server.port
        channel = GrpcChannel(f"localhost:{port}")
        await channel.connect()
        link = ModuleLink(
            manifest,
            channel,
            retry_seconds=(0.02, 0.05),
            presenting=presenting_for("mod-a", SpecSource(tmp_path)),
        )
        task = asyncio.create_task(link.run())
        try:
            assert await _until(lambda: link.status()["state"] == "linked")
            before = registry.get_health("mod-a")
            stored = [r.state for r in await store.list_adapters()]
            stranger = manifest.model_copy(update={"version": "9.9.9"})
            other = GrpcChannel(f"localhost:{port}")
            await other.connect()
            with pytest.raises(RegistrationRefusedError, match="manifest-does-not-match"):
                presenting = presenting_for("mod-a", SpecSource(tmp_path), instance_id="stranger")
                await SpokeClient(channel=other, presenting=presenting).register(stranger)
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
    _env(monkeypatch, grpc=True)
    manifest = specs_for_id(tmp_path, "mod-a")
    sink = InMemoryRecordSink()
    app = _hub(tmp_path, sink)
    async with running(app), _client(app) as client:
        await register_over_grpc(app, manifest)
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


async def test_grpc_ingest_refuses_a_record_whose_lineage_names_another_module(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The one door a module sends records by (the REST ingest's twin went with it, FB-123)."""
    _env(monkeypatch, grpc=True)
    manifest = specs_for_id(tmp_path, "mod-a")
    sink = InMemoryRecordSink()
    app = _hub(tmp_path, sink)
    async with running(app):
        channel = GrpcChannel(f"localhost:{app.state.grpc_server.port}")
        await channel.connect()
        link = ModuleLink(
            manifest,
            channel,
            retry_seconds=(0.02, 0.05),
            presenting=presenting_for("mod-a", SpecSource(tmp_path)),
        )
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
    _env(monkeypatch, grpc=True)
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
    async with running(app), _client(app) as client:
        await register_over_grpc(app, manifest)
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


# ---------------------------------------------------------------------------
# E. refusals by instance (finding 13 of the review of 468c8ba1)
# ---------------------------------------------------------------------------


class _Raw:
    """What a caller presents as it is, out of form or not (a module's SDK never sends it)."""

    def __init__(self, fields: dict[str, Any]) -> None:
        self.fields = fields

    def wire(self) -> dict[str, Any]:
        return dict(self.fields)

    def offer(self) -> Offer:
        return offer_of(self.wire())


async def test_a_running_modules_health_counts_only_its_own_instances_refusals(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Strangers refused under a linked module's id, one under another instance and one with no
    instance in form: the module's own health counts none of them; the hub's record keeps each,
    by instance."""
    _env(monkeypatch, grpc=True)
    manifest = specs_for_id(tmp_path, "mod-a")
    app = _hub(tmp_path, InMemoryRecordSink())
    async with running(app), _client(app) as client:
        port = app.state.grpc_server.port
        channel = GrpcChannel(f"localhost:{port}")
        await channel.connect()
        link = ModuleLink(
            manifest,
            channel,
            retry_seconds=(0.02, 0.05),
            presenting=presenting_for("mod-a", SpecSource(tmp_path), instance_id="pod-a"),
        )
        task = asyncio.create_task(link.run())
        try:
            assert await _until(lambda: link.status()["state"] == "linked")
            stranger = manifest.model_copy(update={"version": "9.9.9"})
            for instance in ("intruder", "Not An Instance"):
                other = GrpcChannel(f"localhost:{port}")
                await other.connect()
                wire = presenting_for("mod-a", SpecSource(tmp_path)).wire()
                presenting = _Raw({**wire, "instance_id": instance})
                with pytest.raises(RegistrationRefusedError):
                    await SpokeClient(channel=other, presenting=presenting).register(stranger)  # type: ignore[arg-type]
                await other.close()
            health = (await client.get("/v1/adapters/mod-a/health")).json()
            assert health["state"] != "DEGRADED"
            assert health["refusals"] == {} and health["last_refusal"] is None
            kept = (await client.get("/v1/info")).json()["admission"]["by_instance"]["mod-a"]
            assert set(kept) == {"intruder", ""}
            assert kept["intruder"]["refusals"] == {"manifest-does-not-match": 1}
            assert kept[""]["refusals"] == {"agreement-incomplete": 1}
        finally:
            await link.close(drain_seconds=0)
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            await channel.close()


def test_the_record_by_instance_is_bounded_however_many_ids_a_caller_invents(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """3,000 refusals: invented instance ids under one module, then invented module ids with
    invented instances. At most KEPT_MODULES pairs are kept, the oldest go first and are
    counted, and the counts by cause stay whole."""
    from forge_hub.admission import AdmissionRefused, Admissions

    monkeypatch.setattr(hub_admission, "KEPT_MODULES", 50)
    record = Admissions(SpecSource(tmp_path), releases=releases_for_tests())
    for n in range(3000):
        module = "mod-a" if n < 1500 else f"invented-{n}"
        record.note(
            AdmissionRefused(
                "release-not-held",
                "a test's refusal",
                adapter_id=module,
                door="grpc-register",
                instance_id=f"inst-{n}",
            )
        )
    shown = record.describe()
    pairs = sum(len(instances) for instances in shown["by_instance"].values())
    assert pairs == 50 and record.modules_not_kept == 2950
    assert shown["refusals"] == {"release-not-held": 3000}
    assert len(shown["last_refusal"]) == 50 and "mod-a" not in shown["by_instance"]
    assert record.refusals("mod-a") == {} and record.last_refusal("mod-a") is None
    assert record.refusals("invented-2999", "inst-2999") == {"release-not-held": 1}
    assert len(record._instances) == 50 and len(record._last) == 50
