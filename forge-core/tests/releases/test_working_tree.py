"""The working tree is the newest contract release (FB-164 design §1, §5).

Every proto file of the package and every list whose values cross the wire is what the newest
release names, by hash, so a change to the proto or to a wire list lands with its release in the
same pull request: the release's hash, and so the owner's approval, covers what modules and hubs
are built from. Each coded field the release carries is a string field of its proto, governed
by a list the release names, and every list it names is carried by some field (the authoring
check of ``forge_core.release_authoring``, which the gate runs too).

``test_the_trees_release_is_held`` reads the tree's real release and its real lists: it fails
until the owner has approved the release and every list it names, and passes afterwards with no
change.
"""

from __future__ import annotations

import pytest

from forge_core import c14n, contract, releases


def _newest() -> tuple[str, dict]:
    names = [p.name for p in contract.RELEASES_DIR.iterdir() if releases.semver(p.name)]
    assert names, "the contract has no release"
    newest = max(names, key=lambda name: releases.semver(name))  # type: ignore[arg-type,return-value]
    return newest, c14n.read_path(contract.RELEASES_DIR / newest / releases.DOCUMENT).value


def test_every_working_proto_file_is_the_newest_releases() -> None:
    name, document = _newest()
    named = {item["path"]: item["hash"] for item in document["files"]["proto"]}
    working = {
        path.relative_to(contract.PROTO_ROOT).as_posix(): path.read_bytes()
        for path in contract.PROTO_DIR.glob("*.proto")
    }
    assert set(named) == set(working), f"release {name} names {sorted(named)}"
    for path, data in working.items():
        assert releases.proto_hash(path, data) == named[path], (
            f"{path} differs from release {name}: a proto change lands with a new release "
            f"(forge governance contract-release <next>)"
        )
        frozen = contract.RELEASES_DIR / name / releases.PROTO_FOLDER / path
        assert frozen.read_bytes() == data, f"{frozen} is not the working file"


def test_every_wire_list_is_the_newest_releases() -> None:
    name, document = _newest()
    for item in document["files"]["lists"]:
        working = contract.LISTS_DIR / f"{item['list']}{releases.LIST_SUFFIX}"
        assert c14n.read_path(working).spec_hash == item["spec_hash"], (
            f"the list {item['list']} differs from release {name}: a change to a wire list "
            "lands with a new release"
        )


def test_each_carried_field_is_a_string_field_of_the_release() -> None:
    """The authoring check of the newest release: each carried field is a string field of its
    proto, and each list it names is carried (the gate runs the same)."""
    authoring = pytest.importorskip(
        "forge_core.release_authoring", reason="it compiles with grpcio-tools (dev extra)"
    )
    name, _ = _newest()
    assert authoring.carried_field_problems(contract.RELEASES_DIR / name) == []


def test_the_release_carries_what_crosses_the_wire_today() -> None:
    """The coded fields release 1.0.0 carries, as the build decided them (FB-164)."""
    _, document = _newest()
    assert {(item["field"], item["list"], item["member"]) for item in document["carries"]} >= {
        ("forge.v1.RegisterRequest.kind", "participant-kinds", "id"),
        ("forge.v1.RegisterResponse.cause", "admission-refusals", "id"),
        ("forge.v1.RegisterResponse.reaction", "admission-refusals", "reaction"),
        ("forge.v1.TimeQuality.doubt", "time-doubts", "id"),
    }


def test_the_newest_releases_copies_stand() -> None:
    """Every frozen copy is in form and has its named hash; only approval may still be owed."""
    name, _ = _newest()
    problem = releases.files_problem(contract.RELEASES_DIR / name)
    assert problem is None or problem.fault is releases.Fault.LIST_NOT_APPROVED, problem


def test_the_trees_release_is_held() -> None:
    """Fails until the owner approves the release and every list it names (FB-164)."""
    name, _ = _newest()
    holding = releases.hold(contract.RELEASES_DIR)
    assert name in [release.name for release in holding.held], holding.not_held
