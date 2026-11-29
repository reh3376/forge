"""Delivery of subscribed values to a callback, in the order they arrived (FB-329).

asyncua hands each change to its handler in a task of its own, so a callback that awaits can
be overtaken by the next change of the same tag, and a callback that is a coroutine function
is never run at all when it is only called. A ``Delivery`` takes every value the handler is
handed onto one bounded queue, and one task gives them to the callback oldest first, one at a
time, awaiting a callback that returns something to await.

The promise: a value handed to a delivery is never lost in silence. It reaches the callback
once, in the order it arrived, or it is counted as dropped with the reason. The check of
that promise is ``.claude/skills/verify-ot-subscription-delivery``.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from forge_ot.opcua_client.types import DataValue

logger = logging.getLogger(__name__)

SubscriptionCallback = Callable[[str, DataValue], Awaitable[None] | None]
"""Callback signature: (node_id_string, data_value).

A plain function or a coroutine function. A delivery calls it for one value at a time, in
the order the values arrived, and awaits what it returns when that can be awaited. One that
raises is counted and shown on health; the next value is still delivered.
"""

#: How many values may wait for a callback, per subscription, before the oldest is dropped.
DELIVERY_LIMIT = 10_000

#: OPC UA part 4, StatusCode: the info type "DataValue" (bit 10) with its overflow bit (bit 7).
#: The server sets it on the value that followed a loss from its own queue for the item.
_OVERFLOW = 0x0480


@dataclass
class DeliveryStats:
    """What happened to the values of a client's subscriptions, over the client's life."""

    handed: int = 0  #: values the library handed over and that could be read
    delivered: int = 0  #: the callback took the value and ended without an error
    failed: int = 0  #: the callback raised
    dropped_full: int = 0  #: the oldest waiting value, dropped because the queue was full
    dropped_ended: int = 0  #: waiting, in the callback or arriving when the subscription ended
    unreadable: int = 0  #: what the library handed over could not be read as a value
    server_overflows: int = 0  #: values the server marked as following a loss from its queue
    last_failure: str = ""
    last_failure_at: datetime | None = None

    @property
    def dropped(self) -> int:
        return self.dropped_full + self.dropped_ended

    def note_failure(self, cause: str) -> None:
        self.last_failure = cause
        self.last_failure_at = datetime.now(UTC)


class Delivery:
    """One subscription's values on their way to its callback."""

    def __init__(
        self, callback: SubscriptionCallback, stats: DeliveryStats, *, limit: int = DELIVERY_LIMIT
    ) -> None:
        if limit < 1:
            raise ValueError(f"limit={limit!r}: a delivery holds at least one waiting value")
        self._callback = callback
        self.stats = stats
        self._limit = limit
        self._waiting: deque[tuple[str, DataValue]] = deque()
        self._wake = asyncio.Event()
        self._ended = False

    @property
    def waiting(self) -> int:
        return len(self._waiting)

    def hand(self, node_id: str, value: DataValue) -> None:
        """Take a value from the library. It never waits and never raises."""
        self.stats.handed += 1
        if value.status_code & _OVERFLOW == _OVERFLOW:
            self.stats.server_overflows += 1
        if self._ended:
            self.stats.dropped_ended += 1
            return
        if len(self._waiting) >= self._limit:
            self._drop_for_room()
        self._waiting.append((node_id, value))
        self._wake.set()

    def _drop_for_room(self) -> None:
        """The queue is full: the oldest waiting value goes, so the newest state is kept."""
        self._waiting.popleft()
        self.stats.dropped_full += 1

    def _next(self) -> tuple[str, DataValue]:
        return self._waiting.popleft()

    async def run(self) -> None:
        """Give each waiting value to the callback, oldest first, one at a time."""
        while not self._ended:
            while self._waiting and not self._ended:
                node_id, value = self._next()
                await self._give(node_id, value)
            if self._ended:
                return
            self._wake.clear()
            await self._wake.wait()

    async def _give(self, node_id: str, value: DataValue) -> None:
        try:
            result = self._callback(node_id, value)
            if inspect.isawaitable(result):
                await result
        except asyncio.CancelledError:
            # The subscription ended while the callback held this value.
            self.stats.dropped_ended += 1
            raise
        except Exception as exc:
            self.stats.failed += 1
            self.stats.note_failure(f"callback for {node_id}: {type(exc).__name__}: {exc}")
            logger.exception("Subscription callback failed for node %s", node_id)
        else:
            self.stats.delivered += 1

    def end(self) -> None:
        """The subscription is over: whatever still waits is counted as dropped."""
        if self._ended:
            return
        self._ended = True
        self.stats.dropped_ended += len(self._waiting)
        self._waiting.clear()
        self._wake.set()
