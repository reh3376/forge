"""One list of causes and one of meanings (FB-485).

The code's causes and meanings are the entries of the governed lists ``approval-refusals`` and
``approval-meanings``, in their order, and every cause is named in the definition. The code
does not read the lists when it judges: a verifier must not depend on a list that is itself
read as JSON (as for ``c14n-refusals``). The Go package is held to the same lists by its own
test.
"""

from __future__ import annotations

import pytest

from forge_core import approvals, contract
from forge_core.fxts import locations
from forge_core.fxts.shared import lists

DEFINITION = locations.REPO_ROOT / "forge-core/docs/fxts/forge-approval-v1.md"


def ids_of(name: str) -> tuple[str, ...]:
    governed = lists.load(name)
    return tuple(str(entry["id"]) for entry in governed.entries)


def test_the_causes_are_the_governed_list_in_its_order() -> None:
    assert ids_of(lists.APPROVAL_REFUSALS) == approvals.CAUSES


def test_the_meanings_are_the_governed_list_in_its_order() -> None:
    assert ids_of(lists.APPROVAL_MEANINGS) == approvals.MEANINGS


def test_every_cause_is_named_in_the_definition() -> None:
    text = DEFINITION.read_text(encoding="utf-8")
    assert [cause for cause in approvals.CAUSES if f"`{cause}`" not in text] == []


def test_the_lists_live_in_the_contract() -> None:
    for name in (lists.APPROVAL_REFUSALS, lists.APPROVAL_MEANINGS):
        assert (contract.LISTS_DIR / f"{name}.list.json").is_file()


def test_one_key_is_enrolled_once_and_read_in_one_spelling() -> None:
    """What the verifier is given from the anchor is held as Go holds it: one key under two ids
    or in both roles is refused, and so is a key line whose base64 is not in its one spelling."""
    from tests import approval_vectors as v

    from forge_core.trust import fido

    line = v.ED.line()
    with pytest.raises(ValueError, match="enrolled twice"):
        fido.Authorities.of(v.DEPLOYMENT, 1, root={}, release={"a": line, "b": line})
    with pytest.raises(ValueError, match="enrolled twice"):
        fido.Authorities.of(v.DEPLOYMENT, 1, root={"a": line}, release={"b": line})
    kind, key, *_ = line.split()
    alphabet = v.ALPHABET
    padded = len(key) - len(key.rstrip("="))
    at = len(key) - padded - 1
    other = key[:at] + alphabet[alphabet.index(key[at]) | 1] + key[at + 1 :]
    assert other != key
    with pytest.raises(ValueError, match="one spelling"):
        fido.Authorities.of(v.DEPLOYMENT, 1, root={}, release={"a": f"{kind} {other}"})
