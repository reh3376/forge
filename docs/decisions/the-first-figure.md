# The first figure: OEE for one machine and one shift, with the measure of its inputs — design record (FB-376, FB-435)

**Status:** approved by reh3376 on 2026-12-08 (FB-376, FB-435). Designed at gate 1 on the owner's answer `+design`; the owner confirmed the problem as restated (§1) on 2026-12-07, answered Q-1 to Q-3 one at a time on 2026-12-08 (§12), and, asked whether the record is signed: "Signed"; the status line was set on that word. It builds nothing: §3.1 is the order in which its parts are built, each at its own gate. What is tagged [PROPOSED] is Claude's design, approved with the record.
**Participants:** reh3376 (owner, decides and signs), Claude (researches, proposes)

Every statement is tagged **[OWNER]**, **[FACT]** (what the code or a signed record shows, read or run on 2026-12-07 at `90fd4cd9`) or **[PROPOSED]**. A measurement says what it was run on.

---

## 1. What the owner asked for

**[OWNER]** The line's step 8 (`docs/decisions/objective-and-order-of-work.md` §4 item 4, signed 2026-12-03): "OEE as a data product, served first on the existing read route and the command line. A figure carries its value, its window, the version of its definition (an OEE document and a governed state table), the calendar version and its input measure. Its identity is its product, definition version, calendar version and window, so computing it again replaces it."

**[OWNER]** The problem as restated and confirmed on 2026-12-07 ("Yes, that's it"): the hub stores every value of the sample machine with its marks, and cannot turn them into a figure. Done means: the read route and the command line give, for Filler01 and one shift of the site's calendar, availability, performance, quality and OEE in ISO 22400's terms, each with the measure of its inputs kept by reason and by part, the definition version, the calendar version and the window; a figure computed again for the same identity replaces the earlier one; CI holds the figure to the simulated machine's schedule. Not included: a screen, a second metric, an alert on bad inputs.

**[OWNER]** The primary objective, point 1: "Every figure Forge serves carries a measure of the quality of its inputs, from the first screen." Point 2: "A figure built on a value whose time or quality is not reliable uses it and says so." This is that first figure.

## 2. What exists today

**Signed**

- **[FACT]** The same record, item 4, fixes four needs: a read of each signal's value as of the window's start (FB-435); "a measure kept by reason and by part, never one share"; a proof by reason; and an answer to compare with "computed at the stamps the machine sent, or a tolerance is set from the margin". Its laws: F-1 every figure carries its input measure; F-2 no mark is dropped between the store and a figure; F-3 for one product, definition version, calendar version and window there is exactly one figure. The read half of ordering across clocks "is built once, at step 8, and used by the read route, the figure and the view service".
- **[FACT]** The ordering record (`ordering-events-across-clocks.md`): L-1, an order is stated only when two margins do not overlap; L-2, a value's true time lies within its stored time plus or minus its margin, for a clock within its drift bound; L-6, a value whose time is not reliable is never presented as reliable. Its read half: "`GET /v1/records` keeps its order by corrected time and marks each record whose place before the next is not certain (their margins overlap) and each record not reliable for sequence; `GET /v1/records/latest` names every record that could be the newest, not one chosen among them. Views and data products follow the same rule".
- **[FACT]** D-25 as amended 2026-11-30: the first metric takes running time from the machine's state code "by one small declared table of which states count as running, down or not planned", a hand-written list until the state framework replaces it. MS-28: "The last state is never drawn forward over a gap." MS-30: within a boundary's uncertainty a value is marked with each state it may belong to.
- **[FACT]** Decision 9 (2026-12-07): a shift is worked out for a figure from the site's versioned calendar; a value whose margin crosses a shift's edge counts as uncertain.
- **[FACT]** FB-447's fix, placed "before the figure and the view service read a signal's state": records of one signal that share a time are given in the order they arrived.

**The running hub**

- **[FACT]** The store reads a tag's history between two times and its newest record. There is no read of the newest record at or before a time. Each read takes a connection of its own: several reads do not see one state of the store. Records that share a time are ordered by their random id. Its one index for a tag is `(tag_path, time DESC)` on daily chunks.
- **[FACT]** The simulated machine writes a signal only when it changes, every half second at most, and its rated speed once at its start. Since FB-419 a standing value read again at a start is held already, so the only record of a value that never changes can be arbitrarily old, and a signal that did not change across a restart of its module leaves no record of the restart.
- **[FACT]** Curation, the one thing that builds products, groups by context and not by tag, curates each batch alone, stamps its output GOOD with no time quality, and keeps its products in memory; the running hub defines no product (FB-426, FB-392).
- **[FACT]** A record carries its time corrected to master time, its margin, whether its time is reliable and, when not, one of ten governed reasons, the moment the hub received it, and its value's quality.
- **[FACT]** A module that starts reports every tag once, as it stands. A value that says what the store holds as that tag's last word (the same value under the same controller stamp) is held already and not stored again; one that changed while the module was stopped is stored, marked `before-readings`, at the stamp its controller gave it, which no reading of that clock brackets.
- **[FACT]** The hub knows, in memory, the last moment it heard from each module's session and which tags have reported in it. A module with nothing to send says so every 30 s. No lasting record says when a module was reading.
- **[FACT]** The sample machine's truth from its schedule, for every ten-minute period: planned 450 s, running 352 s, 628 made, rated 120 a minute: availability 0.7822, performance 0.8920. Rejected parts are 21 in 16 of a shift's 48 periods and 22 in the other 32; a whole shift is 30,144 made and 1,040 rejected, quality 0.9655. CI's stack runs for minutes, so most of any shift lies before its first record.

**Measured on 2026-12-07**

| What was run | Result |
|---|---|
| A real TimescaleDB with 836,457 records in 1,096 daily chunks (three years): the newest record of a tag at or before a time, with no lower bound | 9 to 94 ms a tag; 90 ms of it is planning over every chunk. Five signals in one statement: 468 ms |
| The same read with a lower bound 30 days back | 1.2 ms |
| A state tag's changes over an eight-hour window (576 rows) | 1.1 ms. The counter's every record over the same window (28,800 rows): 12.8 ms |
| A prototype of the figure on the real wire, a 60 s window inside the run, asked after every record had arrived | running 26.85 s against the schedule's 27.00, and 52.66 against 52.56; made 79 against 79. Over a 360 s run: running 166.49 s against 166.56, made 258 against 258 |
| The same, the measure taken as "the mark of the value in force" | the whole window counts as "time not reliable: before-readings": the planned signal and the rated speed were last written at the module's start. Dropped |
| On the real wire: how long after its stored time a record reaches the hub | median 0.69 s, at most 1.13 s. Windows of 10 s that end now: the made count was outside its stated difference at 70 of 600 instants, and at none once every record had arrived |
| The real clock judge, the controller's clock set by 60 s while values arrive | each value stamped around the set is stored 30 s from when it happened, with a margin of 30 s, marked `moved`. Set by an hour: 1,800 s |
| The hub's store after a clock set forward an hour, a value of state 6 stamped in the set and a later, reliable state 2 | the newest record at or before a time gives state 6 from 30 minutes after the set for ten minutes; a figure for a window in which the machine was stopped throughout shows 97 s of running, with nothing in its measure |
| The real clock judge on a steady clock read once a second | a value stamped within a few milliseconds of a reading is marked `repeated`, with a margin of 5.5 ms. None was seen in about 500 records of the real wire |
| A planned stop of the module on the real wire | one value released at the stop is marked `module-stopped` |
| The revised measure (§3.6) on the real wire's records: 90 s and 360 s of running, asked after every record had arrived | running 53.86 s against the schedule's 54.01, made 89 against 89; running 166.49 against 166.56, made 258 against 258; 8 and 14 s of the windows within a margin, 1 s `before-readings`, the rest certain |
| The same, windows of 10 s that end now, the figure given up to 2 s before now | outside the measure at 0 of 746 and 0 of 3,000 instants (70 and 68 with no settle time) |
| A planned stop and start of the hub and its module, 7 s, across which the machine went from Held to Execute | the state comes back as one record marked `before-readings`, stored at the controller's stamp, 0.1 s from when the state began. A window across the stop: running 13.35 s against 13.46, made 20 against 20, with 23 s counted as not reliable |
| The same, while the machine made parts throughout | no record of the state (it is held already), one of each count marked `before-readings`. A window across the stop: running 26.29 s against 26.46, made 39 against 39, nothing uncertain but the margins. A window that starts inside the stop: made 29 against 23, stated as "could differ by 13" |
| Windows of 10 s that end now, across those stops | given up to 2 s before now whatever the module does: outside the measure at 4 of 536 and 55 of 666 instants. Given only up to what the hub has of the module (§3.6, FG-10): 0 of 536, 0 of 666 and 0 of 606 |

## 3. The design [PROPOSED]

### 3.1 The items, in this order

| Item | What | Backlog |
|---|---|---|
| 8a | The read of a value as of a time; records of one time in the order they arrived; the order between records marked on the read routes; reads that see one state of the store | FB-435, FB-447 |
| 8b | The definition, the state table, the figure with its measure, the route, the command, and stage 8 of the line's check | FB-376 |
| after 8b | A value its controller's clock cannot place is stored where Forge knows it happened (§3.2, FG-0). Its own design, at its own gate | FB-470 |
| 8c | The stage that sets the simulated machine's clock and shows the reason `moved` in the figure's measure | FB-472 |

Stage 8 is in the figure's pull request because a step of the line is done when CI holds it. The clock-set stage is its own item: it needs a control on the containerised machine that does not exist.

### 3.2 What the figure rests on

| # | Rule |
|---|---|
| FG-0 | **Every stored time lies within its margin of when the value began, and a value is stored where Forge knows it happened.** A figure, and every read keyed on time, rests on this. It holds today for a value whose time is reliable (L-2). It does not hold for a value stamped around a set of its controller's clock: that value is stored at the middle of the times its stamp could mean, up to half the step away, though Forge knows that it happened before the moment it arrived and after the value of the same signal that came before it. Closing that is FB-470: its own design, because it changes what the clock judgement stores and so amends the ordering record. Until it is closed the hub's own "newest value" is wrong for up to half the step after a clock is set, and so is a figure (§9, 7). |

### 3.3 The read of a value as of a time (8a)

| # | Rule |
|---|---|
| FG-1 | **`as_of(tag, at)` gives the record in force at an instant and every other record that could be it**: the newest record whose time is at or before `at`, with each record whose margin overlaps it or reaches `at` (ordering record, the read half). It looks back one day first, then 30 days, then a year, then without a bound, and stops at the first step that finds a record: the answer is the same whichever step finds it, and the usual case costs a millisecond. |
| FG-2 | **Records of one signal that share a time are in the order they arrived** (the hub's receipt, then the module's send time): in `as_of`, in the history and in the newest record, and the cursor of a history that is read in pages changes with it (FB-447). Where the order of arrival cannot be told either, each is named. |
| FG-3 | **One function says where a record's true time can lie**: its stored time plus or minus its margin (L-2, and FG-0 for a value whose time is not reliable). Two records are in a certain order only when those spans do not overlap (L-1). The read routes, the figure and later the view service use this one function. |
| FG-4 | **The read routes say it** (scope `records:read`): `GET /v1/records/as-of` gives a tag's record in force at an instant with its zone, and the others that could be; `GET /v1/records/latest` names every record that could be the newest; each record of `GET /v1/records` says whether its place before the next is certain and whether its time is reliable. |
| FG-5 | **Several reads can see one state of the store.** The store gives a reader a snapshot in which `as_of`, the history and the newest record all answer from one moment; the memory store does the same, and the tests let a write come between two reads to hold it. |

### 3.4 What a figure is defined by (8b)

| # | Rule |
|---|---|
| FG-6 | **A definition is a versioned document of the site's data**, read as the shift calendar is: the product (`oee`), a version, the site, the machine, the tag that carries each of five signals (the state code, the planned signal, the count made, the count rejected, the rated speed with its unit of time), and how long after an instant Forge may still be receiving its values (the settle time). No module's spec names a tag: the definition does. |
| FG-7 | **The state table is a governed list** with the owner's approved hash: each PackML state with its code and its class, `running` or `down`. Only Execute is `running`: actual production time is the time in which value is added. No state is "not planned": whether time is planned is a fact of the plan and never of what the machine did (Q-2). Checking the code and the class where the list enters needs a release of the governed lists' schema. A figure names the list's hash. It is the hand-written list D-25's amendment allows, until the state framework replaces it (FB-337, FB-340). |
| FG-8 | **A figure's identity** is its product, its definition's version and hash, the state list's hash, the calendar's version and hash when its window is a shift, and its window. A window is a shift of the calendar (a date and a name) or two instants. |

### 3.5 The arithmetic, in ISO 22400's terms

**[OWNER]** Availability is measured against planned time, not against all time (Q-2, 2026-12-08).

| Time | What it is | In this figure |
|---|---|---|
| All time | every second of the clock | not its base. A figure on all time (utilisation) is a product of its own, later |
| Planned busy time | the time the machine is scheduled to operate, less planned downtime: planned maintenance, breaks, time with no order, any scheduled activity that reduces production | the window (a shift of the site's calendar, or two instants) where the planned signal is true |
| Actual production time | the part of planned busy time in which the machine adds value | where the state's class is `running` |

The plan is not the machine's to know. The sample machine's `PlannedProduction` tag stands in for it: the machine is in Stopped for 37 planned seconds of every ten minutes, which are a loss, and for 150 seconds that are not planned, so no state could tell the two apart. At a plant the plan comes from the modules that own the schedule and the maintenance plan, or from the site's calendar. The definition names the signal that carries it (FG-6), so a change of source is a new definition version.

With one rated speed the three ratios multiply out to good quantity / (rated speed x planned busy time): for the sample period 607 / 900 = 0.6744. So the state list decides how a loss is split between availability and performance and cannot change OEE; what counts as planned decides the number.

The window is cut at every change of the state, the planned signal and the rated speed; in each piece the values in force are those of FG-1.

- **Planned busy time** is the time in which the planned signal is true.
- **Actual production time** is the part of it in which the state's class is `running`.
- **Produced quantity** is the count made at the window's end less the count at its start; **good quantity** is that less the rejected count taken the same way.
- **Availability** = actual production time / planned busy time. **Performance** (ISO 22400's effectiveness) = produced quantity / the quantity the rated speed gives over the actual production time. **Quality** = good quantity / produced quantity. **OEE** = the product of the three.
- A ratio whose divisor is nothing is given as none with that cause, never as zero. Nothing is clamped.
- A planned signal that is not a boolean, a state code the list does not hold, a count that is not a number, or a count that went down is a cause the figure states; what it touches is left out of the arithmetic and named in the measure. Nothing is read by truthiness.

### 3.6 The measure of its inputs

| # | Rule |
|---|---|
| FG-9 | **The measure is about when each value began, not about each value in force.** A value whose span (FG-3) lies wholly before the window stood through it. What is uncertain is the stretch of a span that lies in the window. |
| FG-10 | **A figure is given up to the moment the hub has its signals' values, and no further.** While the module's session is live and each of the five signals has reported in it, that is the last moment the hub heard from the module, less the settle time. Otherwise (the module is stopped, or has started and not yet reported) it is the last moment the hub received a value of any of the five, less the settle time. What lies after it is not yet observed: no value is drawn into it and no count is taken in it. The figure says the moment it is given up to. |
| FG-11 | **A value that changed while nothing was reading is used, and the figure says so** (the objective, point 2). A record marked `before-readings` is in force from its stored time. When it began is not known: it lies between the last moment before it at which the hub received a value of the figure's signals and the moment the hub received it, and that whole stretch counts as not reliable, by that reason. A signal that did not change across a stop has no such record and stands through it: the same value under the same controller stamp is the same observation. |
| FG-12 | **Every second of the window is counted once**, under the first of these that holds: not observed (it lies after the moment of FG-10, or no value of the state or the planned signal is in force); a value that is not GOOD is in force (by its quality); the second lies in the span of a record whose time is not reliable (by its reason; FG-11 for `before-readings`, FG-3 for every other); the second lies in the span of a record whose time is reliable (within a margin of a change); certain. The seconds add up to the window. Seconds that are not observed are not in the arithmetic. |
| FG-13 | **Each count says what stands behind its two ends** (the window's start, and its end or the moment of FG-10): the record in force there and the others that could be (FG-1, FG-11), each with its reason when its time is not reliable or its value not GOOD; "counted from the first reading" when no record is in force at the start; and by how many the count at that end could differ. |
| FG-14 | **Every marked input is named** (F-2, with no exception). The figure's inputs are every record of the state, the planned signal and the rated speed that is in force in the window, and the records behind the two ends of each count. Each of them whose time is not reliable or whose value is not GOOD is listed with its signal, its reason and the seconds it makes uncertain, also when that is none. |
| FG-15 | **The measure is kept by part**: availability carries the seconds of FG-12; performance carries those that fall in actual production time, the made count of FG-13 and what stands behind the rated speed; quality carries the made and the rejected counts. Nothing is folded into one share. |

A figure for a window of which nothing was observed has no values and a measure that says so (§12 Q-1).

### 3.7 Serving it

| # | Rule |
|---|---|
| FG-16 | **A figure is computed when it is asked for, from one snapshot of the store (FG-5), and is not kept.** For one identity there is one figure at any moment (F-3). Asking again after late records arrived gives the figure that replaces it. Nothing of a figure lives in a hub's memory. |
| FG-17 | **The route** is `GET /v1/figures/oee`, with the machine and either a shift (its date and name, and optionally the calendar's version) or two instants. It answers with the identity, the values with their times and counts, the measure, the moment it was computed and the moment up to which the window was observed. It names its scope (`figures:read`). What it cannot answer it refuses with the cause. A route beside the existing ones is what the owner's placement of FB-269 expects ("the first figure adds a read route"). |
| FG-18 | **The command** is `forge figure oee`, with the same arguments, printing the values and the measure by part and by reason. |
| FG-19 | **Each new route has its spec** (FATS), approved by the owner, and is one of the routes FB-269's check compares with the app. |

### 3.8 Holding it to the machine

| # | Rule |
|---|---|
| FG-20 | **Stage 8 of the line's check** asks the hub for the figure over a window inside the run, for the shift so far while the machine makes parts, and for a window across a planned stop and start of the module, and works the same out from the machine's schedule, never from fixed numbers. They must agree within what the figure's own measure says is uncertain, and the measure must leave most of a normal window certain. The only reasons for a time that is not reliable in a run with planned stops and starts are `before-readings`, at a start of the module, and `module-stopped`, at a stop; any other fails the stage. |
| FG-21 | **Stage 8c** (FB-472) sets the simulated machine's clock while it makes parts and asks for the figure over a window around the set: the reason `moved` is in the measure for the values inside the set and for none before it, and the figure agrees with the schedule within its measure. |

## 4. Shapes weighed

| Shape | What it is | Why not |
|---|---|---|
| **Computed on request from the store** (chosen) | a pure function of one snapshot of the store, the definition, the state list, the calendar and the window | – |
| Extend the generic curation | a product over tags added to `CurationSpec` | the signed record rules it out (FB-426): batch by batch, and its output is a record, which cannot carry a measure by reason and by part |
| A figure stored when computed | a table of figures keyed by identity | a second copy to keep right when late records arrive; nothing reads it yet. Weighed again with the view service (step 5) |
| An aggregate kept by the database | a continuous aggregate of time in state and of counts | the figure needs about 670 rows and a handful of look-ups a shift: the counts come from the two ends, so the shift's 31,857 counter records are not read |
| The measure as the mark of the value in force | simplest | run and dropped: a normal window is 100 % "not reliable" |
| Order a signal's records by arrival and bound a not-reliable record on the read side | keeps the judgement as it is | every read keyed on time would need a second path for such records, and they cannot be found by time at all (they are stored up to half a clock step away). The fault is where the time is given, so it is closed there (FG-0, FB-470) |
| Cut the stretch around a stop of the module out of the figure | the state framework's "not observed" stretch (D-25 MS-28) | D-25's amendment has the first figure read the state code as an ordinary tag value, and the objective has a value whose time is not reliable used and said so. Run on the real wire: the value read at the start carries its controller's stamp, 0.1 s from the truth. The exact stretch comes with the state framework (FB-340) |
| Work out the moment a figure is given up to from the stream itself | the link delivers in order, so everything before the newest record received has arrived | the transport contract's T-10 sends live values ahead of a backlog, which ends the order this rests on. The contract's own signal comes with the rest of store and forward (FB-386); until then the settle time and a stated limit (§9, 4) |

## 5. What it costs

| When | Cost | Bound |
|---|---|---|
| A figure for one machine and one shift | three histories (the state, the planned signal, the rated speed: about 670 rows, 2 to 3 ms) and, for each of two counts at each of two ends, the record in force with those around it (a look-up and a short range each). About 20 to 30 ms on the three-year database. For the moment it is given up to: the session's state in the hub's memory and the newest record of each of the five signals. The shift's 31,857 counter records are not read | the number of changes of state in the window |
| A value last written more than a year ago | the look-up falls through to the step with no bound: about 90 ms more, once a figure | grows with the number of daily chunks: about 300 ms at ten years. An index of the days on which each tag has a record ends it (FB-473); not built until a run asks for it |
| A hundred machines | a hundred figures, each as above | – |
| Normal ingest | nothing: no figure is computed when records arrive | – |

## 6. The cases

1. **Scale.** §5.
2. **Change while in use.** A new definition version, state list or calendar version is a new identity; the earlier figure is still the answer for the earlier identity.
3. **A hub cut off.** The figure needs the store and the site's own documents, nothing above. While a module's link is down the figure is given only up to the last value the hub received (FG-10); what waited arrives later and the figure asked again replaces the earlier one.
4. **No person acting.** A figure is a read: asked by a screen, a script or a schedule alike.
5. **Failure and recovery.** A store that cannot be reached is the store's refusal with its cause; no figure is given from part of a read. A takeover changes nothing of a figure: none of it is in memory. Until the module has registered again and reported, the figure is given up to the last value in the store (FG-10).
6. **Renaming and migration.** A tag that is renamed is a new definition version. Nothing is stored and no index is added.
7. **Before it is complete.** After 8a the read routes serve a value as of a time and say where order is not certain; nothing computes a figure. Between 8a and FB-470 the reads are still wrong after a clock set, as today. After 8b the reason `moved` is proved by 8c.
8. **The wrong thing made impossible.** A definition with a signal missing or named twice, a state list with a code twice or a class outside the three, a window that ends before it starts: refused where they enter. A figure with no measure cannot be built: the measure is part of its type.
9. **What it pins.** The names of a figure's fields and of the measure's reasons, which the view service and forge-display will read; the definition document's form, which has no governed schema yet (FB-467).
10. **How it is known to hold.** §7.

## 7. The laws, and how each is proved [PROPOSED]

| # | Law | Proof |
|---|---|---|
| FG-L1 | `as_of` gives the record in force and every other that could be, whatever step of the look-back finds it, and both stores give the same | every arrangement of a tag's records over the steps' edges, ties and overlaps in a bound, on the memory store and on a real database |
| F-1 | Every figure carries its input measure, and the seconds of the measure add up to the window | every sequence of changes, marks and edges in a bound, on the real function |
| F-2 | No mark is dropped: every marked record that is in force in the window or bounds it is named in the measure | the same bound; a figure that drops a reason, and one that takes the mark of the value in force, are each caught |
| F-3 | For one identity and one state of the store there is one figure: the same in whatever order the records arrived, and never from two states of the store | the same bound with the records in every order; a write between two of a figure's reads, on both stores |
| FG-L2 | The figure agrees with the truth within what its measure says is uncertain | every sequence in a bound against a model of a machine whose true changes lie anywhere inside each record's span; the real wire against the schedule (stage 8); a clock that is set (stage 8c) |
| FG-L3 | No figure is given past the moment up to which the hub has its signals' values: no value is drawn into, and no count is taken in, a stretch whose records have not arrived or whose module is stopped | every sequence of stops, starts and late arrivals in a bound; on the real wire, windows that end now while the module runs, while it is stopped and right after it starts |

## 8. What the adversaries found

Three adversaries were given the first draft, one angle each, and only planned operation and one fault at a time. Each finding below was run again before it was kept.

| # | Finding | What it changed |
|---|---|---|
| 1 | After a clock set, a value marked `moved` is stored up to half the step from when it happened; a read by time puts it in force long after, and the figure showed 97 s of running for a window in which the machine was stopped, with nothing in its measure | FG-0 and FB-470: closed where the time is given, before the figure. The draft's own span for such a record was empty |
| 2 | A window that ends now trusted seconds whose records had not arrived (records lag up to 1.13 s): the made count was outside its stated difference at 70 of 600 instants | FG-10, the settle time, "observed up to" |
| 3 | The draft left a marked value out of the measure when its change lay outside the window: an exception to the signed F-2 | FG-14: every marked input is named, with the seconds it makes uncertain |
| 4 | A stretch whose records are still waiting in a module, or in which the module was not reading, was counted as certain | FG-10, FG-11, FG-L3. The finding cites D-25's MS-28, which is the state framework's; D-25's amendment has the first figure read the state code as an ordinary tag value (§4) |
| 5 | The read picked one record among records of one time by its random id; the signed read half names every record that could be it, and FB-447 was left out | FG-1, FG-2, FG-4 |
| 6 | A figure is many reads with ingest writing between them: one figure could mix two states of the store, and the memory store could not show it | FG-5, F-3's proof |
| 7 | A planned stop of the module marks a value `module-stopped`, so "the only reason is `before-readings`" would fail CI's own restart | FG-20 |
| 8 | A steady clock marks a value `repeated` when its stamp falls within a few milliseconds of a reading | FB-471, with FB-470; if it shows in a run, stage 8 fails on it and says so |
| 9 | The state list cannot hold a code or check a class without a release of the governed lists' schema | FG-7, §12 |
| 10 | The clock-set stage had no backlog item; the as-of route named no scope; the definition document's missing schema was not written down; the period's quality was right for a third of periods only | FB-472; FG-4; FB-467 widened; §2 |

Checked and held: with records whose times lie within their margins, the figure agreed with a model of the machine in 20,000 of 20,000 sequences (pulses shorter than a margin, two signals changing together, edges inside a span); on real records the seconds add up to the window and a 60 s window in production is 87 % certain; the same figure from 200 orders of arrival; the stepped look-back gives the record an unbounded read gives; a shift needs about 670 rows; an unreachable store gives a refusal and no partial figure; taking "not planned" from the planned signal does not contradict D-25's amendment; a figure is history and not sight (FB-450's HS-7).

Run after the round, by Claude and not by an adversary: FG-10 and FG-11 were written after it, and held on the real wire's records (§2, the last five rows). A first form that cut the stretch around a stop out of the figure was dropped (§4). Not run: two changes of one signal closer together than their margins, which the sample machine never makes; they are in FG-L2's bound.

## 9. The limits, said plainly

1. **A counter that is reset** inside a window is not handled: a count that went down is a stated cause and the count is left out; one that was reset and then passed its earlier value would be counted wrongly. The definition says the counter only goes up.
2. **The uncertainty of a count is by the margin**, one second for the sample tags: about two parts each end at the sample machine's speed.
3. **A stop of the module is seen only through what changed across it.** A signal that did not change stands through the stop, rightly. For one that changed, the stretch counted as not reliable reaches back to the last value the hub received of the figure's signals, which is before the stop by however long the machine had been idle: 23 s for a stop of 7 s in the run of §2. Changes of that signal inside the stop other than its last are not seen; the stretch that hides them is the one counted. The hub keeps no lasting record of when a module was reading; the state framework's stretches (D-25 MS-28, FB-340) give the exact one.
4. **A backlog on its way.** After a link returns, the hub hears from the module again while what waited is still arriving, and cannot tell: a figure asked in those seconds can draw a value forward over what has not arrived; asked again it is replaced. The signal that ends this is the transport contract's (T-10) and comes with the rest of store and forward (FB-386).
5. **A figure for an old window costs the unbounded look-up** when a signal's last change before it is more than a year older (§5).
6. **Nothing is kept**: a figure as it was before late records arrived cannot be asked for.
7. **Until FB-470 is built**, a figure over a window after a set of the controller's clock is wrong in the way finding 1 shows, as the hub's newest value is today.
8. **Records a module dropped from a full outbox leave no trace in the store.** A figure over that stretch draws values across it and does not say so; the module counts them on its own status only. A drop that leaves a mark in the stream comes with the rest of store and forward (FB-386).
9. **An idle machine's figure is given up to 30 s behind now**: a module with nothing to send is heard from every 30 s.
10. **The settle time is a number in the definition**: 2 s for the sample site, against a longest wait of 1.39 s on the real wire. What it stands for is the module's own, how long a value waits there for the next reading of its clock. Stage 8 fails when it is too small.
11. **Two changes of one signal closer together than the noise of two readings of its clock** (milliseconds) can be stored in the wrong order. The sample machine changes no signal faster than every half second. It belongs to FB-470's design.
12. **Mode is not read.** D-25's amendment has the first figure read the state code. A machine in Execute outside its production mode during planned time counts as producing: that moves a loss between availability and performance and cannot change OEE. Mode comes with the state framework, as its own axis (D-25 MS-6).
13. **The formulas are ISO 22400-2's as the OPC Foundation's published mapping of it gives them** (OPC 40501-1, OPC 40001-1). The standard's own text was not read, so this record cites none of its clause numbers.

## 10. Choices made, for the owner to read before signing [PROPOSED]

1. The figure is computed on request from one snapshot of the store, and not stored.
2. The measure is built from when each value began (FG-9), because the simpler form says nothing in normal running; every marked input is still named (FG-14).
3. Counts come from the two ends of the window.
4. The look-back of `as_of` is stepped, with no new table and no new index.
5. The definition is site data beside the calendar; the state table is a governed list.
6. Performance is ISO 22400's effectiveness; the field is named `performance`.
7. A window may be two instants as well as a shift: CI cannot watch a whole shift.
8. A stop of the module is read from the marks on the figure's own signals and from what the hub knows, while it runs, of the module's session; no table of sessions is added. A value that changed across the stop is used and said so, not cut out.
9. The existing curation is left as it is; FB-426 stays open for what becomes of it.
10. The backlog's FB-386 left to this gate whether step 8 needs a module's waiting and dropped counts across the contract. It takes neither: both are limits here (§9, 4 and 8) and stay with FB-386, where the signed order of work has them.

## 11. What it does not do, and what was found on the way

- No screen (step 6), no second metric, no losses by cause (step 9, FB-377), no alert on inputs that are not reliable (the alarm pipeline).
- Written to the backlog with this record: FB-470 (a value its controller's clock cannot place is stored up to half the clock step from when it happened), FB-471 (a steady clock can mark a value `repeated`), FB-472 (the stage that sets the simulated machine's clock), FB-473 (the unbounded look-back's cost, and the index that ends it), FB-474 (the plan has no home but a machine's tag, and nothing says who may declare time not planned or when). FB-435, FB-467 and FB-386 are brought up to date. That the routes under `/curation` name no scope is FB-378 already.

## 12. What only the owner decides, one at a time

| # | Question | Recommendation |
|---|---|---|
| Q-1 | When Forge has no values for part of a window (it began before the first value, it is still open, or the module is stopped): is the figure given over the part it has, with the seconds not observed stated, or refused? | Given, with what was not observed stated: nothing is dropped and nothing is silently trusted. **Answered 2026-12-08: "Give it, say what is missing".** Asked with the example of a supervisor who asks at 10:15 for the 06:00 to 14:00 shift: the figure is worked out over 06:00 to 10:15 and says the moment it is given up to and the time not observed |
| Q-2 | What availability is measured against, and so which states count as running | Planned time, as ISO 22400 has it, and Execute only. The first form of the question asked only which states count as running, and the owner sent it back: "This needs to be thought through fully.  How are we defining 'Availability'? Does it include all time 24 hours / 7 days a week / 365 days per year or are we excluding planned downtime, and other schduled activity that reduces production? Answering these questions should provide you with the answer." **Answered 2026-12-08: "Planned time, ISO 22400".** With it: planned comes from the plan and never from a machine state; the list has two classes; D-25's amendment of 2026-11-30, which words the table as "running, down or not planned", gets a dated note; a figure on all time is a product of its own, later. The list, and the release of the lists' schema it needs, are the owner's to approve when they are written |
| Q-3 | FB-470, a value its controller's clock cannot place: when is it built? | Right after the figure and before step 8 is called done: 8a, 8b, FB-470, 8c. It changes what is stored and nothing the figure reads it with, so the figure is not built twice; the stage that sets the clock (8c) cannot pass without it, so step 8 does not close with the fault open; and the line shows its first figure before another design of the clock judgement begins (A-23). Its design amends the ordering record, which is the owner's. **Answered 2026-12-08: "Right after the figure".** |
| Q-4 | The record's signature | **Answered 2026-12-08: "Signed".** |
