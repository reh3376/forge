"""Forge Hub API — unified REST entry point for the platform.

This is the main application that ``docker compose`` runs.  It provides:

    /v1/health          — Aggregated infrastructure health
    /v1/adapters        — Adapter registry and lifecycle (durable, FB-060); every door a
                          module or its data comes by goes through admission (D-18, FB-256).
                          A module registers and sends records only over gRPC (A-1, FB-123)
    /v1/ingest/log      — Ingest log (one row per batch, forge_core.records_log)
    /v1/records         — Reading records back, and /v1/records/latest (FB-374)
    /v1/adapters/{id}/write — Hub → spoke write-back (FB-054)
    /v1/adapters/{id}/backfill, /subscriptions — pull from the spoke (FB-061)
    /v1/writes          — Write-back targets and counters
    /api/v1/ot/...      — OT module control + i3X browse (FORGE_OT_CONTROL_CONFIG, FB-065)
    /v1/context/...     — Context Engine (F21): enrich, equipment, batches, modes, shifts (FB-001)
    /v1/schemas/...     — Schema Registry (F20): schemas, versions, compatibility, diff (FB-001)
    /curation/...       — Curation sub-app (products, lineage, quality)

The gRPC server for spoke communication runs on a separate port
(default 50051) but is started/stopped by the same lifecycle.
"""

from __future__ import annotations

import json
import logging
import math
import os
import time
from contextlib import asynccontextmanager
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import UUID  # noqa: TC003 — a FastAPI query parameter type

from fastapi import Depends, FastAPI, HTTPException, Query
from pydantic import BaseModel, Field

from forge_core import admission as causes
from forge_core.agreement import ModuleSpecsUnreadable
from forge_core.alarming import AlarmEngine
from forge_core.clock import SpokeClockGates, utc_now
from forge_core.coerce import env_boolean
from forge_core.link.codes import NotInRelease, carries_cause
from forge_core.link.reader import cause as not_read_cause
from forge_core.link.spoke_callback import WriteDispatcher, WriteDispatchError
from forge_core.link.spoke_client import ChannelTls
from forge_core.models.adapter import AdapterHealth, AdapterState
from forge_core.models.contextual_record import ContextualRecord  # noqa: TC001
from forge_core.releases import ReleaseSource
from forge_core.trust.ids import NAME
from forge_hub.admission import (
    APPROVED,
    Admission,
    AdmissionRefused,
    Admissions,
    Door,
    SpecSource,
    refusal_health,
    shown_id,
    value_refused,
)
from forge_hub.api.health import (
    ComponentHealth,
    ComponentStatus,
    HealthOrchestrator,
    PlatformHealth,
    check_neo4j,
    check_postgres,
    check_rabbitmq,
    check_redis,
    check_timescaledb,
    probe_kafka,
    probe_object_store,
)
from forge_hub.api.registry import AdapterRegistry
from forge_hub.context.calendar import Calendars
from forge_hub.context.service import build_context_router
from forge_hub.curation.engine import CurationEngine
from forge_hub.curation.lineage import LineageTracker
from forge_hub.curation.registry import DataProductRegistry
from forge_hub.gateway.auth import auth_config_from_env, configure_auth
from forge_hub.gateway.auth import describe as auth_describe
from forge_hub.gateway.models import ForgeUser  # noqa: TC001 — FastAPI dependency type
from forge_hub.gateway.rbac import require_scope
from forge_hub.ingest import IngestPipeline, build_pipeline_from_storage
from forge_hub.link.grpc_server import ServerTls
from forge_hub.link.spoke_pull import (
    SubscriptionManager,
    backfill_into_pipeline,
    collect_into_pipeline,
)
from forge_hub.registry.service import build_registry_router
from forge_hub.storage.adapter_registry import AdapterRegistryStore  # noqa: TC001
from forge_hub.storage.config import StorageConfig
from forge_hub.storage.factory import StorageFactory  # noqa: TC001
from forge_hub.storage.record_store import (
    ReadRefusedError,
    RecordStore,
    RecordUnreadableError,
    StoreUnavailableError,
    TimescaleRecordStore,
    encode_value,
)

if TYPE_CHECKING:
    from forge_core.releases import Release
    from forge_hub.context.equipment import EquipmentStore
    from forge_hub.registry.store import SchemaStore

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Request / Response models
# ---------------------------------------------------------------------------


class WriteRequestModel(BaseModel):
    """One hub → spoke write: a tag path and the value to put there."""

    tag_path: str
    value: Any = None
    confirm: bool = False


class WriteResponseModel(BaseModel):
    adapter_id: str
    tag_path: str
    success: bool
    message: str = ""
    readback: dict[str, Any] | None = None


class BackfillRequestModel(BaseModel):
    """Replay a time range from a spoke into the ingest pipeline (FB-061)."""

    start_time: datetime
    end_time: datetime
    tags: list[str] = Field(default_factory=list)
    max_records: int = Field(default=0, ge=0)
    batch_size: int = Field(default=100, ge=1, le=10_000)


class CollectRequestModel(BaseModel):
    """Pull what a spoke has queued for push into the ingest pipeline (FB-071)."""

    max_records: int = Field(default=0, ge=0)
    batch_size: int = Field(default=100, ge=1, le=10_000)


class SubscribeRequestModel(BaseModel):
    """Open a spoke subscription that streams into the ingest pipeline (FB-061)."""

    tags: list[str] = Field(default_factory=list)


# HTTP status per WriteDispatchError code.
_WRITE_HTTP_STATUS = {
    "unknown_adapter": 404,
    "no_callback": 409,
    "not_writable": 403,
    "transport": 502,
}


# Backwards-compatible name for the registry (now durable, FB-060).
_AdapterRegistry = AdapterRegistry


# ---------------------------------------------------------------------------
# Application factory
# ---------------------------------------------------------------------------


def create_app(
    storage_config: StorageConfig | None = None,
    storage_factory: StorageFactory | None = None,
    ingest_pipeline: IngestPipeline | None = None,
    write_dispatcher: WriteDispatcher | None = None,
    adapter_registry_store: AdapterRegistryStore | None = None,
    schema_store: SchemaStore | None = None,
    equipment_store: EquipmentStore | None = None,
    record_store: RecordStore | None = None,
    alarm_engine: AlarmEngine | None = None,
    calendars: Calendars | None = None,
    spec_source: SpecSource | None = None,
    release_source: ReleaseSource | None = None,
) -> FastAPI:
    """Create the Forge Hub API application.

    Args:
        storage_config: Override for storage configuration.
            Defaults to ``StorageConfig.from_env()``.
        storage_factory: Optional StorageFactory for real backends.
            When provided, the curation sub-app uses real stores.
        ingest_pipeline: Override for the record ingest pipeline. Defaults to
            one built from ``storage_factory`` (or in-memory sinks).
        write_dispatcher: Override for the hub → spoke write dispatcher.
            Defaults to one that dials each spoke's ``grpc_callback_url``
            and consults the registry for ``capabilities.write``.
        adapter_registry_store: Where registrations, heartbeats and the
            ingest log are persisted (FB-060). Defaults to the storage
            factory's PostgreSQL store, or in-memory without one.
        schema_store: Backing store of the Schema Registry served under
            ``/v1/schemas`` (FB-001). Defaults to the storage factory's
            PostgreSQL store (migration 009, FB-005), or in-memory without
            one.
        equipment_store: Backing store of the Context Engine's equipment
            registry served under ``/v1/context`` (FB-001). Defaults to the
            storage factory's PostgreSQL store (migration 009, FB-005), or
            in-memory without one.
        spec_source: Where the hub finds the specs it admits modules on (D-18, FB-256).
            Defaults to the specs this hub carries; a test passes a folder of its own
            approved specs. Approval is always judged ``approved``: a source that judges
            otherwise (the conformance kit's) is refused here, since there is no switch
            that turns admission off (AD-10).
        release_source: Where the hub holds the contract releases a module agrees one of at
            Register (FB-164). Defaults to the contract this hub carries; a test passes a
            folder of its own approved releases. Read at every decision by the one reader the
            module SDK uses too (``forge_core.releases``).
    """
    config = storage_config or StorageConfig.from_env()
    specs = spec_source if spec_source is not None else SpecSource()
    if specs.approval != APPROVED:
        msg = (
            f"a hub admits modules only on approved specs; a spec source that judges approval "
            f"{specs.approval!r} is the conformance kit's alone (D-18 AD-10, case 10)"
        )
        raise ValueError(msg)
    # The hub's one decision of admission and its record of refusals, shared by every door
    # (D-18 AD-1, AD-2). Which modules are admitted in this process the registry keeps.
    admissions = Admissions(
        specs, releases=release_source if release_source is not None else ReleaseSource()
    )
    store = adapter_registry_store
    if store is None and storage_factory is not None:
        store = storage_factory.adapter_registry_store()
    registry = AdapterRegistry(store=store, admissions=admissions)
    # The hub's own ISA-18.2 alarm engine (FB-420): the alarms of unreliable data are raised
    # here, where every module's stored data is seen. In memory for now; part 2 keeps each
    # alarm's state with its episode, so a restart rebuilds it.
    alarms = alarm_engine or AlarmEngine()
    # The hub-served registries (FB-001) persist through the factory (FB-005).
    if schema_store is None and storage_factory is not None:
        schema_store = storage_factory.schema_store()
    if equipment_store is None and storage_factory is not None:
        equipment_store = storage_factory.equipment_store()
    # One curation engine (FB-009) serves the ingest trigger and the curation sub-app;
    # its registry and lineage persist through the factory.
    if storage_factory is not None:
        curation = CurationEngine(
            DataProductRegistry(store=storage_factory.product_store()),
            lineage_tracker=LineageTracker(store=storage_factory.lineage_store()),
        )
    else:
        curation = CurationEngine()
    # One ingest pipeline serves every way records come in: gRPC Ingest, and the hub's pulls
    # and subscriptions. A module sends records only over gRPC (A-1, FB-123).
    if ingest_pipeline is not None:
        pipeline = ingest_pipeline
        if pipeline.curation is None:
            pipeline.curation = curation
        else:
            curation = pipeline.curation
    elif storage_factory is not None:
        pipeline = build_pipeline_from_storage(storage_factory, curation=curation)
    elif record_store is not None:
        # Every record lands in the one store (FB-374). There is no sink beside it to fall
        # back to: a store that cannot be reached takes nothing, and says so. The hub's
        # judgement of each module's clock is kept in the same database, so that a refusal
        # outlives the hub's process (FB-460).
        pipeline = IngestPipeline(
            curation=curation,
            fallback_sink=record_store,
            gates=SpokeClockGates(store=record_store.clock_judgements()),
        )
    else:
        pipeline = IngestPipeline(curation=curation)
    # Curated records land in the same stores as the raw ones.
    if curation.persist is None:
        curation.persist = pipeline.persist

    def _can_write(adapter_id: str) -> bool | None:
        # Only the manifest admitted in this process grants a write, and the decision held its
        # capabilities to the spec: a module that is not admitted gets no writes (D-18).
        manifest = registry.admitted_manifest(adapter_id)
        return None if manifest is None else bool(manifest.capabilities.write)

    def _release_for(adapter_id: str) -> Release | None:
        # The release the module agreed at the Register of its admission in this process: every
        # readback of a write to it is read under it, whoever made the write (FB-428).
        admission = registry.admission(adapter_id)
        return admission.release if admission is not None else None

    # Hub → spoke callbacks: TLS material from FORGE_SPOKE_TLS_CA/_CERT/_KEY (FB-063).
    dispatcher = (
        write_dispatcher
        if write_dispatcher is not None
        else WriteDispatcher(
            can_write=_can_write, release_for=_release_for, tls=ChannelTls.from_env()
        )
    )
    # Auth kill-switch and credentials from FORGE_AUTH_ENABLED / FORGE_API_KEYS / JWT env;
    # the endpoints that drive a spoke require the adapters:write scope (FB-063). An
    # ambiguous flag or a JWT secret without issuer and audience stops the hub here, with
    # its cause; with authentication off every caller is the anonymous administrator, which
    # /v1/info and /readyz say (FB-291).
    configure_auth(auth_config_from_env())
    if not auth_describe()["enabled"]:
        logger.warning(
            "Authentication is OFF (FORGE_AUTH_ENABLED): every caller is the anonymous "
            "administrator; development only (FB-291, D-21 SF-2)"
        )
    runtime: dict[str, Any] = {}
    start_time = time.monotonic()
    # Spoke subscriptions streaming into the pipeline (FB-061).
    subscriptions = SubscriptionManager(
        dispatcher, pipeline, manifest_for=registry.admitted_manifest, on_batch=registry.log_batch
    )

    def _refused_health(refused: AdmissionRefused) -> AdapterHealth:
        """A refused module's health: degraded, with its refusals by cause (its clock's and its
        admission's, of the instance refused) and the last one, for the API and the CLI. Never
        silent (AD-8). Every instance's are in the hub's admission record (FB-164)."""
        adapter_id = refused.adapter_id
        refusals = {
            **pipeline.gates.refused_requests(adapter_id),
            **admissions.refusals(adapter_id, refused.instance_id or ""),
        }
        return refusal_health(refused, refusals, utc_now())

    def _clock_refused_health(adapter_id: str) -> AdapterHealth | None:
        """A module's health as its gate shows it, while its clock is refused: degraded, the
        refusal on error_message and last_refusal, the gate beside it (FB-460). None while the
        gate does not refuse it."""
        gates = pipeline.gates
        refusal = gates.refusal(adapter_id)
        if refusal is None:
            return None
        return AdapterHealth(
            adapter_id=adapter_id,
            state=AdapterState.DEGRADED,
            last_check=utc_now(),
            error_message=str(refusal),
            refusals=gates.refused_requests(adapter_id),
            last_refusal=str(refusal),
            clock_state=gates.state(adapter_id),
            clock_gate=gates.describe_gate(adapter_id),
        )

    def _note_value(admission: Admission, door: str, not_in: NotInRelease) -> str | None:
        """A record of an admitted module, at an asking door, holds a value the release it
        agreed does not define (FB-428): noted at the door when the release carries the cause
        ``value-not-in-release``, and the refusal's text returned; None, and nothing noted, when
        it does not (the hub never names a cause the agreed release lacks)."""
        release = admission.release
        if release is None or not carries_cause(release, causes.VALUE_NOT_IN_RELEASE):
            return None
        refused = value_refused(
            not_in,
            adapter_id=admission.adapter_id,
            door=door,
            instance_id=admission.agreement.instance_id,
            release=release,
            then=(
                "nothing of the request is curated"
                if door == Door.CURATE
                else "the pull ends at it, and it is not stored"
            ),
        )
        admissions.note(refused)
        return str(refused)

    def _refused_value(admission: Admission, door: str, not_in: NotInRelease) -> HTTPException:
        """The answer of an asking door to a value the agreed release does not define: 409 with
        the cause, as ``not-admitted`` is answered there; where the release does not carry the
        cause, a record the door cannot read (422), its cause unnamed."""
        said = _note_value(admission, door, not_in)
        if said is None:
            return HTTPException(422, detail=not_read_cause(not_in))
        return HTTPException(409, detail={"cause": causes.VALUE_NOT_IN_RELEASE, "message": said})

    async def _admitted_for(adapter_id: str, door: str) -> Admission:
        """The module's admission in this process, or the refusal ``not-admitted`` answered
        with its cause (409): every REST door that takes data or acts on a module asks this
        (FB-256). No REST door admits a module: a module registers over gRPC (A-1, FB-123).
        The admission record has counted the refusal; the registry shows it on a module's
        health only where it may."""
        try:
            return registry.require_admitted(adapter_id, door)
        except AdmissionRefused as refused:
            await registry.refused(refused, _refused_health(refused))
            detail = {"cause": refused.cause, "message": str(refused)}
            raise HTTPException(409, detail=detail) from refused

    # OT module hosted in-process (FB-065) when a control config is named. It is admitted at
    # mount by the same decision as every module, on its in-code manifest and the agreement it
    # presents from what it holds in process (FB-164): its instance id (FORGE_OT_INSTANCE_ID,
    # read here with its other settings and checked by the decision), its own specs' hashes and
    # kind, and the releases this hub holds. Refused, the hub starts without it, mounts none of
    # its routes and shows why (D-18 AD-2, case 11).
    ot_host = None
    ot_refused: AdmissionRefused | None = None
    ot_config_path = os.getenv("FORGE_OT_CONTROL_CONFIG", "").strip()
    if ot_config_path:
        from forge_ot.host import OTModuleHost

        hosted = OTModuleHost(
            config_path=ot_config_path,
            tags_dir=os.getenv("FORGE_OT_TAGS_DIR", "").strip() or None,
            write_dispatcher=dispatcher,
            record_sink=pipeline,
            instance_id=os.getenv("FORGE_OT_INSTANCE_ID", ""),
            releases=admissions.releases,
        )
        try:
            try:
                presented = hosted.agreement_fields()
            except ModuleSpecsUnreadable as unreadable:
                # the module cannot present its own specs: its agreement is incomplete, and
                # the refusal says why (never a log line alone)
                instance = hosted.instance_id
                refused = AdmissionRefused(
                    causes.AGREEMENT_INCOMPLETE,
                    f"the hosted module cannot present its specs' hashes: {unreadable}",
                    adapter_id=hosted.adapter.manifest.adapter_id,
                    door=Door.HOSTED_MOUNT,
                    # kept by instance when the instance id itself is in form
                    instance_id=instance if NAME.fullmatch(instance) else None,
                )
                admissions.note(refused)
                raise refused from unreadable
            admission = admissions.admit(
                hosted.adapter.manifest, Door.HOSTED_MOUNT, agreement=presented
            )
        except AdmissionRefused as refused:
            # Built, never started, and let go. The refusal is in the admission record, which
            # shows it on the module's health (``registry.get_health``, ``registry.load``).
            ot_refused = refused
            logger.error(
                "The hosted OT module is not admitted; the hub starts without it: %s", refused
            )
        else:
            ot_host = hosted
            registry.register(admission)

    # Build health orchestrator with all infrastructure checks
    health_orch = HealthOrchestrator(start_time=start_time)
    health_orch.register("postgres", partial(check_postgres, config.postgres.dsn))
    health_orch.register("timescaledb", partial(check_timescaledb, config.timescale.dsn))
    if record_store is not None:
        # The store's own word, on the connections it writes with: the probes above open
        # connections of their own, and were green while records went nowhere (FB-374).
        async def _record_store_health() -> ComponentHealth:
            cause = None
            try:
                await record_store.reach()
            except StoreUnavailableError as exc:
                cause = str(exc)
            return ComponentHealth(
                name="record-store",
                status=ComponentStatus.OK if cause is None else ComponentStatus.UNREACHABLE,
                message="ready" if cause is None else cause,
                details=record_store.describe(),
            )

        health_orch.register("record-store", _record_store_health)

    # The hub's judgement of each module's clock, kept beyond its process (FB-460): read at the
    # start, or no record of any module is taken; each change kept, or shown as not kept. What
    # the hub holds, with no I/O: the reading and the writing are the gates' own.
    async def _clock_judgements_health() -> ComponentHealth:
        held = pipeline.gates.describe_judgements()
        if not held["read"]:
            status, message = ComponentStatus.UNREACHABLE, str(pipeline.gates.unread())
        elif held["not_kept"]:
            status = ComponentStatus.DEGRADED
            message = (
                f"{held['not_kept']} clock judgement(s) not kept, written again when the store "
                f"answers: {', '.join(held['not_kept_modules'])}"
            )
        else:
            status, message = ComponentStatus.OK, "read, and every change kept"
        # every module refused by its clock, also one that has not called this process yet; its
        # refusal is the module's own health, not this component's state
        refused = held["refused"]
        if refused:
            kept_before = ", from the hub's store"
            named = ", ".join(
                f"{module} ({one['state']} since {one['since']}"
                f"{kept_before if one['restored'] else ''})"
                for module, one in refused.items()
            )
            message = f"{message}; refused for their clocks: {named}"
        return ComponentHealth(
            name="clock-judgements", status=status, message=message, details=held
        )

    health_orch.register("clock-judgements", _clock_judgements_health)

    # The site's shift calendars (FB-375): versioned site data, read once at start from the
    # directory the environment names. A document that is refused, or a directory that holds
    # none, is on the hub's info and health with its cause, and the hub starts either way:
    # only the question "which shift" then goes unanswered.
    if calendars is None:
        calendar_dir = os.getenv("FORGE_SHIFT_CALENDAR_DIR", "").strip()
        calendars = Calendars.load(Path(calendar_dir)) if calendar_dir else Calendars()
    if calendars.source is not None:

        async def _calendar_health() -> ComponentHealth:
            held = calendars.describe()
            if not held["sites"]:
                status, message = ComponentStatus.UNREACHABLE, held["cause"]
            elif held["refused"]:
                last = held["refused"][-1]
                status = ComponentStatus.DEGRADED
                message = (
                    f"{len(held['refused'])} calendar document(s) refused; the last, "
                    f"{last['file']}: {last['cause']}"
                )
            else:
                status, message = ComponentStatus.OK, "ready"
            return ComponentHealth(
                name="shift-calendar", status=status, message=message, details=held
            )

        health_orch.register("shift-calendar", _calendar_health)
    health_orch.register(
        "neo4j",
        partial(check_neo4j, config.neo4j.uri, config.neo4j.user, config.neo4j.password),
    )
    health_orch.register("redis", partial(check_redis, config.redis.url))
    # Kafka's and the object store's clients block: each runs on a thread of its own (FB-326)
    health_orch.register_blocking("kafka", partial(probe_kafka, config.kafka.bootstrap_servers))
    # The two remaining compose-stack components (FB-006); every registered
    # check feeds both /v1/health and the /readyz verdict.
    health_orch.register("rabbitmq", partial(check_rabbitmq, config.rabbitmq.url))
    health_orch.register_blocking(
        "object-store",
        partial(
            probe_object_store,
            config.object_store.endpoint,
            config.object_store.access_key,
            config.object_store.secret_key,
            config.object_store.secure,
            config.object_store.region,
        ),
    )

    # gRPC server (lazy start — only if spoke transport is enabled). TLS for the
    # spoke → hub direction comes from FORGE_GRPC_TLS_CERT/_KEY (+ _CA for mTLS);
    # FORGE_GRPC_REQUIRE_TLS refuses plaintext (FB-072).
    grpc_server = None
    grpc_port = int(os.getenv("FORGE_GRPC_PORT", "50051"))
    grpc_tls = ServerTls.from_env()
    grpc_require_tls = env_boolean("FORGE_GRPC_REQUIRE_TLS", False)
    grpc_enabled = env_boolean("FORGE_GRPC_ENABLED", True)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        """Startup / shutdown lifecycle."""
        nonlocal grpc_server

        logger.info("Forge Hub API starting ...")
        if record_store is not None:
            # On the running loop, before anything can send a record. A store that cannot
            # be reached does not stop the hub: it refuses records, visibly, until it can.
            await record_store.open()
        # The kept clock judgements, before the link serves and anything is judged by them
        # (FB-460). A hub that cannot read them serves the link and takes no record of any
        # module until it has: the read is tried again before each batch and when the store
        # answers again.
        await pipeline.gates.settle()
        if (unread := pipeline.gates.unread()) is not None:
            logger.error("%s", unread)

        # Durable registry (FB-060): restore spokes seen before, persist what
        # was registered while building the app (hosted OT module).
        restored = await registry.load()
        await registry.flush()
        logger.info(
            "Adapter registry: %d restored, store=%s", restored, registry.describe()["store"]
        )

        # Start gRPC server for spoke communication
        if grpc_enabled:
            try:
                from forge_hub.link.grpc_server import GrpcServer
                from forge_hub.link.hub_ingest import HubIngestServicer

                servicer = HubIngestServicer(
                    pipeline,
                    admissions=admissions,
                    on_registered=registry.registered,
                    on_health=registry.health_reported,
                    on_refused=registry.refused,
                    write_dispatcher=dispatcher,
                    ingest_log=registry.log_batch,
                    # a goodbye ends the module's admission with its session (FB-459)
                    on_goodbye=registry.said_goodbye,
                )
                runtime["servicer"] = servicer
                grpc_server = GrpcServer(
                    servicer, port=grpc_port, tls=grpc_tls, require_tls=grpc_require_tls
                )
                actual_port = await grpc_server.start()
                app.state.grpc_server = grpc_server
                logger.info("gRPC server started on port %d", actual_port)
            except RuntimeError:
                # A TLS requirement that cannot be met is a configuration error:
                # fail the start-up instead of silently running without spokes.
                raise
            except Exception:
                logger.exception("Failed to start gRPC server — spoke transport disabled")
                grpc_server = None

        if ot_host is not None:
            # The hosted module speaks the module contract to this hub over its own link
            # server, as every module does (FB-373): the hub hands it the address, and says
            # whether that link is TLS. The settings for calling modules back are not its.
            hub_target = f"localhost:{actual_port}" if grpc_server is not None else None
            await ot_host.start(hub_target=hub_target, hub_link_tls=grpc_tls is not None)
            logger.info("OT module hosted in-process (config %s)", ot_host.config_path)

        logger.info(
            "Forge Hub API ready (REST port %s, gRPC port %s)",
            os.getenv("FORGE_API_PORT", "8000"),
            grpc_port,
        )

        yield

        # Shutdown
        if ot_host is not None:
            await ot_host.stop()
        if grpc_server is not None:
            servicer = runtime.get("servicer")
            if servicer is not None:
                flushed = await servicer.flush_all()
                logger.info("Flushed %d buffered records before shutdown", flushed)
            await grpc_server.stop()
            logger.info("gRPC server stopped")
        await subscriptions.close()
        await dispatcher.close()
        await registry.flush()

        alarms.close()
        # the link has stopped: what is not kept of the clock judgements is written once more
        await pipeline.gates.close()
        if record_store is not None:
            await record_store.close()  # last: everything above may still write
        logger.info("Forge Hub API shut down")

    app = FastAPI(
        title="Forge Hub API",
        description="Manufacturing Decision Infrastructure — Hub API",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.alarm_engine = alarms
    app.state.ingest_pipeline = pipeline
    app.state.curation_engine = curation
    app.state.adapter_registry = registry
    app.state.write_dispatcher = dispatcher
    app.state.subscriptions = subscriptions
    app.state.grpc_server = None
    app.state.ot_module = None
    if ot_host is not None:
        ot_host.mount(app, require_scope=require_scope)
    # Where each hub-served service answers; ``/v1/info`` reports it.
    services: dict[str, str | None] = {
        "context": "/v1/context",
        "schemas": "/v1/schemas",
        "curation": None,
    }

    # ------------------------------------------------------------------
    # Health endpoints
    # ------------------------------------------------------------------

    @app.get("/v1/health")
    async def platform_health() -> dict[str, Any]:
        """Aggregated health across all Forge infrastructure components."""
        result: PlatformHealth = await health_orch.check_all()
        return result.to_dict()

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        """Liveness probe for container orchestrators."""
        return {"status": "alive", "service": "forge-hub-api"}

    @app.get("/readyz")
    async def readyz() -> dict[str, Any]:
        """Readiness probe — checks if infrastructure is reachable."""
        result = await health_orch.check_all()
        if result.status == "unhealthy":
            raise HTTPException(status_code=503, detail=result.to_dict())
        return {"status": "ready", "platform": result.status, "auth": auth_describe()}

    # ------------------------------------------------------------------
    # Adapter registry endpoints
    # ------------------------------------------------------------------

    @app.get("/v1/adapters")
    async def list_adapters() -> list[dict[str, Any]]:
        """List all registered adapters."""
        return [item.model_dump() for item in registry.list_all()]

    @app.get("/v1/adapters/{adapter_id}/health")
    async def adapter_health(adapter_id: str) -> dict[str, Any]:
        """Get health status of a specific adapter."""
        health = registry.get_health(adapter_id)
        if health is None:
            # a module the registry does not know whose clock is refused: a refusal the hub read
            # from its store, before the module called this process (FB-460)
            health = _clock_refused_health(adapter_id)
        if health is None:
            raise HTTPException(404, f"Adapter {shown_id(adapter_id)} not found")
        return health.model_dump(mode="json")

    @app.get("/v1/adapters/{adapter_id}/ingest-log")
    async def adapter_ingest_log(
        adapter_id: str, limit: int = Query(default=100, ge=1, le=1000)
    ) -> list[dict[str, Any]]:
        """Batches ingested from one adapter, newest first (``forge_core.records_log``)."""
        if registry.get_manifest(adapter_id) is None:
            raise HTTPException(404, f"Adapter '{adapter_id}' not found")
        return await registry.ingest_log(adapter_id, limit=limit)

    @app.get("/v1/ingest/log")
    async def ingest_log(
        adapter_id: str | None = None, limit: int = Query(default=100, ge=1, le=1000)
    ) -> list[dict[str, Any]]:
        """The ingest log across adapters, newest first."""
        return await registry.ingest_log(adapter_id, limit=limit)

    @app.get("/v1/ingest/stats")
    async def ingest_stats() -> dict[str, Any]:
        """Pipeline counters plus, when the gRPC server runs, per-session state."""
        servicer = runtime.get("servicer")
        return {
            "pipeline": pipeline.describe(),
            "grpc": servicer.snapshot() if servicer is not None else None,
        }

    # ------------------------------------------------------------------
    # Write-back (hub → spoke, FB-054)
    # ------------------------------------------------------------------

    @app.post("/v1/adapters/{adapter_id}/write", response_model=WriteResponseModel)
    async def write_to_adapter(
        adapter_id: str,
        request: WriteRequestModel,
        _user: ForgeUser = Depends(require_scope("adapters:write")),  # noqa: B008
    ) -> WriteResponseModel:
        """Push a value into a spoke's source system through its ``Write`` RPC.

        The spoke must have registered with ``capabilities.write`` and
        advertised ``grpc_callback_url`` on Configure. With ``confirm`` the
        spoke's read-back record is returned.
        """
        await _admitted_for(adapter_id, Door.WRITE)
        try:
            outcome = await dispatcher.write(
                adapter_id, request.tag_path, request.value, confirm=request.confirm
            )
        except WriteDispatchError as exc:
            raise HTTPException(_WRITE_HTTP_STATUS.get(exc.code, 500), exc.message) from exc
        return WriteResponseModel(
            adapter_id=adapter_id,
            tag_path=request.tag_path,
            success=outcome.success,
            message=outcome.message,
            readback=outcome.readback.model_dump(mode="json") if outcome.readback else None,
        )

    @app.get("/v1/adapters/{adapter_id}/tags")
    async def discover_adapter_tags(adapter_id: str) -> dict[str, Any]:
        """Tags the spoke exposes to the hub (its ``Discover`` RPC)."""
        try:
            tags = await dispatcher.discover(adapter_id)
        except WriteDispatchError as exc:
            raise HTTPException(_WRITE_HTTP_STATUS.get(exc.code, 500), exc.message) from exc
        return {"adapter_id": adapter_id, "tags": tags}

    @app.get("/v1/writes")
    async def write_stats() -> dict[str, Any]:
        """Write-back callbacks known to the hub, with per-adapter counters."""
        return dispatcher.snapshot()

    # ------------------------------------------------------------------
    # Pull RPCs on the spoke: backfill + subscriptions (FB-061)
    # ------------------------------------------------------------------

    @app.post("/v1/adapters/{adapter_id}/backfill")
    async def backfill_adapter(
        adapter_id: str,
        request: BackfillRequestModel,
        _user: ForgeUser = Depends(require_scope("adapters:write")),  # noqa: B008
    ) -> dict[str, Any]:
        """Replay ``[start_time, end_time]`` from the spoke into the pipeline.

        Each batch is ingested like a pushed one and logged under session
        ``backfill``. Returns the totals; records already ingested stay
        ingested when the stream fails part-way.
        """
        admission = await _admitted_for(adapter_id, Door.BACKFILL)
        if request.end_time < request.start_time:
            raise HTTPException(422, "end_time must not be before start_time")
        try:
            outcome = await backfill_into_pipeline(
                dispatcher,
                pipeline,
                adapter_id=adapter_id,
                start=request.start_time,
                end=request.end_time,
                tags=request.tags,
                max_records=request.max_records,
                manifest=admission.manifest,
                batch_size=request.batch_size,
                on_batch=registry.log_batch,
                release=admission.release,
            )
        except NotInRelease as not_in:
            # a value the agreed release does not define: refused by its cause, not a fault of
            # the way to the module (FB-428); the pull ends at it
            raise _refused_value(admission, Door.BACKFILL, not_in) from not_in
        except WriteDispatchError as exc:
            raise HTTPException(_WRITE_HTTP_STATUS.get(exc.code, 500), exc.message) from exc
        except StoreUnavailableError as exc:
            # The hub could not store what the module handed over in this pull, and says
            # so with the cause. What a pull loses then is BACKLOG FB-394.
            raise _store_unavailable(exc) from exc
        return outcome.to_dict()

    @app.post("/v1/adapters/{adapter_id}/collect")
    async def collect_adapter(
        adapter_id: str,
        request: CollectRequestModel | None = None,
        _user: ForgeUser = Depends(require_scope("adapters:write")),  # noqa: B008
    ) -> dict[str, Any]:
        """Pull the records the spoke has queued for push (``Collect``, FB-071).

        The spoke hands each record over once; batches are ingested like
        pushed ones and logged under session ``collect``.
        """
        admission = await _admitted_for(adapter_id, Door.COLLECT)
        options = request or CollectRequestModel()
        try:
            outcome = await collect_into_pipeline(
                dispatcher,
                pipeline,
                adapter_id=adapter_id,
                max_records=options.max_records,
                manifest=admission.manifest,
                batch_size=options.batch_size,
                on_batch=registry.log_batch,
                release=admission.release,
            )
        except NotInRelease as not_in:
            raise _refused_value(admission, Door.COLLECT, not_in) from not_in
        except WriteDispatchError as exc:
            raise HTTPException(_WRITE_HTTP_STATUS.get(exc.code, 500), exc.message) from exc
        except StoreUnavailableError as exc:
            # The hub could not store what the module handed over in this pull, and says
            # so with the cause. What a pull loses then is BACKLOG FB-394.
            raise _store_unavailable(exc) from exc
        return outcome.to_dict()

    @app.post("/v1/adapters/{adapter_id}/subscriptions")
    async def open_subscription(
        adapter_id: str,
        request: SubscribeRequestModel,
        _user: ForgeUser = Depends(require_scope("adapters:write")),  # noqa: B008
    ) -> dict[str, Any]:
        """Subscribe to the spoke's record stream; records flow into the pipeline."""
        admission = await _admitted_for(adapter_id, Door.SUBSCRIPTION)

        def refused(not_in: NotInRelease) -> str:
            # the subscription ends with the cause in its last_error (FB-428)
            return _note_value(admission, Door.SUBSCRIPTION, not_in) or str(not_in)

        try:
            handle = await subscriptions.start(
                adapter_id, request.tags, release=admission.release, on_value_refused=refused
            )
        except WriteDispatchError as exc:
            raise HTTPException(_WRITE_HTTP_STATUS.get(exc.code, 500), exc.message) from exc
        return handle.to_dict()

    @app.get("/v1/adapters/{adapter_id}/subscriptions")
    async def list_subscriptions(adapter_id: str) -> list[dict[str, Any]]:
        return [h.to_dict() for h in subscriptions.list(adapter_id)]

    @app.delete("/v1/adapters/{adapter_id}/subscriptions/{subscription_id}")
    async def close_subscription(
        adapter_id: str,
        subscription_id: str,
        _user: ForgeUser = Depends(require_scope("adapters:write")),  # noqa: B008
    ) -> dict[str, Any]:
        """Unsubscribe at the spoke and stop ingesting; flushes what is buffered."""
        try:
            handle = await subscriptions.stop(adapter_id, subscription_id)
        except KeyError as exc:
            raise HTTPException(404, str(exc.args[0] if exc.args else exc)) from None
        return handle.to_dict()

    @app.get("/v1/subscriptions")
    async def all_subscriptions() -> dict[str, Any]:
        return subscriptions.snapshot()

    # ------------------------------------------------------------------
    # Platform info
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # Reading records back (FB-374)
    # ------------------------------------------------------------------

    def _the_store() -> RecordStore:
        if record_store is None:
            raise HTTPException(
                status_code=503,
                detail={"cause": "NO_RECORD_STORE", "message": "this hub has no record store"},
            )
        return record_store

    @app.get("/v1/records")
    async def record_history(
        tag_path: str = Query(min_length=1),
        start: datetime = Query(),  # noqa: B008
        end: datetime | None = Query(default=None),  # noqa: B008
        limit: int = Query(default=1000, ge=1, le=10_000),
        after: UUID | None = Query(default=None),  # noqa: B008
        _user: ForgeUser = Depends(require_scope("records:read")),  # noqa: B008
    ) -> dict[str, Any]:
        """A tag's records from ``start`` up to ``end`` (now when not given), oldest first.

        ``more`` says whether the history was cut short at ``limit``. ``next`` is then the
        place to go on from: ask again with its ``start`` and ``after``, and no record is
        given twice or passed over, however many share one time. A read that fails says
        so: an empty list means there are none.
        """
        until = end if end is not None else utc_now()
        for name, moment in (("start", start), ("end", until)):
            if moment.tzinfo is None:  # one clock: a time without a zone is no time
                raise HTTPException(status_code=422, detail=f"{name} carries no time zone")
        if start >= until:
            raise HTTPException(status_code=422, detail="start is not before end")
        store = _the_store()
        try:
            records, more = await store.history(tag_path, start, until, limit=limit, after=after)
        except ReadRefusedError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except StoreUnavailableError as exc:
            raise _store_unavailable(exc) from exc
        except RecordUnreadableError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        last = records[-1] if records else None
        return {
            "tag_path": tag_path,
            "start": start.isoformat(),
            "end": until.isoformat(),
            "count": len(records),
            "more": more,
            "next": (
                {
                    "start": last.timestamp.source_time.isoformat(),
                    "after": str(last.record_id),
                }
                if more and last is not None
                else None
            ),
            "records": [_record_as_json(record) for record in records],
        }

    @app.get("/v1/records/latest")
    async def record_latest(
        tag_path: str = Query(min_length=1),
        _user: ForgeUser = Depends(require_scope("records:read")),  # noqa: B008
    ) -> dict[str, Any]:
        """A tag's newest record, or ``null`` when it has none."""
        store = _the_store()
        try:
            record = await store.latest(tag_path)
        except ReadRefusedError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except StoreUnavailableError as exc:
            raise _store_unavailable(exc) from exc
        except RecordUnreadableError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        return {
            "tag_path": tag_path,
            "record": _record_as_json(record) if record is not None else None,
        }

    # -- alarms (FB-420): the hub's own ISA-18.2 engine -------------------------------------

    @app.get("/v1/alarms")
    async def alarms_active(
        area: str | None = Query(default=None),
        priority: str | None = Query(default=None),
        limit: int = Query(default=100, ge=1, le=1000),
        _user: ForgeUser = Depends(require_scope("alarms:read")),  # noqa: B008
    ) -> dict[str, Any]:
        """The alarms the hub holds that are not NORMAL, most severe first."""
        return {"alarms": await alarms.get_active_alarms(area=area, priority=priority, limit=limit)}

    @app.post("/v1/alarms/{alarm_id}/acknowledge")
    async def alarm_acknowledge(
        alarm_id: str,
        user: ForgeUser = Depends(require_scope("alarms:acknowledge")),  # noqa: B008
    ) -> dict[str, Any]:
        """Acknowledge an alarm as the signed-in person, who is recorded on it (FB-369)."""
        if await alarms.get_alarm(alarm_id) is None:
            raise HTTPException(status_code=404, detail=f"no alarm {alarm_id}")
        if not await alarms.acknowledge_alarm(alarm_id, operator=user.user_id):
            state = (await alarms.get_alarm(alarm_id) or {}).get("state")
            raise HTTPException(
                status_code=409, detail=f"alarm {alarm_id} cannot be acknowledged in {state}"
            )
        return {"alarm": await alarms.get_alarm(alarm_id)}

    @app.get("/v1/info")
    async def platform_info() -> dict[str, Any]:
        """Platform metadata."""
        return {
            "platform": "forge",
            "version": "0.1.0",
            "grpc_port": grpc_port,
            "grpc_enabled": grpc_enabled,
            "auth": auth_describe(),
            # sessions on the module link: refused and replaced by cause (FB-292)
            "link_sessions": (
                runtime["servicer"].describe_sessions() if runtime.get("servicer") else None
            ),
            "grpc_tls": {
                **(grpc_tls.describe() if grpc_tls is not None else {"enabled": False}),
                "required": grpc_require_tls,
            },
            "adapters_registered": len(registry.list_all()),
            "adapter_registry": registry.describe(),
            # what the hub admitted and refused, by cause and by module, and that approvals
            # are read from the specs' own fields, not yet signed (D-18, FB-256, FB-486)
            "admission": {
                **admissions.describe(),
                "admitted": sorted(
                    item.adapter_id for item in registry.list_all() if item.admitted
                ),
                # what was agreed with each admitted module's instance (D-15 T-3, FB-164)
                "agreements": {
                    item.adapter_id: admission.agreement.describe()
                    for item in registry.list_all()
                    if (admission := registry.admission(item.adapter_id)) is not None
                },
            },
            # where records are kept, and whether it can be reached (FB-374); None means
            # this app was built with no store and keeps a bounded buffer in memory
            "record_store": record_store.describe() if record_store is not None else None,
            # whether the hub has read its kept clock judgements (since when, or why not: until
            # it has, it takes no record of any module), and which changes are not kept (FB-460)
            "clock_judgements": pipeline.gates.describe_judgements(),
            # the shift calendar versions the hub holds, and each document it refused with
            # its cause (FB-375); a hub given no place to read one from says so
            "shift_calendar": calendars.describe(),
            "ot_module": (
                ot_host.status()
                if ot_host is not None
                else (
                    {
                        "admitted": False,
                        "cause": ot_refused.cause,
                        "refusal": str(ot_refused),
                        "instance_id": ot_refused.instance_id,
                    }
                    if ot_refused is not None
                    else None
                )
            ),
            "services": dict(services),
        }

    # ------------------------------------------------------------------
    # Context Engine (F21) and Schema Registry (F20), served by the hub
    # (FB-001). The routes that change state require the matching write
    # scope; reads, enrichment, shift resolution, compatibility checks and
    # diffs are open to any authenticated caller.
    # ------------------------------------------------------------------

    app.include_router(
        build_context_router(
            equipment_store=equipment_store,
            calendars=calendars,
            write_dependencies=[Depends(require_scope("context:write"))],
        )
    )
    app.include_router(
        build_registry_router(
            schema_store,
            write_dependencies=[Depends(require_scope("schemas:write"))],
        )
    )

    # ------------------------------------------------------------------
    # Mount curation sub-application
    # ------------------------------------------------------------------

    try:
        from forge_hub.curation.service import create_curation_app

        # A record the curation service takes names a module admitted in this process, as its
        # source and its lineage, or it is refused before anything is curated (FB-256); and it
        # is held to the release each module it names agreed (FB-428).
        async def _curate_admitted(adapter_id: str) -> Admission:
            return await _admitted_for(adapter_id, Door.CURATE)

        async def _curate_refused(admission: Admission, not_in: NotInRelease) -> None:
            raise _refused_value(admission, Door.CURATE, not_in)

        curation_app = create_curation_app(
            engine=curation, admitted=_curate_admitted, refused=_curate_refused
        )
        app.mount("/curation", curation_app)
        services["curation"] = "/curation"
        logger.info("Curation sub-application mounted at /curation")
    except Exception:
        logger.warning("Curation service not available — skipping mount")

    #: where this app keeps records; None for an app built with no store
    app.state.record_store = record_store
    return app


def _store_unavailable(error: StoreUnavailableError) -> HTTPException:
    return HTTPException(
        status_code=503, detail={"cause": "STORAGE_UNAVAILABLE", "message": str(error)}
    )


def _record_as_json(record: ContextualRecord) -> dict[str, Any]:
    """A record as JSON, with what its value is beside it.

    JSON has no number for "not a number" and nothing for bytes. Such a value goes as the
    text the store keeps, and ``raw_kind`` says what the text stands for: bytes, a float
    that is not a number, and a JSON value that holds one somewhere inside it (a ``json``
    value given as a text is that text, never an object changed to fit).
    """
    kind, text = encode_value(record.value.raw)
    item = record.model_dump(mode="json", exclude={"value": {"raw"}})
    raw = record.value.raw
    if kind == "bytes" or (kind == "float" and not math.isfinite(raw)):
        raw = text
    elif kind == "json":
        try:
            json.dumps(raw, allow_nan=False)
        except ValueError:
            raw = text
    item["value"]["raw"] = raw
    item["value"]["raw_kind"] = kind
    return item


def hub_app() -> FastAPI:
    """The app the hub's image runs: its records are kept in its time-series database.

    The store is named here, once, from the environment. It is never chosen by what
    happens to be reachable: a database that is down is a store that refuses (FB-374).
    """
    timescale = StorageConfig.from_env().timescale
    return create_app(
        record_store=TimescaleRecordStore(
            timescale.dsn,
            min_size=timescale.min_pool_size,
            max_size=timescale.max_pool_size,
            secrets=(timescale.password,),  # never part of a cause that is shown
        )
    )


# ---------------------------------------------------------------------------
# Default app instance (for uvicorn)
# ---------------------------------------------------------------------------

app = hub_app()
