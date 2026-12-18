# ruff: noqa: UP017, TC001
"""Hub-side gRPC server — receives ContextualRecord streams from spoke sidecars.

The AdapterServiceServicer implements the server half of the AdapterService
gRPC contract. Spoke sidecars connect to this server to register, stream
data, and receive commands.

Architecture:
    Spoke Sidecar ──gRPC──► AdapterServiceServicer ──► Governance Pipeline
      (TS/Python)            (this module)

Until compiled proto stubs are available, this module provides the servicer
as an abstract base class with typed method signatures. The concrete
implementation will subclass this and wire to the gRPC server.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, NoReturn

from forge_core.clock import utc_now
from forge_core.coerce import env_positive_int
from forge_core.link.reader import read_record
from forge_core.link.serialization import (
    hub_time_to_proto,
    pydantic_to_proto,
)
from forge_core.link.session_label import label
from forge_core.models.adapter import (
    AdapterHealth,
    AdapterManifest,
    AdapterState,
    HubTime,
    SpokeTime,
)
from forge_core.models.contextual_record import ContextualRecord

if TYPE_CHECKING:
    from collections.abc import Callable

    from forge_core.agreement import Agreement
    from forge_core.link.codes import NotInRelease
    from forge_core.releases import Release

logger = logging.getLogger(__name__)

#: Why the hub refused or replaced a session (FB-292); each is named on the wire and on status.
SESSION_ACTIVE = "SESSION_ACTIVE"
SESSION_REPLACED = "SESSION_REPLACED"
SESSION_UNKNOWN = "SESSION_UNKNOWN"
SESSION_MISSING = "SESSION_MISSING"
SESSION_PEER_MISMATCH = "SESSION_PEER_MISMATCH"
#: A session ended by its module's goodbye (D-15 T-8, FB-459): kept among the session events on
#: status. It is no refusal, so it is not counted with them.
SESSION_ENDED = "SESSION_ENDED"


def is_unguessable_session_id(session_id: str, module: str) -> bool:
    """Whether a session id is the hub's: 43 url-safe characters of random (256 bits), with
    nothing of the module's name in it (FB-292). For tests and checks."""
    return (
        len(session_id) == 43
        and all(c.isalnum() or c in "-_" for c in session_id)
        and module not in session_id
    )


class SessionRefusedError(ValueError):
    """A call refused for its session: unknown, for another module, or from another peer."""

    def __init__(self, cause: str, message: str) -> None:
        super().__init__(message)
        self.cause = cause


@dataclass
class AdapterSession:
    """Tracks a registered adapter's state on the hub side."""

    adapter_id: str
    session_id: str
    manifest: AdapterManifest
    state: AdapterState = AdapterState.REGISTERED
    configured: bool = False
    started: bool = False
    records_received: int = 0
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    #: The identity of the connection that opened the session: its peer certificate under
    #: mutual TLS, ``None`` on an unauthenticated link (FB-292).
    peer: str | None = None
    #: The hub's monotonic time of the session's last call.
    last_seen: float = 0.0
    #: Whether a call has found the session since its Register (FB-459). A session no call has
    #: used is replaced at once by a Register of the same instance: a module whose Register was
    #: answered after it stopped waiting, or that stopped before its first call, comes back
    #: without waiting for the session to go stale. In this process's memory only, as every
    #: session is (A-25 HS-6): a session is made again at the module's next Register.
    used: bool = False
    #: The instance that opened the session (D-15 T-4 as amended: a session belongs to an
    #: instance) and what the hub agreed with it at Register (T-3). In this process's memory
    #: only, as every session is: the agreement is made again at the module's next Register.
    instance_id: str | None = None
    agreement: Agreement | None = None


class AdapterServiceServicer(ABC):
    """Abstract gRPC servicer for the AdapterService.

    Concrete implementations will inherit from this AND the generated
    AdapterServiceServicer from adapter_service_pb2_grpc. This base class
    provides the typed Python interface and session management.
    """

    def __init__(self) -> None:
        self._sessions: dict[str, AdapterSession] = {}
        self._record_queues: dict[str, asyncio.Queue[ContextualRecord]] = {}
        #: The hub's clock: T2 and T3 of the time exchange are read from it (FB-092).
        self.clock: Callable[[], datetime] = utc_now
        #: Ages of sessions are measured on this, never on the wall clock (FB-292).
        self.monotonic: Callable[[], float] = time.monotonic
        #: A session with no call for this long is stale and may be replaced by a new
        #: Register; three health intervals by default (FB-292).
        self.stale_seconds = env_positive_int("FORGE_SESSION_STALE_SECONDS", 90)
        #: Sessions refused and replaced, by cause, and the latest events (FB-292).
        self.session_refusals: dict[str, int] = {}
        self.session_events: list[dict[str, Any]] = []

    # ── The time exchange (one clock, FB-092) ─────────────────────────────

    def hub_time(self, received_at: datetime) -> dict[str, Any]:
        """The hub's half of an exchange as a proto dict: T2 ``received_at``, T3 now.

        The transport calls ``clock()`` when a Register, Health or Ingest request
        arrives and this when it answers, so the time the hub spent on the request
        drops out of the spoke's measurement.
        """
        return hub_time_to_proto(HubTime(receive_time=received_at, transmit_time=self.clock()))

    # ── Session management ────────────────────────────────────────────────

    def _get_session(self, adapter_id: str, session_id: str) -> AdapterSession:
        """Look up a session, raising ValueError if not found; a found session is touched and
        is used from then on (FB-459). Every call but Register finds its session here."""
        session = self._sessions.get(session_id)
        if session is None or session.adapter_id != adapter_id:
            # the session by its label: an id is never told back or kept (FB-459)
            msg = f"No session {label(session_id)} for adapter '{adapter_id}'"
            raise SessionRefusedError(SESSION_UNKNOWN, msg)
        session.last_seen = self.monotonic()
        session.used = True
        return session

    def check_session(
        self, adapter_id: str | None, session_id: str | None, peer: str | None
    ) -> AdapterSession:
        """The session a call names, if the call may use it (FB-292).

        Refused, by name: a call that names no session or no module; a session that does
        not exist or belongs to another module; a session opened by another connection
        identity (under mutual TLS). A session that passes is touched.
        """
        if not session_id or not adapter_id:
            missing = "session" if not session_id else "module"
            msg = f"{SESSION_MISSING}: the call names no {missing}; nothing is guessed (FB-292)"
            self._note_session_event(adapter_id or "", SESSION_MISSING, msg)
            raise SessionRefusedError(SESSION_MISSING, msg)
        session = self._get_session(adapter_id, session_id)
        if session.peer is not None and peer != session.peer:
            msg = (
                f"{SESSION_PEER_MISMATCH}: the session of '{adapter_id}' was opened by "
                f"another connection identity; it is not usable from this one (FB-292)"
            )
            self._note_session_event(adapter_id, SESSION_PEER_MISMATCH, msg)
            raise SessionRefusedError(SESSION_PEER_MISMATCH, msg)
        return session

    def _note_session_event(
        self,
        adapter_id: str,
        cause: str,
        message: str,
        *,
        instance_id: str | None = None,
        session: AdapterSession | None = None,
    ) -> None:
        """Count and keep a refused or replaced session, for status and the API, with the
        instance it concerns when one is known (T-4 as amended)."""
        self.session_refusals[cause] = self.session_refusals.get(cause, 0) + 1
        self._keep_session_event(
            adapter_id, cause, message, instance_id=instance_id, session=session
        )
        logger.warning("Session %s for %s: %s", cause, adapter_id or "?", message)

    def _keep_session_event(
        self,
        adapter_id: str,
        cause: str,
        message: str,
        *,
        instance_id: str | None,
        session: AdapterSession | None = None,
    ) -> None:
        """Keep one event of a module's sessions in the bounded list status shows: the session
        it concerns by its label, never its id (FB-459)."""
        self.session_events.append(
            {
                "at": self.clock().isoformat(),
                "adapter_id": adapter_id,
                "instance_id": instance_id,
                "session": label(session.session_id) if session is not None else None,
                "cause": cause,
                "message": message,
            }
        )
        del self.session_events[:-50]

    def describe_sessions(self) -> dict[str, Any]:
        """Open sessions, refusals and replacements by cause, for ``/v1/info`` (FB-292)."""
        now = self.monotonic()
        return {
            "stale_after_seconds": self.stale_seconds,
            "open": [
                {
                    "adapter_id": s.adapter_id,
                    # the session by its label: its id never leaves the link (FB-459)
                    "session": label(s.session_id),
                    "instance_id": s.instance_id,
                    "agreement": s.agreement.describe() if s.agreement is not None else None,
                    "bound_to_peer": s.peer is not None,
                    "active": now - s.last_seen < self.stale_seconds,
                    # a session no call has used is replaced by a Register of its own instance
                    "used": s.used,
                }
                for s in self._sessions.values()
            ],
            "refusals": dict(self.session_refusals),
            "recent": list(self.session_events[-10:]),
        }

    async def _end_session(self, session: AdapterSession) -> None:
        """The one way a session ends, by its module's goodbye or replaced by a new Register
        (D-15 T-8, FB-459): it is gone, with all that is kept for it, so a later call that names
        it is ``SESSION_UNKNOWN`` and nothing is taken under it. A module's link answers that by
        registering again; a closing link ignores it."""
        self._sessions.pop(session.session_id, None)
        self._record_queues.pop(session.session_id, None)
        await self.on_session_ended(session)

    async def on_session_ended(self, session: AdapterSession) -> None:
        """Hook: a session ended; what a subclass keeps for it goes with it."""
        logger.debug("Session %s of %s ended", label(session.session_id), session.adapter_id)

    async def on_session_replaced(self, session: AdapterSession) -> None:
        """Hook: a session that has ended (:meth:`on_session_ended`) was replaced by a new
        Register for its module."""
        logger.debug("Session %s of %s replaced", label(session.session_id), session.adapter_id)

    def _replaceable(
        self,
        session: AdapterSession,
        now: float,
        *,
        peer: str | None,
        instance_id: str | None,
    ) -> str | None:
        """Why a Register may replace the module's ``session``, or None: the session keeps it
        out (FB-292, FB-459).

        A session with no call for ``stale_seconds`` is stale: its module has gone quiet. Under
        mutual TLS the same certificate identity is the same module: it may replace its own
        session at once (a quick restart). A session no call has used since its Register may be
        replaced at once by a Register of the instance that opened it, and of the same
        certificate identity when the session has one: its module never saw the answer, or
        stopped before its first call. The instance id is a claim, not an identity: it never
        lets a caller replace a used session (that waits for machine identity, D-21, FB-385),
        it never beats a certificate, and a Register that presents none replaces no unused
        session. Every other caller waits until the session is stale."""
        quiet = now - session.last_seen
        if quiet >= self.stale_seconds:
            return f"stale, no call for {quiet:.0f} s"
        if peer is not None and session.peer == peer:
            return "the same certificate identity registered again"
        if (
            not session.used
            and instance_id is not None
            and session.instance_id == instance_id
            and (session.peer is None or session.peer == peer)
        ):
            return "never used since its Register, and the same instance registered again"
        return None

    # ── Control plane ─────────────────────────────────────────────────────

    async def register(
        self,
        manifest: Any,
        *,
        agreement: Any = None,
        spoke_time: SpokeTime | None = None,
        peer: str | None = None,
    ) -> dict[str, Any]:
        """Register a new adapter with the hub.

        ``manifest`` is the manifest as the Register carried it (a ``forge.v1.AdapterManifest``
        or its in-process mapping) and ``agreement`` what it presented beside it (D-15 T-3).
        This base class is no hub: it admits nothing and reads no agreement;
        :class:`~forge_hub.link.hub_ingest.HubIngestServicer` decides on both (FB-164).
        ``spoke_time`` is the spoke's half of the time exchange (FB-092); this base class does
        not judge it either (FB-093).

        Returns: {accepted: bool, message: str, session_id: str}, with
        ``refusal_cause`` when the hub refused the registration under a named cause.
        """
        del agreement, spoke_time
        from forge_hub.admission import read_manifest

        return await self._open_session(read_manifest(manifest), peer=peer)

    async def _open_session(
        self,
        manifest: AdapterManifest,
        *,
        peer: str | None,
        agreement: Agreement | None = None,
    ) -> dict[str, Any]:
        """Open the module's one session (T-4), unless a session of it keeps the Register out
        (FB-292, FB-459: :meth:`_replaceable`); what it replaces ends and is recorded."""
        adapter_id = manifest.adapter_id
        instance_id = agreement.instance_id if agreement is not None else None
        now = self.monotonic()
        existing = [
            (s, self._replaceable(s, now, peer=peer, instance_id=instance_id))
            for s in self._sessions.values()
            if s.adapter_id == adapter_id
        ]
        keeping_out = [s for s, why in existing if why is None]
        if keeping_out:
            session = max(keeping_out, key=lambda s: s.last_seen)
            # One wording to the refused caller, the age only: it is not told whether the
            # session is used, another instance's or another certificate's (FB-459). The
            # hub's own event says which, for its status.
            message = (
                f"{SESSION_ACTIVE}: '{adapter_id}' already has an active session (last heard "
                f"{now - session.last_seen:.0f} s ago, under {self.stale_seconds} s); a second "
                "Register is refused while it is active, so no caller can take over a running "
                "module (FB-292)"
            )
            kept = (
                f"{message}. Held by the session of instance "
                f"{session.instance_id or 'not presented'}, "
                f"{'used' if session.used else 'never used'}"
                f"{', bound to a certificate' if session.peer is not None else ''}"
            )
            self._note_session_event(
                adapter_id, SESSION_ACTIVE, kept, instance_id=instance_id, session=session
            )
            return {
                "accepted": False,
                "message": message,
                "session_id": "",
                "refusal_cause": SESSION_ACTIVE,
            }
        # Unguessable: a session id is the only proof of a session on an unauthenticated link.
        session_id = secrets.token_urlsafe(32)

        session = AdapterSession(
            adapter_id=adapter_id,
            session_id=session_id,
            manifest=manifest,
            peer=peer,
            last_seen=now,
            instance_id=instance_id,
            agreement=agreement,
        )
        # The new session stands before anything is awaited, and the one it replaces (at most
        # one: T-4) is out of the maps before its hooks are awaited: no caller ever sees two
        # sessions of one module.
        self._sessions[session_id] = session
        self._record_queues[session_id] = asyncio.Queue()
        for old, why in existing:
            self._note_session_event(
                adapter_id,
                SESSION_REPLACED,
                f"{SESSION_REPLACED}: the session of '{adapter_id}' (instance "
                f"{old.instance_id or 'not presented'}, "
                f"{'used' if old.used else 'never used'}, no call for "
                f"{now - old.last_seen:.0f} s) was replaced by a new Register: {why} "
                "(FB-292, FB-459)",
                instance_id=instance_id,
                session=old,
            )
            await self._end_session(old)
            await self.on_session_replaced(old)
        await self.on_adapter_registered(session)

        logger.info(
            "Adapter registered: %s (instance %s, session %s)",
            manifest.adapter_id,
            instance_id or "not presented",
            label(session_id),
        )
        return {"accepted": True, "message": "OK", "session_id": session_id}

    async def configure(
        self,
        adapter_id: str,
        session_id: str,
        params: dict[str, str],
    ) -> dict[str, Any]:
        """Configure the adapter with connection parameters."""
        session = self._get_session(adapter_id, session_id)
        session.configured = True
        session.state = AdapterState.CONNECTING
        logger.info("Adapter configured: %s", adapter_id)
        return {"success": True, "message": "Configured"}

    async def start(
        self,
        adapter_id: str,
        session_id: str,
    ) -> dict[str, Any]:
        """Begin active operation."""
        session = self._get_session(adapter_id, session_id)
        if not session.configured:
            return {"success": False, "message": "Not configured"}
        session.started = True
        session.state = AdapterState.HEALTHY
        logger.info("Adapter started: %s", adapter_id)
        return {"success": True, "message": "Started"}

    async def stop(
        self,
        adapter_id: str,
        session_id: str,
        graceful: bool = True,
    ) -> dict[str, Any]:
        """The module's goodbye (D-15 T-8): its session ends and is gone (FB-459), recorded as
        ``SESSION_ENDED``, before anything is awaited, so a caller that stops waiting for the
        answer cannot leave the session standing. A later call that names it, a second Stop
        too, is ``SESSION_UNKNOWN``, and the module may register again at once.

        The goodbye stores nothing (FB-459): what the hub answered as taken was stored before
        its answer, and what is still buffered belongs to a stream not yet answered, which is
        refused and which its module sends again under its next session. ``records_flushed``
        is what the goodbye stored: always 0. ``graceful`` changes nothing."""
        del graceful
        session = self._get_session(adapter_id, session_id)
        self._keep_session_event(
            adapter_id,
            SESSION_ENDED,
            f"{SESSION_ENDED}: the session of '{adapter_id}' (instance "
            f"{session.instance_id or 'not presented'}) ended by its goodbye (D-15 T-8, FB-459)",
            instance_id=session.instance_id,
            session=session,
        )
        await self._end_session(session)
        logger.info("Adapter stopped: %s (session %s)", adapter_id, label(session_id))
        return {"success": True, "message": "Stopped", "records_flushed": 0}

    async def health(
        self,
        adapter_id: str,
        session_id: str,
        *,
        spoke_time: SpokeTime | None = None,
    ) -> dict[str, Any]:
        """Return current health status.

        ``spoke_time`` is the spoke's half of the time exchange (FB-092): T1 of this
        call and the offset and round trip it measured in its last one. This base
        class keeps no clock series; :class:`HubIngestServicer` does.
        """
        session = self._get_session(adapter_id, session_id)
        health = AdapterHealth(
            adapter_id=adapter_id,
            state=session.state,
            last_check=datetime.now(timezone.utc),
            last_healthy=(
                datetime.now(timezone.utc) if session.state == AdapterState.HEALTHY else None
            ),
            records_collected=session.records_received,
        )
        return pydantic_to_proto(health)

    # ── Data plane ────────────────────────────────────────────────────────

    def agreed_release(self, session_id: str | None) -> Release | None:
        """The release the session's module agreed at Register, which every record of its
        streams is held to (FB-428). This servicer keeps no agreement: None, and its doors read
        records as before."""
        del session_id
        return None

    async def refuse_value(self, session_id: str | None, not_in: NotInRelease) -> NoReturn:
        """A record of the session's stream holds a value its agreed release does not define.
        This servicer names no cause it was not agreed: the record is one it cannot read, as
        before (FB-441)."""
        del session_id
        raise not_in

    async def receive_record(
        self,
        session_id: str,
        record_dict: dict[str, Any],
    ) -> None:
        """Receive a single ContextualRecord from a spoke sidecar.

        This is called by the gRPC streaming handler for each record
        in the Collect() or Subscribe() stream.
        """
        record = read_record(record_dict)
        q = self._record_queues.get(session_id)
        if q is None:
            msg = f"No record queue for session {label(session_id)}"
            raise ValueError(msg)

        await q.put(record)
        session = self._sessions[session_id]
        session.records_received += 1
        await self.on_record_received(record)

    async def drain_records(
        self,
        session_id: str,
        max_records: int = 0,
    ) -> list[ContextualRecord]:
        """Drain received records from the queue.

        Args:
            session_id: The adapter session to drain.
            max_records: Maximum records to return (0 = all available).

        Returns: List of ContextualRecord instances.
        """
        q = self._record_queues.get(session_id)
        if q is None:
            return []
        records: list[ContextualRecord] = []
        count = 0
        while not q.empty():
            if max_records > 0 and count >= max_records:
                break
            records.append(q.get_nowait())
            count += 1
        return records

    # ── Abstract hooks for subclass customization ─────────────────────────

    @abstractmethod
    async def on_record_received(self, record: ContextualRecord) -> None:
        """Called after each record is received and queued.

        Override to feed records into the governance pipeline,
        emit metrics, or trigger downstream processing.
        """

    @abstractmethod
    async def on_adapter_registered(self, session: AdapterSession) -> None:
        """Called after a new adapter is registered.

        Override to validate the manifest against FACTS specs,
        provision storage, or notify operators.
        """


class InMemoryServicer(AdapterServiceServicer):
    """Concrete in-memory servicer for testing.

    Records are queued in memory. No governance pipeline.
    """

    async def on_record_received(self, record: ContextualRecord) -> None:
        """No-op for testing."""

    async def on_adapter_registered(self, session: AdapterSession) -> None:
        """No-op for testing."""
