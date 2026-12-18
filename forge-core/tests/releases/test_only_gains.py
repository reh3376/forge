"""Law 4: within a major the proto only gains (D-15 Q-2, T-2; A-24 C-3; FB-164 design §5 and §6).

**Where it is proved.** A release is an addition to the one before it as a property of making it:
:func:`forge_core.release_authoring.not_an_addition` is the one function that says what is not,
the proto and the lists together, run here over every two releases of the contract next to each
other and by the governance gate. The reader a hub and a module hold releases by makes no part
of this check (``forge_core.releases``); it holds a release to the bytes this check saw.

**The real releases.** Every release folder of the contract is compiled from its frozen proto
files with the locked ``grpc_tools.protoc`` and held to the one before it of its major; the
working tree's proto is held to the newest release the same way (it is that release, byte for
hash: ``test_working_tree.py``).

**The check catches every kind of change.** :data:`CHANGES` is every kind of change to an
existing element the rule names (a file, message, field, oneof, enum, enum value, service and
method, and each attribute of a field and a method), each applied to a copy of the tree's
proto, and every kind of addition. The oracle is the label each change carries, written by
hand from what the change does to the wire, sharing no code with the check: a change is refused
(the check names at least one loss) exactly when it is labelled breaking. The five changes the
first wording of the rule missed (``attack-release/additions.py``, ``wire.py``: an optional
dropped twice, a field out of a oneof, an enum field retyped to another enum, two fields into a
new oneof) are among them. ``test_the_bound`` checks that every attribute the rule names is
changed by some case and every element kind is removed by some case.

**The lists and the document** (each wire list keeps every value with its meaning, every coded
field and proto file stays): the cases below, through the same function.

Skill: ``.claude/skills/verify-contract-release``.
"""

from __future__ import annotations

import itertools
import re
import shutil
from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest
from tests.contract_releases import (
    FIRST_RELEASE,
    approved_copy,
    derived_release,
    write_document,
)

from forge_core import c14n, contract, releases

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

gains = pytest.importorskip(
    "forge_core.release_authoring", reason="the check compiles with grpcio-tools (dev extra)"
)
pytest.importorskip("grpc_tools", reason="grpcio-tools is in the dev extra; it compiles the proto")

ADAPTER, SERVICE = "adapter.proto", "adapter_service.proto"
RECORD, ENUMS = "contextual_record.proto", "enums.proto"


@dataclass(frozen=True)
class Change:
    """One edit to a copy of the proto, and whether it breaks the rule (the oracle)."""

    name: str
    breaking: bool
    file: str
    old: str
    new: str
    #: a renamed type is renamed wherever it is named, so the copy still compiles
    everywhere: bool = False


def _swap(
    name: str, file: str, old: str, new: str, *, breaking: bool = True, everywhere: bool = False
) -> Change:
    return Change(name, breaking, file, old, new, everywhere)


#: Every kind of change to an existing element, and every kind of addition.
CHANGES: tuple[Change, ...] = (
    # -- a field: removed, renumbered, renamed, each attribute
    _swap("field removed", ADAPTER, "  bool discover = 5;\n", ""),
    _swap("field renumbered", ADAPTER, "bool discover = 5;", "bool discover = 15;"),
    _swap("field renamed", ADAPTER, "bool discover = 5;", "bool discovers = 5;"),
    _swap("field retyped (scalar)", ADAPTER, "bool discover = 5;", "int32 discover = 5;"),
    _swap(
        "field retyped (enum to another enum)",
        RECORD,
        "QualityCode quality = 11;",
        "AdapterState quality = 11;",
    ),
    _swap(
        "field retyped (message to another message)",
        ADAPTER,
        "AdapterCapabilities capabilities = 7;",
        "DataContract capabilities = 7;",
    ),
    _swap("field made repeated", ADAPTER, "string name = 2;", "repeated string name = 2;"),
    _swap(
        "field made singular",
        ADAPTER,
        "repeated string auth_methods = 11;",
        "string auth_methods = 11;",
    ),
    _swap(
        "optional dropped (record)",
        RECORD,
        "optional double source_offset_seconds = 7;",
        "double source_offset_seconds = 7;",
    ),
    _swap(
        "optional dropped (spoke time)",
        ADAPTER,
        "optional double offset_seconds = 2;",
        "double offset_seconds = 2;",
    ),
    _swap("optional added", ADAPTER, "bool discover = 5;", "optional bool discover = 5;"),
    _swap(
        "field out of its oneof",
        RECORD,
        "    string   json_value    = 5;  // JSON-encoded dicts, lists, nested objects\n"
        "    int64    integer_value = 6;  // exact integer (no float precision loss)\n"
        "  }\n",
        "    int64    integer_value = 6;  // exact integer (no float precision loss)\n"
        "  }\n"
        "  string json_value = 5;  // moved out of the oneof, as attack-release's v3\n",
    ),
    _swap(
        "fields into a new oneof",
        RECORD,
        "  string engineering_units = 10;",
        "  oneof meta { string engineering_units = 10; }",
    ),
    _swap(
        "field given a JSON name",
        ADAPTER,
        "bool discover = 5;",
        'bool discover = 5 [json_name = "found"];',
    ),
    _swap(
        "field given an option",
        ADAPTER,
        "bool discover = 5;",
        "bool discover = 5 [deprecated = true];",
    ),
    # -- a oneof
    _swap("oneof renamed", RECORD, "oneof typed_value {", "oneof value_typed {"),
    # -- a message
    _swap("message renamed", ADAPTER, "AdapterCapabilities", "Capabilities", everywhere=True),
    _swap(
        "message given an option",
        ADAPTER,
        "message AdapterCapabilities {",
        "message AdapterCapabilities {\n  option deprecated = true;",
    ),
    # -- an enum and its values
    _swap("enum renamed", ENUMS, "QualityCode", "Quality", everywhere=True),
    _swap("enum value removed", ENUMS, "  QUALITY_CODE_NOT_AVAILABLE = 4;\n", ""),
    _swap("enum value renumbered", ENUMS, "QUALITY_CODE_BAD = 3;", "QUALITY_CODE_BAD = 7;"),
    _swap("enum value renamed", ENUMS, "QUALITY_CODE_BAD = 3;", "QUALITY_CODE_POOR = 3;"),
    _swap(
        "enum value given an option",
        ENUMS,
        "QUALITY_CODE_BAD = 3;",
        "QUALITY_CODE_BAD = 3 [deprecated = true];",
    ),
    _swap(
        "enum given an option",
        ENUMS,
        "enum QualityCode {",
        "enum QualityCode {\n  option deprecated = true;",
    ),
    # -- a service and its methods
    _swap(
        "method removed",
        SERVICE,
        "  rpc Discover(DiscoverRequest) returns (DiscoverResponse);\n",
        "",
    ),
    _swap(
        "method's input changed",
        SERVICE,
        "rpc Start(StartRequest) returns (StartResponse);",
        "rpc Start(StopRequest) returns (StartResponse);",
    ),
    _swap(
        "method's output changed",
        SERVICE,
        "rpc Start(StartRequest) returns (StartResponse);",
        "rpc Start(StartRequest) returns (StopResponse);",
    ),
    _swap(
        "method made client-streaming",
        SERVICE,
        "rpc Start(StartRequest) returns (StartResponse);",
        "rpc Start(stream StartRequest) returns (StartResponse);",
    ),
    _swap(
        "method made server-streaming",
        SERVICE,
        "rpc Start(StartRequest) returns (StartResponse);",
        "rpc Start(StartRequest) returns (stream StartResponse);",
    ),
    _swap(
        "method given an option",
        SERVICE,
        "rpc Start(StartRequest) returns (StartResponse);",
        "rpc Start(StartRequest) returns (StartResponse) { option deprecated = true; }",
    ),
    _swap("service renamed", SERVICE, "service AdapterService {", "service Adapters {"),
    _swap(
        "service given an option",
        SERVICE,
        "service AdapterService {",
        "service AdapterService {\n  option deprecated = true;",
    ),
    # -- a file
    _swap(
        "file's option changed",
        ENUMS,
        'option go_package = "github.com/reh3376/forge/proto/v1";',
        'option go_package = "github.com/reh3376/forge/proto/v1x";',
    ),
    _swap(
        "file's package changed",
        ENUMS,
        "forge.v1",
        "forge.v1x",
        everywhere=True,  # the other files name its types by package: they move with it
    ),
    # -- additions: none of these is refused
    _swap(
        "a field added",
        SERVICE,
        "  string reaction = 7;",
        "  string reaction = 7;\n  string reason = 21;",
        breaking=False,
    ),
    _swap(
        "an optional field added",
        ADAPTER,
        "  bool discover = 5;\n",
        "  bool discover = 5;\n  optional bool forget = 6;\n",
        breaking=False,
    ),
    _swap(
        "a field added to a oneof that exists",
        RECORD,
        "    int64    integer_value = 6;",
        "    int64    integer_value = 6;\n    float    single_value = 7;",
        breaking=False,
    ),
    _swap(
        "a new oneof of new fields",
        ADAPTER,
        "  bool discover = 5;\n",
        "  bool discover = 5;\n  oneof extra { string a = 6; string b = 7; }\n",
        breaking=False,
    ),
    _swap(
        "a message added",
        ADAPTER,
        "message AdapterCapabilities {",
        "message Extra {\n  string a = 1;\n}\n\nmessage AdapterCapabilities {",
        breaking=False,
    ),
    _swap(
        "an enum value added",
        ENUMS,
        "  QUALITY_CODE_NOT_AVAILABLE = 4;\n",
        "  QUALITY_CODE_NOT_AVAILABLE = 4;\n  QUALITY_CODE_STALE = 5;\n",
        breaking=False,
    ),
    _swap(
        "an enum added",
        ENUMS,
        "enum QualityCode {",
        "enum Extra {\n  EXTRA_UNSPECIFIED = 0;\n}\n\nenum QualityCode {",
        breaking=False,
    ),
    _swap(
        "a method added",
        SERVICE,
        "  rpc Discover(DiscoverRequest) returns (DiscoverResponse);\n",
        "  rpc Discover(DiscoverRequest) returns (DiscoverResponse);\n"
        "  rpc Again(DiscoverRequest) returns (DiscoverResponse);\n",
        breaking=False,
    ),
    _swap(
        "a service added",
        SERVICE,
        "service AdapterService {",
        "service Extra {\n  rpc Ask(StartRequest) returns (StartResponse);\n}\n\n"
        "service AdapterService {",
        breaking=False,
    ),
    _swap(
        "a comment changed",
        ADAPTER,
        '// unique identifier, e.g. "forge-wms"',
        "// the module's id",
        breaking=False,
    ),
)


def _tree_copy(tmp_path: Path) -> Path:
    root = tmp_path / "proto"
    shutil.copytree(contract.PROTO_ROOT / "forge", root / "forge")
    return root


@pytest.fixture(scope="module")
def base(tmp_path_factory: pytest.TempPathFactory):
    return gains.compile_release(_tree_copy(tmp_path_factory.mktemp("base")))


@pytest.mark.parametrize("change", CHANGES, ids=[c.name for c in CHANGES])
def test_every_kind_of_change_is_refused_and_every_addition_passes(
    change: Change, base, tmp_path: Path
) -> None:
    root = _tree_copy(tmp_path)
    path = root / "forge" / "v1" / change.file
    text = path.read_text(encoding="utf-8")
    if change.everywhere:
        assert change.old in text, f"{change.name}: {change.old!r} is not in {change.file}"
        for other in (root / "forge" / "v1").glob("*.proto"):
            other.write_text(other.read_text("utf-8").replace(change.old, change.new), "utf-8")
    else:
        assert text.count(change.old) == 1, f"{change.name}: the anchor is not once in {path.name}"
        path.write_text(text.replace(change.old, change.new), encoding="utf-8")
    found = gains.losses(base, gains.compile_release(root))
    assert bool(found) is change.breaking, (change.name, found)


def test_the_bound() -> None:
    """Every attribute of a field the rule names is changed by some breaking case, and every
    element kind is removed or renamed by one; there are additions of every element kind."""
    names = " ".join(c.name for c in CHANGES if c.breaking)
    for attribute in ("removed", "renumbered", "renamed", "retyped", "repeated", "singular"):
        assert attribute in names, attribute
    for needed in ("optional", "oneof", "JSON name", "option", "input", "output", "streaming"):
        assert needed in names, needed
    for element in ("field", "oneof", "message", "enum", "enum value", "method", "service", "file"):
        assert any(c.name.startswith(element) for c in CHANGES if c.breaking), element
    additions = [c for c in CHANGES if not c.breaking]
    for element in ("field", "message", "enum value", "enum", "method", "service", "oneof"):
        assert any(element in c.name for c in additions), element
    assert len(CHANGES) == 44 and len(additions) == 10


def test_each_release_only_gains_over_the_one_before_it(tmp_path: Path) -> None:
    """The contract's own releases, compiled from their frozen copies, in semver order."""
    folders = sorted(
        (p for p in contract.RELEASES_DIR.iterdir() if releases.semver(p.name) is not None),
        key=lambda p: releases.semver(p.name),  # type: ignore[arg-type,return-value]
    )
    assert folders, "the contract has no release"
    for older, newer in itertools.pairwise(folders):
        if releases.semver(older.name)[0] == releases.semver(newer.name)[0]:  # type: ignore[index]
            assert gains.not_an_addition(older, newer) == [], f"{newer.name} after {older.name}"
    assert gains.authoring_problems(contract.RELEASES_DIR) == []
    newest = gains.compile_release(folders[-1] / releases.PROTO_FOLDER)
    working = gains.compile_release(contract.PROTO_ROOT)
    assert gains.losses(newest, working) == [], f"the working tree after {folders[-1].name}"


def test_the_five_changes_the_first_wording_missed_are_cases() -> None:
    missed = {
        "optional dropped (record)",
        "optional dropped (spoke time)",
        "field out of its oneof",
        "field retyped (enum to another enum)",
        "fields into a new oneof",
    }
    assert missed <= {c.name for c in CHANGES if c.breaking}


# -- the lists and the document: the same one function -----------------------------------------


def _list_change(name: str, edit: Callable[[dict], None]) -> Callable[[Path, dict], None]:
    """A change to the frozen list ``name`` of a derived release, hashed again and approved,
    with the release naming its new spec hash."""
    from forge_core.fxts.shared.runner import add_spec_hash, approve_spec_hash

    def change(folder: Path, document: dict) -> None:
        path = folder / releases.LISTS_FOLDER / f"{name}{releases.LIST_SUFFIX}"
        value = c14n.read_path(path).value
        edit(value)
        value.pop("integrity")
        add_spec_hash(value, changed_by="test")
        approve_spec_hash(value, approved_by="test-owner")
        write_document(path, value)
        for item in document["files"]["lists"]:
            if item["list"] == name:
                item["spec_hash"] = c14n.read_path(path).spec_hash

    return change


def _drop_value(value: dict) -> None:
    value["entries"] = [e for e in value["entries"] if e["id"] != "release-not-held"]


def _register_instead(value: dict) -> None:
    for entry in value["entries"]:
        if entry["id"] == "kind-differs":
            entry["reaction"] = "register"


def _add_value(value: dict) -> None:
    value["entries"].insert(
        -1, {"id": "new-cause", "description": "A new cause.", "reaction": "stop"}
    )


def _reword(value: dict) -> None:
    value["entries"][0]["description"] += " Reworded."


@pytest.mark.parametrize(
    ("edit", "found"),
    [
        (_drop_value, "drops the value admission-refusals:release-not-held"),
        (_register_instead, "changes the meaning of admission-refusals:kind-differs"),
        (_add_value, None),
        (_reword, None),
    ],
    ids=["a value dropped", "a reaction changed", "a value added", "a description reworded"],
)
def test_a_list_that_loses_a_value_or_its_meaning_is_not_an_addition(
    edit: Callable[[dict], None], found: str | None, tmp_path: Path
) -> None:
    approved_copy(tmp_path, FIRST_RELEASE)
    derived_release(
        tmp_path, "1.1.0", base=FIRST_RELEASE, change=_list_change("admission-refusals", edit)
    )
    problems = gains.not_an_addition(tmp_path / "1.0.0", tmp_path / "1.1.0")
    assert (problems == []) is (found is None), problems
    assert found is None or any(found in problem for problem in problems), problems
    # the gate runs the same function over the folder
    assert gains.authoring_problems(tmp_path) == [f"{problem}" for problem in problems]
    # the reader makes no addition check: both releases are held to their bytes
    assert [r.name for r in releases.hold(tmp_path).held] == ["1.0.0", "1.1.0"]


def _uncarried(folder: Path, document: dict) -> None:
    document["carries"] = document["carries"][1:]


def _another_member(folder: Path, document: dict) -> None:
    for item in document["carries"]:
        if item["field"] == "forge.v1.RegisterResponse.reaction":
            item["member"] = "description"


def _unnamed(folder: Path, document: dict) -> None:
    dropped = next(i for i in document["files"]["proto"] if i["path"].endswith("_service.proto"))
    document["files"]["proto"].remove(dropped)
    (folder / releases.PROTO_FOLDER / dropped["path"]).unlink()


def _proto_loses_a_field(folder: Path, document: dict) -> None:
    path = folder / releases.PROTO_FOLDER / "forge" / "v1" / "adapter.proto"
    text = path.read_text("utf-8").replace("  bool discover = 5;\n", "")
    path.write_text(text, encoding="utf-8")
    for item in document["files"]["proto"]:
        if item["path"] == "forge/v1/adapter.proto":
            item["hash"] = releases.proto_hash(item["path"], text.encode("utf-8"))


@pytest.mark.parametrize(
    ("change", "found"),
    [
        (_uncarried, "no longer carries forge.v1.RegisterRequest.kind"),
        (_another_member, "no longer carries forge.v1.RegisterResponse.reaction"),
        (_unnamed, "drops the proto file forge/v1/adapter_service.proto"),
        (_proto_loses_a_field, "field .forge.v1.AdapterCapabilities.discover (5): removed"),
    ],
    ids=["a field no longer carried", "another member", "a proto file dropped", "a field lost"],
)
def test_a_release_that_drops_what_the_one_before_held_is_not_an_addition(
    change: Callable[[Path, dict], None], found: str, tmp_path: Path
) -> None:
    approved_copy(tmp_path, FIRST_RELEASE)
    derived_release(tmp_path, "1.1.0", base=FIRST_RELEASE, change=change)
    problems = gains.not_an_addition(tmp_path / "1.0.0", tmp_path / "1.1.0")
    assert any(found in problem for problem in problems), problems


def test_a_new_major_is_not_held_to_the_one_before(tmp_path: Path) -> None:
    """A breaking change is a new package served beside the old (Q-2): 2.0.0 is not compared
    with 1.0.0. Here the reader refuses it for its package, which says forge.v1."""
    approved_copy(tmp_path, FIRST_RELEASE)
    derived_release(tmp_path, "2.0.0", base=FIRST_RELEASE, change=_uncarried)
    holding = releases.hold(tmp_path)
    (fault,) = holding.not_held
    assert fault.fault is releases.Fault.MAJOR_NOT_PACKAGE
    assert re.search("major 2", fault.message)
    assert not [p for p in gains.authoring_problems(tmp_path) if "2.0.0 after" in p]


# -- what a release says it carries ----------------------------------------------------------


@pytest.mark.parametrize(
    ("field", "found"),
    [
        ("forge.v1.RegisterRequest.instance", "has no such field"),
        ("forge.v1.Nothing.kind", "no message"),
        ("forge.v1.RegisterRequest.releases", "not a string field"),
        ("forge.v1.AdapterCapabilities.write", "not a string field"),
    ],
)
def test_a_carried_field_that_is_not_a_string_field_of_the_proto_is_found(
    field: str, found: str, tmp_path: Path
) -> None:
    approved_copy(tmp_path, FIRST_RELEASE)

    def change(folder: Path, document: dict) -> None:
        document["carries"][0]["field"] = field

    derived_release(tmp_path, "1.1.0", base=FIRST_RELEASE, change=change)
    problems = gains.carried_field_problems(tmp_path / "1.1.0")
    assert any(found in problem for problem in problems), problems
    assert gains.carried_field_problems(tmp_path / "1.0.0") == []


def test_a_list_no_field_carries_is_found(tmp_path: Path) -> None:
    approved_copy(tmp_path, FIRST_RELEASE)

    def change(folder: Path, document: dict) -> None:
        document["carries"] = [c for c in document["carries"] if c["list"] != "time-doubts"]

    derived_release(tmp_path, "1.1.0", base=FIRST_RELEASE, change=change)
    assert gains.carried_field_problems(tmp_path / "1.1.0") == [
        "1.1.0: names the list time-doubts, which no field carries"
    ]


def test_where_the_compiler_is_missing_the_checks_say_so(monkeypatch: pytest.MonkeyPatch) -> None:
    """Never a pass where the compiler is not installed: the gate reports the check as not run
    (``forge-hub/tests/cli/test_contract_release.py`` shows the gate's line)."""
    import importlib.util

    real = importlib.util.find_spec
    monkeypatch.setattr(
        importlib.util, "find_spec", lambda name, *a: None if name == "grpc_tools" else real(name)
    )
    assert "not installed" in str(gains.compiler_missing())
    with pytest.raises(gains.CompilerMissingError):
        gains.authoring_problems(contract.RELEASES_DIR)


# -- a file is the release's by where it lies, never by the package it says (finding 5) -----------

#: A file of the release's folder whose first ``package`` line is in a comment: a text reading
#: took it for ``forge.v1``; the compiler reads ``forgex.v1``.
DECOY = (
    'syntax = "proto3";\n\n/*\npackage forge.v1;\n*/\npackage forgex .v1;\n\n'
    "message Payload {\n  string note = 1;\n}\n"
)


def _rehash(folder: Path, document: dict) -> None:
    for item in document["files"]["proto"]:
        data = (folder / releases.PROTO_FOLDER / item["path"]).read_bytes()
        item["hash"] = releases.proto_hash(item["path"], data)


def _with_decoy(folder: Path, document: dict) -> None:
    (folder / releases.PROTO_FOLDER / "forge/v1/extra.proto").write_text(DECOY, "utf-8")
    service = folder / releases.PROTO_FOLDER / "forge/v1/adapter_service.proto"
    text = service.read_text("utf-8")
    text = text.replace(
        'import "forge/v1/adapter.proto";',
        'import "forge/v1/adapter.proto";\nimport "forge/v1/extra.proto";',
        1,
    )
    text = text.replace(
        "string kind = 4;", "string kind = 4;\n  forgex.v1.Payload payload = 99;", 1
    )
    service.write_text(text, "utf-8")
    document["files"]["proto"].append({"path": "forge/v1/extra.proto", "hash": ""})
    _rehash(folder, document)


def _decoy_retyped(folder: Path, document: dict) -> None:
    path = folder / releases.PROTO_FOLDER / "forge/v1/extra.proto"
    path.write_text(DECOY.replace("string note = 1;", "int64 note = 1;"), "utf-8")
    _rehash(folder, document)


def test_a_file_of_another_package_is_compared_and_is_a_problem(tmp_path: Path) -> None:
    """The review's decoy: a field of a file whose package is not the release's changed its type
    between 1.1.0 and 1.2.0, and a text reading of the package hid it. Every file compiled from
    the release's folder is compared; a file of another package is itself a problem."""
    approved_copy(tmp_path, FIRST_RELEASE)
    derived_release(tmp_path, "1.1.0", base=FIRST_RELEASE, change=_with_decoy)
    derived_release(tmp_path, "1.2.0", base="1.1.0", change=_decoy_retyped)
    lost = gains.not_an_addition(tmp_path / "1.1.0", tmp_path / "1.2.0")
    assert any("forgex.v1.Payload.note" in line and "type changed" in line for line in lost), lost
    found = gains.authoring_problems(tmp_path)
    for name in ("1.1.0", "1.2.0"):
        assert (
            f"{name}: forge/v1/extra.proto is of the package 'forgex.v1'; the release is forge.v1"
            in found
        ), found
    assert gains.package_problems(tmp_path / "1.0.0") == []
