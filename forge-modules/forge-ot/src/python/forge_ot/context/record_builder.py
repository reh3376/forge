"""OT record builder — assembles ContextualRecords from tag values and enrichment.

This is the final stage of the OT data pipeline:
    OPC-UA DataValue → TagRegistry → EnrichmentPipeline → record_builder → ContextualRecord

The resulting ContextualRecord carries full operational context (area,
equipment, batch, mode) alongside the raw value, quality, and provenance.
It is the universal data unit that enters the Forge governance pipeline.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from forge_core.clock import (
    FORGE_CLOCK,
    SourceStamp,
    SourceStampMissingError,
    TimeDoubt,
    TimeQuality,
    resolve_source_stamp,
)
from forge_core.models.contextual_record import (
    ContextualRecord,
    RecordContext,
    RecordLineage,
    RecordSource,
    RecordTimestamp,
    RecordValue,
)
from forge_core.models.contextual_record import (
    QualityCode as CoreQualityCode,
)

if TYPE_CHECKING:
    from forge_core.clock_judgement import Judgement
    from forge_ot.context.resolvers import EnrichmentContext
    from forge_ot.tag_engine.models import BaseTag, TagValue

logger = logging.getLogger(__name__)

#: The accuracy classes a record's time quality can name (one-clock record P-3, P-8).
_ACCURACY_CLASSES = frozenset({"T0", "T1", "T2", "T3", "T4", "T5"})

# Schema ref for OT Module records (matches FACTS spec data_contract)
_SCHEMA_REF = "forge://schemas/forge-ot/v0.3.0"
_ADAPTER_ID = "forge-ot"
_ADAPTER_VERSION = "0.1.0"


def build_ot_record(
    *,
    tag: BaseTag,
    tag_value: TagValue,
    enrichment: EnrichmentContext,
    adapter_id: str = _ADAPTER_ID,
    adapter_version: str = _ADAPTER_VERSION,
    source_timestamp_origin: str | None = None,
    judgement: Judgement | None = None,
    clock_id: str | None = None,
    tolerance_class: str | None = None,
    sampling_bound_seconds: float | None = None,
    clock_failure: bool = False,
    doubt: TimeDoubt | None = None,
) -> ContextualRecord:
    """Build a ContextualRecord from a tag definition, its current value,
    and the enrichment context resolved for that tag's path.

    The source time is never invented (one clock, FB-088). A tag read from a
    connection keeps the stamp its source sent; when the source sent none, only a
    connection declared ``source_timestamp_origin: forge`` lets Forge's own read
    time (the registry's ``timestamp``) stand in, marked ``source_clock=forge``
    with the tag's sampling bound as the uncertainty (``BaseTag.sampling_bound_ms``,
    one-clock record P-6: the scan interval, or a Query tag's poll interval; a tag
    whose ``max_sampling_uncertainty_ms`` is tighter is refused at load); any other
    connection raises
    :class:`~forge_core.clock.SourceStampMissingError`, which the adapter counts
    on its health. A Forge-born tag (memory, expression, derived, computed, event,
    reference: no connection) has Forge's clock as its source clock by nature.

    With ``judgement``, the value's time judged between two readings of the clock that
    stamped it (FB-389, ``docs/decisions/ordering-events-across-clocks.md``), the stamps
    are corrected to master time on entry: the source stamp and the server stamp each lose
    the clock's offset, and the record keeps the stamp as sent, the offset, the margin (the
    judgement's plus the tag's sampling bound) and the time quality, ``synchronized`` only
    when the judgement is reliable for sequence. The hub never corrects again.

    Args:
        tag: Tag definition (path, data_type, engineering_units, etc.)
        tag_value: Current runtime value (value, quality, timestamps)
        enrichment: Operational context from EnrichmentPipeline.enrich()
        adapter_id: Adapter identity (default: forge-ot)
        adapter_version: Adapter version (default: 0.1.0)
        source_timestamp_origin: the origin the tag's connection declared
            (``device``, ``server``, ``edge`` or ``forge``), None when undeclared
        judgement: the value's time judged by its clock's judge (``ClockJudge.judge``)
        clock_id: the clock the judgement is of (``ConnectionClock.clock_id``)
        tolerance_class: the connection's class, stated on the time quality
        sampling_bound_seconds: a gateway's own scan, when wider than the tag's (FB-415)
        clock_failure: the clock could not be read after the value (released unreadable)
        doubt: why the judged time is not reliable for sequence (FB-420): given exactly when
            the judgement is not reliable, from the governed list of reasons

    Returns:
        A fully-formed ContextualRecord ready for governance pipeline.
    """
    now = datetime.now(tz=UTC)
    connection = getattr(tag, "connection_name", None) or None

    # ── Timestamps ────────────────────────────────────────
    # The tag's sampling bound (one-clock record P-6): a polled value occurred within one
    # scan or poll interval before its stamp. It is on every value, with the clock's own
    # bound once the stamp is corrected, and it is the bound on Forge's read time too.
    bound = tag.sampling_bound_ms / 1000.0
    if sampling_bound_seconds is not None:  # a gateway that polls at its own rate (FB-415)
        bound = max(bound, sampling_bound_seconds)
    if judgement is not None:
        # The value judged between the readings of its clock around it (FB-389): its
        # corrected time, the stamp as sent, the offset taken off, the margin (the
        # judgement's plus the sampling bound) and whether it is reliable for sequence.
        if tag_value.source_timestamp is None:  # nothing of that clock's to correct
            raise SourceStampMissingError(
                adapter_id=adapter_id, connection=connection, tag_path=tag.path
            )
        judged = SourceStamp(
            source_time=judgement.source_time,
            source_clock=clock_id,
            source_uncertainty_seconds=judgement.margin_seconds + bound,
            source_time_as_sent=tag_value.source_timestamp,
            source_offset_seconds=judgement.offset_seconds,
            time_quality=TimeQuality(
                synchronized=judgement.reliable,
                clock_failure=clock_failure,
                accuracy_class=(
                    tolerance_class if tolerance_class in _ACCURACY_CLASSES else "unspecified"
                ),
                doubt=doubt,
            ),
        )
        # The clock read is the server's own (a device declared so is its own server), so
        # the server's stamp loses the same offset.
        server_stamp = tag_value.server_timestamp
        if server_stamp is not None:
            server_stamp = server_stamp - timedelta(seconds=judgement.offset_seconds)
        return _record(
            tag,
            tag_value,
            enrichment,
            adapter_id,
            adapter_version,
            connection,
            now,
            judged,
            server_stamp,
        )
    stamp = resolve_source_stamp(
        tag_value.source_timestamp,
        origin=source_timestamp_origin if connection is not None else FORGE_CLOCK,
        read_at=tag_value.timestamp,
        poll_bound_seconds=bound,
        sampling_bound_seconds=bound,
        adapter_id=adapter_id,
        connection=connection,
        tag_path=tag.path,
    )
    return _record(
        tag,
        tag_value,
        enrichment,
        adapter_id,
        adapter_version,
        connection,
        now,
        stamp,
        tag_value.server_timestamp,
    )


def _record(
    tag: BaseTag,
    tag_value: TagValue,
    enrichment: EnrichmentContext,
    adapter_id: str,
    adapter_version: str,
    connection: str | None,
    now: datetime,
    stamp: SourceStamp,
    server_time: datetime | None,
) -> ContextualRecord:
    """The record around a resolved stamp: source, value, context and lineage."""
    source = RecordSource(
        adapter_id=adapter_id,
        system="forge-ot",
        tag_path=tag.path,
        connection_id=connection,
    )
    timestamp = RecordTimestamp(
        **stamp.timestamp_fields(),
        server_time=server_time,
        ingestion_time=now,
    )

    # ── Value ─────────────────────────────────────────────
    # Map OPC-UA QualityCode to core QualityCode
    core_quality = _map_quality(tag_value.quality.value)

    value = RecordValue(
        raw=tag_value.value,
        engineering_units=tag.engineering_units or None,
        quality=core_quality,
        data_type=tag.data_type.value,
    )

    # ── Context ───────────────────────────────────────────
    context = RecordContext(
        equipment_id=enrichment.equipment_id,
        area=enrichment.area,
        site=enrichment.site,
        batch_id=enrichment.batch_id,
        lot_id=enrichment.lot_id,
        recipe_id=enrichment.recipe_id,
        operating_mode=enrichment.operating_mode,
        shift_id=enrichment.shift_id,
        operator_id=enrichment.operator_id,
        extra=enrichment.extra,
    )

    # ── Lineage ───────────────────────────────────────────
    lineage = RecordLineage(
        schema_ref=_SCHEMA_REF,
        adapter_id=adapter_id,
        adapter_version=adapter_version,
        transformation_chain=["opcua_subscription", "tag_engine", "context_enrichment"],
    )

    return ContextualRecord(
        source=source,
        timestamp=timestamp,
        value=value,
        context=context,
        lineage=lineage,
    )


def _map_quality(quality_str: str) -> CoreQualityCode:
    """Map OPC-UA/tag engine quality string to core QualityCode.

    Both use the same enum values (GOOD, UNCERTAIN, BAD, NOT_AVAILABLE)
    so this is a direct mapping, but we do it explicitly to catch
    any future divergence between the tag engine and core quality models.
    """
    mapping = {
        "GOOD": CoreQualityCode.GOOD,
        "UNCERTAIN": CoreQualityCode.UNCERTAIN,
        "BAD": CoreQualityCode.BAD,
        "NOT_AVAILABLE": CoreQualityCode.NOT_AVAILABLE,
    }
    return mapping.get(quality_str, CoreQualityCode.NOT_AVAILABLE)
