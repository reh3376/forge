"""Admission: the one decision that lets a module attach to this hub (D-18 step 1, FB-256).

``docs/decisions/approved-spec-register.md`` §5 to §9 and §12. A module, or its data, reaches a
hub by one of several doors: gRPC Register, the hosted module's mount, the conformance kit's
hub, the hub's pulls, its subscriptions, its writes and the curation service; and a hub puts
back at start what it stored of the modules it knew. The REST register and REST ingest are
retired (FB-123): a module registers and sends records only over gRPC (A-1).
:func:`decide` is the one place a module is admitted (AD-1): given a manifest and the door
it came by, it gives an :class:`Admission`, or raises :class:`AdmissionRefused` with one cause.
The doors that register a module decide; the others ask the registry whether the module was
admitted in this process, and refuse it as ``not-admitted`` when it was not.

The decision, in this order; the first step that fails names the cause (``forge_core.admission``,
the governed list ``admission-refusals``):

1-4. The module's FACTS spec is found by its id, read by the hash form's strict reader, its
     recorded hash verifies, and it is approved.
5-8. The same for its module spec (FMTS). Only its approval is read in step 1; holding the
     manifest to its content is step 2 (FB-140).
9.   The FACTS spec names this module.
10.  The manifest declares its time governance (``time-governance-missing``; the hub named it
     ``time_governance_missing`` before, and the module retried it for ever).
11.  The manifest is held to the FACTS spec (AD-3, §12): version, type, protocol, tier, record
     format, schema reference, context fields, and every field of the time governance. Each
     either matches or refuses, and the detail names the first that differs.
12.  Every capability the manifest claims is one the spec grants. The spec's values are read
     once by the one boolean rule (``forge_core.coerce``): the text "false" is false.

Where the specs are, and how their approval is judged, is a :class:`SpecSource`, passed in as
data; there is no switch that turns admission off (AD-10). A hub app reads the files it carries
and takes as approved what their integrity block marks approved. That approval is not signed
yet (signed approval records are step 3, FB-486), and the hub says so on ``/v1/info``. The
conformance kit's hub judges the spec under test ``under-conformance-test`` (case 10); only the
kit makes that source, and a hub app refuses to be built with it.

What is decided, admitted or refused, is kept in this hub's memory (:class:`Admissions`) and
starts again with it (A-25 HS-6): a refused module was told the cause, stops, and keeps its
refusal on its own status, so nothing is lost when the hub restarts.
"""

from __future__ import annotations

import logging
import os
import stat
from collections import Counter, OrderedDict
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Any, ClassVar, NoReturn

from pydantic import ValidationError

from forge_core import admission as causes
from forge_core import c14n, telemetry
from forge_core.clock import utc_now
from forge_core.coerce import AmbiguousValueError, boolean
from forge_core.fxts import locations
from forge_core.models.adapter import (
    AdapterCapabilities,
    AdapterHealth,
    AdapterState,
    DataContract,
    TimeGovernance,
)
from forge_core.trust.ids import NAME

if TYPE_CHECKING:
    from collections.abc import Callable
    from datetime import datetime
    from pathlib import Path

    from forge_core.models.adapter import AdapterManifest

logger = logging.getLogger(__name__)

#: How a hub judges a spec's approval in step 1: from its integrity block's fields.
APPROVED = "approved"
#: How the conformance kit's hub judges the spec under test (the admission record's case 10).
UNDER_CONFORMANCE_TEST = "under-conformance-test"

#: What ``/v1/info`` says of the approvals a hub reads (step 1 of D-18 §9).
APPROVALS_NOTE = (
    "approval is read from each spec's integrity block (hash_state and approved_by); it is "
    "not signed yet (signed approval records are D-18 step 3, FB-486)"
)
#: How many modules' refusals the hub keeps: the last of each, and its counts by cause. A caller
#: names whatever id it likes, so the record is bounded: past this, the module refused longest
#: ago goes, and how many went is counted and shown. The counts by cause are kept whole.
KEPT_MODULES = 1000
#: How long a value a refusal shows may be: a longer one is cut, and its length is said. An id
#: that is not a module name is shown shorter still. So no refusal holds more than a fixed size.
SHOWN_VALUE = 120
SHOWN_ID = 80
#: What ``/v1/info`` says of where the record of admissions and refusals is kept.
KEPT_NOTE = (
    "in this hub's memory: it starts again with the hub (A-25 HS-6); a refused module was "
    "told the cause, stops, and keeps its refusal on its own status"
)


class Door(StrEnum):
    """The ways a module, or its data, reaches a hub (D-18 §3 and §12)."""

    GRPC_REGISTER = "grpc-register"
    HOSTED_MOUNT = "hosted-mount"
    BACKFILL = "backfill"
    COLLECT = "collect"
    SUBSCRIPTION = "subscription"
    WRITE = "write"
    #: records handed to the curation service, which stores what it curates (FB-256)
    CURATE = "curate"


def is_module_name(adapter_id: object) -> bool:
    """Whether ``adapter_id`` is a module name: the governed name form of an identity
    (``forge_core.trust.ids``), lower-case letters, digits and inner hyphens, 1 to 63
    characters. Only a module name names a spec, and only one is kept as it was sent."""
    return isinstance(adapter_id, str) and NAME.fullmatch(adapter_id) is not None


def shown_id(adapter_id: object) -> str:
    """A module id as the hub keys and shows it: a module name as it is; anything else in an
    ASCII spelling cut to :data:`SHOWN_ID` characters, with its length when cut. Always short
    and always JSON-encodable, whatever was sent (a lone surrogate, megabytes)."""
    if is_module_name(adapter_id):
        return str(adapter_id)
    return _cut(ascii(adapter_id), SHOWN_ID, len(adapter_id) if isinstance(adapter_id, str) else 0)


def shown(value: object) -> str:
    """A value a refusal's detail shows: its ASCII spelling, cut to :data:`SHOWN_VALUE`
    characters, with its length when cut."""
    text = ascii(value)
    return _cut(text, SHOWN_VALUE, len(text))


def shown_text(text: str) -> str:
    """A message a refusal's detail quotes (a reader's or the disk's): in ASCII, unquoted, cut
    as :func:`shown` cuts a value."""
    spelled = text.encode("ascii", "backslashreplace").decode("ascii")
    return _cut(spelled, SHOWN_VALUE, len(spelled))


def _cut(text: str, limit: int, length: int) -> str:
    if len(text) <= limit:
        return text
    return f"{text[:limit]}... ({length} characters)"


class AdmissionRefused(Exception):  # noqa: N818  (it names the hub's answer, as the causes do)
    """A module refused at a door, under one cause; ``str`` is ``"<cause>: <detail>"``."""

    def __init__(self, cause: str, detail: str, *, adapter_id: str, door: str) -> None:
        if cause not in causes.CAUSES:
            msg = f"{cause!r} is not a cause of admission-refusals"
            raise ValueError(msg)
        self.cause = cause
        self.detail = detail
        #: The module as the hub keys and shows it (:func:`shown_id`): what was sent, when it is
        #: a module name; a short ASCII spelling of it otherwise.
        self.adapter_id = shown_id(adapter_id)
        self.door = str(door)
        super().__init__(f"{cause}: {detail}")


@dataclass(frozen=True)
class Admission:
    """A module admitted at a door, with what it was admitted on.

    ``manifest`` is the manifest as admitted: the decision held it to the FACTS spec, so what
    it claims is what the spec grants. ``clock_class`` is the tolerance class the FACTS spec's
    time governance states: the hub holds the module's clock to the spec's class, never to the
    one a manifest sends (FB-427). ``approval`` is how the specs' approval was judged.
    """

    adapter_id: str
    manifest: AdapterManifest
    door: str
    approval: str
    facts_spec: Path
    facts_hash: str
    module_spec: Path
    module_hash: str
    clock_class: str
    at: datetime

    def describe(self) -> dict[str, Any]:
        return {
            "adapter_id": self.adapter_id,
            "door": self.door,
            "approval": self.approval,
            "facts_spec": {"path": _shown(self.facts_spec), "hash": self.facts_hash},
            "module_spec": {"path": _shown(self.module_spec), "hash": self.module_hash},
            "clock_class": self.clock_class,
            "at": self.at.isoformat(),
        }


@dataclass(frozen=True)
class Refusal:
    """One refusal as the hub keeps it: the last one of each module is shown."""

    adapter_id: str
    cause: str
    detail: str
    door: str
    at: datetime

    def describe(self) -> dict[str, Any]:
        return {
            "cause": self.cause,
            "detail": self.detail,
            "door": self.door,
            "at": self.at.isoformat(),
        }


class SpecSource:
    """Where a hub finds a module's FACTS spec and its module spec, and how it judges approval.

    Without a folder: the specs this hub carries, wherever each module keeps its own (D-17 A-3,
    ``forge_core.fxts.locations``). With a folder: ``<id>.facts.json`` and ``<id>.fmts.json``
    in it, which is how a test gives a hub its own approved specs. Either way a spec is approved
    when its integrity block says ``approved`` and names who approved it.
    """

    #: How this source judges approval. A hub app is built only on a source that judges
    #: ``approved``; the conformance kit's source is the one that does not.
    approval: ClassVar[str] = APPROVED

    def __init__(self, folder: Path | None = None) -> None:
        self.folder = folder

    def find(self, framework: str, adapter_id: str) -> Path | None:
        """The spec file of ``framework`` (``facts`` or ``fmts``) for the module, or None.

        Only a module name names a spec: an id comes from outside, and is never a path. A spec
        is found only when a file of exactly its name is in the folder's listing: a disk that
        ignores case or normalises Unicode would otherwise answer ``FORGE-MES`` with
        ``forge-mes``'s file.
        """
        if not is_module_name(adapter_id):
            return None
        name = f"{adapter_id}.{framework}.json"
        if self.folder is None:
            return locations.find_spec(framework, name)
        path = self.folder / name
        try:
            listed = name in os.listdir(self.folder)
            mode = path.stat().st_mode
        except (FileNotFoundError, NotADirectoryError):
            return None
        except OSError:
            # There, and it cannot be looked at: its reading says why (``*-spec-unreadable``).
            # Asked by ``stat`` and not ``is_file``, whose answer to this changed in Python 3.14.
            return path
        return path if listed and stat.S_ISREG(mode) else None

    def judge(self, integrity: dict[str, Any]) -> str | None:
        """How a spec whose hash verified is approved, or None when it is not: it is marked
        approved and names who approved it, with at least one letter or digit (a name of
        spaces or of invisible characters such as U+200B names no one)."""
        state, by = integrity.get("hash_state"), integrity.get("approved_by")
        if state == "approved" and isinstance(by, str) and any(c.isalnum() for c in by):
            return APPROVED
        return None

    def where(self) -> str:
        return str(self.folder) if self.folder is not None else "the specs this hub carries"

    def describe(self) -> dict[str, Any]:
        return {"specs": self.where(), "approval": self.approval}


def _shown(path: Path) -> str:
    """A spec's path from the checkout's root when it is in the checkout, else as it is."""
    try:
        return str(path.resolve().relative_to(locations.REPO_ROOT))
    except ValueError:
        return str(path)


@dataclass(frozen=True)
class _Kind:
    """One of the two specs a module is admitted on, and the four causes of its steps."""

    framework: str
    title: str
    missing: str
    unreadable: str
    hash_mismatch: str
    not_approved: str


_FACTS = _Kind(
    "facts",
    "FACTS spec",
    causes.NO_FACTS_SPEC,
    causes.FACTS_SPEC_UNREADABLE,
    causes.FACTS_SPEC_HASH_MISMATCH,
    causes.FACTS_SPEC_NOT_APPROVED,
)
_MODULE = _Kind(
    "fmts",
    "module spec (FMTS)",
    causes.NO_MODULE_SPEC,
    causes.MODULE_SPEC_UNREADABLE,
    causes.MODULE_SPEC_HASH_MISMATCH,
    causes.MODULE_SPEC_NOT_APPROVED,
)

#: The manifest's capabilities, in the order they are held to the spec.
_CAPABILITIES = tuple(AdapterCapabilities.model_fields)
#: The time governance's fields, in the order they are held to the spec.
_TIME_FIELDS = tuple(TimeGovernance.model_fields)


@dataclass(frozen=True)
class _Spec:
    path: Path
    value: dict[str, Any]
    spec_hash: str
    approval: str


def decide(manifest: AdapterManifest, *, specs: SpecSource, door: str, at: datetime) -> Admission:
    """Admit the module at ``door``, or raise :class:`AdmissionRefused` with its one cause."""
    adapter_id = manifest.adapter_id

    def refuse(cause: str, detail: str) -> NoReturn:
        raise AdmissionRefused(cause, detail, adapter_id=adapter_id, door=door)

    if not is_module_name(adapter_id):
        # Before anything is looked up or kept: an id that is not a module name names no spec.
        refuse(
            causes.NO_FACTS_SPEC,
            f"the id {shown_id(adapter_id)} is not a module name (a-z, 0-9 and inner hyphens, "
            "1 to 63 characters), so it names no spec",
        )
    facts = _approved_spec(_FACTS, specs, adapter_id, refuse)
    module = _approved_spec(_MODULE, specs, adapter_id, refuse)

    identity = facts.value.get("adapter_identity")
    identity = identity if isinstance(identity, dict) else {}
    named = identity.get("adapter_id")
    if named != adapter_id:
        refuse(
            causes.MANIFEST_DOES_NOT_MATCH,
            f"adapter_id: the FACTS spec {facts.path.name} names the module {shown(named)}, the "
            f"manifest {shown(adapter_id)}",
        )
    governance = manifest.time_governance
    if governance is None:
        # The message the hub gave before this decision existed; the cause is the list's now.
        raise AdmissionRefused(
            causes.TIME_GOVERNANCE_MISSING,
            f"the manifest of '{adapter_id}' declares no time_governance, so the hub has no "
            "tolerance class to hold its clock to; the registration is refused (one clock, "
            "FB-093)",
            adapter_id=adapter_id,
            door=door,
        )
    spec_time = _held_to_the_spec(manifest, governance, facts, identity, refuse)
    _capabilities_granted(manifest, facts, refuse)
    return Admission(
        adapter_id=adapter_id,
        manifest=manifest,
        door=str(door),
        approval=facts.approval,
        facts_spec=facts.path,
        facts_hash=facts.spec_hash,
        module_spec=module.path,
        module_hash=module.spec_hash,
        clock_class=spec_time.tolerance_class,
        at=at,
    )


def _approved_spec(
    kind: _Kind, specs: SpecSource, adapter_id: str, refuse: Callable[[str, str], NoReturn]
) -> _Spec:
    """Steps 1 to 4 (and 5 to 8) for one spec: found, read strictly, verified, approved."""
    path = specs.find(kind.framework, adapter_id)
    if path is None:
        refuse(kind.missing, f"no {kind.title} for '{adapter_id}' in {specs.where()}")
    try:
        document = c14n.read_path(path)
    except c14n.Refused as refused:
        refuse(
            kind.unreadable,
            f"the {kind.title} {path.name} is refused by the hash form: {shown_text(str(refused))}",
        )
    except OSError as error:
        refuse(
            kind.unreadable,
            f"the {kind.title} {path.name} could not be read: {type(error).__name__}: "
            f"{shown_text(str(error))}",
        )
    verdict = c14n.verify(document)
    if verdict.verified is not True:
        said = f"{verdict.cause}: {verdict.message}" if verdict.cause else verdict.message
        refuse(
            kind.hash_mismatch,
            f"the {kind.title} {path.name} does not verify: {shown_text(said)}",
        )
    integrity = document.value["integrity"]  # an object: it verified
    approval = specs.judge(integrity)
    if approval is None:
        refuse(
            kind.not_approved,
            f"the {kind.title} {path.name} is {shown(integrity.get('hash_state'))}, approved by "
            f"{shown(integrity.get('approved_by'))}: a module is admitted only on approved specs",
        )
    return _Spec(path=path, value=document.value, spec_hash=document.spec_hash, approval=approval)


def _held_to_the_spec(
    manifest: AdapterManifest,
    governance: TimeGovernance,
    facts: _Spec,
    identity: dict[str, Any],
    refuse: Callable[[str, str], NoReturn],
) -> TimeGovernance:
    """Step 11: each field the manifest restates matches the FACTS spec, or refuses.

    The spec's data contract and time governance are read once to the types the manifest's
    are (a field the spec leaves out takes the type's default, as the manifest's does), and
    every field is compared. Returns the spec's time governance.
    """
    name = facts.path.name

    def differs(field: str, spec_value: Any, manifest_value: Any) -> NoReturn:
        refuse(
            causes.MANIFEST_DOES_NOT_MATCH,
            f"{field}: the FACTS spec {name} states {shown(spec_value)}, the manifest "
            f"{shown(manifest_value)}",
        )

    for field in ("version", "type", "protocol"):
        if identity.get(field) != getattr(manifest, field):
            differs(field, identity.get(field), getattr(manifest, field))
    if identity.get("tier") != manifest.tier.value:
        differs("tier", identity.get("tier"), manifest.tier.value)

    raw_contract = facts.value.get("data_contract")
    try:
        contract = DataContract.model_validate(raw_contract)
    except ValidationError as error:
        refuse(
            causes.MANIFEST_DOES_NOT_MATCH,
            f"data_contract: the FACTS spec {name} states no data contract a manifest can be "
            f"held to ({_first_error(error)})",
        )
    if contract.output_format != manifest.data_contract.output_format:
        differs("output_format", contract.output_format, manifest.data_contract.output_format)
    if contract.schema_ref != manifest.data_contract.schema_ref:
        differs("schema_ref", contract.schema_ref, manifest.data_contract.schema_ref)
    spec_fields, manifest_fields = (
        set(contract.context_fields),
        set(manifest.data_contract.context_fields),
    )
    if spec_fields != manifest_fields:
        refuse(
            causes.MANIFEST_DOES_NOT_MATCH,
            f"context_fields: the manifest lacks {shown(sorted(spec_fields - manifest_fields))} "
            f"and adds {shown(sorted(manifest_fields - spec_fields))} against the FACTS spec "
            f"{name}",
        )

    raw_time = facts.value.get("time_governance")
    try:
        spec_time = TimeGovernance.model_validate(raw_time)
    except ValidationError as error:
        refuse(
            causes.MANIFEST_DOES_NOT_MATCH,
            f"time_governance: the FACTS spec {name} states no time governance a clock can be "
            f"held to ({_first_error(error)})",
        )
    for field in _TIME_FIELDS:
        spec_value, manifest_value = getattr(spec_time, field), getattr(governance, field)
        if spec_value != manifest_value:
            differs(f"time_governance.{field}", spec_value, manifest_value)
    return spec_time


def _capabilities_granted(
    manifest: AdapterManifest, facts: _Spec, refuse: Callable[[str, str], NoReturn]
) -> None:
    """Step 12: a capability the manifest claims is one the spec grants."""
    stated = facts.value.get("capabilities")
    stated = stated if isinstance(stated, dict) else {}
    for capability in _CAPABILITIES:
        if not getattr(manifest.capabilities, capability):
            continue  # granted and not claimed is fine
        if capability not in stated:
            refuse(
                causes.CAPABILITY_NOT_GRANTED,
                f"{capability}: the manifest claims it and the FACTS spec {facts.path.name} "
                "does not state it",
            )
        value = stated[capability]
        try:
            granted = boolean(value, name=f"capabilities.{capability}")
        except AmbiguousValueError:
            refuse(
                causes.CAPABILITY_NOT_GRANTED,
                f"{capability}: the manifest claims it and the FACTS spec {facts.path.name} "
                f"states {shown(value)}, which is not a boolean",
            )
        if not granted:
            refuse(
                causes.CAPABILITY_NOT_GRANTED,
                f"{capability}: the manifest claims it and the FACTS spec {facts.path.name} "
                f"states {shown(value)}",
            )


def _first_error(error: ValidationError) -> str:
    first = error.errors()[0]
    where = ".".join(str(part) for part in first.get("loc", ())) or "the section"
    return shown_text(f"{where}: {first.get('msg')}")


def refusal_health(
    refused: AdmissionRefused, refusals: dict[str, int], at: datetime
) -> AdapterHealth:
    """How a refused module is shown on its health: degraded, with the cause and the counts."""
    return AdapterHealth(
        adapter_id=refused.adapter_id,
        state=AdapterState.DEGRADED,
        last_check=at,
        error_message=str(refused),
        refusals=refusals,
        last_refusal=str(refused),
    )


class Admissions:
    """The hub's decision and its record of what it refused, by cause and by module.

    One per hub, shared by every door: the gRPC servicer and the hosted module's mount decide
    through :meth:`admit`, and the doors that only ask whether a module was admitted record their
    refusals through :meth:`note`. Which modules are admitted in this process is the
    registry's to keep (``forge_hub.api.registry``), set by the doors that register a module.

    Everything here lives in the hub's memory and starts again with it (A-25 HS-6).
    """

    def __init__(
        self, specs: SpecSource | None = None, *, clock: Callable[[], datetime] = utc_now
    ) -> None:
        self.specs = specs if specs is not None else SpecSource()
        self._clock = clock
        self._counts: Counter[str] = Counter()
        #: The modules refused most recently last, at most :data:`KEPT_MODULES` of them.
        self._by_module: OrderedDict[str, Counter[str]] = OrderedDict()
        self._last: dict[str, Refusal] = {}
        self.modules_not_kept = 0
        self.admitted = 0

    def admit(self, manifest: AdapterManifest, door: str) -> Admission:
        """The decision at ``door``. A refusal is recorded before it is raised."""
        try:
            admission = decide(manifest, specs=self.specs, door=door, at=self._clock())
        except AdmissionRefused as refused:
            self.note(refused)
            raise
        self.admitted += 1
        logger.info(
            "Module %s admitted at %s on %s (%s)",
            admission.adapter_id,
            admission.door,
            admission.facts_spec.name,
            admission.approval,
        )
        return admission

    def note(self, refused: AdmissionRefused) -> Refusal:
        """Count one refusal under its cause, keep it as the module's last, and say so."""
        refusal = Refusal(
            adapter_id=refused.adapter_id,
            cause=refused.cause,
            detail=refused.detail,
            door=refused.door,
            at=self._clock(),
        )
        self._counts[refused.cause] += 1
        self._by_module.setdefault(refused.adapter_id, Counter())[refused.cause] += 1
        self._by_module.move_to_end(refused.adapter_id)
        self._last[refused.adapter_id] = refusal
        while len(self._by_module) > KEPT_MODULES:
            gone, _ = self._by_module.popitem(last=False)
            self._last.pop(gone, None)
            self.modules_not_kept += 1
        telemetry.record_refusal(refused.adapter_id, refused.cause)
        logger.error("Module %s refused at %s: %s", refused.adapter_id, refused.door, refused)
        return refusal

    def refusals(self, adapter_id: str) -> dict[str, int]:
        """The module's admission refusals by cause."""
        return dict(self._by_module.get(shown_id(adapter_id), {}))

    def last_refusal(self, adapter_id: str) -> Refusal | None:
        return self._last.get(shown_id(adapter_id))

    def health_of(self, adapter_id: str) -> AdapterHealth | None:
        """The module's health as this record shows its last refusal, while the record holds
        it: for an id the registry does not know, this is the only place a refusal lives."""
        last = self._last.get(shown_id(adapter_id))
        if last is None:
            return None
        said = f"{last.cause}: {last.detail}"
        return AdapterHealth(
            adapter_id=last.adapter_id,
            state=AdapterState.DEGRADED,
            last_check=last.at,
            error_message=said,
            refusals=self.refusals(adapter_id),
            last_refusal=said,
        )

    def describe(self) -> dict[str, Any]:
        return {
            "specs": self.specs.describe(),
            "approvals": APPROVALS_NOTE,
            "admissions_given": self.admitted,
            "refusals": dict(sorted(self._counts.items())),
            "last_refusal": {
                adapter_id: refusal.describe() for adapter_id, refusal in sorted(self._last.items())
            },
            "modules_kept_at_most": KEPT_MODULES,
            "modules_not_kept": self.modules_not_kept,
            "kept": KEPT_NOTE,
        }
