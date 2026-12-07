"""Tests for the Context Engine FastAPI service."""

from __future__ import annotations

import json

import pytest
from httpx import ASGITransport, AsyncClient

from forge_hub.context.calendar import Calendars, ShiftCalendar
from forge_hub.context.service import create_context_app


@pytest.fixture
def app():
    return create_context_app()


@pytest.fixture
async def client(app):
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


class TestEquipmentEndpoints:
    @pytest.mark.asyncio
    async def test_register_equipment(self, client):
        resp = await client.post(
            "/v1/context/equipment",
            json={
                "equipment_id": "FERM-001",
                "name": "Fermenter 1",
                "site": "WHK-Main",
                "area": "Fermentation",
                "equipment_type": "fermenter",
            },
        )
        assert resp.status_code == 201
        data = resp.json()
        assert data["equipment_id"] == "FERM-001"
        assert data["site"] == "WHK-Main"

    @pytest.mark.asyncio
    async def test_get_equipment(self, client):
        await client.post(
            "/v1/context/equipment",
            json={
                "equipment_id": "E1",
                "name": "E1",
                "site": "S",
            },
        )
        resp = await client.get("/v1/context/equipment/E1")
        assert resp.status_code == 200
        assert resp.json()["equipment_id"] == "E1"

    @pytest.mark.asyncio
    async def test_get_equipment_not_found(self, client):
        resp = await client.get("/v1/context/equipment/missing")
        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_list_equipment_by_site(self, client):
        await client.post(
            "/v1/context/equipment",
            json={
                "equipment_id": "E1",
                "name": "E1",
                "site": "S",
            },
        )
        await client.post(
            "/v1/context/equipment",
            json={
                "equipment_id": "E2",
                "name": "E2",
                "site": "S",
            },
        )
        resp = await client.get("/v1/context/equipment", params={"site": "S"})
        assert resp.status_code == 200
        assert len(resp.json()) == 2

    @pytest.mark.asyncio
    async def test_delete_equipment(self, client):
        await client.post(
            "/v1/context/equipment",
            json={
                "equipment_id": "E1",
                "name": "E1",
                "site": "S",
            },
        )
        resp = await client.delete("/v1/context/equipment/E1")
        assert resp.status_code == 204

    @pytest.mark.asyncio
    async def test_delete_equipment_not_found(self, client):
        resp = await client.delete("/v1/context/equipment/missing")
        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_get_children(self, client):
        await client.post(
            "/v1/context/equipment",
            json={
                "equipment_id": "AREA-1",
                "name": "Area 1",
                "site": "S",
            },
        )
        await client.post(
            "/v1/context/equipment",
            json={
                "equipment_id": "E1",
                "name": "E1",
                "site": "S",
                "parent_id": "AREA-1",
            },
        )
        resp = await client.get("/v1/context/equipment/AREA-1/children")
        assert resp.status_code == 200
        assert len(resp.json()) == 1


class TestBatchEndpoints:
    @pytest.mark.asyncio
    async def test_register_batch(self, client):
        resp = await client.post(
            "/v1/context/batches",
            json={
                "batch_id": "B001",
                "equipment_id": "FERM-001",
                "recipe_id": "R001",
                "lot_id": "L001",
            },
        )
        assert resp.status_code == 201
        assert resp.json()["batch_id"] == "B001"

    @pytest.mark.asyncio
    async def test_list_active_batches(self, client):
        await client.post(
            "/v1/context/batches",
            json={
                "batch_id": "B001",
                "equipment_id": "E1",
            },
        )
        resp = await client.get("/v1/context/batches/active")
        assert resp.status_code == 200
        assert len(resp.json()) == 1

    @pytest.mark.asyncio
    async def test_complete_batch(self, client):
        await client.post(
            "/v1/context/batches",
            json={
                "batch_id": "B001",
                "equipment_id": "E1",
            },
        )
        resp = await client.post("/v1/context/batches/B001/complete")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "completed"
        assert data["ended_at"] is not None

    @pytest.mark.asyncio
    async def test_complete_batch_not_found(self, client):
        resp = await client.post("/v1/context/batches/missing/complete")
        assert resp.status_code == 404


class TestModeEndpoints:
    @pytest.mark.asyncio
    async def test_set_mode(self, client):
        resp = await client.post(
            "/v1/context/modes",
            json={
                "equipment_id": "E1",
                "mode": "PRODUCTION",
                "source": "plc-signal",
            },
        )
        assert resp.status_code == 201
        assert resp.json()["mode"] == "PRODUCTION"

    @pytest.mark.asyncio
    async def test_get_mode(self, client):
        await client.post(
            "/v1/context/modes",
            json={
                "equipment_id": "E1",
                "mode": "CIP",
            },
        )
        resp = await client.get("/v1/context/modes/E1")
        assert resp.status_code == 200
        assert resp.json()["mode"] == "CIP"

    @pytest.mark.asyncio
    async def test_get_mode_not_found(self, client):
        resp = await client.get("/v1/context/modes/missing")
        assert resp.status_code == 404


CALENDAR = {
    "site": "sample01",
    "version": 1,
    "timezone": "America/Chicago",
    "patterns": [
        {
            "from": "2026-01-01",
            "shifts": [
                {"name": "day", "start": "06:00", "end": "14:00"},
                {"name": "late", "start": "14:00", "end": "22:00"},
                {"name": "night", "start": "22:00", "end": "06:00"},
            ],
        }
    ],
}


def calendar_of(**changes):
    return ShiftCalendar.model_validate_json(json.dumps({**CALENDAR, **changes}))


@pytest.fixture
async def with_calendar():
    """The context routes of a hub that holds two versions of one site's calendar."""
    moved = calendar_of(version=2, exceptions=[{"date": "2026-12-25", "shifts": []}])
    app = create_context_app(calendars=Calendars.of(calendar_of(), moved))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


class TestShiftEndpoint:
    """The shift of an instant, worked out from the site's calendar (FB-375)."""

    URL = "/v1/context/shifts/resolve"

    @pytest.mark.asyncio
    async def test_the_shift_of_an_instant_with_the_calendar_that_says_so(self, with_calendar):
        resp = await with_calendar.post(self.URL, json={"at": "2026-12-07T16:00:00Z"})
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["certain"] is True and body["candidates"] == [] and not body["none_planned"]
        assert body["shift"] == {
            "name": "day",
            "date": "2026-12-07",
            "start": "2026-12-07T12:00:00Z",
            "end": "2026-12-07T20:00:00Z",
        }
        assert (body["site"], body["calendar_version"]) == ("sample01", 2)
        assert body["calendar_hash"].startswith("sha256:") and body["margin_seconds"] == 0.0

    @pytest.mark.asyncio
    async def test_a_margin_that_crosses_an_edge_is_not_given_one_shift(self, with_calendar):
        """The owner's example: 05:59:59.6 by the site's clock, known to within a second."""
        resp = await with_calendar.post(
            self.URL, json={"at": "2026-12-07T11:59:59.600Z", "margin_seconds": 1}
        )
        body = resp.json()
        assert resp.status_code == 200 and body["certain"] is False and body["shift"] is None
        assert [c["name"] for c in body["candidates"]] == ["night", "day"]
        assert body["candidates"][0]["date"] == "2026-12-06" and body["none_planned"] is False

    @pytest.mark.asyncio
    async def test_a_named_version_answers_by_that_version(self, with_calendar):
        christmas = {"at": "2026-12-25T16:00:00Z"}
        newest = (await with_calendar.post(self.URL, json=christmas)).json()
        first = (await with_calendar.post(self.URL, json={**christmas, "version": 1})).json()
        assert newest["certain"] and newest["shift"] is None and newest["calendar_version"] == 2
        assert first["shift"]["name"] == "day" and first["calendar_version"] == 1
        assert first["calendar_hash"] != newest["calendar_hash"]

    @pytest.mark.asyncio
    async def test_what_the_hub_cannot_answer_is_refused_with_its_cause(self, with_calendar):
        cases = [
            ({"at": "2026-12-07T16:00:00Z", "version": 9}, 404, "has no calendar version 9"),
            ({"at": "2026-12-07T16:00:00Z", "site": "elsewhere"}, 404, "holds no calendar of"),
            ({"at": "2025-06-01T16:00:00Z"}, 422, "begins on 2026-01-01"),
            ({"at": "2026-12-07T16:00:00"}, 422, "timezone"),
            ({"at": "2026-12-07T16:00:00Z", "margin_seconds": -1}, 422, "greater than or equal"),
            ({"timestamp": "2026-12-07T16:00:00Z"}, 422, "at"),
        ]
        for request, status, cause in cases:
            resp = await with_calendar.post(self.URL, json=request)
            assert resp.status_code == status, (request, resp.text)
            assert cause in resp.text, (request, resp.text)

    @pytest.mark.asyncio
    async def test_a_hub_with_no_calendar_says_so(self, client):
        resp = await client.post(self.URL, json={"at": "2026-12-07T16:00:00Z"})
        assert resp.status_code == 503
        assert "was given no place to read a shift calendar from" in resp.json()["detail"]


class TestEnrichEndpoint:
    @pytest.mark.asyncio
    async def test_enrich_with_equipment(self, client):
        # Register equipment first
        await client.post(
            "/v1/context/equipment",
            json={
                "equipment_id": "FERM-001",
                "name": "Fermenter 1",
                "site": "WHK-Main",
                "area": "Fermentation",
            },
        )
        resp = await client.post(
            "/v1/context/enrich",
            json={
                "equipment_id": "FERM-001",
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["site"] == "WHK-Main"
        assert data["area"] == "Fermentation"
        assert "site" in data["fields_added"]

    @pytest.mark.asyncio
    async def test_enrich_carries_the_registry_slots(self, client):
        """FB-013: shift (old name) is accepted; shift_id and the three slots come back."""
        resp = await client.post(
            "/v1/context/enrich",
            json={
                "shift": "Custom",
                "event_type": "step.started",
                "event_timestamp": "2026-04-05T14:30:00Z",
                "work_order_id": "WO-7",
            },
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["shift_id"] == "Custom" and "shift" not in body
        assert body["event_type"] == "step.started"
        assert body["event_timestamp"] == "2026-04-05T14:30:00Z"
        assert body["work_order_id"] == "WO-7"

    async def test_enrich_empty_context(self, client):
        resp = await client.post("/v1/context/enrich", json={})
        assert resp.status_code == 200
        assert resp.json()["fields_added"] == []

    @pytest.mark.asyncio
    async def test_enrich_with_batch_and_mode(self, client):
        await client.post(
            "/v1/context/equipment",
            json={
                "equipment_id": "E1",
                "name": "E1",
                "site": "S",
            },
        )
        await client.post(
            "/v1/context/batches",
            json={
                "batch_id": "B1",
                "equipment_id": "E1",
                "lot_id": "L1",
                "recipe_id": "R1",
            },
        )
        resp = await client.post(
            "/v1/context/enrich",
            json={
                "equipment_id": "E1",
            },
        )
        data = resp.json()
        assert data["batch_id"] == "B1"
        assert data["operating_mode"] == "PRODUCTION"
