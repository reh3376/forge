# One observation, stored once — design record (FB-419)

**Status:** approved by reh3376 on 2026-12-04 (FB-419). Designed at gate 1 on the owner's answer `+design`; the owner confirmed the problem as restated (§1), was shown the design, its limits and the choices of §10, and signed: "Signed, build it"; the status line was set on that word. What is tagged [PROPOSED] below is Claude's design, approved with the record.
**Participants:** reh3376 (owner, decides and signs), Claude (researches, proposes)

Every statement is tagged **[OWNER]** (the owner's words or decision), **[FACT]** (what the code or a signed record shows, read or run on 2026-12-04 at `9cf256f0`), or **[PROPOSED]** (Claude's choice of a design mechanic, for the owner to read before signing). A measurement says what it was run on.

---

## 1. What the owner asked for

**[OWNER]** The line's row (`docs/ROADMAP.md` §4, A-24): "One observation, stored once: a value read again after a restart is recognised as the one already stored."

**[OWNER]** The problem restated, confirmed on 2026-12-04 ("Yes, that's it"):

- The stored history of a signal is what the machine did, not how often Forge looked at it. A restart of the hub, of forge-ot, or a dropped connection is an event of Forge, not of the plant, and must leave nothing in the plant's record that looks like the machine doing something.
- Solved means: one observation is one record after any number of restarts; the copy stored first stands, with its marks; the hub answers the repeat as "held already"; it costs nothing in normal running.
- It comes before the first figure because OEE counts things: parts made, entries into a state, time in a state.

## 2. What exists today

- **[FACT]** Every start of forge-ot begins with an empty tag registry (`forge_ot/host.py`), and the registry reports a tag whenever its value or quality differs from what it holds (`forge_ot/tag_engine/registry.py`, `update_value`). So the first delivery of every subscribed tag, the value as it stands, counts as a change and becomes a record. Nothing marks it as a first delivery.
- **[FACT]** That record carries the controller's original stamp, a new random record id (`ContextualRecord.record_id`, `uuid4`) and a time judged again by the new session. The store's key is the id with the time (`forge_hub/storage/record_store.py`), so it is a second row.
- **[FACT]** Measured on the real wire (the simulated machine, forge-ot, the link, the hub; three starts of the hub over one kept store): 18 records for 6 observations. The copies' judged times differ by 0.03 to 0.38 ms.
- **[FACT]** Inside one process a reconnect or a resubscribe makes no copy: the registry keeps its values, and a value that comes again unchanged is not reported. One exception: a value that is not a number. The registry compares with `!=`, and not-a-number never equals itself, so it is reported, and stored, at every resubscribe (run: 3 records for one observation).
- **[FACT]** A record sent again by the module's link is the same record, with its id and its time, and the store's key holds it once. That is what the transport contract's stable id is about: "A module resends anything it is not sure the hub took. Every record carries a stable record id from its module and the hub keeps each id once" (Q-4, T-5; M-12). No signed clause covers a value read again by a new session.
- **[FACT]** The hub keeps a state for each session a module opens when it registers (`forge_hub/link/hub_ingest.py`, `SessionIngestState`), made at Register and replaced when the module registers again. forge-ot's link registers anew at every start. A second instance of one module is refused (T-4).

## 3. The design [PROPOSED]

Two parts. Neither changes the proto, a schema, a governed list or the table.

**Part 1, in the hub: the first record of a signal in a session is compared with the table.**

For each session, the hub remembers which record was the first of each tag in that session, and which of those it has answered "held already". A record from a module is held already when either holds:

1. it is the session's first record of its tag, and the last record the table holds for that tag says the same thing; or
2. it is a record the session has already been answered "held already" for (the same record, sent again).

Every other record is written exactly as today, with no comparison.

- **"Says the same thing"** is four things: the source clock, the stamp (as the source sent it; Forge's own read time when the source sent none), the value (its kind and its text, exactly) and the quality.
- **"The last record"** is by arrival: the hub's receipt time, then the module's own send time, among the tag's records whose time is within two hours of the incoming record's. When the two newest arrived at the same moment and say different things, nothing is concluded and the record is stored.
- **When the hub cannot be sure, it stores.** A second copy is tolerable and is marked; a loss is not.
- **Why the first record of a session.** A module that starts reports every tag once, as it stands, whether or not it changed. That is the one place a value is read again. Later in the session the registry reports a tag only when it changed, so nothing later is compared.
- **Why by the record's id.** A stream that is written in part and sent again, or whose answer was lost, brings the same records back. The same record is the same first record, and the answer it was given does not change within the session.
- **A session's batches are taken one at a time, in the order they arrived.** Today a module's stop can flush a second batch while the first is still being written; a rule that rests on the order of a session's records needs that order kept.
- **Only what the store can hold is compared.** A record no row can hold goes on to the store, which refuses it by name as today.
- **Records with no session are never compared:** the REST ingest, a pull, and the records the hub derives itself (curation).
- **The account.** A record held this way is counted as held already by the store's own account and in its answer, so the pipeline's outcome, the hub's answer to the module and the line check's account close as they do today. The store's status also says how many of the records held already were values read again.

Where it sits: the session's two small facts in the hub's session state; `HubIngestServicer._flush` hands them to `IngestPipeline.ingest`; the pipeline hands the store the records to look at; the store reads the table and answers (`take`, on the database store and the memory store alike). Nothing is remembered about the table: it is asked once for each tag in each session.

**Part 2, in forge-ot: a value that is not a number, followed by a value that is not a number, is not a change.** The registry's comparison treats the two as equal, so a reconnect does not report it again.

## 4. Shapes that were tried and dropped

Each was prototyped in a scratch folder and dropped on a run, not on an argument.

| Shape | Dropped because |
|---|---|
| An id derived from the observation, with the store keeping each id once (the brief at gate 1) | Two true events can share a tag, a stamp and a value: a controller that stamps to the second and goes A, B, A inside one tick, or a clock set back. A derived id merges them. Alone it also makes things worse: the copy is a second row under the same id |
| The insert itself refusing an id the table holds within a window | About 38 times slower at three years of data (660 to 714 ms a batch of 600 against 18 ms), because every row probes every chunk |
| A record marked `before-readings` is held when the table holds an equal record within a day | A value read again can carry five other reasons (`after-arrival`, `module-stopped`, `clock-unreadable`, `room-full`, `repeated`) and was stored again. "Any equal record nearby" lost the return to GOOD of a signal that went GOOD, BAD, GOOD under one device stamp. One window for a whole batch made a record's answer depend on what else was in the batch |
| Every record compared with what its tag said last, the store remembering each tag's last word | The memory went stale or wrong: a statement that never reached the store (forge-ot refuses a Bad value with no source stamp) left it one step behind and the return was lost; a cancelled write left it stale; two records with one receipt time and no send time made "last" a coin toss (about half of 400 runs). The comparison ran before the store's own refusals and failed a whole batch for one record whose time no row can hold |
| The same, in the hub's ingest instead of the store | The store's own account no longer saw the repeats, so the line's check reported records taken and not stored |
| The module remembers what it sent, or asks the hub at start | Its memory is lost with the process; asking is a call the contract does not have |

## 5. What it costs (measured)

On a real TimescaleDB, 666,000 records for 6,000 tags over three years, with the link's batches of 100:

| | The design | As shipped |
|---|---|---|
| Normal running, a batch of 100 changes | 5.48 ms | 5.48 ms |
| A hub start, every tag's standing value read again | 22.9 ms a batch (slowest 25.6 ms), 1.38 s for all 6,000; stored 0, held 6,000 | all 6,000 stored again |
| A hub start, every tag changed while Forge was down | 23.6 ms a batch; all 6,000 stored | the same result |

- Normal running adds a look-up in the session's small table for each record and no database work.
- A start costs about 0.23 ms a tag, once for each session. The read is bounded to four hours of each tag's records, so it does not grow with the table's age. A tag that changes every second costs 1.9 ms with one hour each side (measured), and reads twice those records with two.
- At a hundred times the sample site's size and more (60,000 tags): about 14 s of database work at a start, spread over 600 batches of about 23 ms each, against an answer limit of 6 s a batch.
- Memory: for each session, one record id for each tag it has sent, dropped when the session is replaced.

## 6. The cases

| Case | What it changed |
|---|---|
| Scale | The read is one statement for a batch with each tag's look-up bounded around its own record's time. One range for the batch cost 1 s for 600 old values and grew with the table |
| Change while in use | Nothing to configure. A tag moved to another connection is another source clock, so its standing value is stored once more: another clock said it |
| A hub cut off from its database at a start | The read fails as the store is unavailable; the batch is not taken and comes again; the same records are the same first records |
| No person acting | Nothing waits for one |
| Failure and recovery | A stream stored in part and sent again: the held answers stand and the rest is held by its key (run). An answer that was lost: the same (run). forge-ot stopping while a batch is written: a session's batches are taken one at a time |
| Renaming and migration | No stored shape changes. A renamed tag is a new tag to the store: stored once, then held (run). Second copies a database already holds stay; a later start is held against the newest of them (run) |
| Before it is complete | Both stores change together; there is no switch. Other modules have no clock judgement today and are compared the same way: the first record of a tag in a session |
| The wrong thing made impossible | A record is held only for the two reasons of §3. Everything else takes today's path unchanged |
| What it pins | A session's first record of a tag. It is the hub's own notion, not a field a module sets, so it can be replaced by a field later without a stored format changing |
| How it is known to hold | §7 |

## 7. The laws, and how each is proved [PROPOSED]

| Law | Statement | Proof |
|---|---|---|
| K-1 | A record is answered held already only when it is the first record of its tag in its session and the table's last record for that tag says the same four things, or it is such a record sent again. Every other record is written exactly as today | Every sequence, in a bound, of value changes, returns to an earlier value, quality changes, module starts, hub starts, a batch sent again and a store that goes away and comes back, on the real adapter, registry, judge, servicer and pipeline: the store's records for a tag, in the order they arrived, are what the controller said and Forge saw, each once |
| K-2 | A standing value read again at a start is held already, whatever reason it carries, while its time is within two hours of the copy it repeats | The same check; and on the real wire, three starts over one kept store hold one record for each observation |
| K-3 | The same record sent again in a session gets the answer it got | The same check, with a stream cut before its answer, stored in part, and answered with the answer lost |
| K-4 | Every record offered is counted once as stored, held already or refused; the module is told; curation is handed only what is newly stored | The existing exhaustive check of the pipeline and the store, with the rule in place; the line check's account on the real wire |
| K-5 | Both stores give the same answer | Each case run on a real TimescaleDB and on the memory store, for every kind of value the store keeps |

They become part of the proof skill `verify-hub-record-store` (its second promise, "each record once", gains "and a value read again at a start is held already"). The line's check gains the cheap signal that would have shown the fault at once: after a restart, no signal's history says the same thing twice in a row.

## 8. What the adversaries found

Three rounds, three adversaries each (the plant side, the hub side, the claims and the signed records). Every finding was rerun before it counted.

- **Round one** broke the `before-readings` shape (§4, third row): five findings on the plant side, the batch-wide window on the hub side, and 22 true values lost of 2,000 after a clock was set back while Forge was down.
- **Round two** broke the remembered-last-word shape (§4, fourth row): the refused Bad value, the cancelled write, the tie on receipt time, and the batch failed by one record's time.
- **Round three**, against this design:
  - a tag was marked as sent when a piece of a stream was written, so a stream sent again stored its standing values. Fixed: the first record is known by its id, and a held answer stands for the session (§3);
  - a value that is not a number is stored at every resubscribe. Fixed at its origin (§3, part 2);
  - two batches of one session can be written at once, when a module stops while a batch is still being written (read at the source, not run). Fixed: one at a time (§3);
  - nothing else. Over 114,719 records of random plant histories on the real adapter, registry and judge (returns to earlier values, quality changes, kept and coarse stamps, clock steps up to five hours, 174 module starts, 59 hub-only restarts, 908 records sent again, 3,438 Bad values refused): no true event lost and no second copy outside the limits of §9. No signed clause was contradicted by a run.
- **The repository's own tests** with the prototype applied: 2,206 passed across the hub, the sample site, forge-ot and the link.

## 9. The limits, said plainly

1. **A controller clock stepped by more than two hours between two sessions** leaves one second copy for each signal, once, not at every restart. It is marked not reliable.
2. **A server that stamps the standing value anew at every subscription** makes a new record at every start: a new stamp is something the server said.
3. **When something a signal said never reached the store, or Forge was down while it happened, and the signal is back at exactly the earlier stamp, value and quality when a session starts,** that first record is answered held already. What the table holds as the signal's last word still matches the plant. Its one realistic form: a server that reports a signal as bad with no source stamp when it loses a device. forge-ot refuses that value today (FB-451), so the hub never holds the bad state; if Forge then restarts while the device is down, the return of every unchanged signal of that device is held already (run: 100 of 100). The shipped code stores 100 records identical to the last ones instead. In neither case does the record say the signals were bad: that is FB-451's fault, not this rule's.
4. **A hub that restarts while a module keeps running** (not the hosted forge-ot) opens a new session with a registry that is not empty. The first record of each tag is then a live change, and is compared all the same; it differs from the tag's last record unless limit 3 applies.

Also said: the first judgement of an observation stands, even where a later session would have judged it with a smaller margin (run: 1.50 s standing where the re-read had 1.06 s). Nothing in the ordering record asks for the later one.

## 10. Choices made, for the owner to read before signing [PROPOSED]

1. **What one observation is:** the signal, the source clock, the stamp the source sent, the value and its quality. PACK01's part count 30,537,128 stamped 16:16:47.954790 is one observation however often it is read; the same count stamped a second later is another.
2. **Two hours.** How far apart the two copies' times may be. It covers a controller clock set by an hour, the common mistake, and costs what a narrower look costs.
3. **When unsure, store.**
4. **"Held already" in the hub's answer counts a value read again**, though the hub never held that record's id. The contract's sentence is "its answer says how many were new and how many it already had" (Q-4): the hub already has that observation. The store's status shows the two apart.
5. **Second copies already in a development database are left as they are.**

## 11. What it does not do, and what was found on the way

Not in this change: the window for a module's replayed backlog and stable ids for resends (FB-386); curation's copies of a record (FB-445, FB-426).

Written to the backlog, each found by a run during this design:

- **FB-451** A signal that goes bad with no source stamp is refused, so the hub never learns it went bad.
- **FB-447** Among records of one signal that share a judged time, the read routes pick by the random record id: "the newest record" answered BAD in one run and GOOD in the next for the same data.
- **FB-448** A store fault that is not "unavailable" fails the whole batch on the hub while the module is told it was taken.
- **FB-449** A pull beside a subscription would store a value twice; records with no session are not compared.

## 12. The owner's word

**[OWNER]** 2026-12-04: "Signed, build it." FB-451 stays written, for the owner to place. The design is built in one change and comes back at gate 2 with what was run on the real thing.

**Note, 2026-12-06 (an id only; nothing of the design).** When this record was signed, the finding about a signal that goes bad with no source stamp was written as FB-446, and that is the number the owner was told. Before this record was pushed, PR 229 was merged with FB-446 for another finding (the hub's RabbitMQ exchanges, built and not composed). An id is never reused, so the finding is FB-451, and §9, §11 and the line above name it so.
