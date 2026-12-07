"""The site's shift calendar as the hub holds and shows it (FB-375).

A document that is refused, a directory that holds no calendar and a hub that was given no
place to read one from are each on the hub's info and health with the cause, and the hub
starts either way: only the question "which shift" then goes unanswered, and says why.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from httpx import ASGITransport, AsyncClient

from forge_hub.api.main import create_app
from forge_hub.context.calendar import Calendars, ShiftCalendar
from forge_hub.storage.config import StorageConfig
from forge_hub.storage.record_store import MemoryRecordStore

if TYPE_CHECKING:
    import pytest

DOCUMENT: dict[str, Any] = {
    "site": "sample01",
    "version": 1,
    "timezone": "America/Chicago",
    "patterns": [
        {
            "from": "2020-01-01",
            "shifts": [
                {"name": "day", "start": "06:00", "end": "18:00"},
                {"name": "night", "start": "18:00", "end": "06:00"},
            ],
        }
    ],
}
ASK = {"at": "2026-12-07T16:00:00Z"}


def hub(calendars: Calendars | None = None) -> AsyncClient:
    app = create_app(
        storage_config=StorageConfig(), record_store=MemoryRecordStore(), calendars=calendars
    )
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def seen(client: AsyncClient) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """What the hub's info says of its calendars, and its health's component for them."""
    info = (await client.get("/v1/info")).json()["shift_calendar"]
    health = (await client.get("/v1/health")).json()["components"].get("shift-calendar")
    return info, health


async def test_a_hub_that_holds_a_calendar_shows_it_and_answers() -> None:
    calendar = ShiftCalendar.model_validate_json(json.dumps(DOCUMENT))
    async with hub(Calendars.of(calendar)) as client:
        info, health = await seen(client)
        assert info["sites"]["sample01"] == {
            "timezone": "America/Chicago",
            "newest_version": 1,
            "versions": {"1": calendar.hash},
        }
        assert info["refused"] == [] and info["cause"] is None
        assert health is not None and health["status"] == "ok" and health["message"] == "ready"
        answer = (await client.post("/v1/context/shifts/resolve", json=ASK)).json()
        assert answer["shift"]["name"] == "day" and answer["calendar_hash"] == calendar.hash


async def test_the_calendars_are_read_from_the_directory_the_environment_names(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "shifts.v1.json").write_text(json.dumps(DOCUMENT), encoding="utf-8")
    (tmp_path / "shifts.v2.json").write_text(
        json.dumps(
            {**DOCUMENT, "version": 2, "exceptions": [{"date": "2026-12-25", "shifts": []}]}
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("FORGE_SHIFT_CALENDAR_DIR", str(tmp_path))
    async with hub() as client:
        info, health = await seen(client)
        assert info["source"] == str(tmp_path)
        assert info["sites"]["sample01"]["newest_version"] == 2
        assert health is not None and health["status"] == "ok"
        answer = (await client.post("/v1/context/shifts/resolve", json=ASK)).json()
        assert answer["calendar_version"] == 2


async def test_a_refused_document_is_on_info_and_health_with_its_cause(tmp_path) -> None:
    (tmp_path / "good.json").write_text(json.dumps(DOCUMENT), encoding="utf-8")
    (tmp_path / "bad.json").write_text(
        json.dumps({**DOCUMENT, "version": 2, "timezone": "Mars/Olympus"}), encoding="utf-8"
    )
    async with hub(Calendars.load(tmp_path)) as client:
        info, health = await seen(client)
        (refusal,) = info["refused"]
        assert refusal["file"] == "bad.json" and "is not known" in refusal["cause"]
        assert health is not None and health["status"] == "degraded"
        assert "bad.json" in health["message"] and "is not known" in health["message"]
        # the version that was taken still answers
        answer = await client.post("/v1/context/shifts/resolve", json=ASK)
        assert answer.status_code == 200 and answer.json()["calendar_version"] == 1


async def test_a_directory_with_no_calendar_is_said_and_the_hub_starts(tmp_path) -> None:
    async with hub(Calendars.load(tmp_path)) as client:
        info, health = await seen(client)
        assert info["sites"] == {} and "holds no shift calendar" in info["cause"]
        assert health is not None and health["status"] == "unreachable"
        assert "holds no shift calendar" in health["message"]
        answer = await client.post("/v1/context/shifts/resolve", json=ASK)
        assert answer.status_code == 503 and "holds no shift calendar" in answer.json()["detail"]
        assert (await client.get("/healthz")).status_code == 200  # the hub itself runs


async def test_a_hub_given_no_place_to_read_a_calendar_from_says_so(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Not configured is said once, on the info and by the route; it is not a fault of a
    component, so health names no component for it."""
    monkeypatch.delenv("FORGE_SHIFT_CALENDAR_DIR", raising=False)
    async with hub() as client:
        info, health = await seen(client)
        assert info["source"] is None and "was given no place" in info["cause"]
        assert health is None
        answer = await client.post("/v1/context/shifts/resolve", json=ASK)
        assert answer.status_code == 503 and "was given no place" in answer.json()["detail"]
