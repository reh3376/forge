"""Hub-side ingestion: validate, route and persist ContextualRecords.

Every way records reach the hub converges here: the gRPC ``Ingest`` stream
(:mod:`forge_hub.link.hub_ingest`), the hub's pulls and subscriptions
(:mod:`forge_hub.link.spoke_pull`) and the curation service, so a record is treated the same
way regardless of how it reached the hub. A module sends records only over gRPC (A-1; the
REST ingest is retired, FB-123). Which modules may send is decided once, by admission
(:mod:`forge_hub.admission`, D-18).
"""

from forge_hub.ingest.pipeline import (
    IngestOutcome,
    IngestPipeline,
    IngestStats,
    InMemoryRecordSink,
    RecordSink,
    build_pipeline_from_storage,
)

__all__ = [
    "InMemoryRecordSink",
    "IngestOutcome",
    "IngestPipeline",
    "IngestStats",
    "RecordSink",
    "build_pipeline_from_storage",
]
