# Admission: how a hub decides that a module may attach, and how it knows what was approved — design record

**Status: approved by reh3376 on 2026-11-23 as D-18** (the owner: "docs/decisions/approved-spec-register.md reviewed and approved"), as its third draft. Nothing in it is built yet; §9 is the order. Written 2026-11-23 at gate 1 (`+design`) for BACKLOG FB-256, with FB-249 and FB-140. The first draft was attacked by three adversaries, who proved twenty-two findings against it by running the code or quoting the signed records; §4 lists what they changed. The third draft follows the owner's direction of 2026-11-23: "You should be able to sharpen your thought process and find the best path forward on your own. Just keep me informed", and "always consider dynamic design first". So §10 no longer puts design questions to the owner: it states the choice made for each and why, and lists separately the acts that stay the owner's.

Marks: **[OWNER]** the owner's words or decision · **[FACT]** verified, with the path · **[PROPOSED]** Claude's proposal, approved with the record on 2026-11-23 · **[OPEN]** left open.

## 1. The problem

**[OWNER]** confirmed 2026-11-23 ("looks correct to me, approved"): a hub accepts a module only if the module carries a spec that was approved, and a refusal is visible with its cause. The unanswered question underneath is how a hub knows what was approved.

**The attack widened it.** Register is one of five doors, and the other four have no check at all (§3). So the problem is: **there is no one place where a hub decides that a module may attach**, and nothing it could decide from.

## 2. What is already decided

| Decision | Where |
|---|---|
| The hub refuses at Register a module whose spec is missing or not approved, with the cause shown. | D-12 Q-7, step 6 (`forge-module-requirements.md:87, :100, :120`) |
| The approved hash reaches the hub with the manifest: "a contract field to add once, deliberately". Step 6 names the module spec's hash. | D-12 (`:100, :120`) |
| The proto only gains optional additions; both sides ignore unknown fields; both declare what they support at Register, and the hub answers with the limits in force. | D-15 Q-2, Q-3 (`transport-contract.md:36-37`) |
| "Spec not approved" is a cause whose required reaction is that the module stops and waits for an operator. Every cause appears under one name on the module's health and the hub's status. | D-15 Q-13 (`:47`) |
| "Development mode must never be reachable by configuration drift." | D-15 (`:42`) |
| A hub runs only promoted versions: an approver promotes an exact hash; rollback is promoting the previous one; all audited. Approval is per hub. | D-13 B-6, B-9, Q-2, Q-8 (`integration-module-builder.md:40-62`) |
| Forge's own approved things are files; a site's are in its hub's database. | D-16 Q-12, DS-5 (`forge-display.md:189, :261`) |
| One source of truth per datum; "the same data is not stored long-term in two places"; below it a derived copy, never edited locally, with its age visible. Offline verification against the issuer's key. | D-1 R-16, R-18, R-8 |
| Promoted flows and specs travel as the data class `config`: latest wins, "only the newest matters". | `forge-core/contract/lists/data-classes.list.json:129-139` (approved) |
| "Nobody but the owner approves a spec hash", always. | `hard-limits.list.json:51-61` (approved) |
| forge-core is where administrative changes are made and distributed; a hub that is cut off runs on what it last received. | D-17 §11 (`repository-structure.md:333-340`) |

**[OWNER]** 2026-11-23, correcting the first reading of these two rows as a conflict: they are "2 rules with different use cases". "Nobody but the owner approves a spec hash" is a development rule: it governs Forge's own specs, schemas and lists, in this repository. A hub's approver approving what is built on that hub is a production rule: a hub has the autonomy to make decisions like that. So they do not disagree. What is left is that the list's entry, as data, does not say which use it covers (AD-13, §10.2, FB-261).

## 3. What exists

**The doors.** A module becomes known to a hub, or its data enters, in five ways:

| Door | Check today | Proof |
|---|---|---|
| gRPC Register | compares the manifest with the spec file if one is found; a missing spec is a warning; approval is never read | `link/hub_ingest.py:120-166`, `ingest/facts_check.py` |
| REST register and ingest | none: an id with no spec anywhere registers and ingests, with authentication off by default | `api/main.py:418-421, :453-461`; run by an adversary: `200 registered`, `200 accepted` |
| Hub pull: backfill and collect | none | `api/main.py:580, :613` |
| The hosted forge-ot | none: it is put in the registry directly and writes to the pipeline; it never passes the servicer | `api/main.py:256-258` (FB-204) |
| The conformance kit's reference hub | the same servicer as door 1 | `forge_hub/conformance.py:111-116` |

**The check itself, at door 1.** **[FACT]**
- Only the id, the capabilities the spec names, and the schema reference can refuse. Version, type, protocol, tier, record format and context fields differing are warnings. A capability the spec does not mention is not checked. A spec that says `"write": "false"` (a string) admits a manifest that writes. A spec with no hash at all is a warning.
- The module spec is not looked at (FB-140).
- A refusal is one message to the module and one log line. The hub keeps nothing: not on status, health or the API. The module cannot be given a cause: `RegisterResponse` has no field for one. The interim MES bridge retries a refused registration until it succeeds.

**What an approval is.** **[FACT]**
- Two fields in the spec's own JSON, `hash_state` and `approved_by`. The command records whatever name `--by` is given.
- The hash is taken over the spec **without** its `integrity` block. On a real approved spec an adversary changed the approver's name, the approval date and the recorded schema version and hash; it still verified as unmodified (`fxts/shared/runner.py:196-198`).
- A first hash sets the state to "approved" with no approver (`runner.py:366-368`).
- The hash method is a label: `sha256-jcs` and `sha256-c14n-v1` run the same code. Two texts with a duplicated key, or a non-number, hash without complaint.
- Only adapter specs and module specs name a module. A spec that names none, presented under another module's id, passes.

**Where things are.** **[FACT]** The hub finds specs as files under its own root (FB-249). The hub in the shipped image has no database: its registry is in memory (`deploy/docker/Dockerfile.forge:72`, `api/main.py:730`). The schema registry's tables already keep documents by hash (`storage/migrations/versions/009`). Sessions are never removed or expired (`link/hub_server.py:121`).

## 3a. An experiment on the real modules

Every real module's manifest was compared with its own approved spec by the check as it is (2026-11-23, read-only). All nine are accepted today. Under "each field matches or refuses" (AD-3), **four of the nine would be refused**: forge-cmms, forge-wms, forge-nms and forge-integ-erp-netsuite each state context fields in the manifest that differ from the spec's (FB-263). The cause is that the same facts are written in two places. That is why AD-11 makes the spec the declaration, and why step 1 fixes these four before it refuses anything.

## 4. What the attack changed

| First draft | Proven against it | Now |
|---|---|---|
| The design was about Register. | Four other doors have no check; data enters with no registration. | One admission decision that every door goes through (AD-1, AD-2). |
| "Approved" meant "may run". | D-13: a hub runs only promoted versions. | Two facts: approved (by whom) and promoted (here). Only promoted is admitted (AD-4). |
| Import Forge's files into a register in the hub's database. | That stores one document in two places (R-16), and the shipped hub has no database. | One question, "what is promoted here", answered from two sources that each stay the only copy: the files a hub carries, and what was approved on it (AD-5). |
| "Approvals are read as they are today" as step 1. | Today's approval is outside the hash and can be rewritten undetected. | The approval is its own signed record, covering what the hash leaves out (AD-6). No step trusts an unsigned field as an approval. |
| An approval "bound to that module's id". | Most kinds of spec name no module. | The binding is written into the approval record, not inferred from the spec (AD-6). |
| An ordinary withdrawal lets the module run on. | D-15 Q-13: the module stops and waits for an operator. Sessions never end, so "until the next registration" has no bound. | A module whose promoted spec is taken away is refused on each request, with the cause, like a clock refusal (AD-8). |
| A hub's approver may approve; Forge's own stay the owner's. | The approved hard limit says only the owner, always, with no such distinction. | The owner: a development rule and a production rule, two use cases. Two entries in one table of authorities (AD-13). |
| One register for every kind of approved thing. | D-16 already says where screens live. | Dropped. This record covers what a module presents to attach. |
| Changes travel "since a sequence number". | The approved data class says latest wins. | Dropped; travel is not this record's (§11). |
| Silent: a wire change in three copies, four cause names in an approved transport spec, a new governed schema, how a hub knows it is production. | Each is the owner's. | Listed in §10. |

## 5. The proposal

| # | Rule | Mark |
|---|---|---|
| AD-1 | **Admission is one decision in one place:** given a manifest and what the module presents, the hub answers admitted, or refused with a named cause. Nothing else decides it. | [PROPOSED] |
| AD-2 | **Every door goes through it.** gRPC Register, the hosted module's mount, the conformance kit's hub, and for as long as they exist the REST register, REST ingest and hub pull. A module can be put in the registry, and its data can enter, only with an admission in hand. | [PROPOSED]; "a module" is "everything that registers with a hub" (D-12 Q-1) |
| AD-3 | **The manifest is held to the spec, not merely compared with it.** Identity, version, type, protocol, tier, capabilities, schema reference, record format and context fields each either match or refuse. A value is coerced to its type once (`"false"` is not true). A capability the spec does not state is not granted. | D-12 M-2; the value rule of `CLAUDE.md` |
| AD-4 | **A hub admits a module only on a spec that is promoted on that hub.** Approved says someone with the authority accepted an exact content. Promoted says this hub runs it. | D-13 Q-8 |
| AD-5 | **"What is promoted here" is one question with two sources, and each source is the only copy of what it holds:** the files a hub carries for Forge's own modules, and the hub's own store for what was built and approved on it. The hub reads them into one answer when it starts; it does not copy one into the other. | D-16 DS-5; R-16 |
| AD-6 | **An approval is a signed record beside the spec, not a field inside it.** It names the framework, the spec's id and hash, the module it binds, the schema version and hash it was approved against, who approved, with what authority and for which hub, and when. The signature covers all of it. | [PROPOSED]; closes what the hash leaves out |
| AD-7 | **A spec is read strictly before it is hashed:** a duplicated key, a non-number, or an unknown hash method is refused. The method named is the method run. | [PROPOSED] |
| AD-8 | **A refusal is kept, shown and told.** The hub counts it and shows it on status, health and the API under the cause's name. The module is told the cause in the answer. A module refused for its spec stops and waits for an operator; it does not retry in a loop. A module whose spec stops being promoted while it runs is refused on each request from then on. | D-15 Q-13; "no silent failure" |
| AD-9 | **Nothing is admitted until the hub knows what is promoted.** Admission is closed from start until that answer is loaded, and says so. | [PROPOSED]; fail closed |
| AD-11 | **The spec is the declaration; the manifest refers to it.** What a module is and may do (type, tier, capabilities, schema, record format, context fields) is read from its promoted spec. Where the manifest still restates one of these it must match (AD-3); nothing new is added to the manifest that a spec already says. | Experiment, §3a: restating is what drifted |
| AD-12 | **What admission requires is data, not code.** Which kinds of spec a party must present, which fields are held, the causes and the reaction each requires, and the limits in force (for example "a hash is required from contract version N") are read from governed files. Adding a requirement, a cause or a kind of spec is a release of data, not a change to the decision. | A-13, A-19; D-15 Q-3 "the limits in force" |
| AD-13 | **Who may approve what, and where, is data: a table of authorities.** Each entry names an authority, its key, the origin of what it may approve (Forge's own artifacts, or what was built on a named hub) and where its approvals hold. The owner's development rule and a hub's production rule are two entries of this one table, not two code paths. Deciding while cut off (D-17 §11.5), when it is signed, is a third kind of entry. | The owner, 2026-11-23: "2 rules with different use cases" |
| AD-14 | **What is promoted on a hub is one document, the hub's promoted set:** for each spec id, the hashes this hub runs, each with who promoted it, when, and optionally until when. It travels as the data class `config` already says such things travel: whole, newest wins. A hub's first one comes with its deployment. | `data-classes.list.json:129-139`; D-13 Q-8 |
| AD-15 | **Admission is for whatever attaches, by kind.** A module over gRPC, a module the hub hosts, a hub below this one (a hub is a module to its parent, D-15 Q-10). The kinds are a governed list; each kind says what it must present. | D-15 Q-10; A-19 |
| AD-16 | **Each act names its permission and takes a check point:** `governance:spec:approve`, `governance:spec:promote`, `governance:spec:withdraw`. Which roles hold them is decided later (FB-189); a check point not wired to anything is shown as such. | The owner, 2026-11-23, role security built in |
| AD-10 | **There is no switch that turns admission off.** A development hub, the test suite and the conformance kit use the same decision with a promotion that is marked as not for production, which a production hub refuses to load. | D-15 `:42`; the front-loading rule |

## 6. How one admission is decided

```mermaid
stateDiagram-v2
  [*] --> Arrives: a module registers, a hosted module is mounted,\nor data arrives for a module
  Arrives --> Closed: the hub has not yet loaded\nwhat is promoted here
  Closed --> Refused: cause "hub not ready"
  Arrives --> Identified: the manifest is read strictly
  Identified --> Refused: no spec is promoted here for this module\n(cause: no spec, or spec not known here)
  Identified --> Presented: the module presented a hash?
  Presented --> Refused: the hash presented is not the promoted one\n(cause: spec not approved)
  Presented --> RecordChecked: the approval record's signature verifies,\nfor this hub, by an authority it trusts
  RecordChecked --> Refused: it does not (cause: spec not approved)
  RecordChecked --> Held: the manifest is held to the spec
  Held --> Refused: any field differs (cause: manifest does not match)
  Held --> TimeChecked: the clock gate (already built)
  TimeChecked --> Refused: clock out of tolerance
  TimeChecked --> Admitted
  Admitted --> Refused: the spec stops being promoted here\nwhile the module runs
  Refused --> Recorded: counted, with its cause,\non status, health and the API;\nthe module is told and waits
  Admitted --> Recorded
```

## 7. Cases

| # | Case | What happens |
|---|---|---|
| 1 | Scale: thousands of specs at a site | One promoted version per spec id per hub; lookup by id and hash. |
| 2 | A rolling upgrade: old and new instances of one module run together for some minutes | The promoted set may hold more than one hash for a spec id, each optionally with an end time (AD-14), so both run until the old one's time ends; status shows it while it lasts. |
| 3 | A promotion is taken back while the module runs a line | Its requests are refused with the cause, and it waits (AD-8). Its records are not lost once store and forward exists (D-15, FB-164): it holds them and replays when promoted again. Until FB-164 is built they are lost, which is a reason to build that first for any module that feeds a line. |
| 4 | A hub is cut off | It decides from what it holds. A module it has admitted before comes back after a restart. A module whose spec it has never received is refused: "spec not known here". |
| 5 | Nobody is there: a module restarts at night | The answer is local; it comes back. |
| 6 | The hub restarts | Admission is closed until the promoted set is loaded (AD-9). A module that arrives first is refused with "hub not ready" and tries again; that one cause is retried, the spec causes are not. |
| 7 | The hub has no database | Forge's own modules are admitted from the files it carries. Nothing can be approved on that hub, and it says so. |
| 8 | A module built before the hash field existed | It presents nothing. It is admitted by its id, held to the promoted spec, until the hub's limits in force require a hash (AD-12). |
| 9 | The interim MES bridge | Its module spec is not approved (FB-155), and it retries a refusal forever. Under this design it is refused and must stop, until its module spec is approved. That approval is the owner's (§10.2). |
| 10 | The conformance kit | A generated module is a draft; a hub that refuses unapproved specs could never test it. The kit's hub promotes the spec under test as "under conformance test", which no production hub loads (AD-10). |
| 11 | The hosted forge-ot | It is admitted at mount by the same decision (AD-2). If it is refused the hub starts without it and shows why. |
| 12 | A rename: a spec's id, a module's id, the hash method | A new id is a new spec with its own approval. The approval record names its method (AD-7), so a later method does not undo earlier approvals. |
| 13 | The 69 specs approved today | Their approval is a plain field. To be admitted under AD-6 each needs a signed record: one signing by the owner when step 3 is built (§10.2). |
| 14 | Before all of this exists | §9: each step closes doors and never adds a bypass. |

## 8. Laws

Each gets an exhaustive check on the real code and a `verify-*` skill when it is built.

1. **No module is in the registry, and no record of a module is accepted, without an admission.**
2. **An admission is given only on a spec that is promoted on this hub, whose approval record verifies, and to which the manifest is held.**
3. **A refusal is always recorded on the hub with its cause.**
4. **Nothing is admitted before the hub has loaded what is promoted.**

## 9. Order of building

1. **The admission decision and the doors.** First the four manifests that differ from their specs are brought into line (FB-263). Then one function; gRPC Register, the hosted mount and the kit go through it; the REST and pull doors go through it. The manifest is held to the spec (AD-3). Refusals are kept and shown. `require_facts` is removed. This step uses the files a hub carries and refuses a spec that is not marked approved; it does not yet have signed records, and says so on status.
2. **The cause on the wire and the hash on the manifest** (two additions to the contract, in Python, Go and the bridge; the causes join the transport spec's catalogue). The module spec is checked beside the adapter spec. Closes FB-140.
3. **Signed approval records,** strict reading before hashing, the one-time signing of what exists.
4. **Promotion on a hub** of what was built on it (with the designer, FB-154, FB-184).
5. **Travel down the chain** (with forge-core's manager, FB-232).

## 10. Choices made, and what stays the owner's

### 10.1 Choices made in this design (Claude, under the owner's direction of 2026-11-23; each is open to the owner's correction)

| # | Choice | Why |
|---|---|---|
| C-1 | The hub decides from what it holds; the module presents a hash. Approvals are signed records. | §4. |
| C-2 | The owner's rule and a hub's approver's rule are two entries in one table of authorities (AD-13). A hub's approver approves what is built on that hub at all times, as D-13 B-6 is signed; deciding while cut off is separate and waits for D-17 §11.5. | The owner's correction; one path with data. |
| C-3 | Promotion is a deliberate act, held as the hub's promoted set (AD-14). Being in an image promotes nothing. | A deployment should not by itself change what a line's hub admits. |
| C-4 | More than one version may be promoted at once, each with an end time. | Rolling upgrades; it is the same data shape as one version. |
| C-5 | A module that presents no hash is admitted by id until the limits in force require one. | D-15 Q-2: additions are optional within a major version. |
| C-6 | A module whose spec is no longer promoted is refused on each request and waits. There is no "runs on regardless" kind of withdrawal. | D-15 Q-13. Its records wait in store and forward (FB-164). |
| C-7 | A cut-off hub refuses a module whose spec it has never received. | A hub does not admit what it cannot check. |
| C-8 | The REST and pull doors go through admission until FB-123 retires them. | Closing them now breaks what uses them before the replacement exists. |
| C-9 | This record covers what attaches to a hub. Where screens, flows, lists and packages are kept stays as D-16 and D-13 say; they use the same approval record and table of authorities. | One form of approval, without moving anyone's store. |

### 10.2 What stays the owner's, each when its step comes

| Act | Step |
|---|---|
| The `owner-approval` entry of the hard-limits list stating what it covers (FB-261): a governed-list release. | 3 |
| Two additions to the contract: the cause in the Register answer, the spec hashes on the manifest. | 2 |
| The spec causes joining the transport spec's catalogue, and the new governed files (kinds of party, the admission requirements, the form of an approval record and of a promoted set): each a spec or schema with a hash to approve. | 1 to 3 |
| Where the owner's signing key is kept, and the one signing of the 69 approvals. | 3 |
| Approving forge-mes's module spec, or accepting that the interim MES bridge is refused until FB-155. | 1 |

## 11. What this does not decide

How approvals and promotions travel between hubs (FB-232; the data class says latest wins), what a cut-off hub may approve in the meantime (D-17 §11.5, not signed), and the role that may approve on a hub (FB-189). Where the hub's own specs, screens, lists and packages are kept is already decided elsewhere (D-16, D-13) and is not changed here.

## 12. Amendment of 2026-12-02: the time rules are held to the spec, and nothing is admitted by id alone

**Status:** approved by reh3376 on 2026-12-02. The owner answered decision 4 of `docs/decisions/objective-and-order-of-work.md`: "Yes, before any Go code." Everything above stands as signed, except as said here.

**[OWNER]** 2026-12-02: "When a module comes up on a system it runs an initialization with the hub it registers with and works out the contracts at that time... The time source used by a module will always be the same time source that the hub it is connected to uses."

- **AD-3 gains the time governance.** A manifest's time governance (its time source, its sync protocol, its tolerance class and the rest of the section) is among the fields that either match the spec or refuse. **[FACT]** Today the hub holds a module's clock to the class the module's own manifest sends (`forge_hub/link/hub_ingest.py`), whatever its approved spec says (FB-427).
- **C-5 does not apply under the Register that carries an agreement.** When Register carries the contract release and the hashes of a module's specs (D-15 T-3, FB-164's first part), every module presents them, and none is admitted by its id alone. A hub then never needs a rule for a module that says nothing.
- **A sixth door.** **[FACT]** A hub puts every stored manifest back into its registry when it starts, with no check (`forge_hub/api/registry.py`, FB-430); §3 does not list it. It is held to the same rule as the others: what is restored grants nothing, and a module is admitted when it registers.
- **§9 step 1 comes before any Go code.** It is built with the agreement at Register, for the doors the running hub has, FB-263 first as §9 already orders. The interim MES bridge, whose module spec is not approved, is refused with its cause until it is replaced or retired (the owner, 2026-12-02: "Accept the refusal").

## 13. Amendment of 2026-12-09: strict reading is defined, built now, and refuses by named cause

**Status:** approved by reh3376 on 2026-12-09. Asked whether the amendment is signed, the owner answered: "Signed". Everything above stands as signed, except as said here.

**[OWNER]** 2026-12-08, at gate 1 for the spec hash's byte form (FB-478):

- "The added refusals. Yes, as an amendment to the admission record, each with its cause. Keep the nesting limit and the digit limit tight: a limit can be raised later without touching a stored hash. Before you fix them, measure every document on every path that hashes, schemas and calendars included, not only the 74. Show me the numbers and the reason for each before I sign."
- "Python strict. Yes. I pull \"strict reading before hashing\" forward out of step 3 of the admission record's build order, for this item. Signed approval records and the one-time signing stay in step 3. Record that change in the same amendment. Strict means the whole refusal list."
- On the limits, the same day: "Nesting 32, not 16. Nesting is a cost bound like size." "Keep 15 digits and 256 KiB." "\"exact as a double\" means at most 15 significant digits. Say it that way. Then a decimal's written form is a text rule: plain digits, no trailing zeros, at least one digit after the point." "Keep the range, and refuse an exponent in the source."
- On the order of work, the same day: "I want to finish the work for [another of the owner's projects] before we continue with forge specific development."

**The clauses this touches:** AD-7 ("A spec is read strictly before it is hashed: a duplicated key, a non-number, or an unknown hash method is refused. The method named is the method run."); §9 step 3 ("Signed approval records, strict reading before hashing, the one-time signing of what exists."); and §3's fact that "Two texts with a duplicated key, or a non-number, hash without complaint."

### What changes

- **AD-7 is made precise.** "Read strictly" means read by the definition of `sha256-c14n-v1` (`forge-core/docs/fxts/sha256-c14n-v1.md`), on every Forge path that takes a hash over JSON: specs and governed lists, schema versions, object schemas, accepted gaps, the trust anchor's pin, the hub's two schema registries and the shift calendar. A refused document is never hashed. Its refusal names exactly one cause from the governed list `c14n-refusals` (`forge-core/contract/lists/c14n-refusals.list.json`), whose hash the owner approves when it is built.
- **The refusals.** AD-7's three keep their meaning and become `duplicate-key`, `non-number` and `hash-method-unknown`. Sixteen are added:

  | Cause | Refused |
  |---|---|
  | `document-too-large` | more than 262,144 bytes, refused unread |
  | `byte-order-mark` | the bytes begin with a UTF-8 byte-order mark |
  | `not-utf8` | the bytes are not well-formed UTF-8 |
  | `not-json` | not one RFC 8259 JSON text, as the definition restricts it |
  | `top-level-not-object` | the document is not a JSON object |
  | `too-deep` | more than 32 open objects and arrays |
  | `lone-surrogate` | a `\u` surrogate escape without its partner |
  | `key-not-ascii` | a key holding a character above U+007F |
  | `number-has-exponent` | a number written with an exponent |
  | `negative-zero` | a zero written with a minus sign |
  | `integer-too-long` | an integer of more than 15 digits |
  | `decimal-too-long` | a decimal of more than 15 significant digits |
  | `number-out-of-range` | a decimal that is not 0 and not of a magnitude from 0.0001 up to 10^16 |
  | `integrity-not-object` | on verifying: the integrity block is not an object |
  | `hash-method-missing` | on verifying: the integrity block names no hash method |
  | `spec-hash-malformed` | on verifying: the recorded hash is not 64 lower-case hex characters |

  When several apply, the definition's order names one (its §3.4): a reader that reads once from left to right names it, in any language.
- **The limits, and the reason for each.** Measured on 2026-12-08 over every tracked document on every path that hashes (116 governed documents, the shift calendar, the fixtures that carry a hash and 163 trust anchors), and over all 215 tracked JSON files for context:

  | Limit | Value | Largest real value | Reason |
  |---|---|---|---|
  | Nesting | 32 | 11 (the FACTS schema; a view fixture) | A cost bound, like size. Any stated limit below every reader's own makes the limit decide and not the language: Python 3.12 refuses a depth that 3.14 reads, and one JSON library stops at 128. Real screens, which nest deepest, are not built yet |
  | Integer digits | 15 | 6 on a governed document, 9 in a test fixture | Every integer of 15 digits is below 2^53, so it is exact as a double, in Go, in Rust and in a browser. 16 digits is the first length that is not |
  | Document size | 262,144 bytes | 41,199 bytes (forge-ot's FACTS spec) | A cost bound: every reader holds the whole document |
  | Decimals | at most 15 significant digits; 0, or a magnitude from 0.0001 up to 10^16; no exponent | 12 decimals in 4 specs, from 1.065 to 847.3 | A double keeps any two decimals of 15 digits apart, so the written form is a rule on the text and needs no floating point in any language. Outside the range, languages spell an exponent differently |

  The three smaller refusals each remove a rule the languages would have to agree on: a negative zero, a key that is not ASCII (the one place a program that sorts by UTF-16 units orders keys differently) and a top level that is not an object. None of the 215 tracked files has any of them, a duplicated key, a non-number or a byte-order mark.
- **The definition is named, and it changes no stored hash.** `sha256-c14n-v1` is the byte form every stored hash already has. A program written from the definition's text alone reproduced 161 of 161 stored hashes. Nothing is stamped again and nothing is approved again. A limit may be raised and a refusal lifted later without touching a stored hash; a byte rule never changes, and a refusal is never added under this name (the definition's §11).
- **§3's fact stops being true in part.** The label stays: `sha256-jcs` remains in three released schemas, and no schema is released in this item. "Two texts with a duplicated key, or a non-number, hash without complaint" no longer holds once this is built.
- **AD-7's "the method named is the method run" waits for the approvals record's "one name"** (AE-7). Until then one state stays reachable, and the owner accepts it (FB-478): a spec approved under the label `sha256-jcs`, or with no method named. Forge's own verifier runs the same form for it. A stricter verifier refuses it with `hash-method-unknown` or `hash-method-missing`.
- **The build order (§9).** Step 3 keeps signed approval records and the one-time signing. Strict reading before hashing leaves step 3 and is built as its own item (FB-478), before the line continues: the definition, one reader and one writer in forge-core used by every path above, the vectors, the governed list, and a Go program held to the vectors that takes bytes and gives bytes and a digest, with no method name in it. Step 1's admission decision, when it is built, reads a module's spec through that same reader.
- **Law 5 (§8).** Every Forge path that takes a hash over JSON reads the document by the one strict reader; a document it refuses is never hashed, and its refusal names one cause from the list.

### How it was designed

- **Two shapes were weighed.** A checking layer over the JSON library costs a twentieth of the time, but the reading rules then live in two places and the cause it names follows the library's callbacks: for three of four inputs with two faults it differed from a reader that reads left to right. Chosen: a document that owns its bytes, read by one hand-written reader with no JSON library, no floating point and no recursion. All 116 governed documents are read and hashed in about 120 ms; the largest, at a Register, in about 3.5 ms.
- **The cases changed four things.** Each limit is refused before work is done. The hub's schema registry answers a refused body with its cause. The generator of the vectors never walks a hashed collection, since doing so changed its output between two runs. The shift calendar, whose own reader accepts a key written twice, is read through the one reader.
- **The proofs.** Exhaustive where the domain is finite: every character in both spellings, every pair of one-character ASCII keys, every pair of causes that can meet. A rule on the text for decimals, with its argument in the definition. Python against Go on a frozen, seeded set of generated documents. A deliberate fault for each rule, which the vectors must catch. Kept tests that every stored hash still verifies unchanged, that no tracked governed document is refused, that no other place in Forge hashes JSON or reads a governed document, and that the canonical bytes, read again, give themselves. The project skill `verify-c14n` holds them.
- **What shows it right, other than its authors:** the 161 hashes Python wrote before the definition existed; the published SHA-256 examples for the digest; and the values a second JSON reader gives for every accepted document.

### Choices made, for the owner to read before signing

1. The names of the sixteen new causes, and of the list, `c14n-refusals`.
2. The three paths another repository pins: the definition under `forge-core/docs/fxts/`, the vectors under `forge-core/src/go/c14n/testdata/`, the list under `forge-core/contract/lists/`. The definition is a document and not a governed kind: the vectors, which tests hold, are what decides.
3. A refusal is never added under this name; a tighter form is a new method.
4. The cause codes are checked against the governed list by a test in each language, and not read from it when a document is read: the reader cannot depend on a list that is itself read as JSON.
5. Published parsing test data from outside the repository is not imported.

### What stays the owner's

- The hash of the governed list, when it is built.
- **How the same answer on Python 3.12 and 3.14 is kept.** CI runs 3.12 and `make prepush` runs the local environment, which is 3.14 today, so every pushed commit runs every vector on both; but nothing pins the local version. Prepush prints the version it ran on, and a step in CI runs the form's tests on 3.14 as well. That step is a change to the workflow; asked on 2026-12-09, the owner answered: "Add the CI step".

