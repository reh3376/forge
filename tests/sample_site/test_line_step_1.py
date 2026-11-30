"""Step 1 of the line on the real parts, in one process (FB-372, A-23).

The simulated machine's OPC UA server runs in a thread of its own. The hub's own app hosts
forge-ot from the sample site's files, with only the controller's address changed, and the
line's check reads forge-ot through the hub's HTTP surface. It is the path CI's real-stack job
takes, without the containers: before this no test ran a server, forge-ot's host and a value
together. Two machines that do not follow the schedule must each be caught.
"""

from __future__ import annotations

import asyncio
import json
import socket
import threading
import time
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import line_check
import machine_schedule
import pytest
import simulated_machine
from fastapi.testclient import TestClient

from forge_hub.api.main import create_app
from tests.sample_site.conftest import SITE

if TYPE_CHECKING:
    from pathlib import Path


class Running:
    """A simulated machine on a free port, on its own thread and event loop."""

    def __init__(self, machine: type[simulated_machine.SimulatedMachine], **settings: Any) -> None:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        self.endpoint = f"opc.tcp://127.0.0.1:{port}/forge/sample-site"
        self._machine, self._settings = machine, settings
        self._ready, self._stop = threading.Event(), threading.Event()
        self._failure: BaseException | None = None
        self._thread = threading.Thread(target=self._run, name="simulated-machine", daemon=True)

    def _run(self) -> None:
        async def serve() -> None:
            schedule = machine_schedule.load(SITE / "schedule.json")
            machine = self._machine(
                schedule, endpoint=self.endpoint, interval=0.2, **self._settings
            )
            await machine.start()
            self._ready.set()
            publishing = asyncio.create_task(machine.run())
            while not self._stop.is_set():
                await asyncio.sleep(0.05)
            await machine.stop()
            await publishing

        try:
            asyncio.run(serve())
        except BaseException as error:  # shown to the test, not lost on the thread
            self._failure = error
            self._ready.set()

    def __enter__(self) -> Running:
        self._thread.start()
        assert self._ready.wait(30), "the simulated machine did not start"
        if self._failure is not None:
            raise self._failure
        return self

    def __exit__(self, *_: object) -> None:
        self._stop.set()
        self._thread.join(30)


@pytest.fixture
def hosted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """The hub's app hosting forge-ot from the sample site's files, against ``endpoint``."""

    def start(endpoint: str) -> TestClient:
        config = json.loads((SITE / "ot" / "ot-control.json").read_text(encoding="utf-8"))
        (connection,) = config["connections"]
        connection["endpoint"] = endpoint  # the one thing that differs from the stack
        path = tmp_path / "ot-control.json"
        path.write_text(json.dumps(config), encoding="utf-8")
        monkeypatch.setenv("FORGE_OT_CONTROL_CONFIG", str(path))
        monkeypatch.setenv("FORGE_OT_TAGS_DIR", str(SITE / "ot" / "tags"))
        monkeypatch.setenv("FORGE_GRPC_ENABLED", "false")
        return TestClient(create_app())

    return start


def _briefly(_: float) -> None:
    time.sleep(0.4)


def _get(client: TestClient):
    def get(path: str, query: dict[str, str]) -> Any:
        answer = client.get(path, params=query)
        answer.raise_for_status()
        return answer.json()

    return get


def test_forge_ot_holds_the_simulated_machines_signals(hosted) -> None:
    with Running(simulated_machine.SimulatedMachine) as machine, hosted(machine.endpoint) as hub:
        said = line_check.stage_1(_get(hub), wait=30)
        assert said.startswith("stage 1 holds: forge-ot has Filler01's six signals")

        status = hub.get("/api/v1/ot/control/status").json()["connections"]
        assert (status["total"], status["connected"], status["clock_refused"]) == (1, 1, [])
        link = status["connections"]["PACK01"]
        assert (link["connection_state"], link["subscribed_tags"]) == ("CONNECTED", 6)
        assert hub.get("/v1/info").json()["ot_module"]["tags_loaded"] == 6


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
            line_check.stage_1(_get(hub), wait=2.5, sleep=_briefly)
        assert "forge-ot does not hold the simulated machine's signals" in str(caught.value)


def test_with_no_machine_the_check_says_what_is_missing(hosted) -> None:
    with hosted("opc.tcp://127.0.0.1:9/forge/sample-site") as hub:  # nothing listens there
        with pytest.raises(line_check.LineBroken, match="quality") as caught:
            line_check.stage_1(_get(hub), wait=2, sleep=_briefly)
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
