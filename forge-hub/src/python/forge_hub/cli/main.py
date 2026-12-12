"""Forge CLI — unified command-line interface.

Entry point: ``forge`` (defined in pyproject.toml).

Subcommands:
  forge health      — Check platform health
  forge version     — Show version info
  forge adapter     — Adapter management (list, status, admission)
  forge governance  — FxTS spec governance: conformance runs (FB-083),
                      schema validation, spec hash stamp/approve (FB-021)
  forge migrate     — Database migrations
  forge db access   — Module schema grants and Forge-issued credentials (FB-057)
"""

from __future__ import annotations

from pathlib import Path  # noqa: TC003  (typer reads the commands' annotations at run time)
from typing import Annotated

import typer

import forge_hub
from forge_core.sdk.module_builder.cli import module_app
from forge_hub.cli import governance as governance_cli
from forge_hub.cli.archive import archive_app
from forge_hub.cli.db_access import access_app

# ---------------------------------------------------------------------------
# Root app
# ---------------------------------------------------------------------------

app = typer.Typer(
    name="forge",
    help="Forge Platform — Manufacturing Decision Infrastructure.",
    no_args_is_help=True,
    add_completion=False,
)


# ---------------------------------------------------------------------------
# Top-level commands
# ---------------------------------------------------------------------------


@app.command()
def version() -> None:
    """Show Forge version."""
    typer.echo(f"forge {forge_hub.__version__}")


@app.command()
def health(
    base_url: Annotated[
        str, typer.Option("--url", help="Forge API base URL")
    ] = "http://localhost:8000",
) -> None:
    """Ask the hub for the platform's health: every component, its state and its cause.

    Exits 0 only when the hub reports every component ok. An answer from the hub is not the
    same as health: a component the hub cannot reach is a non-zero exit, named with its
    message (FB-362).
    """
    import httpx

    try:
        resp = httpx.get(f"{base_url}/v1/health", timeout=15.0)
    except httpx.HTTPError as exc:
        typer.echo(f"[ERROR] Cannot ask {base_url}: {type(exc).__name__}: {exc}")
        raise typer.Exit(code=1) from exc
    if resp.status_code != 200:
        typer.echo(f"[ERROR] Unexpected status {resp.status_code} from {base_url}")
        raise typer.Exit(code=1)
    try:
        report = resp.json()
        status, components = report["status"], report["components"]
        states = {name: component["status"] for name, component in components.items()}
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        typer.echo(f"[ERROR] The answer from {base_url} is not a health report")
        raise typer.Exit(code=1) from exc

    for name in sorted(components):
        component = components[name]
        latency = component.get("latency_ms")
        took = f"{latency} ms" if isinstance(latency, int | float) else "-"
        typer.echo(f"  {name:<13} {states[name]!s:<12} {took:<10} {component.get('message') or ''}")
    not_ok = sorted(name for name, state in states.items() if state != "ok")
    if status == "healthy" and components and not not_ok:
        typer.echo(
            f"[OK] Forge is healthy at {base_url}: {len(states)} of {len(states)} components ok"
        )
        return
    what = ", ".join(not_ok) if not_ok else "no component was reported"
    typer.echo(f"[FAIL] Forge is {status} at {base_url}: not ok: {what}")
    raise typer.Exit(code=1)


adapter_app = typer.Typer(
    name="adapter",
    help="Adapter management commands.",
    no_args_is_help=True,
)
app.add_typer(adapter_app, name="adapter")


@adapter_app.command("list")
def adapter_list(
    base_url: Annotated[
        str, typer.Option("--url", help="Forge API base URL")
    ] = "http://localhost:8000",
) -> None:
    """List registered adapters."""
    import httpx

    try:
        resp = httpx.get(f"{base_url}/v1/adapters", timeout=5.0)
        adapters = resp.json()
        if not adapters:
            typer.echo("No adapters registered.")
            return
        for a in adapters:
            state = a.get("state", "UNKNOWN")
            # a module known from before the hub's start grants nothing until it registers
            shown = "" if a.get("admitted", True) else " (not admitted since the hub started)"
            typer.echo(f"  [{state}] {a['adapter_id']} — {a.get('name', '')}{shown}")
    except httpx.ConnectError as exc:
        typer.echo(f"[ERROR] Cannot connect to {base_url}")
        raise typer.Exit(code=1) from exc


@adapter_app.command("admission")
def adapter_admission(
    base_url: Annotated[
        str, typer.Option("--url", help="Forge API base URL")
    ] = "http://localhost:8000",
) -> None:
    """Show what the hub admitted and refused: refusals by cause, each module's last (D-18)."""
    import httpx

    try:
        resp = httpx.get(f"{base_url}/v1/info", timeout=5.0)
    except httpx.HTTPError as exc:
        typer.echo(f"[ERROR] Cannot ask {base_url}: {type(exc).__name__}: {exc}")
        raise typer.Exit(code=1) from exc
    admission = resp.json().get("admission") if resp.status_code == 200 else None
    if not isinstance(admission, dict):
        typer.echo(f"[ERROR] {base_url} says nothing of admission (status {resp.status_code})")
        raise typer.Exit(code=1)
    specs = admission.get("specs") or {}
    typer.echo(f"Specs:      {specs.get('specs')} (approval judged {specs.get('approval')})")
    typer.echo(f"Approvals:  {admission.get('approvals')}")
    typer.echo(f"Admitted:   {', '.join(admission.get('admitted') or []) or 'none'}")
    refusals = admission.get("refusals") or {}
    counts = ", ".join(f"{cause}={n}" for cause, n in sorted(refusals.items()))
    typer.echo(f"Refused:    {counts or 'none'}")
    for module, last in sorted((admission.get("last_refusal") or {}).items()):
        typer.echo(
            f"  {module}: {last.get('cause')} at {last.get('door')}, {last.get('at')}: "
            f"{last.get('detail')}"
        )
    typer.echo(f"Kept:       {admission.get('kept')}")


@adapter_app.command("status")
def adapter_status(
    adapter_id: Annotated[str, typer.Argument(help="Adapter ID to check")],
    base_url: Annotated[
        str, typer.Option("--url", help="Forge API base URL")
    ] = "http://localhost:8000",
) -> None:
    """Show status of a specific adapter."""
    import httpx

    try:
        resp = httpx.get(f"{base_url}/v1/adapters/{adapter_id}/health", timeout=5.0)
        if resp.status_code == 404:
            typer.echo(f"Adapter '{adapter_id}' not found.")
            raise typer.Exit(code=1)
        health = resp.json()
        typer.echo(f"Adapter: {adapter_id}")
        typer.echo(f"  State:            {health.get('state')}")
        typer.echo(f"  Last Check:       {health.get('last_check')}")
        typer.echo(f"  Records Collected: {health.get('records_collected', 0)}")
        typer.echo(f"  Records Failed:   {health.get('records_failed', 0)}")
        typer.echo(f"  Uptime:           {health.get('uptime_seconds', 0):.0f}s")
        if health.get("error_message"):
            typer.echo(f"  Error:            {health['error_message']}")
        clock_state = health.get("clock_state") or "OK"
        if clock_state != "OK":
            # The hub refuses this spoke for its clock (FB-093): the state, then the cause.
            gate = health.get("clock_gate") or {}
            typer.echo(f"  Clock:            {clock_state} since {gate.get('since')}")
            typer.echo(
                f"  Clock Class:      {gate.get('tolerance_class')} "
                f"({gate.get('tolerance_seconds')} s)"
            )
        refusals = health.get("refusals") or {}
        if refusals:
            # Never silent (owner, 2026-11-03): a refused value shows here with its cause.
            counts = ", ".join(f"{cause}={n}" for cause, n in sorted(refusals.items()))
            typer.echo(f"  Refused:          {counts}")
            typer.echo(f"  Last Refusal:     {health.get('last_refusal')}")
    except httpx.ConnectError as exc:
        typer.echo(f"[ERROR] Cannot connect to {base_url}")
        raise typer.Exit(code=1) from exc


# ---------------------------------------------------------------------------
# Governance subcommand group
# ---------------------------------------------------------------------------

governance_app = typer.Typer(
    name="governance",
    help="FxTS spec governance commands.",
    no_args_is_help=True,
)
app.add_typer(governance_app, name="governance")
app.add_typer(archive_app, name="archive")
# The module builder is forge-core's SDK; the hub's command gives it a name (FB-201)
app.add_typer(module_app, name="module")

# Spec integrity: hash state listing, re-stamp after edits, owner approval (FB-021).
governance_app.command("specs")(governance_cli.specs)
governance_app.command("stamp")(governance_cli.stamp)
governance_app.command("approve")(governance_cli.approve)


@governance_app.command("run")
def governance_run(
    framework: Annotated[str, typer.Argument(help="fats | facts | fvts | ftts | fmts | futs")],
    target: Annotated[
        str,
        typer.Argument(
            help=(
                "A spec file, or its id: endpoint path (FATS), adapter_id (FACTS), "
                "view_id (FVTS), transport_id (FTTS)"
            )
        ),
    ],
    spec_dir: Annotated[
        Path | None,
        typer.Option("--specs", help="Directory to look an id up in (default: the framework's)"),
    ] = None,
    live: Annotated[
        bool, typer.Option("--live", help="Also run the live checks (FATS, FACTS, FTTS)")
    ] = False,
    fmt: Annotated[str, typer.Option("--format", help="text | json")] = "text",
    output: Annotated[
        Path | None, typer.Option("--output", help="Also write the JSON report to this file")
    ] = None,
) -> None:
    """Run one framework's conformance checks on one spec.

    Exit 0 only when every check ran and passed; 1 when a check failed; 3 when nothing
    failed but a check did not run or is waived (2 is the command line's own usage error).
    """
    import asyncio

    name = framework.lower()
    if name not in governance_cli.FRAMEWORKS:
        known = ", ".join(governance_cli.FRAMEWORKS)
        typer.echo(f"Framework '{framework}' has no runner on the CLI ({known}).")
        raise typer.Exit(code=1)
    if fmt not in ("text", "json"):
        raise typer.BadParameter("--format must be text or json")
    if fmt == "text":
        typer.echo(f"Running {name.upper()} governance on '{target}' ...")
    try:
        report = asyncio.run(
            governance_cli.run_framework(name, target, specs_dir=spec_dir, live=live)
        )
    except (FileNotFoundError, governance_cli.AmbiguousSpecError) as exc:
        typer.echo(str(exc))
        raise typer.Exit(code=1) from None
    governance_cli.emit_report(report, fmt, output)
    if report.failed:
        raise typer.Exit(code=1)
    if not report.passed:
        raise typer.Exit(code=governance_cli.EXIT_INCOMPLETE)


# ---------------------------------------------------------------------------
# Migrate subcommand group
# ---------------------------------------------------------------------------

migrate_app = typer.Typer(
    name="migrate",
    help="Database migration commands.",
    no_args_is_help=True,
)
app.add_typer(migrate_app, name="migrate")


# ---------------------------------------------------------------------------
# Database ownership subcommand group (BACKLOG FB-057, roadmap A-6)
# ---------------------------------------------------------------------------

db_app = typer.Typer(
    name="db",
    help="Database ownership: module schema grants and Forge-issued credentials.",
    no_args_is_help=True,
)
db_app.add_typer(access_app, name="access")
app.add_typer(db_app, name="db")


@migrate_app.command("up")
def migrate_up(
    target: Annotated[
        str,
        typer.Option("--target", help="Target database: postgres, timescale, neo4j, or all"),
    ] = "all",
) -> None:
    """Apply all pending migrations."""
    import logging

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

    from forge_hub.storage.migrations.run import run_alembic, run_all, run_neo4j

    typer.echo(f"Running migrations (target={target}) ...")
    if target == "all":
        run_all("upgrade")
    elif target == "neo4j":
        run_neo4j("upgrade")
    else:
        run_alembic("upgrade", target=target)
    typer.echo("Migrations applied.")


@migrate_app.command("status")
def migrate_status(
    target: Annotated[
        str,
        typer.Option("--target", help="Target database: postgres, timescale, neo4j, or all"),
    ] = "all",
) -> None:
    """Show migration status."""
    import logging

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

    from forge_hub.storage.migrations.run import run_alembic, run_all, run_neo4j

    if target == "all":
        run_all("current")
    elif target == "neo4j":
        run_neo4j("current")
    else:
        run_alembic("current", target=target)


@migrate_app.command("down")
def migrate_down(
    steps: Annotated[
        int,
        typer.Option("--steps", help="Number of migrations to roll back"),
    ] = 1,
    target: Annotated[
        str,
        typer.Option("--target", help="Target database: postgres, timescale, neo4j, or all"),
    ] = "all",
) -> None:
    """Roll back migrations."""
    import logging

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

    from forge_hub.storage.migrations.run import run_alembic, run_all, run_neo4j

    typer.echo(f"Rolling back {steps} migration(s) (target={target}) ...")
    if target == "all":
        run_all("downgrade", steps=steps)
    elif target == "neo4j":
        run_neo4j("downgrade", steps=steps)
    else:
        run_alembic("downgrade", target=target, steps=steps)
    typer.echo("Rollback complete.")


# ---------------------------------------------------------------------------
# Governance subcommand group (continued)
# ---------------------------------------------------------------------------


governance_app.command("validate-spec")(governance_cli.validate_spec)
governance_app.command("schemas")(governance_cli.schemas_command)
governance_app.command("index")(governance_cli.index_command)
governance_app.command("schema-diff")(governance_cli.schema_diff)
governance_app.command("schema-release")(governance_cli.schema_release)
governance_app.command("schema-approve")(governance_cli.schema_approve)
governance_app.command("migrate-spec")(governance_cli.migrate_spec)
governance_app.command("check")(governance_cli.check_command)
governance_app.command("gaps")(governance_cli.gaps_command)
governance_app.command("gap-approve")(governance_cli.gap_approve)
governance_app.command("evidence")(governance_cli.evidence_command)
