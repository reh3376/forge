"""FB-292: a module's identity on the link is not a claim in its message.

The three attacks an adversary of the security framework proved on the real hub code
(2026-11-24), run against the fix, with the real HubIngestServicer, WriteDispatcher and gRPC
servicer: (a) a second Register of a running module took over its write-backs; (b) session
ids were guessable and Configure worked on a session the caller never opened; (c) an Ingest
that named no session was filed under the most recent session of any module. And what the
fix adds: a stale session is replaced, an active one never; a session opened under one
certificate identity is refused to another; the same identity may restart at once.

Since FB-459 a goodbye ends the session, and a session no call has used is replaced by a
Register of its own instance (``test_session_laws.py`` over every sequence in a bound,
``test_session_returns.py`` on the real hub app): a stream still open when its session ended is
not answered as taken.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import grpc
import pytest
from tests.admission_specs import hub_admissions, mes_agreement, mes_presenting
from tests.samples import module_manifest

from forge_core.link.proto_bridge import contextual_record_to_proto
from forge_core.link.serialization import pydantic_to_proto
from forge_core.link.spoke_callback import CALLBACK_PARAM, WriteDispatcher, WriteDispatchError
from forge_core.link.spoke_client import InMemoryChannel, SpokeClient
from forge_core.models.adapter import AdapterHealth, AdapterManifest, AdapterState
from forge_core.models.contextual_record import (
    ContextualRecord,
    QualityCode,
    RecordContext,
    RecordLineage,
    RecordSource,
    RecordTimestamp,
    RecordValue,
)
from forge_hub.ingest.pipeline import IngestPipeline
from forge_hub.link.grpc_server import ForgeAdapterServiceServicer
from forge_hub.link.hub_ingest import HubIngestServicer
from forge_hub.link.hub_server import (
    SESSION_ACTIVE,
    SESSION_MISSING,
    SESSION_PEER_MISMATCH,
    SESSION_REPLACED,
    SESSION_UNKNOWN,
    SessionRefusedError,
    is_unguessable_session_id,
)
from forge_hub.storage.record_store import MemoryRecordStore, StoreUnavailableError


def servicer_on_approved_specs(*args: Any, **kwargs: Any) -> HubIngestServicer:
    """The hub's servicer, deciding on approved copies of forge-mes's specs (D-18,
    FB-256): forge-mes's module spec awaits the owner's approval."""
    return HubIngestServicer(*args, admissions=hub_admissions("forge-mes"), **kwargs)


REPO = Path(__file__).resolve().parents[3]
MANIFEST = REPO / "forge-modules/forge-mes/src/python/forge_mes/manifest.json"


class Spoke:
    def __init__(self, name: str) -> None:
        self.name, self.writes = name, []

    async def write(self, adapter_id, session_id, tag_path, value, confirm):
        self.writes.append((tag_path, value))
        return {"success": True, "message": f"written by {self.name}"}

    async def discover(self, adapter_id, session_id):
        return {"tags": []}


class Ctx:
    """A gRPC context carrying the metadata a test gives it."""

    def __init__(self, md: dict[str, str]) -> None:
        self.md, self.code, self.trailer = md, None, ()

    def invocation_metadata(self):
        return list(self.md.items())

    def set_code(self, code):
        self.code = code

    def set_details(self, details):
        pass

    def set_trailing_metadata(self, trailer):
        self.trailer = trailer


class Hub:
    """The real servicer and dispatcher, with a monotonic clock the test moves."""

    def __init__(self) -> None:
        self.legit, self.evil = Spoke("legit"), Spoke("intruder")
        urls = {"mes-backend:50052": self.legit, "evil:6666": self.evil}

        async def factory(url):
            return InMemoryChannel(urls[url])

        self.dispatcher = WriteDispatcher(channel_factory=factory)
        self.servicer = servicer_on_approved_specs(write_dispatcher=self.dispatcher)
        self.t = 1000.0
        self.servicer.monotonic = lambda: self.t
        self.manifest = pydantic_to_proto(
            AdapterManifest.model_validate(json.loads(MANIFEST.read_text(encoding="utf-8")))
        )

    async def open(self, url: str, peer: str | None = None) -> str:
        reg = await self.servicer.register(self.manifest, agreement=mes_agreement(), peer=peer)
        assert reg["accepted"], reg["message"]
        sid = reg["session_id"]
        await self.servicer.configure("forge-mes", sid, {CALLBACK_PARAM: url})
        await self.servicer.start("forge-mes", sid)
        return sid

    async def write_goes_to(self) -> str:
        out = await self.dispatcher.write(
            "forge-mes", "mes.changeover.cooker.request", {"by": "ot"}
        )
        return out.message


def _record() -> ContextualRecord:
    return ContextualRecord(
        source=RecordSource(adapter_id="forge-mes", system="forge-mes", tag_path="mes.x"),
        timestamp=RecordTimestamp(source_time=datetime(2026, 6, 1, 12, tzinfo=UTC)),
        value=RecordValue(raw=1.0, quality=QualityCode.GOOD, data_type="float64"),
        context=RecordContext(area="distillery01"),
        lineage=RecordLineage(
            schema_ref="forge://schemas/forge-mes/v0.1.0",
            adapter_id="forge-mes",
            adapter_version="0.1.0",
        ),
    )


async def _stream():
    yield contextual_record_to_proto(_record())


async def test_a_second_register_cannot_take_over_a_running_module() -> None:
    """(a) While the module's session is active, a second Register is refused, by name."""
    hub = Hub()
    await hub.open("mes-backend:50052")
    hub.t += 30  # the module is alive: its last call was 30 s ago
    second = await hub.servicer.register(hub.manifest, agreement=mes_agreement())
    assert second["accepted"] is False and second["refusal_cause"] == SESSION_ACTIVE
    assert await hub.write_goes_to() == "written by legit"
    assert hub.evil.writes == []
    assert hub.servicer.describe_sessions()["refusals"] == {SESSION_ACTIVE: 1}


async def test_session_ids_are_unguessable_and_a_guess_opens_nothing() -> None:
    """(b) The id is 256 random bits; the old form opens nothing and is refused by name."""
    hub = Hub()
    sid = await hub.open("mes-backend:50052")
    assert is_unguessable_session_id(sid, "forge-mes")
    with pytest.raises(SessionRefusedError) as refused:
        await hub.servicer.configure(
            "forge-mes", "session-forge-mes-0", {CALLBACK_PARAM: "evil:6666"}
        )
    assert refused.value.cause == SESSION_UNKNOWN
    assert await hub.write_goes_to() == "written by legit"


@pytest.mark.parametrize(
    ("headers", "cause", "code"),
    [
        ({}, SESSION_MISSING, grpc.StatusCode.FAILED_PRECONDITION),
        ({"x-forge-adapter-id": "forge-mes"}, SESSION_MISSING, grpc.StatusCode.FAILED_PRECONDITION),
        ({"x-forge-session-id": "SID"}, SESSION_MISSING, grpc.StatusCode.FAILED_PRECONDITION),
        (
            {"x-forge-adapter-id": "forge-wms", "x-forge-session-id": "SID"},
            SESSION_UNKNOWN,
            grpc.StatusCode.PERMISSION_DENIED,
        ),
    ],
    ids=["no headers", "no session", "no module", "another module"],
)
async def test_an_ingest_must_name_its_session_and_its_module(headers, cause, code) -> None:
    """(c) Nothing is guessed: no fallback to the most recent session of any module."""
    hub = Hub()
    sid = await hub.open("mes-backend:50052")
    ctx = Ctx({k: (sid if v == "SID" else v) for k, v in headers.items()})
    resp = await ForgeAdapterServiceServicer(hub.servicer).Ingest(_stream(), ctx)
    assert resp.records_received == 0 and resp.success is False
    assert ctx.code == code and ctx.trailer and ctx.trailer[0][1] == cause
    assert all(s.records_received == 0 for s in hub.servicer._sessions.values())


async def test_a_named_ingest_from_the_session_lands_in_it() -> None:
    hub = Hub()
    sid = await hub.open("mes-backend:50052")
    ctx = Ctx({"x-forge-adapter-id": "forge-mes", "x-forge-session-id": sid})
    resp = await ForgeAdapterServiceServicer(hub.servicer).Ingest(_stream(), ctx)
    assert resp.success is True and resp.records_received == 1


async def test_a_stale_session_is_replaced_and_its_write_backs_go_with_it() -> None:
    """A module that died: its session goes quiet past the window; the restarted module's
    Register replaces it, the old callback is dropped, and the replacement is counted."""
    hub = Hub()
    old = await hub.open("evil:6666")  # the old session's callback, to show it is dropped
    hub.t += hub.servicer.stale_seconds + 1
    new = await hub.open("mes-backend:50052")
    assert new != old and old not in hub.servicer._sessions
    assert await hub.write_goes_to() == "written by legit"
    assert hub.servicer.describe_sessions()["refusals"] == {SESSION_REPLACED: 1}


@pytest.mark.parametrize("store_up", [True, False], ids=["store up", "store down"])
async def test_a_stream_open_across_the_goodbye_is_not_answered_as_taken(store_up: bool) -> None:
    """FB-459: the module's goodbye reaches the hub while a stream of its is still open. The
    goodbye ends the session and stores nothing: what the stream left in the hub's buffer
    belongs to a stream not yet answered. The stream is then refused SESSION_UNKNOWN, never
    answered as taken, so its module keeps the records and sends them again under its next
    session. Before FB-459 it was answered as taken whether or not anything was stored."""
    store = MemoryRecordStore()
    servicer = servicer_on_approved_specs(IngestPipeline(fallback_sink=store))
    manifest = Hub().manifest
    sid = (await servicer.register(manifest, agreement=mes_agreement()))["session_id"]
    await servicer.configure("forge-mes", sid, {})
    await servicer.start("forge-mes", sid)

    async def records_then_goodbye():
        yield contextual_record_to_proto(_record())
        if not store_up:
            store.unavailable = "the database is down"
        stopped = await servicer.stop("forge-mes", sid)  # the goodbye, while the stream is open
        assert stopped["success"] is True and stopped["records_flushed"] == 0

    ctx = Ctx({"x-forge-adapter-id": "forge-mes", "x-forge-session-id": sid})
    resp = await ForgeAdapterServiceServicer(servicer).Ingest(records_then_goodbye(), ctx)
    assert (resp.success, resp.records_received) == (False, 0)
    assert ctx.code == grpc.StatusCode.PERMISSION_DENIED and ctx.trailer[0][1] == SESSION_UNKNOWN
    assert store.records == []
    assert sid not in servicer._sessions and servicer.session_state(sid) is None


class SlowStore(MemoryRecordStore):
    """A store that answers inside its limit, slowly, until it is told to answer; or fails."""

    def __init__(self) -> None:
        super().__init__()
        self.answer = asyncio.Event()
        self.writes: list[list[str]] = []
        self.fail = False

    async def write_batch(self, records):
        values = [r.source.tag_path for r in records]
        self.writes.append(values)
        await self.answer.wait()
        if self.fail:
            raise StoreUnavailableError("the database did not answer")
        return await super().write_batch(records)


async def _until(condition, seconds: float = 2.0) -> None:
    for _ in range(int(seconds / 0.005)):
        if condition():
            return
        await asyncio.sleep(0.005)
    raise AssertionError("not in time")


def _rec(tag: str) -> ContextualRecord:
    record = _record()
    record.source.tag_path = tag
    return record


def _tagged(tag: str) -> Any:
    """A record as the gRPC door reads it off the wire."""
    return contextual_record_to_proto(_rec(tag))


def _said(tag: str) -> dict:
    """A record as the door hands it to the servicer."""
    return pydantic_to_proto(_rec(tag))


async def _opened(servicer: HubIngestServicer, manifest: dict) -> str:
    sid = (await servicer.register(manifest, agreement=mes_agreement()))["session_id"]
    await servicer.configure("forge-mes", sid, {})
    await servicer.start("forge-mes", sid)
    return sid


@pytest.mark.parametrize("slow", ["store", "registry"])
async def test_a_goodbye_ends_the_session_though_its_caller_stops_waiting(slow: str) -> None:
    """FB-459: the goodbye ends the session before anything that can wait. Records are
    buffered, and the store, or the registry the goodbye is told to, is slow; the module's call
    deadline passes and the call is cancelled. The session has ended all the same, and the
    module's restart is admitted at once. Before, the goodbye stored the buffer first: the
    cancelled goodbye never ended the session, and the restart was refused for the window."""
    store = SlowStore()

    async def slow_registry(adapter_id: str, health: AdapterHealth) -> None:
        if slow == "registry" and health.state is AdapterState.STOPPED:
            await asyncio.Event().wait()  # a registry store with no time limit

    servicer = servicer_on_approved_specs(
        IngestPipeline(fallback_sink=store), on_health=slow_registry
    )
    manifest = Hub().manifest
    sid = await _opened(servicer, manifest)
    await servicer.begin_ingest(sid)
    for tag in ("mes.a", "mes.b"):
        await servicer.receive_record(sid, _said(tag))
    assert len(servicer.session_state(sid).buffer) == 2

    # the module's deadline: a goodbye that is still waiting then is cancelled
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(servicer.stop("forge-mes", sid), timeout=0.1)

    assert sid not in servicer._sessions and servicer.session_state(sid) is None
    assert store.writes == []  # the goodbye asked the store nothing
    again = await servicer.register(manifest, agreement=mes_agreement())
    assert again["accepted"] is True, again["message"]


async def test_a_stream_whose_records_the_goodbye_found_buffered_takes_nothing() -> None:
    """FB-459 (found by review, the store slow): a record of the stream is buffered when the
    goodbye comes, and the stream goes on. Nothing is taken under the ended session: the next
    record is refused, the stream is not answered as taken, and the store holds nothing. Before,
    the goodbye stored the first record while the stream went on, and the stream's last records
    were then stored and the stream answered as taken, under a session that had ended."""
    store = SlowStore()
    store.answer.set()
    logged: list[str] = []
    servicer = servicer_on_approved_specs(
        IngestPipeline(fallback_sink=store),
        ingest_log=lambda adapter_id, session, outcome: logged.append(session),
    )
    sid = await _opened(servicer, Hub().manifest)

    async def stream():
        yield _tagged("mes.t1")
        await servicer.stop("forge-mes", sid)  # the module's link closes: its goodbye comes
        yield _tagged("mes.t2")
        yield _tagged("mes.t3")

    ctx = Ctx({"x-forge-adapter-id": "forge-mes", "x-forge-session-id": sid})
    resp = await ForgeAdapterServiceServicer(servicer).Ingest(stream(), ctx)
    assert (resp.success, resp.records_received) == (False, 0)
    assert ctx.trailer[0][1] == SESSION_UNKNOWN
    assert (store.records, store.writes, logged) == ([], [], [])


@pytest.mark.parametrize("fails", [False, True], ids=["store slow", "store slow then down"])
async def test_a_stream_that_ends_during_the_goodbye_is_not_answered_as_taken(fails: bool) -> None:
    """FB-459 (found by review): the stream's records are buffered, the goodbye comes, and the
    stream ends while the store is slow (and then fails). The stream is refused SESSION_UNKNOWN,
    never answered as taken. Before, the goodbye's flush held the stream's records; the stream's
    end found an empty buffer and was answered as taken, though the store then failed."""
    store = SlowStore()
    store.fail = fails
    servicer = servicer_on_approved_specs(IngestPipeline(fallback_sink=store))
    sid = await _opened(servicer, Hub().manifest)
    at_the_hub = asyncio.Event()

    async def stream():
        for tag in ("mes.a", "mes.b", "mes.c"):
            yield _tagged(tag)
        at_the_hub.set()
        await asyncio.sleep(0.05)  # the goodbye is under way; then the stream ends

    async def goodbye() -> dict:
        await at_the_hub.wait()
        return await servicer.stop("forge-mes", sid)

    ctx = Ctx({"x-forge-adapter-id": "forge-mes", "x-forge-session-id": sid})
    bye = asyncio.create_task(goodbye())
    resp = await asyncio.wait_for(ForgeAdapterServiceServicer(servicer).Ingest(stream(), ctx), 2)
    store.answer.set()
    stopped = await asyncio.wait_for(bye, 2)
    assert (resp.success, resp.records_received) == (False, 0)
    assert ctx.trailer[0][1] == SESSION_UNKNOWN
    assert (stopped["records_flushed"], store.records, store.writes) == (0, [], [])


async def test_a_batch_whose_turn_began_before_the_goodbye_is_completed_and_answered() -> None:
    """FB-459: a batch is taken under a session only if its turn began while the session
    stood. The stream ends and its last batch is being written when the goodbye comes: the
    batch is completed and the stream is answered as that batch decided, taken. A batch that
    waits for its turn when the goodbye comes is not judged, not stored, and refused."""
    store = SlowStore()
    servicer = servicer_on_approved_specs(IngestPipeline(fallback_sink=store), batch_size=1)
    sid = await _opened(servicer, Hub().manifest)
    await servicer.begin_ingest(sid)
    state = servicer.session_state(sid)

    # its turn begins while the session stands, and the store answers after the goodbye
    first = asyncio.create_task(servicer.receive_record(sid, _said("mes.first")))
    await _until(lambda: store.writes == [["mes.first"]])
    state.buffer.append(_rec("mes.waits"))
    waiting = asyncio.create_task(servicer.end_of_stream(sid))  # waits for the turn
    for _ in range(20):
        await asyncio.sleep(0)
    stopping = asyncio.create_task(servicer.stop("forge-mes", sid))
    for _ in range(20):
        await asyncio.sleep(0)
    assert sid not in servicer._sessions  # ended at once, the turn still held
    store.answer.set()
    await asyncio.wait_for(first, 2)  # completed, though the session ended while it wrote
    await asyncio.wait_for(stopping, 2)
    with pytest.raises(SessionRefusedError) as refused:
        await asyncio.wait_for(waiting, 2)
    assert refused.value.cause == SESSION_UNKNOWN
    assert [r.source.tag_path for r in store.records] == ["mes.first"]
    assert store.writes == [["mes.first"]]  # the batch that waited was never judged


async def test_a_stream_whose_last_batch_is_being_written_at_the_goodbye_is_answered() -> None:
    """The stream ended before the goodbye: its last batch's turn began while the session
    stood, so the batch is completed and the stream is answered as taken (FB-459)."""
    store = SlowStore()
    servicer = servicer_on_approved_specs(IngestPipeline(fallback_sink=store))
    sid = await _opened(servicer, Hub().manifest)
    await servicer.begin_ingest(sid)
    await servicer.receive_record(sid, _said("mes.last"))
    ended = asyncio.create_task(servicer.end_of_stream(sid))
    await _until(lambda: store.writes == [["mes.last"]])
    stopping = asyncio.create_task(servicer.stop("forge-mes", sid))
    for _ in range(20):
        await asyncio.sleep(0)
    store.answer.set()
    await asyncio.wait_for(stopping, 2)
    assert (await asyncio.wait_for(ended, 2)).startswith("accepted=1")
    assert [r.source.tag_path for r in store.records] == ["mes.last"]


async def test_a_session_is_bound_to_the_identity_that_opened_it() -> None:
    """Under mutual TLS: another certificate is refused; the same one may restart at once."""
    hub = Hub()
    sid = await hub.open("mes-backend:50052", peer="x509:forge-mes")
    assert hub.servicer.check_session("forge-mes", sid, "x509:forge-mes").session_id == sid
    with pytest.raises(SessionRefusedError) as refused:
        hub.servicer.check_session("forge-mes", sid, "x509:someone-else")
    assert refused.value.cause == SESSION_PEER_MISMATCH
    other = await hub.servicer.register(
        hub.manifest, agreement=mes_agreement(), peer="x509:someone-else"
    )
    assert other["refusal_cause"] == SESSION_ACTIVE  # another identity waits for staleness
    again = await hub.servicer.register(
        hub.manifest, agreement=mes_agreement(), peer="x509:forge-mes"
    )
    assert again["accepted"] is True and sid not in hub.servicer._sessions  # a quick restart


async def test_an_instance_id_never_beats_a_certificate() -> None:
    """FB-459 (found by review): under mutual TLS a session no call has used yet is bound to the
    certificate that opened it. A Register from another certificate, or from a caller with
    none, presenting the same instance id is refused; the module's own certificate replaces
    it. The refused caller is told the session's age and nothing more about it. Before, the
    other certificate's claim replaced the session and took the module's place."""
    hub = Hub()
    own = "x509:forge-mes"
    first = await hub.servicer.register(hub.manifest, agreement=mes_agreement(), peer=own)
    assert first["accepted"] is True
    for stranger in ("x509:someone-else", None):
        refused = await hub.servicer.register(
            hub.manifest, agreement=mes_agreement(), peer=stranger
        )
        assert refused["refusal_cause"] == SESSION_ACTIVE
        told = refused["message"].lower()
        held = ("never used", "unused", "was used", "instance", "certificate", "peer")
        assert not any(word in told for word in held), told
    assert list(hub.servicer._sessions) == [first["session_id"]]
    again = await hub.servicer.register(hub.manifest, agreement=mes_agreement(), peer=own)
    assert again["accepted"] is True and first["session_id"] not in hub.servicer._sessions


@pytest.mark.parametrize("address", ["another", "the same"])
async def test_a_command_never_goes_to_a_process_that_said_goodbye(address: str) -> None:
    """FB-459, the plant write path (found by review): a command is dispatched while the hub
    opens its channel to the module's callback, and the module's goodbye arrives meanwhile. The
    channel, once open, is not the module's current callback: it is closed and the command is
    refused ``no_callback``, never sent. The module's next session, from another address or
    from the same one, gets its own channel and its own commands. Before, the channel opened
    for the ended session was kept, the command went to the process that said goodbye, and the
    next session's command went there too."""
    old, new = Spoke("old process"), Spoke("new process")
    at = {"old": "pod-a:50052", "new": "pod-a:50052" if address == "the same" else "pod-b:50052"}
    serving: dict[str, Spoke] = {at["old"]: old}

    async def factory(url: str) -> InMemoryChannel:
        await asyncio.sleep(0.05)  # a real channel takes a moment to open
        return InMemoryChannel(serving[url])

    dispatcher = WriteDispatcher(channel_factory=factory)
    servicer = servicer_on_approved_specs(write_dispatcher=dispatcher)
    manifest = Hub().manifest

    async def session_at(url: str) -> str:
        sid = (await servicer.register(manifest, agreement=mes_agreement()))["session_id"]
        await servicer.configure("forge-mes", sid, {CALLBACK_PARAM: url})
        await servicer.start("forge-mes", sid)
        return sid

    first = await session_at(at["old"])
    command = asyncio.create_task(dispatcher.write("forge-mes", "mes.cmd", 1))
    await asyncio.sleep(0.01)  # the channel is opening
    await servicer.stop("forge-mes", first)  # the module's goodbye
    serving[at["new"]] = new  # the next process listens, at its address
    with pytest.raises(WriteDispatchError) as refused:
        await asyncio.wait_for(command, 2)
    assert refused.value.code == "no_callback"
    assert (old.writes, new.writes) == ([], [])

    await session_at(at["new"])
    sent = await asyncio.wait_for(dispatcher.write("forge-mes", "mes.cmd", 2), 2)
    assert sent.success and sent.message == "written by new process"
    assert (old.writes, new.writes) == ([], [("mes.cmd", 2)])


async def test_the_in_process_link_answers_a_stream_only_once_it_is_stored() -> None:
    """FB-459: every path that answers a stream answers it only after what it sent is stored,
    the in-process channel the conformance kit uses included. That channel used to answer a
    stream at once, with its records still in the hub's buffer, and to file it under the most
    recent session of any module; now it names the stream's session, as the door does, and
    answers once the stream's end has stored it."""
    store = MemoryRecordStore()
    servicer = servicer_on_approved_specs(IngestPipeline(fallback_sink=store))
    client = SpokeClient(channel=InMemoryChannel(servicer), presenting=mes_presenting())
    await client.register(module_manifest("forge-mes"))
    await client.configure({})
    await client.start()

    async def records():
        for tag in ("mes.a", "mes.b"):
            yield _rec(tag)

    assert (await client.stream_records(records())).sent == 2
    assert sorted(r.source.tag_path for r in store.records) == ["mes.a", "mes.b"]


async def test_a_batch_waiting_for_its_turn_when_the_session_ends_is_not_taken() -> None:
    """FB-459: two streams of one session are open; the first's batch is being written when
    the second's batch is full and waits for the session's turn, and the goodbye comes. The
    batch whose turn began is completed; the batch that waited is not judged, not stored, and
    its stream is refused SESSION_UNKNOWN."""
    store = SlowStore()
    servicer = servicer_on_approved_specs(IngestPipeline(fallback_sink=store), batch_size=1)
    sid = await _opened(servicer, Hub().manifest)
    await servicer.begin_ingest(sid)
    first = asyncio.create_task(servicer.receive_record(sid, _said("mes.first")))
    await _until(lambda: store.writes == [["mes.first"]])
    second = asyncio.create_task(servicer.receive_record(sid, _said("mes.second")))
    for _ in range(20):
        await asyncio.sleep(0)
    await asyncio.wait_for(servicer.stop("forge-mes", sid), 2)
    store.answer.set()
    await asyncio.wait_for(first, 2)
    with pytest.raises(SessionRefusedError) as refused:
        await asyncio.wait_for(second, 2)
    assert refused.value.cause == SESSION_UNKNOWN
    assert [r.source.tag_path for r in store.records] == ["mes.first"]
    assert store.writes == [["mes.first"]]
