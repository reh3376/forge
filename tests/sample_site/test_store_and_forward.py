"""Store and forward on the real link, with comms between forge-ot and its hub cut (FB-373).

The owner's test of 2026-11-30, in its first form. The hub's own app runs its link server;
forge-ot is hosted against the simulated machine and speaks to the hub through a relay the
test controls, a place on the wire where the link can be cut. The machine keeps making parts
throughout. Each case cuts comms a different way, restores them, and then holds the module
and the hub to the same account:

- **stored:** while comms are lost the module says so, with the cause; what it builds waits,
  is counted, and nothing of it reaches the hub;
- **forwarded:** when comms return the link resumes by itself, within its own retry bound;
- **order:** what waited goes up first, in the order it was built, and what is new follows;
  each signal's records reach the hub in the order of the times they were read;
- **original times:** a forwarded record carries the time it was read, not the time it was
  forwarded; the hub's own receipt time shows the delay;
- **complete:** every record the module built is at the hub, or is counted as dropped when
  the outage outlasted the buffer, and then it is the oldest that went.

What this form cannot show: the hub keeps records in memory until step 3 of the line, so
"saved to the database in time order" is not tested here; a record sent twice is kept twice
until the transport contract is built (FB-164), so duplicates are counted and reported, not
refused; and the comms loss is on a relay, not on a network, because forge-ot runs in the
hub's process (the owner's choice of 2026-11-30).
"""

from __future__ import annotations

import asyncio
import os
import threading
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import line_check
import pytest

import forge_core.link.module_link as module_link
from forge_ot.host import OTModuleHost
from tests.sample_site.conftest import Running, free_port, over

if TYPE_CHECKING:
    from fastapi.testclient import TestClient

EXECUTE = 20  # seconds into the machine's day: it makes parts for three more minutes
COUNT = "ProdProcessedCount"


class Break:
    """A place on the wire where the test cuts the link: a relay between module and hub.

    ``refused``: nothing listens and open connections are reset, as when a hub is down.
    ``silent``: connections stay open and no byte passes, as when a network drops packets.
    """

    def __init__(self, hub_port: int) -> None:
        self.hub_port, self.port = hub_port, free_port()
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, name="break", daemon=True)
        self._server: asyncio.Server | None = None
        self._flowing: asyncio.Event | None = None
        self._open: set[asyncio.StreamWriter] = set()

    def _do(self, coroutine: Any) -> Any:
        return asyncio.run_coroutine_threadsafe(coroutine, self._loop).result(10)

    async def _listen(self) -> None:
        if self._flowing is None:
            self._flowing = asyncio.Event()
        self._flowing.set()
        if self._server is None:
            self._server = await asyncio.start_server(self._relay, "127.0.0.1", self.port)

    async def _relay(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            hub_reader, hub_writer = await asyncio.open_connection("127.0.0.1", self.hub_port)
        except OSError:
            writer.close()
            return
        self._open |= {writer, hub_writer}

        async def pass_on(source: asyncio.StreamReader, sink: asyncio.StreamWriter) -> None:
            try:
                while data := await source.read(65536):
                    await self._flowing.wait()  # silent: the bytes are held here
                    sink.write(data)
                    await sink.drain()
            except (ConnectionError, OSError):
                pass
            finally:
                sink.close()

        await asyncio.gather(pass_on(reader, hub_writer), pass_on(hub_reader, writer))
        self._open -= {writer, hub_writer}

    async def _cut(self, how: str) -> None:
        if how == "silent":
            self._flowing.clear()
            return
        server, self._server = self._server, None
        if server is not None:
            server.close()  # nothing listens; a new connection is refused
        for writer in list(self._open):
            writer.transport.abort()  # and the open ones are reset

    def cut(self, how: str) -> None:
        self._do(self._cut(how))

    def mend(self) -> None:
        self._do(self._listen())

    def __enter__(self) -> Break:
        self._thread.start()
        self.mend()
        return self

    def __exit__(self, *_: object) -> None:
        self._do(self._cut("refused"))
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(10)


@dataclass
class Built:
    """One record the module built, as it was offered to the link."""

    record_id: str
    signal: str
    source_time: datetime
    at: float  # the test's steady clock when it was offered


@dataclass
class Account:
    """What a case saw, for its assertions and for the report it prints."""

    case: str
    built: list[Built] = field(default_factory=list)
    during: list[dict[str, Any]] = field(default_factory=list)  # the link's status, while cut
    cut_at: float = 0.0
    mended_at: float = 0.0
    mended_wall: datetime | None = None
    resumed_after: float | None = None
    at_the_hub: list[Any] = field(default_factory=list)
    link: dict[str, Any] = field(default_factory=dict)

    def said(self) -> str:
        twice = len(self.at_the_hub) - len({r.record_id for r in self.at_the_hub})
        waited = max((s["waiting"] for s in self.during), default=0)
        states = sorted({s["state"] for s in self.during})
        resumed = "never" if self.resumed_after is None else f"{self.resumed_after:.1f} s"
        return (
            f"{self.case}: cut for {self.mended_at - self.cut_at:.1f} s; the link said {states}; "
            f"{waited} records waited; it resumed {resumed} after comms returned; "
            f"{len(self.built)} built, {self.link['sent']} sent, {self.link['dropped_full']} "
            f"dropped, {len(self.at_the_hub)} at the hub ({twice} of them twice); "
            f"registrations {self.link['registrations']}, failures {self.link['failures']}"
        )


@pytest.fixture
def stand(hosted, site_at, monkeypatch: pytest.MonkeyPatch):
    """The hub, forge-ot and the machine, with the link passing through a break."""
    monkeypatch.setattr(module_link, "RETRY_SECONDS", (0.2, 0.8))
    monkeypatch.setattr(module_link, "CALL_SECONDS", 1.0)
    built: list[Built] = []
    offer = module_link.ModuleLink.offer

    def tapped(self: module_link.ModuleLink, record: Any) -> None:
        signal = record.source.tag_path.rsplit("/", 1)[-1]
        built.append(
            Built(record.record_id, signal, record.timestamp.source_time, time.monotonic())
        )
        offer(self, record)

    monkeypatch.setattr(module_link.ModuleLink, "offer", tapped)
    site = site_at(EXECUTE)

    def make(limit: int | None = None):
        if limit is not None:
            monkeypatch.setattr(module_link, "OUTBOX_LIMIT", limit)
        machine = Running(site=site)
        hub = hosted(machine.endpoint, site=site, link=True)
        breaker = Break(int(os.environ["FORGE_GRPC_PORT"]))
        start = OTModuleHost.start

        async def through_the_break(self: OTModuleHost, *, hub_target=None, hub_link_tls=False):
            await start(self, hub_target=f"127.0.0.1:{breaker.port}", hub_link_tls=hub_link_tls)

        monkeypatch.setattr(OTModuleHost, "start", through_the_break)
        return machine, breaker, hub, built, site

    return make


def _link(hub: TestClient) -> dict[str, Any]:
    return hub.get("/v1/info").json()["ot_module"]["hub_link"]


def _hub_records(hub: TestClient) -> list[Any]:
    return hub.app.state.ingest_pipeline.fallback_sink.records


def _until(condition, seconds: float, what: str) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return
        time.sleep(0.05)
    raise AssertionError(f"not within {seconds:g} s: {what}")


def _outage(
    hub: TestClient, built: list[Built], case: str, cut, mend, *, seconds: float
) -> Account:
    """Let records flow, cut comms for ``seconds``, restore them, and take the account."""
    account = Account(case)
    _until(lambda: _link(hub)["state"] == "linked" and _link(hub)["sent"] >= 6, 20, "linked")
    time.sleep(0.6)
    account.cut_at = time.monotonic()
    cut()
    while time.monotonic() - account.cut_at < seconds:
        account.during.append(_link(hub))
        time.sleep(0.2)
    account.mended_at, account.mended_wall = time.monotonic(), datetime.now(UTC)
    sent_when_mended = _link(hub)["sent"]
    mend()
    _until(lambda: _link(hub)["sent"] > sent_when_mended, 15, "the link sends again")
    account.resumed_after = time.monotonic() - account.mended_at
    time.sleep(0.8)  # a little of what is new, after what waited
    upto = len(built)
    account.built = built[:upto]
    last = account.built[-1].record_id
    _until(lambda: any(r.record_id == last for r in _hub_records(hub)), 15, "the last arrives")
    account.at_the_hub = list(_hub_records(hub))
    account.link = _link(hub)
    print("\n" + account.said())
    return account


def _first_arrivals(account: Account) -> list[str]:
    """The record ids the hub holds, in the order each first arrived."""
    seen: dict[str, None] = {}
    for record in account.at_the_hub:
        seen.setdefault(record.record_id, None)
    return list(seen)


def _holds(account: Account, *, twice_allowed: bool = False) -> None:
    """The account every case must give, whatever cut comms."""
    built = [b.record_id for b in account.built]
    arrived = [r for r in _first_arrivals(account) if r in set(built)]
    # complete, and in the order built: what waited went up first, then what is new
    assert arrived == built, "the hub does not hold every record, in the order it was built"
    twice = len(account.at_the_hub) - len({r.record_id for r in account.at_the_hub})
    assert twice == 0 or twice_allowed, f"{twice} records are at the hub twice"
    assert account.link["dropped_full"] == 0 and account.link["state"] == "linked"
    # each signal's records reach the hub in the order of the times they were read
    by_signal: dict[str, list[datetime]] = {}
    for record in account.at_the_hub:
        signal = record.source.tag_path.rsplit("/", 1)[-1]
        by_signal.setdefault(signal, []).append(record.timestamp.source_time)
    for signal, times in by_signal.items():
        assert times == sorted(times) or twice_allowed, f"{signal} arrived out of time order"
    counts = [r.value.raw for r in account.at_the_hub if r.source.tag_path.endswith(COUNT)]
    assert counts == sorted(counts) or twice_allowed, "the count went backwards at the hub"
    # a record that waited keeps the time it was read; the hub's receipt time shows the delay
    waited = {b.record_id for b in account.built if account.cut_at + 0.5 < b.at < account.mended_at}
    assert waited, "no record was built while comms were lost: the case proved nothing"
    for record in account.at_the_hub:
        if record.record_id in waited:
            assert record.timestamp.source_time < account.mended_wall
            assert record.timestamp.ingestion_time > account.mended_wall


def _stored_while_cut(account: Account, *, cause: str) -> None:
    """While comms were lost the module said so, and what it built waited."""
    late = account.during[len(account.during) // 2 :]  # after the loss was noticed
    assert late and all(s["state"] in ("unreachable", "refused") for s in late), [
        s["state"] for s in late
    ]
    assert cause in late[-1]["last_failure"], late[-1]["last_failure"]
    assert late[-1]["waiting"] > late[0]["waiting"] > 0, "what was built did not pile up"
    assert late[-1]["sent"] == late[0]["sent"], "something was counted as sent while cut"
    assert account.resumed_after is not None and account.resumed_after < 5.0


def test_the_hub_goes_down_and_comes_back(stand) -> None:
    machine, breaker, hub, built, _ = stand()
    with machine, breaker, hub:
        account = _outage(
            hub, built, "hub down", lambda: breaker.cut("refused"), breaker.mend, seconds=2.5
        )
    _stored_while_cut(account, cause="UNAVAILABLE")
    _holds(account)
    assert account.link["registrations"] == 1  # the session stood; nothing was registered again


def test_the_wire_goes_silent_and_recovers(stand) -> None:
    """No reset and no refusal: the link's own deadline is what notices."""
    machine, breaker, hub, built, _ = stand()
    with machine, breaker, hub:
        account = _outage(
            hub, built, "silent wire", lambda: breaker.cut("silent"), breaker.mend, seconds=3.0
        )
    _stored_while_cut(account, cause="the hub gave no answer to")
    _holds(account, twice_allowed=True)  # a call cut in mid-air may have reached the hub


def test_the_hub_forgets_the_session(stand) -> None:
    """A hub that restarted knows no session. The module registers again and loses nothing."""
    machine, breaker, hub, built, site = stand()
    with machine, breaker, hub:
        sessions = hub.app.state.grpc_server._servicer._sessions
        account = _outage(hub, built, "hub restart", sessions.clear, lambda: None, seconds=1.5)
        # The line's check holds the two ends together on the session the link holds now. It
        # once compared the link's whole life with the new session and raised a false alarm.
        said = line_check.stage_2(over(hub), site=site, wait=20, window=3)
        assert said.startswith("stage 2 holds"), said
    assert account.link["registrations"] == 2
    assert "SESSION_UNKNOWN" in account.link["last_failure"]
    built_ids = [b.record_id for b in account.built]
    arrived = [r for r in _first_arrivals(account) if r in set(built_ids)]
    assert arrived == built_ids and account.link["dropped_full"] == 0


def test_a_link_that_flaps(stand) -> None:
    machine, breaker, hub, built, _ = stand()
    with machine, breaker, hub:
        _until(lambda: _link(hub)["state"] == "linked" and _link(hub)["sent"] >= 6, 20, "linked")
        for _ in range(3):
            breaker.cut("refused")
            time.sleep(0.7)
            breaker.mend()
            time.sleep(0.7)
        account = _outage(
            hub, built, "flapping", lambda: breaker.cut("refused"), breaker.mend, seconds=1.5
        )
    _holds(account)
    assert account.link["failures"] >= 2 and account.link["registrations"] == 1


def test_an_outage_that_outlasts_the_buffer(stand) -> None:
    """The oldest of what waited is dropped and counted; everything else arrives, in order."""
    machine, breaker, hub, built, _ = stand(limit=8)  # room for the six first values
    with machine, breaker, hub:
        account = _outage(
            hub, built, "full buffer", lambda: breaker.cut("refused"), breaker.mend, seconds=6.0
        )
    dropped = account.link["dropped_full"]
    assert dropped > 0, "the outage did not outlast a buffer of eight"
    built_ids = [b.record_id for b in account.built]
    arrived = [r for r in _first_arrivals(account) if r in set(built_ids)]
    missing = [r for r in built_ids if r not in set(arrived)]
    assert len(missing) == dropped, f"{len(missing)} records are not at the hub; {dropped} counted"
    assert arrived == [r for r in built_ids if r not in set(missing)]  # the rest, in order
    # It was the oldest of what waited that went: one unbroken run, in the order built,
    # beginning with what was at the hub or newly built when comms were lost.
    first = built_ids.index(missing[0])
    shape = "".join(
        ("x" if b.record_id in set(missing) else "-") + ("|" if b.at < account.cut_at else "")
        for b in account.built
    )  # in the order built: x dropped, - arrived, | built before the cut
    assert missing == built_ids[first : first + len(missing)], (
        f"the dropped are not one run: {shape}"
    )
    assert account.built[first].at > account.cut_at - 1.5, "a record from before the outage went"
    assert account.link["offered"] >= len(built_ids)
    assert account.link["sent"] + account.link["waiting"] + dropped == account.link["offered"]
