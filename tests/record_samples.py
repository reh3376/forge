"""Records for the tests of the hub's record store, and of what stands on it (FB-374).

``VALUES`` is every kind of value a record can carry, with the look-alikes that must stay
apart; ``full_record`` sets every field of the record to something that is not its default,
so that a field which is dropped anywhere shows.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from forge_core.clock import TimeDoubt, TimeQuality
from forge_core.models.contextual_record import (
    ContextualRecord,
    QualityCode,
    RecordContext,
    RecordLineage,
    RecordSource,
    RecordTimestamp,
    RecordValue,
)

T0 = datetime(2026, 11, 30, 12, 0, 0, tzinfo=UTC)
TAG = "SMP/sample01/Packaging/Filler01/Admin.ProdProcessedCount"

#: Every kind of value a record can carry, with the look-alikes that must stay apart.
VALUES: tuple[Any, ...] = (
    None,
    True,
    False,
    0,
    1,
    -7,
    2**70,
    0.0,
    1.5,
    -1e300,
    math.inf,
    -math.inf,
    "",
    "42",
    "true",
    "null",
    "1.5",
    "LOT-17\x00\x00\x00\x00",  # a text of a controller, padded as controllers pad it
    "half a pair \ud800",  # a text no database column takes as it is
    "a text with é and 中",
    b"",
    b"\x00\xff",
    {"a": [1, 2, {"b": None}]},
    [1, "x", False],
)


def full_record(seconds: float = 0, raw: Any = 42, *, tag: str = TAG) -> ContextualRecord:
    """A record with every field set to something that is not its default."""
    at = T0 + timedelta(seconds=seconds)
    return ContextualRecord(
        record_id=uuid4(),
        source=RecordSource(
            adapter_id="forge-ot", system="sample-site", tag_path=tag, connection_id="PACK01"
        ),
        timestamp=RecordTimestamp(
            source_time=at,
            server_time=at + timedelta(milliseconds=3),
            ingestion_time=at + timedelta(milliseconds=40),
            spoke_time=at + timedelta(milliseconds=9),
            source_clock="device:PACK01",
            source_uncertainty_seconds=0.0015,
            source_time_as_sent=at + timedelta(milliseconds=280),
            source_offset_seconds=0.28,
            time_quality=TimeQuality(
                synchronized=False,
                clock_failure=False,
                leap_seconds_known=True,
                accuracy_class="T0",
                doubt=TimeDoubt.MOVED,
            ),
        ),
        value=RecordValue(
            raw=raw, engineering_units="parts", quality=QualityCode.UNCERTAIN, data_type="int32"
        ),
        context=RecordContext(
            equipment_id="Filler01",
            area="Packaging",
            site="sample01",
            batch_id="B-17",
            lot_id="L-3",
            recipe_id="R-9",
            operating_mode="Produce",
            shift_id="A",
            operator_id="op-4",
            event_type="count",
            event_timestamp=at - timedelta(seconds=2),
            work_order_id="WO-88",
            extra={"line": 3},
        ),
        lineage=RecordLineage(
            schema_ref="forge://schemas/ot/v1",
            adapter_id="forge-ot-lineage",
            adapter_version="0.1.0",
            transformation_chain=["opcua:subscribe", "clock:correct"],
        ),
    )


def same(a: Any, b: Any) -> bool:
    """Equal, with not-a-number equal to itself."""
    if isinstance(a, float) and isinstance(b, float) and math.isnan(a) and math.isnan(b):
        return True
    return type(a) is type(b) and a == b
