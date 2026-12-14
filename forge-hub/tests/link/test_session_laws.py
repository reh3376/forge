"""The laws of a module's session on its hub, over every sequence in a bound (FB-459).

D-15 T-4 as amended (one session per module id; a session belongs to an instance; a second
instance is refused and recorded) and T-8 (a goodbye on proper shutdown), FB-292 and FB-459:

* **Law 1.** At most one session per module id exists, always.
* **Law 2.** A Register is refused ``SESSION_ACTIVE`` exactly when the module has a session that
  has not said goodbye, whose last call is inside the window, that is not the caller's own under
  mutual TLS, and that either has been used, or belongs to another instance, or is bound to
  another certificate: an unused session is replaced by a Register of the same instance, and of
  the same certificate identity when the session has one. In every other case it is admitted,
  and what it replaced is recorded, saying whether it was ever used.
* **Law 3.** After a session ends (a goodbye or a replacement), no batch begins to be taken
  under it and no command is sent to it: every call naming it is ``SESSION_UNKNOWN``, nothing
  is kept for it, and its write-back callback is gone. A batch whose turn began before the end
  is completed and answered as it was decided (by example: ``test_session_identity.py``).

Law 4 (what the hub answered as taken before the goodbye is stored) is the record store's
check, run unchanged: ``.claude/skills/verify-hub-record-store``.

**How.** The real :class:`HubIngestServicer` behind the real gRPC door
(:class:`ForgeAdapterServiceServicer`), with the real :class:`WriteDispatcher`, a monotonic clock
the test moves, and a call context that carries a peer's certificate identity as mutual TLS
gives it. The steps: a Register by instance ``a`` or ``b``, with no peer or with peer ``p`` or
``q``; a call on the newest session the hub opened, by its own peer (Configure, with a write-back
callback); an Ingest on the session opened before it; a goodbye on the newest session; time
passing to just under, or just over, the window since the last call. Every sequence of
``DEPTH`` steps (5 by default: 84,672 sequences, about 20 s; ``FORGE_SESSION_LAWS_DEPTH`` goes
deeper, 4 is the least that reaches every case). After every step the hub is compared with
:class:`Oracle`, which states the laws from the steps alone and shares no code with the
servicer; after the last, every call is made on every session that ended, and a command is
sent. The admission decision is made once per instance and reused: it is not these laws'
subject (``.claude/skills/verify-admission``). Six servicers that break a law must each be
caught.
"""

from __future__ import annotations

import asyncio
import itertools
import os
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import pytest
from tests.admission_specs import hub_admissions, mes_presenting
from tests.samples import module_manifest

from forge_core.clock import REFUSAL_CAUSE_HEADER
from forge_core.link.proto_bridge import contextual_record_to_proto, manifest_to_proto
from forge_core.link.spoke_callback import CALLBACK_PARAM, WriteDispatcher, WriteDispatchError
from forge_core.link.spoke_client import InMemoryChannel
from forge_core.models.contextual_record import (
    ContextualRecord,
    QualityCode,
    RecordLineage,
    RecordSource,
    RecordTimestamp,
    RecordValue,
)
from forge_core.proto_gen.forge.v1 import adapter_service_pb2 as service_msg
from forge_hub.admission import Admission, Admissions
from forge_hub.ingest.pipeline import IngestPipeline
from forge_hub.link.grpc_server import ForgeAdapterServiceServicer
from forge_hub.link.hub_ingest import HubIngestServicer
from forge_hub.link.hub_server import (
    SESSION_ACTIVE,
    SESSION_ENDED,
    SESSION_REPLACED,
    SESSION_UNKNOWN,
    AdapterSession,
)
from forge_hub.storage.record_store import MemoryRecordStore

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Iterator

MODULE = "forge-mes"
INSTANCES = ("a", "b")
PEERS = (None, "p", "q")
REGISTERS = tuple(f"reg {i} {p or '-'}" for i, p in itertools.product(INSTANCES, PEERS))
STEPS = (*REGISTERS, "use", "old", "bye", "under", "over")
DEPTH = int(os.environ.get("FORGE_SESSION_LAWS_DEPTH", "5"))
SEQUENCES = {3: 766, 4: 7970, 5: 84672, 6: 911760}
#: The window, as a hub runs with it unless told otherwise.
STALE = 90


# ---------------------------------------------------------------------------
# The laws, from the steps alone
# ---------------------------------------------------------------------------


@dataclass
class Opened:
    """A session the hub opened, as the laws see it."""

    instance: str
    peer: str | None
    last: float
    used: bool = False
    ended: str | None = None  # "goodbye" or "replaced"
    callback: bool = False


ENDED = {"goodbye": "said goodbye", "replaced": "was replaced", "": "stands"}


class Oracle:
    """What must be true after each step. It names no code of the hub."""

    def __init__(self) -> None:
        self.now = 0.0
        self.opened: list[Opened] = []
        self.refused = 0
        self.replaced = 0

    def standing(self) -> list[int]:
        return [k for k, s in enumerate(self.opened) if s.ended is None]

    def keeps_out(self, s: Opened, instance: str, peer: str | None) -> bool:
        """Law 2: the session keeps this Register out."""
        if s.ended is not None:
            return False  # it said goodbye, or was replaced: it is no session
        inside = self.now - s.last < STALE
        own = peer is not None and s.peer == peer
        # the instance id lets its own instance replace a session no call has used, and only
        # where no certificate binds that session to another caller
        claim = not s.used and s.instance == instance and (s.peer is None or s.peer == peer)
        return inside and not own and not claim

    def register(self, instance: str, peer: str | None) -> list[int] | None:
        """None when refused; otherwise the sessions it replaced."""
        if any(self.keeps_out(s, instance, peer) for s in self.opened):
            self.refused += 1
            return None
        replaced = self.standing()
        for k in replaced:
            self.opened[k].ended = "replaced"
        self.replaced += len(replaced)
        self.opened.append(Opened(instance, peer, self.now))
        return replaced

    def call(self, k: int, *, callback: bool = False) -> bool:
        """A call naming session ``k``: True when the hub knows it."""
        s = self.opened[k]
        if s.ended is not None:
            return False
        s.used, s.last = True, self.now
        s.callback = s.callback or callback
        return True

    def goodbye(self, k: int) -> bool:
        s = self.opened[k]
        if s.ended is not None:
            return False
        s.ended = "goodbye"
        return True

    def can(self, step: str) -> bool:
        if step in ("use", "bye"):
            return len(self.opened) >= 1
        if step == "old":
            return len(self.opened) >= 2
        return True


def sequences(depth: int) -> Iterator[tuple[str, ...]]:
    """Every sequence of that length in which each step can act."""

    def extend(prefix: tuple[str, ...], oracle: Oracle) -> Iterator[tuple[str, ...]]:
        if len(prefix) == depth:
            yield prefix
            return
        for step in STEPS:
            if oracle.can(step):
                after = Oracle()
                for done in (*prefix, step):
                    _apply(after, done)
                yield from extend((*prefix, step), after)

    yield from extend((), Oracle())


def _apply(oracle: Oracle, step: str) -> Any:
    if step.startswith("reg "):
        _, instance, peer = step.split()
        return oracle.register(instance, None if peer == "-" else peer)
    if step == "use":
        return oracle.call(len(oracle.opened) - 1, callback=True)
    if step == "old":
        return oracle.call(len(oracle.opened) - 2)
    if step == "bye":
        return oracle.goodbye(len(oracle.opened) - 1)
    oracle.now += STALE - 1 if step == "under" else STALE + 1
    return None


# ---------------------------------------------------------------------------
# The hub: the real servicer behind the real gRPC door
# ---------------------------------------------------------------------------


class Context:
    """What the gRPC door reads of a call's context, and what it answers into it: the peer's
    certificate identity as mutual TLS gives it, the call's metadata, the code and the trailer."""

    def __init__(self, peer: str | None, metadata: dict[str, str] | None = None) -> None:
        self._peer, self._metadata = peer, metadata or {}
        self.code: Any = None
        self.cause: str | None = None

    def auth_context(self) -> dict[str, list[bytes]]:
        return {"x509_subject_alternative_name": [self._peer.encode()]} if self._peer else {}

    def invocation_metadata(self) -> list[tuple[str, str]]:
        return list(self._metadata.items())

    def set_code(self, code: Any) -> None:
        self.code = code

    def set_details(self, details: str) -> None:
        pass

    def set_trailing_metadata(self, trailer: Any) -> None:
        self.cause = dict(trailer).get(REFUSAL_CAUSE_HEADER)


class OnceAnInstance(Admissions):
    """The hub's decision, made once for each instance and given again: the decision reads the
    specs at every Register, and it is not these laws' subject."""

    def __init__(self) -> None:
        admissions = hub_admissions(MODULE)
        super().__init__(admissions.specs, releases=admissions.releases)
        self._made: dict[str, Admission] = {}

    def admit(self, manifest: object, door: str, *, agreement: object) -> Admission:
        instance = str(getattr(agreement, "instance_id", ""))
        if instance not in self._made:
            self._made[instance] = super().admit(manifest, door, agreement=agreement)
        return self._made[instance]


class Spoke:
    """A module's write-back endpoint: it notes which session's callback a command reached."""

    def __init__(self, k: int, reached: list[int]) -> None:
        self.k, self.reached = k, reached

    async def write(self, adapter_id, session_id, tag_path, value, confirm):
        self.reached.append(self.k)
        return {"success": True, "message": "written"}


def _record() -> ContextualRecord:
    return ContextualRecord(
        source=RecordSource(adapter_id=MODULE, system=MODULE, tag_path="mes.x"),
        timestamp=RecordTimestamp(source_time=datetime(2026, 12, 13, 8, tzinfo=UTC)),
        value=RecordValue(raw=1.0, quality=QualityCode.GOOD, data_type="float64"),
        lineage=RecordLineage(
            schema_ref="forge://schemas/forge-mes/v0.1.0",
            adapter_id=MODULE,
            adapter_version="0.1.0",
        ),
    )


RECORD = contextual_record_to_proto(_record())
MANIFEST = manifest_to_proto(module_manifest(MODULE))
_PRESENTED: dict[str, dict[str, Any]] = {}


def _register_request(instance: str) -> service_msg.RegisterRequest:
    if instance not in _PRESENTED:
        _PRESENTED[instance] = mes_presenting(MODULE).wire() | {"instance_id": instance}
    wire = _PRESENTED[instance]
    return service_msg.RegisterRequest(
        manifest=MANIFEST,
        releases=[service_msg.ContractRelease(**item) for item in wire["releases"]],
        **{f: wire[f] for f in ("kind", "instance_id", "facts_spec_hash", "module_spec_hash")},
    )


async def _one_record() -> AsyncIterator[Any]:
    yield RECORD


class Hub:
    """One hub for one sequence."""

    def __init__(self, servicer_class: type[HubIngestServicer], admissions: Admissions) -> None:
        self.reached: list[int] = []

        async def channel_to(url: str) -> InMemoryChannel:
            return InMemoryChannel(
                Spoke(int(url.split(":")[0].removeprefix("spoke-")), self.reached)
            )

        self.dispatcher = WriteDispatcher(channel_factory=channel_to)
        self.store = MemoryRecordStore()
        self.servicer = servicer_class(
            IngestPipeline(fallback_sink=self.store),
            admissions=admissions,
            write_dispatcher=self.dispatcher,
        )
        self.now = 0.0
        self.servicer.monotonic = lambda: self.now
        self.servicer.stale_seconds = STALE  # the window the laws are written with
        self.door = ForgeAdapterServiceServicer(self.servicer)
        self.sids: list[str] = []
        self.peers: list[str | None] = []

    async def register(self, instance: str, peer: str | None) -> tuple[bool, str | None]:
        context = Context(peer)
        answer = await self.door.Register(_register_request(instance), context)
        if answer.accepted:
            self.sids.append(answer.session_id)
            self.peers.append(peer)
        return answer.accepted, context.cause

    async def configure(self, k: int, *, callback: bool) -> tuple[bool, str | None]:
        context = Context(self.peers[k])
        params = {CALLBACK_PARAM: f"spoke-{k}:1"} if callback else {}
        request = service_msg.ConfigureRequest(
            adapter_id=MODULE, session_id=self.sids[k], params=params
        )
        answer = await self.door.Configure(request, context)
        return answer.success, context.cause

    async def start(self, k: int) -> tuple[bool, str | None]:
        context = Context(self.peers[k])
        request = service_msg.StartRequest(adapter_id=MODULE, session_id=self.sids[k])
        answer = await self.door.Start(request, context)
        return answer.success, context.cause

    async def health(self, k: int) -> tuple[bool, str | None]:
        context = Context(self.peers[k])
        request = service_msg.HealthRequest(adapter_id=MODULE, session_id=self.sids[k])
        await self.door.Health(request, context)
        return context.cause is None, context.cause

    async def ingest(self, k: int) -> tuple[bool, str | None]:
        metadata = {"x-forge-adapter-id": MODULE, "x-forge-session-id": self.sids[k]}
        context = Context(self.peers[k], metadata)
        answer = await self.door.Ingest(_one_record(), context)
        return answer.success or answer.records_received > 0, context.cause

    async def stop(self, k: int) -> tuple[bool, str | None]:
        context = Context(self.peers[k])
        request = service_msg.StopRequest(adapter_id=MODULE, session_id=self.sids[k], graceful=True)
        answer = await self.door.Stop(request, context)
        return answer.success, context.cause

    def sessions(self) -> list[AdapterSession]:
        return [s for s in self.servicer._sessions.values() if s.adapter_id == MODULE]


# ---------------------------------------------------------------------------
# One sequence, compared after every step
# ---------------------------------------------------------------------------


async def play(
    steps: tuple[str, ...],
    servicer_class: type[HubIngestServicer] = HubIngestServicer,
    admissions: Admissions | None = None,
    seen: set[str] | None = None,
) -> str | None:
    """The first difference between the hub and the laws, told with the steps; None if none."""
    hub, oracle = Hub(servicer_class, admissions or OnceAnInstance()), Oracle()
    seen = seen if seen is not None else set()
    for n, step in enumerate(steps, start=1):
        told = f"after [{', '.join(steps[:n])}]"
        events_before = len(hub.servicer.session_events)
        counts_before = dict(hub.servicer.session_refusals)
        found = await _step(hub, oracle, step, events_before, counts_before, seen)
        found = found or _standing(hub, oracle)
        if found is not None:
            return f"{told}: {found}"
    found = await _every_call_on_what_ended(hub, oracle)
    if found is None:
        found = await _a_command(hub, oracle)
    return f"after [{', '.join(steps)}], then: {found}" if found is not None else None


async def _step(
    hub: Hub,
    oracle: Oracle,
    step: str,
    events_before: int,
    counts_before: dict[str, int],
    seen: set[str],
) -> str | None:
    if step.startswith("reg "):
        _, instance, peer_word = step.split()
        peer = None if peer_word == "-" else peer_word
        standing = oracle.standing()
        was = {k: (oracle.opened[k].used, oracle.opened[k].instance) for k in standing}
        replaced = oracle.register(instance, peer)
        accepted, cause = await hub.register(instance, peer)
        _classify_register(oracle, standing, was, instance, peer, replaced, seen)
        if accepted != (replaced is not None):
            law = "admitted" if replaced is not None else f"refused {SESSION_ACTIVE}"
            got = "admitted" if accepted else f"refused {cause}"
            return f"law 2: the Register was {got}; the law says {law}"
        new = hub.servicer.session_events[events_before:]
        if replaced is None:
            if cause != SESSION_ACTIVE or [e["cause"] for e in new] != [SESSION_ACTIVE]:
                return (
                    f"law 2: a refusal is told {cause!r} and recorded {[e['cause'] for e in new]}"
                )
            if new[0]["instance_id"] != instance:
                return f"law 2: the refusal is recorded under instance {new[0]['instance_id']!r}"
        else:
            if [e["cause"] for e in new] != [SESSION_REPLACED] * len(replaced):
                return f"law 2: {len(replaced)} replaced and recorded {[e['cause'] for e in new]}"
            for event, k in zip(new, replaced, strict=True):
                old_used, old_instance = was[k]
                said_never = "never used" in event["message"]
                if said_never == old_used or f"instance {old_instance}," not in event["message"]:
                    return (
                        f"law 2: the replacement of a session of instance {old_instance} "
                        f"({'used' if old_used else 'never used'}) is recorded as "
                        f"{event['message']!r}"
                    )
        counted = {
            SESSION_ACTIVE: oracle.refused,
            SESSION_REPLACED: oracle.replaced,
        }
        got_counts = {c: hub.servicer.session_refusals.get(c, 0) for c in counted}
        if got_counts != counted:
            return f"law 2: counted {got_counts}; the law says {counted}"
        return None
    if step in ("use", "old", "bye"):
        k = len(oracle.opened) - (2 if step == "old" else 1)
        ended = ENDED.get(oracle.opened[k].ended or "")
        if step == "use":
            known = oracle.call(k, callback=True)
            ok, cause = await hub.configure(k, callback=True)
        elif step == "old":
            known = oracle.call(k)
            ok, cause = await hub.ingest(k)
        else:
            known = oracle.goodbye(k)
            ok, cause = await hub.stop(k)
        if not known:
            seen.add(f"a call on a session that {ended}")
            if ok or cause != SESSION_UNKNOWN:
                return f"law 3: a call on a session that {ended} was answered {ok}, {cause!r}"
        elif not ok:
            return f"a call on the session that stands was refused {cause!r}"
        new = hub.servicer.session_events[events_before:]
        # a goodbye is recorded with its instance; no other call is
        goodbye = step == "bye" and known
        expected = [(SESSION_ENDED, oracle.opened[k].instance)] if goodbye else []
        if [(e["cause"], e["instance_id"]) for e in new] != expected:
            return f"the call is recorded {[(e['cause'], e['instance_id']) for e in new]}"
        if hub.servicer.session_refusals != counts_before:
            return f"a call changed the counts of refusals to {hub.servicer.session_refusals}"
        return None
    _apply(oracle, step)
    hub.now = oracle.now
    return None


def _classify_register(
    oracle: Oracle,
    standing: list[int],
    was: dict[int, tuple[bool, str]],
    instance: str,
    peer: str | None,
    replaced: list[int] | None,
    seen: set[str],
) -> None:
    """Which of the law's cases a Register met, for the test of the bound."""
    if replaced is None:
        caller = "a caller with a certificate" if peer is not None else "a caller with none"
        for k in standing:
            used, other = was[k]
            if used:
                kind = "a used session"
            elif other != instance:
                kind = "an unused session of another instance"
            else:
                kind = "an unused session of its instance, bound to another certificate"
            seen.add(f"refused: {kind}, {caller}")
        return
    if not standing:
        # only a goodbye leaves no session standing
        seen.add("admitted: the first" if len(oracle.opened) == 1 else "admitted: after a goodbye")
        return
    for k in replaced:
        used, _ = was[k]
        s = oracle.opened[k]
        if oracle.now - s.last >= STALE:
            seen.add(f"admitted: replacing a stale {'used' if used else 'unused'} session")
        elif peer is not None and s.peer == peer:
            seen.add(f"admitted: replacing its own peer's {'used' if used else 'unused'} session")
        else:
            seen.add("admitted: replacing its own instance's unused session")


def _standing(hub: Hub, oracle: Oracle) -> str | None:
    """Law 1, and law 3's 'nothing is kept for it', after every step."""
    sessions = hub.sessions()
    if len(sessions) > 1:
        return f"law 1: the module has {len(sessions)} sessions"
    got = {s.session_id for s in sessions}
    expected = {hub.sids[k] for k in oracle.standing()}
    if got - expected:
        extra = next(iter(got - expected))
        if extra not in hub.sids:
            return "law 2: a session stands that no Register was answered with"
        k = hub.sids.index(extra)
        return f"law 3: session {k}, which {ENDED[oracle.opened[k].ended or '']}, still stands"
    if expected - got:
        return "the session that stands is gone"
    held = set(hub.servicer._sessions)
    kept = {
        "ingest state": set(hub.servicer._state),
        "record queue": set(hub.servicer._record_queues),
    }
    for what, keys in kept.items():
        if keys != held:
            return f"law 3: an {what} is kept for a session that ended"
    target = hub.dispatcher.target_for(MODULE)
    with_callback = [k for k in oracle.standing() if oracle.opened[k].callback]
    if target is None and with_callback:
        return "the session that stands lost its write-back callback"
    if target is not None and [hub.sids.index(target.session_id)] != with_callback:
        return f"law 3: the write-back callback is session {hub.sids.index(target.session_id)}'s"
    return None


async def _every_call_on_what_ended(hub: Hub, oracle: Oracle) -> str | None:
    """Law 3: every call naming a session that ended is SESSION_UNKNOWN, and nothing is taken."""
    stored = len(hub.store.records)
    for k, s in enumerate(oracle.opened):
        if s.ended is None:
            continue
        calls = {
            "Configure": lambda k=k: hub.configure(k, callback=True),
            "Start": lambda k=k: hub.start(k),
            "Health": lambda k=k: hub.health(k),
            "Ingest": lambda k=k: hub.ingest(k),
            "Stop": lambda k=k: hub.stop(k),
        }
        for name, call in calls.items():
            ok, cause = await call()
            if ok or cause != SESSION_UNKNOWN:
                ended = ENDED[s.ended]
                return f"law 3: {name} on session {k}, which {ended}, was answered {ok}, {cause!r}"
    if len(hub.store.records) != stored:
        return "law 3: a record was taken under a session that ended"
    return None


async def _a_command(hub: Hub, oracle: Oracle) -> str | None:
    """Law 3: a command reaches the session that stands with a callback, and no other."""
    with_callback = [k for k in oracle.standing() if oracle.opened[k].callback]
    try:
        await hub.dispatcher.write(MODULE, "mes.x", 1)
    except WriteDispatchError:
        return f"no command was sent; session {with_callback[0]} stands" if with_callback else None
    if hub.reached != with_callback:
        return f"law 3: a command reached session {hub.reached}; the law says {with_callback}"
    return None


# ---------------------------------------------------------------------------
# The tests
# ---------------------------------------------------------------------------

#: The cases of the laws the bound must reach.
CASES = {
    "admitted: the first",
    "admitted: after a goodbye",
    "admitted: replacing a stale used session",
    "admitted: replacing a stale unused session",
    "admitted: replacing its own peer's used session",
    "admitted: replacing its own peer's unused session",
    "admitted: replacing its own instance's unused session",
    "refused: a used session, a caller with none",
    "refused: a used session, a caller with a certificate",
    "refused: an unused session of another instance, a caller with none",
    "refused: an unused session of another instance, a caller with a certificate",
    "refused: an unused session of its instance, bound to another certificate, a caller with none",
    (
        "refused: an unused session of its instance, bound to another certificate, a caller "
        "with a certificate"
    ),
    "a call on a session that said goodbye",
    "a call on a session that was replaced",
}


def test_every_sequence_keeps_the_laws() -> None:
    assert DEPTH >= 4, "the bound reaches every case of the laws from a depth of 4"

    async def every() -> tuple[int, set[str]]:
        admissions, seen, count = OnceAnInstance(), set(), 0
        for steps in sequences(DEPTH):
            count += 1
            found = await play(steps, admissions=admissions, seen=seen)
            assert found is None, found
        return count, seen

    count, seen = asyncio.run(every())
    assert count == SEQUENCES.get(DEPTH), (
        f"{count} sequences of {DEPTH} steps; {SEQUENCES.get(DEPTH)} were explored before. The "
        "steps or the laws changed: update SEQUENCES only after confirming the change was meant."
    )
    # the bound reaches every case of the laws
    assert seen == CASES, (
        f"not reached: {sorted(CASES - seen)}; not expected: {sorted(seen - CASES)}"
    )


def test_the_bound() -> None:
    """The steps are every Register (two instances, three peers), each call, a goodbye and both
    sides of the window; and the oracle refuses a Register exactly as law 2 is written."""
    assert len(STEPS) == 11 and len(REGISTERS) == len(INSTANCES) * len(PEERS)
    assert [len(list(sequences(d))) for d in (3, 4)] == [SEQUENCES[3], SEQUENCES[4]]
    oracle = Oracle()
    assert oracle.register("a", None) == [] and oracle.register("a", None) == [0]  # never used
    assert oracle.register("b", None) is None  # unused, of another instance
    oracle.call(1)
    assert oracle.register("a", None) is None  # used
    oracle.now += STALE - 1
    assert oracle.register("a", None) is None  # still inside the window
    oracle.now += 2
    assert oracle.register("b", "q") == [1]  # stale
    assert oracle.register("b", "q") == [2]  # its own peer
    oracle.goodbye(3)
    assert oracle.register("a", "p") == []  # after a goodbye
    assert oracle.register("a", "q") is None  # the instance id never beats a certificate
    assert oracle.register("a", None) is None  # nor does a caller with none
    assert oracle.register("a", "p") == [4]  # its own certificate


# ---- servicers that break a law: each must be caught -------------------------------------------


class KeepsAReplacedSession(HubIngestServicer):
    """Law 1: the session a Register replaced is put back."""

    async def on_session_replaced(self, session: AdapterSession) -> None:
        await super().on_session_replaced(session)
        self._sessions[session.session_id] = session


class AnyInstanceReplacesAnUnusedSession(HubIngestServicer):
    """Law 2: an unused session is replaced by a Register of any instance."""

    def _replaceable(
        self, session: AdapterSession, now: float, *, peer: str | None, instance_id: str | None
    ) -> str | None:
        if not session.used:
            return "never used"
        return super()._replaceable(session, now, peer=peer, instance_id=instance_id)


class AGoodbyeKeepsTheSession(HubIngestServicer):
    """Law 3, as before FB-459: a goodbye marks the session stopped and keeps it."""

    async def stop(self, adapter_id: str, session_id: str, graceful: bool = True) -> dict[str, Any]:
        session = self._get_session(adapter_id, session_id)
        session.started = False
        self._keep_session_event(
            adapter_id, SESSION_ENDED, "ended", instance_id=session.instance_id
        )
        return {"success": True, "message": "Stopped", "records_flushed": 0}


class AnEndedSessionKeepsItsCallback(HubIngestServicer):
    """Law 3: the write-back callback of a session that ended stays."""

    async def on_session_ended(self, session: AdapterSession) -> None:
        self._state.pop(session.session_id, None)


class AnEndedSessionStillAnswers(HubIngestServicer):
    """Law 3: a call naming a session that ended finds it."""

    ended: dict[str, AdapterSession]

    async def _end_session(self, session: AdapterSession) -> None:
        await super()._end_session(session)
        self.__dict__.setdefault("ended", {})[session.session_id] = session

    def _get_session(self, adapter_id: str, session_id: str) -> AdapterSession:
        if session_id in self.__dict__.get("ended", {}):
            return self.ended[session_id]
        return super()._get_session(adapter_id, session_id)


class AUsedSessionIsNeverUsed(HubIngestServicer):
    """Law 2: a call does not mark its session used, so the instance id replaces a used one."""

    def _get_session(self, adapter_id: str, session_id: str) -> AdapterSession:
        session = super()._get_session(adapter_id, session_id)
        session.used = False
        return session


BROKEN = (
    KeepsAReplacedSession,
    AnyInstanceReplacesAnUnusedSession,
    AUsedSessionIsNeverUsed,
    AGoodbyeKeepsTheSession,
    AnEndedSessionKeepsItsCallback,
    AnEndedSessionStillAnswers,
)


@pytest.mark.parametrize("servicer", BROKEN, ids=lambda servicer: servicer.__name__)
def test_a_hub_that_breaks_a_law_is_caught(servicer: type[HubIngestServicer]) -> None:
    async def first() -> str | None:
        admissions = OnceAnInstance()
        for steps in sequences(4):
            found = await play(steps, servicer, admissions)
            if found is not None:
                return found
        return None

    found = asyncio.run(first())
    assert found is not None, f"{servicer.__name__} kept the laws on every sequence"
    assert found.startswith("after ["), found
