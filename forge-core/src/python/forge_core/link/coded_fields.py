"""What holds each coded field of the contract (FB-428; the design record's §3.5).

Every field of every message of ``forge.v1`` whose type is a string or an enum, and every map
field, is placed here by the rule that holds its value: held to the release's enum; held to a
list the release carries; held to the module's spec at admission; a set compiled from a signed
record (until FB-532 carries it by a release); an identifier; a time or number in text form; free
text; or not yet placed, with the backlog item that places it. A map also says what its keys are.

``forge-core/tests/link/test_coded_fields.py`` walks the generated descriptors (which equal the
newest release's proto) and fails on a field with no entry and on an entry for no field, so a
coded field cannot be added to the contract without a rule. The table is code until a module's
spec declares its own codes (FB-530); then those fields move to "held to the module's spec".
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType


class Rule(StrEnum):
    """What holds a coded field's value."""

    RELEASE_ENUM = "held to the release's enum"
    RELEASE_LIST = "held to a list the release carries"
    MODULE_SPEC = "held to the module's spec at admission"
    SIGNED_SET = "a set compiled from a signed record"
    IDENTIFIER = "an identifier"
    TEXT_NUMBER = "a time or number in text form"
    FREE_TEXT = "free text"
    NOT_PLACED = "not yet placed"


@dataclass(frozen=True)
class Placement:
    """A field's rule and where it lives: the enum, the list and member a release carries, the
    clause, or the backlog item that places it; for a map, what its keys are."""

    rule: Rule
    where: str
    keys: str | None = None


def _enum(enum: str) -> Placement:
    return Placement(Rule.RELEASE_ENUM, enum)


def _list(carried: str) -> Placement:
    return Placement(Rule.RELEASE_LIST, carried)


def _spec(where: str) -> Placement:
    return Placement(Rule.MODULE_SPEC, where)


def _signed(where: str) -> Placement:
    return Placement(Rule.SIGNED_SET, f"{where}; carried by a release with FB-532")


def _id(what: str) -> Placement:
    return Placement(Rule.IDENTIFIER, what)


def _number(what: str) -> Placement:
    return Placement(Rule.TEXT_NUMBER, what)


def _text(what: str) -> Placement:
    return Placement(Rule.FREE_TEXT, what)


def _later(item: str) -> Placement:
    return Placement(Rule.NOT_PLACED, item)


_MODULE = _id("a module's id, the one its specs name")
_SESSION = _id("a session id the hub issued at Register")
_MESSAGE = _text("a message for a person")
_TAGS = _id("tag paths of the module")
_IDENTITY = "D-18 AD-3: equal to the module's approved FACTS spec"
_TIME_GOVERNANCE = "D-9 P-7 and P-8, and equal to the approved FACTS spec (D-18 §12)"

#: Every coded field of ``forge.v1``, by its full name.
FIELDS: MappingProxyType[str, Placement] = MappingProxyType(
    {
        # adapter.proto
        "forge.v1.ConnectionParam.name": _id("a connection parameter's name"),
        "forge.v1.ConnectionParam.description": _text("what the parameter is for"),
        "forge.v1.ConnectionParam.default_value": _text("a parameter's default, as text"),
        "forge.v1.DataContract.schema_ref": _spec(_IDENTITY),
        "forge.v1.DataContract.output_format": _spec(_IDENTITY),
        "forge.v1.DataContract.context_fields": _spec(_IDENTITY),
        "forge.v1.AdapterManifest.adapter_id": _spec(_IDENTITY),
        "forge.v1.AdapterManifest.name": _text("the module's name for a person"),
        "forge.v1.AdapterManifest.version": _spec(_IDENTITY),
        "forge.v1.AdapterManifest.type": _spec(_IDENTITY),
        "forge.v1.AdapterManifest.protocol": _spec(_IDENTITY),
        "forge.v1.AdapterManifest.tier": _enum("forge.v1.AdapterTier"),
        "forge.v1.AdapterManifest.auth_methods": _later("FB-533"),
        "forge.v1.TimeGovernance.time_source": _signed(_TIME_GOVERNANCE),
        "forge.v1.TimeGovernance.sync_protocol": _signed(_TIME_GOVERNANCE),
        "forge.v1.TimeGovernance.clock_read_method": _signed(_TIME_GOVERNANCE),
        "forge.v1.TimeGovernance.source_timestamp_origin": _signed(_TIME_GOVERNANCE),
        "forge.v1.TimeGovernance.tolerance_class": _signed(_TIME_GOVERNANCE),
        "forge.v1.ConnectionTimeGovernance.name": _id("a connection's name in the module"),
        "forge.v1.ConnectionTimeGovernance.clock_read_method": _signed(_TIME_GOVERNANCE),
        "forge.v1.ConnectionTimeGovernance.source_timestamp_origin": _signed(_TIME_GOVERNANCE),
        "forge.v1.ConnectionTimeGovernance.tolerance_class": _signed(_TIME_GOVERNANCE),
        "forge.v1.AdapterHealth.adapter_id": _MODULE,
        "forge.v1.AdapterHealth.state": _enum("forge.v1.AdapterState"),
        "forge.v1.AdapterHealth.error_message": _MESSAGE,
        # adapter_service.proto
        "forge.v1.ContractRelease.name": _number("a release's number, in strict semver"),
        "forge.v1.ContractRelease.hash": _id("a release's sha256-c14n-v1 hash"),
        "forge.v1.RegisterRequest.kind": _list("participant-kinds.id"),
        "forge.v1.RegisterRequest.instance_id": _id("the module's instance (D-15 T-4)"),
        "forge.v1.RegisterRequest.facts_spec_hash": _spec(
            "D-18: equal to the approved FACTS spec's recorded hash"
        ),
        "forge.v1.RegisterRequest.module_spec_hash": _spec(
            "D-18: equal to the approved module spec's recorded hash"
        ),
        "forge.v1.RegisterResponse.message": _MESSAGE,
        "forge.v1.RegisterResponse.session_id": _SESSION,
        "forge.v1.RegisterResponse.cause": _list("admission-refusals.id"),
        "forge.v1.RegisterResponse.reaction": _list("admission-refusals.reaction"),
        "forge.v1.ConfigureRequest.adapter_id": _MODULE,
        "forge.v1.ConfigureRequest.session_id": _SESSION,
        "forge.v1.ConfigureRequest.params": Placement(
            Rule.FREE_TEXT,
            "a parameter's value, as text",
            keys=(
                "parameter names: the module's connection parameters and the link's own "
                "(grpc_callback_url, grpc_callback_token)"
            ),
        ),
        "forge.v1.ConfigureResponse.message": _MESSAGE,
        "forge.v1.StartRequest.adapter_id": _MODULE,
        "forge.v1.StartRequest.session_id": _SESSION,
        "forge.v1.StartResponse.message": _MESSAGE,
        "forge.v1.StopRequest.adapter_id": _MODULE,
        "forge.v1.StopRequest.session_id": _SESSION,
        "forge.v1.StopResponse.message": _MESSAGE,
        "forge.v1.HealthRequest.adapter_id": _MODULE,
        "forge.v1.HealthRequest.session_id": _SESSION,
        "forge.v1.CollectRequest.adapter_id": _MODULE,
        "forge.v1.CollectRequest.session_id": _SESSION,
        "forge.v1.SubscribeRequest.adapter_id": _MODULE,
        "forge.v1.SubscribeRequest.session_id": _SESSION,
        "forge.v1.SubscribeRequest.tags": _TAGS,
        "forge.v1.UnsubscribeRequest.adapter_id": _MODULE,
        "forge.v1.UnsubscribeRequest.session_id": _SESSION,
        "forge.v1.UnsubscribeRequest.subscription_id": _id("a subscription the module named"),
        "forge.v1.UnsubscribeResponse.message": _MESSAGE,
        "forge.v1.IngestResponse.message": _MESSAGE,
        "forge.v1.WriteRequest.adapter_id": _MODULE,
        "forge.v1.WriteRequest.session_id": _SESSION,
        "forge.v1.WriteRequest.tag_path": _id("the tag written"),
        "forge.v1.WriteRequest.string_value": _text("the value written, when it is text"),
        "forge.v1.WriteRequest.json_value": _text("the value written, as JSON"),
        "forge.v1.WriteResponse.message": _MESSAGE,
        "forge.v1.BackfillRequest.adapter_id": _MODULE,
        "forge.v1.BackfillRequest.session_id": _SESSION,
        "forge.v1.BackfillRequest.tags": _TAGS,
        "forge.v1.DiscoverRequest.adapter_id": _MODULE,
        "forge.v1.DiscoverRequest.session_id": _SESSION,
        "forge.v1.TagDescriptor.tag_path": _id("a tag the module exposes"),
        "forge.v1.TagDescriptor.data_type": _later("FB-531"),
        "forge.v1.TagDescriptor.description": _text("what the tag is"),
        "forge.v1.TagDescriptor.engineering_units": _text("the tag's units"),
        # contextual_record.proto
        "forge.v1.RecordSource.adapter_id": _id("the session's module (D-18: it names it)"),
        "forge.v1.RecordSource.system": _text("the source system's name"),
        "forge.v1.RecordSource.tag_path": _id("the tag the value was read from"),
        "forge.v1.RecordSource.connection_id": _id("the module's connection"),
        "forge.v1.RecordTimestamp.source_clock": _signed("D-9 P-3: the form of a source clock"),
        "forge.v1.TimeQuality.accuracy_class": _signed(
            "D-9 P-3: T0 to T5, or unspecified when not stated"
        ),
        "forge.v1.TimeQuality.doubt": _list("time-doubts.id"),
        "forge.v1.RecordValue.string_value": _text("the value, when it is text"),
        "forge.v1.RecordValue.json_value": _text("the value, as JSON"),
        "forge.v1.RecordValue.engineering_units": _text("the value's units"),
        "forge.v1.RecordValue.quality": _enum("forge.v1.QualityCode"),
        "forge.v1.RecordValue.data_type": _later("FB-531"),
        "forge.v1.RecordContext.equipment_id": _id("a machine of the site"),
        "forge.v1.RecordContext.area": _id("an area of the site"),
        "forge.v1.RecordContext.site": _id("the site"),
        "forge.v1.RecordContext.batch_id": _id("a batch"),
        "forge.v1.RecordContext.lot_id": _id("a lot"),
        "forge.v1.RecordContext.recipe_id": _id("a recipe"),
        "forge.v1.RecordContext.operating_mode": _later("FB-530"),
        "forge.v1.RecordContext.shift_id": _id("a shift of the site's calendar"),
        "forge.v1.RecordContext.operator_id": _id("an operator"),
        "forge.v1.RecordContext.event_type": _later("FB-530"),
        "forge.v1.RecordContext.work_order_id": _id("a work order"),
        "forge.v1.RecordContext.extra": Placement(
            Rule.FREE_TEXT,
            "what a module adds, as text or JSON",
            keys=(
                "names a module chooses; a key that names a field (event_type, shift_id, "
                "work_order_id, event_timestamp) is lifted into that field and read by its rule "
                "(FB-530)"
            ),
        ),
        "forge.v1.RecordLineage.schema_ref": _spec(
            "D-18 AD-3: the schema reference the session's manifest declared"
        ),
        "forge.v1.RecordLineage.adapter_id": _id("the session's module (D-18: it names it)"),
        "forge.v1.RecordLineage.adapter_version": _number("the module's version"),
        "forge.v1.RecordLineage.transformation_chain": _text("the steps the value went through"),
        "forge.v1.ContextualRecord.record_id": _id("a record's id, a UUID (D-15 T-5)"),
    }
)
