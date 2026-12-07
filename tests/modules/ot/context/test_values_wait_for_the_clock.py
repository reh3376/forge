"""A controller's values wait for the next reading of its clock, then are judged (FB-389).

``docs/decisions/ordering-events-across-clocks.md`` §5: a value a controller's clock stamped
is held until the first reading of that clock taken after it arrived, then judged between
two readings and built into a record in Forge's time. Nothing waits for ever and nothing is
dropped (O-6): a full waiting room, a clock that becomes unreadable and a collect before
the next reading each release what waits, judged by what is known and marked. The adapter,
its connection manager and the judge are the real ones; readings are handed to the judge as
the manager hands them, and the release is called as the manager's reading listener calls it.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from forge_core.clock import TimeDoubt
from forge_core.clock_judgement import Condition, Reading
from forge_ot import adapter as adapter_module
from forge_ot.adapter import OTModuleAdapter
from forge_ot.control import ControlDependencies
from forge_ot.tag_engine.models import StandardTag
from forge_ot.tag_engine.registry import TagRegistry

PV = "WH/WHK01/Cooker01/TIT_2010/PV"
T = datetime(2026, 6, 1, 8, tzinfo=UTC)
AHEAD = timedelta(seconds=300)  # the controller's clock is five minutes ahead of Forge's


def at(seconds: float) -> datetime:
    return T + timedelta(seconds=seconds)


async def configured(origin: str = "device") -> tuple[OTModuleAdapter, TagRegistry, list]:
    registry = TagRegistry()
    await registry.register(StandardTag(path=PV, opcua_node_id="ns=2;s=x", connection_name="WHK01"))
    adapter = OTModuleAdapter(
        registry=registry,
        control=ControlDependencies(
            write_dispatcher=AsyncMock(),
            plc_client_factory=lambda spec: SimpleNamespace(name=spec.name),
        ),
    )
    connection = {"name": "WHK01", "endpoint": "opc.tcp://10.0.0.1:4840"}
    params = {}
    if origin == "forge":  # a spec declares device or server; Forge's own stamp is a parameter
        params["source_timestamp_origin"] = {"WHK01": "forge"}
    else:
        connection["source_timestamp_origin"] = origin
    await adapter.configure(
        {
            "control_config": {
                "site": "site01",
                "mqtt": {"mode": "none"},
                "connections": [connection],
                "connection_poll_seconds": 0,
            },
            **params,
        }
    )
    sent: list = []
    adapter.send_records_to(sent.append)
    return adapter, registry, sent


def read_clock(adapter: OTModuleAdapter, seconds: float, *, ahead: timedelta = AHEAD) -> None:
    """A reading of the controller's clock at Forge's ``seconds``, with no round trip."""
    judge = adapter.control_runtime.connections.judge("WHK01")
    judge.observe(Reading(at(seconds), at(seconds) + ahead, at(seconds)))


async def arrives(
    adapter: OTModuleAdapter,
    registry: TagRegistry,
    value: float,
    *,
    made: float,
    received: float,
    server: datetime | None = None,
) -> None:
    """A value the controller made at Forge's ``made`` arrives at ``received``."""
    stamp = at(made) + AHEAD
    await registry.update_value(
        PV,
        value,
        timestamp=at(received),
        source_timestamp=stamp,
        server_timestamp=server or stamp,
    )
    await adapter._on_tag_change(PV)


async def test_a_value_waits_for_the_next_reading_and_is_stored_in_forges_time() -> None:
    adapter, registry, sent = await configured()
    read_clock(adapter, 0)
    await arrives(adapter, registry, 1.0, made=0.4, received=0.5)
    assert sent == []  # no reading after it yet: it waits (L-3)
    read_clock(adapter, 1)
    await adapter._release("WHK01")
    (record,) = sent
    stamp = record.timestamp
    assert stamp.source_time == at(0.4)  # the stamp less the clock's five minutes
    assert stamp.source_time_as_sent == at(0.4) + AHEAD
    assert stamp.source_offset_seconds == pytest.approx(300.0)
    assert stamp.source_clock == "device:WHK01"
    assert stamp.time_quality.synchronized is True
    assert stamp.time_quality.accuracy_class == "T0"
    assert stamp.server_time == at(0.4)  # the same clock stamps both: corrected alike


async def test_values_leave_in_the_order_they_arrived_and_wait_for_their_own_reading() -> None:
    adapter, registry, sent = await configured()
    read_clock(adapter, 0)
    await arrives(adapter, registry, 1.0, made=0.2, received=0.3)
    read_clock(adapter, 1)
    await arrives(adapter, registry, 2.0, made=1.2, received=1.3)
    await adapter._release("WHK01")
    assert [r.value.raw for r in sent] == [1.0]  # the second has no reading after it
    read_clock(adapter, 2)
    await adapter._release("WHK01")
    assert [r.value.raw for r in sent] == [1.0, 2.0]
    assert sent[0].timestamp.source_time < sent[1].timestamp.source_time


async def test_a_full_waiting_room_releases_its_oldest_early_marked(monkeypatch) -> None:
    """Never dropped (O-6): the oldest goes now, judged by what is known, and marked."""
    monkeypatch.setattr(adapter_module, "WAITING_LIMIT", 2)
    adapter, registry, sent = await configured()
    read_clock(adapter, 0)
    for n in range(3):
        await arrives(adapter, registry, float(n), made=0.1 * (n + 1), received=0.1 * (n + 1))
    (early,) = sent
    assert early.value.raw == 0.0
    assert early.timestamp.time_quality.synchronized is False
    assert early.timestamp.time_quality.doubt is TimeDoubt.ROOM_FULL  # the module's (FB-420)
    assert adapter.released_early == {adapter_module.RELEASED_ROOM_FULL: 1}
    read_clock(adapter, 1)
    await adapter._release("WHK01")
    assert [r.value.raw for r in sent] == [0.0, 1.0, 2.0]
    assert all(r.timestamp.time_quality.synchronized for r in sent[1:])
    assert all(r.timestamp.time_quality.doubt is None for r in sent[1:])


async def test_a_clock_that_becomes_unreadable_releases_what_waited_marked() -> None:
    adapter, registry, sent = await configured()
    read_clock(adapter, 0)
    await arrives(adapter, registry, 1.0, made=0.4, received=0.5)
    await adapter._on_clock_state("WHK01", Condition.STEADY, Condition.UNREADABLE, "no time")
    (record,) = sent
    quality = record.timestamp.time_quality
    assert (quality.synchronized, quality.clock_failure) == (False, True)
    assert quality.doubt is TimeDoubt.CLOCK_UNREADABLE  # the device's (FB-420)
    assert record.timestamp.source_time == at(0.4)  # the last known offset, widened
    assert record.timestamp.source_uncertainty_seconds > 0
    assert adapter.released_early == {"the clock could not be read after this value": 1}
    # and the connection delivers nothing more while it cannot be read (L-3)
    assert [r async for r in adapter.collect()] == []


async def test_a_module_that_stops_lets_what_waits_go_marked() -> None:
    """Found reviewing FB-389 part 2: values waiting for the next reading when the module
    stopped were never delivered. They go before the link closes, marked (O-6)."""
    adapter, registry, sent = await configured()
    read_clock(adapter, 0)
    await arrives(adapter, registry, 1.0, made=0.4, received=0.5)
    await adapter.stop()
    (record,) = sent
    assert record.timestamp.source_time == at(0.4)
    assert record.timestamp.time_quality.synchronized is False
    assert record.timestamp.time_quality.doubt is TimeDoubt.MODULE_STOPPED
    assert adapter.released_early == {adapter_module.RELEASED_AT_STOP: 1}


async def test_a_collect_before_the_next_reading_is_judged_by_what_is_known() -> None:
    adapter, registry, _ = await configured()
    read_clock(adapter, 0)
    await arrives(adapter, registry, 1.0, made=0.4, received=0.5)
    (record,) = [r async for r in adapter.collect()]
    assert record.timestamp.source_time == at(0.4)
    assert record.timestamp.time_quality.synchronized is False


async def test_a_value_from_a_clock_never_read_is_not_delivered() -> None:
    """L-3: nothing is known to judge it by. It waits; nothing is invented."""
    adapter, registry, sent = await configured()
    await arrives(adapter, registry, 1.0, made=0.4, received=0.5)
    await adapter._release("WHK01")
    assert sent == [] and [r async for r in adapter.collect()] == []


async def test_a_device_whose_server_stamp_is_another_clocks_is_not_reliable() -> None:
    """Found by review (FB-414): a value declared stamped by the controller, behind a server
    that stamps with its own clock, was corrected by the server's clock. Both stamps of one
    clock lie within the server's scan of each other; these lie five minutes apart."""
    adapter, registry, sent = await configured()
    read_clock(adapter, 0)
    await arrives(adapter, registry, 1.0, made=0.4, received=0.5, server=at(0.45))
    read_clock(adapter, 1)
    await adapter._release("WHK01")
    (record,) = sent
    assert record.timestamp.time_quality.synchronized is False


async def test_a_value_forge_stamps_itself_never_waits() -> None:
    adapter, registry, sent = await configured(origin="forge")
    await registry.update_value(PV, 1.0, timestamp=at(0.5))
    await adapter._on_tag_change(PV)
    assert [r.value.raw for r in sent] == [1.0]


async def test_a_live_value_says_what_its_time_is_worth() -> None:
    """FB-413: the i3X routes served a refused connection's values with the controller's
    stamps as sent. A live value is said in Forge's time, as a record of it would be."""
    adapter, registry, _ = await configured()
    tag = await registry.get_definition(PV)
    await arrives(adapter, registry, 1.0, made=0.4, received=0.5)
    never = adapter.time_of(tag, await registry.get_value(PV))
    assert never.source_time is None and never.reliable is False
    assert never.condition is Condition.UNREAD and "has not been read yet" in never.cause
    read_clock(adapter, 0)
    early = adapter.time_of(tag, await registry.get_value(PV))
    assert early.source_time == at(0.4) and early.reliable is False
    read_clock(adapter, 1)
    judged = adapter.time_of(tag, await registry.get_value(PV))
    assert judged.source_time == at(0.4) and judged.reliable is True
    assert judged.as_sent == at(0.4) + AHEAD
    assert adapter.released_early == {}  # a look releases nothing and counts nothing


async def test_a_server_that_relays_another_clocks_stamps_is_not_reliable() -> None:
    """Found by the attack on FB-389 part 2: the check of FB-414 ran only for ``device``;
    a gateway declared ``server`` that relays a PLC's stamps was stored 300 ms wrong, marked
    reliable. Every origin a controller stamps is checked."""
    adapter, registry, sent = await configured(origin="server")
    read_clock(adapter, 0)
    await arrives(
        adapter,
        registry,
        1.0,
        made=0.4,
        received=0.5,
        server=at(0.4) + AHEAD - timedelta(seconds=0.3),
    )
    read_clock(adapter, 1)
    await adapter._release("WHK01")
    (record,) = sent
    assert record.timestamp.time_quality.synchronized is False
    assert record.timestamp.time_quality.doubt is TimeDoubt.OTHER_CLOCK
    assert adapter.not_reliable == {"other-clock": 1}  # counted by the record's reason


async def test_a_collect_is_a_look_not_a_release() -> None:
    """Found by the attack on FB-389 part 2: each collect counted the value as released."""
    adapter, registry, sent = await configured()
    read_clock(adapter, 0)
    await arrives(adapter, registry, 1.0, made=0.4, received=0.5)
    for _ in range(3):
        (looked,) = [r async for r in adapter.collect()]
        assert looked.timestamp.time_quality.doubt is TimeDoubt.COLLECTED_EARLY
    assert adapter.released_early == {}
    assert adapter.not_reliable == {"collected-early": 3}
    read_clock(adapter, 1)
    await adapter._release("WHK01")
    assert len(sent) == 1 and sent[0].timestamp.time_quality.synchronized is True


async def test_a_value_released_unreadable_is_marked_whatever_its_stamps_age() -> None:
    """Found by the attack on FB-389 part 2: a stamp older than every reading lost the
    ``clock_failure`` mark, decided by searching the cause's words."""
    adapter, registry, sent = await configured()
    read_clock(adapter, 0)
    await arrives(adapter, registry, 1.0, made=-60.0, received=0.5)
    await adapter._on_clock_state("WHK01", Condition.STEADY, Condition.UNREADABLE, "no time")
    (record,) = sent
    assert record.timestamp.time_quality.clock_failure is True
    # why it was let go, not the age of its stamp: the device's clock, not a start-up value
    assert record.timestamp.time_quality.doubt is TimeDoubt.CLOCK_UNREADABLE
    assert adapter.not_reliable == {"clock-unreadable": 1}


async def test_a_live_value_carries_the_records_margin_and_the_clocks_refusal() -> None:
    """Found by the attack on FB-389 part 2: the i3X time claimed the judgement's margin
    without the sampling bound, and called a value of an unreadable clock reliable."""
    adapter, registry, sent = await configured()
    tag = await registry.get_definition(PV)
    read_clock(adapter, 0)
    await arrives(adapter, registry, 1.0, made=0.4, received=0.5)
    read_clock(adapter, 1)
    await adapter._release("WHK01")
    live = adapter.time_of(tag, await registry.get_value(PV))
    assert live.margin_seconds == pytest.approx(sent[0].timestamp.source_uncertainty_seconds)
    judge = adapter.control_runtime.connections.judge("WHK01")
    for n in range(3):
        judge.missed("no time", at(2 + n))
    gone = adapter.time_of(tag, await registry.get_value(PV))
    assert gone.condition is Condition.UNREADABLE and gone.reliable is False
    assert "brought no time" in gone.cause
