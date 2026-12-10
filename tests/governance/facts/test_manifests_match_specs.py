"""Every module's manifest states its spec's required context fields (FB-263).

A module's FACTS spec is the declaration of what each of its records carries (the admission
record's AD-11): ``data_contract.context_fields`` are the fields required on every record,
beside ``optional_context_fields``. Until the agreement at Register removes the restatement
(D-15 T-3), the manifest repeats the required fields in its own ``data_contract``, and the hub
compares the two when the module registers (``forge_hub.ingest.facts_check``). Four manifests
had drifted from their specs, because nothing held them together; this holds every module's,
so a strict Register refuses none of Forge's own.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from forge_core import c14n
from forge_core.fxts import locations

if TYPE_CHECKING:
    from pathlib import Path

MODULES = sorted(path.parent for path in (locations.REPO_ROOT / "forge-modules").glob("*/fxts"))


def manifest_of(module: Path) -> Path | None:
    found = sorted(module.glob("src/python/*/manifest.json"))
    return found[0] if found else None


def spec_of(module: Path) -> Path:
    (found,) = sorted((module / "fxts" / "facts").glob("*.facts.json"))
    return found


def test_every_module_with_a_spec_is_seen() -> None:
    """The nine modules with a FACTS spec, so a module added later is held too."""
    named = {m.name for m in MODULES if list((m / "fxts" / "facts").glob("*.facts.json"))}
    assert len(named) >= 9, named


@pytest.mark.parametrize(
    "module",
    [m for m in MODULES if manifest_of(m) and list((m / "fxts" / "facts").glob("*.facts.json"))],
    ids=lambda m: m.name,
)
def test_the_manifest_states_the_specs_required_context_fields(module: Path) -> None:
    manifest_path = manifest_of(module)
    assert manifest_path is not None
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    stated = manifest["data_contract"]["context_fields"]
    spec = c14n.read_path(spec_of(module)).value
    required = spec["data_contract"]["context_fields"]
    assert len(set(stated)) == len(stated), f"{manifest_path}: a context field is stated twice"
    assert stated == required, (
        f"{manifest_path.relative_to(locations.REPO_ROOT)} states {stated}; its spec requires "
        f"{required}. The spec is the declaration (AD-11): bring the manifest into line, or "
        "change the spec, which is a new hash for the owner to approve."
    )
