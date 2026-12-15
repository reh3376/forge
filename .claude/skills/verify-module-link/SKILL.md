---
name: verify-module-link
description: "Check a change to a module's link to its hub, and its store and forward (a record offered to the link is delivered, is still waiting, or is counted as dropped, never lost in silence; what is delivered keeps the order it was offered in; a batch the hub did not take waits again ahead of what came after, whether the hub could not be reached, forgot the session or refused the clock; a full outbox drops its oldest and counts it; every call has a deadline) against every sequence in a bound, and with comms cut on the real link. Use when a change touches forge-core/src/python/forge_core/link/module_link.py (ModuleLink, offer, run, _call, _take, _delivered, _put_back, _make_room, _failed, _have_a_session, close, status, refusal_cause, channel_options, the limits and deadlines), forge_core/link/grpc_channel.py or spoke_client.py, how forge-ot's host makes and ends its link (forge_ot/host.py: start, _link, _link_to, _unlink, _link_ended, stop, _link_status), OTModuleAdapter.send_records_to or the hand-over in _on_tag_change, or how the hub hands a hosted module its link address (forge_hub/api/main.py); or for 'can a record be lost on the way to the hub', 'what happens when the hub cannot be reached', 'does store and forward work', 'verify the module link'."
---

# Verify a module's link to its hub

## The promise and the harm

**Promise:** a record offered to the link is never lost in silence. In five statements:

1. Every record offered is delivered to the hub, is still waiting, or is counted as dropped.
2. What is delivered is delivered in the order it was offered.
3. A batch the hub did not take waits again, ahead of what was offered after it. That holds whatever kept the hub from taking it: it could not be reached, it no longer knew the session, it refused the module's clock, or it could not store the batch (`STORAGE_UNAVAILABLE`, FB-374); and it holds when the link is stopped with a batch at the hub. Since FB-459 the hub ends a session at the module's goodbye: a batch still at the hub on that session is refused `SESSION_UNKNOWN`, never answered as taken, so it waits again and is shown on the closed link's status; and every later call naming the session is `SESSION_UNKNOWN`, which a running link answers by registering again. A closing link's goodbye is its last call: once `close` has begun, the link begins no call, and an answer that comes afterwards changes neither its state nor its failures. A batch still at the hub then waits again by this same rule (refused after the goodbye), or is sent (taken before it); either way the link ends closed with no failure counted.
4. A full outbox drops its oldest record and counts it; a record being sent is not the one dropped.
5. While the hub cannot be reached, does not answer, or refuses, the link says so with the cause, and it tries again; except when the hub refuses the module's admission under a cause of `admission-refusals` whose reaction is `stop`: then it tries no more, shows the cause, and waits for an operator (D-18 AD-8, FB-256). Since the agreement at Register (FB-164's first part) the link obeys the reaction the hub's answer carries, read once as one of the governed reactions: it stops on `stop`, and on a reaction it does not know (it fails closed), and it uses its own table for the cause only when the answer carries none; its status shows the reaction as told and the one acted on, and no agreement while it is refused. Every call has a deadline.

**Harm if it breaks:** a module looks linked and the hub is missing values, or holds them out of order, and nothing says so. Before the link existed this was the whole state of forge-ot: it built a record for every tag change and nothing took it (BACKLOG FB-373). The first version of the link had three faults of this kind, found by adversarial review on 2026-11-30 and now held by tests: a hub that went silent left the link "linked" for ever; a registration refused for the clock could never be made good; and one failed step after registering locked the module out until the hub let its session go.

## Does your change touch it

| File | What the check covers in it |
|---|---|
| `forge-core/src/python/forge_core/link/module_link.py` | `ModuleLink` (`offer`, `run`, `_call`, `_become`, `_take`, `_delivered`, `_put_back`, `_make_room`, `_failed`, `_have_a_session`, `close`, `status`), `refusal_cause`, `channel_options`, `LinkState`, `LinkClosingError`, the limits and deadlines |
| `forge-core/src/python/forge_core/link/spoke_client.py`, `grpc_channel.py` | the one client the link keeps for its life (`register`, `configure`, `start`, `stream_records`, `health`, `stop`) and its channel; a change to what they raise, or to what the client remembers between calls, changes what the link sees |
| `forge-modules/forge-ot/src/python/forge_ot/host.py` | `start` with the hub's address, `_link`, `_link_to`, `_unlink`, `_link_ended`, `stop`, `_link_status`: the link is made before the module starts (so every record it builds, the first values of its controllers included, has a link to be offered to; FB-389 part 2), its one task is run and watched, the module stops building records before the link closes, and a module that is not linked says why |
| `forge-modules/forge-ot/src/python/forge_ot/adapter.py` | `send_records_to` and the hand-over in `_on_tag_change` |
| `forge-hub/src/python/forge_hub/api/main.py` | the hub hands the hosted module its own link address once its link server runs, and says whether that link is TLS |
| `deploy/sample-site/line_check.py` | stage 2: the two ends of the link compared within one session (matched by the session's label, which both ends show: the id is shown by neither, FB-459), and arrivals held to the machine's schedule |
| `forge-hub/src/python/forge_hub/link/grpc_server.py`, `hub_ingest.py`, `hub_server.py` | what the hub answers for a batch it could not store, and that a stream counts as received on its session only when it is answered as taken: the link must hear "not taken" and the two ends must still agree; since FB-459, a stream whose session the goodbye ended before its answer is refused `SESSION_UNKNOWN`, and a session that ended answers every call `SESSION_UNKNOWN` (the hub's session laws: `forge-hub/tests/link/test_session_laws.py`) |

**Sync commit:** `dda9d9d6` (2026-12-13, FB-164's first part, PR 247: the link presents the module's agreement at Register and obeys the reaction the answer carries; `_failed`, `status()` and the client's `register` changed; statement 5 says so; `82 passed`, and `forge-core/tests/link/test_agreement_on_the_module_side.py`, `13 passed`). Before it `b6c08888` (2026-12-10, FB-256, PR 245: statement 5 gained the one exception the admission record directs, a refusal under a `stop` cause ends the attempts). Before that `9b6d3f10` (2026-11-30, FB-374, PR 221); the host's start order of FB-389 part 2 checked at `4f4ceaa9` (PR 223, `62 passed`); with FB-419 (`3a0747fa`, PR 230, 2026-12-04) only a sentence of `module_link.py`'s own description was corrected (the hub's store does keep each record once), no code, and the check passed unchanged (`62 passed`). Checked again with FB-375 (`d67f73d6`, PR 237, 2026-12-07): the host's `start` keeps the tag definitions the load refused and hands them to the adapter before the link is made; the order of the link and the module's start is unchanged (`62 passed`). Checked again with FB-123 (`936f0c12`, PR 246, 2026-12-13): `api/main.py` lost the REST register and the REST ingest; how the hub hands a hosted module its link address is unchanged (`76 passed`). Checked again with FB-459 (`2c887623`, PR 251, 2026-12-13): the hub ends a session at the module's goodbye and refuses `SESSION_UNKNOWN` a stream that session left unanswered, where it used to answer it as taken; statement 3 says what the link meets now. The link gained one rule. Once `close` has begun, `_call` begins no call: the goodbye, which `close` sends itself, is the last. And `_become`, the one place the link's task sets its state, leaves it as `close` set it. What still changes is the outbox's account: a batch answered after the goodbye waits again, or is counted as sent. Three ways the link used to break this, each a test that failed before the change:
- a keepalive Health followed the goodbye, and the hub's `SESSION_UNKNOWN` counted a failure and turned the closed link to refused (`test_a_link_that_closes_says_goodbye_last_and_ends_closed`);
- a batch at the hub, answered after the goodbye, turned the link refused with a failure, or linked (`test_a_batch_at_the_hub_when_the_link_closes_is_answered_after_the_goodbye`);
- a Register answered after `close` was followed by Configure and Start, and the link showed linked (`test_a_link_closed_while_its_register_is_out_makes_no_call_after_it`). The hub is left with an unused session of the instance, which its next Register replaces.

`test_store_and_forward.py`'s forgotten session is now ended as a session ends, not by emptying the servicer's map. The exhaustive check never closes a link, so its promise and counts are unchanged (`87 passed`; depth 8, `10 passed`). Checked again with FB-459 (`2c887623`, PR 251, 2026-12-14), after the gate-2 review: a closed link's task ends at once whatever was out when it closed (`_work_within` does not wait once the link is closing: `test_a_closed_link_ends_at_once_whatever_was_out`, failing before); the link's status shows its session by its label under `session`, never the id (`forge_core.link.session_label`); the in-process channel names the stream's session and answers only after the hub has stored it. The exhaustive check is unchanged (`88 passed`; depth 8, `10 passed`). Checked again with FB-460 (`3a948769`, PR 252, 2026-12-15, with the fixes of its gate-2 review): the hub app reads its kept clock judgements at its start, before its link server serves and the hosted module links; a hub that cannot read them serves the link and refuses a batch `STORAGE_UNAVAILABLE` naming the read, which the link meets as any batch not taken (it waits again and goes up again). No Register or Health of the link waits on the hub's store, so a store that answers slowly or not at all never makes the link call its hub unreachable (`.claude/skills/verify-hub-clock-gate`, law 5, with the real link); the link is unchanged (`88 passed`). See what changed since:

```bash
git log --oneline <sync>..HEAD -- forge-core/src/python/forge_core/link/ forge-modules/forge-ot/src/python/forge_ot/host.py forge-modules/forge-ot/src/python/forge_ot/adapter.py forge-hub/src/python/forge_hub/api/main.py deploy/sample-site/line_check.py
```

If that prints commits you did not check, look before you trust a pass. Move the sync commit forward only after you have confirmed that the check still describes the code.

## Run it

```bash
uv run pytest forge-core/tests/link/test_module_link_exhaustive.py forge-core/tests/link/test_module_link.py tests/sample_site/test_line_step_2.py tests/sample_site/test_store_and_forward.py -q
```

About a minute; most of it is the two real-wire files. It needs nothing beyond the locked dependencies: the OPC UA server, the hub's link server and the relay that cuts the link all run in the test process on free ports. The expected result at the sync commit is `88 passed`. Add `-s` to read the account each store-and-forward case prints.

The deeper run, about a minute and a half, for a change to `ModuleLink` itself:

```bash
export FORGE_MODULE_LINK_DEPTH=8
uv run pytest forge-core/tests/link/test_module_link_exhaustive.py -q
```

## What it does

It is not a model. `test_module_link_exhaustive.py` drives the real `ModuleLink` on a real event loop, with a hub the test answers for: each batch the link sends waits until the test says what the hub did with it. After every step it compares the link with `Promise`, a statement of statements 1 to 4 that shares no code with the link.

- **Every sequence** of five steps up to the depth (6 by default: 1,813 sequences; 8 in the deeper run: 36,489; 165,469 at 9 were run once): a record is offered; the hub takes the batch being sent; or it does not take it, in one of three ways: it cannot be reached, it no longer knows the session (the module then registers again, and this hub refuses that once before it accepts), or it refuses the module's clock (the module then proves its clock by asking before it sends again). The outbox holds three records and a batch two, so a full outbox, a second batch and a failed batch behind a full outbox are all reached.
- **And then a stop:** after every sequence the link's task is cancelled with whatever batch is at the hub. That batch must wait again by the same rule, and nothing may be lost or left in flight.
- **Compared after every step:** the batch at the hub now, everything the hub has taken and its order, every counter (offered, sent, waiting, being sent, dropped, batches, failures, registrations), and that every record offered is accounted for.
- **Able to fail:** nine broken links must each give a counterexample: a failed batch is lost; a failed batch is put behind what waits; the newest record is dropped in place of the oldest; a drop is not counted; a batch is counted as sent before the hub took it; a record the hub took is sent again; registering again lets go of a record; a second clock refusal empties the outbox; a stop loses the batch at the hub. The last three passed the first version of this check, which only ever failed a batch one way.
- **By example** (`test_module_link.py`): the session. It registers, configures and starts once. A registration the hub rejects is shown and tried again, unless the hub refused the module's admission under a `stop` cause: then the link stops and waits for an operator. A registration refused for the clock is tried again by the same client, which keeps the measurement the refused answer carried. A step that fails after registering is the only step repeated, so no session is left behind. A session the hub no longer knows is registered again and the refused batch goes up in its place. An earlier session still standing is named. A refused clock is proved again before anything is sent. A hub that says nothing to Register, Configure, Start or Ingest is a failure with its cause, and is tried again. An idle session is kept alive. An unreachable hub is tried again with a growing, capped delay. A stop lets what waits go up, then says goodbye, and the goodbye is the link's last call (FB-459). No keepalive follows it, and the link ends closed with no failure counted, also when the hub would refuse a late Health `SESSION_UNKNOWN`. A batch at the hub, answered after the goodbye, waits again or is sent, and the link stays closed. A Register still out when the link closes is followed by no Configure or Start: the hub is left with an unused session of the instance, which its next Register replaces at once.
- **On the real thing, the link** (`tests/sample_site/test_line_step_2.py`): the hub's own app with its link server on a free port, hosting forge-ot against the simulated machine. forge-ot registers over the link and its records go up it. The line's check then holds the two ends together within one session, and to the machine's schedule.
- **On the real thing, store and forward** (`tests/sample_site/test_store_and_forward.py`): the same parts, with the link passing through a relay the test cuts. Six cases: the hub goes down and comes back; the wire goes silent; the hub forgets the session; the hub's store cannot be reached while the wire stands (the hub refuses what it cannot keep, with the cause); the link flaps; the outage outlasts the buffer. Each case ends by reading the hub's store back through the hub (`verify-hub-record-store`). Each holds the module and the hub to one account: while cut the module says so with the cause and what it builds waits; when comms return it resumes by itself; what waited goes up first, in the order built, then what is new; each signal reaches the hub in the order of its read times; a forwarded record keeps the time it was read and the hub's receipt time shows the delay; every record built is at the hub, or is counted as dropped, and then it is the oldest that went.

**Bounds:** one link; in the exhaustive check an outbox of three, batches of two, sequences of 6 or 8 steps. The rule is per link, and links share nothing, which is why one stands for many. The store-and-forward cases are five, each a few seconds of real time.

## Reading a failure

A failure of the exhaustive check is told as the steps taken and what differed:

```
after [offer, offer, offer, offer, offer, offer, forget]: the hub is being sent [5, 6]; promised [4, 5]
```

This reads: six records were offered, the hub answered the batch it was sent with "I do not know this session", and the link then sent records 5 and 6 where 4 and 5 were next. Records are numbered in the order offered. `fail`, `forget` and `refuse` are the three ways a batch is not taken. Other forms: `the hub took [1, 3]; promised [1, 2]`, `counted (got, promised): {'dropped_full': (0, 1)}`, `5 records offered and 4 accounted for`, and `after [...], then stopped: (in flight, waiting, dropped) is (0, 1, 4); promised (0, 3, 4)`.

A store-and-forward case prints its account, and its assertion says which part did not hold:

```
hub down: cut for 2.7 s; the link said ['linked', 'unreachable']; 5 records waited; it resumed 0.7 s after comms returned; 15 built, 15 sent, 0 dropped, 15 at the hub (0 of them twice); registrations 1, failures 5
```

**A real bug or a wrong check?** Replay the steps by hand against the five statements.

- A record neither delivered, waiting nor counted; an order that is not the order offered; a failed batch that does not come back first; a drop of anything but the oldest waiting record; a link that says "linked" while the hub does not answer; a module that cannot get back in: **the code is wrong.** Report it with the counterexample. Do not change the check to make it pass.
- The steps are allowed by a rule you changed on purpose (for example a failed batch is dropped after so many attempts, or live records go ahead of what waited, as the transport contract will have it): **the check is out of date.** Go to "When the code changes on purpose".
- `test_a_link_that_breaks_the_promise_is_caught` fails with "kept the promise on every sequence": the check has lost its ability to fail. Fix that before trusting any pass.
- `test_every_sequence_keeps_the_promise` fails on the count of sequences: the steps or the bounds changed. Read the new count from the message and update `SEQUENCES` only after confirming the change was meant.
- A test of `test_line_step_2.py` fails: read the line's check's own words. It names which end disagrees (`on this session the hub received 12; forge-ot had sent 40`), or what the schedule says should have happened.
- A store-and-forward case fails on timing alone (`not within 15 s: the link sends again`): run it again with `-s` and read the account before concluding; the cases use short real waits.

## When the code changes on purpose

1. Change the statement of the promise first: `Promise.can`, `Promise.apply` and `Promise.stop` in `forge-core/tests/link/test_module_link_exhaustive.py`. Keep it independent: write what must be true from the steps alone.
2. If the change adds something that can happen (for example the hub takes part of a batch), add it to `STEPS`, to `Promise.apply` and to the test's `Hub`.
3. Add a broken link for each new rule to `BROKEN`, so the new rule is seen failing.
4. For a change to what happens when comms are lost or return, change the account in `tests/sample_site/test_store_and_forward.py` (`_stored_while_cut`, `_holds`) to say the new rule, and add a case for a new kind of loss.
5. Run both commands above. Then make a scratch change in the real code that breaks the new rule, see the check fail with a readable counterexample, and undo the scratch change.
6. Update the table of covered files and move the sync commit to the commit you confirmed.

## What it does not cover

- **The transport contract's own guarantees** (D-15, BACKLOG FB-164, FB-386). A failed batch is sent again, so a record can reach the hub twice; since FB-374 the hub's store keeps it once (`verify-hub-record-store`), and the cases report how many were sent twice. The contract's own answer (how many were new), its order (live values first) and its window are not built.
- **A restart of the module.** The outbox is in memory: what waits is lost with the process (BACKLOG FB-383).
- **The database itself.** The store-and-forward cases end by reading the hub's store back, and one case cuts the store instead of the wire; that store keeps the database's promises in memory. The promises against a real database belong to `verify-hub-record-store`.
- **A real network.** forge-ot runs in the hub's process, so the comms loss is on a relay inside the test (the owner's choice of 2026-11-30). The same cases over a network wait until a module runs as its own service.
- **TLS on the link.** A hub whose link server uses TLS leaves the hosted module not linked, with the cause, until machine identity is built (D-21, FB-385).
- **forge-ot's audit and changeover records**, which still reach the hub in-process and not over the link (BACKLOG FB-382).
- **What the hub does with a record** once it has taken it: validation, storage (`verify-hub-record-store`), context (step 7). The hub does not yet show a module as lost while comms are down.
- More than one link at once, and any size beyond the bounds above.
