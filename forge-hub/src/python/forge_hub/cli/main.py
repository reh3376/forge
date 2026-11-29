"""Forge CLI — unified command-line interface.

Entry point: ``forge`` (defined in pyproject.toml).

Subcommands:
  forge init        — Initialize a new Forge instance
  forge health      — Check platform health
  forge version     — Show version info
  forge adapter     — Adapter management (list, register, status)
  forge governance  — FxTS spec governance: conformance runs (FB-083),
                      schema validation, spec hash stamp/approve (FB-021)
  forge migrate     — Database migrations
  forge db access   — Module schema grants and Forge-issued credentials (FB-057)
"""

from __future__ import annotations

from pathlib import Path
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


@app.command()
def init(
    target: Annotated[
        Path,
        typer.Argument(help="Directory to initialize Forge in"),
    ] = Path("."),
    defaults: Annotated[
        bool,
        typer.Option("--defaults", help="Accept all defaults without prompting"),
    ] = False,
    scan_ports: Annotated[
        bool,
        typer.Option("--scan-ports/--no-scan-ports", help="Scan for free ports"),
    ] = True,
) -> None:
    """Initialize a new Forge instance.

    Creates configuration files, Docker Compose stack, and
    directory structure for a Forge deployment. Scans for free
    ports to avoid conflicts with other services.
    """
    target = target.resolve()
    typer.echo(f"Initializing Forge in {target} ...")

    # Create directory structure
    dirs = [
        "config",
        "data",
        "adapters",
        "specs/fats",
        "specs/facts",
        "specs/fqts",
        "specs/fsts",
        "logs",
    ]
    for d in dirs:
        (target / d).mkdir(parents=True, exist_ok=True)
        typer.echo(f"  Created {d}/")

    # Scan for free ports
    port_assignments = _DEFAULT_PORTS.copy()
    if scan_ports:
        typer.echo("  Scanning for free ports ...")
        port_assignments = _scan_free_ports()

    # Write default .env
    env_file = target / ".env"
    if not env_file.exists() or defaults:
        env_content = _default_env(port_assignments)
        env_file.write_text(env_content)
        typer.echo("  Created .env")

    # Write Docker Compose
    compose_file = target / "docker-compose.yml"
    if not compose_file.exists() or defaults:
        compose_file.write_text(_compose_template())
        typer.echo("  Created docker-compose.yml")

    typer.echo("\nForge initialized. Next steps:")
    typer.echo("  1. Review .env and adjust settings")
    typer.echo("  2. Run: docker compose up -d")
    typer.echo("  3. Run: forge health")


# ---------------------------------------------------------------------------
# Adapter subcommand group
# ---------------------------------------------------------------------------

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
            typer.echo(f"  [{state}] {a['adapter_id']} — {a.get('name', '')}")
    except httpx.ConnectError as exc:
        typer.echo(f"[ERROR] Cannot connect to {base_url}")
        raise typer.Exit(code=1) from exc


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


# ---------------------------------------------------------------------------
# Port scanning
# ---------------------------------------------------------------------------

_DEFAULT_PORTS: dict[str, int] = {
    "POSTGRES_PORT": 5432,
    "TIMESCALE_PORT": 5433,
    "NEO4J_HTTP_PORT": 7474,
    "NEO4J_BOLT_PORT": 7687,
    "REDIS_PORT": 6379,
    "KAFKA_PORT": 9092,
    "RABBITMQ_PORT": 5672,
    "RABBITMQ_MGMT_PORT": 15672,
    "OBJECT_STORE_PORT": 9000,
    "FORGE_API_PORT": 8000,
    "FORGE_GRPC_PORT": 50051,
}


def _is_port_free(port: int) -> bool:
    """Check if a TCP port is available for binding."""
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def _find_free_port(preferred: int, range_start: int = 10000, range_end: int = 65000) -> int:
    """Find a free port, preferring the default.

    If the preferred port is free, use it. Otherwise scan upward
    from range_start.
    """
    if _is_port_free(preferred):
        return preferred
    for port in range(range_start, range_end):
        if _is_port_free(port):
            return port
    return preferred  # fallback


def _scan_free_ports() -> dict[str, int]:
    """Scan and assign free ports for all Forge services."""
    assigned: dict[str, int] = {}
    used: set[int] = set()
    for name, default_port in _DEFAULT_PORTS.items():
        if _is_port_free(default_port) and default_port not in used:
            assigned[name] = default_port
            used.add(default_port)
        else:
            port = _find_free_port(default_port)
            assigned[name] = port
            used.add(port)
    return assigned


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _default_env(ports: dict[str, int] | None = None) -> str:
    """Generate a default .env for Forge."""
    p = ports or _DEFAULT_PORTS
    return f"""\
# Forge Platform Configuration
# Generated by: forge init

# --- Storage ---
POSTGRES_HOST=localhost
POSTGRES_PORT={p.get("POSTGRES_PORT", 5432)}
POSTGRES_DB=forge
POSTGRES_USER=forge
POSTGRES_PASSWORD=changeme

TIMESCALE_HOST=localhost
TIMESCALE_PORT={p.get("TIMESCALE_PORT", 5433)}
TIMESCALE_DB=forge_ts
TIMESCALE_USER=forge
TIMESCALE_PASSWORD=changeme

NEO4J_URI=bolt://localhost:{p.get("NEO4J_BOLT_PORT", 7687)}
NEO4J_USER=neo4j
NEO4J_PASSWORD=changeme

REDIS_URL=redis://localhost:{p.get("REDIS_PORT", 6379)}/0

OBJECT_STORE_ENDPOINT=localhost:{p.get("OBJECT_STORE_PORT", 9000)}
OBJECT_STORE_ACCESS_KEY=forge
OBJECT_STORE_SECRET_KEY=changeme

# --- Kafka ---
KAFKA_BOOTSTRAP_SERVERS=localhost:{p.get("KAFKA_PORT", 9092)}

# --- RabbitMQ ---
RABBITMQ_URL=amqp://forge:changeme@localhost:{p.get("RABBITMQ_PORT", 5672)}/
RABBITMQ_USER=forge
RABBITMQ_PASS=changeme
RABBITMQ_VHOST=/
RABBITMQ_PORT={p.get("RABBITMQ_PORT", 5672)}
RABBITMQ_MGMT_PORT={p.get("RABBITMQ_MGMT_PORT", 15672)}

# --- API ---
FORGE_API_HOST=0.0.0.0
FORGE_API_PORT={p.get("FORGE_API_PORT", 8000)}

# --- Features ---
FORGE_AUTH_ENABLED=false
FORGE_OTEL_ENABLED=false
"""


#: The object store Forge ships (FB-314), the same image by the same digest as the
#: development stack in ``deploy/docker`` (a test holds the two together).
OBJECT_STORE_IMAGE = (
    "rustfs/rustfs:1.0.7@sha256:69bd3c4d8d79b74723bfd68c9fbd9085155d4d4b44a5a136d87502f3075cc68c"
)


def _compose_template() -> str:
    """Return the Docker Compose template for a Forge dev stack."""
    return _COMPOSE_TEMPLATE.replace("__OBJECT_STORE_IMAGE__", OBJECT_STORE_IMAGE)


_COMPOSE_TEMPLATE = """\
# Forge Platform — Development Stack
# Generated by: forge init

services:
  postgres:
    image: postgres:16-alpine
    environment:
      POSTGRES_DB: ${POSTGRES_DB:-forge}
      POSTGRES_USER: ${POSTGRES_USER:-forge}
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD:-changeme}
    ports:
      - "${POSTGRES_PORT:-5432}:5432"
    volumes:
      - forge-pg-data:/var/lib/postgresql/data
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U forge"]
      interval: 5s
      retries: 5

  timescaledb:
    image: timescale/timescaledb:latest-pg16
    environment:
      POSTGRES_DB: ${TIMESCALE_DB:-forge_ts}
      POSTGRES_USER: ${TIMESCALE_USER:-forge}
      POSTGRES_PASSWORD: ${TIMESCALE_PASSWORD:-changeme}
    ports:
      - "${TIMESCALE_PORT:-5433}:5432"
    volumes:
      - forge-ts-data:/var/lib/postgresql/data
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U forge"]
      interval: 5s
      retries: 5

  neo4j:
    image: neo4j:5-community
    environment:
      NEO4J_AUTH: ${NEO4J_USER:-neo4j}/${NEO4J_PASSWORD:-changeme}
      NEO4J_PLUGINS: '["apoc"]'
    ports:
      - "7474:7474"
      - "7687:7687"
    volumes:
      - forge-neo4j-data:/data
    healthcheck:
      test: ["CMD", "neo4j", "status"]
      interval: 10s
      retries: 5

  redis:
    image: redis:7-alpine
    ports:
      - "6379:6379"
    volumes:
      - forge-redis-data:/data
    healthcheck:
      test: ["CMD", "redis-cli", "ping"]
      interval: 5s
      retries: 5

  kafka:
    image: bitnami/kafka:3.7
    environment:
      KAFKA_CFG_NODE_ID: 1
      KAFKA_CFG_PROCESS_ROLES: broker,controller
      KAFKA_CFG_CONTROLLER_QUORUM_VOTERS: 1@kafka:9093
      KAFKA_CFG_LISTENERS: PLAINTEXT://:9092,CONTROLLER://:9093
      KAFKA_CFG_ADVERTISED_LISTENERS: PLAINTEXT://localhost:9092
      KAFKA_CFG_LISTENER_SECURITY_PROTOCOL_MAP: CONTROLLER:PLAINTEXT,PLAINTEXT:PLAINTEXT
      KAFKA_CFG_CONTROLLER_LISTENER_NAMES: CONTROLLER
      KAFKA_CFG_AUTO_CREATE_TOPICS_ENABLE: "true"
    ports:
      - "9092:9092"
    volumes:
      - forge-kafka-data:/bitnami/kafka
    healthcheck:
      test: ["CMD-SHELL", "kafka-broker-api-versions.sh --bootstrap-server localhost:9092"]
      interval: 10s
      retries: 5

  rabbitmq:
    image: rabbitmq:3-management
    environment:
      RABBITMQ_DEFAULT_USER: ${RABBITMQ_USER:-forge}
      RABBITMQ_DEFAULT_PASS: ${RABBITMQ_PASS:-changeme}
      RABBITMQ_DEFAULT_VHOST: ${RABBITMQ_VHOST:-/}
    ports:
      - "${RABBITMQ_PORT:-5672}:5672"
      - "${RABBITMQ_MGMT_PORT:-15672}:15672"
    volumes:
      - forge-rabbitmq-data:/var/lib/rabbitmq
    healthcheck:
      test: ["CMD-SHELL", "rabbitmq-diagnostics -q ping"]
      interval: 10s
      retries: 5

  object-store:
    image: __OBJECT_STORE_IMAGE__
    environment:
      RUSTFS_ACCESS_KEY: ${OBJECT_STORE_ACCESS_KEY:-forge}
      RUSTFS_SECRET_KEY: ${OBJECT_STORE_SECRET_KEY:-changeme}
      RUSTFS_SSE_S3_MASTER_KEY: ${OBJECT_STORE_ENCRYPTION_KEY:-}
      RUSTFS_CONSOLE_ENABLE: "false"
    ports:
      - "9000:9000"
    volumes:
      - forge-object-store-data:/data
    healthcheck:
      test: ["CMD", "curl", "-fsS", "-o", "/dev/null", "http://localhost:9000/health/ready"]
      interval: 10s
      retries: 5

volumes:
  forge-pg-data:
  forge-ts-data:
  forge-neo4j-data:
  forge-redis-data:
  forge-kafka-data:
  forge-rabbitmq-data:
  forge-object-store-data:
"""
