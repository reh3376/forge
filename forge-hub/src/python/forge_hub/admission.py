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
the governed list ``admission-refusals``). The agreement at Register is read first, before the
manifest is decoded (D-15 Q-3, T-3, T-4; D-17 §12; FB-164):

A.   What the module presents beside its manifest is all there and in form
     (``agreement-incomplete``, ``forge_core.agreement.presented``): the contract releases it
     holds, its kind, its instance id and the hashes of its two specs.
B.   Some release it offers is one this hub holds, by name and hash (``release-not-held``); the
     agreed release is the highest both hold.
C.   The manifest decodes under the agreed release (``manifest-unreadable``): the hub no longer
     decodes it before any decision, and never answers a Register INTERNAL for what it presents.
1-4. The module's FACTS spec is found by its id, read by the hash form's strict reader, its
     recorded hash verifies, and it is approved; then the hash the module presents is among the
     approved hashes the source gives for it (``facts-spec-hash-differs``; one today, and
     promotion, D-18 step 4, changes the source and not the decision).
5-8. The same for its module spec (FMTS), with ``module-spec-hash-differs``; then the kind the
     module presents is one the agreed release carries for ``forge.v1.RegisterRequest.kind`` and
     its module spec's (``kind-differs``). Holding the manifest to the module
     spec's content is FB-140.
9.   The FACTS spec names this module.
10.  The manifest declares its time governance (``time-governance-missing``; the hub named it
     ``time_governance_missing`` before, and the module retried it for ever).
11.  The manifest is held to the FACTS spec (AD-3, §12): version, type, protocol, tier, record
     format, schema reference, context fields, and every field of the time governance. Each
     either matches or refuses, and the detail names the first that differs.
12.  Every capability the manifest claims is one the spec grants. The spec's values are read
     once by the one boolean rule (``forge_core.coerce``): the text "false" is false.

Which contract releases the hub holds is a :class:`~forge_core.releases.ReleaseSource`, passed in
as data as the specs are: the contract the hub carries by default, a test's folder in tests. It
is read at each decision, by the one reader the module SDK uses too.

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
from forge_core.agreement import KIND_FIELD, Agreement, AgreementIncomplete, agreed, presented
from forge_core.clock import utc_now
from forge_core.coerce import AmbiguousValueError, boolean
from forge_core.fxts import locations
from forge_core.models.adapter import (
    AdapterCapabilities,
    AdapterHealth,
    AdapterManifest,
    AdapterState,
    DataContract,
    TimeGovernance,
)
from forge_core.releases import ReleaseSource
from forge_core.trust.ids import NAME

if TYPE_CHECKING:
    from collections.abc import Callable
    from datetime import datetime
    from pathlib import Path

    from forge_core.link.codes import NotInRelease
    from forge_core.releases import Holding, Release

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
#: How many refusals the hub keeps by module and instance: the last of each, and its counts by
#: cause. A caller names whatever module id and instance id it likes, so the record is bounded
#: on the pair: past this, the pair refused longest ago goes, and how many went is counted and
#: shown. The counts by cause are kept whole.
KEPT_MODULES = 1000
#: How a refusal whose instance id was not in form is kept: under no instance.
NO_INSTANCE = ""
#: How long a value a refusal shows may be: a longer one is cut, and its length is said. An id
#: that is not a module name is shown shorter still. So no refusal holds more than a fixed size.
SHOWN_VALUE = 120
SHOWN_ID = 80
#: How much of why the hub holds no release, and of the releases it holds, a refusal shows.
SHOWN_WHY = 600
#: How many of the releases a module offered a refusal names (the rest are counted).
SHOWN_OFFERS = 8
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
    #: a stream of an admitted module's session: no decision here, but a refusal of a value the
    #: agreed release does not define is noted at it (``value-not-in-release``, FB-428)
    INGEST = "ingest"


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

    def __init__(
        self,
        cause: str,
        detail: str,
        *,
        adapter_id: str,
        door: str,
        instance_id: str | None = None,
    ) -> None:
        if cause not in causes.CAUSES:
            msg = f"{cause!r} is not a cause of admission-refusals"
            raise ValueError(msg)
        self.cause = cause
        self.detail = detail
        #: The module as the hub keys and shows it (:func:`shown_id`): what was sent, when it is
        #: a module name; a short ASCII spelling of it otherwise. A refusal of the agreement's
        #: steps, before the manifest is decoded, keys it by the id the manifest names
        #: (:func:`named_id`).
        self.adapter_id = shown_id(adapter_id)
        self.door = str(door)
        #: The instance that presented the agreement, once its presentation was read; None when
        #: it presented none in form (T-4 as amended: a session belongs to an instance).
        self.instance_id = instance_id
        #: What the hub's answer says the module must do (the list's reaction for the cause).
        self.reaction = causes.REACTIONS[cause]
        #: The releases the hub held when it decided: every answer names them (Q-3).
        self.held: tuple[Release, ...] = ()
        super().__init__(f"{cause}: {detail}")


@dataclass(frozen=True)
class Admission:
    """A module admitted at a door, with what it was admitted on.

    ``manifest`` is the manifest as admitted: the decision held it to the FACTS spec, so what
    it claims is what the spec grants. ``clock_class`` is the tolerance class the FACTS spec's
    time governance states: the hub holds the module's clock to the spec's class, never to the
    one a manifest sends (FB-427); ``clock_probe_interval_seconds`` is the probe interval that
    spec declares, which says how long a reading of the module's clock stays current (FB-520).
    ``approval`` is how the specs' approval was judged.
    ``agreement`` is the release agreed with the instance that registered, its kind and its
    instance id (D-15 T-3, T-4); ``held`` the releases the hub held when it decided.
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
    clock_probe_interval_seconds: float
    at: datetime
    agreement: Agreement
    held: tuple[Release, ...] = ()

    @property
    def release(self) -> Release | None:
        """The agreed release, as the hub held it when it decided: every door that reads this
        module's records holds them to it (FB-428). None only for an admission built without the
        releases it was decided on."""
        return next(
            (
                held
                for held in self.held
                if held.name == self.agreement.release and held.hash == self.agreement.release_hash
            ),
            None,
        )

    def describe(self) -> dict[str, Any]:
        return {
            "adapter_id": self.adapter_id,
            "door": self.door,
            "approval": self.approval,
            "facts_spec": {"path": _shown(self.facts_spec), "hash": self.facts_hash},
            "module_spec": {"path": _shown(self.module_spec), "hash": self.module_hash},
            "clock_class": self.clock_class,
            "clock_probe_interval_seconds": self.clock_probe_interval_seconds,
            "agreement": self.agreement.describe(),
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
    instance_id: str | None = None

    def describe(self) -> dict[str, Any]:
        return {
            "cause": self.cause,
            "detail": self.detail,
            "door": self.door,
            "instance_id": self.instance_id,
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

    def approved_hashes(self, framework: str, adapter_id: str, spec_hash: str) -> frozenset[str]:
        """The hashes of the module's spec of ``framework`` this hub admits it on, the approved
        spec it found being ``spec_hash``. One today: a hub holds one version of each spec;
        promotion (D-18 step 4) gives more, and changes this and not the decision."""
        del framework, adapter_id
        return frozenset({spec_hash})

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
    """One of the two specs a module is admitted on, and the five causes of its steps."""

    framework: str
    title: str
    missing: str
    unreadable: str
    hash_mismatch: str
    not_approved: str
    hash_differs: str


_FACTS = _Kind(
    "facts",
    "FACTS spec",
    causes.NO_FACTS_SPEC,
    causes.FACTS_SPEC_UNREADABLE,
    causes.FACTS_SPEC_HASH_MISMATCH,
    causes.FACTS_SPEC_NOT_APPROVED,
    causes.FACTS_SPEC_HASH_DIFFERS,
)
_MODULE = _Kind(
    "fmts",
    "module spec (FMTS)",
    causes.NO_MODULE_SPEC,
    causes.MODULE_SPEC_UNREADABLE,
    causes.MODULE_SPEC_HASH_MISMATCH,
    causes.MODULE_SPEC_NOT_APPROVED,
    causes.MODULE_SPEC_HASH_DIFFERS,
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


def read_manifest(raw: object, *, release: Release | None = None) -> AdapterManifest:
    """A manifest as a Register carries it, decoded by the one reader (``forge_core.link.reader``,
    FB-428) under the agreed release: a ``forge.v1.AdapterManifest`` from the wire, or its
    in-process mapping; a manifest model a door built in this process (the hosted module's) was
    validated when it was built and is held to the release as it is. Raises ``ValueError`` (a
    validation error, and a coded value the release does not define, such as an unset tier,
    among them), ``TypeError``, ``LookupError`` or ``AttributeError`` when it does not decode;
    the decision names that ``manifest-unreadable``."""
    from forge_core.link import reader

    if isinstance(raw, AdapterManifest):
        return reader.held_to(raw, release) if release is not None else raw
    return reader.read_manifest(raw, release=release)


#: What a manifest that does not decode raises (:func:`read_manifest`).
_UNDECODED = (ValueError, TypeError, LookupError, AttributeError)


def named_id(raw: object) -> str:
    """The module id a Register's manifest names, as it was sent, without decoding the manifest:
    only to key and show a refusal of the agreement's steps, which come before the decoding.
    Nothing is decided on it; the empty string when the manifest names none."""
    from google.protobuf.message import Message

    if isinstance(raw, AdapterManifest):
        named: object = raw.adapter_id
    elif isinstance(raw, Message):
        named = getattr(raw, "adapter_id", "")
    elif isinstance(raw, dict):
        named = raw.get("adapter_id", "")
    else:
        named = ""
    return named if isinstance(named, str) else ""


def decide(
    manifest: object,
    *,
    agreement: object,
    specs: SpecSource,
    releases: Holding,
    door: str,
    at: datetime,
) -> Admission:
    """Admit the module at ``door``, or raise :class:`AdmissionRefused` with its one cause.

    ``agreement`` is what the Register presented beside its manifest, raw (a
    ``forge.v1.RegisterRequest``, or its in-process mapping); ``manifest`` is the manifest as it
    came (:func:`read_manifest`); ``releases`` is what the hub holds now.
    """
    # When the hub itself holds no release, every refusal of the agreement's steps says so, and
    # why: a module cannot be told its offer is wrong when it is the hub that holds nothing.
    holds_none = (
        f"; this hub holds no contract release: {_cut(releases.why_none(), SHOWN_WHY, 0)}"
        if not releases.held
        else ""
    )
    try:
        presentation = presented(agreement)
    except AgreementIncomplete as missing:
        raise AdmissionRefused(
            causes.AGREEMENT_INCOMPLETE,
            f"the Register does not present the whole agreement: {shown_text(str(missing))}"
            f"{holds_none}",
            adapter_id=named_id(manifest),
            door=door,
            instance_id=missing.instance_id,
        ) from None
    instance = presentation.instance_id
    release = releases.highest_of(presentation.offered())
    if release is None:
        held = ", ".join(f"{r.name} ({r.hash[:12]})" for r in releases.held) or "none"
        offers = presentation.offered()
        offered = ", ".join(f"{name} ({h[:12]})" for name, h in offers[:SHOWN_OFFERS])
        if len(offers) > SHOWN_OFFERS:
            offered += f" and {len(offers) - SHOWN_OFFERS} more"
        raise AdmissionRefused(
            causes.RELEASE_NOT_HELD,
            f"no contract release the module offers is one this hub holds: it offers {offered}; "
            f"the hub holds {_cut(held, SHOWN_WHY, 0)}{holds_none}",
            adapter_id=named_id(manifest),
            door=door,
            instance_id=instance,
        )
    try:
        decoded = read_manifest(manifest, release=release)
    except _UNDECODED as error:
        raise AdmissionRefused(
            causes.MANIFEST_UNREADABLE,
            f"the manifest does not decode under release {release.name}: "
            f"{type(error).__name__}: {shown_text(str(error))}",
            adapter_id=named_id(manifest),
            door=door,
            instance_id=instance,
        ) from None
    adapter_id = decoded.adapter_id

    def refuse(cause: str, detail: str) -> NoReturn:
        raise AdmissionRefused(
            cause, detail, adapter_id=adapter_id, door=door, instance_id=instance
        )

    if not is_module_name(adapter_id):
        # Before anything is looked up or kept: an id that is not a module name names no spec.
        refuse(
            causes.NO_FACTS_SPEC,
            f"the id {shown_id(adapter_id)} is not a module name (a-z, 0-9 and inner hyphens, "
            "1 to 63 characters), so it names no spec",
        )
    facts = _approved_spec(_FACTS, specs, adapter_id, refuse)
    _presented_hash(_FACTS, specs, adapter_id, facts, presentation.facts_spec_hash, refuse)
    module = _approved_spec(_MODULE, specs, adapter_id, refuse)
    _presented_hash(_MODULE, specs, adapter_id, module, presentation.module_spec_hash, refuse)
    identity_of_module = module.value.get("module_identity")
    stated_kind = identity_of_module.get("kind") if isinstance(identity_of_module, dict) else None
    # Which kinds there are is data of the agreed release, never a constant of this code: a new
    # kind of participant is a new entry of participant-kinds and a release that carries it.
    kinds = release.carried(KIND_FIELD) or ()
    if presentation.kind not in kinds:
        refuse(
            causes.KIND_DIFFERS,
            f"the module presents the kind {presentation.kind}, which the agreed release "
            f"{release.name} does not carry for {KIND_FIELD} (it carries "
            f"{shown(list(kinds))})",
        )
    if presentation.kind != stated_kind:
        refuse(
            causes.KIND_DIFFERS,
            f"the module presents the kind {presentation.kind}; its module spec "
            f"{module.path.name} states {shown(stated_kind)}",
        )
    manifest = decoded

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
        refuse(
            causes.TIME_GOVERNANCE_MISSING,
            f"the manifest of '{adapter_id}' declares no time_governance, so the hub has no "
            "tolerance class to hold its clock to; the registration is refused (one clock, "
            "FB-093)",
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
        clock_probe_interval_seconds=spec_time.clock_probe_interval_seconds,
        at=at,
        agreement=agreed(presentation, release),
        held=releases.held,
    )


def _presented_hash(
    kind: _Kind,
    specs: SpecSource,
    adapter_id: str,
    spec: _Spec,
    presented_hash: str,
    refuse: Callable[[str, str], NoReturn],
) -> None:
    """The hash the module presents is one of the approved hashes the source gives for it."""
    approved = specs.approved_hashes(kind.framework, adapter_id, spec.spec_hash)
    if presented_hash not in approved:
        refuse(
            kind.hash_differs,
            f"the module presents its {kind.title} as {presented_hash[:16]}…; the hub admits "
            f"{', '.join(sorted(h[:16] + '…' for h in approved))} ({spec.path.name})",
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


def value_refused(
    not_in: NotInRelease,
    *,
    adapter_id: str,
    door: str,
    instance_id: str | None,
    release: Release,
    then: str,
) -> AdmissionRefused:
    """A refusal ``value-not-in-release`` (FB-428): a record of an admitted module, at ``door``,
    holds a value the release it agreed does not define. The detail names the field, the value as
    shown, why, and what ``then`` happened. Made only where the release carries the cause; the
    caller notes it."""
    return AdmissionRefused(
        causes.VALUE_NOT_IN_RELEASE,
        f"{not_in.field} holds {not_in.shown}, which the agreed release {release.name} does not "
        f"define ({not_in.why}); {then}",
        adapter_id=adapter_id,
        door=door,
        instance_id=instance_id or None,
    )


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
        self,
        specs: SpecSource | None = None,
        *,
        releases: ReleaseSource | None = None,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self.specs = specs if specs is not None else SpecSource()
        #: Where the hub holds its contract releases: the contract it carries by default.
        self.releases = releases if releases is not None else ReleaseSource()
        self._clock = clock
        self._counts: Counter[str] = Counter()
        #: Refusals by (module, instance), the most recent last, at most :data:`KEPT_MODULES`
        #: pairs; the instance is :data:`NO_INSTANCE` when none was presented in form.
        self._by_pair: OrderedDict[tuple[str, str], Counter[str]] = OrderedDict()
        self._last: dict[tuple[str, str], Refusal] = {}
        #: Each module's kept instances, for the lookups by module.
        self._instances: dict[str, dict[str, None]] = {}
        self.modules_not_kept = 0
        self.admitted = 0

    def admit(self, manifest: object, door: str, *, agreement: object) -> Admission:
        """The decision at ``door`` on what one Register presented: its manifest and the
        agreement, each as it came. A refusal is recorded before it is raised; either way the
        answer names the releases the hub held when it decided."""
        holding = self.releases.hold()
        try:
            admission = decide(
                manifest,
                agreement=agreement,
                specs=self.specs,
                releases=holding,
                door=door,
                at=self._clock(),
            )
        except AdmissionRefused as refused:
            refused.held = holding.held
            self.note(refused)
            raise
        self.admitted += 1
        logger.info(
            "Module %s (instance %s) admitted at %s on %s (%s), release %s",
            admission.adapter_id,
            admission.agreement.instance_id,
            admission.door,
            admission.facts_spec.name,
            admission.approval,
            admission.agreement.release,
        )
        return admission

    def held(self) -> tuple[Release, ...]:
        """The releases this hub holds now (for an answer that is not a decision)."""
        return self.releases.hold().held

    def note(self, refused: AdmissionRefused) -> Refusal:
        """Count one refusal under its cause, keep it as the module's last, and say so."""
        refusal = Refusal(
            adapter_id=refused.adapter_id,
            cause=refused.cause,
            detail=refused.detail,
            door=refused.door,
            at=self._clock(),
            instance_id=refused.instance_id,
        )
        self._counts[refused.cause] += 1
        pair = (refused.adapter_id, refused.instance_id or NO_INSTANCE)
        self._by_pair.setdefault(pair, Counter())[refused.cause] += 1
        self._by_pair.move_to_end(pair)
        self._last[pair] = refusal
        instances = self._instances.setdefault(pair[0], {})
        instances.pop(pair[1], None)
        instances[pair[1]] = None  # the most recent last
        while len(self._by_pair) > KEPT_MODULES:
            gone, _ = self._by_pair.popitem(last=False)
            self._last.pop(gone, None)
            left = self._instances.get(gone[0], {})
            left.pop(gone[1], None)
            if not left:
                self._instances.pop(gone[0], None)
            self.modules_not_kept += 1
        telemetry.record_refusal(refused.adapter_id, refused.cause)
        logger.error(
            "Module %s (instance %s) refused at %s: %s",
            refused.adapter_id,
            refused.instance_id or "not presented",
            refused.door,
            refused,
        )
        return refusal

    def refusals(self, adapter_id: str, instance_id: str | None = None) -> dict[str, int]:
        """The admission refusals under a module id by cause: of every instance, or with
        ``instance_id`` of that one instance only (an admitted module's own health)."""
        module = shown_id(adapter_id)
        if instance_id is not None:
            return dict(self._by_pair.get((module, instance_id), {}))
        total: Counter[str] = Counter()
        for instance in self._instances.get(module, {}):
            total.update(self._by_pair.get((module, instance), {}))
        return dict(total)

    def last_refusal(self, adapter_id: str, instance_id: str | None = None) -> Refusal | None:
        """The last refusal under a module id: of any instance, or of ``instance_id``."""
        module = shown_id(adapter_id)
        if instance_id is not None:
            return self._last.get((module, instance_id))
        return self._latest(module)

    def _latest(self, module: str) -> Refusal | None:
        """The last refusal kept under a module as the record keys it (already shown)."""
        instances = list(self._instances.get(module, {}))
        return self._last.get((module, instances[-1])) if instances else None

    def health_of(self, adapter_id: str) -> AdapterHealth | None:
        """The module's health as this record shows its last refusal, while the record holds
        it: for an id the registry does not know, this is the only place a refusal lives."""
        last = self.last_refusal(adapter_id)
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
            # the contract releases the hub holds, and each release folder it does not hold with
            # its fault (FB-164); read now, as every decision reads them
            "releases": self.releases.describe(),
            "approvals": APPROVALS_NOTE,
            "admissions_given": self.admitted,
            "refusals": dict(sorted(self._counts.items())),
            "last_refusal": {
                module: refusal.describe()
                for module in sorted(self._instances)
                if (refusal := self._latest(module)) is not None
            },
            # every refusal kept, by module and by instance ("" when none was in form): the
            # refusals of another caller under a running module's id are here, never on its
            # own health
            "by_instance": {
                module: {
                    instance: {
                        "refusals": dict(self._by_pair[(module, instance)]),
                        "last": self._last[(module, instance)].describe(),
                    }
                    for instance in instances
                }
                for module, instances in sorted(self._instances.items())
            },
            "modules_kept_at_most": KEPT_MODULES,
            "modules_not_kept": self.modules_not_kept,
            "kept": KEPT_NOTE,
        }
