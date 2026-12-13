---
name: verify-admission
description: "Check a change to how a hub admits a module (no module is in the registry, and no record of it is accepted, without an admission given in this process; an admission is given only on an approved FACTS spec and an approved module spec, read strictly and verified, with the manifest held to them, its time governance and capabilities included; every refusal is recorded with its one cause, told to the module, counted and shown, and the module's link stops on a stop cause; nothing is admitted before the hub has read what is approved) against every door and every module state in a bound. Use when a change touches forge-hub/src/python/forge_hub/admission.py (decide, Admissions, SpecSource, AdmissionRefused, KEPT_MODULES), forge-core/src/python/forge_core/admission.py (CAUSES, REACTIONS, stops), the governed list forge-core/contract/lists/admission-refusals.list.json, the doors in forge_hub/link/hub_ingest.py (Register) and forge_hub/api/main.py (the hosted mount, backfill, collect, subscriptions, writes, the curation service; the REST register and REST ingest are retired, FB-123), the registry's admissions in forge_hub/api/registry.py (register, admission, admitted_manifest, require_admitted, load), the conformance kit's hub (forge_hub/conformance.py), or the link's stop in forge_core/link/module_link.py; or for 'can a module attach without an approved spec', 'does every door check admission', 'why was this module refused', 'does a refused module stop', 'verify admission'."
---

# Verify admission

## The promise and the harm

**Promise** (`docs/decisions/approved-spec-register.md`, D-18 §8, step 1 of §9 as amended by §12; FB-256):

1. **L1.** No module is in the registry, and no record of it is accepted, without an admission given in this process. A restored registry grants nothing.
2. **L2.** An admission is given only on an approved FACTS spec and an approved module spec, each found by the module's id, read by the hash form's strict reader and verified, with the manifest held to the FACTS spec: version, type, protocol, tier, record format, schema reference, context fields, every field of the time governance, and only capabilities the spec grants (coerced once).
3. **L3.** Every refusal is recorded with its one cause of `admission-refusals`: told to the module (a trailer at gRPC, the body at REST), counted by cause, kept as the module's last refusal (for at most `KEPT_MODULES` modules, what is dropped counted), shown on the module's health, `/v1/info` and `forge adapter admission`; and the module's link stops on a `stop` cause and waits for an operator.
4. **L4.** Nothing is admitted before the hub has read what is approved: the specs are read at each decision, and a folder or spec that cannot be read refuses.

**Harm if it breaks:** a module whose contract the owner never approved, or one that says it is something else, attaches to a hub and its data enters every figure; a module writes where its spec grants no write; a clock is held to the class a module chose for itself; a refusal goes unseen while a module retries for ever. The interim MES bridge is refused today because its module spec is not approved (§12).

## Does your change touch it

| File | What the check covers in it |
|---|---|
| `forge-hub/src/python/forge_hub/admission.py` | `decide` and its twelve steps in order, `Admission` (the clock class from the spec), `SpecSource` (the hub's own specs, or a test's folder; approval judged `approved`), `Admissions` (the record of refusals, bounded), `refusal_health` |
| `forge-core/src/python/forge_core/admission.py` | `CAUSES`, `REACTIONS`, `stops`: the list's causes in its order and what a module does on each |
| `forge-core/contract/lists/admission-refusals.list.json` | the causes and reactions; its hash is the owner's to approve |
| `forge-hub/src/python/forge_hub/link/hub_ingest.py` | gRPC Register through the decision; the gate declared with the spec's class; a refusal answered, counted and on health |
| `forge-hub/src/python/forge_hub/api/main.py` | the hosted mount, backfill, collect, subscriptions, writes and the curation service's admission check; `/v1/info`'s `admission`. The REST register and the REST ingest are retired (FB-123): no REST route admits a module or takes its records |
| `forge-hub/src/python/forge_hub/api/registry.py` | admitted in this process: `register`, `admission`, `admitted_manifest`, `require_admitted`; restored rows grant nothing |
| `forge-hub/src/python/forge_hub/conformance.py` | the kit's source, judged `under-conformance-test`; no hub app is built on it |
| `forge-core/src/python/forge_core/link/module_link.py` | the link stops on a `stop` cause (`waits_for_operator`); other refusals are tried again |
| `forge-hub/src/python/forge_hub/curation/service.py` | `curate_records` asks `admitted` for every module its records name, as source and lineage |
| `forge-hub/src/python/forge_hub/ingest/pipeline.py` | `IngestPipeline.validate` holds a record's source and lineage module to the session's |
| `forge-core/src/python/forge_core/fxts/locations.py` | `find_spec` counts a spec only under its exact file name |
| `forge-hub/src/python/forge_hub/api/registry.py` (`refused`, `get_health`), `admission.py` (`Admissions.health_of`, `is_module_name`, `shown_id`, `shown`) | a refusal touches the registry only for a module it knows and has not admitted; an id that is not a module name names no spec and is kept only in a short ASCII spelling |

**Sync commit:** `936f0c12` (2026-12-13, FB-123, PR 246: the REST register and the REST ingest are retired, so two doors are gone; before it `b6c08888`, FB-256, PR 245, where admission at every door was new). See what changed since:

```bash
git log --oneline <sync>..HEAD -- forge-hub/src/python/forge_hub/admission.py forge-core/src/python/forge_core/admission.py forge-core/contract/lists/admission-refusals.list.json forge-hub/src/python/forge_hub/link/hub_ingest.py forge-hub/src/python/forge_hub/api/main.py forge-hub/src/python/forge_hub/api/registry.py forge-hub/src/python/forge_hub/conformance.py forge-core/src/python/forge_core/link/module_link.py
```

If that prints commits you did not check, read "When the code changes on purpose" before you trust a pass, and move the sync commit only after confirming the check still describes the code.

## Run it

```bash
uv run pytest forge-hub/tests/admission forge-core/tests/core/test_admission_causes.py -q
```

About fifteen seconds; nothing beyond the locked dependencies, and no running service (every hub runs in the test process). The expected result at the sync commit is `94 passed`. The link's stop is held by `verify-module-link`'s check too.

## What it does

It is not a model. Every case runs the real decision and the real doors.

- **The decision's order** (`test_laws.py::test_the_order`): 32 faults (every way steps 1 to 8 fail, the spec naming another module, no time governance, each held field and each time-governance field differing, and four capability cases including `"false"` and `"maybe"`), none, each alone and every pair: 529 cases, on the hub's source and the kit's, against an oracle that shares no code with the decision. The first step that fails names the cause.
- **Every door** (`test_every_door`): 35 module states (the faults, admitted, and the specs awaiting review) by 25 runs of the doors (gRPC Register and the hosted mount on a fresh and a restored registry; the kit; backfill, collect, subscriptions, writes and the curation service, each with and without a prior gRPC Register on the hub app's own link server, fresh and restored): 875 cases, each checked for L1, L2 and L3. The REST register and the REST ingest are retired (FB-123) and have no runs.
- **The bounds** (`test_the_bounds`): every cause but `not-admitted` is reached by a fault, and every door by a run.
- **L4 and the record** (`test_decision.py`): a missing folder, an unreadable folder and an unreadable spec each refuse; the record of refusals keeps at most `KEPT_MODULES` modules and counts what it dropped.
- **One list** (`forge-core/tests/core/test_admission_causes.py`): the causes and reactions equal the governed list in its order.
- **What a caller cannot do** (`test_refusal_record.py`, and the adversaries' findings of 2026-12-10 made tests): ids that are not module names (upper case, look-alikes, a lone surrogate, 4 MB) refused before anything is kept, at the decision and at the curation service; invented ids at a REST door that asks for an admission and at gRPC Register growing nothing but the bounded record; a stranger's refusal at gRPC Register changing nothing of an admitted module; `/curation/curate` and every ingesting door refusing a record whose source or lineage module is not admitted.

## Reading a failure

- `test_the_order` prints a case: the faults set and the cause the decision gave against the oracle's. The first failing step in the definition's order is right; fix the decision, never the oracle.
- `test_every_door` prints a door and a state: a module in the registry or a record taken without an admission is L1; an admission on a spec not approved or a field not held is L2; a refusal not told, not counted, not shown, or a link that kept trying on a `stop` cause is L3.
- `the causes are not the list`: the code's tuple and the governed list differ. A cause changes only by a new list hash the owner approves.

A finding is reported with its counterexample and written to `BACKLOG.md`. The check is never weakened to pass.

## When the code changes on purpose

1. A new door is added to `Door`, goes through `decide` or `require_admitted`, and gets runs in `DOOR_RUNS`; `test_the_bounds` fails until it does.
2. A new cause is a new entry of `admission-refusals` (a new hash for the owner) with its reaction, a step of `decide` in its order, and a fault in `FAULTS`.
3. Move the sync commit after the check passes on the changed code.

## What it does not cover

- **Signed approvals**: approval is the spec's integrity fields until FB-486.
- **What a module presents beyond its manifest**: the contract release and the spec hashes on Register are the agreement at Register (D-15 T-3, FB-164); until then a module that lies about its id is held to that id's specs.
- **A spec that changes while the module runs**: an admission stands until the module registers again (FB-494, D-18 step 4).
- **A refusal across a hub's restart**: the record is in memory (A-25 HS-6); a module waiting for an operator is unseen on the restarted hub (FB-495).
- **A stranger's valid Register as a clock probe** of an admitted module (FB-496).
