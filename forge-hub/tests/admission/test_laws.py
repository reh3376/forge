"""The laws of admission, checked over every door, every module state and both registries.

D-18 §8 (``docs/decisions/approved-spec-register.md``), step 1 of its §9, FB-256:

* **L1.** No module is in the registry, and no record of it is accepted, without an admission
  given in this process.
* **L2.** An admission is given only on approved specs, with the manifest held to them.
* **L3.** Every refusal is recorded with its cause: named to the caller (the gRPC trailer, the
  HTTP body), counted by cause, kept as the module's last refusal with its door, shown on its
  health; and a module refused for a cause it stops for stops its link.
* **L4** (nothing is admitted before the hub has read what is approved) holds by construction:
  the specs are read at each decision. ``test_decision.py`` shows that a spec folder that is
  missing or cannot be read refuses.

**How.** A module's state is a set of faults, each at one step of the decision (:data:`FAULTS`):
every way step 1 can fail, every field step 11 holds, every capability case of step 12. The
:func:`oracle` states the decision's order on its own, sharing no code with it: the fault of the
earliest step (and, within a step, the earliest field) names the cause. Each state is a module
id of its own in one folder of specs a test owner approved, so one hub serves them all.

* ``test_the_order`` runs the decision on no fault, on every fault, and on every pair of faults.
* ``test_every_door`` runs every door on every state, on a fresh registry and on one that put
  every module back at start (the sixth door): gRPC Register on the hub app's own link server
  with a real module link; the hosted module's mount; the conformance kit's hub (fresh only: it
  has no store to put anything back from); the REST register; and REST ingest, backfill,
  collect, a subscription and a write, each after a REST register and without one.

The skill ``verify-*`` for these laws is the owner's to add with the rest of the documents.
"""

from __future__ import annotations

import asyncio
import copy
import itertools
import os
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import pytest
from httpx import ASGITransport, AsyncClient
from tests.admission_specs import TEST_OWNER, manifest_of, real_spec
from tests.samples import REPO_ROOT

from forge_core import admission as causes
from forge_core import c14n
from forge_core.fxts.shared.runner import add_spec_hash, approve_spec_hash
from forge_core.link.grpc_channel import GrpcChannel
from forge_core.link.module_link import ModuleLink
from forge_core.link.serialization import pydantic_to_proto
from forge_core.link.spoke_callback import CALLBACK_PARAM
from forge_core.link.spoke_client import InMemoryChannel, RegistrationRefusedError, SpokeClient
from forge_core.models.adapter import (
    AdapterManifest,
    AdapterTier,
    ConnectionTimeGovernance,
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
from forge_hub.admission import Admission, AdmissionRefused, Admissions, Door, SpecSource, decide
from forge_hub.api.main import create_app
from forge_hub.conformance import ReferenceHub, SpecsUnderTest
from forge_hub.ingest.pipeline import IngestPipeline, InMemoryRecordSink
from forge_hub.storage.adapter_registry import AdapterRow, InMemoryAdapterRegistryStore
from forge_hub.storage.config import StorageConfig

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from fastapi import FastAPI

    from forge_hub.api.registry import AdapterRegistry

FACTS, FMTS = "facts", "fmts"
SCHEMA = "forge://schemas/curated/v1"  # the data product the curation door curates into
LIKE = "forge-wms"  # every state is made from this module's specs and manifest
OT_CONFIG = REPO_ROOT / "deploy/sample-site/ot/ot-control.json"

# ---------------------------------------------------------------------------
# A module's state: its two specs, its manifest, and what is wrong with them
# ---------------------------------------------------------------------------


@dataclass
class Module:
    """What a module presents: its specs as written in the folder, and its manifest."""

    adapter_id: str
    facts: dict[str, Any] | None
    fmts: dict[str, Any] | None
    manifest: AdapterManifest
    unreadable: set[str] = field(default_factory=set)  # written as bytes the form refuses
    unhashed: set[str] = field(default_factory=set)  # no recorded hash
    changed: set[str] = field(default_factory=set)  # changed after it was hashed
    pending: set[str] = field(default_factory=set)  # awaiting review
    no_approver: set[str] = field(default_factory=set)  # marked approved, naming no one

    def write(self, folder: Path) -> None:
        for framework, spec in ((FACTS, self.facts), (FMTS, self.fmts)):
            if spec is None:
                continue
            path = folder / f"{self.adapter_id}.{framework}.json"
            if framework in self.unreadable:
                path.write_bytes(b'{"spec_version": "1", "spec_version": "2"}')
                continue
            spec = copy.deepcopy(spec)
            spec.pop("integrity", None)
            add_spec_hash(spec, changed_by="test")
            approve_spec_hash(spec, approved_by=TEST_OWNER)
            integrity = spec["integrity"]
            if framework in self.pending:
                integrity["hash_state"] = "pending_review"
                integrity.pop("approved_by")
            if framework in self.no_approver:
                integrity["approved_by"] = ""
            if framework in self.changed:
                spec["changed_after_the_hash"] = True
            if framework in self.unhashed:
                integrity.pop("spec_hash")
            path.write_bytes(c14n.of_value(spec).canonical)


def module(adapter_id: str) -> Module:
    facts = real_spec(FACTS, LIKE)
    facts["adapter_identity"]["adapter_id"] = adapter_id
    fmts = real_spec(FMTS, LIKE)
    fmts["module_identity"]["module_id"] = adapter_id
    return Module(adapter_id, facts, fmts, manifest_of(facts, like=LIKE))


@dataclass(frozen=True)
class Fault:
    """One thing wrong at one step of the decision: the cause it is refused under, the field
    the detail names first, and where it stands in the order."""

    name: str
    rank: tuple[int, int]
    cause: str
    field: str | None
    apply: Callable[[Module], None]

    @property
    def approval(self) -> bool:
        """A fault of approval: the conformance kit judges approval its own way."""
        return self.rank[0] in (4, 8)


def _facts(change: Callable[[dict[str, Any]], None]) -> Callable[[Module], None]:
    def apply(m: Module) -> None:
        if m.facts is not None:
            change(m.facts)

    return apply


def _governed(name: str, value: Any) -> Callable[[Module], None]:
    def apply(m: Module) -> None:
        if m.manifest.time_governance is not None:
            setattr(m.manifest.time_governance, name, value)

    return apply


def _claims(capability: str, spec_value: Any, *, stated: bool = True) -> Callable[[Module], None]:
    def apply(m: Module) -> None:
        setattr(m.manifest.capabilities, capability, True)
        if m.facts is not None:
            if stated:
                m.facts["capabilities"][capability] = spec_value
            else:
                m.facts["capabilities"].pop(capability, None)

    return apply


def _set(attribute: str, value: Any) -> Callable[[Module], None]:
    def apply(m: Module) -> None:
        target = m.manifest.data_contract if attribute in {"output_format", "schema_ref"} else m
        setattr(target if target is not m else m.manifest, attribute, value)

    return apply


def _spec_fault(step: int, cause: str, framework: str, kind: str) -> Fault:
    def apply(m: Module) -> None:
        if kind == "missing":
            setattr(m, framework, None)
        else:
            getattr(m, kind).add(framework)

    return Fault(f"{framework}-{kind}", (step, 0), cause, None, apply)


#: The order step 11 holds the fields in, and step 12 the capabilities: stated here, not read
#: from the decision, so that a decision that held them in another order is caught.
HELD = ("version", "type", "protocol", "tier", "output_format", "schema_ref", "context_fields")
TIME = (
    "time_source",
    "sync_protocol",
    "clock_read_method",
    "clock_probe_interval_seconds",
    "source_timestamp_origin",
    "tolerance_class",
    "fail_closed",
    "connections",
)
CAPABILITIES = ("read", "write", "subscribe", "backfill", "discover")

FAULTS: tuple[Fault, ...] = (
    _spec_fault(1, causes.NO_FACTS_SPEC, FACTS, "missing"),
    _spec_fault(2, causes.FACTS_SPEC_UNREADABLE, FACTS, "unreadable"),
    _spec_fault(3, causes.FACTS_SPEC_HASH_MISMATCH, FACTS, "unhashed"),
    _spec_fault(3, causes.FACTS_SPEC_HASH_MISMATCH, FACTS, "changed"),
    _spec_fault(4, causes.FACTS_SPEC_NOT_APPROVED, FACTS, "pending"),
    _spec_fault(4, causes.FACTS_SPEC_NOT_APPROVED, FACTS, "no_approver"),
    _spec_fault(5, causes.NO_MODULE_SPEC, FMTS, "missing"),
    _spec_fault(6, causes.MODULE_SPEC_UNREADABLE, FMTS, "unreadable"),
    _spec_fault(7, causes.MODULE_SPEC_HASH_MISMATCH, FMTS, "unhashed"),
    _spec_fault(7, causes.MODULE_SPEC_HASH_MISMATCH, FMTS, "changed"),
    _spec_fault(8, causes.MODULE_SPEC_NOT_APPROVED, FMTS, "pending"),
    _spec_fault(8, causes.MODULE_SPEC_NOT_APPROVED, FMTS, "no_approver"),
    Fault(
        "names-another",
        (9, 0),
        causes.MANIFEST_DOES_NOT_MATCH,
        "adapter_id",
        _facts(lambda s: s["adapter_identity"].update(adapter_id="someone-else")),
    ),
    Fault(
        "no-time-governance",
        (10, 0),
        causes.TIME_GOVERNANCE_MISSING,
        None,
        lambda m: setattr(m.manifest, "time_governance", None),
    ),
    Fault("version", (11, 0), causes.MANIFEST_DOES_NOT_MATCH, "version", _set("version", "9.9.9")),
    Fault("type", (11, 1), causes.MANIFEST_DOES_NOT_MATCH, "type", _set("type", "BIDIRECTIONAL")),
    Fault("protocol", (11, 2), causes.MANIFEST_DOES_NOT_MATCH, "protocol", _set("protocol", "x+y")),
    Fault("tier", (11, 3), causes.MANIFEST_DOES_NOT_MATCH, "tier", _set("tier", AdapterTier.OT)),
    Fault(
        "output_format",
        (11, 4),
        causes.MANIFEST_DOES_NOT_MATCH,
        "output_format",
        _set("output_format", "csv"),
    ),
    Fault(
        "schema_ref",
        (11, 5),
        causes.MANIFEST_DOES_NOT_MATCH,
        "schema_ref",
        _set("schema_ref", "forge://schemas/forge-wms/v9.9.9"),
    ),
    Fault(
        "context_fields",
        (11, 6),
        causes.MANIFEST_DOES_NOT_MATCH,
        "context_fields",
        lambda m: m.manifest.data_contract.context_fields.pop(),
    ),
    *(
        Fault(
            f"time_governance.{name}",
            (11, 7 + TIME.index(name)),
            causes.MANIFEST_DOES_NOT_MATCH,
            f"time_governance.{name}",
            _governed(name, value),
        )
        for name, value in (
            ("time_source", "gnss"),
            ("sync_protocol", "ptp-802.1as"),
            ("clock_read_method", "s7-clock"),
            ("clock_probe_interval_seconds", 31.0),
            ("source_timestamp_origin", "device"),
            ("tolerance_class", "it-wan"),
            # fail_closed cannot differ: the manifest's type admits only True
            ("connections", [ConnectionTimeGovernance(name="line-1")]),
        )
    ),
    Fault(
        "write-not-stated",
        (12, 1),
        causes.CAPABILITY_NOT_GRANTED,
        "write",
        _claims("write", None, stated=False),
    ),
    Fault(
        "write-says-false-in-words",
        (12, 1),
        causes.CAPABILITY_NOT_GRANTED,
        "write",
        _claims("write", "false"),
    ),
    Fault(
        "write-says-maybe",
        (12, 1),
        causes.CAPABILITY_NOT_GRANTED,
        "write",
        _claims("write", "maybe"),
    ),
    Fault(
        "backfill-false",
        (12, 3),
        causes.CAPABILITY_NOT_GRANTED,
        "backfill",
        _claims("backfill", False),
    ),
)


def oracle(faults: tuple[Fault, ...], *, kit: bool = False) -> tuple[str, str | None] | None:
    """The cause and the field the decision names: the earliest fault in the order, or None
    when nothing is wrong. The kit judges approval its own way, so a fault of approval is
    not one there (the admission record's case 10)."""
    counted = [fault for fault in faults if not (kit and fault.approval)]
    if not counted:
        return None
    first = min(counted, key=lambda fault: fault.rank)
    return first.cause, first.field


def state(adapter_id: str, faults: tuple[Fault, ...], variant: Callable[[Module], None] | None):
    made = module(adapter_id)
    if variant is not None:
        variant(made)
    for fault in faults:
        fault.apply(made)
    return made


def _writer(m: Module) -> None:  # a module that writes, on a spec that grants it
    m.facts["capabilities"]["write"] = True  # type: ignore[index]
    m.manifest.capabilities.write = True


def _claims_less(m: Module) -> None:  # granted and not claimed is fine
    m.manifest.capabilities.discover = False


#: Every state a door is run on: three that are admitted, and each fault alone.
STATES: tuple[tuple[str, tuple[Fault, ...], Callable[[Module], None] | None], ...] = (
    ("admitted", (), None),
    ("admitted-writer", (), _writer),
    ("granted-not-claimed", (), _claims_less),
    *((fault.name, (fault,), None) for fault in FAULTS),
)


def ident(name: str) -> str:
    return "m-" + name.replace("_", "-").replace(".", "-")


@pytest.fixture(scope="module")
def folder(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """One folder holding every state, each under its own module id."""
    made = tmp_path_factory.mktemp("states")
    for name, faults, variant in STATES:
        state(ident(name), faults, variant).write(made)
    return made


def manifest_for(name: str) -> AdapterManifest:
    _, faults, variant = next(row for row in STATES if row[0] == name)
    return state(ident(name), faults, variant).manifest


def expected_for(name: str, *, kit: bool = False) -> tuple[str, str | None] | None:
    _, faults, _ = next(row for row in STATES if row[0] == name)
    return oracle(faults, kit=kit)


NAMES = [name for name, _, _ in STATES]

# ---------------------------------------------------------------------------
# The order: the decision against the oracle on every pair of faults
# ---------------------------------------------------------------------------


def test_the_order(tmp_path: Path) -> None:
    """No fault, every fault, every pair of faults: the decision names the oracle's cause, and
    the field the oracle says differs first."""
    cases = [((), "none"), *(((f,), f.name) for f in FAULTS)]
    cases += [((a, b), f"{a.name}+{b.name}") for a, b in itertools.combinations(FAULTS, 2)]
    specs = SpecSource(tmp_path)
    kit = SpecsUnderTest(tmp_path)
    at = datetime(2026, 12, 10, tzinfo=UTC)
    wrong: list[str] = []
    for number, (faults, label) in enumerate(cases):
        made = state(f"p{number}", faults, None)
        made.write(tmp_path)
        for source, judged_by_kit in ((specs, False), (kit, True)):
            want = oracle(faults, kit=judged_by_kit)
            try:
                admission = decide(made.manifest, specs=source, door="rest-register", at=at)
                got: tuple[str, str | None] | None = None
            except AdmissionRefused as refused:
                got = (refused.cause, _field(refused))
                admission = None
            if got != want:
                wrong.append(f"{label} (kit={judged_by_kit}): decided {got}, the order says {want}")
            if admission is not None:
                _holds_law_2(admission, made, kit=judged_by_kit)
    assert wrong == [], "\n".join(wrong[:10])
    assert len(cases) == 1 + len(FAULTS) + len(FAULTS) * (len(FAULTS) - 1) // 2


def _field(refused: AdmissionRefused) -> str | None:
    """The field a refusal's detail names first, for the causes that name one."""
    if refused.cause not in (causes.MANIFEST_DOES_NOT_MATCH, causes.CAPABILITY_NOT_GRANTED):
        return None
    return refused.detail.split(":", 1)[0]


def _holds_law_2(admission: Admission, made: Module, *, kit: bool) -> None:
    """L2: admitted only on specs that verify and are approved (or, in the kit, under test),
    with every field the manifest restates equal to its FACTS spec's."""
    for path, recorded in (
        (admission.facts_spec, admission.facts_hash),
        (admission.module_spec, admission.module_hash),
    ):
        document = c14n.read_path(path)
        assert c14n.verify(document).verified is True
        assert document.spec_hash == recorded
        integrity = document.value["integrity"]
        if kit:
            assert admission.approval == "under-conformance-test"
        else:
            assert integrity["hash_state"] == "approved" and integrity["approved_by"]
    spec = c14n.read_path(admission.facts_spec).value
    identity, contract = spec["adapter_identity"], spec["data_contract"]
    manifest = admission.manifest
    assert manifest == made.manifest and identity["adapter_id"] == manifest.adapter_id
    for name in ("version", "type", "protocol"):
        assert identity[name] == getattr(manifest, name)
    assert identity["tier"] == manifest.tier.value
    assert contract["schema_ref"] == manifest.data_contract.schema_ref
    assert contract["output_format"] == manifest.data_contract.output_format
    assert set(contract["context_fields"]) == set(manifest.data_contract.context_fields)
    governance = manifest.time_governance
    assert governance is not None
    for name, value in spec["time_governance"].items():
        assert getattr(governance, name) == value, name
    assert admission.clock_class == spec["time_governance"]["tolerance_class"]
    for capability in CAPABILITIES:
        if getattr(manifest.capabilities, capability):
            assert spec["capabilities"][capability] is True, capability


# ---------------------------------------------------------------------------
# The doors
# ---------------------------------------------------------------------------


@dataclass
class Seen:
    """What one door did with one module."""

    cause: str | None  # the cause named to the caller; None when its request went through
    in_registry: bool  # the registry holds it as admitted in this process
    records: int  # records of it the hub stored
    admission: Admission | None = None
    link: dict[str, Any] | None = None
    refusals: dict[str, int] = field(default_factory=dict)
    last: Any = None  # the module's last refusal as the hub keeps it
    health: Any = None
    shown: Any = None  # what /v1/info says of the hosted module


def a_record(manifest: AdapterManifest, n: int = 0) -> ContextualRecord:
    return ContextualRecord(
        source=RecordSource(
            adapter_id=manifest.adapter_id, system=manifest.adapter_id, tag_path=f"line/{n}"
        ),
        timestamp=RecordTimestamp(source_time=datetime(2026, 12, 1, 12, n, tzinfo=UTC)),
        value=RecordValue(raw=float(n), quality=QualityCode.GOOD, data_type="float64"),
        context=RecordContext(lot_id="L-1"),
        lineage=RecordLineage(
            schema_ref=manifest.data_contract.schema_ref,
            adapter_id=manifest.adapter_id,
            adapter_version=manifest.version,
        ),
    )


class Spoke:
    """The modules' side of a pull, a subscription and a write: answers for any module."""

    def __init__(self) -> None:
        self.manifests: dict[str, AdapterManifest] = {}
        self.queues: list[asyncio.Queue[None]] = []

    async def backfill(self, adapter_id, session_id, tags, start, end, max_records):
        for n in range(2):
            yield pydantic_to_proto(a_record(self.manifests[adapter_id], n))

    async def collect(self, adapter_id, session_id, max_batch_size):
        for n in range(2):
            yield pydantic_to_proto(a_record(self.manifests[adapter_id], n))

    async def subscribe(self, adapter_id, session_id, tags):
        queue: asyncio.Queue[None] = asyncio.Queue()
        self.queues.append(queue)
        yield {"subscription_id": f"sub-{adapter_id}"}
        for n in range(2):
            yield pydantic_to_proto(a_record(self.manifests[adapter_id], n))
        await queue.get()

    async def unsubscribe(self, adapter_id, session_id, subscription_id):
        return {"success": True, "message": "ended"}

    async def write(self, adapter_id, session_id, tag_path, value, confirm):
        return {"success": True, "message": "written", "readback": None}


def restored_store(names: list[str]) -> InMemoryAdapterRegistryStore:
    """A store holding a row for every module, as a hub that knew them all in an earlier life."""
    store = InMemoryAdapterRegistryStore()
    now = datetime(2026, 12, 1, tzinfo=UTC)
    for name in names:
        manifest = manifest_for(name)
        row = AdapterRow(
            adapter_id=manifest.adapter_id,
            name=manifest.name,
            version=manifest.version,
            type=manifest.type,
            tier=manifest.tier.value,
            protocol=manifest.protocol,
            state="HEALTHY",
            manifest=manifest.model_dump(mode="json"),
            health=None,
            registered_at=now,
            last_health_at=None,
        )
        asyncio.get_running_loop()  # rows are written on the test's loop
        store._adapters[row.adapter_id] = row
    return store


def _seen_on(registry: AdapterRegistry, adapter_id: str, sink: InMemoryRecordSink) -> Seen:
    return Seen(
        cause=None,
        in_registry=registry.admission(adapter_id) is not None,
        records=sum(1 for r in sink.records if r.source.adapter_id == adapter_id),
        admission=registry.admission(adapter_id),
        refusals=registry.admissions.refusals(adapter_id),
        last=registry.admissions.last_refusal(adapter_id),
        health=registry.get_health(adapter_id),
    )


def _env(monkeypatch: pytest.MonkeyPatch, **values: str) -> None:
    for name in ("FORGE_AUTH_ENABLED", "FORGE_API_KEYS", "FORGE_OT_TAGS_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("FORGE_OT_CONTROL_CONFIG", "")
    for name, value in values.items():
        monkeypatch.setenv(name, value)


async def run_rest(
    door: str, registers_first: bool, restored: bool, folder: Path, monkeypatch
) -> dict[str, Seen]:
    """One hub app; each state's module tries the door, after a REST register or without one."""
    _env(monkeypatch, FORGE_GRPC_ENABLED="false")
    sink = InMemoryRecordSink()
    store = restored_store(NAMES) if restored else InMemoryAdapterRegistryStore()
    app = create_app(
        storage_config=StorageConfig(),
        ingest_pipeline=IngestPipeline(fallback_sink=sink),
        adapter_registry_store=store,
        spec_source=SpecSource(folder),
    )
    spoke = Spoke()

    async def channel(url: str) -> InMemoryChannel:
        return InMemoryChannel(spoke)

    dispatcher = app.state.write_dispatcher
    dispatcher._channel_factory = channel
    registry: AdapterRegistry = app.state.adapter_registry
    seen: dict[str, Seen] = {}
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://hub") as client,
    ):
        product = None
        if door == Door.CURATE:  # one data product the curation service curates into
            made = await client.post(
                "/curation/products",
                json={"name": "p", "description": "d", "owner": "o", "schema_ref": SCHEMA},
            )
            product = made.json()["product_id"]
        for name in NAMES:
            manifest = manifest_for(name)
            adapter_id = manifest.adapter_id
            spoke.manifests[adapter_id] = manifest
            dispatcher.register_callback(adapter_id, "sess-1", {CALLBACK_PARAM: "module:1"})
            answer = None
            if registers_first or door == Door.REST_REGISTER:
                answer = await client.post(
                    "/v1/adapters/register", json=manifest.model_dump(mode="json")
                )
            if door != Door.REST_REGISTER:
                answer = await _rest_door(client, door, manifest, product)
                if door == Door.SUBSCRIPTION and answer.status_code == 200:
                    await _until(lambda a=adapter_id: _stored(sink, a) >= 2)
            assert answer is not None
            body = answer.json()
            detail = body.get("detail") if isinstance(body, dict) else None
            result = _seen_on(registry, adapter_id, sink)
            if answer.status_code >= 400:
                result.cause = detail.get("cause") if isinstance(detail, dict) else f"{detail}"
            result.records = _stored(sink, adapter_id)
            seen[name] = result
        for queue in spoke.queues:
            queue.put_nowait(None)
    return seen


def _stored(sink: InMemoryRecordSink, adapter_id: str) -> int:
    return sum(1 for record in sink.records if record.source.adapter_id == adapter_id)


async def _until(done: Callable[[], bool], seconds: float = 5.0) -> None:
    async with asyncio.timeout(seconds):
        while not done():
            await asyncio.sleep(0.01)


async def _rest_door(
    client: AsyncClient, door: str, manifest: AdapterManifest, product: str | None
) -> Any:
    adapter_id = manifest.adapter_id
    window = {"start_time": "2026-12-01T00:00:00Z", "end_time": "2026-12-02T00:00:00Z"}
    if door == Door.CURATE:
        records = [a_record(manifest, n).model_dump(mode="json") for n in range(2)]
        return await client.post(
            "/curation/curate", json={"product_id": product, "records": records}
        )
    if door == Door.REST_INGEST:
        reading = {"tag": "line/0", "value": 1.0, "timestamp": "2026-12-01T12:00:00Z"}
        return await client.post(
            "/v1/records", json={"adapter_id": adapter_id, "records": [reading]}
        )
    if door == Door.BACKFILL:
        return await client.post(f"/v1/adapters/{adapter_id}/backfill", json=window)
    if door == Door.COLLECT:
        return await client.post(f"/v1/adapters/{adapter_id}/collect", json={})
    if door == Door.SUBSCRIPTION:
        return await client.post(f"/v1/adapters/{adapter_id}/subscriptions", json={"tags": []})
    assert door == Door.WRITE
    body = {"tag_path": "line/0", "value": 1}
    return await client.post(f"/v1/adapters/{adapter_id}/write", json=body)


async def run_grpc(restored: bool, folder: Path, monkeypatch) -> dict[str, Seen]:
    """The hub app's own link server; each state's module registers over a real module link."""
    _env(monkeypatch, FORGE_GRPC_ENABLED="true", FORGE_GRPC_PORT="0")
    sink = InMemoryRecordSink()
    store = restored_store(NAMES) if restored else InMemoryAdapterRegistryStore()
    app = create_app(
        storage_config=StorageConfig(),
        ingest_pipeline=IngestPipeline(fallback_sink=sink),
        adapter_registry_store=store,
        spec_source=SpecSource(folder),
    )
    registry: AdapterRegistry = app.state.adapter_registry
    seen: dict[str, Seen] = {}
    async with app.router.lifespan_context(app):
        port = app.state.grpc_server.port

        async def one(name: str) -> None:
            # Every wait is bounded and none raises: what the link and the hub did is observed
            # and judged, so a wrong decision is a counterexample and never a hang.
            manifest = manifest_for(name)
            channel = GrpcChannel(f"localhost:{port}")
            await channel.connect()
            link = ModuleLink(manifest, channel, retry_seconds=(0.02, 0.05))
            task = asyncio.create_task(link.run())
            want = expected_for(name)
            if want is None:
                await _settle(lambda: link.status()["state"] == "linked")
                link.offer(a_record(manifest))
                await _settle(lambda: _stored(sink, manifest.adapter_id) == 1)
            elif causes.stops(want[0]):
                await asyncio.wait({task}, timeout=5)  # the link ends its attempts by itself
                await asyncio.sleep(0.1)  # and tries no more
                link.offer(a_record(manifest))  # what the module builds waits, and is shown
            else:
                await _settle(lambda: link.status()["failures"] >= 2)
            status = {**link.status(), "ended_by_itself": task.done()}
            await link.close(drain_seconds=0)
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            await channel.close()
            result = _seen_on(registry, manifest.adapter_id, sink)
            result.cause = status["refusal_cause"]
            result.link = status
            seen[name] = result

        broke = [
            error
            for error in await asyncio.gather(
                *(one(name) for name in NAMES), return_exceptions=True
            )
            if error is not None
        ]
        assert broke == [], broke
    return seen


async def _settle(done: Callable[[], bool], seconds: float = 5.0) -> bool:
    """Wait until ``done``, at most ``seconds``; whether it got there."""
    loop = asyncio.get_running_loop()
    until = loop.time() + seconds
    while not done():
        if loop.time() > until:
            return False
        await asyncio.sleep(0.01)
    return True


async def run_mount(name: str, restored: bool, folder: Path, monkeypatch) -> Seen:
    """The hub app built with a hosted module that presents this state; it is never started."""
    _env(monkeypatch, FORGE_GRPC_ENABLED="false", FORGE_OT_CONTROL_CONFIG=str(OT_CONFIG))
    from forge_ot.adapter import OTModuleAdapter

    manifest = manifest_for(name)
    monkeypatch.setattr(OTModuleAdapter, "manifest", manifest)
    store = restored_store([name]) if restored else InMemoryAdapterRegistryStore()
    app: FastAPI = create_app(
        storage_config=StorageConfig(), adapter_registry_store=store, spec_source=SpecSource(folder)
    )
    registry: AdapterRegistry = app.state.adapter_registry
    await registry.load()  # what the lifespan does first; the module itself is not started
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://hub") as client:
        info = (await client.get("/v1/info")).json()
    result = _seen_on(registry, manifest.adapter_id, InMemoryRecordSink())
    # what the app serves, as its OpenAPI document declares it (whatever FastAPI nests inside)
    mounted = any(path.startswith("/api/v1/ot") for path in app.openapi()["paths"])
    assert mounted == (app.state.ot_module is not None) == result.in_registry
    result.shown = info["ot_module"]
    if not result.in_registry:
        result.cause = info["ot_module"]["cause"]
    return result


async def _each(records: list[ContextualRecord]) -> Any:
    for record in records:
        yield record


async def run_kit(folder: Path) -> dict[str, Seen]:
    """The conformance kit's hub, judging the specs under test."""
    hub = ReferenceHub()
    hub.servicer.admissions = Admissions(SpecsUnderTest(folder), clock=hub.clocks.hub)
    seen: dict[str, Seen] = {}
    for name in NAMES:
        manifest = manifest_for(name)
        client = SpokeClient(channel=hub.channel(), now=hub.clocks.module)
        cause = None
        try:
            await client.register(manifest)
            await client.configure({})
            await client.start()

            await client.stream_records(_each([a_record(manifest)]))
        except RegistrationRefusedError as refused:
            cause = refused.cause
        admission = hub.admitted.get(manifest.adapter_id)
        seen[name] = Seen(
            cause=cause,
            in_registry=admission is not None,
            records=_stored(hub.sink, manifest.adapter_id),
            admission=admission,
            refusals=hub.servicer.admissions.refusals(manifest.adapter_id),
            last=hub.servicer.admissions.last_refusal(manifest.adapter_id),
        )
    return seen


# ---------------------------------------------------------------------------
# The laws, door by door
# ---------------------------------------------------------------------------

DECIDING = (Door.GRPC_REGISTER, Door.HOSTED_MOUNT, "kit", Door.REST_REGISTER)
ASKING = (Door.REST_INGEST, Door.BACKFILL, Door.COLLECT, Door.SUBSCRIPTION, Door.WRITE)
ASKING += (Door.CURATE,)
MOVES_RECORDS = {Door.GRPC_REGISTER, "kit", Door.REST_INGEST, Door.BACKFILL, Door.COLLECT}
MOVES_RECORDS |= {Door.SUBSCRIPTION, Door.CURATE}
DOOR_RUNS = [
    *((Door.GRPC_REGISTER, False, restored) for restored in (False, True)),
    *((Door.HOSTED_MOUNT, False, restored) for restored in (False, True)),
    ("kit", False, False),
    *((Door.REST_REGISTER, True, restored) for restored in (False, True)),
    *(
        (door, first, restored)
        for door in ASKING
        for first in (True, False)
        for restored in (False, True)
    ),
]


def judge(door: str, registers_first: bool, restored: bool, seen: dict[str, Seen]) -> list[str]:
    """Every law, for every state, as this door saw it. A list of what did not hold."""
    wrong: list[str] = []
    for name in NAMES:
        got = seen[name]
        decided = expected_for(name, kit=door == "kit")
        admitted = decided is None and (door in DECIDING or registers_first)
        if door in ASKING and not admitted:
            want = (causes.NOT_ADMITTED, None) if decided is None or not registers_first else None
            want_cause = causes.NOT_ADMITTED
        else:
            want = decided
            want_cause = decided[0] if decided else None
        del want
        where = f"{door} first={registers_first} restored={restored} {name}"
        # L1: in the registry, and records of it taken, only with an admission in this process
        if got.in_registry != admitted:
            wrong.append(f"{where}: in the registry {got.in_registry}, admitted {admitted}")
        if not admitted and got.records:
            wrong.append(f"{where}: {got.records} record(s) taken without an admission")
        if admitted and door in MOVES_RECORDS and not got.records:
            wrong.append(f"{where}: admitted, and its records were not taken")
        if door == Door.WRITE and admitted:
            writes = manifest_for(name).capabilities.write
            if writes != (got.cause is None):
                wrong.append(f"{where}: a write answered {got.cause!r} for write={writes}")
            continue
        # L2: what was admitted was admitted on approved specs, with the manifest held to them
        if admitted and got.admission is not None:
            try:
                _holds_law_2(got.admission, _module_of(name), kit=door == "kit")
            except AssertionError as error:
                wrong.append(f"{where}: law 2: {error}")
        # L3: a refusal names its cause to the caller, is counted, kept and shown
        if admitted:
            if got.cause is not None:
                wrong.append(f"{where}: admitted, and refused {got.cause!r}")
            continue
        if got.cause != want_cause:
            wrong.append(f"{where}: refused {got.cause!r}, the order says {want_cause!r}")
        events = []
        if door in ASKING and registers_first:
            events.append(decided[0] if decided else None)
        events.append(want_cause)
        counted = {cause: events.count(cause) for cause in events if cause}
        if door == Door.GRPC_REGISTER and not causes.stops(want_cause):
            counted = {want_cause: got.link["failures"]}  # it asks again, and is refused again
        if got.refusals != counted:
            wrong.append(f"{where}: counted {got.refusals}, refused {counted}")
        last_door = "grpc-register" if door == "kit" else str(door)
        if got.last is None or (got.last.cause, got.last.door) != (want_cause, last_door):
            wrong.append(f"{where}: kept {got.last}, refused {want_cause} at {last_door}")
        if door != "kit":
            health = got.health
            if health is None or health.refusals.get(want_cause) != counted.get(want_cause):
                wrong.append(f"{where}: its health shows {health and health.refusals}")
            elif not str(health.last_refusal).startswith(f"{want_cause}:"):
                wrong.append(f"{where}: its health's last refusal is {health.last_refusal!r}")
        if door == Door.HOSTED_MOUNT and got.shown.get("cause") != want_cause:
            wrong.append(f"{where}: /v1/info shows {got.shown}")
        if door == Door.GRPC_REGISTER:
            link = got.link
            stops = causes.stops(want_cause)
            if link["state"] != "refused" or link["waits_for_operator"] != stops:
                wrong.append(
                    f"{where}: the link is {link['state']}, waits={link['waits_for_operator']}"
                )
            if stops != link["ended_by_itself"]:
                wrong.append(f"{where}: the link ended by itself: {link['ended_by_itself']}")
            if stops and (link["failures"], link["registrations"]) != (1, 0):
                wrong.append(f"{where}: the link asked again: {link['failures']} failure(s)")
            if stops and link["waiting"] != 1:
                wrong.append(f"{where}: what the module built is not shown waiting")
    return wrong


def _module_of(name: str) -> Module:
    _, faults, variant = next(row for row in STATES if row[0] == name)
    return state(ident(name), faults, variant)


@pytest.mark.parametrize(
    ("door", "registers_first", "restored"),
    DOOR_RUNS,
    ids=[
        f"{d}-{'first' if f else 'alone'}-{'restored' if r else 'fresh'}" for d, f, r in DOOR_RUNS
    ],
)
async def test_every_door(
    door: str, registers_first: bool, restored: bool, folder: Path, monkeypatch
) -> None:
    if door == Door.GRPC_REGISTER:
        seen = await run_grpc(restored, folder, monkeypatch)
    elif door == Door.HOSTED_MOUNT:
        seen = {name: await run_mount(name, restored, folder, monkeypatch) for name in NAMES}
    elif door == "kit":
        seen = await run_kit(folder)
    else:
        seen = await run_rest(door, registers_first, restored, folder, monkeypatch)
    wrong = judge(door, registers_first, restored, seen)
    assert wrong == [], "\n".join(wrong[:12])
    assert len(seen) == len(STATES)


def test_the_bounds() -> None:
    """What the check covers, counted: every cause of the list but not-admitted is reached by a
    fault, and every door of the hub by a run."""
    reached = {fault.cause for fault in FAULTS}
    assert reached == set(causes.CAUSES[:-1])
    assert {door for door, _, _ in DOOR_RUNS} == {*Door, "kit"}
    assert len(STATES) == 3 + len(FAULTS)
    assert os.environ.get("FORGE_OT_CONTROL_CONFIG", "") == "" or OT_CONFIG.is_file()
