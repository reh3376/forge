"""Law 3: a release is held only while every byte it names is unchanged (FB-164 design §1, §6).

The release under test is an approved copy of the tree's release (``tests/contract_releases.py``):
its four proto files, its three lists and its document. :func:`forge_core.releases.hold` is the
real reader, the one the hub and the module SDK use. The oracle shares no code with it: it is
the edit each case makes, read as "changed" or "unchanged", and, for a few edits whose fault is
fixed by their kind (a form fault, a missing copy), that fault.

The cases, and the bound of each:

* **Each proto file changed by one byte.** The hash a release names covers every byte: for
  every byte of every proto file, the file's hash with that one byte changed differs from the
  named one, or the file is no longer in form (:func:`forge_core.releases.proto_hash`, every
  position: about 29,000 cases). The reader is then run on the folder with one byte changed at
  every :data:`STRIDE`-th position of each file, and its first and last byte (about 480 cases):
  never held.
* **Each form fault**, on each proto file: carriage returns for line feeds, a lone carriage
  return, a byte-order mark, a byte that is not UTF-8, no final line feed, two: never held, and
  the fault is ``proto-not-in-form``.
* **Each list changed by one byte outside its integrity block**: every letter of each frozen
  list before its integrity block changed to another letter changes its spec hash (every
  position), and the reader is run on every :data:`STRIDE`-th: never held. A change of the
  white space between its tokens changes nothing it names: still held.
* **Each list's approval withdrawn**, **the document's**, **the document changed** (every
  :data:`STRIDE`-th letter before its integrity block), **the folder renamed**, **a file it does
  not name added**, **a copy removed**, **a second folder of the same name**: never held.

``test_the_bound`` counts the cases.
"""

from __future__ import annotations

import contextlib
import os
import shutil
from typing import TYPE_CHECKING

import pytest
from tests.contract_releases import approve_in_place, approved_copy, derived_release

from forge_core import c14n, releases

if TYPE_CHECKING:
    from pathlib import Path

STRIDE = 97
NAME = "1.0.0"


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    approved_copy(tmp_path, NAME)
    return tmp_path


def _held(folder: Path) -> list[str]:
    return [release.name for release in releases.hold(folder).held]


def _fault(folder: Path) -> releases.Fault:
    (item,) = releases.hold(folder).not_held
    return item.fault


def _protos(folder: Path) -> list[Path]:
    found = sorted((folder / NAME / releases.PROTO_FOLDER).rglob("*.proto"))
    assert len(found) == 4
    return found


def _lists(folder: Path) -> list[Path]:
    found = sorted((folder / NAME / releases.LISTS_FOLDER).glob("*.list.json"))
    assert len(found) == 3
    return found


def _other(byte: int) -> int:
    """Another byte that keeps the text UTF-8 where the byte was ASCII."""
    return ord("b") if byte == ord("a") else ord("a") if byte < 0x80 else byte ^ 0x01


def _positions(size: int) -> list[int]:
    return sorted({0, size - 1, *range(0, size, STRIDE)})


def _before_integrity(data: bytes) -> int:
    marker = data.index(b'\n  "integrity"')
    return marker


def _letters(data: bytes, end: int) -> list[int]:
    return [i for i in range(end) if 0x61 <= data[i] <= 0x7A]


def test_an_approved_copy_is_held(folder: Path) -> None:
    assert _held(folder) == [NAME]


def test_every_byte_of_a_proto_file_is_named(folder: Path) -> None:
    """Every position of every proto file: its hash with that byte changed is not the hash the
    release names, or the file is not in form."""
    named = {
        item["path"]: item["hash"]
        for item in c14n.read_path(folder / NAME / releases.DOCUMENT).value["files"]["proto"]
    }
    count = 0
    for path in _protos(folder):
        logical = path.relative_to(folder / NAME / releases.PROTO_FOLDER).as_posix()
        data = path.read_bytes()
        assert releases.proto_hash(logical, data) == named[logical]
        for position in range(len(data)):
            changed = bytearray(data)
            changed[position] = _other(data[position])
            count += 1
            with contextlib.suppress(releases.NotInFormError):
                assert releases.proto_hash(logical, bytes(changed)) != named[logical], position
    assert count > 25_000


def test_one_byte_changed_in_a_proto_file_breaks_the_hold(folder: Path) -> None:
    for path in _protos(folder):
        data = path.read_bytes()
        for position in _positions(len(data)):
            changed = bytearray(data)
            changed[position] = _other(data[position])
            path.write_bytes(bytes(changed))
            assert _held(folder) == [], (path.name, position)
        path.write_bytes(data)
    assert _held(folder) == [NAME]


FORM_FAULTS = {
    "carriage returns": lambda d: d.replace(b"\n", b"\r\n"),
    "a lone carriage return": lambda d: d[:10] + b"\r" + d[10:],
    "a byte-order mark": lambda d: b"\xef\xbb\xbf" + d,
    "a byte that is not UTF-8": lambda d: d[:10] + b"\xff" + d[10:],
    "no final line feed": lambda d: d[:-1],
    "two final line feeds": lambda d: d + b"\n",
}


@pytest.mark.parametrize("fault", list(FORM_FAULTS))
def test_each_form_fault_breaks_the_hold(fault: str, folder: Path) -> None:
    for path in _protos(folder):
        data = path.read_bytes()
        path.write_bytes(FORM_FAULTS[fault](data))
        assert _fault(folder) is releases.Fault.PROTO_NOT_IN_FORM, path.name
        path.write_bytes(data)
    assert _held(folder) == [NAME]


def test_every_letter_of_a_list_is_named(folder: Path) -> None:
    """Every letter of each frozen list before its integrity block, changed: the list's spec
    hash is not the one the release names, or the hash form refuses the list."""
    named = {
        item["list"]: item["spec_hash"]
        for item in c14n.read_path(folder / NAME / releases.DOCUMENT).value["files"]["lists"]
    }
    for path in _lists(folder):
        data = path.read_bytes()
        name = path.name.removesuffix(releases.LIST_SUFFIX)
        for position in _letters(data, _before_integrity(data)):
            changed = bytearray(data)
            changed[position] = _other(data[position])
            with contextlib.suppress(c14n.Refused):
                assert c14n.read(bytes(changed)).spec_hash != named[name], (name, position)


def test_one_letter_changed_in_a_list_breaks_the_hold(folder: Path) -> None:
    for path in _lists(folder):
        data = path.read_bytes()
        letters = _letters(data, _before_integrity(data))
        for position in letters[::STRIDE] + letters[-1:]:
            changed = bytearray(data)
            changed[position] = _other(data[position])
            path.write_bytes(bytes(changed))
            assert _held(folder) == [], (path.name, position)
        path.write_bytes(data)
    assert _held(folder) == [NAME]


def test_white_space_between_a_lists_tokens_is_not_what_it_names(folder: Path) -> None:
    for path in _lists(folder):
        data = path.read_bytes()
        path.write_bytes(data.replace(b'\n    {\n      "id"', b'\n    {\n\t"id"'))
        assert path.read_bytes() != data
        assert _held(folder) == [NAME], path.name
        path.write_bytes(data)


def test_each_lists_approval_withdrawn_breaks_the_hold(folder: Path) -> None:
    for path in _lists(folder):
        data = path.read_bytes()
        value = c14n.read(data).value
        value["integrity"]["hash_state"] = "pending_review"
        path.write_text(_json(value), encoding="utf-8")
        assert _fault(folder) is releases.Fault.LIST_NOT_APPROVED, path.name
        value["integrity"]["hash_state"] = "approved"
        value["integrity"]["approved_by"] = " ​ "
        path.write_text(_json(value), encoding="utf-8")
        assert _fault(folder) is releases.Fault.LIST_NOT_APPROVED, path.name
        path.write_bytes(data)
    assert _held(folder) == [NAME]


def test_the_documents_approval_withdrawn_breaks_the_hold(folder: Path) -> None:
    path = folder / NAME / releases.DOCUMENT
    value = c14n.read_path(path).value
    value["integrity"]["hash_state"] = "pending_review"
    path.write_text(_json(value), encoding="utf-8")
    assert _fault(folder) is releases.Fault.NOT_APPROVED
    approve_in_place(path)
    assert _held(folder) == [NAME]


def test_one_letter_changed_in_the_document_breaks_the_hold(folder: Path) -> None:
    path = folder / NAME / releases.DOCUMENT
    data = path.read_bytes()
    letters = _letters(data, _before_integrity(data))
    for position in letters[::STRIDE] + letters[-1:]:
        changed = bytearray(data)
        changed[position] = _other(data[position])
        path.write_bytes(bytes(changed))
        assert _held(folder) == [], position
    path.write_bytes(data)
    assert _held(folder) == [NAME]


@pytest.mark.parametrize("renamed", ["1.0.1", "2.0.0", "01.0.0", "1.0.0-rc1", "1.0", "x"])
def test_the_folder_renamed_breaks_the_hold(renamed: str, folder: Path) -> None:
    os.rename(folder / NAME, folder / renamed)
    held = releases.hold(folder)
    assert held.held == ()
    assert held.not_held[0].fault is releases.Fault.NAME_NOT_FOLDER


def test_a_file_it_does_not_name_breaks_the_hold(folder: Path) -> None:
    for where in ("notes.md", "proto/forge/v1/extra.proto", "lists/extra.list.json"):
        extra = folder / NAME / where
        extra.write_text("x\n", encoding="utf-8")
        assert _fault(folder) is releases.Fault.UNNAMED_FILE, where
        extra.unlink()
    assert _held(folder) == [NAME]


def test_a_copy_removed_breaks_the_hold(folder: Path) -> None:
    for path, fault in (
        (_protos(folder)[0], releases.Fault.PROTO_MISSING),
        (_lists(folder)[0], releases.Fault.LIST_MISSING),
        (folder / NAME / releases.DOCUMENT, releases.Fault.DOCUMENT_UNREADABLE),
    ):
        data = path.read_bytes()
        path.unlink()
        assert _fault(folder) is fault, path.name
        path.write_bytes(data)
    assert _held(folder) == [NAME]


def test_two_folders_giving_one_name_hold_neither(folder: Path) -> None:
    """A second folder whose document also says 1.0.0: 1.0.0 is ambiguous, and neither is held."""
    shutil.copytree(folder / NAME, folder / "1.0.00")
    found = releases.hold(folder)
    assert found.held == ()
    assert {(item.folder, item.fault) for item in found.not_held} == {
        (NAME, releases.Fault.NAME_TWICE),
        ("1.0.00", releases.Fault.NAME_NOT_FOLDER),
    }


def test_a_release_after_it_is_still_held(folder: Path) -> None:
    derived_release(folder, "1.1.0", base=NAME)
    assert _held(folder) == [NAME, "1.1.0"]


def test_a_carried_member_every_entry_lacks_breaks_the_hold(folder: Path) -> None:
    """A field that says it carries a member the list's entries do not have, as a string."""

    def change(release: Path, document: dict) -> None:
        for item in document["carries"]:
            if item["list"] == "participant-kinds":
                item["member"] = "reaction"

    derived_release(folder, "1.1.0", base=NAME, change=change)
    found = releases.hold(folder)
    assert [r.name for r in found.held] == [NAME]
    (item,) = found.not_held
    assert (item.folder, item.fault) == ("1.1.0", releases.Fault.CARRIED_MEMBER_MISSING)


def test_a_held_release_says_which_values_each_field_carries(folder: Path) -> None:
    """What FB-428 refuses a value outside of, from the release alone."""
    (release,) = releases.hold(folder).held
    assert release.carried("forge.v1.RegisterRequest.kind") == (
        "management",
        "integration",
        "ot",
        "display",
    )
    assert set(release.carried("forge.v1.RegisterResponse.reaction") or ()) == {"stop", "register"}
    assert "agreement-incomplete" in (release.carried("forge.v1.RegisterResponse.cause") or ())
    assert release.carried("forge.v1.RegisterRequest.instance_id") is None


def test_a_release_cannot_be_made_from_loose_values() -> None:
    with pytest.raises(TypeError):
        releases.Release("1.0.0", "0" * 64, "forge.v1", (), (), ())


def test_the_bound(folder: Path) -> None:
    sizes = [path.stat().st_size for path in _protos(folder)]
    assert sum(sizes) > 25_000
    runs = sum(len(_positions(size)) for size in sizes)
    assert 250 < runs < 1_000
    assert len(FORM_FAULTS) == 6


def _json(value: object) -> str:
    import json

    return json.dumps(value, indent=2, ensure_ascii=False) + "\n"


# -- the review of 468c8ba1: links, a folder that is no folder, names, what is kept ------------


@pytest.mark.parametrize(
    "where",
    ["proto/forge/v1", "extra", "lists/more", "release.json", "proto/forge/v1/enums.proto"],
)
def test_a_symbolic_link_anywhere_in_the_folder_breaks_the_hold(
    where: str, folder: Path, tmp_path_factory: pytest.TempPathFactory
) -> None:
    """A link to a file or to a folder, in place of a named file or beside it: never held, and
    the reader names the link (finding 11)."""
    target = folder / NAME / where
    outside = tmp_path_factory.mktemp("elsewhere") / "outside"
    if target.is_dir():
        shutil.copytree(target, outside)
        shutil.rmtree(target)
    elif target.exists():
        shutil.copy(target, outside)
        target.unlink()
    else:
        outside.mkdir()
        (outside / "payload.bin").write_bytes(b"x")
    os.symlink(outside, target)
    assert _fault(folder) is releases.Fault.SYMBOLIC_LINK


def test_a_release_folder_that_is_a_link_is_not_held(
    folder: Path, tmp_path_factory: pytest.TempPathFactory
) -> None:
    other = tmp_path_factory.mktemp("other")
    approved_copy(other, NAME)
    derived_release(other, "1.1.0", base=NAME)
    os.symlink(other / "1.1.0", folder / "1.1.0")
    found = releases.hold(folder)
    assert [r.name for r in found.held] == [NAME]
    assert [(n.folder, n.fault) for n in found.not_held] == [
        ("1.1.0", releases.Fault.SYMBOLIC_LINK)
    ]


def test_a_releases_folder_that_is_no_folder_holds_nothing_and_says_why(tmp_path: Path) -> None:
    """Nothing is raised at a Register: the holding is empty and gives its reason (11, 21)."""
    a_file = tmp_path / "a-file"
    a_file.write_text("x", encoding="utf-8")
    for where, said in (
        (a_file, "is not a folder"),
        (tmp_path / "missing", "does not exist"),
    ):
        found = releases.hold(where)
        assert found.held == () and said in str(found.reason)
        assert said in found.why_none()
        assert releases.ReleaseSource(where).hold().reason == found.reason


@pytest.mark.skipif(os.geteuid() == 0, reason="as root every file can be read")
def test_a_part_that_cannot_be_read_breaks_the_hold_and_raises_nothing(
    folder: Path, tmp_path_factory: pytest.TempPathFactory
) -> None:
    lists_folder = folder / NAME / releases.LISTS_FOLDER
    os.chmod(lists_folder, 0)
    try:
        found = releases.hold(folder)
        assert found.held == ()
        assert found.not_held[0].fault in (
            releases.Fault.FOLDER_UNREADABLE,
            releases.Fault.LIST_MISSING,
            releases.Fault.LIST_UNUSABLE,
        )
    finally:
        os.chmod(lists_folder, 0o755)
    unreadable = tmp_path_factory.mktemp("closed")
    os.chmod(unreadable, 0)
    try:
        found = releases.hold(unreadable)
        assert found.held == () and "cannot be read" in str(found.reason)
    finally:
        os.chmod(unreadable, 0o755)


@pytest.mark.parametrize(
    ("where", "value"),
    [
        ("release", "1.0.0\n"),
        ("package", "forge.v1\n"),
        ("path", "forge/v1/enums.proto\n"),
        ("list", "time-doubts\n"),
        ("field", "forge.v1.TimeQuality.doubt\n"),
        ("member", "id\n"),
        ("hash", "a" * 64 + "\n"),
    ],
)
@pytest.mark.parametrize("layer", ["schema and reader", "reader alone"])
def test_every_name_of_the_document_is_matched_on_the_whole_string(
    where: str, value: str, layer: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A name ending in a line feed passes a pattern a search runs, ending in $: the schema's
    patterns and the reader's own check each refuse it (finding 9). The reader alone: the
    schema's validator made to find nothing, so the reader's own whole-string check is what
    refuses."""
    from jsonschema import Draft202012Validator

    from forge_core import contract

    if layer == "reader alone":
        monkeypatch.setattr(Draft202012Validator, "iter_errors", lambda self, value: iter(()))
    document = c14n.read_path(contract.RELEASES_DIR / NAME / releases.DOCUMENT).value
    if where in ("release", "package"):
        document[where] = value
    elif where == "path":
        document["files"]["proto"][0]["path"] = value
    elif where == "hash":
        document["files"]["proto"][0]["hash"] = value
    elif where == "list":
        document["files"]["lists"][-1]["list"] = value
        document["carries"][-1]["list"] = value
    else:
        document["carries"][-1][where] = value
    assert releases.format_problems(document) != [], (where, value)


# -- what a releases source keeps (finding 10): never what the tests above are answered from ---


def test_a_kept_holding_is_dropped_when_any_file_changes(folder: Path) -> None:
    """The source keeps the holding while nothing changed, and holds the folder again when any
    file it rests on changes: here one byte of a proto file, the same size."""
    source = releases.ReleaseSource(folder)
    first = source.hold()
    assert source.hold() is first  # kept: nothing changed
    path = _protos(folder)[0]
    data = path.read_bytes()
    changed = bytearray(data)
    changed[100] = _other(data[100])
    path.write_bytes(bytes(changed))
    again = source.hold()
    assert again is not first and again.held == ()
    path.write_bytes(data)
    assert [r.name for r in source.hold().held] == [NAME]
    # a file added, removed: each a new scan
    for change in (
        lambda: (folder / NAME / "stray").write_text("x"),
        lambda: (folder / NAME / "stray").unlink(),
    ):
        before = source.hold()
        change()
        assert source.hold() is not before


def test_a_kept_holding_is_dropped_when_the_schema_it_was_read_by_changes(
    folder: Path, tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The holding rests on the releases schema's registry too (its approval is what the format
    is judged by): a change there is a new look, and the folder is read again."""
    schema = tmp_path_factory.mktemp("schema") / "schema"
    shutil.copytree(releases.SCHEMA_DIR, schema)
    monkeypatch.setattr(releases, "SCHEMA_DIR", schema)
    source = releases.ReleaseSource(folder)
    before = source.hold()
    assert source.hold() is before
    registry = schema / "schema-registry.json"
    registry.write_text(registry.read_text("utf-8") + "\n", encoding="utf-8")
    assert source.hold() is not before


def test_the_tests_of_law_3_read_the_folder_every_time(folder: Path) -> None:
    """``hold`` keeps nothing: the law's tests above call it and are never answered from a kept
    holding (a kept reading once hid 14 faults in this repository's tests, FB-478)."""
    assert releases.hold(folder) is not releases.hold(folder)
