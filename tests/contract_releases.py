"""Approved contract releases for tests (FB-164).

A hub, and a module's SDK, hold a contract release only when the owner approved it, and every
list it names (``forge_core.releases``). Whether the tree's release is approved is the owner's
call: an agent never approves. So a test gives its hub and its module a releases folder of its
own: a copy of the tree's release, its document and its frozen lists approved by a test owner,
their content and hashes unchanged, as ``tests/admission_specs.py`` approves fixture specs. A
copy of the tree's release has the tree's release's name and hash.

A test that needs more than one release derives one from another (:func:`derived_release`):
the document renamed, changed as the test says, hashed again and approved.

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
from forge_core.fxts.shared.runner import add_spec_hash, approve_spec_hash

if TYPE_CHECKING:
    from collections.abc import Callable

TEST_OWNER = "test-owner"
#: The tree's newest release, which every test copies.
TREE_RELEASE = "1.0.0"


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


def approved_releases(folder: Path) -> releases.ReleaseSource:
    """A releases folder holding an approved copy of the tree's release."""
    approved_copy(folder)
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


#: Folders made for this test run, kept until it ends.
_FOLDERS: list[tempfile.TemporaryDirectory[str]] = []


@functools.cache
def releases_for_tests() -> releases.ReleaseSource:
    """An approved copy of the tree's release, made once for this test run: for the many tests
    that build a hub or a module in a helper rather than a fixture."""
    folder = tempfile.TemporaryDirectory(prefix="forge-releases-")
    _FOLDERS.append(folder)
    return approved_releases(Path(folder.name))


def tree_release() -> releases.Release:
    """The tree's release as a test's approved copy holds it: its name and hash are the tree's."""
    holding = releases_for_tests().hold()
    assert holding.not_held == (), holding.not_held
    (release,) = holding.held
    return release
