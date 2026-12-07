"""Every way forge-ot marks a value not reliable has its reason in the governed list (FB-420).

The owner, 2026-12-02: a reason the hub does not know cannot arrive, because the reasons are
defined in the contract. forge-ot is where a reason arises: the judge of a controller's
clock gives one, and the adapter knows why it let a value go early. Both sets are small and
closed, so every combination is tried: no way of being not reliable is left without a
reason, and no reason of the list is one that nothing gives.
"""

from __future__ import annotations

import asyncio
import itertools
import os
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock

import pytest

from forge_core.clock import TimeDoubt
from forge_core.clock_judgement import Doubt, Judgement, Reading
from forge_ot import adapter as adapter_module
from forge_ot.adapter import JUDGED_REASONS, RELEASE_REASONS, OTModuleAdapter, reason_of
from forge_ot.control import ControlDependencies
from forge_ot.tag_engine.models import StandardTag
from forge_ot.tag_engine.registry import TagRegistry

if TYPE_CHECKING:
    from forge_core.models.contextual_record import ContextualRecord

AT = datetime(2026, 12, 4, 8, 0, tzinfo=UTC)


def judged(reliable: bool, doubt: Doubt | None) -> Judgement:
    return Judgement(AT, 0.0, 0.001, reliable, None if reliable else "a cause", doubt)


def test_every_way_a_value_is_let_go_early_has_a_reason() -> None:
    ways = {
        value
        for name, value in vars(adapter_module).items()
        if name.startswith("RELEASED_") or name == "COLLECTED_EARLY"
    }
    assert len(ways) == 4, "a way of letting a value go early was added or removed"
    assert set(RELEASE_REASONS) == ways


def test_every_reason_of_the_judge_has_one() -> None:
    """All but the one the judge gives only to a value let go early, whose reason is why it
    was let go."""
    assert set(JUDGED_REASONS) == set(Doubt) - {Doubt.NO_READING_AFTER}


def test_every_reason_of_the_list_is_given_by_something_and_once() -> None:
    given = [*RELEASE_REASONS.values(), *JUDGED_REASONS.values()]
    assert sorted(given) == sorted(TimeDoubt), "a reason nothing gives, or one given twice"


@pytest.mark.parametrize("released", [None, *RELEASE_REASONS])
@pytest.mark.parametrize("doubt", [None, *Doubt])
def test_no_value_is_marked_not_reliable_without_a_reason(
    released: str | None, doubt: Doubt | None
) -> None:
    """Every combination of how a value was let go and what the judge said of it."""
    assert reason_of(judged(True, None), released) is None  # a reliable time gives none
    if released is not None:
        assert reason_of(judged(False, doubt), released) is RELEASE_REASONS[released]
    elif doubt in JUDGED_REASONS:
        assert reason_of(judged(False, doubt), None) is JUDGED_REASONS[doubt]
    else:
        # not let go early, and no reason of its own: a fault of the module, which fails
        # here instead of sending the hub a mark with no reason
        with pytest.raises((KeyError, ValueError)):
            reason_of(judged(False, doubt), None)


# ---- on the real adapter and the real judge, in every sequence ---------------------------
#
# The enumeration above tries ``reason_of`` with every input. This plays the adapter, its
# connection manager and the judge themselves, with a clock that is also set forward and set
# back while values arrive (the waiting room's own exhaustive check keeps the clock steady),
# so that the reasons the judge gives for a clock that moved are reached the way a plant
# reaches them. Written as the proof of the blast radius of FB-420 part 2 and kept.

PV, NAME = "SITE/LINE01/Machine01/TT_1/PV", "LINE01"
STEP = 0.25  # Forge's seconds between two actions
ACTIONS = "vrmfk"  # a value, a reading, a reading with no time, the clock set forward, set back
DEPTH = int(os.environ.get("FORGE_REASONS_DEPTH", "5"))


def at(seconds: float) -> datetime:
    return AT + timedelta(seconds=seconds)


async def play(sequence: str, end: str) -> tuple[int, list[ContextualRecord], int, int]:
    """What arrived, what was delivered, what still waits and what could not be built."""
    registry = TagRegistry()
    await registry.register(StandardTag(path=PV, opcua_node_id="ns=2;s=x", connection_name=NAME))
    adapter = OTModuleAdapter(
        registry=registry,
        control=ControlDependencies(
            write_dispatcher=AsyncMock(),
            plc_client_factory=lambda spec: SimpleNamespace(name=spec.name),
        ),
    )
    connection = {"name": NAME, "endpoint": "opc.tcp://h:4840", "source_timestamp_origin": "device"}
    await adapter.configure(
        {
            "control_config": {
                "site": "site01",
                "mqtt": {"mode": "none"},
                "connections": [connection],
                "connection_poll_seconds": 0,
            }
        }
    )
    judge = adapter.control_runtime.connections.judge(NAME)
    delivered: list[ContextualRecord] = []
    adapter.send_records_to(delivered.append)
    ahead = 300.0  # the machine's clock, in seconds ahead of Forge's

    async def reading(t: float, *, brings_time: bool) -> None:
        before = judge.condition
        if brings_time:
            judge.observe(Reading(at(t), at(t) + timedelta(seconds=ahead), at(t)))
        else:
            judge.missed("the server answered without a time", at(t))
        await adapter._release(NAME)
        if judge.condition is not before:
            cause = judge.describe()["cause"]
            await adapter._on_clock_state(NAME, before, judge.condition, cause)

    t, arrived = 0.0, 0
    await reading(t, brings_time=True)
    for action in sequence + ("r" if end == "r" else ""):
        t += STEP
        if action == "v":
            arrived += 1
            stamp = at(t - 0.1) + timedelta(seconds=ahead)
            await registry.update_value(
                PV, float(arrived), timestamp=at(t), source_timestamp=stamp, server_timestamp=stamp
            )
            await adapter._on_tag_change(PV)
        elif action in "rm":
            await reading(t, brings_time=action == "r")
        else:
            ahead += 2.0 if action == "f" else -2.0  # the machine's clock is set
    if end == "s":
        await adapter.stop()
    # records_failed also counts each refusal (a clock become unreadable is one): what is
    # left is a record that could not be built
    unbuilt = adapter._records_failed - sum(adapter._refusals.values())
    return arrived, delivered, len(adapter._waiting.get(NAME, ())), unbuilt


async def faults(depth: int) -> tuple[list[str], set[TimeDoubt]]:
    found: list[str] = []
    seen: set[TimeDoubt] = set()
    for steps in itertools.product(ACTIONS, repeat=depth):
        for end in "rs":  # a last reading, or the module stopping
            sequence = "".join(steps) + end
            arrived, delivered, waiting, unbuilt = await play("".join(steps), end)
            if unbuilt:
                found.append(f"{sequence!r}: {unbuilt} record(s) could not be built")
            if len(delivered) + waiting != arrived:
                found.append(f"{sequence!r}: {arrived} arrived, {len(delivered)} delivered")
            for record in delivered:
                quality = record.timestamp.time_quality
                marked = quality is not None and quality.synchronized is False
                if quality is None or marked != (quality.doubt is not None):
                    found.append(f"{sequence!r}: {quality}")
                elif quality.doubt is not None:
                    seen.add(quality.doubt)
    return found, seen


def test_every_value_marked_says_why_and_none_is_lost_in_every_sequence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every sequence of ``DEPTH`` steps (5: 6,250 with both endings; 6 is 31,250, about six
    seconds): no value is lost, no record fails to be built, and a record is marked not
    reliable exactly when it gives a reason."""
    monkeypatch.setattr(adapter_module, "WAITING_LIMIT", 2)  # a third value fills the room
    found, seen = asyncio.run(faults(DEPTH))
    assert not found, f"{len(found)} faults; the first: {found[0]}"
    # the seven reasons a sequence of these actions can reach; the other three (a relayed
    # stamp, a margin wider than the class, a collect) are reached by example in
    # test_values_wait_for_the_clock.py
    assert seen == set(TimeDoubt) - {
        TimeDoubt.OTHER_CLOCK,
        TimeDoubt.TOO_WIDE,
        TimeDoubt.COLLECTED_EARLY,
    }
