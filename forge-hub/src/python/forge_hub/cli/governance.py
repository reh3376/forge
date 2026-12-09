"""Spec integrity and conformance runs from the command line (FB-021, FB-083).

    forge governance specs [--root DIR] [--pending]     hash state of every spec
    forge governance stamp SPEC --by WHO --reason TEXT   re-hash after an edit
    forge governance approve SPEC --by WHO               the owner's approval
    forge governance run FRAMEWORK TARGET                one framework's checks on one spec

``stamp`` wraps :func:`forge_core.fxts.shared.runner.add_spec_hash`: it
recomputes the content hash, pushes the old one into ``change_history``
and leaves the spec ``pending_review`` with no approver.  ``approve`` wraps
:func:`approve_spec_hash` and refuses when the stored hash no longer covers
the content, so an approval always attests to exactly what is in the file.

Only the spec owner approves, on their own word; the command records the
name given to ``--by`` and nothing else, so it must be the owner who runs
it (see ``forge-core/docs/facts-developer-guide.md``).

Writes replace only the top-level ``integrity`` block in the file: the rest
keeps its bytes (key order, line wrapping, escaping), so the review diff of
an approval is the approval.

``run`` takes the framework (``fats``, ``facts``, ``fvts``, ``ftts``, ``fmts``, ``futs``) and a
target that is either a spec file or the id the framework checks identity
against (endpoint path, ``adapter_id``, ``view_id``, ``transport_id``,
``module_id``); an
id is looked up in the framework's spec directory.  The runner gets the
packaged schema, and the report prints as text or JSON (``--format``,
``--output``).  Exit status 1 when a check fails.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any

import typer

import forge_core.fxts as _fxts
from forge_core import c14n, contract
from forge_core.fxts import locations
from forge_core.fxts.shared import gaps as accepted_gaps
from forge_core.fxts.shared import schemas
from forge_core.fxts.shared.runner import (
    RunOutcome,
    add_spec_hash,
    approve_spec_hash,
    compute_spec_hash,
    verify_spec_hash,
)
from forge_hub import fxts as hub_fxts

if TYPE_CHECKING:
    from collections.abc import Callable

    from forge_core.fxts.shared.runner import FxTSReport, FxTSRunner

#: The frameworks, in forge-core. As a root handed to ``spec_files`` it means the real tree:
#: every ``fxts`` folder of the hub and the modules. Any other root is a self-contained tree
#: of ``<framework>/specs/*.json`` with its own ``lists``.
SPEC_ROOT = Path(_fxts.__file__).resolve().parent
#: ``forge-hub/fxts``: every ``<framework>/*.json`` under it is a spec of the hub's own (A-3).
HUB_FXTS = hub_fxts.FXTS_DIR
#: The governed lists have a schema of their own, released like a framework's (FB-234).
LISTS = "lists"
#: The checkout; the FTTS spec lives in its top-level ``specs/``.
REPO_ROOT = Path(__file__).resolve().parents[5]

#: Who or what made a change (the FACTS schema's ``change_history[].source``).
#: Exit code of ``forge governance run`` when nothing failed and a check did not run or is
#: waived. 1 is a failure; 2 is the command line's own usage error.
EXIT_INCOMPLETE = 3

CHANGE_SOURCES = ("manual", "ci", "agent", "spec_update")
CHANGE_TYPES = ("structural", "content", "config")

_INTEGRITY_MARKER = '\n  "integrity": '


def utc_stamp(now: datetime | None = None) -> str:
    """Second-precision UTC timestamp in the ``...Z`` form the specs use."""
    return (now or datetime.now(UTC)).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_spec(path: Path) -> tuple[str, dict[str, Any]]:
    """A governed document's text and its value, read by the hash form's strict reader (the
    admission record's section 13). A document the form refuses raises
    :class:`forge_core.c14n.Refused`, a ``ValueError`` that names its cause."""
    text = path.read_text(encoding="utf-8")
    return text, c14n.read(text.encode("utf-8")).value


def render_integrity(text: str, integrity: dict[str, Any]) -> str:
    """Return ``text`` with its top-level ``integrity`` block replaced.

    The block is located textually (a two-space-indented top-level key, as
    every spec is written) and re-serialised in the file's own escaping
    style; nothing outside it changes.  A file without such a key is
    re-dumped whole.
    """
    ensure_ascii = text.isascii()
    if text.count(_INTEGRITY_MARKER) == 1:
        start = text.index(_INTEGRITY_MARKER) + len(_INTEGRITY_MARKER)
        _, end = json.JSONDecoder().raw_decode(text, start)
        block = json.dumps(integrity, indent=2, ensure_ascii=ensure_ascii).replace("\n", "\n  ")
        return text[:start] + block + text[end:]
    spec = json.loads(text)
    spec["integrity"] = integrity
    return json.dumps(spec, indent=2, ensure_ascii=ensure_ascii) + "\n"


def write_integrity(path: Path, text: str, integrity: dict[str, Any]) -> None:
    path.write_text(render_integrity(text, integrity), encoding="utf-8")


def spec_dirs(framework: str) -> tuple[Path, ...]:
    """Every folder that holds specs of one framework: the hub's own and each module's."""
    return tuple(locations.spec_dirs(framework))


def spec_files(root: Path) -> list[Path]:
    """Every governed file: each framework's specs, and the governed lists (FB-153)."""
    in_frameworks = sorted(root.glob("*/specs/*.json"))
    if root != SPEC_ROOT:  # any other root is self-contained
        return in_frameworks + sorted((root / "lists").glob("*.list.json"))
    # The real tree: a spec lies in the fxts folder of what it describes, the lists in the
    # contract.
    specs = sorted(
        [file for folder in locations.fxts_folders() for file in folder.glob("*/*.json")],
        key=lambda path: (framework_dir_of(path).name, path.name),
    )
    return specs + sorted(contract.LISTS_DIR.glob("*.list.json"))


def framework_dir_of(spec_file: Path) -> Path:
    """The folder named after the framework a spec file lies in, in either layout:
    ``<framework>/specs/<file>`` (forge-core) or ``fxts/<framework>/<file>`` (A-3)."""
    folder = spec_file.resolve().parent
    return folder.parent if folder.name == "specs" else folder


def schema_dir_of(spec_file: Path) -> Path | None:
    """The schema directory of the framework a spec file belongs to, when it has a registry."""
    framework = framework_dir_of(spec_file)
    own = spec_file.resolve().parent / "schema"  # a governed list: the schema is beside it
    for candidate in (own, framework / "schema", contract.schema_dir(framework.name)):
        if (candidate / schemas.REGISTRY_NAME).is_file():
            return candidate
    return None


def schema_record(spec_file: Path, spec: dict[str, Any]) -> dict[str, str]:
    """``schema_version`` and ``schema_hash`` for a spec's integrity block (D-14, F-10).

    Empty for a spec outside a framework with registered schema versions. A spec that
    names a version that is not registered is refused: there is nothing to record.
    """
    schema_dir = schema_dir_of(spec_file)
    if schema_dir is None:
        return {}
    declared = spec.get("spec_version")
    row = schemas.find(schema_dir, declared) if isinstance(declared, str) else None
    if row is None:
        known = ", ".join(v.version for v in schemas.versions(schema_dir))
        typer.echo(
            f"{spec_file.name}: spec_version {declared!r} is not a registered "
            f"{schema_dir.parent.name} schema version (registered: {known})."
        )
        raise typer.Exit(code=1)
    return {"schema_version": row.version, "schema_hash": row.schema_hash}


def describe(path: Path) -> dict[str, Any] | None:
    """One row for ``specs``; ``None`` for a file without an integrity block. A file that
    cannot be read, or that the hash form refuses, is a row that says so with the cause: it
    is never left out of the listing in silence."""
    framework = "lists" if path.parent.name == "lists" else framework_dir_of(path).name
    try:
        _, spec = load_spec(path)
    except (OSError, ValueError) as exc:
        return {
            "framework": framework,
            "spec": path.name,
            "hash_state": "refused",
            "approved_by": "",
            "approved_at": "",
            "verified": False,
            "spec_hash": "",
            "path": path,
            "refused": str(exc),
        }
    integrity = spec.get("integrity")
    if not isinstance(integrity, dict):
        return None
    verified, _ = verify_spec_hash(spec)
    return {
        "framework": framework,
        "spec": path.name,
        "hash_state": integrity.get("hash_state") or "unknown",
        "approved_by": integrity.get("approved_by") or "",
        "approved_at": integrity.get("approved_at") or "",
        "verified": verified,
        "spec_hash": integrity.get("spec_hash") or "",
        "path": path,
        "refused": "",
    }


def _short(digest: str) -> str:
    return digest[:12] if digest else "-"


# -- commands ---------------------------------------------------------------


def specs(
    root: Annotated[
        Path | None,
        typer.Option("--root", help="Root holding <framework>/specs/ (default: forge's own)"),
    ] = None,
    pending: Annotated[
        bool, typer.Option("--pending", help="Only specs whose hash is not approved")
    ] = False,
) -> None:
    """List every spec's hash state, approver and whether the hash still verifies."""
    rows = [row for p in spec_files(root or SPEC_ROOT) if (row := describe(p)) is not None]
    if pending:
        rows = [r for r in rows if r["hash_state"] != "approved" or not r["approved_by"]]
    if not rows:
        typer.echo("No specs with an integrity block found." if not pending else "Nothing pending.")
        return
    width = max(len(r["spec"]) for r in rows)
    typer.echo(
        f"{'FRAMEWORK':<9} {'SPEC':<{width}} {'STATE':<15} {'HASH':<13} {'OK':<3} APPROVED BY"
    )
    for r in rows:
        ok = {True: "yes", False: "NO", None: "-"}[r["verified"]]
        approver = f"{r['approved_by']} {r['approved_at']}".strip() or r["refused"] or "-"
        typer.echo(
            f"{r['framework']:<9} {r['spec']:<{width}} {r['hash_state']:<15} "
            f"{_short(r['spec_hash']):<13} {ok:<3} {approver}"
        )
    read = [r for r in rows if not r["refused"]]
    waiting = sum(1 for r in read if r["hash_state"] != "approved" or not r["approved_by"])
    broken = sum(1 for r in read if r["verified"] is False)
    summary = f"{len(rows)} spec(s): {waiting} awaiting approval, {broken} with a hash mismatch."
    if len(read) < len(rows):
        summary += f" {len(rows) - len(read)} not read: refused, with the cause in its row."
    typer.echo(summary)


def stamp(
    spec_file: Annotated[Path, typer.Argument(help="Spec file to re-hash")],
    by: Annotated[str, typer.Option("--by", help="Who made the change (agent id or user)")],
    reason: Annotated[str, typer.Option("--reason", help="What changed and why (FB-nnn: ...)")],
    source: Annotated[
        str, typer.Option("--source", help="manual | ci | agent | spec_update")
    ] = "manual",
    change_type: Annotated[
        str, typer.Option("--change-type", help="structural | content | config")
    ] = "content",
) -> None:
    """Recompute the hash after an edit: history entry, ``pending_review``, no approver."""
    if source not in CHANGE_SOURCES:
        raise typer.BadParameter(f"--source must be one of {', '.join(CHANGE_SOURCES)}")
    if change_type not in CHANGE_TYPES:
        raise typer.BadParameter(f"--change-type must be one of {', '.join(CHANGE_TYPES)}")
    if not spec_file.exists():
        typer.echo(f"Spec file not found: {spec_file}")
        raise typer.Exit(code=1)
    text, spec = load_spec(spec_file)
    integrity = spec.get("integrity") or {}
    old_hash = integrity.get("spec_hash") or ""
    new_hash = compute_spec_hash(spec)
    record = schema_record(spec_file, spec)
    if old_hash == new_hash:
        if record and any(integrity.get(key) != value for key, value in record.items()):
            # The record of the schema is not part of the hashed content: adding it to a
            # spec whose content is unchanged leaves its state and its approval as they are.
            integrity.update(record)
            write_integrity(spec_file, text, integrity)
            typer.echo(
                f"{spec_file.name}: content unchanged; now records schema "
                f"{record['schema_version']} ({_short(record['schema_hash'])})."
            )
            return
        typer.echo(
            f"{spec_file.name}: unchanged, hash {_short(old_hash)} already covers the content "
            f"(state {integrity.get('hash_state') or 'unknown'})."
        )
        return
    add_spec_hash(spec, source=source, changed_by=by, change_type=change_type, reason=reason)
    integrity = spec["integrity"]
    integrity.update(record)
    integrity["hash_state"] = "pending_review"
    integrity.pop("approved_by", None)
    integrity.pop("approved_at", None)
    if old_hash:  # add_spec_hash put the new entry first
        integrity["change_history"][0]["changed_at"] = utc_stamp()
    write_integrity(spec_file, text, integrity)
    typer.echo(
        f"{spec_file.name}: {_short(old_hash)} -> {_short(new_hash)} by {by}; pending_review. "
        f"Owner approves with: forge governance approve {spec_file} --by <owner>"
    )


def approve(
    spec_file: Annotated[Path, typer.Argument(help="Spec file to approve")],
    by: Annotated[str, typer.Option("--by", help="The approving owner (recorded as approved_by)")],
) -> None:
    """Approve the spec's current hash. Refused when the hash no longer covers the content."""
    if not spec_file.exists():
        typer.echo(f"Spec file not found: {spec_file}")
        raise typer.Exit(code=1)
    if not by.strip():
        raise typer.BadParameter("--by must name the approver")
    text, spec = load_spec(spec_file)
    integrity = spec.get("integrity") or {}
    if not integrity.get("spec_hash"):
        typer.echo(f"{spec_file.name}: no spec_hash to approve; stamp it first.")
        raise typer.Exit(code=1)
    verified, message = verify_spec_hash(spec)
    if not verified:
        typer.echo(
            f"{spec_file.name}: refused. {message} "
            f"Re-stamp first: forge governance stamp {spec_file} --by <who> --reason <why>"
        )
        raise typer.Exit(code=1)
    schema_dir = schema_dir_of(spec_file)
    if schema_dir is not None:
        problem = schemas.spec_schema_problem(schema_dir, spec)
        if problem:
            typer.echo(f"{spec_file.name}: refused. {problem}")
            raise typer.Exit(code=1)
    if integrity.get("hash_state") == "approved" and integrity.get("approved_by") == by:
        typer.echo(
            f"{spec_file.name}: already approved by {by} at {integrity.get('approved_at') or '?'}."
        )
        return
    approve_spec_hash(spec, approved_by=by)
    integrity = spec["integrity"]
    integrity["approved_at"] = utc_stamp()
    write_integrity(spec_file, text, integrity)
    typer.echo(
        f"{spec_file.name}: hash {_short(integrity['spec_hash'])} approved by {by} "
        f"at {integrity['approved_at']}."
    )


# -- run --------------------------------------------------------------------


def _fats_runner(schema: Path) -> FxTSRunner:
    from forge_core.fxts.fats.runners.fats_runner import FATSRunner

    return FATSRunner(schema_path=schema)


def _facts_runner(schema: Path) -> FxTSRunner:
    from forge_core.fxts.facts.runners.facts_runner import FACTSRunner

    return FACTSRunner(schema_path=schema)


def _fvts_runner(schema: Path) -> FxTSRunner:
    from forge_core.fxts.fvts.runners.fvts_runner import FVTSRunner

    return FVTSRunner(schema_path=schema)


def _ftts_runner(schema: Path) -> FxTSRunner:
    from forge_core.fxts.ftts.runners.ftts_runner import FTTSRunner

    return FTTSRunner(schema_path=schema)


def _futs_runner(schema: Path) -> FxTSRunner:
    from forge_core.fxts.futs.runners.futs_runner import FUTSRunner

    return FUTSRunner(schema_path=schema)


def _fmts_runner(schema: Path) -> FxTSRunner:
    from forge_core.fxts.fmts.runners.fmts_runner import FMTSRunner
    from forge_hub import conformance

    return FMTSRunner(schema_path=schema, conformance_kit=conformance)


@dataclass(frozen=True)
class Framework:
    """How the CLI finds, identifies and runs one framework's specs."""

    label: str
    specs_dirs: tuple[Path, ...]  # every folder that holds its specs (``spec_dirs``)
    pattern: str
    schema: Path
    identity: tuple[str, ...]  # path of the id the runner checks the target against
    make_runner: Callable[[Path], FxTSRunner]
    live: bool  # the runner takes a ``live`` flag
    #: Fields that, before the identity, make a spec one of a kind in its framework: an
    #: API spec is a method and a path (FB-268). Empty when the identity alone is unique.
    qualifiers: tuple[tuple[str, ...], ...] = ()
    #: The file name a spec must have, from its own fields (``{a.b}`` is a field path);
    #: empty where no rule holds (the API specs are named by hand).
    file_name: str = ""

    @property
    def name(self) -> str:
        return self.label.lower()


FRAMEWORKS: dict[str, Framework] = {
    "fats": Framework(
        "FATS",
        spec_dirs("fats"),
        "*.json",
        contract.schema_path("fats"),
        ("endpoint",),
        _fats_runner,
        live=True,
        qualifiers=(("method",),),
    ),
    "facts": Framework(
        "FACTS",
        spec_dirs("facts"),
        "*.facts.json",
        contract.schema_path("facts"),
        ("adapter_identity", "adapter_id"),
        _facts_runner,
        live=True,
        file_name="{adapter_identity.adapter_id}.facts.json",
    ),
    "fvts": Framework(
        "FVTS",
        spec_dirs("fvts"),
        "*.fvts.json",
        contract.schema_path("fvts"),
        ("view_identity", "view_id"),
        _fvts_runner,
        live=False,
        file_name="{view_identity.owner_module}.fvts.json",
    ),
    "ftts": Framework(
        "FTTS",
        spec_dirs("ftts"),
        "*.ftts.json",
        contract.schema_path("ftts"),
        ("transport_identity", "transport_id"),
        _ftts_runner,
        live=True,
        file_name="{transport_identity.transport_id}.ftts.json",
    ),
    "futs": Framework(
        "FUTS",
        spec_dirs("futs"),
        "*.futs.json",
        contract.schema_path("futs"),
        ("identity", "id"),
        _futs_runner,
        live=False,
        file_name="{identity.id}.{spec_kind}.futs.json",
    ),
    "fmts": Framework(
        "FMTS",
        spec_dirs("fmts"),
        "*.fmts.json",
        contract.schema_path("fmts"),
        ("module_identity", "module_id"),
        _fmts_runner,
        live=False,
        file_name="{module_identity.module_id}.fmts.json",
    ),
}


def framework_specs(
    framework: Framework, directories: tuple[Path, ...] | None = None
) -> list[Path]:
    """The spec files of one framework, from every folder that holds them, by file name."""
    found = [
        file
        for directory in (directories or framework.specs_dirs)
        for file in directory.glob(framework.pattern)
        if locations.is_spec_name(framework.name, file.name)
    ]
    return sorted(found, key=lambda path: path.name)


def identity_of(spec: dict[str, Any], path: tuple[str, ...]) -> str:
    node: Any = spec
    for key in path:
        node = node.get(key) if isinstance(node, dict) else None
    return node if isinstance(node, str) else ""


def key_of(spec: dict[str, Any], framework: Framework) -> str:
    """What makes a spec one of a kind in its framework: its qualifiers, then its identity.
    ``GET /v1/schemas`` for an API spec, the id alone for the others (FB-268)."""
    parts = [identity_of(spec, path) for path in (*framework.qualifiers, framework.identity)]
    return " ".join(part for part in parts if part)


def expected_file_name(spec: dict[str, Any], framework: Framework) -> str:
    """The file name the framework's rule gives this spec; empty where there is no rule."""
    if not framework.file_name:
        return ""
    return re.sub(
        r"\{([a-z_.]+)\}",
        lambda field: identity_of(spec, tuple(field.group(1).split("."))),
        framework.file_name,
    )


class AmbiguousSpecError(LookupError):
    """An id that more than one spec has: the lookup names them and picks none (FB-268)."""


def resolve_spec(
    framework: Framework, target: str, specs_dir: Path | None = None
) -> tuple[Path, dict[str, Any], str]:
    """``(file, spec, id)`` for a target that is a spec file or an id.

    A file is taken as is and its id read from the spec.  An id is matched
    against the identity field of every spec in the directory.
    """
    path = Path(target)
    if path.is_file():
        spec = c14n.read_path(path).value
        return path, spec, identity_of(spec, framework.identity) or path.stem
    directories = (specs_dir,) if specs_dir else framework.specs_dirs
    found: list[tuple[Path, dict[str, Any]]] = []
    unread: list[str] = []
    for file in framework_specs(framework, directories):
        try:
            spec = c14n.read_path(file).value
        except ValueError as exc:
            unread.append(f"{file.name}: {exc}")
            continue
        if target in (key_of(spec, framework), identity_of(spec, framework.identity)):
            found.append((file, spec))
    if len(found) == 1:
        file, spec = found[0]
        return file, spec, identity_of(spec, framework.identity)
    if found:
        names = ", ".join(f"{key_of(spec, framework)} ({file.name})" for file, spec in found)
        msg = (
            f"'{target}' is {len(found)} {framework.label} specs: {names}. "
            "Name one by its full id, or pass its file."
        )
        raise AmbiguousSpecError(msg)
    where = ", ".join(str(directory) for directory in directories)
    msg = f"no {framework.label} spec for '{target}' in {where} (pass a spec file instead)"
    if unread:
        # The spec asked for may be one of these: it is never reported as absent in silence.
        msg += f". Not read, so not looked at: {'; '.join(unread)}"
    raise FileNotFoundError(msg)


async def run_framework(
    name: str, target: str, *, specs_dir: Path | None = None, live: bool = False
) -> FxTSReport:
    """Run one framework's checks on one spec; the report names the file it ran."""
    framework = FRAMEWORKS[name]
    file, spec, ident = resolve_spec(framework, target, specs_dir)
    # The spec is validated against the schema version it declares (D-14, Q-5).
    runner = framework.make_runner(schemas.schema_for_spec(framework.schema.parent, spec))
    kwargs: dict[str, Any] = {"spec": spec}
    if framework.live:
        kwargs["live"] = live
    report = await runner.run(target=ident, **kwargs)
    report.metadata["spec_file"] = str(file)
    return report


def emit_report(report: FxTSReport, fmt: str, output: Path | None) -> None:
    """Print the report (text or JSON) and optionally write the JSON to ``output``."""
    if output is not None:
        output.write_text(report.to_json() + "\n", encoding="utf-8")
    if fmt == "json":
        typer.echo(report.to_json())
        return
    typer.echo(report.summary())
    if not report.verdicts:
        typer.echo("\nNo check ran: a run that checked nothing has shown nothing.")
    if report.failures:
        typer.echo("\nFailed checks:")
        for v in report.failures:
            typer.echo(f"  [{v.status}] {v.check_id}: {v.message}")
            for violation in v.violations:
                typer.echo(f"    -> {violation.field}: {violation.message}")
    # A check that did not run, or that a waiver switches off, is named on every run
    # and is never folded into "passed" (D-14, F-7; FB-265).
    for title, verdicts in (("Not run", report.not_run), ("Waived", report.waived)):
        if verdicts:
            typer.echo(f"\n{title}:")
            for v in verdicts:
                typer.echo(f"  [{v.status}] {v.check_id}: {v.message}")
    if report.outcome is RunOutcome.PASS:
        typer.echo("All checks ran and passed.")
    elif report.outcome is RunOutcome.INCOMPLETE:
        unobserved = len(report.not_run) + len(report.waived)
        typer.echo(
            f"\nNo check failed, but {unobserved} did not run or are waived: "
            "this run does not show that the spec is met."
        )
    if output is not None:
        typer.echo(f"JSON report written to {output}")


# -- schema versions (D-14 Q-5, FB-151) ---------------------------------------


def _framework_schema_dir(name: str) -> Path:
    key = name.lower()
    if key == LISTS:
        return contract.LISTS_DIR / "schema"
    if key not in FRAMEWORKS:
        known = ", ".join([*FRAMEWORKS, LISTS])
        raise typer.BadParameter(f"unknown framework '{name}' (known: {known})")
    return FRAMEWORKS[key].schema.parent


def schema_rows(names: list[str] | None = None) -> list[dict[str, Any]]:
    """One row per registered schema version, with how many specs are written against it."""
    rows: list[dict[str, Any]] = []
    for name in names or [*sorted(FRAMEWORKS), LISTS]:
        schema_dir = _framework_schema_dir(name)
        head = schemas.latest(schema_dir)
        counts: dict[str, int] = {}
        if name == LISTS:
            written = sorted(contract.LISTS_DIR.glob("*.list.json"))
        else:
            written = framework_specs(FRAMEWORKS[name])
        for file in written:
            declared = c14n.read_path(file).value.get("spec_version", "")
            counts[declared] = counts.get(declared, 0) + 1
        rows.extend(
            {
                "framework": name,
                "version": row.version,
                "current": head is not None and row.version == head.version,
                "step": row.step,
                "hash_state": row.hash_state,
                "approved_by": row.approved_by,
                "approved_at": row.approved_at,
                "schema_hash": row.schema_hash,
                "specs": counts.get(row.version, 0),
                "summary": row.summary,
            }
            for row in schemas.versions(schema_dir)
        )
    return rows


def schema_problems(names: list[str] | None = None) -> list[str]:
    return [
        problem
        for name in names or [*sorted(FRAMEWORKS), LISTS]
        for problem in schemas.registry_problems(_framework_schema_dir(name))
    ]


def schemas_command(
    framework: Annotated[
        str | None, typer.Argument(help="One framework (default: every framework)")
    ] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Machine-readable output")] = False,
) -> None:
    """List every schema version: step, approval state, hash, and the specs written against it."""
    names = None
    if framework:
        _framework_schema_dir(framework)
        names = [framework.lower()]
    rows = schema_rows(names)
    problems = schema_problems(names)
    if as_json:
        typer.echo(json.dumps({"versions": rows, "problems": problems}, indent=2))
    else:
        typer.echo(
            f"{'FRAMEWORK':<9} {'VERSION':<9} {'STEP':<9} {'STATE':<15} {'HASH':<13} "
            f"{'SPECS':<5} APPROVED"
        )
        for r in rows:
            mark = "*" if r["current"] else " "
            approver = f"{r['approved_by']} {r['approved_at']}".strip() or "-"
            typer.echo(
                f"{r['framework']:<9} {r['version'] + mark:<9} {r['step']:<9} "
                f"{r['hash_state']:<15} {_short(r['schema_hash']):<13} {r['specs']:<5} {approver}"
            )
        waiting = sum(1 for r in rows if r["hash_state"] == "pending_review")
        typer.echo(
            f"{len(rows)} version(s), * is current: {waiting} awaiting approval, "
            f"{len(problems)} problem(s)."
        )
        for problem in problems:
            typer.echo(f"  PROBLEM {problem}")
    if problems:
        raise typer.Exit(code=1)


def _version_row(schema_dir: Path, version: str) -> schemas.SchemaVersion:
    row = schemas.find(schema_dir, version)
    if row is None:
        known = ", ".join(v.version for v in schemas.versions(schema_dir)) or "none"
        typer.echo(
            f"{schema_dir.parent.name} has no schema version {version} (registered: {known})"
        )
        raise typer.Exit(code=1)
    return row


def schema_diff(
    framework: Annotated[str, typer.Argument(help="fats | facts | fvts | ftts | fmts | futs")],
    old: Annotated[str, typer.Argument(help="The earlier version, e.g. 0.1.0")],
    new: Annotated[
        str | None,
        typer.Argument(help="The later version (default: the schema file as it is now)"),
    ] = None,
) -> None:
    """Show what changed between two schema versions and the version step each change needs."""
    schema_dir = _framework_schema_dir(framework)
    before = _version_row(schema_dir, old).load()
    if new is None:
        after = c14n.read_path(schemas.current_file(schema_dir)).value
        label = "the working file"
    else:
        after = _version_row(schema_dir, new).load()
        label = new
    changes = schemas.diff(before, after)
    if not changes:
        typer.echo(f"{framework} {old} -> {label}: no difference beyond the version.")
        return
    for change in changes:
        typer.echo(f"  [{change.step:<5}] {change.path}: {change.what}")
    typer.echo(
        f"{framework} {old} -> {label}: {len(changes)} change(s); "
        f"they need a {schemas.needed_step(changes)} step."
    )


HUB_INDEX_PATH = HUB_FXTS / "README.md"


def render_hub_index() -> str:
    """The hub's index of its own governed files, from the files themselves (D-17 A-2, A-3)."""
    lines = [
        "# forge-hub: governed files",
        "",
        "Generated by `forge governance index` from the files it lists. Do not edit.",
        "",
        "The hub's own specs, one folder per framework. Each carries a hash, and only the",
        "owner approves one. The frameworks, their schemas and the governed lists are",
        "forge-core's: [`../../forge-core/fxts/README.md`](../../forge-core/fxts/README.md).",
    ]
    for name in sorted(FRAMEWORKS):
        framework = FRAMEWORKS[name]
        files = sorted((HUB_FXTS / name).glob(framework.pattern))
        if not files:
            continue
        lines += [
            "",
            f"## {framework.label}",
            "",
            "| Spec | Id | Format | State | Hash | Approved by |",
            "|---|---|---|---|---|---|",
        ]
        for file in files:
            _, spec = load_spec(file)
            integrity = spec.get("integrity", {})
            lines.append(
                f"| [`{file.name}`]({name}/{file.name}) "
                f"| `{key_of(spec, framework) or file.stem}` "
                f"| {spec.get('spec_version', '')} | {integrity.get('hash_state', '')} "
                f"| `{_short(integrity.get('spec_hash') or '')}` "
                f"| {integrity.get('approved_by') or ''} |"
            )
    return "\n".join(lines) + "\n"


def index_pages() -> list[tuple[Path, str]]:
    """Every generated index and the text it must have: forge-core's, then the hub's."""
    from forge_core.fxts import index

    return [(index.INDEX_PATH, index.render()), (HUB_INDEX_PATH, render_hub_index())]


def index_command(
    check: Annotated[
        bool, typer.Option("--check", help="Exit 1 when a page is stale; write nothing")
    ] = False,
) -> None:
    """Rewrite the generated indexes of governed files from the files themselves."""
    stale = 0
    for page, text in index_pages():
        shown = page.relative_to(REPO_ROOT) if page.is_relative_to(REPO_ROOT) else page
        current = page.is_file() and page.read_text(encoding="utf-8") == text
        if check:
            typer.echo(
                f"{shown}: {'current' if current else 'stale: run `forge governance index`'}"
            )
            stale += not current
            continue
        if not current:
            page.parent.mkdir(parents=True, exist_ok=True)
            page.write_text(text, encoding="utf-8")
        typer.echo(f"{shown}: {'current' if current else 'written'}")
    if stale:
        raise typer.Exit(code=1)


def schema_release(
    framework: Annotated[str, typer.Argument(help="fats | facts | fvts | ftts | fmts | futs")],
    summary: Annotated[str, typer.Option("--summary", help="What changed and why (FB-nnn: ...)")],
) -> None:
    """Register the edited schema file as a new version, awaiting the owner's approval.

    Raise the version in the file's ``$id`` and in ``spec_version`` first. The step the
    number declares must be at least the step the changes need.
    """
    schema_dir = _framework_schema_dir(framework)
    try:
        row = schemas.release(schema_dir, summary=summary, released_at=utc_stamp())
    except ValueError as exc:
        typer.echo(f"{framework}: refused. {exc}")
        raise typer.Exit(code=1) from exc
    typer.echo(
        f"{framework} {row.version}: released as a {row.step} step, hash "
        f"{_short(row.schema_hash)}, pending_review. Owner approves with: "
        f"forge governance schema-approve {framework} {row.version} --by <owner>"
    )


def schema_approve(
    framework: Annotated[str, typer.Argument(help="fats | facts | fvts | ftts | fmts | futs")],
    version: Annotated[str, typer.Argument(help="The version to approve, e.g. 0.2.0")],
    by: Annotated[str, typer.Option("--by", help="The approving owner (recorded as approved_by)")],
) -> None:
    """Approve one schema version's hash. The owner's command, on their word."""
    if not by.strip():
        raise typer.BadParameter("--by must name the approver")
    schema_dir = _framework_schema_dir(framework)
    try:
        row = schemas.approve(schema_dir, version, by=by, at=utc_stamp())
    except ValueError as exc:
        typer.echo(f"{framework} {version}: refused. {exc}")
        raise typer.Exit(code=1) from exc
    typer.echo(
        f"{framework} {row.version}: hash {_short(row.schema_hash)} approved by {by} "
        f"at {row.approved_at}."
    )


def framework_of(spec_file: Path) -> str | None:
    """The framework a spec file belongs to: by its directory, then by its name."""
    resolved = spec_file.resolve()
    for name, framework in FRAMEWORKS.items():
        if resolved.parent in {directory.resolve() for directory in framework.specs_dirs}:
            return name
    stem = spec_file.name.lower()
    return next((name for name in FRAMEWORKS if f".{name}." in stem or name in stem), None)


def validation_errors(spec: dict[str, Any], schema: dict[str, Any]) -> list[str]:
    import jsonschema

    validator = jsonschema.Draft202012Validator(schema)
    return [
        f"{'/'.join(str(part) for part in error.absolute_path) or '<root>'}: {error.message}"
        for error in sorted(validator.iter_errors(spec), key=lambda e: list(e.absolute_path))
    ]


def validate_spec(
    spec_file: Annotated[Path, typer.Argument(help="Path to the spec file to validate")],
    schema_version: Annotated[
        str | None,
        typer.Option(
            "--schema-version",
            help="Validate against this registered version instead of the one the spec declares",
        ),
    ] = None,
) -> None:
    """Validate a spec against the schema version it declares, or a named one."""
    if not spec_file.exists():
        typer.echo(f"Spec file not found: {spec_file}")
        raise typer.Exit(code=1)
    name = framework_of(spec_file)
    if name is None:
        typer.echo("Cannot determine framework from the file's directory or name.")
        raise typer.Exit(code=1)
    _, spec = load_spec(spec_file)
    schema_dir = FRAMEWORKS[name].schema.parent
    if schema_version is not None:
        schema_file = _version_row(schema_dir, schema_version).file
        against = schema_version
    else:
        schema_file = schemas.schema_for_spec(schema_dir, spec)
        against = c14n.read_path(schema_file).value.get("$id", "?")
    errors = validation_errors(spec, c14n.read_path(schema_file).value)
    if schema_version is not None:
        # The spec says which version it is written for; that one line is expected to differ.
        errors = [e for e in errors if not e.startswith("spec_version:")]
    if errors:
        typer.echo(f"[FAIL] {spec_file.name} against {name.upper()} schema {against}:")
        for error in errors:
            typer.echo(f"  -> {error}")
        raise typer.Exit(code=1)
    typer.echo(f"[PASS] {spec_file.name} conforms to {name.upper()} schema {against}.")


def migrate_spec(
    spec_file: Annotated[Path, typer.Argument(help="Spec file to move to a later schema version")],
    to: Annotated[str, typer.Option("--to", help="The registered schema version to move to")],
    by: Annotated[str, typer.Option("--by", help="Who made the change (agent id or user)")],
    reason: Annotated[
        str | None, typer.Option("--reason", help="Why (default: names the two versions)")
    ] = None,
    source: Annotated[
        str, typer.Option("--source", help="manual | ci | agent | spec_update")
    ] = "manual",
) -> None:
    """Move a spec to a later schema version: set ``spec_version``, validate, re-stamp.

    A spec that does not conform to the target version is left untouched and every
    violation is listed: those are the edits a major step asks of its author.
    """
    if not spec_file.exists():
        typer.echo(f"Spec file not found: {spec_file}")
        raise typer.Exit(code=1)
    name = framework_of(spec_file)
    if name is None:
        typer.echo("Cannot determine framework from the file's directory or name.")
        raise typer.Exit(code=1)
    schema_dir = FRAMEWORKS[name].schema.parent
    target = _version_row(schema_dir, to)
    text, spec = load_spec(spec_file)
    declared = str(spec.get("spec_version", ""))
    if declared == to:
        typer.echo(f"{spec_file.name}: already written against {name} {to}.")
        return
    if schemas.find(schema_dir, declared) and schemas.step_between(declared, to) is None:
        typer.echo(f"{spec_file.name}: refused. {to} is not later than {declared}.")
        raise typer.Exit(code=1)
    candidate = {**spec, "spec_version": to}
    errors = validation_errors(candidate, target.load())
    if errors:
        typer.echo(f"{spec_file.name}: does not conform to {name} {to}; nothing was changed:")
        for error in errors:
            typer.echo(f"  -> {error}")
        raise typer.Exit(code=1)
    needle = f'"spec_version": "{declared}"'
    if text.count(needle) != 1:
        typer.echo(f"{spec_file.name}: refused. Could not find its one spec_version line.")
        raise typer.Exit(code=1)
    spec_file.write_text(text.replace(needle, f'"spec_version": "{to}"'), encoding="utf-8")
    stamp(
        spec_file,
        by=by,
        reason=reason or f"schema {name} {declared} -> {to}",
        source=source,
        change_type="structural",
    )


# -- the gate (FB-266) ---------------------------------------------------------

#: The accepted gaps of this repository, beside the generated index of its specs. Not a
#: spec, not in the contract, not shipped: only the gate reads it.
GAPS_PATH = REPO_ROOT / "forge-core" / "fxts" / accepted_gaps.FILE_NAME
#: The permission an approval of an accepted gap needs. The command line has no check point
#: for it yet, and says so on every approval (BACKLOG FB-280).
GAP_APPROVE_SCOPE = "governance:gap:approve"


def accepted_checks(framework: str, spec: str, status: str) -> set[str]:
    """The checks of one governed spec that this repository's accepted gaps let through
    with this status: only entries the owner approved, whose backlog item is open. A file
    that cannot be read accepts nothing. A framework's own tests read this, so the gaps
    are written in one place (FB-266)."""
    from forge_core.fxts.fmts.runners.fmts_runner import load_backlog

    entries, problems = accepted_gaps.load(GAPS_PATH)
    if problems:
        return set()
    return accepted_gaps.accepted_checks(
        entries, load_backlog(REPO_ROOT), framework=framework, spec=spec, status=status
    )


@dataclass(frozen=True)
class GateRun:
    """One governed spec run through its framework's runner, for the gate."""

    framework: str
    spec: Path
    report: FxTSReport


async def gate_runs() -> list[GateRun]:
    """Every governed spec of every framework, through its real runner."""
    return [
        GateRun(name, file, await run_framework(name, str(file)))
        for name in sorted(FRAMEWORKS)
        for file in framework_specs(FRAMEWORKS[name])
    ]


def gate_findings(runs: list[GateRun]) -> list[accepted_gaps.Finding]:
    """Every check of every run that did not pass.

    A waived requirement is not a finding: the waiver is in the spec, which the owner
    approved, and a waiver in a spec that is not approved fails a check of its own. A run
    with no verdict at all is a finding that is never accepted.
    """
    from forge_core.fxts.shared.runner import VerdictStatus

    findings: list[accepted_gaps.Finding] = []
    for run in runs:
        name, spec = run.framework, run.spec.name
        if not run.report.verdicts:
            findings.append(
                accepted_gaps.Finding(
                    name, spec, f"{name}:run", accepted_gaps.NO_VERDICT, "no check ran"
                )
            )
        findings += [
            accepted_gaps.Finding(name, spec, v.check_id, str(v.status), v.message)
            for v in run.report.verdicts
            if v.status not in (VerdictStatus.PASS, VerdictStatus.WAIVED)
        ]
    return findings


def _shown(path: Path) -> Path:
    return path.relative_to(REPO_ROOT) if path.is_relative_to(REPO_ROOT) else path


#: A JSON file elsewhere larger than this is not read for a spec's hash: no spec is this big.
STRAY_SCAN_LIMIT = 2_000_000


def repository_files(repo_root: Path = REPO_ROOT) -> list[str]:
    """Every file a commit could hold: tracked, and new but not ignored, from git.

    Git is the one source of what is in the repository, and of what is ignored. A checkout
    without git cannot be checked, and says so (FB-268: a walk of the folders would see
    ignored files, unless it copied the ignore rules).
    """
    import subprocess

    try:
        done = subprocess.run(
            [
                "git",
                "-C",
                str(repo_root),
                "ls-files",
                "--cached",
                "--others",
                "--exclude-standard",
                "-z",
            ],
            capture_output=True,
            check=False,
        )
    except OSError as exc:
        raise GovernanceError(f"cannot list the repository's files: {exc}") from exc
    if done.returncode != 0:
        cause = done.stderr.decode(errors="replace").strip().splitlines() or ["no message"]
        raise GovernanceError(f"cannot list the repository's files with git: {cause[0]}")
    return sorted(p for p in done.stdout.decode().split("\0") if p)


class GovernanceError(RuntimeError):
    """The gate cannot look at what it must: it fails, with this as its cause."""


def _carries_a_spec_hash(path: Path) -> bool:
    if path.suffix != ".json" or path.stat().st_size > STRAY_SCAN_LIMIT:
        return False
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    integrity = document.get("integrity") if isinstance(document, dict) else None
    return isinstance(integrity, dict) and bool(integrity.get("spec_hash"))


def closed_set_problems(repo_root: Path = REPO_ROOT, files: list[str] | None = None) -> list[str]:
    """Every governed folder holds only governed kinds, and nothing governed lies elsewhere.

    A file in a governed folder that no rule names is refused; so is a spec or a governed
    list outside them, found by its name or by the spec's hash it carries. Test fixtures
    under ``tests/**/fixtures/`` are samples and are left alone. Each object schema's
    ``$id`` agrees with its file name and owner, and some view spec of its owner uses it.
    """
    problems: list[str] = []
    try:
        files = files if files is not None else repository_files(repo_root)
    except GovernanceError as exc:
        return [str(exc)]
    objects: dict[str, locations.Kind] = {}
    for rel in files:
        if "node_modules" in rel.split("/"):
            continue  # third-party code (FB-130), never a governed file
        kind = locations.kind_of(rel)
        if kind.name == "unknown":
            problems.append(
                f"{rel}: not a kind of file this governed folder may hold; move it, name it as "
                "its kind, or remove it"
            )
        elif kind.name == "stray" or (
            kind.name == "not-governed" and _carries_a_spec_hash(repo_root / rel)
        ):
            problems.append(
                f"{rel}: a governed file outside the governed folders; it belongs in the fxts "
                "folder of what it describes, or in tests/**/fixtures/ if it is a sample"
            )
        elif kind.name == "object-schema":
            objects[rel] = kind
    used = {
        str(entry.get("schema_path"))
        for name in ("fvts",)
        for file in framework_specs(FRAMEWORKS[name])
        for entry in load_spec(file)[1].get("data_bindings", {}).get("objects", [])
        if isinstance(entry, dict)
    }
    for rel, kind in sorted(objects.items()):
        stem = rel.rsplit("/", 1)[-1].removesuffix(".schema.json")
        entity, version = stem.rsplit(".", 1)
        want = f"forge://schemas/{kind.owner}/{entity}/{version}"
        try:
            found = c14n.read_path(repo_root / rel).value.get("$id")
        except (OSError, ValueError) as exc:
            problems.append(f"{rel}: not readable as JSON ({exc})")
            continue
        if found != want:
            problems.append(f"{rel}: its $id is {found!r}; its name and owner say {want!r}")
        if rel not in used:
            problems.append(f"{rel}: no view spec of {kind.owner} uses it; remove it or use it")
    return problems


def identity_problems() -> list[str]:
    """Within each framework, one spec per identity, and each file named by its rule."""
    problems: list[str] = []
    for name, framework in sorted(FRAMEWORKS.items()):
        seen: dict[str, str] = {}
        for file in framework_specs(framework):
            try:
                spec = load_spec(file)[1]
            except (OSError, ValueError) as exc:
                problems.append(f"{file.name}: not readable as JSON ({exc})")
                continue
            key = key_of(spec, framework)
            if not key:
                problems.append(
                    f"{name} {file.name}: it has no id ({'.'.join(framework.identity)})"
                )
            elif key in seen:
                problems.append(f"{name}: {seen[key]} and {file.name} are both '{key}'")
            else:
                seen[key] = file.name
            expected = expected_file_name(spec, framework)
            if expected and file.name != expected:
                problems.append(f"{name} {file.name}: its rule names it {expected}")
    return problems


def gate_problems() -> list[str]:
    """What is never accepted: a file out of place, two specs with one identity, a schema
    registry, a governed list or an index that is wrong."""
    from forge_core.fxts.shared import lists

    problems = [f"closed set: {problem}" for problem in closed_set_problems()]
    problems += [f"identity: {problem}" for problem in identity_problems()]
    problems += [f"schema registry: {problem}" for problem in schema_problems()]
    for name in lists.ALL_NAMES:
        problems += [f"governed list: {problem}" for problem in lists.load(name).problems]
    for page, text in index_pages():
        if not (page.is_file() and page.read_text(encoding="utf-8") == text):
            problems.append(f"{page.relative_to(REPO_ROOT)}: stale; run `forge governance index`")
    return problems


async def gate(
    gaps_path: Path | None = None, runs: list[GateRun] | None = None
) -> accepted_gaps.GateResult:
    """Run the whole gate on this repository and decide it (``accepted_gaps.judge``)."""
    from forge_core.fxts.fmts.runners.fmts_runner import load_backlog

    entries, file_problems = accepted_gaps.load(gaps_path or GAPS_PATH)
    return accepted_gaps.judge(
        gate_findings(runs if runs is not None else await gate_runs()),
        entries,
        load_backlog(REPO_ROOT),
        [*file_problems, *gate_problems()],
    )


def check_command() -> None:
    """The gate: every framework over every governed spec; exit 1 unless nothing is refused.

    A check that fails or did not run stops it unless an accepted gap covers it
    (`forge governance gaps`). So do an accepted gap that covers nothing, one whose
    backlog item is closed, and anything wrong with a schema registry, a governed list
    or a generated index.
    """
    import asyncio

    result = asyncio.run(gate())
    for problem in result.problems:
        typer.echo(f"PROBLEM  {problem}")
    for refusal in result.refused:
        typer.echo(f"REFUSED  {refusal.finding}: {refusal.why}")
        if refusal.finding.message:
            typer.echo(f"           {refusal.finding.message[:200]}")
    for gap in result.unused:
        typer.echo(
            f"UNUSED   {gap.id}: it covers nothing that was found; the gap is closed, "
            "remove the entry"
        )
    for gap, state in result.closed:
        typer.echo(f"CLOSED   {gap.id}: its backlog item {gap.backlog_item} is {state}")
    by_gap: dict[str, int] = {}
    for _, gap in result.accepted:
        by_gap[gap.id] = by_gap.get(gap.id, 0) + 1
    for gap_id, count in sorted(by_gap.items()):
        typer.echo(f"accepted {gap_id}: {count} finding(s)")
    if result.ok:
        typer.echo(
            f"Gate passed: {len(result.accepted)} finding(s), each covered by an accepted gap "
            f"({len(by_gap)} in {_shown(GAPS_PATH)}); nothing refused."
        )
        return
    typer.echo(
        f"Gate FAILED: {len(result.problems)} problem(s), {len(result.refused)} refused, "
        f"{len(result.unused)} unused, {len(result.closed)} with a closed item."
    )
    raise typer.Exit(code=1)


def gaps_command() -> None:
    """List the accepted gaps and whether the owner approved each as it is now."""
    entries, problems = accepted_gaps.load(GAPS_PATH)
    for problem in problems:
        typer.echo(f"PROBLEM  {problem}")
    for gap in entries:
        state = (
            f"approved by {gap.approval.by} {gap.approval.at}" if gap.approved else "NOT APPROVED"
        )
        typer.echo(
            f"{gap.id}: {gap.framework} {gap.spec} {gap.check} [{gap.status}] "
            f"until {gap.backlog_item}: {state}"
        )
    waiting = sum(1 for gap in entries if not gap.approved)
    typer.echo(f"{len(entries)} accepted gap(s): {waiting} awaiting the owner's approval.")
    if problems:
        raise typer.Exit(code=1)


def gap_approve(
    ids: Annotated[list[str], typer.Argument(help="The id of each entry to approve")],
    by: Annotated[str, typer.Option("--by", help="The approving owner (recorded on the entry)")],
) -> None:
    """Record the owner's approval of accepted gaps, each as it is now.

    Like `approve`, it records the name it is given and nothing else, so it must be the
    owner who runs it, or it is run on the owner's explicit word.
    """
    if not by.strip():
        typer.echo("--by names the approving owner; it cannot be empty.")
        raise typer.Exit(code=1)
    typer.echo(
        f"No permission check point is wired for {GAP_APPROVE_SCOPE} on the command line "
        "(FB-280): the name given to --by is recorded and nothing else."
    )
    entries, problems = accepted_gaps.load(GAPS_PATH)
    if problems:
        for problem in problems:
            typer.echo(f"PROBLEM  {problem}")
        raise typer.Exit(code=1)
    unknown = sorted(set(ids) - {gap.id for gap in entries})
    if unknown:
        typer.echo(f"No accepted gap with the id: {', '.join(unknown)}")
        raise typer.Exit(code=1)
    at = utc_stamp()
    document = c14n.read_path(GAPS_PATH).value
    for index, gap in enumerate(entries):
        if gap.id in ids:
            document["gaps"][index]["approval"] = gap.approved_by(by, at).approval.model_dump()
            typer.echo(f"{gap.id}: approved by {by.strip()} at {at}.")
    GAPS_PATH.write_text(
        json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


# -- what each framework's checks rest on (D-19, AE-1, AE-2) -------------------------

#: From weakest to strongest: what a property's checks can at best show about it.
EVIDENCE_ORDER = ("none", "self", "file", "artifact")


def _strongest(kinds: list[str]) -> str:
    return max(kinds, key=EVIDENCE_ORDER.index) if kinds else "none"


def evidence_table(runs: list[GateRun]) -> dict[str, dict[str, Any]]:
    """For each framework: every declared check with its kind and how often it observed
    something on the governed specs; and every unit its schema's marks divide a spec into
    (D-19, AE-3), with its mark, the strongest evidence any declared check could give it
    and the strongest one observed today. A unit's checks are those declared to cover it,
    a property above it or one below it."""
    from forge_core.fxts.shared import schemas

    table: dict[str, dict[str, Any]] = {}
    for name, framework in sorted(FRAMEWORKS.items()):
        runner = framework.make_runner(framework.schema)
        schema_dir = framework.schema.parent
        source = schemas.marks_version(schema_dir)
        if source is not None:
            units = schemas.mark_units(source.load())
            marks_from = f"{name} {source.version}"
        else:
            head = schemas.latest(schema_dir)
            units = schemas.mark_units(head.load(), honour_marks=False) if head else []
            marks_from = "no approved version: every top-level property is a claim"
        observed: dict[str, dict[str, int]] = {}
        for run in runs:
            if run.framework != name:
                continue
            for verdict in run.report.verdicts:
                declared = runner.declaration_of(verdict.check_id)
                key = declared.id if declared else verdict.check_id
                seen = observed.setdefault(key, {"observed": 0, "not_observed": 0})
                kind = verdict.evidence_kind or "none"
                seen["observed" if kind != "none" else "not_observed"] += 1
        checks = []
        for check in runner.declared_checks():
            seen = observed.get(check.id, {"observed": 0, "not_observed": 0})
            checks.append(
                {"id": check.id, "kind": str(check.kind), "covers": list(check.covers), **seen}
            )

        def touches(cover: str, unit: str) -> bool:
            return (
                cover == ""
                or cover == unit
                or unit.startswith(cover + "/")
                or cover.startswith(unit + "/")
            )

        by_unit: dict[str, dict[str, str]] = {}
        for unit, mark in units:
            touching = [c for c in checks if any(touches(p, unit) for p in c["covers"])]
            by_unit[unit] = {
                "mark": mark,
                "declared": _strongest([c["kind"] for c in touching]),
                "observed": _strongest([c["kind"] for c in touching if c["observed"]]),
            }
        table[name] = {"marks_from": marks_from, "checks": checks, "units": by_unit}
    return table


def evidence_command(
    framework: Annotated[
        str | None, typer.Argument(help="One framework (fats, facts, ...); all when left out")
    ] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Machine-readable output")] = False,
) -> None:
    """What each framework's checks rest on: the spec itself, another file, or the real thing.

    Runs every governed spec as the gate does (no live checks), and shows each declared
    check with its kind and whether it observed anything, then each top-level property of
    the framework's schema with its mark, the strongest evidence a check could give it and
    the strongest it got today (D-19, AE-1 to AE-3).
    """
    import asyncio

    if framework is not None and framework not in FRAMEWORKS:
        typer.echo(f"Unknown framework '{framework}' ({', '.join(sorted(FRAMEWORKS))}).")
        raise typer.Exit(code=1)
    runs = asyncio.run(gate_runs())
    table = evidence_table(runs)
    if framework is not None:
        table = {framework: table[framework]}
    if as_json:
        typer.echo(json.dumps(table, indent=2))
        return
    for name, entry in table.items():
        typer.echo(f"{name.upper()}")
        for check in entry["checks"]:
            seen = (
                f"observed on {check['observed']}"
                if check["observed"]
                else (
                    "never run here" if check["not_observed"] else "not given by any governed spec"
                )
            )
            covers = ", ".join(check["covers"]) or "(the framework, not a spec)"
            typer.echo(f"  {check['kind']:<8} {check['id']:<42} {seen:<32} {covers}")
        typer.echo(f"  marks from {entry['marks_from']}")
        typer.echo(f"  {'unit':<33} {'mark':<12} {'strongest declared':<19} strongest observed")
        for unit, kinds in entry["units"].items():
            typer.echo(
                f"  {unit:<33} {kinds['mark']:<12} {kinds['declared']:<19} {kinds['observed']}"
            )
