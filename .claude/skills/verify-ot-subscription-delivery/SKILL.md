---
name: verify-ot-subscription-delivery
description: "Check a change to how forge-ot delivers subscribed OPC UA values to a callback (every value reaches the callback once, in order, one at a time, or is counted as dropped with the reason; a failing callback never stops delivery; nothing is delivered after a subscription ends) against every sequence in a bound. Use when a change touches forge-modules/forge-ot/src/python/forge_ot/opcua_client/delivery.py (Delivery, DeliveryStats, hand, run, _give, _next, _drop_for_room, end, DELIVERY_LIMIT), _ForgeSubHandler or the subscribe, unsubscribe and disconnect methods of opcua_client/client.py, the delivery fields of ConnectionHealth in opcua_client/types.py, or OpcUaProvider._on_data_change and _health; when the asyncua version moves; or for 'can a subscribed value be lost', 'is the callback awaited', 'are values delivered in order', 'verify the subscription delivery'."
---

# Verify forge-ot's delivery of subscribed values

## The promise and the harm

**Promise:** a value handed to a delivery is never lost in silence. In four statements:

1. Every value the OPC UA library hands over reaches the subscription's callback exactly once, or it is counted as dropped with the reason (the queue was full; the subscription ended).
2. The callback gets the values in the order they arrived, one at a time, and a callback that returns something to await is awaited before the next value.
3. A callback that raises is counted and its cause kept; the next value is still delivered.
4. After a subscription ends nothing more is delivered, and what was waiting or in the callback is counted as dropped.

**Harm if it breaks:** forge-ot looks connected and records nothing, or records values out of order so that a tag's current value is an older one. This happened (BACKLOG FB-329): the handler called an async callback without awaiting it, and no value from a real subscription reached the tag registry.

## Does your change touch it

| File | What the check covers in it |
|---|---|
| `forge-modules/forge-ot/src/python/forge_ot/opcua_client/delivery.py` | `Delivery` (`hand`, `run`, `_give`, `_next`, `_drop_for_room`, `end`), `DeliveryStats`, `DELIVERY_LIMIT`, the overflow mark |
| `forge-modules/forge-ot/src/python/forge_ot/opcua_client/client.py` | `_ForgeSubHandler.datachange_notification`; in `subscribe`, the delivery and its task; in `unsubscribe` and `disconnect`, `end()` before the task is cancelled; the delivery fields of `health` |
| `forge-modules/forge-ot/src/python/forge_ot/opcua_client/types.py` | the delivery fields of `ConnectionHealth` |
| `forge-modules/forge-ot/src/python/forge_ot/tag_engine/providers/opcua_provider.py` | `_on_data_change` (an async callback) and the delivery keys of `_health` |
| `uv.lock` (`asyncua`) | the library calls the handler in a task per change; a version that changes how it calls a handler is seen by the real-server tests below |

**Sync commit:** this change (2026-11-28, FB-329; the commit is named here after its pull request merges). See what changed since:

```bash
git log --oneline <sync>..HEAD -- forge-modules/forge-ot/src/python/forge_ot/opcua_client/ forge-modules/forge-ot/src/python/forge_ot/tag_engine/providers/opcua_provider.py
```

If that prints commits you did not check, the verification needs a look before you trust a pass: read "When the code changes on purpose". Move the sync commit forward only after you have confirmed that the check still describes the code at the new commit.

## Run it

```bash
uv run pytest tests/modules/ot/opcua_client/test_delivery_exhaustive.py tests/modules/ot/opcua_client/test_delivery.py tests/modules/ot/opcua_client/test_integration.py -q
```

About a minute; most of it is the real-server file. It needs nothing beyond the project's locked dependencies. The server is asyncua's own, started in the test process on 127.0.0.1; no other service is touched. The expected result at the sync commit is `52 passed`.

The deeper run, about half a minute, for a change to `Delivery` itself:

```bash
export FORGE_OT_DELIVERY_DEPTH=11
uv run pytest tests/modules/ot/opcua_client/test_delivery_exhaustive.py -q
```

## What it does

It is not a model. `test_delivery_exhaustive.py` drives the real `Delivery` on a real event loop with a callback whose ending the test decides. After every step it compares what the delivery did with `Promise`, a statement of the four statements above that shares no code with it.

- **Every sequence** of these steps up to the depth (9 by default: 1,998 sequences; 11 in the deeper run: 12,538): a value arrives; the callback that is running ends well; it fails; the subscription ends (the delivery is ended and its task cancelled, as the client does). The queue holds two values, so a full queue is reached within the depth.
- **Compared after every step:** the order the callback was called in, which values it ended well for, every counter, how many wait, that never more than one value is in the callback, and that every value handed is accounted for.
- **Able to fail:** six broken deliveries must each give a counterexample: the newest value first; a drop that is not counted; the newest dropped in place of the oldest; a failure that stops delivery; a callback that is called and never awaited (the fault FB-329 was); a delivery that goes on after the end.
- **By example** (`test_delivery.py`): the handler gives an async callback its values in order; a value that cannot be read is counted with its cause; the server's overflow mark is counted; the limit; what `health` shows.
- **On the real thing** (`test_integration.py`, `TestSubscriptionDelivery`): asyncua's server and Forge's real client. An async callback receives a change; a failing callback is shown on health and the next change is still delivered; the real `OpcUaProvider` puts a change into a real `TagRegistry`. The first and the third failed before the fix.

**Bounds:** one subscription, a queue of two, sequences of 9 or 11 steps. A pass covers these bounds. The rule is per subscription and subscriptions share only the counters, which is why one stands for many.

## Reading a failure

A failure is told as the steps taken and what differed:

```
after [value, value, ok]: the callback was called with [1]; promised [1, 2]
```

This reads: two values arrived, the callback ended well for the first, and the second was never given to it. Other forms: `2 values in the callback at once: [1, 2]`, `counted (got, promised): dropped_full (0, 1)`, `3 values handed and 2 accounted for`.

**A real bug or a wrong check?** Replay the steps by hand against the four statements.

- A value neither delivered nor counted, two values in the callback together, an order that is not the order of arrival, a delivery after the end, or a failure after which nothing is delivered: **the code is wrong.** Report it with the counterexample. Do not change the check to make it pass.
- The steps are allowed by a rule you changed on purpose (for example the newest value is dropped when the queue is full, or a failed value is tried again): **the check is out of date.** Go to "When the code changes on purpose".
- `test_a_delivery_that_breaks_the_promise_is_caught` fails with "kept the promise on every sequence": the check has lost its ability to fail. Fix that before trusting any pass.
- `test_every_sequence_keeps_the_promise` fails on the count of sequences: the steps or the bounds changed. Read the new count from the message and update `SEQUENCES` only after confirming the change was meant.
- A test of `TestSubscriptionDelivery` fails after the `asyncua` version moved: read how the library calls a handler (`asyncua/common/subscription.py`, `_dispatch_to_handler`). The handler must stay a plain function that hands the value to the delivery; the delivery is what awaits.

## When the code changes on purpose

1. Change the statement of the promise first: `Promise.can` and `Promise.apply` in `tests/modules/ot/opcua_client/test_delivery_exhaustive.py`. Keep it independent: write what must be true from the steps alone.
2. If the change adds something that can happen, add it to `STEPS`, `Promise.apply` and `World.step`.
3. Add a broken delivery for each new rule to `BROKEN`, so the new rule is seen failing.
4. Run both commands above. Then make a scratch change in the real code that breaks the new rule, see the check fail with a readable counterexample, and undo the scratch change.
5. Update the table of covered files and move the sync commit to the commit you confirmed.

## What it does not cover

- **A loss before the library hands a value over:** the server's own queue per item (ten values) and the library's handling of a publish. The server's overflow mark is counted (`server_overflows`); nothing rebuilds what was lost. A record that says "not observed" is BACKLOG FB-339.
- **The publishing interval and the time uncertainty of a subscribed value** (BACKLOG FB-351).
- **A subscription left behind by a reconnect** (BACKLOG FB-352).
- **What a callback does with a value:** the registry's own listeners, and everything after the registry.
- More than one subscription at once, and any size beyond the bounds above.
