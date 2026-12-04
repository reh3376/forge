"""Why a time is not reliable: one closed list, and a reason exactly when one is due (FB-420).

The owner, 2026-12-02: "There should be NO unknown reasons. The reasons should be defined in
the FxTS spec version." The reasons are the governed list
``forge-core/contract/lists/time-doubts.list.json``; ``forge_core.clock.TimeDoubt`` is that
list in code, and ``TimeQuality`` admits a reason exactly when the time is marked not
reliable. Every combination is tried here: the sets are small enough to try them all.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from forge_core.clock import TimeDoubt, TimeQuality

REPO = Path(__file__).resolve().parents[3]
LIST = REPO / "forge-core" / "contract" / "lists" / "time-doubts.list.json"


def test_the_code_holds_exactly_the_governed_list() -> None:
    """A reason added to one and not the other fails here, naming it."""
    listed = [entry["id"] for entry in json.loads(LIST.read_text(encoding="utf-8"))["entries"]]
    assert len(listed) == len(set(listed)), "the list names a reason twice"
    assert sorted(listed) == sorted(doubt.value for doubt in TimeDoubt)


@pytest.mark.parametrize("synchronized", [None, True, False])
@pytest.mark.parametrize("doubt", [None, *TimeDoubt])
def test_a_reason_is_given_exactly_when_the_time_is_marked_not_reliable(
    synchronized: bool | None, doubt: TimeDoubt | None
) -> None:
    """All 33 combinations: built when the two agree, refused when they do not."""
    due = synchronized is False
    if due == (doubt is not None):
        quality = TimeQuality(synchronized=synchronized, doubt=doubt)
        assert (quality.synchronized, quality.doubt) == (synchronized, doubt)
        # and it comes back whole from its own serialised form
        assert TimeQuality.model_validate(quality.model_dump(mode="json")) == quality
    else:
        with pytest.raises(ValidationError, match=r"says why|only for a time marked"):
            TimeQuality(synchronized=synchronized, doubt=doubt)


@pytest.mark.parametrize("code", ["unknown", "not_given", "too_wide", "MOVED", "gps-lost", ""])
def test_a_code_outside_the_list_cannot_be_built(code: str) -> None:
    """There is no code for a reason the list does not hold, and none is made up for it."""
    with pytest.raises(ValidationError):
        TimeQuality(synchronized=False, doubt=code)
