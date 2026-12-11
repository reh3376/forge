---
name: verify-fxts-approvals
description: "Check a change to how a signed approval is judged (a security-key signature counts only with touch and PIN, an enrolled key of the right role, the deployment's application, low-S and a rising counter; a manifest is accepted only as the next in its chain, signed, naming the one before; a record counts if and only if the chain lists it for its subject, no later manifest withdrew it, and its content, schema, binding, seq and run hold now; an offered chain is taken only if it extends the kept one; no time enters a verdict; Python and Go give one answer, and OpenSSH verifies every signature that counts) against every case in its bound. Use when a change touches forge-core/src/python/forge_core/trust/fido.py (check, Authorities, the flags, the counter), forge-core/src/python/forge_core/approvals/ (read_record, read_manifest, read_chain, extends, judge, CAUSES, MEANINGS), forge-core/src/go/trust/fido.go or forge-core/src/go/approval/, the vectors under forge-core/src/go/approval/testdata/ or their generator tests/approval_vectors.py, the governed lists approval-refusals and approval-meanings, the definition forge-core/docs/fxts/forge-approval-v1.md, or Document.without in either hash-form reader; when the cryptography or Go version moves, or OpenSSH's; or for 'can an approval count without the owner's touch', 'can a manifest be replayed or forked', 'does a withdrawn approval still count', 'can Go and Python disagree on an approval', 'verify the approvals'."
---

# Verify the signed approvals

## The promise and the harm

**Promise** (`docs/decisions/approval-signing.md` §14, signed 2026-12-09; the definition `forge-core/docs/fxts/forge-approval-v1.md`):

1. **AL-1.** A signature counts only if it parses strictly, its key is an enrolled credential of the role the act needs, its application is the deployment's, its flags byte is exactly touch and PIN (`0x05`), an ECDSA `s` is low, and its counter has risen where kept (D-20 law 4).
2. **AL-2.** A record counts if and only if the chain up to the current manifest lists its hash for its subject, no later manifest withdrew it, and its content, schema, binding, seq and run hold now (D-20 law 1, D-19 law 1).
3. **AL-3.** Any change to a field of a record, or to its subject, schema or binding, makes it count for nothing (D-19 law 2).
4. **AL-4.** An offered chain is taken only if it extends the one kept: never a shorter one, never one that differs at a kept place (D-20 law 3, without expiry).
5. **AL-5.** Python and Go give the same verdict and cause for every vector, and OpenSSH's `ssh-keygen -Y verify` accepts every signature that counts.
6. **AL-6.** No time enters a verdict (C-6; D-21 FR-1).

**Harm if it breaks:** an approval counts that the owner never made with a touch and a PIN; a spec changed after approval, or an approval withdrawn, still passes; two programs disagree on whether a contract is approved, so a module, a hub or another project's agent admits what Forge refuses or the reverse. Every governed contract's approval will rest on this from part 2 (FB-486).

**Not yet in force.** Part 1 reads no file of the repository: today's approvals are still the fields of the integrity block (FB-258, FB-267) until part 2 signs the first manifest with the owner's devices.

## Does your change touch it

| File | What the check covers in it |
|---|---|
| `forge-core/src/python/forge_core/trust/fido.py` | `check` and its twenty steps in their order (§3.3), `Authorities`, `key_blob`, `signed_data`, `authenticated`, `FLAGS`, `BACKUP`, `P256_ORDER` |
| `forge-core/src/python/forge_core/approvals/__init__.py` | `read_record`, `read_manifest`, `read_chain` and `_accept` (§5.3), `extends` (§5.4), `judge` (§6), `CAUSES`, `MEANINGS`, `MAX_SIGNATURES` |
| `forge-core/src/go/trust/fido.go`, `forge-core/src/go/approval/` | the same, in Go, held to the same vectors |
| `forge-core/src/go/approval/testdata/vectors.json`, `tests/approval_vectors.py` | the vectors and the test signer that writes them (deterministic Ed25519 and RFC 6979 ECDSA) |
| `forge-core/contract/lists/approval-refusals.list.json`, `approval-meanings.list.json` | the causes and meanings; their hashes are the owner's to approve |
| `forge-core/docs/fxts/forge-approval-v1.md` | the definition. Where it and the vectors disagree, the vectors decide and the text is corrected |
| `forge-core/src/python/forge_core/c14n/__init__.py` (`Document.without`), `forge-core/src/go/c14n/c14n.go` (`Document.Without`) | a manifest's signed bytes |

**Sync commit:** `420a2f3c` (2026-12-10, FB-485, PR 243: part 1 is new, with the six findings of its adversarial review closed). See what changed since:

```bash
git log --oneline <sync>..HEAD -- forge-core/src/python/forge_core/trust/fido.py forge-core/src/python/forge_core/approvals/ forge-core/src/go/trust/fido.go forge-core/src/go/approval/ tests/approval_vectors.py forge-core/contract/lists/approval-refusals.list.json forge-core/contract/lists/approval-meanings.list.json forge-core/docs/fxts/forge-approval-v1.md
```

If that prints commits you did not check, read "When the code changes on purpose" before you trust a pass, and move the sync commit only after confirming the check still describes the code.

## Run it

```bash
uv run pytest forge-core/tests/approvals -q
cd forge-core/src/go && go test ./trust/ ./approval/ -count=1
```

About four seconds for Python and one for Go; nothing beyond the locked dependencies, the Go toolchain and OpenSSH's `ssh-keygen`, and no running service. The expected result at the sync commit is `280 passed` and `ok`. `FORGE_APPROVAL_MUTATIONS=0` leaves out the 143,820 single-byte changes (AL-1). Where `ssh-keygen` is not installed, `test_openssh.py` is skipped with that reason, unless `FORGE_TEST_OPENSSH_REQUIRED=true`, as CI sets it.

Go's fuzzer, which needs no oracle (it never panics; every refusal is a cause of the list):

```bash
cd forge-core/src/go && go test ./approval/ -run '^$' -fuzz FuzzCheck -fuzztime 30s
```

## What it does

It is not a model. Every check runs the real verifiers.

- **AL-1** (`test_laws.py`): every one of the 256 flags bytes on both key types against the rule; every truncation, every byte appended and every single byte changed of a signature that counts (none counts); every pair of counters in `{none, 0, 1, 2, 2^32-1} x {0, 1, 2, 2^32-1}`.
- **AL-2**: all 256 combinations of the eight conditions of §6, each with a real signed chain, against "counts if and only if all hold, else the first that fails"; and every chain of up to three acts from an alphabet of eight (584 chains), against a set-based oracle of §5.3 steps 7 to 11.
- **AL-3**: every leaf of a record that counts, changed once.
- **AL-4**: every pair of chains of up to three manifests over two digests; and every subset and order of a manifest's signatures gives a digest of its own, so a chain whose signatures changed is a fork (the digest covers the whole manifest, §14 choice 4 as amended 2026-12-10).
- **AL-5** (`test_vectors.py`, `test_openssh.py`, the Go test): 78 signatures, 45 chains, 46 records and 7 offered chains, each with its answer, in both languages (among them two Ed25519 signatures a cofactored check counts, a signature taken off an accepted manifest, names in other scripts at the length limit); every cause named by at least one vector; the file equal to what the generator writes; every signature that counts verified by `ssh-keygen -Y verify`, and a changed message refused by it.
- **AL-6**: neither verifier imports a clock (`test_laws.py`, and the Go test).
- **Each check can fail** (`test_breaks.py`): 66 faults, each the real source changed in one place (a rule dropped, a bound moved, a comparison loosened), each changing at least one vector's answer.
- **One list** (`test_structure.py`, the Go test): the causes and meanings equal the governed lists in their order, and every cause is named in the definition.

## Reading a failure

- `test_vectors.py` names a row: the Python verifier and the vectors disagree. The row's `rule` names the step of the definition. Fix the verifier; a vector changes only when the definition is wrong, and then the text is corrected with it.
- The Go test names a row that Python passes: the two verifiers disagree; whichever departs from the definition is wrong.
- `the vector files are not current`: run `uv run python tests/approval_vectors.py` only when the generator was changed on purpose, and read the diff: an answer that moves is a change of the definition.
- `no vector caught: <fault>` in `test_breaks.py`: the vectors lost the row that held that rule. Add one; never remove the fault.
- `test_openssh.py` fails: the test signer and OpenSSH disagree on a signature Forge counts, so the signer no longer makes what an authenticator makes. Nothing that depends on the vectors is trustworthy until it is found.
- A law test prints a case: the counterexample, in the order of the definition's steps.

A finding is reported with its counterexample and written to `BACKLOG.md`. The check is never weakened to pass.

## When the code changes on purpose

1. Say what changes in the definition and check it against its §7: a step's meaning, a layout, the namespace and a cause's meaning never change under these names; a stricter rule is a new form.
2. A rule, a cause or a meaning changes only by an amendment the owner signs, and the lists' hashes only by the owner's approval.
3. Change the generator and the vectors, then Python, then Go; run both languages and OpenSSH.
4. Another repository pins the definition, the vectors folder and the two lists at a Forge commit: say in the change that the pin must move.
5. Update the table above and move the sync commit.

## What it does not cover

- **Where approvals live and who reads them**: part 2 (FB-486), with the owner's devices: the approve command, the readers, the closed set's kinds and the first manifest.
- **The enrolled keys themselves**: one key listed twice in the anchor, and an Ed25519 key that is not the canonical encoding of a point of large order, are the anchor's to refuse where a key is enrolled (FB-488); the verifier's authorities refuse one key under two ids.
- **Attestation** (D-20 SG-1, SG-9): that a credential lives on genuine hardware is checked at enrolment, which the anchor's form cannot yet carry (FB-486).
- **Key rotation and authorities files** (D-20 law 2): only the pinned genesis counts until a new form of the anchor names the owner's root key.
- **`webauthn`**: deployment approvals (D-20 SG-12).
- **The byte offset or detail beside a cause**: only the cause is held equal across languages.
