"""The module's side: each record held to the agreed release before it leaves (FB-428 part 2; the
design record's §3.3, the owner's Q-1).

* **The agreed release, from what was offered.** At an accepted Register the client resolves the
  release the hub agreed from the very releases its presentation offered (one reading of them per
  Register). A hub that agrees a release the module did not offer is refused by the module: the
  Register is not taken, and the reaction is ``stop``. A hub that agrees none (the bare test
  servicer) leaves nothing to hold to, and the status says so (``held_to`` is None).
* **A record the agreement cannot carry is not sent.** ``SpokeClient.stream_records`` holds each
  record before the stream and answers what it sent and what it withheld, each with its cause,
  field and value as shown; nothing is raised inside the stream, and when every record is
  withheld no Ingest call is made.
* **The link counts it.** ``ModuleLink`` takes a withheld record out of the batch: never counted
  sent, never back in the outbox, counted ``withheld`` by cause with the last one shown; offered =
  sent + waiting + dropped + withheld. The older ``GrpcTransportAdapter`` puts it on the module's
  own health by cause (D-12 M-7).
* **A Health answer whose state the module cannot read** is counted and its text shown.

The real ``SpokeClient``, ``ModuleLink`` and ``GrpcTransportAdapter`` over a channel whose hub is
the test's; a scratch release derived from the newest whose ``time-doubts`` lacks ``moved``.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

import pytest
from tests import samples
from tests.contract_releases import (
    LACKED_DOUBT,
    SCRATCH_RELEASE,
    TREE_RELEASE,
    releases_with_scratch,
    scratch_release,
)

from forge_core import admission
from forge_core.adapter.interface import AdapterBase
from forge_core.agreement import ModuleSpecs, Presentation
from forge_core.clock import TimeDoubt, TimeQuality
from forge_core.link.module_link import ModuleLink
from forge_core.link.spoke_client import (
    RegistrationRefusedError,
    SpokeClient,
    TransportChannel,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from forge_core.models.adapter import AdapterHealth
    from forge_core.models.contextual_record import ContextualRecord

SPECS = ModuleSpecs(facts_spec_hash="a" * 64, module_spec_hash="b" * 64, kind="management")
DOUBT = "forge.v1.TimeQuality.doubt"


def record(n: int, doubt: str | None = None) -> ContextualRecord:
    made = samples.sample_record().model_copy(deep=True)
    made.source.tag_path = f"line/{n}"
    if doubt is not None:
        quality = TimeQuality(synchronized=False, doubt=TimeDoubt(doubt))
        made.timestamp = made.timestamp.model_copy(update={"time_quality": quality})
    return made


class Counting:
    """A releases source that counts how often it is read."""

    def __init__(self) -> None:
        self.source = releases_with_scratch()
        self.reads = 0

    def hold(self) -> Any:
        self.reads += 1
        return self.source.hold()


class Hub(TransportChannel):
    """A hub whose Register agrees what the test says, and which takes every stream."""

    def __init__(self, agreed: dict[str, str] | None) -> None:
        self.metadata = []
        self.agreed = agreed
        self.streams: list[list[dict[str, Any]]] = []
        self.health_answer: dict[str, Any] = {}
        self.calls: list[str] = []

    async def send_unary(self, method: str, request: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(method)
        if method == "Register":
            answer: dict[str, Any] = {"accepted": True, "session_id": "s-1", "message": "ok"}
            if self.agreed is not None:
                answer["agreed"] = self.agreed
            return answer
        if method == "Health":
            return dict(self.health_answer)
        return {"success": True, "message": "OK"}

    async def send_stream(self, method, records, *, metadata=None):
        self.calls.append("Ingest")
        self.streams.append([item async for item in records])
        return {"records_received": len(self.streams[-1]), "success": True, "message": "OK"}

    async def close(self) -> None:
        return None


def presentation(source: Any = None) -> Presentation:
    return Presentation(instance_id="m-1", specs=SPECS, releases=source or releases_with_scratch())


def scratch_agreed() -> dict[str, str]:
    return scratch_release().wire()


async def _each(records: list[ContextualRecord]) -> AsyncIterator[ContextualRecord]:
    for one in records:
        yield one


# -- the agreed release, from what was offered ---------------------------------------------------


async def test_the_agreed_release_is_the_one_the_module_offered_read_once() -> None:
    source = Counting()
    client = SpokeClient(channel=Hub(scratch_agreed()), presenting=presentation(source))  # type: ignore[arg-type]
    await client.register(samples.sample_manifest())
    assert source.reads == 1  # the offer and the agreement from one reading
    assert client.held_to is not None and client.held_to.name == SCRATCH_RELEASE
    assert client.held_to.wire() == client.agreed == scratch_agreed()


@pytest.mark.parametrize(
    "agreed",
    [
        {"name": "1.3.0", "hash": "f" * 64},  # a release it does not hold
        {"name": SCRATCH_RELEASE, "hash": "f" * 64},  # a name it offered, another hash
        {"name": TREE_RELEASE},  # no hash
        {"name": 1, "hash": None},
    ],
)
async def test_a_hub_that_agrees_a_release_the_module_did_not_offer_is_refused_stop(
    agreed: dict[str, Any],
) -> None:
    client = SpokeClient(channel=Hub(agreed), presenting=presentation())
    with pytest.raises(RegistrationRefusedError, match="did not offer") as refused:
        await client.register(samples.sample_manifest())
    assert refused.value.reaction == admission.STOP and refused.value.cause is None
    assert client.agreed is None and client.held_to is None and client.session_id is None

    link = ModuleLink(
        samples.sample_manifest(), Hub(agreed), presenting=presentation(), retry_seconds=(0, 0)
    )
    await asyncio.wait_for(link.run(), timeout=5)  # it stops by itself
    status = link.status()
    assert status["state"] == "refused" and status["waits_for_operator"] is True
    assert status["reaction"] == admission.STOP and "did not offer" in status["last_failure"]
    assert status["agreed"] is None and status["held_to"] is None and status["session"] is None


async def test_a_hub_that_agrees_no_release_leaves_nothing_to_hold_to() -> None:
    hub = Hub(None)
    client = SpokeClient(channel=hub, presenting=presentation())
    await client.register(samples.sample_manifest())
    assert client.held_to is None
    answer = await client.stream_records(_each([record(1, LACKED_DOUBT)]))
    assert (answer.sent, answer.withheld) == (1, ())


# -- a record the agreement cannot carry is not sent ---------------------------------------------


async def test_a_record_the_agreement_cannot_carry_is_withheld_and_the_rest_sent() -> None:
    hub = Hub(scratch_agreed())
    client = SpokeClient(channel=hub, presenting=presentation())
    await client.register(samples.sample_manifest())
    batch = [record(1), record(2, LACKED_DOUBT), record(3, "too-wide")]
    answer = await client.stream_records(_each(batch))
    assert answer.sent == 2 and client.records_sent == 2
    (withheld,) = answer.withheld
    assert withheld.record is batch[1] and withheld.index == 1
    assert (withheld.cause, withheld.field, withheld.shown) == (
        "value-not-in-release",
        DOUBT,
        repr(LACKED_DOUBT),
    )
    assert f"release {SCRATCH_RELEASE}" in withheld.why
    assert [item["source"]["tag_path"] for item in hub.streams[0]] == ["line/1", "line/3"]


async def test_a_check_that_fails_withholds_the_record_and_never_ends_the_stream(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The check runs as records enter the stream, and an error raised in a client's request
    stream ends the call with no cause, which the link takes for a hub it cannot reach and sends
    again for ever. So no error of the check may leave it: a record the module could not show to
    be within its agreement is not sent, says why, and the rest go (found reading the build)."""
    from forge_core.link import spoke_client

    real = spoke_client.held_to_release

    def fails_on_the_second(model: Any, release: Any) -> None:
        if model.source.tag_path == "line/2":
            raise RuntimeError("the check itself broke")
        real(model, release)

    monkeypatch.setattr(spoke_client, "held_to_release", fails_on_the_second)
    hub = Hub(scratch_agreed())
    client = SpokeClient(channel=hub, presenting=presentation())
    await client.register(samples.sample_manifest())
    batch = [record(1), record(2), record(3)]
    answer = await client.stream_records(_each(batch))
    assert answer.sent == 2
    (withheld,) = answer.withheld
    assert withheld.record is batch[1] and withheld.cause == "value-not-in-release"
    assert "the check could not be made: RuntimeError: the check itself broke" in withheld.why
    assert [item["source"]["tag_path"] for item in hub.streams[0]] == ["line/1", "line/3"]


async def test_when_every_record_is_withheld_no_ingest_is_made() -> None:
    hub = Hub(scratch_agreed())
    client = SpokeClient(channel=hub, presenting=presentation())
    await client.register(samples.sample_manifest())
    answer = await client.stream_records(_each([record(1, LACKED_DOUBT)] * 2))
    assert answer.sent == 0 and len(answer.withheld) == 2
    assert "Ingest" not in hub.calls


async def test_a_record_held_by_the_release_it_agreed_is_sent() -> None:
    """On the tree's newest release every doubt the image knows is carried."""
    from tests.contract_releases import releases_for_tests, tree_release

    hub = Hub(tree_release().wire())
    client = SpokeClient(channel=hub, presenting=presentation(releases_for_tests()))
    await client.register(samples.sample_manifest())
    answer = await client.stream_records(_each([record(1, LACKED_DOUBT)]))
    assert (answer.sent, answer.withheld) == (1, ())


# -- the link counts it ----------------------------------------------------------------------


async def _linked(hub: Hub) -> tuple[ModuleLink, asyncio.Task[None]]:
    link = ModuleLink(
        samples.sample_manifest(), hub, presenting=presentation(), keepalive_seconds=3600
    )
    task = asyncio.create_task(link.run())
    for _ in range(200):
        if link.status()["state"] == "linked":
            break
        await asyncio.sleep(0.01)
    return link, task


async def test_the_link_counts_a_withheld_record_and_never_sends_it_again() -> None:
    hub = Hub(scratch_agreed())
    link, task = await _linked(hub)
    try:
        for one in (record(1), record(2, LACKED_DOUBT), record(3)):
            link.offer(one)
        for _ in range(200):
            if link.status()["waiting"] == 0:
                break
            await asyncio.sleep(0.01)
        link.offer(record(4))
        for _ in range(200):
            if link.status()["sent"] == 3:
                break
            await asyncio.sleep(0.01)
        status = link.status()
    finally:
        await link.close(drain_seconds=0)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert (status["offered"], status["sent"], status["waiting"], status["withheld"]) == (
        4,
        3,
        0,
        1,
    )
    assert status["offered"] == (
        status["sent"] + status["waiting"] + status["dropped_full"] + status["withheld"]
    )
    assert status["withheld_by_cause"] == {"value-not-in-release": 1}
    last = status["last_withheld"]
    assert (last["cause"], last["field"], last["value"]) == (
        "value-not-in-release",
        DOUBT,
        repr(LACKED_DOUBT),
    )
    assert last["at"] is not None
    assert status["held_to"] == scratch_agreed()
    sent = [item["source"]["tag_path"] for stream in hub.streams for item in stream]
    assert sent == ["line/1", "line/3", "line/4"]  # the withheld one never goes up


async def test_a_batch_whose_every_record_is_withheld_makes_no_call_and_counts_no_batch() -> None:
    hub = Hub(scratch_agreed())
    link, task = await _linked(hub)
    try:
        link.offer(record(1, LACKED_DOUBT))
        for _ in range(200):
            if link.status()["withheld"] == 1:
                break
            await asyncio.sleep(0.01)
        status = link.status()
    finally:
        await link.close(drain_seconds=0)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert (status["sent"], status["withheld"], status["batches"], status["waiting"]) == (
        0,
        1,
        0,
        0,
    )
    assert "Ingest" not in hub.calls and status["last_sent_at"] is None


async def test_the_link_counts_a_health_whose_state_it_cannot_read() -> None:
    hub = Hub(scratch_agreed())
    hub.health_answer = {"state_not_read": "forge.v1.AdapterHealth.state is not a defined code: 0"}
    link = ModuleLink(
        samples.sample_manifest(), hub, presenting=presentation(), keepalive_seconds=0.02
    )
    task = asyncio.create_task(link.run())
    try:
        for _ in range(300):
            if link.status()["health_states_not_read"] >= 2:
                break
            await asyncio.sleep(0.01)
        status = link.status()
    finally:
        await link.close(drain_seconds=0)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert status["health_states_not_read"] >= 2
    assert status["last_health_state_not_read"] == hub.health_answer["state_not_read"]
    assert status["state"] == "linked" and status["failures"] == 0  # an answer, not a failure


# -- the older transport puts it on the module's own health ---------------------------------------


class Module(AdapterBase):
    """A module whose one collection yields the records it is given."""

    manifest = samples.sample_manifest()

    def __init__(self, records: list[ContextualRecord]) -> None:
        super().__init__()
        self.records = records

    async def configure(self, params: dict[str, Any]) -> None:
        return None

    async def start(self) -> None:
        return None

    async def stop(self) -> None:
        return None

    async def health(self) -> AdapterHealth:
        return samples.sample_health()

    async def collect(self) -> AsyncIterator[ContextualRecord]:
        for one in self.records:
            yield one


async def test_the_transport_adapter_puts_what_it_withheld_on_the_modules_own_health() -> None:
    from forge_core.link.transport_adapter import GrpcTransportAdapter

    adapter = Module([record(1), record(2, LACKED_DOUBT), record(3, LACKED_DOUBT)])
    hub = Hub(scratch_agreed())
    transport = GrpcTransportAdapter(adapter=adapter, channel=hub, presenting=presentation())
    await transport.register()
    assert await transport.collect_and_stream() == 1
    health = adapter.refusal_health()
    assert health["refusals"] == {"value-not-in-release": 2}
    assert DOUBT in str(health["last_refusal"]) and repr(LACKED_DOUBT) in health["last_refusal"]
