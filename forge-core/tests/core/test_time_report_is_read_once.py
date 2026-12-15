"""A module's reported clock reading is read once, where it enters (FB-517).

The hub's gate on a module's clock asks whether the offset the module reports is larger than its
class allows. For a value that is not a number that comparison is false, so until FB-517 such a
probe counted as good, and three of them cleared a refusal (found by the gate-2 review of FB-460;
the value survives the wire as a proto double). The one-clock record already says what a reading
the hub cannot read is: a request either carries the module's last measurement or it does not
(P-9), and three without one refuse the module as ``CLOCK_UNREADABLE`` (P-5).

So at each of the three places a report enters (the proto message of Register and Health, its
dict form on the in-process channel, the Ingest headers) one rule holds: a measurement is the
offset, the round trip and its time together, both numbers finite, or the request carries none,
and says which part was not taken. The type itself refuses a number that is not finite, so no
path can hand one to the gate or to the offset series. Every case of a stated set, not a sample.
"""

from __future__ import annotations

import itertools
import math
import sys
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from forge_core.clock import CLOCK_OK, CLOCK_UNREADABLE, SpokeClockGates
from forge_core.link import proto_bridge, serialization
from forge_core.models.adapter import LARGEST_TIME_DIFFERENCE_SECONDS, SpokeTime
from forge_core.proto_gen.forge.v1 import adapter_pb2 as adapter_msg

T1 = datetime(2026, 12, 15, 8, 0, 0, tzinfo=UTC)
T4 = datetime(2026, 12, 15, 7, 59, 59, tzinfo=UTC)
GOOD_OFFSET, GOOD_ROUND_TRIP = 0.002, 0.004
NOT_FINITE = (math.nan, math.inf, -math.inf)
#: Finite, and larger than any two times can differ by: the largest float, its negative, and
#: one second past the largest difference (which itself is still taken).
TOO_LARGE = (sys.float_info.max, -sys.float_info.max, LARGEST_TIME_DIFFERENCE_SECONDS + 1.0)
NOT_TAKEN = (*NOT_FINITE, *TOO_LARGE)
#: Each number of a report: one the hub takes, one of the six it does not, or not reported.
NUMBERS = (GOOD_OFFSET, *NOT_TAKEN, None)


def by_proto(offset: float | None, round_trip: float | None) -> SpokeTime | None:
    """The report as the gRPC door reads it: a proto message that crossed the wire."""
    msg = adapter_msg.SpokeTime()
    msg.transmit_time.FromDatetime(T1)
    if offset is not None:
        msg.offset_seconds = offset
    if round_trip is not None:
        msg.round_trip_seconds = round_trip
    msg.measured_at.FromDatetime(T4)
    crossed = adapter_msg.SpokeTime.FromString(msg.SerializeToString())
    return proto_bridge.proto_to_spoke_time(crossed)


def by_dict(offset: object, round_trip: object) -> SpokeTime | None:
    """The report as the in-process channel hands it over: a proto-shaped dict."""
    report: dict[str, object] = {
        "transmit_time": serialization._datetime_to_proto(T1),
        "measured_at": serialization._datetime_to_proto(T4),
    }
    if offset is not None:
        report["offset_seconds"] = offset
    if round_trip is not None:
        report["round_trip_seconds"] = round_trip
    return serialization.proto_to_spoke_time(report)


def by_headers(offset: float | None, round_trip: float | None) -> SpokeTime | None:
    """The report as the Ingest door reads it: text headers."""
    headers = {
        serialization.SPOKE_TRANSMIT_TIME_HEADER: T1.isoformat(),
        serialization.SPOKE_MEASURED_AT_HEADER: T4.isoformat(),
    }
    if offset is not None:
        headers[serialization.SPOKE_OFFSET_HEADER] = repr(offset)
    if round_trip is not None:
        headers[serialization.SPOKE_ROUND_TRIP_HEADER] = repr(round_trip)
    return serialization.headers_to_spoke_time(headers)


DOORS = {"the proto message": by_proto, "the dict form": by_dict, "the Ingest headers": by_headers}


@pytest.mark.parametrize("door", DOORS)
def test_a_report_is_a_whole_finite_measurement_or_none_at_every_door(door: str) -> None:
    """Every pair of the eight values, at each door: 64 cases a door, one of them a measurement."""
    taken = 0
    for offset, round_trip in itertools.product(NUMBERS, repeat=2):
        report = DOORS[door](offset, round_trip)
        case = f"{door}: offset {offset!r}, round trip {round_trip!r}"
        assert report is not None and report.transmit_time == T1, case
        whole = offset == GOOD_OFFSET and round_trip == GOOD_OFFSET
        if whole:
            taken += 1
            assert (report.offset_seconds, report.round_trip_seconds) == (offset, round_trip), case
            assert report.measured_at == T4 and report.not_taken is None, case
            continue
        # no part of a measurement that is not whole is kept: not a number alone, not its time
        assert report.offset_seconds is None and report.round_trip_seconds is None, case
        assert report.measured_at is None, case
        if offset is None and round_trip is None:
            assert report.not_taken is None, case  # none was reported: nothing was not taken
            continue
        assert report.not_taken, case  # and the report says which part was not taken
        for name, value in (("offset_seconds", offset), ("round_trip_seconds", round_trip)):
            if value is None:
                assert f"{name} was not reported" in report.not_taken, case
            elif not math.isfinite(value):
                assert f"{name} is not a finite number" in report.not_taken, case
            elif value in TOO_LARGE:
                said = f"{name} is larger than any difference between two times"
                assert said in report.not_taken, case
            else:
                assert name not in report.not_taken, case  # the good half is not blamed
    assert taken == 1


@pytest.mark.parametrize("value", ["NaN", "0.002", True, [0.002], {"seconds": 1}, 10**400])
def test_the_dict_form_takes_a_number_only(value: object) -> None:
    """The value checked is the value acted on: a word, a boolean or a list is not coerced into
    a number of seconds (``bool`` is an ``int`` to Python, and "0.002" would parse), and an
    integer no float can hold is not a finite number of seconds either."""
    for report in (by_dict(value, GOOD_ROUND_TRIP), by_dict(GOOD_OFFSET, value)):
        assert report is not None
        assert report.offset_seconds is None and report.round_trip_seconds is None
        assert report.measured_at is None
        assert "is not a finite number" in (report.not_taken or "")


def test_the_largest_difference_two_times_can_have_is_still_a_measurement() -> None:
    """The bound is the range of the times themselves (about ten thousand years), so no honest
    reading is near it; at the bound a report is taken, one second past it is not."""
    for door, read in DOORS.items():
        for sign in (1.0, -1.0):
            edge = sign * LARGEST_TIME_DIFFERENCE_SECONDS
            report = read(edge, GOOD_ROUND_TRIP)
            assert report is not None and report.offset_seconds == edge, door
            assert report.not_taken is None, door


@pytest.mark.parametrize("field", ["offset_seconds", "round_trip_seconds"])
@pytest.mark.parametrize("value", NOT_TAKEN)
def test_the_type_refuses_a_number_that_is_not_finite(field: str, value: float) -> None:
    """No path can hold one, whatever builds the report; nor one too large to be a difference
    between two times."""
    numbers = {"offset_seconds": GOOD_OFFSET, "round_trip_seconds": GOOD_ROUND_TRIP, field: value}
    with pytest.raises(ValidationError):
        SpokeTime(transmit_time=T1, measured_at=T4, **numbers)


def test_what_a_module_sends_is_unchanged() -> None:
    """The module's own report, built from an exchange it completed, goes out as it was: the
    reason a report was not taken is the hub's note and never crosses the wire."""
    sent = SpokeTime(
        transmit_time=T1,
        offset_seconds=GOOD_OFFSET,
        round_trip_seconds=GOOD_ROUND_TRIP,
        measured_at=T4,
    )
    assert sent.not_taken is None
    msg = proto_bridge.spoke_time_to_proto(sent)
    assert [field.name for field, _ in msg.ListFields()] == [
        "transmit_time",
        "offset_seconds",
        "round_trip_seconds",
        "measured_at",
    ]
    assert set(serialization.spoke_time_to_proto(sent)) == {
        "transmit_time",
        "offset_seconds",
        "round_trip_seconds",
        "measured_at",
    }
    assert proto_bridge.proto_to_spoke_time(msg) == sent
    assert serialization.proto_to_spoke_time(serialization.spoke_time_to_proto(sent)) == sent
    headers = dict(serialization.spoke_time_to_headers(sent))
    assert serialization.headers_to_spoke_time(headers) == sent


def test_what_was_made_a_float_is_what_is_judged() -> None:
    """A number whose own conversion gives something else is judged by what it gives (found by
    the gate-2 review: a float subclass whose ``__float__`` is not a number passed the check
    and was then refused by the type with an error, not read as no measurement)."""

    class Odd(float):
        def __float__(self) -> float:
            return math.nan

    report = by_dict(Odd(0.002), GOOD_ROUND_TRIP)
    assert report is not None and report.offset_seconds is None
    assert report.not_taken == "offset_seconds is not a finite number"


@pytest.mark.parametrize("door", DOORS)
@pytest.mark.parametrize("value", NOT_TAKEN)
def test_three_reports_that_are_not_a_number_never_clear_a_refusal(door: str, value: float) -> None:
    """The fault as it was found: a refused module sends an offset that is not a number three
    times. Each is a request with no measurement, so the refusal stands; and for a trusted
    module three of them are a clock that cannot be read, with a cause that says what came."""
    for start in ("refused", "trusted"):
        gates = SpokeClockGates()
        gates.declare("forge-mes", "it-lan")
        at = [T1]

        def probe(offset: float | None, round_trip: float | None, gates=gates, at=at) -> None:
            at[0] = at[0].replace(second=at[0].second + 2)
            report = DOORS[door](offset, round_trip)
            assert report is not None
            gates.probe(
                "forge-mes",
                at[0],
                offset_seconds=report.offset_seconds,
                round_trip_seconds=report.round_trip_seconds,
                measured_at=at[0] if report.offset_seconds is not None else None,
                not_taken=report.not_taken,
            )

        if start == "refused":
            for _ in range(3):
                probe(0.25, GOOD_ROUND_TRIP)  # a quarter of a second off in a class of 10 ms
            assert gates.refusal("forge-mes") is not None
        for _ in range(3):
            probe(value, GOOD_ROUND_TRIP)
        refusal = gates.refusal("forge-mes")
        assert refusal is not None, f"{door}, {value!r}, a {start} module: the gate is open"
        assert gates.state("forge-mes") != CLOCK_OK
        assert gates.state("forge-mes") == CLOCK_UNREADABLE  # three probes with none read
        why = "is not a finite number" if value in NOT_FINITE else "is larger than any difference"
        assert f"offset_seconds {why}" in str(refusal)
        # three real readings bring it back, as they bring back any refused clock
        for _ in range(3):
            probe(GOOD_OFFSET, GOOD_ROUND_TRIP)
        assert gates.refusal("forge-mes") is None
