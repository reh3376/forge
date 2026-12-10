"""The laws of ``approval-signing.md`` §14, each checked over every case in its bound (FB-485).

* **AL-1** A signature counts only by every step of the definition's §3.3: all 256 flags bytes
  on both key types; every truncation, every byte appended and every single byte changed of a
  signature that counts (``FORGE_APPROVAL_MUTATIONS=0`` skips the changed bytes, which take a
  few seconds); every pair of counters in a small domain.
* **AL-2** A record counts if and only if the chain lists it for its subject, no later manifest
  withdrew it, and every condition of D-19 AE-12 holds: every combination of the conditions;
  and every chain of up to three acts from an alphabet of eight, against a direct oracle.
* **AL-3** Any change to a field of a record makes it count for nothing: every leaf of a record
  that counts, changed once.
* **AL-4** An offered chain is taken only if it extends the one kept: every pair of chains of up
  to three manifests over two digests.
* **AL-6** No time enters a verdict: the verifier's source imports no clock.
"""

from __future__ import annotations

import ast
import base64
import itertools
import json
import os
from pathlib import Path
from typing import Any

import pytest
from tests import approval_vectors as v

from forge_core import approvals
from forge_core.trust import fido

AUTHORITIES = v.authorities()
MUTATIONS = os.getenv("FORGE_APPROVAL_MUTATIONS", "1") != "0"


def answer(blob: bytes, counters: dict[str, int] | None = None) -> str | None:
    try:
        fido.check(
            base64.b64encode(blob).decode(), v.MESSAGE, AUTHORITIES, "release", counters or {}
        )
    except fido.Refused as refused:
        assert refused.cause in approvals.CAUSES
        return refused.cause
    return None


# -- AL-1 -------------------------------------------------------------------------------------


def flags_rule(flags: int) -> str | None:
    if not flags & 0x01:
        return "no-user-presence"
    if not flags & 0x04:
        return "no-user-verification"
    if flags & 0x18:
        return "backed-up-credential"
    if flags != 0x05:
        return "flag-not-allowed"
    return None


@pytest.mark.parametrize("signer", [v.ED, v.EC], ids=lambda a: a.kind)
def test_every_flags_byte_is_judged_by_the_rule(signer: v.Authenticator) -> None:
    for flags in range(256):
        assert answer(signer.sign(v.MESSAGE, flags=flags)) == flags_rule(flags), flags


@pytest.mark.parametrize("signer", [v.ED, v.EC], ids=lambda a: a.kind)
def test_no_signature_cut_short_or_lengthened_counts(signer: v.Authenticator) -> None:
    good = signer.sign(v.MESSAGE)
    assert answer(good) is None
    for end in range(len(good)):
        assert answer(good[:end]) is not None, end
    for extra in range(256):
        assert answer(good + bytes([extra])) is not None, extra


@pytest.mark.skipif(not MUTATIONS, reason="FORGE_APPROVAL_MUTATIONS=0: changed bytes not run")
@pytest.mark.parametrize("signer", [v.ED, v.EC], ids=lambda a: a.kind)
def test_no_signature_with_one_byte_changed_counts(signer: v.Authenticator) -> None:
    good = bytearray(signer.sign(v.MESSAGE))
    for place in range(len(good)):
        kept = good[place]
        for value in range(256):
            if value != kept:
                good[place] = value
                assert answer(bytes(good)) is not None, (place, value)
        good[place] = kept


COUNTERS = (0, 1, 2, 2**32 - 1)


def counter_rule(last: int | None, new: int) -> str | None:
    if last is not None and (new or last) and new <= last:
        return "counter-not-risen"
    return None


def test_every_pair_of_counters_is_judged_by_the_rule() -> None:
    for last, new in itertools.product((None, *COUNTERS), COUNTERS):
        counters = {} if last is None else {v.ED.id: last}
        assert answer(v.ED.sign(v.MESSAGE, counter=new), counters) == counter_rule(last, new)


# -- AL-2 -------------------------------------------------------------------------------------

CONDITIONS = (
    "authority",
    "listed",
    "not-withdrawn",
    "content",
    "schema",
    "binding",
    "seq",
    "run",
)
CAUSE_OF = {
    "authority": "other-authority",
    "listed": "not-listed",
    "not-withdrawn": "withdrawn",
    "content": "content-changed",
    "schema": "schema-changed",
    "binding": "binding-changed",
    "seq": "seq-below-main",
    "run": "run-not-let-through",
}


def test_a_record_counts_exactly_when_every_condition_holds() -> None:
    """Every one of the 256 combinations: the record counts if and only if all hold, and
    otherwise the cause is the first condition, in the definition's order, that does not."""
    for holds in itertools.product((True, False), repeat=len(CONDITIONS)):
        given = dict(zip(CONDITIONS, holds, strict=True))
        record = v.record(
            authority=v.DEPLOYMENT if given["authority"] else "other",
            seq=2,
            run={**v.R1["run"], "outcome": "PASS" if given["run"] else "FAIL"},
        )
        digest = v.hash_of(record)
        listed = [(v.SPEC, [digest])] if given["listed"] else [(v.LIST, [v.HL])]
        manifests = [v.manifest(1, None, listed)]
        if given["listed"] and not given["not-withdrawn"]:
            manifests.append(
                v.manifest(
                    2, v.digest_of(manifests[0]), [], [(v.SPEC, [digest])], signers=((v.ED, 2),)
                )
            )
        chain = approvals.read_chain(AUTHORITIES, manifests)
        present = approvals.Present(
            content_hash="a" * 64 if given["content"] else "f" * 64,
            schema=("0.2.0", "b" * 64) if given["schema"] else ("0.2.0", "f" * 64),
            binds="forge-ot" if given["binding"] else "forge-wms",
            main_seq=2 if given["seq"] else 3,
            run_let_through=True,
        )
        expected = next((CAUSE_OF[c] for c in CONDITIONS if not given[c]), None)
        try:
            approvals.judge(v.bytes_of(record), chain, present)
        except approvals.Refused as refused:
            assert refused.cause == expected, given
        else:
            assert expected is None, given


#: The acts a chain is built from: (approved, withdrawn), each a list of (subject, record).
SUBJECTS = {"S": v.SPEC, "L": v.LIST}
ACTS = (
    ((("S", "a"),), ()),
    ((("S", "b"),), ()),
    ((("L", "a"),), ()),
    ((), (("S", "a"),)),
    ((), (("L", "a"),)),
    ((("S", "b"),), (("S", "a"),)),
    ((("S", "a"), ("L", "b")), ()),
    ((), ()),
)


def digest_of_record(name: str) -> str:
    return {"a": "1" * 64, "b": "2" * 64}[name]


def oracle(
    acts: tuple[Any, ...],
) -> tuple[str | None, int, dict[str, set[str]], set[tuple[str, str]]]:
    """§5.3 steps 7 to 11 as sets: the first refusal and its number, or what the chain holds."""
    approved: dict[str, set[str]] = {}
    withdrawn: set[tuple[str, str]] = set()
    for number, (adds, removes) in enumerate(acts, start=1):
        if not adds and not removes:
            return "empty-act", number, {}, set()
        if len({s for s, _ in adds}) < len(adds) or len({s for s, _ in removes}) < len(removes):
            return "subject-twice", number, {}, set()
        names = [r for _, r in adds] + [r for _, r in removes]
        if len(set(names)) < len(names):
            return "record-twice", number, {}, set()
        ever = set().union(*approved.values()) if approved else set()
        if any(r in ever for _, r in adds):
            return "record-already-listed", number, {}, set()
        if any(r not in approved.get(s, set()) or (s, r) in withdrawn for s, r in removes):
            return "withdrawal-not-approved", number, {}, set()
        for s, r in adds:
            approved.setdefault(s, set()).add(r)
        withdrawn.update(removes)
    return None, 0, approved, withdrawn


def build(acts: tuple[Any, ...]) -> list[bytes]:
    manifests: list[bytes] = []
    for number, (adds, removes) in enumerate(acts, start=1):
        previous = v.digest_of(manifests[-1]) if manifests else None
        manifests.append(
            v.manifest(
                number,
                previous,
                [(SUBJECTS[s], [digest_of_record(r)]) for s, r in adds],
                [(SUBJECTS[s], [digest_of_record(r)]) for s, r in removes],
                signers=((v.ED, number),),
            )
        )
    return manifests


def test_every_chain_of_up_to_three_acts_holds_what_the_oracle_holds() -> None:
    for length in range(1, 4):
        for acts in itertools.product(ACTS, repeat=length):
            cause, number, approved, withdrawn = oracle(acts)
            try:
                chain = approvals.read_chain(AUTHORITIES, build(acts))
            except approvals.ChainRefused as refused:
                assert (refused.cause, refused.number) == (cause, number), acts
                continue
            assert cause is None, acts
            names = {"1" * 64: "a", "2" * 64: "b"}
            held = {
                key: {names[h] for h in chain.approved.get(approvals.Subject(**subject), ())}
                for key, subject in SUBJECTS.items()
                if chain.approved.get(approvals.Subject(**subject))
            }
            assert held == approved, acts
            back = {
                (
                    next(k for k, s in SUBJECTS.items() if approvals.Subject(**s) == subject),
                    names[h],
                )
                for subject, h in chain.withdrawn
            }
            assert back == withdrawn, acts


# -- AL-3 -------------------------------------------------------------------------------------


def leaves(value: Any, path: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    if isinstance(value, dict):
        return [p for key in value for p in leaves(value[key], (*path, key))]
    if isinstance(value, list):
        return [p for i, item in enumerate(value) for p in leaves(item, (*path, i))]
    return [path]


def changed(value: Any, path: tuple[Any, ...]) -> Any:
    copy = json.loads(json.dumps(value))
    target = copy
    for key in path[:-1]:
        target = target[key]
    old = target[path[-1]]
    target[path[-1]] = {str: lambda o: o + "x", int: lambda o: o + 1, type(None): lambda _: "x"}[
        type(old)
    ](old)
    return copy


def test_a_record_with_any_field_changed_counts_for_nothing() -> None:
    chain = approvals.read_chain(AUTHORITIES, [v.M1])
    present = approvals.Present("a" * 64, ("0.2.0", "b" * 64), "forge-ot", 1, run_let_through=True)
    approvals.judge(v.bytes_of(v.R1), chain, present)  # the record itself counts
    for path in leaves(v.R1):
        with pytest.raises(approvals.Refused):
            approvals.judge(v.bytes_of(changed(v.R1, path)), chain, present)


# -- AL-4 -------------------------------------------------------------------------------------


def test_every_offered_chain_is_taken_exactly_when_it_extends_the_kept_one() -> None:
    chains = [c for n in range(4) for c in itertools.product("ab", repeat=n)]
    for kept, offered in itertools.product(chains, repeat=2):
        if len(offered) < len(kept):
            expected = "below-accepted"
        elif offered[: len(kept)] != kept:
            expected = "fork"
        else:
            expected = None
        try:
            approvals.extends(kept, offered)
        except approvals.Refused as refused:
            assert refused.cause == expected
        else:
            assert expected is None


# -- AL-6 -------------------------------------------------------------------------------------

SOURCES = [
    Path(fido.__file__),
    Path(approvals.__file__),
]
CLOCKS = {"time", "datetime", "calendar", "zoneinfo"}


@pytest.mark.parametrize("source", SOURCES, ids=lambda p: p.name)
def test_no_clock_is_read_by_the_verifier(source: Path) -> None:
    tree = ast.parse(source.read_text(encoding="utf-8"))
    imported = {
        alias.name.split(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    } | {
        node.module.split(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module
    }
    assert not imported & CLOCKS


def test_any_change_to_a_manifests_signatures_changes_its_digest() -> None:
    """The digest covers the whole manifest, signatures included (§5.2; the owner,
    2026-12-10), so a party that kept it refuses a chain where one was taken off, added or
    replaced: the counters a chain holds cannot be forgotten. Every subset and order of two
    signatures and one stranger, on a manifest of two."""
    signatures = json.loads(v.M2)["signatures"]
    stranger = json.loads(v.M1)["signatures"][0]
    kept = v.digest_of(v.M2)
    pool = [*signatures, stranger]
    seen = {kept}
    for size in range(len(pool) + 1):
        for chosen in itertools.permutations(pool, size):
            if list(chosen) == signatures:
                continue
            digest = v.digest_of(v.with_signatures(v.M2, list(chosen)))
            assert digest != kept, chosen
            seen.add(digest)
    orders = sum(1 for n in range(len(pool) + 1) for _ in itertools.permutations(pool, n))
    assert len(seen) == orders  # every change gives a digest of its own
