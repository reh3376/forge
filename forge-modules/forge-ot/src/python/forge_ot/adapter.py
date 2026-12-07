"""OT Module Adapter — the full adapter implementation for SCADA/PLC data.

This is the most capable adapter in Forge: it implements all 5 capability
mixins (read, write, subscribe, backfill, discover). It wires together:

    Tag Engine       → 9-type tag system with providers
    i3X Browse API   → CESMII-shaped tag hierarchy navigation
    Enrichment       → Context resolvers (area, equipment, batch, mode)
    Store-and-Forward → SQLite buffer for connectivity loss
    OPC-UA Client    → Hardened PLC communication

The adapter follows the standard Forge lifecycle:
    configure(params) → start() → collect()/subscribe() → stop()

Control path (FB-065): when ``configure`` receives ``control_config`` (a
dict) or ``control_config_path`` (a JSON file) and the adapter was built
with :class:`~forge_ot.control.runtime.ControlDependencies`, it
composes a :class:`~forge_ot.control.runtime.ControlRuntime`
(write engine, recipe adapter, PLC CIP runner, changeover orchestrator and
MQTT ingress). ``start``/``stop`` drive it, and hub writes to Standard
tags go through its write engine (validation, review, interlocks, authorisation, write with
read-back).
"""

from __future__ import annotations

import inspect
import logging
from collections import deque
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from forge_core.adapter.interface import (
    AdapterBase,
    BackfillProvider,
    DiscoveryProvider,
    SubscriptionProvider,
    WritableAdapter,
)
from forge_core.clock import (
    SOURCE_TIMESTAMP_ORIGINS,
    ClockRefusedError,
    SourceStampMissingError,
    TimeDoubt,
)
from forge_core.clock_judgement import Condition, Doubt
from forge_core.models.adapter import (
    AdapterCapabilities,
    AdapterHealth,
    AdapterManifest,
    AdapterState,
    AdapterTier,
    DataContract,
    TimeGovernance,
)
from forge_ot.context.record_builder import build_ot_record
from forge_ot.context.resolvers import EnrichmentPipeline
from forge_ot.context.store_forward import StoreForwardBuffer
from forge_ot.control.config import load_control_config, parse_control_config
from forge_ot.control.models import DataType, WriteRequest, WriteRole, WriteStatus
from forge_ot.control.runtime import ControlDependencies, ControlRuntime

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable, Sequence

    from forge_core.clock_judgement import Judgement
    from forge_core.models.contextual_record import ContextualRecord
    from forge_ot.control.connections import ConnectionClock
    from forge_ot.tag_engine.models import BaseTag, TagValue
    from forge_ot.tag_engine.persistence import TagRefusal
    from forge_ot.tag_engine.registry import TagRegistry

logger = logging.getLogger(__name__)


def parse_source_timestamp_origins(declared: Any) -> dict[str, str]:
    """``source_timestamp_origin`` from ``configure`` params: a string, or a dict by connection.

    Every value must be one of the one-clock record's origins; anything else is a
    configuration error and is refused at configure time.
    """
    mapping = {"*": declared} if isinstance(declared, str) else dict(declared)
    for connection, origin in mapping.items():
        if origin not in SOURCE_TIMESTAMP_ORIGINS:
            msg = (
                f"source_timestamp_origin for connection {connection!r} must be one of "
                f"{SOURCE_TIMESTAMP_ORIGINS}; got {origin!r}"
            )
            raise ValueError(msg)
    return mapping


#: The most values one connection's clock may have waiting for its next reading. A full
#: room releases its oldest early, marked; it never drops one (FB-389, O-6).
WAITING_LIMIT = 10_000
#: The cause a refused tag definition is counted under on ``AdapterHealth.refusals`` (FB-375).
TAG_REFUSED = "tag_refused"
#: Why a value waiting when the module stopped was released before its clock's next reading.
RELEASED_AT_STOP = "released at stop: the module stopped before the next reading of its clock"
#: Why a value was released when its clock became unreadable: its record is marked
#: ``clock_failure``.
RELEASED_UNREADABLE = "the clock could not be read after this value"
#: Why a value asked for by a collect before its clock's next reading is judged without one.
COLLECTED_EARLY = "collected before the next reading of its clock"
#: Why the oldest value of a full waiting room was released before its clock's next reading.
RELEASED_ROOM_FULL = "released before the next reading: the waiting room was full"

#: The reason a record carries (FB-420) for each way a value is let go before its clock's
#: next reading. Every such way has one: a test holds this table to the constants above.
RELEASE_REASONS: dict[str, TimeDoubt] = {
    RELEASED_UNREADABLE: TimeDoubt.CLOCK_UNREADABLE,
    RELEASED_ROOM_FULL: TimeDoubt.ROOM_FULL,
    RELEASED_AT_STOP: TimeDoubt.MODULE_STOPPED,
    COLLECTED_EARLY: TimeDoubt.COLLECTED_EARLY,
}
#: The reason a record carries for each of the judge's own. ``NO_READING_AFTER`` has none of
#: its own: the judge gives it only to a value let go early, whose reason is why it was let go.
JUDGED_REASONS: dict[Doubt, TimeDoubt] = {
    Doubt.MOVED: TimeDoubt.MOVED,
    Doubt.REPEATED: TimeDoubt.REPEATED,
    Doubt.TOO_WIDE: TimeDoubt.TOO_WIDE,
    Doubt.BEFORE_READINGS: TimeDoubt.BEFORE_READINGS,
    Doubt.AFTER_ARRIVAL: TimeDoubt.AFTER_ARRIVAL,
    Doubt.OTHER_CLOCK: TimeDoubt.OTHER_CLOCK,
}


def reason_of(judgement: Judgement, released: str | None) -> TimeDoubt | None:
    """Why a judged time is not reliable, as its record says it: why the value was let go
    early when it was, else the judge's reason. None for a reliable time. There is no
    fallback: a way of being not reliable that has no reason in the list is a fault of this
    module, and fails here instead of reaching the hub unnamed."""
    if judgement.reliable:
        return None
    if released is not None:
        return RELEASE_REASONS[released]
    if judgement.doubt is None:
        msg = f"a time judged not reliable with no reason: {judgement.cause!r}"
        raise ValueError(msg)
    return JUDGED_REASONS[judgement.doubt]


@dataclass(frozen=True)
class ValueTime:
    """What a live value's time is worth: its time in Forge's, as a record would carry it."""

    source_time: datetime | None  # in Forge's time; None when nothing is known to judge it by
    as_sent: datetime | None  # the stamp as the controller sent it
    margin_seconds: float | None  # the true time is within source_time plus or minus this
    reliable: bool  # reliable for sequence (O-4)
    condition: Condition  # the condition of the clock that stamped it
    cause: str | None  # why it is not reliable


@dataclass(frozen=True)
class _Waiting:
    """A value its controller's clock stamped, waiting for the next reading of that clock."""

    path: str
    connection: str
    tag: BaseTag
    value: TagValue
    enrichment: Any
    clock: ConnectionClock


class OTModuleAdapter(
    AdapterBase,
    SubscriptionProvider,
    WritableAdapter,
    BackfillProvider,
    DiscoveryProvider,
):
    """Full-capability OT adapter for SCADA/PLC integration.

    This adapter is instantiated once per Forge deployment.  It owns:
        - A TagRegistry (shared with the tag engine and providers)
        - An EnrichmentPipeline (resolvers for context fields)
        - A StoreForwardBuffer (SQLite-based reliability)
        - Subscription management (callback dispatch)
    """

    manifest = AdapterManifest(
        # one identity, the approved FACTS spec's (FB-144): the manifest file beside this
        # module and the specs carry the same five values
        adapter_id="forge-ot",
        name="Forge OT/SCADA Module — OPC-UA Adapter",
        version="0.5.0",
        type="BIDIRECTIONAL",
        protocol="opcua+mqtt+amqp",
        tier=AdapterTier.OT,
        capabilities=AdapterCapabilities(
            read=True,
            write=True,
            subscribe=True,
            backfill=True,
            discover=True,
        ),
        data_contract=DataContract(
            schema_ref="forge://schemas/forge-ot/v0.3.0",
            output_format="contextual_record",
            context_fields=["area", "equipment_id", "site"],
        ),
        health_check_interval_ms=5000,
        # One clock (FB-090): the module's defaults; each PLC connection declares its own
        # origin and cadence in the control config (PlcConnectionSpec), which must agree.
        time_governance=TimeGovernance(
            time_source="hub-ntp",
            sync_protocol="ntp",
            clock_read_method="opcua-current-time",
            clock_probe_interval_seconds=30,
            source_timestamp_origin="server",
            tolerance_class="T0",
        ),
    )

    def __init__(
        self,
        registry: TagRegistry,
        enrichment: EnrichmentPipeline | None = None,
        buffer: StoreForwardBuffer | None = None,
        *,
        control: ControlDependencies | None = None,
    ) -> None:
        super().__init__()
        self._registry = registry
        self._enrichment = enrichment or EnrichmentPipeline()
        self._buffer = buffer
        self._control_deps = control
        self._control: ControlRuntime | None = None
        self._subscriptions: dict[str, _Subscription] = {}
        self._next_sub_id: int = 0
        self._started_at: datetime | None = None
        self._hub_connected: bool = True
        # Where every record this module builds goes: its link to the hub (FB-373).
        self._outbound: Callable[[ContextualRecord], None] | None = None
        # connection name -> declared source_timestamp_origin ("*" applies to every
        # connection); the FACTS time_governance section takes this over with FB-090.
        self._source_timestamp_origins: dict[str, str] = {}
        #: Each tag definition refused when the site's tags were loaded, with its cause
        #: (FB-375). It stands until the module starts over corrected definitions.
        self._tags_refused: list[str] = []
        # connection name -> the refusal standing on it for its clock (FB-093).
        self._clock_refused: dict[str, str] = {}
        #: connection -> why its clock is in fault (WIDE): shown, and stops nothing (FB-389)
        self._clock_faults: dict[str, str] = {}
        #: connection -> the values waiting for the next reading of its clock, in the order
        #: they arrived (FB-389). Live values never wait: the registry has them already.
        self._waiting: dict[str, deque[_Waiting]] = {}
        #: values released before a reading after them came, by cause (never dropped, O-6)
        self.released_early: dict[str, int] = {}
        #: values sent as not reliable for sequence, by the reason on the record: a code of
        #: the governed list time-doubts (until FB-420's alert)
        self.not_reliable: dict[str, int] = {}

    @property
    def control_runtime(self) -> ControlRuntime | None:
        """The composed control path, once ``configure`` has built it."""
        return self._control

    # ------------------------------------------------------------------
    # AdapterLifecycle
    # ------------------------------------------------------------------

    async def configure(self, params: dict[str, Any]) -> None:
        """Receive connection parameters from the hub.

        For the OT Module, params can include:
            - buffer_db_path: SQLite buffer path
            - max_buffer_age_hours: Retention period
            - control_config: OTControlConfig document (dict)
            - control_config_path: path to an OTControlConfig JSON file
            - source_timestamp_origin: which clock stamps each connection's values
              (one-clock record P-4: ``device``, ``server``, ``edge`` or ``forge``),
              one string for every connection or a dict keyed by connection name
              (``"*"`` as the default). A value that arrives without a source stamp
              on a connection not declared ``forge`` is refused (FB-088).
        """
        self._state = AdapterState.CONNECTING

        declared = params.get("source_timestamp_origin")
        if declared is not None:
            self._source_timestamp_origins = parse_source_timestamp_origins(declared)

        if self._buffer is None and params.get("buffer_db_path"):
            self._buffer = StoreForwardBuffer(
                db_path=params["buffer_db_path"],
                max_age_hours=params.get("max_buffer_age_hours", 72.0),
            )

        document = params.get("control_config")
        path = params.get("control_config_path")
        if document or path:
            if self._control_deps is None:
                msg = (
                    "control_config given but the adapter was built without "
                    "ControlDependencies (write_dispatcher)"
                )
                raise ValueError(msg)
            if self._control is not None and self._control.started:
                await self._control.stop()
            config = parse_control_config(document) if document else load_control_config(path)
            # The site every record carries is the one this configuration declares (FB-375).
            self._enrichment = self._enrichment.at_site(config.site)
            self._control = ControlRuntime(
                config,
                self._control_deps,
                registry=self._registry,
                time_governance=self.manifest.time_governance,
                origins=self._source_timestamp_origins,
            )
            self._clock_refused.clear()
            self._clock_faults.clear()
            self._waiting.clear()
            if self._control.connections is not None:
                self._control.connections.add_clock_listener(self._on_clock_state)
                self._control.connections.add_reading_listener(self._release)
            logger.info("OT control runtime composed: %s", config.describe())

    async def start(self) -> None:
        """Begin active operation."""
        if self._buffer:
            self._buffer.open()

        # Register for tag change notifications (TagRegistry.on_change is
        # synchronous; test doubles may hand back an awaitable).
        registration = self._registry.on_change(self._on_tag_change)
        if inspect.isawaitable(registration):
            await registration

        if self._control is not None:
            await self._control.start()

        # A module that could not load a tag its site declares is not reading that tag: it
        # says so from its start (FB-375), and only a start over corrected files ends it.
        self._state = AdapterState.DEGRADED if self._tags_refused else AdapterState.HEALTHY
        self._started_at = datetime.now(UTC)
        logger.info("OTModuleAdapter started")

    async def stop(self) -> None:
        """Graceful shutdown."""
        self._state = AdapterState.STOPPED

        if self._control is not None:
            await self._control.stop()

        # Nothing more arrives. What still waits for a reading of its clock goes now, judged
        # by what is known and marked, while the module's link is still open: a module that
        # stops loses nothing for its clock's sake (O-6).
        for connection in list(self._waiting):
            await self._release(connection, without_next=RELEASED_AT_STOP)

        # Flush remaining buffered records
        if self._buffer and self._buffer.is_open:
            self._buffer.prune()
            self._buffer.close()

        self._subscriptions.clear()
        logger.info("OTModuleAdapter stopped")

    async def health(self) -> AdapterHealth:
        """Return current health status."""
        uptime = 0.0
        if self._started_at:
            uptime = (datetime.now(UTC) - self._started_at).total_seconds()

        return AdapterHealth(
            adapter_id=self.manifest.adapter_id,
            state=self._state,
            last_check=datetime.now(UTC),
            last_healthy=self._started_at if self._state == AdapterState.HEALTHY else None,
            records_collected=self._records_collected,
            records_failed=self._records_failed,
            uptime_seconds=uptime,
            **self.refusal_health(
                "; ".join(self._clock_faults.values()) if self._clock_faults else self._tags_message
            ),
        )

    def tags_refused(self, refusals: Sequence[TagRefusal]) -> None:
        """Take the tag definitions refused when the site's tags were loaded (FB-375).

        A refused definition is never only a log line. Each counts under ``tag_refused`` on
        ``refusals`` and on the ``forge.ingest.refused`` metric, the last is ``last_refusal``
        and the health's ``error_message``, and the adapter is DEGRADED from its start. They
        are definitions, not values: ``records_failed`` does not count them.
        """
        from forge_core import telemetry

        self._tags_refused = [str(refusal) for refusal in refusals]
        if not self._tags_refused:
            return
        self._refusals[TAG_REFUSED] = len(self._tags_refused)
        self._last_refusal = self._tags_message
        for _ in self._tags_refused:
            telemetry.record_refusal(self.adapter_id, TAG_REFUSED)
        if self._state == AdapterState.HEALTHY:
            self._state = AdapterState.DEGRADED

    @property
    def _tags_message(self) -> str | None:
        """What the health says of the refused definitions: how many, and the last one."""
        if not self._tags_refused:
            return None
        count = len(self._tags_refused)
        return (
            f"{count} tag definition{'s were' if count != 1 else ' was'} refused at load; "
            f"the last: {self._tags_refused[-1]}"
        )

    async def _on_clock_state(
        self, name: str, previous: Condition, condition: Condition, cause: str | None
    ) -> None:
        """A PLC connection's clock changed condition (FB-389).

        Unreadable is a refusal, never silent: counted under its cause on ``refusals``,
        named on ``last_refusal`` and ``error_message``, the adapter DEGRADED, the
        ``forge.ingest.refused`` metric (:meth:`refuse`); the values that waited on the clock
        are released with what is known of them, marked, never dropped. In fault (``WIDE``)
        is not a refusal: the adapter is DEGRADED with the cause on ``error_message`` and
        nothing stops. A steady or readable clock clears what it caused.
        """
        if condition is Condition.UNREADABLE:
            message = f"connection '{name}': {cause}"
            await self._release(name, without_next=RELEASED_UNREADABLE)
            self._clock_faults.pop(name, None)
            self._clock_refused[name] = message
            self.refuse(ClockRefusedError(message, cause="clock_unreadable"))
            return
        # Readable again, steady or not: the refusal it caused is over (a clock in fault
        # stops nothing, O-6). Its count stays on ``refusals``.
        cleared = self._clock_refused.pop(name, None)
        if cleared is not None and self._last_refusal == cleared:
            others = list(self._clock_refused.values())
            self._last_refusal = others[-1] if others else self._tags_message
        if condition is Condition.WIDE:
            self._clock_faults[name] = f"connection '{name}': clock in fault: {cause}"
            if self._state == AdapterState.HEALTHY:
                self._state = AdapterState.DEGRADED
            return
        self._clock_faults.pop(name, None)
        if (
            self._state == AdapterState.DEGRADED
            and not self._clock_refused
            and not self._clock_faults
            and not self._tags_refused
            and self._last_refusal is None
        ):
            self._state = AdapterState.HEALTHY
            logger.info("%s: clock of '%s' %s; healthy again", self.adapter_id, name, condition)

    def source_timestamp_origin_for(self, tag: BaseTag) -> str | None:
        """The origin declared for the tag's connection, or None (FB-088).

        The connection's spec in the control config declares it first (FB-094 step 2:
        the same declaration names the clock the probe measures), then the ``configure``
        params' map, then the FACTS ``time_governance`` declaration on the manifest
        (FB-090): the connection's own entry, else the module's default.
        """
        connection = getattr(tag, "connection_name", None)
        if not connection:
            return None
        clock = self._clock_for(tag)
        if clock is not None:  # the connection manager names it, once (FB-407)
            return clock.origin
        origins = self._source_timestamp_origins
        declared = origins.get(connection) or origins.get("*")
        if declared:
            return declared
        # the FACTS declaration (FB-090): the spoke's default, or the connection's own entry
        governance = self.manifest.time_governance
        return governance.origin_for(connection) if governance is not None else None

    def _clock_for(self, tag: BaseTag) -> ConnectionClock | None:
        """How the clock of the tag's connection is named and held, from the connection
        manager, or None for a tag no managed connection reads."""
        connection = getattr(tag, "connection_name", None)
        if not connection or self._control is None or self._control.connections is None:
            return None
        return self._control.connections.clock(connection)

    # ------------------------------------------------------------------
    # AdapterBase.collect() — core read interface
    # ------------------------------------------------------------------

    async def collect(self) -> AsyncIterator[ContextualRecord]:
        """Yield ContextualRecords for all tags with updated values.

        Called periodically by the hub to collect current state.
        """
        all_paths = await self._registry.list_paths()

        for path in all_paths:
            tag = await self._registry.get_definition(path)
            tag_value = await self._registry.get_value(path)
            if tag is None or tag_value is None:
                continue
            if getattr(tag, "connection_name", None) in self._clock_refused:
                # The connection's clock cannot be read: it delivers nothing, its last
                # values included. The refusal itself is on the health.
                continue
            waiting = self._snapshot(tag, tag_value)
            judgement, released = None, None
            if waiting is not None:
                # asked for now, before the next reading: judged by what is known, marked. A
                # look at a value, not its release: it is not counted as released early (found
                # by the attack on FB-389 part 2: one value counted three times).
                judgement = self._judge(waiting)
                if judgement is None:
                    released = COLLECTED_EARLY
                    judgement = self._judge(waiting, without_next=released, count=False)
                if judgement is None:
                    continue  # its clock has not been read: nothing to deliver (L-3)
            try:
                if waiting is not None and judgement is not None:
                    record = self._build(waiting, judgement, released=released)
                    self._counted(record)
                else:
                    record = build_ot_record(
                        tag=tag,
                        tag_value=tag_value,
                        enrichment=self._enrichment.enrich(tag),
                        source_timestamp_origin=self.source_timestamp_origin_for(tag),
                    )
                self._records_collected += 1
                yield record
            except SourceStampMissingError as exc:
                self.refuse(exc)
            except Exception:
                self._records_failed += 1
                logger.exception("Failed to build record for %s", path)

    # ------------------------------------------------------------------
    # SubscriptionProvider
    # ------------------------------------------------------------------

    async def subscribe(
        self,
        tags: list[str],
        callback: Any,
    ) -> str:
        """Subscribe to value changes on the listed tag paths.

        The callback is invoked with each ContextualRecord when a
        subscribed tag's value changes.
        """
        self._next_sub_id += 1
        sub_id = f"ot-sub-{self._next_sub_id}"
        self._subscriptions[sub_id] = _Subscription(
            id=sub_id,
            tags=set(tags),
            callback=callback,
        )
        logger.debug("Subscription %s created for %d tags", sub_id, len(tags))
        return sub_id

    async def unsubscribe(self, subscription_id: str) -> None:
        """Cancel an active subscription."""
        removed = self._subscriptions.pop(subscription_id, None)
        if removed:
            logger.debug("Subscription %s cancelled", subscription_id)

    # ------------------------------------------------------------------
    # WritableAdapter
    # ------------------------------------------------------------------

    async def write(
        self,
        tag_path: str,
        value: Any,
        *,
        confirm: bool = True,
    ) -> bool:
        """Write a value to a tag (Memory tag or PLC via OPC-UA).

        Memory tags are written straight into the registry. Every other tag
        goes through the control runtime's write engine (validation → review
        → interlocks → authorisation → OPC-UA write + read-back), so a
        hub-originated write is held to the same rules as a recipe download.
        The hub's ``Write`` RPC carries no review token, so a tag configured
        ``two_step_with_review`` refuses this path (``REJECTED_REVIEW``);
        such writes go through the control API's stage/commit endpoints
        (FB-074). Without a control runtime there is no PLC path.
        """
        tag = await self._registry.get_definition(tag_path)
        if tag is None:
            return False

        # Memory tags: direct write
        from forge_ot.opcua_client.types import QualityCode
        from forge_ot.tag_engine.models import MemoryTag

        if isinstance(tag, MemoryTag):
            await self._registry.update_value(tag_path, value, QualityCode.GOOD)
            return True

        if self._control is None:
            logger.warning(
                "Write to '%s' refused: no control runtime (configure with control_config)",
                tag_path,
            )
            return False

        config = self._control.validator.get_config(tag_path)
        request = WriteRequest(
            tag_path=tag_path,
            value=value,
            data_type=config.data_type if config is not None else DataType.FLOAT,
            requestor=self._control.config.requested_by,
            role=WriteRole.ENGINEER,
            reason="hub write",
            area=getattr(tag, "area", "") or "",
            equipment_id=getattr(tag, "equipment_id", "") or "",
        )
        result = await self._control.engine.execute(request)
        if result.status == WriteStatus.CONFIRMED:
            return True
        if result.status == WriteStatus.UNCONFIRMED and not confirm:
            return True
        logger.warning(
            "Write to '%s' %s: %s",
            tag_path,
            result.status.value,
            result.validation_error
            or result.interlock_error
            or result.auth_error
            or result.write_error
            or result.readback_error
            or "read-back mismatch",
        )
        return False

    # ------------------------------------------------------------------
    # BackfillProvider
    # ------------------------------------------------------------------

    async def backfill(
        self,
        tags: list[str],
        start: datetime,
        end: datetime,
        *,
        max_records: int | None = None,
    ) -> AsyncIterator[ContextualRecord]:
        """Backfill is delegated to Forge Historian historian.

        The OT Module does not store history locally — it delegates
        historical queries to the Forge Historian time-series historian
        via its REST API.
        """
        # Stub — Forge Historian integration in Phase 2B
        logger.info(
            "Backfill requested for %d tags [%s → %s] — delegating to Forge Historian",
            len(tags),
            start,
            end,
        )
        return
        yield  # pragma: no cover — makes this an async generator

    async def get_earliest_timestamp(self, tag: str) -> datetime | None:
        """Earliest timestamp delegated to Forge Historian."""
        return None

    # ------------------------------------------------------------------
    # DiscoveryProvider
    # ------------------------------------------------------------------

    async def discover(self) -> list[dict[str, Any]]:
        """Enumerate all registered tags as discoverable points."""
        paths = await self._registry.list_paths()
        results = []
        for path in paths:
            tag = await self._registry.get_definition(path)
            if tag:
                results.append(
                    {
                        "tag_path": tag.path,
                        "data_type": tag.data_type.value,
                        "description": tag.description,
                        "engineering_units": tag.engineering_units,
                        "tag_type": tag.tag_type.value if hasattr(tag, "tag_type") else "unknown",
                    }
                )
        return results

    # ------------------------------------------------------------------
    # Internal: tag change dispatch
    # ------------------------------------------------------------------

    async def _on_tag_change(self, path: str, value: Any = None, quality: Any = None) -> None:
        """Called by TagRegistry when any tag value changes.

        The registry calls ``callback(path, value)``; ``quality`` is optional because the
        value carries it. It was required here, so every change raised inside the real
        registry's notify loop and no subscription fired (found by the FMTS conformance
        kit, FB-155). The definition and value are read from the registry either way.

        A value a controller's clock stamped waits for the next reading of that clock and
        is then judged (FB-389): a copy is taken now, with its context, because the
        registry changes its value in place. Anything else is built at once. Built records
        go to the active subscriptions, then to the hub over the module's link.
        """
        tag = await self._registry.get_definition(path)
        tag_value = await self._registry.get_value(path)
        if tag is None or tag_value is None:
            return
        waiting = self._snapshot(tag, tag_value)
        if waiting is None:
            try:
                record = build_ot_record(
                    tag=tag,
                    tag_value=tag_value,
                    enrichment=self._enrichment.enrich(tag),
                    source_timestamp_origin=self.source_timestamp_origin_for(tag),
                )
            except SourceStampMissingError as exc:
                self.refuse(exc)
                return
            except Exception:
                self._records_failed += 1
                return
            await self._dispatch(path, record)
            return
        room = self._waiting.setdefault(waiting.connection, deque())
        room.append(waiting)
        if len(room) > WAITING_LIMIT:
            # Never dropped (O-6): the oldest goes now, judged by what is known, marked.
            await self._release_one(room, RELEASED_ROOM_FULL)

    def _snapshot(self, tag: BaseTag, tag_value: TagValue) -> _Waiting | None:
        """A copy of a value its controller's clock stamped, or None when no managed clock
        judges it: a Forge-born tag, a connection whose values Forge stamps itself, or a
        value that came with no stamp, which nothing can judge and the record builder
        refuses at once, counted (FB-088). Waiting, it would have held back every value
        behind it."""
        clock = self._clock_for(tag)
        if clock is None or clock.origin == "forge" or tag_value.source_timestamp is None:
            return None
        return _Waiting(
            path=tag.path,
            connection=clock.connection,
            tag=tag,
            value=tag_value.model_copy(),
            enrichment=self._enrichment.enrich(tag),
            clock=clock,
        )

    def time_of(self, tag: BaseTag, tag_value: TagValue) -> ValueTime | None:
        """What a live value's time is worth, as a record of it would say (FB-413).

        Judged between two readings of its clock when the reading after it has come; asked
        for before that, judged by what is known and marked not reliable. None when no
        controller's clock stamped the value: a Forge-born tag, or a connection whose values
        Forge stamps itself. Nothing is counted: a look at a value releases nothing.
        """
        clock = self._clock_for(tag)
        if clock is None or clock.origin == "forge" or self._control is None:
            return None
        connections = self._control.connections
        if connections is None:
            return None
        waiting = _Waiting(tag.path, clock.connection, tag, tag_value, None, clock)
        judgement = self._judge(waiting) or self._judge(
            waiting, without_next="read before the next reading of its clock", count=False
        )
        condition = connections.clock_condition(clock.connection)
        if judgement is None:
            return ValueTime(
                source_time=None,
                as_sent=tag_value.source_timestamp,
                margin_seconds=None,
                reliable=False,
                condition=condition,
                cause=connections.clock_refusal_cause(clock.connection)
                or "no time stamped by the controller",
            )
        # As a record of it would carry it: the judgement's margin plus the sampling bound,
        # and never reliable while its clock cannot be read (found by the attack on FB-389
        # part 2: the route claimed the judgement's margin alone, and called a value of an
        # unreadable clock reliable).
        bound = tag.sampling_bound_ms / 1000.0
        if clock.server_scan_seconds is not None:
            bound = max(bound, clock.server_scan_seconds)
        refused = condition in (Condition.UNREAD, Condition.UNREADABLE)
        return ValueTime(
            source_time=judgement.source_time,
            as_sent=tag_value.source_timestamp,
            margin_seconds=judgement.margin_seconds + bound,
            reliable=judgement.reliable and not refused,
            condition=condition,
            cause=connections.clock_refusal_cause(clock.connection) if refused else judgement.cause,
        )

    def _judge(
        self, waiting: _Waiting, *, without_next: str | None = None, count: bool = True
    ) -> Judgement | None:
        connections = self._control.connections if self._control is not None else None
        judge = connections.judge(waiting.connection) if connections is not None else None
        stamp = waiting.value.source_timestamp
        if judge is None or stamp is None:
            return None
        received = waiting.value.timestamp
        if without_next is None:
            judgement = judge.judge(stamp, received)
        else:
            judgement = judge.judge_without_next(stamp, received, without_next)
            if judgement is not None and count:
                self.released_early[without_next] = self.released_early.get(without_next, 0) + 1
        if judgement is None:
            return judgement
        # The clock read is the server's, and so is the clock of every stamp it is judged by:
        # a device declared to be its own server, or a server declared to stamp what it
        # polls, stamps both of a value's times with one clock, the source no later than the
        # server and no further before it than the server's scan. Anything else is another
        # clock than the one read: a server that relays a device's stamps (FB-414; found for
        # ``server`` and ``edge`` too by the attack on FB-389 part 2).
        server = waiting.value.server_timestamp
        if server is not None and judgement.reliable:
            gap = (server - stamp).total_seconds()
            slack = judgement.margin_seconds + 0.001
            scan = waiting.clock.server_scan_seconds or waiting.tag.sampling_bound_ms / 1000.0
            if gap < -slack or gap > scan + slack:
                return replace(
                    judgement,
                    reliable=False,
                    cause=(
                        f"the value's source stamp is {gap:+.3f} s from the server's: another "
                        "clock stamped it, not the one read (a server that relays a device)"
                    ),
                    doubt=Doubt.OTHER_CLOCK,
                )
        return judgement

    def _build(
        self, waiting: _Waiting, judgement: Judgement, *, released: str | None = None
    ) -> ContextualRecord:
        return build_ot_record(
            tag=waiting.tag,
            tag_value=waiting.value,
            enrichment=waiting.enrichment,
            source_timestamp_origin=waiting.clock.origin,
            judgement=judgement,
            clock_id=waiting.clock.clock_id,
            tolerance_class=waiting.clock.tolerance_class,
            sampling_bound_seconds=waiting.clock.server_scan_seconds,
            # from why it was let go, not from the words of the judgement (found by the attack
            # on FB-389 part 2: a stamp older than every reading lost the mark)
            clock_failure=released == RELEASED_UNREADABLE,
            doubt=reason_of(judgement, released),
        )

    def _counted(self, record: ContextualRecord) -> None:
        """Count a value sent as not reliable on the module's status, by the reason its
        record carries: the same codes the hub's store counts its records by, until the alert
        and the issue exist (the owner, 2026-12-01, FB-420)."""
        quality = record.timestamp.time_quality
        if quality is not None and quality.doubt is not None:
            reason = quality.doubt.value
            self.not_reliable[reason] = self.not_reliable.get(reason, 0) + 1

    async def _deliver(
        self, waiting: _Waiting, judgement: Judgement, *, released: str | None = None
    ) -> None:
        try:
            record = self._build(waiting, judgement, released=released)
        except SourceStampMissingError as exc:
            self.refuse(exc)
            return
        except Exception:
            self._records_failed += 1
            logger.exception("Failed to build record for %s", waiting.path)
            return
        self._counted(record)
        await self._dispatch(waiting.path, record)

    async def _release(self, connection: str, *, without_next: str | None = None) -> None:
        """After a reading of ``connection``'s clock: judge what waited on it, oldest first.

        A value that cannot be judged yet (no reading after it) stops the release: every
        value behind it arrived later. With ``without_next`` every waiting value goes now,
        judged by what is known and marked.
        """
        room = self._waiting.get(connection)
        while room:
            if without_next is not None:
                await self._release_one(room, without_next)
                continue
            judgement = self._judge(room[0])
            if judgement is None:
                return
            await self._deliver(room.popleft(), judgement)

    async def _release_one(self, room: deque[_Waiting], cause: str) -> None:
        """The oldest waiting value goes now, judged by what is known and marked. A value
        whose clock was never read cannot be judged at all (L-3): it is refused and counted,
        never dropped in silence. The first readings before a subscription make that case
        unreachable; it is still never silent."""
        oldest = room.popleft()
        judgement = self._judge(oldest, without_next=cause)
        if judgement is not None:
            await self._deliver(oldest, judgement, released=cause)
            return
        self.refuse(
            ClockRefusedError(
                f"connection '{oldest.connection}': a value of {oldest.path} was released "
                f"({cause}) before its clock had ever been read",
                cause="clock_unread",
            )
        )

    async def _dispatch(self, path: str, record: ContextualRecord) -> None:
        self._records_collected += 1
        # Dispatch to subscriptions
        for sub in self._subscriptions.values():
            if path in sub.tags:
                try:
                    await sub.callback(record)
                except Exception:
                    logger.warning("Subscription %s callback failed", sub.id)
        # To the hub, over the module's link (FB-373). The link holds what it cannot send.
        if self._outbound is not None:
            self._outbound(record)
        # Store-and-forward if hub disconnected
        if not self._hub_connected and self._buffer and self._buffer.is_open:
            self._buffer.enqueue(record)

    # ------------------------------------------------------------------
    # Hub connectivity management
    # ------------------------------------------------------------------

    def send_records_to(self, take: Callable[[ContextualRecord], None] | None) -> None:
        """Hand every record this module builds to ``take``: the module link's ``offer``.

        One taker, set by whoever runs the module. ``take`` must not wait: the link's does
        not. None stops the hand-over.
        """
        self._outbound = take

    def set_hub_connected(self, connected: bool) -> None:
        """Update hub connectivity state.

        When transitioning from disconnected → connected, triggers
        a buffer flush.
        """
        was_disconnected = not self._hub_connected
        self._hub_connected = connected

        if connected and was_disconnected:
            logger.info("Hub connectivity restored — buffer flush scheduled")

    async def flush_buffer(
        self,
        send_fn: Callable[[list[ContextualRecord]], Any],
    ) -> int:
        """Manually trigger a buffer flush."""
        if self._buffer and self._buffer.is_open:
            return await self._buffer.flush(send_fn)
        return 0


class _Subscription:
    """Internal subscription tracking."""

    __slots__ = ("callback", "id", "tags")

    def __init__(self, id: str, tags: set[str], callback: Any) -> None:
        self.id = id
        self.tags = tags
        self.callback = callback
