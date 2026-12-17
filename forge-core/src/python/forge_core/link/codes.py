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

The members are read from the generated descriptors, which equal the newest contract release
(``test_working_tree.py``); a release that adds a member is caught by ``test_coded_fields.py``
until the members are read by release (FB-428's second part).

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


class CodeNotDefined(ValueError):  # noqa: N818  (it names what is wrong: a code not defined)
    """A coded value that is not one of its enum's defined members: unset (the zero member), a
    number no member names, an absent key, or not a number at all.

    A ``ValueError``, so every door that cannot read a record or a manifest takes it as it takes
    any other value it cannot read: the hub's admission names it ``manifest-unreadable``, the
    in-process door skips the record and counts it, and the gRPC door ends the stream (FB-441).
    """

    def __init__(self, field: str, value: str, why: str) -> None:
        self.field = field  #: the field, as ``forge.v1.<Message>.<field>``
        self.shown = value  #: the value as it came, cut short, in ASCII
        self.why = why
        super().__init__(f"{field} is not a defined code: {value} ({why})")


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
