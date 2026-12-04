// Package models defines the core domain types for the Forge platform.
//
// These types are the Go equivalents of the Python Pydantic models in
// src/forge/core/models/. They are plain Go structs with JSON tags for
// serialization and are separate from the protobuf-generated types in gen/.
package models

import (
	"time"

	"github.com/google/uuid"
)

// QualityCode represents OPC UA-inspired data quality codes.
type QualityCode string

const (
	QualityGood         QualityCode = "GOOD"
	QualityUncertain    QualityCode = "UNCERTAIN"
	QualityBad          QualityCode = "BAD"
	QualityNotAvailable QualityCode = "NOT_AVAILABLE"
)

// RecordTimestamp provides triple-timestamp temporal context.
//
//	source_time:    when the value was generated at the source system
//	server_time:    when the source system's server processed it
//	ingestion_time: when Forge received it
type RecordTimestamp struct {
	SourceTime    time.Time  `json:"source_time"`
	ServerTime    *time.Time `json:"server_time,omitempty"`
	IngestionTime time.Time  `json:"ingestion_time"`
	// SourceClock names the clock that stamped SourceTime (one-clock record, P-3/P-4):
	// "device:<name>", "server:<name>", "edge:<name>", or "forge" when Forge's own read
	// time stands in for a stamp the protocol does not carry (FB-088). Empty until the
	// connection declares its origin. Proto field 6.
	SourceClock string `json:"source_clock,omitempty"`
	// SourceUncertaintySeconds bounds how far SourceTime may sit from the instant the
	// value occurred: the poll bound when SourceClock is "forge" (FB-088). Proto field 8.
	SourceUncertaintySeconds *float64 `json:"source_uncertainty_seconds,omitempty"`
	// SourceTimeAsSent is the stamp exactly as the stamping clock sent it; SourceTime is
	// this minus SourceOffsetSeconds once the clock is measured (FB-094). Proto field 5.
	SourceTimeAsSent *time.Time `json:"source_time_as_sent,omitempty"`
	// SourceOffsetSeconds is the offset subtracted on entry at the spoke (stamping clock
	// minus master); nil when no measured clock was applied. Proto field 7.
	SourceOffsetSeconds *float64 `json:"source_offset_seconds,omitempty"`
	// TimeQuality is IEC 61850 TimeQuality in Forge's words, set when the stamping clock
	// is measured. Proto field 9.
	TimeQuality *TimeQuality `json:"time_quality,omitempty"`
	// SpokeTime is the spoke's own clock when it sent the record (FB-092). The hub stamps
	// IngestionTime with its own clock on receipt and never takes this for arrival.
	// Proto field 10.
	SpokeTime *time.Time `json:"spoke_time,omitempty"`
}

// TimeQuality is IEC 61850 TimeQuality in Forge's words (one-clock record P-3). A nil
// flag means Forge does not know; AccuracyClass is "T0".."T5" or "unspecified". Doubt is
// why the time is not reliable for sequence (FB-420): a code of the governed list
// forge-core/contract/lists/time-doubts.list.json, set exactly when Synchronized is false.
type TimeQuality struct {
	Synchronized     *bool  `json:"synchronized,omitempty"`
	ClockFailure     *bool  `json:"clock_failure,omitempty"`
	LeapSecondsKnown *bool  `json:"leap_seconds_known,omitempty"`
	AccuracyClass    string `json:"accuracy_class"`
	Doubt            string `json:"doubt,omitempty"`
}

// RecordValue holds the actual value with its engineering context.
type RecordValue struct {
	Raw              any         `json:"raw"`
	EngineeringUnits string      `json:"engineering_units,omitempty"`
	Quality          QualityCode `json:"quality"`
	DataType         string      `json:"data_type"`
}

// RecordContext carries the operational context that travels with every record.
type RecordContext struct {
	EquipmentID   string `json:"equipment_id,omitempty"`
	Area          string `json:"area,omitempty"`
	Site          string `json:"site,omitempty"`
	BatchID       string `json:"batch_id,omitempty"`
	LotID         string `json:"lot_id,omitempty"`
	RecipeID      string `json:"recipe_id,omitempty"`
	OperatingMode string `json:"operating_mode,omitempty"`
	ShiftID       string `json:"shift_id,omitempty"` // named `shift` until FB-013
	OperatorID    string `json:"operator_id,omitempty"`
	// The context field registry's remaining fields (FB-013).
	EventType      string         `json:"event_type,omitempty"`
	EventTimestamp *time.Time     `json:"event_timestamp,omitempty"`
	WorkOrderID    string         `json:"work_order_id,omitempty"`
	Extra          map[string]any `json:"extra,omitempty"`
}

// RecordLineage captures provenance — where this record came from.
type RecordLineage struct {
	SchemaRef           string   `json:"schema_ref"`
	AdapterID           string   `json:"adapter_id"`
	AdapterVersion      string   `json:"adapter_version"`
	TransformationChain []string `json:"transformation_chain,omitempty"`
}

// RecordSource identifies which adapter and system produced this record.
type RecordSource struct {
	AdapterID    string `json:"adapter_id"`
	System       string `json:"system"`
	TagPath      string `json:"tag_path,omitempty"`
	ConnectionID string `json:"connection_id,omitempty"`
}

// ContextualRecord is the fundamental data unit in Forge.
//
// Every piece of data that enters the platform is wrapped in a
// ContextualRecord that preserves its operational context, source,
// timestamps, and lineage.
type ContextualRecord struct {
	RecordID  uuid.UUID       `json:"record_id"`
	Source    RecordSource    `json:"source"`
	Timestamp RecordTimestamp `json:"timestamp"`
	Value     RecordValue     `json:"value"`
	Context   RecordContext   `json:"context"`
	Lineage   RecordLineage   `json:"lineage"`
}

// NewContextualRecord creates a ContextualRecord with a new UUID and
// the ingestion timestamp set to now.
func NewContextualRecord(source RecordSource, ts RecordTimestamp, value RecordValue, lineage RecordLineage) ContextualRecord {
	if ts.IngestionTime.IsZero() {
		ts.IngestionTime = time.Now().UTC()
	}
	return ContextualRecord{
		RecordID:  uuid.New(),
		Source:    source,
		Timestamp: ts,
		Value:     value,
		Context:   RecordContext{},
		Lineage:   lineage,
	}
}
