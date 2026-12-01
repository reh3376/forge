---
name: verify-clock-judgement
description: "Check a change to how a value's time is judged between the readings of its clock (the true time lies within the stored time plus or minus its margin; no two values are ordered wrongly; no value is judged before a reading of its clock taken after it arrived; a value whose readings disagree, or that a clock set back could have stamped twice, is never marked reliable) against every sequence of clock behaviours in a bound. Use when a change touches forge-core/src/python/forge_core/clock_judgement.py (ClockJudge, Reading, Judgement, Condition, judge, observe, missed, _bracket, _older_than_kept, _judge_condition, DRIFT_BOUND, UNREADABLE_AFTER, KEEP_SECONDS), anything that feeds it readings or asks it for a judgement (forge-ot's connection manager and record builder, once FB-389's second part wires them), or the design record docs/decisions/ordering-events-across-clocks.md; or for 'can two events be stored in the wrong order', 'what happens when a controller's clock is set', 'is this margin honest', 'verify the clock judgement'."
---

# Verify the clock judgement

## The promise and the harm

**Promise** (`docs/decisions/ordering-events-across-clocks.md`, signed by the owner on 2026-12-01): every time Forge stores is master time with an honest margin, so that for any two events Forge says which came first, or "too close to tell", and is never wrong. In four statements:

1. **L-2.** The true time of a value lies within its stored time plus or minus its margin, for every clock whose rate stays within the drift bound (500 ppm), and whether or not the clock was set between two readings.
2. **L-1.** Forge orders two values only when their margins do not overlap, and is then never wrong.
3. **L-3, the waiting half.** No value is judged before a reading of its clock taken after the value arrived, in Forge's time; never in the clock's own, since after a clock is set back a new stamp can look old.
4. A value is marked reliable for sequence only when one pair of readings could hold its stamp, those readings agree within the drift bound, and its margin is within the clock's class.

**Harm if it breaks:** events from two controllers are stored in the wrong order while each claims to be right to the millisecond, and every decision made from the sequence is made on a falsehood. The owner, 2026-11-30: "If a given sequence of data / events cannot reliably say what came first ... forge is not meeting one of its core objectives. That is an unacceptable state of operations." Before FB-389, today's estimate put 2,434 pairs of events in the wrong order after a controller's clock was set an hour forward, and the first design of FB-389 up to 6,234.

## Does your change touch it

| File | What the check covers in it |
|---|---|
| `forge-core/src/python/forge_core/clock_judgement.py` | everything: `Reading` (its offset and uncertainty), `ClockJudge.judge` (the wait, the candidates, the span, the causes), `_bracket`, `_older_than_kept`, `observe`, `missed`, the conditions and `describe` |
| `docs/decisions/ordering-events-across-clocks.md` | §3 (the laws) and §5.1 to §5.5 (the rules the code follows) |
| forge-ot's connection manager and record builder | not yet: FB-389's second part wires them; this skill then gains their files |

**Sync commit:** this change (2026-12-01, FB-389 part 1; the commit is named here after its pull request merges). See what changed since:

```bash
git log --oneline <sync>..HEAD -- forge-core/src/python/forge_core/clock_judgement.py docs/decisions/ordering-events-across-clocks.md
```

If that prints commits you did not check, look before you trust a pass. Move the sync commit forward only after you have confirmed that the check still describes the code.

## Run it

```bash
uv run pytest forge-core/tests/core/test_clock_judgement_exhaustive.py forge-core/tests/core/test_clock_judgement.py -q
```

About two seconds; expected `23 passed`. It needs nothing beyond the locked dependencies.

The deeper run, about half a minute, for a change to the judgement itself:

```bash
export FORGE_CLOCK_JUDGEMENT_DEPTH=5
uv run pytest forge-core/tests/core/test_clock_judgement_exhaustive.py -q
```

## What it does

- **Every sequence** of four intervals between readings (248,832 at depth 5): in each interval the clock holds steady, drifts fast or slow at exactly the bound, is set 0.4 s forward or back in the middle of the interval, or the reading that ends the interval is missing; and that reading errs to one side or the other by nine tenths of its own uncertainty. Readings come once a second, the signed default (O-8). Values occur early and late in every interval and arrive at once or two and a half intervals late. A truth model knows the clock's offset at every instant.
- **After the run:** every value judged is held to L-2, every pair to L-1, every value to the wait, and no value is reliable with a margin wider than the class.
- **A coarse world:** the same at depth 3 with a server whose time is good only to 0.2 s, a reading up to that stale.
- **Able to fail:** five broken judges must each be caught: one that waits in the clock's own time; one that takes the first pair of readings that could hold a stamp; the first design, a live estimate (B); one that takes where two agreeing readings overlap instead of their span; and a coarse server taken as fine.
- **Not only honest, useful:** a steady clock five minutes off is reliable with a margin under 3 ms; a clock slewed by NTP is reliable at the 500 ppm bound, and a 100 ppm bound raises a false fault on it when readings are 30 s apart.
- **By example** (`test_clock_judgement.py`): the conditions (never read, unreadable after three readings without a time whatever the cause, readable again after three, wide after a step and steady again after it), a stamp older than every reading kept, what the judge says of its clock, and what it refuses.

## Reading a failure

- `('steady', 'set back', ...) (-0.9, ...): L-2: a value that occurred at 3.70 s was stored at ...`: the behaviours and the readings' errors are the counterexample. Play it with `play(behaviours, errors)` in the exhaustive test's module.
- `... judged with no reading after it`: the wait is broken. Look at the first test in `judge`.
- `L-2` after a step back: a candidate was dropped (the span over every candidate, `low = min(...)`, `high = max(...)`).
- `L-2` with a coarse server: a margin narrower than the readings' own uncertainty, often the overlap of two windows where their span belongs.
- `L-1` without `L-2`: impossible while L-2 holds; look at the check, not the code.

A finding is reported with its counterexample and written to `BACKLOG.md`. The check is never weakened to pass.

## When the code changes on purpose

1. Change the statement first: the laws in the design record and the docstring of the exhaustive test.
2. A new behaviour of a clock (a wander inside an interval, a step at another point) goes into `BEHAVIOURS` and `Truth.offset`; a new kind of reading into `play`'s `reading`.
3. A new rule gets a broken judge that breaks it, in the parametrised test.
4. Run both commands. Then make a scratch change in `clock_judgement.py` that breaks the rule, see the check fail with a readable counterexample, and undo it. A scratch change that only widens margins (counting readings after a value's arrival as candidates) is not caught, rightly: it costs precision, never honesty.
5. Update the table of covered files and move the sync commit to the commit you confirmed.

## What it does not cover

- **Where readings come from.** A reading's uncertainty and granularity are taken as given; measuring them on a real server (the probe, the response header, the burst that finds a server's granularity) is FB-389's second part, and FB-406, FB-414 and FB-415 belong to it.
- **The sampling bound** of a polled value (FB-415): added to the margin after the judgement, not by it.
- **Clocks that wander faster than the bound** inside one interval, and steps at other points of an interval than its middle.
- **Reading records back in order** (the read routes, views and data products, L-1 and L-6 there): FB-389's fourth part.
