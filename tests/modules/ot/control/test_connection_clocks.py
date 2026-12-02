"""A connection's clock, read and judged (FB-389, ``ordering-events-across-clocks.md``).

The rules held here, each against the connection manager with the repository's fake client:
the clock is read before anything is subscribed (FB-412); how coarse a server's time is, is
measured, and the finer reading is used; only the probe's own exchange is a reading, never a
Publish the server held (FB-406); a probe that brings no time counts against the clock, and
three make it unreadable, which stops the connection until three readings bring it back
(FB-411); a session that is gone is restarted, not counted; a clock set between two readings
is in fault, said at once, and stops nothing (O-5, O-7); and one place names a connection's
clock (FB-407).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from forge_core.clock import ClockRefusedError, ClockSample
from forge_core.clock_judgement import Condition
from forge_core.models.adapter import ConnectionTimeGovernance, TimeGovernance
from forge_ot.control import RegistryTagIO
from forge_ot.control import connections as connections_module
from forge_ot.opcua_client.types import ConnectionState
from forge_ot.tag_engine.providers.base import ProviderState
from tests.modules.ot.control.test_connections import (
    SP,
    Clock,
    make,
    registry_with_tags,
    spec,
    wait_for,
)


@pytest.fixture(autouse=True)
def no_wait_between_first_readings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(connections_module, "BURST_SPACING_SECONDS", 0.0)


class Listener:
    def __init__(self) -> None:
        self.heard: list[tuple[str, Condition, Condition, str | None]] = []

    def __call__(self, name: str, previous: Condition, condition: Condition, cause: str | None):
        self.heard.append((name, previous, condition, cause))


async def started(clock: Clock | None = None, **specs: Any):
    registry = await registry_with_tags()
    clock = clock or Clock()
    manager, clients = make([spec(**specs)], registry, clock=clock)
    listener = Listener()
    manager.add_clock_listener(listener)
    await manager.start()
    return manager, clients["WHK01"], clock, listener, registry


async def test_the_clock_is_read_before_anything_is_subscribed() -> None:
    """Found by review: values, live reads and a write went through before a controller's
    clock had been read once (FB-412)."""
    registry = await registry_with_tags()
    clock = Clock()
    manager, clients = make([spec()], registry, clock=clock)
    client = clients["WHK01"]
    order: list[str] = []
    read, subscribe = client.read, client.subscribe

    async def reading(node_ids, **kw):
        order.append("read")
        return await read(node_ids, **kw)

    async def subscribing(*args, **kw):
        order.append("subscribe")
        return await subscribe(*args, **kw)

    client.read, client.subscribe = reading, subscribing
    assert manager.clock_condition("WHK01") is Condition.UNREAD
    assert "has not been read yet" in manager.clock_refusal_cause("WHK01")
    await manager.start()
    assert order.index("subscribe") == connections_module.BURST_READINGS
    assert manager.clock_condition("WHK01") is Condition.STEADY
    assert manager.clock_refusal_cause("WHK01") is None
    said = manager.status()["connections"]["WHK01"]
    assert said["clock_samples"] == connections_module.BURST_READINGS
    assert said["provider_state"] == ProviderState.RUNNING.value
    await manager.stop()


async def test_a_clock_never_read_is_neither_read_nor_written() -> None:
    registry = await registry_with_tags()
    manager, clients = make([spec()], registry, clock=Clock())
    clients["WHK01"].down = True
    await manager.start()  # the PLC is down: its clock has never been read
    io = RegistryTagIO(
        registry, acquisition=manager.engine, refusal_for=manager.clock_refusal_cause
    )
    for action in (io.read_tag(SP), io.write_tag(SP, 1.0)):
        with pytest.raises(ClockRefusedError, match="has not been read yet"):
            await action
    assert manager.status()["clock_unread"] == ["WHK01"]
    await manager.stop()


async def test_how_coarse_a_servers_time_is_is_measured_and_the_finer_reading_used() -> None:
    """A server whose CurrentTime is refreshed once a second (FB-401) gives readings good to
    a second. Its response headers are stamped as each answer is sent, so they are used."""
    registry = await registry_with_tags()
    clock = Clock()
    manager, clients = make([spec()], registry, clock=clock)
    client = clients["WHK01"]
    client.server_now = lambda: clock.t.replace(microsecond=0)  # refreshed once a second
    read = client.read

    async def reading(node_ids, **kw):
        clock.advance(0.001)  # the burst reads back to back, a millisecond a round trip
        sent = clock.now()
        values = await read(node_ids, **kw)
        received = clock.now()
        client.clock_sink(ClockSample(sent, received, received, service="ReadRequest"))
        return values

    client.read = reading
    await manager.start()
    said = manager.status()["connections"]["WHK01"]["clock"]
    # The burst read until CurrentTime had changed twice: refreshed once a second. The header
    # is new at every reading and agrees with it: it is used.
    assert said["granularity_seconds"]["current_time"] == pytest.approx(1.0, abs=0.01)
    assert said["granularity_seconds"]["header"] == pytest.approx(0.001, abs=0.0005)
    assert said["reading_source"] == "header" and said["reading_source_cause"] is None
    assert manager.clock_condition("WHK01") is Condition.STEADY
    await manager.stop()


async def test_only_the_probes_own_exchange_is_a_reading() -> None:
    """A server holds a Publish until it has data and stamps it when it sends it: its
    midpoint lies by half the hold (FB-406). It is not a reading."""
    manager, client, clock, _, _ = await started()
    t = clock.now()
    client.clock_sink(
        ClockSample(
            t, t + timedelta(seconds=0.5), t + timedelta(seconds=1), service="PublishRequest"
        )
    )
    assert manager._entry("WHK01").last_header is None
    client.clock_sink(ClockSample(t, t, t, service="ReadRequest"))
    assert manager._entry("WHK01").last_header is not None
    await manager.stop()


async def test_a_clock_that_brings_no_time_three_times_is_unreadable_and_comes_back() -> None:
    """Found by review: a probe that timed out restarted the connection and was never
    counted, so a clock that never answered was never judged unreadable (FB-411)."""
    manager, client, _, listener, registry = await started()
    provider = manager.provider("WHK01")
    client.probe_fail = True  # the session stands; the clock does not answer
    for n in range(1, 3):
        assert await manager.read_clock("WHK01") is Condition.STEADY
        assert manager.status()["connections"]["WHK01"]["clock_unreadable"] == n
    assert await manager.read_clock("WHK01") is Condition.UNREADABLE
    assert provider.state is ProviderState.STOPPED
    assert listener.heard[-1][1:3] == (Condition.STEADY, Condition.UNREADABLE)
    assert "session timed out" in listener.heard[-1][3]
    with pytest.raises(ClockRefusedError) as refused:
        await manager.restart("WHK01")
    assert refused.value.cause == "clock_unreadable"
    io = RegistryTagIO(
        registry, acquisition=manager.engine, refusal_for=manager.clock_refusal_cause
    )
    with pytest.raises(ClockRefusedError, match="brought no time"):
        await io.write_tag(SP, 1.0)
    assert manager.status()["clock_refused"] == ["WHK01"]

    client.probe_fail = False  # read over a session of its own until three come back
    connects = client.connects
    for _ in range(2):
        assert await manager.read_clock("WHK01") is Condition.UNREADABLE
    assert await manager.read_clock("WHK01") is Condition.STEADY
    assert client.connects > connects
    assert provider.state is ProviderState.RUNNING
    assert listener.heard[-1][1:3] == (Condition.UNREADABLE, Condition.STEADY)
    await manager.stop()


async def test_a_session_that_is_gone_is_restarted_and_not_counted() -> None:
    manager, client, _, _, _ = await started()
    client.probe_fail = True
    client.state = ConnectionState.DISCONNECTED
    assert await manager.read_clock("WHK01") is Condition.STEADY
    assert manager.status()["connections"]["WHK01"]["clock_unreadable"] == 0
    client.probe_fail = False
    assert await manager.check() == ["WHK01: reconnected (dropped)"]
    await manager.stop()


async def test_a_clock_set_between_readings_is_in_fault_and_stops_nothing() -> None:
    """O-5: a fault, said at once. O-6, O-7: the connection is read and written as usual."""
    clock = Clock()
    manager, client, _, listener, registry = await started(clock)
    client.server_now = lambda: clock.now() + timedelta(hours=1)  # set an hour forward
    clock.advance(1)
    assert await manager.read_clock("WHK01") is Condition.WIDE
    assert manager.provider("WHK01").state is ProviderState.RUNNING
    name, previous, condition, cause = listener.heard[-1]
    assert (name, previous, condition) == ("WHK01", Condition.STEADY, Condition.WIDE)
    assert "moved +3600" in cause
    assert manager.clock_refusal_cause("WHK01") is None
    io = RegistryTagIO(
        registry, acquisition=manager.engine, refusal_for=manager.clock_refusal_cause
    )
    await io.write_tag(SP, 2.0)  # goes through
    assert manager.status()["clock_wide"] == ["WHK01"]
    clock.advance(1)
    assert await manager.read_clock("WHK01") is Condition.STEADY  # steady at its new offset
    assert listener.heard[-1][1:3] == (Condition.WIDE, Condition.STEADY)
    await manager.stop()


async def test_a_listener_that_fails_does_not_hide_the_condition() -> None:
    manager, client, clock, listener, _ = await started()

    def broken(*_args: Any) -> None:
        raise RuntimeError("listener bug")

    manager.add_clock_listener(broken)
    client.server_now = lambda: clock.now() + timedelta(hours=1)
    clock.advance(1)
    assert await manager.read_clock("WHK01") is Condition.WIDE
    assert listener.heard[-1][2] is Condition.WIDE  # the one before it still heard
    await manager.stop()


async def test_one_place_names_a_connections_clock() -> None:
    """Found by review: the manager named the clock from the connection spec, the record
    builder from the spec, the configure parameters and FACTS; with ``device`` declared only
    in FACTS nothing was ever corrected (FB-407)."""
    registry = await registry_with_tags()
    governance = TimeGovernance(
        time_source="hub-ntp",
        sync_protocol="ntp",
        source_timestamp_origin="server",
        tolerance_class="T0",
        connections=[
            ConnectionTimeGovernance(
                name="WHK02",
                clock_read_method="opcua-current-time",
                source_timestamp_origin="device",
                tolerance_class="T1",
            )
        ],
    )
    manager, _ = make(
        [
            spec("WHK01", source_timestamp_origin="device", server_scan_ms=1000),
            spec("WHK02"),
            spec("WHK03"),
        ],
        registry,
        clock=Clock(),
        time_governance=governance,
    )
    named = {n: manager.clock(n) for n in ("WHK01", "WHK02", "WHK03")}
    assert {n: (c.clock_id, c.tolerance_class) for n, c in named.items()} == {
        "WHK01": ("device:WHK01", "T0"),
        "WHK02": ("device:WHK02", "T1"),  # from FACTS
        "WHK03": ("server:WHK03", "T0"),
    }
    assert named["WHK01"].server_scan_seconds == 1.0
    assert manager.judge("WHK02").tolerance_seconds == 0.001
    assert manager.clock("nope") is None and manager.judge("nope") is None


async def test_the_reading_interval_is_a_runtime_setting_per_connection() -> None:
    manager, _, _, _, _ = await started()
    said = manager.status()["connections"]["WHK01"]
    assert (said["clock_probe_interval_seconds"], said["clock_probe_interval_source"]) == (
        30,
        "config",
    )
    said = manager.set_clock_probe_interval("WHK01", 1, requested_by="alice")
    assert said["clock_probe_interval_seconds"] == 1.0
    assert said["clock_probe_interval_source"].startswith("set by alice at ")
    with pytest.raises(ValueError, match="at least 1 s"):
        manager.set_clock_probe_interval("WHK01", 0.5)
    await manager.stop()


def test_the_default_reading_interval_is_a_second() -> None:
    """O-8 of the signed record: once a second by default."""
    from forge_ot.control import PlcConnectionSpec

    assert (
        PlcConnectionSpec(name="X", endpoint="opc.tcp://h:4840").clock_probe_interval_seconds == 1.0
    )


async def test_what_the_status_says_of_a_clock() -> None:
    manager, client, clock, _, _ = await started()
    client.server_now = lambda: clock.now() - timedelta(seconds=0.3)  # set 0.3 s back
    clock.advance(1)
    await manager.read_clock("WHK01")
    said = manager.status()["connections"]["WHK01"]
    assert said["clock_state"] == "WIDE"  # the step shows between two readings: a fault
    assert "moved -0.300000 s" in said["clock"]["cause"]
    clock.advance(1)
    await manager.read_clock("WHK01")
    said = manager.status()["connections"]["WHK01"]
    assert said["clock_state"] == "STEADY"  # steady at 0.3 s behind: corrected, not a fault
    assert (said["clock_id"], said["clock_origin"], said["clock_tolerance_class"]) == (
        "server:WHK01",
        "server",
        "T0",
    )
    assert said["clock"]["offset_seconds"] == pytest.approx(-0.3, abs=1e-3)
    assert said["clock"]["reading_source"] == "current_time"
    assert said["clock_refusals"] == 0
    assert datetime.fromisoformat(said["clock"]["last_reading_at"]).tzinfo is UTC
    await manager.stop()


# ---- found by the attack on FB-389 part 2 ----------------------------------------------------


def stamped_reads(client, clock, *, step: float = 0.001, server=None, header=None):
    """Every read takes ``step`` of Forge's time, as a round trip does; the server's
    ``CurrentTime`` is ``server(t)`` and its response header, when given, ``header(t)``."""
    read = client.read

    async def reading(node_ids, **kw):
        clock.advance(step)
        sent = clock.now()
        if server is not None:
            client.server_now = lambda: server(sent)
        values = await read(node_ids, **kw)
        received = clock.now()
        if header is not None:
            client.clock_sink(ClockSample(sent, header(sent), received, service="ReadRequest"))
        return values

    client.read = reading


async def test_a_clock_that_stops_answering_at_the_end_of_the_first_readings_is_unreadable():
    """The burst's readings and misses reach the judge in the order taken: three probes in a
    row with no time at its end make the clock unreadable, and nothing is subscribed."""
    registry = await registry_with_tags()
    clock = Clock()
    manager, clients = make([spec()], registry, clock=clock)
    client = clients["WHK01"]
    read, probes = client.read, [0]

    async def reading(node_ids, **kw):
        if list(node_ids) == [connections_module.LIVENESS_NODE]:
            probes[0] += 1
            if probes[0] > connections_module.BURST_READINGS - 3:
                raise TimeoutError("no answer")
        return await read(node_ids, **kw)

    client.read = reading
    await manager.start()
    assert manager.clock_condition("WHK01") is Condition.UNREADABLE
    assert client.subscriptions == []
    await manager.stop()


async def test_a_silent_clock_ends_the_first_readings_after_three_probes() -> None:
    """A PLC that answers nothing must not hold the start of the others for a whole burst."""
    registry = await registry_with_tags()
    manager, clients = make([spec()], registry, clock=Clock())
    clients["WHK01"].probe_fail = True
    await manager.start()
    assert manager.clock_condition("WHK01") is Condition.UNREADABLE
    assert manager.status()["connections"]["WHK01"]["probes"] == 3
    await manager.stop()


async def test_a_session_lost_during_the_first_readings_is_not_the_clocks_fault() -> None:
    registry = await registry_with_tags()
    manager, clients = make([spec()], registry, clock=Clock())
    client = clients["WHK01"]
    read, probes = client.read, [0]

    async def reading(node_ids, **kw):
        if list(node_ids) == [connections_module.LIVENESS_NODE]:
            probes[0] += 1
            if probes[0] == 4:
                client.state = ConnectionState.DISCONNECTED
        return await read(node_ids, **kw)

    client.read = reading
    await manager.start()
    said = manager.status()["connections"]["WHK01"]
    assert manager.clock_condition("WHK01") is not Condition.UNREADABLE
    assert said["clock_unreadable"] == 0 and said["clock_refusals"] == 0
    assert "session ended" in said["last_error"]
    await manager.stop()


async def test_listeners_hear_each_change_once_ending_on_the_one_that_holds() -> None:
    """The restart after a clock is readable again comes after the telling: a fault its own
    reading finds is told last, never hidden behind the older change."""
    manager, client, clock, listener, _ = await started()
    client.probe_fail = True
    for _ in range(3):
        clock.advance(1)
        await manager.read_clock("WHK01")
    client.probe_fail = False
    good, ahead = [0], [0.0]
    client.server_now = lambda: clock.now() + timedelta(seconds=ahead[0])
    read = client.read

    async def reading(node_ids, **kw):
        if list(node_ids) == [connections_module.LIVENESS_NODE]:
            good[0] += 1
            if good[0] > 3:  # the restart's own reading finds the clock set an hour on
                ahead[0] = 3600.0
        return await read(node_ids, **kw)

    client.read = reading
    for _ in range(3):
        clock.advance(5)
        await manager.read_clock("WHK01")
    heard = [(previous, condition) for _, previous, condition, _ in listener.heard]
    assert heard[-3:] == [
        (Condition.STEADY, Condition.UNREADABLE),
        (Condition.UNREADABLE, Condition.STEADY),
        (Condition.STEADY, Condition.WIDE),
    ]
    assert manager.clock_condition("WHK01") is Condition.WIDE
    await manager.stop()


async def test_a_new_reading_interval_is_in_force_at_once_and_is_a_number_of_seconds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(connections_module, "MIN_CLOCK_PROBE_INTERVAL_SECONDS", 0.01)
    registry = await registry_with_tags()
    manager, clients = make([spec(clock_probe_interval_seconds=30)], registry, poll=30)
    await manager.start()
    probed = clients["WHK01"].probed
    manager.set_clock_probe_interval("WHK01", 0.02)
    await wait_for(lambda: clients["WHK01"].probed > probed, timeout=1.0)
    for nothing in (float("inf"), float("nan")):
        with pytest.raises(ValueError, match="must be at least"):
            manager.set_clock_probe_interval("WHK01", nothing)
    with pytest.raises(ValueError, match="finite"):
        spec(clock_probe_interval_seconds=float("inf"))
    await manager.stop()


async def test_a_response_header_from_another_clock_is_not_used() -> None:
    """Found on the real wire: a header stamped by the host's clock, a CurrentTime by the
    machine's, 300 s apart; the header was taken for being finer and the offset was lost."""
    registry = await registry_with_tags()
    clock = Clock()
    manager, clients = make([spec()], registry, clock=clock)
    ahead = timedelta(seconds=300)
    stamped_reads(
        clients["WHK01"],
        clock,
        server=lambda t: (t + ahead).replace(microsecond=0),  # refreshed once a second
        header=lambda t: t,  # the host's clock, fine
    )
    await manager.start()
    said = manager.status()["connections"]["WHK01"]["clock"]
    assert said["reading_source"] == "current_time"
    assert "another clock stamps it" in said["reading_source_cause"]
    assert said["offset_seconds"] == pytest.approx(300.0, abs=1.0)
    await manager.stop()


async def test_a_server_time_refreshed_every_fifty_milliseconds_is_bounded_honestly() -> None:
    """Found by the attack: readings a tenth of a second apart took it as fine, and a value
    30 ms off was marked reliable to a quarter of a millisecond. Read back to back, its
    period shows, and a T0 class (10 ms) cannot be met."""
    registry = await registry_with_tags()
    clock = Clock()
    manager, clients = make([spec()], registry, clock=clock)
    start = clock.t

    def refreshed(t):
        steps = int((t - start).total_seconds() / 0.05)
        return start + timedelta(seconds=steps * 0.05)

    stamped_reads(clients["WHK01"], clock, server=refreshed)
    await manager.start()
    said = manager.status()["connections"]["WHK01"]["clock"]
    assert said["granularity_seconds"]["current_time"] == pytest.approx(0.051, abs=0.002)
    assert manager.clock_condition("WHK01") is Condition.WIDE
    await manager.stop()
