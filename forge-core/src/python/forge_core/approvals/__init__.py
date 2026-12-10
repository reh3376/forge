"""A signed approval: the record, the manifest, the chain and the verdict (D-20 §14;
``forge-core/docs/fxts/forge-approval-v1.md`` §4 to §6).

A record (``forge-approval/1``) says what was approved, bound to its content, schema, binding
and run. A manifest (``forge-manifest/1``) is one approval act: the record hashes it approves
and withdraws, the digest of the manifest before it, and the signatures of the act. A chain is
the manifests of one deployment from number 1; :func:`read_chain` accepts it whole or refuses
it at its first bad manifest. :func:`judge` says whether a record counts against an accepted
chain and what is true of its subject now, or names the one cause it does not.

Every document is read by ``sha256-c14n-v1`` first; every refusal is one cause of the governed
list ``approval-refusals`` (a test holds :data:`CAUSES` equal to it). Nothing here reads a
clock or the repository: part 2 (FB-486) reads the files and gives the present.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

from forge_core import c14n
from forge_core.trust import fido
from forge_core.trust.fido import Authorities, Refused

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

__all__ = [
    "CAUSES",
    "MEANINGS",
    "Authorities",
    "Chain",
    "ChainRefused",
    "Manifest",
    "Present",
    "Record",
    "Refused",
    "Subject",
    "extends",
    "judge",
    "read_chain",
    "read_manifest",
    "read_record",
]

RECORD_FORM = "forge-approval/1"
MANIFEST_FORM = "forge-manifest/1"
#: The meanings a record may carry: the governed list ``approval-meanings`` (D-20 SG-10 as
#: §14 AC-5 has it).
MEANINGS = ("released", "authored", "reviewed", "approved")
#: Every cause, in the order the definition names them: §3.3, §5.3, §5.4, §6.
CAUSES = (
    "signature-malformed",
    "sshsig-version",
    "key-type-not-allowed",
    "not-a-security-key",
    "key-not-enrolled",
    "key-wrong-role",
    "wrong-application",
    "wrong-namespace",
    "reserved-not-empty",
    "hash-not-sha512",
    "no-user-presence",
    "no-user-verification",
    "backed-up-credential",
    "flag-not-allowed",
    "high-s",
    "signature-invalid",
    "counter-not-risen",
    "manifest-unreadable",
    "manifest-malformed",
    "other-deployment",
    "other-authorities-version",
    "number-not-next",
    "previous-not-last",
    "empty-act",
    "subject-twice",
    "record-twice",
    "record-already-listed",
    "withdrawal-not-approved",
    "unsigned",
    "key-twice",
    "below-accepted",
    "fork",
    "record-unreadable",
    "record-malformed",
    "other-authority",
    "not-listed",
    "withdrawn",
    "content-changed",
    "schema-changed",
    "binding-changed",
    "seq-below-main",
    "run-not-let-through",
)
KINDS = ("spec", "list", "schema", "gap")
OUTCOMES = ("PASS", "INCOMPLETE", "FAIL")
#: At most this many signatures on one manifest (§5.1).
MAX_SIGNATURES = 16

_NAME = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_HEX64 = re.compile(r"[0-9a-f]{64}")


class _Malformed(Exception):  # noqa: N818  (internal: the form is not followed)
    pass


def _exactly(value: Any, *keys: str) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != set(keys):
        raise _Malformed(f"an object with exactly {', '.join(keys)}")
    return value


def _name(value: Any) -> str:
    if not isinstance(value, str) or not _NAME.fullmatch(value):
        raise _Malformed("a name")
    return value


def _hex64(value: Any) -> str:
    if not isinstance(value, str) or not _HEX64.fullmatch(value):
        raise _Malformed("64 lower-case hex digits")
    return value


def _text(value: Any, most: int) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= most:
        raise _Malformed(f"a string of 1 to {most} characters")
    return value


def _integer(value: Any, least: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < least:
        raise _Malformed(f"an integer of at least {least}")
    return value


def _hexes(value: Any) -> tuple[str, ...]:
    if not isinstance(value, list) or not value:
        raise _Malformed("a list of 1 or more hashes")
    return tuple(_hex64(item) for item in value)


@dataclass(frozen=True)
class Subject:
    """What an approval is of: a spec, a governed list, a schema version or an accepted gap."""

    kind: str
    framework: str | None
    id: str


def _subject(value: Any) -> Subject:
    found = _exactly(value, "kind", "framework", "id")
    kind = found["kind"]
    if kind not in KINDS:
        raise _Malformed("a subject's kind")
    framework = found["framework"]
    if kind in ("spec", "schema"):
        framework = _name(framework)
    elif framework is not None:
        raise _Malformed("a list or a gap names no framework")
    return Subject(kind, framework, _text(found["id"], 256))


@dataclass(frozen=True)
class Record:
    """A record as §4 has it, with its hash."""

    hash: str
    authority: str
    subject: Subject
    binds: str | None
    content_hash: str
    schema: tuple[str, str] | None
    run: Mapping[str, Any] | None
    seq: int
    scope: str
    signer: Mapping[str, str]
    meaning: str


def _record(value: Any, digest: str) -> Record:
    found = _exactly(
        value,
        "form",
        "authority",
        "subject",
        "binds",
        "content",
        "schema",
        "run",
        "seq",
        "scope",
        "signer",
        "meaning",
    )
    if found["form"] != RECORD_FORM:
        raise _Malformed("the form")
    binds = None if found["binds"] is None else _name(found["binds"])
    content = _exactly(found["content"], "hash", "method")
    if content["method"] != "sha256-c14n-v1":
        raise _Malformed("the content's method")
    schema = None
    if found["schema"] is not None:
        given = _exactly(found["schema"], "version", "hash")
        schema = (_text(given["version"], 64), _hex64(given["hash"]))
    run = None
    if found["run"] is not None:
        given = _exactly(found["run"], "runner", "version", "outcome", "verdicts", "not_run")
        _name(given["runner"])
        _text(given["version"], 64)
        if given["outcome"] not in OUTCOMES:
            raise _Malformed("a run's outcome")
        _hex64(given["verdicts"])
        if not isinstance(given["not_run"], list):
            raise _Malformed("a run's checks not run")
        for item in given["not_run"]:
            pair = _exactly(item, "check", "gap")
            _text(pair["check"], 256)
            _text(pair["gap"], 256)
        run = MappingProxyType(dict(given))
    scope = found["scope"]
    if scope != "repository" and not (
        isinstance(scope, str) and scope.startswith("hub:") and _NAME.fullmatch(scope[4:])
    ):
        raise _Malformed("the scope")
    signer = _exactly(found["signer"], "id", "name", "role")
    _name(signer["id"])
    _text(signer["name"], 256)
    _name(signer["role"])
    if found["meaning"] not in MEANINGS:
        raise _Malformed("the meaning")
    return Record(
        hash=digest,
        authority=_name(found["authority"]),
        subject=_subject(found["subject"]),
        binds=binds,
        content_hash=_hex64(content["hash"]),
        schema=schema,
        run=run,
        seq=_integer(found["seq"], 1),
        scope=scope,
        signer=MappingProxyType(dict(signer)),
        meaning=found["meaning"],
    )


def read_record(data: bytes) -> Record:
    """A record (§6 steps 1 and 2), or :class:`Refused`."""
    try:
        document = c14n.read(data)
    except c14n.Refused as exc:
        raise Refused("record-unreadable", str(exc)) from None
    try:
        return _record(document.value, document.digest)
    except _Malformed as exc:
        raise Refused("record-malformed", str(exc)) from None


@dataclass(frozen=True)
class Manifest:
    """A manifest as §5.1 has it, with its signed bytes and its digest (§5.2): the signed
    bytes leave the signatures out, the digest covers the whole manifest."""

    deployment: str
    authorities_version: int
    number: int
    previous: str | None
    approved: tuple[tuple[Subject, tuple[str, ...]], ...]
    withdrawn: tuple[tuple[Subject, tuple[str, ...]], ...]
    signatures: tuple[str, ...]
    signed: bytes
    digest: str


def _entries(value: Any) -> tuple[tuple[Subject, tuple[str, ...]], ...]:
    if not isinstance(value, list):
        raise _Malformed("a list of subjects and their records")
    found = []
    for item in value:
        entry = _exactly(item, "subject", "records")
        found.append((_subject(entry["subject"]), _hexes(entry["records"])))
    return tuple(found)


def read_manifest(data: bytes) -> Manifest:
    """A manifest (§5.3 steps 1 and 2), or :class:`Refused`."""
    try:
        document = c14n.read(data)
    except c14n.Refused as exc:
        raise Refused("manifest-unreadable", str(exc)) from None
    try:
        found = _exactly(
            document.value,
            "form",
            "deployment",
            "authorities_version",
            "number",
            "previous",
            "approved",
            "withdrawn",
            "signatures",
        )
        if found["form"] != MANIFEST_FORM:
            raise _Malformed("the form")
        number = _integer(found["number"], 1)
        previous = found["previous"]
        if number == 1:
            if previous is not None:
                raise _Malformed("manifest 1 names no previous")
        else:
            previous = _hex64(previous)
        signatures = found["signatures"]
        if not isinstance(signatures, list) or len(signatures) > MAX_SIGNATURES:
            raise _Malformed(f"a list of at most {MAX_SIGNATURES} signatures")
        if not all(isinstance(item, str) for item in signatures):
            raise _Malformed("each signature a string")
        signed = document.without("signatures")
        return Manifest(
            deployment=_name(found["deployment"]),
            authorities_version=_integer(found["authorities_version"], 1),
            number=number,
            previous=previous,
            approved=_entries(found["approved"]),
            withdrawn=_entries(found["withdrawn"]),
            signatures=tuple(signatures),
            signed=signed,
            # The whole manifest, its signatures with it, so the chain binds every
            # credential's counter (§14, choice 4 as amended 2026-12-10).
            digest=document.digest,
        )
    except _Malformed as exc:
        raise Refused("manifest-malformed", str(exc)) from None


class ChainRefused(Refused):
    """A chain refused at one manifest: its cause, and that manifest's number."""

    def __init__(self, cause: str, number: int, detail: str = "") -> None:
        super().__init__(cause, f"manifest {number}" + (f": {detail}" if detail else ""))
        self.number = number


@dataclass(frozen=True)
class Chain:
    """An accepted chain: each manifest's digest, what it approved and withdrew, and each
    credential's last counter (§5.3)."""

    deployment: str
    digests: tuple[str, ...]
    approved: Mapping[Subject, frozenset[str]] = field(default_factory=dict)
    withdrawn: frozenset[tuple[Subject, str]] = frozenset()
    counters: Mapping[str, int] = field(default_factory=dict)


def read_chain(authorities: Authorities, manifests: Sequence[bytes]) -> Chain:
    """The chain of these manifests, read in order from number 1, or :class:`ChainRefused` at
    the first that is refused (§5.3)."""
    digests: list[str] = []
    approved: dict[Subject, set[str]] = {}
    withdrawn: set[tuple[Subject, str]] = set()
    counters: dict[str, int] = {}
    for number, data in enumerate(manifests, start=1):
        try:
            manifest = read_manifest(data)
            _accept(manifest, number, authorities, digests, approved, withdrawn, counters)
        except ChainRefused:
            raise
        except Refused as exc:
            raise ChainRefused(exc.cause, number, exc.detail) from None
        digests.append(manifest.digest)
    return Chain(
        deployment=authorities.deployment,
        digests=tuple(digests),
        approved=MappingProxyType({s: frozenset(h) for s, h in approved.items()}),
        withdrawn=frozenset(withdrawn),
        counters=MappingProxyType(dict(counters)),
    )


def _accept(
    manifest: Manifest,
    number: int,
    authorities: Authorities,
    digests: list[str],
    approved: dict[Subject, set[str]],
    withdrawn: set[tuple[Subject, str]],
    counters: dict[str, int],
) -> None:
    """Accept manifest ``number`` into the chain (§5.3 steps 3 to 13), changing the state only
    when every step passes."""
    if manifest.deployment != authorities.deployment:  # 3
        raise Refused("other-deployment", manifest.deployment)
    if manifest.authorities_version != authorities.version:  # 4
        raise Refused("other-authorities-version", str(manifest.authorities_version))
    if manifest.number != number:  # 5
        raise Refused("number-not-next", f"{manifest.number}, not {number}")
    if manifest.previous != (digests[-1] if digests else None):  # 6
        raise Refused("previous-not-last")
    if not manifest.approved and not manifest.withdrawn:  # 7
        raise Refused("empty-act")
    for entries in (manifest.approved, manifest.withdrawn):  # 8
        subjects = [subject for subject, _ in entries]
        if len(set(subjects)) != len(subjects):
            raise Refused("subject-twice")
    seen: set[str] = set()  # 9
    for _, hashes in (*manifest.approved, *manifest.withdrawn):
        for digest in hashes:
            if digest in seen:
                raise Refused("record-twice", digest)
            seen.add(digest)
    ever = {digest for hashes in approved.values() for digest in hashes}
    for _, hashes in manifest.approved:  # 10
        for digest in hashes:
            if digest in ever:
                raise Refused("record-already-listed", digest)
    for subject, hashes in manifest.withdrawn:  # 11
        for digest in hashes:
            if digest not in approved.get(subject, ()) or (subject, digest) in withdrawn:
                raise Refused("withdrawal-not-approved", digest)
    if not manifest.signatures:  # 12
        raise Refused("unsigned")
    signed: dict[str, int] = {}
    for signature in manifest.signatures:  # 13
        counted = fido.check(signature, manifest.signed, authorities, "release", counters)
        if counted.credential in signed:
            raise Refused("key-twice", counted.credential)
        signed[counted.credential] = counted.counter
    for subject, hashes in manifest.approved:
        approved.setdefault(subject, set()).update(hashes)
    for subject, hashes in manifest.withdrawn:
        withdrawn.update((subject, digest) for digest in hashes)
    counters.update(signed)


def extends(kept: Sequence[str], offered: Sequence[str]) -> None:
    """An offered chain is taken only if it extends the one kept (§5.4), or :class:`Refused`."""
    if len(offered) < len(kept):  # 1
        raise Refused("below-accepted", f"{len(offered)} manifests, {len(kept)} kept")
    for place, (mine, theirs) in enumerate(zip(kept, offered, strict=False), start=1):  # 2
        if mine != theirs:
            raise Refused("fork", f"manifest {place}")


@dataclass(frozen=True)
class Present:
    """What is true of a record's subject now (§6), as part 2's readers will find it."""

    content_hash: str
    schema: tuple[str, str] | None
    binds: str | None
    main_seq: int
    run_let_through: bool


def judge(data: bytes, chain: Chain, present: Present) -> Record:
    """The record counts against the chain and the present, or :class:`Refused` names the
    first of §6's ten steps that fails."""
    record = read_record(data)  # 1, 2
    if record.authority != chain.deployment:  # 3
        raise Refused("other-authority", record.authority)
    if record.hash not in chain.approved.get(record.subject, ()):  # 4
        raise Refused("not-listed", record.hash)
    if (record.subject, record.hash) in chain.withdrawn:  # 5
        raise Refused("withdrawn", record.hash)
    if record.content_hash != present.content_hash:  # 6
        raise Refused("content-changed")
    if record.schema != present.schema:  # 7
        raise Refused("schema-changed")
    if record.binds != present.binds:  # 8
        raise Refused("binding-changed")
    if record.seq < present.main_seq:  # 9
        raise Refused("seq-below-main", f"{record.seq} below {present.main_seq}")
    if record.run is not None and (  # 10
        record.run["outcome"] == "FAIL" or not present.run_let_through
    ):
        raise Refused("run-not-let-through", str(record.run["outcome"]))
    return record
