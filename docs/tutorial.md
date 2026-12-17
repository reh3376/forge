---
title: Forge Platform Tutorial
---

# Forge Platform

## Industrial data operations for a manufacturing enterprise

Onboarding tutorial · two tracks from one landing fork · software-dev / contributor onboarding and an end-user overview of the framework.

`Last verified: 2026-12-17` against the repository `reh3376/forge` at the merge of PR 255 (branch `main`). Both tracks are reviewed against each change and updated before every push, and this date moves with each push. The last review of every slide from end to end was on 2026-12-06, against the code at PR 227.

**Companions**: [`README.md`](https://github.com/reh3376/forge/blob/main/README.md) · [`docs/VISION.md`](https://github.com/reh3376/forge/blob/main/docs/VISION.md) · [`docs/WHERE-WE-ARE-GOING.md`](https://github.com/reh3376/forge/blob/main/docs/WHERE-WE-ARE-GOING.md) · [`docs/WHERE-WE-ARE.md`](https://github.com/reh3376/forge/blob/main/docs/WHERE-WE-ARE.md) · [`docs/ROADMAP.md`](https://github.com/reh3376/forge/blob/main/docs/ROADMAP.md) · [`docs/PRINCIPLES.md`](https://github.com/reh3376/forge/blob/main/docs/PRINCIPLES.md) · [`BACKLOG.md`](https://github.com/reh3376/forge/blob/main/BACKLOG.md)

note:
- Every substantive claim in this deck traces to one of the companion documents or to shipped code. The key docs are the source of truth; this deck is the guided path through them.
- Where something is not built yet, the deck says so. "Honest" sub-sections exist for that reason: the gap between the vision and the snapshot is the work.
- The deck is regenerated from `docs/tutorial.md` by tutorial-forge (`scripts/tutorial-forge/`); edit the source, not the HTML.

---

<!-- .slide: id="landing-fork" -->

## The Two Paths

Two walkthroughs branch from here.

| | **Software Dev / Contributor Onboarding** | **End User Overview** |
|---|---|---|
| **For** | Engineers and technical PMs who will build on or inside Forge | Operators, supervisors and managers who will run a Forge site or decide from it |
| **Depth** | ~100 min, engineering-dense, code pointers throughout | ~50 min, plain language, no code required |
| **Covers** | contract, storage, governance, OT module and the three layers of process control, modules and SDK, context and curation, security, one clock across the platform, the contributor workflow, the current state | what Forge is for, how data flows, the hub in operation, a site's systems as modules, the plant floor and the layers of control above it, context and decisions, governance, screens, roles, one clock, operations |
| **Next** | Continue below ↓ (Contents → F1 Opening) | [Jump to the End User path →](#end-user-path) |

note:
- The dev path is the default: keep scrolling. The end-user path is complete on its own and never sends an operator into the dev path for a topic.
- The left-margin sidebar lists every section and every diagram; clicking an acronym jumps to the glossary at the end, and a "Return to Previous" button returns to the place left.

---

<!-- .slide: id="table-of-contents" -->

## Table of Contents

**Software Dev Path**: **[F1 Opening](#f1--opening)** → **[F2 The Hub ↔ Spoke Contract](#f2--the-hub-spoke-contract)** → **[F3 Storage](#f3--storage-and-the-hubs-databases)** → **[F4 Spec-First Governance](#f4--governance-fxts)** → **[F5 The Plant-Floor Module](#f5--the-forge-ot)** → **[F6 Modules, Module Builder, forge-display](#f6--modules-the-sdk-and-forge-display)** → **[F7 Context, Curation, Decisions](#f7--context-curation-and-decisions)** → **[F8 Security, Identity, Federation](#f8--security-identity-and-federation)** → **[F9 One Clock](#f9--one-clock)** → **[F10 Contributing](#f10--contributing)** → **[F11 Conclusion](#f11--conclusion)**

**End User Path**: **[U1 Start Here](#end-user-path)** → **[U2 How Data Flows](#u2--how-data-flows)** → **[U3 The Hub in Operation](#u3--the-hub-you-run)** → **[U4 A Site's Systems as Modules](#u4--your-systems-as-spokes)** → **[U5 The Plant Floor](#u5--the-plant-floor)** → **[U6 Context, Products, Decisions](#u6--context-products-and-decisions)** → **[U7 Governance for Users](#u7--governance-for-users)** → **[U8 Screens](#u8--screens)** → **[U9 Identity, Roles, Credentials](#u9--identity-roles-and-credentials)** → **[U10 One Clock](#u10--one-clock)** → **[U11 Operations](#u11--operations)** → **[U12 Where to Go Next](#u12--where-to-go-next)**

| § | Section | Target | What the reader leaves with |
|---|---|---:|---|
| [F1](#f1--opening) | Opening: definition, thesis, the twelve problems, the vocabulary, the finished system, one value end to end, honest state, the key docs | ~15 min | the shape of the platform and how to read its documents |
| [F2](#f2--the-hub-spoke-contract) | The hub ↔ module contract: `AdapterService`, `ContextualRecord`, transport, ingest, and the signed transport contract | ~14 min | what crosses the hub boundary, how, and what it must guarantee |
| [F3](#f3--storage-and-the-hubs-databases) | Storage: hub-owned databases, routing, migrations, Forge-issued credentials | ~8 min | where data lands and who may touch it |
| [F4](#f4--governance-fxts) | **Spec-first governance** (headline): the four layers, the FxTS family, what every framework provides, hashing and the owner's approval, what every module must do, governed lists | ~20 min | why nothing changes silently, and what every module is held to |
| [F5](#f5--the-forge-ot) | The plant-floor module (forge-ot): tags, alarms, the write defense chain, changeover, one clock, the three-layer process control framework | ~15 min | how the plant floor is reached safely, and what will sit above the PLC |
| [F6](#f6--modules-the-sdk-and-forge-display) | Modules: kinds and names, what a module is made of, the order of building, the template, forge-display and its designer, integration modules built on site | ~14 min | how capability is built, shown, and extended at an installation |
| [F7](#f7--context-curation-and-decisions) | Context, curation and decisions | ~8 min | how a value becomes decision-quality |
| [F8](#f8--security-identity-and-federation) | Security, identity and federation | ~8 min | roles per hub, credentials, the hub hierarchy, repo posture |
| [F9](#f9--one-clock) | One clock: why every timestamp must agree, the time authority at every level, what a record carries, measuring, declaring, the time contract with every counterpart, and failing closed | ~10 min | how time is kept the same from the top hub to a PLC, and how code is held to it |
| [F10](#f10--contributing) | Contributing: setup, the workflow, the rules that bind, where things go, adding a module, deciding with the owner | ~12 min | how to land a change, and when to ask |
| [F11](#f11--conclusion) | Conclusion: honest state, milestones, the decision queue, next | ~6 min | where to go from here |

Use the left-margin sidebar for section and diagram navigation.

note:
- F4 is the headline section for contributors: everything else either feeds a spec or is gated by one.
- Natural pauses: after F1's honest state, after F4's hashing rules, after F10's rules that bind.

---

<!-- SECTION F1, OPENING -->
<!-- .slide: id="f1--opening" -->

# F1 · Opening

**Nav**: [⇤ TOC](#table-of-contents) · [⇅ Landing fork](#landing-fork) · [F2 →](#f2--the-hub-spoke-contract)

What Forge is, the thesis behind it, the twelve problems it is built to solve, what the finished system looks like, where it honestly stands today, and how to read its documents.

note:
- Source: `docs/VISION.md` §1–§3, `docs/WHERE-WE-ARE.md` §1, `docs/WHERE-WE-ARE-GOING.md` §6.

---

## What Forge Is

**Forge is the industrial data operations platform for a manufacturing enterprise.**

- It connects every operational system a plant runs on: SCADA/PLC, MES, WMS, CMMS, ERP, QMS, historians, network management, lab and scanner devices.
- It turns their output into **one governed record type with manufacturing context attached**.
- It curates that into **decision-quality data products** with lineage and quality objectives.
- It renders every operator and management interface **from declarative specifications**.

**Why it is built: the primary objective** (A-24). The owner's words, settled one question at a time on 2026-12-02 and signed with `docs/decisions/objective-and-order-of-work.md` on 2026-12-03:

> Forge is first and foremost a manufacturing sector solution for properly deployed digital infrastructure.
>
> The primary objective of the Forge framework is to create the digital infrastructure necessary to quantifiably increase the likelihood of making better decisions at all levels of the business, by reliably and chronologically collecting, governing, storing, curating and serving data and information from the systems which generate it to the systems that request access; with the additional requirement to allow for the quick and effective incorporation of new and emerging technologies as they become relevant to the business's needs.

The objective is held to three points, each one something a check can reach:

| Point | What it requires |
|---|---|
| **Quantifiably** | every figure Forge serves carries a measure of the quality of its inputs, from the first screen; decision outcomes are measured once decisions are recorded. Data first, decisions after |
| **Reliably and chronologically** | every value is kept and served with its marks; a figure built on a value whose time or quality is not reliable uses it and says so. Nothing is dropped; nothing is silently trusted |
| **New and emerging technology** | a new source, a new kind of equipment or a new kind of worker (a humanoid robot standing where an operator stood) enters as a module built to FxTS specs, speaking the same contracts at a version it and its hub agree. Identity and roles, instructions, state and screens are versioned specs and contracts, so a new kind of participant is a new spec and a new contract version, never a rebuild |

**What it is built to solve.** A plant runs on a dozen systems that were never built to agree: each has its own identifiers, units and clock, a figure on a dashboard cannot be traced to its sources, a contract between two systems changes without anyone seeing it, and data is lost when a link drops. Decisions are taken on that data at every level, and the cost of a confidently wrong one is spread across shifts and units where nobody measures it. The thesis on the next slide names the cause (missing quality, context and correlation, not missing data); the twelve problems after it are that cause as a plant lives it, each with the component that carries it.

**Forge is a dynamic framework, not a fixed product (A-19).** Manufacturing differs from plant to plant even within one sector, so Forge is instantiated for a facility, a site or an enterprise by customization. The build-out is done in the **forge designer**, where users build with tools and widgets that are each governed by a specification. A user builds only within what the specifications allow.

Forge is also a **governed engineering platform**: every contract between components is a machine-checked specification with a hash that only the owner approves, so that neither people nor AI coding agents can change an interface silently.

note:
- `docs/VISION.md` §1; decision A-19 in `docs/ROADMAP.md` §1.
- The vision is written in the present tense about a system that does not fully exist yet. The gap is the work, and "Where Forge Is Today" says exactly where it is.

---

## The Thesis

**Bad manufacturing decisions come from missing quality, context and correlation, not from missing data.**

| Forge is built so that… | which means |
|---|---|
| every datum is **validated** | quality codes travel with the value; a bad value is marked, not hidden |
| every datum carries **where / when / what / who** it belongs to | site, area, equipment, lot, shift, operator, work order, operating mode |
| any two data can be **joined** by that context | correlation is a query, not a project |
| the **decision** taken on it is itself recorded and measured | what was known, what was decided, what happened |

Poor decisions are rarely quantified, but are far more costly than generally realised: the cost is spread across many units and shifts, and the root cause of a confidently wrong decision is rarely captured.

note:
- `README.md` "Why Forge exists" and `docs/VISION.md` §1. The research basis (two BBD papers on information architecture and human judgment) is summarised in `docs/PRINCIPLES.md` §4.

---

## The Twelve Problems

Each is stated as it is experienced in a plant; each has a component that carries it and a definition of solved (`docs/VISION.md` §2).

| # | Problem | What Forge does about it |
|---|---|---|
| P-1 | Every system is an island with its own data shape | hub and spoke: one contract, one record type |
| P-2 | Values arrive without context | context is declared per module and enforced at ingest |
| P-3 | Nothing can be trusted enough to decide on | curation with lineage and quality objectives |
| P-4 | SCADA and HMI lock the plant to one vendor | an open OT module over OPC-UA; vendor software behind an integration module |
| P-5 | Integrations are one-off projects that rot | a module SDK, machine-checked contracts as CI gates, and integration modules an installation builds itself in the designer |
| P-6 | Writing to the plant floor is unsafe | a defense chain in the core for every write; a command is never delivered late |
| P-7 | Contracts change silently, now also by AI agents | hash governance: every spec hashed, only the owner approves |
| P-8 | Every module ships its own UI | modules describe (FVTS), forge-display renders |
| P-9 | Decisions are not recorded, so their cost is never learned | the decision is a record with its products and lineage |
| P-10 | Multi-site enterprises break on the WAN | a hub of hubs along ISA-95; store and forward; sites keep working offline |
| P-11 | Credentials sprawl and nobody has a role model | the hub owns the databases; a central credential module; roles scoped per hub |
| P-12 | There is no production deployment story | Kubernetes per hub; compose is development only |

note:
- Keep this table in mind through the deck: F2 carries P-1 and P-2, F3 P-11, F4 P-5 and P-7, F5 P-4 and P-6, F6 P-5 and P-8, F7 P-2, P-3 and P-9, F8 P-10 and P-11, F11 P-12.

---

## The Vocabulary First

| Term | What it means in Forge |
|---|---|
| **forge-core** | The foundation and the administrative manager of a deployment (D-17 §11): one per deployment, above the top hub. The foundation is what every hub and module is built from (the contract, the FxTS frameworks, the SDK), and it is built. The manager knows every hub and module, monitors and alerts on their state, and is the one place administrative changes are made and distributed; it is not built, apart from the offline half of its first function, the trust root (`forge_core.trust`, D-23 step 1a). It administers and does not operate: a hub that cannot reach it keeps running. |
| **Hub** | forge-hub (Python, its own package `forge_hub` in `forge-hub/src/python` since 2026-11-23): an enterprise hub, site hubs and area hubs, each the manager of the modules and databases attached to it. It owns the transport, the ingest pipeline, the databases, context, curation, governance and the time contracts. Hubs form a hierarchy: area hubs under a site hub under an enterprise hub. |
| **Module** (also **spoke**) | Anything that registers with a hub. A module speaks `forge.v1.AdapterService` to its hub over gRPC and reaches it no other way (A-1). |
| **Management module** | A module Forge builds for a business function: `forge-mes`, `forge-wms`, `forge-cmms`, `forge-nms`, `forge-ims`, `forge-historian`, `forge-scanner`. Named `forge-<service>`. |
| **Integration module** | A module that connects Forge to one third-party product: `forge-integ-erp-netsuite`. Named `forge-integ-<function>-<product>`. Its hub side is gRPC only; its application side uses whatever the product offers (REST, GraphQL, MQTT, OPC UA, SQL, …). Installations build their own in the designer. |
| **forge-ot** | The plant-floor module: PLC and OPC UA connections, tags, alarms, control writes. |
| **forge-display** | The one module that produces every user interface, the hub's own included (A-3). It has a run mode (render screens) and a design mode (the designer). It is the first module to be built (A-14); its first screen is step 6 of the line, after the first figure (A-23, A-24). |
| **ContextualRecord** | The one record type. Every value that enters a hub is one: the value, its quality, its timestamps, and the manufacturing context it belongs to. |
| **FxTS** | The family of specification frameworks. Each governs one kind of repeatable thing: FACTS a module's data contract, FATS a hub API route, FTTS the transport, FVTS what a module offers a screen, FUTS what a screen is made of, FMTS what every module must do; FSMTS, for machine and process state, is designed (D-25) and not built. Every spec carries a hash the owner approves. |
| **The owner** | The owner approves Forge's own specs and signs decision records; at an installation, a hub's admin approves what is built on that hub. |

note:
- Every module has an alias as well as its id: `wms` for `forge-wms`, `netsuite` for `forge-integ-erp-netsuite`. The alias is in the module's FMTS spec.
- The management modules were built using existing applications as examples. They are Forge's own modules, not connectors to those applications. The repository names no existing company (A-16); a third-party product that an integration module integrates may be named.

---

## The Finished System

```mermaid
flowchart TD
  FC["forge-core<br/>the foundation every hub and module is built from,<br/>and the deployment's administrative manager"]
  subgraph SITE["Site hub · forge-hub"]
    direction TB
    SH["transport · ingest · context · curation<br/>governance · module manager"]
    TA(["TIME AUTHORITY<br/>this hub's clock is the reference<br/>for everything below it"])
    DB[("Hub-owned databases<br/>PostgreSQL · TimescaleDB · Neo4j · Redis<br/>no module holds its own")]
    SH --- TA
    SH --- DB
  end
  SM1["forge-cmms<br/>management module"]
  SM2["forge-integ-erp-netsuite<br/>integration module"]
  ERP[/"third-party ERP application"/]
  SM1 -- "gRPC AdapterService<br/>time contract: on every Register, Health and Ingest<br/>the module sends T1, the hub answers T2 and T3,<br/>the module measures its offset and reports it;<br/>a clock outside its class is refused" --> SH
  SM2 -- "gRPC AdapterService" --> SH
  SM2 <-- "RESTful API / GraphQL<br/>(the application's own interface;<br/>its clock is measured too)" --> ERP

  subgraph A1["Area hub 1 · forge-hub"]
    AH1["a hub like the site hub<br/>with its own roles"]
    DB1[("its own databases")]
    AH1 --- DB1
  end
  subgraph A2["Area hub 2 · forge-hub"]
    AH2["a hub like the site hub<br/>with its own roles"]
    DB2[("its own databases")]
    AH2 --- DB2
  end
  AH1 == "same contract: a hub is a module to its parent<br/>reporting and history up · time down<br/>STORE AND FORWARD: while the link is down the area hub<br/>buffers, then replays in order with original timestamps" ==> SH
  AH2 == "same contract" ==> SH

  M11["forge-mes<br/>management module"] -- "gRPC" --> AH1
  M12["forge-integ-lims-&lt;product&gt;<br/>integration module"] -- "gRPC" --> AH1
  M21["forge-wms<br/>management module"] -- "gRPC" --> AH2
  M22["forge-integ-qms-&lt;product&gt;<br/>integration module"] -- "gRPC" --> AH2
  OT["forge-ot · plant floor<br/>PLCs · OPC UA · alarms · writes"] -- "gRPC" --> AH1
  D["forge-display<br/>every screen, from FVTS and FUTS specs"] -. "renders for every hub" .- SH
  FC -. "administers · a hub that cannot reach it keeps running" .- SH
```

How to read it:

- **Three hubs, each with two modules.** Every hub is the same software (forge-hub), built on the foundation in forge-core; forge-core's manager administers the deployment from above the top hub. An area hub serves the modules that run that area's processes; the site hub serves site-wide functions and collects from the area hubs.
- **Two kinds of module on each hub.** A management module is Forge's own; an integration module connects one third-party application. The integration module is the only thing that talks to that application, over the application's own interface (a RESTful API or GraphQL here; MQTT, OPC UA, SQL and others where the application offers them). Its hub side is gRPC, like every module.
- **The time contract is on every link.** The site hub is the time authority. Each exchange carries four timestamps, so both sides know the offset between their clocks, and a module or child hub whose clock is outside its tolerance class is refused. Below the modules the rule is to correct and say so: a module reads each controller's clock, takes the measured offset off every value, marks a value whose order cannot be told and says why, and cuts off only a clock that cannot be read (`docs/decisions/ordering-events-across-clocks.md`, 2026-12-01). The contract reaches across to databases and third-party systems too.
- **Store and forward is on every link.** A module or a child hub that cannot reach its parent keeps what it could not deliver and replays it in order. A command going down (a write to a process controller) is the opposite: never stored, and it expires.
- **Every hub owns its own databases, not only the top one.** The chart draws the full set of stores on the site hub to keep it readable, but each area hub has its own PostgreSQL, TimescaleDB and the rest, and stores the data of the modules attached to it. A hub at any level keeps working, and keeps storing, when the hub above it cannot be reached. A module gets a Forge-issued credential to its own schema on its own hub and holds no connection of its own.

note:
- `docs/VISION.md` §3. This is the finished system; the next slide says which boxes exist today.
- The link rules are the signed transport contract, `docs/decisions/transport-contract.md` (D-15). The time rules are `docs/decisions/one-clock-ot-source-time.md` (D-9) and the time contract in `docs/decisions/forge-module-requirements.md` (D-12). F2 and F9 go through them.
- Hub-to-hub links carry reporting and history and tolerate delay; nothing between hubs may be needed for a module to keep controlling its process.

---

## One Value, End to End

How the pieces work together, following one temperature reading from a PLC to a decision.

| Step | What happens | Where |
|---|---|---|
| 1 | A PLC produces a value. forge-ot reads it over OPC UA with the server's own timestamp, and has measured that server's clock. | F5, F9 |
| 2 | forge-ot builds a **ContextualRecord**: value, quality code, source time corrected by the measured offset, and context (site, area, equipment). | F2, F7 |
| 3 | forge-ot sends it to its hub with **Ingest** over gRPC. The same call is a time exchange and a probe of forge-ot's own clock. | F2, F9 |
| 4 | The hub checks the module (its FACTS spec matches its manifest, its clock is within its class), stamps receipt with the hub's clock, validates the record and refuses what is wrong, with a cause. | F2, F4 |
| 5 | The hub routes the record to the right database by its type and writes it. The module never touches a database. | F3 |
| 6 | The Context Engine enriches it (lot, batch, operating mode); a value's shift is worked out from its time and the site's shift calendar when a figure is computed, and is not stored on the record. Curation turns many records into a **data product** with lineage, and every figure carries a measure of the quality of its inputs (A-24). | F7 |
| 7 | forge-display renders it on a screen from the module's FVTS spec. A person decides; the **decision** is a record too, with what was known. | F6, F7 |
| 8 | If the decision is a write to the plant, it goes back down as a command through the write defense chain, with an expiry. | F5 |

At every step a specification says what is allowed and a hash says the specification has not changed without the owner.

note:
- This table is the map of the deck: each row names the section that explains it.
- Steps 1 to 4 run today: a module is admitted only on its approved specs with its manifest held to them (FB-256), and since 2026-12-13 only on a contract release it and the hub both hold, with the kind and the spec hashes it presents at Register held to its specs (FB-164's first part). Step 5 runs for records: every record goes to the time-series database (FB-374); the other stores are in memory (FB-392). Step 6 runs in part: the first figure with the measure of its inputs is step 8 of the line (FB-376, FB-426); its design is signed (`docs/decisions/the-first-figure.md`, 2026-12-08) and none of it is built. Step 7's renderer does not exist yet (the line's step 6). Step 8's defense chain exists; command expiry is decided and not built.

---

## Where Forge Is Today · Honest

From `docs/WHERE-WE-ARE.md`, the snapshot on 2026-12-06 at PR 227:

**Working**

1. **The hub-to-module contract works end to end.** A module registers, is checked against its FACTS spec, pushes records that the hub takes into its pipeline and keeps in its time-series database (FB-374), is pulled (Collect, Backfill, Subscribe) and receives write-backs, over TLS/mTLS both ways with per-module tokens. At every door a module is admitted only on approved specs with its manifest held to them, and refused with a named cause otherwise (D-18 step 1, FB-256; FB-263 brought Forge's own manifests into line first). The agreement at Register is built (step 2, FB-164's first part, 2026-12-13): the contract release, the kind, the instance and the spec hashes on the wire, and the cause and its reaction in the answer. What the record still builds: signed approvals (step 3, FB-486) and promotion on a hub (step 4).
2. **One clock is enforced on the links that exist.** Every Register, Health and Ingest is a time exchange. The hub refuses a module whose clock is outside its class or that reports no measurement. forge-ot reads each controller's clock once a second, corrects every value's time by the measured offset, marks a value whose order cannot be told with one of ten governed reasons, shows a clock set while it runs as a fault, and refuses only a clock that cannot be read (FB-389, FB-420). No record builder invents a source time.
3. **forge-ot runs inside the hub** when a control config is named (the development stack names the sample site's, FB-372): OPC UA connections, the tag registry, the control-write defense chain, and the MES changeover sequence. Its tag values reach the hub over the module's link since 2026-11-30 (FB-373), and its tag engine with the computing providers is built and not composed (FB-379).
4. **Six frameworks have a runner** (FACTS, FATS, FTTS, FVTS, FMTS, FUTS). All 77 governed specs, lists and contract releases carry a hash that verifies; 76 are approved by the owner (the one that is not is the interim MES bridge's module spec). A run fails in every framework when a hash does not verify or is not approved. **What a passing spec proves is less than it should be:** an audit on 2026-11-23 found that most of what a spec declares is compared with the spec itself, never with the code, and that the real code disagrees with its specs in every framework (`forge-core/docs/fxts/AUDIT-2026-11-23.md`; BACKLOG FB-264 to FB-274). The first three repairs are in: a check that did not run is no longer counted as passed (FB-265); what is governed is a closed set, so a spec cannot sit outside the governed folders or be copied unnoticed (FB-268); and CI runs a gate that lets a failing or unrun check through only where the owner has accepted that gap, with the backlog item that closes it (FB-266). Since D-19 every verdict names what it rests on (the spec itself, another file, or the real thing), each schema marks which properties are claims about the real thing, and every claim that no check of the real thing reached is listed in the run, so no spec passes outright until such checks exist; 57 accepted gaps name the items that add them. Run on every governed spec today, 0 runs pass, 61 are incomplete and 1 fails. "Incomplete" does not mean a spec was found wrong: the run found nothing wrong in what it could check, and the spec makes claims about the real thing that no check has yet compared with the real thing. Before D-19 the same runs showed as passing. The one failure is the interim MES bridge's module spec, which is not approved; the owner accepted that refusal on 2026-12-02. The checks that close the gaps are placed with the parts they belong to (the owner, 2026-12-07), and the line is not stopped for them: a module against its spec with the agreement at Register (FB-271, FB-272); the hub's API against its specs right after the first figure (FB-269); the conformance kit for a module in another process with the Go module SDK (FB-155); view and widget specs with forge-display (FB-289); the transport spec with the transport contract's build (FB-270).
5. **Every module has a module spec, and no module's run passes.** Nine modules have an FMTS spec; eight are approved. Each waives at least four requirements, so each run is incomplete. A conformance kit runs each Python module against a reference hub with its clock set wrong; the audit found that the kit passes an empty adapter shell and that seven of the nine modules are stubs that call no source system (FB-272).

**The modules, as they are**

| Module | What exists today |
|---|---|
| forge-ot | a Python module hosted in the hub; the most complete |
| forge-wms, forge-cmms, forge-nms, forge-ims, forge-historian, forge-scanner | each a Python adapter that holds the module's data contract (sources, context mapping, record shapes). The module's own logic, storage and screens are not built. The target is a Go module with Python scripting. |
| forge-integ-erp-netsuite | a hand-written integration adapter, the forerunner of what the designer will let an installation build |
| forge-mes | the **interim MES bridge**: an imported NestJS backend and Next.js frontend that speak the contract until the Go forge-mes exists. Its module spec is not approved. |
| forge-display | does not exist. Its contract (FVTS), a runner, a reference renderer and example messages do. |

**Decided and signed, not built (or built only in part)**

| What | Record |
|---|---|
| The three-layer process control framework | D-11 |
| The module requirements, sixteen of them, and the time contract | D-12 (the checker is built; the hub does not yet demand an approved spec at Register) |
| The integration module builder and the designer | D-13 |
| What every FxTS framework provides | D-14 (built, with the two requirements added on 2026-11-24, F-11 and F-12) |
| The transport contract: versioning, delivery, store and forward, command expiry, security | D-15 |
| forge-display: a Go module and one web client, schema-first | D-16 (its first stage is built: the FUTS schemas, the hub's own view spec and its four screens laid out) |
| Admission: how a hub decides that a module may attach | D-18 |
| Approvals and evidence | D-19 (steps 1 and 2 built: every verdict names its evidence, every claim without a check of the real thing is an accepted gap) |
| The security framework, its signing and permissions chapters, the trust root, installation and devices | D-21, D-20, D-22, D-23, D-24 (the offline half of D-23's first step is built, `forge_core.trust`; so is D-20's first part, the forms of a signed approval and its signature check) |
| Machine and process state, governed by FSMTS | D-25 |
| Ordering events across clocks | 2026-12-01 (built for forge-ot's controller links, FB-389) |
| An alert and an issue for unreliable data | 2026-12-01 (the reason on each record is built, FB-420; the alert and the issue wait for the alarm pipeline) |
| The primary objective and the order of work | A-24, 2026-12-03 (the line, in progress) |
| A hub that does not stop unless it is planned: an active and a standby replica, a takeover within 10 seconds, a planned change as a switchover | A-25, 2026-12-07 (the rules for designs hold; nothing is built: today a hub is one process with forge-ot inside it) |

**Not built at all**: forge-display, any module in Go and the Go SDK, scoped roles in the gateway, forge-core's manager, the credential module (forge-creds) beyond the offline half of its first form, the alarm pipeline, the hub hierarchy, the installer and Kubernetes deployment.

| Measure | Value (`docs/WHERE-WE-ARE.md` §2) |
|---|---|
| Python: forge-core (`forge-core/src/python/forge_core`) | 132 files, ~29,800 lines |
| Python: forge-hub (`forge-hub/src/python/forge_hub`) | 90 files, ~17,300 lines |
| Python: the modules (nine packages under `forge-modules`) | 144 files, ~31,400 lines |
| Python tests | 339 files, 7,435 collected, full suite green on the locked dependency set |
| Go (`forge-core/src/go/`) | 37 files, ~12,600 lines; `gofmt`, `go vet`, `go test` gate CI |
| Interim MES bridge (`forge-modules/forge-mes/bridge`) | ~249,000 lines of TypeScript in the backend and ~87,000 in the frontend |
| `AdapterService` RPCs | 12 |
| Hub REST routes | 41 on the hub app, plus OT i3X (8) and OT control (16), plus the curation app |
| Storage migrations | 16 |
| Specs | 9 FACTS · 26 FATS · 9 FMTS · 1 FTTS · 1 FVTS · 16 FUTS, 13 governed lists and 2 contract releases |
| Signed decision records | 22 |
| Backlog | 282 open, 162 done; every finding is fixed or recorded |

note:
- Wording rule from the owner: the NestJS/Next.js code under `forge-modules/forge-mes/bridge` is "the interim MES bridge"; forge-mes is the Go module that replaces it. Never "TypeScript forge-mes".
- The numbers move with every push; `docs/WHERE-WE-ARE.md` §2 is current before each one, and a test fails if this deck's date and that document's disagree.

---

## The Key Documents and How to Read Them

```mermaid
flowchart LR
  C["CLAUDE.md<br/>what Forge is, the goal,<br/>the rules that hold every session"] --> W
  V["VISION.md<br/>what Forge is when complete"] --> G["WHERE-WE-ARE-GOING.md<br/>destination, milestones, next"]
  G --> W["WHERE-WE-ARE.md<br/>the snapshot · read this first, every time"]
  R["ROADMAP.md<br/>decisions in force A-1 … A-24<br/>signed records D-1 … D-25"] --> G
  DR["docs/decisions/<br/>the signed design records"] --> R
  B["BACKLOG.md<br/>every known problem, FB-nnn"] --> W
  P["PRINCIPLES.md<br/>what does not change with the code"] --> V
  F["forge-core/docs/fxts/README.md<br/>every FxTS framework: what it governs,<br/>its state, its specs · one page per framework"] --> W
  DR --> F
```

- **`CLAUDE.md`** (repository root) is what every coding agent reads first: what Forge is, why, the goal, the architecture rules and the workflow.
- **`WHERE-WE-ARE.md`** is the current state. Its "Pick-up point" paragraph says what was done last and what comes next. It changes **before every push**.
- **`ROADMAP.md`** §1 holds the decisions in force (A-1 to A-24), §4 the order of work (the line) and §5 the decision queue and the records signed from it (D-1 to D-19); the later records, to D-25, are listed in `WHERE-WE-ARE.md` §4. The records of 2026-12-01 and 2026-12-03 carry no D-number: the objective's is A-24, and the two on clocks and unreliable data are in `docs/decisions/` (table below).
- **`docs/decisions/`** holds the signed design records. Each was decided by the owner one question at a time; a signed record is changed only by the owner.
- **`forge-core/docs/fxts/README.md`** is the summary of the specification frameworks: which exist, what each governs, its real state and its spec count, with a page per framework (`FACTS.md`, `FATS.md`, `FMTS.md`, `FTTS.md`, `FUTS.md`, `FVTS.md`, `FHTS.md`, and the planned ones). A test keeps it true to the code.
- **`BACKLOG.md`** is the unit of work: one item per pull request; a finding is fixed or recorded, never skipped. It holds open work only: a finished entry moves to `BACKLOG-DONE.md` with the date, the commit and the pull request that fixed it, so an id cited anywhere is always in one of the two.
- **`VISION.md`** and **`PRINCIPLES.md`** change rarely: the finished product, and what does not change with the code.

| Signed record | What it decides |
|---|---|
| `roles.md` (D-1) | the role model: scoped roles, per-module roles, the hub hierarchy |
| `forge-mes-go.md` (D-3) | the Go design of forge-mes and the module layout |
| `one-clock-ot-source-time.md` (D-9) | one clock: measuring, tolerance classes, failing closed |
| `one-schema-registry.md` (D-10) | one schema registry |
| `process-control-framework.md` (D-11) | three layers of process control |
| `forge-module-requirements.md` (D-12) | what every module must do; the time contract; FMTS |
| `integration-module-builder.md` (D-13) | integration modules built on site in the designer |
| `fxts-framework-baseline.md` (D-14) | what every FxTS framework provides |
| `transport-contract.md` (D-15) | the hub-to-module transport contract |
| `forge-display.md` (D-16) | forge-display: one renderer, schema-first, FUTS |
| `repository-structure.md` (D-17) | forge-core, forge-hub and forge-modules, one standard layout; what forge-core is |
| `approved-spec-register.md` (D-18) | admission: how a hub decides that a module may attach |
| `approvals-and-evidence.md` (D-19) | every verdict names its evidence; claims and accepted gaps |
| `approval-signing.md`, `security-framework.md`, `permissions-framework.md`, `trust-root-step1.md`, `installation-and-devices.md` (D-20 to D-24) | the security framework and its chapters; the trust root; how a site is installed |
| `machine-and-process-state.md` (D-25) | machine and process state as released data; FSMTS |
| `ordering-events-across-clocks.md`, `unreliable-data-alerts.md` (2026-12-01) | a controller's clock corrected and marked, refused only when unreadable; every unreliable record says why |
| `objective-and-order-of-work.md` (A-24, 2026-12-03) | the primary objective and the order of work |

note:
- These documents are the authority (A-12). Where guidance injected into a coding session disagrees with them, the documents win.
- A newcomer reads `CLAUDE.md` and VISION once, then `WHERE-WE-ARE.md` every time.

---

## Repository Tour

| Path | What lives there |
|---|---|
| `forge_core.models` · `clock` · `alarming` · `broker` · `registry` | `ContextualRecord`, decisions, adapters, manufacturing entities (ISA-95 hierarchy), the embedded MQTT broker, the context field registry, the schema-reference grammar, the clock (`clock.py`: time exchange, offsets, the gates; `clock_judgement.py`: the judgement of a controller's clock), the alarm engine (`alarming`, shared by the hub and the modules since FB-420) |
| `forge-hub/src/python/forge_hub/link` | the hub's side of the gRPC link; the proto set is in `forge-core/contract/proto/forge/v1` and the generated Python bindings in `forge_core.proto_gen` |
| `forge-hub/src/python/forge_hub/ingest` | the ingest pipeline, the FACTS check at Register, receipt stamping |
| `forge-hub/src/python/forge_hub/storage` | router, factory, engines (PostgreSQL, TimescaleDB, Neo4j, Redis), access control, migrations |
| `forge-hub/src/python/forge_hub/context` · `registry` · `curation` | Context Engine, Schema Registry, curation (normalization, data products, pipeline, lineage, quality) |
| `forge-core/src/python/forge_core/fxts` | FxTS: one directory per built framework (`facts`, `fats`, `fmts`, `ftts`, `futs`, `fvts`) with its runner and checks; `shared/` is the runner every framework is built on, with schema versions, governed lists and accepted gaps; `fhts/` is the hash framework. The schemas are in `forge-core/contract/fxts/<framework>/schema` and each spec lives in the `fxts/` folder of what it describes (D-17); the conformance kit is the hub's, `forge_hub.conformance` |
| `forge-hub/src/python/forge_hub/gateway` · `api` · `observer` · `cli` | auth and RBAC middleware, the hub FastAPI app, health, the `forge` CLI |
| `forge-modules/forge-ot/src/python/forge_ot` | forge-ot: OPC-UA client, tag engine, alarming, control, MQTT, bridge, i3X, changeover |
| `forge-core/src/python/forge_core/sdk` | the module builder and the scripting SDK (`forge.*` namespace) |
| `forge-core/src/python/forge_core` | **forge-core**, the shared foundation, its own package `forge_core` since 2026-11-22 (D-17): the models and the clock, `fxts` (the frameworks), `sdk`, `adapter` (the base class and the generic adapters), `link` (a module's end of the link to a hub), `trust` (the trust root's certificates since 2026-11-25: the certificate profile read from a governed list, an issuer that refuses any request outside it, the verifier, the anchor's form (two freshness keys, one per device, in production since 2026-11-26, so forge-core can fail over; every key it names read as a key and named once) and the stages, signing through PKCS#11 with a key that stays on its device; D-23), `proto_gen`. Its language-neutral part is `forge-core/contract`: the proto files, every framework's schema with its released versions, and the governed lists (`forge_core.contract` says where it is; a built package and the image carry it). It imports nothing of the hub or of a module, and a test holds that (`tests/test_layer_imports.py`). The hub is its own package too, `forge_hub` in `forge-hub/src/python`, and each module is its own package under `forge-modules` |
| `forge-modules/forge-<name>` | one folder per module: its Python package in `src/python/forge_<name>` (with its manifest and config) and its specs in `fxts/<framework>`. Eight adapters (`forge-wms`, `forge-mes`, `forge-cmms`, `forge-nms`, `forge-ims`, `forge-historian`, `forge-scanner`, `forge-integ-erp-netsuite`) and forge-ot; `forge-display` holds the widget specs; `forge-mes/bridge` is the interim MES bridge |
| `forge-core/src/go/` | Go models mirroring the core models, the scaffold, generated bindings, daemon and CLI stubs |
| `forge-modules/forge-mes/bridge` | the interim MES bridge (NestJS + Next.js), with its own `CLAUDE.md` |
| `tests/` | The modules' tests and the tests that span layers; `tests/governance/` holds the framework gates that use the hub or a module's spec. forge-core's own tests are in `forge-core/tests` and the hub's in `forge-hub/tests` |
| `docs/` | the key documents, `decisions/` (the signed records), `tutorial.md` (this deck's source). forge-core's and the hub's own documents are in `forge-core/docs` and `forge-hub/docs` |
| `deploy/docker` | the development compose stack and the hub image |

note:
- `README.md` "Where things are" has the layout. The README does not yet state the primary objective of 2026-12-02, and the repository's About text is due a rewrite (FB-156).

---

## F1 Recap → F2

- Forge: one governed record type with context, curated into data products, every interface rendered from a spec, every contract hashed and owner-approved. A dynamic framework that each installation builds out in the designer.
- A hub and its modules; hubs in a hierarchy. Management modules are Forge's own; integration modules connect third-party products.
- Time and store and forward are on every link; the hub owns the databases.
- Why: better decisions at every level, measurably, from data that is kept in order and says what it is worth, with room for new technology (A-24).
- Today: the contract and one clock work, forge-ot runs in the hub and its values are stored and read back, six specification frameworks have a runner and every spec is hashed. forge-display, modules in Go, scoped roles, the hub hierarchy and Kubernetes are not built. The line comes first: the first figure (OEE) with the measure of its inputs, then the contract at Register, then the first screen.
- Read `WHERE-WE-ARE.md` every time.

**Next**: what actually crosses the hub boundary.

---

<!-- SECTION F2, THE CONTRACT -->
<!-- .slide: id="f2--the-hub-spoke-contract" -->

# F2 · The Hub ↔ Spoke Contract

**Nav**: [← F1](#f1--opening) · [⇤ TOC](#table-of-contents) · [⇅ Landing fork](#landing-fork) · [F3 →](#f3--storage-and-the-hubs-databases)

One contract, `forge.v1.AdapterService`, carries everything between a module and its hub, and between a hub and the hub above it. This section covers the twelve RPCs, the one record type, the transport as it is built, what happens at Register and at Ingest, and the transport contract the owner has signed for what comes next.

A word on names: the code and the older documents say **spoke** and **adapter**; the decisions say **module**. They are the same thing: whatever registers with a hub.

note:
- Source: `docs/VISION.md` P-1, `docs/WHERE-WE-ARE.md` §3.1, `forge-core/contract/proto`, `forge-hub/src/python/forge_hub/link`, `forge-hub/src/python/forge_hub/ingest`.

---

## AdapterService · Twelve RPCs

| Group | RPC | Direction | Purpose |
|---|---|---|---|
| Lifecycle | `Register` | spoke → hub | present the manifest; the hub checks it against the spoke's FACTS spec (hash verified) before accepting |
| Lifecycle | `Configure`, `Start`, `Stop`, `Health` | hub → spoke | configure and run the adapter; report health, including clock offset |
| Push | `Ingest` | spoke → hub | stream `ContextualRecord`s; taken into the pipeline and FACTS-checked |
| Pull | `Collect`, `Backfill` | hub → spoke | on-demand reads and historical ranges |
| Pull | `Subscribe`, `Unsubscribe` | hub → spoke | live streams of changes |
| Write-back | `Write` | hub → spoke | a session-bound callback into the source system |
| Discovery | `Discover` | hub → spoke | enumerate what the source exposes |

- Compiled protobuf over gRPC; JSON over gRPC is forbidden (decision A-1).
- Go and Python bindings generated from one proto set (`forge-core/contract/proto/forge/v1`, `forge-core/src/python/forge_core/proto_gen`, `forge-core/src/go/gen/forge`); a test holds each set of bindings to the proto.
- A module is either hosted in the hub's process (forge-ot and the Python adapters today) or its own process in any language that speaks the proto (the interim MES bridge today; Go modules and the integration host later). Either way it reaches the hub through this service and nothing else: the hub's REST register and REST ingest were retired on 2026-12-13 (FB-123).
- **A session is the module's, and only its.** A Register opens a session with an unguessable id (256 random bits); under mutual TLS it is bound to the certificate that opened it, and every later call on it must come from the same certificate. Every Ingest names its module and its session, and nothing is guessed. While a module's session is active (a call within `FORGE_SESSION_STALE_SECONDS`, 90 s by default), a second Register for it is refused by name, so no caller can take over a running module; once the session is stale, a new Register replaces it and the old write-back address goes with it; the same certificate may restart at once. A goodbye ends the session (FB-459): it is gone with all that was kept for it, the module is not admitted again until it registers, and it may register at once; the goodbye stores nothing, and a stream the hub has not answered is refused whole, so its module still holds it. A session no call has used since its Register is replaced at once by a Register of the same instance, and of the same certificate where the session has one: an instance id is a claim and never replaces a used session. A session id never leaves the link between a module and its hub: status, the ingest log and the logs show a label that proves nothing. Refusals, replacements and goodbyes are shown on `/v1/info` (FB-292, FB-459).
- **Who starts a call matters.** Register, Health and Ingest are started by the module. Configure, Start, Stop, Collect, Backfill, Subscribe, Write and Discover are started by the hub, through a callback address the module gave at Register.

note:
- The rule "spokes never talk directly to each other" holds: every exchange goes through the hub. Spokes may publish to the Forge broker for real-time data, but the contract is the hub's.

---

## ContextualRecord · The One Record Type

```mermaid
flowchart TD
  R["ContextualRecord"]
  R --> V["value · data_type · engineering_units"]
  R --> Q["quality code<br/>GOOD / BAD / UNCERTAIN …"]
  R --> T["timestamps (UTC, tz-aware)<br/>source_time · spoke_time · ingestion_time"]
  R --> S["source identity<br/>adapter_id · system · tag_path · schema_ref · adapter_version"]
  R --> C["RecordContext"]
  C --> C1["site · area · equipment_id · operating_mode"]
  C --> C2["lot_id · batch_id · recipe_id · work_order_id"]
  C --> C3["shift_id · operator_id · event_type · event_timestamp"]
  C --> C4["extra: what a spoke adds"]
```

- `RecordContext` carries the context field registry slot for slot, on the proto and in Go, with every producer and the TimescaleDB table following (FB-013).
- A naive datetime or an offset-less string is rejected at the model (`forge_core.clock`, FB-014); ruff's `DTZ` rules block CI.
- The hub stamps `ingestion_time` with its own clock on receipt; the spoke states its own send time in `spoke_time`; nothing is invented (FB-087, FB-092).
- A time marked not reliable for sequence says why: `TimeQuality.doubt` (proto field 5, FB-420) is one code of the governed list `time-doubts` (F4), set exactly when `synchronized` is false. The Python model admits no other code and no mark without a reason, so neither can be built by a module that exists today, cross the hub's bridge or be read from the store. The Go model carries the field and gets the same check with the Go SDK (FB-440).
- **No value is read into an unset code** (FB-428, part 1). Three fields of the contract are enums: a value's quality, a manifest's tier and a health's state. A number no member names, and the zero member a field never set reads as, are refused where the value is read (`CodeNotDefined`, naming the field), from the wire and in process alike. Until then an unset quality was stored as GOOD and an unset tier was read as OT. The two forms read an absent field alike and fill none in; the record model has no default quality, and the record table has none since migration 016. Every door that takes a record, a manifest or a health in one of the link's two forms reads it through one reader (`forge_core.link.reader`), and a route that takes a record as JSON is read by the record model, which refuses a quality that is missing or not a member; every string, enum and map field of the contract is placed by the rule that holds it (`forge_core.link.coded_fields`); tests fail on a door that skips the reader, a field with no rule and a release whose enums gain a member (`.claude/skills/verify-coded-values`).
- **Each side holds its values to the agreed release** (FB-428, part 2). A value of a field the agreed release carries by a governed list (today a time doubt, by `time-doubts`) must be in that list; one that is not is a `NotInRelease` naming the field and the value, as an undefined code is. One check does it (`forge_core.link.reader.held_to`), driven by the coded-field table, and both sides call it. The module's client holds each record before the stream and does not send one that fails: its link counts it as withheld, by cause, with the last one shown, and never sends it again (holding it for later delivery is FB-386's). A record that still arrives is refused where it enters, under the cause `value-not-in-release` of `admission-refusals`, at the Ingest door (the whole stream, FAILED_PRECONDITION, the cause in the trailer), at a pull and at the curation route (409); the readback of a write is not taken. The cause is told only to a module whose agreed release carries it: release 1.1.0 does, 1.0.0 does not, and a session agreed on 1.0.0 is answered as before. Laws H-1, H-2 and H-4 are proved against each release in the tree and a scratch one whose `time-doubts` lacks a value the image knows.
- Register, Health and Ingest also carry the time exchange (FB-092): the spoke sends T1, the hub answers with T2 and T3, and the spoke measures its clock against the hub's. A Health answer whose state the module cannot read still completes the exchange: the module's call says the state was not read and why, and keeps the hub's time (FB-428). F9 has the whole picture.
- No record builder invents a source time either: a value without a source stamp is refused unless its connection declares `source_timestamp_origin: forge`; then Forge's read time stands in and the record says so (`source_clock`, `source_uncertainty_seconds`), and the refusal is on health, status, API and CLI (FB-088, 2026-11-13).
- Every schema reference uses one grammar, `forge://schemas/<spoke>[/<Entity>][/v<version>]`, held at every boundary (FB-008).

note:
- The context field registry (`forge-core/src/python/forge_core/registry`) and the manufacturing entity catalog (`forge-core/docs/manufacturing-entity-catalog.md`) define what each slot means, so "area" is the same thing in every spoke.
- `spoke_time` is on the wire (proto field 10) since the hub-to-spoke time exchange landed (FB-092, 2026-11-15); until then it was the hub-local `sent_time`.

---

## Transport · gRPC, TLS/mTLS, Tokens

| Property | State | Where |
|---|---|---|
| TLS / mTLS hub → spoke and spoke → hub | ✅ | FB-063, FB-072 |
| Per-spoke callback token, scoped hub endpoints | ✅ | FB-063 |
| Hub → spoke write-back over a session-bound callback | ✅ | FB-054 |
| Durable adapter registry and ingest log | ✅ | FB-060, migration 007 |
| FTTS transport spec and runner | ✅ | `forge-hub/fxts/ftts/grpc-hardened-transport.ftts.json`, hashed and approved by the owner on 2026-11-18; page `forge-core/docs/fxts/FTTS.md`. The transport contract it should become is decided and signed (D-15, `docs/decisions/transport-contract.md`): versioning, delivery, store and forward, command expiry, time-outs, security. None of that is built (FB-164) |
| Transport parity tests for the Go module | ⬜ | FB-055 |
| Hub time in the contract: the four-timestamp exchange on Register, Health and Ingest; a reporting spoke measured two-way | ✅ | FB-092 (2026-11-15) |
| A spoke outside its tolerance, or one that reports no measurement, refused at Register and Ingest | ✅ | FB-093's hub half (2026-11-17; the plant-floor links fail closed since 2026-11-15) |

Code: `forge-hub/src/python/forge_hub/link/grpc_server.py` (hub), `spoke_client.py` (spoke side), `grpc_channel.py` (retry), `proto_bridge.py` (proto ↔ model), `reader.py` (the one door a record, a manifest or a health is read by), `transport_adapter.py` (adapter base).

- **A write stands as the module answered it** (FB-428, on the plant write path). A write with `confirm` asks the module to read the value back. A readback the hub cannot read, for any reason, is not taken: the write keeps the module's `success` and message, "readback not taken" and the cause are said beside it, and `GET /v1/writes` counts it per module (`readbacks_not_taken`). Before, a write the module had done was answered as a transport failure. A readback is read under the release the module agreed, which the hub's dispatcher looks up itself for every write, whoever makes it (the REST route or the hosted forge-ot's MES changeover), and one that holds a value that release does not define is not taken either (FB-428).

note:
- FTTS governs the transport; the schema and runner exist and one approved spec is in force (`forge-core/docs/fxts/FTTS.md`). That spec describes the Python implementation; the next slide but two is what the transport is to guarantee for every language.

---

## Ingest · What Happens at Register and at Ingest

```mermaid
sequenceDiagram
  participant S as Spoke
  participant H as Hub (forge-hub)
  participant F as FACTS check
  participant P as Ingest pipeline
  participant D as Stores
  participant C as Curation engine
  S->>H: Register(manifest)
  H->>F: verify FACTS spec hash, compare manifest
  F-->>H: accept or refuse (fail closed)
  H-->>S: registered + callback token
  S->>H: Ingest(records)
  H->>P: validate each record
  P->>P: stamp ingestion_time with the hub clock
  P->>P: measure clock offset per link
  P->>D: route by type, store, write the ingest log
  P->>C: run each published product's pipeline
  C->>D: curated records beside the raw ones
```

- **One admission decision at every door** (`forge_hub.admission`, D-18 step 1, FB-256). A module is admitted only on its approved FACTS spec and module spec, read strictly and verified, with its manifest held to them: version, type, protocol, tier, format, schema reference, context fields, every field of its time governance, and only capabilities the spec grants. The hub holds its clock to the class the spec states. gRPC Register, the hosted module's mount and the conformance kit's hub decide; the pulls, subscriptions, writes and the curation route serve only a module admitted since the hub started that has not said goodbye since, and a record's source and lineage must both name it; a restored registry grants nothing. An id that is not a module name names no spec. A manifest whose tier is unset is refused `manifest-unreadable`, never read as OT (FB-428). The pulls, the readback and the curation route read a module's records under the release it agreed, fixed when the pull opens; a record that holds a value that release does not define ends the pull there, refused `value-not-in-release` (409; a subscription ends with the cause in its `last_error`), and refuses the whole curation request: nothing is curated.
- **The agreement at Register** (D-15 T-3, FB-164's first part). A contract release is a governed document under `forge-core/contract/releases/` that names the hash of every proto file and of every list whose values cross the wire, and keeps frozen copies of them; the owner approves its hash, and an approved release is never changed (`forge-core/docs/fxts/forge-contract-release-v1.md`). At Register a module offers every release of its major it holds, its kind (the governed list `participant-kinds`), its instance id and the hashes of its two specs. The hub reads that before it decodes the manifest and agrees the highest release both hold. A refusal travels in the answer's own fields, the cause and its reaction, and the module's link obeys the reaction it is told: it stops on `stop`, and on a reaction it does not know. The module resolves the agreed release among those it offered, from the same reading, and holds its records to it; a hub that agrees a release the module did not offer is refused by the module, with the reaction `stop`. The tree holds two releases: 1.0.0, and 1.1.0, whose proto is 1.0.0's and whose `admission-refusals` has a nineteenth cause, `value-not-in-release` (reaction `stop`); the owner approved 1.1.0 and that list's new hash on 2026-12-17, so a hub and a module of this tree hold both releases and agree 1.1.0. The agreement shows on the module's status and the hub's (`forge adapter list`, `forge adapter admission`, `/v1/info`), each refusal by instance. A hosted forge-ot needs `FORGE_OT_INSTANCE_ID`; without a valid one the hub starts without it and says why.
- A refusal names one cause of the governed list `admission-refusals` (nineteen causes: seventeen named by the decision, and two named at a request, `value-not-in-release` at a stream and `not-admitted` at the asking doors), travels to the module in a trailer, is counted and shown (`/v1/info`, the module's health, `forge adapter admission`), and the module's link stops and waits for an operator; a link refused while its session is open says goodbye first, so the hub ends the session and the admission (D-15 T-8). Approval is still the spec's own fields until signed records exist (FB-486); the contract release the two sides speak is agreed at Register, as the bullet above says (D-15 T-3, FB-164's first part).
- One hub-clock reading per batch (`IngestPipeline.ingest` → `stamp_receipt`).
- Every link's clock offset is measured and exposed on `AdapterHealth.clock`, `GET /v1/ingest/stats`, the OT connection status and OpenTelemetry (`forge.clock.offset`, `forge.clock.out_of_tolerance`); a spoke that reports the time exchange is held to the class it declared (FB-089, FB-092). Enforcement is FB-093 (D-9 signed 2026-11-03: per-link tolerance classes, never silent): on the plant floor since 2026-11-15, where FB-389 replaced the refusal with a judgement of each value between two readings of its clock (a clock that differs is corrected, one set while it runs is shown at once as a fault on status, health and the API and its values marked with the reason, only one that cannot be read is refused; no alarm is raised for it until the alarm pipeline exists, FB-432), and at the hub since 2026-11-17, where every Register, Health and Ingest request, and every batch of a stream, is a probe of the spoke's clock, and three probes in a row that are not good (outside the class, with no measurement, or any mix) refuse the spoke's Register and Ingest.
- Curated records go to the same store as the raw ones (FB-009).
- In the running hub that store is the time-series database (`forge_hub.storage.record_store`, FB-374, step 3 of the line). The hub answers a batch as taken only when it is stored: a database that cannot be reached makes the hub refuse the batch with the cause `STORAGE_UNAVAILABLE`, and the module's link keeps it and sends it again. The table keeps each record once (its key is the record id and its time), so a batch sent again stores nothing twice and is not curated again. Every field of the record is stored, and a test changes each field in turn and fails when a row does not change with it. A record whose time is not reliable keeps why (`time_doubt`, migration 014). No reason is invented for a record stored before that migration: the migration is not applied over one, and a row that carries the mark with no reason is refused by name when read. The store's status, on `/v1/info` and on health, counts the records it has stored as not reliable since the hub started, by module, clock and reason, and says beside the count that the alert and the issue for them are not built (FB-420). A curated copy of a marked record is a record too and is counted (FB-445). A value a module reads again is not stored again. A module that starts reports every tag once, as it stands, whether or not it changed; so the first record of a tag in a module's session is compared with the last record the store holds for that tag (by arrival, within two hours of its time) and is held already when the two say the same: the same source clock, stamp, value and quality. Everything later in the session is stored with no comparison, a session's batches are taken one at a time, and a record that comes again is given the answer it got. Records with no session (a pull, what the hub derives) are not compared (FB-419, `docs/decisions/one-observation-stored-once.md`). `GET /v1/records` returns a tag's history in the order of the times read, and `GET /v1/records/latest` its newest record; a history cut short names the place to go on from (a time and a record id), so a reader who follows it gets every record once; a read that fails is an error with its cause, never an empty list. What no row can hold (a NUL in an identifier, a time at the calendar's edge) is refused by the field's name, and a text a controller padded with NULs is kept and given back as it was. The store answers within a limit of its own, shorter than a module's for its hub, and no secret is part of a cause it shows. An app built with no store, as most tests build it, keeps a bounded buffer in memory and says on `/v1/info` that it has no store.

note:
- `HubIngestServicer` replaced the original in-memory servicer (FB-053); before that, records were queued and never routed.
- Push taken into the pipeline and FACTS-checked at Register since FB-053; pull since FB-061 and FB-071.

---

## Pull, Backfill and Write-back

- **Collect**: the hub asks a spoke for records on demand (bounded by the spoke's declared capabilities).
- **Backfill**: historical ranges, used by historian spokes and the forge-mes `AuditLog` backfill (FB-071).
- **Subscribe / Unsubscribe**: live change streams.
- **Write**: the hub writes back into a source system through a session-bound callback; the source's own rules still apply, and in the OT module the write first passes the defense chain (F5).

Everything a spoke can do is declared in its FACTS spec (`capabilities`, `data_sources`, `error_handling`); the runner checks the declaration, and Register checks the manifest against it. Every record a pull hands over, and a write's readback, is read under the release the module agreed (FB-428): a value outside it is refused by its cause and is never stored; the pull ends at it.

note:
- Capability declarations are the contract's vocabulary: a spoke that is `INGESTION` only cannot be written to; one that is `BIDIRECTIONAL` must handle write errors as its spec says.

---

## The Transport Contract · Signed, Not Built (D-15)

The transport above works, but it was silent on what happens when things go wrong. On 2026-11-18 the owner settled that in sixteen answers (`docs/decisions/transport-contract.md`). It is to be read before any change to `forge-core/contract/proto` or `forge-hub/src/python/forge_hub/link`.

| Records going up (the IT half) | Commands going down (the OT half) |
|---|---|
| delivered **at least once** | delivered **at most once** |
| a module resends what it is not sure arrived; the hub keeps each record id once | never resent, never queued |
| **store and forward**: buffered while the hub is unreachable, with a capacity the installation controls | **never stored**: a command carries a short expiry; a late command is refused by the module and reported as not delivered |
| replayed with original source times; everything is ordered by source time, not by arrival | whoever issued it decides again |

**What a command is** (owner, 2026-11-19): only a write to a tag in a process controller (PLC or HMI) that directly affects a process. A message down to a business system is not one. A **business write-back** (a transaction posted to an ERP, an order updated in the MES) follows the IT rule in the other direction: it carries an id, the hub keeps it while the link is down, and it is delivered and confirmed **once and only once**; a minor delay is acceptable and it does not expire as a command does. Lifecycle calls (Configure, Start, Stop, a request to collect) are neither: they are answered or failed within a deadline.

| Rule | What it means for the code |
|---|---|
| Change | Within `forge.v1` only **add** (optional fields, RPCs, enum values). Never remove, rename or reuse a field number. A breaking change is `forge.v2`, served beside v1; a hub serves two majors. |
| Agreement | At Register both sides state their contract version, optional features and the limits in force. Use only what both named. |
| Session | The session is the unit of everything, one per module id. A start of an already active module is refused and recorded as a restart event. One connection may carry several sessions (the integration host). |
| Pace | The hub sets it: a module sends the next batch after the last was acknowledged. |
| Connection | The hub manages it and sets the keepalive. A module says goodbye on a proper shutdown and has a last will for an unannounced loss. Every call has a deadline. |
| Numbers | Keepalive, deadlines, batch and buffer sizes follow the **class of data** a link carries, not the network it runs on. The classes are a governed list of parents and sub-classes (F4, "Governed Lists"); a module declares the ones it carries. |
| A full buffer | A module declares its buffer as a size range and an age range; the hub admin sets the values and picks a pruning strategy the module supports (drop-oldest by default, or by class priority). Every loss is counted; audit is never pruned. |
| A lost module | Its last will, declared in its spec, is a message and an alarm priority; the hub records it as lost with the time last heard. |
| Security | Mutual TLS in production, certificates from the credential module. |
| Errors | One catalogue: cause, meaning, and what the module must do (retry, fix, stop, wait). |
| Hubs | A hub is a module to its parent on the same contract; hub-to-hub carries reporting and history and tolerates delay. |

note:
- The owner on why commands differ: "Messaging related to OT functionality specifically command type messages require a very different set of constraints from a normal IT-type data transfer."
- Of this, the agreement at Register is in the code since 2026-12-13 (FB-164's first part); the rest is not, beyond what the earlier slides list as working (FB-164). It also adds to what every module must do (a stable record id, store and forward, the goodbye and last will, refusing a late command), which the owner added to the module requirements on 2026-11-19 as M-12 to M-16 (F4); every module waives the ones that bind it until this is built.

---

## F2 · Honest State

| Gap | Backlog |
|---|---|
| The signed transport contract (D-15) is built only in its first part, the agreement at Register: no optional features or limits at Register yet, no de-duplication, no store and forward outside forge-ot, no deadlines or keepalive, no command expiry, no once-and-only-once write-back, TLS optional | FB-164 |
| Go transport parity tests | FB-055 |
| Every module has an FMTS spec; the owner has approved eight of the nine. A conformance kit runs four of the sixteen requirements against a running module; the interim MES bridge cannot be driven by it yet, so its spec is not approved; no module ships a roles file; the bridge's time-source requirement is waived | FB-155, FB-141, FB-145 |
| The older Timescale writer behind the storage factory and the shadow writer keeps only `source_time`; the running hub's record store keeps every field since FB-374 | FB-108, FB-392 |
| Four generic adapter packages (csv_file, mqtt_sparkplug, opcua, rest_generic) are empty | FB-148 |
| The FATS specs of the hub's REST routes declare no request or response shapes | FB-162 |

**Next**: where the records land.

---

<!-- SECTION F3, STORAGE -->
<!-- .slide: id="f3--storage-and-the-hubs-databases" -->

# F3 · Storage and the Hub-Owned Databases

**Nav**: [← F2](#f2--the-hub-spoke-contract) · [⇤ TOC](#table-of-contents) · [⇅ Landing fork](#landing-fork) · [F4 →](#f4--governance-fxts)

The hub owns the databases (decision A-6). This section covers the engines, routing, the sixteen migrations, Forge-issued credentials, the "observe → shadow → own" path for module data, and the two schema registries.

note:
- Source: `docs/PRINCIPLES.md` §2 and §6, `docs/WHERE-WE-ARE.md` §3.3, `forge-hub/docs/database-orchestration-framework.md`, `forge-hub/src/python/forge_hub/storage`.

---

## The Hub Owns the Databases (A-6)

| Store | Role | State |
|---|---|---|
| PostgreSQL 19 | relational: `forge_core` (adapters, ingest log, permissions, audit, registries), `forge_canonical` (data products), one `mod_<name>` schema per module | built and migrated; not opened by the running hub yet (FB-392) |
| TimescaleDB | time series: `forge_ts.contextual_records`, one column per field of the record | the running hub's record store (FB-374) |
| Neo4j 5 | lineage and topology | built and migrated; not opened by the running hub yet (FB-392) |
| Redis | cache and sessions | built and migrated; not opened by the running hub yet (FB-392) |
| RabbitMQ · MQTT | module events on a unified namespace of exchanges per site and area; the embedded MQTT 3.1.1 broker | MQTT in use: forge-ot publishes to the embedded broker. RabbitMQ: the exchanges, producer and consumer are built and tested (`forge_hub.broker`), and nothing in the running hub publishes to them yet (FB-446) |
| an S3 object store (RustFS as shipped) · Kafka | documents, archives and audit exports; the enterprise bus when volume requires it | in the compose stack, nothing stores an object yet; Kafka planned |

- Modules hold only Forge-issued credentials and never connect on their own. It is module requirement M-8, checked from each module's FMTS spec (F4).
- **Time in a database follows the time contract.** A time a module writes comes from its own governed clock or the hub's, never from the database's `now()`; the hub is to check the clocks of the databases it owns (FB-138, not built).
- A module keeps one local store of its own, and only one: the **store-and-forward buffer** the transport contract requires. It is not a database of the module's under M-8.
- Storage is polyglot by invariant: record types route to the engine that fits them; no single database serves every access pattern.
- Serving is API-first: consumers go through versioned APIs defined by FATS specs, never to a database directly.

note:
- The hub's health orchestrator probes all seven compose-stack components (`/v1/health`, `/readyz`, FB-006). Each probe is cut off after 3 s, and a component has at most one probe in flight however many health calls arrive. A probe whose client blocks (Kafka's, the object store's) runs on a daemon thread of the health module's own, never on the event loop's shared pool, so a store that accepts a connection and never answers is reported unreachable and holds one thread, not the hub's (FB-326; proved over every sequence in a bound, `.claude/skills/verify-hub-health-probes`). Three more components report only what the hub itself already holds, and ask nothing outside it: `record-store`, `shift-calendar` and, since FB-460, `clock-judgements` (unreachable until the hub has read its kept clock judgements, degraded while a change is not yet kept).

---

## Routing

```mermaid
flowchart LR
  R["ContextualRecord"] --> DR["DataRouter<br/>forge_hub.storage.router"]
  DR -- "time series" --> TS["TimescaleDB<br/>forge_ts.contextual_records"]
  DR -- "relational" --> PG["PostgreSQL<br/>forge_core · forge_canonical · mod_*"]
  DR -- "lineage" --> N["Neo4j"]
  DR -- "cache" --> RD["Redis"]
  DR -. "no entry" .-> DEF["default routes by data_type<br/>→ PostgreSQL fallback"]
```

- `forge_hub.storage.factory` builds the engines from configuration; the router picks the engine per record.
- Today the routing registry is in memory and empty on every start, so routing falls through the default routes by `data_type`. That is the subject of the one-schema-registry design record (D-10, below).

note:
- `forge_hub.storage.engines.timescale` writes every `RecordContext` slot (FB-013); the migration test holds the writer's column list equal to the table's.

---

## Migrations · Sixteen, and the Runner

| # | Creates |
|---|---|
| 001 | `forge_core` schema: adapters, records log, governance reports, schema entries |
| 002 | the six module schemas (`mod_wms`, `mod_mes`, `mod_erpi`, `mod_cmms`, `mod_nms`, `mod_ims`) and their roles, created `NOLOGIN` without a password (FB-099) |
| 003 | `forge_canonical` (data products) |
| 004 | TimescaleDB initialisation |
| 005 | lineage tables |
| 006 | `forge_ts.contextual_records` (the table the engine writes); its downgrade removes the schema (FB-101) |
| 007 | durable adapter registry and ingest log |
| 008 | `module_permissions` and `access_audit` (replaces two 001 tables, FB-003) |
| 009 | Schema Registry and equipment tables |
| 010 | the data product curation spec column |
| 011 | one column per `RecordContext` slot on contextual records |
| 012 | closes the placeholder login on spoke roles that 002's earlier text created, unless Forge issued the role |
| 013 | `forge_ts.contextual_records` keeps each record once (its key is the record id and its time) and gains a column for every field of the record the old writer dropped (FB-374) |
| 014 | why a record's time is not reliable (`time_doubt`, FB-420). It is not applied over a record stored before it that carries the mark, since no reason can be given to that record afterwards (only a development database holds any), and it is not taken back while a record holds a reason; either way it says so and stops |
| 015 | `forge_ts.clock_judgements`: the hub's judgement of each module's clock, one row per module (the state, held to the gate's three by the table, its cause, the tolerance class and since when), so that a refusal outlives the hub's process (FB-460). A hub whose database is not at this migration says so on its status and health and takes no record until it is |
| 016 | drops the default quality 006 gave `forge_ts.contextual_records` (FB-428): every writer states a quality, so a row written without one is refused by the table, never stored as GOOD. It changes no row, and its downgrade puts the default back |

```bash
forge migrate up | status | down
python -m forge_hub.storage.migrations.run up --target postgres     # the runner behind the CLI
```

- Online runs go through asyncpg on SQLAlchemy's async engine (FB-003).
- The whole downgrade runs in one transaction; head → base → head is verified clean on a throwaway TimescaleDB container (FB-098, FB-101).
- `forge-hub/tests/storage/test_migrations.py` reads the migration source and holds it to the models and the writers.

note:
- A migration is never edited after it has been applied somewhere; a repair is a new revision (012 is the pattern).
- Postgres and the time-series target share the chain; the hypertable step runs only when the timescaledb extension is present.

---

## Forge-Issued Credentials · `forge db access`

```bash
forge db access grant forge-mes mod_mes --level write
forge db access grant forge-mes forge_canonical --level read
forge db access issue forge-mes --host localhost      # prints DATABASE_URL=... once
forge db access list | revoke ...
```

- A module's schema is `mod_<service>`, derived from its id (`forge-wms` → `mod_wms`); an integration module named for its product keeps the schema of the function it serves through an explicit mapping (`forge-integ-erp-netsuite` → `mod_erpi`).
- A module role (`forge_mod_<x>`) has no way in until `issue` runs `ALTER ROLE … WITH LOGIN PASSWORD` with a password Forge generated; re-issuing rotates it.
- The password is shown once and never stored; the grant, the issue and every refusal are written to `forge_core.access_audit` (FB-003, FB-057 step 1).
- READ: usage and select, now and by default on future tables. WRITE: also insert, update, delete and sequences. ADMIN: also create on the schema (the interim MES bridge runs its own DDL through Prisma until the hub owns that DDL).
- Protected schemas (`forge_core`, `forge_canonical`, `curated`, `lineage`) cannot be granted for writing.

note:
- `PersistentAccessController` is the in-memory controller with every change written to the store the moment it is made; the storage factory and the CLI share it.
- Open: the bootstrap read grant on `forge_core` covers only the four tables that existed at 002 (FB-100, decided with FB-057 step 2).

---

## Observe → Shadow → Own

```mermaid
stateDiagram-v2
  [*] --> Observe: adapter reads the spoke's own database
  Observe --> Shadow: a shadow writer mirrors into the hub
  Shadow --> Own: ownership transfers to the hub schema
  Own --> [*]: the module holds only Forge-issued credentials
```

- The hybrid path from `forge-hub/docs/database-orchestration-framework.md`: adapters read spoke databases, a shadow writer mirrors into the hub, ownership transfers per module.
- Step 1 (grants and issued credentials) is delivered; steps 2–5 (the MES data into `mod_mes`) follow the forge-mes Go design, signed 2026-11-03 (FB-057, D-3).
- `forge_hub.storage.shadow` and `forge_hub.storage.backfill` are the shadow writer and the historical backfill.

note:
- "Own" is the end state for every management module: the module's schema lives in the hub's PostgreSQL and the module never carries a password it created itself.

---

## Two Schema Registries · D-10

| | F20 Schema Registry (`forge_hub.registry`) | Routing registry (`forge_hub.storage.registry`) |
|---|---|---|
| Served at | `/v1/schemas` (9 routes), Postgres tables from migration 009 | in-memory only; the `schema_entries` table from 001 is never written |
| Models | `SchemaMetadata`, `SchemaVersion`, integer versions, compatibility mode | `SchemaEntry` with engine, namespace, retention, authoritative spoke, status |
| Effect | the registry the hub exposes | empty on every start, so routing uses the default routes |

The design record `docs/decisions/one-schema-registry.md` (round 1 2026-10-26, signed 2026-11-03) folds routing into the F20 registry as a placement facet: ten proposals, eight questions answered by the owner one at a time, eight implementation steps, one PR each (FB-097, D-10).

note:
- This is the pattern for every design the owner must sign: a record with a status line, statements tagged [OWNER] / [FACT] / [PROPOSED] / [OPEN], numbered proposals and questions with proposed answers. Nobody signs on the owner's behalf.

---

## F3 · Honest State

| Gap | Backlog |
|---|---|
| `mod_mes` in the hub (MES data moves in) | FB-057 steps 2–5, in the signed forge-mes Go design's step order (D-3) |
| Backups and a restore procedure | no backlog id yet |
| The two registries converge | FB-097 (D-10) |
| Bootstrap read grant on `forge_core` partial | FB-100 |
| The hub does not check the clocks of its own databases | FB-138 |
| The hub's other stores (adapter registry, data products, lineage, schemas, equipment) are in memory and lost at a restart; PostgreSQL, Neo4j and Redis are not opened | FB-392 |
| Credentials for third-party systems: forge-creds is designed in its first form, the deployment's certificate authority (D-21 SF-14, D-23), with its offline half built (`forge_core.trust`); how it holds and hands over a third-party system's credentials is not yet designed | FB-142, within FB-293 |

**Next**: the headline section, governance.

---
<!-- SECTION F4, GOVERNANCE -->
<!-- .slide: id="f4--governance-fxts" -->

# F4 · Spec-First Governance

**Nav**: [← F3](#f3--storage-and-the-hubs-databases) · [⇤ TOC](#table-of-contents) · [⇅ Landing fork](#landing-fork) · [F5 →](#f5--the-forge-ot)

The spec is the contract. This section is the headline for contributors: spec-first governance, the four layers every framework shares, the family of frameworks and their state, what every framework must provide, hashing and the owner's approval, the anatomy of a FACTS spec, what every module must do (FMTS), and how to run the gates.

note:
- Source: `docs/PRINCIPLES.md` §3, `forge-core/docs/fxts/README.md`, `forge-core/docs/facts-developer-guide.md`, `docs/WHERE-WE-ARE.md` §3.9, `forge-core/src/python/forge_core/fxts`.

---

## Spec-First, Not Test-First

- **The spec defines what must exist and how it must behave**; the implementation serves the spec; the runner enforces conformance; the CI gate blocks deviation.
- A FATS spec that says `GET /v1/data-products/{id}` returns 200 with a given shape is a **prior commitment**, not a test of an existing endpoint.
- Drift is caught by the runner; a spec change is a visible diff in review.
- A behavioural change is a spec change, and a spec change is reviewed. No specification field is silently ignored.

Rules carried over from MDEMG's UxTS and confirmed in practice:

- A spec with zero assertions **fails**; it does not pass (the "0/0 problem").
- **Parity**: schema fields the runner does not enforce are reported, never ignored; a single unimplemented field is a hard fail.
- Runners produce structured verdicts with check IDs, spec references, violation details and timing, not bare pass/fail.

note:
- Lineage: FxTS is adapted from MDEMG's UxTS framework family. The same governed-memory tooling (MDEMG/Jiminy) watches over the agents working on this repository (F10).

---

## The Four Layers

```mermaid
flowchart TD
  S1["1 · Schema<br/>JSON Schema 2020-12: structure, required fields, enums, constraints"]
  S2["2 · Specs<br/>declarative JSON, one file per contract, diffable in PRs"]
  S3["3 · Runner<br/>Python harness: validates specs and the live system, emits a canonical report"]
  S4["4 · CI gate<br/>hard fail for contracts, soft fail for quality"]
  S1 --> S2 --> S3 --> S4
```

| Layer | Where |
|---|---|
| Schemas | `forge-core/contract/fxts/<framework>/schema/<framework>.schema.json`, every released version kept in `versions/` and listed with its hash in `schema-registry.json` |
| Specs | in the `fxts/<framework>/` folder of what each describes (D-17): a module's FACTS and FMTS specs in `forge-modules/<module>/fxts/`, the hub's FATS, FTTS, FVTS and FUTS specs in `forge-hub/fxts/`, the widget specs in `forge-modules/forge-display/fxts/futs/`; the governed lists in `forge-core/contract/lists/` |
| Runners | `forge-core/src/python/forge_core/fxts/<framework>/runners/`, over the shared runner in `forge_core.fxts.shared.runner` (hashing, verification, approval) |
| Gate | `forge governance check`, run by the `hub-python` CI job on every push, with the owner's accepted gaps in `forge-core/fxts/accepted-gaps.json`; `forge governance run` is the operator's path |

note:
- Hard fail blocks merges; soft fail warns. No framework is advisory-only.

---

## The Family

| Framework | Governs | State (2026-12-06) |
|---|---|---|
| **FACTS** · Forge Adapter Conformance Test Specification | a module's data contract: identity, capabilities, lifecycle, connection, data sources, context mapping, error handling, time governance | schema + runner + 9 specs, all approved |
| **FATS** · Forge API Test Specification | the hub's REST routes: route, method, authentication, status, errors, rate limit | schema + runner + 26 specs, one per served route, all approved; thin (FB-162) |
| **FTTS** · Forge Transport Test Specification | the hub-to-module transport | schema + runner + 1 spec, approved; of the signed transport contract only the agreement at Register is built (FB-164) |
| **FVTS** · Forge View Test Specification | module ↔ forge-display: points, objects (collections with a schema), alarms, actions, surfaces, profiles | schema 0.3.0 + runner + reference renderer + golden messages + 1 spec: the hub's own (approved); a sample fermenter contract is a test fixture of the framework, no module's spec (FB-078) |
| **FMTS** · Forge Module Test Specification | what every module must do: sixteen requirements, the time contract, waivers | schema 2.1.0 + runner + conformance kit + 9 specs, 8 approved |
| **FUTS** · Forge UI Test Specification | what a screen is made of: widget specs and view documents (laid-out screens) | schema 0.3.0 + runner + 16 specs (twelve widgets, the hub's four standard screens), all approved, and a reference view document that is a test fixture of the framework; nothing renders them yet (FB-181) |
| **FHTS** · Forge Hash Test Specification | the hash and owner approval of every spec above | hashing, verification, approval, revert, registry |
| FSMTS · Forge State Model Test Specification | machine and process state as released data: state models, bindings, couplings | designed and signed (D-25, 2026-11-28); nothing built; waits for the line (FB-337, FB-340) |
| FQTS · FSTS · FDTS · FLTS · FNTS · FOTS · FPTS | data quality · security · schema evolution · lineage · normalization · observability · performance | planned: a documentation page each, nothing in the code |

Governance is declarative by invariant: quality, lineage, normalization and security rules are specifications, not code paths.

**Every highly repeatable process has an FxTS spec and is built to it** (A-13). When something that will be done more than once is about to be built and no framework fits, that is a finding for `BACKLOG.md`, not a reason to invent an informal format.

note:
- `forge-core/docs/fxts/README.md` is the summary of this table with a page per framework; a test keeps it true to the code.
- Every FACTS spec validates. forge-ot's is written against schema 0.2.0, which added the words an OT adapter needs (FB-079, D-8).

---

## What Every Framework Provides (D-14)

A framework is either **planned** (a page that says so; no code, no specs) or it meets all twelve. Nothing in between. `docs/decisions/fxts-framework-baseline.md`, signed 2026-11-18; F-11 and F-12 added by the owner on 2026-11-24 (from D-19).

| # | Requirement | Today |
|---|---|---|
| F-1 | A stated purpose: which repeatable work it standardizes | ✅ |
| F-2 | A versioned schema, every released version kept, each with a hash the owner approves | ✅ |
| F-3 | A runner that enforces every schema field | ✅ |
| F-4 | Every spec carries a hash; a run fails when it does not verify or is not approved | ✅ |
| F-5 | Every spec lives in the `fxts/` folder of what it describes and is listed by `forge governance specs` | ✅ |
| F-6 | A blocking CI gate that names each failure it allows, with its backlog item | ✅ |
| F-7 | A check that was not run is reported as not run, never as passed | ✅ since 2026-11-23 (FB-265): until then a skipped check counted as passed. No test of the baseline holds it yet beyond the exhaustive check of the outcome rule (FB-266) |
| F-8 | A documentation page and a summary row stating the real state | ✅ |
| F-9 | `forge governance run`, `stamp`, `approve`, `validate-spec` work for it | ✅ |
| F-10 | Each spec records the schema version and hash it was approved against | ✅ |
| F-11 | Every verdict names its kind of evidence (`self`, `file`, `artifact`, `none`) | ✅ since D-19 step 1 |
| F-12 | Every claim a spec makes has a check of the real thing, or an accepted gap naming the backlog item that adds one | ✅ since D-19 step 2: no spec passes outright until such checks exist |

`tests/governance/test_framework_baseline.py` walks every framework against these on every run. Its list of allowed gaps is empty since 2026-11-19.

**Changing a schema** is a release, never an edit in place: edit `<framework>.schema.json`, raise the version in its `$id`, run `forge governance schema-release <framework> --summary "..."`, and the owner approves the new version's hash. `forge governance schemas` lists every version; `schema-diff` shows what changed and the step each change needs; `migrate-spec` moves a spec forward. A schema edited without a release fails the suite.

note:
- Why it exists: so that building FxTS specs does not generate excessive technical debt, by ensuring these core purposes are met with each new instantiation of an FxTS spec.
- Schema rules decided with it: within a major version a schema only gains; patch is wording, minor adds something optional, major adds a required field or removes or narrows anything and marks every spec for review. The owner approves each schema hash. The code is `forge-core/src/python/forge_core/fxts/shared/schemas.py`; the page is `forge-core/docs/fxts/FHTS.md`, "Schema Versions".
- Every run now gives three verdicts for a spec's standing: `hash-verified`, `hash-approved` and `schema-current`.

---

## FHTS · Hashing and the Owner Approval

```mermaid
stateDiagram-v2
  [*] --> unknown: spec without an integrity block
  unknown --> pending_review: forge governance stamp
  pending_review --> approved: forge governance approve, the owner only
  approved --> modified: content edited, hash no longer covers it
  modified --> pending_review: stamp (history entry, no approver)
  approved --> reverted: revert to a previous hash
  reverted --> pending_review: stamp
```

- Every governed spec carries an `integrity` block: `spec_hash`, `hash_state`, `previous_hash`, `approved_by`, `approved_at`, `change_history` naming who or what changed it.
- The content hash **leaves out the whole `integrity` block** (a history entry refers to the hash itself). The bytes it is taken over have a written definition, `sha256-c14n-v1` (`forge-core/docs/fxts/sha256-c14n-v1.md`): keys in byte order, no white space, ASCII only, and a number written from its own text.
- **A document is read strictly before it is hashed** (the admission record's §13, FB-478). A key written twice, a non-number, a number with an exponent and sixteen more faults are refused, each by one cause of the governed list `c14n-refusals`; a refused document is never hashed. One reader in Python (`forge_core.c14n`) and one in Go (`forge-core/src/go/c14n`) are held to the same vectors, so a module in Go works out the hash Python does, and a program in another language can be written from the definition alone.
- **An approval's signed form is defined, and not yet in use** (D-20 §14, FB-485). Today an approval is the owner's name in the integrity block. Its replacement is written down in `forge-core/docs/fxts/forge-approval-v1.md`: an approval record bound to the content, schema, binding and run it approves; one release manifest per approval act, signed once with the owner's security key, with touch and PIN, and naming the digest of the whole manifest before it, signatures included, so a signature taken off an old manifest is seen; and a strict check of that signature that refuses what OpenSSH itself accepts (no touch, a synced credential, a high ECDSA `s`). One verifier in Python (`forge_core.approvals`, `forge_core.trust.fido`) and one in Go are held to the same vectors, each refusal is one cause of the governed list `approval-refusals`, and OpenSSH verifies every signature that counts. The approvals move into it in part 2, with the owner's devices (FB-486).
- **A spec is also tied to its schema.** Its integrity block records the schema version and hash it was approved against, and `<framework>:schema-current` fails when that schema version is not approved, has changed, or is a major step behind.
- **A bad hash fails the run, in every framework.** The shared runner gives two verdicts for every spec: `<framework>:hash-verified` fails when the content no longer matches the recorded hash, and `<framework>:hash-approved` when the owner has not approved it. A spec with no hash fails both.
- **Only the owner approves** a spec hash. Agents re-stamp to `pending_review` and never approve on the owner's behalf. `approve` is refused when the hash no longer covers the content.
- The hub's Register check verifies a spoke's FACTS hash before accepting the spoke.

note:
- Problem P-7: the more AI assistance a team uses, the larger the risk of a silently relaxed timeout or dropped required field. Hashing makes the change visible in the spec's own history and fails CI until the owner approves it.

---

## A FACTS Spec, Anatomically

| Block | Declares |
|---|---|
| `adapter_identity` | id, name, version, tier (`OT`, `MES_MOM`, `ERP_BUSINESS`, `HISTORIAN`, `DOCUMENT`), type (`INGESTION`, `BIDIRECTIONAL`, `WRITE_ONLY`, `DISCOVERY_ONLY`) |
| `capabilities` | what the spoke can do: ingest, collect, backfill, subscribe, write, discover |
| `connection` | parameters, protocols, timeouts, retry policy |
| `data_sources` | each source the spoke reads or writes (GraphQL, REST, RabbitMQ, MQTT, gRPC, database, WebSocket …), with its schema reference |
| `context_mapping` | source field → Forge context field, and the enrichment rules the hub applies |
| `error_handling` | dead-letter policy, retry classes, what is fatal |
| `time_governance` | how the spoke is time-governed (one clock, FB-090): time source, sync protocol, clock-read method, probe cadence, which clock stamps its values, tolerance class, `fail_closed: true`, per-connection entries; required, checked by the blocking `facts:time-governed` |
| `sample_records` | records the runner validates against the data contract |
| `integrity` | the FHTS block |

- Nine specs today, one per module: forge-wms (the reference), forge-mes, forge-ims, forge-cmms, forge-nms, forge-historian, forge-scanner, forge-integ-erp-netsuite, forge-ot.
- The runner validates every spec against the JSON schema first (`facts:schema-valid`) and reads its enums from the schema (FB-080).
- The developer guide, `forge-core/docs/facts-developer-guide.md`, walks the schema, how to write a spec, running the runner, common failures and cross-spoke consistency.

note:
- Adapter tiers and what they mean: `docs/PRINCIPLES.md` §5. The OT tier's words entered FACTS with schema 0.2.0 (D-8, FB-079): a word only for a new meaning.

---

## FMTS · What Every Module Must Do (D-12)

FACTS says what a module's data looks like. FMTS says what a module must do before a hub admits it. `docs/decisions/forge-module-requirements.md`, signed 2026-11-17 and amended 2026-11-19; one spec per module, `<module>.fmts.json`.

| # | Requirement | Checked |
|---|---|---|
| M-1 | Speaks `forge.v1.AdapterService` to the hub over gRPC and nothing else | from the repository |
| M-2 | Has an approved FACTS spec, and its manifest matches it | from the repository |
| M-3 | Declares a **time contract** for every counterpart: its hub, each database, each plant-floor device, each third-party system | from the repository |
| M-4 | Implements the time exchange and reports its measurement | by the conformance kit |
| M-5 | Fails closed on a bad clock or a hub refusal, with the cause on its health | by the conformance kit |
| M-6 | Stamps UTC and never invents a source time | by the conformance kit |
| M-7 | Reports health, with refusals by cause | by the conformance kit |
| M-8 | Holds only Forge-issued credentials and owns no database connection | from the repository |
| M-9 | Ships no user interface code; describes its screens in FVTS specs | from the repository |
| M-10 | Declares its roles and scopes | from the repository |
| M-11 | Is built from the module SDK template for its language | from the repository |
| M-12 | Gives every record a stable record id | not yet: needs the transport contract (FB-164) |
| M-13 | Stores and forwards what it cannot deliver, with a declared capacity | not yet (FB-164) |
| M-14 | Says goodbye on a proper shutdown and declares a last will | the hub ends the session at a goodbye since FB-459; the last will is not built (FB-164) |
| M-15 | Refuses a command that arrives after its expiry; only for a module that declares process-control writes | not yet (FB-164); the declaration is checked now |
| M-16 | Applies each business write-back once by its id and confirms it; only for a module that declares it takes them | not yet (FB-164); the declaration is checked now |

- **The conformance kit** (`forge-hub/src/python/forge_hub/conformance.py`) runs the real hub on clocks it controls, puts the module's clock 5 s out, and checks that the hub refuses the module, that nothing is delivered, that the module's own health says why, and that it is readmitted when the clock is put right. The kit belongs to the hub and is handed to the runner; a runner handed none reports these checks as not run.
- **A waiver** is a requirement a module cannot meet yet, written in its spec with the reason and the backlog item that removes it. The owner approves it through the spec's hash; every run names it; it expires when its backlog item is closed. Three requirements are waived only with admin privileges: the two for time keeping (M-3, M-4) and refusing a late command (M-15).
- **A check that could not run is reported as `NOT_RUN`**, and a waived requirement as `WAIVED`. Neither is counted as passed: the run's outcome is `INCOMPLETE`, and `forge governance run` exits 3. Every module's run is incomplete today.

| Module | Kind | Approved | Waived |
|---|---|---|---|
| forge-wms, forge-cmms, forge-nms, forge-ims, forge-historian | management | yes | M-10 (no roles file exists yet); M-12 to M-14 |
| forge-scanner | management | yes | M-3 (no clock reader for handheld devices), M-10; M-12 to M-14 |
| forge-integ-erp-netsuite | integration | yes | M-10; M-12 to M-14 |
| forge-ot | ot | yes | M-10, M-11; M-12 to M-15 (it writes to process controllers) |
| forge-mes (the interim bridge) | management | no: the kit cannot drive a TypeScript process yet, and the owner accepted its refusal at admission (2026-12-02) | M-3, M-8, M-9, M-10, M-11; M-12 to M-14 and M-16 (it takes business write-backs) |

note:
- Driving forge-ot with the kit found four defects that its own tests, which use stand-ins for the tag registry, had hidden: a collect that could not run on the real registry, subscriptions that never fired, and a schema reference that would have made the hub refuse its registration and every record. That is what the kit is for.
- The hub does not yet demand an approved FMTS spec at Register (FB-140). M-12 to M-16 were added on 2026-11-19 from the transport contract; nothing can check them against a running module until that contract is built (FB-164).

---

## Governed Lists · Values That Can Grow

Some fields take a value from a list that must be able to grow: a new module function, a new protocol, a new data class. If the list lived in the schema, every new entry would be a new schema version. So the lists live outside it (owner, 2026-11-19 and 20): eight today.

| List | A spec uses it for | Entries today |
|---|---|---|
| Module functions | what service a module performs | mes, wms, cmms, erp, nms, ims, historian, scanner, ot, display, creds, mpc, qms, lims |
| Application-side protocols | how an integration module reaches its application | rest, graphql, mqtt, opc-ua, sql, amqp, file |
| Data classes | what a module carries on its link | thirteen parents (next table) |
| Pruning strategies | what a module does when its buffer is full | drop-oldest (the default), by-class-priority |
| Container kinds | how a container of a screen arranges its children | fixed, reflow, switch |
| Time doubts | why a record's time is not reliable for sequence (`time_quality.doubt`) | moved, repeated, too-wide, after-arrival, other-clock, clock-unreadable, before-readings, room-full, module-stopped, collected-early |
| Certificate roles | the certificate profile of the trust root (D-23 T-4): who issues each role, its id, its key usages | certificate-root, hub-intermediate, hub-leaf, module-leaf |
| Hard limits | what no level of the chain of command may decide for itself (D-17 §11.5); enforcement is FB-233 | safety-interlock, self-grant, grant-beyond-holding, owner-approval |

- Each list is a file in `forge-core/contract/lists/`, **hashed and approved by the owner like a spec**. `forge governance specs` shows it; `stamp` and `approve` work on it.
- The schema says only "an entry of the list"; the runner checks it. A list that does not verify, or that the owner has not approved, fails every module spec.
- **To add an entry**: edit the list, stamp it, and the owner approves it. No schema version, no spec touched.
- **The time doubts are chosen by a record, not by a spec.** The code holds exactly the list's entries (`forge_core.clock.TimeDoubt`), and a test fails, naming the entry, when the two differ. A new reason is a release of the list and of the code together.

**Data classes are parents and sub-classes.** A class is named `parent` or `parent.child`. A parent has exactly one rule; a sub-class inherits it and may only tighten its numbers, so a hub that knows only the parents still handles a new sub-class safely.

| Going up | Rule | Going down | Rule |
|---|---|---|---|
| raw | at least once, stored and forwarded | control | a command: at most once, never stored, expires |
| curated | at least once, relaxed | write-back | once and only once, kept while a link is down |
| historical | at least once, slow, may be scheduled | config | the newest wins, kept until delivered |
| alarm | at least once, tighter than raw | security | highest priority, never stored in clear, never replayed |
| audit | at least once, never pruned | **Both ways** | |
| status | health, goodbye, last will; not buffered | request | answered within a deadline, never stored |
| live | the latest wins, never stored | artifact | in pieces, resumable, verified by hash |

note:
- Whether a class travels module to hub, hub to module or hub to hub is an attribute of the class, not a class of its own. `control` travels hub to module only.
- The numbers of each class (keepalive, deadlines, batch, buffer, expiry) are settled when the transport contract is built (FB-164). The code is `forge-core/src/python/forge_core/fxts/shared/lists.py`.

---

## Running the Gates

```bash
forge governance specs                       # every spec's hash state, approver, hash still verifies?
                                             # a spec that cannot be read is a row, state `refused`, with the cause
forge governance specs --pending             # what awaits the owner
forge archive list                           # what was retired from the tree, and where its last version is
forge archive show <id>                      # read a retired file from the history
scripts/tla/tlc.sh <Model.tla>               # the TLA+ model checker, pinned by checksum, fetched on first use
uv run pytest tests/modules/ot/control/test_review_gate_exhaustive.py -q    # the write review gate: every sequence and interleaving in a bound
uv run pytest forge-core/tests/alarming/test_state_machine_exhaustive.py -q # the alarm state machine: every configuration, no bound
forge governance validate-spec <spec.json>   # against the schema version it declares
forge governance schemas                     # every schema version, its step, hash and approval
forge governance index                       # rewrite the generated indexes (forge-core/fxts, forge-hub/fxts); --check fails when one is stale
forge governance run facts forge-wms           # one framework, one spec; exit 0 passed, 1 failed, 3 incomplete
forge governance check                         # the gate: every framework over every governed spec, as CI runs it
forge governance evidence fats                 # what each check rests on: the spec itself, another file, or the real thing
forge governance run fats "POST /v1/schemas"   # an API spec by its identity, a method and a path
forge governance gaps                          # the accepted gaps, and whether the owner approved each
forge governance stamp <spec.json>           # after an edit: history entry, pending_review, no approver
forge governance approve <spec.json> --by reh3376   # the owner, on their own word, never on their behalf
```

- `run` covers FATS, FACTS, FVTS, FTTS, FMTS and FUTS (FB-021, FB-083, FB-135). A run ends as `PASS`, `FAIL` or `INCOMPLETE`, with exit codes 0, 1 and 3: it passes only when every check ran and passed, and it lists every check that did not run or is waived (FB-265). A run that is not asked for live checks says so and is incomplete. Each verdict names what it reached (`reached`) and so the kind of evidence it rests on; each claim of the spec (a property its schema marks `claim`) that no check of the real thing reached in the run is listed per section as `<fw>:evidence-<section>`, not run (D-19).
- **The gate** is `forge governance check`, and CI runs it on every push. A check that fails or did not run gets through only by an *accepted gap*: an entry of `forge-core/fxts/accepted-gaps.json` that names the spec, the check, an open backlog item and the reason, and that the owner approved as it is now (`forge governance gap-approve`). Changing an entry ends its approval; an entry whose gap is closed, or whose backlog item is closed, stops the gate until it is removed. So the list of accepted gaps grows only on the owner's word and shrinks as the work is done. A broken check, a stale index or a bad schema registry never gets through (FB-266). Nor does a file out of place: every file in a governed folder must be one known kind, and a spec or governed list found anywhere else is refused, except samples under `tests/**/fixtures/`; two specs with one identity are refused too, and an API spec's identity is its method and its path (FB-268).
- FATS is not yet held in both directions: the audit of 2026-11-23 found that 22 of the hub's 50 API routes have no spec, and that the inventory test covers only the context and schema routes (FB-269).
- The FVTS runner has a render-profile baseline and golden messages; a module can only tighten the baseline, never loosen it.

note:
- A new hub route comes with a FATS spec; a new module comes with its FACTS and FMTS specs; when a module exposes a screen it adds an FVTS spec; a new widget gets a FUTS widget spec and a standard screen is a FUTS view document. The gate is where a forgotten one is found.
- After any edit a spec is stamped (`stamp`). It then awaits the owner. Nobody else writes an approval.

---

## F4 · Honest State

| Gap | Backlog / decision |
|---|---|
| The time contract is declared by every module and checked for form; nothing reads the clocks of databases or third-party systems yet | FB-138, FB-139 (with FB-117 and FB-120) |
| The JSON documents outside FxTS (adapter manifests, the OT control configuration, the golden-message sets) carry no schema version | FB-171 |
| The FATS specs declare no request or response shapes | FB-162 |
| The hub does not demand an approved FMTS spec at Register; the scaffold does not generate one | FB-140 |
| No module ships a roles file, and the roles file has no FxTS spec of its own | FB-141 |
| The conformance kit cannot drive a module in another process or language | FB-155 |
| One spec is not approved, `forge-mes.fmts.json`: the kit cannot drive the interim bridge, and the owner accepted on 2026-12-02 that the bridge is refused at admission, once admission is built, until it is replaced or retired | FB-155, FB-286 |

**Next**: the module that reaches the plant floor.

---

<!-- SECTION F5, OT MODULE -->
<!-- .slide: id="f5--the-forge-ot" -->

# F5 · The Plant-Floor Module (forge-ot)

**Nav**: [← F4](#f4--governance-fxts) · [⇤ TOC](#table-of-contents) · [⇅ Landing fork](#landing-fork) · [F6 →](#f6--modules-the-sdk-and-forge-display)

forge-ot is the most mature module: the one that talks to PLCs and OPC UA servers. Its module id is `forge-ot` everywhere since 2026-11-18 (it had carried three different ids). This section covers the tag engine, ISA-18.2 alarming, the control-write defense chain, the MES changeover, the scripting SDK, the Ignition bridge, the one-clock principle, and the three-layer process control framework the owner decided on 2026-11-13 (D-11). A subscribed value travels from the OPC UA library through one ordered delivery per subscription (`opcua_client/delivery.py`): the callback gets each value once, in the order it arrived, or the value is counted as dropped with its cause on the connection's health. That promise is checked on the real code over every sequence in a bound (`.claude/skills/verify-ot-subscription-delivery`) and on the library's own server (FB-329). The alarm engine holds one alarm for a condition and takes every state decision from the alarm state machine: it turns readings of the condition into the machine's events and decides no state itself. Both are checked on the real code, the machine over every configuration and the engine against the machine over every sequence in a bound (`.claude/skills/verify-alarm-state-machine`, FB-335). A shelve is the engine's own record and not the machine's: an end on two clocks, the wall clock people are shown and a steady clock for the duration asked, and it is over when either is reached. Every operation that changes an alarm takes its turn (`_turn`), which first ends each shelve whose time is up through the machine's UNSHELVE; and the engine sets its own wake-up for the earliest end on the loop the operation ran on, so nothing has to be started for a shelve to end (FB-330). Nothing in forge-ot's runtime constructs the alarm engine yet (FB-115). Each value forge-ot marks as not reliable for sequence says why, with a code from the governed list `time-doubts` (FB-420 part 2, 2026-12-04), and two tests hold that no mark is left without a reason over every combination and every interleaving in a bound.

note:
- Source: `docs/VISION.md` P-4 and P-6, `docs/WHERE-WE-ARE.md` §3.5, `forge-modules/forge-ot/src/python/forge_ot`, `docs/PRINCIPLES.md` §2 (one clock), `docs/decisions/process-control-framework.md` (D-11).

---

## What It Is

- A **thin, open wrapper over OPC-UA**: asyncua owns the wire protocol (pinned `==2.1.0`, FB-085); Forge owns tags, alarms, writes, scripting and history.
- Hosted **inside the hub** with PLC connections, supervision and liveness (`forge_ot.host`, FB-069, FB-070).
- It is held to the module requirements like any module: its FMTS spec is approved, and the conformance kit drives it on a real tag registry through `forge-modules/forge-ot/src/python/forge_ot/conformance.py`.
- Replaces the vendor SCADA/HMI layer (Ignition) problem by problem: tag engine, alarming, scripting SDK, i3X-shaped REST, MQTT; where a site keeps its vendor product, the **Ignition bridge** runs a read-only parallel validation.
- HMI/SCADA itself is an optional module activated per site (decision A-4); forge-display renders the surfaces (A-3).

| Subsystem | Package |
|---|---|
| OPC-UA client, path normalisation (OPC-UA ↔ Ignition ↔ Forge) | `opcua_client` |
| Tag engine: definitions, registry, UDT templates, persistence, six provider types and the acquisition engine that runs them | `tag_engine` |
| ISA-18.2 alarming: state machine, detector, engine, integrations, API | `alarming` |
| Control writes: validation, review, interlocks, authorization, write engine, audit, recipe integration | `control` |
| MQTT: publisher, subscriber, tag publisher, topic router, Sparkplug B, rate limiter | `mqtt` |
| Ignition bridge: adapter, REST client, tag mapper, dual-write validator, health dashboard | `bridge` |
| i3X (CESMII) models and router; context resolvers, the record builder and the old store-and-forward buffer (SQLite, `store_forward.py`) | `i3x`, `context` |

note:
- Phases 1–6 of the OT plan are complete; phase numbering history is in `docs/ROADMAP.md` §7.
- forge-ot is the only module with a store-and-forward buffer today. The transport contract makes one part of every module (F2), provided by the SDK.

---

## Tags and Providers

| Provider | Serves |
|---|---|
| `opcua_provider` | direct OPC-UA reads |
| `memory_provider` | in-memory tags |
| `expression_provider` | calculated tags |
| `query_provider` | SQL-driven tags |
| `virtual_provider` | virtual and derived tags |
| `event_provider` | event-driven tags |
| `base` | the provider protocol |
| `acquisition` | not a provider: the acquisition engine that starts, runs and stops the providers in order |

- `TagDefinition`, `TagValue`, `QualityCode`, `DataType` are the models; every value carries quality.
- **Where a value belongs is declared** (FB-375). A tag's definition names its machine and its area (`equipment_id`, `area`), and the module's control configuration names the site (`site`, with no default); every OT record carries those three, and nothing is read from the shape of the tag path. A tag that declares no machine or no area, or that puts a machine in another area than an earlier tag did, is refused when the site's tags are loaded: each refused definition is on the module's status with its file and its cause (`tags_refused`), counted on its health under `tag_refused`, and the module is degraded from its start. The check is `.claude/skills/verify-ot-declared-place`: 756 cases through the real loader, registry and record builder. The lot and the operating mode are resolved by area when something sets them; the batch context resolver wired to MES is open (FB-020). The Ignition bridge's records state no machine and no area yet (FB-468).

note:
- The OT module's `DataValue` and `TagValue` still coerce a naive datetime to UTC because OPC UA `DateTime` is UTC by definition; the source-time correction landed with FB-088 and FB-094 on 2026-11-13 (below).

---

## Alarms · ISA-18.2

```mermaid
stateDiagram-v2
  Normal --> Unacknowledged: condition true
  Unacknowledged --> Acknowledged: operator acknowledges
  Acknowledged --> Normal: condition clears
  Unacknowledged --> RTN_Unacknowledged: condition clears first
  RTN_Unacknowledged --> Normal: operator acknowledges
  Normal --> Shelved: operator shelves (timed)
  Shelved --> Normal: shelf expires
  Normal --> Suppressed_by_design: designed suppression
  Normal --> Out_of_service: taken out of service
```

- Seven-state ISA-18.2 machine, nine alarm types (HI, HIHI, LO, LOLO, digital, rate-of-change, quality, communication, custom).
- The engine, its machine and its models are forge-core's (`forge_core.alarming`), shared by the hub and the modules since FB-420; forge-ot keeps the detector that turns tag values into alarms, a dict-based API handler that no route serves yet, and the integrations (MQTT publish, RabbitMQ fan-out, CMMS work requests, historian notes, scripting hooks), none composed in the running hub yet (FB-115).
- The hub runs an engine of its own (FB-420 part 1): `GET /v1/alarms` lists what is not NORMAL, most severe first (permission `alarms:read`); `POST /v1/alarms/{id}/acknowledge` acknowledges as the signed-in person, who is recorded on the alarm (permission `alarms:acknowledge`). Nothing raises an alarm in it yet (FB-115, FB-432). The alert and the issue for unreliable data wait for one alarm pipeline in each hub, with alarm definitions as a spec, built first after the line (the owner, 2026-12-02).

note:
- Alarm presentation (annunciation, priority colours, staleness) is forge-display's job from the FVTS spec, not the module's.

---

## Control Writes · The Defense Chain (A-7)

```mermaid
flowchart TD
  U["A UI asks for a write<br/>(it cannot make one)"] --> V["1 · Validation<br/>type · range · writability"]
  V --> R["2 · Write review<br/>stage → current value + single-use token<br/>commit presents the token + a reason code"]
  R --> I["3 · Interlocks<br/>fnmatch patterns, seven condition types<br/>bypass only by an admin with a reason"]
  I --> A["4 · Authorization<br/>role per area and tag pattern"]
  A --> W["5 · Write + read-back confirmation"]
  W --> AU["6 · Audit<br/>hub store + external MQTT publisher"]
```

- Safety stays in the core: roles, interlocks, confirmation, read-back and audit are enforced server-side by forge-ot in its hub, never only in a UI.
- A write to a controller tag is a **command**, the only thing the transport contract calls one, and commands follow its OT half (F2): delivered at most once, never stored or queued, with an expiry. forge-ot declares process-control writes in its module spec, so requirement M-15 (refuse a command past its expiry) binds it. A write that could not be delivered at once is reported, and the person or logic that issued it decides again. Expiry is decided (D-15) and not built.
- Server-side two-step review with reason codes and `REJECTED_REVIEW` since FB-074; multi-party approval follows the role model (D-1, signed 2026-11-03; FB-075).
- The audit record goes to the hub store and to an external publisher (FB-066, FB-067).
- The FVTS contract binds every UI action to a required role, a confirmation mode and the statuses it must handle; the user's role decides whether a write is allowed, on any render profile (owner, 2026-11-19; a site may switch writes off for a profile).

note:
- "Solved when": no path exists from any interface to a PLC that does not pass the chain, and every write is reconstructible from the audit log (`docs/VISION.md` P-6).

---

## The MES Changeover

- The orchestrator runs the changeover sequence against the PLC through the **CIP runner**, with recipe integration turning an MES recipe into batched PLC writes through the defense chain (FB-062, FB-065).
- REST endpoints for confirm-start, retry-recipe, resume and connection restart sit behind the hub's `adapters:write` scope; the hub user is the actor on the MES write, the audit record and the events (FB-082).

| Capability | State |
|---|---|
| Orchestrator, CIP runner, recipe integration, REST | ✅ |
| Endpoints behind a hub scope | ✅ FB-082 |
| Batch context resolver wired to MES | ⬜ FB-020 |

note:
- The interim MES bridge is the counterpart today; the Go forge-mes module takes over the changeover and MQTT in M3 (phases 2–3 of FB-076).

---

## The Scripting SDK · `forge.*` Replaces `system.*`

| Module | Replaces | Key functions |
|---|---|---|
| `forge.tag` | `system.tag.*` | `read`, `write`, `browse`, `get_config`, `exists` |
| `forge.db` | `system.db.*` | `query`, `named_query`, `transaction`, `scalar` |
| `forge.net` | `system.net.*` | `http_get`, `http_post`, `http_put`, `http_delete` |
| `forge.alarm` | `system.alarm.*` | `get_active`, `ack`, `trigger`, `shelve`, `get_history` |
| `forge.log` · `forge.date` · `forge.dataset` | `system.util.getLogger`, `system.date.*`, `system.dataset.*` | logging, date handling with Java → Python pattern conversion, tabular data |
| `forge.perspective` · `forge.file` · `forge.util` · `forge.security` | `system.perspective.*`, `system.file.*`, `system.util.*`, `system.security.*` | UI interaction, sandboxed files, JSON and messaging, user and role queries |

- Python 3.12+ engine replacing Jython 2.7: discovery, loading, hot reload; a PEP 302 import allow-list sandbox; `@timer`, `@on_tag_change`, `@api.route` triggers; area and tag-pattern RBAC; an append-only audit ring buffer.
- The migration map covers all 52 `system.*` calls; 42 Tier 1 scripts are identified for conversion (`docs/p7-forge-ot/`).

note:
- The SDK lives in `forge-core/src/python/forge_core/sdk/scripting` (the `forge.*` modules are in `modules/`); no user scripts are in the repository.

---

## One Clock, Governed by the Hub

```mermaid
flowchart TD
  E["Enterprise hub<br/>the time authority"] --> S["Site hub<br/>governs the clocks of everything attached to it"]
  S --> M["Modules and spokes<br/>offset measured at every link"]
  M --> D["Devices and servers<br/>PLC, OPC-UA server, MES host: clocks read, offsets applied"]
  S -. "outside tolerance" .-> X["refused (fail closed)"]
```

The owner's principle (2026-10-18): records from different sources only reconcile if their timestamps come from the same master time. This slide is the plant-floor view; F9 covers one clock across the whole platform.

| Rule | State |
|---|---|
| Every stored timestamp is UTC and timezone-aware; naive rejected at the model | ✅ FB-014 |
| The hub stamps receipt with its own clock | ✅ FB-087 |
| The offset of every connected clock is measured, recorded and surfaced | ✅ FB-089 (provisional 1 s tolerance, warning only) |
| A tag's `source_time` is device time corrected to master by the device's measured offset, original stamp and offset recorded | 🟡 FB-088 done 2026-11-13 (no invented stamp; the stamping clock named once declared); FB-094 steps 2 and 3 done 2026-11-13 (the server's clock is read on every OPC-UA response and on a runtime probe cadence, and the source and server stamps are corrected by its filtered offset at the spoke, the stamp as sent, the offset and the time quality kept); step 6 done too (every tag declares `max_sampling_uncertainty_ms`, refused at load when the acquisition cannot meet it; the bound is on every value), so FB-094 is complete for what the tree has; FB-090 done 2026-11-13 (the FACTS declaration); design record `docs/decisions/one-clock-ot-source-time.md` signed 2026-11-03 |
| A PLC connection's clock is read once a second and each value is judged between two readings: a clock that differs is corrected, one set while it runs is shown as a fault and its values marked not reliable (`WIDE`), one that brings no time three readings in a row stops delivering until three readings bring it back (`UNREADABLE`); never silent | ✅ FB-093 (2026-11-15), FB-389, the OT links |
| Hub time in the contract: every spoke takes time from its hub and is measured two-way | ✅ FB-092 (2026-11-15) |
| A spoke outside tolerance, or one that reports no measurement, is refused by its hub | ✅ FB-093's hub half (2026-11-17); hub to hub is FB-118 |
| Per-spoke declaration of time governance; a quality dimension for time | 🟡 FB-090 done 2026-11-13 (FACTS `time_governance`: clock origin, probe cadence, tolerance class, fail closed); FB-091 (the quality dimension and the offset assumed on an offset-less stamp) |

note:
- The OPC-UA converter stores `SourceTimestamp` as the server sends it and, since FB-088 (2026-11-13), invents nothing when it is absent: the value is refused unless the connection declares origin `forge`. Since FB-094 steps 2 and 3 (2026-11-13) the server's clock is read on every response and on the probe cadence, keyed by the clock measured, and each stamp is corrected by that clock's filtered offset where it enters, the stamp as sent and the offset kept on the record. That row is marked 🟡 deliberately: the principle says a device whose clock cannot be read is not a valid source.
- D-9 chooses among established standards: NTP/chrony strata mirroring the hub hierarchy, PTP/IEEE 1588 on the plant network, NTP four-timestamp measurement in-band, IEC 61850-5 tolerance classes, IEC 61850 `TimeQuality` and OPC UA `DataValue` fields on the record.
- The deployment requirement (the NTP/PTP chain from the top hub, the tolerance classes, what fails closed, a new-site checklist) is `forge-hub/docs/clock-discipline.md` (FB-090).

---

## Three Layers of Control · PC-L1 / PC-L2 / PC-L3 (D-11)

```mermaid
flowchart TD
  G["User goals<br/>a structured goal spec: metric, target, horizon, constraints, priority"] --> L3
  L3["PC-L3 · SME agents<br/>a language model plus deterministic tools; acts on an area as a whole"]
  L3 -- "acts only on PC-L2 (H-1)" --> L2
  L3 -. "schedule change requests, through forge_core" .-> MES["The MES owns the schedule"]
  L2["PC-L2 · the MPC Supervisor module<br/>MPC/APC deployments near the PLC, plus the supervisory mechanisms PC-L3 acts through"]
  L2 -- "every PLC write through the local hub's OT write engine (A-7)" --> L1
  L1["PC-L1 · PID in the PLC<br/>plus PLC-side logic an engineer writes: heartbeat, MPC-mode handshake, baseline gains, shed, clamps, take-over tag"]
```

- **New, not the classic control hierarchy** (owner, F-2): portions of layers 1 and 2 have run in industry for years; the whole, with PC-L3 and the autonomy model, has not. The distillery's seven batch processes are an example only; the framework is for every industry Forge serves (F-6).
- **One vocabulary for PID and MPC**: PV (the variable controlled), SP (its target), MV (what the controller moves), DV (a disturbance); "CV" is retired because it means two different things (V-1 to V-4). Logix `PIDE.CV` maps to MV at the PLC boundary.
- **PC-L2's two goals**: consistent control of a complex loop, and predicting disturbances to act before they manifest (F-3); it improves its own model and tuning (F-4) under the autonomy model on the next slide.
- **Strict adjacency** (H-1): PC-L3 reaches PC-L1 only through PC-L2; if PC-L2 is offline, PC-L3 writes recommendation logs only (H-8).

note:
- Source: `docs/decisions/process-control-framework.md` §1, §2.1 and §2.2, with the companion context in `docs/decisions/process-control-framework-context.md`. The layers are named PC-L1/2/3 so they cannot be confused with the reference architecture's L1–L5 or with ISA-95 levels (V-5).

---

## What Never Changes, and How Autonomy Is Earned

| # | Hard invariant (no setting, rollout profile or earned autonomy relaxes it) |
|---|---|
| H-1 | each layer affects only the layer directly below it |
| H-2 | no PLC code is generated or edited on a PLC; recommendations only, an engineer writes the logic |
| H-3 · H-4 | no layer writes to safety systems; none forces, bypasses or overrides an interlock or permissive |
| H-5 | PLC-side clamps range- and rate-check every value PC-L2 writes |
| H-6 | the operator can always take a loop out of MPC mode, immediately, from the plant's own HMI (UI-1) |
| H-8 | PC-L2 offline: PC-L3 knows it, cannot effect change, writes recommendation logs only |

- Every PC-L2 self-improvement category (model parameters, tuning, model structure, operating limits) and every PC-L3 action type (targets; limits and priorities; controller configuration; schedule requests) is **Off**, **Propose** or **Autonomous**; everything ships **Off** (AU-1, L2-10, L3-4).
- Autonomy is **earned per category**: four confidence signals (prediction accuracy, the outcome of promoted changes, the human agreement rate, shadow-run performance), each over its own threshold, for a duration and a minimum number of evaluated events; the framework ships no values, a user enters them; a person grants the switch by default; revocation is automatic (AU-3 to AU-9).
- Changes are versioned and validated by a backtest plus a shadow run; rollback is a default an administrator may adjust, and without it a category is Propose at most (AU-10 to AU-16). Shed: heartbeat bad, and the PID resumes in auto at the last SP with the baseline gains stored in the PLC (L2-5).
- Permissions reuse Forge's model: a service identity per controller with `ot:tag:write` on its own tags, never `ot:interlock:bypass` (L2-13).

note:
- Record §2.2, §2.3 and §2.5; the autonomy model is one mechanism for both layers (L3-5), built and audited once.

---

## Process Control · Where It Stands

| Item | State |
|---|---|
| Decision record signed by the owner (rounds 1 to 3, Q-1 to Q-50) | ✅ 2026-11-13 (D-11, the owner's PR 93) |
| Forge review of the tree for O-2 to O-4 (write path, scopes, loop model, schemas, FVTS, one clock) | ✅ 2026-11-13, record §4a; FB-112 recorded |
| Framework FSD, then PC-L1, PC-L2 and PC-L3 FSDs; an FxTS spec per contract before code | ⬜ FB-110, after the owner's round-4 answers (nine questions: the FSDs' home and format, the module's language O-2, the mapping O-3, a `CONTROLLER` write origin, the PLC contract's home, batch phase as a context field, a one-clock refusal as a shed event, publication before the prior-art search, a provenance line) |
| The MPC Supervisor module (all of PC-L2; a new build to the SDK) | ⬜ language decided after the review (O-2) |
| Controller write path: a `CONTROLLER` origin, a cycle write, a heartbeat class, write timing on the status | ⬜ FB-112, designed in the PC-L2 FSD |
| PC-L3 agent topology | [OPEN] O-1; the FSD notes it undecided |
| Prior-art search on the framework's novelty | ⬜ FB-111, before any IP filing or public positioning |

- What the tree gives it today: the OT write engine's defense chain (one tag per write, pre-read, write, read-back, audit), OPC UA to Logix, the decision models for proposals and approvals, and the one-clock rules every spoke follows: an MPC deployment is a spoke, so its FACTS `time_governance` declaration applies and a refused connection sheds its loops.
- Nothing of the framework is implemented, and nothing is before its FSD (WS-12). Since 2026-11-30 process control waits until the line reaches it (A-23).

note:
- `docs/ROADMAP.md` WS-12 and D-11; `docs/WHERE-WE-ARE.md` §3.13. The record's §4a holds the review's facts and its [PROPOSED] answers; the owner's signature does not cover those.

---

## F5 · Honest State

| Gap | Backlog / decision |
|---|---|
| forge-ot reaches controllers through OPC UA only; clock readers for Logix, S7 and Modbus come with their drivers; the FACTS declaration is in place | FB-117 (FB-094 and FB-090 done 2026-11-13; FB-389 judges OPC UA clocks since 2026-12-01) |
| The manifest's data contract still differs from the approved FACTS spec in tier vocabulary, output format and context fields; the hub warns | FB-158 |
| forge-ot's host composes no alarm engine of its own and serves no alarm route; the hub runs one that nothing feeds yet (FB-420 part 1) | FB-115, FB-432 |
| Not built from an SDK template (waived in its module spec) | FB-146 |
| Batch context resolver wired to MES | FB-020 |
| How often a controller's clock is read is not held where it is set: the manifest and approved spec say 30 s, a connection's default is 1 s | FB-434 |
| The three-layer process control framework: decided (D-11), not built; FSDs after the owner's round-4 answers, and after the line (A-23) | FB-110, FB-111, FB-112 |

**Next**: how modules are built and shown.

---

<!-- SECTION F6, MODULES -->
<!-- .slide: id="f6--modules-the-sdk-and-forge-display" -->

# F6 · Modules, the Module Builder and forge-display

**Nav**: [← F5](#f5--the-forge-ot) · [⇤ TOC](#table-of-contents) · [⇅ Landing fork](#landing-fork) · [F7 →](#f7--context-curation-and-decisions)

How capability enters Forge: the kinds of module and their names, what a module is made of, the order in which they are built, the Python adapter template that exists today, what exists in Go, the interim MES bridge, forge-display and its designer, and the integration modules an installation builds for itself.

note:
- Source: `docs/ROADMAP.md` §1 (A-2, A-3, A-5, A-14, A-17, A-18, A-19), `docs/decisions/forge-module-requirements.md` (D-12), `docs/decisions/integration-module-builder.md` (D-13), `forge-core/docs/module-builder.md`, `forge-core/docs/fxts/FVTS.md`, `forge-core/docs/fxts/FMTS.md`.

---

## The Kinds of Module and Their Names

Everything that registers with a hub is a module, and every module meets the same requirements (F4).

| Kind | What it is | Named | Today |
|---|---|---|---|
| **Management** | a module Forge builds for a business function | `forge-<service>` | forge-mes, forge-wms, forge-cmms, forge-nms, forge-ims, forge-historian, forge-scanner |
| **Integration** | connects Forge to one third-party product; the only place that product's API is called | `forge-integ-<function>-<product>` | forge-integ-erp-netsuite |
| **OT** | talks to plant-floor devices | `forge-ot` | forge-ot |
| **Display** | produces every user interface | `forge-display` | not built |

- Every module also has an **alias**, its shortcut name: `wms`, `cmms`, `netsuite`, `ot`. It is in the module's FMTS spec and is unique among the modules.
- Every module has a **function**, the service it performs, from a governed list: `forge-wms` has function `wms`, and `forge-integ-erp-netsuite` has function `erp`. Kind says how the module comes to exist; function says what it is for.
- An integration module's spec has an **integration section**: the product, the versions supported, the protocols used, whether Forge reads, writes or both, who owns the application at the site, and the name of the credential it needs.
- **The management modules are Forge's own.** Existing applications were the examples they are built from; they are not connectors to those applications. Read their code with that in mind: a module's Python adapter today holds the data contract taken from its example (sources, context mapping, record shapes), and the module's own logic, storage and screens are still to be built.
- **An integration module has two sides.** Its hub side is gRPC only. Its application side reaches the product through one or more protocols from a list that can grow: REST, GraphQL, MQTT, OPC UA, SQL, and others when needed.
- **No existing company is named in this repository** (A-16). A third-party product that an integration module integrates may be named, because the module has to name it.

note:
- The names changed on 2026-11-18 and 19 during the owner's review of the module specs. An older name met in history or in a document's record of a past decision is the same module.

---

## What a Module Is Made Of

```mermaid
flowchart TD
  M["A module"] --> MAN["manifest<br/>what it registers with"]
  M --> FA["FACTS spec<br/>its data contract and time governance"]
  M --> FM["FMTS spec<br/>the sixteen requirements, the time contract, waivers"]
  M --> FV["FVTS specs<br/>its screens, for forge-display to render"]
  M --> RO["roles file<br/>its roles and scopes"]
  M --> CODE["code from the module SDK template<br/>Go, with Python scripting for customization"]
  M --> BUF["store-and-forward buffer<br/>the one local store it may keep"]
  FA --> H["the hub checks the manifest against the FACTS spec at Register"]
  FM --> K["the conformance kit runs the module against a reference hub"]
```

| A module has | A module does not have |
|---|---|
| specs that the owner (or an installation's approver) has approved | a database connection of its own: the hub owns the databases (A-6) |
| a time contract with every counterpart | user interface code: it describes its screens and forge-display renders them (A-3) |
| a session with its hub, over gRPC | any other way to reach the hub, or any direct link to another module |
| Forge-issued credentials | a credential it created or stores itself |

note:
- Today no module ships a roles file (the requirement is waived everywhere, FB-141), no module has screens described yet (the only FVTS spec is the hub's own), and no module is on the Go template because it does not exist yet. The table is the target; F4's module table says where each module stands.

---

## The Order of Building

**The line comes first** (the owner, 2026-11-30, A-23): one metric end to end, OEE for one machine, from the signals of a simulated controller to a forge-display screen, built from the parts that exist and connected, not rebuilt. Since 2026-12-02 (A-24) its steps run in this order: the figure and its measure before the screen, and the contract before any Go code.

| # | Step | Items |
|---|---|---|
| 1 | ~~**A simulated machine**~~ in the development stack and in CI, done 2026-11-30 | FB-372 |
| 2 | ~~**forge-ot's values reach the hub**~~ over the link, done 2026-11-30 | FB-373 |
| 3 | ~~**The hub stores what it receives and gives it back**~~, done 2026-11-30 | FB-374 |
| – | ~~**Each record whose time is not reliable says why**~~, done 2026-12-04 | FB-420 |
| – | ~~**One observation, stored once**~~, done 2026-12-04: a value read again at a start is recognised as the one already stored | FB-419 |
| – | ~~**A hub that does not stop unless it is planned: the design**~~, done 2026-12-07: signed, nothing built; a takeover within 10 seconds, and five contract states as all a design handles of a hub that stops | FB-450 |
| 7 | ~~**Context on arrival, reduced**~~, done 2026-12-07: each record names the machine, area and site its tag and module declare; the shift calendar is versioned site data | FB-375 |
| 8 | **OEE as a data product**, on the read route and the command line, with the measure of its inputs. Designed 2026-12-08 (`docs/decisions/the-first-figure.md`), in four parts and this order: the read of a value as of a time, the figure, a value its controller's clock cannot place, the stage that sets the machine's clock | FB-435 with FB-447, FB-376, FB-470, FB-472; FB-426 |
| – | ~~**The spec hash's byte form, written down and reproduced in Go**~~, done 2026-12-09: the form has a written definition (`forge-core/docs/fxts/sha256-c14n-v1.md`), one strict reader in Python and one in Go held to the same vectors, and a governed list of 19 refusal causes; every stored hash is unchanged (off the line on the owner's decision of 2026-12-08; the first part of step 8 waited for it) | FB-478; FB-258, FB-475 to FB-477 |
| – | **Signed approvals**: an approval is a record signed by the owner's hardware key, bound to what it approves and verified the same way in any language (the owner, 2026-12-09). ~~Part 1, the forms and the signature check~~, done 2026-12-10; part 2, the first signed manifest, waits for the owner's devices. Then a register of approved specs and a conformance driver for a module in any language, each its own gate 1 | FB-485, FB-486; FB-258, FB-267 |
| – | **The hub's API checked against its specs**: each API spec compared with the hub's app built in process, placed here by the owner on 2026-12-07 | FB-269 |
| – | **The agreement at Register, and admission at every door**; each module checked against its spec's data contract and requirements | ~~FB-263~~, ~~FB-256~~ (admission at every door, done 2026-12-10, closing FB-257, FB-259, FB-427, FB-429 and FB-430), ~~FB-123~~ (the hub's REST register and REST ingest retired, done 2026-12-13), ~~FB-164's first part~~ (the agreement at Register, done 2026-12-13), ~~FB-459~~ (a module that comes back is not refused for its own session, done 2026-12-14), ~~FB-460~~ (a refusal for a module's clock outlives the hub's process, done 2026-12-15), ~~FB-517~~ (a clock reading that is not a number is no measurement, done 2026-12-15), ~~FB-520~~ (a module's last clock reading grows old, done 2026-12-15), FB-428, FB-433, FB-271, FB-272 |
| 4 | **The Go module SDK's first part**: a Go module holds a hub session through the agreed Register; the conformance kit drives a module in another process or language; a module the hub refused at admission stays shown on the hub after a restart, built with the first module that runs as its own process | FB-017, FB-155, FB-495 |
| 5 | **The view service**, read-only | FB-180 |
| 6 | **forge-display: the server, the client and one screen**: the machine's state, counts and OEE with its measure, live | FB-181, FB-186, FB-433 |
| 9 | **One management view**: OEE by shift with its losses | FB-377 |

First after the line: one alarm pipeline in each hub, then the state framework's first items (FB-337, FB-340). Then what remains of the order the owner set on 2026-11-20 with the forge-display design (D-16): the role model in force, built as the security framework (D-21, FB-293); the rest of the Go module SDK; forge-display's runtime renderer with the hub's four screens and forge-ot's HMI screens; Python scripting for every Go module; the designer; and the management modules in Go, forge-mes first, then the integration builder. That sequence's first two steps, the FUTS schemas with the hub's own view spec and the spike, are done.

forge-display is still the first module to be completed (A-14): it builds the frontend of the entire platform, the hub UI included. Its first screen is the line's step 6, so the figure it shows, and the measure of that figure's inputs, exist before it does.

note:
- The order of 2026-11-20 replaced an older one that put the Go SDK and forge-mes before forge-display; the line of 2026-11-30 and its order of 2026-12-02 come before both. `docs/ROADMAP.md` §4 has the steps and their backlog items.

---

## The Language Policy

| Component | Language | Status |
|---|---|---|
| Hub (forge-hub) and foundation (forge-core) | Python ≥ 3.12, FastAPI, Typer, Pydantic v2, uv, ruff | in force |
| Modules | **Go**, generated from the module SDK, with **Python scripting** for customization (A-2, A-5) | decided; no module is in Go yet and the Go SDK template does not exist (FB-017) |
| Today's modules | Python adapters hosted in the hub, and forge-ot, a Python module hosted in the hub | in force, interim for the management modules |
| forge-mes today | the imported NestJS/Next.js application, the **interim MES bridge**, until the Go module replaces it | bridge in place; the Go design is signed (D-3) |
| User interfaces | none in modules: forge-display renders every screen (A-3). Its server is Go; its client is TypeScript with React, the one exception to "modules are Go" (A-21) | designed and signed (D-16); the contract, a runner and a reference renderer exist; forge-display does not |

note:
- The hub stays Python. The decision that modules are Go is about what is built from the SDK and deployed beside a hub.

---

## Today's Template · The Six-File Python Adapter

```mermaid
flowchart LR
  MF["manifest.json<br/>identity, capabilities, connection params"] --> A["adapter.py<br/>AdapterBase: collect, lifecycle, health"]
  CF["config.py<br/>typed configuration model"] --> A
  A --> CX["context.py<br/>source fields → RecordContext"]
  A --> RB["record_builder.py<br/>source rows → ContextualRecord"]
  A --> SP["&lt;module&gt;.facts.json and &lt;module&gt;.fmts.json<br/>its specs"]
  SP --> T["tests/<br/>spec, runner and adapter tests"]
```

- `forge module init` generates this layout (`forge-core/src/python/forge_core/sdk/module_builder`); `forge-core/docs/module-builder.md` is the from-first-principles guide.
- FMTS requirement M-11 checks the layout. The conformance kit finds the one `AdapterBase` subclass in `adapter.py` and drives it; a Python module off the template (forge-ot) supplies a small `conformance.py` hook beside its adapter.
- Read `forge-modules/forge-wms/src/python/forge_wms` as the reference: adapter, config, context, record builder, entity mappers.

note:
- Honest: the template is Python and backend-only (FB-017), duplicate SDK copies drift (FB-019), and the scaffold does not yet generate a module's FMTS spec (FB-140). The Go template is the real target.

---

## Go Today

| Piece | State |
|---|---|
| `forge-core/src/go/internal/models` | ✅ the core models mirrored, 2,083 lines with 1,673 of tests; every manufacturing entity has a `New*` constructor with the Python defaults and a `Validate()`, held equal to the Python models by one fixture both suites read (FB-016) |
| `forge-core/src/go/gen/forge` | ✅ generated bindings from the one proto set (Buf) |
| `forge-core/src/go/trust` | ✅ the trust root's certificate verifier and the anchor's form, the Go twin of `forge_core.trust`, held to the same vectors as the Python (D-23 step 1a, FB-317, FB-319) |
| `forge-core/src/go/internal/scaffold` | 🟡 one 112-line test; not a module template yet |
| `forged` daemon, `forgectl` | ⬜ placeholders |
| CI | `go build`, `gofmt -l`, `go vet`, `go test` in the `hub-go` job, which runs them only when a push touches `forge-core/src/go/` or the proto files |

What the Go SDK has to give every module, so that no module writes it itself: the session with the hub, the time exchange, store and forward with its buffer, the goodbye and last will, the health report with refusals by cause, and authorization. A Go module is written to the **transport contract spec** (F2), not to the Python code.

note:
- The Go layout is in `docs/decisions/forge-mes-go.md` §4 (signed, D-3). Its first consumer was to be forge-mes; by A-14 it is forge-display.

---

## forge-mes · The Interim Bridge

| Capability | State |
|---|---|
| NestJS backend + Next.js frontend as the bridge (`forge-modules/forge-mes/bridge`); it speaks the contract (push, pull, Collect, token, TLS) and exchanges time with the hub | ✅ |
| FACTS spec `forge-mes`, approved | ✅ |
| FMTS spec | 🟡 not approved: the kit cannot drive a TypeScript process (FB-155), and the owner accepted on 2026-12-02 that the bridge is refused at admission, once admission is built, until it is replaced or retired (FB-286). Nine requirements are waived: five for what it is (its own database, its own UI, its time sources, no roles file, not from the template; FB-145) and four that wait for the transport contract |
| Go rewrite from the module SDK | ⬜ FB-076: decided (A-2) and designed (D-3) |
| Its data into the hub's `mod_mes` | ⬜ FB-057 steps 2–5 |
| Frontend retired in favour of forge-display | ⬜ after forge-display exists |

- The bridge's frontend type check is clean and blocks in CI (FB-028). Its backend test step runs only the tests of the bridge's link to the hub, and blocks: the old application's own business tests are not run, because forge-mes is to be written in Go and that code does not carry over (FB-036).
- Do not build new product surface on the bridge's frontend. It is the MES user interface only until forge-display exists.
- The bridge has its own instruction file, `forge-modules/forge-mes/bridge/CLAUDE.md`.

note:
- Wording rule: "the interim MES bridge", never "TypeScript forge-mes".
- The bridge was imported in October 2026; a credential leak in that import is why the repository's history was purged and the hardening of F8 exists.

---

## forge-display · Modules Describe, forge-display Renders (A-3)

```mermaid
flowchart LR
  M["Any module, and the hub itself"] -- "its view spec (FVTS)<br/>and the schemas of its objects" --> S["forge-display server<br/>a Go module of its hub"]
  S -- "serves the client · one Connect stream per screen" --> C["One web client<br/>TypeScript · React shell"]
  C --> RUN["RUN MODE<br/>renders view documents"]
  C --> DES["DESIGN MODE · the forge designer<br/>the same renderer, plus selection,<br/>a property editor and a palette"]
  C --> ADM["The hub's own screens<br/>status · modules · governance · users and roles"]
  S -- "every request carries the user's identity;<br/>the core decides" --> H["The hub"]
```

Signed by the owner on 2026-11-20: `docs/decisions/forge-display.md` (D-16). The module itself is not built; its first stage is (the FUTS schemas, the hub's own view spec and its four screens laid out), and its first screen is the line's step 6.

- **A Go module plus one web client.** The server is a module like any other. The client is the one place in the platform that is neither Go nor Python: TypeScript, with React for the shell and the designer. One client does run mode, design mode and the hub's configuration and administration screens.
- **Schema-first.** Each module carries its view spec and versioned schemas of its own objects; forge-display generates forms, tables and detail pages from them and holds nothing specific to any module. The Go and TypeScript types are generated from the schemas, never written by hand.
- **A view spec declares points and objects.** A point is one live value (a temperature). An object is a collection with a schema (the modules of a hub, the lots of a warehouse), fetched on request or pushed as it changes. The object's schema is covered by the spec's approval: change the schema and the spec must be approved again.
- **The hub has its own view spec** (2026-11-21), approved by the owner: four screens (status and health, modules, governance, users and roles), seven objects, no points. It is read-only apart from running a spec's checks; approving and assigning roles stay on the command line until roles are enforced.
- **Those four screens are laid out** (2026-11-22) as FUTS view documents, Forge's first standard screens: one reflowing column each, a title, a line of guidance, and a table per object whose columns are fields of that object's schema. A binding names a point or an object; a table takes an object.
- **What an installation builds is data.** A screen is a view document (a tree of containers and widget instances with their properties, bindings, actions and event handlers) in a new framework, **FUTS**, which also holds the widget specs. Forge's standard screens are files in the repository; an installation's are in its hub's database, versioned, hashed and approved on that hub.
- **A screen adapts to its device through its containers.** Each container has a kind, mixed freely on one screen: `fixed` (exact positions, for a process graphic), `reflow` (rows and columns that wrap and stack, for forms and tables) and `switch` (one of several arrangements, chosen by the width of the display).
- **FUTS exists** (2026-11-20): the schema, a runner and the first twelve widget specs, all approved, with a reference view document as a test fixture of the framework. A view document may use only the points and actions of the surface it lays out, and only widgets whose spec the owner approved. `forge-core/docs/fxts/FUTS.md`.
- **The core decides.** A browser reaches only forge-display; forge-display reaches data only through its hub session and never decides a permission itself.
- **Any number of clients, and any of them may act.** Whoever has the role may write, from a control room, a laptop or a tablet; there is no station-in-control. The activity chain records who did what, and from which profile. This replaces the earlier rule that only the control-room profile writes.
- **Design mode is the forge designer** (D-13): the same renderer plus selection, a property editor and a palette. An installation builds its screens there with widgets that are each governed by a spec; a user builds only within what the specs allow, and Forge alone writes the widgets.
- **Bindings stay fast.** A value is bound directly or through a small expression (CEL) evaluated in the browser. Python handles event handlers and explicit transforms, in worker processes on the server, never on the path of a live value.

| Profile | Rate | What it is |
|---|---|---|
| `desktop_hmi` | 20 Hz | the control room, kiosk |
| `desktop_app` | 10 Hz | an installed application |
| `web` | 4 Hz | a browser |
| `mobile` | 1 Hz | the web client wrapped for a phone or tablet |

note:
- Two models: Ignition for scope (a gateway for configuration and administration, a designer, strong Python scripting) and Grafana for structure (a Go backend, a TypeScript and React client, types generated from schemas). Structure and ideas are taken from them, not code.
- Why React and not something that would outlast it: Forge alone writes the widgets, and what installations build is view documents in Forge's own schema, so a later change of framework rewrites the shell and a bounded set of widgets and nothing an installation built.
- Measured in a throwaway spike on 2026-11-20 and then made final by the owner: 500 widgets all changing 20 times a second held 60 frames a second over one Connect stream; CEL gave the same results in the browser and in Go. Two requirements came out of it. **forge-display is always served over TLS with HTTP/2**: over plain HTTP/1.1 a browser gives only six screens their values, and with six open a write can hang. **The client keeps only the newest value of each point per frame**, so a struggling device falls behind by a bounded amount, not without limit.
- Forge writes the live-value store and the designer's drawing area itself; the flow editor uses a library. Any further library is confirmed with the owner first.
- A module can only **tighten** the profile baseline, never loosen it. forge-display ships staleness marking, bad-quality handling, ISA-101 presentation, alarm annunciation and action feedback; it enforces nothing safety-critical itself.
- Today: the FVTS schema, a runner, the render-profile baseline, a reference renderer, golden messages and a CI gate. Since 2026-11-21 the profile baseline opens tag writes and every alarm operation on all four profiles, and a site policy can switch either off for a profile (FB-178).

---

## Integration Modules Are Built On Site (D-13)

Every third-party product is different, so Forge defines the general framework of an integration module and an installation's developer users build the module itself, in the designer: drag and drop, function blocks chained into flows as in Node-RED, and scripting.

```mermaid
flowchart LR
  U["A developer user<br/>in the designer"] --> F["A flow<br/>blocks · wiring · scripts · connection settings<br/>a governed, versioned, hashed spec"]
  F --> T["Test mode<br/>runs against samples or the real product;<br/>nothing reaches the hub's stores"]
  T --> K["The conformance kit passes"]
  K --> AP["An approver on that hub<br/>promotes that exact hash"]
  AP --> HOST["The integration host<br/>one Go program that runs the flow<br/>and is that module to the hub"]
  HOST -- "gRPC AdapterService" --> HUB["The hub"]
  HOST -. "the product's protocol" .- P["The third-party product"]
```

| Decided | What it means |
|---|---|
| A generic integration host first; generated Go later | nothing is compiled on site; a proven flow can later be exported as Go code that behaves identically |
| A flow is a governed spec | every saved change is a new version with a hash |
| Blocks | a Forge library of compiled blocks (sources, transforms, timing, sinks) plus script blocks; no code from outside Forge is loaded |
| Scripts | Python, sandboxed with time and memory limits, reaching only the Forge scripting API; the same sandbox as forge-ot's scripts |
| The module requirements | apply in full; the designer generates the module's FACTS and FMTS specs and the host supplies what every module needs |
| Approval | per hub: roles are scoped by hub and each hub is independent; one enterprise super admin holds every scope |
| Credentials | from forge-creds: entered once, referenced by name, handed over at Configure, never readable by a script |
| Lifecycle | test mode, promotion of an approved hash, rollback by promoting the previous one, all audited |

note:
- Signed on 2026-11-18; nothing of it is built (FB-154). It comes after forge-display and the management modules.
- `forge-integ-erp-netsuite` in this repository is hand-written and is the forerunner of what the designer will produce.

---

## F6 · Honest State

| Gap | Backlog / decision |
|---|---|
| forge-display: designed and signed (D-16), no code. Its framework for view documents and widgets exists (FUTS) and so does the hub's own view spec; the view service and the designer do not, and nothing renders a view document | FB-180, FB-181, FB-184 |
| The hub's four screens are laid out as view documents and approved; nothing draws them | FB-181 |
| What the hub serves for its objects: components and modules exist; governed files have no served route; users, roles and assignments have nothing until the role model is built | FB-075, FB-180 |
| A view document's expressions are not compiled or type-checked (the Go server does that), and no Go or TypeScript types are generated from the schemas yet | FB-181, FB-186 |
| Python scripting for Go modules: worker processes and an approved-package list per hub are decided, not built; today's engine runs inside the hub's process | FB-182, FB-183 |
| The Go module SDK template; any module in Go | FB-017, FB-076 (D-3) |
| The management modules are data contracts in Python adapters; their logic, storage and screens are not built | each module's FMTS spec says so |
| The designer, the flow format, the integration host | FB-154 (D-13) |
| The credential module, forge-creds, beyond the offline half of its first form; how it holds and hands over a third-party system's credentials | FB-293, FB-142 |
| The Python template is backend-only; duplicate SDK copies; the scaffold generates no FMTS spec | FB-017, FB-019, FB-140 |
| Old module names remain in some values other code depends on (a site id, the bridge's imported files) | FB-150 |
| The MPC Supervisor module (all of PC-L2) is a new build to the SDK; its language is open (O-2, with D-7) | FB-110 (D-11) |

**Next**: how a value becomes decision-quality.

---

<!-- SECTION F7, CONTEXT AND CURATION -->
<!-- .slide: id="f7--context-curation-and-decisions" -->

# F7 · Context, Curation and Decisions

**Nav**: [← F6](#f6--modules-the-sdk-and-forge-display) · [⇤ TOC](#table-of-contents) · [⇅ Landing fork](#landing-fork) · [F8 →](#f8--security-identity-and-federation)

From a raw value to a decision-quality figure and a recorded decision: the Context Engine, the manufacturing entities, the curation pipeline, data products with lineage, and the decision frame.

note:
- Source: `docs/VISION.md` P-2, P-3, P-9; `docs/PRINCIPLES.md` §4; `docs/WHERE-WE-ARE.md` §3.2–§3.3; `forge-hub/src/python/forge_hub/context`, `forge-hub/src/python/forge_hub/curation`, `forge-core/src/python/forge_core/models`.

---

## Context Is a First-Class Citizen

- A module's FACTS spec maps source fields to Forge context fields and declares enrichment rules; the hub fills what the source cannot: **area from location, lot from the active batch**. A shift is not filled in (the owner, 2026-12-07): it is worked out from a value's time, its margin and the site's versioned shift calendar when it is asked for or when a figure is computed, so a corrected calendar rewrites no record.
- Context is what makes two records joinable; **time** is what makes them comparable. A record is ordered by its source time, never by when it arrived, which is why a replay after an outage does not corrupt a data product (F2, F9).
- **A site's shift calendar is versioned site data** (FB-375, `forge_hub.context.calendar`). One JSON document per version: the site, a version number, the time zone, dated patterns (the shifts of a week in the site's local time, in force from a date) and dated exceptions (one date's shifts). A shift belongs to the local date it starts on. The hub reads every document of the directory `FORGE_SHIFT_CALENDAR_DIR` names at its start; a document with an unknown zone, two shifts that would run at the same time, or a version another document also claims is refused with its cause, on `/v1/info` (`shift_calendar`) and on health (`shift-calendar`), and the hub starts either way. `POST /v1/context/shifts/resolve` takes an instant with its zone, a margin in seconds, and optionally a site and a version, and answers with the shift (name, date, start, end), the calendar's version and its hash. An instant whose margin crosses a shift's edge is not given one shift: the answer names each shift the margin touches. A boundary in an hour the clocks skip counts as the moment they change, so no clock change puts an instant in two shifts. Three laws are checked over every calendar in a bound, in five time zones (`.claude/skills/verify-shift-calendar`). Nothing reads the calendar for a figure yet (step 8, FB-376), and its format has no governed schema (FB-467).
- The **Context Engine** is served by the hub under `/v1/context` (12 routes; state changes behind `context:write`; FB-001). Its equipment registry has a PostgreSQL store through the storage factory (migration 009, FB-005), but the running hub opens no factory, so equipment, batches and modes are in memory there and lost at a restart (FB-392).
- The **context field registry** (`forge-core/src/python/forge_core/registry`) is the vocabulary; `RecordContext` carries it slot for slot (FB-013).
- The **manufacturing entity catalog** (`forge-core/docs/manufacturing-entity-catalog.md`) and the ISA-95 / ISA-88 hierarchy in `forge_core.models.manufacturing` define what context *means*: `MaterialItem`, `Lot` (with `item_id`, FB-010), `ProductionOrder`, equipment and areas.
- Context is never silently dropped (invariant).

| Open | Backlog |
|---|---|
| Step and phase execution, electronic batch record entities | FB-011 |
| Typed ISA-88 hierarchy | FB-012 |
| Equipment registry kept in PostgreSQL by the running hub (the table exists, migration 009) | FB-392 |

note:
- "Solved when": no record is persisted without its required context fields, and the required set is declared per spoke and checked by the FACTS gate.

---

## Curation · From Raw Records to Data Products

```mermaid
flowchart LR
  RAW["Raw ContextualRecords"] --> N["Normalization<br/>units, time bucketing, value alignment"]
  N --> PL["Per-product pipeline<br/>built from the product's CurationSpec, run on ingest"]
  PL --> DP["Data product<br/>versioned · quality objectives"]
  PL --> L["Lineage<br/>raw → transformation → product<br/>(Neo4j by design; in memory today)"]
  DP --> Q["Quality monitoring<br/>FQTS objectives"]
  DP --> SV["Serving<br/>/curation API, decision support, training sets"]
```

- One curation engine builds each data product's pipeline from its `CurationSpec` (migration 010) and runs it on ingest for the published products the adapter feeds; curated records go to the same store as the raw ones (FB-009), which in the running hub is the time-series database since FB-374. The curation route takes records only of modules admitted in this process, and holds each to the release of each module it names (FB-428): one value outside it refuses the whole request, by its cause, and nothing is curated. The product definitions and the lineage are still in memory in the running hub (FB-392).
- `forge_hub.curation`: `pipeline.py` (multi-stage normalization and enrichment), `normalization.py` (field normalization, unit conversion), `aggregation.py` (time windows), `quality.py` (scoring and validation), `lineage.py` (provenance).
- The curation service is mounted at `/curation`; data products are designed to live in `forge_canonical.data_products` (migration 003), and are in memory in the running hub until FB-392.

note:
- The governance frameworks that make this declarative (FQTS quality, FNTS normalization, FLTS lineage) are planned; the engine runs on the product's spec today.
- When FQTS is built it starts from rules of four kinds already sketched for three data products: completeness, freshness, range and consistency (`forge-core/docs/fxts/FQTS.md`).

---

## Data Products

| Property | Meaning |
|---|---|
| Versioned | a product's definition changes by version; consumers pin one |
| Quality objectives | what "good" means for this product, visible beside every figure derived from it |
| Lineage | the chain from raw record through each transformation to the product, recorded and queryable |
| Curation spec | the pipeline the engine builds and runs for the product |
| Owner, status | who answers for it; draft, published, deprecated |

- "Solved when": every figure on a surface can be traced to its sources and transformations, and its quality objective is visible beside it (P-3).
- The same curated products are the training and evaluation sets for site-specific models, so expertise is captured where it is exercised.

note:
- `DataProduct` is a Pydantic model in `forge_core.models.data_product`; migration 003 mirrors it and the test suite holds the key fields.

---

## Decisions Are Records

The research basis (`docs/PRINCIPLES.md` §4): decision quality degrades from incomplete information and from undisciplined judgment. Collection, governance, storage, curation and serving address the first; the decision-support layer addresses the second.

| Requirement | Why |
|---|---|
| Preserve and surface **base rates** beside alerts | base-rate neglect |
| Normalise and segment **before** comparing; declare the basis or say "unnormalised" | Simpson's paradox |
| Link multi-departmental context; show several departmental views of the same data | spurious correlation, framing |
| Require **disconfirming evidence** before action hardens; distinguish confidence from evidence | structured challenge, procedural not optional |

For significant decisions the 13-point minimum frame is recorded: scope, current hypothesis, supporting evidence, **challenging evidence (required)**, alternative hypotheses, key assumptions with confidence, missing information, risk if wrong, opportunity if right, existing controls, **evidence of effectiveness (required)**, reassessment trigger, a named owner.

- `forge_core.models.decision` holds the decision with the products and lineage it relied on; outcomes are observed against it (`forge_hub.observer`).
- Every assumption is a tracked entity (active / validated / invalidated / superseded); new data that contradicts an active assumption alerts its owner.

note:
- "Solved when": a decision can be replayed: what was known, what was decided, what happened (P-9).

---

## F7 · Honest State

| Gap | Backlog / decision |
|---|---|
| FQTS, FNTS, FLTS as gates | planned (M5) |
| The measure of a figure's inputs, carried from the first figure (A-24 point 1); clock agreement as a dimension of it | FB-376, FB-426, FB-091 |
| Step/phase execution, electronic batch records; typed ISA-88 hierarchy | FB-011, FB-012 |
| Decision-support module with the 13-point frame as a workflow | the models exist; the module does not |
| Routing registry convergence (which store a schema lives in) | FB-097 (D-10) |
| The hub's product registry, lineage, schemas and equipment are in memory | FB-392 |

**Next**: who may do what, and how sites keep working offline.

---

<!-- SECTION F8, SECURITY -->
<!-- .slide: id="f8--security-identity-and-federation" -->

# F8 · Security, Identity and Federation

**Nav**: [← F7](#f7--context-curation-and-decisions) · [⇤ TOC](#table-of-contents) · [⇅ Landing fork](#landing-fork) · [F9 →](#f9--one-clock)

The gateway as it is, the role model as it is designed, the security framework that builds it, roles per hub, the hub of hubs, credentials and the credential module, the security of the transport, and the repository's own security posture.

note:
- Source: `docs/VISION.md` P-10, P-11, §3.6; `docs/decisions/roles.md`; `docs/decisions/security-framework.md` (D-21) and its chapters D-20, D-22, D-23, D-24; `docs/WHERE-WE-ARE.md` §3.10; `docs/ROADMAP.md` §1 (A-9).

---

## The Gateway Today

| Capability | State |
|---|---|
| Auth, RBAC and rate-limiting middleware (`forge_hub.gateway`) | 🟡 exists; **auth off by default** |
| Scopes on state-changing routes: `adapters:write`, `context:write`, `schemas:write` | ✅ |
| Reads are open | 🟡 FB-007 |
| Scoped roles enforced on every route and RPC | ⬜ FB-075 (two role enums today: gateway `Role`, OT `WriteRole`) |
| OT control POST endpoints behind `adapters:write` | ✅ FB-082 |

- "Solved when": the gateway enforces scoped roles on every route and RPC, modules hold only Forge-issued credentials, and a visibility rule such as "ERP hidden from distillery operators" is a configuration, not code (P-11).

note:
- Do not mistake the development default for the design: auth is off so the stack runs on a laptop; the role model below is what the gateway will enforce.

---

## The Role Model · R-1 … R-19 (D-1 signed 2026-11-03)

Designed in dialogue in `docs/decisions/roles.md`; enterprise-class:

- **Identity is established by the installation's chosen method** (OIDC, local accounts and service identities first; then LDAP/AD; then SAML, R-10), but **Forge decides what an identity may do** (R-2).
- Roles are **scoped** (R-7), shipped **per module as data** (R-12), chosen in shape by the installing administrator (R-3, R-4), and **constrain reads as well as actions** (R-11).
- Roles are assigned at the **managing hub** and inherited downward (R-16); tokens verify **offline** against the issuing hub's public key with a one-hour default lifetime (R-8, R-15).
- **Separation of duties** (two-step review, interlock bypass with reason, approvals) is evaluated by the hub (R-6).
- Resolved 2026-11-03: Q21, a derived copy of assignments at the site hub, refreshed from the managing hub and never edited locally (R-18); Q22, the four-role ladder as an optional preset, off by default (R-19). FB-075, FB-078 and the multi-party approval step above FB-074 can start.

**How it is built.** The role model is built as the security framework (D-21, signed 2026-11-24), in the order of its §11, one pull request per step (FB-293): (1) the trust anchor, the certificate authority and identities with enrolment, designed in D-23; (2) the decision point, machine identity and distribution; (3) sessions and sign-in; (4) the audit trail; (5) approvals and signed releases; (6) local acts and leases; (7) federation. The offline half of step 1 is built (`forge_core.trust` and its Go twin, PR 192). The rest of the security framework comes after the line (A-23).

**Stated by the owner on 2026-11-18, to be carried into the role model's build (FB-075):**

- **Each hub is independent in its role permissions.** The approver on one hub may or may not be the approver on a second area hub at the same site. Roles are scoped by hub.
- **One super admin** has full access to all hubs in an enterprise.
- **Who may change a specification's schema**: a hub admin, a dev, or the super admin. A user who builds in the designer builds within the specs and cannot change them; a change beyond them is requested and reviewed through the Forge support pipeline.
- **Approval at an installation** is a scope held on a hub: that is who approves a module built on site, and who can grant a time-keeping waiver.

note:
- The record's format is the one every design record follows: status line for the owner's signature, participants, tagged statements, numbered proposals and questions.

---

## Hub of Hubs (P-10, R-9)

```mermaid
flowchart TD
  E["Enterprise hub<br/>assigns roles · enterprise spokes (ERP …)"]
  S1["Site hub A"]
  S2["Site hub B"]
  A1["Area hub"]
  SP["Spokes, modules, subjects"]
  E -- "roles inherited downward" --> S1
  E -- "roles inherited downward" --> S2
  S1 -- "audit always flows upward" --> E
  S2 -- "on demand, or opt-in replication" --> E
  S1 --> A1 --> SP
```

- Every hub **owns what is attached to it directly** (spokes, child hubs, subjects) and collects, governs, stores, curates and serves that data (R-13, R-14).
- Nothing communicates *through* a hub; a transfer *occurs at* it.
- Audit records always flow upward; other data is requested on demand unless a site opts into replication (R-17).
- A site keeps working when the WAN does not: full operation for the token lifetime, audit complete on reconnection.
- The time-authority chain follows the hub hierarchy (one clock, F9).
- **A hub is a module to its parent**, on the same transport contract, with hub-only calls added (D-15). Hub-to-hub links carry reporting and history, tolerate a short loss because store and forward holds the data, and are lower priority than hub-to-module links: the modules of a hub control actual processes, and nothing between hubs may be needed for them to keep doing so.
- State: no code; milestone M6.

note:
- "Solved when": a site hub runs for the full token lifetime with the enterprise unreachable, and the enterprise's audit view is complete when the link returns.

---

## Credentials and Secrets

- The hub owns the databases and issues credentials (`forge db access`, F3): a module never carries a database password it created itself; the password is printed once and never stored.
- Hub ↔ module traffic is TLS or mTLS in both directions with a per-module callback token. Both are optional today. The hub's switch for client certificates is read by the one boolean rule: an unclear word, or requiring client certificates with no CA to check them against, stops the hub at start with its cause, where an unclear word once turned client certificates off without a word (FB-296). The signed transport contract makes mutual TLS **required in production**, with a development mode that is deliberate and visible on status, a short-lived token renewed on the open stream, and revocation that takes effect at once (D-15, not built); the security framework gives every hub and module instance its own certificate from the deployment's certificate authority (D-21 SF-14).
- **forge-creds**, a central credential module, is the owner's direction for everything a module needs a secret for, third-party systems included: entered once, held behind an existing secret store, referenced by name, handed to a module at Configure and never readable by a script. Its first form is designed: the deployment's private certificate authority (D-21 SF-14; D-23, forge-core's first manager function), whose offline half is built (`forge_core.trust`). How it holds a third-party system's credentials and hands them over is not yet designed (FB-142, within FB-293). Mutual TLS in production depends on it.
- The interim MES bridge still reads a cloud vault directly when one is configured; that is interim.
- Configuration comes from `.env` files and environment variables; no credential, IP or key is hard-coded.
- gitleaks runs on every pushed commit in CI (`secrets-scan`) and before every push locally; nothing is imported into the repository without a history scan and a purge plan.

note:
- The compose stack's `changeme` defaults are development placeholders for the infrastructure containers, overridden by the environment; they are not Forge-issued credentials.

---

## The Repository Security Posture (A-9)

| Measure | State |
|---|---|
| Repository public again since 2026-10-17 (owner's decision) | ✅ |
| Secret scanning, push protection, CodeQL default setup, Dependabot (Python on the `uv` ecosystem), private vulnerability reporting, fork-PR approval | ✅ |
| gitleaks in CI on the pushed commits | ✅ |
| The 2026-10-15 import leak: credentials rotated, history purged, the purged refs with GitHub Support until GC | 🟡 ticket open |
| Non-provider patterns and validity checks (owner toggles the API refuses) | FB-044 |

- Lesson that binds: every import is scanned before it lands, and secrets never enter a commit; the PR workflow and the backlog rule exist in part because of this incident.

note:
- `docs/WHERE-WE-ARE.md` §3.10 carries the current state of the alerts and the support ticket.

---

## F8 · Honest State

| Gap | Backlog / decision |
|---|---|
| Scoped roles enforced in the gateway; reads open | FB-075, FB-007 (D-1) |
| Identity methods | R-10, not started |
| Hub of hubs, offline tokens | M6, no code |
| Roles per hub, the super admin, the hub admin and dev roles | FB-075, with the owner's statements of 2026-11-18 |
| forge-creds beyond its first form; mutual TLS required in production | FB-293 (with FB-142), FB-164 |
| The security framework after its first step: the decision point, sessions, audit, signed approvals, local acts, federation | FB-293 (D-21 §11) |
| No module ships a roles file, and the roles file has no specification of its own | FB-141 |
| Security test specification (FSTS) | planned |

**Next**: one clock, across everything the earlier sections touched.

---

<!-- SECTION F9, ONE CLOCK -->
<!-- .slide: id="f9--one-clock" -->

# F9 · One Clock: Time Across the Platform

**Nav**: [← F8](#f8--security-identity-and-federation) · [⇤ TOC](#table-of-contents) · [⇅ Landing fork](#landing-fork) · [F10 →](#f10--contributing)

Why every clock in the system has to agree, and how Forge makes it so: stamps, measurement, correction, declaration and refusal, from the top hub down to a PLC. Earlier sections each showed a piece (the record in F2, the FACTS section in F4, the plant-floor probe in F5, the hub hierarchy in F8); this one puts them together.

note:
- Source: `docs/decisions/one-clock-ot-source-time.md` (D-9, signed 2026-11-03); `docs/PRINCIPLES.md` §2; `forge-hub/docs/clock-discipline.md`; `docs/WHERE-WE-ARE.md` §3.1 and §3.5; the code is `forge-core/src/python/forge_core/clock.py`.

---

## Why Time Has to Agree

Forge joins records from systems that were never built to agree with each other: a PLC, an OPC UA server, an MES, a warehouse system, a lab system. The timestamp is the one field every join uses.

| The question | What clock skew does to the answer |
|---|---|
| Which came first: the alarm, the operator's action, or the valve moving? | Two clocks two seconds apart reverse cause and effect in the sequence of events |
| What was the temperature when this lot was transferred? | The MES event and the tag value fall into different windows; the join returns the wrong reading, or none |
| Is this data product fresh? | Age is "now minus source time" across two clocks: a source running behind looks stale, one running ahead looks fresh for ever |
| Did the controller act inside its cycle? | A model-predictive controller reads, computes and writes on a cycle and proves it is alive with a heartbeat (F5); neither can be judged across clocks that disagree |
| What happened, for the audit? | A trail whose order depends on which machine stamped each line is not evidence |

- The owner's principle (2026-10-18): **records from different sources only reconcile if their timestamps come from the same master time.** Warnings are not a substitute for correction.
- Skew fails silently: nothing errors, the numbers are just wrong. So the rule has a second half: a clock that is not on master time is **never silent** (owner, 2026-11-03).

note:
- "Solved when": every record at rest can be ordered against every other one, and any clock that cannot be trusted has said so and stopped delivering.
- `docs/PRINCIPLES.md` §2 states the invariant; D-9 chooses the standards that implement it.

---

## A Time Authority at Every Level

```mermaid
flowchart TD
  R["External reference<br/>GNSS, or an NTP stratum the installation trusts"] --> E["Top hub<br/>the master clock for everything below it"]
  E --> S["Site and area hubs<br/>each governs the clocks of what is attached to it"]
  S --> M["Modules and spokes<br/>their hosts take time from the hub's chain"]
  M --> D["Sources<br/>PLCs, OPC UA servers, IT systems: clocks read, stamps corrected"]
```

- The highest hub provides time for every hub and spoke below it; each hub governs the modules and spokes attached directly to it; each spoke governs or measures the clocks of the systems behind it.
- **The installation distributes time; Forge does not set clocks.** NTP strata mirror the hub hierarchy, and PTP runs on the plant network where the devices support it (D-9, P-1). The requirement and a new-site checklist are `forge-hub/docs/clock-discipline.md`.
- Forge does four things with the time it is given: it **stamps** (its own receipt), **measures** (every clock it can reach), **corrects** (a source stamp, once, where it enters) and **refuses** (a clock it cannot trust).

| Class | Links | Tolerance |
|---|---|---|
| `T1` | PLC event and alarm stamps, sequence of events; devices that report PTP synchronisation | 1 ms |
| `T0` | polled process values from NTP-synced devices and servers | 10 ms |
| `it-lan` | MES, WMS, ERP and other spoke hosts on the site LAN; the OT module's host | 10 ms |
| `it-wan` | hub to hub, remote spokes | 100 ms |
| `edge-mqtt` | Sparkplug edge nodes, measured one way | 500 ms |

note:
- The classes and values are D-9's P-8, approved by the owner as proposed (Q-1); in code they are `TOLERANCE_CLASS_SECONDS` in `forge_core.clock`. The class is data on each link's declaration: a new class is a row, not a code change.
- `T2` to `T5` exist for devices that report PTP synchronisation; a round-trip probe cannot resolve them (FB-116).

---

## What a Record Carries

Every `ContextualRecord` has a `RecordTimestamp` (F2). These are its fields:

| Field | What it is | Who sets it |
|---|---|---|
| `source_time` | when the value occurred at the source, corrected to master time where the clock is measured | the spoke's record builder |
| `source_time_as_sent` | the stamp exactly as the source sent it | the builder, when it corrects |
| `source_offset_seconds` | the offset that was applied | the builder |
| `source_uncertainty_seconds` | the error bound: half the probe's round trip plus the sampling bound of the tag | the builder |
| `source_clock` | which clock stamped it: `device:<name>`, `server:<name>`, `edge:<name>` or `forge` | the builder, from the declaration |
| `time_quality` | synchronised, clock failure, leap seconds known, accuracy class (IEC 61850 `TimeQuality`), and, exactly when the time is not synchronised, why (`doubt`, a code of the governed list `time-doubts`, FB-420) | the builder |
| `server_time` | when the source's server processed it | the source |
| `spoke_time` | the spoke's own clock when it sent the record | the spoke |
| `ingestion_time` | when the hub received it, by the hub's clock | the hub |

- **UTC, with its zone, everywhere.** A naive datetime or an offset-less string is rejected at the model (`OneClockModel`); ruff's `DTZ` rules block one in code.
- **The hub stamps receipt** with one reading of its own clock per batch (`stamp_receipt`); a spoke's claim about arrival is never used.
- **No source time is ever invented.** A value that arrives without one is refused, unless its connection declares `source_timestamp_origin: forge`: then Forge's read time stands in, the record says so (`source_clock: forge`) and the poll interval is its uncertainty.
- **Correction happens once, where the stamp enters** (the spoke's builder, P-10). The hub never corrects a second time.

note:
- At rest the running hub's record store keeps every field (FB-374, migration 013) and the reason a time is not reliable (`time_doubt`, migration 014). Honest: the older Timescale writer behind the storage factory and the shadow writer still keeps only `source_time` (FB-108, FB-392). A hub built on the storage factory, or handed a pipeline of its own, keeps its clock judgements in memory; the shipped hub uses neither (FB-392). `spoke_time` was the hub-local `sent_time` until the time exchange landed (FB-092).

---

## Measuring a Clock

```mermaid
sequenceDiagram
  participant F as Forge
  participant C as The clock being read
  F->>C: request, sent at T1 by Forge's clock
  C-->>F: answer, carrying T3 from its own clock
  Note over F: received at T4 by Forge's clock
  Note over F: offset = T3 - midpoint of T1 and T4
  Note over F: uncertainty = half of T4 - T1
```

- The measurement is NTP's: taking the offset at the midpoint of the round trip cancels the transit delay, and half the round trip bounds the error from an asymmetric path. In code it is `ClockSample`.
- **On the plant floor** every OPC UA connection reads `ServerStatus.CurrentTime` on a cadence (a connection's default is 1 s, the owner's O-8, and never less; changed per connection while it runs: `POST /control/connections/{name}/clock-probe-interval`; the manifest and the approved spec still say 30 s, FB-434) and also reads the timestamp in every response header. Both feed one series, named for the clock that was read (`server:PLC01`, or `device:PLC01` for a PLC-embedded server).
- **Between hub and spoke** the same four timestamps travel in the contract (FB-092): the spoke sends T1 with Register, Health and Ingest, the hub answers with T2 and T3, the spoke takes T4, computes the offset and the round trip (`TimeExchange`) and reports them with its next Health. The hub then keeps that spoke's clock two-way and holds it to its declared class.
- A spoke that does not report is measured one way from its records (`spoke_time` against receipt), which includes the delay in transit. The source's server and the source are measured from the records as well: `server_time` against receipt, `source_time` against `server_time`.
- `ClockOffsetTracker` keeps a rolling window per adapter, link and clock, filters the estimate the correction uses with NTP's one-eighth weight, and puts every sample on `forge.clock.offset`. The statistics are on `AdapterHealth.clock`, `GET /v1/ingest/stats` and the OT connection status.

note:
- The probe is also the liveness check (FB-070): a dead session cannot answer it. A probe that fails restarts the connection; a probe that answers without a clock value counts toward `CLOCK_UNREADABLE`.

---

## Declaring It · FACTS `time_governance`

Every spoke states how it is time-governed, in its FACTS spec and on the manifest it registers with:

```json
"time_governance": {
  "time_source": "hub-ntp",
  "sync_protocol": "ntp",
  "clock_read_method": "opcua-current-time",
  "clock_probe_interval_seconds": 30,
  "source_timestamp_origin": "server",
  "tolerance_class": "T0",
  "fail_closed": true,
  "connections": [
    { "name": "PLC02", "source_timestamp_origin": "device", "tolerance_class": "T1" }
  ]
}
```

- The section is **required**, and `facts:time-governed` is a blocking check: it refuses a spec without the section, `sync_protocol: none`, a spec that does not fail closed, a cadence under 1 s, and a clock-read method the protocol cannot perform.
- All nine specs carry it, approved by the owner: the eight business modules declare `hub-ntp`, `ntp`, origin `server` and class `it-lan`; forge-ot declares class `T0` and reads its servers with `opcua-current-time`.
- The declaration is what the runtime obeys: the origin decides what happens to a value without a stamp, the class is the tolerance the link is held to, and a connection parameter that contradicts it is refused when the adapter is configured (`time_governance_conflict`).

note:
- `AdapterManifest.time_governance` is proto field 13; the Python, Go and interim-bridge models all carry it (FB-090).

---

## The Time Contract · Every Counterpart (D-12)

FACTS `time_governance` covers a module's own clock and the devices it pulls from. The module requirements go further: a module declares a **time contract** for every counterpart it exchanges data with, in its FMTS spec (requirement M-3).

| Counterpart | What the module declares | Who checks the clock |
|---|---|---|
| Its hub | the four-timestamp exchange, fail closed; the tolerance class is the one in its FACTS spec | the hub, on every Register, Health and Ingest |
| A plant-floor device or server | how its clock is read, the cadence, which clock stamps the values, the class | the module (forge-ot does, for OPC UA) |
| A database the hub owns | that every time the module writes there comes from its own governed clock or the hub's, never from the database's `now()` | the hub checks its own databases' clocks (FB-138, not built) |
| A third-party database or system | how its clock is read, the class, the cadence, and that the offset is reported on the record | the integration module (FB-139, not built) |
| A clock that cannot be read | exactly that: then the module's own read time is the stamp and the polling interval is recorded as the uncertainty on every record | nobody; the uncertainty travels with the data |

- An unreadable clock is a declaration, not an escape: a module that neither reads a clock nor declares it unreadable is refused.
- The owner on why this reaches so far: when a module replays buffered records after an outage, fresh data arrives before older data, and only the source time puts them back in order. "This is why the time sync and time reporting is so important in forge."
- A time-keeping requirement can be waived only with admin privileges, and the waiver is named on every run of the module's spec.

note:
- `docs/decisions/forge-module-requirements.md` §5 and the answers Q-5 and Q-6; `forge-core/docs/fxts/FMTS.md` "The time contract".
- Two modules carry such a waiver today: forge-scanner (no clock reader exists for handheld devices) and the interim MES bridge (its database stamps rows with its own clock).

---

## Failing Closed

```mermaid
flowchart LR
  R["UNREAD<br/>nothing subscribed,<br/>read or written"] -- "a reading" --> S["STEADY<br/>corrected, reliable"]
  S -- "the clock moved between<br/>two readings, or the margin<br/>is wider than the class" --> W["WIDE<br/>a fault, shown at once;<br/>nothing stops"]
  W -- "two readings agree<br/>within the class" --> S
  S -- "3 readings in a row<br/>with no time" --> U["UNREADABLE<br/>nothing delivered<br/>or written"]
  W -- "3 readings in a row<br/>with no time" --> U
  U -- "3 readings<br/>with a time" --> S
```

Every PLC connection's clock is read once a second by default (the owner's answer O-8; an operator setting per connection, never under 1 s) and judged by a `ClockJudge` of its own (`forge_core.clock_judgement`; the signed record `docs/decisions/ordering-events-across-clocks.md`, the owner's amendment of 2026-12-01). The purpose of a time contract, in the owner's words: events from every system can be reliably sequenced. So a controller whose clock differs from Forge's is not cut off. Its offset is noted and taken off every value, and Forge says what each time is worth.

- **The first readings.** Before anything is subscribed, the connection reads `ServerStatus.CurrentTime` twelve times back to back, then a little apart until the server's time has changed twice, for no more than 3 s (FB-412). Each reading carries how stale the server's time can be, from what the readings show: a time new at every back-to-back reading is no staler than their spacing; one refreshed only so often (once a second on some servers, FB-401) is bounded by the period seen, or by the time since it last changed. The response header's stamp is used instead only when it is finer and agrees with `CurrentTime`: a header stamped by another clock is not taken. Only the probe's own exchange is a reading; a Publish the server held is not (FB-406). Three probes in a row with no time end the burst at once, and a session that drops meanwhile is not counted against the clock.
- **A value waits for the next reading.** A value a controller's clock stamped waits in the adapter until a reading whose request left after the value arrived (the server may read its clock anywhere in an exchange, so one in flight when the value arrived does not count), then is judged between the readings either side of it: its time in Forge's (the stamp less the offset), its margin, and whether it is reliable for sequence. Readings that agree give an honest margin. Readings that disagree mean the clock was set or misread between them; the value is kept with a margin wide enough to hold the truth either way, and marked not reliable.
- **The record says what its time is worth.** It carries the stamp as sent, the offset taken off, the margin plus the tag's sampling bound, and `time_quality.synchronized` only when the time is reliable for sequence. A value whose two stamps show another clock than the one read (a gateway relaying a device's stamps) is not reliable, whatever its connection declares (FB-414). The i3X value routes say the same of a live value, with the same margin (FB-413). A value marked not reliable says why: `time_quality.doubt` is one code of the governed list `time-doubts` (F4), taken from why the adapter marked it (why it was let go early, else the reason the judge gave), and two tests hold that no mark is left without a reason: one tries every combination of the two, the other plays the adapter and the judge through every sequence of five steps in which values arrive while the clock is read, missed, set forward and set back. forge-ot counts the values it sends so marked by that code (`ot_module.not_reliable` on `GET /v1/info`), and the hub's store counts the records it has stored so marked, by module, clock and reason (`record_store.not_reliable`), beside the statement that the alert and the issue are not built: they wait for the alarm pipeline, built first after the line (FB-420, deferred by the owner on 2026-12-02). On the real wire, a start of forge-ot stores the simulated machine's six standing values as `before-readings`, and setting the machine's clock while it runs stores the values around the step as `moved`.
- **A start reads every signal once, as it stands.** The module's registry begins empty, so the first delivery of every tag counts as a change and becomes a record, with the controller's original stamp. The hub holds it already when it is what the signal said last, so a planned stop and start leaves one record of each thing the machine said (FB-419). Inside one process a value that comes again unchanged is not reported, a value that is not a number included.
- **A hub that stops reaches a design only as five states** (A-25, `docs/decisions/a-hub-that-does-not-stop.md`, HS-5): a module's session ends and a new one begins; a record is sent again; a command that did not arrive is dead and reported; the link or a store cannot be reached for a while and what was built waits; a module that stops says goodbye, or its last will is acted on. A design handles those five, which it owes the transport contract anyway, and nothing else about a hub that stops: a hub gone for longer than 10 seconds, what a module did not read because Forge was not running, and a replica's memory surviving get one line that says what happens today. Measured on the real link: forge-ot on its own thread and loop keeps reading while one hub is replaced by another over the same store; nothing is lost, nothing is stored twice, and it registers again by itself. Not built: the pair, and forge-ot as its own process (FB-310, FB-204).
- **Nothing is lost for its clock's sake** (O-6). A full waiting room (10,000 values a connection), a clock that becomes unreadable, a collect before the next reading, or the module stopping lets a value go judged by what is known, marked not reliable and counted (`released_early`). A value that came with no stamp is refused at once and counted (FB-088).

The four conditions:

- `UNREAD`: the clock has never been read. Nothing is subscribed, read or written (law L-3).
- `STEADY`: the clock is corrected exactly, whatever its offset. A controller five minutes off is read, corrected and trusted.
- `WIDE`: a fault, said at once: the adapter DEGRADED with the cause, the connection's status, the API. The HIGH alarm `CLOCK_WIDE <name>`, one per controller, is raised only where the host runs an alarm engine. The running hub hands forge-ot none, so the alarm waits for the alarm pipeline (the ordering record's L-4, as amended on 2026-12-02; FB-432). Nothing stops (O-6). Values are kept and marked; writes go through and their audit record carries the clock's condition and cause as they stood when the write was sent (O-7); interlocks guard as usual.
- `UNREADABLE`: three readings in a row brought no time (a probe that timed out counts, FB-411). A refusal on the adapter's health (`refusals.clock_unreadable`), and the same HIGH alarm once an engine runs. The provider is stopped; reads, writes and `collect` through the connection are refused; an operator restart is answered 409 with the cause. The clock is read over a session of its own, at least every 5 s, and three readings with a time bring the connection back. An interlock whose check tag sits on such a controller cannot guard, so it refuses each write it guards, whichever controller the write goes to (FB-408).

The hub holds every spoke to a rule of its own (`SpokeClockGates`), which FB-389 leaves as it is (law L-5). It cannot open a call to a spoke, so the spoke's own requests are the probes: each Register, Health and Ingest carries the spoke's last two-way measurement, or none. A reported measurement is read once, where the request enters (`SpokeTime.reported`, FB-517): it is the offset and the round trip together, both finite numbers no larger than two times can differ by, or the request carries none, by the same rule at all three doors. A number that is not finite (the proto's double can carry one), or one too large to be a difference between two clocks' readings, is never judged, so it can neither count as a good probe nor reach the offset series, and the cause of a refusal that follows names it. A reading grows old (FB-520): a request that repeats a measurement the hub has already judged is not a new probe while that reading is current, which is for three of the probe intervals the module's FACTS spec declares (`clock_probe_interval_seconds`, 30 s, so 90 s), by the hub's clock from when the hub first judged it. A module measures at its heartbeat and sends several streams in between, each repeating a reading a few seconds old. One that repeats a reading for longer has stopped measuring: each further request carries no measurement, and three in a row refuse it as `CLOCK_UNREADABLE`, with the reading's age in the cause. Not covered yet: the gate does not check a report against what the hub sees itself, so a reading sent again with a new measurement time never grows old (FB-521). One definition holds all of it (the owner, 2026-12-15): the hub takes a module's records only while it holds a recent, good reading of that module's clock. A probe is good when it brings a new reading inside the class. Three probes in a row that are not good, of any mix (outside the class, with no measurement, an old reading repeated), refuse the module, in the state of the last one's kind; a clock that alternates between the two kinds is refused like one that stays in either. A stream is judged at each batch taken on the module's own stream, by the newest reading the hub holds, so one held open is refused once that reading has grown old; a batch brings no reading of its own, and the hub's own periodic and shutdown flush judge nothing. A stream cannot bring a new reading part-way, so it lives about ninety seconds on one unless another call of the module brings a newer one. The module's link does its part: after any call that failed, refused or unanswered, it asks Health and is answered before it sends a batch again, so the batch carries a reading the hub has just answered and a hub that is slow to answer is never shown as the module's clock fault. Once refused, the hub refuses the spoke's Register (`accepted=false`) and its Ingest (`FAILED_PRECONDITION`), each with the cause in the message and in the `x-forge-refusal-cause` trailer. Health is still answered, so the spoke goes on measuring, and three good probes readmit it. At most one probe a second is counted.

The judgement outlives the hub's process (FB-460; A-25 HS-6). Each change of a gate's state takes effect at once and is written in the background to `forge_ts.clock_judgements` in the record store's database, one row per module (`ClockJudgement`: the state, its cause, the tolerance class, since when), over the record store's own connections and time limits. No Register, Health or probe waits on the store: the link does not depend on the database. One keeping task writes everything pending in one statement per round, each gate's judgement as it stands when the statement is sent. A change that is not written yet is shown as not kept and is written at the module's next probe and when the store answers again; a crash in the few milliseconds between a change and its write loses it, as a crash between two probes loses a count. The hub reads the table at its start, before the link serves: a module with a kept refusal is refused at its first Register, with the same cause and since, until three good probes counted by the new process (the counters themselves are not kept). Nothing is written before the read, so a new process cannot overwrite a refusal it has not seen.

A hub that cannot read the table at its start (the database is down, or is not at migration 015) serves the link all the same: Register is decided, the time exchange runs, sessions open and write-backs work. It takes no record of any module until the read succeeds, by any path: the module's own stream, a pull, a subscription or the curation route. A batch waits for the read alone, one bounded read shared by every caller, and is refused `STORAGE_UNAVAILABLE` with a message that names the read when it fails; its module keeps it, and a one-time pull asks the module for nothing. The read is tried again before each batch and when the store answers. A kept refusal found then is applied to a gate made meanwhile, and the stricter of the two wins. Where it shows: `clock_judgements` on `GET /v1/info` (whether the judgements are read, what is not kept, and every module refused for its clock, also one that has not called this process yet), the health component `clock-judgements`, `restored`, `kept` and `judgements_read` on each module's `clock_gate`, `GET /v1/adapters/{id}/health` and `forge adapter status` (which answer for a refused module before it registers). A change made outside a module's own request (a refusal read late, a write that lands) is announced at once. Five laws are checked over every sequence of probes, records, restarts and store outages in a bound (`.claude/skills/verify-hub-clock-gate`). Not covered yet: the hub's pulls, subscriptions and curation route do not ask the gate whether a module is refused (FB-515).

**Never silent.** A connection's clock is on its status (`clock_state`, and `clock` with the offset, the margin, the cause, since when, the readings, the granularity and the source used), on `AdapterHealth` (DEGRADED; `refusals.clock_unreadable` and `last_refusal` for a clock that cannot be read; the cause on `error_message` for one in fault), on the `forge.ingest.refused` metric for a refusal, and a HIGH alarm where the host runs an alarm engine (the running hub's host does not yet, FB-432). The adapter is HEALTHY again when its last such connection clears. A refused spoke shows the same on the hub's health of it, on `GET /v1/adapters/{id}/health` and on `forge adapter status`.

note:
- The hub's refusal of a spoke has been in force since 2026-11-17 (FB-093) and FB-389 leaves it as it is (law L-5). On the OT links, the refusal of 2026-11-15 was replaced by the judgement above (FB-389's second part). A module that does not implement the time exchange is refused too (owner, 2026-11-17). The module requirements exist so that this never happens in production: the conformance kit proves a module exchanges time and fails closed before a hub ever sees it (F4).
- A manifest without `time_governance` is refused at Register: with no declared class there is nothing to hold the clock to.
- The reading cannot be switched off: an interval under 1 s, 0 included, is refused when the configuration is loaded. A clock that is not read cannot be trusted.
- The laws are proved, not only tested: the judgement over every sequence of clock behaviours in a bound, the waiting room over every sequence of values and readings, and the whole path on the real wire with a simulated machine whose clock runs five minutes ahead and is then set while it makes parts (the skill `verify-clock-judgement`).

---

## Holding Code to It

| When a developer … | What is done |
|---|---|
| stamp anything with Forge's own time | `forge_core.clock.utc_now()`; never a naive `datetime.now()` or `utcnow()` |
| define a model with a datetime field | derive from `OneClockModel` (manufacturing entities already do, through their base) |
| build a record from a source value | `resolve_source_stamp(...)`, then `SourceStamp.timestamp_fields()`; never fall back to "now"; refuse with `adapter.refuse(exc)` |
| add a spoke | declare `time_governance` in the FACTS spec and on the manifest; `forge governance run` checks it |
| write a spoke's client | use `SpokeClient`: it runs the time exchange on Register, Health and Ingest and stamps `spoke_time`; a client in another language sends T1, takes T4 and reports with Health, as the MES bridge's `ForgeHubClient` does |
| add a protocol that can read a device's clock | take each reading as a `Reading` (Forge's time sent, the clock's time, Forge's time received, the server's granularity) and give it to the connection's `ClockJudge` (`observe`, or `missed` with the cause); hold each value until a reading after its arrival and build its record from `judge(...)`, as forge-ot's adapter does |
| change a time field on the wire | proto fields are added, never renumbered; the FATS and FACTS specs are re-stamped for the owner (F4) |

- The tests that hold this are `forge-core/tests/core/test_clock_gate.py`, `test_clock_offsets.py`, `test_clock_sample.py`, `test_time_governance.py`, `test_clock_judgement.py` and `test_clock_judgement_exhaustive.py`; for the plant floor `tests/modules/ot/control/test_connection_clocks.py`, `tests/modules/ot/context/test_values_wait_for_the_clock.py` and `test_waiting_room_exhaustive.py`, and on the real wire `tests/sample_site/test_a_machines_own_clock.py`.

note:
- A refusal is a first-class outcome, not an exception to swallow: count it, name its cause, show it. That is what `refuse` and the gate do.

---

## F9 · Honest State

| In force | Since |
|---|---|
| Every stored timestamp UTC and timezone-aware; naive rejected at the model | FB-014 (2026-10-20) |
| The hub stamps receipt with its own clock | FB-087 (2026-10-20) |
| The offset of every link measured, exposed and alerted | FB-089 (2026-10-20) |
| No source time invented | FB-088 (2026-11-13) |
| OPC UA: the clock read by probe and tap, the stamp corrected on entry, the time-quality fields, the per-tag sampling bound | FB-094 (2026-11-13) |
| Every spoke declares how it is time-governed | FB-090 (2026-11-13) |
| A controller's clock is judged between two readings: corrected, a clock set while it runs shown as a fault with its values marked, only a clock that cannot be read refused (it replaced the refusal of 2026-11-15) | FB-389 parts 1 and 2 (2026-12-01) |
| Every value marked not reliable says why, from the governed list `time-doubts`; the store keeps the reason and counts such records | FB-420 part 2 (2026-12-04) |
| The hub fails closed on a spoke's clock: outside its class, or no measurement reported, and its Register and Ingest are refused | FB-093, the hub half (2026-11-17) |
| Hub time in the contract: the four-timestamp exchange; a reporting spoke measured both ways and held to its class | FB-092 (2026-11-15) |

| Missing | Backlog |
|---|---|
| Nothing reads the clock of a hub-owned database or of a third-party system; the hub does not demand an approved module spec at Register | FB-138, FB-139, FB-140 |
| A module in another process or language is not driven by the conformance kit | FB-155 |
| Forge checking its own host's clock before it judges others | FB-119 |
| Clock agreement as a quality dimension; the offset assumed for an offset-less source stamp | FB-091 |
| The older Timescale writer keeps only `source_time` | FB-108, FB-392 |
| How often a controller's clock is read is held where it is set (spec and manifest 30 s, a connection 1 s) | FB-434 |
| A remote spoke's refusals visible at the hub | FB-109 |
| IT spokes reading the clock of the system they pull from | FB-120 |
| Clock readers for Logix, S7 and Modbus; Sparkplug's one-way measurement | FB-117 |
| PTP-aware judgement for `T1` and finer | FB-116 |
| The time chain between hubs | FB-118, with the hub of hubs (M6) |
| The clock alarm: the hub runs an alarm engine (FB-420 part 1) and nothing raises an alarm in it; the alarm pipeline comes first after the line | FB-115, FB-432 |
| Clock state on forge-display | the line's step 6 |

**Next**: landing a change.

---

<!-- SECTION F10, CONTRIBUTING -->
<!-- .slide: id="f10--contributing" -->

# F10 · Contributing

**Nav**: [← F9](#f9--one-clock) · [⇤ TOC](#table-of-contents) · [⇅ Landing fork](#landing-fork) · [F11 →](#f11--conclusion)

Setting up, the workflow, the rules that bind, where each kind of change goes, how to add a module, how a decision is made with the owner, and the governed memory that watches over the agents working here.

note:
- Source: `README.md` "Development", `docs/ROADMAP.md` §1 (A-8, A-10), `docs/PRINCIPLES.md` §9, `.github/workflows/ci.yml`, `BACKLOG.md` header.

---

## Set Up

```bash
git clone https://github.com/reh3376/forge.git && cd forge
uv sync --locked --extra dev --extra ot        # the same command CI and the hub image run
uv run pytest -q -rsx                          # 7,435 tests in tests/, forge-core/tests and forge-hub/tests, ~1 minute; lists each skip with its reason
uv run ruff check . && uv run ruff format --check .   # both block CI; ruff is pinned exactly
(cd forge-core/src/go && go build ./... && go vet ./... && go test ./...)
docker compose -f deploy/docker/docker-compose.yml up -d   # postgres, timescaledb, neo4j, redis, kafka, rabbitmq, object-store, the sample site
```

- Every image in the stack and the hub image's bases are named by digest and every CI Action by commit SHA; Dependabot moves them and a test refuses a floating reference (FB-312). The hub image installs nothing with apt and runs as an unprivileged user. The stack starts with one command: the init container runs the one migration chain against both databases (a migration enables TimescaleDB and makes hypertables only where the extension is, FB-315), then the hub comes up; CI starts the same stack with the image it builds. The object store is named by its role and reached over S3 (A-22): the stack runs RustFS, pinned by digest, and `python -m forge_hub.storage.object_store_check` does each thing Forge needs on whatever store is configured (`OBJECT_STORE_*`) and says which it met. The command takes no arguments: `--help` describes it without contacting a store, and exit code 2 says the check was not run, apart from 1, the store not meeting what Forge needs. CI runs it against the pinned image on both architectures.
- The stack carries a **sample site** (FB-372, step 1 of the line). `simulated-machine` is an OPC UA server that publishes what the controller of one packaging machine publishes: its state and mode codes in PackML's terms, the count of parts made, the count rejected, the rated speed and a planned-production signal. The values follow `deploy/sample-site/schedule.json`, a ten-minute day that repeats, and the machine is a function of the clock alone, so the right value at any moment is known from the schedule. A read of the machine's clock gives the time of the read, as a controller's does: forge-ot holds a controller's clock to its tolerance class and delivers nothing from one it refuses. `sample-site-data` puts the site's connection, tags and shift calendar on a volume the hub reads, as a deployment hands a hub its site's data, and the hub hosts forge-ot against the machine. `python3 deploy/sample-site/line_check.py --hub http://localhost:8000` first reads forge-ot's own word on the controller (connected, its clock judged three times and trusted), because forge-ot's tags keep the last values of a controller it has refused, and then compares what forge-ot holds with the schedule; the real-stack check in CI's `hub-image` job runs it on every change, and each step of the line adds a stage to it. Stage 2 (FB-373) holds the two ends of forge-ot's link together: what the module says it sent is what the hub says it received, none refused, and records arrive when the schedule says the machine made parts and not when it says nothing changed. Stage 3 (FB-374) reads the machine's records back from the hub's database: each signal's records are there once, in the order of the times they were read, each value the schedule's at its own time; the newest record of every signal is what the machine says now; and forge-ot's link has sent nothing the store does not account for. Stage 7 (FB-375) holds each record to the site's own files: its machine and its area are those its tag declares and its site the one the module's configuration declares; forge-ot refused no tag definition; the hub counts no record as missing a required context field; and the hub holds the newest version of the site's shift calendar and gives, for the time and the margin of each signal's newest record, a shift that its own answer bears out. CI runs it three times: as the stack stands, after a restart of the hub (what was held before is held after), and after stopping the hub's database for twenty seconds while the machine makes parts (the count in the store has no hole). The sample site is a test tool with an image of its own, built from the hub's pinned bases; nothing of it is in the hub image.
- **A module's link to its hub** (`forge_core.link.module_link`, FB-373, step 2 of the line). A module builds records; the link takes each one to the hub over `forge.v1.AdapterService`, the only way anything reaches a hub (A-1, D-12 M-1). It registers the module, keeps the session alive, sends what waits in batches, and holds on to what it could not send: a record offered to it is delivered, is still waiting, is counted as dropped, or is counted as withheld because the agreed release cannot carry it, and what is delivered keeps its order. A full outbox drops its oldest record and counts it; an unreachable hub is tried again with a growing delay; a session the hub no longer knows is registered again. Every call to the hub has a deadline, so a hub that goes silent is seen; the link keeps one client for its life, which carries its clock measurement through a refusal; and a session the hub accepted is never abandoned for a second registration. A record the agreed release cannot carry is withheld (FB-428): offered = sent + waiting + dropped + withheld, each on the link's status, the withheld by cause with the last one, and the release its records are held to; a Health answer whose state the module cannot read is counted. A link refused `value-not-in-release` while its session is open says goodbye and stops for an operator. That is store and forward as far as it goes today: while comms are lost what is built waits, and when they return what waited goes up first, in order, then what is new. `tests/sample_site/test_store_and_forward.py` cuts the real link five ways (the hub down, a silent wire, a hub that forgot the session, a link that flaps, an outage that outlasts the buffer) and holds the module and the hub to one account. forge-ot is hosted in the hub and still speaks the contract to it: the hub hands the hosted module its own link address, and with the link server off the module's status says it is not linked. The law is checked on the real link over every sequence in a bound (`.claude/skills/verify-module-link`). Not yet: the outbox is in memory (FB-383); a record sent twice is kept twice until the transport contract is built (FB-164); the contract's order for live data, a buffer that survives a restart and the database half of the store-and-forward test are FB-386; and a hub whose link server uses TLS leaves the hosted module not linked, with the cause (FB-385).
- Python 3.12+, uv, ruff, Docker for the services; Go 1.26 for `forge-core/src/go/`; SoftHSM for the trust root's tests that sign on a device (`softhsm2` on Ubuntu, `brew install softhsm` on a Mac; without it those tests skip and say why, and CI requires it); Node 20 for the interim MES bridge's CI job and Node 22 for the tutorial build.
- Every Python dependency is locked in `uv.lock`; `--locked` fails on a stale lock, so a dependency moves only through a committed re-lock (FB-096):

```bash
uv lock --upgrade-package fastapi    # one package, within its pyproject range
uv lock --upgrade                    # everything the ranges allow; then commit uv.lock
```

note:
- `tests/test_dependency_lock.py` holds the lock to the manifest and every installer (CI, the Dockerfile, the README quick start) to the lock.
- The hub image builds from the lock with the dependency layer before the source and the dev tooling out (`deploy/docker/Dockerfile.forge`).

---

## The Workflow (A-8)

```mermaid
flowchart LR
  B["Branch reh3376_dev01<br/>level with main"] --> I["One backlog item"]
  I --> D["Docs and tutorial current<br/>WHERE-WE-ARE status date + last merged PR, counts"]
  D --> G["gitleaks on the commits"]
  G --> P["git push origin HEAD:reh3376_dev01"]
  P --> PR["auto-pr.yml opens the PR<br/>(bot author)"]
  PR --> CI["CI: hub-python · hub-go · mes-module · secrets-scan · hub-image"]
  CI --> M["Owner merges on green"]
  M --> S["git fetch && git merge --ff-only origin/main"]
  S --> I
```

- **One backlog item per PR.** Never push the next item onto a branch with an open PR: commit locally, push after the merge.
- The PR is opened by the workflow with the bot as author, so the owner can approve it; nobody opens PRs as the owner.
- Docs-only commits may ride along with an item; everything else is its own PR.
- **This tutorial is part of every item.** Both tracks are reviewed against the change and updated before the push, because the push is what opens the PR: the tutorial has to describe the code as it is (owner, 2026-11-17). Its opening "Last verified" line carries the date and the last merged PR of every push; a test fails when it and `docs/WHERE-WE-ARE.md` disagree.
- **The checks before a push run on the commit that is pushed.** `make prepush` refuses a tree that is not committed, a remote that holds commits the branch lacks and an open pull request, then runs what CI runs, the tutorial's checks and the secrets scan, and records the commit. `make push` reads the same refusals again at that moment and pushes only the recorded commit; it never pushes to an approved pull request (FB-359).
- **Run what CI runs, over the whole repository**: `ruff check .` and `ruff format --check .`, not only `src` and `tests`.
- Conventional Commits (`feat:`, `fix:`, `docs:`, `build:`).

note:
- CI runs on every push to every branch so checks attach to the commits behind auto-opened PRs; same-repo PRs do not run twice.
- The first four jobs are required checks on `main`, so all four always report. `hub-image` (FB-231) builds the hub image natively for amd64 and arm64, proves it from inside (every package root imports as a real package, the hub app loads, `forge --help` runs) and keeps a build record of the image's digest and its provenance, the input of D-24's release manifest; it always reports and is not yet a required check. Three jobs do their work only when it is relevant: `hub-go` when the branch touches `forge-core/src/go/` or `forge-core/contract/proto/`, `mes-module` when it touches `forge-modules/forge-mes/bridge/`, the proto files or the forge-mes manifest, and `hub-image` when it touches anything the image is built from (a test holds that it watches every path the Dockerfile copies). Otherwise the job passes in seconds and says "nothing to check" in its log and summary. The whole branch is compared with `main`, not only the last push, and when the comparison cannot be made the job runs in full (`.github/scripts/changed-paths.sh`).

---

## The Rules That Bind

| Rule | Since |
|---|---|
| **Every finding is fixed or recorded** in `BACKLOG.md`; nothing is skipped | 2026-10-15 |
| **Every decision is front-loaded**: the problem is stated and the design is taken through the cases it would fail on later, before anything is built or put to the owner. Speed is never a reason | 2026-11-23 |
| **Two gates, and the owner is the gate**: before building and before pushing the work stops, states what is recommended, prints the keywords (`/gates`) and waits for `go` or keywords such as `+design+arena` or `+blast`. Since 2026-12-02 a one-page brief comes first at gate 1: seven tests (place on the line, contract first, origin, objective, cost in numbers, alternatives, smallest honest form), and the owner can stop an item there (`.claude/skills/gates/SKILL.md`). A coding agent new to the repository reads `docs/gates-for-coding-agents.md`: the keywords, the pstack plugin they need and how to install it, and how to make sure the tables show; and `docs/auto-pr-for-coding-agents.md`: the owner is never a pull request's author, so the agent pushes and the auto-PR workflow opens the pull request | 2026-11-23 |
| **Role-level security is built into everything as it is built**: every function that reads protected data or changes state names the permission it needs and asks at a check point handed to it; the roles themselves come later | 2026-11-23 |
| **Documentation is current before every push**: `docs/WHERE-WE-ARE.md` rows, numbers and status date, the roadmap and the backlog; the two READMEs are orientation and carry no counts | 2026-10-16 |
| **The developer and user tutorial is current before every push**: `docs/tutorial.md` reviewed against the change, updated, rebuilt (`make sync-tutorial-embed`) and checked | 2026-11-17 (owner) |
| **The repository's documents are the authority**: where Jiminy guidance disagrees, the documents win and the disagreement is reported to the mdemg agent as a defect | A-12, 2026-11-17 |
| **Every module speaks to the hub over gRPC**; third-party software is reached by an integration module, never by the hub; every module meets the forge module requirements (`docs/decisions/forge-module-requirements.md`, signed 2026-11-17; their framework is FMTS) | A-11, D-12 |
| **Only the owner approves** a spec hash (`forge governance approve --by reh3376`) and signs a design record, on their explicit word | A-9, FHTS |
| **Forge-issued passwords are printed once and never stored** | FB-057 |
| **Local models only** for the project's tooling (MDEMG/Jiminy on `mdemg-llm-v1`); never a cloud model | A-10 |
| **Nothing imported without a gitleaks history scan**; gitleaks before every push | A-9 |
| **Never `git push --force`, never `rm -rf`, never a bare `DROP` of a table, schema, index or database, never the SQL verb that empties a table** in a command (the hook matches the bare word in any case, inside identifiers too: reword, never work around); the governance hook denies them | Jiminy PreToolUse |
| **A migration already applied is never edited**; a repair is a new revision | F3 |
| **Wording**: the NestJS/Next.js code is "the interim MES bridge"; forge-mes is Go | owner |
| **Every highly repeatable process has an FxTS spec** and is built to it; no fitting framework is a finding | A-13 |
| **The line comes first**: one metric end to end, the figure and its measure before the screen, the contract before any Go code; a finding is always recorded, and fixed at once only when it blocks the line or a mistake could reach a controller or leak a secret | A-23, A-24 |
| **forge-display is the first module completed**; no other module is completed ahead of it, and its first screen is the line's step 6 | A-14 |
| **Every FxTS framework meets the baseline**: planned or complete, every spec hashed and approved | A-15, D-14 |
| **No existing company is named** in the repository; a third-party product that an integration module integrates may be | A-16 |
| **Module names**: `forge-<service>` for a build, `forge-integ-<function>-<product>` for an integration; every module has an alias | A-17 |
| **Within `forge.v1` the proto only gains**; records go up at least once; a command (a write to a process controller) goes down at most once and expires; a business write-back is delivered once and only once | D-15 |
| **Every skipped test states its reason**; a check that was not run is reported as not run | A-20 |
| **No silent failure**: a refusal or a fail-closed state is visible on status, health, API and CLI with its cause | owner, 2026-11-03 |
| **Confirm with the owner before installing packages** or changing a manifest or lock file | owner, 2026-11-17 |

note:
- The hook is deterministic enforcement at the point of action: when a command is blocked, comply, reword minimally, surface it, never engineer a workaround.

---

## Where Each Kind of Change Goes

| The aim | What is done |
|---|---|
| fix something found while doing something else | finish the item; add a `BACKLOG.md` row (ID, severity, problem, where, suggested fix) if it was not fixed |
| finish a backlog entry | move its row to `BACKLOG-DONE.md` in the same change, with the date and `this change`; after the merge that becomes the commit and the pull request |
| add or change a hub route | add or update the FATS spec; the hub test holds both directions |
| add a module | scaffold with the module builder; write its FACTS spec and its FMTS spec; run `forge governance run facts <module>` and `forge governance run fmts <module>`; the module registers only when its manifest matches the approved FACTS spec |
| change what crosses the wire | read `docs/decisions/transport-contract.md` first; within `forge.v1` only add; a wire change re-stamps the specs it touches. A change to a proto file, or to a list whose values cross the wire, lands with a new contract release in the same change (`forge governance contract-release <name>`, then the owner's approval): a test holds the working tree to the newest release, and CI and the gate refuse a release that is not an addition to the one before it. A proto file lives in three places (`forge-core/contract/proto/forge/v1`, `forge-core/src/go/proto/forge/v1`, the interim MES bridge's `backend/src/forge/proto/forge/v1`): change all three in the same change, keep the Go copy's own `go_package` line, and regenerate. `tests/test_proto_copies.py` fails otherwise. |
| build something that will be done more than once | find its FxTS framework and build to the spec; if none fits, record that in `BACKLOG.md` |
| add a module function, a protocol, a data class or a pruning strategy | edit the governed list in `forge-core/contract/lists/`, `forge governance stamp` it; the owner approves it. Not a schema change. |
| skip a test | give the reason (`reason=`, a `// skip reason:` comment, a message to `t.Skip`); if the reason is "needs work", add a backlog item |
| change a stored shape | a new migration (never edit an applied one); a test in `forge-hub/tests/storage/test_migrations.py` that reads the migration source |
| expose a surface from a module | an FVTS spec; the runner checks it against the render-profile baseline |
| propose a design the owner must decide | a record in `docs/decisions/` (status line, [OWNER]/[FACT]/[PROPOSED]/[OPEN], P-n proposals, Q-n questions); list it as D-n in `ROADMAP.md` §5 and the gates table; wait for the signature before implementing |
| change a governed spec | edit, `forge governance stamp`, leave it `pending_review`; the owner approves |
| bump a dependency | `uv lock --upgrade-package <name>`, commit `uv.lock` with the change |

note:
- The repository's own FACTS reference spec is `forge-wms`; the OT module is the most complete in-repo module to read for patterns.

---

## Adding a Module (P-5)

1. **Name it**: `forge-<service>` if Forge builds the function, `forge-integ-<function>-<product>` if it connects a third-party product; give it an alias.
2. **Scaffold**: the module builder generates manifest, config, adapter, context mapper, record builder and a FACTS spec skeleton (`forge-core/docs/module-builder.md` §3–§4).
3. **Declare its data** in the FACTS spec: identity and tier, capabilities, connection, data sources with schema references, context mapping and enrichment, error handling, `time_governance`, sample records.
4. **Declare what it must do** in the FMTS spec: its kind and function, the data classes it carries, whether it takes process-control writes or business write-backs, the sixteen claims, its time contract with every counterpart, and a waiver, with a reason and an open backlog item, for anything it cannot meet yet.
5. **Validate**: `forge governance run facts <module>` and `run fmts <module>`; fix every violation; `stamp` both specs.
6. **Implement**: `collect`, lifecycle and health in `adapter.py`; mappers turn source rows into `ContextualRecord`s with the context the spec declares. Never invent a source time; refuse with `adapter.refuse(exc)`.
7. **Prove it runs right**: give the conformance kit sample events (`tests/governance/fmts/conformance/<module>.json`); it drives the module against a reference hub and checks the time exchange, failing closed, UTC stamps and health with refusal causes.
8. **Test**: spec tests, runner tests and adapter tests under `tests/`; the gate names any failure it allows.
9. **The owner approves** both hashes. The hub checks the manifest against the FACTS spec at Register.

"Solved when": onboarding a new system is a day's work from the SDK, and a conformance failure anywhere blocks the merge, not the plant.

note:
- This is today's path, in Python. The target is a Go module from the SDK, and for an integration module the designer generates the specs and the host supplies the behaviour (F6).

---

## How a Decision Is Made With the Owner

Some things are not a contributor's to decide: a design that pins the platform in, a name, an approval, a waiver. The pattern, used for every signed record:

0. **The brief first** (the owner, 2026-12-02). One page answers seven tests before a design reaches the owner: which step of the line it serves, or that it is off the line; which clause of the contract lets each state it handles exist (never a fallback); where the fault first arises and who prevents it there; which clause of the primary objective it makes true; its cost in numbers; at least two alternatives; and its smallest honest form.
1. **Survey first.** Write what the code does today as facts, with paths. Most open questions shrink once the facts are on the page.
2. **Draft a record** in `docs/decisions/`: a status line that says "draft, not approved", statements tagged **[OWNER]**, **[FACT]** or **[PROPOSED]**, and a numbered list of questions.
3. **Ask one question at a time**, each with a recommended answer and what follows from it. Record the answer in the owner's own words, with the date and a debt check: what the answer costs later.
4. **The owner signs** by declaring the answers the signature. Only then does the status line change, and only then is anything built.
5. **The record becomes backlog items**, one per step, one pull request each.

A signed record is changed only by the owner. When the owner says something after the signature, it is added to the record in their words, dated.

note:
- Five records were made this way between 2026-11-17 and 19: the module requirements, the integration builder, the framework baseline and the transport contract, and the amendments to them.
- A contributor who is assuming what the owner would want, on something that is the owner's, stops and asks.

---

## Testing Conventions

- `tests/`, `forge-core/tests` and `forge-hub/tests`: 376 files, 8,615 collected; the full suite runs in about seven and a half minutes on the locked dependency set (eight and a half in CI). A skipped test states its reason, in every language; a test enforces that and CI lists the reasons on every run (owner, 2026-11-18).
- Migration tests read the migration source and hold it to the models and writers; they do not need a database. Behavioural verification of a migration runs on a throwaway container and is recorded in the backlog row.
- Governance tests assert schema–runner parity and run every spec through its runner; FVTS has golden messages.
- The Go suite holds the Go models equal to the Python models through one shared fixture.
- Counts in `docs/WHERE-WE-ARE.md` are updated with every push that changes them (`pytest --collect-only -q` for the collected count); the READMEs carry none.

note:
- `-p no:cacheprovider` keeps the repository clean of `.pytest_cache`; the CI job runs the same flags.

---

## MDEMG and Jiminy · Governed Memory for the Agents

- The repository runs its own MDEMG instance (a local, graph-backed project memory) with Jiminy as the governance layer; it recalls constraints, corrections and outcomes from a graph built by ingesting the codebase, documentation included.
- **The repository's documents are the authority (A-12, owner 2026-11-17).** Where Jiminy guidance disagrees with them, follow the documents; the disagreement is a defect in MDEMG and is reported to the mdemg agent, not worked around here (FB-126).
- The J17 handshake: identify by session, request the constraints for the task at hand, acknowledge them, act under enforcement, report the outcome.
- The repository's own `CLAUDE.md` is what every coding agent reads first: what Forge is, why it is built, its goal, the documents to read, the architecture rules and the workflow. The interim MES bridge has one of its own under `forge-modules/forge-mes/bridge/`.
- The **PreToolUse hook** enforces constraints deterministically at each tool call, whether or not the agent has read anything; a blocked action is the protocol working.
- Models: the local llama-server model `mdemg-llm-v1`; no cloud model, ever (A-10).
- This is problem P-7 applied to the engineering platform itself: the more AI assistance, the more the contracts and the workflow must be machine-enforced.

note:
- The vision counts the engineering platform as part of the product (`docs/VISION.md` §3.7): one item per PR, owner merges on green, findings fixed or recorded, docs current, owner-only approvals, local models, governed memory.

---

## F10 · Recap

- `uv sync --locked`, pytest, ruff, go test; the compose stack for services.
- One item, docs current, gitleaks, push, auto-PR, CI green, the owner merges, fast-forward sync.
- Findings fixed or recorded; only the owner approves and signs; passwords never stored; local models only; the hook's denials are final.
- Routes get FATS specs, modules get FACTS and FMTS specs, screens get FVTS specs, stored shapes get migrations, owner decisions get design records.

**Next**: the current state and where to go.

---

<!-- SECTION F11, CONCLUSION -->
<!-- .slide: id="f11--conclusion" -->

# F11 · Conclusion

**Nav**: [← F10](#f10--contributing) · [⇤ TOC](#table-of-contents) · [⇅ Landing fork](#landing-fork)

The honest state against the vision, the milestones, the decision queue, what is next, and where to go from here.

note:
- Source: `docs/WHERE-WE-ARE.md` §4–§5, `docs/WHERE-WE-ARE-GOING.md` §3–§5, `docs/ROADMAP.md` §4–§5.

---

## The Largest Gaps Against the Vision

1. **No forge-display**: its design is signed (D-16); the view contract (FVTS) and the screen framework (FUTS) exist with their runners, and the hub's four screens are laid out; the module that renders every screen and the designer in it do not. Its first screen is the line's step 6, after the first figure.
2. **No module is the module it will be**: the management modules are data contracts in Python adapters; the interim MES bridge stands in for forge-mes; the Go SDK template does not exist.
3. **The transport contract is signed and not built**: no store and forward outside forge-ot, no de-duplication, no command expiry, no deadlines, TLS optional.
4. **No scoped roles in force**: the gateway's auth is off by default; the role model is signed and not enforced; roles per hub and the super admin are stated and not designed in.
5. **No credential module**: forge-creds is designed in its first form, the deployment's certificate authority (D-21, D-23), and only the offline half of that is built; production mutual TLS depends on it.
6. **No hub hierarchy**: a single hub only.
7. **The JSON documents outside FxTS carry no schema version**: manifests, the OT control configuration, the golden-message sets (FB-171).
8. **Seven governance frameworks are planned**, none half-built; an eighth, FSMTS, is designed (D-25) and waits for the line.
9. **No production deployment**: compose only.
10. **One clock is enforced on the links that exist, not everywhere**: not on Forge's own hosts, not on databases or third-party systems, not between hubs.
11. **Process control is decided, not built**: the three-layer framework waits for its FSDs.

note:
- `docs/WHERE-WE-ARE.md` §5 in substance. Each gap has backlog ids and, where one is needed, a decision it waits on.

---

## Milestones

| Milestone | Outcome | State |
|---|---|---|
| **M1 · Contract and governance floor** | hub ↔ spoke end to end; OT module in the hub; FATS, FACTS, FTTS, FVTS with runners and gates; FHTS hashing | **Done** (PRs through 36) |
| **M2 · Decisions and designs** | role model (D-1), forge-mes Go design (D-3), FVTS open items (D-4), OT FACTS vocabulary (D-8), one clock (D-9), one schema registry (D-10), process control (D-11); OT reference FVTS spec approved | **Done**: six decisions signed 2026-11-03, D-11 on 2026-11-13; FB-078 closed on 2026-11-23 by moving the invented fermenter sample out of the governed specs |
| **M3 · forge-display** | the FUTS schemas and the hub's view spec; the role model in force; the Go SDK; the server and runtime renderer; the hub screens, then the OT HMI; Python workers; the designer | design signed 2026-11-20 (D-16); its first step and the spike done; the server, the client and one screen are the line's step 6 |
| **M4 · The management modules in Go** | forge-mes first, with `mod_mes`, changeover and MQTT in Go, cut-over; then the others and the integration builder | after M3 |
| **M5 · Hub platform hardening** | Context Engine and Schema Registry (done), scoped roles, persistent access control (done), FDTS/FQTS/FSTS from planned to gate | started |
| **M6 · Enterprise** | hub of hubs, identity methods, offline tokens, Kubernetes, backups and SLOs; forge-cmms and forge-wms in Go; forge-ignition | not started |

note:
- **The order was set by the owner on 2026-11-20** (D-16): forge-display before every other module. M3 and M4 were the other way round before. The line (below) now comes before both.
- **The owner reset it on 2026-11-30 (A-23): the line comes first.** Working product before hardening: one metric end to end, OEE for one machine, from the signals of a simulated controller to a forge-display screen. A trace of the running system that day showed that the parts on that path each pass their own tests and had never been joined. The line connects them in nine steps, and four are done: a simulated machine; forge-ot's values reaching the hub; the hub storing them and giving them back; and each record naming where it belongs, with the site's shift calendar as versioned data (step 7, 2026-12-07). Since 2026-12-02 (A-24) the rest run in this order: the reason on each record whose time is not reliable (FB-420, reduced; done on 2026-12-04), and one observation stored once (FB-419; done on 2026-12-04); context on arrival, reduced to the machine; OEE as a data product with the measure of its inputs, on the read route and the command line; the agreement at Register and admission at every door; the first part of the Go module SDK; the view service; forge-display with one screen, the first that can be looked at; and one management view. The figure comes before the screen, and the contract before any Go code. On 2026-12-04 the owner placed one design ahead of the line's next step: a hub that does not stop unless it is planned (FB-450, A-25), which says first which faults are prevented. That design was signed on 2026-12-07 (`docs/decisions/a-hub-that-does-not-stop.md`); it builds nothing, its rules hold from that day, and the active and standby pair it rests on is built after the line. One check in CI follows the values as far as the line reaches. While it is built, a finding is written to the backlog and fixed only when it blocks the line or when a mistake could reach a controller or leak a secret. `docs/ROADMAP.md` §4 has the steps and their items. Step 1, the simulated machine, is done (2026-11-30, FB-372): the hub's forge-ot holds its six signals, and CI compares them with the machine's schedule. Step 2 is done too (FB-373): forge-ot's records reach the hub over the module's link, and CI holds the two ends to each other.

---

## The Decision Queue (owner input)

| # | Decision | State |
|---|---|---|
| D-1 | Platform role model (Q21, Q22) | signed 2026-11-03; built as the security framework (D-21, FB-293), with the multi-party approval above FB-074 |
| D-3 | forge-mes Go design (`docs/decisions/forge-mes-go.md`) | signed 2026-11-03; ten steps, the Go SDK scaffold first; after the line, whose step 4 is the Go SDK's first part |
| D-4 | FVTS open items (name, write authority per profile, mobile acknowledge, transport, layout) | decided 2026-11-03; the forge-display design followed (D-16) |
| D-7 | Scope of the Go standard (OT module, Python adapters) | open |
| D-8 | FACTS vocabulary for OT adapters | decided 2026-11-03, narrowed 2026-11-23 (a word only for a new meaning); done with FACTS 0.2.0 (FB-079) |
| D-9 | One clock: which established standards to adopt (`docs/decisions/one-clock-ot-source-time.md`) | signed 2026-11-03; FB-088, FB-094 (steps 2, 3, 6) and FB-090 done 2026-11-13; FB-093's OT half and FB-092 done 2026-11-15; FB-093's hub half done 2026-11-17; FB-091 follows |
| D-10 | One schema registry (`docs/decisions/one-schema-registry.md`) | signed 2026-11-03; FB-097's eight steps |
| D-11 | Three-layer process control framework, PC-L1/PC-L2/PC-L3 (`docs/decisions/process-control-framework.md`) | signed 2026-11-13 by the owner; Forge review done; the FSDs follow the owner's round-4 answers (FB-110) |
| D-12 | The forge module requirements (`forge-module-requirements.md`) | signed 2026-11-17; the checker and the conformance kit are built; the check at Register is not |
| D-13 | The integration module builder (`integration-module-builder.md`) | signed 2026-11-18; nothing built |
| D-14 | What every FxTS framework provides (`fxts-framework-baseline.md`) | signed 2026-11-18; built (all five steps); amended 2026-11-24 with F-11 and F-12, built with D-19's steps 1 and 2 |
| D-15 | The hub-to-module transport contract (`transport-contract.md`) | signed 2026-11-18, amended 2026-11-19; nothing built |
| D-16 | The forge-display design (`forge-display.md`) | signed 2026-11-20; its three provisional points measured and made final the same day; nothing built |
| D-17 | The structure of the repository (`repository-structure.md`) | signed 2026-11-22: forge-core (shared foundation), forge-hub (the hub), forge-modules, each a self-contained folder with the same standard entries (`README.md`, `docs/`, `fxts/`, `src/`, `tests/`; amended the same day); the three layers are in place, the modules' tests and documents remain (FB-201) |
| D-18 | Admission: how a hub decides that a module may attach (`approved-spec-register.md`) | signed 2026-11-23: one decision for every way of attaching, on a spec promoted on that hub; what admission requires and who may approve are data; nothing built (FB-256 to FB-263) |
| D-19 | Approvals and evidence (`approvals-and-evidence.md`) | signed 2026-11-24: every verdict names its kind of evidence; a claim the real thing is not checked against is an accepted gap; an approval is an SSH-signed record of the content, schema, module, run and sequence; steps 1 (evidence kinds) and 2 (claim marks and their gaps) built, step 2's amendments (§12) awaiting the owner |
| D-20 | Approval signing (`approval-signing.md`) | signed 2026-11-25: the security framework's signing chapter; a signed release list per approval act, the owner's key in every root change, every approved version kept. Amended 2026-12-09 (§14): built in two parts, one manifest per act, chained; part 1 built (the forms and the signature check, FB-485), part 2 waits for the owner's devices (FB-486) |
| D-21 | The security framework (`security-framework.md`) | signed 2026-11-24: one framework for identity, sign-in, sessions, permissions, machine identity, secrets, audit, release integrity and signing; IEC 62443 SL-C 3 mechanisms; development is different data on the same framework, never a switch; forge-core holds each deployment's trust anchor; the offline half of step 1 built (PR 192), the rest after the line (FB-293) |
| D-22 | The permissions framework (`permissions-framework.md`) | signed 2026-11-25: the security framework's authorization chapter; one decision point and a permission on every object and widget; nothing built |
| D-23 | The trust root and identities (`trust-root-step1.md`) | signed 2026-11-25: the design of the security framework's first step; three security keys held by the owner, any two of which change the trust anchor; every key generated on its device and attested; enrolment checked against an allow-list of security-key models; step 1a built (`forge_core.trust` and its Go twin, PR 192), step 1b not |
| D-24 | Installation and devices (`installation-and-devices.md`) | signed 2026-11-25: a site installs nothing by hand; the installer stands up forge-core and the top hub, and every site is installed through forge-core down the chain; only images named in a signed, numbered release are admitted; a signer container beside each service that signs is the only holder of its YubiHSM 2 or TPM; nothing built |
| D-25 | Machine and process state (`machine-and-process-state.md`) | signed 2026-11-28: one framework, FSMTS; a state model is released data, a binding says which models a kind of equipment carries and who owns each state, a coupling holds the rules between two; nothing built; FB-337 and FB-340 come first after the line's alarm pipeline |
| – | Ordering events across clocks (`ordering-events-across-clocks.md`) | signed 2026-12-01: a controller's clock corrected and its values marked, a clock in fault shown at once, only an unreadable clock refused; built for forge-ot (FB-389 parts 1 and 2); the alarm's timing amended 2026-12-02 |
| – | An alert and an issue for unreliable data (`unreliable-data-alerts.md`) | signed 2026-12-01: the reason on each record built (FB-420 part 2, 2026-12-04); the alert and the issue deferred to the alarm pipeline |
| A-24 | The primary objective and the order of work (`objective-and-order-of-work.md`) | signed 2026-12-03; answered 2026-12-02, one decision at a time: the objective and a criterion for its third point; the figure before the screen; FB-420 reduced to the reason, its alert and issue deferred to one alarm pipeline after the line; the agreement at Register and admission before any Go code; the timing of the clock-alarm law amended; the interim bridge refused at admission; a brief of seven tests at gate 1; the master-clock discussion right after step 8. Answered since: a shift is worked out when a figure is computed and is not stamped on a record (2026-12-07, at step 7's gate); availability is measured against planned time, as ISO 22400 has it, only Execute counts as producing, and whether time is planned comes from the plan and never from a machine's state (2026-12-08, with the first figure's design, `the-first-figure.md`). Still open, each at its own gate: who is acting on a screen, two view-schema releases, the alarm pipeline's shape |
| A-25 | A hub does not stop unless it is planned (`a-hub-that-does-not-stop.md`) | stated 2026-12-04, signed 2026-12-07: operators keep sight and control through any single fault, interrupted for at most 10 seconds; the standby takes over by itself; the rules hold now, the pair is built after the line; nothing of it is built |

**Waiting for the owner**: the generator for Go and TypeScript types (FB-186, an install); the numbers of each data class, when the transport contract is built (FB-164); how forge-creds holds a third-party system's credentials (FB-142); a new site id and the last old names (FB-150); and, each at its own gate, the questions A-24 left open.

On 2026-11-03 the owner answered the open questions **one at a time** (34 answers) and declared the answers the signature; every gated item can start. Two standing rules came with the answers: no silent failure, and no decision that pins the platform in.

note:
- A design record is signed by the owner editing its status line; implementation does not start before that.

---

## What Is Next

First the line, in the order the owner set on 2026-12-02 (above): the figure with the measure of its inputs, the agreement at Register, then the Go SDK, the view service, the first screen and one management view. First after it: one alarm pipeline in each hub, then the state framework's schema and its state on curated data. Then what remains of the owner's order of 2026-11-20:

1. **The FUTS schemas** for view documents and widgets (done 2026-11-20, FB-176), the view contract's profile table for role-based writes and alarm operations (done 2026-11-21, FB-178), the hub's own view spec and object schemas (done 2026-11-21, FB-177), and the hub's four screens as view documents (done 2026-11-22, FB-187). Step 1 is complete apart from generated types (FB-186).
2. ~~**The spike**~~ done 2026-11-20 (FB-179).
3. **The role model in force** on the hub (FB-075), built as the security framework (D-21) in the seven steps of its §11 (FB-293, which absorbs FB-189 to FB-195); the offline half of the first step is built.
4. **The Go module SDK** with the parts of the transport contract forge-display needs, and the view service messages (FB-017, FB-164, FB-180).
5. **forge-display**: the server and runtime renderer, the four hub screens, then forge-ot's HMI screens on live data (FB-181).
6. **Python scripting**: the worker pool in the SDK and the approved-package list per hub (FB-182, FB-183).
7. **The designer** (FB-184).
8. **The management modules in Go**, forge-mes first, then the integration builder (FB-076, FB-154).

Beside it: process control (D-11), the last old names (FB-150), the JSON documents outside the frameworks (FB-171).

note:
- The current next step is always the "Pick-up point" at the top of `docs/WHERE-WE-ARE.md`. This list is the shape of the road; that paragraph is where the work stands today.

---

## Where to Go Next

| To find… | Document |
|---|---|
| see the destination in full | `docs/VISION.md` |
| see what gates the route | `docs/WHERE-WE-ARE-GOING.md` §5 |
| see what exists today, component by component | `docs/WHERE-WE-ARE.md` §3 |
| pick up an item | `BACKLOG.md` and `docs/ROADMAP.md` §6 (open backlog by workstream) |
| write a module | `forge-core/docs/module-builder.md`, `forge-core/docs/facts-developer-guide.md`, `forge-core/docs/fxts/FMTS.md` |
| see every specification framework and its state | `forge-core/docs/fxts/README.md`, then `forge-core/docs/fxts/<FRAMEWORK>.md` |
| change the transport or the proto | `docs/decisions/transport-contract.md` |
| read a signed decision | `docs/decisions/` |
| understand why things are the way they are | `docs/PRINCIPLES.md` |
| use the Forge icon | `docs/assets/icons/` (light, dark and a one-colour version; its `README.md` says which is for what) |

End of the path. **[Return to the landing fork ↑](#landing-fork)** · **[Continue to the End User path ↓](#end-user-path)**

note:
- Natural final Q&A anchor. The end-user path follows for anyone who wants the operator's view of the same system.

---
<!-- END USER PATH -->
<!-- .slide: id="end-user-path" -->

# U1 · Start Here · The End User Overview

**Nav**: [⇤ TOC](#table-of-contents) · [⇅ Landing fork](#landing-fork) · [U2 →](#u2--how-data-flows)

This track is for the people who will run a Forge site or decide from it: operators, supervisors, planners, maintenance and quality staff, and the managers above them. No code. Plain language. It is complete on its own.

| Section | What it gives |
|---|---|
| [U1 Start Here](#end-user-path) | what Forge is for, the problems it solves for a plant, what it is not |
| [U2 How Data Flows](#u2--how-data-flows) | from a plant system to a screen, in six steps; what happens when a link goes down |
| [U3 The Hub in Operation](#u3--the-hub-you-run) | what is running, how to tell it is healthy, the command line |
| [U4 A Site's Systems as Modules](#u4--your-systems-as-spokes) | the kinds of module, the ones that exist, and what their contracts mean to a site |
| [U5 The Plant Floor](#u5--the-plant-floor) | tags, alarms, writes, changeover, the three layers of control above the PLC |
| [U6 Context, Products, Decisions](#u6--context-products-and-decisions) | why "area" means one thing, where figures come from, recording a decision |
| [U7 Governance for Users](#u7--governance-for-users) | what "approved" means and why nothing changes silently |
| [U8 Screens](#u8--screens) | what operators will look at, how a site builds its own screens and integrations, and what exists today |
| [U9 Identity, Roles, Credentials](#u9--identity-roles-and-credentials) | who may do what |
| [U10 One Clock](#u10--one-clock) | why every timestamp must agree, how Forge keeps it so, what an operator sees and does when a clock is wrong |
| [U11 Operations](#u11--operations) | how a site is run, backed up and upgraded |
| [U12 Where to Go Next](#u12--where-to-go-next) | documents, asking for a change, returning to the fork |

note:
- The dev path (F1–F11) covers the same system for engineers. Nothing here depends on it.

---

## What Forge Is, in One Paragraph

Forge sits between everything a plant runs on and the people who need to decide from its data. Every part of it is a **module** attached to one **hub**. Some modules are Forge's own software for a business function: manufacturing execution, the warehouse, maintenance, the network, the historian. Some are **integration modules**, each connecting one outside product the site keeps, such as its ERP. One talks to the plant floor. Every value that crosses into the hub is checked, stamped with the hub's clock, and tagged with the **context** it belongs to: which site, area and equipment, which lot and work order, which shift and operator, which operating mode. From those records the hub builds **data products** whose figures carry their sources and a stated quality, renders the screens people use from declared contracts, and records the decisions taken on them. A site can keep its existing software and connect it through an integration module, or replace it with a Forge module, one at a time.

The goal: Forge is first and foremost a manufacturing sector solution for properly deployed digital infrastructure. Its primary objective (the owner, 2026-12-02) is the digital infrastructure that measurably raises the likelihood of better decisions at every level of the business: data is reliably collected, governed, stored, curated and served, in the order things happened, from the systems that produce it to the systems that ask for it, with room to take in new technology quickly. Three things follow from it. Every figure Forge shows says how good its inputs were. Nothing is dropped and nothing is silently trusted. A new kind of equipment or worker joins as a module, without Forge being rebuilt.

note:
- `docs/VISION.md` §1 in plain words. "Hub" is the Forge server for a site or an area; a "module" is anything attached to it. Older pages say "spoke" or "adapter" for the same thing.

---

## The Problems It Solves

| What a plant lives with today | What Forge does about it |
|---|---|
| A dozen systems, each with its own identifiers, units and clocks; four screens open to answer one question | every system speaks one contract to the hub; every record is one shape with context attached, so the answer is one query |
| A number on a dashboard that nobody can trace or trust | every figure carries where it came from, what was done to it and the quality it is held to |
| Setpoints written from a screen with no role check, no confirmation, no record | every write passes a defense chain in the core: validation, review, interlocks, authorization, read-back, audit |
| Each application with its own screens, its own alarm banner, its own mobile story | one rendering layer draws every screen from a declared contract, on desktop HMI, desktop, web and mobile |
| Passwords in config files; "admin or not" | the hub issues credentials and roles are scoped to what a person does, where |
| A site that stops when the link to headquarters drops | each site hub keeps working on its own; audit flows up when the link returns |
| A contract between two systems changed quietly in a commit nobody read | every contract is hashed; only the owner approves a change; an unapproved change fails before it ships |
| Data lost whenever a network link drops | every module keeps what it could not send and delivers it, in order, when the link returns |
| Software that fits the vendor's idea of a plant, not the plant's own | each installation is built out for its own plant in the Forge designer, inside rules that keep it safe and consistent |

note:
- `docs/VISION.md` §2 (P-1 to P-12) in the end-user's terms.

---

## What Forge Is Not

- **Not a PLC programming environment.** It reads and writes PLCs through OPC-UA; ladder logic and function blocks stay in the vendor tools.
- **Not an ERP, accounting or HR system.** It integrates them as spokes and may host a management module beside them; it does not replace the ledger.
- **Not a cloud service.** It is enterprise software installed per site and per enterprise, with local models for its own tooling.
- **Not a general dashboarding product.** forge-display renders Forge modules; it is not a UI framework for third parties.
- **Not a fixed product.** Manufacturing differs from plant to plant, so Forge is a framework: every installation is a build-out for one facility, site or enterprise (U8).

note:
- `docs/VISION.md` §5.

---

<!-- .slide: id="u2--how-data-flows" -->

# U2 · How Data Flows

**Nav**: [← U1](#end-user-path) · [⇤ TOC](#table-of-contents) · [⇅ Landing fork](#landing-fork) · [U3 →](#u3--the-hub-you-run)

```mermaid
flowchart LR
  P["The plant<br/>PLCs and devices · outside products the site keeps (ERP …)"] --> S["Modules<br/>Forge's own (MES, warehouse, maintenance …) · integration · plant floor"]
  S -- "one contract<br/>kept and re-sent if the link drops" --> H["Hub"]
  H --> C["Context attached<br/>site · area · equipment · lot · shift · operator · mode"]
  C --> ST["Stored<br/>time series · records · lineage"]
  ST --> DP["Data products<br/>figures with sources and quality"]
  DP --> SC["Screens and decisions<br/>rendered from contracts"]
```

1. A **module** produces records, from its own work or from the device or product it connects, and sends them to the hub; the hub can also ask a module for data on demand, backfill history, or send a command down.
2. The hub **checks** the module against its contract before it is allowed in, and checks every record.
3. The hub **stamps** when the record arrived with its own clock and measures how far the module's clock is from its own.
4. The record gets its **context**; what the source could not say (the area from the location, the lot from the active batch), the hub fills in. The shift is not written on the record: the site keeps a shift calendar, and the shift of a value is worked out from its time when a figure needs it, so correcting the calendar never rewrites history.
5. Records are **stored** in the store that fits them; the hub owns every database.
6. **Data products** are built from the records and feed screens, decisions and, where a site chooses, training data for its own models.

note:
- Honest: today the hub measures clock offsets and warns, and every connected system declares how it keeps time in its contract (2026-11-13); a plant-floor connection whose clock is off is corrected, one whose clock jumps is shown at once as a fault and its values marked with the reason, and one whose clock cannot be read is refused (FB-389, FB-420); since 2026-11-15 the hub also gives its time to every connected system and checks each one both ways; since 2026-11-17 the hub also refuses a whole connected system whose clock is wrong, or that does not report its clock, until the clock is right.

---

## When a Link Goes Down

Plant networks drop. Forge is designed so that a dropped link loses nothing and, just as important, does nothing unsafe when it comes back.

| What travels | Rule | Why |
|---|---|---|
| **Records** going up (readings, events, transactions) | never lost: the module keeps what it could not send and delivers it in order when the link returns; the hub ignores anything it already has | history must be complete |
| **Commands** going down: writes to a PLC or HMI tag that act on a running process (a setpoint, a start, a recipe write) | never kept: a command that cannot be delivered now is dropped and the sender is told; it also carries a time limit | a setpoint from two minutes ago must not arrive on a process that has moved on |
| **Business write-backs** going down (a transaction posted to the ERP, an order updated) | delivered and confirmed once and only once: kept while the link is down, never applied twice, no short time limit | a posting must not be lost or doubled, and a minor delay does no harm |

- After an outage, live data flows first and the backlog follows. Every record is placed by the time it happened, so late arrival does not scramble the picture. That is one reason Forge is strict about clocks (U10).
- A module that shuts down properly says goodbye; one that vanishes is noticed by the hub and reported as lost, with the message and alarm priority that module declared in advance. A module that restarts is recorded as a restart.
- If an outage lasts longer than a module can hold data for, the hub administrator has chosen beforehand what goes first: the oldest data, or the least important kind of data. Either way the loss is counted and shown, and audit records are never dropped.
- Links between hubs (area to site, site to headquarters) carry reports and history. They may be down for a while without affecting control: each hub and its modules keep running by themselves.

Where it stands: these rules were decided and signed by the owner on 2026-11-18. Today only the plant-floor module keeps unsent data; the rest is to be built.

note:
- `docs/decisions/transport-contract.md` in plain words.

---

## One Record Type

Every value that enters the hub is a **contextual record**:

| Part | Holds |
|---|---|
| the value | the number, text or state, its data type and units |
| the quality | good, bad or uncertain, carried with the value, never hidden; a value whose quality is missing or not one Forge knows is refused, never taken as good |
| the times | when it happened at the source, when the spoke sent it, when the hub received it; always UTC with its zone |
| the source | which spoke, which system, which tag or table, which version of the contract |
| the context | site, area, equipment, operating mode, lot, batch, recipe, work order, shift, operator, event |

Because every record has the same shape, "fermentation temperature of Cooker 01 during lot L-2026-0412 on the night shift" is a question the hub can answer without anyone mapping systems by hand.

- **Every code a record carries is one both sides agreed.** When a module connects, it and the hub agree which version of the contract they speak, and that version lists the codes a record may carry: its quality, and the reason a time is marked not reliable. A module does not send a record that holds a code outside that version; it counts it on its own status, by reason, with the last one. If such a record still reaches the hub, the hub refuses it, names why (`value-not-in-release`), stores nothing of it, and shows it on the module's health and the hub's record of refusals; the module then stops and waits for someone to look, because a module that breaks the agreement cannot be trusted to keep it. Holding such a record for later delivery is still to be built.

note:
- Two values can be joined only if the words mean the same thing everywhere; U6 explains how "area" is kept the same.

---

## One Clock

Forge exists so that people at every level decide from the same picture, and records from different sources only line up if their timestamps come from the same master time.

- The **highest hub is the time authority**; every hub governs the clocks of the modules and spokes attached to it; every spoke governs or measures the clocks of the systems behind it.
- Every stored timestamp is **UTC with its zone**; the hub stamps receipt with its own clock; the offset of every connected clock is measured and shown.
- A module or hub **outside tolerance is refused** by its hub: warnings are not a substitute for correction. Below the modules, a controller's clock is corrected and its values marked when their order cannot be told; only a clock that cannot be read is cut off.
- For a plant-floor tag, the time that counts is **when the value occurred at the device**, corrected to master time, never the poll time passed off as device time.

Where it stands: timestamps are UTC and receipt is stamped; offsets are measured and warned on; on the plant floor a tag's time is corrected to the master clock by the server's measured offset (OPC UA, since 2026-11-13), no time is ever invented, and every connected system declares how it keeps time in its contract. Since 2026-12-01 a plant-floor clock that is off is corrected, one set while it runs is shown as a fault with its values marked, and only one that cannot be read is cut off (three readings with no time cut it off, three with a time bring it back); since 2026-12-04 every value marked not reliable says why; the hub gives its time to every connected system and checks each one both ways (2026-11-15); a whole connected system is refused on the same rule since 2026-11-17.

note:
- The owner's principle of 2026-10-18; `docs/PRINCIPLES.md` §2. U10 explains why this matters to a plant and what an operator sees and does when a clock is wrong.

---

<!-- .slide: id="u3--the-hub-you-run" -->

# U3 · The Hub in Operation

**Nav**: [← U2](#u2--how-data-flows) · [⇤ TOC](#table-of-contents) · [⇅ Landing fork](#landing-fork) · [U4 →](#u4--your-systems-as-spokes)

What is running on a site hub, how to tell it is healthy, and the command line.

---

## What Is Running

| Component | Purpose |
|---|---|
| **forge-hub** | the hub itself: the REST API, the gRPC endpoint modules connect to, the plant-floor module, governance, the CLI |
| **PostgreSQL** | the hub's own tables, the data product catalogue, one schema per module |
| **TimescaleDB** | time series: every contextual record, kept once and read back by tag (FB-374) |
| **Neo4j** | lineage and topology |
| **Redis** | cache and sessions |
| **RabbitMQ** and the embedded **MQTT** broker | module events and plant-floor messaging |
| an **S3 object store** (RustFS as shipped), **Kafka** | documents, archives and audit exports; the enterprise bus for later |

Today this runs from **Docker Compose for development**; production is a Kubernetes deployment per hub, which is not built yet (U11).

Honest: the running hub itself writes only to TimescaleDB today, every record it receives. The PostgreSQL tables exist and the `forge db access` command keeps module access grants there, but the hub keeps its module registry, data products, lineage, schemas and equipment in memory, so they are lost at a restart (FB-392). Neo4j, Redis, RabbitMQ and Kafka are started and their health is checked; nothing writes to them yet (FB-446 for RabbitMQ). The embedded MQTT broker carries forge-ot's messages.

The development stack also carries a sample site: one simulated packaging machine whose state, counts and planned-production signal follow a fixed ten-minute schedule. The right value at any moment is known from that schedule, so Forge can be checked against it at every step. It is a test tool and is not part of an installation. The machine's readings now travel from the plant-floor module to the hub over the same link every module uses, and are held back, not lost, while the hub cannot be reached. When comms return, what waited is sent first, in the order it was read and with the times it was read, and the module says throughout whether it can reach its hub and why not.

note:
- `deploy/docker/docker-compose.yml`; the hub image is built from the locked dependency set.

---

## Is It Healthy?

```bash
forge health                 # every component's state and cause; exits non-zero unless all are ok
curl http://<hub>/v1/health  # every component: postgres, timescaledb, neo4j, redis, kafka, rabbitmq, object-store
curl http://<hub>/readyz     # ready to serve?
forge adapter list            # which modules are registered, and whether each is admitted
forge adapter admission       # what the hub admitted and refused, by cause and by module
forge adapter status <module> # one module's state, including its clock offset
```

- A module's health report includes how far its clock is from the hub's, and every refusal with its cause; the hub's ingest statistics show offsets per link.
- Nothing fails quietly: a module that has been refused shows as degraded with the reason, on the status, the health and the command line. That includes a module refused because a record it sent carried a code outside the contract version it agreed (`value-not-in-release`); its own status shows the records it held back for that reason.
- A component that stops answering is reported unreachable within three seconds. It does not slow the answer about the others, and it cannot take the hub down with it.
- `forge health` lists every component with its state and the reason, and says the platform is healthy only when every one is ok. An answer from the hub is not, by itself, health.
- The observer (health, liveness, service-level objectives, backup status) exists as a package; its objectives and alerts are a planned framework (FOTS).

note:
- `GET /v1/ingest/stats` and OpenTelemetry metrics `forge.clock.offset` and `forge.clock.out_of_tolerance` carry the clock picture.

---

## The Command Line

| Command | Does |
|---|---|
| `forge version`, `forge health` | the version; every component's health. A developer starts the stack from `deploy/docker`; a site is stood up by the installer of D-24, which is not built yet |
| `forge adapter list`, `forge adapter status <id>`, `forge adapter admission` | registered modules, their state and whether each is admitted; what the hub refused, by cause |
| `forge governance specs [--pending]` | every contract's approval state; what awaits the owner |
| `forge archive list`, `forge archive show <id>` | documents retired from the repository: what each was for, what replaced it, and its last version read from the history (the old text is not kept in the tree, so it cannot be mistaken for current) |
| `forge governance run <framework> <spec>` | run one contract's checks |
| `forge migrate up`, `status`, `down` | apply, show or roll back database migrations |
| `forge db access grant / revoke / list / issue` | give a module access to a schema and hand it a credential, printed once |

note:
- Approving a contract (`forge governance approve`) is the owner's command alone (U7).

---

<!-- .slide: id="u4--your-systems-as-spokes" -->

# U4 · A Site's Systems as Modules

**Nav**: [← U3](#u3--the-hub-you-run) · [⇤ TOC](#table-of-contents) · [⇅ Landing fork](#landing-fork) · [U5 →](#u5--the-plant-floor)

The kinds of module, which ones exist, and what the contracts behind each one mean to the people who depend on it.

---

## The Modules

| Kind | What it is | Named |
|---|---|---|
| **Management** | Forge's own software for a business function | `forge-<service>` |
| **Integration** | connects one outside product the site keeps; the only place that product is talked to | `forge-integ-<function>-<product>` |
| **Plant floor** | talks to PLCs and devices | `forge-ot` |
| **Display** | draws every screen | `forge-display` |

| Module | Kind | What it covers |
|---|---|---|
| forge-mes | management | manufacturing execution: orders, batches, recipes, changeover, audit (the interim bridge today) |
| forge-wms | management | the warehouse: inventory, movements, receipts |
| forge-cmms | management | maintenance: equipment, work orders, maintenance events |
| forge-nms | management | the plant network's topology and health |
| forge-ims | management | inventory management |
| forge-historian | management | process history: one time-series store, trends users build and save, export |
| forge-scanner | management | barcode scans as events |
| forge-integ-erp-netsuite | integration | an ERP product: master data, orders, finance |
| forge-ot | plant floor | tags, alarms, control writes, scripting |

- **Honest:** the management modules are at an early stage. Today each one is the agreed shape of its data, held in the hub; the working software and its screens are to be built, after forge-display (U8).
- Every module also has a short name, its **alias** (`wms`, `cmms`, `ot`), and a **function**, the service it performs, chosen from one approved list so that two modules never name the same service differently.
- A site that keeps a vendor's control-room software can run it in parallel behind a bridge while the plant-floor module proves it gives the same answers.

note:
- `forge-core/docs/fxts/FMTS.md` lists every module with its state. Integration modules for other products are built at the site, in the designer (U8).

---

## What a Contract Means to a Site

Each module has two contracts. Its **data contract** (FACTS) says what it is, what it is allowed to do (read, be written to, backfill, subscribe), what data it provides, how each field maps to Forge context, how it keeps time, and what happens on errors. Its **module contract** (FMTS) says what every module must do before a hub lets it in: speak to the hub in the one agreed way, keep time with the hub and stop when its clock is wrong, hold no passwords or databases of its own, ship no screens of its own, declare its roles.

- **The spec is the contract.** If the module does not match its data contract, it cannot connect.
- **A module is tested before it reaches a site**: it is run against a test hub with its clock set wrong, to prove that it stops and says why.
- **An exception is written down.** Where a module cannot yet meet a requirement, the gap is named in its contract with the reason, approved by the owner, and reported on every check.
- **Approval state** is visible: `forge governance specs` shows whether each contract is approved by the owner, pending review after a change, or modified without review. A contract the hash form refuses is listed too, as `refused` with the cause; it is never left out.
- **A change on either side fails the gate before it fails production.** If a vendor upgrade changes the data a system sends, the contract check catches it in the hub, not on the floor.

| Contract | State today |
|---|---|
| the nine data contracts | all approved by the owner |
| the nine module contracts | eight approved; the interim MES bridge's is not, and the owner has accepted that the bridge will be refused once the hub checks approval at the door, until it is replaced or retired |
| the contract versions a module and its hub agree | two, both approved: 1.0.0, and 1.1.0, which adds the reason `value-not-in-release` to the list of refusals (approved on 2026-12-17) |
| forge-ot's data contract | approved by the owner on 2026-11-23; it passes every check |

note:
- "Approved" means the owner approved this exact content. A contract goes back to pending whenever its content changes (a person or an AI agent re-stamps it) and the owner re-approves; "pending" does not mean broken.

---

<!-- .slide: id="u5--the-plant-floor" -->

# U5 · The Plant Floor

**Nav**: [← U4](#u4--your-systems-as-spokes) · [⇤ TOC](#table-of-contents) · [⇅ Landing fork](#landing-fork) · [U6 →](#u6--context-products-and-decisions)

Tags, alarms, writes and changeover: how Forge reaches equipment, and why a screen can ask for a write but never make one.

---

## Tags

- A **tag** is a named value from the floor: a temperature, a valve state, a counter. Forge reads tags through OPC-UA and keeps them in a tag engine with six kinds of source, run together by one acquisition engine: direct reads, in-memory values, calculated expressions, SQL queries, virtual and derived values, and events. Each value a controller publishes reaches the tag engine in the order it arrived; one that cannot be delivered is counted and shown on the connection's health with its cause, never dropped in silence.
- Every tag value carries a **quality**: good, bad or uncertain; a bad value is shown as bad, never as a plausible number.
- Tags carry **context**: the equipment and area they belong to, the lot and operating mode at the time.
- Tag paths are normalised across OPC-UA, Ignition and Forge, so a tag keeps its identity through a migration.

note:
- Honest: since 2026-11-13 a tag's source time on OPC UA is corrected to the master clock by the server's measured offset, with the stamp as sent and the offset kept on the record, and a value without a time is refused rather than given the poll time. Since 2026-12-01 a device whose clock is off is corrected, one whose clock is set while it runs is shown as a fault with its values marked, and only one whose clock cannot be read for three readings in a row stops delivering until three readings bring a time, and says so (FB-389). Since 2026-12-04 every value marked not reliable says why (FB-420).

---

## Alarms

```mermaid
stateDiagram-v2
  Normal --> Active_unacknowledged: condition becomes true
  Active_unacknowledged --> Active_acknowledged: an operator acknowledges
  Active_acknowledged --> Normal: condition clears
  Active_unacknowledged --> Cleared_unacknowledged: condition clears first
  Cleared_unacknowledged --> Normal: an operator acknowledges
  Active_unacknowledged --> Shelved: an operator shelves it for a limited time
  Shelved --> Active_unacknowledged: the time ends, or an operator ends it
```

- Alarms follow the **ISA-18.2** standard: the states above plus "suppressed by design" and "out of service"; nine alarm types (high, high-high, low, low-low, digital, rate of change, quality, communication, custom).
- Every alarm event is journaled; active alarms and history are available to screens and to other systems: an alarm can publish to the plant message bus, and a maintenance alarm can **open a CMMS work order automatically**.
- An alarm that is shelved, suppressed or out of service stays one alarm and stays put away while its condition clears and returns; it comes back in the state its condition is in when it is taken back. An event is journaled when an alarm changes, not for every repeated reading.
- A shelve is for a limited time. The operator gives a whole number of minutes, from one up to the site's limit (eight hours unless the site sets another), and a request outside that is refused with the reason. At the end the alarm returns by itself, in the state its condition is in then, and the journal names the module as the one that ended it. The end is shown with the alarm. A shelve never lasts past the time shown or past the duration asked, even when the server's clock is corrected in between.
- Alarming is built and checked as a part of Forge's foundation, shared by the hub and the modules. The hub runs an alarm engine where alarms can be listed and acknowledged, but nothing raises an alarm in it yet, and no running forge-ot evaluates one: one alarm pipeline in each hub comes first after the line (FB-115, FB-432). Alarms and their history are kept in memory and are lost at a restart (FB-370).
- How alarms look (colours, sounds, priority) is the screen layer's job from a declared contract, the same on every screen.

note:
- The engine, its state machine and models are `forge-core/src/python/forge_core/alarming` (shared by the hub and the modules since FB-420); the detector and the integrations are `forge-modules/forge-ot/src/python/forge_ot/alarming`; presentation follows ISA-101 in forge-display when it exists.

---

## Writing to Equipment · From the Operator Seat

```mermaid
sequenceDiagram
  participant O as Operator (screen)
  participant H as Forge core (OT module)
  participant P as PLC
  O->>H: request a write (tag, value)
  H->>H: validate type, range, writability
  H-->>O: for a reviewed tag: current value + a single-use token
  O->>H: commit with the token and a reason code
  H->>H: interlocks · role for this area and tag
  H->>P: write
  P-->>H: read back the value
  H->>H: audit record (who, what, interlock result, read-back)
  H-->>O: confirmed, or rejected with the reason
```

- **A screen asks; the core decides.** No path exists from any interface to a PLC that does not pass validation, review, interlocks, authorization, write with read-back, and audit.
- Some tags require **two-step review**: the core shows the operator the current value and issues a one-time token; the commit must present the token and a reason from the site's own list.
- **Interlocks** block writes when a condition is unsafe; only an administrator can bypass one, with a reason that is recorded.
- Every write is **reconstructible from the audit log**: who, what, when, which interlocks were evaluated, what the equipment read back.
- **Whether a person may write depends on their role, not on the device.** An operator with the right role can act from the control room, a laptop or a tablet carried onto the floor. Every write, from anywhere, goes through the same checks and is recorded with who made it and from what kind of screen. A site can switch writes off for a kind of screen if it chooses to.

note:
- Multi-party approval (two people) for certain writes is designed; the role model it needs is signed (D-1, 2026-11-03) and is built as the security framework (D-21, D-22; FB-075, FB-293).

---

## Changeover

- The OT module runs the **MES changeover** sequence: the recipe from the manufacturing system becomes a batch of PLC writes, each through the defense chain, driven by the CIP runner against the PLC.
- Operators confirm start, retry a recipe, resume or restart a connection through hub endpoints that require the right scope; the hub user is recorded as the actor on the MES write, the audit record and the events.
- Vendor SCADA can run in **parallel** during a migration: the bridge polls the vendor system and the dual-write validator proves the two agree before a cut-over.

note:
- Today the manufacturing system on the other side is the interim MES bridge; the Go forge-mes module takes over the changeover later.

---

## Three Layers of Control Above the PLC

| Layer | What it does | Who or what acts |
|---|---|---|
| **PC-L1** | the PID control the PLC runs today; it stays in the PLC | the controls engineer; the PLC |
| **PC-L2** | model-predictive control for the complex loops: holds them steady and acts on a disturbance before it shows in the process; improves its own model and tuning under rules the site sets | the MPC Supervisor, a Forge module, writing through the same defense chain as every other write |
| **PC-L3** | expert agents that learn all the processes of an area and work on the whole toward stated goals (for example, 130,000 barrels a year into the warehouses); every number they use comes from a deterministic tool, so it can be checked | the agents, acting only through PC-L2 |

What never changes, whatever is switched on:

- **An operator can always take over.** A loop leaves MPC mode from the plant's own HMI, immediately, with Forge up or down.
- **Nothing writes to a safety system, and nothing bypasses an interlock.** The PLC clamps every value the upper layers write.
- **No layer writes PLC code.** It can recommend; an engineer decides.
- **Everything starts Off.** Each kind of automatic change begins as a proposal a person approves; it earns autonomy only after it has proved itself for a period the site defines, against figures the site enters, and it loses that autonomy by itself if its record slips. If PC-L2 goes offline, PC-L3 can only write recommendations.

Where it stands: the owner decided the framework on 2026-11-13; nothing of it is built yet, and nothing will be before its specifications are written.

note:
- `docs/decisions/process-control-framework.md` in plain words: the layers (F-1), the invariants (H-1 to H-8), the autonomy model (AU-1 to AU-16). One vocabulary serves PID and MPC: PV, SP, MV and DV; "CV" is not used.

---

<!-- .slide: id="u6--context-products-and-decisions" -->

# U6 · Context, Products and Decisions

**Nav**: [← U5](#u5--the-plant-floor) · [⇤ TOC](#table-of-contents) · [⇅ Landing fork](#landing-fork) · [U7 →](#u7--governance-for-users)

Why "area" means one thing everywhere, where a figure comes from, and how a decision is recorded so its cost can be learned.

---

## Context · Why Area Means One Thing

- A value like `TIT_2010 = 61.2` is useless until it is known to be Cooker 01's temperature, in the Granary area, during lot L-2026-0412, on the night shift, in Cooking mode. Historians store values; context used to live in people's heads.
- In Forge, context is **declared per spoke** (which source field is the equipment, which is the lot) and **defined once** for the whole platform in a manufacturing entity catalogue following the ISA-95 hierarchy: enterprise, site, area, line, cell, equipment; material items, lots, production orders.
- The hub **enriches** what the source cannot say: the shift from the timestamp, the area from the location, the lot from the active batch.
- A record missing required context is not stored silently; what is required is declared per spoke and checked by its contract. Today such a record is stored and counted on the hub's ingest account (FB-465); forge-ot's records carry all three fields its contract requires.

note:
- `forge-core/docs/manufacturing-entity-catalog.md`; the Context Engine serves the vocabulary under `/v1/context`.

---

## Data Products · Where a Figure Comes From

| A data product has | So that |
|---|---|
| a **version** | consumers know which definition they are reading |
| a **quality objective** | "good" is stated, and shown beside every figure |
| **lineage** | each figure traces back through each transformation to the raw records |
| a **curation recipe** | the hub builds and runs the same pipeline on every new record |
| an **owner** and a status | somebody answers for it; draft, published, deprecated |

Normalisation happens before comparison: units are converted, time is aligned, and a comparison declares its basis or says "unnormalised". Aggregate views link to the segmented views beneath them, so a trend cannot hide the operating condition that explains it.

note:
- `docs/VISION.md` P-3; the research basis on decision error is `docs/PRINCIPLES.md` §4.

---

## Recording a Decision

A confidently wrong decision costs more than the data problem that caused it, and its cost is spread across many shifts and units. Forge treats the decision as a record.

For significant decisions (capital allocation, process changes, root-cause conclusions, vendor selection, quality dispositions) the system records a minimum frame: what is being decided and why now; the current hypothesis with evidence links; **challenging evidence, required**; alternative hypotheses; key assumptions with a confidence; missing information; risk if wrong; opportunity if right; existing controls and **evidence they work, required**; a reassessment trigger; and a named owner.

- Every assumption is tracked; new data that contradicts one alerts its owner and the owners of every decision that relied on it.
- Outcomes are observed against the decision, so what was known, what was decided and what happened can be replayed.

Where it stands: the decision and assumption models exist in the hub; the decision-support workflow around them is not built yet.

note:
- `docs/PRINCIPLES.md` §4; `docs/VISION.md` P-9.

---

<!-- .slide: id="u7--governance-for-users" -->

# U7 · Governance for Users

**Nav**: [← U6](#u6--context-products-and-decisions) · [⇤ TOC](#table-of-contents) · [⇅ Landing fork](#landing-fork) · [U8 →](#u8--screens)

What "approved" means, why nothing changes silently, and the owner's role.

---

## Contracts, Not Promises

- Every interface in Forge is a **specification**: what a module may do and must do, what a hub route returns, what a screen shows and which action needs which role, how transport is secured.
- The same goes for **anything done more than once**: if it is repeatable, it has a specification and is built to it.
- The specification is checked by a **runner** and enforced as a **gate**: a change that breaks a contract is stopped before it is merged, not discovered on the floor.
- Specifications are **hashed**. Each carries its hash, its state and a history of who or what changed it.
- The **form** a specification must take (its schema) is versioned and hashed too. A released version is never changed; a change is a new version that the owner approves, and every specification records the version it was approved against.

| State | Meaning |
|---|---|
| `approved` | the owner approved this exact content |
| `pending_review` | the content was changed (by a person or an AI agent) and re-stamped; it awaits the owner |
| `modified` | the content no longer matches its hash; nothing trusts it until it is stamped and approved |
| `reverted` | rolled back to a previous approved hash |

- **Only the owner approves** the platform's own contracts. AI coding agents working on the platform can propose and stamp; they can never approve, and a contract whose hash does not match, or that is not approved, fails its check.
- **At a site, approval belongs to a role on its hub.** What the site's people build in the designer is approved by whoever holds that role on that hub; a second hub may have a different approver.

note:
- `forge-core/docs/fxts/README.md` and `docs/PRINCIPLES.md` §3; the command is `forge governance specs --pending`.

---

## Why This Matters to a Site

- A module whose contract was relaxed without approval **cannot register**.
- **What a site builds is safe by construction.** A person building a screen or an integration in the designer can only use what the specifications allow. Changing a specification itself takes a hub admin, a developer or the super admin; anything beyond is a request that Forge support reviews.
- A route that stopped returning what its contract says **fails the build**.
- A screen that tries to write from a profile that may not **fails the view contract**.
- The platform's own engineering is governed the same way: one item per change, every finding recorded, documents current before every change ships, owner-only approvals, and a governed memory for the AI agents that work on the code.

note:
- Problem P-7 in `docs/VISION.md`: the more AI assistance a team uses, the more the contracts must be machine-enforced.

---

<!-- .slide: id="u8--screens" -->

# U8 · Screens

**Nav**: [← U7](#u7--governance-for-users) · [⇤ TOC](#table-of-contents) · [⇅ Landing fork](#landing-fork) · [U9 →](#u9--identity-roles-and-credentials)

What operators will look at, and what exists today.

---

## One Renderer, Four Kinds of Screen

In the finished system no module ships its own screens. A module **describes** what it has (points with units and ranges, alarms, actions with the role and confirmation each needs, surfaces) and **forge-display** renders it on four profiles:

| Profile | Rate | For |
|---|---|---|
| desktop HMI | 20 Hz | the control room, a kiosk |
| desktop app | 10 Hz | an installed application |
| web | 4 Hz | a browser |
| mobile | 1 Hz | a phone or tablet |

What a person may do on any of them, writing a value or shelving an alarm included, follows their role. A site can switch writes or alarm operations off for one kind of screen, for example no writes from phones.

- **Any number of people can watch and operate the same process at once**: three control rooms, a lab technician and a supervisor are five clients of the same screens. What each may do follows their own sign-in and role.
- A module may make a screen stricter than the baseline, never looser.
- Stale values are marked, bad quality is shown, alarms are annunciated and styled by one standard (ISA-101), and every action shows its result with the audit confirmation.

note:
- `docs/VISION.md` P-8 and §3.4; the contract is FVTS.

---

## Built for Each Plant · The Designer

No two plants are alike, so Forge does not ship one fixed set of screens and connections. forge-display has a **design mode**, the Forge designer, where a site's own people build what the site needs.

| What is built | How |
|---|---|
| **Screens** | drag and drop components and bind them to the site's data; each component is governed by a specification, so a screen cannot do what its kind of screen may not |
| **An integration module** for a product the site runs | wire ready-made blocks into a flow (read from the product, transform, map to Forge context, send to the hub), with small scripts where the blocks do not reach |

- A build is **tested** against sample data or the real product; nothing it produces reaches the hub's stores while it is a test.
- It goes live only when it passes the same checks as every module and **an approver on the site's hub** promotes that exact version. Going back is promoting the previous version. All of it is recorded.
- Passwords for the outside product are entered once in a central place and never appear in a flow or a script.

Where it stands: decided and signed by the owner on 2026-11-18; not built. It follows forge-display itself.

note:
- `docs/decisions/integration-module-builder.md` in plain words.

---

## What Exists Today · Honest

- **forge-display does not exist yet.** Its design was signed by the owner on 2026-11-20: one web client for the screens operators use, the designer a site builds with, and the hub's own configuration and administration screens (status, modules, governance, users and roles). What exists today is its contract with the modules and the checker for it, the specifications of twelve standard components, and the hub's four screens laid out and approved. Its first live screen, a machine's state, counts and OEE with how good the inputs were, comes once the first figure exists (the order of work since 2026-12-02).
- The manufacturing system's screens today are the **interim MES bridge's** own web frontend, imported with it; they will be retired when forge-display renders the MES surfaces.
- Plant-floor screens today are the vendor's where a site keeps them; the plant-floor module serves the data behind them and its REST interfaces.

note:
- forge-display is the first module completed; its first screen is the line's step 6, and the hub's own screens follow it.

---

<!-- .slide: id="u9--identity-roles-and-credentials" -->

# U9 · Identity, Roles and Credentials

**Nav**: [← U8](#u8--screens) · [⇤ TOC](#table-of-contents) · [⇅ Landing fork](#landing-fork) · [U10 →](#u10--one-clock)

Who may do what, where, and how systems get their credentials.

---

## Identity and Roles

- **Each installation chooses how people sign in** (single sign-on with OpenID Connect, local accounts, LDAP or Active Directory, SAML), and **Forge decides what a signed-in identity may do**.
- **Roles are scoped**: a role says what a person may do in which area, on which equipment, in which module. "Operators in the distillery may acknowledge alarms there and see nothing from the ERP" is a configuration, not a program.
- Roles **constrain what a person can read** as well as what they can do.
- **Separation of duties** is evaluated by the hub: two-step review on a write, an interlock bypass with a recorded reason, approvals.
- In a multi-site enterprise, roles are assigned at the managing hub and inherited by sites; a site keeps verifying sign-ins while the link to headquarters is down.
- **Each hub is independent in who may do what on it.** The approver on one area hub may not be the approver on the next. One **super admin** has full access to every hub in the enterprise.

Where it stands: the role model is decided and signed (2026-11-03), and the security framework that builds it is signed (D-21, 2026-11-24); of it only the offline half of the first step is built (`forge_core.trust`: the certificate profile, the issuer, the verifier in Python and in Go, and the anchor's form), and the first part of signed approvals: the forms of a signed approval and the check of a security-key signature, in Python and in Go (FB-485). The design of that first step is signed as D-23 (2026-11-25): the trust anchor changes only with two of the owner's three security keys, every key is generated on its device and attested, and a person's security key is enrolled only on a request that approvers sign, checked against an allow-list of security-key models. How a site installs and reaches those devices is signed as D-24 (2026-11-25): everything a site runs comes from a numbered release that names every image by digest, the installer stands up forge-core and the top hub, every site is installed through forge-core one layer at a time, and each service that signs asks a signer container beside it, the only holder of its device, for a typed act it is permitted. The hub's authentication is off by default in development, and it says so on `/v1/info` and `/readyz`; its flag is read by the one boolean rule, so `1`, `yes` and `on` mean on and an unclear value stops the hub at start; tokens must name their expiry, issuer and audience; and no wildcard grant reaches a hard-limited permission such as an interlock bypass or an approval (FB-291). Scoped roles on every route are not yet enforced (FB-075; D-21's step 2). How machine and process state is governed is signed as D-25 (2026-11-28): one framework, FSMTS, in which a state model is released data, a binding says which models a kind of equipment or process carries and who owns each state, and a coupling holds the rules between two; a PLC owns the states it must keep correct alone, Forge observes them, and another level only requests a change. None of it is built yet (FB-337 to FB-350).

note:
- `docs/decisions/roles.md` (R-1 … R-19, signed 2026-11-03); `docs/WHERE-WE-ARE.md` §3.10.

---

## Credentials

- **The hub owns the databases.** A module never carries a database password it created itself: the hub grants a module access to its own schema and hands it a credential that is **printed once and never stored**; re-issuing rotates it.
- Hub ↔ module traffic can be encrypted both ways with certificates, and each module has its own token. In production this will be required, not optional (decided 2026-11-18 and in the security framework of 2026-11-24, not built).
- Passwords for outside products will live in one central credential module, **forge-creds**: entered once, used by name, never shown again. Its first form, the certificate authority that gives every hub and module its own certificate, is designed (2026-11-24 and 25) and partly built; how it holds and hands over passwords for outside products is not designed yet (FB-142).
- Every grant, every issued credential and every refusal is in the hub's access audit.

note:
- `forge db access` in U3; the design is `forge-hub/docs/database-orchestration-framework.md`.

---

<!-- .slide: id="u10--one-clock" -->

# U10 · One Clock: Why Every Timestamp Must Agree

**Nav**: [← U9](#u9--identity-roles-and-credentials) · [⇤ TOC](#table-of-contents) · [⇅ Landing fork](#landing-fork) · [U11 →](#u11--operations)

Why Forge insists that every clock in a plant agrees, what it does about it, and what an operator sees and does when one does not.

---

## Why It Matters

Every question asked of plant data has a "when" in it.

- **What happened first?** If the PLC's clock and the MES server's clock are two seconds apart, the record can show a valve opening before anyone commanded it.
- **What was the reading at that moment?** A lab sample, a lot transfer and a temperature only line up if all three were stamped by clocks that agree.
- **Is this figure current?** A system whose clock runs behind makes fresh data look old; one that runs ahead makes old data look fresh.
- **Does the record hold up?** A batch record or an audit trail is evidence only if its order does not depend on which machine wrote each line.

Nothing breaks loudly when clocks drift apart. The screens keep working and the numbers are quietly wrong. That is why Forge treats time as a rule, not a setting.

note:
- The owner's principle of 2026-10-18: records from different sources only reconcile if their timestamps come from the same master time, and a warning is not a substitute for correction.

---

## How Forge Keeps One Clock

```mermaid
flowchart TD
  R["One time reference<br/>for the whole enterprise"] --> H["The hub<br/>the master clock for everything attached to it"]
  H --> S["Connected systems<br/>MES, warehouse, maintenance, the plant-floor module"]
  S --> D["Servers and PLCs<br/>clocks checked, times corrected"]
  D -. "a clock that jumps" .-> M["data kept and marked;<br/>shown as a fault until fixed"]
  D -. "a clock that cannot be read" .-> X["cut off until it can be read"]
```

| Who | Does what |
|---|---|
| The site's network (IT and controls) | keeps every server and PLC in step with one reference, using the standard time services (NTP, or PTP where the devices support it). Forge does not set clocks. |
| The top hub | is the master clock for everything below it; each hub looks after the clocks of what is attached to it |
| Every connected system | states in its contract how it keeps time and how close it must be: within 10 ms on the site network, 100 ms between sites |
| The hub, with every connected system | exchanges time on every contact, so each system knows how far its clock is from the hub's, and the hub knows too |
| Forge, on every record | stamps arrival with the hub's own clock, in UTC, and never makes up a time for a value that arrived without one |
| Forge, on the plant floor | reads each controller's clock once a second, corrects each value's time to master time, says how sure that time is, and keeps the original time and the correction on the record |
| Forge, when a plant-floor clock jumps | keeps every value, marks the ones whose order cannot be told for certain, shows the fault at once and says why (the alarm comes with the alarm pipeline, FB-432); nothing stops |
| Forge, when a clock cannot be read | cuts that plant-floor connection off after three readings in a row bring no time, says why, and reconnects it after three good readings; the hub does the same to a whole connected system whose clock is wrong |

- A planned stop and start of a hub leaves no second copy of what a machine last said: the hub recognises a value it already holds and stores only what changed meanwhile.
- Every value says which machine it comes from, in which area, at which site. A plant states this once: each tag is given its machine and its area, and the module its site. A tag that is given none is refused when it is loaded, and the module says which tag and why; it is never guessed from the tag's name.
- A site keeps its **shift calendar** as its own data: the shifts of a week in local time, the dates a different pattern takes over, and the exceptions (a holiday, a shift that started early). Each change is a new version. The hub can be asked which shift a moment falls in, and answers with the shift, its date and the calendar version it used. A value recorded within a second of a shift change is not put in either shift as if that were certain: the answer names both.
- A hub is to run as an active and a standby replica, so that operators keep their screens, alarms and commands when one machine fails: the other serves within 10 seconds, an upgrade is a switchover and not a stop, and only a scheduled stop of both interrupts them. It is signed and not built. Today a hub is one process, and a stop of it is a stop of forge-ot too.
- The aim is never to lose data, and always to know when its order cannot be told. Every value stored as not reliable says why, in one of ten fixed reasons (its clock moved between two readings, it was stamped before the clock was first read, it was let go because the clock could not be read, and seven more), and the hub's status counts such values by plant-floor module, clock and reason, saying beside the count that nothing alerts on them yet; an alarm and a follow-up issue for each come with the hub's alarm pipeline, after the first figure and the first screen (FB-420, deferred). A clock that is off but steady, by a second or by an hour, is simply corrected. A clock that jumps leaves its data kept and marked until it is fixed; the values stamped around the jump are kept at a time up to half the jump from when they happened, so a read by time can misplace them until that is corrected (FB-470, placed right after the first figure). Only a clock that cannot be read at all leaves nothing to correct by.
- "Cut off" means nothing is collected from that connection, or accepted from that system, and nothing is written to it until its clock can be read again.

note:
- `docs/decisions/one-clock-ot-source-time.md` (signed 2026-11-03) in plain words; the site requirement and a checklist for a new site are `forge-hub/docs/clock-discipline.md`.

---

## What Is Seen and What Is Done

A controller whose clock is simply off, by a second or by an hour, is not a fault. Its difference is noted, every time is corrected, and its data is reliable.

When a controller's clock is set, or jumps, while it runs:

- **The operator is told at once.** The connection shows `WIDE` with how far the clock moved and since when, and the plant-floor module's health turns degraded and names the connection. A high-priority alarm joins them once the hub's alarm pipeline exists (FB-432).
- **Nothing stops.** Values keep arriving, corrected. The ones made around the jump, whose order against other machines cannot be told for certain, are marked so. Writes go through, and their record notes the state of the clock. Interlocks protect as usual.
- **It clears by itself** when two readings agree again, usually a second later. A clock that keeps jumping, a failing time service for example, stays in fault until the time service is fixed.

When a controller's clock cannot be read at all:

- **The operator is told at once.** The connection shows `UNREADABLE` with the reason, and the plant-floor module's health turns degraded and names the connection. A high-priority alarm joins them once the hub's alarm pipeline exists (FB-432).
- **Its values stop arriving and writes to it are refused.** Every other connection carries on. The values that were already waiting are kept and marked. A safety check that depends on a value from that controller refuses the writes it protects, wherever they go.
- **Fix the clock, not Forge.** Ask whoever looks after that server or PLC to restore its time service. Restarting the connection does not help and is refused, with the reason.
- **It comes back by itself.** After three readings in a row with a time the connection resumes and the health returns to normal.
- An engineer can change how often a connection's clock is read while it runs, from once a second upward. The reading cannot be switched off.

A whole connected system (the MES, for example) is held by the hub to the rule of three: three checks in a row that are not good (outside its class, with no report of its clock, or a mix of the two) cut it off. The hub shows the system as degraded with `CLOCK_OUT_OF_TOLERANCE`, or `CLOCK_UNREADABLE` when the system stopped reporting its clock, and it accepts nothing from it. A system that goes on sending but has stopped checking its clock against the hub is cut off the same way, about a minute and a half after its last check, also when it sends everything on one connection it never closes. Restarting the system does not bring it back, and neither does restarting the hub: the hub keeps its judgement in its database and reads it when it starts. Its server's clock has to be put right, and after three good checks the hub takes its data again. A hub that starts while its database cannot be reached takes no data from any system until it has read those judgements, and says so on its health page.

Where it is seen today: the hub's status pages and command line (U3). On the site's screens when forge-display exists (U8).

note:
- Honest: the hub runs an alarm service, but nothing raises an alarm in it yet (FB-115, FB-432); the status, the health and the log always carry the fault or the refusal.

---

## One Clock · Where It Stands

| In place | Since |
|---|---|
| Every stored time is UTC; the hub stamps arrival with its own clock | 2026-10-20 |
| Every connected clock is measured and shown; a drift raises a warning | 2026-10-20 |
| No time is ever made up for a value | 2026-11-13 |
| Plant-floor times corrected to master time (OPC UA) | 2026-11-13 |
| Every connected system declares how it keeps time | 2026-11-13 |
| A plant-floor clock that is off is corrected; one set while it runs is shown as a fault and its values marked; only one that cannot be read is cut off (this replaced the cut-off of 2026-11-15) | 2026-12-01 |
| Every value stored as not reliable says why, in one of ten fixed reasons | 2026-12-04 |
| The hub gives its time to each connected system and checks it both ways | 2026-11-15 |
| A whole connected system with a bad clock, or one that does not report its clock, is cut off until it is right | 2026-11-17 |

| Not yet | When |
|---|---|
| A module also declares how time is kept with every database and outside product it touches; nothing reads those clocks yet | recorded (FB-138, FB-139) |
| Forge checking its own server's clock before it judges the others | recorded (FB-119) |
| Clock agreement counted in the measure of a figure's inputs | planned (FB-091, with FB-376) |
| Business systems having the clock of their own server checked | recorded (FB-120) |
| PLCs reached without OPC UA (Logix, S7, Modbus) having their clocks read | with their drivers (FB-117) |
| The chain of clocks between sites and headquarters | with multi-site hubs (FB-118) |
| Clock state on the site's screens | with forge-display |

note:
- `docs/WHERE-WE-ARE.md` §3.1 and §5 carry the current state.

---

<!-- .slide: id="u11--operations" -->

# U11 · Operations

**Nav**: [← U10](#u10--one-clock) · [⇤ TOC](#table-of-contents) · [⇅ Landing fork](#landing-fork) · [U12 →](#u12--where-to-go-next)

How a site is run, upgraded and, in time, backed up.

---

## Running a Site · Honest

| Concern | Today | Planned |
|---|---|---|
| Deployment | Docker Compose, development only | Kubernetes per hub (P-12) |
| Health | `/v1/health` probes every component; `/readyz` | service-level objectives and alerts (FOTS) |
| Upgrades | `forge migrate up` applies versioned database migrations; a migration is never edited after it is applied | an upgrade procedure per hub |
| Backups | none | scheduled backups of every store and a restore procedure |
| Clock | offsets measured and warned; device time corrected on OPC UA; every connected system declares how it keeps time (2026-11-13); a plant-floor clock that is off is corrected, one that jumps is shown as a fault and its values marked, one that cannot be read is refused (FB-389), the hub gives time to and checks every connected system both ways (2026-11-15) and refuses one whose clock is wrong (2026-11-17) | Forge checks its own server's clock (FB-119); the chain of clocks between sites (FB-118) |
| Multi-site | one hub | hub of hubs with upward audit and offline operation (M6) |
| A dropped link | the plant-floor module keeps unsent data; the others do not | every module keeps and re-sends its records; commands are never kept (U2) |
| Skipped checks | every skipped test and every check that was not run is listed with its reason | the same, as the checks grow |

- "Solved when": a site hub can be stood up, upgraded and restored from backup by procedure, and its objectives are visible.

note:
- `docs/WHERE-WE-ARE.md` §3.11; the K8s decision is recorded as owner's note.

---

<!-- .slide: id="u12--where-to-go-next" -->

# U12 · Where to Go Next

**Nav**: [← U11](#u11--operations) · [⇤ TOC](#table-of-contents) · [⇅ Landing fork](#landing-fork)

| To find… | Document |
|---|---|
| read the full definition and the problems it solves | `docs/VISION.md` |
| see what exists today, component by component | `docs/WHERE-WE-ARE.md` |
| see the route and what gates it | `docs/WHERE-WE-ARE-GOING.md` |
| see every contract family and its state | `forge-core/docs/fxts/README.md`, then `forge-core/docs/fxts/<FRAMEWORK>.md` |
| see which contracts await approval | `forge governance specs --pending` |
| ask for a change or report a problem | a row in `BACKLOG.md`: every finding is recorded, never skipped |
| see the decisions the owner is weighing | `docs/ROADMAP.md` §5 and `docs/decisions/` |

End of the path. **[Return to the landing fork ↑](#landing-fork)** · **[Start the Software Dev path ↑](#f1--opening)**

note:
- The end-user path is complete for operators by design: nothing above sends the reader into the dev path for a topic.
