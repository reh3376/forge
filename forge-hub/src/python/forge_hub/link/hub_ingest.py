"""AdapterService servicer that persists what spokes stream (BACKLOG FB-053).

Replaces ``InMemoryServicer`` in the hub API. Differences:

* ``Register`` is a door of admission (D-18, FB-256): the hub's one decision
  (:mod:`forge_hub.admission`) reads the agreement the module presents first (a contract
  release both hold, its kind, its instance and its specs' hashes: D-15 T-3, FB-164), then
  admits it on its approved specs with the manifest held to them, or refuses it with one cause,
  counted and shown, and named to the module in the answer (with its reaction) and its trailer.
  Every answer names the releases the hub holds, and an acceptance the release agreed. The gate
  on the module's clock is declared with the class its approved spec states, never the one the
  manifest sends (FB-427).
* Records are not parked in an unbounded queue; they are buffered per
  session and handed to the :class:`~forge_hub.ingest.pipeline.IngestPipeline`
  in batches (``batch_size`` or end of stream, whichever comes first).
* A malformed or contradictory record is counted and reported, never
  allowed to abort the stream and force the spoke to resend good records.
* ``Health`` reports rejected and failed counts. ``Stop`` ends the session and stores nothing:
  what a stream left unanswered is sent again by its module (FB-459).
* Registration and health callbacks may be coroutines (the durable
  registry persists them, FB-060) and every flushed batch is reported to
  ``ingest_log`` for ``forge_core.records_log``.
* Each record of a stream is read under the release the session's module agreed at Register
  (FB-428). A module holds its own records to it before it sends them; a record that holds a
  value the release does not define and still arrives is from a module that did not keep its
  agreement. Where the release carries the cause ``value-not-in-release`` the stream is refused
  under it (noted in the admission record at the door ``ingest``, put on the module's health,
  and nothing of what the stream had buffered stored); in a session on a release that does not
  carry it the record is one the door cannot read, as before.
* The hub fails closed on a spoke's clock (FB-093, hub half): every Register,
  Health and Ingest request, and every batch of a stream (FB-520), is a probe of it,
  and a spoke whose clock was not good for three probes in a row (unreadable,
  outside its declared class, or any mix of the two) has its Register and its
  Ingest refused until three good probes (:class:`~forge_core.clock.SpokeClockGates`).
  The judgement outlives the hub's process (FB-460): each change is kept in the
  record store's database, in the background (no request waits on the store), and
  a batch is taken only once the hub has read what is kept, and only while the
  module's gate is not refused.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from forge_core import admission as causes
from forge_core import telemetry
from forge_core.clock import (
    ClockGateTransition,
    ClockRefusedError,
    tolerance_for_class,
)
from forge_core.link.codes import NotInRelease, ValueRefusedError, carries_cause
from forge_core.link.reader import read_record
from forge_core.link.serialization import pydantic_to_proto
from forge_core.link.session_label import label
from forge_core.link.spoke_callback import CALLBACK_PARAM
from forge_core.models.adapter import (
    AdapterHealth,
    AdapterState,
    SpokeTime,
    TimeGovernance,
)
from forge_hub.admission import (
    Admission,
    AdmissionRefused,
    Admissions,
    Door,
    refusal_health,
    value_refused,
)
from forge_hub.ingest.pipeline import IngestOutcome, IngestPipeline, IngestStats
from forge_hub.link.hub_server import (
    SESSION_REPLACED,
    SESSION_UNKNOWN,
    AdapterServiceServicer,
    AdapterSession,
    SessionRefusedError,
)
from forge_hub.storage.record_store import FirstRecords, StoreUnavailableError

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import NoReturn

    from forge_core.link.spoke_callback import WriteDispatcher
    from forge_core.models.contextual_record import ContextualRecord
    from forge_core.releases import Release

logger = logging.getLogger(__name__)


async def _maybe_await(result: Any) -> Any:
    """Callbacks may be plain functions or coroutine functions."""
    if inspect.isawaitable(result):
        return await result
    return result


@dataclass
class SessionIngestState:
    """Per-session buffer and counters."""

    buffer: list[ContextualRecord] = field(default_factory=list)
    stats: IngestStats = field(default_factory=IngestStats)
    stream: IngestOutcome = field(default_factory=IngestOutcome)
    #: Records of the stream now open. They count as received on the session when the
    #: stream is answered as taken, and not before: a stream the hub could not store, or
    #: whose module stopped waiting, will come again whole (FB-374).
    stream_received: int = 0
    parse_rejected: int = 0
    #: What the module was admitted on at this session's Register.
    admission: Admission | None = None
    registered_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    last_error: str | None = None
    #: The last refusal of this session's streams that is not the clock's: a value its agreed
    #: release does not define (FB-428). Shown on the module's health beside the clock's.
    last_refusal: str | None = None
    callback_url: str | None = None
    #: What this session has sent first for each tag: a module that starts reports every
    #: tag once as it stands, and a value it reads again is not stored again (FB-419).
    firsts: FirstRecords = field(default_factory=FirstRecords)
    #: A session's batches are taken one at a time, in the order they arrived. A module that
    #: stops flushes what is buffered while a batch may still be being written, and what a
    #: tag said first in a session rests on that order.
    one_at_a_time: asyncio.Lock = field(default_factory=asyncio.Lock)

    def reset_stream(self) -> None:
        self.stream = IngestOutcome()


class HubIngestServicer(AdapterServiceServicer):
    """Servicer backed by an :class:`IngestPipeline`."""

    def __init__(
        self,
        pipeline: IngestPipeline | None = None,
        *,
        batch_size: int = 100,
        admissions: Admissions | None = None,
        on_registered: Callable[[Admission], Any] | None = None,
        on_health: Callable[[str, AdapterHealth], Any] | None = None,
        on_refused: Callable[[AdmissionRefused, AdapterHealth], Any] | None = None,
        write_dispatcher: WriteDispatcher | None = None,
        ingest_log: Callable[[str, str, IngestOutcome], Any] | None = None,
        on_goodbye: Callable[[Admission], Any] | None = None,
    ) -> None:
        super().__init__()
        self.pipeline = pipeline if pipeline is not None else IngestPipeline()
        # One hub clock: T2 and T3 of the time exchange come from the clock that stamps
        # receipt on every record (FB-087, FB-092).
        self.clock = self.pipeline.clock
        #: The gate on each spoke's clock (FB-093). The pipeline owns it: one gate per spoke
        #: for the whole hub. A change of a module's standing made outside its own request (a
        #: kept refusal read late, a write that landed or failed) is announced here (FB-460).
        self.gates = self.pipeline.gates
        self.gates.on_change = self._standing_changed
        #: The hub's decision and its record of refusals (D-18, FB-256). Without one the
        #: servicer decides on the specs this hub carries, as a hub app does.
        self.admissions = admissions if admissions is not None else Admissions()
        self.write_dispatcher = write_dispatcher
        self._batch_size = max(1, batch_size)
        self._on_registered = on_registered
        self._on_health = on_health
        #: Where a refusal of admission is shown: the hub's registry, which shows it only for a
        #: module it knows and has not admitted (FB-256). Every refusal is counted in
        #: ``admissions``, which is bounded; the servicer keeps none of its own.
        self._on_refused = on_refused
        self._ingest_log = ingest_log
        #: Where a goodbye ends the module's admission: the hub's registry (FB-459). It is handed
        #: the admission the session was opened on, so a newer one is never taken back.
        self._on_goodbye = on_goodbye
        self._state: dict[str, SessionIngestState] = {}

    # -- control plane --------------------------------------------------------

    async def register(
        self,
        manifest: Any,
        *,
        agreement: Any = None,
        spoke_time: SpokeTime | None = None,
        peer: str | None = None,
    ) -> dict[str, Any]:
        """One Register: ``manifest`` and ``agreement`` as they came (a ``forge.v1`` message or
        its in-process mapping). The decision reads the agreement before it decodes the
        manifest, so nothing a module presents is answered as an internal error."""
        now = self.clock()
        try:
            admission = self.admissions.admit(manifest, Door.GRPC_REGISTER, agreement=agreement)
        except AdmissionRefused as refused:
            # Not admitted: on a release both hold and approved specs, with the manifest held to
            # them, or not at all (D-18 AD-1, AD-3; FB-164). A manifest with no time governance
            # is refused here too: there is no class to hold its clock to (P-7, FB-093).
            return await self._refuse_admission(refused, now)
        adapter_id = admission.adapter_id
        held = [release.wire() for release in admission.held]
        governance = admission.manifest.time_governance
        # The clock is held to the class the approved spec states (FB-427); the decision has
        # held the manifest's to it, so the two are the same.
        self.gates.declare(
            adapter_id, admission.clock_class, admission.clock_probe_interval_seconds
        )
        # A Register is a probe when it reports a measurement: a refused spoke that lost
        # its session proves its clock this way, and is readmitted by its own retries.
        changed = self._probe(adapter_id, governance, spoke_time, now, first_contact=True)
        refusal = self.gates.refusal(adapter_id)
        if refusal is not None:
            await self._refuse_request(adapter_id, refusal, "Register", now)
            return {
                "accepted": False,
                "message": str(refusal),
                "session_id": "",
                "refusal_cause": refusal.cause,
                "held": held,
            }
        if changed:
            await self._announce(adapter_id, now)

        result = await self._open_session(
            admission.manifest, peer=peer, agreement=admission.agreement
        )
        result["held"] = held
        if not result.get("accepted"):
            # a second Register while the module's session is active (FB-292): counted
            # with the other refusals, named in the trailer by the transport
            telemetry.record_refusal(adapter_id, str(result.get("refusal_cause", "")))
            return result
        session_id = result["session_id"]
        self._state[session_id] = SessionIngestState(admission=admission)
        if self._on_registered is not None:
            try:
                await _maybe_await(self._on_registered(admission))
            except Exception:  # pragma: no cover - callback is best effort
                logger.exception("on_registered callback failed for %s", adapter_id)
        result["message"] = (
            f"admitted on {admission.facts_spec.name} and {admission.module_spec.name} "
            f"({admission.approval}), contract release {admission.agreement.release}"
        )
        result["agreed"] = admission.agreement.wire()
        return result

    async def configure(
        self, adapter_id: str, session_id: str, params: dict[str, str]
    ) -> dict[str, Any]:
        result = await super().configure(adapter_id, session_id, params)
        url = (params.get(CALLBACK_PARAM) or "").strip() or None
        state = self._state.get(session_id)
        if state is not None:
            state.callback_url = url
        if self.write_dispatcher is not None:
            self.write_dispatcher.register_callback(adapter_id, session_id, params)
        return result

    async def on_session_ended(self, session: AdapterSession) -> None:
        """A session ended, by its goodbye or replaced: its ingest state and its write-back
        callback go with it, so nothing is taken under it and write-backs reach only a session
        that stands (FB-292, FB-459)."""
        self._state.pop(session.session_id, None)
        if self.write_dispatcher is not None:
            self.write_dispatcher.forget(session.session_id)

    async def on_session_replaced(self, session: AdapterSession) -> None:
        """A replacement is counted on the hub's metric, beside the refusals (FB-292)."""
        telemetry.record_refusal(session.adapter_id, SESSION_REPLACED)

    async def stop(self, adapter_id: str, session_id: str, graceful: bool = True) -> dict[str, Any]:
        """The module's goodbye (FB-459). The session ends before anything is awaited, so a
        caller that stops waiting for the answer cannot leave it standing, and the goodbye
        stores nothing: what is still buffered belongs to a stream the hub has not answered,
        which is refused ``SESSION_UNKNOWN`` when it ends, and which its module sends whole
        under its next session, where it is judged once. A batch whose turn began before the
        goodbye is completed and answered as it was decided.

        Then the registry is told: the module's admission ends with its session (the asking
        doors refuse it ``not-admitted`` until it registers again), and it shows ``STOPPED``.
        Telling it may wait on the registry's store; the session has already ended."""
        session = self._get_session(adapter_id, session_id)
        state = self._state.get(session_id)
        # the module's health as it said goodbye, with what its session counted, before the
        # session's state goes with it
        stopped = self._health_of(adapter_id, session, self.clock()).model_copy(
            update={"state": AdapterState.STOPPED, "last_healthy": None}
        )
        result = await super().stop(adapter_id, session_id, graceful)  # ended: nothing awaited
        if state is not None and state.buffer:
            logger.info(
                "Session %s of %s ended with %d records of a stream not yet answered: they are "
                "not taken, and its module sends them again",
                label(session_id),
                adapter_id,
                len(state.buffer),
            )
        if self._on_goodbye is not None and state is not None and state.admission is not None:
            try:
                await _maybe_await(self._on_goodbye(state.admission))
            except Exception:  # pragma: no cover - callback is best effort
                logger.exception("on_goodbye callback failed for %s", adapter_id)
        await self._tell(adapter_id, stopped)
        return result

    async def health(
        self,
        adapter_id: str,
        session_id: str,
        *,
        spoke_time: SpokeTime | None = None,
    ) -> dict[str, Any]:
        session = self._get_session(adapter_id, session_id)
        now = self.clock()
        # Every Health is a probe of the spoke's clock (FB-093): it reports the spoke's
        # last completed exchange (one-clock record P-9), or it reports nothing, which
        # counts as a clock the hub could not read. A reported measurement also feeds the
        # two-way series, held to the class the spoke declared (P-8).
        self._probe(adapter_id, session.manifest.time_governance, spoke_time, now)
        health = self._health_of(adapter_id, session, now)
        await self._tell(adapter_id, health)
        return pydantic_to_proto(health)

    # -- the gate on a spoke's clock (one clock, FB-093 hub half) ---------------

    def _probe(
        self,
        adapter_id: str,
        governance: TimeGovernance | None,
        spoke_time: SpokeTime | None,
        at: datetime,
        *,
        first_contact: bool = False,
    ) -> bool:
        """Take one request as a probe of the spoke's clock; True when its state changed.

        A measurement the hub has not seen goes on the two-way series (FB-092) whether or
        not the gate counts it as a probe; the gate counts at most one probe a second.
        A change of the gate's state is in effect at once, and is kept in the background: this
        awaits nothing of the hub's store, in any state of it (FB-460, law 5). A change not kept
        is written again at the module's next probe, which starts the keeping again.
        """
        offset = spoke_time.offset_seconds if spoke_time is not None else None
        round_trip = spoke_time.round_trip_seconds if spoke_time is not None else None
        measured_at = spoke_time.measured_at if spoke_time is not None else None
        if offset is None or round_trip is None:
            offset = round_trip = measured_at = None
        probe = self.gates.probe(
            adapter_id,
            at,
            offset_seconds=offset,
            round_trip_seconds=round_trip,
            measured_at=measured_at,
            first_contact=first_contact,
            # a measurement the request reported that the hub could not read (FB-517)
            not_taken=spoke_time.not_taken if spoke_time is not None else None,
        )
        if probe.fresh and offset is not None and round_trip is not None:
            self.pipeline.offsets.observe_exchange(
                adapter_id,
                offset_seconds=offset,
                round_trip_seconds=round_trip,
                at=at,
                tolerance_seconds=(
                    tolerance_for_class(governance.tolerance_class)
                    if governance is not None
                    else None
                ),
            )
        if probe.transition is not None:
            self._note_transition(adapter_id, probe.transition)
        if self.gates.unkept(adapter_id):
            self.gates.keep()
        return probe.transition is not None

    @staticmethod
    def _note_transition(adapter_id: str, transition: ClockGateTransition) -> None:
        """Never silent (owner, 2026-11-03): the log and the metric at the moment of entry."""
        if transition.refused:
            logger.error(
                "Spoke %s is refused, %s: %s. The hub refuses its Register and its Ingest "
                "until three consecutive good measurements (one clock, FB-093)",
                adapter_id,
                transition.state,
                transition.cause,
            )
            telemetry.record_refusal(adapter_id, transition.refusal_cause)
        else:
            logger.info("Spoke %s is readmitted: %s", adapter_id, transition.cause)

    async def _standing_changed(self, adapter_id: str) -> None:
        """A module's clock standing changed outside its own request (FB-460): its health is
        announced as at a refused request, so the registry, the API and the CLI show it."""
        await self._announce(adapter_id, self.clock())

    async def _refuse_request(
        self, adapter_id: str, refusal: ClockRefusedError, rpc: str, at: datetime
    ) -> None:
        """Count, log and announce one request refused for the spoke's clock."""
        self.gates.note_refused(adapter_id, refusal.cause)
        telemetry.record_refusal(adapter_id, refusal.cause)
        logger.warning("%s from spoke %s refused: %s", rpc, adapter_id, refusal)
        await self._announce(adapter_id, at)

    async def _refuse_admission(self, refused: AdmissionRefused, at: datetime) -> dict[str, Any]:
        """Answer a registration the decision refused: the cause in the answer and its trailer.

        The decision has counted it by cause, kept it as the module's last refusal and put it
        on the metric (:meth:`Admissions.note`). The refusal goes to ``on_refused`` with the
        health it would show, its refusals by cause, the clock's beside the admission's; the
        registry decides where it may be shown.
        """
        adapter_id = refused.adapter_id
        if self._on_refused is not None:
            health = refusal_health(
                refused, self._refusals_of(adapter_id, refused.instance_id or ""), at
            )
            try:
                await _maybe_await(self._on_refused(refused, health))
            except Exception:  # pragma: no cover - callback is best effort
                logger.exception("on_refused callback failed for %s", adapter_id)
        return {
            "accepted": False,
            "message": str(refused),
            "session_id": "",
            # the cause in the trailer, and in the answer with its reaction (FB-164)
            "refusal_cause": refused.cause,
            "cause": refused.cause,
            "reaction": refused.reaction,
            "held": [release.wire() for release in refused.held],
        }

    def _refusals_of(self, adapter_id: str, instance_id: str | None = None) -> dict[str, int]:
        """The module's refusals by cause: its clock's and its admission's. With ``instance_id``
        (a module that holds a session) only that instance's admission refusals: another
        caller's refusals under its id stay in the hub's record, by instance (FB-164)."""
        return {
            **self.gates.refused_requests(adapter_id),
            **self.admissions.refusals(adapter_id, instance_id),
        }

    def _latest_session(self, adapter_id: str) -> AdapterSession | None:
        for session in reversed(list(self._sessions.values())):
            if session.adapter_id == adapter_id:
                return session
        return None

    def _health_of(
        self, adapter_id: str, session: AdapterSession | None, at: datetime
    ) -> AdapterHealth:
        """The hub's view of a spoke: its session's counters and the gate on its clock.

        A refused spoke is DEGRADED whatever its session says, with the cause on
        ``error_message`` and ``last_refusal`` (both reach the spoke on the wire), the
        gate on ``clock_state`` and ``clock_gate``, and the requests refused by cause.
        """
        state = self._state.get(session.session_id) if session is not None else None
        stats = state.stats if state else IngestStats()
        failed = stats.rejected + stats.failed + (state.parse_rejected if state else 0)
        refusal = self.gates.refusal(adapter_id)
        session_state = session.state if session is not None else AdapterState.REGISTERED
        # A stream refused for a value outside the agreement is in force until a stream of the
        # session is taken again (or the module says goodbye, as its reaction asks): the module
        # is shown degraded meanwhile, as it is for its clock, never healthy.
        refused_value = state.last_refusal if state is not None else None
        degraded = refusal is not None or refused_value is not None
        healthy = not degraded and session_state == AdapterState.HEALTHY
        return AdapterHealth(
            adapter_id=adapter_id,
            state=AdapterState.DEGRADED if degraded else session_state,
            last_check=at,
            last_healthy=at if healthy else None,
            error_message=(
                str(refusal)
                if refusal is not None
                else refused_value or (state.last_error if state else None)
            ),
            records_collected=stats.persisted,
            records_failed=failed,
            uptime_seconds=(
                (at - session.created_at).total_seconds() if session is not None else 0.0
            ),
            clock=self.pipeline.offsets.stats(adapter_id),
            refusals=self._refusals_of(
                adapter_id,
                (session.instance_id or "") if session is not None else None,
            ),
            last_refusal=str(refusal) if refusal is not None else refused_value,
            clock_state=self.gates.state(adapter_id),
            clock_gate=self.gates.describe_gate(adapter_id),
        )

    async def _announce(self, adapter_id: str, at: datetime) -> None:
        """Push the spoke's health to the registry now, so the API and the CLI show it."""
        if self._on_health is None:
            return
        await self._tell(
            adapter_id, self._health_of(adapter_id, self._latest_session(adapter_id), at)
        )

    async def _tell(self, adapter_id: str, health: AdapterHealth) -> None:
        """Hand the registry a module's health."""
        if self._on_health is None:
            return
        try:
            await _maybe_await(self._on_health(adapter_id, health))
        except Exception:  # pragma: no cover - callback is best effort
            logger.exception("on_health callback failed for %s", adapter_id)

    async def begin_ingest(self, session_id: str, *, spoke_time: SpokeTime | None = None) -> None:
        """Open an Ingest stream: probe the spoke's clock and refuse a refused spoke.

        The transport calls this before it reads the first record, with the measurement
        the request's headers carried. Raises :class:`ClockRefusedError` when the spoke is
        refused, or becomes refused by this very probe; nothing of the stream is read.
        An unknown session is left to :meth:`receive_record` to report. The stream's report
        is judged here, once; each of its batches is then judged by the newest reading the hub
        holds (:meth:`_flush_one`).
        """
        session = self._sessions.get(session_id)
        if session is None:
            return
        state = self._state.get(session_id)
        if state is not None:
            # A stream that ended without an answer (its module stopped waiting, or the hub
            # could not store it) is sent again whole: what it left here is not carried over.
            state.stream_received = 0
            state.buffer.clear()
            state.reset_stream()
        adapter_id = session.adapter_id
        now = self.clock()
        refusal = self.gates.refusal(adapter_id)
        if refusal is None:
            self._probe(adapter_id, session.manifest.time_governance, spoke_time, now)
            refusal = self.gates.refusal(adapter_id)
        if refusal is not None:
            await self._refuse_request(adapter_id, refusal, "Ingest", now)
            raise refusal

    # -- data plane -----------------------------------------------------------

    def agreed_release(self, session_id: str | None) -> Release | None:
        """The release the session's module agreed at Register, as the hub held it when it
        decided: each record of the session's streams is read under it, at the gRPC door and
        here (FB-428). None for a session it does not know."""
        state = self._state.get(session_id) if session_id is not None else None
        return state.admission.release if state is not None and state.admission else None

    async def refuse_value(self, session_id: str | None, not_in: NotInRelease) -> NoReturn:
        """A record of the session's stream holds a value its agreed release does not define.

        Told only to a session whose agreed release carries the cause (read from the release,
        never named here): the stream is refused ``value-not-in-release``. The refusal is noted
        in the admission record at the door ``ingest``, for the session's module and instance,
        with the field and the value as shown; what the stream had buffered, and its count, are
        cleared, as a clock refusal clears them; the cause is on the module's health and
        announced; and :class:`~forge_core.link.codes.ValueRefusedError` is raised, which the
        gRPC door answers with the cause in the trailer and FAILED_PRECONDITION. In a session on
        a release that does not carry the cause, ``not_in`` is raised as it is: a record the door
        cannot read, as before (FB-441)."""
        release = self.agreed_release(session_id)
        session = self._sessions.get(session_id) if session_id is not None else None
        state = self._state.get(session_id) if session_id is not None else None
        if (
            session is None
            or state is None
            or not carries_cause(release, causes.VALUE_NOT_IN_RELEASE)
        ):
            raise not_in
        assert release is not None  # carries_cause holds only for a release
        # What the hub says of the stream is true of it. A stream no longer than a batch (the
        # module link's) has nothing stored. A longer one had its earlier batches stored before
        # this record was read (FB-510), and the refusal says how many: read before the reset.
        before = state.stream.persisted
        refused = value_refused(
            not_in,
            adapter_id=session.adapter_id,
            door=Door.INGEST,
            instance_id=session.instance_id,
            release=release,
            then=(
                "the stream is refused and nothing of it is stored"
                if not before
                else (
                    f"the stream is refused: {before} of its records were stored before this "
                    "one, and nothing more of it is"
                )
            ),
        )
        refused.held = state.admission.held if state.admission is not None else ()
        self.admissions.note(refused)
        state.stream_received = 0
        state.buffer.clear()
        state.reset_stream()
        state.last_error = state.last_refusal = str(refused)
        await self._announce(session.adapter_id, self.clock())
        raise ValueRefusedError(
            str(refused),
            cause=causes.VALUE_NOT_IN_RELEASE,
            field=not_in.field,
            shown=not_in.shown,
        )

    async def receive_record(self, session_id: str, record_dict: dict[str, Any]) -> None:
        session = self._sessions.get(session_id)
        state = self._state.get(session_id)
        if session is None or state is None:
            # never one, or ended while its stream was open: nothing is taken under it (FB-459)
            msg = f"No session {label(session_id)}"
            raise SessionRefusedError(SESSION_UNKNOWN, msg)
        if not session.started:
            msg = f"Session {label(session_id)} is not started"
            raise ValueError(msg)
        refusal = self.gates.refusal(session.adapter_id)
        if refusal is not None:
            # refused while its stream was open, or pushed past begin_ingest
            await self._refuse_request(session.adapter_id, refusal, "Ingest", self.clock())
            raise refusal

        # Read under the session's agreed release (FB-428). A value outside it is refused by the
        # stream's cause where the release carries that cause, outside the catch-all below: a
        # record the door cannot read is skipped and counted, a value outside the agreement is not.
        release = self.agreed_release(session_id)
        not_agreed: NotInRelease | None = None
        try:
            record = read_record(record_dict, release=release)
        except NotInRelease as not_in:
            if not carries_cause(release, causes.VALUE_NOT_IN_RELEASE):
                self._not_read(session_id, state, not_in)
                return
            not_agreed = not_in
        except Exception as exc:
            self._not_read(session_id, state, exc)
            return
        if not_agreed is not None:
            await self.refuse_value(session_id, not_agreed)

        state.stream_received += 1
        state.buffer.append(record)
        await self.on_record_received(record)
        if len(state.buffer) >= self._batch_size:
            await self._flush(session_id, on_its_stream=True)

    @staticmethod
    def _not_read(session_id: str, state: SessionIngestState, error: Exception) -> None:
        """A record the door cannot read: skipped, counted and said."""
        state.parse_rejected += 1
        state.stream.received += 1
        state.stream.rejected += 1
        state.last_error = f"unparseable record: {error}"
        state.stream.errors.append(state.last_error)
        logger.warning("Session %s: %s", label(session_id), state.last_error)

    async def end_of_stream(self, session_id: str) -> str:
        """Store what the stream left in the buffer, then answer it: a stream is answered as
        taken only after it is stored (T-5, FB-374).

        The answer waits for the session's turn, so a flush that holds the stream's records
        ends before it is decided. A session that ended before that turn began (its goodbye
        came first) takes nothing: the stream is refused ``SESSION_UNKNOWN``, never answered as
        taken, and its module sends it again (FB-459). A turn that began while the session
        stood is completed, and the stream is answered as it was decided.
        """
        session = self._sessions.get(session_id)
        state = self._state.get(session_id)
        if session is None or state is None:
            msg = f"No session {label(session_id)}: it ended before its stream was answered"
            raise SessionRefusedError(SESSION_UNKNOWN, msg)
        async with state.one_at_a_time:
            if self._sessions.get(session_id) is not session:
                msg = f"No session {label(session_id)}: it ended before its stream was answered"
                raise SessionRefusedError(SESSION_UNKNOWN, msg)
            await self._flush_one(session, session_id, state, on_its_stream=True)
        session.records_received += state.stream_received  # taken: now it counts
        state.stream_received = 0
        if state.last_refusal is not None:
            # a stream is taken again: the refusal of an earlier one is no longer in force, and
            # the registry is told, so the status does not go on showing it
            if state.last_error == state.last_refusal:
                state.last_error = None
            state.last_refusal = None
            await self._announce(session.adapter_id, self.clock())
        summary = state.stream.summary()
        state.reset_stream()
        return summary

    async def flush_all(self) -> int:
        """Flush every session buffer (shutdown). Returns records persisted."""
        total = 0
        for session_id in list(self._state):
            try:
                outcome = await self._flush(session_id)
            except (SessionRefusedError, ClockRefusedError):
                # it ended meanwhile (FB-459), or its module is refused for its clock (FB-460):
                # nothing of it is taken, and its module still holds the records
                continue
            except StoreUnavailableError as exc:
                # a stream that had not been answered: its module still holds the records
                logger.error(
                    "Session %s: buffered records not stored at shutdown: %s",
                    label(session_id),
                    exc,
                )
                continue
            total += outcome.persisted if outcome else 0
        return total

    async def _flush(self, session_id: str, *, on_its_stream: bool = False) -> IngestOutcome | None:
        """Take what is buffered for the session, in the session's turn.

        ``on_its_stream`` says the batch is taken where the module's records arrive (its
        stream reached the batch size, or ended): only then is it judged as a probe of the
        module's clock. The hub's own periodic and shutdown flush judge nothing.

        A batch is taken under a session only if its turn began while the session stood
        (FB-459): a session that ended while the batch waited for its turn is
        ``SESSION_UNKNOWN``, and nothing of the batch is judged (its first records are not
        looked at) or stored. A turn that began before the session ended is completed."""
        session = self._sessions.get(session_id)
        state = self._state.get(session_id)
        if session is None or state is None:
            raise SessionRefusedError(SESSION_UNKNOWN, f"No session {label(session_id)}")
        if not state.buffer:
            return None
        async with state.one_at_a_time:
            if self._sessions.get(session_id) is not session:
                msg = f"No session {label(session_id)}: it ended before this batch was taken"
                raise SessionRefusedError(SESSION_UNKNOWN, msg)
            return await self._flush_one(session, session_id, state, on_its_stream=on_its_stream)

    async def _flush_one(
        self,
        session: AdapterSession,
        session_id: str,
        state: SessionIngestState,
        *,
        on_its_stream: bool = False,
    ) -> IngestOutcome | None:
        if not state.buffer:  # written by the flush this one waited for
            return None
        batch, state.buffer = state.buffer, []
        adapter_id = session.adapter_id
        try:
            # The module's clock is judged before its batch is taken (FB-460): a batch is not
            # taken before the hub has read its kept judgements (it waits on the read alone,
            # never on a write), nor while the module is refused, by a probe since the stream
            # began or by a kept refusal the read found.
            await self.pipeline.judgements_read()
            now = self.clock()
            refusal = self.gates.refusal(adapter_id)
            if refusal is None and on_its_stream:
                # Every batch of a stream is judged, not only the stream's start (FB-520), by
                # the newest reading the hub holds: while that is current the batch is no
                # probe; once it has grown old it is a probe with no measurement, at most one
                # a second. The batch brings no reading of its own: the stream's report was
                # judged where the stream began, and judged again after a newer one it would
                # look new and count as good. A refused module's batch is refused before it is
                # a probe, as its Ingest is: it proves its clock by Health and Register. And
                # the hub's own flush (periodic, or at its stop) judges nothing: a probe counts
                # where the module's records arrive, never when the hub empties a buffer.
                judged = self.gates.batch(adapter_id, now)
                if judged.transition is not None:
                    self._note_transition(adapter_id, judged.transition)
                if self.gates.unkept(adapter_id):
                    self.gates.keep()
                refusal = self.gates.refusal(adapter_id)
            if refusal is not None:
                state.stream_received = 0  # not taken: its module sends the stream again
                await self._refuse_request(adapter_id, refusal, "Ingest", now)
                raise refusal
            outcome = await self.pipeline.ingest(
                batch,
                adapter_id=session.adapter_id,
                manifest=session.manifest,
                firsts=state.firsts,
            )
        except StoreUnavailableError as exc:
            # Not taken: the module still holds these records and sends the stream again,
            # so nothing of the stream counts as received (transport contract T-5). It is
            # not an error of this session's records: the store says what is wrong with
            # it, and the module's link says what it was refused for. What the store kept
            # before it failed is stored, and is counted as stored.
            state.stream_received = 0
            state.stats.persisted += len(exc.stored)
            raise
        state.stats.add(outcome)
        self._merge_stream(state.stream, outcome)
        if outcome.errors:
            state.last_error = outcome.errors[-1]
        if self._ingest_log is not None and outcome.received:
            try:
                # the batch under its session's label: the id never leaves the link (FB-459)
                await _maybe_await(self._ingest_log(session.adapter_id, label(session_id), outcome))
            except Exception:  # pragma: no cover - the log never blocks ingestion
                logger.exception("ingest_log callback failed for %s", session.adapter_id)
        return outcome

    @staticmethod
    def _merge_stream(stream: IngestOutcome, outcome: IngestOutcome) -> None:
        stream.received += outcome.received
        stream.accepted += outcome.accepted
        stream.rejected += outcome.rejected
        stream.persisted += outcome.persisted
        stream.failed += outcome.failed
        stream.already_held += outcome.already_held
        stream.missing_context += outcome.missing_context
        stream.errors.extend(outcome.errors)
        for engine, n in outcome.by_engine.items():
            stream.by_engine[engine] = stream.by_engine.get(engine, 0) + n

    # -- hooks (no-ops here; subclasses may extend) --------------------------

    async def on_record_received(self, record: ContextualRecord) -> None:
        """Hook called for every parsed record before it is batched."""

    async def on_adapter_registered(self, session: AdapterSession) -> None:
        """Hook called after a session is created."""

    # -- observability --------------------------------------------------------

    def session_state(self, session_id: str) -> SessionIngestState | None:
        return self._state.get(session_id)

    def snapshot(self) -> dict[str, Any]:
        sessions = []
        for session_id, session in self._sessions.items():
            state = self._state.get(session_id)
            sessions.append(
                {
                    # the session by its label: its id never leaves the link (FB-459)
                    "session": label(session_id),
                    "adapter_id": session.adapter_id,
                    "state": session.state.value,
                    "clock_state": self.gates.state(session.adapter_id),
                    "started": session.started,
                    # when the module registered this session, by the hub's clock
                    "created_at": session.created_at.isoformat(),
                    "records_received": session.records_received,
                    "buffered": len(state.buffer) if state else 0,
                    "parse_rejected": state.parse_rejected if state else 0,
                    "stats": state.stats.to_dict() if state else None,
                    "admission": (
                        state.admission.describe() if state and state.admission else None
                    ),
                    "last_error": state.last_error if state else None,
                    "callback_url": state.callback_url if state else None,
                }
            )
        return {
            "batch_size": self._batch_size,
            "sessions": sessions,
            "clock_gates": self.gates.describe(),
            "admission": self.admissions.describe(),
            "pipeline": self.pipeline.describe(),
        }
