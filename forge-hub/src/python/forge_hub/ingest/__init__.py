"""Hub-side ingestion: validate, route and persist ContextualRecords.

Both transports converge here — the gRPC ``Ingest`` stream
(:mod:`forge_hub.link.hub_ingest`) and the REST ``POST /v1/records``
fallback (:mod:`forge_hub.api.main`) — so a record is treated the same way
regardless of how it reached the hub. Which modules may send is decided once, by admission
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
