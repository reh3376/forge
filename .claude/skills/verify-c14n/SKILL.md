---
name: verify-c14n
description: "Check a change to the form every hash in Forge is taken over, sha256-c14n-v1 (every implementation gives the same canonical bytes and digest for a document, or the same one refusal cause; the bytes depend on the document alone, on every Python and in Go; no tracked governed document is refused; every stored hash still verifies unchanged; no other place in Forge writes the form or reads a governed document; the canonical bytes read again give themselves) against every case in its bound, in Python and in Go. Use when a change touches forge-core/src/python/forge_core/c14n/ (reader.py: read_tree, write, escape, without_member, _Text, the limits and the causes; __init__.py: Document, read, read_path, of_value, verify, the kept readings; __main__.py: hold), forge-core/src/go/c14n/ (Read, Document, Refused, the vectors under testdata/), the governed list forge-core/contract/lists/c14n-refusals.list.json, the definition forge-core/docs/fxts/sha256-c14n-v1.md, the hash functions of forge_core/fxts/shared/runner.py (compute_spec_hash, verify_spec_hash, add_spec_hash), any place that reads a governed document (the shared runner, schemas.py, lists.py, gaps.py, the runners, forge_hub/cli/governance.py, forge_hub/admission.py, forge_hub/context/calendar.py, forge_hub/registry/service.py), or the CI step that runs the vectors on Python 3.14; when a Python or Go version moves; or for 'does this spec still hash the same', 'can Go and Python disagree on a hash', 'why was this document refused', 'is a key written twice still hashed', 'verify the canonical form'."
---

# Verify the canonical form

## The promise and the harm

**Promise:** `sha256-c14n-v1` is one function from bytes to either canonical bytes and their SHA-256, or exactly one refusal cause, and it is the same function everywhere (`forge-core/docs/fxts/sha256-c14n-v1.md`; the admission record's §13, law 5). In nine laws:

1. **L1. One answer, the same everywhere.** For every byte string the Python reader and the Go reader give the same canonical bytes and digest, or the same single cause of the governed list `c14n-refusals`. A reader in another repository is held to the same vectors.
2. **L2. The bytes depend on the document alone.** No interpreter version, platform or library changes a canonical byte.
3. **L3. No tracked governed document is refused.**
4. **L4. Every stored hash still verifies, unchanged.**
5. **L5. One reader and one writer.** No other place in Forge writes the form or reads a governed document.
6. **L6. The Go package knows no method name.** It takes bytes and gives bytes and a digest.
7. **L7. One list of causes.** Python's tuple, Go's constants and the governed list's entries are the same set.
8. **L8. The canonical form is a fixed point.** Canonical bytes, read again, give themselves.
9. **L9. The spec hash leaves out exactly the top-level `integrity` member,** whatever it holds.

**Harm if it breaks:** a spec approved on one program is refused or hashed differently on another, so a module in Go, or a participant in another language, cannot tell whether a spec is the approved one; or a document with a key written twice is hashed as if only the last were there, and an approval covers content nobody read. Every stored hash, and every future signed approval (D-19), rests on these bytes. A byte rule never changes and a refusal is never added under this name: a hash that verifies today verifies always.

## Does your change touch it

Run the check when a change touches any of these.

| File | What the check covers in it |
|---|---|
| `forge-core/src/python/forge_core/c14n/reader.py` | the reader and the writer: `read_tree`, `_Text` (the grammar, each cause and the order in which causes are named), `write`, `escape`, `without_member`, the limits (`MAX_BYTES`, `MAX_DEPTH`, `MAX_INTEGER_DIGITS`, `MAX_SIGNIFICANT_DIGITS`), `READING_CAUSES`, `VERIFYING_CAUSES`. It uses no `json` module, no floating point and no recursion, and a test keeps it so |
| `forge-core/src/python/forge_core/c14n/__init__.py` | `Document` (its value is each document's own), `read`, `read_path`, `of_value` and `_written` (a value is written with no white space, so it is never longer than the document it came from), `Document.without` (the canonical bytes with a top-level member left out: what the spec hash takes for `integrity`, and a signed manifest for `signatures`), `verify`, and the kept readings (`_reading`, `_Kept`, `KEPT_BYTES`): the same bytes are read once, and what is kept is bounded by the bytes of its documents |
| `forge-core/src/python/forge_core/c14n/__main__.py` | `python -m forge_core.c14n hold <folder>`: the reader held to every vector with the standard library only, as CI runs it on Python 3.14 |
| `forge-core/src/go/c14n/` | `Read`, `Document` (`Canonical`, `Digest`, `SpecHash`, `Without`), `Refused`, `Causes`; `testdata/` (`vectors.json`, `chars.json`, `chars/`, `generated.json`), which Python writes and both languages read |
| `forge-core/contract/lists/c14n-refusals.list.json` | the 19 causes; its hash is the owner's to approve |
| `forge-core/docs/fxts/sha256-c14n-v1.md` | the definition. Where it and the vectors disagree, the vectors decide and the text is corrected |
| `forge-core/src/python/forge_core/fxts/shared/runner.py` | `compute_spec_hash`, `verify_spec_hash`, `add_spec_hash`, `load_schema`: each goes through the form |
| every reading of a governed document | `schemas.py`, `lists.py`, `gaps.py`, the runners, `fhts/`, `trust/anchor.py` (`pin_of`), `forge_core/releases.py` (a contract release, its frozen lists, a proto file's hash) and `forge_core/agreement.py` (a module's own specs), `forge_hub/cli/governance.py`, `forge_hub/admission.py` (the specs a module is admitted on), `forge_hub/context/calendar.py`, `forge_hub/registry/` (the routes read a request's body strictly) |
| `.github/workflows/ci.yml` | the step "the hash form's vectors on Python 3.14", and `hub-go`'s paths |

**Sync commit:** `420a2f3c` (2026-12-10, FB-485, PR 243: `Document.without` in Python and `Document.Without` in Go give the canonical bytes with a top-level member left out; the spec hash takes the same operation and its bytes are unchanged; a test holds the two equal over every accepted vector). Before it `e959d1c1` (2026-12-09, FB-478, PR 241: the form, its two readers, the vectors and the list are new). Checked again with FB-164's first part (`dda9d9d6`, PR 247, 2026-12-13): three more places read a governed document, each through the one reader (`forge_core/releases.py`, `forge_core/agreement.py`, `forge_core/release_authoring.py`; `tests/c14n/test_one_reader.py` names them); the form, the readers and the vectors are unchanged. See what changed since:

```bash
git log --oneline <sync>..HEAD -- forge-core/src/python/forge_core/c14n/ forge-core/src/go/c14n/ forge-core/contract/lists/c14n-refusals.list.json forge-core/docs/fxts/sha256-c14n-v1.md forge-core/src/python/forge_core/fxts/shared/runner.py
```

If that prints commits you did not check, the verification needs a look before you trust a pass: read "When the code changes on purpose". Move the sync commit forward only after you have confirmed that the check still describes the code at the new commit.

## Run it

```bash
uv run pytest forge-core/tests/c14n tests/c14n -q
cd forge-core/src/go && go test ./c14n/ -count=1
```

About five seconds for Python and one for Go. Nothing beyond the locked dependencies and the Go toolchain, and no running service. The expected result at the sync commit is `352 passed` and `ok`.

The same vectors with the standard library only, as CI runs them on a second Python:

```bash
PYTHONPATH=forge-core/src/python python3 -m forge_core.c14n hold forge-core/src/go/c14n/testdata
```

It prints one line for each vector file with its counts, and exits 1 naming the first row that differs.

For a change to the Go reader, its fuzzer, which needs no oracle (it never panics, every refusal is a cause of the list, the output is ASCII with no white space, and the output read again gives itself):

```bash
cd forge-core/src/go && go test ./c14n/ -run '^$' -fuzz FuzzRead -fuzztime 30s
```

## What it does

It is not a model. Every check runs the real readers.

- **L1, exhaustively where the domain is finite.** Every one of the 1,112,064 Unicode scalar values, in both spellings (as it is, and as a `\u` escape), as 272 blocks of 4,096 whose digests `chars.json` holds, so a difference names its block and its spelling. Every ordered pair of one-character ASCII keys. Every pair of causes that can meet in one document, as a table (`test_rules.py`).
- **L1, as a rule on the text for numbers.** An integer is written as it was read. A decimal of at most 15 significant digits is written with its trailing zeros trimmed; the definition's §4.2 says why that is what the stored hashes hold (a double keeps any two such decimals apart). No floating point is used, so there is nothing to sample.
- **L1, Python against Go.** 159 boundary vectors (each rule at its edge, accepted and refused), and 1,000 generated documents frozen in `generated.json` (seed 478: 500 accepted, 500 with one fault). Python writes every file and a test fails when a file is not current; Go reads every file and must give the same digest or the same cause.
- **Each check can fail.** A deliberate fault for each rule (keys left in the order read, an upper-case hex digit, a duplicate key accepted, the depth refused one early, a byte-order mark skipped, and more) is run against the readers; each must change the answer of at least one vector (`test_breaks.py`, `TestABrokenReaderIsCaughtByTheVectors`). In Python each such test starts with nothing kept: a reading the real reader kept is given to the broken one and hides its fault, and a test holds that it would (14 of the 22 faults were hidden so, with every test passing, until FB-478's blast-radius check).
- **L2.** A test reads `reader.py`'s own source and fails if it imports `json`, uses `float` or `repr`, or calls itself; another holds every file of the package to the standard library. CI runs the suite on Python 3.12 and the vectors again on 3.14; `make prepush` runs the suite on the local Python and prints its version.
- **L3 and L4** (`tests/c14n/test_repository.py`). Every tracked file that `forge_core.fxts.locations` calls governed, and every other document on a hashing path (the shift calendar, the fixtures that carry a hash, the trust anchors of the Go fixture), is read: none is refused. Every stored hash is worked out again and compared: spec, list and fixture hashes, schema-registry rows, working schemas against their head rows, object-schema hashes, gap approvals, and the calendar's hash held as a literal.
- **L5** (`tests/c14n/test_one_reader.py`). The Python source of forge-core, the hub and every module is parsed: the old recipe (`json.dumps` with sorted keys and compact separators) and the old writers' names occur nowhere outside `forge_core/c14n`, and in the modules that read governed documents every JSON reading is a site named in the test with the reason it is not such a reading.
- **L6 and L7.** A Go test fails if the package mentions a hash method; a test in each language holds its causes equal to the list's entries.
- **L8.** Over every accepted vector and generated document, in both languages, and in Go's fuzzer. In Python also for a value: the value of a document the form read, written again by `of_value`, gives the same bytes and is never longer than the document, so the size limit never refuses it (every accepted vector, and ten shapes of document at exactly the limit).
- **What is kept** (`test_rules.py`). The readings kept never pass `KEPT_BYTES` of documents, a refused document is not kept, and the count holds when eight threads read at once.
- **L9.** The spec-hash vectors (an `integrity` that is an object, a string, nested, absent) and the 74 stored spec hashes.

## Reading a failure

- `differs: vectors.json: row '<name>': expected {...}, given {...}`: the reader disagrees with a boundary vector. The row's `rule` says which rule of the definition it is the edge of. Fix the reader, never the vector: a vector changes only when the definition is wrong, and then the text is corrected with it.
- A block of `chars.json` differs: the message names the block's first code point and the spelling. Raw and escaped differing from each other points at the reader; both differing from the block's canonical digest points at the writer.
- `generated.json` differs in Go only: the two readers disagree. Find the document by its row number; whichever reader departs from the definition is wrong.
- `the vector files are not current`: the generator in `test_vectors.py` and the files disagree. Run `uv run python forge-core/tests/c14n/test_vectors.py` only when the generator was changed on purpose, and read the diff of the files: an accepted row that changes its bytes is a break of the form.
- `test_repository.py` names a file and a cause: a tracked governed document is now refused. The document is at fault only if it was just added; a rule that newly refuses an old document may not be added under this name.
- `test_repository.py` names a stored hash: the bytes moved. Nothing may be stamped again to make this pass.
- `no vector caught: <fault>` in `test_breaks.py`: a deliberate fault went unseen. Check first that the test started with nothing kept (its first line says so); if it did, the vectors have lost the row that caught that fault.
- `test_one_reader.py` lists a site: a new place writes the form or reads a governed document. Route it through `forge_core.c14n`, or name it in the test with the reason it is not such a reading.

A finding is reported with its counterexample (the bytes, both answers) and written to `BACKLOG.md`. The check is never weakened to pass.

## When the code changes on purpose

1. Say first what changes in the definition (`forge-core/docs/fxts/sha256-c14n-v1.md`), and check it against §11: a limit may be raised and a refusal lifted; a byte rule, the digest, the member the spec hash leaves out, a cause's meaning and the name never change; a refusal is never added.
2. A change to a refusal or a limit is an amendment to the admission record (`docs/decisions/approved-spec-register.md`, §13), which only the owner signs, and a change to the governed list, whose hash only the owner approves.
3. Change the generator and the vectors, then the Python reader, then the Go reader; run both languages.
4. Another repository pins the definition, the vectors folder and the list at a Forge commit: say in the change that the pin must move.
5. Update the table of covered files and move the sync commit to the commit you confirmed.

## What it does not cover

- **Whether an approval can be trusted.** Who approved and when are outside the hash until signed approval records exist (D-19; FB-258).
- **The label `sha256-jcs`** and a spec that names no method: Forge's own verifier runs this form for both while three released schemas allow them (D-19's "one name"). A stricter verifier refuses them with `hash-method-unknown` and `hash-method-missing`.
- **The byte offset beside a cause.** Both readers report one; nothing holds the two equal, because the form fixes the cause and not the byte a grammar fault is reported at.
- **Faults in reading, in Go's break tests.** Go's deliberate faults cover the writer and the limits; a reader fault (a key twice, a byte-order mark) is held in Go by the vectors themselves.
- **A hub's stored registry schemas.** A database written before this form may hold schemas it refuses; nothing reads them back for a hash today.
