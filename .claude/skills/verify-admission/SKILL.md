---
name: verify-admission
description: "Check a change to how a hub admits a module (no module is in the registry, and no record of it is accepted, without an admission given in this process; a session exists only on a contract release both sides hold, the highest; an admission is given only on an approved FACTS spec and an approved module spec, read strictly and verified, with the hashes and kind the module presents equal to theirs and the manifest held to them, its time governance and capabilities included; every refusal is recorded with its one cause, the same in the answer, the trailer and on status, told to the module with its reaction, counted and shown, never answered as an internal error, and the module's link stops on a stop cause; nothing is admitted before the hub has read what is approved) against every door and every module state in a bound. Use when a change touches forge-hub/src/python/forge_hub/admission.py (decide, read_manifest, named_id, Admissions, SpecSource, AdmissionRefused, KEPT_MODULES, NO_INSTANCE), forge-core/src/python/forge_core/admission.py (CAUSES, REACTIONS, stops), forge-core/src/python/forge_core/agreement.py (presented, Presented, Agreement, Presentation, KIND_FORM, MAX_OFFERED), the governed lists forge-core/contract/lists/admission-refusals.list.json and participant-kinds.list.json, the Register messages of forge-core/contract/proto/forge/v1/adapter_service.proto, the doors in forge_hub/link/hub_ingest.py (Register), forge_hub/link/grpc_server.py (Register) and forge_hub/api/main.py (the hosted mount, backfill, collect, subscriptions, writes, the curation service; the REST register and REST ingest are retired, FB-123), the registry's admissions in forge_hub/api/registry.py (register, admission, admitted_manifest, require_admitted, load), the conformance kit's hub (forge_hub/conformance.py), the module side's presentation (forge_core/link/spoke_client.py SpokeClient.register and reaction_of, grpc_channel.py _call_register, forge_ot/host.py), or the link's stop in forge_core/link/module_link.py; or for 'can a module attach without an approved spec', 'which release did they agree', 'does every door check admission', 'why was this module refused', 'does a refused module stop', 'verify admission'."
---

# Verify admission

## The promise and the harm

**Promise** (`docs/decisions/approved-spec-register.md`, D-18 §8, step 1 of §9 as amended by §12; FB-256; and the agreement at Register: D-15 Q-2, Q-3, Q-13, T-3, T-4; D-17 §12; A-24 C-1, C-4; FB-164 design §6, laws 1, 2 and 5):

1. **L1.** No module is in the registry, and no record of it is accepted, without an admission given in this process. A restored registry grants nothing.
2. **L2.** An admission is given only on an approved FACTS spec and an approved module spec, each found by the module's id, read by the hash form's strict reader and verified, with the manifest held to the FACTS spec: version, type, protocol, tier, record format, schema reference, context fields, every field of the time governance, and only capabilities the spec grants (coerced once).
3. **L3.** Every refusal is recorded with its one cause of `admission-refusals`: told to the module (the answer's `cause` and `reaction`, and the trailer, at gRPC; the body at a REST door), counted by cause, kept by module and instance (the instance id whenever it was in form, `agreement-incomplete` included; at most `KEPT_MODULES` pairs, what is dropped counted), shown on `/v1/info` and `forge adapter admission` by instance, and on a module's health only for its own instance while it is admitted; when the hub holds no release, the detail of a refusal at the agreement's first two steps says so and why; and the module's link reads the answer's reaction once, obeys one of the list's, stops on `stop` and on a reaction it does not know, waiting for an operator, and shows the reaction as told and the one acted on.
4. **L4.** Nothing is admitted before the hub has read what is approved: the specs and the contract releases are read at each decision, and a folder or spec that cannot be read refuses.
5. **Agreement law 1.** A session exists only on a release both sides hold, and it is the highest both hold.
6. **Agreement law 2.** A module is admitted only when the agreement it presents is whole and in form and the spec hashes and kind it presents are its approved specs', and the kind is one the agreed release carries for `forge.v1.RegisterRequest.kind`. Which kinds there are is the release's data: no code names one.
7. **Agreement law 5.** Every Register refused for admission carries exactly one cause of the list, the same in the answer's field, the trailer and on status, and no Register is answered INTERNAL for what it presents.

**Harm if it breaks:** a module whose contract the owner never approved, or one that says it is something else, attaches to a hub and its data enters every figure; a module and its hub read each other's messages by different contract releases; a module writes where its spec grants no write; a clock is held to the class a module chose for itself; a refusal goes unseen while a module retries for ever. The interim MES bridge is refused today because its module spec is not approved (§12).

## Does your change touch it

| File | What the check covers in it |
|---|---|
| `forge-hub/src/python/forge_hub/admission.py` | `decide`: the agreement's three steps (`agreement-incomplete`, `release-not-held`, `manifest-unreadable`) before the manifest is decoded (`read_manifest`), then the twelve steps with the presented hashes and kind held to the specs; `Admission` (the clock class from the spec, the agreement), `SpecSource` (the hub's own specs, or a test's folder; approval judged `approved`; `approved_hashes`), `Admissions` (its `ReleaseSource`; the record of refusals by module and instance, bounded on the pair: `note`, `refusals`, `last_refusal`, `describe`'s `by_instance`), the kind step (`Release.carried`), the suffix when the hub holds no release, `named_id`, `refusal_health` |
| `forge-core/src/python/forge_core/agreement.py` | `presented` (the one reading of what a Register presents; the kind by its form only, `KIND_FORM`; at most `MAX_OFFERED` releases), `AgreementIncomplete` (with the instance id when it was in form), `Agreement`, `Presentation`, `raw_presentation` (the newest `MAX_OFFERED` of the module's releases) and `read_module_specs` (the module's side) |
| `forge-core/src/python/forge_core/admission.py` | `CAUSES`, `REACTIONS`, `stops`: the list's causes in its order and what a module does on each |
| `forge-core/contract/lists/admission-refusals.list.json`, `participant-kinds.list.json` | the causes and reactions, and the kinds; their hashes are the owner's to approve |
| `forge-hub/src/python/forge_hub/link/hub_ingest.py`, `link/grpc_server.py` | gRPC Register through the decision, the manifest handed on undecoded; the answer's `agreed`, `cause`, `reaction`, `held` and the trailer; the gate declared with the spec's class; a refusal answered, counted and on health |
| `forge-hub/src/python/forge_hub/api/main.py` | the hosted mount, backfill, collect, subscriptions, writes and the curation service's admission check; `/v1/info`'s `admission`. The REST register and the REST ingest are retired (FB-123): no REST route admits a module or takes its records |
| `forge-hub/src/python/forge_hub/api/registry.py` | admitted in this process: `register`, `admission`, `admitted_manifest`, `require_admitted`; restored rows grant nothing |
| `forge-hub/src/python/forge_hub/conformance.py` | the kit's source, judged `under-conformance-test`; no hub app is built on it |
| `forge-core/src/python/forge_core/link/module_link.py`, `spoke_client.py`, `grpc_channel.py` | the SDK presents the agreement at every Register; `reaction_of` coerces the answer's reaction once; the link obeys it (the list's own only when the answer carries none), stops on `stop` and on an unknown one (`waits_for_operator`), shows `reaction_told` and `reaction`, and shows the release agreed, cleared at each Register |
| `forge-modules/forge-ot/src/python/forge_ot/host.py` | the hosted module presents its agreement at the mount: its instance (`FORGE_OT_INSTANCE_ID`), its own specs, the hub's releases |
| `forge-hub/src/python/forge_hub/curation/service.py` | `curate_records` asks `admitted` for every module its records name, as source and lineage |
| `forge-hub/src/python/forge_hub/ingest/pipeline.py` | `IngestPipeline.validate` holds a record's source and lineage module to the session's |
| `forge-core/src/python/forge_core/fxts/locations.py` | `find_spec` counts a spec only under its exact file name |
| `forge-hub/src/python/forge_hub/api/registry.py` (`refused`, `get_health`), `admission.py` (`Admissions.health_of`, `is_module_name`, `shown_id`, `shown`) | a refusal touches the registry only for a module it knows and has not admitted; an id that is not a module name names no spec and is kept only in a short ASCII spelling |

**Sync commit:** `dda9d9d6` (2026-12-13, FB-164's first part, PR 247: the agreement at Register is read before the manifest, a contract release is agreed, and the presented hashes and kind are held to the specs; with the fixes of the review of 468c8ba1); before it `936f0c12` (FB-123, PR 246: the REST register and the REST ingest are retired, so two doors are gone); before that `b6c08888`, FB-256, PR 245, where admission at every door was new. See what changed since:

```bash
git log --oneline <sync>..HEAD -- forge-hub/src/python/forge_hub/admission.py forge-core/src/python/forge_core/admission.py forge-core/src/python/forge_core/agreement.py forge-core/contract/lists/admission-refusals.list.json forge-core/contract/lists/participant-kinds.list.json forge-hub/src/python/forge_hub/link/hub_ingest.py forge-hub/src/python/forge_hub/link/grpc_server.py forge-hub/src/python/forge_hub/api/main.py forge-hub/src/python/forge_hub/api/registry.py forge-hub/src/python/forge_hub/conformance.py forge-core/src/python/forge_core/link/module_link.py forge-core/src/python/forge_core/link/spoke_client.py forge-core/src/python/forge_core/link/grpc_channel.py
```

If that prints commits you did not check, read "When the code changes on purpose" before you trust a pass, and move the sync commit only after confirming the check still describes the code.

## Run it

```bash
uv run pytest forge-hub/tests/admission forge-core/tests/core/test_admission_causes.py -q
```

About a minute; nothing beyond the locked dependencies, and no running service (every hub runs in the test process). Every hub and module of the run holds an approved copy of the tree's contract release (`tests/contract_releases.py`), so the run does not wait on the owner's approval of the tree's. The expected result at the sync commit is `105 passed`; with `forge-core/tests/link/test_agreement_on_the_module_side.py`, the module's side, 13 more. The link's stop is held by `verify-module-link`'s check too; whether a release is held, by `verify-contract-release`.

## What it does

It is not a model. Every case runs the real decision and the real doors.

- **The decision's order** (`test_laws.py::test_the_order`): 55 faults (18 of the agreement: nothing presented, no release, a release named outside strict semver or of another major, its hash malformed, one offered twice, the kind absent, out of form or ending in a line feed, the instance absent, not a name or ending in a line feed, each spec hash absent or malformed, a release the hub never holds and a held name under another hash; a manifest that does not decode; every way steps 1 to 8 fail; a presented FACTS hash, module spec hash or kind that is not the approved spec's; a kind in form the agreed release does not carry; the spec naming another module, no time governance, each held field and each time-governance field differing, and four capability cases including `"false"` and `"maybe"`), none, each alone and every pair: 1,541 cases, on the hub's source and the kit's, against an oracle that shares no code with the decision. The first step that fails names the cause, and within `agreement-incomplete` the first field in the agreement's order. Every admission is checked for agreement law 2 (the presented hashes and kind are the specs') and law 1 (the release agreed is the highest both hold).
- **Every door** (`test_every_door`): 57 module states (the faults a module's SDK can send, admitted, and the specs awaiting review) by 25 runs of the doors (gRPC Register and the hosted mount on a fresh and a restored registry; the kit; backfill, collect, subscriptions, writes and the curation service, each with and without a prior gRPC Register on the hub app's own link server, fresh and restored): 1,425 cases, each checked for L1, L2 and L3, every door presenting the state's agreement (the gRPC link and the kit by the SDK, the mount by what the hosted module presents). The REST register and the REST ingest are retired (FB-123) and have no runs.
- **Agreement law 1** (`test_law_1_the_agreed_release`): every held set (each subset of three approved releases) by every offered set (each subset of those three, one release never held and a held name under another hash): 256 Registers, each on a fresh hub; a session exists exactly when the oracle agrees one, on the release it agrees, and the answer names it and the releases the hub holds.
- **Agreement law 5** (`test_law_5_every_refusal_names_one_cause`): every state, and three manifests that do not decode (`fail_closed` false, an upper-case time source, no manifest), sent by a raw sender to the hub app's own gRPC Register, and every state handed to the hub's Register in process: no answer is an error status; each refusal's cause is the oracle's, the same in the answer's field, the trailer and the hub's record, with the list's reaction, on the module's health, and the answer names the releases the hub holds.
- **A new kind is data** (`test_law_2_a_new_kind_is_admitted_by_a_release_that_carries_it_and_no_code`): a module of the kind `robot-cell`, its module spec stating it, is refused `kind-differs` by a hub whose release does not carry it, and admitted, with no code changed, on a derived release whose `participant-kinds` gains it.
- **When the hub holds no release** (`test_when_the_hub_holds_no_release_every_door_says_why`): an empty folder and one whose release awaits the owner, at the decision (step A and step B), the gRPC Register, the hosted mount and the kit's hub: the detail says the hub holds none, and why.
- **The instance kept** (`test_agreement_incomplete_keeps_an_instance_id_in_form`, `test_the_hosted_modules_own_specs_unreadable_keeps_its_instance`): `agreement-incomplete` with the instance in form is kept under it; out of form (upper case and a space, a line feed, empty), under none.
- **The bounds** (`test_the_bounds`): every cause but `not-admitted` is reached by a fault, every door by a run, every field of the agreement by a fault that leaves it out and one that spells it wrong; the one fault the SDK cannot send is law 5's.
- **L4 and the record** (`test_decision.py`): a missing folder, an unreadable folder and an unreadable spec each refuse; the record of refusals keeps at most `KEPT_MODULES` modules and counts what it dropped.
- **One list** (`forge-core/tests/core/test_admission_causes.py`): the causes and reactions equal the governed list in its order; `forge-core/tests/core/test_participant_kinds.py` holds `participant-kinds` equal to the module spec schema's kinds.
- **The module's side** (`forge-core/tests/link/test_agreement_on_the_module_side.py`): each told reaction through the real `SpokeClient` and `ModuleLink`: `stop` and `register` obeyed, none told the link's table, `STOP`, `stop `, `retry`, a number and a megabyte stop and say so, shown as told and cut short; after a refusal and after a Register that never reached the hub the client holds no agreement; a module offers the newest `MAX_OFFERED` of 1, 65, 1,024, 1,025 and 2,000 synthetic releases, and a hub reads 1,024 and refuses 1,025.
- **What a caller cannot do** (`test_refusal_record.py`, and the adversaries' findings of 2026-12-10 made tests): ids that are not module names (upper case, look-alikes, a lone surrogate, 4 MB) refused before anything is kept, at the decision and at the curation service; invented ids at a REST door that asks for an admission and at gRPC Register growing nothing but the bounded record; a stranger's refusal at gRPC Register changing nothing of an admitted module; strangers under a linked module's id, one under another instance and one with none in form, counted on none of its health and kept in the record by instance; 3,000 refusals with invented module and instance ids keeping exactly `KEPT_MODULES` pairs and counting the rest (the 3,000-Register probe over the real gRPC door kept 1,000 pairs, 2,000 not kept, the heap 1.5 MB larger, `/v1/info` 755 KB); `/curation/curate` and every ingesting door refusing a record whose source or lineage module is not admitted.

## Reading a failure

- `test_the_order` prints a case: the faults set and the cause the decision gave against the oracle's. The first failing step in the definition's order is right; fix the decision, never the oracle.
- `test_every_door` prints a door and a state: a module in the registry or a record taken without an admission is L1; an admission on a spec not approved, a field not held, or a presented hash or kind not the spec's is L2; a refusal not told, not counted, not shown, or a link that kept trying on a `stop` cause is L3.
- `test_law_1_the_agreed_release` prints a held set and an offered set: the answer's cause and release, or the session's, differ from the oracle's.
- `test_law_5_every_refusal_names_one_cause` prints a door and a state: `answered INTERNAL` is a Register the hub could not decide on; otherwise the field, the trailer and the record name different causes.
- `the causes are not the list`: the code's tuple and the governed list differ. A cause changes only by a new list hash the owner approves.

A finding is reported with its counterexample and written to `BACKLOG.md`. The check is never weakened to pass.

## When the code changes on purpose

1. A new door is added to `Door`, goes through `decide` (presenting the agreement) or `require_admitted`, and gets runs in `DOOR_RUNS`; `test_the_bounds` fails until it does.
2. A new cause is a new entry of `admission-refusals` (a new hash for the owner) with its reaction, a step of `decide` in its order, and a fault in `FAULTS`.
3. Move the sync commit after the check passes on the changed code.

## What it does not cover

- **Signed approvals**: approval is the spec's integrity fields until FB-486.
- **Which instance may replace which**: one session per module id stays as signed; a replace by the same mutual-TLS peer does not look at the instance id (FB-459).
- **Optional features and limits** on the wire (Q-3's other half): not carried until something stands behind them.
- **A coded value outside the agreed release** where it enters (FB-428).
- **The proto's own additions at run time**: a hub holds a release to the bytes CI compiled (`verify-contract-release`).
- **A spec that changes while the module runs**: an admission stands until the module registers again (FB-494, D-18 step 4).
- **A refusal across a hub's restart**: the record is in memory (A-25 HS-6); a module waiting for an operator is unseen on the restarted hub (FB-495).
- **A stranger's valid Register as a clock probe** of an admitted module (FB-496).
