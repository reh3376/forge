"""The hub ingest pipeline: validate -> route -> persist.

``IngestPipeline.ingest`` takes a batch of ``ContextualRecord``s from one
adapter, rejects records that contradict the adapter's manifest, routes the
rest with :class:`forge_hub.storage.router.DataRouter`, and writes each group to
the sink registered for its storage engine (falling back to an in-memory
sink so development stacks without databases still work).

Sinks are anything with ``async write_batch(records) -> int``; the
TimescaleDB and Neo4j writers in :mod:`forge_hub.storage.engines` already have
that shape, so :func:`build_pipeline_from_storage` wires them directly.
"""

from __future__ import annotations

import logging
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Protocol

from forge_core.clock import (
    ClockOffsetTracker,
    SpokeClockGates,
    resolve_source_stamp,
    utc_now,
)
from forge_core.models.contextual_record import (
    ContextualRecord,
    QualityCode,
    RecordLineage,
    RecordSource,
    RecordTimestamp,
    RecordValue,
)
from forge_hub.admission import shown_id
from forge_hub.storage.record_store import FirstRecords, Stored, StoreUnavailableError
from forge_hub.storage.registry import SchemaRegistry, StorageEngine
from forge_hub.storage.router import DataRouter

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

    from forge_core.models.adapter import AdapterManifest
    from forge_hub.curation.engine import CurationEngine

logger = logging.getLogger(__name__)


class RecordSink(Protocol):
    """Anything that can persist a batch of records.

    A sink answers with how many it persisted, or with :class:`Stored`, which says what
    became of each record (new, already held, refused for a cause). A sink that could
    take nothing because it cannot be reached raises :class:`StoreUnavailableError`: the
    batch is then not taken at all, and whoever sent it still holds it (FB-374).
    """

    async def write_batch(
        self, records: list[ContextualRecord]
    ) -> int | Stored:  # pragma: no cover
        """Write records; say what was persisted."""
        ...


class InMemoryRecordSink:
    """Bounded ring buffer used when no storage engine is configured."""

    def __init__(self, max_records: int = 10_000) -> None:
        self._records: deque[ContextualRecord] = deque(maxlen=max_records)
        self.total_written = 0

    async def write_batch(self, records: list[ContextualRecord]) -> int:
        self._records.extend(records)
        self.total_written += len(records)
        return len(records)

    @property
    def records(self) -> list[ContextualRecord]:
        return list(self._records)

    def __len__(self) -> int:
        return len(self._records)

    def clear(self) -> None:
        self._records.clear()


@dataclass
class IngestOutcome:
    """Result of one ``IngestPipeline.ingest`` call."""

    received: int = 0
    accepted: int = 0
    rejected: int = 0
    persisted: int = 0
    failed: int = 0
    #: Records the store held already: sent again, kept once (transport contract T-5).
    already_held: int = 0
    missing_context: int = 0
    errors: list[str] = field(default_factory=list)
    by_engine: dict[str, int] = field(default_factory=dict)
    # Curation on ingest (FB-009): curated records per product, and the runs that failed.
    curated: dict[str, int] = field(default_factory=dict)
    curation_errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "received": self.received,
            "accepted": self.accepted,
            "rejected": self.rejected,
            "persisted": self.persisted,
            "failed": self.failed,
            "already_held": self.already_held,
            "missing_context": self.missing_context,
            "errors": list(self.errors),
            "by_engine": dict(self.by_engine),
            "curated": dict(self.curated),
            "curation_errors": list(self.curation_errors),
        }

    def summary(self) -> str:
        said = (
            f"accepted={self.accepted} rejected={self.rejected} "
            f"persisted={self.persisted} failed={self.failed}"
        )
        # said only when there is something to say: what came again and was held already
        return f"{said} already_held={self.already_held}" if self.already_held else said


@dataclass
class IngestStats:
    """Cumulative counters for a pipeline (or one session)."""

    batches: int = 0
    received: int = 0
    accepted: int = 0
    rejected: int = 0
    persisted: int = 0
    failed: int = 0
    #: Records that came again and were held already: sent, and not stored a second time.
    already_held: int = 0
    missing_context: int = 0
    by_engine: dict[str, int] = field(default_factory=dict)
    last_ingest_at: datetime | None = None
    last_error: str | None = None

    def add(self, outcome: IngestOutcome) -> None:
        self.batches += 1
        self.received += outcome.received
        self.accepted += outcome.accepted
        self.rejected += outcome.rejected
        self.persisted += outcome.persisted
        self.failed += outcome.failed
        self.already_held += outcome.already_held
        self.missing_context += outcome.missing_context
        for engine, n in outcome.by_engine.items():
            self.by_engine[engine] = self.by_engine.get(engine, 0) + n
        self.last_ingest_at = datetime.now(UTC)
        if outcome.errors:
            self.last_error = outcome.errors[-1]

    def to_dict(self) -> dict[str, Any]:
        return {
            "batches": self.batches,
            "received": self.received,
            "accepted": self.accepted,
            "rejected": self.rejected,
            "persisted": self.persisted,
            "failed": self.failed,
            "already_held": self.already_held,
            "missing_context": self.missing_context,
            "by_engine": dict(self.by_engine),
            "last_ingest_at": (self.last_ingest_at.isoformat() if self.last_ingest_at else None),
            "last_error": self.last_error,
        }


def _context_has(record: ContextualRecord, name: str) -> bool:
    ctx = record.context
    if ctx is None:
        return False
    if getattr(ctx, name, None):
        return True
    return bool(ctx.extra.get(name)) if ctx.extra else False


def stamp_receipt(record: ContextualRecord, received_at: datetime) -> None:
    """Stamp the hub's receipt on ``record`` (one clock, FB-087).

    ``ingestion_time`` becomes the hub's clock reading ``received_at``. A spoke
    states its own send time in ``spoke_time`` (FB-092); one that still puts it in
    ``ingestion_time``, as every spoke did before, has it moved to ``spoke_time``
    here. A record that arrived with neither keeps ``spoke_time`` empty rather than
    inheriting the hub's own parse time, and one already stamped (replay) keeps
    its first ``spoke_time``.
    """
    ts = record.timestamp
    if ts.spoke_time is None and "ingestion_time" in ts.model_fields_set:
        ts.spoke_time = ts.ingestion_time
    ts.ingestion_time = received_at


class IngestPipeline:
    """Validate, route and persist records from registered adapters.

    The pipeline is the hub's receipt point for every path (gRPC push, pull,
    REST): each record is stamped with the hub clock on entry, see
    :func:`stamp_receipt`, and its timestamps feed the clock-offset
    measurement, see :class:`~forge_core.clock.ClockOffsetTracker` (FB-089).
    ``clock`` is the hub clock, ``utc_now`` unless a test or a hub-of-hubs link
    (FB-092) injects another; ``offsets`` is the tracker and ``gates`` the hub's
    gate on each spoke's clock (FB-093), one of each per pipeline by default.
    ``curation`` is the curation engine (FB-009): after a batch is
    persisted, every published data product fed by the batch's adapter is
    curated with it, and the curated records come back through
    :meth:`persist`.
    """

    def __init__(
        self,
        *,
        router: DataRouter | None = None,
        sinks: Mapping[StorageEngine, RecordSink] | None = None,
        fallback_sink: RecordSink | None = None,
        clock: Callable[[], datetime] | None = None,
        offsets: ClockOffsetTracker | None = None,
        gates: SpokeClockGates | None = None,
        curation: CurationEngine | None = None,
    ) -> None:
        self._clock: Callable[[], datetime] = clock or utc_now
        #: The hub clock, for whoever stamps on the hub's behalf (the exchange, FB-092).
        self.clock = self._clock
        self.offsets: ClockOffsetTracker = offsets or ClockOffsetTracker()
        #: The hub's gate on each spoke's clock (FB-093): one per pipeline, like the
        #: tracker, so the gRPC servicer and the REST endpoint refuse the same spokes.
        self.gates: SpokeClockGates = gates or SpokeClockGates()
        self.curation: CurationEngine | None = curation
        self._router = router or DataRouter(registry=SchemaRegistry())
        self._sinks: dict[StorageEngine, RecordSink] = dict(sinks or {})
        # `is not None`: an empty InMemoryRecordSink is falsy (it defines __len__).
        self._fallback: RecordSink = (
            fallback_sink if fallback_sink is not None else InMemoryRecordSink()
        )
        self.stats = IngestStats()

    # -- composition ---------------------------------------------------------

    @property
    def router(self) -> DataRouter:
        return self._router

    @property
    def fallback_sink(self) -> RecordSink:
        return self._fallback

    def sink_for(self, engine: StorageEngine) -> RecordSink:
        return self._sinks.get(engine, self._fallback)

    def set_sink(self, engine: StorageEngine, sink: RecordSink) -> None:
        self._sinks[engine] = sink

    def describe(self) -> dict[str, Any]:
        return {
            "sinks": {e.value: type(s).__name__ for e, s in self._sinks.items()},
            "fallback_sink": type(self._fallback).__name__,
            "stats": self.stats.to_dict(),
            "clock_offsets": self.offsets.describe(),
            "clock_gates": self.gates.describe(),
            "curation": self.curation.describe() if self.curation is not None else None,
        }

    # -- validation ----------------------------------------------------------

    def validate(
        self,
        record: ContextualRecord,
        *,
        adapter_id: str | None = None,
        manifest: AdapterManifest | None = None,
    ) -> tuple[list[str], list[str]]:
        """Return ``(problems, missing_context_fields)`` for one record."""
        problems: list[str] = []
        if adapter_id and record.source.adapter_id != adapter_id:
            problems.append(
                f"record {record.record_id}: source.adapter_id "
                f"{shown_id(record.source.adapter_id)} != session adapter '{adapter_id}'"
            )
        if adapter_id and record.lineage.adapter_id != adapter_id:
            # A record a module sends names that module as its lineage too: no module hands in
            # records under another's name, at any door that ingests (FB-256).
            problems.append(
                f"record {record.record_id}: lineage.adapter_id "
                f"{shown_id(record.lineage.adapter_id)} != session adapter '{adapter_id}'"
            )
        missing: list[str] = []
        if manifest is not None:
            expected = manifest.data_contract.schema_ref
            if record.lineage.schema_ref != expected:
                problems.append(
                    f"record {record.record_id}: schema_ref "
                    f"'{record.lineage.schema_ref}' != manifest '{expected}'"
                )
            missing = [
                name
                for name in manifest.data_contract.context_fields
                if not _context_has(record, name)
            ]
        return problems, missing

    # -- ingestion -----------------------------------------------------------

    async def ingest(
        self,
        records: Iterable[ContextualRecord],
        *,
        adapter_id: str | None = None,
        manifest: AdapterManifest | None = None,
        firsts: FirstRecords | None = None,
    ) -> IngestOutcome:
        """Take records from a module: stamp receipt, validate, store, curate.

        ``firsts`` is the caller's account of what the module's session has sent first for
        each tag. With it, a value the module reads again at a start is held already and
        not stored a second time (FB-419, :class:`FirstRecords`). A caller with no session
        (the REST ingest, a pull) passes none, and nothing is compared.
        """
        outcome = IngestOutcome()
        accepted: list[ContextualRecord] = []
        received_at = self._clock()  # one stamp per batch: when the hub took delivery
        for record in records:
            outcome.received += 1
            stamp_receipt(record, received_at)
            self.offsets.observe_record(adapter_id or record.source.adapter_id, record.timestamp)
            problems, missing = self.validate(record, adapter_id=adapter_id, manifest=manifest)
            if problems:
                outcome.rejected += 1
                outcome.errors.extend(problems)
                continue
            if missing:
                outcome.missing_context += 1
            accepted.append(record)
        outcome.accepted = len(accepted)

        if accepted:
            try:
                fresh = await self._write(accepted, outcome, firsts)
            except StoreUnavailableError as exc:
                # Not taken: the sender keeps the batch (FB-374). What a store kept before
                # it failed is stored all the same, and is held already when the batch
                # comes again: it is curated now, once, or it never would be.
                kept = set(exc.stored)
                self.stats.persisted += len(kept)  # stored, though the batch is not taken
                await self._curate(
                    [r for r in accepted if r.record_id in kept], adapter_id, outcome
                )
                raise
            # only what is newly stored: a record sent again is not curated again
            await self._curate(fresh, adapter_id, outcome)

        self.stats.add(outcome)
        if outcome.rejected or outcome.failed:
            logger.warning("Ingest from %s: %s", adapter_id or "unknown", outcome.summary())
        else:
            logger.debug("Ingest from %s: %s", adapter_id or "unknown", outcome.summary())
        return outcome

    async def _curate(
        self, fresh: list[ContextualRecord], adapter_id: str | None, outcome: IngestOutcome
    ) -> None:
        """Hand newly stored records to curation, once."""
        if self.curation is None or not fresh:
            return
        source = adapter_id or fresh[0].source.adapter_id
        try:
            outcome.curated, outcome.curation_errors = await self.curation.on_ingested(
                source, fresh
            )
        except StoreUnavailableError as exc:
            # the records themselves are stored; what was to be made of them is not
            outcome.curation_errors.append(f"curated records not stored: {exc}")

    async def _write(
        self,
        records: list[ContextualRecord],
        outcome: IngestOutcome,
        firsts: FirstRecords | None = None,
    ) -> list[ContextualRecord]:
        """Route ``records`` and write each group to its sink, counting into ``outcome``.

        With ``firsts``, a sink that is a record store takes the records as a session's
        (:meth:`RecordStore.take`); records the hub derives itself are written without it.

        Returns the records that are newly stored. Records routed to engines that share
        one sink go to it in one call, so a store takes all of them or none. A sink that
        cannot be reached raises :class:`StoreUnavailableError` out of here, naming what
        was stored before the fault: nothing of the batch counts as taken, and what is
        stored is held already when the batch comes again.
        """
        fresh: list[ContextualRecord] = []
        engine_of: dict[int, StorageEngine] = {}
        sinks: dict[int, RecordSink] = {}
        for engine, pairs in self._router.route_batch(records).items():
            sink = self.sink_for(engine)
            sinks[id(sink)] = sink
            engine_of.update({id(record): engine for record, _decision in pairs})
        for sink in sinks.values():
            batch = [r for r in records if id(self.sink_for(engine_of[id(r)])) == id(sink)]
            name = type(sink).__name__
            take = getattr(sink, "take", None) if firsts is not None else None
            try:
                answer = (
                    await take(batch, firsts) if take is not None else await sink.write_batch(batch)
                )
            except StoreUnavailableError as exc:
                logger.error("%s cannot be reached: %d records not taken", name, len(batch))
                stored = (*(record.record_id for record in fresh), *exc.stored)
                raise StoreUnavailableError(str(exc), stored=stored) from exc
            except Exception as exc:
                logger.exception("%s failed for %d records", name, len(batch))
                answer = 0
                outcome.errors.append(f"{engine_of[id(batch[0])].value}: {exc}")
            if isinstance(answer, Stored):
                # each new id once: the same record twice in one batch is one record
                new = set(answer.new)
                written = []
                for record in batch:
                    if record.record_id in new:
                        new.discard(record.record_id)
                        written.append(record)
                outcome.already_held += answer.already_held
                outcome.failed += len(answer.refused)
                outcome.errors.extend(
                    f"record {one.record_id}: {one.cause}" for one in answer.refused
                )
            else:
                written = batch[:answer]  # a sink that only counts: the first so many
                outcome.failed += len(batch) - answer
            fresh.extend(written)
            outcome.persisted += len(written)
            for record in written:
                engine = engine_of[id(record)].value
                outcome.by_engine[engine] = outcome.by_engine.get(engine, 0) + 1
        return fresh

    def note_refused(self, outcome: IngestOutcome, errors: list[str]) -> IngestOutcome:
        """Fold readings refused before ingest (a REST reading without a source stamp,
        FB-088) into ``outcome`` and the cumulative stats, so the refusal shows on the
        ingest log and ``GET /v1/ingest/stats`` like any other rejection (never silent).
        """
        if not errors:
            return outcome
        outcome.received += len(errors)
        outcome.rejected += len(errors)
        outcome.errors[:0] = errors
        self.stats.received += len(errors)
        self.stats.rejected += len(errors)
        self.stats.last_error = errors[-1]
        return outcome

    async def persist(self, records: list[ContextualRecord]) -> int:
        """Route and write hub-born records (curated outputs) without receipt or validation.

        Returns the number written; sink failures are logged, as in :meth:`ingest`, and a
        store that cannot be reached raises :class:`StoreUnavailableError`.
        """
        if not records:
            return 0
        outcome = IngestOutcome(received=len(records), accepted=len(records))
        await self._write(records, outcome)
        return outcome.persisted

    # -- REST helper ---------------------------------------------------------

    @staticmethod
    def coerce(
        raw: dict[str, Any], *, adapter_id: str, manifest: AdapterManifest
    ) -> ContextualRecord:
        """Turn a REST payload into a ContextualRecord.

        Accepts a full ContextualRecord (Pydantic JSON or proto-shaped dict)
        or a bare ``{"tag": ..., "value": ...}`` reading, which is wrapped
        with the adapter's identity and schema reference.
        """
        if "source" in raw and "value" in raw and isinstance(raw.get("value"), dict):
            try:
                return ContextualRecord.model_validate(raw)
            except Exception:
                from forge_core.link.serialization import proto_to_pydantic

                return proto_to_pydantic(raw, "ContextualRecord")

        value = raw.get("value", raw)
        data_type = {bool: "bool", int: "int64", float: "float64", str: "string"}.get(
            type(value), "object"
        )
        tag = raw.get("tag") or raw.get("tag_path")
        now = datetime.now(UTC)
        sent = raw.get("timestamp") or raw.get("source_time")
        detail: str | None = None
        if isinstance(sent, str):
            try:
                sent = datetime.fromisoformat(sent.replace("Z", "+00:00"))
            except ValueError:
                detail = f"unparseable timestamp {sent!r}"
                sent = None
        elif sent is not None and not isinstance(sent, datetime):
            detail = f"timestamp of type {type(sent).__name__}"
            sent = None
        # A reading without a timestamp is not given the hub's clock (one clock, FB-088):
        # the adapter's FACTS time_governance section (on the manifest, FB-090) must
        # declare source_timestamp_origin: forge for the hub's read time to stand in;
        # otherwise the reading is refused, with the cause.
        governance = manifest.time_governance
        stamp = resolve_source_stamp(
            sent,
            origin=governance.source_timestamp_origin if governance is not None else None,
            read_at=now,
            adapter_id=adapter_id,
            tag_path=tag,
            detail=detail,
        )
        return ContextualRecord(
            source=RecordSource(adapter_id=adapter_id, system=adapter_id, tag_path=tag),
            # no ingestion_time: the client sent none, the hub stamps receipt in ingest()
            timestamp=RecordTimestamp(
                **stamp.timestamp_fields(),
            ),
            value=RecordValue(
                raw=value,
                engineering_units=raw.get("engineering_units") or raw.get("units"),
                quality=QualityCode(raw["quality"]) if raw.get("quality") else QualityCode.GOOD,
                data_type=data_type,
            ),
            lineage=RecordLineage(
                schema_ref=manifest.data_contract.schema_ref,
                adapter_id=adapter_id,
                adapter_version=manifest.version,
                transformation_chain=["rest:wrap"],
            ),
        )


def build_pipeline_from_storage(
    storage_factory: Any, *, curation: CurationEngine | None = None
) -> IngestPipeline:
    """Wire the pipeline to whatever engines the StorageFactory has pools for.

    * TimescaleDB -> ``forge_ts.contextual_records`` (TimescaleRecordWriter).
      PostgreSQL-routed records use the same hypertable: there is no separate
      relational record table, and the hypertable is the canonical landing
      zone for ContextualRecords.
    * Neo4j -> Neo4jGraphWriter.
    * Anything else (Kafka, Redis) -> in-memory fallback until a writer exists.
    """
    sinks: dict[StorageEngine, RecordSink] = {}
    ts_writer = storage_factory.timescale_writer()
    if ts_writer is not None:
        sinks[StorageEngine.TIMESCALEDB] = ts_writer
        sinks[StorageEngine.POSTGRESQL] = ts_writer
    graph_writer = storage_factory.graph_writer()
    if graph_writer is not None:
        sinks[StorageEngine.NEO4J] = graph_writer
    pipeline = IngestPipeline(sinks=sinks, curation=curation)
    logger.info("Ingest pipeline sinks: %s", pipeline.describe()["sinks"] or "in-memory only")
    return pipeline
