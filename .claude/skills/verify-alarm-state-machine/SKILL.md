---
name: verify-alarm-state-machine
description: "Check a change to the ISA-18.2 alarm state machine in forge-core, shared by the hub and the modules since FB-420 part 1 (its states, transitions, suppress/shelve/out-of-service and the state an alarm returns to) against every configuration it can be in, and a change to the alarm engine around it (one alarm per condition, in the state the machine gives, an event exactly when the alarm changed; a shelve always has an end, is ended by time once and through the machine, and no operation acts on an alarm shelved past its end) against every sequence in a bound. Use when a change touches forge-core/src/python/forge_core/alarming/state_machine.py, the AlarmState/AlarmAction enums, or in alarming/engine.py the functions _trigger_internal, _try_clear_by_type, _sample, _holds, _existing, _remove_instance, the operator actions, and what ends a shelve (_turn, _move, _shelve, _shelve_seconds, _end_due_shelves, _time_is_up, _find_next_end, _set_wakeup, end_due_shelves, Shelve); or for 'can an alarm be lost', 'is this transition valid', 'can one condition have two alarms', 'does a shelved alarm come back by itself', 'can a shelve outlast its time', 'verify the alarm states'."
---

# Verify the alarm state machine

## The promise and the harm

**Promise:** an alarm whose process condition is abnormal is never shown as NORMAL, and neither an operator action nor a question about an alarm loses it. The one exception is RESET, the administrative override.

**Harm if it breaks:** a standing alarm silently disappears from the operator's list.

**The engine's promise (since FB-335):** for one condition, a tag and an alarm type, the engine holds one alarm at most; that alarm is in the state the machine gives for what happened to it, and returns to the state the machine keeps for it while it is suppressed, shelved or out of service; and an event is recorded exactly when the alarm changed. The engine turns samples of the condition into the machine's events and decides no state itself.

**Harm if that breaks:** this happened. A condition that cleared and returned while its alarm was shelved, suppressed or out of service was raised as a second alarm, so putting an alarm away did not keep it quiet, and the first one was left in the list for good; and every repeated sample of a put-away alarm recorded an event.

**The engine's promise about time (since FB-330):** a shelved alarm always has an end, within the site's limit. No operation acts on an alarm that is shelved past its end, on either clock: the time people were shown (the wall clock) or the duration asked (the engine's steady clock), whichever is first. A shelve is ended by time once, as the machine's UNSHELVE, by the engine under its own name (`forge-ot`), and a wake-up that was set for an earlier shelve ends nothing.

**Harm if that breaks:** this happened too. The duration an operator gave was dropped, the stored end was the moment of shelving, and nothing ended a shelve: a forgotten shelve hid a standing alarm until a person remembered it.

## Does your change touch it

| File | What the check covers in it |
|---|---|
| `forge-core/src/python/forge_core/alarming/state_machine.py` | `AlarmStateMachine.transition`, `can_transition`, `get_accepted_actions`, `get_operator_actions`, `_resolve`, and the tables `_TRANSITIONS`, `_ADMIN_ENTRY_STATES`, `_ADMIN_ACTIONS`, `_ADMIN_RETURN`, `_PROCESS_EVENT_RETURN` |
| `forge-core/src/python/forge_core/models/alarm.py` | `AlarmState`, `AlarmAction` (a new state or action changes the enumeration), `SYSTEM_ALARM_ACTIONS`, `OPERATOR_ALARM_ACTIONS` |
| `forge-core/src/python/forge_core/alarming/models.py` | `AlarmInstance.state`, `AlarmInstance._state_before_admin`, and that no other field affects a transition; `Shelve` (the reason and the end on each clock) |
| `forge-core/src/python/forge_core/alarming/engine.py` | how a sample reaches an alarm (`process_tag_value`, `_evaluate_threshold`, `_trigger_internal`, `_try_clear_by_type`, `_sample`, `_holds`, `_existing`), when an alarm is removed (`_remove_instance`), what is recorded (`_record_event`), the operator actions (`acknowledge_alarm`, `shelve_alarm`, `unshelve_alarm`, `suppress_alarm`, `disable_alarm`, `enable_alarm`, `reset_alarm`), and the end of a shelve: the turn every operation takes (`_turn`), the one place the machine is asked (`_move`), `_shelve`, `_shelve_seconds`, `_end_due_shelves`, `_time_is_up`, `_find_next_end`, the wake-up (`_set_wakeup`, `_wake`, `_on_wakeup`, `end_due_shelves`, `close`) |

The code moved to `forge-modules/forge-ot/` on 2026-11-23 (BACKLOG FB-201, from `src/forge/modules/ot`); the covered files changed only in their import lines, and the check passed unchanged. It moved again on 2026-12-01 into forge-core (`forge_core.alarming`, FB-420 part 1, `803b50b7`, PR 224), so each hub can run an engine of its own; the covered files changed only in their import lines, and the check passed unchanged (`101 passed`).

**Sync commit:** `6955c1df` (2026-11-29, FB-330, PR 214, which added the end of a shelve). The sync commit before it was `30bb923b` (FB-335, PR 213, which added the engine). The machine's own three files had not changed since the sync commit before it, `7b2ebff9` (2026-11-23). See what changed since:

```bash
git log --oneline <sync>..HEAD -- forge-core/src/python/forge_core/alarming/state_machine.py forge-core/src/python/forge_core/alarming/models.py forge-core/src/python/forge_core/alarming/engine.py forge-core/src/python/forge_core/models/alarm.py
```

If that prints commits you did not check, look before you trust a pass. Move the sync commit forward only after you have confirmed the check still describes the code.

## Run it

```bash
uv run pytest forge-core/tests/alarming/test_state_machine_exhaustive.py forge-core/tests/alarming/test_engine_exhaustive.py forge-core/tests/alarming/test_engine.py -q
```

About four seconds. The expected result at the sync commit is `101 passed`: 20 for the machine, 15 for the engine's exhaustive check, the rest by example and on the real clock.

The deeper run of the engine's check, one step longer in each of its three runs, about twenty seconds, for a change to how the engine handles a sample, an operator action or the end of a shelve:

```bash
export FORGE_OT_ALARM_ENGINE_EXTRA_DEPTH=1
uv run pytest forge-core/tests/alarming/test_engine_exhaustive.py -q
```

## What it does, and why a pass is a proof here

The machine is finite. A transition reads and writes two fields of an alarm, `state` (7 values) and `_state_before_admin` (None or one of 7): 56 configurations, 10 actions.

- **Every configuration and every action**, 560 cases, reachable or not, for the laws about one step: a refused action changes nothing; asking agrees with doing and changes nothing; RESET always ends in NORMAL; `get_accepted_actions` lists exactly what `transition` accepts; `get_operator_actions` is that list without the actions the process or the system raises.
- **Every configuration reachable from a new alarm**, with the process condition tracked beside it (29 situations; 29 as well when questions are allowed as steps, since a question changes nothing). The search stops when no step leads anywhere new, so there is no depth bound.
- **The assumption is checked:** `test_only_two_fields_matter` sets every other field to an unusual value and runs all 560 cases again.
- **Able to fail:** three broken machines (one forgets a re-trigger while suppressed, one drops an unacknowledged alarm on CLEAR, one whose lookup writes the alarm) must each be caught.
- **History:** the first run found that `can_transition` changed the alarm: asked whether CLEAR was possible on a suppressed alarm, it rewrote the state the alarm returns to, and a standing alarm came back as NORMAL (BACKLOG FB-219, the counterexample under "Reading a failure"). `_resolve` now only reads; `transition` does the write. `test_asking_changes_nothing` and `test_no_abnormal_condition_is_shown_as_normal_when_someone_asks` hold it. It also found that the one list of valid actions left out CLEAR and TRIGGER for an alarm out of service (FB-220: now two lists, the accepted actions and the operator's, from one definition in `forge_core.models.alarm`), and that RESET left a saved return state behind on a NORMAL alarm (FB-221: RESET now clears it).

Nothing is sampled and nothing is bounded, so a pass covers this machine as written.

## The engine around it

`test_engine_exhaustive.py` is not a model either. It drives the real `AlarmEngine`, with one configured alarm and two clocks the test moves, through samples of its condition (it holds; it does not), the seven operator actions, time that passes, a wall clock that is corrected, and the engine's own wake-up. After every step it compares the engine with `Promise`: a statement of the engine's two promises that asks the real `AlarmStateMachine`, the machine proved above, and shares no code with the engine.

- **Three runs, every sequence in each** in which each step can act (one step longer in the deeper run):

  | Run | Steps | Length | Sequences | Deeper |
  |---|---|---|---|---|
  | every operator action | the two samples and the seven actions | 5 | 4,569 | 36,265 |
  | shelving and time | shelve, unshelve, the samples, acknowledge, reset; half a shelve passes, a whole one passes, the wall clock is corrected back, forward; the wake-up | 5 | 1,906 | 15,486 |
  | everything | all fourteen | 4 | 707 | 6,779 |

- **Time is a step, not an operation.** When time passes nothing looks at the alarm; the next operation, or the wake-up, begins by ending every shelve whose time is up. So a value that arrives just after the end meets an alarm in service, and the check holds the engine to that.
- **Compared after every step:** how many alarms the engine holds for the condition, the alarm's state and the state it returns to, that the engine's index names that alarm, that the number of events recorded is the number of times the alarm changed; that the engine holds a shelve exactly while the alarm is shelved, with the end it was given on each clock; the earliest end the engine waits for; and how many shelves were ended by time under the engine's own name.
- **Able to fail:** twelve broken engines must each give a counterexample. Four from FB-335: a put-away alarm is given a second instance (the fault FB-335 was); every sample is given to the machine as news; an alarm that is over is kept; a condition that no longer holds ends the alarm without the machine being asked. Eight for time: a shelve is never ended (the fault FB-330 was); it is ended early; only the steady clock is trusted; only the wall clock is trusted; a wake-up that names its alarm ends a later shelve; a shelve is ended without asking the machine; a refused shelve moves the end; an operation acts before what is due is ended.
- **By example** (`test_engine.py`): `TestAnAlarmThatIsPutAway` for FB-335. `TestAShelveEnds` for FB-330: a duration the engine does not take is refused with the cause (zero, negative, past the limit, a boolean, a fraction, a word); the site sets the limit; the end is reported.
- **On the real thing** (`TestAShelveEnds`, the real clocks and a real event loop, a shelve of a fraction of a second): a shelve ends by itself with nothing else asked of the engine; it returns in the state its condition is in; each of two shelves is woken at its own end; a shelve a person ended is not ended again; a wake-up that fails is shown on the stats and is not the last.

**Bounds:** one alarm of one type (a high limit); every shelve an hour, time in halves of it; sequences of the lengths in the table. The rule is per condition and conditions share only the journal, the flood count and the one wake-up, which is why one stands for many; two shelves with different ends are by example only.

**Not covered:** how a value becomes a sample (thresholds, deadbands, quality). That the lengths above reach every situation is measured for the first run and not held by a test (BACKLOG FB-366). A correction of the wall clock forward while nothing else happens is seen at the next wake-up, at most `SHELVE_RECHECK_SECONDS` (30) later; that interval is by example only. A restart loses every shelve (FB-370), and nothing that runs constructs the engine (FB-115). Flood suppression drops an alarm with only a log line (FB-364); the engine has no way to undo a suppression (FB-365); no operation asks for a permission (FB-369); the API.

## Reading a failure

```
the alarm state machine broke its promise:
  1. TRIGGER
  2. SUPPRESS
  3. someone asks whether CLEAR is possible
  -> taking the alarm back into service gives NORMAL, not an active state (the alarm is SUPPRESSED (to return to NORMAL), the process condition is abnormal)
```

The numbered lines are the actions in order from a new alarm. `(to return to X)` is the saved state the alarm goes back to when it is taken out of suppression, shelving or out-of-service.

A failure of the engine's check is told the same way, in the engine's steps:

```
after [high, high, high, shelve, high]: 2 alarms for one condition: ['SHELVED', 'ACTIVE_UNACK']
```

`high` and `low` are samples of the condition. `half` and `pass` are time passing on both clocks, half a shelve and a whole one; `back` and `forward` are a correction of the wall clock alone by a whole shelve; `wake` is the engine's own wake-up. The rest are operator actions. Other forms: `the engine has NORMAL; the state machine gives no alarm`, `3 events recorded; the alarm changed 2 time(s)`, `the engine's shelves end at ['(steady clock 3, wall clock 3)']; the promised end is (steady clock 2, wall clock 2)` (the clocks counted in halves of a shelve), `the engine waits for none; the next end is (...)`, `0 shelve(s) ended by time, by the engine's own name; 1 had their time up`.

Two alarms for one condition, a state the machine does not give, an event for a sample that changed nothing, an alarm still shelved after an operation that came past its end, a shelve ended before its end or by anything but the clocks, or an end that moved: the engine is wrong; report it with the steps.

**A real bug or a wrong check?** If the steps end with an abnormal condition shown as NORMAL, or an alarm that would return to NORMAL while abnormal, the code is wrong: report it with the steps and do not change the check. If you changed the state diagram on purpose (a new state, a new action, a different return rule), the check is out of date: see below.

## A design point the check records and does not judge

An unacknowledged alarm that is suppressed, clears while suppressed, and is then unsuppressed returns to NORMAL without ever being acknowledged. In service the same alarm would wait in CLEAR_UNACK for an acknowledgement. `state_machine.py` says this is intended ("or NORMAL if cleared while admin"). The check holds the in-service rule only (`test_an_unacknowledged_alarm_needs_an_acknowledgement_while_in_service`). The owner decided on 2026-11-22 to keep it (BACKLOG FB-225): do not report it as a finding.

## When the code changes on purpose

1. A new state or action: the enumeration picks it up from the enums. Decide what the promise says about it and add or change the laws in `TestEveryStep` and `TestEveryReachableConfiguration`.
2. A new field that a transition reads or writes: the 56 configurations are no longer the whole state. Extend `Config`, `alarm_in`, `config_of` and `ALL_CONFIGS`, and `test_only_two_fields_matter`.
3. Add a broken machine for each new law, so it is seen failing.
4. Run the command, then break the real code on purpose, see the check fail with readable steps, and undo it.
5. A change to how the engine handles a sample, an operator action or the end of a shelve: change `Promise` in `test_engine_exhaustive.py` first, from what must be true and without calling the engine; add a step to the runs in `ALPHABETS` and to `World.step` for a new action; add a broken engine for each new rule to `BROKEN`. A count of sequences that changed is read from the failure and written to `SEQUENCES` only after confirming the change was meant.
6. Update the table and move the sync commit.
