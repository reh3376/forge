# Ordering events across clocks: an honest margin instead of a refusal — design record

**Status:** approved by reh3376 on 2026-12-01 (the owner answered Q-0 to Q-3 one at a time on 2026-11-30 and 2026-12-01, then read the record and approved it: "approved, continue"; the status line was set on that word). Every **[PROPOSED]** statement is thereby **[OWNER]** 2026-12-01. · **Backlog:** FB-389 (with FB-406, FB-407, FB-408, FB-409, FB-410, FB-411, FB-412, FB-413, FB-414, FB-415) · **Amends, on the owner's word:** `one-clock-ot-source-time.md` P-2 (the default cadence), P-5 (its out-of-tolerance half), P-7 (what `fail_closed` means for a device), Q-4 ("no data in either state", for the out-of-tolerance state); `forge-module-requirements.md` P-3 ("Every entry fails closed", for a device's offset) and M-5
**Participants:** reh3376 (owner, decides and signs), Claude (researches, proposes)

Every statement is tagged **[OWNER]** (the owner's words or decision), **[FACT]** (what the code, a run on it, or a cited source shows), **[PROPOSED]** (Claude's recommendation, not yet approved) or **[OPEN]** (a question for the owner, in §9).

---

## 1. What the owner decided (2026-11-30)

| # | Decision | Words | Tag |
|---|---|---|---|
| O-1 | A controller whose clock differs is not cut off. | "It shouldnt fail the connection, it should note the offset and add it to the time contract." (on PR 219) | [OWNER] |
| O-2 | Read precisely, four points: a controller whose clock is off keeps delivering; Forge measures the offset at every reading, corrects each time by it, and shows it on every record and on the connection's entry in the time contract, as a measured value and not a number written into a spec; being outside its class is shown and alarmed and stops nothing; a clock that cannot be read at all still stops the connection. | "Yes, all four." | [OWNER] |
| O-3 | The purpose of a time contract. | "Time contracts have one main purpose to ensure that the time data is entered into the database is the same time all systems throughout the enterpise uses. If we do not use a time contract enterprise wide the sequence of a set of events can never be certain. That is the entire purpose of the time contract. As long as time remains consistent and an offset is used to store the data events can be reliably sequenced." | [OWNER] |
| O-4 | The promise the design is built and proved against: every time in the database is master time and carries an honest margin, so that for any two events Forge says which came first, or "too close to tell", and is never wrong when it says one came first. | "Option 1. We must be able to definatively determine to order / sequence of data and events. As long as a time contract has a stable offset that can be acted on all is well. Problems begin to occur when no time exists for incoming data or clock drift is such that we cannot reliably determine the order of events." | [OWNER] |
| O-5 | Not being able to order events is unacceptable: it is a failure of Forge's core claim, not a condition to note. | "Time sync is a major concideration. One of forge's key claims is that it creates governed and curated datasets that are reliable, to facilitate a users ability to make better decisions. If a given sequence of data / events cannot reliably say what came first and reliable determine the order events occur then that reliablity is ruined and forge is not meeting one of its core objectives. That is an unacceptable state of operations." | [OWNER] |
| O-6 | Data is never lost for its clock. While its order cannot be relied on, it is still collected and is not called reliable, until the clock is fixed. (Answers Q-0.) | "Our goal is not to lose data, it is to reliably present data in its proper sequence and know when that is not possible. We do not stop collecting it, we stop calling it reliable until it is fixed." | [OWNER] |
| O-7 | A write to a controller whose clock is `WIDE` goes through as usual and its audit record says the clock was in fault; an interlock reading such a controller's tag guards as usual. A controller whose clock is `UNREAD` or `UNREADABLE` takes no write. (Answers Q-1, 2026-12-01.) | "Writes go through, marked." Neither a write nor an interlock uses the controller's clock to decide anything: the interlock reads the live value, and a write's review and expiry run on Forge's clock. | [OWNER] |
| O-8 | The default interval between readings of a controller's clock is 1 s; it stays an operator setting per connection, changeable at runtime. (Answers Q-2, 2026-12-01; amends the signed default of 30 s, Q-4 of 2026-11-03.) | "1 second." A record reaches the hub about half a second after it was read; a clock's drift allowance between readings is 0.25 ms against T0's 10 ms; the cost is one small read a second per controller. | [OWNER] |
| O-9 | The measured part of each connection's time contract travels to the hub in the module's health report: an addition to the proto's `AdapterHealth`, one entry per clock a module reads. (Answers Q-3, 2026-12-01.) | "Add it to the proto now." A module that sends none is unchanged (D-15 allows additions within a major version); the Go models and the interim MES bridge's mapper gain the message with it. | [OWNER] |

O-1 to O-6 agree with the signed record's own O-4 (2026-10-18: "to pull tags from a device, Forge must know the device's clock and, where it differs, change the time as it comes into Forge by the measured difference. A device whose clock cannot be read is not a valid source") and with its P-3 (the correction on entry, recorded on the record). They contradict its P-5 for one state: a connection out of tolerance "does not deliver data". [FACT]

## 2. The problem, precisely

**The refusal throws away times Forge can correct.** [FACT, read and run, 2026-11-30] Each OPC UA connection's clock is read by a probe of `ServerStatus.CurrentTime` (every 30 s by default) and by a tap on every service response. Every reading goes into `ClockOffsetTracker`, and every value's stamp is corrected on entry by the tracker's estimate (`resolve_source_stamp`, `record_builder.py`). Only probe readings reach `ClockGate`: three outside the class stop the provider, refuse reads and writes, answer an operator's restart with 409, and degrade the module's health. The correction is built; the refusal discards what it corrected.

**And the correction is not honest about what it knows.** [FACT, run on the real classes]

- The estimate is a weighted mean, one eighth per reading, over every reading since the start. A record's margin is half the last reading's round trip plus the tag's sampling bound. Nothing adds how far the readings spread, how the clock drifts, or how old the reading is.
- After a controller's clock is set forward an hour, the correction takes 96 readings to come right: 48 minutes at the probe's cadence. Meanwhile every record claims a margin of about 0.1 s and is up to 3,150 s wrong.
- After a clock is set 5 s back, the next record is stored 2.4 s earlier than the one before it.
- The tap takes held Publish responses as readings and the estimate averages them in, while the margin claimed is another reading's (FB-406).
- A connection declared `device` behind a gateway is measured on the gateway's clock and filed under the device's name: a PLC 7.5 s fast was stored 7.5 s wrong, claiming half a millisecond and synchronized (FB-414, FB-407).
- A value's sampling bound is forge-ot's own scan class, not how often the gateway polls the device (FB-415).
- `synchronized` judges the raw offset; `accuracy_class` is always `unspecified`; before the first reading a value passes uncorrected and unmarked (FB-410). Values, live reads and a write go through before any reading (FB-412). A clock that never answers is restarted for ever and never judged unreadable (FB-411).

On two simulated controllers with events in a known true order, today's estimate put 2,434 pairs of events in the wrong order after an hour's step, and 19 after a 5 s step back. Today the refusal hides part of this: after three probes the data stops. Without the refusal and with nothing else changed, those records would be stored out of order while each claims to be right to a tenth of a second.

**What makes events orderable is a stable offset, not a small one.** [FACT, prototype] A clock five minutes off and steady is corrected to within 0.2 ms. A clock that is set, or drifts, or is read through a delay is the problem, as O-4 says.

## 3. The laws

| # | Law | Kind |
|---|---|---|
| L-1 | Forge never states a wrong order. It says one event came first only when their margins do not overlap; wherever it presents records in order (a read route, a view, a data product), it says where the order is not certain. | never |
| L-2 | The true time of a value lies within its stored time plus or minus its margin, for every clock whose rate stays within the declared drift bound (§5.2). | always |
| L-3 | No value is delivered as a record, and no write is made, before its clock has been read; a connection whose clock cannot be read delivers nothing (the signed O-4). | never |
| L-4 | A clock that cannot keep its values reliable at its class is shown, with the measured margin and its cause, on the connection's status, the module's health and the API, and the alarm is raised at once. It is never silent and it stops nothing. | always |
| L-5 | The hub's gate on a module's clock is unchanged (FB-390). | always |
| L-6 | No value is lost for its clock's sake (O-6), and a value whose time is not reliable for sequence is never presented as reliable: its record says so, and every part that orders, curates or shows records (curation's quality dimension of clock agreement, FB-091; a data product; a forge-display view) carries the mark through. | always |

## 4. Three shapes, and the choice

- **A. Change what the gate stops.** Keep the weighted mean and today's margin; out of tolerance stops nothing and is marked. It keeps the wrong measure (the size of the offset, not its stability), and every fault of §2 with it. Rejected.
- **B. A live clock model.** One model per clock answers at any moment with an offset and a margin, from the last eight readings, with a step held until the next reading confirms it; a value is corrected as it is read. This was the first draft. An adversarial review (2026-11-30, three reviewers, each finding rerun before it counted) broke it: a clock set between two readings stored every value in the gap wrong by the whole step with a margin of milliseconds (up to 2,141 wrong orders); its step rule never fired; a value delivered late was corrected by the offset at delivery, not at its stamp (up to 6,234 wrong orders); a server whose clock time is refreshed once a second, and an NTP slew at 500 parts per million, both broke the margin. [FACT] The root: at the moment a value is read, Forge cannot know whether the clock stepped since its last reading. No live estimate can be honest about that.
- **C. Judge each value between the readings around it.** A value is corrected and judged only once a reading of its clock taken after the value arrived exists. The reading before it and the reading after it bound the clock across the value; if the two agree within what the clock can drift, the value gets an honest margin and is reliable; if they disagree, something happened between them, and the value is kept with a margin that covers both, marked not reliable.

**C is chosen.** [PROPOSED] It is the only one of the three that holds L-1 and L-2 without assuming anything about the moments between readings. On every case the reviewers built, twelve clock behaviours at readings every 1 s, 5 s and 30 s, C stored no value outside its margin and put no pair in the wrong order. [FACT, prototype]

| The controller's clock | B: wrong orders | C: wrong orders | C: share reliable |
|---|---|---|---|
| Steady, 0.3 s behind or 5 minutes ahead | 0 | 0 | 100% |
| Set an hour forward between readings | up to 2,141 | 0 | 96 to 100% |
| Set 5 s back | up to 174 | 0 | 96 to 99% |
| Set an hour back | not run | 0 | 33%: its stamps repeat for an hour |
| NTP slewing at 500 ppm | margin false | 0 | 100% |
| Values arriving 2 minutes late across a step | up to 6,234 | 0 | 94 to 97% |
| Server's clock time refreshed once a second (FB-401) | up to 1,000 | 0 | 0%, shown as a fault |

The cost of C is time: a record waits for the next reading of its clock, half a reading interval on average. Live values (a screen, the tag registry) are not delayed.

## 5. The design [PROPOSED]

### 5.1 A reading

A reading is one exchange with the clock that stamps the values: Forge's time when the request left, the clock's time, Forge's time when the answer came. Its own uncertainty is half the round trip plus the granularity of the time the server gives. The granularity is measured when the connection is made, by a short burst of reads: a server whose `CurrentTime` is refreshed once a second gives readings good to a second, not to half a millisecond (FB-401). The probe gives two readings, its `CurrentTime` and its response's header time; the finer is used. A held Publish response is honest within its own half round trip, and so wide that it adds nothing: it is not used (FB-406).

### 5.2 A value, judged between two readings

- A value carries the stamp the clock gave it and the time it reached the module, in Forge's time. It waits for the first reading taken after it arrived: after a clock is set back, a stamp can look older than the last reading and still be newer, so the wait is in Forge's time, never in the controller's.
- The readings whose span of controller time holds the stamp are the candidates. The value's offset lies within the span of the two readings' windows: each reading's uncertainty, widened by the drift bound times the distance from that reading. The span, not where the two windows overlap: the overlap holds only for a clock that ran on without a step between the readings, and a step smaller than the readings' own uncertainty cannot be seen (with a coarse server, up to the sum of their granularities). Whichever side of an unseen step the value fell, the span holds it. (Found while proving the design, 2026-12-01: the overlap rule stored a value 0.4 s wrong with a margin of 0.9 ms on a coarse server. On a good server the span is about 1 ms where the overlap was 0.5 ms.)
- Two readings that do not agree mean the clock was set, slewed faster than the bound, or misread between them; more than one candidate means the clock was set back and repeated its own times. The value is kept with a margin that covers every candidate, and marked not reliable.
- **The drift bound is 500 parts per million**, NTP's own limit on how fast it slews a clock (RFC 5905, Appendix A: `MAXFREQ 500e-6`). A tighter bound only by declaration, for a clock known to be disciplined more tightly. With the span, the bound decides what counts as a step, not whether a margin is honest: read every 30 s, a clock slewed at 500 ppm is reliable at a 500 ppm bound and taken for a clock that was set at 100 ppm, a fault that is not there; read every second, as by default, it moves inside the readings' own uncertainty and any bound sees it steady. [FACT, test]
- A value is **reliable for sequence** when it has one candidate, its readings agree, and the clock's margin is within its class. The sampling bound (§5.4) is not part of that test: it is how long ago the value may have changed, not a fault of the clock, and it is part of the margin stored with the value, so ordering (L-1) takes it into account. Two polled values 50 ms apart with a 100 ms bound are "too close to tell" while both are reliable.

### 5.3 Which clock a value is judged by

A value is judged by the clock that stamped it, and only that clock's readings count. A clock is measured only where something reads it: a server's own clock through the probe and the tap; a PLC's clock only where it is read (a Logix `WallClockTime`, an S7 clock), which no reader does yet. A connection declared `device` with nothing that reads the device's clock is refused when it is configured, with that cause, as the signed P-4 already requires (FB-414). One place names a connection's clock, read by the module and the record builder alike (FB-407).

### 5.4 The sampling bound

A value polled by a gateway can be as old as the gateway's scan, whatever forge-ot's scan class says. The bound is the gateway's real scan for that connection: declared with the connection, and checked against the spacing of the stamps the gateway sends; a declaration the stamps contradict is shown (FB-415).

### 5.5 Conditions, a closed list

| Condition | When | What happens |
|---|---|---|
| `UNREAD` | the clock has not been read yet | nothing is delivered as a record and nothing is written; the first reading is made before the subscription starts (L-3, FB-412) |
| `STEADY` | the last readings agree and give margins within the class | records delivered, reliable for sequence |
| `WIDE` | the readings disagree, or give margins wider than the class (a clock set, slewed or jittering; a server whose clock time is coarse; readings too far apart for the class) | a fault (O-5): shown and alarmed at once with the measured margin and why it is wide, until it is fixed (L-4); records still delivered, with their true margin, marked not reliable (O-6, L-6) |
| `UNREADABLE` | three probes in a row without a time, whatever kept it from coming: no value, a timeout, an error (FB-411) | nothing delivered, as today (the signed O-4) |

`CLOCK_OUT_OF_TOLERANCE` leaves forge-ot; the hub's link keeps it (L-5, FB-390). A probe that fails on a running connection counts toward `UNREADABLE`; the liveness restart of FB-070 stays for a session that has gone, and is told apart from a clock that will not answer.

### 5.6 What a record carries

`source_time` corrected by the offset of §5.2; `source_time_as_sent`; `source_offset_seconds`; `source_uncertainty_seconds` = the margin plus the sampling bound; `time_quality.synchronized` = reliable for sequence (not the raw offset, FB-410); `time_quality.accuracy_class` = the class it was judged against. These are the signed P-3 fields; none is added, and the record store of FB-374 keeps all of them.

### 5.7 Reading records back in order

A list of records in time order is a statement of order (L-1). `GET /v1/records` keeps its order by corrected time and marks each record whose place before the next is not certain (their margins overlap) and each record not reliable for sequence; `GET /v1/records/latest` names every record that could be the newest, not one chosen among them. Views and data products follow the same rule when they are built (L-6).

### 5.8 The time contract's entry for a connection

The connection's entry gains the measured values beside the declared ones: the offset, the margin, the drift, the condition and since when, the last step and its size, the granularity of its readings, and the reading interval in force. Measured, never written into a spec (O-2). In forge-ot's status and the API at once, and on the hub's side through the module's health report: a repeated message on the proto's `AdapterHealth`, one entry per clock, added on the owner's word (O-9); the Python, Go and bridge models carry it.

### 5.9 Live values

The tag registry, the i3X routes and a screen show a value as it arrives, with its clock's condition beside it; a value whose clock is `UNREAD` or `UNREADABLE` is shown with that, never as if its time were good (FB-413).

### 5.10 Writes and interlocks

O-7: a write to a controller whose clock is `WIDE` is reviewed and written as usual, and its audit record carries the mark; an interlock whose check tag is on such a controller reads the live value and guards as usual (FB-408). A write to a controller whose clock is `UNREAD` or `UNREADABLE` is refused with that cause (L-3). Nothing on the write path judges by the controller's clock: the review's expiry and a command's deadline run on Forge's clock.

### 5.11 The reading interval

The interval decides two things: how long a record waits (half the interval, on average) and how wide a margin the drift bound allows (500 ppm over half the interval: 7.5 ms at 30 s, 0.25 ms at 1 s, against T0's 10 ms). The interval stays the operator's runtime setting (signed Q-4), and the status says what margin it gives against the class. The default is 1 s (O-8).

## 6. The cases

| Case | What it changed |
|---|---|
| Scale | One series of readings per clock, kept for as long as a value can arrive late (the module link's outbox bound); a hundred controllers read once a second is a hundred small reads a second. |
| Change while in use | The interval changes at runtime; values already waiting are judged by the readings that come. A class changed in a spec applies to the next judgement. |
| A hub cut off | Unaffected: values are judged in the module, where stamp and clock meet (signed P-10). The judged records then wait on the link as any record does. |
| No person acting | Nothing waits on a person: every value is judged by the next reading. The alarm tells a person. |
| Failure and recovery | A restart of the module starts every clock `UNREAD`: nothing is delivered until it is read again. Values that were waiting are lost with the process, as anything the module holds is today (FB-383). |
| Renaming and migration | No stored field changes. A record stored before this change carries today's margin and mark; it is not rewritten. |
| Before it is complete | Until it is built the refusal stands; there is no switch and no half state. |
| The wrong thing made impossible | A record cannot be built before its value is judged; a condition is one of four; a `device` declaration needs a reader. |
| What it pins | The fields are the signed P-3 fields. The drift bound and the burst that measures granularity are settings, changed by measurement. |
| How it is known to hold | §7. |

## 7. How it is known to hold

- **L-1 and L-2, exhaustively, on the real code:** every sequence of readings and values in a bound, from clocks steady, drifting, slewed, set forward, set back, coarse, and read late, against a truth model that knows each clock's offset at every instant. After every value: its margin holds the truth (L-2); for two clocks, no pair is ordered wrongly (L-1). Broken versions must each be caught: design B (a live estimate); C waiting in the controller's time; C taking the first candidate only; C with the overlap of two readings in place of their span; and a coarse server taken as fine. A project skill `verify-clock-judgement` says how to run it.
- **On real servers:** the sample site's simulated machine, its clock offset, slewed and set during a run; and, when one is in reach, a commercial OPC UA server and gateway, to measure the granularity of their clock time and the hold of a Publish.
- **On the line:** a stage of the line's check runs two simulated machines whose clocks differ, one of them set during the run, and holds L-1 on the records the hub stores and gives back.

## 8. What else changes

- **Governed:** the FACTS schema's wording of `fail_closed` and of the class (v0.3.0, lines 651, 723, 725 to 728, 785) and the FMTS schema (`fail_closed`, lines 475 to 487, 748, 819 to 871) are releases whose hashes the owner approves; forge-ot's FMTS spec (line 92) and whether the nine approved FACTS specs need re-stamping are found before the release, not after.
- **Code that encodes the rule:** `adapter.proto` line 91 (`fail_closed`, "must be true"), the Python and Go adapter models (`fail_closed: Literal[True]` and its docstring), the description of `AdapterHealth.refusals`, the FACTS runner's check (`facts_runner.py` line 1405), the metric `forge.clock.out_of_tolerance` (it counts the raw offset, so it would count a clock corrected exactly; described in `FOTS.md` line 69), and the line's check (`controller_differences`).
- **Signed records,** amended with a dated note on the owner's word: `one-clock-ot-source-time.md` §1 round 2, P-2, P-5, P-7, §6 step 5, Q-4, and its pointer to the clock-discipline document (FB-409); `forge-module-requirements.md` P-3 and M-5; `process-control-framework.md` line 187.
- **Documents:** `CLAUDE.md` (the one-clock rule), `forge-hub/docs/clock-discipline.md`, `docs/VISION.md`, `docs/ROADMAP.md`, `docs/WHERE-WE-ARE.md`, `forge-core/docs/fxts/FACTS.md`, `FMTS.md` and `FOTS.md`, and both tracks of the tutorial.

## 9. Questions for the owner

Asked one at a time, each with a recommendation.

- **Q-0.** Answered 2026-11-30 (O-6): kept, corrected and stored with their true margin, and marked not reliable for sequence until the clock is fixed.
- **Q-1.** Answered 2026-12-01 (O-7): writes go through, marked; interlocks guard as usual; no write to a controller whose clock is unread or unreadable.
- **Q-2.** Answered 2026-12-01 (O-8): 1 s by default, an operator setting per connection as before.
- **Q-3.** Answered 2026-12-01 (O-9): added to the proto's `AdapterHealth` now.

## 10. Amendment of 2026-12-02: when a clock in fault is alarmed (L-4)

**Status:** approved by reh3376 on 2026-12-02. The owner answered decision 5 of `docs/decisions/objective-and-order-of-work.md`: "Amend the law's timing." Everything above stands as signed, except L-4's last clause and the word "alarmed" in O-2, as said here.

**[FACT]** In the running hub nothing raises this alarm. forge-ot has the code and is handed no alarm engine; the hub's engine has nothing that raises an alarm (FB-115, FB-432). The fault itself has never been silent: it is on the connection's status, the module's health and the API at once.

- **L-4, as amended:** a clock that cannot keep its values reliable at its class is shown, with the measured margin and its cause, on the connection's status, the module's health and the API, at once. It is alarmed once the hub's alarm pipeline exists, where it is the first alarm definition, raised by the module at its origin. It is never silent and it stops nothing. No stop-gap is built in the meantime.
- **The prevention upstream.** **[FACT]** The one-clock record's P-1 already requires every module host, OPC UA server host and PLC to take its time from its hub or from a grandmaster disciplined by GNSS, and Forge to read the device's own reported synchronisation state. Nothing checks it yet (FB-119), and the discussion of how a site keeps it is FB-421, held right after the line's step 8 (the owner, 2026-12-02). This record's judgement is what Forge does about a clock that differs all the same; it does not replace P-1.
- **O-9 is unchanged here.** `docs/decisions/objective-and-order-of-work.md` proposes that the module's report of each clock's condition to the hub is built with the alarm pipeline, where it is the source of a device's alarm; its timing ("Add it to the proto now") stands until the owner's word.

## 11. Amendment of 2026-12-04: when the module reports each clock's condition to the hub (O-9)

**Status:** approved by reh3376 on 2026-12-04. Asked when forge-ot starts reporting each controller clock's condition to the hub in its health report, the owner answered: "With the alarm pipeline."

- **O-9's content stands as signed:** the measured part of each connection's time contract travels to the hub in the module's health report, an addition to the proto's `AdapterHealth`, one entry per clock a module reads.
- **O-9's timing, as amended:** it is built with the hub's alarm pipeline, first after the line, where it is the source of a device's alarm (`docs/decisions/unreliable-data-alerts.md` §8). "Add it to the proto now" no longer holds. Nothing on the line reads the report: a figure takes each input's reason from its record.
- **Until then** the condition of each clock is on forge-ot's status and the API, at once, as §10 says of a clock in fault. A controller in fault that sends no values is visible there and not on the hub's own status.

