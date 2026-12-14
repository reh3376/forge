"""Contract releases, and the one reader that says which a hub or a module holds (FB-164).

A contract release is one governed document, ``forge-core/contract/releases/<name>/release.json``,
naming the hash of every proto file of its package and the ``spec_hash`` of every governed list
whose values cross the wire, and which coded field carries which member of which list's entries
(D-17 §12; the definition is ``forge-core/docs/fxts/forge-contract-release-v1.md``). Its folder
holds a frozen copy of every file it names. Its hash is the owner's to approve, as a list's is. A
module and its hub agree, when the module registers, the highest release both hold (D-15 Q-3,
T-3).

:func:`hold` is the one reader. The hub and the module SDK both use it, so both hold a release
on the same rule: a release is held only when all of this is true.

* Its document reads strictly (``forge_core.c14n``), is in the form of the ``releases`` schema
  version it declares, verifies, and is approved by a visible approver.
* Its name is strict semver (``(0|[1-9][0-9]*)`` three times, ASCII, the whole string), its
  folder's name, given by no other folder, and its major is its package's (``forge.v1``: 1).
* Every proto file it names has a frozen copy in form (strict UTF-8, no byte-order mark, no
  carriage return, ending in exactly one line feed) with the named hash, declaring that package.
* Every list it names has a frozen copy that verifies, is approved and has the named spec hash.
* Its folder holds nothing it does not name.
* Every entry of each list a coded field carries has the carried member, as a string.

**What it does not check, and where that is proved.** That a release is an addition to the one
before it (the proto and the lists together), and that each field it carries is a string field
of its proto, are properties of making a release. They are proved where a release is made, by
:mod:`forge_core.release_authoring`, run by CI and by the governance gate over every release,
with the proto compiler only the development install carries; the owner approves the release
after that. This reader makes no part of that check at run time, not even the lists' half: it
holds a release to the very frozen bytes those checks saw, by their approved hashes, so no byte
they did not see can be held.

A folder that is not held is named with one :class:`Fault` of a closed set and a message, for
status. The faults never cross the wire.
"""

from __future__ import annotations

import os
import re
import stat
import threading
from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from forge_core import c14n, contract
from forge_core.proto_gen.forge.v1 import adapter_service_pb2

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path

#: The package this code speaks: its compiled stubs'.
PACKAGE: str = adapter_service_pb2.DESCRIPTOR.package
#: A release's document, in its folder.
DOCUMENT = "release.json"
#: The folder beside the releases that holds their format: the ``releases`` schema.
SCHEMA_FOLDER = "schema"
SCHEMA_DIR = contract.RELEASES_DIR / SCHEMA_FOLDER
#: Where the frozen copies lie in a release's folder.
PROTO_FOLDER = "proto"
LISTS_FOLDER = "lists"
LIST_SUFFIX = ".list.json"

SEMVER = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
HASH = re.compile(r"[0-9a-f]{64}")
PACKAGE_FORM = re.compile(r"forge\.v([1-9][0-9]*)")
#: The forms of every name a release document gives, each matched on the whole string (a name
#: ending in a line feed is not one): a proto file's path, a list, a coded field, a member.
PROTO_PATH = re.compile(r"forge/v[1-9][0-9]*/[a-z][a-z0-9_]*\.proto")
LIST_NAME = re.compile(r"[a-z][a-z0-9-]*")
FIELD_NAME = re.compile(r"forge\.v[1-9][0-9]*(\.[A-Z][A-Za-z0-9]*)+\.[a-z][a-z0-9_]*")
MEMBER_NAME = re.compile(r"[a-z][a-z0-9_]*")
_DECLARES = re.compile(r"^package\s+([A-Za-z0-9_.]+)\s*;", re.MULTILINE)


class Fault(StrEnum):
    """Why a release folder is not held: one of these, never on the wire."""

    DOCUMENT_UNREADABLE = "document-unreadable"
    DOCUMENT_MALFORMED = "document-malformed"
    HASH_MISMATCH = "hash-mismatch"
    NOT_APPROVED = "not-approved"
    NAME_NOT_SEMVER = "name-not-semver"
    NAME_NOT_FOLDER = "name-not-folder"
    MAJOR_NOT_PACKAGE = "major-not-package"
    NAME_TWICE = "name-twice"
    PROTO_MISSING = "proto-missing"
    PROTO_NOT_IN_FORM = "proto-not-in-form"
    PROTO_HASH_DIFFERS = "proto-hash-differs"
    PROTO_PACKAGE_DIFFERS = "proto-package-differs"
    LIST_MISSING = "list-missing"
    LIST_UNUSABLE = "list-unusable"
    LIST_HASH_DIFFERS = "list-hash-differs"
    LIST_NOT_APPROVED = "list-not-approved"
    UNNAMED_FILE = "unnamed-file"
    CARRIED_MEMBER_MISSING = "carried-member-missing"
    SYMBOLIC_LINK = "symbolic-link"
    FOLDER_UNREADABLE = "folder-unreadable"


def semver(name: object) -> tuple[int, int, int] | None:
    """A strict semver name as its three numbers, or None when it is not one."""
    if not isinstance(name, str) or not name.isascii():
        return None
    found = SEMVER.fullmatch(name)
    if found is None:
        return None
    major, minor, patch = (int(part) for part in found.groups())
    return major, minor, patch


def package_major(package: object) -> int | None:
    """The major a package names (``forge.v1``: 1), or None when it is not one."""
    if not isinstance(package, str) or not package.isascii():
        return None
    found = PACKAGE_FORM.fullmatch(package)
    return int(found.group(1)) if found is not None else None


#: The major this code speaks.
MAJOR: int = package_major(PACKAGE) or 0


def approved_by_someone(integrity: object) -> bool:
    """Approved, by a name with at least one letter or digit (as a hub judges a spec)."""
    if not isinstance(integrity, dict):
        return False
    by = integrity.get("approved_by")
    return (
        integrity.get("hash_state") == "approved"
        and isinstance(by, str)
        and any(c.isalnum() for c in by)
    )


# -- a proto file's hash (the definition's §3) ------------------------------------------------


def not_in_form(data: bytes) -> str | None:
    """Why a proto file's bytes are not in form, or None when they are."""
    if data.startswith(b"\xef\xbb\xbf"):
        return "it begins with a byte-order mark"
    try:
        data.decode("utf-8", errors="strict")
    except UnicodeDecodeError as error:
        return f"it is not UTF-8 (byte {error.start})"
    if b"\r" in data:
        return "it holds a carriage return"
    if not data.endswith(b"\n"):
        return "it does not end in a line feed"
    if data.endswith(b"\n\n"):
        return "it ends in more than one line feed"
    return None


class NotInFormError(ValueError):
    """A proto file whose bytes are not in form has no hash."""


def proto_hash(path: str, data: bytes) -> str:
    """A proto file's hash: the hash form's digest of ``{"path": path, "text": text}``, the text
    being the file's exact bytes as strict UTF-8. Raises :class:`NotInFormError` for bytes not in
    form."""
    why = not_in_form(data)
    if why is not None:
        raise NotInFormError(why)
    try:
        return c14n.of_value({"path": path, "text": data.decode("utf-8")}).digest
    except c14n.Refused as refused:
        raise NotInFormError(f"the hash form refuses it: {refused}") from refused


# -- what is held ------------------------------------------------------------------------------

_READER = object()


@dataclass(frozen=True)
class WireList:
    """A governed list a release names: its spec hash, and each entry's members but its
    description, by name; a string member as it is, any other as its canonical JSON."""

    name: str
    spec_hash: str
    entries: tuple[tuple[tuple[str, str], ...], ...]

    def values(self, member: str) -> tuple[str, ...]:
        """Every entry's value of ``member``, in the list's order."""
        return tuple(value for entry in self.entries for name, value in entry if name == member)


@dataclass(frozen=True)
class Release:
    """A release a hub or a module holds. Made only by :func:`hold`: a caller cannot build one
    from loose values, so every ``Release`` is one the reader held."""

    name: str
    hash: str
    package: str
    protos: tuple[tuple[str, str], ...]
    lists: tuple[WireList, ...]
    #: Each coded field, the list that governs it and the member of its entries it carries.
    carries: tuple[tuple[str, str, str], ...]
    by: object = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self.by is not _READER:
            msg = "a Release is made only by forge_core.releases.hold, which holds it"
            raise TypeError(msg)

    @property
    def version(self) -> tuple[int, int, int]:
        version = semver(self.name)
        assert version is not None  # the reader held it
        return version

    @property
    def major(self) -> int:
        return self.version[0]

    def wire(self) -> dict[str, str]:
        """As a ``forge.v1.ContractRelease`` in the proto-dict form."""
        return {"name": self.name, "hash": self.hash}

    def carried(self, field_name: str) -> tuple[str, ...] | None:
        """The values the coded field ``field_name`` may carry under this release, or None when
        the release carries no such field (FB-428 refuses a value outside them)."""
        for name, list_name, member in self.carries:
            if name == field_name:
                (wire_list,) = (w for w in self.lists if w.name == list_name)
                return wire_list.values(member)
        return None

    def describe(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "hash": self.hash,
            "package": self.package,
            "proto_files": len(self.protos),
            "lists": [wire_list.name for wire_list in self.lists],
        }


@dataclass(frozen=True)
class NotHeld:
    """A release folder that is not held, with its one fault."""

    folder: str
    fault: Fault
    message: str

    def describe(self) -> dict[str, str]:
        return {"folder": self.folder, "fault": self.fault.value, "message": self.message}


@dataclass(frozen=True)
class Holding:
    """What one reading of a releases folder holds, in semver order, and what it does not.
    ``reason`` says why it holds nothing at all when the folder itself cannot be read."""

    folder: Path
    held: tuple[Release, ...]
    not_held: tuple[NotHeld, ...]
    reason: str | None = None

    def of_major(self, major: int = MAJOR) -> tuple[Release, ...]:
        return tuple(release for release in self.held if release.major == major)

    def find(self, name: str, release_hash: str) -> Release | None:
        """The held release of this name and hash, compared as exact strings."""
        return next(
            (r for r in self.held if r.name == name and r.hash == release_hash),
            None,
        )

    def highest_of(self, offered: Iterable[tuple[str, str]]) -> Release | None:
        """The highest release, in semver order, that is held and offered (by name and hash)."""
        both = [found for name, h in offered if (found := self.find(name, h)) is not None]
        return max(both, key=lambda release: release.version, default=None)

    def why_none(self) -> str:
        """Why this holds no release: the folder's own reason, or each folder's fault."""
        if self.reason is not None:
            return self.reason
        if not self.not_held:
            return f"{self.folder} holds no release folder"
        return "; ".join(f"{n.folder}: {n.fault.value}: {n.message}" for n in self.not_held)

    def describe(self) -> dict[str, Any]:
        return {
            "folder": str(self.folder),
            "held": [release.describe() for release in self.held],
            "not_held": [item.describe() for item in self.not_held],
            "reason": self.reason,
        }


class ReleaseSource:
    """Where a hub, or a module, finds the releases it holds: the contract's folder by default,
    a test's folder in tests.

    It keeps what it last held, keyed by one scan of every file the holding rests on (the
    releases folder, the ``releases`` schema and the lists schema: each file's path, type, size,
    modification and change times and inode), so a Register with nothing changed reads and
    hashes nothing; any change of any of those files is a new scan, and the folder is held
    again by :func:`hold`. A scan that cannot be made keeps nothing. :func:`hold` itself keeps
    nothing, which is what the tests of law 3 call.
    """

    def __init__(self, folder: Path | None = None) -> None:
        self.folder = folder if folder is not None else contract.RELEASES_DIR
        self._kept: tuple[tuple[Any, ...], Holding] | None = None
        self._lock = threading.Lock()

    def hold(self) -> Holding:
        before = scan(self.folder)
        with self._lock:
            kept = self._kept
            if before is not None and kept is not None and kept[0] == before:
                return kept[1]
        holding = hold(self.folder)
        if before is not None:
            with self._lock:
                self._kept = (before, holding)
        return holding

    def describe(self) -> dict[str, Any]:
        return self.hold().describe()


def scan(folder: Path) -> tuple[Any, ...] | None:
    """One look at every file a holding of ``folder`` rests on, without reading any; None when
    a part of it cannot be looked at (then nothing is kept)."""
    from forge_core.fxts.shared import lists

    seen: list[Any] = []
    for base in (folder, SCHEMA_DIR, lists.SCHEMA_DIR):
        try:
            top = os.lstat(base)
        except FileNotFoundError:
            seen.append((str(base), None))
            continue
        except OSError:
            return None
        seen.append((str(base), top.st_mode, top.st_mtime_ns, top.st_ino))
        if not stat.S_ISDIR(top.st_mode):
            continue
        failed: list[OSError] = []
        for root, dirs, files in os.walk(base, onerror=failed.append):
            dirs.sort()
            for name in sorted([*dirs, *files]):
                path = os.path.join(root, name)
                try:
                    found = os.lstat(path)
                except OSError:
                    return None
                seen.append(
                    (
                        path,
                        found.st_mode,
                        found.st_size,
                        found.st_mtime_ns,
                        found.st_ctime_ns,
                        found.st_ino,
                    )
                )
        if failed:
            return None
    return tuple(seen)


# -- the one reader ----------------------------------------------------------------------------


class _Refused(Exception):  # noqa: N818  (internal: carries the fault to the loop)
    def __init__(self, fault: Fault, message: str) -> None:
        super().__init__(message)
        self.fault = fault
        self.message = message


@dataclass
class _Read:
    """A release document read and checked on its own, before the folders are compared."""

    folder: Path
    value: dict[str, Any]
    spec_hash: str
    version: tuple[int, int, int]
    files: list[str]


def hold(folder: Path) -> Holding:
    """The releases ``folder`` holds, in semver order, and each folder it does not, with its
    fault. Every folder in it but :data:`SCHEMA_FOLDER` is a release folder; any other entry
    that is a symbolic link is named with its fault. Nothing is raised: a folder that cannot be
    read holds nothing, and the holding says why. Nothing is kept (:class:`ReleaseSource`
    keeps)."""
    try:
        entries = sorted(os.scandir(folder), key=lambda entry: entry.name)
    except FileNotFoundError:
        return Holding(folder, (), (), f"the releases folder {folder} does not exist")
    except NotADirectoryError:
        return Holding(folder, (), (), f"the releases folder {folder} is not a folder")
    except OSError as error:
        return Holding(
            folder, (), (), f"the releases folder {folder} cannot be read: {type(error).__name__}"
        )
    not_held: list[NotHeld] = []
    names: list[str] = []
    for entry in entries:
        if entry.name == SCHEMA_FOLDER:
            continue
        try:
            if entry.is_symlink():
                not_held.append(
                    NotHeld(entry.name, Fault.SYMBOLIC_LINK, "it is a symbolic link, not a folder")
                )
            elif entry.is_dir(follow_symlinks=False):
                names.append(entry.name)
        except OSError as error:
            not_held.append(
                NotHeld(entry.name, Fault.FOLDER_UNREADABLE, f"{type(error).__name__}: {error}")
            )
    # Each document is read once. Every folder whose document gives a name, held or not, is
    # counted: a second document that says 1.0.0, in a folder of another name, makes 1.0.0
    # ambiguous.
    documents: dict[str, c14n.Document | _Refused] = {
        name: _document(folder / name) for name in names
    }
    given = [
        document.value["release"]
        for document in documents.values()
        if isinstance(document, c14n.Document)
        and isinstance(document.value, dict)
        and isinstance(document.value.get("release"), str)
    ]
    twice = {name for name in given if given.count(name) > 1}
    reads: list[_Read] = []
    for name in names:
        try:
            files = _walk(folder / name)
            read = _checked(folder / name, documents[name], files)
            _approved(read)
            reads.append(read)
        except _Refused as refused:
            not_held.append(NotHeld(name, refused.fault, refused.message))
    held: list[Release] = []
    for read in sorted(reads, key=lambda r: (r.version, r.folder.name)):
        if read.value["release"] in twice:
            not_held.append(
                NotHeld(
                    read.folder.name,
                    Fault.NAME_TWICE,
                    f"another folder gives the release name {read.value['release']}",
                )
            )
            continue
        try:
            held.append(_read_files(read))
        except _Refused as refused:
            not_held.append(NotHeld(read.folder.name, refused.fault, refused.message))
    return Holding(folder, tuple(held), tuple(sorted(not_held, key=lambda n: n.folder)))


def _walk(release_folder: Path) -> list[str]:
    """Every file in a release's folder, by its path from the folder; a symbolic link anywhere
    in it, or a part of it that cannot be read, refuses the folder."""
    failed: list[OSError] = []
    found: list[str] = []
    for root, dirs, files in os.walk(release_folder, onerror=failed.append):
        dirs.sort()
        base = os.path.relpath(root, release_folder)
        for name in sorted([*dirs, *files]):
            rel = name if base == "." else f"{base.replace(os.sep, '/')}/{name}"
            if os.path.islink(os.path.join(root, name)):
                raise _Refused(Fault.SYMBOLIC_LINK, f"{rel} is a symbolic link")
            if name in files:
                found.append(rel)
    if failed:
        raise _Refused(
            Fault.FOLDER_UNREADABLE,
            f"a part of it cannot be read: {type(failed[0]).__name__}: {failed[0]}",
        )
    return found


def _document(release_folder: Path) -> c14n.Document | _Refused:
    """A release's document read once, strictly; or the refusal that says why it is not."""
    path = release_folder / DOCUMENT
    try:
        if os.path.islink(path):
            return _Refused(Fault.SYMBOLIC_LINK, f"{DOCUMENT} is a symbolic link")
        return c14n.read_path(path)
    except FileNotFoundError:
        return _Refused(Fault.DOCUMENT_UNREADABLE, f"it holds no {DOCUMENT}")
    except c14n.Refused as refused:
        return _Refused(Fault.DOCUMENT_UNREADABLE, f"the hash form refuses {DOCUMENT}: {refused}")
    except OSError as error:
        return _Refused(
            Fault.DOCUMENT_UNREADABLE, f"{DOCUMENT} cannot be read: {type(error).__name__}"
        )


def _read_document(release_folder: Path) -> _Read:
    """One release folder read and its document checked, its approval left aside."""
    return _checked(release_folder, _document(release_folder), _walk(release_folder))


def _checked(release_folder: Path, document: c14n.Document | _Refused, files: list[str]) -> _Read:
    if isinstance(document, _Refused):
        raise document
    value = document.value
    problems = format_problems(value)
    if problems:
        raise _Refused(Fault.DOCUMENT_MALFORMED, "; ".join(problems[:3]))
    verdict = c14n.verify(document)
    if verdict.verified is not True:
        said = f"{verdict.cause}: {verdict.message}" if verdict.cause else verdict.message
        raise _Refused(Fault.HASH_MISMATCH, f"{DOCUMENT} does not verify: {said}")
    version = semver(value["release"])
    if version is None:
        raise _Refused(Fault.NAME_NOT_SEMVER, f"the name {value['release']!r} is not strict semver")
    if value["release"] != release_folder.name:
        raise _Refused(
            Fault.NAME_NOT_FOLDER,
            f"the document names the release {value['release']!r}, its folder "
            f"{release_folder.name!r}",
        )
    if package_major(value["package"]) != version[0]:
        raise _Refused(
            Fault.MAJOR_NOT_PACKAGE,
            f"the release {value['release']} is of major {version[0]}, its package "
            f"{value['package']!r}",
        )
    return _Read(release_folder, value, document.spec_hash, version, files)


def _approved(read: _Read) -> None:
    integrity = read.value["integrity"]
    if not approved_by_someone(integrity):
        raise _Refused(
            Fault.NOT_APPROVED,
            f"its hash is {integrity.get('hash_state')!r}, approved by "
            f"{integrity.get('approved_by')!r}: a release is held only when the owner approved it",
        )


def files_problem(release_folder: Path) -> NotHeld | None:
    """What keeps one release folder from being held, its approval left aside: for the owner's
    approval and the command that cuts a release, which ask whether the document and every
    frozen copy it names stand before the owner approves it. None when they do."""
    try:
        _read_files(_read_document(release_folder))
    except _Refused as refused:
        return NotHeld(release_folder.name, refused.fault, refused.message)
    return None


def format_problems(value: Any) -> list[str]:
    """What keeps a release document from being in the form of the ``releases`` schema version
    it declares, and from naming each file, list and field once; empty when nothing does."""
    from jsonschema import Draft202012Validator

    from forge_core.fxts.shared import schemas

    if not isinstance(value, dict):
        return ["a release document is a JSON object"]
    declared = value.get("spec_version")
    known = [row.version for row in schemas.versions(SCHEMA_DIR)]
    if declared not in known:
        return [
            f"it is written in release format {declared!r}, which this code does not know "
            f"(it knows {', '.join(known) or 'none'})"
        ]
    schema = c14n.read_path(schemas.schema_for_spec(SCHEMA_DIR, value)).value
    problems = [
        f"/{'/'.join(str(part) for part in error.absolute_path)}: {error.message[:160]}"
        for error in sorted(
            Draft202012Validator(schema).iter_errors(value), key=lambda e: list(e.absolute_path)
        )
    ]
    if problems:
        return problems
    protos = [item["path"] for item in value["files"]["proto"]]
    lists = [item["list"] for item in value["files"]["lists"]]
    fields = [item["field"] for item in value["carries"]]
    for what, names in (("proto file", protos), ("list", lists), ("coded field", fields)):
        problems += [
            f"it names the {what} {name} twice"
            for name in sorted(set(names))
            if names.count(name) > 1
        ]
    problems += [
        f"the coded field {item['field']} is governed by {item['list']}, which it does not name"
        for item in value["carries"]
        if item["list"] not in lists
    ]
    # every name on the whole string: a schema's pattern is searched, and a line feed at the end
    # would pass it
    for form, what, names in (
        (PROTO_PATH, "proto file", protos),
        (LIST_NAME, "list", lists + [item["list"] for item in value["carries"]]),
        (FIELD_NAME, "coded field", fields),
        (MEMBER_NAME, "member", [item["member"] for item in value["carries"]]),
    ):
        problems += [
            f"the {what} {name!r} is not in its form" for name in names if not form.fullmatch(name)
        ]
    if semver(value["release"]) is None:
        problems.append(f"the release {value['release']!r} is not strict semver")
    if package_major(value["package"]) is None:
        problems.append(f"the package {value['package']!r} is not forge.v<major>")
    problems += [
        f"the hash {text!r} is not 64 lower-case hex"
        for text in [item["hash"] for item in value["files"]["proto"]]
        + [item["spec_hash"] for item in value["files"]["lists"]]
        if HASH.fullmatch(text) is None
    ]
    return problems


def _read_files(read: _Read) -> Release:
    value, folder = read.value, read.folder
    package, major = value["package"], read.version[0]
    named: set[str] = {DOCUMENT}
    protos: list[tuple[str, str]] = []
    for item in value["files"]["proto"]:
        path, want = item["path"], item["hash"]
        named.add(f"{PROTO_FOLDER}/{path}")
        file = folder / PROTO_FOLDER / path
        try:
            data = file.read_bytes()
        except OSError as error:
            raise _Refused(
                Fault.PROTO_MISSING,
                f"the proto file {path} has no frozen copy ({type(error).__name__})",
            ) from error
        try:
            got = proto_hash(path, data)
        except NotInFormError as why:
            raise _Refused(Fault.PROTO_NOT_IN_FORM, f"the proto file {path}: {why}") from why
        if got != want:
            raise _Refused(
                Fault.PROTO_HASH_DIFFERS,
                f"the proto file {path} hashes {got[:16]}…, the release names {want[:16]}…",
            )
        declared = _DECLARES.findall(data.decode("utf-8"))
        if declared != [package] or not path.startswith(f"forge/v{major}/"):
            raise _Refused(
                Fault.PROTO_PACKAGE_DIFFERS,
                f"the proto file {path} declares the package {declared or 'none'}; the release "
                f"is {package}, under forge/v{major}/",
            )
        protos.append((path, want))
    lists: list[WireList] = []
    raw: dict[str, list[dict[str, Any]]] = {}
    for item in value["files"]["lists"]:
        name, want = item["list"], item["spec_hash"]
        named.add(f"{LISTS_FOLDER}/{name}{LIST_SUFFIX}")
        wire_list, raw[name] = _frozen_list(folder, name, want)
        lists.append(wire_list)
    stray = sorted(set(read.files) - named)
    if stray:
        raise _Refused(
            Fault.UNNAMED_FILE,
            f"its folder holds {stray[0]}, which the release does not name"
            + (f" (and {len(stray) - 1} more)" if len(stray) > 1 else ""),
        )
    carries = tuple((item["field"], item["list"], item["member"]) for item in value["carries"])
    for field_name, list_name, member in carries:
        if not all(isinstance(entry.get(member), str) for entry in raw[list_name]):
            raise _Refused(
                Fault.CARRIED_MEMBER_MISSING,
                f"{field_name} carries the member {member} of {list_name}, and an entry of it "
                f"has no {member} that is a string",
            )
    return Release(
        name=value["release"],
        hash=read.spec_hash,
        package=package,
        protos=tuple(protos),
        lists=tuple(lists),
        carries=carries,
        by=_READER,
    )


def _frozen_list(folder: Path, name: str, want: str) -> tuple[WireList, list[dict[str, Any]]]:
    from forge_core.fxts.shared import lists

    copy = folder / LISTS_FOLDER
    path = copy / f"{name}{LIST_SUFFIX}"
    if not path.is_file():
        raise _Refused(Fault.LIST_MISSING, f"the list {name} has no frozen copy")
    governed = lists.read(name, lists_dir=copy)
    if governed.problems:
        said = "; ".join(governed.problems[:2])
        raise _Refused(Fault.LIST_UNUSABLE, f"the frozen list {name}: {said}")
    got = c14n.read_path(path).spec_hash
    if got != want:
        raise _Refused(
            Fault.LIST_HASH_DIFFERS,
            f"the frozen list {name} has the spec hash {got[:16]}…, the release names {want[:16]}…",
        )
    integrity = governed.document["integrity"]
    if not approved_by_someone(integrity):
        raise _Refused(
            Fault.LIST_NOT_APPROVED,
            f"the frozen list {name} is {integrity.get('hash_state')!r}, approved by "
            f"{integrity.get('approved_by')!r}: after the owner approves it, `forge governance "
            "contract-release` refreshes the copy",
        )
    entries = []
    for entry in governed.entries:
        members = []
        for key in sorted(entry):
            if key == "description":
                continue
            value = entry[key]
            text = (
                value if isinstance(value, str) else c14n.of_value({"v": value}).canonical.decode()
            )
            members.append((key, text))
        entries.append(tuple(members))
    raw = [entry for entry in governed.entries if isinstance(entry, dict)]
    return WireList(name, got, tuple(entries)), raw


def files_in(folder: Path) -> list[str]:
    """Every file under a release's folder, by its path from the folder, ``/`` separated,
    symbolic links included (for the command that cuts a release)."""
    found = []
    for root, dirs, files in os.walk(folder):
        dirs.sort()
        base = os.path.relpath(root, folder)
        for name in sorted(files + [d for d in dirs if os.path.islink(os.path.join(root, d))]):
            found.append(name if base == "." else f"{base.replace(os.sep, '/')}/{name}")
    return found


__all__ = [
    "DOCUMENT",
    "MAJOR",
    "PACKAGE",
    "SCHEMA_DIR",
    "Fault",
    "Holding",
    "NotHeld",
    "NotInFormError",
    "Release",
    "ReleaseSource",
    "WireList",
    "approved_by_someone",
    "files_in",
    "files_problem",
    "format_problems",
    "hold",
    "not_in_form",
    "package_major",
    "proto_hash",
    "semver",
]
