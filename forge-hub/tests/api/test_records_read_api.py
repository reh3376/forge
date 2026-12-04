"""A record is read back through the hub, and a read that fails says so (FB-374)."""

from __future__ import annotations

import math
import os
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

import pytest
from httpx import ASGITransport, AsyncClient
from tests.record_samples import T0, TAG, full_record

from forge_hub.api import main
from forge_hub.api.main import create_app
from forge_hub.storage.config import StorageConfig
from forge_hub.storage.record_store import (
    ALERT_AND_ISSUE,
    MemoryRecordStore,
    TimescaleRecordStore,
)

REPO = Path(__file__).resolve().parents[3]


@pytest.fixture
def store() -> MemoryRecordStore:
    return MemoryRecordStore()


def _client(app) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


@pytest.fixture
async def client(store: MemoryRecordStore):
    with patch.dict(os.environ, {"FORGE_GRPC_ENABLED": "false"}):
        app = create_app(storage_config=StorageConfig(), record_store=store)
    async with _client(app) as one:
        yield one


def _window(first: float = 0, last: float = 60, **more: object) -> dict[str, object]:
    return {
        "tag_path": TAG,
        "start": (T0 + timedelta(seconds=first)).isoformat(),
        "end": (T0 + timedelta(seconds=last)).isoformat(),
        **more,
    }


async def test_a_tags_history_comes_back_oldest_first_with_all_of_each_record(
    client: AsyncClient, store: MemoryRecordStore
) -> None:
    sent = [full_record(n, raw) for n, raw in enumerate([7, "42", math.nan, b"\x00\xff", None])]
    await store.write_batch(sent[::-1])
    body = (await client.get("/v1/records", params=_window())).json()
    assert (body["count"], body["more"], body["tag_path"]) == (5, False, TAG)
    assert [item["record_id"] for item in body["records"]] == [str(r.record_id) for r in sent]
    assert [(item["value"]["raw"], item["value"]["raw_kind"]) for item in body["records"]] == [
        (7, "int"),
        ("42", "str"),  # the text, not the number
        ("nan", "float"),  # JSON has no such number: the text, with its kind beside it
        ("AP8=", "bytes"),
        (None, "null"),
    ]
    stamp = body["records"][0]["timestamp"]
    assert stamp["source_time"] == "2026-11-30T12:00:00Z"
    assert (stamp["source_offset_seconds"], stamp["source_clock"]) == (0.28, "device:PACK01")
    assert stamp["source_time_as_sent"] == "2026-11-30T12:00:00.280000Z"
    assert stamp["time_quality"]["accuracy_class"] == "T0"
    assert body["records"][0]["context"]["equipment_id"] == "Filler01"


async def test_a_history_cut_short_says_so(client: AsyncClient, store: MemoryRecordStore) -> None:
    await store.write_batch([full_record(n, n) for n in range(10)])
    body = (await client.get("/v1/records", params=_window(limit=4))).json()
    assert ([item["value"]["raw"] for item in body["records"]], body["more"]) == (
        [0, 1, 2, 3],
        True,
    )
    body = (await client.get("/v1/records", params=_window(first=8))).json()
    assert ([item["value"]["raw"] for item in body["records"]], body["more"]) == ([8, 9], False)
    latest = (await client.get("/v1/records/latest", params={"tag_path": TAG})).json()
    assert latest["record"]["value"]["raw"] == 9
    none = (await client.get("/v1/records/latest", params={"tag_path": "no/such/tag"})).json()
    assert none == {"tag_path": "no/such/tag", "record": None}
    empty = (await client.get("/v1/records", params=_window() | {"tag_path": "no/such"})).json()
    assert (empty["count"], empty["records"], empty["more"]) == (0, [], False)


async def test_a_reader_who_follows_next_gets_every_record_once(
    client: AsyncClient, store: MemoryRecordStore
) -> None:
    """Three records read at one time and pages of two: going on from the last record's
    time alone gave the first two for ever and never the third (found by review)."""
    sent = [full_record(0, n) for n in range(3)] + [full_record(1, n) for n in range(3, 7)]
    await store.write_batch(sent)
    got, params, pages = [], _window(limit=2), 0
    while pages < 10:
        body = (await client.get("/v1/records", params=params)).json()
        got += [item["record_id"] for item in body["records"]]
        pages += 1
        if not body["more"]:
            assert body["next"] is None
            break
        params = params | body["next"]  # the place to go on from: a time and a record
    assert pages == 4
    assert sorted(got) == sorted(str(one.record_id) for one in sent)


async def test_a_value_json_cannot_carry_is_given_as_the_text_the_store_keeps(
    client: AsyncClient, store: MemoryRecordStore
) -> None:
    """A not-a-number inside a JSON value came back as null (found by review): a failed
    sensor in a list read as an empty reading."""
    await store.write_batch(
        [full_record(0, {"a": math.nan, "b": [1, math.inf]}), full_record(1, {"a": 1.5})]
    )
    body = (await client.get("/v1/records", params=_window())).json()
    first, second = (item["value"] for item in body["records"])
    assert (first["raw"], first["raw_kind"]) == ('{"a": NaN, "b": [1, Infinity]}', "json")
    assert (second["raw"], second["raw_kind"]) == ({"a": 1.5}, "json")  # an object when it can be


async def test_a_text_padded_by_a_controller_comes_back_as_it_was(
    client: AsyncClient, store: MemoryRecordStore
) -> None:
    stored = await store.write_batch([full_record(0, "LOT-17\x00\x00\x00\x00")])
    assert stored.refused == ()
    latest = (await client.get("/v1/records/latest", params={"tag_path": TAG})).json()
    assert latest["record"]["value"]["raw"] == "LOT-17\x00\x00\x00\x00"
    assert latest["record"]["value"]["raw_kind"] == "str-escaped"


@pytest.mark.parametrize(
    ("params", "said"),
    [
        (_window() | {"start": "2026-11-30T12:00:00"}, "start carries no time zone"),
        (_window() | {"end": "2026-11-30T12:00:00"}, "end carries no time zone"),
        (_window(first=60, last=0), "start is not before end"),
        (_window(limit=0), "greater than or equal to 1"),
        (_window(limit=10_001), "less than or equal to 10000"),
        ({"start": T0.isoformat()}, "tag_path"),
        ({"tag_path": TAG}, "start"),
        (_window() | {"tag_path": "A\x00B"}, "tag path holds a character"),
        (_window() | {"after": "not-an-id"}, "after"),
    ],
    ids=[
        "start without a zone",
        "end without a zone",
        "backwards",
        "no limit",
        "all of it",
        "no tag",
        "no start",
        "a tag path no tag has",
        "no such place to go on from",
    ],
)
async def test_a_read_that_asks_for_nothing_definite_is_refused(
    client: AsyncClient, params: dict[str, object], said: str
) -> None:
    response = await client.get("/v1/records", params=params)
    assert response.status_code == 422
    assert said in response.text


async def test_a_read_from_a_store_that_cannot_be_reached_says_so(
    client: AsyncClient, store: MemoryRecordStore
) -> None:
    """An empty list means there is no history. An outage is not that."""
    await store.write_batch([full_record(0, 1)])
    store.unavailable = "the database is down"
    for route, params in (("/v1/records", _window()), ("/v1/records/latest", {"tag_path": TAG})):
        response = await client.get(route, params=params)
        assert response.status_code == 503
        assert response.json()["detail"] == {
            "cause": "STORAGE_UNAVAILABLE",
            "message": "the database is down",
        }
    said = (await client.get("/v1/info")).json()["record_store"]
    assert (said["name"], said["state"], said["cause"]) == (
        "memory",
        "unreachable",
        "the database is down",
    )


async def test_the_hub_says_how_many_values_it_stored_as_not_reliable_and_why(
    client: AsyncClient, store: MemoryRecordStore
) -> None:
    """Until the alert and the issue exist (FB-420, deferred by the owner on 2026-12-02), the
    hub's status carries the count, by module, clock and reason, and says they are not built."""
    assert (await client.get("/v1/info")).json()["record_store"]["not_reliable"]["stored"] == 0
    await store.write_batch([full_record(0, 1), full_record(1, 2)])
    said = (await client.get("/v1/info")).json()["record_store"]["not_reliable"]
    assert said["by"] == [
        {"adapter_id": "forge-ot", "source_clock": "device:PACK01", "reason": "moved", "count": 2}
    ]
    assert (said["stored"], said["alert_and_issue"]) == (2, ALERT_AND_ISSUE)
    assert said["since"] is not None  # a count since a moment: it starts again with the hub
    health = await client.get("/v1/health")  # and health answers with it, as JSON
    assert health.status_code == 200
    assert ALERT_AND_ISSUE in health.text and '"reason":"moved"' in health.text.replace(" ", "")


async def test_an_app_built_with_no_store_says_it_has_none() -> None:
    with patch.dict(os.environ, {"FORGE_GRPC_ENABLED": "false"}):
        app = create_app(storage_config=StorageConfig())
    async with _client(app) as client:
        response = await client.get("/v1/records", params=_window())
        assert (response.status_code, response.json()["detail"]["cause"]) == (
            503,
            "NO_RECORD_STORE",
        )
        assert (await client.get("/v1/info")).json()["record_store"] is None


async def test_health_asks_the_store_itself(monkeypatch, store: MemoryRecordStore) -> None:
    """The store's own word, on the path records take.

    The probes of the databases open connections of their own: they were green while
    every record went to memory.
    """
    checks = {}

    class Recorder(main.HealthOrchestrator):
        def register(self, name, check):
            checks[name] = check
            super().register(name, check)

    monkeypatch.setattr(main, "HealthOrchestrator", Recorder)
    monkeypatch.setenv("FORGE_GRPC_ENABLED", "false")
    create_app(storage_config=StorageConfig(), record_store=store)
    ready = await checks["record-store"]()
    assert (ready.name, ready.status.value, ready.message) == ("record-store", "ok", "ready")
    # health carries the count of values stored as not reliable, and that nothing alerts yet
    await store.write_batch([full_record(0, 1)])
    counted = (await checks["record-store"]()).details["not_reliable"]
    assert (counted["stored"], counted["alert_and_issue"]) == (1, ALERT_AND_ISSUE)
    store.unavailable = "the database is down"
    down = await checks["record-store"]()
    assert (down.status.value, down.message) == ("unreachable", "the database is down")
    assert down.details["state"] == "unreachable"
    checks.clear()
    create_app(storage_config=StorageConfig())
    assert "record-store" not in checks  # an app with no store claims no store


def test_the_app_the_image_runs_keeps_its_records_in_the_database(monkeypatch) -> None:
    """The store is named once, from the environment, and never by what can be reached.

    Before FB-374 the image ran ``create_app()`` with no store, and every record went to a
    buffer in memory while health said every database was reachable.
    """
    monkeypatch.setenv("FORGE_GRPC_ENABLED", "false")
    monkeypatch.setenv("TIMESCALE_HOST", "timescale.example.invalid")
    app = main.hub_app()  # builds; nothing is connected until the app runs
    assert isinstance(app.state.record_store, TimescaleRecordStore)
    assert app.state.record_store.describe()["state"] == "closed"
    assert isinstance(main.app.state.record_store, TimescaleRecordStore)
    image = (REPO / "deploy" / "docker" / "Dockerfile.forge").read_text(encoding="utf-8")
    assert "forge_hub.api.main:app" in image
