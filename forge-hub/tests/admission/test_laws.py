"""The laws of admission, checked over every door, every module state and both registries.

D-18 §8 (``docs/decisions/approved-spec-register.md``), step 1 of its §9, FB-256, and the
agreement at Register (D-15 Q-3, T-3, T-4; FB-164 design §6, laws 1, 2 and 5):

* **L1.** No module is in the registry, and no record of it is accepted, without an admission
  given in this process.
* **L2.** An admission is given only on approved specs, with the manifest held to them.
* **L3.** Every refusal is recorded with its cause: named to the caller (the gRPC trailer, the
  HTTP body), counted by cause, kept as the module's last refusal with its door, shown on its
  health; and a module refused for a cause it stops for stops its link.
* **L4** (nothing is admitted before the hub has read what is approved) holds by construction:
  the specs are read at each decision. ``test_decision.py`` shows that a spec folder that is
  missing or cannot be read refuses.

And the agreement's (FB-164):

* **Law 1.** A session exists only on a release both sides hold, and it is the highest both hold
  (``test_law_1_the_agreed_release``: every pair of an offered set and a held set in a bound).
* **Law 2.** A module is admitted only when the hashes and kind it presents are its approved
  specs' (every combination of present, absent, malformed and wrong, at every door: the
  agreement's faults below, alone and in pairs, through ``test_the_order`` and
  ``test_every_door``).
* **Law 5.** Every Register refused for admission carries exactly one cause of the list, the
  same in the answer's field, the trailer and on status, and no Register is answered INTERNAL
  for what it presents (``test_law_5_every_refusal_names_one_cause``, at the gRPC door with a
  raw sender and at the in-process door).

**How.** A module's state is a set of faults, each at one step of the decision (:data:`FAULTS`):
every way the agreement can be incomplete, offer no release the hub holds or present a manifest
that does not decode; every way step 1 can fail; a presented hash or kind that is not the
approved spec's; every field step 11 holds, every capability case of step 12. The
:func:`oracle` states the decision's order on its own, sharing no code with it: the fault of the
earliest step (and, within a step, the earliest field) names the cause. Each state is a module
id of its own in one folder of specs a test owner approved, so one hub serves them all. What a
module presents beside its manifest is :meth:`Module.presented`: by default what its SDK would
present from the specs as written (their recorded hashes, its module spec's kind), the test
run's approved copy of the tree's release, and its instance; an agreement fault edits that.

* ``test_the_order`` runs the decision on no fault, on every fault, and on every pair of faults.
* ``test_every_door`` runs every door on every state, on a fresh registry and on one that put
  every module back at start (the sixth door): gRPC Register on the hub app's own link server
  with a real module link; the hosted module's mount; the conformance kit's hub (fresh only: it
  has no store to put anything back from); and backfill, collect, a subscription, a write and
  the curation service, each after a gRPC Register and without one. The REST register and the
  REST ingest are retired (FB-123): a module registers and sends records only over gRPC.

The skill ``verify-*`` for these laws is the owner's to add with the rest of the documents.
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import itertools
import json
import os
import shutil
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import pytest
from httpx import ASGITransport, AsyncClient
from tests.admission_specs import (
    LINK_SERVER,
    TEST_OWNER,
    manifest_of,
    real_spec,
    running,
)
from tests.contract_releases import offer_of, releases_for_tests, tree_release, write_document
from tests.samples import REPO_ROOT

from forge_core import admission as causes
from forge_core import c14n, releases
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

    from forge_core.agreement import Offer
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
    #: Edits to what the module presents beside its manifest, each with its fault's rank.
    agreement_edits: list[tuple[tuple[int, int], Callable[[dict[str, Any]], None]]] = field(
        default_factory=list
    )
    #: An edit to the manifest as the Register carries it, which then does not decode.
    manifest_edit: Callable[[dict[str, Any]], None] | None = None

    def presented(self, folder: Path) -> dict[str, Any]:
        """What the module presents beside its manifest: its SDK's presentation from the specs
        as written in ``folder``, with the agreement's faults applied, the earliest last (a
        fault earlier in the order is the one that stands where two edit one value)."""
        release = tree_release()
        hashes = []
        kind = "management"
        for framework in (FACTS, FMTS):
            path = folder / f"{self.adapter_id}.{framework}.json"
            try:
                value = json.loads(path.read_bytes())
            except (OSError, ValueError):
                value = None
            recorded = (value or {}).get("integrity", {}).get("spec_hash")
            hashes.append(recorded if isinstance(recorded, str) else "0" * 64)
            if framework == FMTS and value:
                kind = value.get("module_identity", {}).get("kind", kind)
        fields: dict[str, Any] = {
            "releases": [{"name": release.name, "hash": release.hash}],
            "kind": kind,
            "instance_id": "law-instance",
            "facts_spec_hash": hashes[0],
            "module_spec_hash": hashes[1],
        }
        for _, edit in sorted(self.agreement_edits, key=lambda item: item[0], reverse=True):
            edit(fields)
        return fields

    def presented_manifest(self) -> Any:
        """The manifest as the Register carries it: the model, or a mapping that does not decode."""
        if self.manifest_edit is None:
            return self.manifest
        raw = pydantic_to_proto(self.manifest)
        self.manifest_edit(raw)
        return raw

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
        return self.rank[0] in (7, 12)

    @property
    def raw(self) -> bool:
        """A fault a module's SDK never sends (a manifest that does not decode): presented by a
        raw sender (``test_law_5_every_refusal_names_one_cause``) and to the decision itself."""
        return self.cause == causes.MANIFEST_UNREADABLE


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


#: The agreement's fields in the order the decision names them (the design's §2).
AGREEMENT_FIELDS = ("releases", "kind", "instance_id", "facts_spec_hash", "module_spec_hash")
OTHER_HASH = "f" * 64


def _presents(name: str, field_name: str | None, cause: str, rank: tuple[int, int], edit) -> Fault:
    def apply(m: Module) -> None:
        m.agreement_edits.append((rank, edit))

    return Fault(name, rank, cause, field_name, apply)


def _incomplete(name: str, field_name: str, edit) -> Fault:
    return _presents(
        name,
        field_name,
        causes.AGREEMENT_INCOMPLETE,
        (1, AGREEMENT_FIELDS.index(field_name)),
        edit,
    )


def _offers(*items: tuple[str, str]):
    def edit(fields: dict[str, Any]) -> None:
        fields["releases"] = [{"name": n, "hash": h} for n, h in items]

    return edit


def _held(name: str | None = None, hash_: str | None = None) -> tuple[str, str]:
    release = tree_release()
    return (name or release.name, hash_ or release.hash)


def _setting(name: str, value: Any):
    def edit(fields: dict[str, Any]) -> None:
        fields[name] = value

    return edit


#: Every way the agreement can be wrong: absent, malformed, or naming what the hub does not hold.
AGREEMENT_FAULTS: tuple[Fault, ...] = (
    _incomplete("presents-nothing", "releases", lambda fields: fields.clear()),
    _incomplete("offers-no-release", "releases", _setting("releases", [])),
    _incomplete("release-name-not-semver", "releases", lambda f: _offers(_held("1.0"))(f)),
    _incomplete("release-of-another-major", "releases", lambda f: _offers(_held("2.0.0"))(f)),
    _incomplete("release-hash-malformed", "releases", lambda f: _offers(_held(hash_="ABC"))(f)),
    _incomplete("release-offered-twice", "releases", lambda f: _offers(_held(), _held())(f)),
    _incomplete("no-kind", "kind", _setting("kind", "")),
    _incomplete("kind-not-in-form", "kind", _setting("kind", "Robot")),
    _incomplete("kind-with-a-line-feed", "kind", _setting("kind", "ot\n")),
    _incomplete("no-instance", "instance_id", _setting("instance_id", "")),
    _incomplete("instance-not-a-name", "instance_id", _setting("instance_id", "Law_1")),
    _incomplete("instance-with-a-line-feed", "instance_id", _setting("instance_id", "law-1\n")),
    _incomplete("no-facts-hash", "facts_spec_hash", _setting("facts_spec_hash", "")),
    _incomplete("facts-hash-malformed", "facts_spec_hash", _setting("facts_spec_hash", "F" * 64)),
    _incomplete("no-module-hash", "module_spec_hash", _setting("module_spec_hash", "")),
    _incomplete(
        "module-hash-malformed", "module_spec_hash", _setting("module_spec_hash", "0" * 63)
    ),
    _presents(
        "offers-an-unknown-release",
        None,
        causes.RELEASE_NOT_HELD,
        (2, 0),
        lambda f: _offers(("1.9.0", "e" * 64))(f),
    ),
    _presents(
        "offers-a-held-name-with-another-hash",
        None,
        causes.RELEASE_NOT_HELD,
        (2, 0),
        lambda f: _offers(_held(hash_="d" * 64))(f),
    ),
)


def _manifest_unreadable(m: Module) -> None:
    def edit(raw: dict[str, Any]) -> None:
        raw["data_contract"] = None  # a manifest names its data contract

    m.manifest_edit = edit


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
    *AGREEMENT_FAULTS,
    Fault("manifest-unreadable", (3, 0), causes.MANIFEST_UNREADABLE, None, _manifest_unreadable),
    _spec_fault(4, causes.NO_FACTS_SPEC, FACTS, "missing"),
    _spec_fault(5, causes.FACTS_SPEC_UNREADABLE, FACTS, "unreadable"),
    _spec_fault(6, causes.FACTS_SPEC_HASH_MISMATCH, FACTS, "unhashed"),
    _spec_fault(6, causes.FACTS_SPEC_HASH_MISMATCH, FACTS, "changed"),
    _spec_fault(7, causes.FACTS_SPEC_NOT_APPROVED, FACTS, "pending"),
    _spec_fault(7, causes.FACTS_SPEC_NOT_APPROVED, FACTS, "no_approver"),
    _presents(
        "presents-another-facts-hash",
        None,
        causes.FACTS_SPEC_HASH_DIFFERS,
        (8, 0),
        _setting("facts_spec_hash", OTHER_HASH),
    ),
    _spec_fault(9, causes.NO_MODULE_SPEC, FMTS, "missing"),
    _spec_fault(10, causes.MODULE_SPEC_UNREADABLE, FMTS, "unreadable"),
    _spec_fault(11, causes.MODULE_SPEC_HASH_MISMATCH, FMTS, "unhashed"),
    _spec_fault(11, causes.MODULE_SPEC_HASH_MISMATCH, FMTS, "changed"),
    _spec_fault(12, causes.MODULE_SPEC_NOT_APPROVED, FMTS, "pending"),
    _spec_fault(12, causes.MODULE_SPEC_NOT_APPROVED, FMTS, "no_approver"),
    _presents(
        "presents-another-module-hash",
        None,
        causes.MODULE_SPEC_HASH_DIFFERS,
        (13, 0),
        _setting("module_spec_hash", OTHER_HASH),
    ),
    _presents("presents-another-kind", None, causes.KIND_DIFFERS, (14, 0), _setting("kind", "ot")),
    # a kind in form that the agreed release does not carry: the kinds are the release's data
    _presents(
        "presents-a-kind-the-release-does-not-carry",
        None,
        causes.KIND_DIFFERS,
        (14, 0),
        _setting("kind", "robot"),
    ),
    Fault(
        "names-another",
        (15, 0),
        causes.MANIFEST_DOES_NOT_MATCH,
        "adapter_id",
        _facts(lambda s: s["adapter_identity"].update(adapter_id="someone-else")),
    ),
    Fault(
        "no-time-governance",
        (16, 0),
        causes.TIME_GOVERNANCE_MISSING,
        None,
        lambda m: setattr(m.manifest, "time_governance", None),
    ),
    Fault("version", (17, 0), causes.MANIFEST_DOES_NOT_MATCH, "version", _set("version", "9.9.9")),
    Fault("type", (17, 1), causes.MANIFEST_DOES_NOT_MATCH, "type", _set("type", "BIDIRECTIONAL")),
    Fault("protocol", (17, 2), causes.MANIFEST_DOES_NOT_MATCH, "protocol", _set("protocol", "x+y")),
    Fault("tier", (17, 3), causes.MANIFEST_DOES_NOT_MATCH, "tier", _set("tier", AdapterTier.OT)),
    Fault(
        "output_format",
        (17, 4),
        causes.MANIFEST_DOES_NOT_MATCH,
        "output_format",
        _set("output_format", "csv"),
    ),
    Fault(
        "schema_ref",
        (17, 5),
        causes.MANIFEST_DOES_NOT_MATCH,
        "schema_ref",
        _set("schema_ref", "forge://schemas/forge-wms/v9.9.9"),
    ),
    Fault(
        "context_fields",
        (17, 6),
        causes.MANIFEST_DOES_NOT_MATCH,
        "context_fields",
        lambda m: m.manifest.data_contract.context_fields.pop(),
    ),
    *(
        Fault(
            f"time_governance.{name}",
            (17, 7 + TIME.index(name)),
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
        (18, 1),
        causes.CAPABILITY_NOT_GRANTED,
        "write",
        _claims("write", None, stated=False),
    ),
    Fault(
        "write-says-false-in-words",
        (18, 1),
        causes.CAPABILITY_NOT_GRANTED,
        "write",
        _claims("write", "false"),
    ),
    Fault(
        "write-says-maybe",
        (18, 1),
        causes.CAPABILITY_NOT_GRANTED,
        "write",
        _claims("write", "maybe"),
    ),
    Fault(
        "backfill-false",
        (18, 3),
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


#: Every state a door is run on: three that are admitted, and each fault alone that a module's
#: SDK can present (a manifest that does not decode is presented by a raw sender: law 5).
STATES: tuple[tuple[str, tuple[Fault, ...], Callable[[Module], None] | None], ...] = (
    ("admitted", (), None),
    ("admitted-writer", (), _writer),
    ("granted-not-claimed", (), _claims_less),
    *((fault.name, (fault,), None) for fault in FAULTS if not fault.raw),
)


class Raw:
    """A presentation an SDK sends as it is given: what a state presents, faults included."""

    def __init__(self, fields: dict[str, Any]) -> None:
        self.fields = fields

    def wire(self) -> dict[str, Any]:
        return copy.deepcopy(self.fields)

    def offer(self) -> Offer:
        return offer_of(self.wire())


def presented_for(name: str, folder: Path) -> dict[str, Any]:
    return _module_of(name).presented(folder)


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
    holding = releases_for_tests().hold()
    at = datetime(2026, 12, 10, tzinfo=UTC)
    wrong: list[str] = []
    for number, (faults, label) in enumerate(cases):
        made = state(f"p{number}", faults, None)
        made.write(tmp_path)
        presented = made.presented(tmp_path)
        for source, judged_by_kit in ((specs, False), (kit, True)):
            want = oracle(faults, kit=judged_by_kit)
            try:
                admission = decide(
                    made.presented_manifest(),
                    agreement=copy.deepcopy(presented),
                    specs=source,
                    releases=holding,
                    door=Door.GRPC_REGISTER,
                    at=at,
                )
                got: tuple[str, str | None] | None = None
            except AdmissionRefused as refused:
                got = (refused.cause, _field(refused))
                admission = None
            if got != want:
                wrong.append(f"{label} (kit={judged_by_kit}): decided {got}, the order says {want}")
            if admission is not None:
                _holds_law_2(admission, made, kit=judged_by_kit, presented=presented)
    assert wrong == [], "\n".join(wrong[:10])
    assert len(cases) == 1 + len(FAULTS) + len(FAULTS) * (len(FAULTS) - 1) // 2


def _field(refused: AdmissionRefused) -> str | None:
    """The field a refusal's detail names first, for the causes that name one."""
    if refused.cause == causes.AGREEMENT_INCOMPLETE:
        named = refused.detail.split("agreement: ", 1)[1]
        return named.split(":", 1)[0].split("[", 1)[0].split(".", 1)[0]
    if refused.cause not in (causes.MANIFEST_DOES_NOT_MATCH, causes.CAPABILITY_NOT_GRANTED):
        return None
    return refused.detail.split(":", 1)[0]


def _holds_law_2(
    admission: Admission, made: Module, *, kit: bool, presented: dict[str, Any]
) -> None:
    """L2: admitted only on specs that verify and are approved (or, in the kit, under test),
    with every field the manifest restates equal to its FACTS spec's; and (the agreement's law
    2) only when the hashes and the kind the module presented are those specs' recorded hashes
    and its module spec's kind; and (law 1) on the highest release both hold, for the instance
    that presented it."""
    facts_doc = json.loads(admission.facts_spec.read_bytes())
    module_doc = json.loads(admission.module_spec.read_bytes())
    assert presented["facts_spec_hash"] == facts_doc["integrity"]["spec_hash"]
    assert presented["module_spec_hash"] == module_doc["integrity"]["spec_hash"]
    assert presented["kind"] == module_doc["module_identity"]["kind"]
    agreement = admission.agreement
    held = {(r.name, r.hash) for r in releases_for_tests().hold().held}
    offered = {(item["name"], item["hash"]) for item in presented["releases"]}
    both = sorted(held & offered, key=lambda pair: [int(n) for n in pair[0].split(".")])
    assert both and (agreement.release, agreement.release_hash) == both[-1]
    assert (agreement.kind, agreement.instance_id) == (presented["kind"], presented["instance_id"])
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
    #: the registry still holds it as admitted after its link's goodbye (FB-459: never)
    admitted_after_goodbye: bool = False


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
    """One hub app; each state's module tries the door, after a gRPC Register on the app's own
    link server or without one."""
    _env(monkeypatch, **(LINK_SERVER if registers_first else {"FORGE_GRPC_ENABLED": "false"}))
    sink = InMemoryRecordSink()
    store = restored_store(NAMES) if restored else InMemoryAdapterRegistryStore()
    app = create_app(
        storage_config=StorageConfig(),
        ingest_pipeline=IngestPipeline(fallback_sink=sink),
        adapter_registry_store=store,
        spec_source=SpecSource(folder),
        release_source=releases_for_tests(),
    )
    spoke = Spoke()

    async def channel(url: str) -> InMemoryChannel:
        return InMemoryChannel(spoke)

    dispatcher = app.state.write_dispatcher
    dispatcher._channel_factory = channel
    registry: AdapterRegistry = app.state.adapter_registry
    seen: dict[str, Seen] = {}
    async with (
        running(app),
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
            if registers_first:
                # one Register, as a module sends it; a refusal is named to it, and what the
                # hub kept of it is judged with the rest
                with contextlib.suppress(RegistrationRefusedError):
                    await _register(app, name, folder)
            answer = await _rest_door(client, door, manifest, product)
            if door == Door.SUBSCRIPTION and answer.status_code == 200:
                await _until(lambda a=adapter_id: _stored(sink, a) >= 2)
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
        release_source=releases_for_tests(),
    )
    registry: AdapterRegistry = app.state.adapter_registry
    seen: dict[str, Seen] = {}
    async with running(app):
        port = app.state.grpc_server.port

        async def one(name: str) -> None:
            # Every wait is bounded and none raises: what the link and the hub did is observed
            # and judged, so a wrong decision is a counterexample and never a hang.
            manifest = manifest_for(name)
            channel = GrpcChannel(f"localhost:{port}")
            await channel.connect()
            link = ModuleLink(
                manifest,
                channel,
                retry_seconds=(0.02, 0.05),
                presenting=Raw(presented_for(name, folder)),  # type: ignore[arg-type]
            )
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
            # what the door did, seen while the module runs: its goodbye ends its admission
            # with its session (FB-459), and after it no module is admitted
            result = _seen_on(registry, manifest.adapter_id, sink)
            await link.close(drain_seconds=0)
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            await channel.close()
            result.admitted_after_goodbye = registry.admission(manifest.adapter_id) is not None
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
    from forge_ot.host import OTModuleHost

    manifest = manifest_for(name)
    monkeypatch.setattr(OTModuleAdapter, "manifest", manifest)
    # the hosted module presents what this state presents, from what it holds in process
    presented = presented_for(name, folder)
    monkeypatch.setattr(OTModuleHost, "agreement_fields", lambda self: copy.deepcopy(presented))
    store = restored_store([name]) if restored else InMemoryAdapterRegistryStore()
    app: FastAPI = create_app(
        storage_config=StorageConfig(),
        adapter_registry_store=store,
        spec_source=SpecSource(folder),
        release_source=releases_for_tests(),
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


async def _register(app: FastAPI, name: str, folder: Path) -> str:
    """One Register of the state's module at the app's own link server, presenting what it
    presents, as a module's SDK does."""
    channel = GrpcChannel(f"localhost:{app.state.grpc_server.port}")
    await channel.connect()
    try:
        client = SpokeClient(channel=channel, presenting=Raw(presented_for(name, folder)))  # type: ignore[arg-type]
        return await client.register(manifest_for(name))
    finally:
        await channel.close()


async def _each(records: list[ContextualRecord]) -> Any:
    for record in records:
        yield record


async def run_kit(folder: Path) -> dict[str, Seen]:
    """The conformance kit's hub, judging the specs under test."""
    hub = ReferenceHub(releases=releases_for_tests())
    hub.servicer.admissions = Admissions(
        SpecsUnderTest(folder), releases=hub.releases, clock=hub.clocks.hub
    )
    seen: dict[str, Seen] = {}
    for name in NAMES:
        manifest = manifest_for(name)
        client = SpokeClient(
            channel=hub.channel(),
            now=hub.clocks.module,
            presenting=Raw(presented_for(name, folder)),  # type: ignore[arg-type]
        )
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


async def run_ingest(restored: bool, folder: Path, monkeypatch) -> dict[str, Seen]:
    """The Ingest door (FB-428): each state's module registers at the app's own link server, as
    its SDK presents it; an admitted one then streams, past its link, a good record and one whose
    quality is not set, which the release it agreed does not define. What the door named in the
    trailer, what it stored and what it kept are judged with the rest."""
    import grpc

    from forge_core.clock import utc_now
    from forge_core.link.proto_bridge import contextual_record_to_proto
    from forge_core.link.serialization import spoke_time_to_headers
    from forge_core.models.adapter import SpokeTime
    from forge_core.proto_gen.forge.v1 import adapter_service_pb2_grpc as service_grpc

    _env(monkeypatch, FORGE_GRPC_ENABLED="true", FORGE_GRPC_PORT="0")
    sink = InMemoryRecordSink()
    store = restored_store(NAMES) if restored else InMemoryAdapterRegistryStore()
    app = create_app(
        storage_config=StorageConfig(),
        ingest_pipeline=IngestPipeline(fallback_sink=sink),
        adapter_registry_store=store,
        spec_source=SpecSource(folder),
        release_source=releases_for_tests(),
    )
    registry: AdapterRegistry = app.state.adapter_registry
    seen: dict[str, Seen] = {}
    async with running(app):
        port = app.state.grpc_server.port
        for name in NAMES:
            manifest = manifest_for(name)
            channel = GrpcChannel(f"localhost:{port}")
            await channel.connect()
            client = SpokeClient(channel=channel, presenting=Raw(presented_for(name, folder)))  # type: ignore[arg-type]
            cause = None
            try:
                session = await client.register(manifest)
                await client.configure({})
                await client.start()
            except RegistrationRefusedError as refused:
                cause = refused.cause
            else:
                good = contextual_record_to_proto(a_record(manifest, 1))
                unset = contextual_record_to_proto(a_record(manifest, 2))
                unset.value.quality = 0
                now = utc_now()
                reading = SpokeTime(
                    transmit_time=now,
                    offset_seconds=0.001,
                    round_trip_seconds=0.001,
                    measured_at=now,
                )
                headers = [
                    ("x-forge-adapter-id", manifest.adapter_id),
                    ("x-forge-session-id", session),
                    *spoke_time_to_headers(reading),
                ]

                async def stream(records=(good, unset)):  # type: ignore[no-untyped-def]
                    for record in records:
                        yield record

                async with grpc.aio.insecure_channel(f"localhost:{port}") as raw:
                    try:
                        await service_grpc.AdapterServiceStub(raw).Ingest(
                            stream(), metadata=headers, timeout=10
                        )
                    except grpc.aio.AioRpcError as ended:
                        trailer = dict(ended.trailing_metadata() or ())
                        cause = str(trailer.get("x-forge-refusal-cause", ended.code().name))
            finally:
                await channel.close()
            result = _seen_on(registry, manifest.adapter_id, sink)
            result.cause = cause
            seen[name] = result
    return seen


# ---------------------------------------------------------------------------
# The laws, door by door
# ---------------------------------------------------------------------------

DECIDING = (Door.GRPC_REGISTER, Door.HOSTED_MOUNT, "kit")
ASKING = (Door.BACKFILL, Door.COLLECT, Door.SUBSCRIPTION, Door.WRITE, Door.CURATE)
MOVES_RECORDS = {Door.GRPC_REGISTER, "kit", Door.BACKFILL, Door.COLLECT}
MOVES_RECORDS |= {Door.SUBSCRIPTION, Door.CURATE}
DOOR_RUNS = [
    *((Door.GRPC_REGISTER, False, restored) for restored in (False, True)),
    *((Door.HOSTED_MOUNT, False, restored) for restored in (False, True)),
    ("kit", False, False),
    # the Ingest door, after the module's own gRPC Register (FB-428)
    *((Door.INGEST, True, restored) for restored in (False, True)),
    *(
        (door, first, restored)
        for door in ASKING
        for first in (True, False)
        for restored in (False, True)
    ),
]


def judge(
    door: str, registers_first: bool, restored: bool, seen: dict[str, Seen], folder: Path
) -> list[str]:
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
        if door == Door.INGEST:
            wrong += _judge_ingest(where, got, decided, admitted)
            continue
        # L1: in the registry, and records of it taken, only with an admission in this process
        if got.in_registry != admitted:
            wrong.append(f"{where}: in the registry {got.in_registry}, admitted {admitted}")
        if got.admitted_after_goodbye:
            wrong.append(f"{where}: still admitted after its goodbye")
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
                _holds_law_2(
                    got.admission,
                    _module_of(name),
                    kit=door == "kit",
                    presented=presented_for(name, folder),
                )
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


def _judge_ingest(
    where: str, got: Seen, decided: tuple[str, str | None] | None, admitted: bool
) -> list[str]:
    """The Ingest door (FB-428): an admitted module's stream that holds a value its agreed
    release does not define is refused ``value-not-in-release`` in the trailer, nothing of it is
    stored, and the refusal is counted, kept at the door ``ingest`` and on the module's health; a
    module refused at its Register has no session to stream on, and nothing of it is taken."""
    wrong: list[str] = []
    value = causes.VALUE_NOT_IN_RELEASE
    want = value if admitted else (decided[0] if decided else None)
    door = "ingest" if admitted else "grpc-register"
    if got.in_registry != admitted:
        wrong.append(f"{where}: in the registry {got.in_registry}, admitted {admitted}")
    if got.records:
        wrong.append(f"{where}: {got.records} record(s) of a refused stream stored")
    if got.cause != want:
        wrong.append(f"{where}: refused {got.cause!r}, the door says {want!r}")
    if got.refusals != {want: 1}:
        wrong.append(f"{where}: counted {got.refusals}, refused {{{want!r}: 1}}")
    if got.last is None or (got.last.cause, got.last.door) != (want, door):
        wrong.append(f"{where}: kept {got.last}, refused {want} at {door}")
    health = got.health
    if health is None or health.refusals.get(want) != 1:
        wrong.append(f"{where}: its health shows {health and health.refusals}")
    elif not str(health.last_refusal).startswith(f"{want}:"):
        wrong.append(f"{where}: its health's last refusal is {health.last_refusal!r}")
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
    elif door == Door.INGEST:
        seen = await run_ingest(restored, folder, monkeypatch)
    else:
        seen = await run_rest(door, registers_first, restored, folder, monkeypatch)
    wrong = judge(door, registers_first, restored, seen, folder)
    assert wrong == [], "\n".join(wrong[:12])
    assert len(seen) == len(STATES)


def test_the_bounds() -> None:
    """What the check covers, counted: every cause of the decision is reached by a fault; the two
    causes named at a request and not by the decision (value-not-in-release at the Ingest door,
    FB-428, and not-admitted at the asking doors) by the door runs; every door of the hub by a
    run; every field of the agreement by a fault that leaves it out and one that spells it wrong;
    and the one fault a module's SDK cannot send (a manifest that does not decode) by law 5's raw
    sender and by the decision."""
    reached = {fault.cause for fault in FAULTS}
    assert causes.CAUSES[-2:] == (causes.VALUE_NOT_IN_RELEASE, causes.NOT_ADMITTED)
    assert reached == set(causes.CAUSES[:-2])
    assert {door for door, _, _ in DOOR_RUNS} == {*Door, "kit"}
    assert {door for door, _, _ in DOOR_RUNS if door == Door.INGEST} == {Door.INGEST}
    raw = [fault for fault in FAULTS if fault.raw]
    assert [fault.cause for fault in raw] == [causes.MANIFEST_UNREADABLE]
    assert len(STATES) == 3 + len(FAULTS) - len(raw)
    for name in AGREEMENT_FIELDS:
        cases = [f for f in AGREEMENT_FAULTS if f.field == name]
        assert len(cases) >= 2, name  # left out, and malformed
    assert len(FAULTS) == 55 and len(AGREEMENT_FAULTS) == 18
    assert os.environ.get("FORGE_OT_CONTROL_CONFIG", "") == "" or OT_CONFIG.is_file()


# ---------------------------------------------------------------------------
# Law 1: a session only on a release both hold, the highest
# ---------------------------------------------------------------------------

#: The releases of law 1's bound: three the hub may hold, a release it never holds, and the name
#: of one it holds under another hash.
LAW_1_NAMES = ("1.0.0", "1.1.0", "1.2.0")


@pytest.fixture(scope="module")
def law_1_releases(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    """Every subset of three approved releases, each a folder a hub holds; the offers."""
    from tests.contract_releases import TREE_RELEASES, approved_releases, derived_release

    base = tmp_path_factory.mktemp("law1-all")
    # the tree's two releases, and a third derived from the newest
    assert LAW_1_NAMES[:2] == TREE_RELEASES
    approved_releases(base)
    derived_release(base, "1.2.0")
    hashes = {r.name: r.hash for r in releases.hold(base).held}
    assert sorted(hashes) == list(LAW_1_NAMES)
    folders = {}
    for size in range(len(LAW_1_NAMES) + 1):
        for subset in itertools.combinations(LAW_1_NAMES, size):
            folder = tmp_path_factory.mktemp("law1-held")
            for name in subset:
                shutil.copytree(base / name, folder / name)
            folders[subset] = releases.ReleaseSource(folder)
    offers = [(name, hashes[name]) for name in LAW_1_NAMES]
    offers += [("1.3.0", "e" * 64), ("1.1.0", "d" * 64)]
    return {"folders": folders, "offers": offers}


def law_1_oracle(
    held: tuple[str, ...], offered: tuple[tuple[str, str], ...], hashes: dict[str, str]
) -> tuple[str, str | None]:
    """The cause, and the release agreed: written from the law, not from the code."""
    if not offered:
        return causes.AGREEMENT_INCOMPLETE, None
    names = [name for name, _ in offered]
    if len(set(names)) != len(names):
        return causes.AGREEMENT_INCOMPLETE, None
    both = [name for name, h in offered if name in held and hashes[name] == h]
    if not both:
        return causes.RELEASE_NOT_HELD, None
    return "", max(both, key=lambda name: tuple(int(part) for part in name.split(".")))


async def test_law_1_the_agreed_release(law_1_releases: dict[str, Any], tmp_path: Path) -> None:
    """Every held set (each subset of three releases) by every offered set (each subset of the
    three, one never held and one held name under another hash): 8 x 32 = 256 Registers, each
    at the hub's Register on a fresh hub. A session exists exactly when the oracle agrees one,
    on the release it agrees, and the answer and the session say so."""
    from forge_hub.link.hub_ingest import HubIngestServicer

    manifest = state("law-1", (), None).manifest
    state("law-1", (), None).write(tmp_path)
    presented = state("law-1", (), None).presented(tmp_path)
    offers = law_1_releases["offers"]
    hashes = {name: h for name, h in offers[:3]}
    wrong: list[str] = []
    cases = 0
    for held, source in law_1_releases["folders"].items():
        for size in range(len(offers) + 1):
            for offered in itertools.combinations(offers, size):
                cases += 1
                servicer = HubIngestServicer(
                    admissions=Admissions(SpecSource(tmp_path), releases=source)
                )
                agreement = {
                    **presented,
                    "releases": [{"name": n, "hash": h} for n, h in offered],
                }
                answer = await servicer.register(manifest, agreement=agreement)
                cause, release = law_1_oracle(held, offered, hashes)
                sessions = list(servicer._sessions.values())
                got_release = (answer.get("agreed") or {}).get("name")
                where = f"held {held} offered {[n for n, _ in offered]}"
                if answer.get("cause", "") != cause or got_release != release:
                    wrong.append(f"{where}: {answer.get('cause')!r} {got_release!r}")
                if bool(sessions) != (release is not None):
                    wrong.append(f"{where}: {len(sessions)} session(s)")
                if sessions and sessions[0].agreement.release != release:
                    wrong.append(f"{where}: the session is on {sessions[0].agreement.release}")
                if [item["name"] for item in answer.get("held", [])] != list(held):
                    wrong.append(f"{where}: the answer says the hub holds {answer.get('held')}")
    assert wrong == [], "\n".join(wrong[:10])
    assert cases == 8 * 32


# ---------------------------------------------------------------------------
# Law 5: one cause, the same in the answer, the trailer and on status; never INTERNAL
# ---------------------------------------------------------------------------


def _proto_manifest_faults() -> dict[str, Callable[[Any], None] | None]:
    """Manifests that do not decode, as a raw sender can put them on the wire."""

    def fail_open(proto: Any) -> None:
        proto.time_governance.fail_closed = False

    def upper_case_source(proto: Any) -> None:
        proto.time_governance.time_source = "HUB-NTP"

    return {"fail-open": fail_open, "upper-case-time-source": upper_case_source, "none": None}


async def test_law_5_every_refusal_names_one_cause(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every state (each fault alone, the agreed ones included) and three manifests that do not
    decode, sent by a raw sender to the hub app's own gRPC Register, and every state handed to
    the hub's Register in process: no answer is an internal error; a refused one names exactly
    the oracle's cause, the same in its field and its trailer, with the list's reaction, and
    the hub's status keeps that cause as the module's last refusal."""
    import grpc.aio

    from forge_core.clock import REFUSAL_CAUSE_HEADER
    from forge_core.link.proto_bridge import manifest_to_proto
    from forge_core.proto_gen.forge.v1 import adapter_service_pb2 as service_msg
    from forge_core.proto_gen.forge.v1 import adapter_service_pb2_grpc as service_grpc

    _env(monkeypatch, FORGE_GRPC_ENABLED="true", FORGE_GRPC_PORT="0")
    every = [(fault.name, (fault,)) for fault in FAULTS] + [("admitted", ())]
    for name, faults in every:
        state(ident(f"l5-{name}"), faults, None).write(tmp_path)
    app = create_app(
        storage_config=StorageConfig(),
        adapter_registry_store=InMemoryAdapterRegistryStore(),
        spec_source=SpecSource(tmp_path),
        release_source=releases_for_tests(),
    )
    registry: AdapterRegistry = app.state.adapter_registry
    wrong: list[str] = []

    def request_of(made: Module, manifest: Any) -> Any:
        fields = made.presented(tmp_path)
        return service_msg.RegisterRequest(
            **({"manifest": manifest} if manifest is not None else {}),
            releases=[service_msg.ContractRelease(**item) for item in fields.get("releases", [])],
            **{key: fields.get(key, "") for key in AGREEMENT_FIELDS[1:]},
        )

    async def judge_answer(where: str, adapter_id: str, call: Any, want: str | None) -> None:
        try:
            answer = await call
        except grpc.aio.AioRpcError as error:
            wrong.append(f"{where}: answered {error.code().name}")
            return
        trailer = dict(await call.trailing_metadata() or ()).get(REFUSAL_CAUSE_HEADER)
        if want is None:
            if not answer.accepted or answer.cause or not answer.HasField("agreed"):
                wrong.append(f"{where}: not admitted: {answer.message[:80]}")
            return
        last = registry.admissions.last_refusal(adapter_id)
        health = registry.get_health(adapter_id)
        seen = (answer.cause, trailer, last and last.cause)
        if seen != (want, want, want) or answer.accepted:
            wrong.append(f"{where}: field, trailer, status {seen}; the order says {want}")
        if answer.reaction != causes.REACTIONS[want]:
            wrong.append(f"{where}: reaction {answer.reaction!r}")
        if health is None or not str(health.last_refusal).startswith(f"{want}:"):
            wrong.append(f"{where}: health shows {health and health.last_refusal}")
        if [r.name for r in answer.held] != [r.name for r in releases_for_tests().hold().held]:
            wrong.append(f"{where}: the answer names the releases {list(answer.held)}")

    async with (
        running(app),
        grpc.aio.insecure_channel(f"localhost:{app.state.grpc_server.port}") as channel,
    ):
        stub = service_grpc.AdapterServiceStub(channel)
        for name, faults in every:
            made = state(ident(f"l5-{name}"), faults, None)
            want = oracle(faults)
            if made.manifest_edit is not None:
                for label, edit in _proto_manifest_faults().items():
                    proto = manifest_to_proto(made.manifest)
                    if edit is not None:
                        edit(proto)
                    call = stub.Register(request_of(made, proto if edit else None))
                    await judge_answer(f"grpc {name}/{label}", made.adapter_id, call, want[0])
                continue
            call = stub.Register(request_of(made, manifest_to_proto(made.manifest)))
            await judge_answer(f"grpc {name}", made.adapter_id, call, want and want[0])
    # the in-process door: the hub's Register with the raw values, as the in-process channel
    # hands them
    from forge_hub.link.hub_ingest import HubIngestServicer

    for name, faults in every:
        made = state(ident(f"l5-{name}"), faults, None)
        servicer = HubIngestServicer(
            admissions=Admissions(SpecSource(tmp_path), releases=releases_for_tests())
        )
        raw = made.presented_manifest()
        manifest = raw if isinstance(raw, dict) else pydantic_to_proto(raw)
        answer = await servicer.register(manifest, agreement=made.presented(tmp_path))
        want = oracle(faults)
        got = answer.get("cause") or None
        if got != (want and want[0]) or (got and answer["refusal_cause"] != got):
            wrong.append(f"in process {name}: {got!r}, the order says {want}")
    assert wrong == [], "\n".join(wrong[:12])


# -- law 2: a kind is data of the agreed release (finding 4 of the review of 468c8ba1) ------------


def _gains_a_kind(kind: str) -> Callable[[Path, dict[str, Any]], None]:
    """A derived release whose frozen participant-kinds gains ``kind``, approved by a test owner."""

    def change(folder: Path, document: dict[str, Any]) -> None:
        from tests.contract_releases import write_document

        path = folder / releases.LISTS_FOLDER / f"participant-kinds{releases.LIST_SUFFIX}"
        value = c14n.read_path(path).value
        value["entries"].append({"id": kind, "description": f"A {kind}: a test's new kind."})
        value.pop("integrity", None)
        add_spec_hash(value, changed_by="test")
        approve_spec_hash(value, approved_by=TEST_OWNER)
        write_document(path, value)
        for item in document["files"]["lists"]:
            if item["list"] == "participant-kinds":
                item["spec_hash"] = value["integrity"]["spec_hash"]

    return change


def _specs_of_kind(folder: Path, adapter_id: str, kind: str) -> AdapterManifest:
    """Approved specs for ``adapter_id``, made from forge-wms's, whose module spec states
    ``kind``."""
    from tests.admission_specs import write_spec

    facts = real_spec("facts", "forge-wms")
    facts["adapter_identity"]["adapter_id"] = adapter_id
    write_spec(folder, "facts", adapter_id, facts)
    module = real_spec("fmts", "forge-wms")
    module["module_identity"]["module_id"] = adapter_id
    module["module_identity"]["kind"] = kind
    write_spec(folder, "fmts", adapter_id, module)
    return manifest_of(facts)


def test_law_2_a_new_kind_is_admitted_by_a_release_that_carries_it_and_no_code(
    tmp_path: Path,
) -> None:
    """A module of a kind no code names (``robot-cell``), its module spec stating it: refused
    ``kind-differs`` by a hub whose releases do not carry it, and admitted, with no code
    changed, by a hub that holds a derived release whose participant-kinds gains it."""
    from tests.admission_specs import admit_presenting
    from tests.contract_releases import approved_copy, derived_release

    assert "robot-cell" not in (tree_release().carried("forge.v1.RegisterRequest.kind") or ())
    manifest = _specs_of_kind(tmp_path / "specs", "line-robot", "robot-cell")
    specs = SpecSource(tmp_path / "specs")

    only_tree = tmp_path / "tree-only" / "releases"
    approved_copy(only_tree)
    with pytest.raises(AdmissionRefused) as refused:
        admit_presenting(Admissions(specs, releases=releases.ReleaseSource(only_tree)), manifest)
    assert refused.value.cause == causes.KIND_DIFFERS
    assert "robot-cell" in str(refused.value) and "does not carry" in str(refused.value)

    gains = tmp_path / "gains" / "releases"
    approved_copy(gains)
    derived_release(gains, "1.2.0", change=_gains_a_kind("robot-cell"))
    source = releases.ReleaseSource(gains)
    assert [r.name for r in source.hold().held] == ["1.1.0", "1.2.0"]
    admission = admit_presenting(Admissions(specs, releases=source), manifest)
    assert admission.agreement.release == "1.2.0"
    assert admission.agreement.kind == "robot-cell"


# -- the review of 468c8ba1: what a refusal says, at every door (findings 12 and 14) -------------

NONE_HELD = "this hub holds no contract release"


async def test_when_the_hub_holds_no_release_every_door_says_why(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A hub that holds no release refuses at step A (the module, holding none either, presents
    none) or B (it offers one), and the detail names what the hub does not hold and why: the
    decision, the gRPC Register, the hosted mount and the conformance kit's hub (finding 14)."""
    from tests.admission_specs import (
        LINK_SERVER,
        presenting_for,
        register_over_grpc,
        specs_for_id,
    )

    from forge_hub.admission import AdmissionRefused

    manifest = specs_for_id(tmp_path / "specs", "mod-a")
    specs = SpecSource(tmp_path / "specs")
    empty = tmp_path / "empty"
    empty.mkdir()
    unapproved = tmp_path / "unapproved"
    shutil.copytree(contract_releases_dir() / "1.0.0", unapproved / "1.0.0")
    # The copy awaits its approval whatever the tree's own release says: this test must not
    # depend on whether the owner has approved the tree's release.
    document = unapproved / "1.0.0" / "release.json"
    awaiting = c14n.read_path(document).value
    awaiting["integrity"]["hash_state"] = "pending_review"
    write_document(document, awaiting)
    for where, why in ((empty, "holds no release folder"), (unapproved, "1.0.0: not-approved")):
        source = releases.ReleaseSource(where)
        # step A: the module holds none either; step B: it offers the tree's release
        for offers, cause in (
            (source, causes.AGREEMENT_INCOMPLETE),
            (releases_for_tests(), causes.RELEASE_NOT_HELD),
        ):
            agreement = presenting_for("mod-a", specs, releases=offers).wire()
            with pytest.raises(AdmissionRefused) as refused:
                Admissions(specs, releases=source).admit(
                    manifest, Door.GRPC_REGISTER, agreement=agreement
                )
            assert refused.value.cause == cause
            assert NONE_HELD in str(refused.value) and why in str(refused.value), refused.value

    # the gRPC Register
    _env(monkeypatch, **LINK_SERVER)
    app = create_app(
        storage_config=StorageConfig(),
        spec_source=specs,
        release_source=releases.ReleaseSource(empty),
    )
    async with running(app):
        with pytest.raises(RegistrationRefusedError, match=NONE_HELD):
            await register_over_grpc(app, manifest)

    # the hosted mount
    _env(monkeypatch, FORGE_GRPC_ENABLED="false", FORGE_OT_CONTROL_CONFIG=str(OT_CONFIG))
    monkeypatch.setenv("FORGE_OT_INSTANCE_ID", "ot-1")
    app = create_app(storage_config=StorageConfig(), release_source=releases.ReleaseSource(empty))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://hub") as client:
        shown = (await client.get("/v1/info")).json()["ot_module"]
    assert shown["admitted"] is False and shown["instance_id"] == "ot-1"
    assert NONE_HELD in shown["refusal"] and "holds no release folder" in shown["refusal"]

    # the conformance kit's hub
    hub = ReferenceHub(releases=releases.ReleaseSource(empty))
    hub.servicer.admissions = Admissions(
        SpecsUnderTest(tmp_path / "specs"), releases=hub.releases, clock=hub.clocks.hub
    )
    client = SpokeClient(
        channel=hub.channel(),
        now=hub.clocks.module,
        presenting=presenting_for("mod-a", specs, releases=releases.ReleaseSource(empty)),
    )
    with pytest.raises(RegistrationRefusedError, match=NONE_HELD):
        await client.register(manifest)


def contract_releases_dir() -> Path:
    from forge_core import contract

    return contract.RELEASES_DIR


@pytest.mark.parametrize(
    ("instance", "kept"),
    [("pod-7", "pod-7"), ("Pod 7", None), ("pod-7\n", None), ("", None)],
)
def test_agreement_incomplete_keeps_an_instance_id_in_form(
    tmp_path: Path, instance: str, kept: str | None
) -> None:
    """A Register whose instance id is in form and one other value is not: refused
    ``agreement-incomplete`` under that instance, never as "instance not presented"; an instance
    id out of form is kept as none (finding 12)."""
    from tests.admission_specs import presenting_for, specs_for_id

    from forge_hub.admission import AdmissionRefused

    manifest = specs_for_id(tmp_path, "mod-a")
    specs = SpecSource(tmp_path)
    agreement = presenting_for("mod-a", specs).wire()
    agreement["instance_id"] = instance
    agreement["releases"][0]["hash"] = agreement["releases"][0]["hash"].upper()
    record = Admissions(specs, releases=releases_for_tests())
    with pytest.raises(AdmissionRefused) as refused:
        record.admit(manifest, Door.GRPC_REGISTER, agreement=agreement)
    assert refused.value.cause == causes.AGREEMENT_INCOMPLETE
    assert refused.value.instance_id == kept
    shown = record.describe()["by_instance"]["mod-a"]
    assert list(shown) == [kept or ""]
    assert shown[kept or ""]["last"]["instance_id"] == kept


async def test_the_hosted_modules_own_specs_unreadable_keeps_its_instance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The hosted mount's own-specs-unreadable branch keeps the instance id it has in form."""
    import forge_ot.host as host_module

    own = tmp_path / "fxts"
    shutil.copytree(host_module.OWN_FXTS, own)
    (own / "fmts" / "forge-ot.fmts.json").write_text('{"a": 1, "a": 2}', encoding="utf-8")
    monkeypatch.setattr(host_module, "OWN_FXTS", own)
    _env(monkeypatch, FORGE_GRPC_ENABLED="false", FORGE_OT_CONTROL_CONFIG=str(OT_CONFIG))
    monkeypatch.setenv("FORGE_OT_INSTANCE_ID", "ot-1")
    app = create_app(storage_config=StorageConfig(), release_source=releases_for_tests())
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://hub") as client:
        info = (await client.get("/v1/info")).json()
    assert info["ot_module"]["cause"] == causes.AGREEMENT_INCOMPLETE
    assert info["ot_module"]["instance_id"] == "ot-1"
    assert list(info["admission"]["by_instance"]["forge-ot"]) == ["ot-1"]
