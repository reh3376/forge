"""PLC connections for the hosted OT module (FB-069).

The control runtime writes recipe setpoints and CIP commands to Standard
tags, and :class:`~forge_ot.control.runtime.RegistryTagIO` routes
those to the ``OpcUaProvider`` that owns the tag's ``connection_name``.
This module builds those providers from the ``connections`` section of
the control configuration and keeps them alive:

* one :class:`~forge_ot.opcua_client.client.OpcUaClient` +
  :class:`~forge_ot.tag_engine.providers.opcua_provider.OpcUaProvider`
  per enabled connection, registered on one ``AcquisitionEngine`` (shared
  with the i3X browse API so PLCs show up as namespaces);
* start-up with fault isolation — a PLC that is down does not stop the
  module, its provider is ``FAILED`` and retried with exponential back-off;
* a supervisor that restarts a provider whose client dropped to
  ``DISCONNECTED``/``FAILED`` and re-subscribes after the client
  reconnected on its own (nothing in the tag engine did either before);
* the connection's clock, read once a second by default and judged
  (FB-389, ``docs/decisions/ordering-events-across-clocks.md``): one
  :class:`~forge_core.clock_judgement.ClockJudge` per connection decides each value's time
  between the readings around it, and the clock's condition decides what the connection
  does. ``UNREAD``: nothing is subscribed until the first readings are taken. ``STEADY``.
  ``WIDE``: a fault, raised to the listeners and shown, that stops nothing; the values are
  kept and marked. ``UNREADABLE``: three readings in a row brought no time; the provider is
  stopped, and the clock is read over a session of its own until three readings come back;
* a synchronous :meth:`PlcConnectionManager.status` for the REST status.

``asyncua`` is only imported by the default factories, so a hub without
the ``ot`` extra still starts when no connections are configured.
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import itertools
import logging
import math
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from typing import TYPE_CHECKING, Any

from forge_core.clock import (
    ClockRefusedError,
    ClockSample,
    source_clock_name,
    tolerance_for_class,
)
from forge_core.clock_judgement import UNREADABLE_AFTER, ClockJudge, Condition, Reading
from forge_ot.opcua_client.paths import PathNormalizer
from forge_ot.opcua_client.types import ConnectionState
from forge_ot.tag_engine.providers.acquisition import AcquisitionEngine
from forge_ot.tag_engine.providers.base import ProviderState

if TYPE_CHECKING:
    from forge_core.models.adapter import TimeGovernance
    from forge_ot.control.config import PlcConnectionSpec
    from forge_ot.tag_engine.registry import TagRegistry

logger = logging.getLogger(__name__)

#: ``client_factory(spec)`` → something with the ``OpcUaClient`` surface the
#: provider uses (``connect``, ``disconnect``, ``subscribe``, ``unsubscribe``,
#: ``read``, ``write``, ``health``).
ClientFactory = Callable[["PlcConnectionSpec"], Any]
#: ``provider_factory(name, registry, client, normalizer)`` → a ``BaseProvider``.
ProviderFactory = Callable[[str, "TagRegistry", Any, PathNormalizer], Any]

DEFAULT_RETRY_MAX_SECONDS = 60.0
#: ``Server_ServerStatus_CurrentTime`` — every OPC-UA server has it (FB-070).
LIVENESS_NODE = "i=2258"
#: The shortest reading interval an operator may set at runtime (one-clock record P-2).
MIN_CLOCK_PROBE_INTERVAL_SECONDS = 1.0
#: The class an OT link is held to when neither its spec nor the module's FACTS section
#: declares one (one-clock record P-8: polled values from NTP-synced devices and servers).
DEFAULT_OT_TOLERANCE_CLASS = "T0"
#: Readings taken when a connection is first made, before anything is subscribed (FB-412):
#: the first ``BURST_READINGS`` back to back, to see whether the server's time is new at every
#: reading; then, a little apart, until it has changed twice, for a server that refreshes it
#: only so often (FB-401), for no longer than ``BURST_LIMIT_SECONDS``. Three readings in a
#: row with no time end it at once (FB-411).
BURST_READINGS = 12
BURST_SPACING_SECONDS = 0.05
BURST_LIMIT_SECONDS = 3.0
#: A clock that could not be read is read again over a session of its own, no more often
#: than this: a session a second to a server that does not answer helps no one.
UNREADABLE_PROBE_SECONDS = 5.0
#: A reading taken from the probe's own response header must fall inside the probe's own
#: exchange, give or take this much, to be taken as the same exchange.
SAME_EXCHANGE_SECONDS = 0.001

#: ``listener(connection_name, previous, condition, cause)``: called when a connection's
#: clock changes condition. May be a coroutine function.
ClockConditionListener = Callable[[str, Condition, Condition, str | None], Any]
#: ``listener(connection_name)``: a reading of the connection's clock was taken or missed;
#: values waiting on it may now be judged. May be a coroutine function.
ReadingListener = Callable[[str], Any]


class OpcUaCurrentTimeReader:
    """The OPC UA :class:`~forge_core.clock.ClockReader`: ``ServerStatus.CurrentTime``.

    One read of ``i=2258`` yields T3 between Forge's T1 and T4; it is also the liveness
    probe (FB-070), since a dead session cannot answer it. ``None`` when the server
    answered without a clock value.
    """

    def __init__(self, client: Any, *, now: Callable[[], datetime]) -> None:
        self._client = client
        self._now = now

    async def read_clock(self) -> ClockSample | None:
        sent_at = self._now()
        values = await self._client.read([LIVENESS_NODE])
        received_at = self._now()
        first = values[0] if values else None
        server_time = getattr(first, "value", None)
        if not isinstance(server_time, datetime):
            return None
        if server_time.tzinfo is None:  # OPC UA DateTime is UTC by definition
            server_time = server_time.replace(tzinfo=UTC)
        return ClockSample(sent_at, server_time, received_at, service="CurrentTime")


def default_client_factory(spec: PlcConnectionSpec) -> Any:
    """Build a real ``OpcUaClient`` (imports asyncua)."""
    from forge_ot.opcua_client.client import OpcUaClient
    from forge_ot.opcua_client.security import SecurityConfig
    from forge_ot.opcua_client.types import OpcUaEndpoint

    if spec.security_policy == "None":
        security = SecurityConfig.no_security()
    else:
        security = SecurityConfig.basic256_sha256(
            spec.certificate_path or "",
            spec.private_key_path or "",
            trust_dir=spec.trust_dir,
            server_certificate_path=spec.server_certificate_path,
        )
    endpoint = OpcUaEndpoint(
        url=spec.endpoint,
        name=spec.name,
        security_policy=spec.security_policy,
        certificate_path=spec.certificate_path,
        private_key_path=spec.private_key_path,
        server_certificate_path=spec.server_certificate_path,
        session_timeout_ms=spec.session_timeout_ms,
        request_timeout_ms=spec.request_timeout_ms,
        reconnect_interval_ms=spec.reconnect_interval_ms,
        max_reconnect_attempts=spec.max_reconnect_attempts,
    )
    return OpcUaClient(endpoint, name=spec.name, security=security)


def _seconds_of(sample: ClockSample) -> float:
    """The middle of an exchange, in Forge's time (seconds since the epoch)."""
    return (sample.sent_at.timestamp() + sample.received_at.timestamp()) / 2


def client_health(client: Any) -> Any:
    """``client.health``, a property on ``OpcUaClient`` and a method on the test doubles."""
    health = getattr(client, "health", None)
    return health() if callable(health) else health


def default_provider_factory(
    name: str, registry: TagRegistry, client: Any, normalizer: PathNormalizer
) -> Any:
    from forge_ot.tag_engine.providers.opcua_provider import OpcUaProvider

    return OpcUaProvider(name=name, registry=registry, client=client, path_normalizer=normalizer)


def period_of(readings: list[tuple[float, datetime]]) -> float | None:
    """How often a server refreshes its time, from readings taken close together: the
    longest it stayed the same between two changes, plus the spacing of the readings. A
    time new at every reading is refreshed at least that often. None when it did not change
    twice: then nothing was seen of its period (found by the attack on FB-389 part 2: a burst
    a tenth of a second apart took a time refreshed every twentieth as fine, and one
    refreshed every five seconds as good to one)."""
    if len(readings) < 2:
        return None
    spacing = max(b[0] - a[0] for a, b in pairwise(readings))
    changes = [i for i in range(1, len(readings)) if readings[i][1] != readings[i - 1][1]]
    if len(changes) == len(readings) - 1:
        return spacing
    if len(changes) < 2:
        return None
    return max(readings[j][0] - readings[i][0] for i, j in pairwise(changes)) + spacing


@dataclass
class _Freshness:
    """How stale a server's time can be at each reading, from what its readings show.

    A time that changed since the reading before is no staler than the gap between the two,
    nor than the period the server was seen to refresh it in. A time that did not change is
    no staler than the time since the reading before it first appeared; a stretch longer than
    the period seen shows the period was longer. None: nothing bounds it yet.
    """

    period: float | None = None
    shown: datetime | None = None
    at: float | None = None
    #: The reading before the time now shown first appeared.
    since: float | None = None

    def bound(self, shown: datetime, at: float) -> float | None:
        if self.shown is None or self.at is None:
            bound = self.period
        elif shown != self.shown:
            self.since = self.at
            gap = at - self.at
            bound = gap if self.period is None else min(gap, self.period)
        else:
            bound = None if self.since is None else at - self.since
            if bound is not None and self.period is not None and bound > self.period:
                self.period = bound
        self.shown, self.at = shown, at
        return bound


@dataclass(frozen=True)
class ConnectionClock:
    """The one place a connection's clock is named (FB-407): read by the module's record
    builder and its own judge alike."""

    connection: str
    #: ``device`` (the server is the device) or ``server`` (the server stamps at poll);
    #: ``forge`` when the connection sends no stamps and Forge's read time stands in.
    origin: str
    clock_id: str
    tolerance_class: str
    #: How often the server polls the device behind it, when it does so at its own rate.
    server_scan_seconds: float | None


@dataclass
class _Entry:
    spec: PlcConnectionSpec
    provider: Any
    client: Any
    backoff: float
    clock: ConnectionClock
    #: Judges the values this connection's clock stamped (FB-389).
    judge: ClockJudge
    restarts: int = 0
    failures: int = 0
    last_error: str | None = None
    next_retry_at: datetime | None = None
    last_connection_state: ConnectionState | None = None
    resubscribes: int = 0
    last_probe_at: datetime | None = None
    probes: int = 0
    probe_failures: int = 0
    #: The reading interval in force: the spec's value until an operator changes it.
    clock_probe_interval: float = 1.0
    clock_probe_set_by: str | None = None
    clock_probe_set_at: datetime | None = None
    #: Readings taken, and probes that brought no time.
    clock_samples: int = 0
    clock_unreadable: int = 0
    #: Times this connection's clock became unreadable.
    clock_refusals: int = 0
    #: Readings no later than the one before, in Forge's own time: not counted either way.
    readings_set_aside: int = 0
    #: Answers with a time nothing yet bounds the staleness of (a server's time not seen to
    #: change since it was first read): not counted either way.
    readings_unbounded: int = 0
    #: How stale each of the server's times (``current_time``, ``header``) can be at a
    #: reading, and which of the two the readings use: the header only when it is finer and
    #: agrees with ``CurrentTime`` (found by the attack on FB-389 part 2: a header from
    #: another clock was taken and a 300 s offset disappeared).
    freshness: dict[str, _Freshness] = field(default_factory=dict)
    reading_source: str = "current_time"
    reading_source_cause: str | None = None
    #: The condition the clock listeners were last told, and the lock that keeps the telling
    #: in order: each change told once, the last one told the one that holds.
    told: Condition = Condition.UNREAD
    telling: asyncio.Lock = field(default_factory=asyncio.Lock)
    #: A restart is under way: its own first reading reads the clock, nothing else does.
    restarting: bool = False
    #: Set when an operator changes the reading interval: the reader wakes at once.
    interval_changed: asyncio.Event = field(default_factory=asyncio.Event)
    #: The last Read response's header, seen by the client's tap: the probe's own exchange.
    last_header: ClockSample | None = None
    reader: asyncio.Task[None] | None = None


class PlcConnectionManager:
    """Own the OPC-UA providers for the configured PLC connections.

    Args:
        specs: Connection specs; disabled ones are skipped.
        registry: The tag registry the providers push values into.
        engine: Shared ``AcquisitionEngine`` (the host passes the one the i3X
            router reports on); a private one is created when omitted.
        site_prefix: First tag-path segment for the ``PathNormalizer``.
        client_factory / provider_factory: Test hooks; the defaults build
            ``OpcUaClient`` / ``OpcUaProvider``.
        poll_interval: Supervisor period in seconds; ``0`` disables the background
            tasks, the supervisor and the clock readers (``check()`` and
            ``read_clock()`` can still be called).
        retry_max: Cap for the per-connection restart back-off.
        now: Clock, injectable for tests.
        time_governance: The module's FACTS ``time_governance`` section: the origin and
            the tolerance class of a connection whose spec declares neither.
        origins: The ``source_timestamp_origin`` map of the module's ``configure``
            parameters (a connection's name, or ``*``): between the spec and FACTS.
    """

    def __init__(
        self,
        specs: Iterable[PlcConnectionSpec],
        registry: TagRegistry,
        *,
        engine: AcquisitionEngine | None = None,
        site_prefix: str = "WH",
        client_factory: ClientFactory | None = None,
        provider_factory: ProviderFactory | None = None,
        poll_interval: float = 5.0,
        retry_max: float = DEFAULT_RETRY_MAX_SECONDS,
        now: Callable[[], datetime] | None = None,
        time_governance: TimeGovernance | None = None,
        origins: Mapping[str, str] | None = None,
    ) -> None:
        self.engine = engine or AcquisitionEngine()
        self._registry = registry
        self._poll_interval = poll_interval
        self._retry_max = retry_max
        self._now = now or (lambda: datetime.now(UTC))
        self._entries: dict[str, _Entry] = {}
        self._task: asyncio.Task[None] | None = None
        self._started = False
        self._checks = 0
        self._clock_listeners: list[ClockConditionListener] = []
        self._reading_listeners: list[ReadingListener] = []
        enabled = [spec for spec in specs if spec.enabled]
        namespace_map = {spec.namespace_index: spec.name for spec in enabled}
        self.normalizer = PathNormalizer(
            site_prefix=site_prefix,
            namespace_map=namespace_map if len(namespace_map) == len(enabled) else {},
            connection_map={spec.name: spec.namespace_index for spec in enabled},
        )
        make_client = client_factory or default_client_factory
        make_provider = provider_factory or default_provider_factory
        for spec in enabled:
            client = make_client(spec)
            provider = make_provider(spec.name, registry, client, self.normalizer)
            self.engine.add_provider(provider, priority=50)
            clock = self._declare(spec, time_governance, origins or {})
            entry = _Entry(
                spec=spec,
                provider=provider,
                client=client,
                backoff=max(spec.reconnect_interval_ms / 1000.0, 0.1),
                clock=clock,
                judge=ClockJudge(
                    clock.clock_id, tolerance_seconds=tolerance_for_class(clock.tolerance_class)
                ),
                clock_probe_interval=spec.clock_probe_interval_seconds,
            )
            self._entries[spec.name] = entry
            # The client's tap sees every response's header. Only the probe's own Read is
            # a reading: a Publish the server held answers late and its midpoint lies
            # (FB-406), and nothing else is the probe's exchange.
            set_sink = getattr(client, "set_clock_sink", None)
            if callable(set_sink):
                set_sink(lambda sample, e=entry: self._on_header(e, sample))
            # The clock is read before anything is subscribed, on every start (FB-412).
            before = getattr(provider, "before_subscribe", None)
            if callable(before):
                before(lambda e=entry: self._first_readings(e))

    @staticmethod
    def _declare(
        spec: PlcConnectionSpec,
        governance: TimeGovernance | None,
        origins: Mapping[str, str],
    ) -> ConnectionClock:
        """Name the connection's clock, once: the spec declares its origin first, then the
        module's ``configure`` parameters, then FACTS; else the server stamps (FB-407)."""
        origin = (
            spec.source_timestamp_origin
            or origins.get(spec.name)
            or origins.get("*")
            or (governance.origin_for(spec.name) if governance is not None else None)
        )
        origin = origin or "server"
        tolerance_class = spec.tolerance_class or (
            governance.tolerance_class_for(spec.name)
            if governance is not None
            else DEFAULT_OT_TOLERANCE_CLASS
        )
        clock_id = source_clock_name(origin, spec.name) or f"server:{spec.name}"
        return ConnectionClock(
            connection=spec.name,
            origin=origin,
            clock_id=clock_id,
            tolerance_class=tolerance_class,
            server_scan_seconds=(spec.server_scan_ms / 1000.0 if spec.server_scan_ms else None),
        )

    # -- introspection --------------------------------------------------------

    @property
    def names(self) -> list[str]:
        return list(self._entries)

    @property
    def started(self) -> bool:
        return self._started

    def provider(self, name: str) -> Any:
        return self._entry(name).provider

    def add_clock_listener(self, listener: ClockConditionListener) -> None:
        """Be told when a connection's clock changes condition (FB-389)."""
        self._clock_listeners.append(listener)

    def add_reading_listener(self, listener: ReadingListener) -> None:
        """Be told after every reading of a connection's clock, taken or missed."""
        self._reading_listeners.append(listener)

    def clock(self, name: str) -> ConnectionClock | None:
        """How connection ``name``'s clock is named and held, or None for no such connection."""
        entry = self._entries.get(name)
        return entry.clock if entry is not None else None

    def judge(self, name: str) -> ClockJudge | None:
        """The judge of connection ``name``'s clock, or None for no such connection."""
        entry = self._entries.get(name)
        return entry.judge if entry is not None else None

    def clock_condition(self, name: str) -> Condition | None:
        entry = self._entries.get(name)
        return entry.judge.condition if entry is not None else None

    def clock_refusal_cause(self, name: str) -> str | None:
        """Why connection ``name`` is neither read nor written for its clock, or None.

        A clock never read, or one that cannot be read, gives nothing to act on (the signed
        O-4, L-3). A ``WIDE`` clock is a fault, and its connection is read and written as
        usual (O-7).
        """
        entry = self._entries.get(name)
        if entry is None:
            return None
        condition = entry.judge.condition
        if condition is Condition.UNREAD:
            return f"the clock of connection '{name}' has not been read yet"
        if condition is Condition.UNREADABLE:
            return entry.judge.describe()["cause"]
        return None

    def clock_refusals(self) -> dict[str, dict[str, Any]]:
        """Every connection whose clock cannot be read right now, with what its judge says."""
        return {
            name: entry.judge.describe()
            for name, entry in sorted(self._entries.items())
            if entry.judge.condition is Condition.UNREADABLE
        }

    def _entry(self, name: str) -> _Entry:
        entry = self._entries.get(name)
        if entry is None:
            msg = f"unknown PLC connection '{name}' (configured: {sorted(self._entries)})"
            raise KeyError(msg)
        return entry

    # -- lifecycle ------------------------------------------------------------

    async def start(self) -> None:
        if self._started:
            return
        await self.engine.start()  # provider failures are isolated and logged
        for entry in self._entries.values():
            await self._note_outcome(entry)
        self._started = True
        if self._poll_interval > 0 and self._entries:
            self._task = asyncio.create_task(self._supervise(), name="forge-ot-plc-supervisor")
            for name, entry in self._entries.items():
                entry.reader = asyncio.create_task(
                    self._read_clock_forever(entry), name=f"forge-ot-clock-{name}"
                )
        logger.info(
            "PLC connections started: %d/%d connected",
            self.connected_count(),
            len(self._entries),
        )

    async def stop(self) -> None:
        if not self._started:
            return
        self._started = False
        tasks = [self._task, *(entry.reader for entry in self._entries.values())]
        self._task = None
        for entry in self._entries.values():
            entry.reader = None
        for task in tasks:
            if task is not None:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
        await self.engine.stop()

    async def _supervise(self) -> None:
        while self._started:
            await asyncio.sleep(self._poll_interval)
            try:
                await self.check()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("PLC connection supervisor failed")

    async def _read_clock_forever(self, entry: _Entry) -> None:
        while self._started:
            interval = entry.clock_probe_interval
            if entry.judge.condition is Condition.UNREADABLE:
                interval = max(interval, UNREADABLE_PROBE_SECONDS)
            entry.interval_changed.clear()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(entry.interval_changed.wait(), timeout=interval)
            if entry.interval_changed.is_set():
                continue  # a new interval: it counts from now
            try:
                await self.read_clock(entry.spec.name)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("reading the clock of %s failed", entry.spec.name)

    # -- supervision ----------------------------------------------------------

    async def check(self) -> list[str]:
        """One supervisor pass; returns what it did (for logs and tests)."""
        self._checks += 1
        actions: list[str] = []
        now = self._now()
        for name, entry in self._entries.items():
            if entry.judge.condition is Condition.UNREADABLE:
                # Its clock cannot be read: nothing is pulled and the restart loop does not
                # apply; its clock reader goes on reading over a session of its own.
                entry.last_connection_state = self._connection_state(entry)
                continue
            provider = entry.provider
            state = self._connection_state(entry)
            dropped = provider.state == ProviderState.RUNNING and state in (
                ConnectionState.DISCONNECTED,
                ConnectionState.FAILED,
            )
            if provider.state == ProviderState.FAILED or dropped:
                if entry.next_retry_at is not None and now < entry.next_retry_at:
                    entry.last_connection_state = state
                    continue
                actions.append(
                    await self._restart(entry, reason="dropped" if dropped else "failed")
                )
            elif (
                provider.state == ProviderState.RUNNING
                and state == ConnectionState.CONNECTED
                and entry.last_connection_state not in (None, ConnectionState.CONNECTED)
            ):
                # The client reconnected on its own; its subscriptions are gone.
                try:
                    await provider.resubscribe()
                    entry.resubscribes += 1
                    actions.append(f"{name}: resubscribed after reconnect")
                except Exception as exc:
                    entry.last_error = f"resubscribe failed: {exc}"
                    actions.append(f"{name}: {entry.last_error}")
            entry.last_connection_state = self._connection_state(entry)
        for action in actions:
            logger.info("PLC supervisor: %s", action)
        return actions

    # -- the clock --------------------------------------------------------------

    def _on_header(self, entry: _Entry, sample: ClockSample) -> None:
        """The client's tap: keep the last Read response's header, the probe's exchange."""
        if sample.service == "ReadRequest":
            entry.last_header = sample

    async def read_clock(self, name: str) -> Condition:
        """Read connection ``name``'s clock once, and act on what its judge decides.

        A connection that is running is read over its own session; one whose clock cannot
        be read is read over a session of its own; one that is down or starting is not
        read (that is the supervisor's, and its values are not arriving either).
        """
        entry = self._entry(name)
        condition = entry.judge.condition
        if entry.restarting:
            return condition  # the restart reads the clock itself
        if condition is Condition.UNREADABLE:
            await self._read_unreadable(entry)
        elif (
            entry.provider.state == ProviderState.RUNNING
            and self._connection_state(entry) == ConnectionState.CONNECTED
        ):
            await self._read_once(entry)
        else:
            return condition
        await self._after_reading(entry)
        return entry.judge.condition

    async def _exchange(self, entry: _Entry) -> tuple[ClockSample, ClockSample | None] | str:
        """One exchange with the clock: its ``CurrentTime`` and, when the client's tap saw
        it, the same exchange's response header; or why it brought no time."""
        entry.probes += 1
        entry.last_probe_at = self._now()
        timeout = max(entry.spec.request_timeout_ms / 1000.0, 0.1)
        reader = OpcUaCurrentTimeReader(entry.client, now=self._now)
        try:
            sample = await asyncio.wait_for(reader.read_clock(), timeout=timeout)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            entry.probe_failures += 1
            return f"the probe failed: {type(exc).__name__}: {exc}"
        if sample is None:
            return "the server answered without a time"
        header = entry.last_header
        same = timedelta(seconds=SAME_EXCHANGE_SECONDS)
        if header is not None and not (
            sample.sent_at - same <= header.sent_at
            and header.received_at <= sample.received_at + same
        ):
            header = None  # not this exchange's
        return sample, header

    def _reading(
        self, entry: _Entry, sample: ClockSample, header: ClockSample | None
    ) -> Reading | None:
        """The reading of the chosen source, with how stale its time can be."""
        source = entry.reading_source if header is not None else "current_time"
        taken = header if source == "header" and header is not None else sample
        fresh = entry.freshness.setdefault(source, _Freshness())
        bound = fresh.bound(taken.server_time, _seconds_of(taken))
        if bound is None:
            return None  # nothing yet bounds how stale it is: neither a reading nor a miss
        return Reading(taken.sent_at, taken.server_time, taken.received_at, bound)

    async def _probe(self, entry: _Entry) -> Reading | str | None:
        """One exchange with the clock: a reading, or why it brought no time."""
        got = await self._exchange(entry)
        if isinstance(got, str):
            return got
        return self._reading(entry, *got)

    def _take(self, entry: _Entry, got: Reading | str | None) -> None:
        if got is None:
            entry.readings_unbounded += 1
            return
        if isinstance(got, Reading):
            try:
                entry.judge.observe(got)
            except ValueError as exc:
                # A reading no later than the last one, in Forge's own time: it adds nothing,
                # or Forge's clock went back. Neither is the controller's fault, so it does
                # not count against its clock; it is set aside and said.
                entry.readings_set_aside += 1
                logger.warning("PLC %s: a reading set aside: %s", entry.spec.name, exc)
                return
            entry.clock_samples += 1
            return
        entry.clock_unreadable += 1
        entry.last_error = f"clock: {got}"
        entry.judge.missed(got, self._now())

    def _period_known(self, entry: _Entry) -> bool:
        fresh = entry.freshness.get(entry.reading_source)
        return fresh is not None and fresh.period is not None

    async def _read_burst(self, entry: _Entry) -> None:
        """A reading taken as a burst: when the server's period is not known, a single
        reading can only be bounded by the gap since the one before, and a clock that was
        never measured would stay in fault however fine its server."""
        events = await self._burst(entry)
        self._choose_source(entry, [e for e in events if not isinstance(e, str)])
        for event in events:
            self._take(entry, event if isinstance(event, str) else self._reading(entry, *event))

    async def _read_once(self, entry: _Entry) -> None:
        if not self._period_known(entry):
            try:
                await self._read_burst(entry)
            except ConnectionError as exc:
                entry.last_error = f"liveness: {exc}"  # the supervisor restarts it (FB-411)
            return
        restarts = entry.restarts
        got = await self._probe(entry)
        replaced = entry.restarting or entry.restarts != restarts
        if isinstance(got, str) and (
            replaced or self._connection_state(entry) != ConnectionState.CONNECTED
        ):
            # The session is gone (FB-070), or a restart replaced it while the probe was out:
            # the supervisor restarts it. That is not a clock that will not answer, and it does
            # not count as one (FB-411).
            entry.last_error = f"liveness: {got}"
            return
        self._take(entry, got)

    async def _read_unreadable(self, entry: _Entry) -> None:
        """Read a clock that could not be read, over a session of its own: nothing is
        subscribed and nothing is written through it."""
        timeout = max(entry.spec.request_timeout_ms / 1000.0, 0.1)
        try:
            await asyncio.wait_for(entry.client.connect(), timeout=timeout)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            entry.probe_failures += 1
            self._take(entry, f"the probe could not connect: {type(exc).__name__}: {exc}")
            return
        try:
            if self._period_known(entry):
                self._take(entry, await self._probe(entry))
            else:
                try:
                    await self._read_burst(entry)
                except ConnectionError as exc:
                    self._take(entry, f"the session of its own ended: {exc}")
        finally:
            with contextlib.suppress(Exception):
                await entry.client.disconnect()

    async def _first_readings(self, entry: _Entry) -> None:
        """Read the clock before anything is subscribed (FB-412), on every start.

        The first time, a burst also finds how stale each of the server's times can be, and
        the readings use the finer, if it agrees with ``CurrentTime``. Every reading and every
        probe that brought no time reaches the judge in the order it was taken, and three of
        those in a row end the burst (FB-411). A session that ends meanwhile is not the
        clock's fault: the start fails as a connection failure, and nothing is counted.
        Raises when no reading came: the provider does not start, and the supervisor tries
        again.
        """
        if entry.judge.condition is Condition.UNREAD or not self._period_known(entry):
            await self._read_burst(entry)
        else:
            got = await self._exchange(entry)
            if isinstance(got, str) and self._connection_state(entry) != ConnectionState.CONNECTED:
                msg = f"the session ended while the clock of '{entry.spec.name}' was read: {got}"
                raise ConnectionError(msg)
            self._take(entry, got if isinstance(got, str) else self._reading(entry, *got))
        # Inside the provider's own start: a clock found unreadable here fails the start,
        # which is the stop; the provider is not stopped from within it.
        await self._after_reading(entry, starting=True)
        if entry.judge.condition in (Condition.UNREAD, Condition.UNREADABLE):
            cause = self.clock_refusal_cause(entry.spec.name) or "no reading"
            raise ClockRefusedError(
                f"connection '{entry.spec.name}' is not subscribed: {cause}",
                cause=entry.judge.condition.value.lower(),
            )

    async def _burst(self, entry: _Entry) -> list[tuple[ClockSample, ClockSample | None] | str]:
        events: list[tuple[ClockSample, ClockSample | None] | str] = []
        times: list[tuple[float, datetime]] = []
        headers: list[tuple[float, datetime]] = []
        missed = 0
        began = time.monotonic()
        for n in itertools.count():
            if n >= BURST_READINGS and BURST_SPACING_SECONDS:
                await asyncio.sleep(BURST_SPACING_SECONDS)
            got = await self._exchange(entry)
            if isinstance(got, str):
                if self._connection_state(entry) != ConnectionState.CONNECTED:
                    msg = (
                        f"the session ended while the clock of '{entry.spec.name}' was first "
                        f"read: {got}"
                    )
                    raise ConnectionError(msg)
                events.append(got)
                missed += 1
                if missed >= UNREADABLE_AFTER:
                    break
                continue
            missed = 0
            events.append(got)
            sample, header = got
            times.append((_seconds_of(sample), sample.server_time))
            if header is not None:
                headers.append((_seconds_of(header), header.server_time))
            # until CurrentTime's own period is seen: the header is used only when it agrees
            # with CurrentTime, and that needs CurrentTime bounded
            if len(times) >= BURST_READINGS and period_of(times) is not None:
                break
            if time.monotonic() - began >= BURST_LIMIT_SECONDS:
                break
        if times and period_of(times) is None:
            entry.last_error = (
                f"clock: the server's CurrentTime did not change twice in {len(times)} readings "
                f"over {time.monotonic() - began:.1f} s: how stale it is cannot be known"
            )
        return events

    def _choose_source(
        self, entry: _Entry, taken: list[tuple[ClockSample, ClockSample | None]]
    ) -> None:
        """Use the response header only when it is finer than ``CurrentTime`` and the two
        agree within what each can be stale by: otherwise ``CurrentTime``, the clock node."""
        times = [(_seconds_of(s), s.server_time) for s, _ in taken]
        entry.freshness = {"current_time": _Freshness(period=period_of(times))}
        entry.reading_source, entry.reading_source_cause = "current_time", None
        if not taken or any(header is None for _, header in taken):
            return
        headers = [(_seconds_of(h), h.server_time) for _, h in taken if h is not None]
        header_period = period_of(headers)
        current_period = entry.freshness["current_time"].period
        entry.freshness["header"] = _Freshness(period=header_period)
        if header_period is None or (
            current_period is not None and header_period >= current_period
        ):
            return
        trial_current, trial_header = (
            _Freshness(period=current_period),
            _Freshness(period=header_period),
        )
        compared = 0
        for sample, header in taken:
            assert header is not None
            b_current = trial_current.bound(sample.server_time, _seconds_of(sample))
            b_header = trial_header.bound(header.server_time, _seconds_of(header))
            if b_current is None or b_header is None:
                continue
            current = Reading(sample.sent_at, sample.server_time, sample.received_at, b_current)
            other = Reading(header.sent_at, header.server_time, header.received_at, b_header)
            apart = abs(current.offset_seconds - other.offset_seconds)
            if apart > current.uncertainty_seconds + other.uncertainty_seconds:
                entry.reading_source_cause = (
                    "the response header's clock is "
                    f"{other.offset_seconds - current.offset_seconds:+.6f} s from CurrentTime: "
                    "another clock stamps it, so CurrentTime is read"
                )
                logger.warning("PLC %s: %s", entry.spec.name, entry.reading_source_cause)
                return
            compared += 1
        if compared >= 2:
            entry.reading_source = "header"

    async def _after_reading(self, entry: _Entry, *, starting: bool = False) -> None:
        """Tell the values waiting on the clock, then act on a change of its condition.

        The listeners hear each change once and in order, the last one told being the one
        that holds: what was last told is kept, not what a reading saw before it began (found
        by the attack on FB-389 part 2: a reading that began before a restart told a stale
        change, and a clock in fault was hidden from the module's health). A restart after
        the clock is readable again comes after the telling, so whatever its own reading
        finds is told after it.
        """
        for listener in list(self._reading_listeners):
            await self._call(listener, entry.spec.name)
        restart = False
        async with entry.telling:
            condition, previous = entry.judge.condition, entry.told
            if condition is previous:
                return
            entry.told = condition
            name = entry.spec.name
            cause = entry.judge.describe()["cause"]
            if condition is Condition.UNREADABLE:
                entry.clock_refusals += 1
                entry.last_error = cause
                entry.next_retry_at = None
                # No reading to act on (the signed O-4): stop pulling. A refusal, not a
                # recovery.
                if not starting:
                    with contextlib.suppress(Exception):
                        await entry.provider.stop()
                logger.error("PLC %s clock unreadable: %s", name, cause)
            elif previous is Condition.UNREADABLE and not starting:
                logger.warning("PLC %s clock readable again (%s)", name, condition.value)
                entry.last_error = None
                restart = True
            elif condition is Condition.WIDE:
                logger.error("PLC %s clock in fault: %s", name, cause)
            elif previous is Condition.WIDE:
                logger.warning("PLC %s clock steady again", name)
            for listener in list(self._clock_listeners):
                await self._call(listener, name, previous, condition, cause)
        if restart:
            logger.info(
                "PLC supervisor: %s", await self._restart(entry, reason="clock readable again")
            )

    @staticmethod
    async def _call(listener: Callable[..., Any], *args: Any) -> None:
        """A listener that fails never hides what happened to the clock itself."""
        try:
            result = listener(*args)
            if inspect.isawaitable(result):
                await result
        except Exception:
            logger.exception("clock listener failed for %s", args[0])

    def set_clock_probe_interval(
        self, name: str, seconds: float, *, requested_by: str = ""
    ) -> dict[str, Any]:
        """Change one connection's reading interval at runtime (one-clock record P-2).

        The owner's condition (2026-11-03): a dynamic per-connection variable the user
        adjusts as needed, no restart. The value in force and who set it are on the
        connection status. Raises ``KeyError`` for an unknown connection and
        ``ValueError`` below the 1 s minimum.
        """
        entry = self._entry(name)
        if not math.isfinite(seconds) or seconds < MIN_CLOCK_PROBE_INTERVAL_SECONDS:
            msg = (
                f"clock probe interval for '{name}' must be at least "
                f"{MIN_CLOCK_PROBE_INTERVAL_SECONDS:g} s; got {seconds!r}"
            )
            raise ValueError(msg)
        previous = entry.clock_probe_interval
        entry.clock_probe_interval = float(seconds)
        entry.clock_probe_set_by = requested_by or "anonymous"
        entry.clock_probe_set_at = self._now()
        entry.interval_changed.set()  # in force now, not after the old interval
        logger.info(
            "PLC %s: clock probe interval %gs -> %gs (by %s)",
            name,
            previous,
            entry.clock_probe_interval,
            entry.clock_probe_set_by,
        )
        return self._status_for(entry)

    async def restart(self, name: str, *, requested_by: str = "") -> dict[str, Any]:
        """Operator-requested restart of one connection; returns its status.

        ``requested_by`` (the hub user over REST, FB-082) is logged with the
        outcome so the supervisor log says who restarted what. A connection whose clock
        cannot be read is not restarted: ``ClockRefusedError`` names the cause, and the
        connection resumes by itself after three readings.
        """
        entry = self._entry(name)
        if entry.judge.condition is Condition.UNREADABLE:
            cause = entry.judge.describe()["cause"]
            logger.warning(
                "PLC %s: restart requested by %s refused: %s",
                name,
                requested_by or "anonymous",
                cause,
            )
            raise ClockRefusedError(
                f"connection '{name}' is refused for its clock and is not restarted: {cause}",
                cause="clock_unreadable",
            )
        reason = f"requested by {requested_by}" if requested_by else "requested"
        logger.info("PLC supervisor: %s", await self._restart(entry, reason=reason))
        return self._status_for(entry)

    async def _restart(self, entry: _Entry, *, reason: str) -> str:
        name = entry.spec.name
        entry.restarts += 1
        entry.restarting = True
        try:
            await self.engine.restart_provider(name)
        except Exception as exc:
            entry.failures += 1
            entry.last_error = f"{type(exc).__name__}: {exc}"
            entry.next_retry_at = self._now_plus(entry.backoff)
            entry.backoff = min(entry.backoff * 2, self._retry_max)
            return (
                f"{name}: restart ({reason}) failed: {entry.last_error}; "
                f"retry at {entry.next_retry_at:%H:%M:%S}"
            )
        finally:
            entry.restarting = False
        entry.backoff = max(entry.spec.reconnect_interval_ms / 1000.0, 0.1)
        entry.next_retry_at = None
        entry.last_error = None
        entry.last_connection_state = self._connection_state(entry)
        return f"{name}: reconnected ({reason})"

    async def _note_outcome(self, entry: _Entry) -> None:
        """Record a provider's start-up outcome (error text, first retry time)."""
        provider = entry.provider
        entry.last_connection_state = self._connection_state(entry)
        if provider.state == ProviderState.FAILED:
            health = await provider.health()
            entry.failures += 1
            entry.last_error = str(health.get("error") or "start failed")
            entry.next_retry_at = self._now_plus(entry.backoff)
            entry.backoff = min(entry.backoff * 2, self._retry_max)
            logger.warning(
                "PLC connection %s failed to start: %s (retry at %s)",
                entry.spec.name,
                entry.last_error,
                entry.next_retry_at,
            )

    def _now_plus(self, seconds: float) -> datetime:
        return self._now() + timedelta(seconds=seconds)

    @staticmethod
    def _connection_state(entry: _Entry) -> ConnectionState:
        try:
            return ConnectionState(client_health(entry.client).state)
        except Exception:
            return ConnectionState.DISCONNECTED

    # -- status ---------------------------------------------------------------

    def connected_count(self) -> int:
        return sum(
            1
            for entry in self._entries.values()
            if entry.provider.state == ProviderState.RUNNING
            and self._connection_state(entry) == ConnectionState.CONNECTED
        )

    def _status_for(self, entry: _Entry) -> dict[str, Any]:
        health: Any = None
        with contextlib.suppress(Exception):
            health = client_health(entry.client)
        judged = entry.judge.describe()
        return {
            "name": entry.spec.name,
            "endpoint": entry.spec.endpoint,
            "security_policy": entry.spec.security_policy,
            "provider_state": entry.provider.state.value,
            "connection_state": self._connection_state(entry).value,
            "connected": (
                entry.provider.state == ProviderState.RUNNING
                and self._connection_state(entry) == ConnectionState.CONNECTED
            ),
            "subscribed_tags": getattr(entry.provider, "subscribed_tag_count", 0),
            "connected_since": (
                health.connected_since.isoformat()
                if health is not None and health.connected_since
                else None
            ),
            "latency_ms": health.latency_ms if health is not None else None,
            "client_reconnects": health.reconnect_count if health is not None else 0,
            "restarts": entry.restarts,
            "failures": entry.failures,
            "resubscribes": entry.resubscribes,
            "probes": entry.probes,
            "probe_failures": entry.probe_failures,
            "last_probe_at": entry.last_probe_at.isoformat() if entry.last_probe_at else None,
            # the clock this connection reads and its measured part of the time contract
            # (FB-389): how it is named and held, its condition and why, its offset, how
            # coarse its time is and which reading is used, and the interval in force
            "clock_id": entry.clock.clock_id,
            "clock_origin": entry.clock.origin,
            "clock_tolerance_class": entry.clock.tolerance_class,
            "clock_probe_interval_seconds": entry.clock_probe_interval,
            "clock_probe_interval_source": (
                f"set by {entry.clock_probe_set_by} at {entry.clock_probe_set_at.isoformat()}"
                if entry.clock_probe_set_at is not None
                else "config"
            ),
            "clock_samples": entry.clock_samples,
            "clock_unreadable": entry.clock_unreadable,
            "clock_readings_set_aside": entry.readings_set_aside,
            "clock_readings_unbounded": entry.readings_unbounded,
            "clock_state": judged["condition"],
            "clock_refusals": entry.clock_refusals,
            "clock": judged
            | {
                # how often each of the server's times was seen to change (None: not seen)
                "granularity_seconds": {
                    source: fresh.period for source, fresh in entry.freshness.items()
                },
                "reading_source": entry.reading_source,
                "reading_source_cause": entry.reading_source_cause,
                "server_scan_seconds": entry.clock.server_scan_seconds,
            },
            "last_error": entry.last_error,
            "next_retry_at": entry.next_retry_at.isoformat() if entry.next_retry_at else None,
        }

    def status(self) -> dict[str, Any]:
        def having(condition: Condition) -> list[str]:
            return sorted(n for n, e in self._entries.items() if e.judge.condition is condition)

        return {
            "started": self._started,
            "supervisor": {
                "running": self._task is not None and not self._task.done(),
                "poll_interval_seconds": self._poll_interval,
                "checks": self._checks,
            },
            "total": len(self._entries),
            "connected": self.connected_count(),
            "clock_refused": having(Condition.UNREADABLE),
            "clock_unread": having(Condition.UNREAD),
            "clock_wide": having(Condition.WIDE),
            "connections": {name: self._status_for(e) for name, e in sorted(self._entries.items())},
        }
