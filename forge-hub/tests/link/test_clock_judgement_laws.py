"""The laws of the hub's judgement of a module's clock across its process, over every sequence in a
bound (FB-460, FB-520).

One-clock record P-5 (fail closed on a clock: three consecutive bad probes in, three good ones
out), FB-093's hub half (each Register, Health and Ingest is a probe, at most one a second, a
measurement already judged is not a probe while it is current, a Register without one is not
counted; Register and Ingest refused while refused, Health answered), and A-25 HS-6 with row 16
and HS-L6 of
``docs/decisions/a-hub-that-does-not-stop.md`` (a refusal outlives the hub's process):

* **Law 1.** A module's standing with the hub's clock (refused or not, and under which state)
  that the hub shows as kept is the same after a restart as before it. Once the new process has
  read what is kept, its standing is the kept one, or the stricter where it judged the module
  itself meanwhile.
* **Law 2.** A refusal ends only by consecutive good probes, as many as the gate's threshold,
  counted by one process: never by a restart, a Register, a new session or a goodbye.
* **Law 3.** No record of a module is taken before its kept judgement has been read, and none
  while its gate is refused.
* **Law 4.** Every change of a gate's state is kept, or is shown as not kept; and a judgement not
  kept is written once the store answers.
* **Law 6.** No record of a module is taken on a reading older than its time, beyond the probes
  the rule counts (FB-520): a reading is current for three of the module's declared probe
  intervals, by the hub's clock from when the hub first judged it; a request, or a batch of a
  stream, that brings no reading newer than one the hub judged longer ago than that is a probe
  that is not good. A repeated reading that is still current is not a probe.
* **Law 7.** Probes that are not good, as many in a row as the gate's threshold, of any mix,
  refuse a module; only as many good ones in a row clear it (the owner's definition,
  2026-12-15). A refused module moves to the other refused state only on that many in a row of
  the other kind. The counts the gate shows are the rule's.

Law 5 (no Register, Health or probe of an Ingest waits on the hub's store, and a batch waits for
the read alone) is held by ``test_clock_gate_never_waits.py``, on the real servicer and hub app
with a store whose read and write wait on the test.

**How.** The real :class:`SpokeClockGates` with the real :class:`IngestPipeline` and
:class:`HubIngestServicer`, the Ingest answered by the real gRPC door
(:class:`ForgeAdapterServiceServicer`), over a :class:`MemoryRecordStore` that keeps the records
and the judgement rows as the database does. Each hub process reaches it by a connection of its
own (``another_connection``) and starts as the hub app's lifespan does: the store opened, then
``settle``. A change is kept in the background; after every step the harness waits for the
keeping the hub itself started, and never starts it for the hub. The steps: a Register, a
Health or an Ingest (``in``) carrying a good (``+``), an out-of-tolerance (``-``) or no (``0``)
measurement, each 1.5 s after the step before, over the one-second spacing (an Ingest offers a
record and carries a good one); an Ingest offering a record with the module's last measurement
sent again, half a second after the step before (``rec``: inside the one-second spacing and
inside the reading's time; not a probe when the hub judged the reading already, and after a
reading has grown old a repeat inside the second after a counted probe, and again after it); the
same 31 s after the step before (``rec31``: a busy module's next stream, so that a reading's age
crosses its limit over repeats that were each current); a Health with a bad measurement 0.1 s
after the step before (``burst``); an Ingest offering a record with the module's last
measurement again, a second after that measurement has grown old (``late``: three of its
declared probe intervals and one second on; a request with no measurement, unless this process
had not judged the reading yet); the module's goodbye (``bye``); the hub's process ends as a
crash ends it, and a new one starts over the same store (``restart``); the store stops answering
(``down``); and answers again, which the hub's health check finds (``up``). An Ingest here is a
stream of one record, so of one batch: its batch is judged again at the same instant as its
start, which counts nothing more (the multi-batch stream is held by example in
``test_a_reading_grows_old.py``). Each sequence starts from a store holding nothing for the
module, a kept refusal for a clock out of tolerance, one for a clock that cannot be read, or a
row the hub cannot read (put there otherwise: a class the record does not have), and answering
or not at the first start. Every sequence of ``DEPTH`` steps (4 by default: 43,850 sequences
from the eight starts, about thirty seconds; ``FORGE_CLOCK_LAWS_DEPTH=5``: 536,944, about five
minutes), on a gate of threshold ``THRESHOLD`` (2 by default: the least at which "consecutive"
and "counted by one process" can fail; the gate's code is the same at any threshold, and the
hub runs at 3: ``FORGE_CLOCK_LAWS_THRESHOLD``). After every step the hub is compared with
:class:`Oracle`, which states the rule and the laws from the steps alone and shares no code with
the gates: the module's state and the counts its gate shows, each answer, the records stored,
whether the hub has read, the row the store holds, and what is shown as kept. Eight hubs that
each break a law must be caught.

By example on the real hub app and the real link: ``test_clock_refusal_across_a_restart.py``.
"""

from __future__ import annotations

import asyncio
import itertools
import os
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from uuid import uuid4

import pytest
from tests.admission_specs import hub_admissions, mes_agreement
from tests.samples import module_manifest

from forge_core.clock import REFUSAL_CAUSE_HEADER, ClockGate, ClockJudgement, SpokeClockGates
from forge_core.link.proto_bridge import contextual_record_to_proto
from forge_core.link.serialization import pydantic_to_proto, spoke_time_to_headers
from forge_core.models.adapter import SpokeTime
from forge_core.models.contextual_record import (
    ContextualRecord,
    QualityCode,
    RecordLineage,
    RecordSource,
    RecordTimestamp,
    RecordValue,
)
from forge_hub.admission import Admission, Admissions
from forge_hub.ingest.pipeline import IngestPipeline
from forge_hub.link.grpc_server import STORAGE_UNAVAILABLE, ForgeAdapterServiceServicer
from forge_hub.link.hub_ingest import HubIngestServicer
from forge_hub.storage.clock_judgements import to_row
from forge_hub.storage.record_store import MemoryRecordStore

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Iterator

MODULE = "forge-mes"
DEPTH = int(os.environ.get("FORGE_CLOCK_LAWS_DEPTH", "4"))
THRESHOLD = int(os.environ.get("FORGE_CLOCK_LAWS_THRESHOLD", "2"))
#: Sequences explored from the eight starts, by depth.
SEQUENCES = {2: 344, 3: 3706, 4: 43850, 5: 536944}

OK, UNREADABLE, OUT = "OK", "CLOCK_UNREADABLE", "CLOCK_OUT_OF_TOLERANCE"
REFUSED = (UNREADABLE, OUT)
#: What a module reports: hub clock minus its own, in seconds. Its class, it-lan, allows 10 ms.
GOOD, BAD = -0.002, -0.25
#: A probe step comes this long after the step before: over the one-second spacing.
SPACED, SOON = 1.5, 0.1
#: ``rec`` comes this long after the step before: inside the one-second spacing, and inside a
#: reading's time; ``rec31`` comes this long after it: a busy module's next stream.
REC, REC31 = 0.5, 31.0
#: The module's FACTS spec declares a probe of its clock every 30 s. A reading the hub judged is
#: current for three of them, by the hub's clock (FB-520); ``late`` comes a second after that.
GOOD_FOR = 3 * 30.0
OLD = GOOD_FOR + 1.0
#: A kept row the hub cannot read: the store answers, and the read is refused by the row's cause.
NOT_IN_FORM = "a row not in form"
#: What the store holds for the module when the first process starts, and whether it answers.
KEPT = (None, OUT, UNREADABLE, NOT_IN_FORM)
STARTS: tuple[tuple[str | None, bool], ...] = tuple(itertools.product(KEPT, (True, False)))
STEPS = (
    "reg+",
    "reg-",
    "reg0",
    "hb+",
    "hb-",
    "hb0",
    "in+",
    "rec",
    "rec31",
    "late",
    "burst",
    "bye",
    "restart",
    "down",
    "up",
)
T0 = datetime(2026, 12, 14, 8, tzinfo=UTC)


def told(start: tuple[str | None, bool]) -> str:
    kept, answering = start
    what = "a row not in form" if kept == NOT_IN_FORM else f"{kept or 'nothing'} kept"
    return f"{what}, the store {'answering' if answering else 'not answering'}"


# ---------------------------------------------------------------------------
# The rule and the laws, from the steps alone
# ---------------------------------------------------------------------------


@dataclass
class Process:
    """One hub process, as the rule sees it."""

    read: bool
    state: str = OK
    #: Consecutive counted probes of each kind: good, out of tolerance, with no measurement.
    runs: dict[str, int] = field(default_factory=lambda: {"+": 0, "-": 0, "0": 0})
    #: The kinds of the counted probes since the last good one, in order: those not good.
    not_good: list[str] = field(default_factory=list)
    last_counted: float | None = None
    judged: int | None = None  # the number of the last measurement this process judged
    judged_at: float | None = None  # this process's time when it first judged that one
    session: bool = False


class Oracle:
    """What must be true after each step. It names no code of the hub."""

    def __init__(self, start: tuple[str | None, bool], threshold: int = THRESHOLD) -> None:
        self.threshold = threshold
        self.t = 0.0
        #: What the store holds for the module (a state, or nothing), and whether it answers.
        self.row, self.up = start
        self.records = 0
        #: The module's measurements, numbered; its last one with its kind, which it sends again
        #: until it makes another.
        self.made = 0
        self.last: tuple[int, str] | None = None
        #: Whether the step just applied met a reading that had grown old; whether it was counted
        #: as a probe; and how it refused a trusted module, if it did ("mix" or "run").
        self.aged = False
        self.counted = False
        self.entered: str | None = None
        self.p = self._new_process()

    def readable(self) -> bool:
        """The store answers, and what it holds can be read."""
        return self.up and self.row != NOT_IN_FORM

    def _new_process(self) -> Process:
        """A process starts: it reads what is kept if it can (the lifespan's read)."""
        process = Process(read=self.readable())
        if self.up and self.row in REFUSED:
            process.state = self.row
        return process

    def can(self, step: str) -> bool:
        if step in ("hb+", "hb-", "hb0", "in+", "burst", "bye"):
            return self.p.session
        if step in ("rec", "rec31", "late"):
            return self.p.session and self.last is not None
        if step == "down":
            return self.up
        if step == "up":
            return not self.up
        return True

    def measure(self, kind: str) -> None:
        if kind != "0":
            self.made += 1
            self.last = (self.made, kind)

    def probe(self, kind: str, *, register: bool = False) -> None:
        """One request judged as a probe of the module's clock (P-5, FB-093): it carries the
        module's last measurement, or none (``kind`` "0").

        The owner's definition (2026-12-15): the hub takes a module's records only while it
        holds a recent, good reading of that module's clock. Probes that are not good, as many
        in a row as the threshold, of any mix, refuse a trusted module, in the state of the
        last one's kind; as many good ones in a row clear it. A refused module moves to the
        other refused state only on that many in a row of the other kind."""
        p = self.p
        if kind == "0":
            if register:
                return  # a Register without a measurement is never counted
        else:
            assert self.last is not None
            number, kind = self.last
            if number != p.judged:
                p.judged, p.judged_at = number, self.t
            else:
                assert p.judged_at is not None
                if self.t - p.judged_at <= GOOD_FOR:
                    return  # the measurement already judged, and still current
                # grown old, and nothing newer brought: no measurement of the clock now
                kind, self.aged = "0", True
                if register:
                    return  # as a Register that carries none: never counted
        if p.last_counted is not None and self.t - p.last_counted < 1.0:
            return  # at most one probe a second
        p.last_counted, self.counted = self.t, True
        for k in p.runs:
            p.runs[k] = p.runs[k] + 1 if k == kind else 0
        if kind == "+":
            p.not_good = []
            if p.state != OK and p.runs["+"] >= self.threshold:
                p.state = OK
            return
        p.not_good.append(kind)
        refused_as = OUT if kind == "-" else UNREADABLE
        if p.state == OK:
            if len(p.not_good) >= self.threshold:
                p.state = refused_as
                self.entered = "mix" if len(set(p.not_good)) > 1 else "run"
        elif p.state != refused_as and p.runs[kind] >= self.threshold:
            p.state = refused_as

    def read(self) -> None:
        """What is kept is read: a kept refusal is applied, the stricter wins, and the good
        probes counted so far no longer count."""
        if self.row in REFUSED:
            self.p.runs["+"] = 0
            if self.p.state == OK:
                self.p.state = self.row
        self.p.read = True

    def apply(self, step: str) -> tuple[str, str | None]:
        """The step's answer: ("accepted" | "refused" | "answered" | "taken" | "unavailable" |
        "ended" | "-", and its cause)."""
        p = self.p
        self.aged = self.counted = False
        self.entered = None
        answer: tuple[str, str | None] = ("-", None)
        if step.startswith("reg"):
            self.t += SPACED
            self.measure(step[3])
            self.probe(step[3], register=True)
            if p.state != OK:
                answer = ("refused", p.state.lower())
            else:
                p.session = True
                answer = ("accepted", None)
        elif step.startswith("hb") or step == "burst":
            kind = "-" if step == "burst" else step[2]
            self.t += SOON if step == "burst" else SPACED
            self.measure(kind)
            self.probe(kind)
            answer = ("answered", None)
        elif step in ("in+", "rec", "rec31", "late"):
            if step == "in+":
                self.t += SPACED
                self.measure("+")
            self.t += {"rec": REC, "rec31": REC31, "late": OLD}.get(step, 0.0)
            if p.state == OK:  # a refused module's Ingest is refused before it is a probe
                self.probe("+")
            if p.state != OK:
                answer = ("refused", p.state.lower())
            elif not p.read:
                answer = ("unavailable", "not read")
            elif not self.up:
                answer = ("unavailable", "store")
            else:
                self.records += 1
                answer = ("taken", None)
        elif step == "bye":
            p.session = False
            answer = ("ended", None)
        elif step == "restart":
            self.p = self._new_process()
        elif step == "down":
            self.up = False
        elif step == "up":
            self.up = True
            if not p.read and self.readable():
                self.read()
        # the store answers and is read: every change is written, and it holds the standing
        if self.up and self.p.read and self.p.state != (self.row or OK):
            self.row = self.p.state
        return answer


def sequences(depth: int) -> Iterator[tuple[tuple[str | None, bool], tuple[str, ...]]]:
    """Every start, and every sequence of that length in which each step can act."""

    def extend(
        start: tuple[str | None, bool], prefix: tuple[str, ...], oracle: Oracle
    ) -> Iterator[tuple[str, ...]]:
        if len(prefix) == depth:
            yield prefix
            return
        for step in STEPS:
            if oracle.can(step):
                after = Oracle(start)
                for done in (*prefix, step):
                    after.apply(done)
                yield from extend(start, (*prefix, step), after)

    for start in STARTS:
        for steps in extend(start, (), Oracle(start)):
            yield start, steps


# ---------------------------------------------------------------------------
# The hub: the real gates, pipeline and servicer, the real Ingest door
# ---------------------------------------------------------------------------


class Context:
    """What the gRPC door reads of a call's context, and what it answers into it."""

    def __init__(self, metadata: dict[str, str]) -> None:
        self._metadata = metadata
        self.cause: str | None = None
        self.details = ""

    def auth_context(self) -> dict[str, list[bytes]]:
        return {}

    def invocation_metadata(self) -> list[tuple[str, str]]:
        return list(self._metadata.items())

    def set_code(self, code: Any) -> None:
        pass

    def set_details(self, details: str) -> None:
        self.details = details

    def set_trailing_metadata(self, trailer: Any) -> None:
        self.cause = dict(trailer).get(REFUSAL_CAUSE_HEADER)


class Once(Admissions):
    """The hub's decision, made once and given again: it is not these laws' subject."""

    def __init__(self) -> None:
        admissions = hub_admissions(MODULE)
        super().__init__(admissions.specs, releases=admissions.releases)
        self._made: Admission | None = None

    def admit(self, manifest: object, door: str, *, agreement: object) -> Admission:
        if self._made is None:
            self._made = super().admit(manifest, door, agreement=agreement)
        return self._made


MANIFEST = pydantic_to_proto(module_manifest(MODULE))
AGREEMENT = mes_agreement(MODULE)
DOWN = "the database does not answer (the test)"


def _record(n: int) -> ContextualRecord:
    return ContextualRecord(
        record_id=uuid4(),
        source=RecordSource(adapter_id=MODULE, system=MODULE, tag_path="mes.x"),
        timestamp=RecordTimestamp(source_time=T0 + timedelta(seconds=n)),
        value=RecordValue(raw=float(n), quality=QualityCode.GOOD, data_type="float64"),
        lineage=RecordLineage(
            schema_ref="forge://schemas/forge-mes/v0.1.0", adapter_id=MODULE, adapter_version="0.1"
        ),
    )


async def _one(record: ContextualRecord) -> AsyncIterator[Any]:
    yield contextual_record_to_proto(record)


@dataclass
class Kinds:
    """The hub's parts a sequence is played on: the real ones, or one that breaks a law."""

    gates: type[SpokeClockGates] = SpokeClockGates
    pipeline: type[IngestPipeline] = IngestPipeline
    servicer: type[HubIngestServicer] = HubIngestServicer


class Hub:
    """One hub process, over its own connection to the store's database."""

    def __init__(self, database: MemoryRecordStore, down: bool, kinds: Kinds, world: World) -> None:
        self.store = database.another_connection()
        self.store.unavailable = DOWN if down else None
        self.gates = kinds.gates(store=self.store.clock_judgements(), threshold=THRESHOLD)
        self.pipeline = kinds.pipeline(
            fallback_sink=self.store, gates=self.gates, clock=lambda: world.now
        )
        self.servicer = kinds.servicer(self.pipeline, admissions=ADMISSIONS)
        self.servicer.stale_seconds = 0  # a Register of the module replaces its session
        self.door = ForgeAdapterServiceServicer(self.servicer)
        self.sid: str | None = None

    async def start(self) -> None:
        """As the hub app's lifespan: the store opened, then what is kept is read."""
        await self.store.open()
        await self.gates.settle()


ADMISSIONS = Once()


class World:
    """The store's database, the hub process on it, and the module."""

    def __init__(self, start: tuple[str | None, bool], kinds: Kinds) -> None:
        kept, answering = start
        self.kinds = kinds
        self.now = T0
        self.database = MemoryRecordStore()
        if kept == NOT_IN_FORM:
            # as nothing the hub writes can be: a class the one-clock record does not have
            self.database.judgement_rows[MODULE] = (
                MODULE,
                OUT,
                "put there otherwise (the test)",
                "it-moon",
                T0,
                T0,
            )
        elif kept is not None:
            judgement = ClockJudgement(
                module_id=MODULE,
                state=kept,  # type: ignore[arg-type]
                cause="kept by the process before (the test)",
                tolerance_class="it-lan",
                since=T0 - timedelta(hours=1),
            )
            self.database.judgement_rows[MODULE] = to_row(judgement, T0 - timedelta(hours=1))
        self.down = not answering
        self.hub = Hub(self.database, self.down, kinds, self)
        #: The module's last measurement (its offset and when it took it), sent until it takes
        #: another; and the records it has offered.
        self.last: tuple[float, datetime] | None = None
        self.made = 0
        self.offered = 0

    def spoke_time(self, kind: str | None) -> SpokeTime:
        """What a request carries: a new measurement of ``kind`` ("0": none), or with None the
        module's last one again."""
        if kind == "0":
            return SpokeTime(transmit_time=self.now)
        if kind is not None:
            self.made += 1
            self.last = (GOOD if kind == "+" else BAD, T0 + timedelta(microseconds=self.made))
        assert self.last is not None
        offset, measured_at = self.last
        return SpokeTime(
            transmit_time=self.now,
            offset_seconds=offset,
            round_trip_seconds=0.004,
            measured_at=measured_at,
        )

    async def step(self, step: str) -> tuple[str, str | None]:
        hub = self.hub
        if step.startswith("reg"):
            self.now += timedelta(seconds=SPACED)
            answer = await hub.servicer.register(
                MANIFEST, agreement=AGREEMENT, spoke_time=self.spoke_time(step[3])
            )
            if not answer["accepted"]:
                return "refused", answer["refusal_cause"]
            hub.sid = answer["session_id"]
            await hub.servicer.configure(MODULE, hub.sid, {})
            await hub.servicer.start(MODULE, hub.sid)
            return "accepted", None
        if step.startswith("hb") or step == "burst":
            self.now += timedelta(seconds=SOON if step == "burst" else SPACED)
            kind = "-" if step == "burst" else step[2]
            assert hub.sid is not None
            await hub.servicer.health(MODULE, hub.sid, spoke_time=self.spoke_time(kind))
            return "answered", None
        if step in ("in+", "rec", "rec31", "late"):
            passes = {"in+": SPACED, "rec": REC, "rec31": REC31, "late": OLD}[step]
            self.now += timedelta(seconds=passes)
            assert hub.sid is not None
            headers = dict(spoke_time_to_headers(self.spoke_time("+" if step == "in+" else None)))
            context = Context(
                {"x-forge-adapter-id": MODULE, "x-forge-session-id": hub.sid, **headers}
            )
            self.offered += 1
            answer = await hub.door.Ingest(_one(_record(self.offered)), context)
            if answer.success:
                return "taken", None
            if context.cause == STORAGE_UNAVAILABLE:
                unread = "has not read its kept clock judgements" in context.details
                return "unavailable", "not read" if unread else "store"
            return "refused", context.cause
        if step == "bye":
            assert hub.sid is not None
            await hub.servicer.stop(MODULE, hub.sid)
            hub.sid = None
            return "ended", None
        if step == "restart":
            # the process ends as a crash ends it: nothing is closed, nothing written at its end
            self.hub = Hub(self.database, self.down, self.kinds, self)
            await self.hub.start()
            return "-", None
        if step == "down":
            self.down = True
            hub.store.unavailable = DOWN
            return "-", None
        # up: the store answers again, and the hub's health check finds it
        self.down = False
        hub.store.unavailable = None
        await hub.store.reach()
        settling = hub.gates.settling
        if settling is not None:
            await settling
        return "-", None

    def row(self) -> str | None:
        row = self.database.judgement_rows.get(MODULE)
        return row[1] if row is not None else None

    def shown_kept(self) -> bool:
        """The hub shows the module's standing as kept: its gate says so, or it has no gate
        and the hub has read what is kept."""
        gate = self.hub.gates.describe_gate(MODULE)
        return gate["kept"] is True if gate is not None else self.hub.gates.judgements_read

    async def keeping(self) -> None:
        """Wait for the keeping the hub started, if it started one."""
        while (task := self.hub.gates.settling) is not None and not task.done():
            await task

    def standing(self) -> tuple[str, str | None, str | None]:
        gate = self.hub.gates.describe_gate(MODULE)
        if gate is None:
            return OK, None, None
        return gate["state"], gate["cause"], gate["since"]

    def counts(self) -> tuple[int, int, int, int]:
        """What the module's gate shows in a row: good, out of tolerance, with no measurement,
        and not good of either kind; nothing counted while the process has no gate for it."""
        gate = self.hub.gates.describe_gate(MODULE)
        if gate is None:
            return 0, 0, 0, 0
        return (
            gate["consecutive_good"],
            gate["consecutive_out_of_tolerance"],
            gate["consecutive_unreadable"],
            gate["consecutive_not_good"],
        )


# ---------------------------------------------------------------------------
# One sequence, compared after every step
# ---------------------------------------------------------------------------


async def play(
    start: tuple[str | None, bool],
    steps: tuple[str, ...],
    kinds: Kinds | None = None,
    seen: set[str] | None = None,
) -> str | None:
    """The first difference between the hub and the laws, told with the steps; None if none."""
    world, oracle = World(start, kinds or Kinds()), Oracle(start)
    seen = seen if seen is not None else set()
    await world.hub.start()
    await world.keeping()
    found = _compare(world, oracle, "the start", ("-", None), ("-", None), None, False)
    if found is not None:
        return f"from {told(start)}, at the start: {found}"
    for n, step in enumerate(steps, start=1):
        before, shown_kept = world.standing(), world.shown_kept()
        was = (oracle.p.state, oracle.row, oracle.p.read, oracle.up)
        expected = oracle.apply(step)
        got = await world.step(step)
        await world.keeping()  # what the hub itself started, never started for it
        _classify(step, was, oracle, expected, seen)
        found = _compare(world, oracle, step, expected, got, before, shown_kept)
        if found is not None:
            return f"from {told(start)}, after [{', '.join(steps[:n])}]: {found}"
    return None


def _compare(
    world: World,
    oracle: Oracle,
    step: str,
    expected: tuple[str, str | None],
    got: tuple[str, str | None],
    before: tuple[str, str | None, str | None] | None,
    shown_kept: bool,
) -> str | None:
    gates = world.hub.gates
    state, rule = gates.state(MODULE), oracle.p.state
    run = f"not good in a row: [{', '.join(oracle.p.not_good)}]"
    if state != rule:
        if rule != OK and state == OK:
            if step in ("the start", "restart", "up"):
                law = 1  # what was kept
            elif oracle.entered is None:
                law = 2  # refused before this step, and the hub let it go
            else:  # refused by this step: an old reading of one kind, or any run
                law = 6 if oracle.aged and oracle.entered == "run" else 7
            return f"law {law}: the module is trusted; the rule says {rule} ({run})"
        return f"the module is {state}; the rule says {rule} ({run})"
    p = oracle.p
    counts = (p.runs["+"], p.runs["-"], p.runs["0"], len(p.not_good))
    if world.counts() != counts:
        # an old reading miscounted; what was counted lost to a goodbye or a Register that
        # counts nothing (law 2: never ended but by good probes); or the rule's count itself
        lost = step == "bye" or (step.startswith("reg") and not oracle.counted)
        law = 6 if oracle.aged else 2 if lost else 7
        return (
            f"law {law}: the gate shows (good, out of tolerance, unreadable, not good) in a row "
            f"{world.counts()}; the rule counts {counts}"
        )
    if step == "restart" and oracle.up and shown_kept and world.standing() != before:
        return f"law 1: the standing {before}, shown as kept, became {world.standing()}"
    if got != expected:
        if got[0] == "taken" or expected == ("unavailable", "not read"):
            law = "law 3: "
        else:
            law = "law 2: " if got[0] == "accepted" else ""
        return f"{law}the {step} was answered {got}; the rule says {expected}"
    stored = len(world.database._rows)
    if stored != oracle.records:
        return f"law 3: {stored} records are stored; the rule says {oracle.records}"
    if gates.judgements_read != oracle.p.read:
        law = "law 4: " if oracle.p.read else "law 3: "
        return f"{law}the hub has read what is kept: {gates.judgements_read}; rule: {oracle.p.read}"
    if not oracle.p.read and gates.unread() is None:
        return "law 3: the hub has not read what is kept, and its status does not say so"
    row = world.row()
    if oracle.row == NOT_IN_FORM:
        if world.database.judgement_rows[MODULE][3] != "it-moon":
            return "law 4: a kept row the hub could not read was written over"
    elif (row or OK) != (oracle.row or OK):
        return f"law 4: the store holds {row}; the rule says {oracle.row}"
    described = gates.describe_gate(MODULE)
    # a module with no gate in this process: kept when the hub has read and the store holds
    # nothing that refuses it
    kept = described["kept"] if described is not None else gates.judgements_read
    if kept and (row or OK) != state:
        return f"law 4: the gate is {state}, shown as kept, and the store holds {row}"
    if oracle.readable() and not (gates.judgements_read and kept):
        return "law 4: the store answers, and the gate's last change is still not kept"
    if gates.judgements_read and gates.describe_judgements()["not_kept"] != (0 if kept else 1):
        return "law 4: a change not kept is not counted on the hub's status"
    return None


def _classify(
    step: str,
    was: tuple[str, str | None, bool, bool],
    oracle: Oracle,
    expected: tuple[str, str | None],
    seen: set[str],
) -> None:
    """Which of the laws' cases a step met, for the test of the bound."""
    state_was, row_was, read_was, up_was = was
    if step == "restart":
        if up_was and row_was in REFUSED:
            seen.add("a kept refusal read at a start")
        if up_was and row_was == NOT_IN_FORM:
            seen.add("a start over a row not in form")
        if state_was in REFUSED and row_was != state_was:
            seen.add("a refusal not kept when its process ended")
        if not up_was:
            seen.add("a start with the store not answering")
    if step == "up" and not read_was and row_was in REFUSED:
        if state_was == OK:
            seen.add("a kept refusal applied to a gate made while not read")
        else:
            seen.add("a kept refusal read while the process had refused too")
    if step == "up" and read_was and state_was != (row_was or OK):
        seen.add("a change not kept, written when the store answers")
    if state_was in REFUSED and oracle.p.state == OK:
        seen.add("a refusal cleared by good probes")
    if state_was == OK and oracle.p.state in REFUSED:
        seen.add(f"refused: {oracle.p.state}")
    if oracle.entered == "mix":
        seen.add("refused by a mix of probes that were not good")
    if state_was in REFUSED and oracle.p.state in REFUSED and state_was != oracle.p.state:
        seen.add("from one refusal to the other")
    if (
        state_was in REFUSED
        and oracle.p.state == state_was
        and oracle.counted
        and oracle.p.not_good
        and len(set(oracle.p.not_good[-oracle.threshold :])) > 1
    ):
        seen.add("a refused module kept in its state by a mix")
    if step.startswith("reg") and expected[0] == "refused":
        seen.add(f"a Register refused ({step})")
    if step in ("in+", "rec", "rec31", "late"):
        seen.add(f"a record {expected[0]}{f' ({expected[1]})' if expected[1] else ''}")
    if step in ("late", "rec31") and oracle.aged:
        seen.add("a reading grown old, a request with no measurement")
        if state_was == OK and oracle.p.state == UNREADABLE:
            seen.add("refused for bringing no new reading")
    judged_at = oracle.p.judged_at
    # the step before it, 31 s earlier, still found the reading current
    crossed = judged_at is not None and oracle.t - REC31 - judged_at <= GOOD_FOR
    if step == "rec31" and oracle.aged and crossed:
        seen.add("a reading grown old over repeats that were each current")
    if step == "rec" and oracle.aged and not oracle.counted:
        seen.add("an old reading repeated inside the second after a counted probe")
    if step == "late" and not oracle.aged and state_was == OK:
        seen.add("a reading the new process had not judged, repeated late: new to it")
    if step == "bye" and state_was in REFUSED:
        seen.add("a goodbye while refused")


# ---------------------------------------------------------------------------
# The tests
# ---------------------------------------------------------------------------

#: The cases of the laws the bound must reach.
CASES = {
    "a kept refusal read at a start",
    "a refusal not kept when its process ended",
    "a start with the store not answering",
    "a start over a row not in form",
    "a kept refusal applied to a gate made while not read",
    "a kept refusal read while the process had refused too",
    "a change not kept, written when the store answers",
    "a refusal cleared by good probes",
    f"refused: {OUT}",
    f"refused: {UNREADABLE}",
    "refused by a mix of probes that were not good",
    "from one refusal to the other",
    "a refused module kept in its state by a mix",
    "a Register refused (reg0)",
    "a Register refused (reg+)",
    "a Register refused (reg-)",
    "a record taken",
    "a record refused (clock_out_of_tolerance)",
    "a record refused (clock_unreadable)",
    "a record unavailable (not read)",
    "a record unavailable (store)",
    "a goodbye while refused",
    "a reading grown old, a request with no measurement",
    "refused for bringing no new reading",
    "a reading grown old over repeats that were each current",
    "an old reading repeated inside the second after a counted probe",
    "a reading the new process had not judged, repeated late: new to it",
}


def test_every_sequence_keeps_the_laws() -> None:
    assert DEPTH >= 4, "the bound reaches every case of the laws from a depth of 4"

    async def every() -> tuple[int, set[str]]:
        seen: set[str] = set()
        count = 0
        for start, steps in sequences(DEPTH):
            count += 1
            found = await play(start, steps, seen=seen)
            assert found is None, found
        return count, seen

    count, seen = asyncio.run(every())
    assert seen <= CASES, f"not expected: {sorted(seen - CASES)}"
    # the bound is stated at threshold 2; at a higher one a refusal takes more steps, and which
    # steps can act (a session) depends on it
    if THRESHOLD == 2:
        assert count == SEQUENCES.get(DEPTH, count), (
            f"{count} sequences of {DEPTH} steps; {SEQUENCES[DEPTH]} were explored before. The "
            "steps or the rule changed: update SEQUENCES only after confirming it was meant."
        )
        assert seen == CASES, f"not reached: {sorted(CASES - seen)}"


def test_the_bound() -> None:
    """Fifteen steps from eight starts; the counts at depths 2 and 3; and the oracle states the
    rule as P-5, FB-093 and the owner's definition of 2026-12-15 write it, at the hub's
    threshold of three."""
    assert len(STEPS) == 15 and len(STARTS) == 8
    if THRESHOLD == 2:
        assert [sum(1 for _ in sequences(d)) for d in (2, 3)] == [SEQUENCES[2], SEQUENCES[3]]
    oracle = Oracle((None, True), threshold=3)
    for step in ("reg-", "hb-"):
        oracle.apply(step)
    assert oracle.p.state == OK  # two bad probes: still trusted
    oracle.apply("burst")  # inside the second: not counted
    assert oracle.p.state == OK
    oracle.apply("hb-")
    assert oracle.p.state == OUT and oracle.row == OUT  # three: refused, and kept
    assert oracle.apply("in+") == ("refused", OUT.lower())
    oracle.apply("restart")
    assert oracle.p.state == OUT  # read at the start
    for step in ("reg+", "reg+"):
        assert oracle.apply(step) == ("refused", OUT.lower())
    oracle.apply("restart")  # the two good probes do not count in the next process
    assert oracle.apply("reg+")[0] == "refused" and oracle.apply("reg+")[0] == "refused"
    assert oracle.apply("reg+") == ("accepted", None)  # three, counted by one process
    assert oracle.apply("rec") == ("taken", None)  # judged already: not a probe, and taken
    oracle.apply("down")
    oracle.apply("restart")
    assert not oracle.p.read and oracle.apply("reg0") == ("accepted", None)
    assert oracle.apply("in+") == ("unavailable", "not read")
    oracle.row = OUT  # as another process kept it
    oracle.apply("up")
    assert oracle.p.state == OUT and oracle.p.read  # applied to the gate made meanwhile

    # FB-520, at the hub's threshold: a reading is current for ninety seconds, and a module
    # that brings nothing newer is refused at its third request after that
    oracle = Oracle((None, True), threshold=3)
    assert oracle.apply("reg+") == ("accepted", None)
    assert oracle.apply("rec") == ("taken", None)  # the same reading at once: not a probe
    assert oracle.p.runs == {"+": 1, "-": 0, "0": 0} and GOOD_FOR == 90.0
    assert oracle.apply("late") == ("taken", None)  # 91 s on: no measurement, one of three
    assert oracle.apply("rec") == ("taken", None)  # inside the second: not counted
    assert oracle.apply("late") == ("taken", None) and oracle.p.runs["0"] == 2
    assert oracle.apply("late") == ("refused", UNREADABLE.lower())  # the third refuses it
    oracle.apply("restart")  # the refusal was kept
    assert oracle.p.state == UNREADABLE

    # the owner's definition: three in a row that are not good, of any mix, refuse; the state is
    # the last one's kind, and a refused module changes state only on three of the other kind
    oracle = Oracle((None, True), threshold=3)
    assert oracle.apply("reg+") == ("accepted", None)
    for step in ("hb-", "hb0"):
        oracle.apply(step)
    assert oracle.p.state == OK and oracle.p.not_good == ["-", "0"]
    oracle.apply("hb-")
    assert oracle.p.state == OUT and oracle.entered == "mix"
    for step in ("hb0", "hb0", "hb-", "hb0", "hb0"):  # never three of the other kind in a row
        oracle.apply(step)
        assert oracle.p.state == OUT
    oracle.apply("hb0")
    assert oracle.p.state == UNREADABLE  # three in a row of the other kind
    for step in ("hb+", "hb+", "hb-", "hb+", "hb+"):  # a bad one starts the good count over
        oracle.apply(step)
        assert oracle.p.state == UNREADABLE
    oracle.apply("hb+")
    assert oracle.p.state == OK and oracle.p.not_good == []

    # a busy module's streams repeat one reading 31 s apart: its age runs from when the hub
    # judged it, so the third repeat (93 s) is a probe with no measurement
    oracle = Oracle((None, True), threshold=3)
    assert oracle.apply("reg+") == ("accepted", None)
    for _ in range(2):
        assert oracle.apply("rec31") == ("taken", None) and not oracle.counted
    assert oracle.apply("rec31") == ("taken", None) and oracle.aged and oracle.counted
    # an old reading repeated inside the second after that probe is not counted; after it, is
    assert oracle.apply("rec") == ("taken", None) and not oracle.counted
    assert oracle.apply("rec") == ("taken", None) and oracle.counted  # a second after the probe
    assert oracle.p.runs["0"] == 2


# ---- hubs that break a law: each must be caught ------------------------------------------------


class ForgetsWhatIsKept(SpokeClockGates):
    """Law 1: what is read at a start is not taken up, as before FB-460."""

    def _take_up(self, kept: list[ClockJudgement]) -> None:
        super()._take_up([])


class AGoodbyeClearsTheGate(HubIngestServicer):
    """Law 2: the module's goodbye takes its gate, so its next Register makes a trusted one."""

    async def stop(self, adapter_id: str, session_id: str, graceful: bool = True) -> dict[str, Any]:
        result = await super().stop(adapter_id, session_id, graceful)
        self.gates._gates.pop(adapter_id, None)
        return result


class TakesBeforeReading(IngestPipeline):
    """Law 3: a batch is taken before the hub has read what is kept."""

    async def judgements_read(self) -> None:
        return None


class ShownKeptNotWritten(SpokeClockGates):
    """Law 4: a change is marked kept and never written."""

    async def _keep(self) -> None:
        await self.read()
        for entry in self._gates.values():
            entry.kept = entry.judgement


class NeverKeeps(SpokeClockGates):
    """Law 4: the hub never starts the keeping; what changed waits for nothing."""

    def keep(self) -> None:
        return None


class DeafToTheStore(SpokeClockGates):
    """Law 4: the store answering again is not heard; what was not kept waits for a probe."""

    def _answering(self) -> None:
        return None


class AReadingNeverGrowsOld(SpokeClockGates):
    """Law 6: a reading the hub judged stays current for ever (the fault of FB-520)."""

    def declare(
        self, adapter_id: str, tolerance_class: str, probe_interval_seconds: float | None = None
    ) -> Any:
        return super().declare(adapter_id, tolerance_class, float("inf"))


class _OneKindAtATime(ClockGate):
    """From OK only a run of one kind refuses: each kind counted alone, zeroing the other."""

    @property
    def not_good(self) -> int:
        return max(self._unreadable, self._out_of_tolerance)


class KindsZeroEachOther(SpokeClockGates):
    """Law 7: the rule before the owner's definition of 2026-12-15. A clock that alternates
    between no measurement and one out of tolerance is never refused (the gate-2 review of
    FB-520's first round: 72 of 72 streams of a clock 5 s off taken)."""

    def declare(
        self, adapter_id: str, tolerance_class: str, probe_interval_seconds: float | None = None
    ) -> Any:
        gate = super().declare(adapter_id, tolerance_class, probe_interval_seconds)
        gate.__class__ = _OneKindAtATime
        return gate


BROKEN = (
    Kinds(gates=ForgetsWhatIsKept),
    Kinds(servicer=AGoodbyeClearsTheGate),
    Kinds(pipeline=TakesBeforeReading),
    Kinds(gates=ShownKeptNotWritten),
    Kinds(gates=DeafToTheStore),
    Kinds(gates=NeverKeeps),
    Kinds(gates=AReadingNeverGrowsOld),
    Kinds(gates=KindsZeroEachOther),
)


def _name(kinds: Kinds) -> str:
    return next(
        kind.__name__
        for kind in (kinds.gates, kinds.pipeline, kinds.servicer)
        if kind not in (SpokeClockGates, IngestPipeline, HubIngestServicer)
    )


@pytest.mark.parametrize("kinds", BROKEN, ids=_name)
def test_a_hub_that_breaks_a_law_is_caught(kinds: Kinds) -> None:
    async def first() -> str | None:
        for start, steps in sequences(4):
            found = await play(start, steps, kinds)
            if found is not None:
                return found
        return None

    found = asyncio.run(first())
    assert found is not None, f"{_name(kinds)} kept the laws on every sequence"
    assert found.startswith("from "), found
