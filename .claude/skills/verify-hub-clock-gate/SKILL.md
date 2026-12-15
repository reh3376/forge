---
name: verify-hub-clock-gate
description: "Check a change to the hub's gate on each module's clock (three consecutive bad probes in, three consecutive good ones out; each Register, Health and Ingest a probe, at most one a second, a measurement already judged not a probe, a Register without one not counted; Register and Ingest refused while refused, Health answered) and to how its judgement outlives the hub's process (each change of state in effect at once and kept in the record store's database, or shown as not kept and written when the store answers; what is kept read at a start before anything is judged by it, a kept refusal standing until three good probes counted by the new process, the stricter winning for a gate made before the read; no record of any module taken before the read, and none while the module is refused; no Register, Health or probe waiting on the store, a batch waiting for the read alone; a change made outside a module's request told to the registry) against every sequence of probes, records, restarts and store outages in a bound, on the real gates, pipeline and servicer behind the real Ingest door. Use when a change touches forge-core/src/python/forge_core/clock.py (ClockGate, observe, hold_to, ClockJudgement, ClockState, CLOCK_STATES, JudgementStoreError, ClockJudgementStore, MemoryClockJudgements, SpokeClockGates: declare, probe, _judged, read, keep, settle, _read_once, _keep, _tell, _take_up, _answering, on_change, close, unread, describe_gate, describe_judgements), forge-hub/src/python/forge_hub/storage/clock_judgements.py, the record stores' clock_judgements, another_connection and the account's listeners in forge_hub/storage/record_store.py, migration 015, IngestPipeline.judgements_read, ingest or persist, the servicer's _probe, _standing_changed, register, health, begin_ingest, receive_record, _flush_one or flush_all in forge_hub/link/hub_ingest.py, collect_into_pipeline or backfill_into_pipeline in forge_hub/link/spoke_pull.py, the start, stop, health component, status and the module health route of the judgements in forge_hub/api/main.py, or forge adapter status; or for 'does a refusal survive a restart', 'can a module's records be stored before its clock is judged', 'why is this module still refused after the hub restarted', 'verify the clock gate'."
---

# Verify the hub's gate on each module's clock

## The promise and the harm

**Promise** (one-clock record P-5, `docs/decisions/one-clock-ot-source-time.md`, and its step 7's hub half, FB-093; A-25 HS-6, row 16 and HS-L6 of `docs/decisions/a-hub-that-does-not-stop.md`; FB-460):

The gate's rule. Three consecutive probes with no measurement enter `CLOCK_UNREADABLE`; three consecutive probes outside the class the module declared enter `CLOCK_OUT_OF_TOLERANCE`; three consecutive good probes clear either. Each Register, Health and Ingest of the module is a probe; at most one is counted a second; a measurement already judged is not a probe; a Register that carries none is not counted. While refused, the module's Register and Ingest are refused with the cause, and its Health is answered.

The laws of its judgement across the hub's process:

1. **Law 1.** A module's standing with the hub's clock (refused or not, and under which state) that the hub shows as kept is the same after a restart as before it. Once a new process has read what is kept, a module's standing is the kept one, or the stricter where the process judged the module itself before the read.
2. **Law 2.** A refusal ends only by three consecutive good probes counted by one process: never by a restart, a Register, a new session or a goodbye.
3. **Law 3.** No record of a module is taken before its kept judgement has been read, and none while its gate is refused. A batch refused for the read is refused as one the store cannot take (`STORAGE_UNAVAILABLE`, the module keeps it), with a message that says the hub has not read its kept clock judgements.
4. **Law 4.** Every change of a gate's state is kept, or is shown as not kept (the module's `clock_gate.kept`: False while its last change is not written, None while nothing is known before the read; the hub's `clock_judgements.not_kept`, the `clock-judgements` health component); and a judgement not kept is written once the store answers. A change made outside a module's own request (a kept refusal read late, a write that lands or fails) is told to the registry at once, so the module's health route and `forge adapter status` show it with no request of the module.
5. **Law 5.** No Register, Health or probe of an Ingest waits on the hub's store, and a batch waits for the read alone. A change of a gate's state is in effect at once and is written in the background: one keeping task, one statement per round, each gate's judgement as it stands when the statement is sent; a batch waits for one shared, bounded read, never for a write. The owner's decision: the link does not depend on the database (found by the gate-2 review: with a store answering in 5.5 s a Health took 11.0 s and a batch 16.5 s, against the module's deadline of 10 s, and the module's link called its hub unreachable).

A module refused by what the hub read, that has not called this process yet, is named on `/v1/info` and the `clock-judgements` component, and its health route answers for it from its gate.

**Harm if it breaks:** a hub that starts again (or a standby that takes over) stores records from a clock it had refused. Measured on 2026-12-06 before FB-460: forge-ot, refused for a clock 12 ms off in a class that allows 10, was admitted by a second hub over the same store, which stored 35 records from that clock before its own probes refused it again; and a module refused for a clock that cannot be read was admitted at its first Register with no good probe at all. Records stored with a time the hub does not trust are sequenced wrongly against every other record of the plant, and nothing marks them.

## Does your change touch it

| File | What the check covers in it |
|---|---|
| `forge-core/src/python/forge_core/clock.py` | `ClockGate` (`observe`, `_enter`, `hold_to`); `ClockJudgement`, `ClockState`, `CLOCK_STATES`; `JudgementStoreError`, `ClockJudgementStore`, `MemoryClockJudgements`; `SpokeClockGates` (`declare`, `probe` (a change ends `restored`), `_judged`, `read` (one shared read), `keep` (the background keeping), `settle` (the start, the stop, tests), `_read_once`, `_keep` (one statement per round, the judgements as they stand when it is sent), `_tell` and `on_change`, `_take_up`, `_answering`, `close`, `unread`, `unkept`, `not_kept`, `settling`, `describe_gate` (`kept` True, False or None; `judgements_read`), `describe_judgements` (`refused`)) |
| `forge-hub/src/python/forge_hub/storage/clock_judgements.py` | `to_row`, `from_row` (one description of a judgement in a row, both ways), `_UPSERT` (a judgement kept already changes no row), `DatabaseClockJudgements` (a round in one transaction within one bounded call of the record store's; a table not there named as migration 015), `MemoryStoreClockJudgements` |
| `forge-hub/src/python/forge_hub/storage/record_store.py` | `_Account.listeners` and `reached` (the store answering again is told), `clock_judgements` on both stores, `MemoryRecordStore.another_connection` and `judgement_rows` |
| `forge-hub/src/python/forge_hub/storage/migrations/versions/015_clock_judgements.py` | the table, its key and its checks |
| `forge-hub/src/python/forge_hub/ingest/pipeline.py` | `judgements_read` (every path a record reaches the pipeline by waits on the read, and on nothing else), `ingest`, `persist` (the curated records: the curation door) |
| `forge-hub/src/python/forge_hub/link/hub_ingest.py` | `_probe` (synchronous: it starts the keeping and awaits nothing of the store), `_standing_changed` (the gates' `on_change`: the module's health announced), `register`, `health`, `begin_ingest`, `receive_record`, `_flush_one` (the read and the refusal before a batch is taken), `flush_all` |
| `forge-hub/src/python/forge_hub/link/spoke_pull.py` | `collect_into_pipeline`, `backfill_into_pipeline` (a one-time pull asks whether the judgements are read before it asks the module, which then keeps its queue) |
| `forge-hub/src/python/forge_hub/api/main.py` | the gates bound to the record store's database in `create_app`, the read at the lifespan's start before the link serves, `close` at its stop, the `clock-judgements` health component (no I/O; it names refused modules), `clock_judgements` on `/v1/info`, `_clock_refused_health` (the health route of a refused module the registry does not know) |
| `forge-hub/src/python/forge_hub/cli/main.py` | `adapter status`: the judgement's line (where it came from, whether it is kept; before the read, that no record of the module is taken) |

**Sync commit:** `3a948769` (2026-12-15, FB-460, PR 252, with the fixes of its gate-2 review: no request waits on the store, law 5; a change made outside a module's request is told; a kept refusal is seen before its module registers; `kept` says only what is true; `restored` ends at a change; the curation door waits on the read). Before it `2be615a8` (2026-12-14, FB-460: the judgement is kept in `forge_ts.clock_judgements` and read at a start; the gate's rule is unchanged, and this was its first proof skill). See what changed since:

```bash
git log --oneline <sync>..HEAD -- forge-core/src/python/forge_core/clock.py forge-hub/src/python/forge_hub/storage/clock_judgements.py forge-hub/src/python/forge_hub/storage/record_store.py forge-hub/src/python/forge_hub/ingest/pipeline.py forge-hub/src/python/forge_hub/link/hub_ingest.py forge-hub/src/python/forge_hub/link/spoke_pull.py forge-hub/src/python/forge_hub/api/main.py forge-hub/src/python/forge_hub/cli/main.py
```

If that prints commits you did not check, read "When the code changes on purpose" before you trust a pass, and move the sync commit only after confirming the check still describes the code.

## Run it

```bash
uv run pytest forge-hub/tests/link/test_clock_judgement_laws.py forge-hub/tests/link/test_clock_gate_never_waits.py forge-hub/tests/link/test_clock_refusal_across_a_restart.py forge-hub/tests/api/test_curation_waits_on_the_read.py forge-core/tests/core/test_clock_gate.py forge-core/tests/core/test_clock_judgements_kept.py forge-hub/tests/storage/test_clock_judgements.py forge-hub/tests/storage/test_clock_judgements_database.py "forge-hub/tests/link/test_hub_ingest.py::TestSpokeClockGate" "forge-hub/tests/link/test_spoke_pull.py::test_a_pull_asks_a_module_nothing_before_the_clock_judgements_are_read" -q -rs
```

About fifty seconds; nothing beyond the locked dependencies and no running service (the hub app runs in the test process on a link server of its own, on a free port; it never asks `/v1/health`, which would probe the infrastructure on the machine). The expected result at the sync commit is `88 passed, 4 skipped`: the four against a real database say why they did not run.

Deeper, once, when the gate's rule or the keeping changes (about two minutes each):

```bash
FORGE_CLOCK_LAWS_DEPTH=5 uv run pytest forge-hub/tests/link/test_clock_judgement_laws.py -q
FORGE_CLOCK_LAWS_THRESHOLD=3 FORGE_CLOCK_LAWS_DEPTH=5 uv run pytest forge-hub/tests/link/test_clock_judgement_laws.py -q -k every
```

**Against a real database**, for a change to the table, its statements or a driver version: start this repository's TimescaleDB alone on a free port as `.claude/skills/verify-hub-record-store` says (it exports `TIMESCALE_HOST`, `TIMESCALE_PORT` and `FORGE_TEST_TIMESCALE_DSN` and runs the migrations to the head, 015), then:

```bash
uv run pytest forge-hub/tests/storage/test_clock_judgements_database.py -q
```

It writes a judgement and reads it back, writes it twice and finds the row unchanged, writes a round of two modules in one statement, finds the table refusing a state outside the set and an empty field, reads a row the hub cannot read inside a transaction it takes back, and takes migration 015 back and up again.

## What it does

It is not a model. Every sequence runs the real `SpokeClockGates`, `IngestPipeline` and `HubIngestServicer`, the Ingest answered by the real gRPC door (`ForgeAdapterServiceServicer`), over a `MemoryRecordStore` that keeps records and judgement rows as the database does. Each hub process reaches it by a connection of its own (`another_connection`) and starts as the hub app's lifespan does.

- **Every sequence** (`test_clock_judgement_laws.py::test_every_sequence_keeps_the_laws`): thirteen steps (a Register, a Health or an Ingest with a good, an out-of-tolerance or no measurement, each over the one-second spacing; a record offered with the measurement already judged; a bad Health inside the second; a goodbye; a restart as a crash ends a process; the store not answering; the store answering again, found by the hub's health check), from eight starts (nothing kept, a kept refusal of either state, or a row the hub cannot read; the store answering or not at the first start), every sequence of four: 30,410. The gate's threshold is 2 in the bound (the least at which "consecutive" and "counted by one process" can fail; the gate's code is the same at any threshold). The keeping runs in the background; after every step the harness waits for the keeping the hub itself started, and never starts it for the hub. After every step the hub is compared with an oracle that states the rule and the laws from the steps alone and shares no code with the gates: the module's state, each answer, the records stored, whether the hub has read, the row the store holds, and what is shown as kept.
- **The bound** (`test_the_bound`): the counts at depths 2 and 3; the twenty cases of the laws are all reached (a kept refusal read at a start; a refusal not kept when its process ended; a start with the store not answering, and over a row not in form; a kept refusal applied to a gate made while not read, and read while the process had refused too; a change not kept, written when the store answers; a refusal cleared; each refusal entered, and one changed into the other; a Register refused with a good, a bad and no measurement; a record taken, refused for each state, refused for the read and for the store; a goodbye while refused); and the oracle states the rule at the hub's own threshold of three.
- **Able to fail** (`test_a_hub_that_breaks_a_law_is_caught`): six hubs that each break a law are caught within depth 4: gates that do not take up what they read (law 1); a goodbye that takes the module's gate (law 2); a pipeline that takes a batch before the read (law 3); gates that mark a change kept and never write it, gates deaf to the store answering again, and gates that never start the keeping (law 4).
- **Law 5, on the real servicer and the real hub app** (`test_clock_gate_never_waits.py`), with a store whose read and write each wait on an event the test holds: Register, Health and an Ingest's probe return while the read hangs, for a module with a change not kept and the judgements not read; a batch is taken while a write hangs; a batch waits while the read hangs and is answered when it is let go; three modules refused at once are answered while their writes hang; the real module link, with a deadline of one second a call, stays linked while the store hangs for good; the stop with three pending changes is one write; a refused module's Ingest is refused at once. Each asserts what returned while what was held, never a wall-clock size.
- **By example, on the real hub app and the real link** (`test_clock_refusal_across_a_restart.py`): the measurement of 2026-12-06 again: a module 12 ms off in it-lan is refused by a first hub app, stays refused at its first Register on a second app over the same store with the same cause and since, has nothing stored, and is admitted only after three good probes; the same for a module whose requests carry no measurement; a hub whose store does not answer at its start admits the module's Register and refuses its batches `STORAGE_UNAVAILABLE` naming the read, and takes them once the store's health check finds it answering; a kept refusal read late, by the batch that asked the store first, refuses a module in session as one refused mid-session is, and three good probes readmit it. With `-s` each prints its account.
- **What an operator sees, with no request of the module** (`test_clock_refusal_across_a_restart.py`, the last four tests): before the read, `kept` is None and `forge adapter status` says no record of the module is taken until the read; a kept refusal read late is on the module's health route and the CLI at once; a write that lands shows `kept` true there at once; a module refused by what the hub read at its start, never seen by this process, is named on `/v1/info` and the component and answered on its health route (DEGRADED from its gate), while `/v1/adapters` stays the registry's; after three good probes `restored` is false and the CLI says nothing of the store.
- **The curation door** (`test_curation_waits_on_the_read.py`): `IngestPipeline.persist` and `POST /curation/curate` store nothing before the read (503 `STORAGE_UNAVAILABLE` naming it), and curate once the row is put right.
- **A one-time pull** (`test_spoke_pull.py::test_a_pull_asks_a_module_nothing_before_the_clock_judgements_are_read`): a hub that has not read its judgements asks a module for nothing in a collect or a backfill, so the module keeps what it queued; once the store answers, the next pull reads them and takes the records.
- **The parts** (`test_clock_judgements_kept.py`, `test_clock_judgements.py`, `test_clock_gate.py`, `TestSpokeClockGate`): the type and its coercion, `hold_to` (the stricter wins; the good count begins again), keeping in effect at once and written in the background, one statement per round with each judgement as it stands when sent, a batch waiting on one shared read and never on a write, `kept` None before the read, `restored` ending at a change, what changed told, nothing written before the read, a failed write said once per cause, the stop's last write, the row description both ways, a row not in form refused by its module and cause, memory answering and telling as the database does, the statement that changes no row for a judgement kept already; and the gate's rule as it was.

## Reading a failure

A failure of the exhaustive test reads `from <start>, after [steps]: law N: what differed`, for example (gates that do not take up what they read, the first counterexample):

```
from nothing kept, the store answering, after [reg+, reg-, reg-, restart]: law 1: the module is trusted; the rule says CLOCK_OUT_OF_TOLERANCE
```

A Register with a good measurement, two with a bad one (threshold 2: refused, and kept, since the store answered), then the hub's process ended and a new one started over the same store: the module is trusted again. The refusal was kept and not taken up at the start: that is the measured fault of 2026-12-06. The oracle is right when it follows the promise above; fix the hub, never the oracle.

- `law 2: the module is trusted; the rule says ...` after a Register, a goodbye or a probe: a refusal ended by something other than good probes counted by this process.
- `law 3: the in+ was answered ('taken', None)` or `('unavailable', 'store')` where the rule says `('unavailable', 'not read')`: a batch went past the read.
- `law 4: the store holds None; the rule says ...` or `shown as kept, and the store holds ...`: a change was not written, or was shown as kept when it was not.
- `law 4: the hub has read what is kept: False` after `up`: the store answering again was not heard; `law 4: the store answers, and the gate's last change is still not kept` after any step: the hub did not start the keeping.
- Law 5 (`test_clock_gate_never_waits.py`) fails as a `TimeoutError` inside `asyncio.wait_for(..., AT_ONCE)` on the call that waited, for example `test_register_health_and_an_ingests_probe_return_while_the_read_hangs` at its first `hub.health(sid, -0.25)` with the read held: a probe awaited the keeping (the fault the gate-2 review measured as 11.0 s), or, for a batch, `assert not batch.done()` holding while the read is let go: the batch waited on a write. The module link's test reads `('unreachable', 1)` where it expects `('linked', 0)`: the link's call outlived its one-second deadline.
- `test_the_bound` fails on a count: the steps or the rule changed. Update `SEQUENCES` only after confirming the change was meant.

A finding is reported with its counterexample and written to `BACKLOG.md`. The check is never weakened to pass.

## When the code changes on purpose

1. Change the promise first: the oracle in `test_clock_judgement_laws.py` (`Oracle`, `Process`), from the signed clause, independent of the gates.
2. A new way a module is probed or a record is taken (a new door) is a new step, and the cases in `test_the_bound` say what it must reach; run depth 5 once, and threshold 3 at depth 5.
3. A new field of the judgement is a new column: migration, `COLUMNS`, `to_row`, `from_row`, `ClockJudgement`, and the real database's tests.
4. A tolerance class renamed or removed (an amendment of the one-clock record's P-8) migrates the rows of `forge_ts.clock_judgements` in the same change: a row that names a class the hub does not know stops the read, and the hub then takes no record of any module (FB-516).
5. Move the sync commit after the check passes on the changed code.

## What it does not cover

- **The pair of replicas** (A-25 HS-9): there is no standby yet; a takeover would read the judgements as a restart does, and the two replicas' clocks differ by up to the pair's limit, which is counted inside every class's tolerance (FB-461).
- **A stranger's valid Register as a probe of a module's clock** (FB-496).
- **Admission refusals across a restart** (FB-495): the admission record stays in the hub's memory.
- **The counters across a restart**: not kept. A new process counts every probe afresh; a kept refusal needs three good probes in it, and bad probes counted before a restart do not carry over.
- **The pulls, the subscriptions and the curation route while a module is refused** (FB-515): they wait on the read like every path, and a one-time pull asks nothing of the module before it, but the gate's refusal is asked at the gRPC doors only, so law 3's second half holds at the link and not at a pull.
- **A kept refusal read late by a batch's own read**: the exhaustive bound reads at a start or when the store's health check finds it answering; the read made by a batch's flush is held by example (`test_a_kept_refusal_read_late_refuses_a_module_in_session`).
- **The real database's statements**: the memory store keeps the same promises; the SQL is held by `test_clock_judgements_database.py` against a real TimescaleDB only.
- **The moment between a change and its write**: a change is written in the background, a few milliseconds after the request that made it is answered when the store answers; a crash in that moment loses it, as a change made while the store does not answer is lost, and it is shown as not kept until it is written (law 1 is stated for what the hub shows as kept).
- **The adapters' list** (`/v1/adapters`, `forge adapter list`): the registry's; a module refused by what the hub read that never registered in this process is not in it (FB-495).
