"""The Python verifier gives every answer the vectors hold (FB-485; law AL-5's Python half).

``forge-core/src/go/approval/testdata/vectors.json`` is written by ``tests/approval_vectors.py``
and read here and by the Go verifier. Every signature, chain, record and offered chain in it
carries its answer; the real :mod:`forge_core.trust.fido` and :mod:`forge_core.approvals` must
give it. The file must also be what the generator writes today.
"""

from __future__ import annotations

import base64
import json
from typing import Any

import pytest
from tests import approval_vectors as generator

from forge_core import approvals
from forge_core.trust import fido

DOCUMENT = json.loads(generator.VECTORS.read_text(encoding="ascii"))


def authorities() -> fido.Authorities:
    given = DOCUMENT["authorities"]
    return fido.Authorities.of(
        given["deployment"],
        given["version"],
        root={k["id"]: k["public_key"] for k in given["root_keys"]},
        release={k["id"]: k["public_key"] for k in given["release_keys"]},
    )


def unb64(text: str) -> bytes:
    return base64.b64decode(text)


def subject_key(subject: approvals.Subject) -> str:
    value = {"kind": subject.kind, "framework": subject.framework, "id": subject.id}
    return json.dumps(value, sort_keys=True)


def test_the_vector_file_is_what_the_generator_writes() -> None:
    assert generator.VECTORS.read_text(encoding="ascii") == generator.text(), (
        "the vector files are not current: run `uv run python tests/approval_vectors.py` only "
        "if the generator was changed on purpose, and read the diff"
    )


def signature_answer(row: dict[str, Any]) -> dict[str, Any]:
    try:
        counted = fido.check(
            row["signature"], unb64(row["message"]), authorities(), row["role"], row["counters"]
        )
    except fido.Refused as refused:
        return {"cause": refused.cause}
    return {"credential": counted.credential, "counter": counted.counter}


@pytest.mark.parametrize("row", DOCUMENT["signatures"], ids=lambda row: row["name"])
def test_each_signature_gives_its_answer(row: dict[str, Any]) -> None:
    assert signature_answer(row) == row["expect"]


def chain_answer(manifests: list[str]) -> dict[str, Any]:
    try:
        chain = approvals.read_chain(authorities(), [unb64(m) for m in manifests])
    except approvals.ChainRefused as refused:
        return {"cause": refused.cause, "number": refused.number}
    return {
        "digests": list(chain.digests),
        "approved": {subject_key(s): sorted(h) for s, h in chain.approved.items()},
        "withdrawn": sorted(h for _, h in chain.withdrawn),
        "counters": dict(chain.counters),
    }


@pytest.mark.parametrize("row", DOCUMENT["chains"], ids=lambda row: row["name"])
def test_each_chain_gives_its_answer(row: dict[str, Any]) -> None:
    assert chain_answer(row["manifests"]) == row["expect"]


def present_of(given: dict[str, Any]) -> approvals.Present:
    schema = given["schema"]
    return approvals.Present(
        content_hash=given["content_hash"],
        schema=None if schema is None else (schema["version"], schema["hash"]),
        binds=given["binds"],
        main_seq=given["main_seq"],
        run_let_through=given["run_let_through"],
    )


def record_answer(row: dict[str, Any]) -> dict[str, Any]:
    chains = {c["name"]: c["manifests"] for c in DOCUMENT["chains"]}
    chain = approvals.read_chain(authorities(), [unb64(m) for m in chains[row["chain"]]])
    try:
        approvals.judge(unb64(row["record"]), chain, present_of(row["present"]))
    except approvals.Refused as refused:
        return {"cause": refused.cause}
    return {"counts": True}


@pytest.mark.parametrize("row", DOCUMENT["records"], ids=lambda row: row["name"])
def test_each_record_gives_its_answer(row: dict[str, Any]) -> None:
    assert record_answer(row) == row["expect"]


@pytest.mark.parametrize("row", DOCUMENT["extends"], ids=lambda row: row["name"])
def test_each_offered_chain_gives_its_answer(row: dict[str, Any]) -> None:
    try:
        approvals.extends(row["kept"], row["offered"])
    except approvals.Refused as refused:
        answer: dict[str, Any] = {"cause": refused.cause}
    else:
        answer = {"taken": True}
    assert answer == row["expect"]


def test_every_cause_has_a_vector_that_names_it() -> None:
    """A cause no vector names is a rule no other language is held to."""
    named = {
        row["expect"].get("cause")
        for part in ("signatures", "chains", "records", "extends")
        for row in DOCUMENT[part]
    }
    assert set(approvals.CAUSES) - named == set()
