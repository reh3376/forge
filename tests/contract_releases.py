"""Approved contract releases for tests (FB-164).

A hub, and a module's SDK, hold a contract release only when the owner approved it, and every
list it names (``forge_core.releases``). Whether the tree's releases are approved is the owner's
call: an agent never approves. So a test gives its hub and its module a releases folder of its
own: a copy of each of the tree's releases, its document and its frozen lists approved by a test
owner, their content and hashes unchanged, as ``tests/admission_specs.py`` approves fixture
specs. A copy of a tree's release has that release's name and hash.

The tree holds more than one release (1.0.0, and 1.1.0 since FB-428), and a hub and a module that
both hold every one agree the newest. A test that needs a hub or a module that holds only some of
them (a session agreed on 1.0.0, which does not carry ``value-not-in-release``) asks for those by
name (:func:`releases_holding`).

A test that needs a release the tree does not have derives one from another
(:func:`derived_release`): the document renamed, changed as the test says, hashed again and
approved.

Shared by forge-core's tests and the hub's, so it lives beside ``tests/samples.py``; it imports
nothing of a hub.
"""

from __future__ import annotations

import functools
import json
import shutil
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any

from forge_core import c14n, contract, releases
from forge_core.agreement import Offer
from forge_core.fxts.shared.runner import add_spec_hash, approve_spec_hash

if TYPE_CHECKING:
    from collections.abc import Callable

TEST_OWNER = "test-owner"


def _tree_releases() -> tuple[str, ...]:
    """Every release folder of the tree, in semver order: each folder beside the ``releases``
    schema that holds a release document."""
    found = []
    for path in contract.RELEASES_DIR.iterdir():
        version = releases.semver(path.name)
        if version is not None and (path / releases.DOCUMENT).is_file():
            found.append((version, path.name))
    return tuple(name for _, name in sorted(found))


#: Every release of the tree, in semver order.
TREE_RELEASES: tuple[str, ...] = _tree_releases()
#: The tree's first release, 1.0.0: what a hub or a module from before FB-428 holds.
FIRST_RELEASE = TREE_RELEASES[0]
#: The tree's newest release, which a hub and a module that hold every one agree.
TREE_RELEASE = TREE_RELEASES[-1]


def write_document(path: Path, value: dict[str, Any]) -> None:
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def approve_in_place(path: Path, *, by: str = TEST_OWNER) -> None:
    """Approve a governed document where it lies, its content and hash unchanged."""
    value = c14n.read_path(path).value
    approve_spec_hash(value, approved_by=by)
    write_document(path, value)


def approved_copy(folder: Path, name: str = TREE_RELEASE) -> Path:
    """A copy of the tree's release ``name`` in ``folder``, its document and every frozen list
    approved by a test owner. Returns the release's folder."""
    target = folder / name
    shutil.copytree(contract.RELEASES_DIR / name, target)
    for path in sorted((target / releases.LISTS_FOLDER).glob(f"*{releases.LIST_SUFFIX}")):
        approve_in_place(path)
    approve_in_place(target / releases.DOCUMENT)
    return target


def approved_releases(
    folder: Path, names: tuple[str, ...] = TREE_RELEASES
) -> releases.ReleaseSource:
    """A releases folder holding an approved copy of each of the tree's releases ``names``
    (every one by default)."""
    for name in names:
        approved_copy(folder, name)
    return releases.ReleaseSource(folder)


def derived_release(
    folder: Path,
    name: str,
    *,
    base: str = TREE_RELEASE,
    change: Callable[[Path, dict[str, Any]], None] | None = None,
    approved: bool = True,
) -> Path:
    """Release ``name`` made from the release ``base`` in ``folder``: copied, its document
    renamed and changed by ``change(release_folder, document)``, hashed again and (unless
    ``approved`` is False) approved by a test owner."""
    target = folder / name
    shutil.copytree(folder / base, target)
    path = target / releases.DOCUMENT
    value = c14n.read_path(path).value
    value["release"] = name
    if change is not None:
        change(target, value)
    value.pop("integrity", None)
    add_spec_hash(value, changed_by="test")
    if approved:
        approve_spec_hash(value, approved_by=TEST_OWNER)
    write_document(path, value)
    return target


def without_an_entry(
    folder: Path,
    name: str,
    *,
    list_name: str,
    entry: str,
    base: str = TREE_RELEASE,
) -> Path:
    """Release ``name`` derived from ``base`` in ``folder``, whose frozen copy of ``list_name``
    lacks the entry ``entry``: the copy hashed again and approved by a test owner, and the
    release naming its new hash. A scratch release whose ``time-doubts`` lacks a value the image
    knows, so the list check itself is exercised and not only the compiled twin (FB-428)."""

    def change(release_folder: Path, document: dict[str, Any]) -> None:
        path = release_folder / releases.LISTS_FOLDER / f"{list_name}{releases.LIST_SUFFIX}"
        value = c14n.read_path(path).value
        kept = [item for item in value["entries"] if item.get("id") != entry]
        assert len(kept) == len(value["entries"]) - 1, f"{list_name} has no entry {entry}"
        value["entries"] = kept
        value.pop("integrity", None)
        add_spec_hash(value, changed_by="test")
        approve_spec_hash(value, approved_by=TEST_OWNER)
        write_document(path, value)
        for item in document["files"]["lists"]:
            if item["list"] == list_name:
                item["spec_hash"] = value["integrity"]["spec_hash"]

    return derived_release(folder, name, base=base, change=change)


#: Folders made for this test run, kept until it ends.
_FOLDERS: list[tempfile.TemporaryDirectory[str]] = []


@functools.cache
def releases_holding(*names: str) -> releases.ReleaseSource:
    """An approved copy of the tree's releases ``names``, made once for this test run: a hub or
    a module that holds only these."""
    folder = tempfile.TemporaryDirectory(prefix="forge-releases-")
    _FOLDERS.append(folder)
    return approved_releases(Path(folder.name), names)


def releases_for_tests() -> releases.ReleaseSource:
    """An approved copy of every release of the tree, made once for this test run: for the many
    tests that build a hub or a module in a helper rather than a fixture."""
    return releases_holding(*TREE_RELEASES)


#: The scratch release of FB-428's proofs, and the time doubt its list lacks: one the image knows.
SCRATCH_RELEASE = "1.2.0"
LACKED_DOUBT = "moved"


@functools.cache
def releases_with_scratch() -> releases.ReleaseSource:
    """Every release of the tree and the scratch release :data:`SCRATCH_RELEASE`, derived from the
    newest, whose ``time-doubts`` lacks :data:`LACKED_DOUBT`: a hub and a module that both hold
    these agree the scratch release, so a record the image can build is outside the agreement."""
    folder = tempfile.TemporaryDirectory(prefix="forge-releases-scratch-")
    _FOLDERS.append(folder)
    source = approved_releases(Path(folder.name))
    without_an_entry(
        Path(folder.name), SCRATCH_RELEASE, list_name="time-doubts", entry=LACKED_DOUBT
    )
    return source


def scratch_release() -> releases.Release:
    """The scratch release, as :func:`releases_with_scratch` holds it."""
    holding = releases_with_scratch().hold()
    assert holding.not_held == (), holding.not_held
    (release,) = (release for release in holding.held if release.name == SCRATCH_RELEASE)
    return release


def first_release_only() -> releases.ReleaseSource:
    """An approved copy of the tree's first release alone: a hub or a module from before FB-428,
    whose sessions are agreed on a release that does not carry ``value-not-in-release``."""
    return releases_holding(FIRST_RELEASE)


def offer_of(fields: dict[str, Any], source: releases.ReleaseSource | None = None) -> Offer:
    """What a module's SDK offers when it presents ``fields`` as they are (a test's raw
    presentation, faults included): the releases of ``source`` (every release of the tree by
    default) that the fields name by name and hash. The module resolves the release a hub agrees
    among these (FB-428)."""
    held = (source or releases_for_tests()).hold().held
    named = {
        (item.get("name"), item.get("hash"))
        for item in fields.get("releases") or ()
        if isinstance(item, dict)
    }
    return Offer(fields=fields, releases=tuple(r for r in held if (r.name, r.hash) in named))


def tree_release(name: str = TREE_RELEASE) -> releases.Release:
    """The tree's release ``name`` (the newest by default) as a test's approved copy holds it:
    its name and hash are the tree's."""
    holding = releases_for_tests().hold()
    assert holding.not_held == (), holding.not_held
    assert [release.name for release in holding.held] == list(TREE_RELEASES)
    (release,) = (release for release in holding.held if release.name == name)
    return release
