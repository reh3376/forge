# Where we are going

**Status date:** 2026-12-03 · **Owner:** reh3376
**Companions:** [What Forge will be](VISION.md) (the destination, in full) · [Where we are](WHERE-WE-ARE.md) (the snapshot) · [Roadmap](ROADMAP.md) (decisions, workstreams, sequence, decision queue) · [Principles](PRINCIPLES.md) (what does not change with the code) · [Backlog](../BACKLOG.md) (the unit of work)

This is the short statement of direction. It names the destination, the principles already decided, the milestones between here and there, what is next, and what gates it. Detail lives in the companions; this page should fit in one reading.

---

## 1. The destination

**The primary objective** (the owner, 2026-12-02, A-24): to create the digital infrastructure necessary to quantifiably increase the likelihood of making better decisions at all levels of the business, by reliably and chronologically collecting, governing, storing, curating and serving data and information from the systems which generate it to the systems that request access, and to allow for the quick and effective incorporation of new and emerging technologies. It is held to three points: every figure Forge serves says how good its inputs were; every value is kept and served with its marks; a new kind of participant enters as a module on the same contracts at an agreed version, never as a rebuild. The wording in full is in [`VISION.md`](VISION.md) §1.

Forge becomes the industrial data operations platform for a manufacturing enterprise: every operational system a plant runs on is a spoke of a Forge hub, every record carries manufacturing context, curated data products carry lineage and quality objectives, every interface is rendered by forge-display from a declarative contract, writes to equipment pass a defense chain in the core, and every contract between components is a hashed, owner-approved specification enforced in CI. Forge's own management modules (forge-mes, forge-wms, forge-cmms, forge-ot, …) are optional: a site may run Forge over the software it already has, or replace that software one module at a time. Multi-site enterprises run a hub of hubs along ISA-95 that keeps working when the WAN does not. The full definition, the problems it solves and the acceptance criteria for "complete" are in [`VISION.md`](VISION.md).

---

## 2. Principles already decided

From [`ROADMAP.md`](ROADMAP.md) §1 and [`docs/decisions/roles.md`](decisions/roles.md); these are not reopened by routine work.

| | Principle |
|---|---|
| A-1 | **Hub and spoke.** One contract, `forge.v1.AdapterService` over gRPC, governed by FACTS and FTTS. |
| A-2 | **Management modules are Go**, generated from the module SDK. forge-mes (NestJS/Next.js) is a bridge to be rewritten. |
| A-3 | **All UI comes from forge-display.** Modules describe (FVTS); the renderer renders on four profiles. forge-display is the first module built (A-14, 2026-11-17): it builds the frontend of the whole platform, the hub's UI included, so it must exist before any other module can be completed. |
| A-4 | **HMI/SCADA is optional and pluggable.** Vendor software stays behind an integration module where a site wants it. |
| A-5 | **A module SDK is required**; management and integration modules are built the same way. |
| A-6 | **The hub owns the databases.** Modules hold only Forge-issued credentials. |
| A-7 | **Safety stays in the core.** Roles, interlocks, confirmation, read-back and audit for writes are enforced in forge-core/OT, never only in a UI. |
| A-8 | **Workflow.** One backlog item per PR on `reh3376_dev01`; auto-opened PR; owner merges on green; docs and the developer and user tutorial current before every push. |
| A-9 | **Security posture.** Public (owner's decision, 2026-10-17) with secret scanning, push protection and CodeQL on; the purged history stays with GitHub Support until GC; nothing imported without a history scan. |
| A-10 | **Local models only** for the project's own tooling. |
| A-11 | **Module requirements.** Every module meets a stated baseline: a forge module requirements document the owner signs, enforced by a FxTS spec for module development / creation. Time sync is a core requirement, with a `time_contract` between each module and every database and plant-floor device with its hub. All modules speak to the hub through gRPC; an integration module is the middleware for a third-party REST API. (owner, 2026-11-17) |
| A-12 | **The repository's documents are the authority.** They win over Jiminy/MDEMG guidance; a disagreement is an MDEMG defect. (owner, 2026-11-17) |
| R-1 … R-19 | **Identity and roles.** Enterprise-class, installation-chosen identity method and role shape; Forge decides assignment; roles scoped, per module, assigned at the managing hub and inherited downward; reads constrained like actions; separation of duties in the hub; offline tokens; hub of hubs; audit flows upward. |

---

## 3. The route: milestones

| Milestone | Outcome | State |
|---|---|---|
| **M1 · Contract and governance floor** | Hub ↔ spoke contract end to end (push, pull, write-back, TLS/mTLS, tokens, FACTS check at Register); OT module hosted in the hub with alarms, the control-write chain and the MES changeover; FATS, FACTS, FTTS and FVTS with runners and gates; FHTS hashing on every spec. | **Done** (PRs through 36) |
| **M2 · Decisions and designs** | Role model settled (D-1, Q21/Q22); forge-mes Go design signed off (D-3, `docs/decisions/forge-mes-go.md`); FVTS open items answered (D-4); OT FACTS vocabulary (D-8); time representation and skew tolerances (D-9); one schema registry (D-10); OT reference FVTS spec approved (FB-078). | **Decided 2026-11-03** (D-1, D-3, D-4, D-8, D-9, D-10 answered one at a time and signed); FB-078's spec approval is work that follows FB-075 |
| **M3 · forge-display** | The FUTS schemas and the hub's own view spec; the role model in force (FB-075); the Go module SDK with the parts of the transport contract it needs; the forge-display server and runtime renderer; the four hub screens, then forge-ot's HMI screens on live data; the Python worker pool; the designer. The interim bridge's Next.js frontend retired when its screens exist. | Design signed 2026-11-20 (D-16); not started |
| **M4 · The management modules in Go** | forge-mes first, from the module SDK, with `mod_mes` in the hub (FB-057), changeover and MQTT in Go, parity, cut-over, the NestJS backend retired; then the other management modules and the integration builder. | Design of forge-mes signed 2026-11-03 (D-3); after M3 |
| **M5 · Hub platform hardening** | Context Engine and Schema Registry served by the hub (FB-001, done 2026-10-22); scoped roles enforced in the gateway (FB-075); persistent access control (FB-003, done 2026-10-22) and registries (FB-005, done 2026-10-22); server-side write review (FB-074, done 2026-10-17); FACTS schema validation (FB-080, done 2026-10-17); FDTS, FQTS, FSTS from stub to gate. | Started (FB-074, FB-080, FB-001, FB-003, FB-005 done) |
| **M6 · Enterprise** | Hub of hubs (the time-authority chain follows it), identity methods, offline tokens, Kubernetes deployment, backups and SLOs; forge-cmms and forge-wms in Go; forge-ignition. | Not started |

**The order was set by the owner on 2026-11-20** (the forge-display design record, D-16): forge-display before every other module, and within it the schemas first, then the role model, the SDK, the renderer, Python, and the designer. M3 and M4 were the other way round before.

**The owner reset the order on 2026-11-30 (A-23): the line of §4 comes first.** One metric end to end, OEE for one machine, from a simulated controller to a forge-display screen, on the parts that exist, connected. It runs through M3 (the SDK's first part, the view service, the server and one screen) and M5 (the hub's storage and data products) at once, and takes from each only what the metric needs. The milestones stand; the line is the order in which their parts are built.

---

## 4. What is next

**The line** ([`ROADMAP.md`](ROADMAP.md) §4, set by the owner on 2026-11-30, A-23): working product before hardening. Its order since 2026-12-02 (the owner, A-24, [`decisions/objective-and-order-of-work.md`](decisions/objective-and-order-of-work.md)): the figure and the measure of its inputs before the screen, and the agreement at Register before any Go code. The steps keep their numbers; the rows without one are what the audit of 2026-12-02 put on the path.

| # | Step | Result | Items |
|---|---|---|---|
| 1 | ~~**A simulated machine** in the development stack and in CI~~ done 2026-11-30 | its state code, mode, counts and planned signal are live in forge-ot, and CI compares them with the machine's schedule | FB-372 |
| 2 | ~~**forge-ot's values reach the hub** over the link~~ done 2026-11-30 | records arrive at the hub, and CI holds the two ends of the link to each other and to the machine's schedule | FB-373 |
| 3 | ~~**The hub stores what it receives and gives it back**~~ done 2026-11-30 | a tag's latest value and history survive a restart, and a stop of the hub's database loses nothing: CI reads the machine's records back from the database after both | FB-374 |
| – | ~~**FB-420 part 2, reduced to the reason**~~ done 2026-12-04 | each record says why its time is not reliable, from a governed list of ten reasons; the hub's status and health show the count by module, clock and reason, and say that the alert and the issue are not built | FB-420 |
| – | ~~**One observation, stored once**~~ done 2026-12-04 | a value read again at a start is recognised as the one already stored: three starts of the hub over one kept store hold each thing the machine said once | FB-419 |
| – | ~~**A hub that does not stop unless it is planned: the design**~~ done 2026-12-07 | signed (`docs/decisions/a-hub-that-does-not-stop.md`): operators keep sight and control through any single fault, interrupted for at most 10 seconds; every single fault and what answers it; a takeover reaches the rest of Forge only as five states of the transport contract, and no item designs or tests anything else about a hub that stops. Nothing is built by it | FB-450 |
| 7 | ~~**Context on arrival, reduced**~~ done 2026-12-07 | each record names the machine, area and site its tag and its module declare, never read from a tag path; the site's shift calendar is versioned data the hub answers from, and a shift is worked out for a figure, not stored on a record (the owner's decision 9): CI holds each record to the site's files and the hub's shift to the calendar | FB-375 |
| 8 | **OEE as a data product**, on the read route and the command line | the first figure, with the measure of its inputs: CI holds it to the machine's schedule and to the reason on each input | FB-376, FB-435, FB-426 |
| – | **The hub's API checked against its specs** | the runner compares each API spec with the hub's app built in process, both ways, the first figure's read route among them, and each difference is settled in the route or in the spec (the owner, 2026-12-07) | FB-269 |
| – | **The agreement at Register, and admission at every door** | a module and its hub agree a contract release; a module with no approved spec is refused, with its cause, and stops; a module that comes back is not refused for its own session, and a refusal for a module's clock outlives the hub's process (the owner, 2026-12-07, A-25); each module's data-contract spec and its requirements are checked against the module's code and behaviour (the owner, 2026-12-07) | FB-263, FB-164 (its first part), FB-256, FB-257, FB-259, FB-427 to FB-430, FB-433, FB-459, FB-460, FB-271, FB-272 |
| 4 | **The Go module SDK's first part** | a Go module holds a hub session through the agreed Register, and the conformance kit drives a module in another process or language (the owner, 2026-12-07) | FB-017, FB-155 |
| 5 | **The view service**, read-only | a screen can ask the hub for values, figures and live updates, each with its marks | FB-180 |
| 6 | **forge-display: the server, the client and one screen** | the machine's state, counts and OEE with its measure, live: the first goal | FB-181, FB-186, FB-433 |
| 9 | **One management view** | OEE by shift with its losses, each with its measure: the line reaches a decision | FB-377 |

Each step extends one check in CI that follows the simulated machine's values as far as the line reaches. While the line is built, a finding is written to the backlog and fixed only when it blocks the line or when a mistake could reach a controller or leak a secret; the rest of the security framework, the state framework, process control and the installer wait until the line reaches them.

**First after the line** (the owner, 2026-12-02): one alarm pipeline in each hub, with alarm definitions as a spec and an issue as a governed work item (FB-420's alert and issue, FB-115, FB-370); then the state framework's FB-337 and FB-340, before a second metric copies step 8's state table. The master clock (FB-421) is discussed right after step 8.

**After the line**, what remains of the sequence the owner set on 2026-11-20:

1. The FUTS schemas for view documents and widgets (done 2026-11-20, FB-176), the view contract's profile table (done 2026-11-21, FB-178), the hub's own view spec and object schemas (done 2026-11-21, FB-177), the hub's four screens as view documents (done 2026-11-22, FB-187), with generated types (FB-186).
2. ~~The spike~~ done 2026-11-20; the three provisional points are final (FB-179).
3. The role model in force on the hub (FB-075), now built as the security framework (D-21, signed 2026-11-24, with its chapters D-20 and D-22) in the order of its §11 (FB-293): step 1, the trust root and identities, is designed in D-23 (signed 2026-11-25) and built as 1a and 1b; scoped roles on every route come with step 2.
4. The Go module SDK with the parts of the transport contract forge-display needs, and the view service messages (FB-017, FB-164, FB-180).
5. The forge-display server and runtime renderer: the four hub screens, then forge-ot's HMI screens on live data (FB-181).
6. The Python worker pool in the SDK, and the approved-package list per hub (FB-182, FB-183).
7. The designer (FB-184).
8. The management modules in Go, forge-mes first, then the integration builder (FB-076, FB-154).

Beside it: process control (D-11) after the owner's round-4 answers (FB-110). And the state framework (D-25, signed 2026-11-28), in the owner's order of that day: its schema, runner and two library models before forge-ot's screens of step 5 (FB-337), its engine after the SDK of step 4 (FB-338).

The decision-free items done so far: FB-022, FB-026, FB-084, FB-085, FB-086, FB-014 (tz-aware timestamps, naive rejected at the model, ruff `DTZ` blocking), FB-087 (the hub stamps receipt), FB-089 (every link's clock offset measured, exposed and alerted on a provisional 1 s tolerance), the last three on 2026-10-20, FB-001 (the hub serves the Context Engine and Schema Registry), FB-005 (their Postgres tables and stores, migration 009) and FB-006 (RabbitMQ and MinIO probes in the hub's health orchestrator), all 2026-10-22. FB-008 (one schema-reference grammar behind every `forge://schemas/...` id) and FB-009 (per-product curation pipelines, run on ingest) followed the same day. FB-015 (the manufacturing package exports every public class, with a test that holds it) followed. FB-023 (the Neo4j topology test mocks a real async iterator and asserts the rows) too. FB-025 (the roadmap's §7 records the F, P and G phase series and the P8 collision) closed the list of small ones. FB-003 (the access controller's grants and audit persist in `forge_core`; migration 008 and the alembic driver corrected on the way) followed, then FB-010 (`Lot.item_id`: the MaterialItem a lot is a quantity of, by source_id, in the Python and Go models and the three lot mappers); FB-013 (`RecordContext` is the context field registry slot for slot, on the proto and in Go, with every producer and the Timescale table following) too; FB-016 (the Go manufacturing entities carry the Python defaults through `New*` constructors, validate as the Python models do and are held equal to them by one fixture both suites read) and FB-095 (`schema_json` is the wire name of the registry models' `schema_document`; the import warnings are gone) on 2026-10-23; FB-096 (every Python dependency locked in `uv.lock`; CI, the hub image and the quick start install from it with `uv sync --locked`) on 2026-10-24; FB-098 (migration 002's downgrade drops what each spoke role holds before the role, so `forge migrate down` runs to base) and FB-099 (the spoke roles are created `NOLOGIN` without a password; migration 012 closes the placeholder login on a database that applied 002's earlier text unless Forge issued the role) on 2026-10-26. FB-097 (one schema registry) has its design record, `docs/decisions/one-schema-registry.md` (round 1 2026-10-26, signed 2026-11-03: ten proposals, eight questions answered, D-10); its eight implementation steps can start. FB-101 (006's downgrade removes the `forge_ts` schema it created, so a downgrade to base leaves only Alembic's version table) done 2026-10-27, and FB-103 (the Forge tutorial package: two tracks built by tutorial-forge from `docs/tutorial.md`) the same day at the owner's direction, live at https://reh3376.github.io/forge/ since 2026-10-28. FB-068 (the embedded broker hands a local subscriber RETAIN=0 on a live message and replays the retained store with RETAIN=1 when it subscribes, MQTT 3.1.1 §3.3.1.3) on 2026-10-29. FB-104 and FB-105 (the tutorial framework's pin and label defects and its vulnerable lockfile, fixed upstream in mdemg as tutorial-forge 1.1.0 and re-vendored) on 2026-11-03. No decision-free item remains; FB-100 waits on FB-057 step 2. The one-clock pass follows the signed D-9 record: FB-088 (no record builder invents a source time; `source_clock` and `source_uncertainty_seconds` on the record; a value without a stamp refused unless its connection declares origin forge, never silently) done 2026-11-13; FB-090's FACTS section, FB-091's quality dimension, FB-092's exchange and FB-093's enforcement take their fields and tolerances from the record; FB-092 (hub time in the contract) and FB-093 (fail-closed enforcement) start once D-9 fixes the exchange shape and the tolerances; FB-094 (every OT connection reads the clock of the device it pulls from and corrects incoming stamps by the measured offset; a device whose clock cannot be read is not pulled) has its design record, `docs/decisions/one-clock-ot-source-time.md` (round 1 2026-10-21, signed 2026-11-03: ten proposals among established standards, six questions answered); implementation follows in eight steps, steps 1 (FB-088), 2 (the clock readers: the OPC-UA response-header tap, the probe on a runtime cadence, series keyed by the clock measured) 3 (all six P-3 fields on the record and the correction on entry at the spoke) and 6 (the per-tag sampling bound, refused at load when the acquisition cannot meet it) done 2026-11-13; FB-094 is complete for what the tree has. FB-090 (the required FACTS `time_governance` section, the blocking `facts:time-governed` check, the section on the manifest and in all nine specs, a contradicting connection parameter refused at configure, the deployment requirement in `forge-hub/docs/clock-discipline.md`) done 2026-11-13. FB-093's OT half (a PLC connection whose clock cannot be read, or is outside its tolerance class, for three consecutive probes stops delivering until three good ones; the refusal on the status, the health, the API and an alarm) done 2026-11-15. FB-092 (hub time in the contract: the four-timestamp exchange on Register, Health and Ingest; a spoke measures its clock against the hub's and reports it, the hub keeps it two-way and holds it to the declared class; `sent_time` is `spoke_time`, on the wire) done 2026-11-15; FB-093's hub half (the hub refuses a spoke whose clock is outside its class or that reports no measurement) done 2026-11-17; FB-091 next among the one-clock steps. Of the two gates on the interim NestJS/Next.js code under `forge-modules/forge-mes/bridge` (FB-048), the frontend type check is clean and blocking since FB-028 (2026-11-17); backend jest stays advisory until FB-036, or until FB-076 retires that code.

---

**Resumed (2026-11-13):** PR 93, the owner's own, added D-11, the three-layer process control framework (`ROADMAP.md` WS-12). Development continues on `reh3376_dev01`: FB-090 first (done 2026-11-13: no open question, and the framework's MPC deployment is a spoke under the one-clock rules that now declares its time governance like every spoke), then FB-114 (done 2026-11-13: the tutorial review the owner asked for, both tracks against the tree, the process control framework added), FB-093's OT half and FB-092 (both done 2026-11-15), FB-093's hub half (done 2026-11-17), then the items the owner's answers of 2026-11-17 opened (FB-125 the root `CLAUDE.md`, done 2026-11-17; FB-124 the forge module requirements record, signed as D-12 on 2026-11-17, with its framework FMTS built on 2026-11-17 (FB-135) and the rest in FB-136 to FB-140, FB-123 retiring the hub's REST ingest, FB-126 the report for the mdemg agent), FB-091; the process-control FSDs start once the owner has answered the Forge review's nine questions (`ROADMAP.md` §5, D-11); FB-097's eight steps, FB-017 and the forge-mes steps follow.

## 5. What gates the route

A ✅ marks a decision taken on 2026-11-03: its gate is lifted and the listed items can start. D-7 remains open.

| Decision | Gates | Where it is argued |
|---|---|---|
| ✅ 2026-11-03 · D-1 role model (Q21 derived copy of assignments at the site hub; Q22 ladder preset) | FB-075, FB-078, the multi-party approval step above FB-074, the gateway work in M5 | `docs/decisions/roles.md` §13 |
| ✅ 2026-11-03 · D-3 forge-mes Go design | all of M3 | `ROADMAP.md` §5 |
| ✅ 2026-11-03 · D-4 FVTS open items | M4 | `forge-core/docs/fxts/FVTS.md`, `ROADMAP.md` §5 |
| ✅ 2026-11-03 · D-8 FACTS vocabulary for OT adapters | approval of the OT FACTS spec; the OT module's identity | `ROADMAP.md` §5 |
| ✅ 2026-11-03 · D-9 one clock: which established standards to adopt (NTP/chrony strata, PTP/IEEE 1588, NTP four-timestamp measurement in-band, IEC 61850-5 tolerances, IEC 61850 `TimeQuality` + OPC UA `DataValue` fields); FB-094 recommends, the owner approves | FB-092, FB-093, FB-094's fields, the representation half of FB-088, the final name of `sent_time` (FB-087's provisional field), the per-link tolerances that replace FB-089's provisional `FORGE_CLOCK_TOLERANCE_SECONDS`, FB-089/FB-091 tolerances | `ROADMAP.md` §5; the record `decisions/one-clock-ot-source-time.md` |
| ✅ 2026-11-03 · D-10 one schema registry (the F20 registry with a placement facet; routing from the hub's store; manifest registration under the compatibility gate; Q-1 … Q-8) | FB-097 and its eight steps; the Go module's schema registration (M3); the FDTS gate | `docs/decisions/one-schema-registry.md` |
| ✅ 2026-11-13 · D-11 three-layer process control framework (PC-L1/PC-L2/PC-L3; the owner's PR 93); the Forge review's nine open questions still gate O-2 to O-4 | WS-12: the framework FSD and the layer FSDs (FB-110), FB-112 | `docs/decisions/process-control-framework.md` §4a, `ROADMAP.md` §5 |
| ✅ 2026-11-17 · D-12 forge module requirements (everything that registers is a module; FMTS above FACTS; eleven baseline requirements; the time contract; named waivers) | FB-135 to FB-140, FB-123, FB-127 | `docs/decisions/forge-module-requirements.md`, `ROADMAP.md` §5 |
| D-7 scope of the Go standard | long-term shape of the OT module and the Python adapters | `ROADMAP.md` §5 |

---

## 6. How to read the three documents

- **[`VISION.md`](VISION.md)** says what Forge *is* when complete and which problems it solves. It changes only when a decision in `ROADMAP.md` §1 changes.
- **This page** says how far along the route we are and what comes next. It changes when a milestone or the sequence changes.
- **[`WHERE-WE-ARE.md`](WHERE-WE-ARE.md)** says what exists today, component by component. It changes before any push that changes that state.
- **[`ROADMAP.md`](ROADMAP.md)** holds the decisions in force, the workstreams, the sequence and the owner's decision queue; **[`BACKLOG.md`](../BACKLOG.md)** holds every open and closed item.
