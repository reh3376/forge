---
name: verify-hub-record-store
description: "Check a change to how the hub stores records and gives them back (a batch the hub answers as taken is stored, and a batch it could not store is never answered as taken; the store keeps each record id once, and a value a module reads again at a start is held already while nothing the machine did is; what is read back is what was stored, every field and every kind of value; a tag's history comes back in the order of the times read; a store that cannot be reached says so and is never replaced by memory) against every sequence in a bound, and against a real TimescaleDB. Use when a change touches forge-hub/src/python/forge_hub/storage/record_store.py (StoreUnavailableError, Stored, FirstRecords, READ_AGAIN_WINDOW, COLUMNS, to_row, from_row, encode_value, decode_value, TimescaleRecordStore, MemoryRecordStore, take, _take, _to_look_at, _last_word, _last_said), the table forge_ts.contextual_records or its migrations (013, 014), IngestPipeline._write, _curate, ingest or persist in forge_hub/ingest/pipeline.py, HubIngestServicer._flush, _flush_one or flush_all and SessionIngestState (firsts, one_at_a_time), the Ingest answer in forge_hub/link/grpc_server.py (STORAGE_UNAVAILABLE), the record store wiring, the read routes /v1/records and /v1/records/latest or hub_app in forge_hub/api/main.py, the fields of ContextualRecord, or stage 3 of deploy/sample-site/line_check.py; when the asyncpg or TimescaleDB version moves; or for 'can a record be lost at the database', 'is a record stored twice', 'what does a restart do to the plant's record', 'does the hub keep every field', 'what happens when the database is down', 'verify the record store'."
---

# Verify the hub's record store

## The promise and the harm

**Promise:** what the hub says it has taken, it has stored, and gives back as it was. In six statements:

1. A batch the hub answers as taken is stored: each record of it is newly stored, was held already, or is refused for a cause that is counted. A batch the hub could not store is never answered as taken: the hub refuses it with the cause `STORAGE_UNAVAILABLE`, and the module keeps it and sends it again (transport contract T-5, T-6). A stream counts as received on its session only when it is answered as taken, so the two ends of the link agree whatever happened in between: a stream stored in part and then refused, or one whose module stopped waiting, counts for nothing until it comes again. A stream is answered only after the session's turn, so a batch of it being written is finished first; and since FB-459 a module's goodbye ends its session and stores nothing: a stream still open then is refused `SESSION_UNKNOWN`, never answered as taken, and comes again whole under the module's next session.
2. The store keeps each record once, however often it is sent, also twice in one batch: its key is the record's id and the time it was read. A record that comes again is counted as already held, in the answer and in the hub's lasting counts, and is not curated again. A store that fails part of the way through a batch says which records it kept; those are counted as stored and curated then, once.
3. What is read back is what was stored: every field of the record and every kind of value. The text "42" is not the number 42; a value that is not a number is a float like any other; a text padded with NULs, as a controller pads one, comes back with them. What no row can hold is refused by the field's name before any store is asked, the same by the database and by the memory store: a NUL or half a surrogate pair in an identifier, a time at the calendar's edge, a JSON value that would not come back as it went in.
4. A tag's history comes back in the order of the times its values were read, whatever order they arrived in. A history cut short says so and names the place to go on from, a time and a record id: a reader who follows it gets every record once, however many share one time.
5. A store that cannot be reached says so, with the cause and since when, on the hub's info, on health and to whoever reads or writes. It is never replaced by memory. A read that fails is an error with its cause, never an empty list, and a read that asks what no store can be asked is refused. Nothing waits without a limit: a write or a read is answered within six seconds, inside a module's ten for its hub, and health's check within two, inside health's three; a database that stalls leaves no pool behind. A deadlock is tried again and is not an outage. No secret is part of a cause: the address's user and password are escaped where it is built, and taken out of whatever a fault says.
6. A value a module reads again is not stored again, and nothing the machine did is lost for it. A module that starts reports every tag once, as it stands: the first record of a tag in a session is held already when it says what the store holds as that tag's last word (the same source clock, stamp, value and quality; last by arrival, within two hours of its time), and the same record sent again gets the answer it got. Every other record is written as before. When the last word cannot be told, the record is stored. A session's batches are taken one at a time (`docs/decisions/one-observation-stored-once.md`), and a batch is taken under a session only if its turn began while the session stood: a value read again in a stream the goodbye cut short is judged once, under the session that sends it again (FB-459).

**Harm if it breaks:** the plant's record has holes or doubles and nothing says so. Before FB-374 the running hub kept every record in memory while health reported every database reachable; the writer that existed answered a failed write with "0", stored a record sent twice as two, and kept one of a record's nine time fields. With a real database behind it, a database outage would have lost records that forge-ot believed delivered.

## Does your change touch it

| File | What the check covers in it |
|---|---|
| `forge-hub/src/python/forge_hub/storage/record_store.py` | everything: `StoreUnavailableError` and its `stored`, `Stored`, `COLUMNS`, `to_row`, `from_row`, `encode_value`, `decode_value`, `TimescaleRecordStore` (the pool, `_fit`, `_run`, `write_batch` and its record-by-record path, `history`, `latest`, `reach`), `MemoryRecordStore` |
| `forge-hub/src/python/forge_hub/storage/migrations/versions/013_*.py`, `014_*.py` and any later migration of `forge_ts.contextual_records` | the key `(record_id, time)`, the columns the store names (since 014, `time_doubt`: why a time is not reliable, FB-420), the index on `(tag_path, time)` |
| `forge-hub/src/python/forge_hub/ingest/pipeline.py` | `_write` (one call per sink, what is newly stored, what a failing store kept; a session's first records handed to a store's `take`), `_curate`, `ingest` and its `firsts`, `persist` (never compared), `IngestOutcome.already_held` |
| `forge-hub/src/python/forge_hub/link/hub_ingest.py` | `begin_ingest`, `receive_record`, `end_of_stream` and `_flush`: a stream counts as received when it is answered as taken, it is answered after the session's turn, a batch is taken only if its turn began while the session stood, and what a stream that died left behind is not carried into the next; `stop`, which stores nothing (FB-459); `flush_all`; `SessionIngestState.firsts` and `one_at_a_time`, `_flush_one`: a session's batches are taken one at a time, with what the session sent first for each tag |
| `forge-core/src/python/forge_core/link/spoke_client.py` | `InMemoryChannel.send_stream`: the in-process path answers a stream only after the hub's `end_of_stream` has stored it (FB-459) |
| `forge-hub/src/python/forge_hub/link/spoke_pull.py` | `SubscriptionManager._flush` and `_consume`: a subscription keeps what it could not store, says so, and stores it when the store is back; the buffer's limit and its count of what was let go |
| `forge-hub/src/python/forge_hub/storage/config.py` | `_address`: the user and password escaped in every database address |
| `forge-hub/src/python/forge_hub/link/grpc_server.py` | the `Ingest` answer for a batch that could not be stored |
| `forge-hub/src/python/forge_hub/api/main.py` | `create_app(record_store=...)`, the store opened first and closed last, the `record-store` health check, `/v1/records`, `/v1/records/latest`, `/v1/info`, and `hub_app`, the app the image runs |
| `forge-core/src/python/forge_core/models/contextual_record.py` | a field added to the record: the walk fails by name until the table and the store carry it |
| `deploy/sample-site/line_check.py`, `.github/workflows/ci.yml` | stage 3, and the hub restart and database stop CI holds it to |

**Sync commit:** `3a0747fa` (2026-12-04, FB-419, PR 230: the sixth statement, a value read again at a start is held already; `FirstRecords`, the stores' `take`, the session's first records and one batch at a time in the hub's ingest, and stage 3's signal for it). Confirmed: `268 passed`, `7 passed` at depth 8, the new exhaustive check at depth 7 (`3 passed`, 16,384 sequences), and nine tests on a real TimescaleDB at 014. The sync commit before it was `302a212e` (2026-12-04, FB-420 part 2 reduced to the reason, PR 227): each record keeps why its time is not reliable (`time_doubt`, migration 014), a row marked not reliable with no reason is refused by name, and the store counts in memory the records it newly stores as not reliable, by module, clock and reason, on its status. No promise changed. Confirmed: `180 passed`, `7 passed` at depth 8, and the six tests on a real TimescaleDB at 014. On that database 014 was refused over a record stored at 013 with the mark (the database stayed at 013), applied over a table of reliable records, and was not taken back while a record held a reason. The sync commit before it was `9b6d3f10` (2026-11-30, FB-374, PR 221). See what changed since: Checked again with FB-375 (`d67f73d6`, PR 237, 2026-12-07): the line's check gained stage 7 and can post a question to the hub; stage 3, the store and the hub's ingest are unchanged, and `create_app` takes the hub's shift calendars beside its store (`268 passed`). Checked again with FB-123 (`936f0c12`, PR 246, 2026-12-13): the REST ingest is retired, and with it the two helpers of `IngestPipeline` only it used; `ingest`, `persist`, `_write`, the stores, the hub's gRPC ingest and the read routes are unchanged (`268 passed`). Checked again with FB-164's first part (`dda9d9d6`, PR 247, 2026-12-13): `create_app` takes the hub's contract releases beside its store, and Register agrees a release before a session exists; the store, the pipeline and the Ingest answer are unchanged (`268 passed`). Checked again with FB-459 (`2c887623`, PR 251, 2026-12-14): a goodbye ends the session and stores nothing; a stream is answered after its session's turn, and a batch is taken only if its turn began while the session stood; the in-process channel answers a stream only once it is stored. The command's assertions are unchanged; the one-at-a-time test's second batch is now the stream's end where it was the goodbye's flush, the line check's fakes show the session's label, and the read-again case across a goodbye and a return is added (`269 passed`).

```bash
git log --oneline <sync>..HEAD -- forge-hub/src/python/forge_hub/storage/record_store.py forge-hub/src/python/forge_hub/storage/migrations/ forge-hub/src/python/forge_hub/ingest/pipeline.py forge-hub/src/python/forge_hub/link/ forge-hub/src/python/forge_hub/api/main.py forge-core/src/python/forge_core/models/contextual_record.py deploy/sample-site/line_check.py
```

If that prints commits you did not check, look before you trust a pass. Move the sync commit forward only after you have confirmed that the check still describes the code.

## Run it

```bash
uv run pytest forge-hub/tests/ingest/test_stored_or_not_taken_exhaustive.py forge-hub/tests/ingest/test_pipeline_record_store.py forge-hub/tests/storage/test_record_store.py forge-hub/tests/link/test_hub_ingest_record_store.py forge-hub/tests/link/test_hub_ingest_read_again.py forge-hub/tests/api/test_records_read_api.py forge-hub/tests/api/test_pull_api.py tests/sample_site/test_line_step_3.py tests/sample_site/test_one_observation_once.py tests/sample_site/test_store_and_forward.py -q
```

Under two minutes (`269 passed`); most of it is the real-wire cases. It needs nothing beyond the locked dependencies.

The deeper run, about half a minute, for a change to the pipeline or to what a store answers:

```bash
export FORGE_RECORD_STORE_DEPTH=8
uv run pytest forge-hub/tests/ingest/test_stored_or_not_taken_exhaustive.py -q
```

**Against a real database**, for a change to the store's SQL, to the table or to a driver version. CI's Python job has no database, so these six tests say they were not run unless one is named. Start this repository's TimescaleDB alone, on a free port, as its own compose project, and never on a port or a project another stack holds:

```bash
port=$(python3 -c "import socket; s=socket.socket(); s.bind(('127.0.0.1',0)); print(s.getsockname()[1])")
compose="docker compose -p forge-store -f deploy/docker/docker-compose.yml"
TIMESCALE_PORT=$port $compose up -d --wait --no-deps timescaledb
export TIMESCALE_HOST=localhost TIMESCALE_PORT=$port
uv run python -c "from forge_hub.storage.migrations.run import run_alembic; run_alembic('upgrade', target='timescale')"
export FORGE_TEST_TIMESCALE_DSN=$(uv run python -c "from forge_hub.storage.config import StorageConfig; print(StorageConfig.from_env().timescale.dsn)")
uv run pytest forge-hub/tests/storage/test_record_store_database.py -q
$compose down -v
```

The address holds a password: put it in the variable as above and do not print it.

**On the real stack**, CI's `hub-image` job runs stage 3 of the line's check three times on every change: as it stands, after a restart of the hub, and after stopping the hub's database for twenty seconds while the simulated machine makes parts.

## What it does

- **The exhaustive check** plays every sequence of six steps (send, send again, the store goes down, the store comes back; 4,096 sequences, 65,536 at depth 8) against the real `IngestPipeline`, on a store that keeps the database's promises and on one that stores part of a batch before it fails. After every step: the store holds each record once, everything answered as taken is in it, nothing is in it that was not built, and curation was handed each stored record once. At the end the store returns, the sender sends what it kept, and the history is every record built, in the order of the times read. Five pipelines and stores that break the promise must each be caught.
- **The walk** changes each of the record's 39 fields in turn (the 39th, `timestamp.time_quality.doubt`, since FB-420) and fails, naming the field, when the row does not change or does not give the changed record back. A row from before migration 013 with no receipt time, or one marked not reliable with no reason, is refused by name: no time and no reason is invented for it. Migration 014 is not applied over such a row, so one can only have been put there by something other than the store.
- **The values** are 25 kinds and look-alikes, each stored and read back as what it was, and five records no row can hold, each refused by the field's name by both stores.
- **The store toward a database** that is down at the start, behind in its migrations, goes away, comes back, stalls, deadlocks, refuses one record of a batch, or fails between two records; toward a caller who stops waiting; and what it says of a fault that quotes a password.
- **The hub's count** of what it received: a stream stored in part and then refused, and a stream whose module stopped waiting.
- **A value read again** (FB-419). Every sequence of six actions of planned running (the value changes, the quality changes under one stamp, a planned stop and start, the store unreachable for a batch; 4,096 sequences, `FORGE_ONE_OBSERVATION_DEPTH` goes deeper) on forge-ot's real registry, adapter and judge into the hub's real servicer, pipeline and store: the store holds, in the order they arrived, exactly what the controller said and Forge saw, each once. Two broken stores are each caught: one that stores a standing value again, one that takes a return under one stamp for a value read again. By example on both stores and on a real database: the last word is by arrival, only the first record of a tag in a session is looked at, the same record sent again gets its answer, a tie decides nothing, each tag is asked about within its own two hours. On the hub's side: a planned stop and start, a module that starts again, a batch that comes again, one batch at a time (the test fails without the rule), and a value read again in a stream the goodbye cut short, held once when the stream comes again (FB-459; the store holds `[1.0, 2.0]`, where a goodbye that stored the buffer made it `[1.0, 1.0, 2.0, 2.0]`). On the real wire: three starts over one kept store, and stage 3 catching a hub that stores a standing value again.
- **The read routes**: order, the place to go on from, what is refused, an outage as 503 with its cause, an app with no store. **The pull routes**: a pull that cannot be stored says so, and a subscription keeps what it could not store.
- **The line**: the real parts in one process; six ways comms or the database are cut, each ending with the store read back through the hub; and every fault stage 3 must catch.

## Reading a failure

- `send send down send ...: step 4 (send): ...` The steps are the counterexample. Play it by hand with `play(sequence)` in the exhaustive test's module.
- `... records were answered as taken and are not stored` or `a batch of 2 was answered with 0 stored`: something between the store and the answer turned an outage into an answer. Look for an `except` that swallows `StoreUnavailableError`, or a store that returns instead of raising.
- `the store holds a record twice`: the key `(record_id, time)` or the `ON CONFLICT` clause is gone, or the memory store's key changed.
- `curation was handed N records for the M stored`: `_write` returned something other than what is newly stored, or a store that failed part of the way did not say what it kept (`StoreUnavailableError.stored`).
- `<field> is not in the row`: a field of the record has no column, or `to_row` leaves it out. Add the column in a new migration, then the field to `COLUMNS`, `to_row` and `from_row`. Never edit migration 013 or 014.
- A real-database test fails where the same test without a database passes: the SQL, the table or the driver differs from what the double assumes. The double is wrong until proved otherwise.
- `stage 3: ...` names what differs between the store and the machine's schedule: a value, an order, a record or a value twice, a signal whose newest record is not what the machine says now, a hole in the count, records lost in a restart, or more sent by forge-ot's link than the store accounts for.

A finding is reported with its counterexample and written to `BACKLOG.md`. The check is never weakened to pass.

## When the code changes on purpose

1. Change the statement first: the docstring and `broken_promise` in `forge-hub/tests/ingest/test_stored_or_not_taken_exhaustive.py`.
2. If something new can happen (the hub takes part of a batch, a second store), add a step or a store to the worlds, and a broken variant that shows the new rule failing.
3. For a new field of the record, add the column in a new migration and to `COLUMNS`, `to_row` and `from_row`; the walk's count of fields changes with it.
4. For a new kind of value, add it to `VALUES` in `tests/record_samples.py` and to `encode_value` and `decode_value`.
5. Run the commands above, the real-database one included. Then make a scratch change in the real code that breaks the new rule, see the check fail with a readable counterexample, and undo it.
6. Update the table of covered files and move the sync commit to the commit you confirmed.

## What it does not cover

- **Faults that are to be prevented** (FB-450, the owner, 2026-12-04): a hub that stops unplanned mid-write, a controller clock set while Forge is not reading it. The sixth statement is proved over planned running; its record states what happens beyond that (a clock stepped by more than two hours between two sessions leaves one second copy; a return to exactly the last stamp, value and quality after something that never reached the store is held already).
- **The order of records that share a time.** The read routes pick among them by the record id (BACKLOG FB-447); the sixth statement does not use that order, it reads by arrival.
- **The count of values stored as not reliable** (`not_reliable` on the store's status, FB-420). It is held in the hub's memory and starts again with the hub; it counts a record when the store sees it newly stored, so a write whose answer was lost is not in it, and a curated copy of a marked record is counted as one more (BACKLOG FB-445). It is tested by example on the memory store, on the double, on a real database and on the real wire, not over every sequence. It stands in until the alert and the issue exist (the alarm pipeline, after the line); the lasting fact is the reason on each record, which the walk covers.
- **The transport contract's own answer and order** (D-15, BACKLOG FB-164, FB-386): the hub does not yet tell a module how many records were new and how many it held already, live values do not go ahead of a backlog, and nothing limits how far back a record that comes again is recognised (the key recognises it for as long as the row exists). The key is the id and the time: an id that comes again with another time is another row (BACKLOG FB-403).
- **A write whose answer was lost.** When the database stored a batch and the answer never came (the connection was cut, or the caller stopped waiting), the store cannot know it. The batch comes again and is held already: no record is lost or doubled, but those records were never handed to curation (BACKLOG FB-399). Curation is not on the line until step 8.
- **The hub's other stores.** The adapter registry, data products, lineage, schemas and equipment are still in memory in the running hub, and the storage factory that would open them still turns a database that cannot be opened into nothing (BACKLOG FB-392).
- **Other ways into the pipeline.** A subscription keeps what it could not store, up to a limit, in the hub's memory; a pull (collect, backfill) that cannot be stored says so, and what the module handed over in it is gone (BACKLOG FB-394). forge-ot's audit records do not reach the pipeline at all (BACKLOG FB-391).
- **Context.** A record is stored with whatever context it arrived with; required context is counted, not enforced (the line's step 7, FB-375).
- **Every kind of value against a real database in CI.** CI's Python job has no database; on the real stack only the sample site's six signals pass through it (BACKLOG FB-396).
- **A stream longer than a batch** taken in part and then refused at its session's end: the part taken was judged under the session that ended, so when the module sends the stream again a value read again can be stored a second time (as before FB-459).
- **The hub's shutdown flush** (`flush_all`): when it holds a stream's records and the store fails, the stream's end can still be answered as taken.
- **Load.** The hub's answer waits for the database write. How many records a second that carries is not measured (BACKLOG FB-397).
- Compressed chunks, retention, more than one hub writing to one database, and any size beyond the bounds above.
