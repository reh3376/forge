"""Step 1 of the line on the real parts, in one process (FB-372, A-23).

The simulated machine's OPC UA server runs in a thread of its own. The hub's own app hosts
forge-ot from the sample site's files, with only the controller's address changed, and the
line's check reads forge-ot through the hub's HTTP surface. It is the path CI's real-stack job
takes, without the containers: before this no test ran a server, forge-ot's host and a value
together. Two machines that do not follow the schedule must each be caught, and so must a
controller forge-ot does not trust or has not yet judged (PR 219).
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from typing import Any

import line_check
import pytest
import simulated_machine
from asyncua import Client, ua

from tests.sample_site.conftest import SITE, Running, briefly, over


def test_forge_ot_holds_the_simulated_machines_signals(hosted) -> None:
    with Running(simulated_machine.SimulatedMachine) as machine, hosted(machine.endpoint) as hub:
        said = line_check.stage_1(over(hub), wait=30)
        assert said.startswith(
            "stage 1 holds: forge-ot trusts Filler01's clock and has its six signals"
        )

        status = hub.get("/api/v1/ot/control/status").json()["connections"]
        assert (status["total"], status["connected"], status["clock_refused"]) == (1, 1, [])
        link = status["connections"]["PACK01"]
        assert (link["connection_state"], link["subscribed_tags"]) == ("CONNECTED", 6)
        assert hub.get("/v1/info").json()["ot_module"]["tags_loaded"] == 6
        # the check waited for forge-ot's verdict on the controller's clock, not only for values
        assert link["clock_samples"] >= 3
        assert link["clock_state"] == "STEADY"


def test_a_read_of_the_machines_clock_gives_the_time_of_the_read() -> None:
    """A controller answers with its clock as it stands (PR 219).

    The library refreshes its clock node once a second, so a read came back up to a second
    old. forge-ot measured that as the controller's clock being behind and, three probes
    later, delivered nothing from it; no test ran that long. Read over more than a second,
    every answer lies between the moment it was asked for and the moment it arrived.
    """
    slack = timedelta(milliseconds=5)  # inside the 10 ms the sample site's class allows

    async def reads(endpoint: str) -> list[tuple[datetime, datetime, datetime]]:
        found = []
        async with Client(endpoint) as client:
            node = client.get_node(ua.NodeId(ua.ObjectIds.Server_ServerStatus_CurrentTime))
            for _ in range(8):
                asked = datetime.now(UTC)
                read = await node.read_value()
                read = read if read.tzinfo is not None else read.replace(tzinfo=UTC)
                found.append((asked, read, datetime.now(UTC)))
                await asyncio.sleep(0.15)
        return found

    with Running(simulated_machine.SimulatedMachine) as machine:
        for asked, read, arrived in asyncio.run(reads(machine.endpoint)):
            assert asked - slack <= read <= arrived + slack, (
                f"the machine's clock read {(asked - read).total_seconds():.3f} s old"
            )


def _controllers(*, refused: bool = False, cause: str | None = None, **link: Any) -> Any:
    one = {
        "connected": True,
        "connection_state": "CONNECTED",
        "clock_state": "STEADY",
        "clock_samples": 3,
    } | link
    one["clock"] = {"cause": cause}
    status = {"connections": {"PACK01": one}, "clock_refused": ["PACK01"] if refused else []}
    return lambda _route, _query: {"connections": status}


NO_TIME = "3 readings in a row brought no time: the server answered without a time"
STEP = "the clock moved -0.279583 s between its last two readings 1.000 s apart"


@pytest.mark.parametrize(
    ("get", "said"),
    [
        (_controllers(), []),
        (lambda _route, _query: {"connections": {"connections": {}}}, ["no connection"]),
        (
            _controllers(refused=True, clock_state="UNREADABLE", cause=NO_TIME),
            ["cannot read PACK01's clock", "brought no time"],
        ),
        (
            _controllers(connected=False, connection_state="RECONNECTING"),
            ["not connected to PACK01: RECONNECTING"],
        ),
        (_controllers(clock_state="WIDE", cause=STEP), ["PACK01's clock as WIDE", "-0.279583 s"]),
        (_controllers(clock_state="UNREAD"), ["PACK01's clock as UNREAD"]),
        (_controllers(clock_samples=2), ["read PACK01's clock 2 time(s)", "judged after 3"]),
    ],
    ids=[
        "steady",
        "no connection",
        "unreadable",
        "not connected",
        "in fault",
        "never read",
        "not yet judged",
    ],
)
def test_stage_1_reads_forge_ots_own_word_on_its_controllers(get: Any, said: list[str]) -> None:
    """Values alone prove nothing: forge-ot's tags keep the last values of a controller it
    refuses. In CI stage 1 held and, seconds later, stage 2 found that nothing arrived."""
    found = line_check.controller_differences(get, 3)
    assert len(found) == (1 if said else 0)
    assert all(part in found[0] for part in said)


class CountsAHundredTooMany(simulated_machine.SimulatedMachine):
    """Publishes a count the schedule never gave."""

    @staticmethod
    def _value(value: object, kind: object) -> object:
        made = simulated_machine.SimulatedMachine._value(value, kind)
        return (
            made + 100
            if isinstance(made, int) and not isinstance(made, bool) and made > 1000
            else made
        )


def _an_hour_ago() -> datetime:
    return datetime.now(UTC) - timedelta(hours=1)


BROKEN: tuple[tuple[str, type[simulated_machine.SimulatedMachine], dict[str, Any], str], ...] = (
    ("a count the schedule never gave", CountsAHundredTooMany, {}, "the schedule gives"),
    (
        "values an hour old",
        simulated_machine.SimulatedMachine,
        {"clock": _an_hour_ago},
        "is not current",
    ),
)


@pytest.mark.parametrize(
    ("what", "machine", "settings", "said"), BROKEN, ids=[b[0] for b in BROKEN]
)
def test_a_machine_that_does_not_follow_the_schedule_is_caught(
    what: str, machine, settings: dict[str, Any], said: str, hosted
) -> None:
    with Running(machine, **settings) as running, hosted(running.endpoint) as hub:
        with pytest.raises(line_check.LineBroken, match=said) as caught:
            line_check.stage_1(over(hub), wait=2.5, sleep=briefly)
        assert "forge-ot does not hold the simulated machine's signals" in str(caught.value)


def test_with_no_machine_the_check_says_what_is_missing(hosted) -> None:
    with hosted("opc.tcp://127.0.0.1:9/forge/sample-site") as hub:  # nothing listens there
        with pytest.raises(line_check.LineBroken, match="quality") as caught:
            line_check.stage_1(over(hub), wait=2, sleep=briefly)
        assert "StateCurrent" in str(caught.value)


def test_the_sample_sites_files_agree_with_each_other() -> None:
    """The tags name the nodes the machine publishes, on the connection the config declares."""
    config = json.loads((SITE / "ot" / "ot-control.json").read_text(encoding="utf-8"))
    (connection,) = config["connections"]
    assert connection["endpoint"] == "opc.tcp://simulated-machine:4840/forge/sample-site"
    assert simulated_machine.ENDPOINT.endswith(":4840/forge/sample-site")
    assert connection["source_timestamp_origin"] == "device" and config["mqtt"] == {"mode": "none"}
    tags = json.loads((SITE / "ot" / "tags" / "filler01.tags.json").read_text(encoding="utf-8"))
    published = {
        f"ns={simulated_machine.NAMESPACE_INDEX};s=Filler01.{name}"
        for name, _, _ in simulated_machine.NODES
    }
    assert {tag["opcua_node_id"] for tag in tags} == published
    assert {tag["connection_name"] for tag in tags} == {connection["name"]}
    assert set(line_check.sample_tags().values()) == set(line_check.SIGNAL.values())
