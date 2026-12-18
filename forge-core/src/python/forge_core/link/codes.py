"""The contract's enum fields as the link reads them (FB-428): no value is read into an unset or
unknown code.

Three fields of ``forge.v1`` are enums: ``RecordValue.quality``, ``AdapterManifest.tier`` and
``AdapterHealth.state``. A proto3 enum is open on the wire: a number no member names is kept,
and a field never set reads as its zero member, ``UNSPECIFIED``. Until FB-428 both forms a value
enters by read such a value as a trusted one (an unset quality as GOOD). Now a value is read as a
member only when it is a number one of the enum's defined members carries, never the zero member;
anything else is refused with :class:`CodeNotDefined`, which names the field and the value as it
came. The proto form gives a number; the dict form may give anything, and only an ``int`` that is
not a ``bool`` is a code's number (the value checked is the value acted on).

The members are read from the generated descriptors, which every contract release in the tree
equals (``test_coded_fields.py``); a release that adds a member is caught there, and enum values
are then read by release before it is cut. A value a release carries by a governed list is held to
that list by the reader (``forge_core.link.reader.held_to``); both kinds of refusal are a
:class:`NotInRelease`, and a hub names one ``value-not-in-release`` to a module whose agreed
release carries that cause (FB-428's second part).

This module imports nothing of the link, so both converters and the reader take it in without a
cycle.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING

from forge_core.proto_gen.forge.v1 import enums_pb2

if TYPE_CHECKING:
    from collections.abc import Mapping

    from google.protobuf.descriptor import EnumDescriptor

    from forge_core.releases import Release

#: How long a value may be shown in a refusal: a longer one is cut, and its length is said.
SHOWN = 120


class _Absent:
    """A key the dict form left out."""

    def __repr__(self) -> str:
        return "absent"


#: What a dict form's ``.get`` gives for a coded key it left out.
ABSENT = _Absent()


def shown(value: object) -> str:
    """A value as a refusal shows it: ``repr``, in ASCII, cut to :data:`SHOWN` characters."""
    text = repr(value).encode("ascii", "backslashreplace").decode("ascii")
    return text if len(text) <= SHOWN else f"{text[:SHOWN]}... ({len(text)} characters)"


class NotInRelease(ValueError):  # noqa: N818  (it names what is wrong: a value not in the release)
    """A coded value the contract release does not define (FB-428): a code no member of its enum
    names (:class:`CodeNotDefined`), or a value of a field the release carries by a governed list
    that is not in that list. It names the field as ``forge.v1.<Message>.<field>``, the value as
    it came (cut short, in ASCII) and why.

    A ``ValueError``, so a door that cannot read a record or a manifest takes it as it takes any
    other value it cannot read; a door whose session's agreed release carries the cause
    ``value-not-in-release`` refuses the stream under it (the hub's Ingest door).
    """

    def __init__(self, field: str, value: str, why: str, *, message: str | None = None) -> None:
        self.field = field  #: the field, as ``forge.v1.<Message>.<field>``
        self.shown = value  #: the value as it came, cut short, in ASCII
        self.why = why
        super().__init__(
            message or f"{field} holds a value the release does not define: {value} ({why})"
        )


class CodeNotDefined(NotInRelease):
    """A coded value that is not one of its enum's defined members: unset (the zero member), a
    number no member names, an absent key, or not a number at all. A code no member names is a
    value no release defines, so it is a :class:`NotInRelease`.

    A ``ValueError``, so every door that cannot read a record or a manifest takes it as it takes
    any other value it cannot read: the hub's admission names it ``manifest-unreadable``, the
    in-process door skips the record and counts it, and the gRPC door ends the stream (FB-441),
    unless the session's agreed release carries ``value-not-in-release``.
    """

    def __init__(self, field: str, value: str, why: str) -> None:
        super().__init__(
            field, value, why, message=f"{field} is not a defined code: {value} ({why})"
        )


#: The coded field whose values are the causes a hub names when it refuses (the Register answer's
#: ``cause``): a cause is told to a module only when its agreed release carries it here.
CAUSE_FIELD = "forge.v1.RegisterResponse.cause"


def carries_cause(release: Release | None, cause: str) -> bool:
    """Whether a session agreed on ``release`` may be told ``cause``: the release carries it
    among the values of :data:`CAUSE_FIELD`. Read from the release, never named in code; no
    release, no cause."""
    return release is not None and cause in (release.carried(CAUSE_FIELD) or ())


class ValueRefusedError(RuntimeError):
    """The hub refused a stream because a record of it holds a coded value the agreed release
    does not define (FB-428): ``cause`` is ``value-not-in-release``, as the governed list
    ``admission-refusals`` names it, and ``field`` and ``shown`` say which value. Both ends know
    it: the hub raises it at the in-process door, and the module's gRPC channel raises it for the
    trailer that names the cause. A module that meets it did not keep its agreement: it says
    goodbye and stops (the cause's reaction, ``stop``)."""

    def __init__(
        self, message: str, *, cause: str, field: str | None = None, shown: str | None = None
    ) -> None:
        super().__init__(message)
        self.cause = cause
        self.field = field
        self.shown = shown


def _prefix(enum: EnumDescriptor) -> str:
    """``QualityCode`` -> ``QUALITY_CODE_``: the prefix every member of the enum carries."""
    return re.sub(r"(?<!^)(?=[A-Z])", "_", enum.name).upper() + "_"


@dataclass(frozen=True)
class Code:
    """One enum field of the contract and the members a value of it may be."""

    field: str
    enum: str
    #: number -> the model's word for the member (``1`` -> ``GOOD``); never the zero member
    members: Mapping[int, str]
    unset: str

    @classmethod
    def of(cls, field: str, enum: EnumDescriptor) -> Code:
        prefix = _prefix(enum)
        defined = [value for value in enum.values if value.number != 0]
        members = {value.number: value.name.removeprefix(prefix) for value in defined}
        (unset,) = (value.name for value in enum.values if value.number == 0)
        return cls(field, enum.full_name, MappingProxyType(members), unset)

    def read(self, value: object) -> str:
        """The member ``value`` names, as the model's word; :class:`CodeNotDefined` when it names
        none. ``value`` is the proto field's number, or what the dict form holds for the key
        (:data:`ABSENT` when it holds none)."""
        if value is ABSENT:
            raise CodeNotDefined(self.field, "absent", "the key is absent")
        if isinstance(value, bool) or not isinstance(value, int):
            raise CodeNotDefined(
                self.field, shown(value), f"a {type(value).__name__}, not a code's number"
            )
        name = self.members.get(value)
        if name is None:
            why = (
                f"unset: its zero member, {self.unset}"
                if value == 0
                else f"no member of {self.enum} has this number"
            )
            raise CodeNotDefined(self.field, str(value), why)
        return name


QUALITY = Code.of("forge.v1.RecordValue.quality", enums_pb2.QualityCode.DESCRIPTOR)
TIER = Code.of("forge.v1.AdapterManifest.tier", enums_pb2.AdapterTier.DESCRIPTOR)
STATE = Code.of("forge.v1.AdapterHealth.state", enums_pb2.AdapterState.DESCRIPTOR)
#: The contract's enum fields, each with the enum it is held to.
CODES = (QUALITY, TIER, STATE)
