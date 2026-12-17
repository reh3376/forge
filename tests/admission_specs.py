"""Approved specs for tests of a hub's admission (D-18, FB-256).

A hub admits a module only on an approved FACTS spec and an approved module spec (FMTS), with
the manifest held to them. Whether a real spec is approved is the owner's call (an agent never
approves, FB-021), and the interim MES bridge's module spec is awaiting it. So a test gives its
hub a folder of its own: copies of real modules' specs, approved by a test owner, as
``forge-hub/tests/cli/test_governance.py``'s ``root`` fixture does. A module id the repository
has no spec for gets specs made from a real module's, under its own id. Data passed in, never
a flag: the hub decides on these exactly as on the specs it carries.

A module registers with a running hub only at gRPC Register (A-1; the REST register is retired,
FB-123). A test that needs a module admitted in a hub app registers it there, by
:func:`register_over_grpc`, on the app's own link server, so the hub's one decision admits it as
it admits every module: never by writing to the registry around the decision.

Every Register presents the agreement (FB-164): the contract releases the module holds, its
kind, its instance id and its specs' hashes. A test's hub holds an approved copy of the tree's
release (``tests/contract_releases.py``: the tree's awaits the owner), passed to it as
``release_source``. The module side presents by the SDK (:func:`presenting_for` reads its specs
where the hub's source finds them, strictly, as a module reads its own); a test that calls the
hub's register path without the SDK presents by :func:`agreement_for`.

Shared between the hub's tests and the root's, so it lives beside ``tests/samples.py``.
"""

from __future__ import annotations

import contextlib
import functools
import json
import re
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any

from forge_core import c14n
from forge_core.agreement import KIND_FORM, ModuleSpecs, Presentation
from forge_core.fxts import locations
from forge_core.fxts.shared.runner import add_spec_hash, approve_spec_hash, verify_spec_hash
from forge_core.link.grpc_channel import GrpcChannel
from forge_core.link.spoke_client import SpokeClient
from forge_hub.admission import Admission, Admissions, Door, SpecSource
from tests.contract_releases import releases_for_tests
from tests.samples import module_manifest

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable, Iterable

    from fastapi import FastAPI

    from forge_core.link.codes import NotInRelease
    from forge_core.models.adapter import AdapterManifest
    from forge_core.models.contextual_record import ContextualRecord
    from forge_core.releases import ReleaseSource

TEST_OWNER = "test-owner"
FRAMEWORKS = ("facts", "fmts")
#: The instance a test's module runs as, unless the test names another.
TEST_INSTANCE = "test-instance"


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


def presenting_for(
    adapter_id: str,
    specs: SpecSource,
    *,
    instance_id: str = TEST_INSTANCE,
    releases: ReleaseSource | None = None,
) -> Presentation:
    """What the module ``adapter_id`` presents at Register, as its SDK does: the recorded hashes
    of its two specs and its module spec's kind, as ``specs`` finds them, its instance, and every
    release of its major ``releases`` holds (the test run's approved copy of the tree's release
    by default).

    A test of a hub whose copy of a spec is missing or broken stands for a module that holds its
    own good copy: where the hub's copy gives no recorded hash, the module presents one that is
    in form and is no approved spec's (64 zeros), and the decision refuses at the hub's copy
    first, as it would."""
    hashes = []
    kind = "management"
    for framework in ("facts", "fmts"):
        path = specs.find(framework, adapter_id)
        recorded = None
        try:
            value = c14n.read_path(path).value if path is not None else None
        except (OSError, c14n.Refused):
            value = None
        if isinstance(value, dict) and isinstance(value.get("integrity"), dict):
            recorded = value["integrity"].get("spec_hash")
        if framework == "fmts" and isinstance(value, dict):
            stated = (value.get("module_identity") or {}).get("kind")
            kind = stated if isinstance(stated, str) and KIND_FORM.fullmatch(stated) else kind
        ok = isinstance(recorded, str) and re.fullmatch("[0-9a-f]{64}", recorded) is not None
        hashes.append(recorded if ok else "0" * 64)
    return Presentation(
        instance_id=instance_id,
        specs=ModuleSpecs(facts_spec_hash=hashes[0], module_spec_hash=hashes[1], kind=kind),
        releases=releases if releases is not None else releases_for_tests(),
    )


def admit_presenting(
    admissions: Admissions,
    manifest: AdapterManifest,
    door: str = Door.GRPC_REGISTER,
    *,
    instance_id: str = TEST_INSTANCE,
) -> Admission:
    """``admissions.admit`` on ``manifest``, the module presenting its agreement as its SDK
    does, from the specs and releases that decision reads."""
    agreement = agreement_for(
        manifest.adapter_id,
        admissions.specs,
        instance_id=instance_id,
        releases=admissions.releases,
    )
    return admissions.admit(manifest, door, agreement=agreement)


def agreement_for(
    adapter_id: str,
    specs: SpecSource,
    *,
    instance_id: str = TEST_INSTANCE,
    releases: ReleaseSource | None = None,
) -> dict[str, Any]:
    """The agreement the module presents, as a Register carries it: for a test that calls the
    hub's register path without the SDK (``servicer.register``, ``Admissions.admit``)."""
    return presenting_for(adapter_id, specs, instance_id=instance_id, releases=releases).wire()


def admitted(
    manifest: AdapterManifest, specs: SpecSource, door: str = Door.GRPC_REGISTER
) -> Admission:
    """The admission the hub's decision gives ``manifest`` on ``specs``, the module presenting
    its agreement; raises when refused. For a test of the registry itself, which is handed
    admissions; a test of a hub app registers its modules by :func:`register_over_grpc`."""
    return admit_presenting(Admissions(specs, releases=releases_for_tests()), manifest, door)


#: The environment a test builds a hub app in to run its link server: gRPC on a free port.
LINK_SERVER = {"FORGE_GRPC_ENABLED": "true", "FORGE_GRPC_PORT": "0"}


@contextlib.asynccontextmanager
async def running(app: FastAPI) -> AsyncIterator[FastAPI]:
    """The hub app's lifespan, ended the same way whether or not the body fails.

    The app holds the releases its ``release_source`` gives: a test builds it with
    :func:`~tests.contract_releases.releases_for_tests` (the tree's release awaits the owner).

    An error thrown into the app's lifespan at its ``yield`` skips the shutdown written after
    it, and the app's link server goes on running: pytest then waits on it ("coroutine
    'AioServer.shutdown' was never awaited", seen 2026-12-13 as a suite that hung for hours).
    The body's error is held here, the lifespan ends as it does after a body that passed, and
    the error is raised once the hub has stopped.
    """
    failed: BaseException | None = None
    async with app.router.lifespan_context(app):
        try:
            yield app
        except BaseException as error:  # raised again below, once the hub has stopped
            failed = error
    if failed is not None:
        raise failed


async def _each(records: list[ContextualRecord]) -> AsyncIterator[ContextualRecord]:
    for record in records:
        yield record


async def register_over_grpc(
    app: FastAPI, manifest: AdapterManifest, records: Iterable[ContextualRecord] = ()
) -> str:
    """Register ``manifest`` at the running hub app's gRPC Register, the one door a module
    registers by (A-1, FB-123), over a real channel to the app's own link server: the hub's one
    decision admits it, or refuses it with its cause (raised as ``RegistrationRefusedError``).
    With ``records``, the module then starts and streams them on that session, as a module
    sends records. Returns the session id.

    The app was built in :data:`LINK_SERVER`'s environment and runs (:func:`running`).
    """
    admissions = app.state.adapter_registry.admissions
    presenting = presenting_for(manifest.adapter_id, admissions.specs, releases=admissions.releases)
    channel = GrpcChannel(f"localhost:{app.state.grpc_server.port}")
    await channel.connect()
    try:
        client = SpokeClient(channel=channel, presenting=presenting)
        session_id = await client.register(manifest)
        sent = list(records)
        if sent:
            await client.configure({})
            await client.start()
            await client.stream_records(_each(sent))
        return session_id
    finally:
        await channel.close()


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


def mes_presenting(adapter_id: str = "forge-mes") -> Presentation:
    """What a module presents to a hub built on :func:`hub_admissions` (forge-mes's approved
    copies): forge-mes's own specs, read where that hub finds them; for another id, the
    presentation of a module the hub has no specs of."""
    return presenting_for(adapter_id, specs_of("forge-mes"))


def mes_agreement(adapter_id: str = "forge-mes") -> dict[str, Any]:
    """:func:`mes_presenting` as a Register carries it, for a test that calls the hub's register
    path without the SDK."""
    return mes_presenting(adapter_id).wire()


def hub_admissions(*modules: str) -> Admissions:
    """A hub's decision on approved copies of these modules' specs (``forge-mes`` by default),
    holding the test run's approved copy of the tree's release."""
    return Admissions(specs_of(*(modules or ("forge-mes",))), releases=releases_for_tests())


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


def curation_admission(*admissions: Admission) -> Callable[[str], Awaitable[Admission]]:
    """The hub's admission check, for a curation app a test builds outside a hub app: a registry
    holding these admissions answers it with the module's admission, and any other module is
    refused ``not-admitted`` as the hub answers it, with a 409 that names the cause (FB-256)."""
    from fastapi import HTTPException

    from forge_hub.admission import AdmissionRefused
    from forge_hub.api.registry import AdapterRegistry

    registry = AdapterRegistry()
    for admission in admissions:
        registry.register(admission)

    async def check(adapter_id: str) -> Admission:
        try:
            return registry.require_admitted(adapter_id, Door.CURATE)
        except AdmissionRefused as refused:
            detail = {"cause": refused.cause, "message": str(refused)}
            raise HTTPException(409, detail=detail) from refused

    return check


async def curation_refusal(admission: Admission, not_in: NotInRelease) -> None:
    """The hub's answer to a curated record that holds a value its module's agreed release does
    not define, for a curation app a test builds outside a hub app: 409 naming
    ``value-not-in-release`` (FB-428). The hub app also notes it in its admission record."""
    from fastapi import HTTPException

    detail = {"cause": "value-not-in-release", "message": f"value-not-in-release: {not_in}"}
    raise HTTPException(409, detail=detail) from not_in
