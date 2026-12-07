# The primary objective, and the order of work it sets — design record

**Status:** approved by reh3376 on 2026-12-03. The owner settled the objective and answered the eight decisions of §9 one at a time on 2026-12-02, said "go" to the first item (§4, item 0) on 2026-12-03, and signed the record: "signed, go"; the status line was set on that word. What is tagged **[PROPOSED]** is approved with it. The decisions listed in §9 as later, and O-9's timing (§4), stay the owner's, each at its own gate. **2026-12-04:** O-9's timing is answered by the owner, "With the alarm pipeline", as §4 proposed; it is recorded in `docs/decisions/ordering-events-across-clocks.md` §11. **2026-12-07:** decision 9 is answered by the owner at FB-375's gate 1, "Worked out for the figure" (§9).
**Participants:** reh3376 (owner, decides and signs), Claude (researches, proposes)

Every statement is tagged **[OWNER]** (the owner's words or decision), **[FACT]** (what the code or a signed record shows, read on 2026-12-02 at `4185bf97`, a local commit that is not pushed), **[PROPOSED]** (Claude's proposal, for the owner to read before signing) or **[OPEN]** (a question still the owner's).

---

## 1. Why this record exists

**[OWNER]** 2026-12-02, stopping the review of FB-420 part 2: "I feel like we have gotten off track and we need to deeply rethink our current objectives to ensure they fully align with our overall goals and direction." The gate-1 answer was `+arena +sharpen +swarm +design`, and the scope "all of it": settle the primary objective first; check every current objective and queued item against it; then the order of work and the tests every design must pass.

**[OWNER]** The same day, on how the design of FB-420 part 2 had gone wrong:

- On module and hub: "These are tightly governed by FxTS and gRPC 'contracts'. When a module comes up on a system it runs an initialization with the hub it registers with and works out the contracts at that time... If what you are suggesting can happen then its not an edge case to address, it is a miss in the design of the system that needs to be addressed to ensure it can't happen."
- On lists that cross the wire: "There should be NO unknown reasons. The reasons should be defined in the FxTS spec version."
- On versions: "Same contracts, but possibly a different version. That is why we have versioning, it defines not just the contract, but also the version of the contract we are using."
- On time: "This type of issue should be resolved before it gets to this point... The time source used by a module will always be the same time source that the hub it is connected to uses."
- On mechanisms: "Are we building this out so that it scales, is this the correct way to do this? What alternatives exist? Does this align with the core objectives of the forge framework?"

## 2. The primary objective

**[OWNER]** Settled one question at a time on 2026-12-02 (FB-417). It replaces the goal of 2026-11-17 in `CLAUDE.md` and `docs/VISION.md` when this record is signed.

> Forge is first and foremost a manufacturing sector solution for properly deployed digital infrastructure.
>
> The primary objective of the Forge framework is to create the digital infrastructure necessary to quantifiably increase the likelihood of making better decisions at all levels of the business, by reliably and chronologically collecting, governing, storing, curating and serving data and information from the systems which generate it to the systems that request access; with the additional requirement to allow for the quick and effective incorporation of new and emerging technologies as they become relevant to the business's needs.

Held to:

1. **Quantifiably.** Every figure Forge serves carries a measure of the quality of its inputs, from the first screen. Decision outcomes are measured once decisions are recorded. Data first, decisions after.
2. **Reliably and chronologically.** Every value is kept and served with its marks. A figure built on a value whose time or quality is not reliable uses it and says so. Nothing is dropped; nothing is silently trusted.
3. **New and emerging technology.** A new source, a new kind of equipment or a new kind of worker (a humanoid robot standing where an operator stood) enters as a module built to FxTS specs, speaking the same contracts as every module at a version it and its hub agree. What is built now must not fix who or what a participant is: identity and roles, instructions, state and screens are described by versioned specs and contracts, so taking in a new kind of participant is a new spec and a new contract version, never a rebuild.

**[PROPOSED]** One criterion is added to the vision's definition of complete, so that point 3 is something a check can reach: a new kind of participant is admitted by a module spec and governed-list releases, with no change in the hub or the foundation, proved by a fixture module.

## 3. What the audit found

Seven workers each audited one area against the objective; every one returned issues. The claims this record rests on were then read at the source or rerun. A spike and three adversaries followed (§10).

| Area | What is true today | Backlog |
|---|---|---|
| Where the work went | **[FACT]** The line's steps 1 to 3 landed on 2026-11-30 with every gate kept. After that, 67% of product lines went to FB-389 and FB-420. No record, commit or backlog entry says either is off the line, though gate 1 requires it. Each grew far past its sentence: FB-420 from one sentence to a proto field, five tables, a watch, routes and proofs over 1.9 million sequences | this record |
| The contract at registration | **[FACT]** It is signed twice and not built. D-15 T-3: "Agreement at Register. Each side states its contract version and optional features... only what both named is used." D-18: one admission decision for every door. In the code Register carries a manifest and a clock reading and agrees nothing. A module with no spec registers: on 2026-12-02 a Go client invented a minute earlier was accepted with "no FACTS spec (1 warning(s))" | FB-164, FB-256, FB-257, FB-259 |
| | **[FACT]** The module's own manifest sets the clock class its hub holds it to; D-18's list of fields a manifest is held to leaves the time governance out | FB-427 |
| | **[FACT]** An undefined quality arrives as GOOD and an undefined tier as OT | FB-428 |
| | **[FACT]** A refusal for a spec has no cause; the link retries for ever, deciding it was refused from the words of the error | FB-429 |
| Curation | **[FACT]** The store keeps every mark and the read route serves them. Aggregation averages in every numeric input whatever its quality and stamps its output GOOD with no time quality. The signed ordering laws L-1 and L-6 already require every part that curates or shows records to carry the mark through; no line item cites them | FB-426 |
| The line | **[FACT]** Nothing on it asks a figure to say how good its inputs were. The widget contract requires only quality and staleness; a screen point can be bound only to an adapter's tag, not to a data product; the shift calendar is code | FB-180, FB-181, FB-375, FB-376 |
| Time at its source | **[FACT]** The signed one-clock record already says what the owner said (P-1: every module host, OPC UA server host and PLC takes its time from its hub or a GNSS-disciplined grandmaster; Forge reads the device's own reported synchronisation state; a device that takes time from nowhere fails conformance). No code checks any time source. The ordering record (FB-389) never cites P-1, and its three options all sit downstream of the controller's clock | FB-119, FB-421 |
| Alarms | **[FACT]** There is no single alarm pipeline. The only alarm the running hub could raise is the one FB-420 part 2 adds. Nothing hands forge-ot an engine, so the signed law L-4 ("the alarm is raised at once") is not met in the running hub, and `docs/WHERE-WE-ARE.md` says in four places that a set clock "is alarmed" | FB-115, FB-432 |
| FB-420 part 2 as built | **[FACT]** The reason on the record is sound. The tallies and the watch are not: one row per module and clock for every stored batch, reliable ones included, never removed; the watch takes at most 250 tallies a second and falls behind without saying so. Its alarms are a second, special-purpose pipeline: state on its own rows, a flood limit bypassed, one HIGH alarm per occurrence. It holds all three faults the owner named | FB-424 |
| Decisions | **[FACT]** A model only. No store, route or outcome, and nothing on the route | FB-431 |

## 4. The order of work **[PROPOSED]**

Three candidates, each working alone from the audit, converged on one shape: the figure and its measure before the screen; the contract at registration before any Go code; the alarm pipeline after the line. The attack's verified findings are folded in.

0. **Reset the course. Documents only.** Record the objective. Amend the line's items so each carries point 1 and the ordering laws L-1 and L-6. Correct `docs/WHERE-WE-ARE.md` where it says a set clock is alarmed. Correct FB-017 (its template asks for `frontend/`, which A-3 forbids) and FB-181. Size: small.

1. **FB-420 part 2, cut to its core.** Pushed: the reason on each record (`TimeQuality.doubt`, the proto field the owner approved), its column, forge-ot giving the reason. The reasons become a governed list whose hash the owner approves; the type admits only its codes, so the code `unknown`, the relabelling and "no reason means the device's" go. The hub's health shows the count of values stored as not reliable, by module, clock and reason, counted by when they were stored, beside the plain status "alert and issue for unreliable data: not built (FB-420)". Not pushed, kept on a local ref as reference: the tallies, the watch, episodes, issues, their routes and commands, the engine's restore hooks, the skill. FB-420 is open again. Size: small.

2. **FB-419, at its own gate 1.** A value read again after a restart is stored twice. A stable record id is not enough: the store's key is the id with the record's time, and the two copies carry different judged times. What one observation is, and where a repeat is recognised, is a design question. It stays on the path: it can make the line's restart check fail at random and makes a figure's input count inexact. Size: medium.

3. **Step 7, reduced (FB-375).** The machine comes from the tag's declared equipment, on arrival. **[OPEN]** Whether the shift is stamped on arrival, as `docs/VISION.md` says today, or worked out from master time and its margin against a versioned calendar when a figure is computed: §9, decision 9. *Answered 2026-12-07: worked out when a figure is computed (§9, decision 9).* Either way the calendar becomes versioned site data; today it is code. Size: medium.

4. **Step 8 (FB-376): OEE as a data product, served first on the existing read route and the command line.** A figure carries its value, its window, the version of its definition (an OEE document and a governed state table), the calendar version and its input measure. Its identity is its product, definition version, calendar version and window, so computing it again replaces it. What the attack showed this needs:
   - **A read of each signal's value as of the window's start.** The machine writes a value only when it changes, and its design speed once. Without the value in force before the window the figure is wrong by up to 8,033 points. No such read exists (FB-435).
   - **A measure kept by reason and by part**, never one share. In normal running it is already below 100%: every start stores each tag's standing value marked "stamped before the clock's first reading", and each record's margin includes its tag's scan bound (one second for the sample tags), so 18 of 40 ten-minute windows hold values whose margin crosses an edge.
   - **A proof by reason.** A normal run's not-reliable inputs are exactly its start-up values. A stage that sets the simulated machine's clock shows the reason `moved` on the values inside the set and nowhere before it. The control to set a containerised machine's clock has to be built.
   - **An answer to compare with that the machine's own tick does not break.** "The schedule's exact OEE" differs on 1 window in 40 by up to 0.111 points from the half-second publish tick alone: the schedule's answer is computed at the stamps the machine sent, or a tolerance is set from the margin.

   Cost, measured: one machine publishes 31,857 records in an eight-hour shift. Size: large; split at its gate into the read and the figure, then the stages.

5. **The contract at Register, and admission at every door.** Python hub and link only, before any Go code. §5. Size: large; FB-263 is its first step.

6. **Step 4: the Go module SDK's first part (FB-017).** It holds a session through the agreed Register, built to the contract spec. Not the scaffolder, record sending, store and forward or command expiry. Size: medium.

7. **Step 5: the view service (FB-180), read-only.** Each value carries its quality, master time, margin, reliability mark with its reason, and source; a figure carries its measure; history marks where order is uncertain with one function shared with the read route and the figure (the read half of FB-389 part 4). The acting subject is kind-neutral (an id, a kind from a governed list, scopes), checked at one point shaped `authorize(subject, scope, context)` (D-22 PF-4) and shown as not wired until the role model is built. Writes are not designed here: a screen's action and a module's request for a write (FB-336) are one question, settled once, later. Size: large.

8. **Step 6: forge-display's server, client and one screen (FB-181, FB-186).** Before it: forge-display's own module specs (it has widget specs only, FB-433), and two schema releases, each the owner's hash: the widget contract gains time reliability and a figure's measure; the view contract lets a point be bound to a data product. The first goal. Size: large.

9. **Step 9: one management view (FB-377).** OEE by shift with its losses, each with its measure. Size: medium.

10. **First after the line:** the alarm pipeline (§7); then the state framework's FB-337 and FB-340, before a second metric copies step 8's state table.

**Taken off the path, each with when it returns:** the module reporting each clock's condition to the hub (FB-389 part 3's O-9), with the alarm pipeline, where it is the source of a device's alarm. The two-machine stage of FB-389 part 4, with a second machine. The rest of store and forward (FB-386), with the SDK's record-sending part, which the transport contract says provides it. The master clock (FB-421) and the check of a host's own time source (FB-119): discussed when the owner chooses, built after the first goal and before a first installation. Before any real controller: FB-391. Before a first installation: sign-in on by default, backups (FB-241), D-18's later steps.

## 5. The contract at registration **[PROPOSED]**

Item 5 builds what D-15 T-3, T-4, T-15 and D-18 §9 step 1 already sign, for the doors the running hub has.

- **FB-263 first.** Four adapters' manifests differ from their approved specs. Under strict admission 14 tests fail and CI's gate refuses 16 findings, all from those four and from tests of the old warn-only behaviour (measured on the full suite). They are brought into line by editing the manifests or by spec releases; which, at the gate.
- **A contract release.** One governed document, its hash the owner's, naming the hash of every proto file and of every governed list whose values cross the wire. A hub holds a set of releases; an agreement is per session. New lists: the reasons a time is not reliable, the causes of a refusal, the kinds of participant.
- **Register, additions only.** The module offers its contract release, its kind, its instance id, the hashes of its specs and its features. The hub answers the agreed release and the limits in force, or a refusal with its cause from the list and the reaction required (stop, or retry). The kind is here because without it forge-display cannot say what it is (FB-433) and the Go SDK would copy a Register that lacks it.
- **One admission decision for every door**, the REST and pull doors included (D-18 C-8 already says so): a spec is always required and approved; every manifest field is held to its spec, the time governance included; the hosted module goes through it; a registry restored at start-up grants nothing (FB-430); a coded value outside the agreed release is refused where it enters, with its cause (measured: refusing an undefined quality or tier breaks no test).
- **The link stops** on a refusal whose reaction is stop, and shows the cause.
- **CI checks that the proto only gains additions**, as a test over the compiled descriptors, with what is installed.
- **The clock-reading interval is held where it is set** (FB-434). Admission at Register cannot see it: forge-ot's manifest and spec both say 30 seconds, and the 1 second is a setting.
- **Left out:** "the hub answers the time source in force". No hub code knows a time source, and nothing checks one (FB-119); the set of sources is FB-421's to decide. A field that nothing stands behind is not put on the wire.

A spike on 2026-12-02 showed a Go client built from the repository's generated bindings, with no new dependency, registering with the Python hub and holding a session. No transport blocker hides behind the order.

## 6. The time and reliability thread **[PROPOSED]**

| Item | What becomes of it |
|---|---|
| FB-389 parts 1 and 2 (merged) | Kept: they produce every value's mark and margin |
| FB-389 part 3 | Split: forge-ot's interval is held with item 5; the module's report of each clock's condition waits for the alarm pipeline |
| FB-389 part 4 | Its read half is built once, at step 8, and used by the read route, the figure and the view service; its two-machine stage waits |
| FB-420 part 1 (merged) | Kept: one alarm engine per hub |
| FB-420 part 2 (not pushed) | Item 1: the reason only |
| FB-421, FB-119 | The prevention upstream. P-1 is already signed; nothing checks it. The leaning to bring to the discussion: a grandmaster with holdover at each site, since forge-core administers and does not operate (D-17 §11.2) |
| FB-386 | With the SDK's record-sending part |
| FB-419 | Item 2 |
| FB-416, FB-418 | Deletions, off the path |
| FB-424 | Closed as superseded once item 1 is decided: no tallies remain |

## 7. Alarms and issues **[PROPOSED]**

"Added to the alarm pipeline" should mean one pipeline in each hub, governed by specs. An alarm-definition spec gives each condition its identity, its priority and its audience (operations or development). A source, a module or the hub's own check, sends only that a defined condition began or ended, as the `alarm` data class. The hub's engine owns each alarm's life and keeps it durably (FB-370, for every source). People and other participants act through forge-display under scopes. One fault at its source suppresses the alarms it causes. An issue is a governed work item raised by a definition whose audience is development, and it leaves the hub only through an integration module. For unreliable data the source is the module's own condition of each clock: one alarm per device fault, at its origin, never a condition rebuilt from stored data.

It is built first after the line's ninth step, one pull request each, each at its own gate.

**Meanwhile the owner's requirement of 2026-12-01 is deferred, on the owner's word, and never claimed as met.** Every value stored as not reliable keeps its reason. The hub's health shows the count and says the alert and the issue are not built. Every figure states which of its inputs were not reliable, and why, from the first figure on.

## 8. The tests every design passes at gate 1 **[PROPOSED]**

A one-page brief answering these goes to the owner before any deeper step; the owner can stop there.

1. **Place.** Which step of the line it serves, or "off the line" with the owner's placement in their words.
2. **Contract first.** Each state the design handles cites the clause that lets it exist. Where the contract is not enforced, the check goes where the value enters; never a fallback. A code that crosses the wire comes from a governed list.
3. **Origin.** Where the fault first arises, under which signed clause, and who prevents it there. Handling it downstream needs a stated reason. The signed records and established practice are read first.
4. **Objective.** Which clause and which point it makes true. No mark is dropped on the way to a figure. Nothing fixes who or what a participant is.
5. **Cost in numbers.** In normal running, in a fault, at a hundred times the size, and what bounds its growth. Measured where a run can settle it.
6. **Alternatives.** At least two, one at another layer or reusing what exists, each rejected with a reason.
7. **Smallest honest form.** It meets the owner's sentence and the line's step and nothing more. Proofs cover only states the system can reach.

An item that arises inside another gets its own gate 1. The adversarial review is recommended where `CLAUDE.md` puts it: the write path, interlocks, time checks, the link. The pick-up point says what was done last and what comes next. `+swarm` joins the gates table.

Each test comes from this period: the code `unknown` (2), FB-389's options against P-1 and the watch against the module's own condition (3), 4.3 million rows a day found after building (5), a design that weighed only who raises the alarm (6), two items never said to be off the line (1).

## 9. The owner's decisions

Each was asked alone, in plant terms, with a recommendation. **[OWNER]** The eight below were answered on 2026-12-02 and the record signed on 2026-12-03.

Answered:

1. Sign the objective of §2, with the criterion for point 3. **[OWNER]** 2026-12-02: "Yes, with the criterion."
2. Reorder the line: step 7 (reduced) and step 8 before steps 4 to 6. **[OWNER]** 2026-12-02: "Figure first."
3. FB-420: push only the reason; defer the alert and the issue to the alarm pipeline after the line; amend `unreliable-data-alerts.md` to say so. **[OWNER]** 2026-12-02: "Reason only; defer the rest."
4. The agreement at Register and admission at every door before any Go code. It amends D-18 (AD-3 gains the time governance; C-5, "admitted by id when no hash is presented", does not apply under the new Register) and D-17 (a home in the contract folder for a contract release). **[OWNER]** 2026-12-02: "Yes, before any Go code."
5. The signed law L-4: hand the hosted forge-ot the hub's alarm engine now, so a controller's clock fault is alarmed once at its origin with code that exists; or amend L-4 so the alarm waits for the pipeline. The state document is corrected either way. **[OWNER]** 2026-12-02: "Amend the law's timing": the fault is shown at once on status, health and the API, and alarmed once the alarm pipeline exists, where it is the first alarm definition, raised by the module at its origin. No stop-gap is built.
6. The interim MES bridge at admission: approve its module spec, which is pending, or accept that it is refused until it is replaced or retired (D-18 §10.2 makes this the owner's act). **[OWNER]** 2026-12-02: "Accept the refusal."
7. Adopt the seven tests and the way gate 1 runs. **[OWNER]** 2026-12-02: "Adopt all of it."
8. The master clock (FB-421): discuss it now, or right after step 8. **[OWNER]** 2026-12-02: "Right after step 8."

**[OPEN]** Later, each at its own gate:

9. Step 7: the shift stamped on arrival, or worked out when a figure is computed (the second amends `docs/VISION.md`, lines 39, 43 and 231). **[OWNER]** 2026-12-07, at FB-375's gate 1: "Worked out for the figure". A record keeps its time and its margin; the shift calendar is versioned site data; a figure says which calendar version it used; a corrected calendar is a new version and the figure is computed again, with no record rewritten; a value whose margin crosses a shift's edge counts in the figure's measure as uncertain. The vision is amended with a dated note: a record's shift is served on request, not stored on it.
10. Step 5: the acting subject, and whether the strength of a sign-in follows the kind of credential instead of a person's role (D-21 SF-7), so that a participant that is not a person has a path.
11. Step 6: the two schema releases and forge-display's module specs.
12. After the line: the alarm pipeline's shape; whether the interim bridge is retired (FB-286).

Whatever is decided: FB-029 and FB-046 need the owner (credentials from the incident of 2026-10-15 are recorded as rotated for four of them only).

## 10. What was run, and what it showed

- **A spike.** A Go client built from the repository's generated bindings registered with the hub's real gRPC server and held a session. The hub accepted it with no spec.
- **Three adversaries**, each finding kept only when a run on the real code proved it: thirteen kept, twelve dropped. Those that changed this record: a window's figure needs the as-of read; the measure is below 100% in normal running, so the proof is by reason; "the schedule's exact OEE" fails from the publish tick; nothing raises a clock alarm (L-4); the shift decision contradicts the vision as written; a display cannot state its kind; admission cannot see forge-ot's interval; a contract release has no governed home; nothing stands behind "the time source in force"; FB-263 is a precondition, measured; the bridge decision was missing.
- **Corrections to what Claude had said.** The cost figure for step 8 was a guess, 5.4 times too high. "Empty in normal running" was false of the count. FB-419 was sized as a small fix by all three candidates and is not. A PLC "keeps whatever time the plant gave it" described the code, not the signed design.

## 11. The laws this would add, and how each would be proved

Planned at each item's gate, over states the system can reach.

| # | Law | Kind |
|---|---|---|
| F-1 | Every figure Forge serves carries its input measure. | always |
| F-2 | No mark is dropped between the store and a figure. | never |
| F-3 | For one product, definition version, calendar version and window there is exactly one figure. | exactly once |
| C-1 | No module holds a session without an agreement: an approved spec and a contract release both sides hold. | never |
| C-2 | A coded value outside the agreed release never becomes a stored value. | never |
| C-3 | Within a major version the proto only gains additions. | always |
| C-4 | A refusal always names its cause, from the governed list, and the reaction required. | always |

The signed L-1 and L-6 bind the figure and the view service through the one shared function.

## 12. What would show this wrong

1. The view service has to change the figure's type: building the figure first bought nothing.
2. After a clock is set, the figure's measure shows no value marked `moved`: the marks do not reach the figure.
3. One machine's figure for a shift takes more than a second on the development database: an aggregate kept by the database is needed at step 8.
4. forge-ot fails full admission for a reason its own corrections cannot fix: item 5 is split further.
5. A pilot needs alarms for unreliable data before the line's ninth step: the minimum is a tally written only for an exception and removed when taken.
6. After three more pull requests, more than a third of product lines are still off the line.
7. Shown OEE with its measure on the command line, the owner says the first goal needed the screen first: then steps 4 to 6 go first, still carrying the marks, and both schemas are released twice.

## 13. Shapes weighed and set aside

- **The line as written (4, 5, 6, then 7, 8).** The Go SDK would copy an unversioned Register into every module, and the view messages and both schemas would be designed before the figure they carry.
- **Hardening first** (all of FB-389, a full alarm pipeline, all of D-18 and the transport contract, the master clock, then the line). It repeats the drift and contradicts A-23.
- **Pushing FB-420 part 2 as built.** It keeps the three faults, cannot keep up past 250 tallies a second, and is a second alarm pipeline.

## 14. Not covered

No database or service was run by the audit; the growth of the watch's search was extrapolated from one measurement. Whether the leaked credentials were rotated could not be read. The points about ISA-18.2 practice and OPC UA's aggregate quality are from general knowledge, not quoted from the standards. D-20, D-13 and D-3 were not read in full. How often forge-ot's waiting room fills in practice was not established.
