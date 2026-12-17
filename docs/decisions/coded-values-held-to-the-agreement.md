# Coded values held to the agreement — design record (FB-428)

**Status:** approved by reh3376 on 2026-12-17 (FB-428), in the owner's words: "docs/decisions/coded-values-held-to-the-agreement.md reviewed and approved"; the status line was set on that word. Designed at gate 1 on the owner's answer `+design` (2026-12-16). The owner confirmed the problem as restated (§1) on 2026-12-16 and answered Q-1 to Q-3 one at a time the same day (§12). Built in two parts on the owner's `go`: the first merged on 2026-12-17 (PR 255), the second built the same day. What the build and its review settled is in §10, choices 8 to 21. The owner approved the hash of `admission-refusals` with its new entry and the hash of release 1.1.0 on 2026-12-17. What is tagged [PROPOSED] is Claude's design, approved with the record.
**Participants:** reh3376 (owner, decides and signs), Claude (researches, proposes)

Every statement is tagged **[OWNER]**, **[FACT]** (what the code or a signed record shows, read or run on 2026-12-16 at `58efa961`) or **[PROPOSED]**. A measurement says what it was run on.

---

## 1. What the owner asked for

**[OWNER]** The primary objective's record (`docs/decisions/objective-and-order-of-work.md`, A-24, signed 2026-12-03), item 5 (§5): "a coded value outside the agreed release is refused where it enters, with its cause (measured: refusing an undefined quality or tier breaks no test)". Its law C-2: "A coded value outside the agreed release never becomes a stored value." Its test 2: "A code that crosses the wire comes from a governed list." And the owner on 2026-12-02: "There should be NO unknown reasons. The reasons should be defined in the FxTS spec version."

**[OWNER]** The goal as restated and confirmed on 2026-12-16 ("Yes, that is it"): every coded value a module sends is held to the contract release it agreed at Register; a value outside it never becomes a stored value, is refused with a named cause shown on the hub and the module, and the refused record stays with its module (reported, not lost) until the cause is removed; each list is governed, versioned with the release and approved by the owner. The problem: an unknown or missing quality is stored as GOOD, seventeen coded fields have no list, and nothing uses the agreed release after Register.

The confirmation went past the signed sentence in one place, the record that "stays with its module"; the owner's answer to Q-1 (§12) settles that part: it is counted and shown now, and held with the durable buffer (FB-386).

## 2. What exists today

**[FACT]** Only three fields of the contract are enums: `RecordValue.quality`, `AdapterManifest.tier` and `AdapterHealth.state`. Both forms a value enters by read an unset or unknown one as a trusted value: `forge-core/src/python/forge_core/link/proto_bridge.py` (quality as GOOD, tier as OT, state as REGISTERED) and `serialization.py` (the same, and a quality spelled as a word, `"BAD"` included, as GOOD). The record model itself defaults a quality to GOOD (`models/contextual_record.py`), and so does the record table's column (migration 006). Measured with a snippet: an unset quality, and the number 99, each arrive as GOOD.

**[FACT]** Of the seventeen string fields FB-428 names, ten are already refused when they hold an unknown non-empty value, by a type compiled into the code: the time governance's five fields and the connection's three (from the one-clock record P-7 and P-8), `TimeQuality.accuracy_class` and `RecordTimestamp.source_clock` (a pattern). The manifest's `type`, `protocol` and `output_format` are free text in the model and held equal to the module's approved FACTS spec at admission (D-18 AD-3). `RecordValue.data_type`, `TagDescriptor.data_type`, `RecordContext.operating_mode` and `RecordContext.event_type` are free text and checked nowhere. The review found two more: `AdapterManifest.auth_methods` is not held to the spec, and a key of `RecordContext.extra` that names a field is lifted into that field after the wire field was read.

**[FACT]** Release 1.0.0 carries four fields by governed lists: the presented kind, the Register answer's cause and reaction, and `TimeQuality.doubt`. `Release.carried` (`forge-core/src/python/forge_core/releases.py`) answers which values a field may hold; its one caller is the kind check at admission. `TimeQuality.doubt` is held to the list compiled into the image, not to the agreed release. No converter is given a release.

**[FACT]** A record the hub cannot convert at the gRPC Ingest door ends the whole stream as INTERNAL with no cause; the module's link puts the batch back at the front and sends it again without end (FB-441). Three other paths drop a record while the batch is answered as taken: a record naming another module, a schema reference not declared, and a record the store refuses.

**[FACT]** Reach. No sender that runs today sends an unset or unknown quality, tier or state: every Python sender builds its records from the same models, whose maps to the wire are complete, and every manifest in the tree sets its type, tier and output format equal to its spec. The states become reachable with a module not built from this tree's models (the Go SDK, the line's step 4) or a module and a hub on different releases.

## 3. The design [PROPOSED]

### 3.1 Who defines a coded value

On the owner's answer to Q-2:
- **Shared codes,** which mean the same for every module, are defined by the contract release the two sides agreed: an enum's members (never its zero member, `UNSPECIFIED`) and the values of the governed list the release carries for a field. In this item: quality, tier, state and the time doubt; the kind and the causes already are.
- **A module's own codes** are declared in its approved spec, and admission holds the module to them, as it already does for its type, protocol, record format and time governance. Event types and operating modes go there (FB-530).
- **Codes not yet placed** each get their own item: a value's data type (FB-531); the sets compiled from the one-clock record (accuracy class, tolerance class and the rest, and the form of a source clock, FB-532); the auth methods (FB-533).

### 3.2 No value is read into an unset field

No form substitutes a value for an unset or unknown code. An unset or unknown quality, tier or state is refused with its cause. The two forms read an absent field the same way and neither fills one in: an absent type or record format stays absent and is then held to the spec like any other value; an absent capability is not granted; an unset data type stays unset. The record model has no default quality. The record table's default goes (migration 016); every writer already writes a quality. `accuracy_class` keeps `unspecified` for "not stated", the one-clock record's own word for it (D-9 P-3), which trusts nothing.

### 3.3 Each side keeps its agreement

- **One check, read from the agreed release.** One function in forge-core holds a record or a manifest to a release: each enum field is a member the release defines, and each carried field holds a value of its list. It reads the record as built, after the `extra` lift. The module and the hub call the same function, so with the same release they cannot disagree.
- **The module's side, where the value first arises.** Before a record leaves the module (the client every Python sender uses, so `ModuleLink` and the older `GrpcTransportAdapter` alike) it is held to the agreed release. A record that fails is not sent. The module counts it by cause and shows it on its status and its health (D-12 M-5, M-7). It is not held for later; holding is FB-386's (Q-1). The link's accounting gains the term: offered = sent + waiting + dropped + withheld (the link's waiting count includes what is in flight).
- **The hub's door, the second check, fail closed.** A value outside the agreed release that still arrives is a module that did not keep its agreement. The hub refuses the stream with the cause `value-not-in-release`, FAILED_PRECONDITION and the cause in the trailer, as it refuses a stream for a clock. The record is never stored. The cause is counted and shown on the hub's status and the module's health, with the field and the value as shown. Its reaction is `stop`: the module stops and waits for an operator (D-15 Q-13). The same holds at the in-process door.
- **One cause in the one list.** `value-not-in-release` is a new entry of the existing wire list `admission-refusals`, whose description already covers "a request for one, at any door" (D-15 Q-13: "One list"). Release 1.1.0 freezes the list with it. The proto does not change.
- **The hub tells only causes the session's release carries.** Whether a release carries the cause is read from the release (`Release.carried`), never named in code. In a session agreed on release 1.0.0, which does not carry it, such a record ends the stream as an unreadable record does today (FB-441). Only this tree before this change holds 1.0.0 alone.

### 3.4 The other doors

- **The hub's pulls** (collect, backfill, subscriptions) read records with the same check, against the agreement of the module's admission in this process. A refused record is not stored. The refusal is named and noted under the pull's own door, on the hub, and answered as a refusal, not as a transport fault; the pull ends at that record, as it does for any record it cannot read (taking the good records around it is FB-441's). The module is not told (a pull has no answer to it) and no longer holds the record: it is a counted loss, the same as today's for a record a pull cannot store (FB-394).
- **The write readback** (Q-3): a readback the hub cannot take never changes the write's outcome. The write is reported as the module answered it, with "readback not taken" and its cause beside it, and counted. Nothing else on the write path changes.
- **The hub's Health answer, read by the module:** a state the module cannot read is shown as not read, and the time exchange in the same answer is still completed, so the module's clock is not judged for it.
- **The curation route** holds the records it is given to the named module's agreed release; a record without a quality is refused with its cause.

### 3.5 Nothing can be added without a rule

- A table in forge-core classifies every string and enum field of the record, the manifest and the answers: held to the release, held to the module's spec, compiled from a signed record, an identifier, free text, or not yet placed (with its backlog id). A tree test walks the newest release's proto and fails on a field with no entry, and on an entry for no field. A key of a map field that names a field is read by that field's rule.
- A tree test holds every enum to the same members in every release in the tree. When a release first adds a member, it fails and names what to build: enum values by release.
- A one-reader test fails on any conversion of a record, a manifest or a health outside the reader, as `tests/c14n/test_one_reader.py` does for the hash form.

## 4. Shapes weighed

| Shape | What it is | Why |
|---|---|---|
| **A: the hub refuses each record and tells the module** | An addition to the Ingest answer names each refused record with its cause; the module holds refused records and offers them again after a new agreement | Rejected after the review (§8): a second list of causes against D-15 Q-13's "One list"; an in-memory shelf that cannot keep "not lost"; re-offering pushes live records out of a full outbox and breaks the link's proven order; worse than today on a 1.0.0 session; and the answer of one refused record is FB-441's and FB-270's, past the signed sentence |
| **B: each side keeps its agreement (chosen)** | The module checks before it sends; the hub's door is the fail-closed second check; one cause in the one list; no proto change | Stops the value where it first arises (A-24 test 3) with the rule D-15 Q-3 already signs ("Each side uses only what both named"); costs only the module that breaks its agreement |
| **At another layer: validation rules in the proto** | Constraint annotations compiled from the proto files | Rejected: the values are data of a release (D-18 AD-12: "a release of data, not a change to the decision"), and it is a new dependency |
| **Reuse** | | `Release.carried`, the wire list `admission-refusals`, the clock refusal's FAILED_PRECONDITION with the cause in the trailer, and the conversion functions all exist and are reused |

## 5. What it costs

**[FACT]** Measured on 2026-12-16 on the owner's Mac (Python 3.14.3): converting one record at the gRPC door takes 24 to 28 microseconds today (the record is built twice); seven membership checks take 0.29 microseconds, about 1 %. A batch of 100 takes 2.4 to 2.8 ms; the check adds about 0.03 ms. The same on the module's side. At a hundred times the rate the conversion is the cost, not the check. The counts are bounded by the list. Removing the three trusted defaults broke no test of the suite (8,707 passed on a scratch copy; the 29 failures are the copy's own and fail on an unchanged copy too). Removing the model's default quality touches 23 test call sites in 14 files and no source.

**[FACT]** As built, measured on 2026-12-17 on the same machine: the check adds about 1.5 microseconds a record at the hub's gRPC door when the record carries no time doubt and about 4 when it carries one (the door reads each record twice), on about 27 for the two reads; on the module it is under 1. The first build cost about 11 a record at the hub, because it asked the release for a field's values again for each record; the gate-2 review measured it, and the values are now kept for a release and a plain path is read directly. End to end over gRPC a batch of 100 takes between 17 and 25 ms from one run to the next, which is more than the check changes it.

## 6. The cases

1. **Scale:** above. Nothing grows per record.
2. **Change while in use:** an agreement changes only at Register. A hub upgraded to hold 1.1.0 agrees 1.1.0 with a module that holds it, and 1.0.0 with one that does not; each side checks against that one release.
3. **A hub cut off:** nothing here is kept. The counts restart with the process and are of HS-6's third kind; that they do not say since when is FB-528.
4. **No person is acting:** a module stopped for `value-not-in-release` waits for an operator and makes no call in a loop.
5. **Failure and recovery:** a stream refused after earlier batches of it were stored leaves those stored; when the module sends the stream again a value read again can be stored twice (FB-510, already so for every refusal mid-stream). A module fixed and restarted registers and is decided afresh.
6. **Renaming and migration:** release 1.1.0 is an addition. Migration 016 drops a column default and changes no row. A hub rolled back to an image that holds 1.0.0 only agrees 1.0.0 with every module. Rows stored under a release that adds a member cannot be read by an image without it (FB-535); none does yet.
7. **Before it is complete:** C-2 holds for the shared codes and the manifest's fields. A module's own codes and the data type are free text until FB-530 and FB-531, and the sets compiled from the one-clock record are held by the image, not the release, until FB-532. The record and the proof skill say so.
8. **The wrong thing made impossible:** an unset code read as a value is gone at every door. A coded field cannot be added without a rule, and a door cannot skip the reader (§3.5).
9. **What it pins:** the cause's name on the wire (the owner's). The classification table, in code, which moves to data when a module's spec declares its codes (FB-530). The check's cases are written so a vectors file can be generated from them for the Go SDK's own check (FB-017).
10. **How it is known to hold:** §7.

## 7. The laws, and how each is proved [PROPOSED]

| Law | Statement | Proof |
|---|---|---|
| H-1 never | A value outside the agreed release becomes a stored value or admits a module | every field with a rule, by every value its release defines, one it does not, and none, at every door: Register, gRPC Ingest, in process, the three pulls, the readback, the curation route; exhaustive, on the real doors |
| H-2 always | What the module's check passes, the hub's check passes, and what it refuses, the hub refuses | the same set, both sides, against each release in the tree |
| H-3 never | A door reads an unset or unknown code as a value | the classification test and the one-reader test (§3.5), and a broken reader for each door that must be caught |
| H-4 always | A refusal names `value-not-in-release`: the cause in the trailer (which carries the cause alone), and the cause with the field on the hub's status, on the module's health and on its link's status; it is told only in a session whose release carries the cause | the H-1 runs, read at each place |
| H-5 always | A readback the hub cannot take leaves the write's outcome as the module answered it | every readback the H-1 set holds, through the real channel and dispatcher |
| H-6 always | The link's accounting holds with the new term | `verify-module-link`'s exhaustive check, extended |

A new proof skill, `verify-coded-values`, covers H-1 to H-5. `verify-module-link`, `verify-admission` and `verify-contract-release` are brought along.

## 8. What the adversaries found

Three adversaries attacked shape A on 2026-12-16 (the protocol of one refused record; the definition and the doors; honest senders and the signed records): 11, 12 and 9 findings, each shown on the real code or quoted from a signed record. Shape B is the result. What shape B kept from them:
- The write readback: a readback the reader refuses turns a done write into a failed write (shown with a stand-in module) (§3.4, Q-3).
- Defaults the draft missed: the data type, the auth methods, an absent capability claimed on the in-process form, the record table's default (§3.2, FB-533).
- A field's value can come in through `extra` and be lifted past the field's rule (§3.3, FB-530).
- The tree tests would miss an unclassified field, the maps, and a door that skips the reader (§3.5).
- A Health answer dropped whole would take its time with it and get the module refused for its clock (§3.4).
- The curation route reads an absent quality as GOOD and stores the result (§3.4).
- The hub must tell a session only causes its release carries (§3.3).
- The pulls hand records over; the module does not keep them (§3.4).
Their findings on the per-record answer, the shelf and the oversized record are written to FB-441, FB-270, FB-386 and FB-534 (§11).

The second part as built was attacked on 2026-12-17 by three adversaries and a blast-radius pass. No honest sender was changed: the real hub and nine real modules in separate processes, in 21 pairings of the code before and after and of the releases each held, stored every record identically, with nothing withheld and no stream refused; and 160 writes through the old and the new code each reached the module once and were answered as the module answered. They found, and the build closed, each with a test that failed first: a refused pull kept the module's callback and left its stream open, so the module went on handing over records nobody read (choice 18); the check cost about a tenth of a record's way through the door (§5); the refusal said nothing of the stream was stored when earlier batches were (19); a refused module was shown healthy (20); a second goodbye in a narrow window (21); and three gaps in the proofs (no test paired a hub that holds 1.1.0 with a module that holds 1.0.0 alone; the link's proof skill left the real client's check out of its command; the check's table was remembered by its address).

## 9. The limits, said plainly

- C-2 is met in part until FB-530, FB-531 and FB-532 (§6, 7).
- A record the module's check withholds is counted and shown, not delivered later, until FB-386.
- A refused pulled record is a counted loss, as a record a pull cannot store is today (FB-394).
- In a session on release 1.0.0 the hub's second check ends the stream without a cause, as today (FB-441).
- The counts restart with the hub (FB-528).
- A subscription the hub opened on a module is not ended by that module's goodbye, and one ended by a refusal keeps what it had buffered until it is deleted (FB-394).
- A hub that agrees a release the module did not offer is a state the admission laws rule out; the module refuses it and stops, and nothing more is built for it.

## 10. Choices made, for the owner to read before signing [PROPOSED]

1. The cause is one entry of `admission-refusals`, with the reaction `stop`, and not a list of its own.
2. Its name, `value-not-in-release` (it crosses the wire; the owner may rename it when signing).
3. The check is one function both sides call, in forge-core.
4. The module's check sits in the client every Python sender uses.
5. The record table's default quality goes in this item (migration 016).
6. `unspecified` stays as the word for an accuracy class not stated.
7. The classification table is code held by a test, until a module's spec declares its own codes.

Settled by the trace and the build of the second part (2026-12-17):

8. **Stop means goodbye.** A module told to stop while it holds a session says goodbye (D-15 T-8: "a module that stops says goodbye"), so the hub ends the session and the admission; the link then holds no session and shows no agreement while it waits for an operator.
9. The cause sits in `admission-refusals` before `not-admitted`, and the list's description says its last two entries are named at a request, not by the decision.
10. Whether a session's release carries the cause is read from the field that carries that list, `forge.v1.RegisterResponse.cause`; the stream's trailer has no field of its own.
11. A refused stream takes nothing: what it had buffered is cleared, as a clock refusal clears it.
12. At a pull the refusal is named and the pull ends at it (§3.4); skipping it and taking the rest is FB-441's.
13. At the curation route one refused record refuses the whole request; a record that names two modules is held to the agreed release of each; when the named module's release does not carry the cause, the record is answered as one the route cannot read, and the cause is not named.
14. A hub that accepts a Register with no agreed release (the bare test servicer) leaves the module nothing to hold to: the check is not applied and the status says so. The real hub never does (law C-1).
15. The module reads its releases once, to offer them, and finds the agreed one in that same reading.
16. The dispatcher looks up the module's agreed release for every write, so a write made by forge-ot's changeover reads its readback under the agreement as the write route's does. A readback never changes a write's outcome.
17. The module's check never lets an error out of the request stream: a record it could not show to be within its agreement is withheld and says why.

Settled by the gate-2 review of the second part (2026-12-17):

18. When the hub stops reading a pull, for any reason, it ends the call, so the module's stream ends with it; the module's callback is kept.
19. A refusal says what is true of its stream: nothing of it stored when nothing was, and how many of its records were stored before the refused one when earlier batches were (FB-510).
20. While a refusal of this kind is in force the module's health on the hub is degraded, as it is for its clock; a later stream the hub takes ends it.
21. The link holds no session from the moment it says goodbye, so a close that comes meanwhile says no second one.

## 11. What it does not do, and what was found on the way

Not in it: telling a module which one record of a batch was refused while the rest stands (FB-441, FB-270); holding a record for later delivery (FB-386); a module's own codes (FB-530); the data type (FB-531); the sets compiled from the one-clock record (FB-532); the auth methods (FB-533); the interim bridge.

Written to the backlog: FB-530 to FB-536; notes on FB-441, FB-270, FB-386, FB-394 and FB-392.

## 12. What only the owner decides, one at a time

- **Q-1** (2026-12-16), what a module does with a record the agreed release cannot carry. **[OWNER]** "Count and show it; hold with FB-386": the record is not sent; the module counts it by cause and shows it on its health; holding it for later delivery is designed and built with the durable buffer.
- **Q-2** (2026-12-16), where a module-specific set of codes is defined. **[OWNER]** "In the module's own spec": shared codes are defined by the contract release; a module's own codes are declared in its approved spec, and admission holds the module to them; a new event type is a new spec version of that module. This item closes the shared codes; event types, operating modes and data types each get their own item.
- **Q-3** (2026-12-16), the write readback on the plant write path. **[OWNER]** "Fix it in this item": a readback the hub cannot take never changes the write's outcome; the write is reported done, as the module answered, with "readback not taken" and its cause beside it. Adversaries attack the write path at gate 2.
- **At the build,** each on the owner's word: the hash of `admission-refusals` with its new entry, and the hash of release 1.1.0.
