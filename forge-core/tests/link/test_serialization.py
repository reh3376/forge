# ruff: noqa: UP017
"""Tests for Pydantic ↔ Protobuf serialization round-trips.

These tests verify that every Forge model type can be converted to a
proto-compatible dict and back without data loss.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from forge_core.link.serialization import (
    proto_to_pydantic,
    pydantic_to_proto,
)
from forge_core.models.adapter import (
    AdapterHealth,
    AdapterManifest,
    AdapterState,
    AdapterTier,
    DataContract,
)
from forge_core.models.contextual_record import (
    ContextualRecord,
    QualityCode,
    RecordContext,
    RecordTimestamp,
    RecordValue,
)

# ═══════════════════════════════════════════════════════════════════════════
# ContextualRecord round-trip tests
# ═══════════════════════════════════════════════════════════════════════════


class TestContextualRecordRoundTrip:
    """Full ContextualRecord round-trip: Pydantic → proto dict → Pydantic."""

    def test_full_record_round_trip(self, sample_record: ContextualRecord) -> None:
        proto_dict = pydantic_to_proto(sample_record)
        restored = proto_to_pydantic(proto_dict, "ContextualRecord")

        assert restored.record_id == sample_record.record_id
        assert restored.source.adapter_id == sample_record.source.adapter_id
        assert restored.source.system == sample_record.source.system
        assert restored.source.tag_path == sample_record.source.tag_path
        assert restored.source.connection_id == sample_record.source.connection_id

    def test_timestamp_round_trip(self, sample_record: ContextualRecord) -> None:
        proto_dict = pydantic_to_proto(sample_record)
        restored = proto_to_pydantic(proto_dict, "ContextualRecord")

        # Timestamps should be within 1ms (nanosecond rounding)
        src_delta = abs(
            (restored.timestamp.source_time - sample_record.timestamp.source_time).total_seconds()
        )
        assert src_delta < 0.001

        assert restored.timestamp.server_time is not None

    def test_one_clock_fields_round_trip(self, sample_record: ContextualRecord) -> None:
        """source_clock and source_uncertainty_seconds (FB-088) cross the dict form intact."""
        plain = proto_to_pydantic(pydantic_to_proto(sample_record), "ContextualRecord")
        assert plain.timestamp.source_clock is None
        assert plain.timestamp.source_uncertainty_seconds is None
        assert "source_clock" not in pydantic_to_proto(sample_record)["timestamp"]

        sample_record.timestamp.source_clock = "device:conn-001"
        sample_record.timestamp.source_uncertainty_seconds = 0.0
        restored = proto_to_pydantic(pydantic_to_proto(sample_record), "ContextualRecord")
        assert restored.timestamp.source_clock == "device:conn-001"
        assert restored.timestamp.source_uncertainty_seconds == 0.0

    def test_correction_fields_round_trip(self, sample_record: ContextualRecord) -> None:
        """The stamp as sent, the offset and the time quality (FB-094 step 3), dict form."""
        from datetime import timedelta

        from forge_core.clock import TimeDoubt, TimeQuality

        ts = sample_record.timestamp
        ts.source_time_as_sent = ts.source_time + timedelta(seconds=1)
        ts.source_offset_seconds = 1.0
        ts.time_quality = TimeQuality(
            synchronized=False, accuracy_class="T1", doubt=TimeDoubt.MOVED
        )
        proto_dict = pydantic_to_proto(sample_record)
        assert proto_dict["timestamp"]["time_quality"] == {
            "synchronized": False,
            "accuracy_class": "T1",
            "doubt": "moved",  # why it is not reliable (FB-420)
        }
        restored = proto_to_pydantic(proto_dict, "ContextualRecord")
        assert restored.timestamp.source_time_as_sent == ts.source_time_as_sent
        assert restored.timestamp.source_offset_seconds == 1.0
        assert restored.timestamp.time_quality == TimeQuality(
            synchronized=False, accuracy_class="T1", doubt=TimeDoubt.MOVED
        )

    def test_value_round_trip_float(self, sample_record: ContextualRecord) -> None:
        proto_dict = pydantic_to_proto(sample_record)
        restored = proto_to_pydantic(proto_dict, "ContextualRecord")

        assert restored.value.raw == pytest.approx(78.4)
        assert restored.value.engineering_units == "°F"
        assert restored.value.quality == QualityCode.GOOD
        assert restored.value.data_type == "float64"

    def test_context_round_trip(self, sample_record: ContextualRecord) -> None:
        proto_dict = pydantic_to_proto(sample_record)
        restored = proto_to_pydantic(proto_dict, "ContextualRecord")

        assert restored.context.equipment_id == "FERM-003"
        assert restored.context.area == "Fermentation"
        assert restored.context.site == "Louisville"
        assert restored.context.batch_id == "B2026-0405-003"
        assert restored.context.shift_id == "B"
        assert restored.context.operator_id == "OP-042"

    def test_context_extra_round_trip(self, sample_record: ContextualRecord) -> None:
        proto_dict = pydantic_to_proto(sample_record)
        restored = proto_to_pydantic(proto_dict, "ContextualRecord")

        # Simple string extra
        assert restored.context.extra["line"] == "Line-1"
        # Nested dict extra (JSON-encoded in proto, decoded back)
        assert restored.context.extra["nested"] == {"key": "val"}

    def test_lineage_round_trip(self, sample_record: ContextualRecord) -> None:
        proto_dict = pydantic_to_proto(sample_record)
        restored = proto_to_pydantic(proto_dict, "ContextualRecord")

        assert restored.lineage.schema_ref == "forge://schemas/forge-wms/v0.1.0"
        assert restored.lineage.adapter_id == "forge-wms"
        assert restored.lineage.adapter_version == "0.1.0"
        assert restored.lineage.transformation_chain == ["collect", "enrich_context"]


# ═══════════════════════════════════════════════════════════════════════════
# RecordValue typed_value round-trips (the tricky part)
# ═══════════════════════════════════════════════════════════════════════════


class TestRecordValueTypedValues:
    """Test every oneof variant in RecordValue.raw → typed_value."""

    def _round_trip_value(self, raw: object, expected_raw: object = None) -> None:
        """Helper: create RecordValue, serialize, deserialize, compare raw."""
        value = RecordValue(raw=raw, data_type="test", quality=QualityCode.GOOD)
        proto_dict = pydantic_to_proto(value)
        restored = proto_to_pydantic(proto_dict, "RecordValue")
        if expected_raw is not None:
            assert restored.raw == expected_raw
        else:
            assert restored.raw == raw

    def test_float_value(self) -> None:
        self._round_trip_value(78.4)

    def test_integer_value(self) -> None:
        self._round_trip_value(42)

    def test_large_integer(self) -> None:
        """Integers should use integer_value, not number_value (no float precision loss)."""
        self._round_trip_value(2**53 + 1)

    def test_zero(self) -> None:
        self._round_trip_value(0)

    def test_negative_float(self) -> None:
        self._round_trip_value(-273.15)

    def test_string_value(self) -> None:
        self._round_trip_value("hello world")

    def test_empty_string(self) -> None:
        self._round_trip_value("")

    def test_bool_true(self) -> None:
        self._round_trip_value(True)

    def test_bool_false(self) -> None:
        self._round_trip_value(False)

    def test_bytes_value(self) -> None:
        self._round_trip_value(b"\x00\x01\x02\xff")

    def test_dict_value(self) -> None:
        """Dicts should be JSON-encoded via json_value."""
        self._round_trip_value({"key": "val", "num": 42})

    def test_list_value(self) -> None:
        """Lists should be JSON-encoded via json_value."""
        self._round_trip_value([1, 2, "three"])

    def test_nested_dict(self) -> None:
        nested = {"a": {"b": {"c": [1, 2, 3]}}}
        self._round_trip_value(nested)

    def test_none_value(self) -> None:
        self._round_trip_value(None)

    def test_nan_as_string(self) -> None:
        """NaN can't round-trip through proto double, so it becomes a string."""
        value = RecordValue(raw=float("nan"), data_type="float64", quality=QualityCode.GOOD)
        proto_dict = pydantic_to_proto(value)
        restored = proto_to_pydantic(proto_dict, "RecordValue")
        assert restored.raw == "nan"

    def test_inf_as_string(self) -> None:
        """Inf can't round-trip through proto double, so it becomes a string."""
        value = RecordValue(raw=float("inf"), data_type="float64", quality=QualityCode.GOOD)
        proto_dict = pydantic_to_proto(value)
        restored = proto_to_pydantic(proto_dict, "RecordValue")
        assert restored.raw == "inf"

    def test_quality_codes_round_trip(self) -> None:
        for qc in QualityCode:
            value = RecordValue(raw="test", quality=qc, data_type="string")
            proto_dict = pydantic_to_proto(value)
            restored = proto_to_pydantic(proto_dict, "RecordValue")
            assert restored.quality == qc


# ═══════════════════════════════════════════════════════════════════════════
# RecordTimestamp edge cases
# ═══════════════════════════════════════════════════════════════════════════


class TestTimestampEdgeCases:
    """Timestamp conversion edge cases."""

    def test_naive_datetime_rejected(self) -> None:
        """A naive datetime names no instant; RecordTimestamp refuses it (one clock, FB-014)."""
        with pytest.raises(ValidationError, match="source_time must be timezone-aware"):
            RecordTimestamp(
                source_time=datetime(2026, 1, 1, 0, 0, 0),  # noqa: DTZ001 — naive on purpose
                ingestion_time=datetime(2026, 1, 1, 0, 0, 1, tzinfo=timezone.utc),
            )

    def test_other_offset_round_trips_as_utc(self) -> None:
        """An aware stamp in another offset is the same instant, stored and sent as UTC."""
        eastern = timezone(timedelta(hours=-5))
        ts = RecordTimestamp(source_time=datetime(2026, 1, 1, 7, 0, 0, tzinfo=eastern))
        assert ts.source_time == datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
        restored = proto_to_pydantic(pydantic_to_proto(ts), "RecordTimestamp")
        assert restored.source_time == ts.source_time
        assert restored.source_time.tzinfo == timezone.utc

    def test_wire_without_ingestion_time_leaves_the_stamp_to_the_hub(self) -> None:
        """A spoke that sends no ingestion_time gets the hub's receipt stamp, never a parsed one."""
        ts = proto_to_pydantic(
            {"source_time": {"seconds": 1_780_000_000, "nanos": 0}}, "RecordTimestamp"
        )
        assert "ingestion_time" not in ts.model_fields_set
        assert ts.ingestion_time.tzinfo == timezone.utc
        assert ts.spoke_time is None

    def test_spoke_time_is_on_the_wire(self) -> None:
        """The spoke's send time is proto field 10 since FB-092 (hub-local sent_time before)."""
        sent = datetime(2026, 1, 1, 0, 0, 1, tzinfo=timezone.utc)
        ts = RecordTimestamp(source_time=datetime(2026, 1, 1, tzinfo=timezone.utc), spoke_time=sent)
        wire = pydantic_to_proto(ts)
        assert "spoke_time" in wire
        assert proto_to_pydantic(wire, "RecordTimestamp").spoke_time == sent
        plain = pydantic_to_proto(
            RecordTimestamp(source_time=datetime(2026, 1, 1, tzinfo=timezone.utc))
        )
        assert "spoke_time" not in plain

    def test_none_server_time(self) -> None:
        """server_time is optional — should survive round-trip as None."""
        ts = RecordTimestamp(
            source_time=datetime(2026, 1, 1, tzinfo=timezone.utc),
            server_time=None,
            ingestion_time=datetime(2026, 1, 1, tzinfo=timezone.utc),
        )
        proto_dict = pydantic_to_proto(ts)
        restored = proto_to_pydantic(proto_dict, "RecordTimestamp")
        assert restored.server_time is None

    def test_sub_millisecond_precision(self) -> None:
        """Verify nanosecond fields are populated."""
        ts = RecordTimestamp(
            source_time=datetime(2026, 1, 1, 0, 0, 0, 123456, tzinfo=timezone.utc),
            ingestion_time=datetime(2026, 1, 1, 0, 0, 0, 0, tzinfo=timezone.utc),
        )
        proto_dict = pydantic_to_proto(ts)
        assert proto_dict["source_time"]["nanos"] > 0


# ═══════════════════════════════════════════════════════════════════════════
# RecordContext edge cases
# ═══════════════════════════════════════════════════════════════════════════


class TestContextEdgeCases:
    """RecordContext serialization edge cases."""

    def test_empty_context(self) -> None:
        """All-None context should round-trip cleanly."""
        ctx = RecordContext()
        proto_dict = pydantic_to_proto(ctx)
        restored = proto_to_pydantic(proto_dict, "RecordContext")
        assert restored.equipment_id is None
        assert restored.extra == {}

    def test_extra_with_numeric_string(self) -> None:
        """Extra values that look like JSON numbers should decode as numbers."""
        ctx = RecordContext(extra={"count": 42, "rate": 3.14})
        proto_dict = pydantic_to_proto(ctx)
        restored = proto_to_pydantic(proto_dict, "RecordContext")
        assert restored.extra["count"] == 42
        assert restored.extra["rate"] == pytest.approx(3.14)

    def test_extra_with_plain_string(self) -> None:
        """Extra values that are plain strings should stay as strings."""
        ctx = RecordContext(extra={"note": "hello world"})
        proto_dict = pydantic_to_proto(ctx)
        restored = proto_to_pydantic(proto_dict, "RecordContext")
        assert restored.extra["note"] == "hello world"


# ═══════════════════════════════════════════════════════════════════════════
# AdapterManifest round-trip tests
# ═══════════════════════════════════════════════════════════════════════════


class TestManifestRoundTrip:
    """AdapterManifest round-trip tests."""

    def test_full_manifest_round_trip(self, sample_manifest: AdapterManifest) -> None:
        proto_dict = pydantic_to_proto(sample_manifest)
        restored = proto_to_pydantic(proto_dict, "AdapterManifest")

        assert restored.adapter_id == "forge-wms"
        assert restored.name == "Whiskey House WMS Adapter"
        assert restored.version == "0.1.0"
        assert restored.protocol == "graphql+amqp"
        assert restored.tier == AdapterTier.MES_MOM

    def test_capabilities_round_trip(self, sample_manifest: AdapterManifest) -> None:
        proto_dict = pydantic_to_proto(sample_manifest)
        restored = proto_to_pydantic(proto_dict, "AdapterManifest")

        assert restored.capabilities.read is True
        assert restored.capabilities.write is False
        assert restored.capabilities.subscribe is True

    def test_connection_params_round_trip(self, sample_manifest: AdapterManifest) -> None:
        proto_dict = pydantic_to_proto(sample_manifest)
        restored = proto_to_pydantic(proto_dict, "AdapterManifest")

        assert len(restored.connection_params) == 2
        assert restored.connection_params[0].name == "graphql_url"
        assert restored.connection_params[0].required is True
        assert restored.connection_params[1].secret is True

    def test_data_contract_round_trip(self, sample_manifest: AdapterManifest) -> None:
        proto_dict = pydantic_to_proto(sample_manifest)
        restored = proto_to_pydantic(proto_dict, "AdapterManifest")

        assert restored.data_contract.schema_ref == "forge://schemas/forge-wms/v0.1.0"
        assert restored.data_contract.context_fields == [
            "equipment_id",
            "lot_id",
            "batch_id",
        ]

    def test_auth_methods_round_trip(self, sample_manifest: AdapterManifest) -> None:
        proto_dict = pydantic_to_proto(sample_manifest)
        restored = proto_to_pydantic(proto_dict, "AdapterManifest")

        assert restored.auth_methods == ["azure_entra_id", "bearer_token"]

    def test_tier_enum_round_trip(self) -> None:
        """Verify all tier values round-trip correctly."""
        for tier in AdapterTier:
            manifest = AdapterManifest(
                adapter_id="test",
                name="Test",
                version="0.1.0",
                protocol="test",
                tier=tier,
                data_contract=DataContract(schema_ref="forge://schemas/test/v1"),
            )
            proto_dict = pydantic_to_proto(manifest)
            restored = proto_to_pydantic(proto_dict, "AdapterManifest")
            assert restored.tier == tier


# ═══════════════════════════════════════════════════════════════════════════
# AdapterHealth round-trip tests
# ═══════════════════════════════════════════════════════════════════════════


class TestHealthRoundTrip:
    """AdapterHealth round-trip tests."""

    def test_full_health_round_trip(self, sample_health: AdapterHealth) -> None:
        proto_dict = pydantic_to_proto(sample_health)
        restored = proto_to_pydantic(proto_dict, "AdapterHealth")

        assert restored.adapter_id == "forge-wms"
        assert restored.state == AdapterState.HEALTHY
        assert restored.records_collected == 1234
        assert restored.records_failed == 5
        assert restored.uptime_seconds == pytest.approx(3600.5)

    def test_health_with_error(self) -> None:
        health = AdapterHealth(
            adapter_id="test",
            state=AdapterState.FAILED,
            error_message="Connection refused",
        )
        proto_dict = pydantic_to_proto(health)
        restored = proto_to_pydantic(proto_dict, "AdapterHealth")

        assert restored.state == AdapterState.FAILED
        assert restored.error_message == "Connection refused"

    def test_health_none_timestamps(self) -> None:
        health = AdapterHealth(
            adapter_id="test",
            state=AdapterState.REGISTERED,
        )
        proto_dict = pydantic_to_proto(health)
        restored = proto_to_pydantic(proto_dict, "AdapterHealth")

        assert restored.last_check is None
        assert restored.last_healthy is None

    def test_all_states_round_trip(self) -> None:
        """Verify all adapter states round-trip correctly."""
        for state in AdapterState:
            health = AdapterHealth(adapter_id="test", state=state)
            proto_dict = pydantic_to_proto(health)
            restored = proto_to_pydantic(proto_dict, "AdapterHealth")
            assert restored.state == state


# ═══════════════════════════════════════════════════════════════════════════
# Public API error handling
# ═══════════════════════════════════════════════════════════════════════════


class TestPublicApiErrors:
    """Test error handling for the public API functions."""

    def test_pydantic_to_proto_unknown_type(self) -> None:
        with pytest.raises(TypeError, match="No proto converter"):
            pydantic_to_proto("not a model")

    def test_proto_to_pydantic_unknown_type(self) -> None:
        with pytest.raises(KeyError, match="No Pydantic converter"):
            proto_to_pydantic({}, "UnknownType")


class TestRegistrySlotsOnTheWire:
    """FB-013: shift_id, event_type, event_timestamp and work_order_id ride as fields."""

    def test_dict_wire_round_trip(self, sample_record: ContextualRecord) -> None:
        from datetime import UTC, datetime

        sample_record.context.event_type = "fermenter.reading"
        sample_record.context.event_timestamp = datetime(2026, 4, 5, 14, 30, tzinfo=UTC)
        sample_record.context.work_order_id = "WO-7"
        wire = pydantic_to_proto(sample_record)
        assert wire["context"]["shift_id"] == "B" and "shift" not in wire["context"]
        assert wire["context"]["event_type"] == "fermenter.reading"
        assert wire["context"]["work_order_id"] == "WO-7"
        assert wire["context"]["event_timestamp"] == {"seconds": 1775399400, "nanos": 0}
        restored = proto_to_pydantic(wire, "ContextualRecord")
        assert restored.context.event_type == "fermenter.reading"
        assert restored.context.event_timestamp == sample_record.context.event_timestamp
        assert restored.context.work_order_id == "WO-7"

    def test_old_shift_key_is_still_read(self) -> None:
        from forge_core.link.serialization import _proto_to_record_context

        assert _proto_to_record_context({"shift": "A"}).shift_id == "A"
        assert _proto_to_record_context({}).event_timestamp is None

    def test_proto_message_round_trip(self) -> None:
        from datetime import UTC, datetime

        from forge_core.link.proto_bridge import proto_to_record_context, record_context_to_proto

        ctx = RecordContext(
            shift_id="B",
            event_type="x",
            event_timestamp=datetime(2026, 4, 5, 14, 30, tzinfo=UTC),
            work_order_id="WO-7",
        )
        msg = record_context_to_proto(ctx)
        assert msg.shift_id == "B" and msg.HasField("event_timestamp")
        assert proto_to_record_context(msg) == ctx
        bare = record_context_to_proto(RecordContext())
        assert not bare.HasField("event_timestamp")
        assert proto_to_record_context(bare).event_timestamp is None
