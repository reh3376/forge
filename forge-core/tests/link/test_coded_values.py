"""No value is read into an unset or unknown code (FB-428 part 1; the design record's §3.2,
law H-3).

Only three fields of the contract are enums: ``RecordValue.quality``, ``AdapterManifest.tier``
and ``AdapterHealth.state``. proto3 keeps a number no member names, and a field never set reads as
its zero member, ``UNSPECIFIED``. Until FB-428 both forms a value enters by read such a value as a
trusted one: an unset or unknown quality as GOOD, a tier as OT, a state as REGISTERED; and the
in-process form read a quality spelled as a word, ``"BAD"`` included, as GOOD.

Law H-3 (never): a door reads an unset or unknown code as a value. Held here over every case of
its bound: each of the three fields by its zero member, each defined member and numbers no member
names; on the dict form also an absent key, each member's word, a number spelled as a word, both
booleans, a float and None; through every converter of either form and through the one reader
(``forge_core.link.reader``). A defined member reads as itself. Every other value is refused with
``CodeNotDefined``, a ``ValueError`` that names the field as ``forge.v1.<Message>.<field>`` and the
value as it came. Beside it, the fields the two forms read alike: an absent type, record format,
capability or data type stays absent on both forms, and neither fills one in. The record model has
no default quality. The check is shown to fail on copies of the real code with each default put
back, made in a scratch folder (:func:`test_a_reader_with_a_default_put_back_is_caught`).

The oracle shares no code with the readers: a number is defined when the writers put it on the
wire for a member of the model's enum (``record_value_to_proto``, ``manifest_to_proto``,
``health_to_proto``), and reads back as that member.
"""

from __future__ import annotations

import importlib
import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import pytest
from pydantic import ValidationError
from tests import samples

from forge_core.link import proto_bridge, serialization
from forge_core.models.adapter import AdapterState, AdapterTier
from forge_core.models.contextual_record import QualityCode, RecordValue

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from types import ModuleType

#: A key left out of the dict form.
ABSENT = object()


def _shown(value: object) -> str:
    return "absent" if value is ABSENT else repr(value)


# --------------------------------------------------------------------------------------------
# The oracle: what the writers put on the wire for each member of the model's enum
# --------------------------------------------------------------------------------------------


def _quality_numbers() -> dict[int, str]:
    return {
        proto_bridge.record_value_to_proto(RecordValue(raw=None, quality=member)).quality: (
            member.value
        )
        for member in QualityCode
    }


def _tier_numbers() -> dict[int, str]:
    manifest = samples.sample_manifest()
    return {
        proto_bridge.manifest_to_proto(manifest.model_copy(update={"tier": member})).tier: (
            member.value
        )
        for member in AdapterTier
    }


def _state_numbers() -> dict[int, str]:
    health = samples.sample_health()
    return {
        proto_bridge.health_to_proto(health.model_copy(update={"state": member})).state: (
            member.value
        )
        for member in AdapterState
    }


@dataclass(frozen=True)
class Field:
    """One enum field of the contract, the message it is set on and how a model gives it back."""

    name: str
    numbers: dict[int, str]
    proto: Callable[[int], Any]
    form: Callable[[object], dict[str, Any]]

    def proto_values(self) -> list[int]:
        top = max(self.numbers)
        return [0, *sorted(self.numbers), top + 1, 99, -1, 2**31 - 1]

    def form_values(self) -> list[object]:
        words: list[object] = sorted(set(self.numbers.values()))
        some = min(self.numbers)
        return [
            *self.proto_values(),
            ABSENT,
            *words,
            str(some),
            True,
            False,
            float(some),
            None,
        ]

    def rule(self, value: object) -> str | None:
        """The member the value reads as, or None when it is refused."""
        if type(value) is not int:  # a bool is not a code's number; nor is a word or a float
            return None
        return self.numbers.get(value)


def _record_proto(number: int) -> Any:
    message = proto_bridge.contextual_record_to_proto(samples.sample_record())
    message.value.quality = number
    return message


def _record_form(value: object) -> dict[str, Any]:
    form = serialization.pydantic_to_proto(samples.sample_record())
    if value is ABSENT:
        del form["value"]["quality"]
    else:
        form["value"]["quality"] = value
    return form


def _manifest_proto(number: int) -> Any:
    message = proto_bridge.manifest_to_proto(samples.sample_manifest())
    message.tier = number
    return message


def _manifest_form(value: object) -> dict[str, Any]:
    form = serialization.pydantic_to_proto(samples.sample_manifest())
    if value is ABSENT:
        del form["tier"]
    else:
        form["tier"] = value
    return form


def _health_proto(number: int) -> Any:
    message = proto_bridge.health_to_proto(samples.sample_health())
    message.state = number
    return message


def _health_form(value: object) -> dict[str, Any]:
    form = serialization.pydantic_to_proto(samples.sample_health())
    if value is ABSENT:
        del form["state"]
    else:
        form["state"] = value
    return form


FIELDS = (
    Field("forge.v1.RecordValue.quality", _quality_numbers(), _record_proto, _record_form),
    Field("forge.v1.AdapterManifest.tier", _tier_numbers(), _manifest_proto, _manifest_form),
    Field("forge.v1.AdapterHealth.state", _state_numbers(), _health_proto, _health_form),
)

#: (field, form) -> [(reader, read)]: each read takes the message or dict with the value set
#: and gives the model's member read from it.
Readers = dict[tuple[str, str], list[tuple[str, "Callable[[Any], Any]"]]]


def converters(bridge: ModuleType, forms: ModuleType) -> Readers:
    """The converters of both forms, from these modules (the real ones, or a broken copy)."""
    to_model = forms.proto_to_pydantic
    return {
        ("forge.v1.RecordValue.quality", "proto"): [
            ("proto_to_record_value", lambda m: bridge.proto_to_record_value(m.value).quality),
            (
                "proto_to_contextual_record",
                lambda m: bridge.proto_to_contextual_record(m).value.quality,
            ),
        ],
        ("forge.v1.RecordValue.quality", "dict"): [
            (
                "proto_to_pydantic RecordValue",
                lambda d: to_model(d["value"], "RecordValue").quality,
            ),
            (
                "proto_to_pydantic ContextualRecord",
                lambda d: to_model(d, "ContextualRecord").value.quality,
            ),
        ],
        ("forge.v1.AdapterManifest.tier", "proto"): [
            ("proto_to_manifest", lambda m: bridge.proto_to_manifest(m).tier),
        ],
        ("forge.v1.AdapterManifest.tier", "dict"): [
            ("proto_to_pydantic AdapterManifest", lambda d: to_model(d, "AdapterManifest").tier),
        ],
        ("forge.v1.AdapterHealth.state", "proto"): [
            ("proto_to_health", lambda m: bridge.proto_to_health(m).state),
        ],
        ("forge.v1.AdapterHealth.state", "dict"): [
            ("proto_to_pydantic AdapterHealth", lambda d: to_model(d, "AdapterHealth").state),
        ],
    }


def the_reader() -> Readers:
    """The one reader, by both forms."""
    from forge_core.link import reader

    record = [("read_record", lambda m: reader.read_record(m).value.quality)]
    manifest = [("read_manifest", lambda m: reader.read_manifest(m).tier)]
    health = [("read_health", lambda m: reader.read_health(m).state)]
    return {
        (field, form): readers
        for field, readers in (
            ("forge.v1.RecordValue.quality", record),
            ("forge.v1.AdapterManifest.tier", manifest),
            ("forge.v1.AdapterHealth.state", health),
        )
        for form in ("proto", "dict")
    }


def violations(readers: Readers) -> tuple[list[str], int]:
    """Every case of the bound through ``readers``: what broke law H-3, and how many were read."""
    found: list[str] = []
    cases = 0
    for field in FIELDS:
        for form, values, build in (
            ("proto", field.proto_values(), field.proto),
            ("dict", field.form_values(), field.form),
        ):
            for value in values:
                rule = field.rule(value)
                for name, read in readers[(field.name, form)]:
                    cases += 1
                    where = f"{field.name} = {_shown(value)} ({form} form) through {name}"
                    try:
                        got = read(build(value))  # type: ignore[arg-type]
                    except Exception as error:  # every refusal is looked at below
                        if rule is not None:
                            found.append(f"{where}: refused ({error!r}); the rule reads {rule}")
                        elif not (
                            type(error).__name__ == "CodeNotDefined"
                            and isinstance(error, ValueError)
                            and getattr(error, "field", None) == field.name
                            and field.name in str(error)
                        ):
                            found.append(
                                f"{where}: refused as {type(error).__name__} ({error}), not as "
                                "CodeNotDefined naming the field"
                            )
                        continue
                    word = getattr(got, "value", got)
                    if rule is None:
                        found.append(f"{where}: read as {word}; the rule refuses it")
                    elif word != rule:
                        found.append(f"{where}: read as {word}; the rule reads {rule}")
    return found, cases


# --------------------------------------------------------------------------------------------
# The fields the two forms read alike: neither fills in an absent one
# --------------------------------------------------------------------------------------------


def absent_violations(bridge: ModuleType, forms: ModuleType) -> list[str]:
    """An absent type, record format, capability or data type stays absent on both forms."""
    to_model = forms.proto_to_pydantic
    found: list[str] = []

    def expect(where: str, got: object, rule: object) -> None:
        if got != rule:
            found.append(f"{where}: read as {got!r}; absent stays {rule!r}")

    message = bridge.manifest_to_proto(samples.sample_manifest())
    message.type = ""
    message.data_contract.output_format = ""
    message.capabilities.read = False
    read = bridge.proto_to_manifest(message)
    expect("AdapterManifest.type unset (proto form)", read.type, "")
    expect("DataContract.output_format unset (proto form)", read.data_contract.output_format, "")
    expect("AdapterCapabilities.read unset (proto form)", read.capabilities.read, False)
    message.ClearField("capabilities")
    read = bridge.proto_to_manifest(message)
    expect("AdapterManifest.capabilities unset (proto form)", read.capabilities.read, False)

    form = forms.pydantic_to_proto(samples.sample_manifest())
    del form["type"]
    del form["data_contract"]["output_format"]
    del form["capabilities"]["read"]
    read = to_model(form, "AdapterManifest")
    expect("AdapterManifest.type absent (dict form)", read.type, "")
    expect("DataContract.output_format absent (dict form)", read.data_contract.output_format, "")
    expect("AdapterCapabilities.read absent (dict form)", read.capabilities.read, False)
    del form["capabilities"]
    read = to_model(form, "AdapterManifest")
    expect("AdapterManifest.capabilities absent (dict form)", read.capabilities.read, False)

    record = bridge.contextual_record_to_proto(samples.sample_record())
    record.value.data_type = ""
    expect(
        "RecordValue.data_type unset (proto form)",
        bridge.proto_to_contextual_record(record).value.data_type,
        "",
    )
    form = forms.pydantic_to_proto(samples.sample_record())
    del form["value"]["data_type"]
    expect(
        "RecordValue.data_type absent (dict form)",
        to_model(form, "ContextualRecord").value.data_type,
        "",
    )
    return found


def model_violations(record_value: type) -> list[str]:
    """The record model has no default quality: a value built without one is refused."""
    if not record_value.model_fields["quality"].is_required():  # type: ignore[attr-defined]
        default = record_value.model_fields["quality"].default  # type: ignore[attr-defined]
        return [f"RecordValue.quality has a default ({default!r}): a value without one is taken"]
    return []


# --------------------------------------------------------------------------------------------
# The tests
# --------------------------------------------------------------------------------------------


def test_the_bound() -> None:
    """The cases each field is read by: its zero member, every member and four numbers no member
    names; and on the dict form an absent key, each member's word, a number spelled as a word,
    both booleans, a float and None besides."""
    assert [len(field.numbers) for field in FIELDS] == [4, 5, 6]
    assert [len(field.proto_values()) for field in FIELDS] == [9, 10, 11]
    assert [len(field.form_values()) for field in FIELDS] == [19, 21, 23]
    assert 0 not in set().union(*(field.numbers for field in FIELDS))  # never a value


def test_no_converter_reads_an_unset_or_unknown_code() -> None:
    found, cases = violations(converters(proto_bridge, serialization))
    assert cases == 9 * 2 + 19 * 2 + 10 + 21 + 11 + 23 == 121
    assert found == [], "\n".join(found)


def test_the_reader_reads_no_unset_or_unknown_code() -> None:
    found, cases = violations(the_reader())
    assert cases == 9 + 19 + 10 + 21 + 11 + 23 == 93
    assert found == [], "\n".join(found)


def test_both_forms_read_an_absent_field_alike_and_fill_in_none() -> None:
    found = absent_violations(proto_bridge, serialization)
    assert found == [], "\n".join(found)


def test_the_record_model_has_no_default_quality() -> None:
    assert model_violations(RecordValue) == []
    with pytest.raises(ValidationError, match="quality"):
        RecordValue(raw=1.0)


def test_the_refusal_names_the_field_and_the_value_as_it_came() -> None:
    """``CodeNotDefined`` is a ``ValueError`` (every door that cannot read a record or a manifest
    already takes one), names the field as the proto does, and shows the value as it came, cut
    short and in ASCII."""
    from forge_core.link.codes import CodeNotDefined

    assert issubclass(CodeNotDefined, ValueError)
    with pytest.raises(CodeNotDefined) as unset:
        proto_bridge.proto_to_record_value(_record_proto(0).value)
    assert unset.value.field == "forge.v1.RecordValue.quality"
    assert unset.value.shown == "0"
    assert str(unset.value).startswith("forge.v1.RecordValue.quality is not a defined code: 0")

    with pytest.raises(CodeNotDefined) as unknown:
        proto_bridge.proto_to_manifest(_manifest_proto(99))
    assert unknown.value.field == "forge.v1.AdapterManifest.tier"
    assert "forge.v1.AdapterTier" in str(unknown.value)

    with pytest.raises(CodeNotDefined) as absent:
        serialization.proto_to_pydantic(_health_form(ABSENT), "AdapterHealth")
    assert absent.value.shown == "absent"

    long_word = "BADé" + "x" * 500
    with pytest.raises(CodeNotDefined) as word:
        serialization.proto_to_pydantic(_record_form(long_word), "ContextualRecord")
    shown = word.value.shown
    assert shown.isascii() and "\\xe9" in shown
    assert len(shown) < 200 and "characters" in shown


# --------------------------------------------------------------------------------------------
# Able to fail: the check catches each default put back, on a copy in a scratch folder
# --------------------------------------------------------------------------------------------

LINK = samples.REPO_ROOT / "forge-core/src/python/forge_core/link"
MODELS = samples.REPO_ROOT / "forge-core/src/python/forge_core/models"

#: (what is put back, file, the line as it is, the line as it was before FB-428).
BROKEN = (
    (
        "an unset or unknown quality read as GOOD (proto form)",
        "proto_bridge.py",
        "quality=QualityCode(QUALITY.read(msg.quality)),",
        'quality=QualityCode({1: "GOOD", 2: "UNCERTAIN", 3: "BAD", 4: "NOT_AVAILABLE"}'
        '.get(msg.quality, "GOOD")),',
    ),
    (
        "an unset or unknown tier read as OT (proto form)",
        "proto_bridge.py",
        "tier=AdapterTier(TIER.read(msg.tier)),",
        'tier=AdapterTier(dict(TIER.members).get(msg.tier, "OT")),',
    ),
    (
        "an unset or unknown state read as REGISTERED (proto form)",
        "proto_bridge.py",
        "state=AdapterState(STATE.read(msg.state)),",
        'state=AdapterState(dict(STATE.members).get(msg.state, "REGISTERED")),',
    ),
    (
        "an absent, unset or unknown quality read as GOOD (dict form)",
        "serialization.py",
        'quality=QualityCode(QUALITY.read(d.get("quality", ABSENT))),',
        'quality=QualityCode(dict(QUALITY.members).get(d.get("quality", 1), "GOOD")),',
    ),
    (
        "an absent, unset or unknown tier read as OT (dict form)",
        "serialization.py",
        'tier=AdapterTier(TIER.read(d.get("tier", ABSENT))),',
        'tier=AdapterTier(dict(TIER.members).get(d.get("tier", 0), "OT")),',
    ),
    (
        "an absent, unset or unknown state read as REGISTERED (dict form)",
        "serialization.py",
        'state=AdapterState(STATE.read(d.get("state", ABSENT))),',
        'state=AdapterState(dict(STATE.members).get(d.get("state", 0), "REGISTERED")),',
    ),
    (
        "a boolean read as a code's number",
        "codes.py",
        "if isinstance(value, bool) or not isinstance(value, int):",
        "if not isinstance(value, int):",
    ),
    (
        "a code's zero member taken for a member",
        "codes.py",
        "defined = [value for value in enum.values if value.number != 0]",
        "defined = list(enum.values)",
    ),
    (
        "an absent type read as INGESTION (dict form)",
        "serialization.py",
        'type=d.get("type", ""),',
        'type=d.get("type", "INGESTION"),',
    ),
    (
        "an unset record format read as contextual_record (proto form)",
        "proto_bridge.py",
        "output_format=msg.output_format,",
        'output_format=msg.output_format or "contextual_record",',
    ),
    (
        "an absent record format read as contextual_record (dict form)",
        "serialization.py",
        'output_format=d.get("output_format", ""),',
        'output_format=d.get("output_format", "contextual_record"),',
    ),
    (
        "an absent read capability granted (dict form)",
        "serialization.py",
        'read=d.get("read", False),',
        'read=d.get("read", True),',
    ),
    (
        "an unset data type read as string (proto form)",
        "proto_bridge.py",
        "data_type=msg.data_type,",
        'data_type=msg.data_type or "string",',
    ),
    (
        "an absent data type read as string (dict form)",
        "serialization.py",
        'data_type=d.get("data_type", ""),',
        'data_type=d.get("data_type", "string"),',
    ),
)


def _broken_copy(scratch: Path, package: str, file: str, now: str, before: str) -> ModuleType:
    """A copy of the three link files in ``scratch`` as the package ``package``, with ``now``
    put back to ``before`` in ``file``: the converters read through the copy's own codes."""
    folder = scratch / package
    folder.mkdir()
    (folder / "__init__.py").write_text("", encoding="utf-8")
    for name in ("codes.py", "proto_bridge.py", "serialization.py"):
        text = (LINK / name).read_text(encoding="utf-8")
        text = text.replace("forge_core.link.codes", f"{package}.codes")
        if name == file:
            assert text.count(now) == 1, f"{name} no longer holds {now!r}: update BROKEN"
            text = text.replace(now, before)
        (folder / name).write_text(text, encoding="utf-8")
    return folder


def test_a_reader_with_a_default_put_back_is_caught(tmp_path: Path) -> None:
    """Each default FB-428 removed, put back in a copy of the real code made in a scratch folder
    (never in the tree): the check finds the break. And the model with its default put back."""
    sys.path.insert(0, str(tmp_path))
    try:
        for n, (what, file, now, before) in enumerate(BROKEN):
            package = f"fb428_broken_{n}"
            _broken_copy(tmp_path, package, file, now, before)
            bridge = importlib.import_module(f"{package}.proto_bridge")
            forms = importlib.import_module(f"{package}.serialization")
            found, _ = violations(converters(bridge, forms))
            found += absent_violations(bridge, forms)
            assert found, f"the check did not catch {what}"
        model = tmp_path / "fb428_broken_model"
        model.mkdir()
        (model / "__init__.py").write_text("", encoding="utf-8")
        text = (MODELS / "contextual_record.py").read_text(encoding="utf-8")
        assert text.count("    quality: QualityCode\n") == 1
        text = text.replace(
            "    quality: QualityCode\n", "    quality: QualityCode = QualityCode.GOOD\n"
        )
        (model / "contextual_record.py").write_text(text, encoding="utf-8")
        broken = importlib.import_module("fb428_broken_model.contextual_record")
        assert model_violations(broken.RecordValue), "the check did not catch the model's default"
    finally:
        sys.path.remove(str(tmp_path))
        for name in [name for name in sys.modules if name.startswith("fb428_broken_")]:
            del sys.modules[name]
