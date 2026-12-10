"""Each rule's check can fail: a verifier broken in one way is caught by the vectors (FB-485).

A check that has never been seen failing proves nothing (FB-278). Each case below changes the
real source of :mod:`forge_core.trust.fido` or :mod:`forge_core.approvals` in one place (a rule
dropped, a bound moved, a comparison loosened), loads the changed module beside the real one,
and runs every vector of ``forge-core/src/go/approval/testdata/vectors.json`` through it: at
least one answer must differ from the one the vectors hold. These faults are the ones a
careless verifier in any language could have; the vectors are what another language's
verifier is held to, so a fault they did not catch would pass there too.
"""

from __future__ import annotations

import base64
import json
import sys
import types
from pathlib import Path
from typing import Any

import pytest
from tests import approval_vectors as generator

import forge_core.trust
from forge_core import approvals
from forge_core.trust import fido

DOCUMENT = json.loads(generator.VECTORS.read_text(encoding="ascii"))
FIDO = Path(fido.__file__).read_text(encoding="utf-8")
APPROVALS = Path(approvals.__file__).read_text(encoding="utf-8")


def load(name: str, source: str) -> types.ModuleType:
    module = types.ModuleType(name)
    module.__file__ = name
    sys.modules[name] = module
    try:
        exec(compile(source, name, "exec"), module.__dict__)
    finally:
        del sys.modules[name]
    return module


def pair(
    fido_source: str, approvals_source: str, monkeypatch: pytest.MonkeyPatch
) -> tuple[Any, Any]:
    """A FIDO core and an approvals module from these sources, the second using the first."""
    broken_fido = load("broken_fido", fido_source)
    monkeypatch.setitem(sys.modules, "forge_core.trust.fido", broken_fido)
    monkeypatch.setattr(forge_core.trust, "fido", broken_fido)
    return broken_fido, load("broken_approvals", approvals_source)


def answers(core: Any, module: Any) -> list[Any]:
    """Every vector's answer from this pair, in the file's order."""
    given = DOCUMENT["authorities"]
    authorities = core.Authorities.of(
        given["deployment"],
        given["version"],
        root={k["id"]: k["public_key"] for k in given["root_keys"]},
        release={k["id"]: k["public_key"] for k in given["release_keys"]},
    )
    found: list[Any] = []
    for row in DOCUMENT["signatures"]:
        try:
            counted = core.check(
                row["signature"],
                base64.b64decode(row["message"]),
                authorities,
                row["role"],
                row["counters"],
            )
            found.append({"credential": counted.credential, "counter": counted.counter})
        except core.Refused as refused:
            found.append({"cause": refused.cause})
    chains: dict[str, Any] = {}
    for row in DOCUMENT["chains"]:
        try:
            chain = module.read_chain(authorities, [base64.b64decode(m) for m in row["manifests"]])
            chains[row["name"]] = chain
            found.append(
                (
                    "taken",
                    chain.digests,
                    sorted(map(str, chain.approved.items())),
                    sorted(map(str, chain.withdrawn)),
                    dict(chain.counters),
                )
            )
        except core.Refused as refused:
            found.append({"cause": refused.cause, "number": getattr(refused, "number", None)})
    for row in DOCUMENT["records"]:
        given_present = row["present"]
        schema = given_present["schema"]
        present = module.Present(
            given_present["content_hash"],
            None if schema is None else (schema["version"], schema["hash"]),
            given_present["binds"],
            given_present["main_seq"],
            given_present["run_let_through"],
        )
        if row["chain"] not in chains:
            found.append({"chain lost": row["chain"]})
            continue
        try:
            module.judge(base64.b64decode(row["record"]), chains[row["chain"]], present)
            found.append({"counts": True})
        except core.Refused as refused:
            found.append({"cause": refused.cause})
    for row in DOCUMENT["extends"]:
        try:
            module.extends(row["kept"], row["offered"])
            found.append({"taken": True})
        except core.Refused as refused:
            found.append({"cause": refused.cause})
    return found


#: What each fault changes: (module, the text, what it becomes).
FAULTS: dict[str, tuple[str, str, str]] = {
    "key-twice checked only after every signature": (
        "approvals",
        """    for signature in manifest.signatures:  # 13
        counted = fido.check(signature, manifest.signed, authorities, "release", counters)
        if counted.credential in signed:
            raise Refused("key-twice", counted.credential)
        signed[counted.credential] = counted.counter
""",
        """    seen_twice = []
    for signature in manifest.signatures:  # 13
        counted = fido.check(signature, manifest.signed, authorities, "release", counters)
        if counted.credential in signed:
            seen_twice.append(counted.credential)
        signed[counted.credential] = counted.counter
    if seen_twice:
        raise Refused("key-twice", seen_twice[0])
""",
    ),
    # Found unheld by FB-485's adversaries; each now has a vector.
    "an ecdsa point's prefix not checked": (
        "fido",
        "if len(point) != 65 or point[0] != 4:",
        "if len(point) != 65:",
    ),
    "an s mpint checked only for its sign bit": (
        "fido",
        "r, s = _mpint(pair.string()), _mpint(pair.string())",
        'r, s = _mpint(pair.string()), int.from_bytes(pair.string(), "big")',
    ),
    "characters counted as UTF-8 bytes": (
        "approvals",
        "not 1 <= len(value) <= most:",
        'not 1 <= len(value.encode("utf-8")) <= most:',
    ),
    "binds any value": (
        "approvals",
        'binds = None if found["binds"] is None else _name(found["binds"])',
        'binds = found["binds"]',
    ),
    "a schema's version and hash any value": (
        "approvals",
        'schema = (_text(given["version"], 64), _hex64(given["hash"]))',
        'schema = (given["version"], given["hash"])',
    ),
    "a runner any value": ("approvals", '        _name(given["runner"])\n', "        pass\n"),
    "a run's verdicts any value": (
        "approvals",
        '        _hex64(given["verdicts"])\n',
        "        pass\n",
    ),
    "a check not run any value": (
        "approvals",
        '            _text(pair["check"], 256)\n',
        "            pass\n",
    ),
    "a signer's id any value": ("approvals", '    _name(signer["id"])\n', "    pass\n"),
    "a signer's role any value": ("approvals", '    _name(signer["role"])\n', "    pass\n"),
    "an authority any value": (
        "approvals",
        'authority=_name(found["authority"]),',
        'authority=found["authority"],',
    ),
    "a content hash any value": (
        "approvals",
        'content_hash=_hex64(content["hash"]),',
        'content_hash=content["hash"],',
    ),
    "a previous any value": (
        "approvals",
        "            previous = _hex64(previous)\n",
        "            pass\n",
    ),
    "a signature any value": (
        "approvals",
        "if not all(isinstance(item, str) for item in signatures):",
        "if False:",
    ),
    "a deployment any value": (
        "approvals",
        'deployment=_name(found["deployment"]),',
        'deployment=found["deployment"],',
    ),
    "an authorities version any value": (
        "approvals",
        'authorities_version=_integer(found["authorities_version"], 1),',
        'authorities_version=found["authorities_version"],',
    ),
    "a schema compared only when the subject has one": (
        "approvals",
        "if record.schema != present.schema:  # 7",
        "if present.schema is not None and record.schema != present.schema:  # 7",
    ),
    "the digest without the signatures (choice 4 before 2026-12-10)": (
        "approvals",
        "digest=document.digest,",
        "digest=c14n.read(signed).digest,",
    ),
    "base64 in any spelling": (
        "fido",
        'if base64.b64encode(raw).decode("ascii") != text:',
        "if False:",
    ),
    "any SSHSIG version": ("fido", "if version != 1:  # 3", "if version > 2:  # 3"),
    "a P-384 security key called not a security key": (
        "fido",
        'cause = "key-type-not-allowed" if key_type.startswith(b"sk-") else "not-a-security-key"',
        'cause = "not-a-security-key"',
    ),
    "an ed25519 key of any length": ("fido", "if len(point) != 32:", "if not point:"),
    "a compressed point": (
        "fido",
        "if len(point) != 65 or point[0] != 4:",
        "if len(point) not in (33, 65):",
    ),
    "a byte after the public key": ("fido", "        key.done()\n", "        pass\n"),
    "any role": ("fido", "if enrolled.role != role:  # 8", "if False:  # 8"),
    "any application": (
        "fido",
        "if application != authorities.application:  # 9",
        "if False:  # 9",
    ),
    "any namespace": ("fido", "if namespace != NAMESPACE:  # 10", "if False:  # 10"),
    "reserved ignored": ("fido", "if reserved:  # 11", "if False:  # 11"),
    "sha256 accepted": ("fido", "if hash_algorithm != HASH_ALGORITHM:  # 12", "if False:  # 12"),
    "an mpint's needless zero": (
        "fido",
        "if data[0] == 0 and (len(data) == 1 or not data[1] & 0x80):",
        "if False:",
    ),
    "an mpint up to any size": ("fido", "if not 1 <= value < P256_ORDER:", "if not 1 <= value:"),
    "a byte after the counter": ("fido", "        blob.done()\n", "        pass\n"),
    "no touch accepted": ("fido", "if not flags & USER_PRESENT:  # 14", "if False:  # 14"),
    "no PIN accepted": ("fido", "if not flags & USER_VERIFIED:  # 15", "if False:  # 15"),
    "backup flags ignored": ("fido", "if flags & BACKUP:  # 16", "if False:  # 16"),
    "other flags ignored": ("fido", "if flags != FLAGS:  # 17", "if False:  # 17"),
    "a high s accepted": (
        "fido",
        "if key_type == ECDSA and s > P256_ORDER // 2:  # 18",
        "if False:  # 18",
    ),
    "the message signed, not the SSHSIG data": ("fido", "signed_data(message))", "message)"),
    "ed25519 not verified": (
        "fido",
        "ed25519.Ed25519PublicKey.from_public_bytes(point).verify(body, signed)",
        "pass",
    ),
    "an equal counter accepted": ("fido", "counter <= last:  # 20", "counter < last:  # 20"),
    "a counter of 0 never compared": ("fido", "(counter or last)", "counter"),
    "a member more accepted": (
        "approvals",
        "if not isinstance(value, dict) or set(value) != set(keys):",
        "if not isinstance(value, dict) or not set(keys) <= set(value):",
    ),
    "true read as 1": (
        "approvals",
        "if isinstance(value, bool) or not isinstance(value, int)",
        "if not isinstance(value, int)",
    ),
    "the signatures signed too": (
        "approvals",
        'signed = document.without("signatures")',
        "signed = document.canonical",
    ),
    "any deployment": (
        "approvals",
        "if manifest.deployment != authorities.deployment:  # 3",
        "if False:  # 3",
    ),
    "any authorities version": (
        "approvals",
        "if manifest.authorities_version != authorities.version:  # 4",
        "if False:  # 4",
    ),
    "any number": ("approvals", "if manifest.number != number:  # 5", "if False:  # 5"),
    "any previous": (
        "approvals",
        "if manifest.previous != (digests[-1] if digests else None):  # 6",
        "if False:  # 6",
    ),
    "an empty act": (
        "approvals",
        "if not manifest.approved and not manifest.withdrawn:  # 7",
        "if False:  # 7",
    ),
    "a subject twice": ("approvals", "if len(set(subjects)) != len(subjects):", "if False:"),
    "a record twice in one act": ("approvals", "if digest in seen:", "if False:"),
    "a record approved again": ("approvals", "if digest in ever:", "if False:"),
    "a record withdrawn twice": (
        "approvals",
        "if digest not in approved.get(subject, ()) or (subject, digest) in withdrawn:",
        "if digest not in approved.get(subject, ()):",
    ),
    "no signature needed": ("approvals", "if not manifest.signatures:  # 12", "if False:  # 12"),
    "one key twice": ("approvals", "if counted.credential in signed:", "if False:"),
    "counters forgotten between acts": ("approvals", "    counters.update(signed)\n", "    pass\n"),
    "a shorter chain taken": ("approvals", "if len(offered) < len(kept):  # 1", "if False:  # 1"),
    "any authority": (
        "approvals",
        "if record.authority != chain.deployment:  # 3",
        "if False:  # 3",
    ),
    "listed for any subject": (
        "approvals",
        "if record.hash not in chain.approved.get(record.subject, ()):  # 4",
        "if record.hash not in {h for hs in chain.approved.values() for h in hs}:  # 4",
    ),
    "a withdrawal ignored": (
        "approvals",
        "if (record.subject, record.hash) in chain.withdrawn:  # 5",
        "if False:  # 5",
    ),
    "content not compared": (
        "approvals",
        "if record.content_hash != present.content_hash:  # 6",
        "if False:  # 6",
    ),
    "schema not compared": (
        "approvals",
        "if record.schema != present.schema:  # 7",
        "if False:  # 7",
    ),
    "binding not compared": (
        "approvals",
        "if record.binds != present.binds:  # 8",
        "if False:  # 8",
    ),
    "a seq equal to main's refused": (
        "approvals",
        "if record.seq < present.main_seq:  # 9",
        "if record.seq <= present.main_seq:  # 9",
    ),
    "a failed run let through": (
        "approvals",
        'record.run["outcome"] == "FAIL" or not present.run_let_through',
        "not present.run_let_through",
    ),
}


def test_the_real_verifier_gives_every_answer_the_vectors_hold(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real = answers(*pair(FIDO, APPROVALS, monkeypatch))
    assert real == answers(fido, approvals)


@pytest.mark.parametrize("name", sorted(FAULTS))
def test_a_verifier_broken_in_one_way_is_caught_by_the_vectors(
    name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    where, old, new = FAULTS[name]
    source = FIDO if where == "fido" else APPROVALS
    assert source.count(old) == 1, f"the fault's anchor is not in the source once: {old!r}"
    changed = source.replace(old, new)
    real = answers(fido, approvals)
    broken = answers(
        *pair(*((changed, APPROVALS) if where == "fido" else (FIDO, changed)), monkeypatch)
    )
    assert broken != real, f"no vector caught: {name}"
