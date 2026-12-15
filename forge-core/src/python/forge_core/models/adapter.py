"""Adapter models — capability declarations and lifecycle state.

Every external system connects to Forge through an adapter.
Adapters are plugins that conform to a standard interface
governed by FACTS specs.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from forge_core.clock import ClockOffsetStats, OneClockModel
from forge_core.schema_ref import require_versioned_ref


class AdapterTier(StrEnum):
    """The system tier this adapter connects to."""

    OT = "OT"  # PLC, SCADA, HMI, DCS
    MES_MOM = "MES_MOM"  # MES, QMS, WMS, LIMS, CMMS, EBR
    ERP_BUSINESS = "ERP_BUSINESS"  # ERP, SCM, CRM, PLM, BI
    HISTORIAN = "HISTORIAN"  # OSIsoft PI, AVEVA, etc.
    DOCUMENT = "DOCUMENT"  # SharePoint, file shares, DMS


class AdapterState(StrEnum):
    """Adapter lifecycle states."""

    REGISTERED = "REGISTERED"
    CONNECTING = "CONNECTING"
    HEALTHY = "HEALTHY"
    DEGRADED = "DEGRADED"
    FAILED = "FAILED"
    STOPPED = "STOPPED"


class AdapterCapabilities(BaseModel):
    """What this adapter can do."""

    read: bool = True
    write: bool = False
    subscribe: bool = False
    backfill: bool = False
    discover: bool = False


class ConnectionParam(BaseModel):
    """A parameter required to connect to the source system."""

    name: str
    description: str | None = None
    required: bool = True
    secret: bool = False
    default: str | None = None


class DataContract(BaseModel):
    """What this adapter produces."""

    schema_ref: str = Field(
        description=(
            "Contract ref of the adapter's output, forge://schemas/<spoke>/v<version>"
            " (forge_core.schema_ref, FB-008)."
        )
    )
    output_format: str = "contextual_record"
    context_fields: list[str] = Field(default_factory=list)

    @field_validator("schema_ref")
    @classmethod
    def _schema_ref_is_versioned(cls, value: str) -> str:
        return require_versioned_ref(value, field="schema_ref")


#: One-clock record P-8: the tolerance classes a link may declare.
ToleranceClass = Literal["T0", "T1", "T2", "T3", "T4", "T5", "it-lan", "it-wan", "edge-mqtt"]
#: One-clock record P-2: how a spoke reads the clock of the source it pulls from.
ClockReadMethod = Literal[
    "opcua-response-header",
    "opcua-current-time",
    "cip-wall-clock-time",
    "s7-clock",
    "modbus-registers",
    "sparkplug-payload-timestamp",
]
SourceTimestampOrigin = Literal["device", "server", "edge", "forge"]


class ConnectionTimeGovernance(BaseModel):
    """A per-connection time-governance declaration (FACTS ``time_governance.connections[]``)."""

    name: str = Field(min_length=1)
    clock_read_method: ClockReadMethod | None = None
    clock_probe_interval_seconds: float | None = Field(default=None, ge=1)
    source_timestamp_origin: SourceTimestampOrigin | None = None
    tolerance_class: ToleranceClass | None = None


class TimeGovernance(BaseModel):
    """How a spoke is time-governed: the FACTS ``time_governance`` section (FB-090).

    One clock (``docs/decisions/one-clock-ot-source-time.md`` P-7): where the host takes
    time, what disciplines its clock, how the spoke reads its source's clock, the probe
    cadence, which clock stamps its values, the tolerance class of the link and that it
    fails closed. The hub refuses a spoke whose clock is outside its class (FB-093).
    """

    time_source: Literal["hub-ntp", "site-ptp", "gnss"]
    sync_protocol: Literal["ntp", "ptp-cip-sync", "ptp-802.1as", "profinet-ptcp", "none"]
    clock_read_method: ClockReadMethod | None = None
    clock_probe_interval_seconds: float = Field(default=30.0, ge=1)
    source_timestamp_origin: SourceTimestampOrigin
    tolerance_class: ToleranceClass
    fail_closed: Literal[True] = True
    connections: list[ConnectionTimeGovernance] = Field(default_factory=list)

    def origin_for(self, connection: str | None) -> str:
        """The declared origin for ``connection`` (its own entry, else the spoke's default)."""
        for entry in self.connections:
            if connection and entry.name == connection and entry.source_timestamp_origin:
                return entry.source_timestamp_origin
        return self.source_timestamp_origin

    def tolerance_class_for(self, connection: str | None) -> str:
        """The tolerance class ``connection`` is held to (its own entry, else the default)."""
        for entry in self.connections:
            if connection and entry.name == connection and entry.tolerance_class:
                return entry.tolerance_class
        return self.tolerance_class


#: The largest difference two times can have, in seconds (about ten thousand years): an
#: offset or a round trip is a difference between clock readings, so none is larger (FB-517).
LARGEST_TIME_DIFFERENCE_SECONDS = (
    datetime.max.replace(tzinfo=UTC) - datetime.min.replace(tzinfo=UTC)
).total_seconds()


class SpokeTime(OneClockModel):
    """What a spoke sends with a request in the time exchange (one-clock record P-9, FB-092).

    ``transmit_time`` is T1, the spoke's clock when it sent the request. The other
    fields report the spoke's last completed exchange, so the hub keeps the two-way
    series of the spoke's clock: ``offset_seconds`` is hub clock minus spoke clock,
    ``round_trip_seconds`` the round trip, ``measured_at`` its T4. Proto ``SpokeTime``.
    """

    transmit_time: datetime
    #: A measurement is the two numbers and its time together, or nothing (FB-517): the type
    #: holds no number that is not finite, none larger than two times can differ by, and no
    #: half of a measurement.
    offset_seconds: float | None = Field(
        default=None,
        allow_inf_nan=False,
        ge=-LARGEST_TIME_DIFFERENCE_SECONDS,
        le=LARGEST_TIME_DIFFERENCE_SECONDS,
    )
    round_trip_seconds: float | None = Field(
        default=None,
        allow_inf_nan=False,
        ge=-LARGEST_TIME_DIFFERENCE_SECONDS,
        le=LARGEST_TIME_DIFFERENCE_SECONDS,
    )
    measured_at: datetime | None = None
    #: Why the measurement a request reported was not taken, as the hub read it: which number
    #: was not finite or was missing. The hub's own note: it is never sent (the proto has no
    #: such field), and it is None when the measurement was taken or none was reported.
    not_taken: str | None = None

    @model_validator(mode="after")
    def _a_whole_measurement_or_none(self) -> SpokeTime:
        if (self.offset_seconds is None) != (self.round_trip_seconds is None):
            msg = "a measurement is offset_seconds and round_trip_seconds together, or neither"
            raise ValueError(msg)
        if self.offset_seconds is None and self.measured_at is not None:
            msg = "measured_at is the time of a measurement: there is none without its numbers"
            raise ValueError(msg)
        return self

    @classmethod
    def reported(
        cls,
        transmit_time: datetime,
        *,
        offset_seconds: object = None,
        round_trip_seconds: object = None,
        measured_at: datetime | None = None,
    ) -> SpokeTime:
        """A request's time report as the hub takes it: read once, where it enters (FB-517).

        One rule for every door a report comes in by (the proto message of Register and
        Health, its dict form, the Ingest headers). The measurement is taken when both numbers
        are there, finite, and no larger than two times can differ by. Otherwise the request
        carries none, which the hub's gate counts as a clock it could not read (one-clock
        record P-5, P-9), and ``not_taken`` says which number was not taken and why: a report
        the hub cannot read is never taken for a good one. A value that is not a number at all
        (a word, a boolean) is not coerced into one. Before FB-517 an offset that is not a
        number reached the gate, whose comparison with the class's tolerance is false for it,
        and counted as good; and two offsets near the largest float made the offset series'
        mean and estimate overflow.
        """
        numbers = {"offset_seconds": offset_seconds, "round_trip_seconds": round_trip_seconds}
        if all(value is None for value in numbers.values()):
            return cls(transmit_time=transmit_time)
        read = {name: _seconds(value) for name, value in numbers.items()}
        problems = [f"{name} {why}" for name, (_number, why) in read.items() if why is not None]
        if problems:
            return cls(transmit_time=transmit_time, not_taken="; ".join(problems))
        return cls(
            transmit_time=transmit_time,
            offset_seconds=read["offset_seconds"][0],
            round_trip_seconds=read["round_trip_seconds"][0],
            measured_at=measured_at,
        )


def _seconds(value: object) -> tuple[float | None, str | None]:
    """One number of a report as the hub can judge it: the plain float, or why it is not one.

    The value is made a float first and then judged, so what is checked is what is handed on.
    A boolean is no number of seconds (it is an ``int`` to Python), nor is a word that would
    parse as one, nor an integer no float can hold. A finite number larger than any two times
    can differ by is no difference between two clocks' readings.
    """
    if value is None:
        return None, "was not reported"
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None, "is not a finite number"
    try:
        number = float(value)
    except OverflowError:  # an int no float can hold
        return None, "is not a finite number"
    if not math.isfinite(number):
        return None, "is not a finite number"
    if abs(number) > LARGEST_TIME_DIFFERENCE_SECONDS:
        return None, "is larger than any difference between two times"
    return number, None


class HubTime(OneClockModel):
    """What the hub answers with: T2, when the request arrived, and T3, when it replied."""

    receive_time: datetime
    transmit_time: datetime


class AdapterManifest(BaseModel):
    """Declares an adapter's identity, capabilities, and data contract.

    The manifest is the adapter's self-description. It is loaded at
    registration time and validated against the FACTS schema. The hub
    knows nothing about adapter internals — only what the manifest declares.
    """

    adapter_id: str
    name: str
    version: str
    type: str = "INGESTION"
    protocol: str
    tier: AdapterTier
    capabilities: AdapterCapabilities = Field(default_factory=AdapterCapabilities)
    data_contract: DataContract
    health_check_interval_ms: int = 5000
    connection_params: list[ConnectionParam] = Field(default_factory=list)
    auth_methods: list[str] = Field(default_factory=lambda: ["none"])
    metadata: dict[str, Any] = Field(default_factory=dict)
    time_governance: TimeGovernance | None = Field(
        default=None,
        description=(
            "The FACTS time_governance section, carried to the hub at Register (one clock, "
            "FB-090). None only for a manifest built before FB-090; the hub refuses a "
            "registration without it (FB-093): there is no class to hold the spoke's "
            "clock to. Proto field 13."
        ),
    )


class AdapterHealth(BaseModel):
    """Current health status of an adapter instance."""

    adapter_id: str
    state: AdapterState
    last_check: datetime | None = None
    last_healthy: datetime | None = None
    error_message: str | None = None
    records_collected: int = 0
    records_failed: int = 0
    uptime_seconds: float = 0.0
    clock: dict[str, ClockOffsetStats] = Field(
        default_factory=dict,
        description=(
            "Measured clock offsets of this adapter per link (spoke, server, source) as the "
            "hub sees them (FB-089). The spoke link is two-way once the spoke reports the "
            "time exchange (FB-092). Hub-side: the statistics themselves are not on the wire."
        ),
    )
    refusals: dict[str, int] = Field(
        default_factory=dict,
        description=(
            "Values this adapter refused rather than invent something about them, by cause: "
            "source_stamp_missing (a value without a source timestamp on a connection that "
            "does not declare origin forge, FB-088), and clock_unreadable and "
            "clock_out_of_tolerance (FB-093): on a spoke's own health the connections it "
            "refused, on the hub's view of a spoke the Register and Ingest requests the hub "
            "refused. Hub-side only: on the wire, error_message names the last refusal."
        ),
    )
    hub_time: HubTime | None = Field(
        default=None,
        description=(
            "The hub's half of the time exchange (T2, T3), set on the response to Health "
            "(FB-092). Proto field 9."
        ),
    )
    last_refusal: str | None = Field(
        default=None,
        description=(
            "The last refusal, with its cause, as the adapter reported it. A refusal is never "
            "silent (owner, 2026-11-03): it is here, on error_message, on the adapter's state "
            "(DEGRADED) and on the forge.ingest.refused metric."
        ),
    )
    clock_state: str = Field(
        default="OK",
        description=(
            "The hub's gate on this spoke's own clock (FB-093, hub half): OK, "
            "CLOCK_UNREADABLE (its requests carry no time-exchange measurement) or "
            "CLOCK_OUT_OF_TOLERANCE (its measured offset is outside the class it declared). "
            "In either refused state the hub refuses its Register and its Ingest. Hub-side: "
            "on the wire the state is DEGRADED and error_message names the cause."
        ),
    )
    clock_gate: dict[str, Any] | None = Field(
        default=None,
        description=(
            "The gate behind clock_state: the cause, since when, the tolerance class and "
            "its seconds, the consecutive-probe counters, the last offset and round trip, "
            "and the requests refused by cause. None for a spoke the hub does not gate."
        ),
    )
    agreement: dict[str, str] | None = Field(
        default=None,
        description=(
            "What the hub agreed with this module's instance at Register (D-15 T-3, T-4; "
            "FB-164): the contract release both hold, by name and hash, the kind and the "
            "instance id. None while the module is not admitted in this hub's process. "
            "Hub-side: on the wire the agreement is in the Register answer."
        ),
    )
