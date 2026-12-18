---
name: verify-clock-judgement
description: "Check a change to how a value's time is judged between the readings of its clock (the true time lies within the stored time plus or minus its margin; no two values are ordered wrongly; no value is judged before a reading of its clock taken after it arrived; a value whose readings disagree, or that a clock set back could have stamped twice, is never marked reliable) against every sequence of clock behaviours in a bound. Use when a change touches forge-core/src/python/forge_core/clock_judgement.py (ClockJudge, Reading, Judgement, Condition, judge, observe, missed, _bracket, _older_than_kept, _judge_condition, DRIFT_BOUND, UNREADABLE_AFTER, KEEP_SECONDS), anything that feeds it readings or asks it for a judgement (forge-ot's connection manager in control/connections.py: _first_readings, granularity_of, _probe, _take, _read_once, _after_reading, read_clock; the adapter's waiting room in adapter.py: _on_tag_change, _snapshot, _judge, _release, _release_one, _on_clock_state, collect, time_of, WAITING_LIMIT; the record builder's judgement path in context/record_builder.py; the i3X value in i3x/router.py; the clock refusal and write mark in control/runtime.py and audit.py), the simulated machine's clock in deploy/sample-site/simulated_machine.py, or the design record docs/decisions/ordering-events-across-clocks.md; or for 'can two events be stored in the wrong order', 'what happens when a controller's clock is set', 'is this margin honest', 'verify the clock judgement'."
---

# Verify the clock judgement

## The promise and the harm

**Promise** (`docs/decisions/ordering-events-across-clocks.md`, signed by the owner on 2026-12-01): every time Forge stores is master time with an honest margin, so that for any two events Forge says which came first, or "too close to tell", and is never wrong. In four statements:

1. **L-2.** The true time of a value lies within its stored time plus or minus its margin, for every clock whose rate stays within the drift bound (500 ppm), and whether or not the clock was set between two readings.
2. **L-1.** Forge orders two values only when their margins do not overlap, and is then never wrong.
3. **L-3, the waiting half.** No value is judged before a reading of its clock taken after the value arrived, in Forge's time: a reading whose request left after the arrival, since the server can read its clock anywhere in the exchange (a reading in flight when the value arrived may have read it before the value was stamped); never in the clock's own time, since after a clock is set back a new stamp can look old.
4. A value is marked reliable for sequence only when one pair of readings could hold its stamp, those readings agree within the drift bound, and its margin is within the clock's class.

And in forge-ot, where the judge is wired (FB-389 part 2), the waiting room's laws:

5. **W-1 (L-6, O-6).** No value is lost for its clock's sake: every value with a stamp is delivered once or still waits for a reading after it; a value with no stamp is refused at once and counted, never held.
6. **W-2.** The values of one connection are delivered in the order they arrived.
7. **W-3 (L-3's waiting half).** A record marked reliable was judged after a reading of its clock taken after the value arrived; a value let go sooner (a full room, a clock become unreadable, a collect) is marked not reliable.
8. **W-4.** Once a reading is taken after every arrival, or the module stops, nothing waits. **W-5 (L-2 on the wiring).** Each record's true time lies within its stored time plus or minus its margin.

**Harm if it breaks:** events from two controllers are stored in the wrong order while each claims to be right to the millisecond, and every decision made from the sequence is made on a falsehood. The owner, 2026-11-30: "If a given sequence of data / events cannot reliably say what came first ... forge is not meeting one of its core objectives. That is an unacceptable state of operations." Before FB-389, today's estimate put 2,434 pairs of events in the wrong order after a controller's clock was set an hour forward, and the first design of FB-389 up to 6,234.

## Does your change touch it

| File | What the check covers in it |
|---|---|
| `forge-core/src/python/forge_core/clock_judgement.py` | everything: `Reading` (its offset and uncertainty), `ClockJudge.judge` (the wait, the candidates, the span, the causes), `_bracket`, `_older_than_kept`, `observe`, `missed`, the conditions and `describe` |
| `docs/decisions/ordering-events-across-clocks.md` | §3 (the laws) and §5.1 to §5.5 (the rules the code follows) |
| `forge-modules/forge-ot/src/python/forge_ot/adapter.py` | the waiting room, exhaustively (W-1 to W-5): `_on_tag_change`, `_snapshot`, `_judge`, `_release`, `_release_one`, `_on_clock_state`, `WAITING_LIMIT`; by example: `collect`, `time_of`, the device-declaration check (FB-414) |
| `forge-modules/forge-ot/src/python/forge_ot/control/connections.py` | by example: the first readings before a subscription (FB-412), the granularity and the source chosen, only the probe's own exchange taken (FB-406), a probe with no time counted (FB-411), the conditions and their listeners, one place naming a clock (FB-407) |
| `forge-modules/forge-ot/src/python/forge_ot/context/record_builder.py`, `i3x/router.py`, `control/runtime.py`, `control/audit.py` | by example: a record built from a judgement, an i3X value's time (FB-413), writes refused only while the clock is unread or unreadable, marked when it is in fault (O-7), an interlock that cannot read its check tag (FB-408) |
| `deploy/sample-site/simulated_machine.py` | on the real wire: a machine whose clock is 300 s ahead and is then set 0.4 s forward while it runs |

**Sync commit:** `4f4ceaa9` (2026-12-01, FB-389 part 2, PR 223): the judgement of part 1 and the wiring of part 2. Checked again with FB-375 (`d67f73d6`, PR 237, 2026-12-07): in `adapter.py` the hook `_on_clock_state` now leaves the adapter degraded, with the cause named again, while tag definitions stand refused; nothing of a clock's judgement or of the waiting room changed (`91 passed` with the waiting room, the reasons and the values that wait). Checked again with FB-420 part 2 reduced to the reason (`302a212e`, PR 227, 2026-12-04): the adapter puts why a value is not reliable on its record (`reason_of`: why it was let go early, else the judge's `Doubt`, each a code of the governed list `time-doubts`), names the full room's cause (`RELEASED_ROOM_FULL`) and counts by that code; the old `ClockEstimate` and the `clock` argument of `resolve_source_stamp`, which nothing passed, are gone. No judgement and no release changed, and the check passed unchanged (`28`, `38` and `1 passed`). That every value marked not reliable says why is `tests/modules/ot/context/test_reasons.py`, now part of the second command (`44 passed`): every combination of how a value was let go and what the judge said of it, and the adapter with the real judge through every sequence of five steps in which values arrive while the clock is read, missed, set forward and set back (`FORGE_REASONS_DEPTH=6` goes deeper: 31,250 sequences, about six seconds). Checked again on 2026-12-17 (this change, with FB-428's second part): none of the covered code changed, and no promise does. The real-wire test changed after it failed once in CI (PR 256) on a run where the machine counted a part before forge-ot first read its clock: Forge marked that value `before-readings`, rightly, and the test had taken every marked value but those with the earliest stamp for one around the step. It failed the same way on the code before, at a slower start. See what changed since:

```bash
git log --oneline <sync>..HEAD -- forge-core/src/python/forge_core/clock_judgement.py docs/decisions/ordering-events-across-clocks.md forge-modules/forge-ot/src/python/forge_ot/adapter.py forge-modules/forge-ot/src/python/forge_ot/control/connections.py forge-modules/forge-ot/src/python/forge_ot/context/record_builder.py deploy/sample-site/simulated_machine.py
```

If that prints commits you did not check, look before you trust a pass. Move the sync commit forward only after you have confirmed that the check still describes the code.

## Run it

```bash
uv run pytest forge-core/tests/core/test_clock_judgement_exhaustive.py forge-core/tests/core/test_clock_judgement.py -q
uv run pytest tests/modules/ot/context/test_waiting_room_exhaustive.py tests/modules/ot/context/test_values_wait_for_the_clock.py tests/modules/ot/control/test_connection_clocks.py tests/modules/ot/context/test_reasons.py -q
uv run pytest tests/sample_site/test_a_machines_own_clock.py -q
```

About ten, four and ten seconds; expected `28 passed`, `82 passed` and `1 passed`. They need nothing beyond the locked dependencies; the last runs a simulated machine on a free local port.

The deeper runs, about three minutes and four seconds, for a change to the judgement or the waiting room:

```bash
FORGE_CLOCK_JUDGEMENT_DEPTH=5 uv run pytest forge-core/tests/core/test_clock_judgement_exhaustive.py -q
FORGE_WAITING_ROOM_DEPTH=7 uv run pytest tests/modules/ot/context/test_waiting_room_exhaustive.py -q
```

## What it does

- **Every sequence** of four intervals between readings (55,648; 839,392 at depth 5): in each interval the clock holds steady, drifts fast or slow at exactly the bound, is set 0.4 s forward or back in the middle of the interval or late in it, inside the exchange of the reading that ends it, or the reading that ends the interval is missing; and the server reads its clock for that reading at nine tenths of the way to one end of the exchange or the other, so a late step can fall after it. Readings come once a second, the signed default (O-8). Values occur early and late in every interval and inside the exchange that ends it, and arrive at once or two and a half intervals late. A truth model knows the clock's offset at every instant. Left out: a clock set twice between two readings (see below).
- **After the run:** every value judged is held to L-2, every pair to L-1, every value to the wait, and no value is reliable with a margin wider than the class.
- **A coarse world:** the same at depth 3 with a server whose time is good only to 0.2 s, a reading up to that stale.
- **Able to fail:** six broken judges must each be caught: one that waits in the clock's own time; one that waits for a reading whose middle came after the value arrived (the rule part 1 shipped, found by the attack on part 2); one that takes the first pair of readings that could hold a stamp; the first design, a live estimate (B); one that takes where two agreeing readings overlap instead of their span; and a coarse server taken as fine.
- **Not only honest, useful:** a steady clock five minutes off is reliable with a margin under 3 ms; a clock slewed by NTP is reliable at the 500 ppm bound, and a 100 ppm bound raises a false fault on it when readings are 30 s apart.
- **The waiting room** (`test_waiting_room_exhaustive.py`): every sequence of six steps (16,384 of seven at depth 7) over four actions, each ending in a last reading and again in the module stopping, on the real adapter, its connection manager and the real judge: a value with a stamp arrives, a value with none arrives, the clock is read, a reading brings no time (three make the clock unreadable and release what waits). The room holds two, so a third value fills it. Four broken rooms must each be caught: stampless values that wait (the first wiring of part 2, found by this check), a full room that drops, a release newest first, and values judged as they arrive (shape B). A scratch removal of the release at stop is caught too (`'vvvvvvs': W-1 ... lost [5.0, 6.0]`).
- **On the real wire** (`test_a_machines_own_clock.py`): the simulated machine's clock 300 s ahead of Forge's, then set 0.4 s forward while it makes parts; every stored record is held to the truth (L-2), the step is said at once on the status (L-4) and nothing stops; the values around the step are marked `moved` with a margin that covers it, and the values stamped before the clock was first read are marked `before-readings` (L-6): those the machine started with, known by their stamp, and a part it counted before the first reading on a slower start, whose mark is held to the truth (it was made before the test saw the clock read). A failure names each record, its mark and its margin. One other mark is let through, by name, until FB-471 is fixed: `repeated` on a value stamped within a few milliseconds of a reading, though the clock is only set forward here; any other mark fails.
- **By example** (`test_clock_judgement.py`): the conditions (never read, unreadable after three readings without a time whatever the cause, readable again after three, wide after a step and steady again after it), a stamp older than every reading kept, what the judge says of its clock, and what it refuses.

## Reading a failure

- `('steady', 'set back', ...) (-0.9, ...): L-2: a value that occurred at 3.70 s was stored at ...`: the behaviours and the readings' errors are the counterexample. Play it with `play(behaviours, errors)` in the exhaustive test's module.
- `... judged with no reading after it`: the wait is broken. Look at the first test in `judge`.
- `L-2` after a step back: a candidate was dropped (the span over every candidate, `low = min(...)`, `high = max(...)`).
- `L-2` with a coarse server: a margin narrower than the readings' own uncertainty, often the overlap of two windows where their span belongs.
- `L-1` without `L-2`: impossible while L-2 holds; look at the check, not the code.
- `'vvvvvb': W-1: 1 values came with no stamp and 0 were refused`: the sequence of actions is the counterexample (`v` a value with a stamp, `b` one with none, `r` a reading, `m` a reading with no time). Play it with `play(sequence)` in the waiting room's module. A W-1 with values lost: a release that drops, or a value that cannot be judged held at the head of the room.
- `W-3`: a value delivered as reliable before a reading after it; look at `_release` and `_judge` (only `judge`, never `judge_without_next`, may mark a value reliable).

A finding is reported with its counterexample and written to `BACKLOG.md`. The check is never weakened to pass.

## When the code changes on purpose

1. Change the statement first: the laws in the design record and the docstring of the exhaustive test.
2. A new behaviour of a clock (a wander inside an interval, a step at another point) goes into `BEHAVIOURS` and `Truth.offset`; a new kind of reading into `play`'s `reading`.
3. A new rule gets a broken judge that breaks it, in the parametrised test.
4. Run both commands. Then make a scratch change in `clock_judgement.py` that breaks the rule, see the check fail with a readable counterexample, and undo it. A scratch change that only widens margins (counting readings after a value's arrival as candidates) is not caught, rightly: it costs precision, never honesty.
5. Update the table of covered files and move the sync commit to the commit you confirmed.

## What it does not cover

- **Where readings come from**, exhaustively. The probe, the response header and the burst that finds a server's granularity are held by example (`test_connection_clocks.py`) and on the real wire, not over every sequence.
- **More than one connection** in the waiting room's check: each connection has a room of its own, so W-2 holds per connection; values of two connections are ordered by their margins (L-1), not by the room.
- **The sampling bound** of a polled value (FB-415): added to the margin after the judgement, not by it; a gateway's own scan is declared per connection (`server_scan_ms`), and checking it against the spacing of the stamps it sends is written to the backlog.
- **Clocks that wander faster than the bound** inside one interval, and steps at other points of an interval than its middle or its end.
- **A clock set twice between two readings**, out and back, a second apart: both readings show the same offset, no reader can see it, and the design does not claim to (the record's "an unseen step", singular). Such sequences are left out of the proof (`one_step_between_readings`); the owner, 2026-12-01: only conditions that could exist are explored.
- **Reading records back in order** (the read routes, views and data products, L-1 and L-6 there): FB-389's fourth part.
