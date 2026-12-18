"""The agreement at Register: what a module presents beside its manifest, and what is agreed.

D-15 Q-3 and T-3 (a module and its hub each state the contract they speak, and use only what
both named; the agreement is on the module's status), T-4 as amended (a session belongs to an
instance), D-17 §12 (a contract release), A-24 item 5; FB-164. Both ends of the link use this:
a module builds what it presents here, and a hub reads what was presented here.

* :class:`Presented` is what one Register presents: the contract releases the module holds (each
  by name and hash), its kind, its instance id and the hashes of its two specs. It is made only
  by :func:`presented`, from the raw values (a ``forge.v1.RegisterRequest`` or the in-process
  mapping of one), which checks each against its form once and refuses with
  :class:`AgreementIncomplete` naming every value missing or malformed. Every layer after it
  uses ``Presented``, never the raw spelling.
* :class:`Agreement` is what a hub agreed with one instance of a module: the highest release
  both hold, the kind and the instance id. It is kept with the admission, the session and the
  registry's entry, and shown on status.
* :class:`Presentation` is a module's own side: its instance id (a required setting, checked
  here, where its settings are read), its two specs as it read them at start
  (:func:`read_module_specs`), and the releases its SDK holds, read by the one reader
  (``forge_core.releases``) at each Register. It presents every release of its major it holds.
  :meth:`Presentation.offer` gives what one Register presents with the releases it offered, from
  the same one reading (:class:`Offer`): the module resolves the release the hub agrees among
  them, and holds its records to it (FB-428).

A value is compared as an exact string and never shown as it was spelled beyond a short ASCII
form; status shows the held release's name.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from google.protobuf.message import Message

from forge_core import c14n
from forge_core.releases import MAJOR, ReleaseSource, semver
from forge_core.trust.ids import NAME

if TYPE_CHECKING:
    from pathlib import Path

    from forge_core.releases import Release

#: The kinds of participant, in the order of the governed list ``participant-kinds``. A test
#: holds them equal to the list and to the module spec schema's ``module_identity.kind``. The
#: code does not read the list at run time, as for the causes of ``admission-refusals``.
#: The form of a kind: the form of an entry's id in a governed list, on the whole string. Which
#: kinds there are is data of the agreed release (the list ``participant-kinds`` it carries for
#: ``forge.v1.RegisterRequest.kind``), never a constant here: the hub's decision holds the kind
#: to the agreed release and to the module spec (``kind-differs``).
KIND_FORM = re.compile(r"[a-z][a-z0-9-]*(\.[a-z][a-z0-9-]*)?")
#: The coded field whose values are the kinds.
KIND_FIELD = "forge.v1.RegisterRequest.kind"
#: How many releases one Register may offer, the same bound on both sides: a module offers the
#: highest this many releases of its major it holds, newest first, and a hub reads no more than
#: this of what a caller sends. It bounds the size of the message (about 80 bytes a release, so
#: some 80 kB at most), not how many releases exist: a module that holds more offers the newest,
#: and the oldest it holds go unoffered.
MAX_OFFERED = 1024
#: How long a presented value may be shown in a refusal's detail.
SHOWN = 80

HASH = re.compile(r"[0-9a-f]{64}")
#: The agreement's fields, as a Register carries them.
FIELDS = ("releases", "kind", "instance_id", "facts_spec_hash", "module_spec_hash")

_ONE_FUNCTION = object()


def _shown(value: object) -> str:
    text = ascii(value)
    return text if len(text) <= SHOWN else f"{text[:SHOWN]}... ({len(text)} characters)"


class AgreementIncomplete(ValueError):  # noqa: N818  (it names the cause, as the list does)
    """A Register that does not present the whole agreement, each value in its form. ``str`` names
    every value missing or malformed, in the order of :data:`FIELDS`. ``instance_id`` is the
    instance id it presented when that id itself was in form, so the refusal is kept and shown by
    instance; None otherwise."""

    def __init__(self, problems: list[str], instance_id: str | None = None) -> None:
        self.problems = list(problems)
        self.instance_id = instance_id
        super().__init__("; ".join(self.problems))


@dataclass(frozen=True)
class Offered:
    """A contract release as a module offers it: a strict semver name of this major, and the
    release document's ``spec_hash``."""

    name: str
    hash: str

    def wire(self) -> dict[str, str]:
        return {"name": self.name, "hash": self.hash}


@dataclass(frozen=True)
class Presented:
    """What one Register presents beside its manifest, each value checked once against its form.
    Made only by :func:`presented`."""

    releases: tuple[Offered, ...]
    kind: str
    instance_id: str
    facts_spec_hash: str
    module_spec_hash: str
    by: object = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self.by is not _ONE_FUNCTION:
            msg = "Presented is made only by forge_core.agreement.presented, which checks it"
            raise TypeError(msg)

    def offered(self) -> tuple[tuple[str, str], ...]:
        return tuple((offer.name, offer.hash) for offer in self.releases)


def _raw_values(raw: object) -> Mapping[str, Any]:
    """The agreement's fields from a ``RegisterRequest`` or an in-process mapping of one. In a
    proto an absent string is empty, so absent and empty are one state here."""
    if isinstance(raw, Message):
        return {
            "releases": [{"name": r.name, "hash": r.hash} for r in getattr(raw, "releases", ())],
            **{name: getattr(raw, name, "") for name in FIELDS[1:]},
        }
    if isinstance(raw, Mapping):
        return raw
    return {}


def presented(raw: object) -> Presented:
    """The agreement a Register presents, read from its raw values; :class:`AgreementIncomplete`
    naming each value that is missing or not in its form. ``None`` presents nothing: a module
    built before the agreement."""
    if raw is not None and not isinstance(raw, Message | Mapping):
        raise AgreementIncomplete([f"the agreement is {type(raw).__name__}, not a Register's"])
    values = _raw_values(raw)
    problems: list[str] = []
    offers = _offers(values.get("releases"), problems)
    kind = _text(
        values,
        "kind",
        lambda v: KIND_FORM.fullmatch(v) is not None,
        "not a kind's form (a governed list's id)",
        problems,
    )
    instance = _text(
        values,
        "instance_id",
        lambda v: NAME.fullmatch(v) is not None,
        "not a name (a-z, 0-9 and inner hyphens, 1 to 63 characters, the whole string)",
        problems,
    )
    hashes = [
        _text(
            values,
            name,
            lambda v: HASH.fullmatch(v) is not None,
            "not 64 lower-case hex",
            problems,
        )
        for name in ("facts_spec_hash", "module_spec_hash")
    ]
    if problems:
        raise AgreementIncomplete(problems, instance_id=instance or None)
    return Presented(
        releases=offers,
        kind=kind,
        instance_id=instance,
        facts_spec_hash=hashes[0],
        module_spec_hash=hashes[1],
        by=_ONE_FUNCTION,
    )


def _offers(raw: object, problems: list[str]) -> tuple[Offered, ...]:
    if raw is None or (isinstance(raw, list | tuple) and not raw):
        problems.append("releases: missing")
        return ()
    if not isinstance(raw, list | tuple):
        problems.append(f"releases: {type(raw).__name__}, not a list")
        return ()
    if len(raw) > MAX_OFFERED:
        problems.append(f"releases: {len(raw)} offered, more than {MAX_OFFERED}")
        return ()
    offers: list[Offered] = []
    for index, item in enumerate(raw):
        name = item.get("name") if isinstance(item, Mapping) else None
        release_hash = item.get("hash") if isinstance(item, Mapping) else None
        version = semver(name)
        if not isinstance(item, Mapping):
            problems.append(f"releases[{index}]: not a release")
        elif version is None:
            problems.append(f"releases[{index}].name: {_shown(name)} is not strict semver")
        elif version[0] != MAJOR:
            problems.append(
                f"releases[{index}].name: {name} is not of this package's major {MAJOR}"
            )
        elif not isinstance(release_hash, str) or HASH.fullmatch(release_hash) is None:
            problems.append(f"releases[{index}].hash: {_shown(release_hash)} is not 64 hex")
        elif any(offer.name == name for offer in offers):
            problems.append(f"releases[{index}].name: {name} is offered twice")
        else:
            offers.append(Offered(str(name), release_hash))
    return tuple(offers)


def _text(
    values: Mapping[str, Any],
    name: str,
    good: Any,
    form: str,
    problems: list[str],
) -> str:
    value = values.get(name)
    if value is None or value == "":
        problems.append(f"{name}: missing")
        return ""
    if not isinstance(value, str) or not good(value):
        problems.append(f"{name}: {_shown(value)} is {form}")
        return ""
    return value


@dataclass(frozen=True)
class Agreement:
    """What a hub agreed with one instance of a module at Register: the highest release both
    hold, by name and hash, the kind and the instance id."""

    release: str
    release_hash: str
    kind: str
    instance_id: str

    def wire(self) -> dict[str, str]:
        """The agreed release as a ``forge.v1.ContractRelease`` in the proto-dict form."""
        return {"name": self.release, "hash": self.release_hash}

    def describe(self) -> dict[str, Any]:
        return {
            "release": self.release,
            "release_hash": self.release_hash,
            "kind": self.kind,
            "instance_id": self.instance_id,
        }


def agreed(presentation: Presented, release: Release) -> Agreement:
    """The agreement on ``release`` with the instance that presented ``presentation``."""
    return Agreement(release.name, release.hash, presentation.kind, presentation.instance_id)


# -- the module's side -------------------------------------------------------------------------


class ModuleSpecsUnreadable(ValueError):  # noqa: N818  (what the module says of its own specs)
    """A module's own spec that cannot be read strictly, or does not verify."""


@dataclass(frozen=True)
class ModuleSpecs:
    """What a module presents of its two specs: their recorded hashes, and its module spec's
    kind. Read once, at start, by :func:`read_module_specs`."""

    facts_spec_hash: str
    module_spec_hash: str
    kind: str


def read_module_specs(facts: Path, module: Path) -> ModuleSpecs:
    """A module's two specs read by the hash form's strict reader and verified; their recorded
    hashes, and the kind its module spec states. Raises :class:`ModuleSpecsUnreadable` with the
    cause when one cannot be read or does not verify."""
    hashes = []
    values = []
    for title, path in (("FACTS spec", facts), ("module spec", module)):
        try:
            document = c14n.read_path(path)
        except (OSError, c14n.Refused) as error:
            msg = f"its {title} {path.name} cannot be read: {type(error).__name__}: {error}"
            raise ModuleSpecsUnreadable(msg) from error
        verdict = c14n.verify(document)
        if verdict.verified is not True:
            msg = f"its {title} {path.name} does not verify: {verdict.message}"
            raise ModuleSpecsUnreadable(msg)
        hashes.append(document.value["integrity"]["spec_hash"])
        values.append(document.value)
    identity = values[1].get("module_identity")
    kind = identity.get("kind") if isinstance(identity, dict) else None
    if not isinstance(kind, str):
        msg = f"its module spec {module.name} states no kind"
        raise ModuleSpecsUnreadable(msg)
    return ModuleSpecs(facts_spec_hash=hashes[0], module_spec_hash=hashes[1], kind=kind)


def module_spec_paths(fxts: Path, module_id: str) -> tuple[Path, Path]:
    """Where a module keeps its two specs in its own ``fxts`` folder (D-17 A-3)."""
    return (fxts / "facts" / f"{module_id}.facts.json", fxts / "fmts" / f"{module_id}.fmts.json")


def _offered(releases: ReleaseSource) -> tuple[Release, ...]:
    """The releases a module offers: the highest :data:`MAX_OFFERED` of this major the source
    holds now, newest first, from one reading of it."""
    held = sorted(releases.hold().of_major(MAJOR), key=lambda r: r.version, reverse=True)
    return tuple(held[:MAX_OFFERED])


def _fields(
    instance_id: object, specs: ModuleSpecs, offered: tuple[Release, ...]
) -> dict[str, Any]:
    return {
        "releases": [release.wire() for release in offered],
        "kind": specs.kind,
        "instance_id": instance_id,
        "facts_spec_hash": specs.facts_spec_hash,
        "module_spec_hash": specs.module_spec_hash,
    }


def raw_presentation(
    *, instance_id: object, specs: ModuleSpecs, releases: ReleaseSource
) -> dict[str, Any]:
    """The agreement's fields as a Register carries them (the proto-dict form), with every
    release of this major the releases source holds now. Not checked here: a hub checks them."""
    return _fields(instance_id, specs, _offered(releases))


@dataclass(frozen=True)
class Offer:
    """What one Register presents (``fields``, the proto-dict form) and the releases it offered,
    as the module holds them, from the same one reading (FB-428): the module resolves the
    release the hub agrees among these, so it holds its records to a release it read itself."""

    fields: dict[str, Any]
    releases: tuple[Release, ...]

    def find(self, agreed: object) -> Release | None:
        """The release offered whose name and hash are the agreed release's, compared as exact
        strings; None for any other answer."""
        if not isinstance(agreed, Mapping):
            return None
        name, release_hash = agreed.get("name"), agreed.get("hash")
        return next(
            (r for r in self.releases if r.name == name and r.hash == release_hash),
            None,
        )


class Presentation:
    """A module's side of the agreement: what its SDK presents at every Register.

    ``instance_id`` is the identity of this one running process (in Kubernetes the pod's name,
    through the downward API; never a value copied to every replica): a required setting,
    checked here once by :data:`forge_core.trust.ids.NAME` on the whole string, so a module with
    no valid one does not start. ``releases`` is where its SDK holds releases: the contract its
    package carries by default.
    """

    def __init__(
        self, *, instance_id: str, specs: ModuleSpecs, releases: ReleaseSource | None = None
    ) -> None:
        if not isinstance(instance_id, str) or NAME.fullmatch(instance_id) is None:
            msg = (
                f"the instance id {_shown(instance_id)} is not a name (a-z, 0-9 and inner "
                "hyphens, 1 to 63 characters): each running module has its own"
            )
            raise ValueError(msg)
        self.instance_id = instance_id
        self.specs = specs
        self.releases = releases if releases is not None else ReleaseSource()

    def offer(self) -> Offer:
        """What one Register presents, and the releases it offers, from one reading of what the
        module holds now."""
        offered = _offered(self.releases)
        return Offer(fields=_fields(self.instance_id, self.specs, offered), releases=offered)

    def wire(self) -> dict[str, Any]:
        """The agreement's fields for one Register: the releases held now."""
        return self.offer().fields

    def describe(self) -> dict[str, Any]:
        return {
            "instance_id": self.instance_id,
            "kind": self.specs.kind,
            "facts_spec_hash": self.specs.facts_spec_hash,
            "module_spec_hash": self.specs.module_spec_hash,
        }


__all__ = [
    "FIELDS",
    "KIND_FIELD",
    "KIND_FORM",
    "MAX_OFFERED",
    "Agreement",
    "AgreementIncomplete",
    "ModuleSpecs",
    "ModuleSpecsUnreadable",
    "Offer",
    "Offered",
    "Presentation",
    "Presented",
    "agreed",
    "module_spec_paths",
    "presented",
    "raw_presentation",
    "read_module_specs",
]
