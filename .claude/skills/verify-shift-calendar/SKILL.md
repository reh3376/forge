---
name: verify-shift-calendar
description: "Check a change to a site's shift calendar and its reader (under one calendar version an instant falls in at most one shift; a version's answer depends on its document alone, and documents that differ and claim one version are all refused; an instant with a margin is given one shift only when its whole margin lies in it) against every calendar in a bound, in five time zones and across their clock changes. Use when a change touches forge-hub/src/python/forge_hub/context/calendar.py (ShiftCalendar, Shift, Pattern, DayException, ShiftInstance, ShiftAnswer, shift_at, shift_of, instances_on, shifts_on, _instant, _two_shifts_at_once, Calendars, load, get, the hash), the route POST /v1/context/shifts/resolve in forge_hub/context/service.py, how the hub reads its calendars in forge_hub/api/main.py (FORGE_SHIFT_CALENDAR_DIR, the shift-calendar health component, shift_calendar on /v1/info), the format of a calendar document (deploy/sample-site/calendar/), or stage 7 of deploy/sample-site/line_check.py; when the tzdata or pydantic version moves; or for 'can an instant be in two shifts', 'what happens when the clocks change', 'which calendar did this figure use', 'is a shift stored on a record', 'verify the shift calendar'."
---

# Verify the shift calendar

## The promise and the harm

**Promise:** a value's shift is worked out from its time, its margin and one version of the site's calendar, and that answer can be trusted. In three laws:

1. **S-1.** Under one calendar version an instant falls in at most one shift, on any date and across any change of the site's clocks.
2. **S-2.** A version's answer depends on its document alone: the same document gives the same hash and the same answers however it is spelt, a different document gives a different hash, and documents that differ and claim one site and version are all refused.
3. **S-3.** An instant known to within a margin is given one shift only when the whole margin lies in that shift. Otherwise the answer names every shift the margin touches and says whether a time with no shift is among them.

**Harm if it breaks:** a figure for a shift (the first is OEE, the line's step 8) counts a value in two shifts, in the wrong one, or as certain when its time crosses the shift's edge, and nothing shows it. A shift is not stored on a record (the owner, 2026-12-07, decision 9 of `docs/decisions/objective-and-order-of-work.md`), so this reader is the only place the answer comes from.

## Does your change touch it

Run the check when a change touches any of these.

| File | What the check covers in it |
|---|---|
| `forge-hub/src/python/forge_hub/context/calendar.py` | the document models (`ShiftCalendar`, `Pattern`, `DayException`, `Shift`: closed, strict, frozen), what a document is refused for (`_is_one_calendar`, `_two_shifts_at_once`), the reader (`shifts_on`, `instances_on`, `shift_at`, `shift_of`), the one rule that turns a wall-clock time into an instant (`_instant`), the hash, and the versions a hub holds (`Calendars.load`, `get`, `describe`) |
| `forge-hub/src/python/forge_hub/context/service.py` | `POST /v1/context/shifts/resolve`: the request (`at` with its zone, `margin_seconds`, `site`, `version`), the answer with the calendar's version and hash, and what is refused with its cause (503 no calendar, 404 unknown site or version, 422 before the calendar begins or a time with no zone) |
| `forge-hub/src/python/forge_hub/api/main.py` | where the calendars come from (`FORGE_SHIFT_CALENDAR_DIR`, or the `calendars` argument), the `shift-calendar` health component and `shift_calendar` on `/v1/info` |
| `deploy/sample-site/line_check.py` | stage 7: `newest_calendar`, `plain_shift`, `shift_differences`, `stage_7` |
| `deploy/sample-site/calendar/` | the sample site's calendar documents |
| `uv.lock` (`tzdata`, `pydantic`) | the reader takes clock changes from the zone database; the documents are read in pydantic's strict JSON mode |

**Sync commit:** `e959d1c1` (2026-12-09, FB-478, PR 241: `Calendars.load` reads each file through the hash form's strict reader and builds the model from the canonical bytes, so a key written twice or `NaN` is refused by its cause; the calendar's hash is the form's digest of the model's dump, unchanged; checked: 135 passed, one of them new); before it `d67f73d6` (2026-12-07, FB-375, PR 237: the calendar, its reader, the route and stage 7 are new). See what changed since:

```bash
git log --oneline <sync>..HEAD -- forge-hub/src/python/forge_hub/context/ forge-hub/src/python/forge_hub/api/main.py deploy/sample-site/line_check.py deploy/sample-site/calendar/
```

If that prints commits you did not check, the verification needs a look before you trust a pass: read "When the code changes on purpose". Move the sync commit forward only after you have confirmed that the check still describes the code at the new commit.

## Run it

```bash
uv run pytest forge-hub/tests/context/test_calendar_exhaustive.py forge-hub/tests/context/test_calendar.py forge-hub/tests/context/test_service.py forge-hub/tests/api/test_shift_calendar_api.py tests/sample_site/test_line_step_7.py -q
```

About two minutes; most of it is the exhaustive file (45 s) and the real-wire cases. It needs nothing beyond the locked dependencies and no running service. The expected result at the sync commit is `135 passed`; the deeper run gives `36 passed`.

The deeper run, for a change to `_instant` or `_two_shifts_at_once`: the three-shift family in every zone, about a minute more.

```bash
export FORGE_CALENDAR_DEPTH=2
uv run pytest forge-hub/tests/context/test_calendar_exhaustive.py -q
```

## What it does

It is not a model. Every check runs the real `ShiftCalendar`, read from a JSON document as the hub reads one.

- **The bound** (`test_calendar_exhaustive.py`). Five time zones: two whose clocks change by an hour (`America/Chicago`, `Europe/Berlin`), one by half an hour (`Australia/Lord_Howe`), one that skipped a whole day (`Pacific/Apia`, 30 December 2011) and one with no change (`Asia/Kolkata`). In each: every calendar of two shifts whose boundaries lie on a grid of eight times that includes the hours the clocks change in (4,096 calendars a zone); every calendar of three shifts on a grid of five (15,625; one zone by default, every zone in the deeper run); two shifts that start on some days of the week only (10,000); and every exception of one or two shifts on one date of a three-shift calendar, on a plain date and on the two dates the clocks change (1,953).
- **S-1.** Each calendar is taken or refused. It must be refused exactly when two of its shifts share a time on the wall clock, counted the simple way by the test. When it is taken, the shifts of a plain week and of the three days either side of every clock change, in the order they start, never run into each other, and around every boundary `shift_at` gives the one shift that holds the instant.
- **What S-1 rests on.** Through every fifth minute of the days around each clock change, `_instant` gives a wall-clock time that exists once as that instant, one that occurs twice as its first occurrence, one the clocks skip as the moment they change, and never gives a later wall-clock time an earlier instant.
- **S-3.** Around every boundary (from 90 s before to 90 s after, to the microsecond) and for seven margins from none to 30 hours, what the margin touches is worked out from `shift_at` alone and `shift_of` must say exactly that.
- **S-2.** A family of 19 documents that differ in one thing each: none shares a hash; each respelt five ways (keys and days of the week in another order) keeps its hash and its answers; and every pair written as one site and version is held once when it is the same document and refused, both files, when it differs.
- **Able to fail.** Two broken readers are each caught by the same checks: one that reads a skipped wall-clock time by the offset before the change (two shifts that never meet on the wall clock then share half an hour), and one that forgets the margin. Each was also made in the real file and the run failed.
- **By example** (`test_calendar.py`, `test_service.py`, `test_shift_calendar_api.py`): the owner's example of a counter that changes 0.4 s before a shift's edge; exceptions; patterns in force from a date; every kind of document that is refused, with its cause; the route's answers and refusals; and a calendar that is held, refused, missing or not configured, on the hub's info and health.
- **The line** (`test_line_step_7.py`): the real parts in one process, and each fault stage 7 must catch.

## Reading a failure

- **`assert later.start >= earlier.end`** with a calendar's JSON and two shifts: an instant is in both. The message carries the document; read it as "on that date, shift A ran until X and shift B began before X". Either `_instant` no longer keeps wall-clock order, or `_two_shifts_at_once` took a calendar it must refuse.
- **`assert (calendar is None) == two_at_once_on_the_wall_clock(shifts)`** with the shifts: the hub took a calendar whose shifts meet on the wall clock, or refused one whose shifts do not.
- **`(zone, day, minute)`** from the wall-clock test: at that minute of that day `_instant` went backwards, or gave a skipped time something other than the change.
- **`(zone, at, margin, touched)`** from the margin test: `touched` is what the margin really touches; `shift_of` said something else for that instant and margin.
- A failure in `test_line_step_7.py` names what stage 7 found, in the line check's own words.

A failure of S-1 or S-3 on the current code is a finding: report it with the calendar and the instant, write it to `BACKLOG.md`, and do not widen the grid's refusals or loosen the comparison until it passes.

## What it does not cover

- **Zones and years beyond the five.** The laws rest on `_instant` keeping wall-clock order, which the check shows for the changes of those zones in the years named; the rule itself does not depend on the zone.
- **A calendar version edited in place.** The hub reads its calendars at start and keeps no memory of an earlier hash: an answer carries the hash, so whoever keeps a figure can tell, and nothing in the hub can (FB-467).
- **The format's governance.** No schema with an approved hash governs a calendar document (FB-467).
- **What uses the answer.** No figure reads the calendar yet (the line's step 8, FB-376).

## When the code changes on purpose

- A new field of a document: add it to the family of S-2 so that changing it changes the hash, and to the refusals of `test_calendar.py` if it can be wrong.
- A new way two shifts can meet (a new kind of exception, a shift that spans more than a day): extend `_two_shifts_at_once` and the families of S-1 together, and show the new case failing before the fix.
- A change to how a skipped or repeated wall-clock time is read: it is the rule S-1 rests on. Run the deeper run, and keep the test that a later wall-clock time is never an earlier instant.
- Then move the sync commit, with the run's result.
