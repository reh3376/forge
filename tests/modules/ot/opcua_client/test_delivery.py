"""The subscription handler and the delivery it feeds, by example (FB-329).

The exhaustive check of the promise is ``test_delivery_exhaustive.py``; the real server is
``test_integration.py``. These pin the single facts the two do not: what is counted when a
value cannot be read, the server's overflow mark, the limit, and what health shows.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from forge_ot.opcua_client.client import OpcUaClient, _ForgeSubHandler
from forge_ot.opcua_client.delivery import DELIVERY_LIMIT, Delivery, DeliveryStats
from forge_ot.opcua_client.types import DataValue, QualityCode

GOOD = 0x00000000
GOOD_WITH_OVERFLOW = 0x00000480  # the info type DataValue with the overflow bit
A_NODE = SimpleNamespace(nodeid=SimpleNamespace(to_string=lambda: "ns=2;s=Unit1.State"))


def handed(value: object, status: int = GOOD) -> DataValue:
    return DataValue(value=value, quality=QualityCode.GOOD, status_code=status)


async def turns() -> None:
    for _ in range(8):
        await asyncio.sleep(0)


@pytest.mark.asyncio
async def test_the_handler_gives_an_async_callback_its_values_in_order() -> None:
    got: list[object] = []

    async def callback(node_id: str, value: DataValue) -> None:
        await asyncio.sleep(0)  # a callback that waits must not be overtaken
        got.append((node_id, value.value))

    stats = DeliveryStats()
    delivery = Delivery(callback, stats)
    task = asyncio.create_task(delivery.run())
    handler = _ForgeSubHandler(delivery, SimpleNamespace(_last_data_received=None))
    for n in (1, 2, 3):
        handler.datachange_notification(A_NODE, n, SimpleNamespace())  # as asyncua calls it
    await turns()
    assert got == [("ns=2;s=Unit1.State", 1), ("ns=2;s=Unit1.State", 2), ("ns=2;s=Unit1.State", 3)]
    assert (stats.handed, stats.delivered, stats.dropped) == (3, 3, 0)
    delivery.end()
    await task


@pytest.mark.asyncio
async def test_a_plain_function_is_a_callback_too() -> None:
    got: list[object] = []
    delivery = Delivery(lambda node_id, value: got.append(value.value), DeliveryStats())
    task = asyncio.create_task(delivery.run())
    delivery.hand("n", handed(7))
    await turns()
    assert got == [7]
    delivery.end()
    await task


@pytest.mark.asyncio
async def test_a_value_that_cannot_be_read_is_counted_with_its_cause() -> None:
    stats = DeliveryStats()
    handler = _ForgeSubHandler(Delivery(lambda n, v: None, stats), SimpleNamespace())
    unreadable = SimpleNamespace(nodeid=SimpleNamespace(to_string=lambda: 1 / 0))
    handler.datachange_notification(unreadable, 1, SimpleNamespace())
    assert (stats.unreadable, stats.handed) == (1, 0)
    assert stats.last_failure.startswith("unreadable value: ZeroDivisionError")
    assert stats.last_failure_at is not None and stats.last_failure_at.tzinfo is not None


def test_the_servers_overflow_mark_is_counted() -> None:
    stats = DeliveryStats()
    delivery = Delivery(lambda n, v: None, stats)
    delivery.hand("n", handed(1))
    delivery.hand("n", handed(2, GOOD_WITH_OVERFLOW))
    delivery.hand("n", handed(3, 0x00000080))  # the bit without the info type is not the mark
    assert stats.server_overflows == 1


@pytest.mark.parametrize("limit", [0, -1])
def test_a_delivery_holds_at_least_one_waiting_value(limit: int) -> None:
    with pytest.raises(ValueError, match="at least one waiting value"):
        Delivery(lambda n, v: None, DeliveryStats(), limit=limit)


def test_the_limit_a_subscription_gets_by_default() -> None:
    assert DELIVERY_LIMIT == 10_000
    delivery = Delivery(lambda n, v: None, DeliveryStats())
    for n in range(DELIVERY_LIMIT + 3):
        delivery.hand("n", handed(n))
    assert (delivery.waiting, delivery.stats.dropped_full) == (DELIVERY_LIMIT, 3)


def test_health_shows_what_happened_to_the_values() -> None:
    client = OpcUaClient(endpoint="opc.tcp://plc1.plant-a:4840", name="PLC1")
    stats = client._delivery_stats
    stats.handed, stats.delivered, stats.failed, stats.dropped_full, stats.dropped_ended = (
        9,
        4,
        1,
        2,
        1,
    )
    stats.unreadable, stats.server_overflows = 1, 3
    stats.note_failure("callback for ns=2;s=Unit1.State: RuntimeError: no")
    health = client.health
    assert (health.values_handed, health.values_delivered, health.callback_failures) == (9, 4, 1)
    assert (health.values_dropped, health.values_unreadable, health.server_overflows) == (3, 1, 3)
    assert health.last_delivery_failure == "callback for ns=2;s=Unit1.State: RuntimeError: no"
    assert health.last_delivery_failure_at is not None
