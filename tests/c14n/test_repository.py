"""The repository under the one reader: nothing governed is refused, no stored hash moves (FB-478).

The admission record's §13 made strict reading the rule on every path that hashes, and the
owner set two conditions on it (2026-12-08):

* **No tracked governed document is refused.** Every file the closed set calls governed
  (``forge_core.fxts.locations.kind_of``), every shift calendar of the sample site and every
  test fixture that carries a spec hash reads under ``sha256-c14n-v1``.
* **Every stored hash still verifies, unchanged, once the one reader and one writer replace
  the four copies.** Each hash the repository keeps is recomputed by ``forge_core.c14n`` and
  must be the hash kept: a spec's or a list's, a schema version's in its registry, an object
  schema's in its view spec, an accepted gap's approval, and the sample calendar's, which no
  file keeps and is pinned here.

The counts are today's, as floors: a walk that finds less has lost something.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

from forge_core import c14n
from forge_core.fxts import locations
from forge_core.fxts.shared.gaps import AcceptedGap
from forge_hub.context.calendar import ShiftCalendar

ROOT = locations.REPO_ROOT
CALENDARS = "deploy/sample-site/calendar/"
#: The sample calendar's hash when the form was defined (2026-12-08): a version's hash never
#: changes, and a figure names the calendar it used by it (decision 9).
CALENDAR_HASHES = {
    "deploy/sample-site/calendar/shifts.v1.json": (
        "sha256:c199d3dce9172ae44e63906b4c7880e4cebc944cc49b9df2e2b254a6cccd0a6e"
    ),
}


def tracked(pattern: str = "*.json") -> list[str]:
    done = subprocess.run(
        ["git", "-C", str(ROOT), "ls-files", pattern], capture_output=True, text=True, check=True
    )
    return [name for name in done.stdout.split() if "node_modules" not in name.split("/")]


def carries_a_spec_hash(document: Any) -> bool:
    integrity = document.get("integrity") if isinstance(document, dict) else None
    return isinstance(integrity, dict) and bool(integrity.get("spec_hash"))


def on_a_path() -> list[str]:
    """Every tracked document a Forge path hashes, or reads to hash."""
    found = []
    for name in tracked():
        if locations.kind_of(name).governed or name.startswith(CALENDARS):
            found.append(name)
            continue
        try:
            document = json.loads((ROOT / name).read_bytes())
        except ValueError:
            continue  # not JSON at all: on no path
        if carries_a_spec_hash(document):
            found.append(name)
    return found


def test_no_tracked_governed_document_is_refused() -> None:
    names = on_a_path()
    assert len(names) >= 116 + 1 + 2
    refused = {}
    for name in names:
        try:
            c14n.read_path(ROOT / name)
        except c14n.Refused as exc:
            refused[name] = f"{exc.cause} at byte {exc.offset}"
    assert refused == {}


def test_every_stored_spec_and_list_hash_verifies_unchanged() -> None:
    checked = 0
    for name in on_a_path():
        document = c14n.read_path(ROOT / name)
        if not carries_a_spec_hash(document.value):
            continue
        assert document.spec_hash == document.value["integrity"]["spec_hash"], name
        assert c14n.verify(document).verified is True, name
        checked += 1
    assert checked >= 74


def test_every_schema_version_hash_verifies_unchanged() -> None:
    checked = 0
    for name in tracked("*schema-registry.json"):
        folder = ROOT / name.rsplit("/", 1)[0]
        registry = c14n.read_path(ROOT / name).value
        rows = sorted(registry["versions"], key=lambda r: [int(p) for p in r["version"].split(".")])
        for row in rows:
            assert c14n.read_path(folder / row["file"]).digest == row["schema_hash"], row["file"]
            checked += 1
        live = [row for row in rows if row.get("hash_state") != "historical"]
        working = folder / f"{registry['framework']}.schema.json"
        assert c14n.read_path(working).digest == live[-1]["schema_hash"], working.name
        checked += 1
    assert checked >= 29


def test_every_object_schema_hash_verifies_unchanged() -> None:
    checked = 0
    for name in tracked("*.fvts.json"):
        if not locations.kind_of(name).governed:
            continue
        for entry in c14n.read_path(ROOT / name).value.get("data_bindings", {}).get("objects", []):
            path = ROOT / entry["schema_path"]
            assert c14n.read_path(path).digest == entry["schema_hash"], entry["schema_path"]
            checked += 1
    assert checked >= 7


def test_every_accepted_gap_approval_verifies_unchanged() -> None:
    gaps = c14n.read_path(ROOT / "forge-core" / "fxts" / "accepted-gaps.json").value["gaps"]
    checked = 0
    for entry in gaps:
        approved = (entry.get("approval") or {}).get("hash")
        if not approved:
            continue
        dump = AcceptedGap.model_validate(entry).model_dump(exclude={"approval"})
        assert c14n.of_value(dump).digest == approved, entry["id"]
        checked += 1
    assert checked >= 57


def test_the_sample_calendars_hash_is_unchanged() -> None:
    for name, pinned in CALENDAR_HASHES.items():
        document = c14n.read_path(ROOT / name)
        calendar = ShiftCalendar.model_validate_json(document.canonical)
        dump = calendar.model_dump(mode="json", by_alias=True)
        assert "sha256:" + c14n.of_value(dump).digest == pinned, name
        assert calendar.hash == pinned, f"{name}: the calendar's own hash moved"
    assert sorted(CALENDAR_HASHES) == sorted(n for n in tracked() if n.startswith(CALENDARS))


def test_a_calendar_validated_from_its_canonical_bytes_is_the_calendar_its_file_is() -> None:
    """The calendar is a strict model, so it is validated from the reader's canonical bytes,
    not from Python values (a date in a string would be refused): this holds them the same."""
    for name in CALENDAR_HASHES:
        text = (ROOT / name).read_text(encoding="utf-8")
        document = c14n.read_path(ROOT / name)
        assert ShiftCalendar.model_validate_json(document.canonical) == (
            ShiftCalendar.model_validate_json(text)
        )


def test_the_floors_are_reached_by_the_walk_itself() -> None:
    kinds = {locations.kind_of(name).name for name in on_a_path()}
    assert {"spec", "governed-list", "schema", "schema-version", "object-schema"} <= kinds
    assert any(Path(name).name == "accepted-gaps.json" for name in on_a_path())
