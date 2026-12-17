"""The hub remembers its spokes across restarts and logs every ingested batch (FB-060)."""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

from httpx import ASGITransport, AsyncClient
from tests.admission_specs import (
    LINK_SERVER,
    admitted,
    register_over_grpc,
    running,
    specs_stating,
)
from tests.contract_releases import releases_for_tests

from forge_core.link.session_label import label
from forge_core.models.adapter import (
    AdapterCapabilities,
    AdapterHealth,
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
from forge_hub.api.main import create_app
from forge_hub.api.registry import AdapterRegistry
from forge_hub.ingest.pipeline import IngestOutcome
from forge_hub.storage.adapter_registry import AdapterRow, InMemoryAdapterRegistryStore
from forge_hub.storage.config import StorageConfig

if TYPE_CHECKING:
    from pathlib import Path

    from forge_hub.admission import SpecSource


def manifest(adapter_id: str = "forge-mes") -> AdapterManifest:
    return AdapterManifest(
        adapter_id=adapter_id,
        name=f"Test {adapter_id}",
        version="1.0.0",
        type="INGESTION",
        tier="MES_MOM",
        protocol="grpc",
        capabilities=AdapterCapabilities(read=True, subscribe=True),
        data_contract=DataContract(
            schema_ref=f"forge://schemas/{adapter_id}/v1",
            output_format="contextual_record",
            context_fields=["event_type"],
        ),
        time_governance=TimeGovernance(
            time_source="hub-ntp",
            sync_protocol="ntp",
            source_timestamp_origin="server",
            tolerance_class="it-lan",
        ),
    )


def specs(folder: Path) -> SpecSource:
    """Approved specs that state what this file's two manifests state (D-18, FB-256)."""
    return specs_stating(folder, manifest("forge-mes"), manifest("forge-wms"))


def health(adapter_id: str, state: AdapterState, at: datetime, collected: int = 0) -> AdapterHealth:
    return AdapterHealth(
        adapter_id=adapter_id, state=state, last_check=at, records_collected=collected
    )


class Clock:
    def __init__(self) -> None:
        self.t = datetime(2026, 6, 1, 12, tzinfo=UTC)

    def now(self) -> datetime:
        return self.t


class FailingStore(InMemoryAdapterRegistryStore):
    async def save_adapter(self, row: AdapterRow) -> None:
        raise RuntimeError("db down")


# ---------------------------------------------------------------------------
# AdapterRegistry
# ---------------------------------------------------------------------------


async def test_registered_persists_and_load_restores(tmp_path: Path) -> None:
    approved = specs(tmp_path)
    store = InMemoryAdapterRegistryStore()
    clock = Clock()
    first = AdapterRegistry(store, now=clock.now)
    await first.registered(admitted(manifest("forge-mes"), approved))
    await first.health_reported("forge-mes", health("forge-mes", AdapterState.HEALTHY, clock.t, 42))
    assert first.describe()["persisted"] == 2 and first.describe()["pending"] == 0
    stored = (await store.list_adapters())[0]
    assert stored.state == "HEALTHY" and stored.health["records_collected"] == 42
    assert stored.manifest["data_contract"]["schema_ref"] == "forge://schemas/forge-mes/v1"

    # A fresh hub process: the cache is empty until load().
    second = AdapterRegistry(store, now=clock.now)
    assert second.list_all() == []
    assert await second.load() == 1
    assert second.get_manifest("forge-mes").name == "Test forge-mes"
    assert second.list_all()[0].state == "HEALTHY"
    assert second.get_health("forge-mes").records_collected == 42
    assert second.describe()["restored"] == 1
    # What is put back is shown and grants nothing until the module registers (D-18 §12).
    assert second.admission("forge-mes") is None and second.list_all()[0].admitted is False
    assert second.describe()["admitted"] == 0
    # Loading again does not clobber what the running hub already knows.
    second.register(admitted(manifest("forge-wms"), approved))
    assert await second.load() == 0 and second.describe()["pending"] == 1
    assert await second.flush() == 1 and len(store) == 2


async def test_heartbeats_are_throttled_unless_the_state_changes(tmp_path: Path) -> None:
    store = InMemoryAdapterRegistryStore()
    clock = Clock()
    registry = AdapterRegistry(store, health_persist_interval=30, now=clock.now)
    await registry.registered(admitted(manifest(), specs(tmp_path)))
    assert registry.persisted == 1

    await registry.health_reported("forge-mes", health("forge-mes", AdapterState.HEALTHY, clock.t))
    assert registry.persisted == 2  # REGISTERED -> HEALTHY: state changed
    clock.t += timedelta(seconds=5)
    await registry.health_reported(
        "forge-mes", health("forge-mes", AdapterState.HEALTHY, clock.t, 5)
    )
    assert registry.persisted == 2  # same state, inside the interval: cache only
    assert registry.get_health("forge-mes").records_collected == 5
    clock.t += timedelta(seconds=30)
    await registry.health_reported(
        "forge-mes", health("forge-mes", AdapterState.HEALTHY, clock.t, 9)
    )
    assert registry.persisted == 3  # interval elapsed
    assert (await store.list_adapters())[0].health["records_collected"] == 9
    await registry.health_reported("ghost", health("ghost", AdapterState.HEALTHY, clock.t))
    assert registry.persisted == 3  # unknown adapter: nothing to persist


async def test_log_batch_and_store_failures(tmp_path: Path) -> None:
    store = InMemoryAdapterRegistryStore()
    registry = AdapterRegistry(store)
    outcome = IngestOutcome(received=4, accepted=3, rejected=1, persisted=3, errors=["bad record"])
    await registry.log_batch("forge-mes", "session-1", outcome)
    rows = await registry.ingest_log("forge-mes")
    assert (
        rows[0]["batch_size"] == 4
        and rows[0]["persisted"] == 3
        and rows[0]["errors"] == ["bad record"]
    )
    assert registry.batches_logged == 1

    broken = AdapterRegistry(FailingStore())
    await broken.registered(admitted(manifest(), specs(tmp_path)))
    assert broken.persist_failures == 1 and broken.describe()["pending"] == 1
    assert broken.get_manifest("forge-mes") is not None  # the cache still serves


# ---------------------------------------------------------------------------
# Hub API
# ---------------------------------------------------------------------------


def _app(store: Any, approved: SpecSource, *, link_server: bool = False) -> Any:
    env = LINK_SERVER if link_server else {"FORGE_GRPC_ENABLED": "false"}
    with patch.dict(os.environ, env):
        return create_app(
            storage_config=StorageConfig(),
            adapter_registry_store=store,
            spec_source=approved,
            release_source=releases_for_tests(),
        )


def _client(app: Any) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


def _record() -> ContextualRecord:
    return ContextualRecord(
        source=RecordSource(adapter_id="forge-mes", system="forge-mes", tag_path="x"),
        timestamp=RecordTimestamp(source_time=datetime(2026, 6, 1, 12, tzinfo=UTC)),
        value=RecordValue(raw=1, data_type="number", quality=QualityCode.GOOD),
        context=RecordContext(extra={"event_type": "t"}),
        lineage=RecordLineage(
            schema_ref="forge://schemas/forge-mes/v1",
            adapter_id="forge-mes",
            adapter_version="1.0.0",
        ),
    )


async def test_hub_restart_remembers_registered_spokes_and_logs_their_batches(
    tmp_path: Path,
) -> None:
    """A module registers and sends records over gRPC (A-1; over REST until FB-123)."""
    approved = specs(tmp_path)
    store = InMemoryAdapterRegistryStore()
    app = _app(store, approved, link_server=True)
    async with running(app), _client(app) as client:
        session_id = await register_over_grpc(app, manifest(), [_record(), _record()])
        info = (await client.get("/v1/info")).json()["adapter_registry"]
        assert info["store"] == "InMemoryAdapterRegistryStore" and info["persisted"] == 1
        assert [row.adapter_id for row in await store.list_adapters()] == ["forge-mes"]
        log = (await client.get("/v1/adapters/forge-mes/ingest-log")).json()
        # the batch under its session's label, never its id (FB-459)
        assert len(log) == 1 and log[0]["session_id"] == label(session_id)
        assert (log[0]["batch_size"], log[0]["persisted"]) == (2, 2)
        first = (await client.get("/v1/ingest/log", params={"limit": 5})).json()[0]
        assert first["adapter_id"] == "forge-mes"
        assert (await client.get("/v1/adapters/nope/ingest-log")).status_code == 404

    # Same store, new process: the spoke is still known, and grants nothing until it registers
    # again (D-18 §12): a REST door that asks for its admission refuses it, with the cause.
    app = _app(store, approved)
    async with running(app), _client(app) as client:
        adapters = (await client.get("/v1/adapters")).json()
        assert [a["adapter_id"] for a in adapters] == ["forge-mes"]
        assert adapters[0]["admitted"] is False
        refused = await client.post("/v1/adapters/forge-mes/collect", json={})
        assert refused.status_code == 409 and refused.json()["detail"]["cause"] == "not-admitted"
        assert (await client.get("/v1/info")).json()["adapter_registry"]["restored"] == 1
        assert (await client.get("/v1/adapters/forge-mes/health")).status_code == 200
        assert len((await client.get("/v1/ingest/log")).json()) == 1
        assert (await client.get("/v1/info")).json()["admission"]["refusals"] == {"not-admitted": 1}


async def test_the_ingest_log_shows_a_session_by_its_label_never_its_id() -> None:
    """FB-459: the hub logs a batch under its session's label. A row stored before that holds
    the id of a session that has ended: it is shown as its label, computed when read, never as
    it was stored. A pull's name (backfill, collect, a subscription) is shown as it is."""
    from forge_hub.storage.adapter_registry import IngestBatchRow

    store = InMemoryAdapterRegistryStore()
    old_id = "a" * 20 + "-" + "B" * 22  # the form of a session id the hub gave
    kept = [old_id, "backfill", "collect", "subscription:sub-1", label("a session")]
    for session in kept:
        await store.log_batch(
            IngestBatchRow(adapter_id="forge-mes", session_id=session, batch_size=1)
        )
    shown = [row["session_id"] for row in await AdapterRegistry(store).ingest_log("forge-mes")]
    assert sorted(shown) == sorted(
        [label(old_id), "backfill", "collect", "subscription:sub-1", label("a session")]
    )
    assert old_id not in str(shown)
