"""One list of admission causes (D-18, FB-256).

The code's causes and the reaction each requires are the entries of the governed list
``admission-refusals``, in its order, which is the order of the hub's decision. The code does
not read the list at run time: a module's link must not depend on a file to know it has to stop
(as for ``approval-refusals``).
"""

from __future__ import annotations

from forge_core import admission, contract
from forge_core.fxts.shared import lists


def test_the_causes_are_the_governed_list_in_its_order() -> None:
    governed = lists.load(lists.ADMISSION_REFUSALS)
    assert tuple(str(entry["id"]) for entry in governed.entries) == admission.CAUSES


def test_each_reaction_is_the_governed_lists() -> None:
    governed = lists.load(lists.ADMISSION_REFUSALS)
    assert {str(e["id"]): e.get("reaction") for e in governed.entries} == admission.REACTIONS
    assert set(admission.REACTIONS.values()) == {admission.STOP, admission.REGISTER}


def test_only_not_admitted_asks_the_module_to_register() -> None:
    registering = [c for c, r in admission.REACTIONS.items() if r == admission.REGISTER]
    assert registering == [admission.NOT_ADMITTED]
    assert [c for c in admission.CAUSES if admission.stops(c)] == list(admission.CAUSES[:-1])


def test_a_manifest_with_no_time_governance_stops_the_module() -> None:
    """Refused under the list's own cause, which stops the module like every spec cause (AD-8);
    until FB-256 it was the clock's ``time_governance_missing``, tried again for ever. A clock
    refusal is not this list's and is still tried again."""
    assert admission.TIME_GOVERNANCE_MISSING in admission.CAUSES
    assert admission.stops(admission.TIME_GOVERNANCE_MISSING)
    assert not admission.stops(None) and not admission.stops("clock_out_of_tolerance")


def test_the_list_lives_in_the_contract() -> None:
    assert (contract.LISTS_DIR / f"{lists.ADMISSION_REFUSALS}.list.json").is_file()
    assert lists.ADMISSION_REFUSALS in lists.ALL_NAMES
