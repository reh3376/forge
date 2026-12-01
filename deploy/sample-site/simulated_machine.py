"""The simulated machine: an OPC UA server that publishes one machine's signals (FB-372).

It publishes what the controller of one packaging machine publishes, under PackML's tag
names: the state and mode codes, the count of parts made, the count rejected, the rated
speed, and whether production is planned. Every value is the schedule's value at the time it
is stamped with (``machine_schedule.signals_at``); the server adds nothing of its own.

A test tool for the development stack and for CI. It never ships (D-24).
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import signal
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from asyncua import Server, ua

sys.path.insert(0, str(Path(__file__).resolve().parent))
import machine_schedule

if TYPE_CHECKING:
    from collections.abc import Callable

logger = logging.getLogger("forge.sample-site.machine")

NAMESPACE = "urn:forge:sample-site"
#: The index the first namespace an asyncua server registers gets. The sample site's tag
#: files name each node by it (``ns=2;s=...``), so the server refuses to start on any other.
NAMESPACE_INDEX = 2
ENDPOINT = "opc.tcp://0.0.0.0:4840/forge/sample-site"
#: The node, the signal it carries, and its OPC UA type: PackML's tag names, with the planned
#: signal beside them (PackML has none).
NODES: tuple[tuple[str, str, ua.VariantType], ...] = (
    ("Status.StateCurrent", "state", ua.VariantType.Int32),
    ("Status.UnitModeCurrent", "mode", ua.VariantType.Int32),
    ("Admin.ProdProcessedCount", "total", ua.VariantType.Int32),
    ("Admin.ProdDefectiveCount", "rejects", ua.VariantType.Int32),
    ("Admin.MachDesignSpeed", "design_speed", ua.VariantType.Float),
    ("PlannedProduction", "planned", ua.VariantType.Boolean),
)


def _now() -> datetime:
    return datetime.now(UTC)


class SimulatedMachine:
    """One machine on one OPC UA server. ``start``, then ``run`` until ``stop``."""

    def __init__(
        self,
        schedule: machine_schedule.Schedule,
        *,
        endpoint: str = ENDPOINT,
        clock: Callable[[], datetime] = _now,
        interval: float = 0.5,
    ) -> None:
        self.schedule = schedule
        self.endpoint = endpoint
        self._clock = clock
        self._interval = interval
        self._server = Server()
        self._nodes: dict[str, tuple[object, ua.VariantType]] = {}
        self._published: dict[str, object] = {}
        self._stopping = asyncio.Event()

    async def start(self) -> None:
        server = self._server
        await server.init()
        server.set_endpoint(self.endpoint)
        server.set_server_name("Forge sample site: simulated machine")
        server.set_security_policy([ua.SecurityPolicyType.NoSecurity])
        self._serve_the_clock()
        # A controller with its server inside stamps a value's server time with the clock it
        # stamps its source time with. The library would put the host's clock there instead,
        # which is a gateway's shape, not a controller's (FB-414).
        server.iserver.aspace.force_server_timestamp = False
        index = await server.register_namespace(NAMESPACE)
        if index != NAMESPACE_INDEX:
            raise RuntimeError(
                f"the namespace got index {index}; the sample site's tags name {NAMESPACE_INDEX}"
            )
        machine = await server.get_objects_node().add_object(
            ua.NodeId(self.schedule.machine, index), self.schedule.machine
        )
        at = self._clock()
        signals = machine_schedule.signals_at(self.schedule, at)
        for name, field, kind in NODES:
            node_id = ua.NodeId(f"{self.schedule.machine}.{name}", index)
            node = await machine.add_variable(
                node_id, name, self._value(getattr(signals, field), kind), varianttype=kind
            )
            self._nodes[field] = (node, kind)
        await self._publish(signals, at)
        await server.start()
        logger.info("%s is published at %s", self.schedule.machine, self.endpoint)

    def _serve_the_clock(self) -> None:
        """A read of the machine's clock gives the time at the moment of the read.

        A controller answers ``ServerStatus.CurrentTime`` with its clock as it stands. The
        library refreshes that node once a second, so a read came back up to a second old,
        and forge-ot, which holds a controller's clock to its tolerance class, refused the
        machine after three probes and delivered nothing (PR 219). The clock served is the
        clock the machine's values follow.
        """
        node = ua.NodeId(ua.ObjectIds.Server_ServerStatus_CurrentTime)

        def now(_node: ua.NodeId, _attribute: ua.AttributeIds) -> ua.DataValue:
            at = self._clock()
            return ua.DataValue(
                ua.Variant(at, ua.VariantType.DateTime), SourceTimestamp=at, ServerTimestamp=at
            )

        self._server.set_attribute_value_callback(node, now)
        # the library's once-a-second write would put its own stale value back
        self._server.set_attribute_value_setter(node, lambda *_: None)

    @staticmethod
    def _value(value: object, kind: ua.VariantType) -> object:
        return float(value) if kind is ua.VariantType.Float else value

    async def _publish(self, signals: machine_schedule.Signals, at: datetime) -> None:
        """Write each signal that changed, stamped with the moment it was read from the schedule."""
        for field, (node, kind) in self._nodes.items():
            value = self._value(getattr(signals, field), kind)
            if self._published.get(field) == value:
                continue
            data = ua.DataValue(ua.Variant(value, kind), SourceTimestamp=at, ServerTimestamp=at)
            await node.write_value(data)
            self._published[field] = value

    async def run(self) -> None:
        while not self._stopping.is_set():
            at = self._clock()
            await self._publish(machine_schedule.signals_at(self.schedule, at), at)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._stopping.wait(), timeout=self._interval)

    async def stop(self) -> None:
        self._stopping.set()
        await self._server.stop()


async def _main(schedule_path: str, endpoint: str) -> int:
    try:
        schedule = machine_schedule.load(schedule_path)
    except (OSError, machine_schedule.ScheduleError) as error:
        print(f"simulated machine: {error}", file=sys.stderr)
        return 2
    machine = SimulatedMachine(schedule, endpoint=endpoint)
    await machine.start()
    loop = asyncio.get_running_loop()
    for wanted in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(wanted, machine._stopping.set)
    try:
        await machine.run()
    finally:
        await machine.stop()
    return 0


if __name__ == "__main__":
    here = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--schedule", default=str(here / "schedule.json"))
    parser.add_argument("--endpoint", default=ENDPOINT)
    arguments = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    sys.exit(asyncio.run(_main(arguments.schedule, arguments.endpoint)))
