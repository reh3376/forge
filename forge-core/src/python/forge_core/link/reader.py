"""The one reader of a record, a manifest and a health, and the one check that holds each to a
contract release (FB-428; the design record's §3.3 and §3.5).

A record, a manifest or a health enters Forge by one of two forms: the proto message from the
wire (``forge_core.link.proto_bridge``), or its dict form in process
(``forge_core.link.serialization``). Every door reads it here, and nowhere else
(``forge-core/tests/link/test_one_reader.py`` fails on a door that converts by itself), so what
the reader holds a value to, every door holds it to.

The reader converts as the converters do: a coded value that is not a defined member is refused
with :class:`~forge_core.link.codes.CodeNotDefined`, and no absent field is filled in. Given the
release the two sides agreed at Register (``release=``), it also holds every value of a field the
release carries by a governed list to that list: first as the value came, before the model is
built, so a value the image's own types do not know (a time doubt outside its ``TimeDoubt``) is a
:class:`~forge_core.link.codes.NotInRelease` naming the field and not a validation error; then the
model as built, by :func:`held_to`. Without a release it reads as FB-428's first part did.

:func:`held_to` is the one check: the module holds each record to its agreed release before it
sends it (``forge_core.link.spoke_client``), and the hub holds what arrives to the same release
here, so with the same release the two cannot disagree (law H-2). Which fields it reads is the
table's (``forge_core.link.coded_fields``): every field placed "held to a list the release
carries" that lies in a record, a manifest or a health, found by walking the generated
descriptors, so a field a later release carries is read the day the table places it.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING, Any

from google.protobuf.message import Message

from forge_core.link import coded_fields, proto_bridge, serialization
from forge_core.link.codes import NotInRelease, shown
from forge_core.models.adapter import AdapterHealth, AdapterManifest
from forge_core.models.contextual_record import ContextualRecord
from forge_core.proto_gen.forge.v1 import adapter_pb2, contextual_record_pb2

if TYPE_CHECKING:
    from collections.abc import Iterator

    from google.protobuf.descriptor import Descriptor, FieldDescriptor

    from forge_core.releases import Release

RECORD = "forge.v1.ContextualRecord"
MANIFEST = "forge.v1.AdapterManifest"
HEALTH = "forge.v1.AdapterHealth"
#: The messages the reader reads, each the root a check walks from.
ROOTS: dict[str, Descriptor] = {
    RECORD: contextual_record_pb2.ContextualRecord.DESCRIPTOR,
    MANIFEST: adapter_pb2.AdapterManifest.DESCRIPTOR,
    HEALTH: adapter_pb2.AdapterHealth.DESCRIPTOR,
}


def _form(message: object, full_name: str, what: str) -> Message | dict[str, Any]:
    """``message`` when it is the proto message ``full_name`` or a dict form; TypeError else."""
    if isinstance(message, Message):
        if message.DESCRIPTOR.full_name != full_name:
            msg = f"{what} is a {full_name}, not a {message.DESCRIPTOR.full_name}"
            raise TypeError(msg)
        return message
    if isinstance(message, dict):
        return message
    msg = f"{what} is a {full_name}, not {type(message).__name__}"
    raise TypeError(msg)


def read_record(message: object, /, *, release: Release | None = None) -> ContextualRecord:
    """A record from a ``forge.v1.ContextualRecord`` or its dict form; held to ``release`` when
    one is given (:class:`~forge_core.link.codes.NotInRelease` when it holds a value the release
    does not define)."""
    form = _form(message, RECORD, "a record")
    if release is not None:
        _held_as_it_came(form, RECORD, release)
    if isinstance(form, Message):
        record = proto_bridge.proto_to_contextual_record(form)  # type: ignore[arg-type]
    else:
        record = serialization.proto_to_pydantic(form, "ContextualRecord")
    return held_to(record, release) if release is not None else record


def read_manifest(message: object, /, *, release: Release | None = None) -> AdapterManifest:
    """A manifest from a ``forge.v1.AdapterManifest`` or its dict form; held to ``release`` when
    one is given."""
    form = _form(message, MANIFEST, "a manifest")
    if release is not None:
        _held_as_it_came(form, MANIFEST, release)
    if isinstance(form, Message):
        manifest = proto_bridge.proto_to_manifest(form)  # type: ignore[arg-type]
    else:
        manifest = serialization.proto_to_pydantic(form, "AdapterManifest")
    return held_to(manifest, release) if release is not None else manifest


def read_health(message: object, /, *, release: Release | None = None) -> AdapterHealth:
    """A health from a ``forge.v1.AdapterHealth`` or its dict form; held to ``release`` when one
    is given."""
    form = _form(message, HEALTH, "a health")
    if release is not None:
        _held_as_it_came(form, HEALTH, release)
    if isinstance(form, Message):
        health = proto_bridge.proto_to_health(form)  # type: ignore[arg-type]
    else:
        health = serialization.proto_to_pydantic(form, "AdapterHealth")
    return held_to(health, release) if release is not None else health


# -- the one check ------------------------------------------------------------------------------


def carried_paths(root: str) -> tuple[tuple[str, tuple[FieldDescriptor, ...]], ...]:
    """Every field the table holds to a list the release carries that lies in the message
    ``root`` (one of :data:`ROOTS`), with the fields that lead to it from ``root``, in the
    descriptors' order. Read from the table each time it changes, never named here."""
    table = coded_fields.FIELDS
    kept = _PATHS.get(root)
    if kept is None or kept[0] is not table:
        # kept with the table itself, never its address: a table that is gone would lend its
        # address, and its paths, to the next one (found by the gate-2 review)
        kept = _PATHS[root] = (table, tuple(_walk(ROOTS[root], (), frozenset({root}), table)))
    return kept[1]


_PATHS: dict[str, tuple[Any, tuple[tuple[str, tuple[FieldDescriptor, ...]], ...]]] = {}


def _walk(
    message: Descriptor,
    path: tuple[FieldDescriptor, ...],
    seen: frozenset[str],
    table: Any,
) -> Iterator[tuple[str, tuple[FieldDescriptor, ...]]]:
    for field in message.fields:
        steps = (*path, field)
        placement = table.get(field.full_name)
        if placement is not None and placement.rule is coded_fields.Rule.RELEASE_LIST:
            yield field.full_name, steps
            continue
        nested = field.message_type
        if nested is None or nested.GetOptions().map_entry or nested.full_name in seen:
            continue
        yield from _walk(nested, steps, seen | {nested.full_name}, table)


def unreadable(model_type: type, root: str) -> list[str]:
    """Each field of :func:`carried_paths` that the check has no way to read on ``model_type``:
    not a string field of the proto (a list's values are text), or a step of its path the model
    has no field for. Empty when every one can be read (``test_held_to_the_release.py``)."""
    from pydantic import BaseModel

    found = []
    for name, steps in carried_paths(root):
        leaf = steps[-1]
        if leaf.type != leaf.TYPE_STRING:
            found.append(f"{name}: not a string field of the proto, so not a list's value")
            continue
        current: Any = model_type
        for step in steps:
            fields = getattr(current, "model_fields", None)
            if fields is None or step.name not in fields:
                found.append(f"{name}: {getattr(current, '__name__', current)} has no {step.name}")
                break
            current = _model_of(fields[step.name].annotation, BaseModel)
    return found


def _model_of(annotation: Any, base: type) -> Any:
    """The model class an annotation holds (through ``X | None`` and ``list[X]``), else it."""
    import typing

    if isinstance(annotation, type) and issubclass(annotation, base):
        return annotation
    for argument in typing.get_args(annotation):
        found = _model_of(argument, base)
        if isinstance(found, type) and issubclass(found, base):
            return found
    return annotation


#: Each model the check holds, and the message it is read from.
MODELS: dict[type, str] = {
    ContextualRecord: RECORD,
    AdapterManifest: MANIFEST,
    AdapterHealth: HEALTH,
}


def held_to[Model: (ContextualRecord, AdapterManifest, AdapterHealth)](
    model: Model, release: Release
) -> Model:
    """``model`` (a built ``ContextualRecord``, ``AdapterManifest`` or ``AdapterHealth``) when
    every value it holds of a field the release carries by a governed list is a value of that
    list; :class:`~forge_core.link.codes.NotInRelease` naming the first that is not. An absent
    value passes (the model says when one is required). The one check, called by the module
    before it sends and by the hub where a record enters."""
    root = MODELS.get(type(model)) or next(
        (name for kind, name in MODELS.items() if isinstance(model, kind)), None
    )
    if root is None:
        msg = f"held_to holds a record, a manifest or a health, not {type(model).__name__}"
        raise TypeError(msg)
    for path in _paths(root):
        if path.plain:
            current: Any = model
            for step in path.names:
                current = getattr(current, step, _MISSING)
                if current is None or current is _MISSING or isinstance(current, list | tuple):
                    break
            else:
                _hold(path.name, current, release)
                continue
            if current is None:
                continue
        # a place the model spells another way (a list, or no such attribute): the walk that
        # reads every shape, and says when it has no way to read one
        for value in _in_model(model, path.steps, path.name):
            _hold(path.name, value, release)
    return model


@dataclass(frozen=True)
class _Path:
    """One carried field and the way to it, worked out once for a table and not for each record:
    most ways are plain (no step is repeated, so there is one value at most), and a plain way is
    read by a few attribute reads in place of a walk."""

    name: str
    steps: tuple[FieldDescriptor, ...]
    names: tuple[str, ...]
    plain: bool
    #: Whether the last step knows it was set; when it does not, ``default`` is what unset reads as.
    presence: bool
    default: object


_MISSING: Any = object()
_FAST: dict[str, tuple[Any, tuple[_Path, ...]]] = {}


def _paths(root: str) -> tuple[_Path, ...]:
    table = coded_fields.FIELDS
    kept = _FAST.get(root)
    if kept is None or kept[0] is not table:
        made = tuple(
            _Path(
                name=name,
                steps=steps,
                names=tuple(step.name for step in steps),
                plain=not any(step.is_repeated for step in steps),
                presence=bool(steps[-1].has_presence),
                default=None if steps[-1].is_repeated else steps[-1].default_value,
            )
            for name, steps in carried_paths(root)
        )
        kept = _FAST[root] = (table, made)
    return kept[1]


def _in_model(model: Any, steps: tuple[FieldDescriptor, ...], name: str) -> Iterator[object]:
    missing = object()
    current = getattr(model, steps[0].name, missing)
    if current is missing:
        msg = f"the check has no way to read {name} on {type(model).__name__}"
        raise TypeError(msg)
    if current is None:
        return
    items = current if isinstance(current, list | tuple) else [current]
    for item in items:
        if len(steps) == 1:
            if item is not None:
                yield item
        else:
            yield from _in_model(item, steps[1:], name)


def _held_as_it_came(form: Message | dict[str, Any], root: str, release: Release) -> None:
    """Every carried value as it came, before a model is built."""
    is_message = isinstance(form, Message)
    for path in _paths(root):
        if not path.plain:
            walk = _in_message if is_message else _in_form
            for value in walk(form, path.steps):
                _hold(path.name, value, release)
            continue
        current: Any = form
        if is_message:
            for step in path.names[:-1]:
                if not current.HasField(step):
                    break
                current = getattr(current, step)
            else:
                last = path.names[-1]
                if path.presence:
                    if current.HasField(last):
                        _hold(path.name, getattr(current, last), release)
                else:
                    value = getattr(current, last)
                    if value != path.default:  # proto3 spells an absent string empty
                        _hold(path.name, value, release)
            continue
        for step in path.names:
            if not isinstance(current, dict):
                current = None  # a shape the converter cannot read is left to the converter
                break
            current = current.get(step)
            if current is None:
                break
        if current is not None:
            _hold(path.name, current, release)


def _in_message(message: Any, steps: tuple[FieldDescriptor, ...]) -> Iterator[object]:
    field, rest = steps[0], steps[1:]
    if not rest:
        if field.is_repeated:
            yield from getattr(message, field.name)
        elif field.has_presence:
            if message.HasField(field.name):
                yield getattr(message, field.name)
        elif getattr(message, field.name) != field.default_value:
            yield getattr(message, field.name)  # proto3 spells an absent string empty
        return
    if field.is_repeated:
        for item in getattr(message, field.name):
            yield from _in_message(item, rest)
    elif message.HasField(field.name):
        yield from _in_message(getattr(message, field.name), rest)


def _in_form(form: object, steps: tuple[FieldDescriptor, ...]) -> Iterator[object]:
    """The dict form: an absent key or None is absent; a shape the converter cannot read is left
    to the converter, which refuses it with its own error."""
    if not isinstance(form, dict):
        return
    field, rest = steps[0], steps[1:]
    value = form.get(field.name)
    if value is None:
        return
    items = value if field.is_repeated and isinstance(value, list) else [value]
    for item in items:
        if not rest:
            yield item
        else:
            yield from _in_form(item, rest)


def _hold(name: str, value: object, release: Release) -> None:
    if isinstance(value, Enum):  # a model's member, and the dict form the writer makes from it
        value = value.value
    allowed = _allowed(name, release)
    if allowed is not None and isinstance(value, str) and value in allowed:
        return
    if allowed is None:
        why = f"release {release.name} carries no list for this field"
    else:
        (governed,) = {list_name for field, list_name, _ in release.carries if field == name}
        what = "not a value of" if isinstance(value, str) else f"a {type(value).__name__}, not in"
        why = f"{what} {governed} in release {release.name}"
    raise NotInRelease(name, shown(value), why)


def _allowed(name: str, release: Release) -> frozenset[str] | None:
    """The values ``release`` carries for the field ``name``, worked out once for a release and
    not once for each record (the gate-2 review measured the difference: about a tenth of a
    record's way through the door). A release is known by its name and its hash, which names the
    hash of every list it carries, so two releases with one name and hash carry the same values."""
    key = (release.name, release.hash, name)
    try:
        return _ALLOWED[key]
    except KeyError:
        carried = release.carried(name)
        kept = _ALLOWED[key] = None if carried is None else frozenset(carried)
        return kept


_ALLOWED: dict[tuple[str, str, str], frozenset[str] | None] = {}


#: How long a cause may be: a longer one is cut, and its length is said.
CAUSE_LENGTH = 300


def cause(error: Exception) -> str:
    """Why a message was not read, on one line, to show beside what it belonged to: a coded value
    not in the release (not defined, or not in its list) says so as it is; any other error says
    its type and its text."""
    text = " ".join(str(error).split())
    text = text if isinstance(error, NotInRelease) else f"{type(error).__name__}: {text}"
    if len(text) > CAUSE_LENGTH:
        return f"{text[:CAUSE_LENGTH]}... ({len(text)} characters)"
    return text
