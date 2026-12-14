"""The hub's judgement of each module's clock is kept beyond its process (FB-460).

The type a judgement is kept as and restored from (:class:`ClockJudgement`), how a gate takes up
a kept one (:meth:`ClockGate.hold_to`: the stricter wins), and how the gates keep each change
(:meth:`SpokeClockGates.keep`, in the background; :meth:`SpokeClockGates.settle` at a start and a
stop): in effect at once, written when the store answers, one round in one statement with each
gate's judgement as it stands when it is sent, shown as not kept until it is, never written before
what is kept has been read, and told when it changed outside a module's request. The laws over
every sequence in a bound are ``forge-hub/tests/link/test_clock_judgement_laws.py``; that no
request waits on the store, ``forge-hub/tests/link/test_clock_gate_never_waits.py``.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, get_args

import pytest
from pydantic import ValidationError

from forge_core.clock import (
    CLOCK_OK,
    CLOCK_OUT_OF_TOLERANCE,
    CLOCK_REFUSED_STATES,
    CLOCK_STATES,
    CLOCK_UNREADABLE,
    ClockGate,
    ClockJudgement,
    ClockState,
    JudgementStoreError,
    MemoryClockJudgements,
    SpokeClockGates,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

T = datetime(2026, 12, 14, 8, tzinfo=UTC)
MODULE = "forge-mes"


def judgement(state: str = CLOCK_OUT_OF_TOLERANCE, **changed: object) -> ClockJudgement:
    fields: dict[str, object] = {
        "module_id": MODULE,
        "state": state,
        "cause": "the clock was 0.25 s off (the test)",
        "tolerance_class": "it-lan",
        "since": T,
    }
    return ClockJudgement.model_validate(fields | changed)


class Flaky(MemoryClockJudgements):
    """Memory that stops answering when told, and calls its listener when it answers again."""

    def __init__(self) -> None:
        super().__init__()
        self.down: str | None = None
        self.listener = None
        self.writes = 0
        self.rounds: list[list[str]] = []

    def _ask(self) -> None:
        if self.down is not None:
            raise JudgementStoreError(self.down)

    async def read(self) -> list[ClockJudgement]:
        self._ask()
        return await super().read()

    async def write(self, judgements: Sequence[ClockJudgement]) -> None:
        self._ask()
        self.writes += 1
        self.rounds.append([one.module_id for one in judgements])
        await super().write(judgements)

    def on_answering(self, listener):  # type: ignore[no-untyped-def]
        self.listener = listener

    def answers(self) -> None:
        self.down = None
        if self.listener is not None:
            self.listener()


def probes(gates: SpokeClockGates, offset: float | None, n: int, *, start: int = 0) -> None:
    """``n`` probes of forge-mes 30 s apart, each a new measurement of ``offset``."""
    for i in range(start, start + n):
        at = T + timedelta(seconds=30 * (i + 1))
        if offset is None:
            gates.probe(MODULE, at)
        else:
            gates.probe(
                MODULE,
                at,
                offset_seconds=offset,
                round_trip_seconds=0.004,
                measured_at=at - timedelta(seconds=1),
            )


# -- the type ---------------------------------------------------------------------------------


def test_the_states_a_judgement_names_are_the_gates_closed_set() -> None:
    assert get_args(ClockState) == CLOCK_STATES == (CLOCK_OK, *CLOCK_REFUSED_STATES)
    assert judgement().refused and not judgement(CLOCK_OK).refused


@pytest.mark.parametrize(
    ("changed", "where"),
    [
        ({"state": "MAYBE"}, "state"),
        ({"module_id": ""}, "module_id"),
        ({"cause": ""}, "cause"),
        ({"tolerance_class": "it-moon"}, "tolerance_class"),
        ({"since": datetime(2026, 12, 14, 8)}, "since"),  # noqa: DTZ001 - a time with no zone
        ({"since": "2026-12-14T08:00:00+00:00"}, "since"),  # a text is not a time: strict
        ({"written_at": T}, "written_at"),  # nothing beside the judgement
    ],
)
def test_a_value_not_in_form_is_refused(changed: dict[str, object], where: str) -> None:
    with pytest.raises(ValidationError) as refused:
        judgement(**changed)
    assert where in str(refused.value)


# -- a gate takes up what is kept ---------------------------------------------------------------


def _refused_gate(state_offset: float | None, at: datetime) -> ClockGate:
    gate = ClockGate("spoke:forge-mes", tolerance_class="it-lan")
    for i in range(3):
        gate.observe(state_offset, at + timedelta(seconds=i))
    return gate


def test_a_kept_refusal_refuses_a_trusted_gate_and_its_good_probes_no_longer_count() -> None:
    gate = ClockGate("spoke:forge-mes", tolerance_class="it-lan")
    gate.observe(0.001, T)
    gate.observe(0.001, T)  # two good probes counted while the hub had not read
    assert gate.hold_to(judgement()) is True
    assert (gate.state, gate.cause, gate.since) == (CLOCK_OUT_OF_TOLERANCE, judgement().cause, T)
    assert gate.observe(0.001, T) is None  # one good probe: the count began again
    assert gate.observe(0.001, T) is None
    cleared = gate.observe(0.001, T)
    assert cleared is not None and cleared.state == CLOCK_OK


def test_a_gate_refused_here_keeps_its_own_state_since_the_earlier_of_the_two() -> None:
    later = T + timedelta(hours=1)
    gate = _refused_gate(None, later)  # unreadable in this process
    gate.observe(0.001, later)
    assert gate.hold_to(judgement(since=T)) is False  # out of tolerance kept, before
    assert (gate.state, gate.since) == (CLOCK_UNREADABLE, T)
    assert gate.describe()["consecutive_good"] == 0
    gate = _refused_gate(None, T)  # refused at its third probe, 2 s after T
    assert gate.hold_to(judgement(since=later)) is False
    assert gate.since == T + timedelta(seconds=2)  # its own began earlier


def test_a_kept_trusted_judgement_changes_nothing() -> None:
    gate = ClockGate("spoke:forge-mes", tolerance_class="it-lan")
    gate.observe(0.001, T)
    assert gate.hold_to(judgement(CLOCK_OK)) is False
    assert gate.state == CLOCK_OK and gate.describe()["consecutive_good"] == 1


# -- the gates keep each change -------------------------------------------------------------------


async def test_a_change_is_in_effect_at_once_and_kept_when_settled() -> None:
    store = MemoryClockJudgements()
    gates = SpokeClockGates(store=store)
    await gates.settle()  # the start's read
    gates.declare(MODULE, "it-lan")
    probes(gates, -0.25, 3)
    assert gates.state(MODULE) == CLOCK_OUT_OF_TOLERANCE  # in effect before any write
    assert gates.unkept(MODULE) and gates.describe_gate(MODULE)["kept"] is False
    await gates.settle()
    assert not gates.unkept(MODULE) and gates.describe_gate(MODULE)["kept"] is True
    kept = store.kept[MODULE]
    assert kept.state == CLOCK_OUT_OF_TOLERANCE and kept.since == T + timedelta(seconds=90)
    probes(gates, 0.001, 3, start=3)
    await gates.settle()
    cleared = store.kept[MODULE]
    assert cleared.state == CLOCK_OK and cleared.since == T + timedelta(seconds=180)
    assert "after 3 consecutive good probes" in cleared.cause


async def test_a_new_process_reads_the_refusal_and_needs_three_good_probes() -> None:
    store = MemoryClockJudgements()
    first = SpokeClockGates(store=store)
    await first.settle()
    first.declare(MODULE, "it-lan")
    probes(first, None, 3)
    await first.settle()

    second = SpokeClockGates(store=store)
    assert second.unread() is not None  # nothing is known before the read
    await second.settle()
    assert second.unread() is None
    assert second.state(MODULE) == CLOCK_UNREADABLE
    gate = second.describe_gate(MODULE)
    assert gate["restored"] is True and gate["kept"] is True
    assert gate["since"] == first.describe_gate(MODULE)["since"]
    assert gate["consecutive_good"] == 0
    second.declare(MODULE, "it-lan")  # its Register: the gate stays as it was taken up
    probes(second, 0.001, 2)
    assert second.state(MODULE) == CLOCK_UNREADABLE
    probes(second, 0.001, 1, start=2)
    assert second.state(MODULE) == CLOCK_OK


async def test_a_store_that_does_not_answer_holds_back_the_read_and_every_write() -> None:
    store = Flaky()
    store.kept[MODULE] = judgement()  # kept by a process before
    store.down = "the database does not answer"
    gates = SpokeClockGates(store=store)
    await gates.settle()
    unread = gates.unread()
    assert unread is not None and "the database does not answer" in unread
    assert "takes no record of any module" in unread
    described = gates.describe_judgements()
    assert described["read"] is False and described["not_read_because"] == store.down
    # a module registers meanwhile and is refused by this process for another cause
    gates.declare(MODULE, "it-lan")
    probes(gates, None, 3)
    assert gates.state(MODULE) == CLOCK_UNREADABLE
    await gates.settle()
    assert store.writes == 0  # nothing is written before what is kept is read
    assert gates.describe_gate(MODULE)["kept"] is False
    store.answers()  # the listener: read, then write
    assert gates.settling is not None
    await gates.settling
    assert gates.unread() is None
    kept = store.kept[MODULE]
    # the stricter wins: refused here too, so this process's state, since the earlier one
    assert (kept.state, kept.since) == (CLOCK_UNREADABLE, T)
    assert gates.describe_gate(MODULE)["kept"] is True


async def test_a_write_that_fails_is_shown_and_written_when_the_store_answers(
    caplog: pytest.LogCaptureFixture,
) -> None:
    store = Flaky()
    gates = SpokeClockGates(store=store)
    await gates.settle()
    gates.declare(MODULE, "it-lan")
    store.down = "the database does not answer"
    probes(gates, -0.25, 3)
    with caplog.at_level(logging.ERROR, logger="forge_core.clock"):
        await gates.settle()
        await gates.settle()  # tried again: said once per cause
    said = [r for r in caplog.records if "are not kept" in r.getMessage()]
    assert len(said) == 1
    described = gates.describe_judgements()
    assert described["not_kept"] == 1 and described["not_kept_modules"] == [MODULE]
    assert described["last_write_failure"]["cause"] == store.down
    store.answers()
    await gates.settling  # type: ignore[misc]
    assert store.kept[MODULE].state == CLOCK_OUT_OF_TOLERANCE
    assert gates.describe_judgements()["not_kept"] == 0
    assert gates.describe_judgements()["last_write_failure"] is None


async def test_writing_what_is_kept_asks_the_store_nothing() -> None:
    store = Flaky()
    gates = SpokeClockGates(store=store)
    await gates.settle()
    gates.declare(MODULE, "it-lan")
    probes(gates, -0.25, 3)
    await gates.settle()
    await gates.settle()
    store.answers()  # the store answering again with nothing to do starts nothing
    assert store.writes == 1 and gates.settling is None


async def test_at_the_stop_what_is_not_kept_is_written_once_more(
    caplog: pytest.LogCaptureFixture,
) -> None:
    store = Flaky()
    gates = SpokeClockGates(store=store)
    await gates.settle()
    gates.declare(MODULE, "it-lan")
    store.down = "the database does not answer"
    probes(gates, -0.25, 3)
    await gates.settle()
    store.down = None  # it answers, and nothing has asked it yet
    await gates.close()
    assert store.kept[MODULE].state == CLOCK_OUT_OF_TOLERANCE
    assert store.listener is None  # no longer listened to

    lost = SpokeClockGates(store=Flaky())
    lost.store.down = "the database does not answer"  # type: ignore[attr-defined]
    await lost.settle()
    with caplog.at_level(logging.ERROR, logger="forge_core.clock"):
        await lost.close()
    assert "stops with clock judgements not kept" in caplog.text


async def test_a_row_the_store_cannot_read_holds_back_every_record_with_its_cause() -> None:
    class Refusing(MemoryClockJudgements):
        async def read(self) -> list[ClockJudgement]:
            msg = "the kept clock judgement of module 'forge-mes' cannot be read (the test)"
            raise JudgementStoreError(msg)

    gates = SpokeClockGates(store=Refusing())
    await gates.settle()
    unread = gates.unread()
    assert unread is not None and "'forge-mes' cannot be read" in unread


# -- the keeping is in the background; what changed is told (the gate-2 review of FB-460) --------


class Held(MemoryClockJudgements):
    """Memory whose read and write each wait until the test lets them go."""

    def __init__(self) -> None:
        super().__init__()
        self.read_gate, self.write_gate = asyncio.Event(), asyncio.Event()
        self.reads, self.rounds = 0, []  # type: ignore[var-annotated]

    async def read(self) -> list[ClockJudgement]:
        self.reads += 1
        await self.read_gate.wait()
        return await super().read()

    async def write(self, judgements: Sequence[ClockJudgement]) -> None:
        self.rounds.append([(one.module_id, one.state) for one in judgements])
        await self.write_gate.wait()
        await super().write(judgements)


async def _spin() -> None:
    for _ in range(20):
        await asyncio.sleep(0)


async def test_kept_is_not_known_before_the_read_and_false_while_a_change_is_not_written() -> None:
    store = Held()
    gates = SpokeClockGates(store=store)
    gates.declare(MODULE, "it-lan")
    gate = gates.describe_gate(MODULE)
    assert (gate["kept"], gate["judgements_read"]) == (None, False)  # nothing known yet
    probes(gates, -0.25, 3)
    assert gates.describe_gate(MODULE)["kept"] is False  # a change not written
    store.read_gate.set()
    store.write_gate.set()
    await gates.settle()
    gate = gates.describe_gate(MODULE)
    assert (gate["kept"], gate["judgements_read"]) == (True, True)


async def test_restored_ends_at_the_first_change_this_process_makes() -> None:
    store = MemoryClockJudgements()
    store.kept[MODULE] = judgement(CLOCK_UNREADABLE)
    gates = SpokeClockGates(store=store)
    await gates.settle()
    gates.declare(MODULE, "it-lan")
    assert gates.describe_gate(MODULE)["restored"] is True
    probes(gates, 0.001, 3)  # three good probes clear it: the standing is this process's own
    assert gates.state(MODULE) == CLOCK_OK
    assert gates.describe_gate(MODULE)["restored"] is False


async def test_a_batch_waits_on_the_read_alone_and_never_on_a_write() -> None:
    store = Held()
    gates = SpokeClockGates(store=store)
    gates.declare(MODULE, "it-lan")
    probes(gates, -0.25, 3)  # a change made before the read
    readers = [asyncio.ensure_future(gates.read()) for _ in range(3)]
    await _spin()
    assert store.reads == 1 and not any(one.done() for one in readers)  # one read, shared
    store.read_gate.set()
    await asyncio.wait_for(asyncio.gather(*readers), 1)  # the write still hangs
    assert gates.unread() is None and store.rounds == [[(MODULE, CLOCK_OUT_OF_TOLERANCE)]]
    assert gates.settling is not None and not gates.settling.done()
    await asyncio.wait_for(gates.read(), 1)  # read already: at once
    store.write_gate.set()
    await gates.settling


async def test_a_round_is_one_statement_with_each_judgement_as_it_stands_when_sent() -> None:
    """The judgement written is the gate's own at the moment the statement is sent: one that
    changes while a write is out stays not kept and goes in the next round, never a stale one."""
    store = Held()
    store.read_gate.set()
    gates = SpokeClockGates(store=store)
    await gates.settle()
    for module in ("a", "b"):
        gates.declare(module, "it-lan")
    gates.probe("a", T, offset_seconds=-0.25, round_trip_seconds=0.001, measured_at=T)
    for module, start in (("a", 1), ("b", 0)):
        for i in range(start, 3):
            at = T + timedelta(seconds=2 * (i + 1))
            gates.probe(module, at, offset_seconds=-0.25, round_trip_seconds=0.001, measured_at=at)
    gates.keep()
    await _spin()
    assert store.rounds == [[("a", CLOCK_OUT_OF_TOLERANCE), ("b", CLOCK_OUT_OF_TOLERANCE)]]
    for i in range(3):  # b clears while the round is out
        at = T + timedelta(seconds=10 + 2 * i)
        gates.probe("b", at, offset_seconds=0.001, round_trip_seconds=0.001, measured_at=at)
    store.write_gate.set()
    await gates.settling  # type: ignore[misc]
    assert store.rounds[1] == [("b", CLOCK_OK)]  # the next round: b as it stands
    assert store.kept["b"].state == CLOCK_OK and not gates.not_kept()


async def test_a_change_outside_a_modules_request_is_told() -> None:
    told: list[str] = []
    store = Flaky()
    store.kept["x"] = judgement(module_id="x")  # a refusal kept for a module not seen yet
    gates = SpokeClockGates(store=store)
    gates.on_change = told.append
    store.down = "the database does not answer"
    await gates.settle()
    gates.declare(MODULE, "it-lan")
    probes(gates, -0.25, 3)  # refused here while not read: not kept
    store.answers()  # the late read, then the write: what changed is told
    await gates.settling  # type: ignore[misc]
    # at the read: the gate made meanwhile (its kept is known now) and the kept refusal; then
    # the write that landed
    assert told == [MODULE, "x", MODULE]
    store.down = "down again"
    probes(gates, 0.001, 3, start=3)
    gates.keep()
    await gates.settling  # type: ignore[misc]
    assert told[-1] == MODULE  # a write that failed is told too
    described = gates.describe_judgements()
    assert described["refused"]["x"]["restored"] is True
    assert described["refused"]["x"]["state"] == CLOCK_OUT_OF_TOLERANCE


async def test_the_stop_writes_every_pending_change_in_one_statement() -> None:
    store = Flaky()
    gates = SpokeClockGates(store=store)
    await gates.settle()
    store.down = "the database does not answer"
    for module in ("a", "b", "c"):
        gates.declare(module, "it-lan")
        for i in range(3):
            at = T + timedelta(seconds=2 * (i + 1))
            gates.probe(module, at, offset_seconds=-0.25, round_trip_seconds=0.001, measured_at=at)
    gates.keep()
    await gates.settling  # type: ignore[misc]
    store.down = None
    writes = store.writes
    await gates.close()
    assert store.writes == writes + 1 and store.rounds[-1] == ["a", "b", "c"]


async def test_the_stop_does_not_wait_for_a_round_in_flight() -> None:
    """A round in flight at the stop is cancelled, as the store's own limit cancels one, and what
    it carried goes again with everything pending in one statement (the review's probe 4)."""
    store = Held()
    store.read_gate.set()
    gates = SpokeClockGates(store=store)
    await gates.settle()

    def refuse(module: str) -> None:
        gates.declare(module, "it-lan")
        for i in range(3):
            at = T + timedelta(seconds=2 * (i + 1))
            gates.probe(module, at, offset_seconds=-0.25, round_trip_seconds=0.001, measured_at=at)

    refuse("a")
    gates.keep()
    await _spin()
    assert store.rounds == [[("a", CLOCK_OUT_OF_TOLERANCE)]]  # in flight, held
    refuse("b")
    refuse("c")
    stopping = asyncio.ensure_future(gates.close())
    await _spin()
    assert [module for module, _ in store.rounds[-1]] == ["a", "b", "c"]
    store.write_gate.set()
    await stopping
    assert len(store.rounds) == 2 and sorted(store.kept) == ["a", "b", "c"]
