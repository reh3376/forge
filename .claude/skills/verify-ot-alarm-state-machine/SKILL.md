---
name: verify-ot-alarm-state-machine
description: "Check a change to the forge-ot alarm state machine (ISA-18.2 states, transitions, suppress/shelve/out-of-service and the state an alarm returns to) against every configuration it can be in, and a change to the alarm engine around it (one alarm per condition, in the state the machine gives, an event exactly when the alarm changed) against every sequence in a bound. Use when a change touches forge-modules/forge-ot/src/python/forge_ot/alarming/state_machine.py, the AlarmState/AlarmAction enums, or in alarming/engine.py the functions _trigger_internal, _try_clear_by_type, _sample, _holds, _existing, _remove_instance and the operator actions; or for 'can an alarm be lost', 'is this transition valid', 'can one condition have two alarms', 'verify the alarm states'."
---

# Verify the alarm state machine

## The promise and the harm

**Promise:** an alarm whose process condition is abnormal is never shown as NORMAL, and neither an operator action nor a question about an alarm loses it. The one exception is RESET, the administrative override.

**Harm if it breaks:** a standing alarm silently disappears from the operator's list.

**The engine's promise (since FB-335):** for one condition, a tag and an alarm type, the engine holds one alarm at most; that alarm is in the state the machine gives for what happened to it, and returns to the state the machine keeps for it while it is suppressed, shelved or out of service; and an event is recorded exactly when the alarm changed. The engine turns samples of the condition into the machine's events and decides no state itself.

**Harm if that breaks:** this happened. A condition that cleared and returned while its alarm was shelved, suppressed or out of service was raised as a second alarm, so putting an alarm away did not keep it quiet, and the first one was left in the list for good; and every repeated sample of a put-away alarm recorded an event.

## Does your change touch it

| File | What the check covers in it |
|---|---|
| `forge-modules/forge-ot/src/python/forge_ot/alarming/state_machine.py` | `AlarmStateMachine.transition`, `can_transition`, `get_accepted_actions`, `get_operator_actions`, `_resolve`, and the tables `_TRANSITIONS`, `_ADMIN_ENTRY_STATES`, `_ADMIN_ACTIONS`, `_ADMIN_RETURN`, `_PROCESS_EVENT_RETURN` |
| `forge-core/src/python/forge_core/models/alarm.py` | `AlarmState`, `AlarmAction` (a new state or action changes the enumeration), `SYSTEM_ALARM_ACTIONS`, `OPERATOR_ALARM_ACTIONS` |
| `forge-modules/forge-ot/src/python/forge_ot/alarming/models.py` | `AlarmInstance.state`, `AlarmInstance._state_before_admin`, and that no other field affects a transition |
| `forge-modules/forge-ot/src/python/forge_ot/alarming/engine.py` | how a sample reaches an alarm (`process_tag_value`, `_evaluate_threshold`, `_trigger_internal`, `_try_clear_by_type`, `_sample`, `_holds`, `_existing`), when an alarm is removed (`_remove_instance`), what is recorded (`_record_event`), and the operator actions (`acknowledge_alarm`, `shelve_alarm`, `unshelve_alarm`, `suppress_alarm`, `disable_alarm`, `enable_alarm`, `reset_alarm`) |

The code moved to `forge-modules/forge-ot/` on 2026-11-23 (BACKLOG FB-201, from `src/forge/modules/ot`); the covered files changed only in their import lines, and the check passed unchanged.

**Sync commit:** this change (2026-11-29, FB-335, which added the engine; the commit is named here after its pull request merges). The machine's own three files had not changed since the sync commit before it, `7b2ebff9` (2026-11-23). See what changed since:

```bash
git log --oneline <sync>..HEAD -- forge-modules/forge-ot/src/python/forge_ot/alarming/state_machine.py forge-modules/forge-ot/src/python/forge_ot/alarming/models.py forge-modules/forge-ot/src/python/forge_ot/alarming/engine.py forge-core/src/python/forge_core/models/alarm.py
```

If that prints commits you did not check, look before you trust a pass. Move the sync commit forward only after you have confirmed the check still describes the code.

## Run it

```bash
uv run pytest tests/modules/ot/alarming/test_state_machine_exhaustive.py tests/modules/ot/alarming/test_engine_exhaustive.py -q
```

About two seconds. The expected result at the sync commit is `25 passed`: 20 for the machine, 5 for the engine.

The deeper run of the engine's check, about eleven seconds, for a change to how the engine handles a sample:

```bash
export FORGE_OT_ALARM_ENGINE_DEPTH=6
uv run pytest tests/modules/ot/alarming/test_engine_exhaustive.py -q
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

`test_engine_exhaustive.py` is not a model either. It drives the real `AlarmEngine`, with one configured alarm, through samples of its condition (it holds; it does not) and the seven operator actions, and after every step compares the engine with `Promise`: a statement of the engine's promise that asks the real `AlarmStateMachine`, the machine proved above, and shares no code with the engine.

- **Every sequence** of those nine steps up to the depth in which each step can act (5 by default: 4,569 sequences; 6 in the deeper run: 36,265).
- **Compared after every step:** how many alarms the engine holds for the condition, the alarm's state and the state it returns to, that the engine's index names that alarm, and that the number of events recorded is the number of times the alarm changed.
- **Able to fail:** four broken engines must each give a counterexample: a put-away alarm is given a second instance (the fault FB-335 was); every sample is given to the machine as news; an alarm that is over is kept; a condition that no longer holds ends the alarm without the machine being asked.
- **By example** (`test_engine.py`, `TestAnAlarmThatIsPutAway`): each of the three put-away states on the same four steps; a repeated sample is not an event; a sample of an active alarm returns no event; an acknowledgement is kept while the condition only persists.

**Bounds:** one alarm of one type (a high limit), sequences of 5 or 6 steps. The rule is per condition and conditions share only the journal and the flood count, which is why one stands for many.

**Not covered:** how a value becomes a sample (thresholds, deadbands, quality); the time a shelve lasts (BACKLOG FB-330); flood suppression, which drops an alarm with only a log line (FB-364); that the engine has no way to undo a suppression (FB-365); persistence; the API.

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

`high` and `low` are samples of the condition; the rest are operator actions. Other forms: `the engine has NORMAL; the state machine gives no alarm`, `3 events recorded; the alarm changed 2 time(s)`. Two alarms for one condition, a state the machine does not give, or an event for a sample that changed nothing: the engine is wrong; report it with the steps.

**A real bug or a wrong check?** If the steps end with an abnormal condition shown as NORMAL, or an alarm that would return to NORMAL while abnormal, the code is wrong: report it with the steps and do not change the check. If you changed the state diagram on purpose (a new state, a new action, a different return rule), the check is out of date: see below.

## A design point the check records and does not judge

An unacknowledged alarm that is suppressed, clears while suppressed, and is then unsuppressed returns to NORMAL without ever being acknowledged. In service the same alarm would wait in CLEAR_UNACK for an acknowledgement. `state_machine.py` says this is intended ("or NORMAL if cleared while admin"). The check holds the in-service rule only (`test_an_unacknowledged_alarm_needs_an_acknowledgement_while_in_service`). The owner decided on 2026-11-22 to keep it (BACKLOG FB-225): do not report it as a finding.

## When the code changes on purpose

1. A new state or action: the enumeration picks it up from the enums. Decide what the promise says about it and add or change the laws in `TestEveryStep` and `TestEveryReachableConfiguration`.
2. A new field that a transition reads or writes: the 56 configurations are no longer the whole state. Extend `Config`, `alarm_in`, `config_of` and `ALL_CONFIGS`, and `test_only_two_fields_matter`.
3. Add a broken machine for each new law, so it is seen failing.
4. Run the command, then break the real code on purpose, see the check fail with readable steps, and undo it.
5. A change to how the engine handles a sample or an operator action: change `Promise` in `test_engine_exhaustive.py` first, from what must be true and without calling the engine; add a step to `STEPS` and `World.step` for a new action; add a broken engine for each new rule.
6. Update the table and move the sync commit.
