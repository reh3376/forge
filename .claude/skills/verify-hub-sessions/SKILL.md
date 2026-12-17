---
name: verify-hub-sessions
description: "Check a change to how a hub keeps a module's session (at most one session per module id, always; a Register is refused SESSION_ACTIVE exactly when the module has a session that has not said goodbye, had its last call inside the window, is not the caller's own under mutual TLS, and either has been used, or belongs to another instance, or is bound to another certificate; a goodbye ends the session before anything that can wait; after a session ends no batch begins to be taken under it and no command is sent to it; a session id never leaves the link, and everything shown carries its label) against every sequence of Registers, calls, goodbyes and time passing in a bound, on the real servicer behind the real gRPC door. Use when a change touches forge-hub/src/python/forge_hub/link/hub_server.py (AdapterSession, _get_session, check_session, _replaceable, _open_session, _end_session, stop, describe_sessions, stale_seconds, the SESSION_ causes), the session's end in forge_hub/link/hub_ingest.py (stop, on_session_ended, on_session_replaced, receive_record, _flush, end_of_stream, snapshot), the doors' session refusals and the Ingest answer in forge_hub/link/grpc_server.py, the write-back callbacks in forge_core/link/spoke_callback.py (register_callback, forget, _client), the label in forge_core/link/session_label.py, or the registry's said_goodbye in forge_hub/api/registry.py; or for 'can a second caller take over a running module', 'why was this Register refused SESSION_ACTIVE', 'does a module that restarts have to wait', 'can a command reach a module that said goodbye', 'verify the sessions'."
---

# Verify the hub's sessions

## The promise and the harm

**Promise** (D-15 T-4 as amended on 2026-11-19 and T-8, `docs/decisions/transport-contract.md`; row 15 of `docs/decisions/a-hub-that-does-not-stop.md`; FB-292, FB-459):

1. **Law 1.** At most one session per module id exists, always.
2. **Law 2.** A Register is refused `SESSION_ACTIVE` exactly when the module has a session that has not said goodbye, whose last call is inside the window (`stale_seconds`, 90), that is not the caller's own under mutual TLS, and that either has been used, or belongs to another instance, or is bound to another certificate. In every other case it is admitted, and what it replaced is recorded, saying whether it was ever used. "Used" is one fact: a call other than Register found the session. The refused caller is told the session's age and nothing more about it.
3. **Law 3.** After a session ends (its goodbye, or a replacement), no batch begins to be taken under it and no command is sent to it: every call naming it is `SESSION_UNKNOWN`, nothing is kept for it, and its write-back callback is gone. A batch whose turn began before the end is completed and answered as it was decided. The goodbye ends the session before anything that can wait, and stores nothing: what is still buffered belongs to a stream the hub has not answered, which is refused and which its module sends again under its next session.
4. **Law 4.** What the hub answered as taken before the goodbye is stored. This is the record store's check, run unchanged: `.claude/skills/verify-hub-record-store`.

**Harm if it breaks:** a second caller takes over a running module's session, its records and its write-backs (law 2 too loose); or a module that left properly, or never saw the answer to its Register, is cut off for the whole window, with no sight of the plant and an outbox that fills (law 2 too tight: measured before FB-459 as 91 s and 102 s, against the 10 s of A-25); or a command is sent to a module that said goodbye, or a record is answered as taken under a session that is gone and is never stored (law 3: found by the builder of FB-459 on the code before it, a stream still open when the goodbye came).

The instance id a Register carries is a claim, not an identity. It lets a Register replace a session no call has used, of the same instance, and of the same certificate identity when the session has one, and nothing more: a used session is replaced only when it is stale, or by the same certificate identity under mutual TLS. No link has a certificate today (FB-385), so a module that crashed and comes back inside the window waits it out.

A session id is the only proof of a session on a link without certificates. It never leaves the link between a module and its hub: a module's status, the hub's `/v1/info`, its ingest statistics, its ingest log, its session events, its write-back targets and every log line show the session's label (`forge_core.link.session_label.label`: the first 12 hex characters of the SHA-256 of the id), which proves nothing and matches a module's status with the hub's. An ingest-log row stored before the label is shown as its label.

## Does your change touch it

| File | What the check covers in it |
|---|---|
| `forge-hub/src/python/forge_hub/link/hub_server.py` | `AdapterSession` (`used`, `last_seen`, `peer`, `instance_id`); `_get_session` and `check_session` (a found session is touched and is used from then on); `_replaceable` (stale; the same certificate identity; unused and the same instance); `_open_session` (who is kept out, what is replaced, the new session in place before anything is awaited); `_end_session` (the one way a session ends); `stop` (the goodbye); the events `SESSION_ACTIVE`, `SESSION_REPLACED`, `SESSION_ENDED`, `SESSION_UNKNOWN` |
| `forge-hub/src/python/forge_hub/link/hub_ingest.py` | `stop` (the session ends before anything is awaited and stores nothing; then the registry is told: the admission ends, the module shows stopped); `on_session_ended` (the ingest state and the write-back callback go with the session); `_flush` (a batch is taken only if its turn began while the session stood); `receive_record` and `end_of_stream` (the answer waits for the session's turn; a stream whose session ended is refused, never answered as taken); `snapshot` (the label) |
| `forge-hub/src/python/forge_hub/link/grpc_server.py` | the doors: each call's session refusal by name, with its trailer; the Ingest answer for a stream whose session ended mid-stream |
| `forge-core/src/python/forge_core/link/spoke_callback.py` | `WriteDispatcher.forget`, `register_callback` (a new target drops the channel kept for another) and `_client` (a channel is kept only if it is still the module's current callback once open; otherwise the call is refused `no_callback`, never sent) |
| `forge-core/src/python/forge_core/link/session_label.py` | `label`, `is_label`: what is shown of a session, by the hub and by the link alike |
| `forge-core/src/python/forge_core/link/spoke_client.py` | `InMemoryChannel.send_stream`: the in-process path names the stream's session and answers only after `end_of_stream` |
| `forge-hub/src/python/forge_hub/api/registry.py` | `said_goodbye` (the admission ends with the session; the asking doors refuse `not-admitted`), `ingest_log` (a stored id shown as its label) |

**Sync commit:** `2c887623` (2026-12-14, FB-459, PR 251: a goodbye ends the session, an unused session is replaced by its own instance, and the laws are new). Checked again with FB-459 (`2c887623`, PR 251, 2026-12-14), after the gate-2 review: the instance id never beats a certificate (law 2's oracle gained the clause; the thirteen cases became fifteen and the counts changed); a goodbye ends the session before anything that can wait and stores nothing; a batch is taken only if its turn began while the session stood (law 3's words); a session id is shown nowhere, only its label; a command is never sent over a channel opened for a session that ended; a goodbye ends the admission (`37 passed`). Checked again with FB-460 (`3a948769`, PR 252, 2026-12-15, with the fixes of its gate-2 review): `_flush_one`, inside the session's turn, waits on the hub's one shared read of its kept clock judgements and on no write of them and refuses the batch of a module whose clock is refused by then, before it is taken, so a batch is still taken only if its turn began while the session stood; `flush_all` passes over a clock-refused session; a goodbye does not clear a clock refusal (`.claude/skills/verify-hub-clock-gate`, law 2). The laws and the counts are unchanged (`37 passed`). See what changed since: Checked again with FB-428's first part (`1d851a19`, PR 255, 2026-12-16): `receive_record` reads through the one reader; no promise changes, `37 passed`.

```bash
git log --oneline <sync>..HEAD -- forge-hub/src/python/forge_hub/link/hub_server.py forge-hub/src/python/forge_hub/link/hub_ingest.py forge-hub/src/python/forge_hub/link/grpc_server.py forge-core/src/python/forge_core/link/spoke_callback.py
```

If that prints commits you did not check, read "When the code changes on purpose" before you trust a pass, and move the sync commit only after confirming the check still describes the code.

## Run it

```bash
uv run pytest forge-hub/tests/link/test_session_laws.py forge-hub/tests/link/test_session_returns.py forge-hub/tests/link/test_session_identity.py forge-hub/tests/link/test_session_label.py -q
```

About twenty seconds; nothing beyond the locked dependencies, and no running service (the hub runs in the test process, on a link server of its own on a free port where one is needed). The expected result at the sync commit is `37 passed`. To go deeper, once, when the rule of who may replace a session changes:

```bash
FORGE_SESSION_LAWS_DEPTH=6 uv run pytest forge-hub/tests/link/test_session_laws.py -q
```

911,760 sequences, a few minutes.

## What it does

It is not a model. Every sequence runs the real `HubIngestServicer` behind the real gRPC door (`ForgeAdapterServiceServicer`), with the real `WriteDispatcher`, a monotonic clock the test moves, and a call context that carries a peer's certificate identity as mutual TLS gives it.

- **Every sequence** (`test_laws`' style; `test_session_laws.py::test_every_sequence_keeps_the_laws`): eleven steps (a Register by instance `a` or `b`, with no peer or with peer `p` or `q`; a call on the newest session by its own peer, with a write-back callback; an Ingest on the session opened before it; a goodbye; time passing to 89 s or to 91 s), every sequence of five: 84,672. After every step the hub is compared with an oracle that states the laws from the steps alone and shares no code with the servicer: the one session that stands, nothing kept for an ended one, the callback's target. After the last step every call is made on every session that ended, and a command is sent through the dispatcher.
- **The bound** (`test_the_bound`): the counts at depths 3 and 4, and the fifteen cases of laws 2 and 3 are all reached (the first Register; after a goodbye; replacing a stale used or unused session; the same peer's used or unused; the same instance's unused; refused by a used session, by another instance's unused session, and by its own instance's unused session bound to another certificate, each to a caller with a certificate and to one with none; a call on a session that said goodbye, or was replaced).
- **Able to fail** (`test_a_hub_that_breaks_a_law_is_caught`): six servicers that each break a law are caught within depth 4: one that keeps a replaced session; one where any instance replaces an unused session; one where a used session never counts as used; one where a goodbye keeps the session; one where an ended session keeps its callback; one where an ended session still answers.
- **By example, on the real hub app and the real link** (`test_session_returns.py`): a module that says goodbye and starts again is admitted at once; a module that never saw the answer to its Register is admitted at once; a second instance is still refused; a stranger with another instance id cannot replace an unused session; after a goodbye the module is not admitted (the asking doors refuse it `not-admitted`) until its next Register. The hosted forge-ot stopped and started twice in a running hub: `tests/api/test_ot_host.py`.
- **The session's identity** (`test_session_identity.py`, FB-292): unguessable ids, a call bound to the identity that opened its session, a second Register that cannot take over a running module, the instance id that never beats a certificate; a stream still open when the goodbye came, refused and not answered as taken with the store up and down; a goodbye that ends the session though its caller stops waiting on a slow store or a slow registry; a stream whose records the goodbye found buffered, and one that ends during the goodbye, taking nothing; a batch whose turn began before the goodbye completed and answered, and batches that waited for their turn not judged; the in-process channel answering only once the stream is stored; a command dispatched while its channel opens across a goodbye, to another address and to the same one, refused and never sent.
- **The label** (`test_session_label.py`): on the real hub app with the hosted forge-ot linked and a module that sent a batch, no GET route the app serves (`/v1/health` and `/readyz` aside: they ask the infrastructure and show no session), no `forge adapter` command and no log line of a Register, a batch or a goodbye holds an open session's id or 16 characters of it in a row; a Stop under any label the pages show is `SESSION_UNKNOWN`.

## Reading a failure

A failure of the exhaustive test reads `after [steps]: law N: what differed`, for example:

```
after [reg a -, reg a -, reg a -, use, reg a -]: law 2: the Register was admitted; the law says refused SESSION_ACTIVE
```

Three Registers by instance `a` with no peer (each replaced the unused session before it), a call on the third session, then a fourth Register of the same instance, which was admitted. The instance id let a caller replace a used session: that is a takeover. The oracle is right when it follows the promise above; fix the servicer, never the oracle.

- `law 1: the module has 2 sessions`: a replaced session was not ended.
- `law 2: ... admitted; the law says refused` after a Register with a certificate and one with another or none: the instance id beat a certificate.
- `law 3: session N, which said goodbye, still stands`, or `the write-back callback is session N's`: the goodbye did not end the session, or something kept for it outlived it.
- `test_the_bound` fails on a count: the steps or the laws changed. Update `SEQUENCES` only after confirming the change was meant.

A finding is reported with its counterexample and written to `BACKLOG.md`. The check is never weakened to pass.

## When the code changes on purpose

1. Change the promise first: the oracle in `test_session_laws.py` (`Oracle`), from the signed clause, independent of the servicer.
2. A new way a session may be replaced (machine identity, FB-385; several instances of one module, forge-display) is a new step of the sequences and new cases in `test_the_bound`; run depth 6 once.
3. A new thing kept for a session goes with the session in `on_session_ended`, and the comparison after every step names it.
4. Move the sync commit after the check passes on the changed code.

## What it does not cover

- **Machine identity**: under mutual TLS the same certificate replaces its own session; no link has a certificate today (FB-385, D-21 step 2), so a crashed module inside the window waits.
- **The last will** (D-15 T-8) and the keepalive: not built (FB-164).
- **A hub that starts again**: sessions are in the hub's memory and are made again at each module's next Register (A-25 HS-5 state 1, HS-6).
- **The admission decision** made before a session opens: `.claude/skills/verify-admission`.
- **What a module's link does** with `SESSION_UNKNOWN` and with a refusal: `.claude/skills/verify-module-link`.
- **A stranger's valid Register as a probe of a module's clock** (FB-496).
- **A stream longer than a batch**, taken in part and then refused at its session's end: the part taken was judged under the session that ended, and when the module sends the stream again a value read again can be stored a second time (as before FB-459).
- **The hub's shutdown flush** (`flush_all`): when it holds a stream's records and the store fails, the stream's end can still be answered as taken.
