"""Where a contract release is made: the checks that hold over its frozen bytes (FB-164).

Two properties of a release are proved where it is made, and nowhere else: by the CI test of the
design's §5 (``forge-core/tests/releases/test_only_gains.py``) and by the governance gate
(``forge governance check``), for every release folder of the contract. They need the proto
compiler of the locked ``grpcio-tools``, which only the development install carries, so they are
not run by a hub or a module: the one reader (``forge_core.releases.hold``) holds a release to
its approved bytes and hashes, and these checks prove what those bytes are when the release is
made and approved. Where the compiler is not installed, :func:`compiler_missing` says so and the
gate reports the checks as not run, never as passed.

* :func:`not_an_addition` takes two releases of one major, the older and the newer, and gives
  what in the newer is not an addition to the older, the proto and the lists together (D-15
  Q-2, T-2; A-24 law C-3): every file, message, field, oneof, enum, enum value, service and
  method of the older is kept by the newer with every attribute equal (number, name, type and
  type name, label, presence, oneof membership, JSON name, options, a method's input and output
  types and streaming, the file it is in and its package; :func:`losses`); every proto file and
  every list the older names is named; every value of each of its lists is kept with its meaning
  (every member of the entry but its description, a cause's reaction included); every coded
  field it carries is carried by the same list and member. Only new elements may appear.
* :func:`carried_field_problems` takes one release and gives what is wrong with what it says it
  carries: each carried field is a string field of a message of its proto, and each list it
  names is carried by at least one field (a list no field carries does not cross the wire).
* :func:`authoring_problems` runs both over a releases folder: the second on every release, the
  first on every two releases of one major next to each other in semver order.

A release document and its frozen lists are read by the hash form's strict reader.
"""

from __future__ import annotations

import itertools
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any

from google.protobuf import descriptor_pb2

from forge_core import c14n

if TYPE_CHECKING:
    from collections.abc import Iterator

#: The release's own files: every file compiled from its proto folder lies under ``forge/``
#: (the reader holds every named path to ``forge/v<major>/``); the well-known types it imports
#: are protobuf's. Files are told apart by where they lie, never by the package they declare: a
#: file of another package in the release's folder is compared like every other, and is an
#: authoring problem (:func:`package_problems`).
OWN = "forge/"


def _own(file: descriptor_pb2.FileDescriptorProto) -> bool:
    return file.name.startswith(OWN)


def compile_release(proto_root: Path) -> descriptor_pb2.FileDescriptorSet:
    """Every ``forge/v*/*.proto`` under ``proto_root`` compiled, with its imports, to one
    descriptor set. Raises ``ValueError`` with the compiler's exit code when it refuses."""
    import importlib.resources

    from grpc_tools import protoc

    files = sorted(
        str(path.relative_to(proto_root)) for path in proto_root.glob("forge/v*/*.proto")
    )
    if not files:
        msg = f"no proto file under {proto_root}/forge/v*"
        raise ValueError(msg)
    include = str(importlib.resources.files("grpc_tools") / "_proto")
    with tempfile.TemporaryDirectory() as out:
        target = Path(out) / "set.pb"
        code = protoc.main(
            [
                "grpc_tools.protoc",
                f"-I{proto_root}",
                f"-I{include}",
                "--include_imports",
                f"--descriptor_set_out={target}",
                *files,
            ]
        )
        if code != 0:
            msg = f"protoc refused {proto_root} (exit {code})"
            raise ValueError(msg)
        found = descriptor_pb2.FileDescriptorSet()
        found.ParseFromString(target.read_bytes())
    return found


def _options(message: Any) -> bytes:
    return (
        message.options.SerializeToString(deterministic=True)
        if message.HasField("options")
        else b""
    )


def _messages(
    files: descriptor_pb2.FileDescriptorSet,
) -> Iterator[tuple[str, str, descriptor_pb2.DescriptorProto]]:
    """(full name, file, message) for every message of the contract's files, nested ones too."""
    for file in files.file:
        if not _own(file):
            continue
        pending = [(f".{file.package}.{m.name}", m) for m in file.message_type]
        while pending:
            name, message = pending.pop()
            yield name, file.name, message
            pending += [(f"{name}.{n.name}", n) for n in message.nested_type]


def _enums(
    files: descriptor_pb2.FileDescriptorSet,
) -> Iterator[tuple[str, str, descriptor_pb2.EnumDescriptorProto]]:
    for file in files.file:
        if not _own(file):
            continue
        for enum in file.enum_type:
            yield f".{file.package}.{enum.name}", file.name, enum
    for name, file_name, message in _messages(files):
        for enum in message.enum_type:
            yield f"{name}.{enum.name}", file_name, enum


def _field(message: descriptor_pb2.DescriptorProto, number: int) -> Any:
    return next((f for f in message.field if f.number == number), None)


def _oneof_of(message: descriptor_pb2.DescriptorProto, field: Any) -> str | None:
    return message.oneof_decl[field.oneof_index].name if field.HasField("oneof_index") else None


#: The attributes of a field held equal, by the name each is reported under.
FIELD_ATTRIBUTES = (
    "name",
    "type",
    "type_name",
    "label",
    "presence",
    "oneof",
    "json_name",
    "options",
    "default_value",
    "extendee",
)


def _field_attributes(message: descriptor_pb2.DescriptorProto, field: Any) -> dict[str, Any]:
    return {
        "name": field.name,
        "type": field.type,
        "type_name": field.type_name,
        "label": field.label,
        "presence": field.proto3_optional,
        "oneof": _oneof_of(message, field),
        "json_name": field.json_name,
        "options": _options(field),
        "default_value": field.default_value,
        "extendee": field.extendee,
    }


def losses(
    older: descriptor_pb2.FileDescriptorSet, newer: descriptor_pb2.FileDescriptorSet
) -> list[str]:
    """What ``newer`` lost or changed of ``older``, one line each; empty when it only gains."""
    found: list[str] = []
    old_files = {f.name: f for f in older.file if _own(f)}
    new_files = {f.name: f for f in newer.file if _own(f)}
    for name, file in old_files.items():
        other = new_files.get(name)
        if other is None:
            found.append(f"file {name}: removed")
            continue
        for attribute in ("package", "syntax"):
            if getattr(file, attribute) != getattr(other, attribute):
                found.append(f"file {name}: {attribute} changed")
        if _options(file) != _options(other):
            found.append(f"file {name}: options changed")

    new_messages = {name: (file, message) for name, file, message in _messages(newer)}
    for name, file_name, message in _messages(older):
        if name not in new_messages:
            found.append(f"message {name}: removed")
            continue
        other_file, other = new_messages[name]
        if other_file != file_name:
            found.append(f"message {name}: moved from {file_name} to {other_file}")
        if _options(message) != _options(other):
            found.append(f"message {name}: options changed")
        for field in message.field:
            moved = _field(other, field.number)
            if moved is None:
                found.append(f"field {name}.{field.name} ({field.number}): removed")
                continue
            was, now = _field_attributes(message, field), _field_attributes(other, moved)
            found += [
                f"field {name}.{field.name} ({field.number}): {attribute} changed"
                for attribute in FIELD_ATTRIBUTES
                if was[attribute] != now[attribute]
            ]
        for oneof in message.oneof_decl:
            if oneof.name not in {o.name for o in other.oneof_decl}:
                found.append(f"oneof {name}.{oneof.name}: removed")
        old_names = {f.name: f.number for f in message.field}
        for field in other.field:
            if field.name in old_names and old_names[field.name] != field.number:
                found.append(f"field {name}.{field.name}: renumbered")

    new_enums = {name: (file, enum) for name, file, enum in _enums(newer)}
    for name, file_name, enum in _enums(older):
        if name not in new_enums:
            found.append(f"enum {name}: removed")
            continue
        other_file, other = new_enums[name]
        if other_file != file_name:
            found.append(f"enum {name}: moved from {file_name} to {other_file}")
        if _options(enum) != _options(other):
            found.append(f"enum {name}: options changed")
        by_number = {v.number: v for v in other.value}
        by_name = {v.name: v for v in other.value}
        for value in enum.value:
            now = by_number.get(value.number)
            if now is None:
                found.append(f"enum value {name}.{value.name} ({value.number}): removed")
            elif now.name != value.name:
                found.append(f"enum value {name}.{value.name} ({value.number}): renamed")
            elif _options(now) != _options(value):
                found.append(f"enum value {name}.{value.name}: options changed")
            if value.name in by_name and by_name[value.name].number != value.number:
                found.append(f"enum value {name}.{value.name}: renumbered")

    new_services = {
        f".{file.package}.{service.name}": (file.name, service)
        for file in newer.file
        if _own(file)
        for service in file.service
    }
    for file in older.file:
        if not _own(file):
            continue
        for service in file.service:
            name = f".{file.package}.{service.name}"
            if name not in new_services:
                found.append(f"service {name}: removed")
                continue
            other_file, other = new_services[name]
            if other_file != file.name:
                found.append(f"service {name}: moved from {file.name} to {other_file}")
            if _options(service) != _options(other):
                found.append(f"service {name}: options changed")
            methods = {m.name: m for m in other.method}
            for method in service.method:
                now = methods.get(method.name)
                if now is None:
                    found.append(f"method {name}.{method.name}: removed")
                    continue
                for attribute in (
                    "input_type",
                    "output_type",
                    "client_streaming",
                    "server_streaming",
                ):
                    if getattr(method, attribute) != getattr(now, attribute):
                        found.append(f"method {name}.{method.name}: {attribute} changed")
                if _options(method) != _options(now):
                    found.append(f"method {name}.{method.name}: options changed")
    return found


# -- the release's own files --------------------------------------------------------------------


class CompilerMissingError(RuntimeError):
    """The proto compiler (``grpc_tools``, the development install's) is not installed."""


def compiler_missing() -> str | None:
    """Why the checks cannot be run here, or None when they can."""
    import importlib.util

    if importlib.util.find_spec("grpc_tools") is None:
        return (
            "the proto compiler of grpcio-tools is not installed (it is in the development "
            "install only: uv sync --extra dev)"
        )
    return None


def _document(release: Path) -> dict[str, Any]:
    from forge_core import releases

    value = c14n.read_path(release / releases.DOCUMENT).value
    if not isinstance(value, dict):
        msg = f"{release.name}: its document is not an object"
        raise ValueError(msg)
    return value


def _compiled(release: Path) -> descriptor_pb2.FileDescriptorSet:
    from forge_core import releases

    missing = compiler_missing()
    if missing is not None:
        raise CompilerMissingError(missing)
    return compile_release(release / releases.PROTO_FOLDER)


def _list_entries(release: Path, name: str) -> dict[str, bytes]:
    """Each value of a frozen list, by id, with its meaning: its entry without its description,
    as canonical bytes."""
    from forge_core import releases

    value = c14n.read_path(release / releases.LISTS_FOLDER / f"{name}{releases.LIST_SUFFIX}").value
    entries = value.get("entries") if isinstance(value, dict) else None
    found = {}
    for entry in entries if isinstance(entries, list) else []:
        if isinstance(entry, dict) and isinstance(entry.get("id"), str):
            meaning = {key: entry[key] for key in entry if key != "description"}
            found[entry["id"]] = c14n.of_value(meaning).canonical
    return found


def not_an_addition(older: Path, newer: Path) -> list[str]:
    """What in the release ``newer`` is not an addition to the release ``older`` of its major,
    one line each; empty when ``newer`` only gains. Raises :class:`CompilerMissingError` where
    the proto compiler is not installed."""
    old, new = _document(older), _document(newer)
    where = f"{newer.name} after {older.name}"
    found = [f"{where}: {loss}" for loss in losses(_compiled(older), _compiled(newer))]
    new_protos = {item["path"] for item in new["files"]["proto"]}
    found += [
        f"{where}: drops the proto file {item['path']}"
        for item in old["files"]["proto"]
        if item["path"] not in new_protos
    ]
    new_lists = {item["list"] for item in new["files"]["lists"]}
    for item in old["files"]["lists"]:
        name = item["list"]
        if name not in new_lists:
            found.append(f"{where}: drops the list {name}")
            continue
        before, after = _list_entries(older, name), _list_entries(newer, name)
        for entry, meaning in before.items():
            if entry not in after:
                found.append(f"{where}: drops the value {name}:{entry}")
            elif after[entry] != meaning:
                found.append(
                    f"{where}: changes the meaning of {name}:{entry} "
                    f"({meaning.decode()} -> {after[entry].decode()})"
                )
    carried = {(c["field"], c["list"], c["member"]) for c in new["carries"]}
    found += [
        f"{where}: no longer carries {c['field']} as {c['list']}.{c['member']}"
        for c in old["carries"]
        if (c["field"], c["list"], c["member"]) not in carried
    ]
    return found


def carried_field_problems(release: Path) -> list[str]:
    """What is wrong with what ``release`` says it carries: a field that is not a string field
    of a message of its proto, a list no field carries. Raises :class:`CompilerMissingError`
    where the proto compiler is not installed."""
    from google.protobuf import descriptor_pool

    document = _document(release)
    pool = descriptor_pool.DescriptorPool()
    for file in _compiled(release).file:
        pool.Add(file)
    found = []
    for item in document["carries"]:
        message_name, _, field_name = item["field"].rpartition(".")
        try:
            message = pool.FindMessageTypeByName(message_name)
        except KeyError:
            found.append(f"{release.name}: carries {item['field']}: no message {message_name}")
            continue
        field = message.fields_by_name.get(field_name)
        if field is None:
            found.append(
                f"{release.name}: carries {item['field']}: {message_name} has no such field"
            )
        elif field.type != field.TYPE_STRING or field.is_repeated:
            found.append(f"{release.name}: carries {item['field']}: it is not a string field")
    carried = {item["list"] for item in document["carries"]}
    found += [
        f"{release.name}: names the list {item['list']}, which no field carries"
        for item in document["files"]["lists"]
        if item["list"] not in carried
    ]
    return found


def package_problems(release: Path) -> list[str]:
    """Every file compiled from the release's proto folder declares the release's package, as
    the compiler reads it (not as a line of text says). Raises :class:`CompilerMissingError`
    where the proto compiler is not installed."""
    package = _document(release)["package"]
    return [
        f"{release.name}: {file.name} is of the package {file.package!r}; the release is {package}"
        for file in _compiled(release).file
        if _own(file) and file.package != package
    ]


def problems_of(release: Path) -> list[str]:
    """Everything the checks of making a release find in ``release``: its package, what it
    carries, and whether it is an addition to the release of its major before it in its
    folder. What the owner's approval of a release runs first."""
    from forge_core import releases

    version = releases.semver(release.name)
    found = package_problems(release) + carried_field_problems(release)
    if version is None:
        return [*found, f"{release.name}: the folder's name is not strict semver"]
    earlier = [
        (other_version, folder)
        for folder in release.parent.iterdir()
        if (other_version := releases.semver(folder.name)) is not None
        and other_version[0] == version[0]
        and other_version < version
        and (folder / releases.DOCUMENT).is_file()
    ]
    if earlier:
        found += not_an_addition(max(earlier)[1], release)
    return found


def authoring_problems(releases_dir: Path) -> list[str]:
    """Both checks over a releases folder: :func:`carried_field_problems` on every release, and
    :func:`not_an_addition` on every two releases of one major next to each other in semver
    order. Raises :class:`CompilerMissingError` where the proto compiler is not installed."""
    from forge_core import releases

    missing = compiler_missing()
    if missing is not None:
        raise CompilerMissingError(missing)
    named = []
    for folder in sorted(releases_dir.iterdir()) if releases_dir.is_dir() else []:
        version = releases.semver(folder.name)
        if version is not None and (folder / releases.DOCUMENT).is_file():
            named.append((version, folder))
    named.sort()
    found: list[str] = []
    for _, folder in named:
        try:
            found += package_problems(folder) + carried_field_problems(folder)
        except (OSError, ValueError, KeyError, TypeError) as error:
            found.append(f"{folder.name}: cannot be checked: {type(error).__name__}: {error}")
    for (old_version, older), (new_version, newer) in itertools.pairwise(named):
        if old_version[0] != new_version[0]:
            continue  # a new major is a new package served beside the old (Q-2)
        try:
            found += not_an_addition(older, newer)
        except (OSError, ValueError, KeyError, TypeError) as error:
            found.append(
                f"{newer.name} after {older.name}: cannot be checked: {type(error).__name__}: "
                f"{error}"
            )
    return found


__all__ = [
    "FIELD_ATTRIBUTES",
    "CompilerMissingError",
    "authoring_problems",
    "carried_field_problems",
    "compile_release",
    "compiler_missing",
    "losses",
    "not_an_addition",
    "package_problems",
    "problems_of",
]
