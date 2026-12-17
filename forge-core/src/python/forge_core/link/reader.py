"""The one reader of a record, a manifest and a health (FB-428; the design record's §3.5).

A record, a manifest or a health enters Forge by one of two forms: the proto message from the
wire (``forge_core.link.proto_bridge``), or its dict form in process
(``forge_core.link.serialization``). Every door reads it here, and nowhere else
(``forge-core/tests/link/test_one_reader.py`` fails on a door that converts by itself), so what
the reader holds a value to, every door holds it to.

In FB-428's first part the reader converts as the converters do: a coded value that is not a
defined member is refused with :class:`~forge_core.link.codes.CodeNotDefined`, and no absent
field is filled in. In its second part each function is also given the release the two sides
agreed at Register; the message is positional and everything after it is a keyword, so that is
an addition no caller has to change for.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from google.protobuf.message import Message

from forge_core.link import proto_bridge, serialization

if TYPE_CHECKING:
    from forge_core.models.adapter import AdapterHealth, AdapterManifest
    from forge_core.models.contextual_record import ContextualRecord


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


def read_record(message: object, /) -> ContextualRecord:
    """A record from a ``forge.v1.ContextualRecord`` or its dict form."""
    form = _form(message, "forge.v1.ContextualRecord", "a record")
    if isinstance(form, Message):
        return proto_bridge.proto_to_contextual_record(form)  # type: ignore[arg-type]
    record: ContextualRecord = serialization.proto_to_pydantic(form, "ContextualRecord")
    return record


def read_manifest(message: object, /) -> AdapterManifest:
    """A manifest from a ``forge.v1.AdapterManifest`` or its dict form."""
    form = _form(message, "forge.v1.AdapterManifest", "a manifest")
    if isinstance(form, Message):
        return proto_bridge.proto_to_manifest(form)  # type: ignore[arg-type]
    manifest: AdapterManifest = serialization.proto_to_pydantic(form, "AdapterManifest")
    return manifest


def read_health(message: object, /) -> AdapterHealth:
    """A health from a ``forge.v1.AdapterHealth`` or its dict form."""
    form = _form(message, "forge.v1.AdapterHealth", "a health")
    if isinstance(form, Message):
        return proto_bridge.proto_to_health(form)  # type: ignore[arg-type]
    health: AdapterHealth = serialization.proto_to_pydantic(form, "AdapterHealth")
    return health


#: How long a cause may be: a longer one is cut, and its length is said.
CAUSE_LENGTH = 300


def cause(error: Exception) -> str:
    """Why a message was not read, on one line, to show beside what it belonged to: a coded value
    not defined says so as it is; any other error says its type and its text."""
    from forge_core.link.codes import CodeNotDefined

    text = " ".join(str(error).split())
    text = text if isinstance(error, CodeNotDefined) else f"{type(error).__name__}: {text}"
    if len(text) > CAUSE_LENGTH:
        return f"{text[:CAUSE_LENGTH]}... ({len(text)} characters)"
    return text
