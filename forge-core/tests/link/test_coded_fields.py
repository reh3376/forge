"""Every coded field of the contract has a rule, and every enum has the same members in every
release (FB-428 part 1; the design record's §3.5).

``forge_core.link.coded_fields.FIELDS`` places every field of every message of ``forge.v1``
whose type is a string or an enum, and every map field: held to the release's enum, held to a
list the release carries, held to the module's spec at admission, a set compiled from a signed
record, an identifier, a time or number in text form, free text, or not yet placed with its
backlog item; a map says what its keys are. Here:

* the generated descriptors (which equal the newest release's proto, ``test_working_tree.py``)
  are walked, and a field with no entry, or an entry for no field, fails by name;
* every enum field is held to the release's enum and nothing else is; the fields the newest
  release carries are exactly those held to a list it carries, by that list; a field not yet
  placed names an open backlog item;
* each release's frozen proto files are read as text (no compiler at test time) and an enum
  whose members differ from the generated descriptors' fails by name: the converters read one
  set of members for every release, so a release that adds a member needs enum values read by
  release first (FB-428).
"""

from __future__ import annotations

import importlib
import pkgutil
import re
import shutil
from typing import TYPE_CHECKING

from google.protobuf.descriptor import FieldDescriptor
from tests.contract_releases import TREE_RELEASES, releases_for_tests
from tests.samples import REPO_ROOT

from forge_core.proto_gen.forge import v1 as generated_package

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from google.protobuf.descriptor import Descriptor, EnumDescriptor

#: Every generated module of the package, found and not named: a new proto file's fields are
#: walked the day it is compiled (the gate-2 review: a fixed list of four would not see one).
GENERATED = tuple(
    importlib.import_module(f"{generated_package.__name__}.{found.name}")
    for found in pkgutil.iter_modules(generated_package.__path__)
    if found.name.endswith("_pb2")
)
PROTO = REPO_ROOT / "forge-core/contract/proto/forge/v1"
RELEASES = REPO_ROOT / "forge-core/contract/releases"
BACKLOG = REPO_ROOT / "BACKLOG.md"


def _messages(message: Descriptor) -> Iterator[Descriptor]:
    if message.GetOptions().map_entry:
        return
    yield message
    for nested in message.nested_types:
        yield from _messages(nested)


def messages() -> list[Descriptor]:
    return [
        found
        for module in GENERATED
        for message in module.DESCRIPTOR.message_types_by_name.values()
        for found in _messages(message)
    ]


def _is_map(field: FieldDescriptor) -> bool:
    return field.message_type is not None and field.message_type.GetOptions().map_entry


def coded_fields() -> dict[str, str]:
    """Every string, enum and map field of ``forge.v1``, by its full name: its kind."""
    found = {}
    for message in messages():
        assert message.full_name.startswith("forge.v1."), message.full_name
        for field in message.fields:
            if _is_map(field):
                found[field.full_name] = "map"
            elif field.type == FieldDescriptor.TYPE_ENUM:
                found[field.full_name] = "enum"
            elif field.type == FieldDescriptor.TYPE_STRING:
                found[field.full_name] = "string"
    return found


def test_every_coded_field_has_a_rule_and_every_rule_a_field() -> None:
    from forge_core.link.coded_fields import FIELDS

    fields = coded_fields()
    missing = sorted(set(fields) - set(FIELDS))
    stray = sorted(set(FIELDS) - set(fields))
    assert not missing, "no rule for: " + ", ".join(missing) + " (place each in coded_fields)"
    assert not stray, "a rule for no field: " + ", ".join(stray)
    assert len(fields) == 101  # the newest release's string, enum and map fields


def test_every_proto_file_of_the_contract_is_walked() -> None:
    """A proto file with no generated module, or a generated module of another package, would
    leave fields the walk never sees."""
    walked = {module.DESCRIPTOR.name for module in GENERATED}
    assert walked == {f"forge/v1/{path.name}" for path in PROTO.glob("*.proto")}
    assert {module.DESCRIPTOR.package for module in GENERATED} == {"forge.v1"}


def test_every_field_held_to_an_enum_is_read_by_its_code() -> None:
    """A field the table says is held to the release's enum is one the readers refuse through
    ``forge_core.link.codes`` (a new enum field placed in the table with no code would keep the
    converter's raw read; found by the gate-2 review), and each code names its field's own enum."""
    from forge_core.link.coded_fields import FIELDS, Rule
    from forge_core.link.codes import CODES

    held = {name for name, placement in FIELDS.items() if placement.rule is Rule.RELEASE_ENUM}
    assert held == {code.field for code in CODES}
    enum_of = {
        f"{message.full_name}.{field.name}": field.enum_type.full_name
        for message in messages()
        for field in message.fields
        if field.enum_type is not None
    }
    assert {code.field: code.enum for code in CODES} == enum_of


def test_each_rule_is_said_whole() -> None:
    from forge_core.link.coded_fields import FIELDS, Rule

    fields = coded_fields()
    open_items = set(re.findall(r"^\| (FB-\d+) \|", BACKLOG.read_text(encoding="utf-8"), re.M))
    for name, placement in FIELDS.items():
        kind = fields[name]
        assert (placement.rule is Rule.RELEASE_ENUM) == (kind == "enum"), name
        assert (placement.keys is not None) == (kind == "map"), name
        assert placement.where.strip(), f"{name}: say where its rule lives"
        if placement.rule is Rule.NOT_PLACED:
            item = re.fullmatch(r"FB-\d+", placement.where)
            assert item and placement.where in open_items, f"{name}: name its open backlog item"
        if placement.rule is Rule.SIGNED_SET:
            assert "FB-532" in placement.where, f"{name}: a compiled set is FB-532's until carried"


def test_the_fields_a_release_carries_are_held_to_its_lists() -> None:
    from forge_core.link.coded_fields import FIELDS, Rule

    newest = releases_for_tests().hold().held[-1]
    carried = {field: f"{wire_list}.{member}" for field, wire_list, member in newest.carries}
    held = {name: p.where for name, p in FIELDS.items() if p.rule is Rule.RELEASE_LIST}
    assert held == carried


def test_the_codes_the_owner_placed_later_stay_unplaced_until_their_items() -> None:
    """FB-428 Q-2: a module's own codes are its spec's (FB-530); the data type is FB-531's; the
    auth methods FB-533's; a key of ``extra`` that names a field is lifted into it (FB-530)."""
    from forge_core.link.coded_fields import FIELDS, Rule

    for name, item in (
        ("forge.v1.RecordValue.data_type", "FB-531"),
        ("forge.v1.TagDescriptor.data_type", "FB-531"),
        ("forge.v1.RecordContext.event_type", "FB-530"),
        ("forge.v1.RecordContext.operating_mode", "FB-530"),
        ("forge.v1.AdapterManifest.auth_methods", "FB-533"),
    ):
        assert (FIELDS[name].rule, FIELDS[name].where) == (Rule.NOT_PLACED, item), name
    extra = FIELDS["forge.v1.RecordContext.extra"].keys
    assert extra is not None and "FB-530" in extra


# --------------------------------------------------------------------------------------------
# Every enum has the same members in every release
# --------------------------------------------------------------------------------------------

_COMMENT = re.compile(r"//[^\n]*|/\*.*?\*/", re.S)
_ENUM = re.compile(r"\benum\s+(\w+)\s*\{([^}]*)\}")
_MEMBER = re.compile(r"(\w+)\s*=\s*(-?\d+)\s*[;\[]")
_PACKAGE = re.compile(r"^\s*package\s+([\w.]+)\s*;", re.M)


def release_enums(folder: Path) -> dict[str, dict[str, int]]:
    """The enums of one release's frozen proto files, read as text: full name -> members."""
    found: dict[str, dict[str, int]] = {}
    for path in sorted((folder / "proto").rglob("*.proto")):
        text = _COMMENT.sub("", path.read_text(encoding="utf-8"))
        package = _PACKAGE.search(text)
        assert package is not None, path
        for name, body in _ENUM.findall(text):
            found[f"{package.group(1)}.{name}"] = {
                member: int(number) for member, number in _MEMBER.findall(body)
            }
    return found


def _enums(message: Descriptor) -> Iterator[EnumDescriptor]:
    yield from message.enum_types
    for nested in message.nested_types:
        yield from _enums(nested)


def generated_enums() -> dict[str, dict[str, int]]:
    enums = [
        enum
        for module in GENERATED
        for enum in (
            *module.DESCRIPTOR.enum_types_by_name.values(),
            *(
                nested
                for message in module.DESCRIPTOR.message_types_by_name.values()
                for nested in _enums(message)
            ),
        )
    ]
    return {enum.full_name: {v.name: v.number for v in enum.values} for enum in enums}


def members_differ(releases: Path) -> list[str]:
    """Each enum of each release under ``releases`` whose members are not the generated ones."""
    generated = generated_enums()
    found = []
    for folder in sorted(path for path in releases.iterdir() if (path / "release.json").is_file()):
        frozen = release_enums(folder)
        for name in sorted(set(frozen) | set(generated)):
            if frozen.get(name) != generated.get(name):
                found.append(
                    f"release {folder.name}: {name} differs from the generated enum; a release "
                    "adds a member: build enum values by release (FB-428)"
                )
    return found


def test_every_release_holds_the_generated_enums() -> None:
    """Every release in the tree (two since FB-428: 1.1.0's proto files are 1.0.0's), each with
    the generated enums' members."""
    found = sorted(path.name for path in RELEASES.iterdir() if (path / "release.json").is_file())
    assert found == list(TREE_RELEASES) == ["1.0.0", "1.1.0"]
    for name in TREE_RELEASES:
        assert len(release_enums(RELEASES / name)) == len(generated_enums()) == 14
    assert members_differ(RELEASES) == []


def test_a_release_that_adds_a_member_is_caught(tmp_path: Path) -> None:
    """A copy of the newest release made in a scratch folder, with a quality its enum gains:
    named."""
    copy = tmp_path / "1.2.0"
    shutil.copytree(RELEASES / TREE_RELEASES[-1], copy)
    enums = copy / "proto/forge/v1/enums.proto"
    text = enums.read_text(encoding="utf-8")
    anchor = "  QUALITY_CODE_NOT_AVAILABLE = 4;\n"
    assert text.count(anchor) == 1
    enums.write_text(text.replace(anchor, anchor + "  QUALITY_CODE_SUBSTITUTED = 5;\n"))
    assert members_differ(tmp_path) == [
        "release 1.2.0: forge.v1.QualityCode differs from the generated enum; a release adds a "
        "member: build enum values by release (FB-428)"
    ]
