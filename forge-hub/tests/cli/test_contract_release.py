"""``forge governance contract-release``: a release cut from the working tree (FB-164 design §1).

It reads what the release folder holds, compares it with what the working tree makes and writes
the difference, so a second run changes nothing; it leaves the release awaiting review; after the
owner approves a list it names it refreshes that list's frozen copy; an approved release is never
changed. The owner's approval of a release is refused while a copy it names would keep it from
being held.
"""

from __future__ import annotations

import re
import shutil
from typing import TYPE_CHECKING

import pytest
from tests.contract_releases import (
    FIRST_RELEASE,
    approve_in_place,
    approved_copy,
    derived_release,
    write_document,
)
from typer.testing import CliRunner

from forge_core import c14n, contract, releases
from forge_hub.cli import governance
from forge_hub.cli.main import app

if TYPE_CHECKING:
    from pathlib import Path

CARRIES = [
    ("forge.v1.RegisterRequest.kind", "participant-kinds", "id"),
    ("forge.v1.RegisterResponse.cause", "admission-refusals", "id"),
]


@pytest.fixture
def tree(tmp_path: Path) -> tuple[Path, Path]:
    """A copy of the contract's proto and lists, and an empty releases folder."""
    root = tmp_path / "contract"
    shutil.copytree(contract.PROTO_ROOT, root / "proto")
    shutil.copytree(contract.LISTS_DIR, root / "lists")
    where = tmp_path / "releases"
    where.mkdir()
    return root, where


def _cut(tree: tuple[Path, Path], **options) -> list[str]:
    root, where = tree
    return governance.cut_release(
        "1.0.0",
        description=options.pop("description", "A release for a test."),
        carries=options.pop("carries", CARRIES),
        by="test",
        reason="a test",
        releases_dir=where,
        contract_root=root,
        **options,
    )


def test_a_cut_names_every_proto_file_and_every_carried_list(tree) -> None:
    _cut(tree)
    _, where = tree
    document = c14n.read_path(where / "1.0.0" / releases.DOCUMENT).value
    assert [item["path"] for item in document["files"]["proto"]] == sorted(
        f"forge/v1/{path.name}" for path in contract.PROTO_DIR.glob("*.proto")
    )
    assert [item["list"] for item in document["files"]["lists"]] == [
        "admission-refusals",
        "participant-kinds",
    ]
    assert document["integrity"]["hash_state"] == "pending_review"
    assert releases.files_problem(where / "1.0.0") is None or (
        releases.files_problem(where / "1.0.0").fault is releases.Fault.LIST_NOT_APPROVED  # type: ignore[union-attr]
    )


def test_a_second_run_changes_nothing(tree) -> None:
    _cut(tree)
    _, where = tree
    before = {path: path.read_bytes() for path in where.rglob("*") if path.is_file()}
    again = governance.cut_release(
        "1.0.0",
        description=None,
        carries=None,
        by="test",
        reason="again",
        releases_dir=where,
        contract_root=tree[0],
    )
    assert [line for line in again if not line.startswith("waits:")] == []
    assert {path: path.read_bytes() for path in where.rglob("*") if path.is_file()} == before


def test_a_list_approved_after_the_cut_is_refreshed_and_the_release_held(tree) -> None:
    root, where = tree
    _cut(tree)
    for name in ("admission-refusals", "participant-kinds"):
        approve_in_place(root / "lists" / f"{name}.list.json")
    done = _cut(tree)
    assert sorted(done) == [
        "refreshed lists/admission-refusals.list.json",
        "refreshed lists/participant-kinds.list.json",
    ]
    approve_in_place(where / "1.0.0" / releases.DOCUMENT)
    assert [release.name for release in releases.hold(where).held] == ["1.0.0"]
    # an approved release is never changed
    proto = root / "proto" / "forge" / "v1" / "enums.proto"
    proto.write_bytes(proto.read_bytes() + b"// a change\n")
    with pytest.raises(ValueError, match="approved"):
        _cut(tree)


def test_a_file_no_longer_named_is_removed(tree) -> None:
    _root, where = tree
    _cut(tree)
    stray = where / "1.0.0" / "lists" / "old.list.json"
    stray.write_text("{}\n", encoding="utf-8")
    assert "removed lists/old.list.json, which the release no longer names" in _cut(tree)
    assert not stray.exists()


def test_a_name_that_is_not_strict_semver_or_of_another_major_is_refused(tree) -> None:
    root, where = tree
    for name in ("1.0", "01.0.0", "2.0.0"):
        with pytest.raises(ValueError):
            governance.cut_release(
                name,
                description="d",
                carries=CARRIES,
                by="t",
                reason="r",
                releases_dir=where,
                contract_root=root,
            )


def test_the_owners_approval_is_refused_while_a_list_awaits_it(tmp_path: Path) -> None:
    """The real command on a copy of the tree's release in which one frozen list awaits the
    owner, made so here: it runs whatever the tree's lists are (finding 16)."""
    where = tmp_path / "releases"
    folder = approved_copy(where)
    waiting = folder / releases.LISTS_FOLDER / f"participant-kinds{releases.LIST_SUFFIX}"
    value = c14n.read_path(waiting).value
    value["integrity"]["hash_state"] = "pending_review"
    value["integrity"].pop("approved_by", None)
    write_document(waiting, value)
    document = folder / releases.DOCUMENT
    value = c14n.read_path(document).value
    value["integrity"]["hash_state"] = "pending_review"
    value["integrity"].pop("approved_by", None)
    write_document(document, value)
    result = CliRunner().invoke(app, ["governance", "approve", str(document), "--by", "someone"])
    assert result.exit_code == 1
    assert "refused" in result.output and "list-not-approved" in result.output
    assert c14n.read_path(document).value["integrity"]["hash_state"] == "pending_review"


# -- the owner's approval of a release runs the checks of making one (finding 6) -----------------


def _drop_a_field(folder: Path, document: dict) -> None:
    """1.1.0 loses a field of 1.0.0: not an addition."""
    path = folder / releases.PROTO_FOLDER / "forge/v1/adapter_service.proto"
    path.write_text(path.read_text("utf-8").replace("  string kind = 4;", "", 1), "utf-8")
    for item in document["files"]["proto"]:
        data = (folder / releases.PROTO_FOLDER / item["path"]).read_bytes()
        item["hash"] = releases.proto_hash(item["path"], data)


def _carry_no_field(folder: Path, document: dict) -> None:
    document["carries"][0]["field"] = "forge.v1.RegisterRequest.kindd"


@pytest.mark.parametrize(
    ("change", "said"),
    [
        (_drop_a_field, "1.1.0 after 1.0.0"),
        (_carry_no_field, "forge.v1.RegisterRequest.kindd"),
    ],
)
def test_approving_a_release_runs_the_checks_of_making_one(
    tmp_path: Path, change, said: str
) -> None:
    pytest.importorskip("grpc_tools", reason="grpcio-tools is in the dev extra")
    where = tmp_path / "releases"
    approved_copy(where, FIRST_RELEASE)
    derived_release(where, "1.1.0", base=FIRST_RELEASE, change=change, approved=False)
    document = where / "1.1.0" / releases.DOCUMENT
    result = CliRunner().invoke(app, ["governance", "approve", str(document), "--by", "owner"])
    assert result.exit_code == 1, result.output
    assert "refused" in result.output and said in result.output, result.output
    assert not releases.approved_by_someone(c14n.read_path(document).value["integrity"])
    assert [r.name for r in releases.hold(where).held] == ["1.0.0"]


def test_approving_a_release_is_refused_where_its_checks_cannot_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import importlib.util

    where = tmp_path / "releases"
    approved_copy(where, FIRST_RELEASE)
    derived_release(where, "1.1.0", base=FIRST_RELEASE, approved=False)
    real = importlib.util.find_spec
    monkeypatch.setattr(
        importlib.util, "find_spec", lambda name, *a: None if name == "grpc_tools" else real(name)
    )
    document = where / "1.1.0" / releases.DOCUMENT
    result = CliRunner().invoke(app, ["governance", "approve", str(document), "--by", "owner"])
    assert result.exit_code == 1
    assert "cannot run" in result.output and "not installed" in result.output
    assert not releases.approved_by_someone(c14n.read_path(document).value["integrity"])


def test_a_release_that_passes_its_checks_is_approved(tmp_path: Path) -> None:
    pytest.importorskip("grpc_tools", reason="grpcio-tools is in the dev extra")
    where = tmp_path / "releases"
    approved_copy(where, FIRST_RELEASE)
    derived_release(where, "1.1.0", base=FIRST_RELEASE, approved=False)
    document = where / "1.1.0" / releases.DOCUMENT
    result = CliRunner().invoke(app, ["governance", "approve", str(document), "--by", "owner"])
    assert result.exit_code == 0, result.output
    assert [r.name for r in releases.hold(where).held] == ["1.0.0", "1.1.0"]


#: A colour or style code of a terminal, as the command line's library writes them.
_COLOUR = re.compile(r"\x1b\[[0-9;]*m")


@pytest.mark.parametrize("by", ["", "   ", "\u200b", "\u200b\u200d", "\t\n", "--"])
@pytest.mark.parametrize("command", ["approve", "schema-approve"])
def test_an_approver_the_readers_would_not_count_is_refused_for_every_document(
    tmp_path: Path, by: str, command: str
) -> None:
    """A name with no letter or digit is never written as an approver: before, the command said
    "approved" and the reader then said not approved."""
    where = tmp_path / "releases"
    folder = approved_copy(where)
    target = folder / releases.LISTS_FOLDER / f"time-doubts{releases.LIST_SUFFIX}"
    value = c14n.read_path(target).value
    value["integrity"]["hash_state"] = "pending_review"
    value["integrity"].pop("approved_by", None)
    write_document(target, value)
    before = target.read_bytes()
    args = (
        ["governance", "approve", str(target), "--by", by]
        if command == "approve"
        else ["governance", "schema-approve", "fmts", "0.1.0", "--by", by]
    )
    result = CliRunner().invoke(app, args)
    assert result.exit_code != 0
    # The command line's library colours its usage errors wherever GITHUB_ACTIONS is set, and
    # draws a box around them: the words are read without the colour codes and the box.
    said = " ".join(_COLOUR.sub("", result.output).replace("\u2502", " ").split())
    assert "at least one letter or digit" in said, said
    assert target.read_bytes() == before


# -- a cut writes nothing it refuses, and never changes an approved release (findings 7, 8) ------


def _files(folder: Path) -> dict[str, bytes]:
    return {rel: (folder / rel).read_bytes() for rel in releases.files_in(folder)}


def test_a_refused_cut_writes_nothing(tree) -> None:
    """C6 of the review: a cut whose release would not be held (a member no entry has) refused,
    and the folder is as it was: here, not there at all."""
    _, where = tree
    with pytest.raises(ValueError, match="nothing was written"):
        _cut(tree, carries=[("forge.v1.RegisterRequest.kind", "participant-kinds", "colour")])
    assert not (where / "1.0.0").exists()
    _cut(tree)
    before = _files(where / "1.0.0")
    with pytest.raises(ValueError, match="nothing was written"):
        _cut(tree, carries=[("forge.v1.RegisterRequest.kind", "participant-kinds", "colour")])
    assert _files(where / "1.0.0") == before


def test_cutting_an_approved_release_again_never_makes_it_unheld(tree) -> None:
    """C11 of the review: the owner's approval of a working list withdrawn, its content the same;
    the cut of the approved release leaves its frozen copy and says it waits."""
    root, where = tree
    for name in ("admission-refusals", "participant-kinds", "time-doubts"):
        approve_in_place(root / "lists" / f"{name}{releases.LIST_SUFFIX}")
    _cut(tree, carries=None if (where / "1.0.0").exists() else CARRIES)
    approve_in_place(where / "1.0.0" / releases.DOCUMENT)
    assert [r.name for r in releases.hold(where).held] == ["1.0.0"]
    before = _files(where / "1.0.0")
    working = root / "lists" / f"participant-kinds{releases.LIST_SUFFIX}"
    value = c14n.read_path(working).value
    value["integrity"]["hash_state"] = "pending_review"
    value["integrity"].pop("approved_by", None)
    write_document(working, value)
    done = _cut(tree, carries=None)
    assert any(line.startswith("waits:") and "participant-kinds" in line for line in done), done
    assert _files(where / "1.0.0") == before
    assert [r.name for r in releases.hold(where).held] == ["1.0.0"]


def test_validate_spec_knows_a_release_document(tmp_path: Path) -> None:
    """Finding 15: a release document is validated against the releases schema."""
    result = CliRunner().invoke(
        app,
        [
            "governance",
            "validate-spec",
            str(contract.RELEASES_DIR / "1.0.0" / releases.DOCUMENT),
        ],
    )
    assert result.exit_code == 0, result.output
    assert "RELEASES schema" in result.output and "[PASS]" in result.output
    where = tmp_path / "releases"
    folder = approved_copy(where)
    value = c14n.read_path(folder / releases.DOCUMENT).value
    value["files"]["proto"][0]["path"] = "forge/v1/enums.proto\n"
    write_document(folder / releases.DOCUMENT, value)
    result = CliRunner().invoke(
        app, ["governance", "validate-spec", str(folder / releases.DOCUMENT)]
    )
    assert result.exit_code != 0 and "[FAIL]" in result.output, result.output


def test_the_gate_runs_the_authoring_checks_and_says_when_they_did_not_run(
    tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The gate's line for the checks of making a release: what they find, or NOT RUN with the
    reason where the proto compiler is not installed, never a pass (CLAUDE.md, no silent
    failure; FB-164)."""
    import importlib.util

    pytest.importorskip("grpc_tools", reason="grpcio-tools is in the dev extra")
    _, where = tree
    _cut(tree)
    assert governance.release_authoring_problems(where) == []

    def change(folder: Path, document: dict) -> None:
        document["carries"] = document["carries"][:1]  # admission-refusals no longer carried

    derived_release(where, "1.1.0", base="1.0.0", change=change, approved=False)
    found = governance.release_authoring_problems(where)
    assert any("no longer carries forge.v1.RegisterResponse.cause" in p for p in found), found
    assert any("which no field carries" in p for p in found), found

    real = importlib.util.find_spec
    monkeypatch.setattr(
        importlib.util, "find_spec", lambda name, *a: None if name == "grpc_tools" else real(name)
    )
    (line,) = governance.release_authoring_problems(where)
    assert line.startswith("contract release: NOT RUN:") and "not installed" in line
