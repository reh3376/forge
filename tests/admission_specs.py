"""Approved specs for tests of a hub's admission (D-18, FB-256).

A hub admits a module only on an approved FACTS spec and an approved module spec (FMTS), with
the manifest held to them. Whether a real spec is approved is the owner's call (an agent never
approves, FB-021), and the interim MES bridge's module spec is awaiting it. So a test gives its
hub a folder of its own: copies of real modules' specs, approved by a test owner, as
``forge-hub/tests/cli/test_governance.py``'s ``root`` fixture does. A module id the repository
has no spec for gets specs made from a real module's, under its own id. Data passed in, never
a flag: the hub decides on these exactly as on the specs it carries.

Shared between the hub's tests and the root's, so it lives beside ``tests/samples.py``.
"""

from __future__ import annotations

import functools
import json
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any

from forge_core import c14n
from forge_core.fxts import locations
from forge_core.fxts.shared.runner import add_spec_hash, approve_spec_hash, verify_spec_hash
from forge_hub.admission import Admission, Admissions, Door, SpecSource
from tests.samples import module_manifest

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from forge_core.models.adapter import AdapterManifest

TEST_OWNER = "test-owner"
FRAMEWORKS = ("facts", "fmts")


def real_spec(framework: str, module: str) -> dict[str, Any]:
    """A real module's spec as the hash form reads it."""
    return c14n.read_path(locations.spec_path(framework, f"{module}.{framework}.json")).value


def write_spec(
    folder: Path,
    framework: str,
    adapter_id: str,
    spec: dict[str, Any],
    *,
    approved_by: str | None = TEST_OWNER,
    rehash: bool = True,
) -> Path:
    """Write ``spec`` as ``<adapter_id>.<framework>.json`` in ``folder``: hashed again (unless
    ``rehash`` is False, to leave a change the hash does not cover) and, with ``approved_by``,
    approved by that name; without, awaiting review."""
    folder.mkdir(parents=True, exist_ok=True)
    if rehash:
        spec.pop("integrity", None)
        add_spec_hash(spec, changed_by="test")
    if approved_by is not None:
        approve_spec_hash(spec, approved_by=approved_by)
    else:
        spec["integrity"]["hash_state"] = "pending_review"
        spec["integrity"].pop("approved_by", None)
        spec["integrity"].pop("approved_at", None)
    path = folder / f"{adapter_id}.{framework}.json"
    path.write_text(json.dumps(spec, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")
    if rehash:
        assert verify_spec_hash(c14n.read_path(path).value)[0] is True, path
    return path


def approved_specs(folder: Path, *modules: str) -> SpecSource:
    """A spec source holding each real module's FACTS and module spec, approved by a test
    owner, their content and hash unchanged."""
    for module in modules:
        for framework in FRAMEWORKS:
            spec = real_spec(framework, module)
            assert verify_spec_hash(spec)[0] is True, (module, framework)
            write_spec(folder, framework, module, spec, rehash=False)
    return SpecSource(folder)


def specs_for_id(
    folder: Path,
    adapter_id: str,
    *,
    like: str = "forge-wms",
    change: Callable[[dict[str, Any]], None] | None = None,
) -> AdapterManifest:
    """Approved specs for a module id of the test's own, made from the real module ``like``'s;
    the manifest that is held to them. ``change`` edits the FACTS spec before it is hashed."""
    facts = real_spec("facts", like)
    facts["adapter_identity"]["adapter_id"] = adapter_id
    if change is not None:
        change(facts)
    write_spec(folder, "facts", adapter_id, facts)
    module = real_spec("fmts", like)
    module["module_identity"]["module_id"] = adapter_id
    write_spec(folder, "fmts", adapter_id, module)
    return manifest_of(facts, like=like)


def manifest_of(facts: dict[str, Any], *, like: str = "forge-wms") -> AdapterManifest:
    """The real module ``like``'s manifest, restated to what the FACTS spec says."""
    manifest = module_manifest(like).model_copy(deep=True)
    identity = facts["adapter_identity"]
    manifest.adapter_id = identity["adapter_id"]
    manifest.name = identity["adapter_id"]
    for field in ("version", "type", "protocol"):
        setattr(manifest, field, identity[field])
    contract = facts["data_contract"]
    manifest.data_contract.schema_ref = contract["schema_ref"]
    manifest.data_contract.output_format = contract["output_format"]
    manifest.data_contract.context_fields = list(contract["context_fields"])
    return manifest


def admitted(
    manifest: AdapterManifest, specs: SpecSource, door: str = Door.REST_REGISTER
) -> Admission:
    """The admission the hub's decision gives ``manifest`` on ``specs``; raises when refused."""
    return Admissions(specs).admit(manifest, door)


#: Folders of approved copies made for this test run, kept until it ends.
_FOLDERS: list[tempfile.TemporaryDirectory[str]] = []


@functools.cache
def specs_of(*modules: str) -> SpecSource:
    """Approved copies of these real modules' specs, made once for this test run: for the many
    tests that build a hub in a helper rather than a fixture. The interim MES bridge's module
    spec awaits the owner, so a test that registers ``forge-mes`` is given these."""
    folder = tempfile.TemporaryDirectory(prefix="forge-admission-specs-")
    _FOLDERS.append(folder)
    return approved_specs(Path(folder.name), *modules)


def hub_admissions(*modules: str) -> Admissions:
    """A hub's decision on approved copies of these modules' specs (``forge-mes`` by default)."""
    return Admissions(specs_of(*(modules or ("forge-mes",))))


def specs_stating(folder: Path, *manifests: AdapterManifest, like: str = "forge-wms") -> SpecSource:
    """Approved specs that state what each manifest states, made from the real module ``like``'s:
    for a test whose manifests are its own and whose subject is not admission. A manifest with
    no time governance is given none, and is refused for it, as a hub refuses it."""
    for manifest in manifests:
        facts = real_spec("facts", like)
        facts["adapter_identity"].update(
            adapter_id=manifest.adapter_id,
            version=manifest.version,
            type=manifest.type,
            protocol=manifest.protocol,
            tier=manifest.tier.value,
        )
        facts["data_contract"].update(
            schema_ref=manifest.data_contract.schema_ref,
            output_format=manifest.data_contract.output_format,
            context_fields=list(manifest.data_contract.context_fields),
        )
        facts["capabilities"] = manifest.capabilities.model_dump()
        if manifest.time_governance is not None:
            facts["time_governance"] = manifest.time_governance.model_dump(
                mode="json", exclude_none=True
            )
        write_spec(folder, "facts", manifest.adapter_id, facts)
        module = real_spec("fmts", like)
        module["module_identity"]["module_id"] = manifest.adapter_id
        write_spec(folder, "fmts", manifest.adapter_id, module)
    return SpecSource(folder)


def admitted_as_stated(folder: Path, manifest: AdapterManifest) -> Admission:
    """``manifest`` admitted by the hub's decision on approved specs that state what it states."""
    return admitted(manifest, specs_stating(folder, manifest))


def curation_admission(*admissions: Admission) -> Callable[[str], Awaitable[None]]:
    """The hub's admission check, for a curation app a test builds outside a hub app: a registry
    holding these admissions answers it, and any other module is refused ``not-admitted`` as the
    hub answers it, with a 409 that names the cause (FB-256)."""
    from fastapi import HTTPException

    from forge_hub.admission import AdmissionRefused
    from forge_hub.api.registry import AdapterRegistry

    registry = AdapterRegistry()
    for admission in admissions:
        registry.register(admission)

    async def check(adapter_id: str) -> None:
        try:
            registry.require_admitted(adapter_id, Door.CURATE)
        except AdmissionRefused as refused:
            detail = {"cause": refused.cause, "message": str(refused)}
            raise HTTPException(409, detail=detail) from refused

    return check
