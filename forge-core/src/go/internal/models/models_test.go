package models_test

import (
	"encoding/json"
	"testing"
	"time"

	"github.com/google/uuid"
	forgev1 "github.com/reh3376/forge/gen/forge/v1"
	"github.com/reh3376/forge/internal/models"
	"google.golang.org/protobuf/proto"
)

// ---------------------------------------------------------------------------
// ContextualRecord
// ---------------------------------------------------------------------------

func TestNewContextualRecord(t *testing.T) {
	src := models.RecordSource{AdapterID: "forge-wms", System: "forge-wms-prod"}
	ts := models.RecordTimestamp{SourceTime: time.Now().UTC()}
	val := models.RecordValue{Raw: 78.4, Quality: models.QualityGood, DataType: "float64"}
	lin := models.RecordLineage{SchemaRef: "forge://schemas/test/v1", AdapterID: "forge-wms", AdapterVersion: "0.1.0"}

	rec := models.NewContextualRecord(src, ts, val, lin)

	if rec.RecordID == uuid.Nil {
		t.Error("expected non-nil UUID")
	}
	if rec.Source.AdapterID != "forge-wms" {
		t.Errorf("adapter_id: got %q", rec.Source.AdapterID)
	}
	if rec.Timestamp.IngestionTime.IsZero() {
		t.Error("expected non-zero ingestion_time")
	}
}

func TestContextualRecordJSONRoundTrip(t *testing.T) {
	now := time.Now().UTC().Truncate(time.Millisecond)
	rec := models.ContextualRecord{
		RecordID: uuid.New(),
		Source:   models.RecordSource{AdapterID: "test", System: "sys"},
		Timestamp: models.RecordTimestamp{
			SourceTime:    now,
			IngestionTime: now,
		},
		Value:   models.RecordValue{Raw: "hello", Quality: models.QualityGood, DataType: "string"},
		Context: models.RecordContext{Site: "WHK-Main", EquipmentID: "E1"},
		Lineage: models.RecordLineage{SchemaRef: "s", AdapterID: "a", AdapterVersion: "v"},
	}

	data, err := json.Marshal(rec)
	if err != nil {
		t.Fatalf("marshal: %v", err)
	}

	var rec2 models.ContextualRecord
	if err := json.Unmarshal(data, &rec2); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}

	if rec2.RecordID != rec.RecordID {
		t.Errorf("record_id mismatch: %v != %v", rec2.RecordID, rec.RecordID)
	}
	if rec2.Context.Site != "WHK-Main" {
		t.Errorf("site: got %q", rec2.Context.Site)
	}
}

func TestQualityCodeValues(t *testing.T) {
	codes := []models.QualityCode{
		models.QualityGood,
		models.QualityUncertain,
		models.QualityBad,
		models.QualityNotAvailable,
	}
	for _, c := range codes {
		if c == "" {
			t.Error("empty quality code")
		}
	}
}

func TestRecordContextExtra(t *testing.T) {
	ctx := models.RecordContext{
		Extra: map[string]any{
			"custom_field": "value",
			"numeric":      42.0,
		},
	}
	if ctx.Extra["custom_field"] != "value" {
		t.Errorf("extra: got %v", ctx.Extra["custom_field"])
	}
}

// ---------------------------------------------------------------------------
// ContextualRecord proto round-trip
// ---------------------------------------------------------------------------

func TestContextualRecordProtoRoundTrip(t *testing.T) {
	now := time.Now().UTC().Truncate(time.Microsecond) // proto timestamp precision
	serverTime := now.Add(-time.Second)
	rec := &models.ContextualRecord{
		RecordID: uuid.New(),
		Source: models.RecordSource{
			AdapterID:    "forge-wms",
			System:       "forge-wms-prod",
			TagPath:      "Area1/Fermenter3/Temperature",
			ConnectionID: "conn-001",
		},
		Timestamp: models.RecordTimestamp{
			SourceTime:    now,
			ServerTime:    &serverTime,
			IngestionTime: now,
		},
		Value: models.RecordValue{
			Raw:              72.5,
			EngineeringUnits: "°F",
			Quality:          models.QualityGood,
			DataType:         "float64",
		},
		Context: models.RecordContext{
			EquipmentID:    "FERM-001",
			Area:           "Fermentation",
			Site:           "WHK-Main",
			BatchID:        "B001",
			LotID:          "L001",
			RecipeID:       "R001",
			OperatingMode:  "PRODUCTION",
			ShiftID:        "Day",
			OperatorID:     "op-001",
			EventType:      "fermenter.reading",
			EventTimestamp: timePtr(time.Date(2026, 4, 5, 14, 30, 0, 0, time.UTC)),
			WorkOrderID:    "WO-001",
			Extra:          map[string]any{"custom": "val"},
		},
		Lineage: models.RecordLineage{
			SchemaRef:           "forge://schemas/forge-wms/v1",
			AdapterID:           "forge-wms",
			AdapterVersion:      "0.1.0",
			TransformationChain: []string{"normalize", "enrich"},
		},
	}

	// Domain -> Proto
	pb := models.ContextualRecordToProto(rec)

	// Proto -> wire -> Proto (verify proto marshal/unmarshal)
	wire, err := proto.Marshal(pb)
	if err != nil {
		t.Fatalf("proto marshal: %v", err)
	}
	pb2 := new(forgev1.ContextualRecord)
	if err := proto.Unmarshal(wire, pb2); err != nil {
		t.Fatalf("proto unmarshal: %v", err)
	}

	// Proto -> Domain
	rec2 := models.ContextualRecordFromProto(pb2)

	// Verify identity
	if rec2.RecordID != rec.RecordID {
		t.Errorf("record_id: %v != %v", rec2.RecordID, rec.RecordID)
	}
	if rec2.Source.AdapterID != rec.Source.AdapterID {
		t.Errorf("adapter_id: %q != %q", rec2.Source.AdapterID, rec.Source.AdapterID)
	}
	if rec2.Source.TagPath != rec.Source.TagPath {
		t.Errorf("tag_path: %q != %q", rec2.Source.TagPath, rec.Source.TagPath)
	}
	if rec2.Value.Raw != rec.Value.Raw {
		t.Errorf("raw: %v != %v", rec2.Value.Raw, rec.Value.Raw)
	}
	if rec2.Value.EngineeringUnits != rec.Value.EngineeringUnits {
		t.Errorf("units: %q != %q", rec2.Value.EngineeringUnits, rec.Value.EngineeringUnits)
	}
	if rec2.Value.Quality != rec.Value.Quality {
		t.Errorf("quality: %v != %v", rec2.Value.Quality, rec.Value.Quality)
	}
	if rec2.Context.EquipmentID != rec.Context.EquipmentID {
		t.Errorf("equipment_id: %q != %q", rec2.Context.EquipmentID, rec.Context.EquipmentID)
	}
	if rec2.Context.Site != rec.Context.Site {
		t.Errorf("site: %q != %q", rec2.Context.Site, rec.Context.Site)
	}
	if rec2.Context.ShiftID != rec.Context.ShiftID {
		t.Errorf("shift_id: %q != %q", rec2.Context.ShiftID, rec.Context.ShiftID)
	}
	// FB-013: the registry's three fields ride in their own slots, not in extra.
	if rec2.Context.EventType != "fermenter.reading" || rec2.Context.WorkOrderID != "WO-001" {
		t.Errorf("event_type/work_order_id: %q / %q", rec2.Context.EventType, rec2.Context.WorkOrderID)
	}
	if rec2.Context.EventTimestamp == nil || !rec2.Context.EventTimestamp.Equal(*rec.Context.EventTimestamp) {
		t.Errorf("event_timestamp: %v != %v", rec2.Context.EventTimestamp, rec.Context.EventTimestamp)
	}
	if rec2.Lineage.SchemaRef != rec.Lineage.SchemaRef {
		t.Errorf("schema_ref: %q != %q", rec2.Lineage.SchemaRef, rec.Lineage.SchemaRef)
	}
	if len(rec2.Lineage.TransformationChain) != 2 {
		t.Errorf("transformation_chain len: %d", len(rec2.Lineage.TransformationChain))
	}
}

func TestRecordValueVariants(t *testing.T) {
	tests := []struct {
		name string
		raw  any
	}{
		{"float64", 72.5},
		{"int64", int64(42)},
		{"string", "hello"},
		{"bool", true},
		{"bytes", []byte("binary")},
	}

	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			rec := &models.ContextualRecord{
				RecordID: uuid.New(),
				Source:   models.RecordSource{AdapterID: "test", System: "sys"},
				Timestamp: models.RecordTimestamp{
					SourceTime:    time.Now().UTC(),
					IngestionTime: time.Now().UTC(),
				},
				Value:   models.RecordValue{Raw: tc.raw, Quality: models.QualityGood, DataType: tc.name},
				Context: models.RecordContext{},
				Lineage: models.RecordLineage{SchemaRef: "s", AdapterID: "a", AdapterVersion: "v"},
			}

			pb := models.ContextualRecordToProto(rec)
			rec2 := models.ContextualRecordFromProto(pb)

			// bytes are not comparable with ==, handle separately
			if b, ok := tc.raw.([]byte); ok {
				b2, ok2 := rec2.Value.Raw.([]byte)
				if !ok2 {
					t.Errorf("raw: expected []byte, got %T", rec2.Value.Raw)
				} else if string(b) != string(b2) {
					t.Errorf("bytes mismatch")
				}
			} else if rec2.Value.Raw != tc.raw {
				t.Errorf("raw: got %v (%T), want %v (%T)", rec2.Value.Raw, rec2.Value.Raw, tc.raw, tc.raw)
			}
		})
	}
}

func TestQualityCodeProtoRoundTrip(t *testing.T) {
	codes := []models.QualityCode{
		models.QualityGood,
		models.QualityUncertain,
		models.QualityBad,
		models.QualityNotAvailable,
	}
	for _, code := range codes {
		rec := &models.ContextualRecord{
			RecordID: uuid.New(),
			Source:   models.RecordSource{AdapterID: "t", System: "s"},
			Timestamp: models.RecordTimestamp{
				SourceTime:    time.Now().UTC(),
				IngestionTime: time.Now().UTC(),
			},
			Value:   models.RecordValue{Raw: 1.0, Quality: code, DataType: "float64"},
			Lineage: models.RecordLineage{SchemaRef: "s", AdapterID: "a", AdapterVersion: "v"},
		}
		pb := models.ContextualRecordToProto(rec)
		rec2 := models.ContextualRecordFromProto(pb)
		if rec2.Value.Quality != code {
			t.Errorf("quality %q: got %q", code, rec2.Value.Quality)
		}
	}
}

// ---------------------------------------------------------------------------
// Adapter models
// ---------------------------------------------------------------------------

func TestAdapterManifestConstruction(t *testing.T) {
	m := models.AdapterManifest{
		AdapterID:             "forge-wms",
		Name:                  "Forge WMS Adapter",
		Version:               "0.1.0",
		Type:                  "INGESTION",
		Protocol:              "graphql+amqp",
		Tier:                  models.AdapterTierERPBusiness,
		Capabilities:          models.DefaultAdapterCapabilities(),
		DataContract:          models.DataContract{SchemaRef: "forge://schemas/forge-wms/v1", OutputFormat: "contextual_record"},
		HealthCheckIntervalMs: 5000,
		AuthMethods:           []string{"azure_entra_id"},
	}

	if m.AdapterID != "forge-wms" {
		t.Errorf("adapter_id: %q", m.AdapterID)
	}
	if !m.Capabilities.Read {
		t.Error("expected read=true from defaults")
	}
	if m.Capabilities.Write {
		t.Error("expected write=false from defaults")
	}
}

func TestAdapterManifestJSONRoundTrip(t *testing.T) {
	m := models.AdapterManifest{
		AdapterID: "test",
		Name:      "Test",
		Version:   "1.0",
		Protocol:  "grpc",
		Tier:      models.AdapterTierOT,
		DataContract: models.DataContract{
			SchemaRef:    "ref",
			OutputFormat: "contextual_record",
		},
	}

	data, err := json.Marshal(m)
	if err != nil {
		t.Fatalf("marshal: %v", err)
	}

	var m2 models.AdapterManifest
	if err := json.Unmarshal(data, &m2); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}

	if m2.AdapterID != m.AdapterID {
		t.Errorf("adapter_id: %q != %q", m2.AdapterID, m.AdapterID)
	}
	if m2.Tier != models.AdapterTierOT {
		t.Errorf("tier: %q", m2.Tier)
	}
}

func TestAdapterManifestProtoRoundTrip(t *testing.T) {
	m := &models.AdapterManifest{
		AdapterID:             "forge-wms",
		Name:                  "Forge WMS",
		Version:               "0.1.0",
		Type:                  "INGESTION",
		Protocol:              "graphql+amqp",
		Tier:                  models.AdapterTierERPBusiness,
		Capabilities:          models.AdapterCapabilities{Read: true, Subscribe: true, Discover: true},
		DataContract:          models.DataContract{SchemaRef: "ref", OutputFormat: "contextual_record", ContextFields: []string{"equipment_id", "batch_id"}},
		HealthCheckIntervalMs: 5000,
		ConnectionParams: []models.ConnectionParam{
			{Name: "host", Description: "API host", Required: true},
			{Name: "api_key", Required: true, Secret: true},
		},
		AuthMethods: []string{"azure_entra_id", "bearer_token"},
		Metadata:    map[string]any{"env": "prod"},
	}

	pb := models.AdapterManifestToProto(m)
	m2 := models.AdapterManifestFromProto(pb)

	if m2.AdapterID != m.AdapterID {
		t.Errorf("adapter_id: %q != %q", m2.AdapterID, m.AdapterID)
	}
	if m2.Tier != m.Tier {
		t.Errorf("tier: %q != %q", m2.Tier, m.Tier)
	}
	if m2.Capabilities.Subscribe != true {
		t.Error("expected subscribe=true")
	}
	if len(m2.ConnectionParams) != 2 {
		t.Fatalf("connection_params: got %d", len(m2.ConnectionParams))
	}
	if m2.ConnectionParams[1].Secret != true {
		t.Error("expected api_key secret=true")
	}
	if m2.DataContract.SchemaRef != "ref" {
		t.Errorf("schema_ref: %q", m2.DataContract.SchemaRef)
	}
	if len(m2.DataContract.ContextFields) != 2 {
		t.Errorf("context_fields: %d", len(m2.DataContract.ContextFields))
	}
}

func TestAdapterHealthProtoRoundTrip(t *testing.T) {
	now := time.Now().UTC().Truncate(time.Microsecond)
	h := &models.AdapterHealth{
		AdapterID:        "forge-wms",
		State:            models.AdapterStateHealthy,
		LastCheck:        &now,
		LastHealthy:      &now,
		ErrorMessage:     "",
		RecordsCollected: 1000,
		RecordsFailed:    5,
		UptimeSeconds:    3600.5,
	}

	pb := models.AdapterHealthToProto(h)
	h2 := models.AdapterHealthFromProto(pb)

	if h2.AdapterID != h.AdapterID {
		t.Errorf("adapter_id: %q", h2.AdapterID)
	}
	if h2.State != models.AdapterStateHealthy {
		t.Errorf("state: %q", h2.State)
	}
	if h2.RecordsCollected != 1000 {
		t.Errorf("records_collected: %d", h2.RecordsCollected)
	}
	if h2.UptimeSeconds != 3600.5 {
		t.Errorf("uptime: %f", h2.UptimeSeconds)
	}
}

func TestAdapterTierRoundTrip(t *testing.T) {
	tiers := []models.AdapterTier{
		models.AdapterTierOT,
		models.AdapterTierMESMOM,
		models.AdapterTierERPBusiness,
		models.AdapterTierHistorian,
		models.AdapterTierDocument,
	}
	for _, tier := range tiers {
		m := &models.AdapterManifest{
			AdapterID:    "test",
			Tier:         tier,
			DataContract: models.DataContract{SchemaRef: "ref"},
		}
		pb := models.AdapterManifestToProto(m)
		m2 := models.AdapterManifestFromProto(pb)
		if m2.Tier != tier {
			t.Errorf("tier %q: got %q", tier, m2.Tier)
		}
	}
}

func TestAdapterStateRoundTrip(t *testing.T) {
	states := []models.AdapterState{
		models.AdapterStateRegistered,
		models.AdapterStateConnecting,
		models.AdapterStateHealthy,
		models.AdapterStateDegraded,
		models.AdapterStateFailed,
		models.AdapterStateStopped,
	}
	for _, state := range states {
		h := &models.AdapterHealth{AdapterID: "test", State: state}
		pb := models.AdapterHealthToProto(h)
		h2 := models.AdapterHealthFromProto(pb)
		if h2.State != state {
			t.Errorf("state %q: got %q", state, h2.State)
		}
	}
}

func timePtr(t time.Time) *time.Time { return &t }

// The one-clock fields of FB-088 survive the proto round trip, and their absence stays
// absent (an unset uncertainty is nil, not 0; an undeclared clock is "").
func TestRecordTimestampSourceClockRoundTrip(t *testing.T) {
	now := time.Now().UTC().Round(time.Millisecond)
	bound := 1.0
	rec := &models.ContextualRecord{
		RecordID: uuid.New(),
		Source:   models.RecordSource{AdapterID: "forge-ot", System: "forge-ot"},
		Timestamp: models.RecordTimestamp{
			SourceTime:               now,
			IngestionTime:            now,
			SourceClock:              "forge",
			SourceUncertaintySeconds: &bound,
		},
		Value:   models.RecordValue{Raw: 1.0, Quality: models.QualityGood, DataType: "float64"},
		Lineage: models.RecordLineage{SchemaRef: "s", AdapterID: "a", AdapterVersion: "v"},
	}
	back := models.ContextualRecordFromProto(models.ContextualRecordToProto(rec))
	if back.Timestamp.SourceClock != "forge" {
		t.Errorf("source_clock: got %q", back.Timestamp.SourceClock)
	}
	if back.Timestamp.SourceUncertaintySeconds == nil || *back.Timestamp.SourceUncertaintySeconds != 1.0 {
		t.Errorf("source_uncertainty_seconds: got %v", back.Timestamp.SourceUncertaintySeconds)
	}

	rec.Timestamp.SourceClock = ""
	rec.Timestamp.SourceUncertaintySeconds = nil
	back = models.ContextualRecordFromProto(models.ContextualRecordToProto(rec))
	if back.Timestamp.SourceClock != "" || back.Timestamp.SourceUncertaintySeconds != nil {
		t.Errorf("unset fields did not stay unset: %q %v", back.Timestamp.SourceClock, back.Timestamp.SourceUncertaintySeconds)
	}
}

// The correction fields of FB-094 step 3 cross the wire: the stamp as sent, the offset
// subtracted and the time quality, each absent when unset.
func TestRecordTimestampCorrectionRoundTrip(t *testing.T) {
	now := time.Now().UTC().Round(time.Millisecond)
	asSent := now.Add(2 * time.Second)
	offset := 2.0
	synced := true
	rec := &models.ContextualRecord{
		RecordID: uuid.New(),
		Source:   models.RecordSource{AdapterID: "forge-ot", System: "forge-ot"},
		Timestamp: models.RecordTimestamp{
			SourceTime:          now,
			IngestionTime:       now,
			SourceClock:         "device:WHK01",
			SourceTimeAsSent:    &asSent,
			SourceOffsetSeconds: &offset,
			TimeQuality:         &models.TimeQuality{Synchronized: &synced, AccuracyClass: "T0"},
		},
		Value:   models.RecordValue{Raw: 1.0, Quality: models.QualityGood, DataType: "float64"},
		Lineage: models.RecordLineage{SchemaRef: "s", AdapterID: "a", AdapterVersion: "v"},
	}
	back := models.ContextualRecordFromProto(models.ContextualRecordToProto(rec))
	if back.Timestamp.SourceTimeAsSent == nil || !back.Timestamp.SourceTimeAsSent.Equal(asSent) {
		t.Errorf("source_time_as_sent: got %v", back.Timestamp.SourceTimeAsSent)
	}
	if back.Timestamp.SourceOffsetSeconds == nil || *back.Timestamp.SourceOffsetSeconds != 2.0 {
		t.Errorf("source_offset_seconds: got %v", back.Timestamp.SourceOffsetSeconds)
	}
	q := back.Timestamp.TimeQuality
	if q == nil || q.Synchronized == nil || !*q.Synchronized || q.ClockFailure != nil || q.AccuracyClass != "T0" || q.Doubt != "" {
		t.Errorf("time_quality: got %+v", q)
	}

	// why a time is not reliable crosses with it (FB-420), and a reliable time carries none
	notSynced := false
	rec.Timestamp.TimeQuality = &models.TimeQuality{Synchronized: &notSynced, AccuracyClass: "T0", Doubt: "moved"}
	back = models.ContextualRecordFromProto(models.ContextualRecordToProto(rec))
	if q = back.Timestamp.TimeQuality; q == nil || q.Synchronized == nil || *q.Synchronized || q.Doubt != "moved" {
		t.Errorf("time_quality with its reason: got %+v", q)
	}

	rec.Timestamp.SourceTimeAsSent = nil
	rec.Timestamp.SourceOffsetSeconds = nil
	rec.Timestamp.TimeQuality = nil
	back = models.ContextualRecordFromProto(models.ContextualRecordToProto(rec))
	if back.Timestamp.SourceTimeAsSent != nil || back.Timestamp.SourceOffsetSeconds != nil || back.Timestamp.TimeQuality != nil {
		t.Errorf("unset correction fields did not stay unset: %+v", back.Timestamp)
	}
}

// The FACTS time_governance section rides on the manifest (FB-090) and comes back whole;
// a manifest without it stays without it.
func TestAdapterManifestTimeGovernanceRoundTrip(t *testing.T) {
	five := 5.0
	m := &models.AdapterManifest{
		AdapterID: "forge-ot", Name: "OT", Version: "0.1.0", Type: "ACQUISITION",
		Protocol: "opcua", Tier: models.AdapterTierOT,
		DataContract: models.DataContract{SchemaRef: "forge://schemas/forge-ot/v0.1.0"},
		TimeGovernance: &models.TimeGovernance{
			TimeSource: "hub-ntp", SyncProtocol: "ntp", ClockReadMethod: "opcua-current-time",
			ClockProbeIntervalSeconds: 30, SourceTimestampOrigin: "server", ToleranceClass: "T0",
			FailClosed: true,
			Connections: []models.ConnectionTimeGovernance{{
				Name: "WHK01", SourceTimestampOrigin: "device", ClockProbeIntervalSeconds: &five,
			}},
		},
	}
	back := models.AdapterManifestFromProto(models.AdapterManifestToProto(m))
	tg := back.TimeGovernance
	if tg == nil || tg.TimeSource != "hub-ntp" || tg.ClockReadMethod != "opcua-current-time" || !tg.FailClosed {
		t.Fatalf("time_governance: got %+v", tg)
	}
	if len(tg.Connections) != 1 || tg.Connections[0].Name != "WHK01" || tg.Connections[0].SourceTimestampOrigin != "device" {
		t.Errorf("connections: got %+v", tg.Connections)
	}
	if tg.Connections[0].ClockProbeIntervalSeconds == nil || *tg.Connections[0].ClockProbeIntervalSeconds != 5 {
		t.Errorf("connection interval: got %v", tg.Connections[0].ClockProbeIntervalSeconds)
	}
	m.TimeGovernance = nil
	if models.AdapterManifestFromProto(models.AdapterManifestToProto(m)).TimeGovernance != nil {
		t.Error("a manifest without time_governance came back with one")
	}
}

// The spoke's send time is proto field 10 since FB-092: it crosses the wire, and a record
// without one keeps it absent.
func TestRecordTimestampSpokeTimeRoundTrip(t *testing.T) {
	now := time.Now().UTC().Round(time.Millisecond)
	sent := now.Add(-150 * time.Millisecond)
	rec := &models.ContextualRecord{
		RecordID:  uuid.New(),
		Source:    models.RecordSource{AdapterID: "forge-mes", System: "forge-mes"},
		Timestamp: models.RecordTimestamp{SourceTime: now, IngestionTime: now, SpokeTime: &sent},
		Value:     models.RecordValue{Raw: 1.0, Quality: models.QualityGood, DataType: "float64"},
		Lineage:   models.RecordLineage{SchemaRef: "s", AdapterID: "a", AdapterVersion: "v"},
	}
	back := models.ContextualRecordFromProto(models.ContextualRecordToProto(rec))
	if back.Timestamp.SpokeTime == nil || !back.Timestamp.SpokeTime.Equal(sent) {
		t.Errorf("spoke_time: got %v", back.Timestamp.SpokeTime)
	}
	rec.Timestamp.SpokeTime = nil
	back = models.ContextualRecordFromProto(models.ContextualRecordToProto(rec))
	if back.Timestamp.SpokeTime != nil {
		t.Errorf("an unset spoke_time must stay absent: got %v", back.Timestamp.SpokeTime)
	}
}

// The time exchange of FB-092: the four timestamps give the offset and the round trip by
// RFC 5905, and both halves cross the wire with absence kept absent.
func TestTimeExchange(t *testing.T) {
	hub := time.Date(2026, 6, 1, 12, 0, 0, 0, time.UTC)
	skew := 2 * time.Second // the spoke's clock runs 2 s ahead of the hub's
	t2 := hub.Add(4 * time.Millisecond)
	t3 := t2.Add(250 * time.Millisecond) // the hub's own time on the request drops out
	ex := models.TimeExchange{T1: hub.Add(skew), T2: t2, T3: t3, T4: t3.Add(4 * time.Millisecond).Add(skew)}
	if got := ex.OffsetSeconds(); got < -2.000001 || got > -1.999999 {
		t.Errorf("offset (hub minus spoke): got %v, want -2", got)
	}
	if got := ex.RoundTripSeconds(); got < 0.007999 || got > 0.008001 {
		t.Errorf("round trip: got %v, want 0.008", got)
	}

	offset, trip := ex.OffsetSeconds(), ex.RoundTripSeconds()
	spoke := &models.SpokeTime{TransmitTime: hub, OffsetSeconds: &offset, RoundTripSeconds: &trip, MeasuredAt: &t3}
	back := models.SpokeTimeFromProto(models.SpokeTimeToProto(spoke))
	if back == nil || !back.TransmitTime.Equal(hub) || *back.OffsetSeconds != offset ||
		*back.RoundTripSeconds != trip || !back.MeasuredAt.Equal(t3) {
		t.Errorf("SpokeTime round trip: got %+v", back)
	}
	first := models.SpokeTimeFromProto(models.SpokeTimeToProto(&models.SpokeTime{TransmitTime: hub}))
	if first == nil || first.OffsetSeconds != nil || first.RoundTripSeconds != nil || first.MeasuredAt != nil {
		t.Errorf("a first request carries T1 only: got %+v", first)
	}
	if models.SpokeTimeFromProto(nil) != nil || models.SpokeTimeToProto(nil) != nil {
		t.Error("no spoke time must stay nil")
	}

	health := &models.AdapterHealth{
		AdapterID: "forge-mes",
		State:     models.AdapterStateHealthy,
		HubTime:   &models.HubTime{ReceiveTime: t2, TransmitTime: t3},
	}
	h := models.AdapterHealthFromProto(models.AdapterHealthToProto(health))
	if h.HubTime == nil || !h.HubTime.ReceiveTime.Equal(t2) || !h.HubTime.TransmitTime.Equal(t3) {
		t.Errorf("AdapterHealth.hub_time: got %+v", h.HubTime)
	}
	health.HubTime = nil
	if models.AdapterHealthFromProto(models.AdapterHealthToProto(health)).HubTime != nil {
		t.Error("a health without hub_time must keep it absent")
	}
}
