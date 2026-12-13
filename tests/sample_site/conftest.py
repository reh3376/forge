"""The sample site's own files are not a package: they are loaded by path (FB-372).

Shared by the tests of the line's steps: a simulated machine on a thread of its own, the hub's
app hosting forge-ot from a site's files, and a site whose machine is at a chosen point of its
day at this moment.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import socket
import sys
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

SITE = Path(__file__).resolve().parents[2] / "deploy" / "sample-site"
if str(SITE) not in sys.path:
    sys.path.insert(0, str(SITE))

import machine_schedule  # noqa: E402  (on the path only now)
import simulated_machine  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from forge_hub.api.main import create_app  # noqa: E402
from forge_hub.storage.record_store import MemoryRecordStore  # noqa: E402
from tests.contract_releases import releases_for_tests  # noqa: E402


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class Running:
    """A simulated machine on a free port, on its own thread and event loop."""

    def __init__(
        self,
        machine: type[simulated_machine.SimulatedMachine] = simulated_machine.SimulatedMachine,
        *,
        site: Path = SITE,
        **settings: Any,
    ) -> None:
        self.endpoint = f"opc.tcp://127.0.0.1:{free_port()}/forge/sample-site"
        self._machine, self._site, self._settings = machine, site, settings
        self._ready, self._stop = threading.Event(), threading.Event()
        self._failure: BaseException | None = None
        self._thread = threading.Thread(target=self._run, name="simulated-machine", daemon=True)

    def _run(self) -> None:
        async def serve() -> None:
            schedule = machine_schedule.load(self._site / "schedule.json")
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
    """The hub's app hosting forge-ot from a site's files, against ``endpoint``.

    ``link`` starts the hub's link server on a free port, so the hosted module registers with
    it and sends its records over it, as in the stack. The hub's store is on the client, as
    ``record_store``, for a test to read what was stored. ``store`` is a store that is there
    already: a hub that starts again over the records it holds, as the stack's hub starts
    again over its database.
    """

    def start(
        endpoint: str,
        *,
        site: Path = SITE,
        link: bool = False,
        store: MemoryRecordStore | None = None,
    ) -> TestClient:
        config = json.loads((site / "ot" / "ot-control.json").read_text(encoding="utf-8"))
        (connection,) = config["connections"]
        # What differs from the stack: where the controller is, and how often the link to it
        # is checked. Its clock is read once a second, as everywhere by default (O-8).
        connection["endpoint"] = endpoint
        config["connection_poll_seconds"] = 0.5
        path = tmp_path / "ot-control.json"
        path.write_text(json.dumps(config), encoding="utf-8")
        monkeypatch.setenv("FORGE_OT_CONTROL_CONFIG", str(path))
        monkeypatch.setenv("FORGE_OT_TAGS_DIR", str(site / "ot" / "tags"))
        monkeypatch.setenv("FORGE_SHIFT_CALENDAR_DIR", str(site / "calendar"))
        monkeypatch.setenv("FORGE_GRPC_ENABLED", "true" if link else "false")
        monkeypatch.setenv("FORGE_GRPC_PORT", str(free_port()))
        # the hosted forge-ot's instance, as the stack sets it (FB-164)
        monkeypatch.setenv("FORGE_OT_INSTANCE_ID", "forge-ot-sample-1")
        # a store with the database's promises, as the stack's hub has its database
        store = store if store is not None else MemoryRecordStore()
        # the hub holds the test run's approved copy of the tree's contract release: the
        # tree's awaits the owner
        client = TestClient(create_app(record_store=store, release_source=releases_for_tests()))
        client.record_store = store
        return client

    return start


@pytest.fixture
def site_at(tmp_path: Path):
    """A copy of the sample site whose machine is ``seconds`` into its day at this moment."""

    def make(seconds: int) -> Path:
        site = tmp_path / f"site-at-{seconds}"
        shutil.copytree(SITE / "ot", site / "ot")
        shutil.copytree(SITE / "calendar", site / "calendar")
        document = json.loads((SITE / "schedule.json").read_text(encoding="utf-8"))
        period = sum(segment["seconds"] for segment in document["segments"])
        epoch = datetime.now(UTC) - timedelta(seconds=3 * period + seconds)
        document["epoch"] = epoch.isoformat()
        (site / "schedule.json").write_text(json.dumps(document), encoding="utf-8")
        return site

    return make


def over(client: TestClient):
    """The line's check reads the hub through its HTTP surface."""

    def get(path: str, query: dict[str, str], body: dict[str, Any] | None = None) -> Any:
        answer = client.get(path, params=query) if body is None else client.post(path, json=body)
        answer.raise_for_status()
        return answer.json()

    return get


def briefly(_: float) -> None:
    time.sleep(0.4)
