"""A module's link to its hub, by example (FB-373). Every sequence of offers, taken batches and
batches not taken is in ``test_module_link_exhaustive.py``; here the session: registering, a
refusal, a session the hub forgot, a refused clock, a hub that says nothing, keeping alive,
and saying goodbye.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest

from forge_core import admission
from forge_core.clock import REFUSAL_CAUSE_HEADER, ClockRefusedError
from forge_core.link.codes import ValueRefusedError
from forge_core.link.module_link import LinkState, LinkTimeoutError, ModuleLink, refusal_cause
from forge_core.link.session_label import label
from forge_core.link.spoke_client import RegistrationRefusedError, Streamed

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

MANIFEST = SimpleNamespace(adapter_id="a-module")


class HubRefusedError(Exception):
    """A call the hub refused, with the cause in the call's trailer as the transport gives it."""

    def __init__(self, cause: str) -> None:
        super().__init__(f"refused: {cause}")
        self._cause = cause

    def trailing_metadata(self) -> tuple[tuple[str, str], ...]:
        return ((REFUSAL_CAUSE_HEADER, self._cause),)


class Hub:
    """The link's client speaks to this hub. The test scripts its answers, call by call."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.delivered: list[Any] = []
        self.clients = 0
        self.answers: dict[str, list[Any]] = {}
        self.sessions = 0

    def client(self) -> Client:
        self.clients += 1
        return Client(self)

    async def next(self, call: str) -> None:
        answers = self.answers.get(call) or []
        answer = answers.pop(0) if answers else None
        if answer == "silence":
            await asyncio.Event().wait()  # the hub never answers this call
        if isinstance(answer, asyncio.Future):
            answer = await answer  # the hub answers when the test says, with what it says
        if answer is not None:
            raise answer


class Client:
    def __init__(self, hub: Hub) -> None:
        self.hub = hub

    async def register(self, manifest: Any) -> str:
        self.hub.calls.append("register")
        await self.hub.next("register")
        self.hub.sessions += 1
        return f"session-{self.hub.sessions}"

    async def configure(self, params: dict[str, str]) -> None:
        self.hub.calls.append("configure")
        await self.hub.next("configure")

    async def start(self) -> None:
        self.hub.calls.append("start")
        await self.hub.next("start")

    async def health(self) -> dict[str, Any]:
        self.hub.calls.append("health")
        await self.hub.next("health")
        return {}

    async def stop(self, graceful: bool = True) -> int:
        self.hub.calls.append("stop")
        await self.hub.next("stop")
        return 0

    async def stream_records(self, records: AsyncIterator[Any]) -> Streamed:
        batch = [record async for record in records]
        self.hub.calls.append(f"stream {batch}")
        await self.hub.next("stream")
        self.hub.delivered += batch
        return Streamed(sent=len(batch))


async def _at_once(_: float) -> None:
    await asyncio.sleep(0)


def _link(hub: Hub, **settings: Any) -> ModuleLink:
    settings.setdefault("pause", _at_once)
    settings.setdefault("keepalive_seconds", 3600)
    return ModuleLink(MANIFEST, None, client=hub.client, **settings)


def _watching(link: ModuleLink) -> list[dict[str, Any]]:
    """Each status the link showed while it waited to try again."""
    seen: list[dict[str, Any]] = []

    async def paused(_: float) -> None:
        seen.append(link.status())
        await asyncio.sleep(0)

    link._pause = paused
    return seen


async def _until(condition, seconds: float = 2.0) -> None:
    for _ in range(int(seconds / 0.005)):
        if condition():
            return
        await asyncio.sleep(0.005)
    raise AssertionError("the link did not get there in time")


@pytest.fixture
async def running():
    """Run a link's one task for the test, and end it afterwards."""
    tasks: list[asyncio.Task[None]] = []

    def run(link: ModuleLink) -> ModuleLink:
        tasks.append(asyncio.create_task(link.run()))
        return link

    yield run
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


@pytest.mark.asyncio
async def test_it_registers_once_then_sends_in_batches_in_order(running) -> None:
    hub = Hub()
    link = _link(hub, batch_size=2)
    for record in (1, 2, 3):
        link.offer(record)
    running(link)
    await _until(lambda: link.status()["sent"] == 3)

    assert hub.calls == ["register", "configure", "start", "stream [1, 2]", "stream [3]"]
    status = link.status()
    # the session by its label, as the hub shows it: its id never leaves the link (FB-459)
    assert (status["state"], status["session"]) == ("linked", label("session-1"))
    assert "session_id" not in status
    assert (status["offered"], status["waiting"], status["dropped_full"]) == (3, 0, 0)
    assert (status["batches"], status["registrations"], status["failures"]) == (2, 1, 0)
    assert (status["session_sent"], status["sending"]) == (3, 0)
    assert status["last_sent_at"] is not None and status["last_failure"] is None


@pytest.mark.asyncio
async def test_a_registration_the_hub_rejects_is_shown_and_tried_again(running) -> None:
    hub = Hub()
    hub.answers["register"] = [RuntimeError("Registration rejected: no time governance")] * 2
    link = _link(hub)
    link.offer(1)
    seen = _watching(link)
    running(link)
    await _until(lambda: link.status()["sent"] == 1)

    assert [s["state"] for s in seen] == ["refused", "refused"]
    assert "no time governance" in seen[0]["last_failure"]
    assert seen[0]["waiting"] == 1 and seen[0]["session"] is None
    assert hub.calls.count("register") == 3 and hub.delivered == [1]
    assert link.status()["state"] == "linked" and link.status()["failures"] == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("cause", [c for c in admission.CAUSES if admission.stops(c)])
async def test_a_refusal_of_its_admission_stops_the_link_until_an_operator_restarts_it(
    cause: str,
) -> None:
    """D-15 Q-13, D-18 AD-8: asking again cannot make a refused spec good, so the link stops,
    with the cause on its status, and what the module builds waits and is shown."""
    hub = Hub()
    refused = RegistrationRefusedError(f"Registration rejected: {cause}: why", cause=cause)
    hub.answers["register"] = [refused] * 3
    link = _link(hub)
    link.offer(1)
    await asyncio.wait_for(link.run(), 2)  # it ends by itself
    link.offer(2)
    status = link.status()
    assert hub.calls == ["register"]  # once, and never again
    assert (status["state"], status["refusal_cause"], status["waits_for_operator"]) == (
        "refused",
        cause,
        True,
    )
    assert status["last_failure"] == f"{cause}: Registration rejected: {cause}: why"
    assert (status["waiting"], status["failures"], status["registrations"]) == (2, 1, 0)
    await link.close(drain_seconds=0)
    assert link.status()["state"] == "closed" and link.status()["waiting"] == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("cause", ["not-admitted", "clock_out_of_tolerance", None])
async def test_any_other_refusal_of_a_registration_is_tried_again(cause, running) -> None:
    """The one cause of the list that asks the module to register, a clock refusal (a refused
    spoke proves its clock and is readmitted, FB-093), and a refusal that names no cause: tried
    again."""
    hub = Hub()
    hub.answers["register"] = [RegistrationRefusedError("Registration rejected", cause=cause)]
    link = _link(hub)
    link.offer(1)
    running(link)
    await _until(lambda: link.status()["sent"] == 1)
    assert hub.calls.count("register") == 2 and not link.status()["waits_for_operator"]


@pytest.mark.asyncio
async def test_a_registration_refused_for_the_clock_is_tried_again_by_the_same_client(
    running,
) -> None:
    """The refused answer carried the hub's time. A new client would throw the measurement
    away, and the hub would never count a probe: the module could not get back in."""
    hub = Hub()
    refused = ClockRefusedError("Registration refused", cause="CLOCK_OUT_OF_TOLERANCE")
    hub.answers["register"] = [refused, refused, refused]
    link = _link(hub)
    link.offer(1)
    seen = _watching(link)
    running(link)
    await _until(lambda: link.status()["sent"] == 1)

    assert hub.clients == 1 and hub.calls.count("register") == 4
    assert [s["state"] for s in seen] == ["refused"] * 3
    assert seen[0]["last_failure"].startswith("CLOCK_OUT_OF_TOLERANCE")
    assert link.status()["registrations"] == 1


@pytest.mark.asyncio
async def test_a_step_that_fails_after_registering_is_the_only_step_repeated(running) -> None:
    """The session the hub accepted is kept. Registering again would be refused while the
    first session stands, and would hold every record back until the hub let it go."""
    hub = Hub()
    hub.answers["configure"] = [ConnectionError("the call was cut")]
    hub.answers["start"] = [ConnectionError("the call was cut")]
    link = _link(hub)
    link.offer(1)
    running(link)
    await _until(lambda: link.status()["sent"] == 1)

    assert hub.calls == [
        "register",
        "configure",  # cut
        "configure",
        "start",  # cut
        "configure",
        "start",
        "stream [1]",
    ]
    assert (hub.sessions, hub.clients, link.status()["registrations"]) == (1, 1, 1)


@pytest.mark.asyncio
async def test_a_session_the_hub_no_longer_knows_is_registered_again(running) -> None:
    hub = Hub()
    hub.answers["stream"] = [None, HubRefusedError("SESSION_UNKNOWN")]
    link = _link(hub, batch_size=1)
    link.offer(1)
    running(link)
    await _until(lambda: link.status()["sent"] == 1)
    link.offer(2)
    link.offer(3)
    await _until(lambda: link.status()["sent"] == 3)

    assert hub.delivered == [1, 2, 3]  # the batch the hub refused went up again, in its place
    assert hub.calls.count("register") == 2 and hub.clients == 1
    status = link.status()
    assert (status["session"], status["registrations"]) == (label("session-2"), 2)
    assert (status["sent"], status["session_sent"]) == (3, 2)  # two of them on the new session
    assert status["last_failure"].startswith("SESSION_UNKNOWN")


@pytest.mark.asyncio
async def test_an_earlier_session_still_standing_is_named_and_waited_out(running) -> None:
    hub = Hub()
    standing = RuntimeError("Registration rejected: SESSION_ACTIVE: 'a-module' already has one")
    hub.answers["register"] = [standing]
    link = _link(hub)
    seen = _watching(link)
    running(link)
    await _until(lambda: link.status()["state"] == "linked")

    assert seen[0]["state"] == "refused" and "SESSION_ACTIVE" in seen[0]["last_failure"]
    assert hub.calls.count("register") == 2


@pytest.mark.asyncio
async def test_a_refused_clock_is_proved_again_before_anything_is_sent(running) -> None:
    hub = Hub()
    hub.answers["stream"] = [ClockRefusedError("Ingest refused", cause="CLOCK_OUT_OF_TOLERANCE")]
    link = _link(hub)
    link.offer(1)
    seen = _watching(link)
    running(link)
    await _until(lambda: link.status()["sent"] == 1)

    assert [s["state"] for s in seen] == ["refused"]
    assert hub.calls == ["register", "configure", "start", "stream [1]", "health", "stream [1]"]
    assert hub.sessions == 1  # the session stands: only its clock was refused
    assert link.status()["last_failure"].startswith("CLOCK_OUT_OF_TOLERANCE")


@pytest.mark.asyncio
async def test_after_a_call_that_failed_a_health_is_answered_before_anything_is_sent(
    running,
) -> None:
    """FB-520 (found by the gate-2 review of its first round): a link whose Ingest got no answer
    sent the batch again at once, with no Health between, so no time exchange completed and every
    retry carried the same reading of its clock, which the hub counts as none once it is ninety
    seconds old: an honest module refused for its hub's slowness. Now it asks Health after any
    call that failed, and sends nothing until a call is answered: a Health that fails is a
    failure like any other, waited out and tried again."""
    hub = Hub()
    hub.answers["stream"] = [ConnectionError("the hub did not answer")]
    hub.answers["health"] = [ConnectionError("nor this")]
    link = _link(hub)
    link.offer(1)
    seen = _watching(link)
    running(link)
    await _until(lambda: link.status()["sent"] == 1)

    assert hub.calls == [
        "register",
        "configure",
        "start",
        "stream [1]",  # no answer
        "health",  # no answer either: nothing is sent
        "health",  # answered: an exchange completed
        "stream [1]",
    ]
    assert [s["state"] for s in seen] == ["unreachable", "unreachable"]
    assert link.status()["failures"] == 2 and hub.sessions == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("call", ["register", "configure", "start", "stream"])
async def test_a_hub_that_says_nothing_is_a_failure_and_is_tried_again(running, call: str) -> None:
    """Every call has a deadline. Without one the link waited for ever and said 'linked'."""
    hub = Hub()
    hub.answers[call] = ["silence"]
    link = _link(hub, call_seconds=0.05)
    link.offer(1)
    seen = _watching(link)
    running(link)
    await _until(lambda: link.status()["sent"] == 1)

    named = {"register": "Register", "configure": "Configure", "start": "Start", "stream": "Ingest"}
    assert [s["state"] for s in seen] == ["unreachable"]
    assert seen[0]["last_failure"] == (
        f"LinkTimeoutError: the hub gave no answer to {named[call]} within 0.05 s"
    )
    assert seen[0]["waiting"] == 1 and hub.delivered == [1]
    assert issubclass(LinkTimeoutError, TimeoutError)
    # a call answered before the batch goes again: a Health on the session it has, or the
    # Register, Configure and Start of the session it had not finished (FB-520)
    sent_again = len(hub.calls) - 1 - hub.calls[::-1].index("stream [1]")
    assert hub.calls[sent_again - 1] in ("health", "start")


@pytest.mark.asyncio
async def test_a_hub_silent_to_the_health_asked_after_a_failure_is_asked_again(running) -> None:
    """The Health the link asks after a call that failed has a deadline like every call
    (FB-520's second review: no test held it, and the batch waits on that Health: without the
    deadline a hub that stayed silent to it held the link for good, with nothing counted and
    nothing said). A silent Health is a failure, named, and the link asks again; the batch goes
    once a Health is answered."""
    hub = Hub()
    hub.answers["stream"] = [ConnectionError("the hub did not take it")]
    hub.answers["health"] = ["silence", "silence"]  # twice unanswered, then answered
    link = _link(hub, call_seconds=0.05)
    link.offer(1)
    seen = _watching(link)
    running(link)
    await _until(lambda: link.status()["sent"] == 1)

    assert hub.delivered == [1]
    assert hub.calls.count("health") == 3 and hub.calls.count("stream [1]") == 2
    # nothing was sent between the failed batch and the Health that was answered
    first, last = hub.calls.index("stream [1]"), len(hub.calls) - 1
    assert hub.calls[first + 1 : last] == ["health", "health", "health"]
    silent = [s for s in seen if "Health" in (s["last_failure"] or "")]
    assert silent and all(s["state"] == "unreachable" for s in silent)
    assert silent[-1]["last_failure"] == (
        "LinkTimeoutError: the hub gave no answer to Health within 0.05 s"
    )
    assert link.status()["failures"] == 3  # the batch, and the Health twice


@pytest.mark.asyncio
async def test_with_nothing_to_send_the_session_is_kept_alive(running) -> None:
    hub = Hub()
    link = running(_link(hub, keepalive_seconds=0.02))
    await _until(lambda: hub.calls.count("health") >= 3)
    assert link.status()["state"] == "linked" and link.status()["sent"] == 0


@pytest.mark.asyncio
async def test_a_hub_that_cannot_be_reached_is_tried_again_with_a_growing_delay(running) -> None:
    hub = Hub()
    hub.answers["stream"] = [ConnectionError("no route to the hub")] * 4
    waits: list[float] = []

    async def paused(seconds: float) -> None:
        waits.append(seconds)
        await asyncio.sleep(0)

    link = _link(hub, retry_seconds=(1.0, 4.0), pause=paused)
    link.offer(1)
    running(link)
    await _until(lambda: link.status()["sent"] == 1)

    assert waits == [1.0, 2.0, 4.0, 4.0]
    assert hub.delivered == [1] and hub.sessions == 1  # the session was kept
    assert link.status()["last_failure"] == "ConnectionError: no route to the hub"


@pytest.mark.asyncio
async def test_a_stop_lets_what_waits_go_up_and_then_says_goodbye(running) -> None:
    hub = Hub()
    link = _link(hub, batch_size=1)
    running(link)
    await _until(lambda: link.status()["state"] == "linked")
    for record in (1, 2, 3):
        link.offer(record)

    await link.close()

    assert hub.delivered == [1, 2, 3] and hub.calls[-1] == "stop"
    status = link.status()
    assert (status["state"], status["waiting"], status["sent"]) == ("closed", 0, 3)


@pytest.mark.asyncio
@pytest.mark.parametrize("late_health", ["answered", "SESSION_UNKNOWN"])
async def test_a_link_that_closes_says_goodbye_last_and_ends_closed(running, late_health) -> None:
    """The hub ends the session at the module's goodbye (FB-459), so the goodbye is the link's
    last call: no keepalive follows it, and the link ends closed with no failure counted. It
    used to send one more Health once close woke it; a hub that had ended the session answered
    it SESSION_UNKNOWN, which counted a failure and turned the closed link to refused."""
    hub = Hub()
    if late_health == "SESSION_UNKNOWN":
        hub.answers["health"] = [HubRefusedError("SESSION_UNKNOWN")]
    link = running(_link(hub))
    await _until(lambda: link.status()["state"] == "linked")

    await link.close(drain_seconds=0)
    await asyncio.sleep(0.05)  # the link's task runs on, as it does until its owner ends it

    assert hub.calls == ["register", "configure", "start", "stop"]
    status = link.status()
    assert (status["state"], status["failures"], status["last_failure"]) == ("closed", 0, None)


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", ["SESSION_UNKNOWN", "taken"])
async def test_a_batch_at_the_hub_when_the_link_closes_is_answered_after_the_goodbye(
    running, answer
) -> None:
    """The link gives up draining with a batch still at the hub, says goodbye, and the hub
    answers the batch afterwards. Since FB-459 the hub ended the session at the goodbye and
    refuses the batch SESSION_UNKNOWN: it waits again, shown on the status, and is not counted
    as a failure of a closed link. Or the hub took it before it read the goodbye: it is sent.
    Either way the link stays closed. It used to turn refused, with a failure, or linked."""
    hub = Hub()
    later = asyncio.get_running_loop().create_future()
    hub.answers["stream"] = [later]
    link = running(_link(hub))
    await _until(lambda: link.status()["state"] == "linked")
    link.offer(1)
    await _until(lambda: link.status()["sending"] == 1)

    await link.close(drain_seconds=0.05)  # gives up: the batch is still at the hub
    later.set_result(HubRefusedError("SESSION_UNKNOWN") if answer == "SESSION_UNKNOWN" else None)
    await asyncio.sleep(0.05)

    assert hub.calls == ["register", "configure", "start", "stream [1]", "stop"]
    status = link.status()
    assert (status["state"], status["failures"], status["last_failure"]) == ("closed", 0, None)
    taken = answer == "taken"
    assert (status["sending"], status["waiting"], status["sent"]) == (0, int(not taken), int(taken))
    assert hub.delivered == ([1] if taken else [])


@pytest.mark.asyncio
async def test_a_link_closed_while_its_register_is_out_makes_no_call_after_it(running) -> None:
    """The module stops while its Register is out: there is no session to say goodbye to, and
    when the hub's answer comes no Configure or Start follows it. The hub is left holding an
    unused session of this instance: by FB-459's rule the module's next Register replaces it at
    once, and no call of this link ever reached it. The status names it, and the link stays
    closed. It used to configure and start that session, and show the closed link as linked."""
    hub = Hub()
    later = asyncio.get_running_loop().create_future()
    hub.answers["register"] = [later]
    link = running(_link(hub))
    await _until(lambda: hub.calls == ["register"])

    await link.close(drain_seconds=0)
    later.set_result(None)  # the hub opens the session and answers after the module closed
    await asyncio.sleep(0.05)

    assert hub.calls == ["register"]
    status = link.status()
    assert (status["state"], status["failures"]) == ("closed", 0)
    assert (status["registrations"], status["session"]) == (1, label("session-1"))


@pytest.mark.asyncio
async def test_a_closed_link_ends_at_once_whatever_was_out() -> None:
    """FB-459 (found by review): the link closes while its Start is out, with an hour's
    keepalive. When the hub answers the Start, the link's task ends at once: it begins no call
    and does not wait out the keepalive. It used to come back to its idle wait with close's
    wake-up taken, and sat out the whole keepalive before it ended."""
    hub = Hub()
    later = asyncio.get_running_loop().create_future()
    hub.answers["start"] = [later]
    link = _link(hub, keepalive_seconds=3600)
    task = asyncio.create_task(link.run())
    await _until(lambda: "start" in hub.calls)

    await link.close(drain_seconds=0)
    later.set_result(None)  # the hub answers the Start after the goodbye
    await asyncio.wait_for(task, 1)  # ended at once

    assert hub.calls == ["register", "configure", "start", "stop"]
    assert (link.status()["state"], link.status()["failures"]) == ("closed", 0)


@pytest.mark.asyncio
async def test_a_stop_while_the_hub_is_out_of_reach_shows_what_still_waits(running) -> None:
    hub = Hub()
    hub.answers["stream"] = [ConnectionError("no route to the hub")] * 1000
    link = _link(hub)
    running(link)
    await _until(lambda: link.status()["state"] == "linked")
    link.offer(1)
    link.offer(2)
    await _until(lambda: link.status()["failures"] >= 1)

    await link.close()

    assert hub.calls[-1] == "stop"
    status = link.status()
    assert (status["state"], status["waiting"], status["sent"]) == ("closed", 2, 0)


@pytest.mark.parametrize(
    ("setting", "value", "cause"),
    [
        ("outbox_limit", 0, "outbox_limit is a whole number, 1 or more"),
        ("outbox_limit", True, "outbox_limit is a whole number, 1 or more"),
        ("outbox_limit", "10", "outbox_limit is a whole number, 1 or more"),
        ("batch_size", 0, "batch_size is a whole number, 1 or more"),
        ("batch_size", 2.5, "batch_size is a whole number, 1 or more"),
    ],
)
def test_a_limit_that_is_not_a_number_is_refused(setting: str, value: Any, cause: str) -> None:
    with pytest.raises(ValueError, match=cause):
        ModuleLink(MANIFEST, None, client=Hub().client, **{setting: value})


def test_the_hubs_cause_is_read_from_whatever_carried_the_refusal() -> None:
    assert refusal_cause(HubRefusedError("SESSION_UNKNOWN")) == "SESSION_UNKNOWN"
    refused = ClockRefusedError("refused", cause="CLOCK_UNMEASURED")
    assert refusal_cause(refused) == "CLOCK_UNMEASURED"
    assert refusal_cause(ConnectionError("no route")) is None
    assert LinkState.LINKED.value == "linked"


# -- a stop met while a session is open (FB-428) ------------------------------------------------

VALUE_NOT_IN_RELEASE = "value-not-in-release"


@pytest.mark.asyncio
@pytest.mark.parametrize("carried", ["in process", "over gRPC"])
async def test_a_stream_refused_for_a_value_says_goodbye_and_stops(carried: str) -> None:
    """D-15 T-8: a module that stops says goodbye. The hub refused a stream under
    ``value-not-in-release``, whose reaction is ``stop``, while the session is open: the link
    says goodbye, so the hub ends the session and the admission; it holds no session and shows
    no agreement while it waits for an operator; the refused batch is back in the outbox; and
    ``close`` afterwards sends no second goodbye."""
    hub = Hub()
    refused: Exception = (
        ValueRefusedError(f"{VALUE_NOT_IN_RELEASE}: why", cause=VALUE_NOT_IN_RELEASE)
        if carried == "in process"
        else HubRefusedError(VALUE_NOT_IN_RELEASE)
    )
    hub.answers["stream"] = [refused]
    link = _link(hub, batch_size=2)
    for record in (1, 2, 3):
        link.offer(record)
    await asyncio.wait_for(link.run(), 2)  # it ends by itself
    status = link.status()
    assert hub.calls == ["register", "configure", "start", "stream [1, 2]", "stop"]
    assert (status["state"], status["refusal_cause"], status["waits_for_operator"]) == (
        "refused",
        VALUE_NOT_IN_RELEASE,
        True,
    )
    assert status["reaction"] == admission.STOP
    assert status["session"] is None and status["agreed"] is None and status["held_to"] is None
    assert (status["waiting"], status["sent"], status["withheld"], status["failures"]) == (
        3,
        0,
        0,
        1,
    )
    await link.close(drain_seconds=0)
    assert hub.calls.count("stop") == 1  # no second goodbye
    assert link.status()["state"] == "closed" and link.status()["waiting"] == 3


@pytest.mark.asyncio
async def test_a_goodbye_that_cannot_be_delivered_changes_nothing_else() -> None:
    hub = Hub()
    hub.answers["stream"] = [ValueRefusedError("refused", cause=VALUE_NOT_IN_RELEASE)]
    client = None

    def failing_client() -> Client:
        nonlocal client
        client = Client(hub)

        async def stop(graceful: bool = True) -> int:
            hub.calls.append("stop")
            raise ConnectionError("the hub cannot be reached")

        client.stop = stop  # type: ignore[method-assign]
        return client

    link = ModuleLink(MANIFEST, None, client=failing_client, pause=_at_once, keepalive_seconds=3600)
    link.offer(1)
    await asyncio.wait_for(link.run(), 2)
    status = link.status()
    assert hub.calls[-1] == "stop" and status["waits_for_operator"] is True
    assert status["session"] is None and status["waiting"] == 1
    await link.close(drain_seconds=0)
    assert hub.calls.count("stop") == 1


def test_the_value_refusal_is_read_the_same_in_process_and_over_grpc() -> None:
    in_process = ValueRefusedError("refused", cause=VALUE_NOT_IN_RELEASE)
    assert refusal_cause(in_process) == refusal_cause(HubRefusedError(VALUE_NOT_IN_RELEASE))
    assert refusal_cause(in_process) == VALUE_NOT_IN_RELEASE
    assert admission.stops(VALUE_NOT_IN_RELEASE)


@pytest.mark.asyncio
async def test_a_close_while_the_goodbye_is_out_sends_no_second_goodbye() -> None:
    """Found by the gate-2 review: the link kept its session until the hub had answered the
    goodbye, so a module its operator stopped in that moment said goodbye a second time. The
    link holds no session from the moment it says goodbye."""
    hub = Hub()
    answered: asyncio.Future[None] = asyncio.get_running_loop().create_future()
    hub.answers["stream"] = [HubRefusedError(VALUE_NOT_IN_RELEASE)]
    hub.answers["stop"] = [answered]  # the hub answers the goodbye when the test says
    link = _link(hub, batch_size=2)
    link.offer(1)
    ended = asyncio.create_task(link.run())
    await _until(lambda: hub.calls[-1:] == ["stop"])  # the goodbye is out, not answered
    closing = asyncio.create_task(link.close(drain_seconds=0))
    await asyncio.sleep(0.05)
    answered.set_result(None)
    await asyncio.wait_for(asyncio.gather(ended, closing), 2)
    assert hub.calls.count("stop") == 1
    assert link.status()["state"] == "closed" and link.status()["waiting"] == 1
