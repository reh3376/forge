# A hub that does not stop unless it is planned — design record (FB-450)

**Status:** approved by reh3376 on 2026-12-07 (FB-450, A-25). Designed at gate 1 on the owner's placement of 2026-12-04 (`+design`); the owner confirmed the problem as restated (§1) on 2026-12-06, answered Q-1 to Q-3 one at a time on 2026-12-07 (§12), and, asked whether the record is signed: "Signed"; the status line was set on that word. It builds nothing: its rules hold from that day, and §11 is the order in which the rest is built. What is tagged [PROPOSED] is Claude's design, approved with the record.
**Participants:** reh3376 (owner, decides and signs), Claude (researches, proposes)

Every statement is tagged **[OWNER]** (the owner's words or decision), **[FACT]** (what the code or a signed record shows, read or run on 2026-12-06 at `3a0747fa`), or **[PROPOSED]** (Claude's choice, for the owner to read before signing). A measurement says what it was run on.

---

## 1. What the owner asked for

**[OWNER]** 2026-12-04: "We need to harden the hub, it should never go down. The entire system will depend on the Hub and it must be rock solid. It can only stop when scheduled, an area level hub and its modules will be what operators use to control processes, they cannot stop working unless it is planned and intentional."

**[OWNER]** Why it was raised then, and placed before the line's next step (A-25): "you are spending a lot of time testing for scenerios we are going to ensure never occur." So this record's first result is the list of faults that are answered, which no later item designs or tests handling for.

**[OWNER]** The problem as restated and confirmed on 2026-12-06 ("Yes, that's it"): when an area hub stops, the controllers keep running the process, but operators lose their screens, alarms and commands, as when a SCADA server stops. Today a hub is one process on one machine with forge-ot inside it, so a power loss, a fault or an upgrade takes all of that away, and nothing marks a stop as planned. Operators keep sight and control through any single fault, because the hub runs as an active and a standby (signed as I-11); one replica may fail and the other takes over within a stated number of seconds; only a scheduled, announced stop interrupts them.

## 2. What exists today

**Signed, and not built**

- **[FACT]** D-24 I-11: "A hub runs an active and a standby replica on two nodes; only the active one serves the link, sessions and the audit chain, fenced by compare-and-swap on the chain's number (leader election alone does not fence), and readiness means being active." I-12: when a node is lost "the standby takes over". Its law 5: at most one replica of a hub appends to its audit chain. No takeover time is stated. Backlog FB-310.
- **[FACT]** D-15 T-4: one session per module id. T-5: records go up at least once and the hub keeps each id once. T-6: store and forward. T-8: a module says goodbye on a proper shutdown, and its last will is acted on when the keepalive lapses. T-9: the numbers follow the data class. T-10: live values first, the backlog beside them. T-11: a command goes down at most once, is never stored and expires. T-12: mutual TLS in production. Q-10, the owner: "The spokes within a given hub control actual processes"; "nothing between hubs may be needed for a spoke to keep controlling its process".
- **[FACT]** D-17 §11: a hub that cannot reach forge-core keeps running. D-21 SF-19: every write to a controller is an entry of the hub's audit chain. One-clock P-5: a module refused for its clock is admitted again only after three consecutive good probes.

**The running hub**

- **[FACT]** One process holds the hub and the plant connection. The image runs one `uvicorn` process (`deploy/docker/Dockerfile.forge:84`); its loop also runs the link server and the hosted forge-ot with its controller sessions and its write path (`forge-hub/src/python/forge_hub/api/main.py:284-296`, `397-403`). Nothing else can host forge-ot: it has no entry point (FB-204).
- **[FACT]** Only stored records outlive the process: `hub_app()` wires the record store and nothing else (`main.py:957-971`). Sessions, the hub's judgement of each module's clock, the registry, subscriptions, data products, lineage, equipment, the alarm engine's shelves and acknowledgements, review tokens and the write journal are in memory (FB-392, FB-394, FB-370, FB-391).
- **[FACT]** No code knows active from standby. `/readyz` says ready unless no infrastructure component can be reached, also with the link server off or the hosted module down (`main.py:465-476`, FB-300), and nothing reads it: compose checks `/healthz` and starts a process again only when it exits. `deploy/` holds a compose file and no Kubernetes manifest; which orchestrator runs a deployment is open (FB-438).
- **[FACT]** The hub's stop is one run of steps with no deadline, and a step that raises skips the rest (`main.py:413-430`). When it stops it closes its link server; it sends its modules nothing.
- **[FACT]** What already holds: a hub whose record store is down keeps running, refuses batches by name and loses nothing (FB-374, `verify-hub-record-store`); a dependency that stalls cannot stall health (`verify-hub-health-probes`); a record offered to a module's link is delivered, waiting or counted as dropped (`verify-module-link`).

**Measured on 2026-12-06** (the real registry, adapter, link, servicer, pipeline, clock gates and a store with the database's promises, in one process; the simulated machine making parts; six signals)

| What was run | Result |
|---|---|
| forge-ot as its own process would run (its own thread and loop, linked to the hub's address); one hub stops and a second hub serves the same address over the same store | Nothing is lost and nothing is dropped: up to 188 records waited and went up in order; the parts counter's history has no stretch longer than its usual step (0.60 s); no value is stored twice. The module registers again by itself |
| The same: how long after the second hub is up the first new value is stored | 2.0 s when no hub served for an instant; 5.0 s after 3 s with no hub; 22 s after 10 s; 52 s after 40 s. The link waits 1 s, then twice as long each time, up to 30 s (`module_link.py:56`). With that wait held to half a second: 1.2 s after 3 s with no hub. Register, Configure, Start and the first batch take about 30 ms |
| The active hub's node vanishes without closing its connection, with a standby up behind the same address | The module does not reach the standby within 75 s. Each call gives up after 10 s, and the channel keeps the dead connection and never dials again; a transport keepalive of 2 s alone did not change that for 62 s. 151 records waited; none was dropped |
| A module says goodbye and starts again against the same hub | Refused for 91 s: the hub keeps the session after Stop and counts it as active for 90 s (`hub_server.py:300-316`, `218-241`) |
| A second hub whose registry answers the Register after the module's 10 s deadline | The module is refused for its own unused session: first new value 102 s after the hub was up |
| The active hub had refused forge-ot for its clock (12 ms, class T0 allows 10); a second hub takes over | The second hub admits it and stores 35 records from the refused clock, the waiting backlog included, before it refuses again. A refusal for a clock that cannot be read is cleared the same way, with no good probe |
| No fault: forge-ot 4 ms behind the first hub; the second hub's clock 8 ms ahead of the first | The second hub refuses the module 6 s after the takeover |
| Today's arrangement, forge-ot inside the hub; one hub stops and the next starts at once | 1.0 s in one process. In CI's container (PR 230) the hub was restarted at 18:28:59.6 and held its six signals again at 18:29:06.4. With one controller that accepts and never answers, the hub's start takes 10 s longer, and serves no one meanwhile |
| An idle hub that serves its link and API and holds no session | 82 MB; 0.02 s to start once its code is loaded |

## 3. The design [PROPOSED]

### 3.1 What "does not stop" means

- **Sight** is live values and alarms reaching an operator's screen. **Control** is a command an operator gives reaching its controller, or being refused or reported dead within its expiry (T-11).
- **The hub** is the service at one address. Two replicas deliver it (I-11): the one that serves is active, the other is the standby.
- **An interruption** is the time from the last moment the hub served sight and control to the first moment it does again.
- A refusal by a signed rule (a clock that cannot be read takes no write; a write that fails review) is not an interruption: the hub serves, and says why it refuses. Such refusals are counted apart, by target and cause. A takeover never causes one (HS-9 c).

| # | Rule |
|---|---|
| HS-1 | **Any single fault interrupts sight and control for at most the takeover bound.** The bound is 10 seconds (the owner, 2026-12-07, §12 Q-1). A single fault is one process, one node, one disk, one dependency or one module. |
| HS-2 | **A planned change is a switchover, not a stop.** An upgrade, a change of configuration or work on a node moves the service to the standby first, announced before it happens, within the same bound. A release whose change to the shared store the release before cannot run on is not a switchover: it is a planned stop, and says so (FB-464). |
| HS-3 | **The hub stops only when a stop of both replicas is scheduled.** It is announced to operators and recorded with who scheduled it. |
| HS-4 | **Every interruption is recorded and counted**: its kind (switchover, takeover, planned stop, unplanned stop), its length and its cause. The hub serves the count of each and the seconds interrupted as a figure about itself, and a hub with no fit standby says that it is one fault from stopping. An unplanned stop is an incident against this record. |

### 3.2 Every fault, and what answers it

| # | The fault or the planned act | What answers it | By | Today |
|---|---|---|---|---|
| 1 | The active replica's process ends | the standby takes over within the bound | I-11, FB-310 | compose starts the one process again: about 7 s in CI's container, longer by 10 s for each controller that does not answer (FB-462) |
| 2 | The active replica's node is lost | the same; a module's link notices a connection that died in silence | I-11, I-12, FB-455 | there is no second node; a module's link does not notice within 75 s |
| 3 | The active replica runs and does not serve (a stalled loop, a link server that did not start) | readiness means serving; a replica that does not serve gives up being active | I-11, FB-300 | it stays so: nothing reads `/readyz`, and compose acts only when a process exits |
| 4 | An upgrade, a configuration change, work on a node | a planned switchover (HS-2) | HS-2 | a restart, which is a stop |
| 5 | A fault or a blocking call in a module's code | the hub hosts no module (HS-8) | FB-204 | forge-ot shares the hub's loop |
| 6 | A user's script | the hub runs none | FB-182 | none runs: the engine exists and nothing in the running hub constructs it |
| 7 | One of the hub's own long-lived tasks ends | it is seen, and is started again or takes the replica out of service | HS-8, FB-453 | a subscription's flusher can end in silence |
| 8 | Memory that grows | every buffer has a limit and counts what it lets go | HS-8, FB-454 | the lineage store grows with every curation run |
| 9 | A call that does not return | every call has a deadline | T-8, FB-164 | a command from the hub to a module has none |
| 10 | The history store or another dependency is down | the hub keeps serving; records wait in the modules | T-6, FB-374 | holds for the record store |
| 11 | forge-core or the hub above cannot be reached | the hub keeps serving | D-17 §11, Q-10 | signed |
| 12 | A configuration that cannot serve | a replica with it never becomes active; the change went to the standby first, so the active one still serves | HS-2 | the one process fails at start and is started again in a loop |
| 13 | The standby would not be able to take over (its clock, its release, its store, its signer) | it is not fit and says so before it is needed | HS-4, HS-9 | there is no standby |
| 14 | The store that holds the fence cannot be reached | sight goes on; a write to a controller waits for it, since each is a chain entry. So that store itself survives a single fault | HS-9 b, FB-457 | there is no fence |
| 15 | A module is stopped and started, or registers again after an answer it did not see | its goodbye ends its session (T-8); the hub knows the module by its certificate and lets it replace its own session (T-12) | FB-459, FB-385 | refused for 90 s |
| 16 | A module's clock was refused, and the hub or a replica starts | the refusal stands until three good probes (P-5): the judgement is not in one replica's memory | HS-6, FB-460 | the refusal is forgotten and the module's records are stored |

Not answered, and said so: two faults at once (both replicas, the power of both nodes, the network to both). Then the hub is gone; modules keep reading and keep what they read up to their limit (T-6), the controllers keep running the process, and the stop is an unplanned stop under HS-4.

### 3.3 What a takeover is to everything else

| # | Rule |
|---|---|
| HS-5 | **A takeover or a switchover reaches the rest of Forge only as states the signed contract already has**: (1) a module's session ends and a new one begins (T-4); (2) a record is sent again (T-5); (3) a command that did not arrive is dead and reported (T-11); (4) the link or a store cannot be reached for a while, and what was built waits (T-6); (5) a module that stops says goodbye, or its last will is acted on (T-8). |

So an item designs and proves those five states, which it owes the contract anyway, and nothing else about a hub that stops. **No item designs for, asks the owner about or tests:**

- a hub that is gone for longer than the bound;
- what a module did not read because Forge was not running (a controller's clock set meanwhile, a device outage that spans it);
- a replica's memory surviving, or two replicas serving at once (HS-6 and the fence's own proof cover those);
- a hub that stops halfway through an act and is the only copy of what it was doing.

Until the parts of §11 are built each of these can still occur. An item that meets one says in one line what happens today and names this record; it does not handle it.

### 3.4 What a replica holds

| # | Rule |
|---|---|
| HS-6 | **Nothing that must outlive a replica lives only in its memory.** Each piece of state is one of three kinds: rebuilt from the modules when they register; kept in the store both replicas share; or dropped at a takeover, with the person or module concerned told. |

| State | Kind | Open item |
|---|---|---|
| Sessions and the agreement at Register | rebuilt at Register | – |
| Which record was the first of each tag (FB-419) | rebuilt: the first record is compared with the store's last | FB-463 (its cost) |
| The hub's judgement of each module's clock: admitted or refused, and why | shared store: a refusal outlives a replica (P-5) | FB-460 |
| Records | shared store | holds (FB-374) |
| The module registry, data products, lineage, schemas, equipment | shared store | FB-392 |
| Alarms: what is active, shelved, acknowledged, and the journal | shared store, with the alarm pipeline | FB-370 |
| The audit of each write to a controller | shared store (the audit chain, SF-19) | FB-391 |
| A subscription the hub holds on a module | rebuilt: the hub subscribes again | FB-394 |
| A review token for a write (120 s) | dropped: the operator is told to review again | – |
| A command on its way | dropped: dead and reported (T-11) | FB-164 |
| Counts since a replica became active | dropped: each count says since when | – |

### 3.5 The operator's path

| # | Rule |
|---|---|
| HS-7 | **Sight depends on the active replica, the module and the controller, and on nothing else.** Live values and alarms reach a screen without waiting on the history store, on forge-core or on a hub above; a store that is down delays history and trends, never the live picture. Control depends on one thing more, the store that holds the fence (row 14). |

Q-10 already gives this rule for the hub above. It is a constraint on the view service and forge-display (the line's steps 5 and 6), which are not designed yet (FB-458).

### 3.6 Containment

| # | Rule |
|---|---|
| HS-8 | **One part's fault is not the hub's.** The hub hosts no module and runs no user script. Each long-lived task is supervised: when it ends, that is seen, and it is started again or the replica gives up being active. Every buffer has a limit and counts what it lets go. Every call has a deadline. A stop has a deadline, and each of its steps runs whether or not the one before it failed. Readiness means the replica serves the link. |

forge-ot runs as its own process on the link, as every module will (FB-204). The measurement of §2 is that arrangement: a hub replaced under it loses nothing and leaves no hole in a signal's history, where today every hub stop is also a stop of the reading, and one controller that does not answer holds up the hub's start for every module.

### 3.7 The pair

I-11 and I-12 are the design; this record adds what they need to meet HS-1.

| # | Rule |
|---|---|
| HS-9 | **One address, one fence, a standby that is proven.** (a) Modules and screens reach the hub at one address that leads to the active replica; a module's link target is never a replica. (b) The fence is I-11's. This record asks two things of its model (FB-310): a replica that no longer holds the number stops serving within the bound once another serves; and the fence's store being down does not by itself end sight. (c) The standby is fit when it runs a release and holds the approved specs and lists that admit every module the active one holds in session, it reaches the shared store and its signer, and its clock differs from the active one's by less than the pair's limit. That limit is counted inside every class's tolerance, so a module the active replica admits is one the standby admits (FB-461). What makes a standby unfit is on status and health. (d) A switchover is refused, with its cause, while the standby is not fit. (e) A switchover takes the same path as a takeover, so the path is used at every upgrade and not first in a fault. (f) A replica that gives up serving closes its connections, so a module learns it at once and is never left to a time-out. |

**The budget.** Detection, the standby beginning to serve, and the module's rejoin together stay within the 10 seconds, and live values go up ahead of what waited (T-10). Today's link does not fit any bound: it does not notice a node that died in silence (75 s and counting), and it rejoins a hub that is back after 2 to 52 s. Both are numbers of the link, set by data class (T-9, FB-455, FB-386): with its wait held to half a second the rejoin measured 1.2 s, and the calls themselves take 30 ms. The takeover is measured in CI against the bound when the pair is built: the active replica is ended, once by stopping it and once by cutting it off in silence, and the line's check must hold again within the bound with nothing acknowledged missing.

### 3.8 The modules

| # | Rule |
|---|---|
| HS-10 | **A module on the operator's path is bound by the same requirement.** The owner's sentence names "an area level hub and its modules". Its own active and standby, under one module id with the hub admitting one session (T-4), is a design of its own (FB-456): two instances of forge-ot must never both act on one controller, and that fence is at the controller, not at the hub. |

## 4. Shapes weighed

| Shape | What it is | Why not |
|---|---|---|
| **One serves, one waits** (chosen) | the standby runs, is proven fit and holds no session; state is in the shared store or rebuilt at Register | – |
| Both serve | modules hold sessions with both replicas | every piece of session state gets two owners; T-4's one session per module id is broken; records and commands need a second rule to be taken once |
| A standby that mirrors the active one's sessions | a takeover with no rejoin | the mirror is a second copy of every session to keep right under faults; the rejoin itself measured 30 ms, so the mirror buys nothing the link's numbers do not |
| One replica, started again in place | what compose does today | covers a process and nothing else: a node that is lost takes the hub with it |

## 5. What it costs

| When | Cost | Bound |
|---|---|---|
| Normal running | a second replica that serves nothing: 82 MB measured idle; one renewal of the fence each interval | – |
| A takeover | sight and control interrupted for at most the bound; records wait in the modules: at 6,000 changes a second and a 10 s bound that is 60,000 records, six times today's outbox of 10,000, which then drops its oldest and counts them | the outbox's size is site data (T-6, FB-383) |
| After a takeover | the first record of each tag in the new session is looked up in the store once, 0.23 ms each (FB-419): 1.38 s for 6,000 tags, spread over the time in which they first change | FB-463 |
| A hundred times the size | 600,000 tags are about 138 s of such look-ups after each takeover, while records wait. With forge-ot inside the hub the same cost comes at once, with every controller session made again | FB-463, HS-8 |

## 6. The cases

1. **Scale.** §5. The number of modules sets how many register at once after a takeover; the hub's pace rules it (T-7).
2. **Change while in use.** A configuration, a spec or a release changes on the standby first and takes effect by a switchover (HS-2); the pair never serves two configurations at once.
3. **A hub cut off.** From forge-core or the hub above: it keeps serving (row 11). The two replicas cut off from each other: the fence decides, not what each can see. The active replica cut off from the fence's store: row 14 and HS-9 (b).
4. **No person acting.** A takeover needs no person (the owner, 2026-12-07, §12 Q-2). A script or a sequence that sends commands meets state 3 of HS-5: its command is dead and reported, and it decides again.
5. **Failure and recovery.** A replica that failed comes back as the standby, never as the active one by itself. A takeover that fails leaves the hub with no fit standby, which HS-4 shows.
6. **Renaming and migration.** The standby runs a new release beside an active replica on the old one, over one store. A release therefore changes the store only in ways the release before runs on, or it is a planned stop (HS-2, FB-464). Nothing checks that today.
7. **Before it is complete.** One replica is today's hub: HS-4's figure then says "no standby" from the first day, and every stop is counted. No part needs a switch or a mode: each rule holds or is listed as unmet on status, as D-24 I-13 does for one node.
8. **The wrong thing made impossible.** Two active replicas: the fence. A module linked to a replica and not to the hub: HS-9 (a). A standby that cannot take over and looks fine: HS-9 (c). A takeover that clears a refusal: HS-6.
9. **What it pins.** One active replica per hub: a hub never spreads its sessions over several. The bound becomes a number modules are built to.
10. **How it is known to hold.** §7.

## 7. The laws, and how each is proved [PROPOSED]

| # | Law | Proof, when its part is built |
|---|---|---|
| HS-L1 | At most one replica of a hub serves the link at any moment | D-24's law 5 and its model of the fenced takeover (FB-310) |
| HS-L2 | A record the hub answered as taken is in the shared store | holds: `verify-hub-record-store`, statement 1 |
| HS-L3 | A command is delivered at most once across a takeover | the model of HS-L1 with the command path in it; the write path's own proof (`verify-ot-write-review`) |
| HS-L4 | Every interruption is recorded with its kind and cause; none is silent | an exhaustive check over every way a replica stops serving |
| HS-L5 | A standby that is not fit is never shown as fit, and never becomes active by a switchover | an exhaustive check over the fitness conditions |
| HS-L6 | A module's standing with the hub's clock is the same after a takeover as before it | an exhaustive check over the gate's states and the pair's limit; the two measurements of §2 as tests |
| HS-L7 | After any single fault of §3.2 the hub serves again within the bound | measured on the real pair in CI, per fault |

## 8. What the adversaries found

Three adversaries were given the draft, one angle each, and only single faults and planned operation. Each finding below was run again before it was kept.

| # | Finding | What it changed |
|---|---|---|
| 1 | A node that dies in silence: the module never reaches the standby (75 s) | row 2, the budget, FB-455; the draft had said "noticed after 10 s at best" |
| 2 | A takeover clears a clock refusal: 35 records from a refused clock stored | row 16, HS-6's table, HS-L6, FB-460. It happens at every restart of today's hub |
| 3 | A takeover with no fault refuses a healthy module when the two replicas' clocks differ | HS-9 (c), FB-461 |
| 4 | A module that says goodbye is refused for 91 s; one whose Register was answered late, for 102 s | row 15, FB-459 |
| 5 | The fence's store was missing from the fault table, and "a store is down: the hub keeps serving" was wrong for it | rows 10 and 14, HS-7, HS-9 (b) |
| 6 | The contract's goodbye is the module's to the hub; a goodbye from the hub would be an addition | HS-5 state 5 and HS-9 (f): the hub closes its connections, and adds nothing to the contract |
| 7 | The cost after a takeover does grow with the number of tags | §5, FB-463 |
| 8 | Case 6 cited I-8, which is about a signer's key store, not the record store | case 6, HS-2, FB-464 |
| 9 | Step 1 of §11 placed part of FB-386 earlier than the signed order of work does | §11: it stays where the signed order has it |
| 10 | The recommendation for the bound mixed two runs (a 2 s rejoin and a 3 s detection) | §12 Q-1 |
| 11 | "Today" was wrong in rows 1, 3 and 6 | those rows, FB-462 |

Checked and held: every citation of §2; the text of I-11 as quoted; the reading of I-12 in §12 Q-2 is open in the signed text; the base takeover loses nothing and stores nothing twice; a command cannot be shown late or twice, because forge-ot serves no command over the link today.

Not proven, for FB-310: an orchestrator's own rollout does not know which replica is active. A Kubernetes StatefulSet updates by ordinal and waits for each pod to be ready, which a standby never is under I-11. HS-2 needs the switchover, not the orchestrator, to decide the order. No cluster was available to run it.

## 9. The limits, said plainly

1. **Two faults at once are not answered.** The hub is then gone until one replica returns.
2. **A takeover interrupts.** For up to the bound a screen stands still and says so, and a command given then is refused or reported dead. Nothing is done late.
3. **What a module itself misses is not covered here.** A module that stops reads nothing until its own standby reads (FB-456); a value that changed and changed back in that time is not seen.
4. **History is not sight.** With the history store down, live values and alarms go on (HS-7) and trends do not.
5. **The fence's store is on the path of control** (row 14). While it cannot be reached there is no write to a controller.
6. **Until each part is built, the fault it answers can occur.** §3.2's last column is what happens then.

## 10. Choices made, for the owner to read before signing [PROPOSED]

1. The requirement is stated on what operators see and can do, and measured as interruptions, not as the uptime of a process.
2. A refusal by a signed fail-closed rule is counted apart from an interruption, and a takeover must not cause one.
3. The fence, the two nodes and the signers are I-11's as signed; nothing of them is changed. The pair is built as FB-310, after the audit chain it is fenced by (D-21 §11 step 4), machine identity (D-21 step 2) and the deployment it runs on (D-24).
4. The standby holds no session. A takeover is a rejoin, and its time is set by the link's numbers.
5. A switchover and a takeover are one path.
6. Nothing is added to the transport contract: a hub that gives up serving closes its connections.
7. forge-ot leaves the hub's process (FB-204); a module's own pair is a separate design (FB-456).
8. Which orchestrator runs the pair (FB-438) is not decided here: the rules need one address that leads to the active replica, a second node, and a replica that ends being started again.

## 11. The order in which it is closed, and what was found on the way [PROPOSED]

| Step | What | Items | When |
|---|---|---|---|
| 0 | HS-5 holds for every design from the day this record is signed: the five states, and nothing else about a hub that stops | – | now |
| 1 | The link finds its hub again within the bound: a connection that died is noticed, the numbers follow the data class, live values first | FB-455, FB-386 | where the signed order has FB-386: with the SDK's record-sending part, after the line's first goal |
| 2 | A module that comes back is not refused; a clock refusal outlives the hub's process | FB-459, FB-460 | with the agreement at Register, which is on the line after the first figure (§12 Q-3) |
| 3 | Containment in the one hub: supervised tasks, limits, a stop with a deadline, readiness that says whether the link is served | FB-453, FB-454, FB-452, FB-300 | after the line |
| 4 | forge-ot as its own process on the link | FB-204, FB-462 | with the transport contract's build (FB-164) |
| 5 | State out of memory | FB-370 (with the alarm pipeline), FB-392, FB-394, FB-391 | each with the part it belongs to |
| 6 | The pair: the fence and its store, one address, fitness, the pair's clock, the switchover, the rule for a release's migration, the takeover measured in CI | FB-310, FB-457, FB-461, FB-464, FB-463 | after the line, with D-21 steps 2 and 4 and D-24's deployment |
| 7 | A module's own pair | FB-456 | its own gate 1, with the module SDK |

Found by this design and written to the backlog: FB-452 (the hub's stop has no deadline, and one failing step skips the rest), FB-453 (long-lived tasks are not all supervised), FB-454 (the lineage store grows without a limit), FB-455 (a module's link does not find a hub that vanished in silence, and waits up to its growing delay for one that is back), FB-456 (a module's own active and standby), FB-457 (the store that holds the fence is on the path of control), FB-458 (live values and alarms on a screen must not wait on the history store), FB-459 (a module that comes back is refused for 90 s), FB-460 (a hub that starts forgets a clock refusal), FB-461 (two replicas, two clocks), FB-462 (the hub's start waits for each controller in turn), FB-463 (the first record of every tag is looked up again after a takeover), FB-464 (nothing says whether a release's migration runs under the release before).

## 12. What only the owner decided, one at a time

| # | Question | Answer |
|---|---|---|
| Q-1 | The takeover bound: how long may a screen stand still, and commands be refused, when a replica fails? | **[OWNER]** 2026-12-07: "10 seconds". What was measured for it: with today's link a hub back after 3 s is rejoined after 5 more; with the link's wait held to half a second the rejoin is 1.2 s, which leaves the rest for noticing the fault. Detection of a node that dies in silence is not measured yet (FB-455) |
| Q-2 | I-12 says a lost node's taint and volume release are "the site's act" and "the standby takes over". Does the standby take over by itself? | **[OWNER]** 2026-12-07: "By itself". The standby takes over with no person acting; the site's audited act clears up the lost node and frees its volume. A dated note on I-12 in D-24 says so |
| Q-3 | When the parts are built (§11) | **[OWNER]** 2026-12-07: "Rules now, pair after the line". The rules hold from the signature. The two faults in today's hub (FB-459, FB-460) are fixed with the agreement at Register, which is on the line after the first figure. Containment, forge-ot as its own process and the pair come after the line, the pair last with what it depends on. A-23 stands |
| Q-4 | The record's signature | **[OWNER]** 2026-12-07: "Signed" |
