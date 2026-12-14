"""The hub's side of a value read again (FB-419).

A module that starts reports every tag once, as it stands. The hub keeps, for each session,
which record was the first of each tag, hands that to the store with the session's records,
and takes a session's batches one at a time (``docs/decisions/one-observation-stored-once.md``).
These run the real servicer and pipeline over a memory store: a planned stop and start of the
hub, a module that starts again under a running hub, and a batch that comes again because
the store could not be reached.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from tests.admission_specs import hub_admissions, mes_agreement
from tests.samples import module_manifest_path

from forge_core.link.serialization import pydantic_to_proto
from forge_core.models.adapter import AdapterManifest
from forge_core.models.contextual_record import (
    ContextualRecord,
    QualityCode,
    RecordLineage,
    RecordSource,
    RecordTimestamp,
    RecordValue,
)
from forge_hub.ingest.pipeline import IngestPipeline
from forge_hub.link.hub_ingest import HubIngestServicer
from forge_hub.link.hub_server import SessionRefusedError
from forge_hub.storage.record_store import MemoryRecordStore, Stored, StoreUnavailableError


def servicer_on_approved_specs(*args: Any, **kwargs: Any) -> HubIngestServicer:
    """The hub's servicer, deciding on approved copies of forge-mes's specs (D-18,
    FB-256): forge-mes's module spec awaits the owner's approval."""
    return HubIngestServicer(*args, admissions=hub_admissions("forge-mes"), **kwargs)


T0 = datetime(2026, 12, 4, 8, tzinfo=UTC)
_SENT = [T0 + timedelta(days=1)]


def record(
    tag: str, raw: Any, stamp: float = 0, *, quality: QualityCode = QualityCode.GOOD
) -> ContextualRecord:
    """A record as a module's session builds one: the controller's stamp, a value, a quality.
    Called again with the same words it is the same thing said, read again: a new record,
    with a new id and a time judged anew."""
    _SENT[0] += timedelta(microseconds=50)  # the link stamps each record as it leaves
    at = T0 + timedelta(seconds=stamp)
    return ContextualRecord(
        source=RecordSource(adapter_id="forge-mes", system="forge-mes", tag_path=tag),
        timestamp=RecordTimestamp(
            source_time=at + timedelta(microseconds=_SENT[0].microsecond),
            source_time_as_sent=at,
            source_clock="device:PLC1",
            spoke_time=_SENT[0],
        ),
        value=RecordValue(raw=raw, quality=quality, data_type="string"),
        lineage=RecordLineage(
            schema_ref="forge://schemas/forge-mes/v0.1.0",
            adapter_id="forge-mes",
            adapter_version="0.1.0",
        ),
    )


def said(tag: str, raw: Any, stamp: float = 0, *, quality: QualityCode = QualityCode.GOOD) -> dict:
    """That record as it crosses the link."""
    return pydantic_to_proto(record(tag, raw, stamp, quality=quality))


def a_hub(store: MemoryRecordStore, *, batch_size: int = 100) -> HubIngestServicer:
    """A hub that starts: a new servicer and pipeline over the records it already holds."""
    return servicer_on_approved_specs(IngestPipeline(fallback_sink=store), batch_size=batch_size)


async def session(hub: HubIngestServicer) -> str:
    manifest = AdapterManifest.model_validate(
        json.loads(module_manifest_path("forge-mes").read_text())
    )
    # the same module, from the same place: its new Register replaces its own session
    registered = await hub.register(
        pydantic_to_proto(manifest),
        agreement=mes_agreement(manifest.adapter_id),
        peer="x509:forge-mes",
    )
    assert registered["accepted"], registered
    sid = registered["session_id"]
    await hub.configure("forge-mes", sid, {"graphql_url": "http://mes/graphql"})
    assert (await hub.start("forge-mes", sid))["success"]
    return sid


async def stream(hub: HubIngestServicer, sid: str, records: list[dict]) -> str:
    await hub.begin_ingest(sid)
    for one in records:
        await hub.receive_record(sid, one)
    return await hub.end_of_stream(sid)


def held(store: MemoryRecordStore, tag: str) -> list[tuple[Any, str]]:
    ordered = sorted(
        (r for r in store.records if r.source.tag_path == tag),
        key=lambda r: (r.timestamp.ingestion_time, r.timestamp.spoke_time),
    )
    return [(r.value.raw, r.value.quality.value) for r in ordered]


async def test_a_planned_stop_and_start_of_the_hub_stores_no_standing_value_again() -> None:
    store = MemoryRecordStore()
    hub = a_hub(store)
    sid = await session(hub)
    first = [said("line/state", "Running"), said("line/count", 41)]
    assert await stream(hub, sid, first) == "accepted=2 rejected=0 persisted=2 failed=0"
    await hub.stop("forge-mes", sid)

    hub = a_hub(store)  # the hub starts again, and its module with it
    sid = await session(hub)
    again = [said("line/state", "Running"), said("line/count", 41)]
    assert await stream(hub, sid, again) == (
        "accepted=2 rejected=0 persisted=0 failed=0 already_held=2"
    )
    assert (len(store.records), store.describe()["read_again"]) == (2, 2)
    assert hub._sessions[sid].records_received == 2  # sent, and answered: nothing waits


async def test_a_module_that_starts_again_under_a_running_hub_is_a_new_session() -> None:
    store = MemoryRecordStore()
    hub = a_hub(store)
    sid = await session(hub)
    await stream(hub, sid, [said("line/state", "Running")])
    await hub.stop("forge-mes", sid)
    sid = await session(hub)  # the module registers again: a new session, nothing sent yet
    assert await stream(hub, sid, [said("line/state", "Running")]) == (
        "accepted=1 rejected=0 persisted=0 failed=0 already_held=1"
    )
    assert held(store, "line/state") == [("Running", "GOOD")]


async def test_what_the_machine_did_meanwhile_and_afterwards_is_stored() -> None:
    """Only the first record of a tag in a session is looked at. What changed while the hub
    was stopped is stored, and so is everything later in the session: a state that goes
    Running, Stopped, Running under one stamp is three things the machine did."""
    store = MemoryRecordStore()
    hub = a_hub(store)
    sid = await session(hub)
    await stream(hub, sid, [said("line/state", "Running"), said("line/count", 41)])
    await hub.stop("forge-mes", sid)

    hub = a_hub(store)
    sid = await session(hub)
    start = [said("line/state", "Running"), said("line/count", 42, 30)]  # the count went on
    assert await stream(hub, sid, start) == (
        "accepted=2 rejected=0 persisted=1 failed=0 already_held=1"
    )
    later = [said("line/state", "Stopped"), said("line/state", "Running")]
    assert await stream(hub, sid, later) == "accepted=2 rejected=0 persisted=2 failed=0"
    assert [raw for raw, _ in held(store, "line/state")] == ["Running", "Stopped", "Running"]
    assert held(store, "line/count") == [(41, "GOOD"), (42, "GOOD")]


class FailsOnce(MemoryRecordStore):
    """Cannot be reached for one write, the ``on``-th from now."""

    on: int | None = None

    async def write_batch(self, records: Any) -> Stored:
        if self.on is not None:
            self.on -= 1
            if self.on == 0:
                raise StoreUnavailableError("the database is down")
        return await super().write_batch(records)


async def test_a_batch_the_store_could_not_take_is_looked_at_again_when_it_comes() -> None:
    """The hub keeps running when its database cannot be reached: the batch is not taken, the
    module keeps it and sends it again. The same records are the same first records."""
    store = FailsOnce()
    hub = a_hub(store)
    sid = await session(hub)
    await stream(hub, sid, [said("line/state", "Running")])
    await hub.stop("forge-mes", sid)

    hub = a_hub(store)
    sid = await session(hub)
    batch = [said("line/state", "Running"), said("line/state", "Stopped", 60)]
    store.on = 1
    with pytest.raises(StoreUnavailableError):
        await stream(hub, sid, batch)
    assert await stream(hub, sid, batch) == (  # the module sends it again, whole
        "accepted=2 rejected=0 persisted=1 failed=0 already_held=1"
    )
    assert held(store, "line/state") == [("Running", "GOOD"), ("Stopped", "GOOD")]


async def test_a_stream_stored_in_part_and_sent_again_keeps_the_answers_it_was_given() -> None:
    """Found by the design's third round. The hub writes a stream in pieces. The first piece
    holds a standing value, answered held already, and a later value of the same tag, which
    is stored. The second piece cannot be written; the stream comes again whole. The standing
    value was held, and is held again, though the table's last word for its tag has moved on."""
    store = FailsOnce()
    hub = a_hub(store)
    sid = await session(hub)
    await stream(hub, sid, [said("line/a", 1), said("line/b", 1)])
    await hub.stop("forge-mes", sid)

    hub = a_hub(store, batch_size=2)
    sid = await session(hub)
    whole = [said("line/a", 1), said("line/a", 2, 3), said("line/b", 1), said("line/b", 2, 3)]
    store.on = 2
    with pytest.raises(StoreUnavailableError):
        await stream(hub, sid, whole)
    assert await stream(hub, sid, whole) == (
        "accepted=4 rejected=0 persisted=1 failed=0 already_held=3"
    )
    assert held(store, "line/a") == [(1, "GOOD"), (2, "GOOD")]
    assert held(store, "line/b") == [(1, "GOOD"), (2, "GOOD")]


async def test_a_sessions_batches_are_taken_one_at_a_time_in_the_order_they_arrived() -> None:
    """A stream that ends has what the hub buffered of it taken while a batch of it may still
    be being written. What a tag said first in a session rests on the order of its records, so
    the second batch waits for the first. (Before FB-459 the second batch here was the goodbye's
    own; a goodbye now stores nothing, and the stream's end takes the same turn.)"""

    class Slow(MemoryRecordStore):
        def __init__(self) -> None:
            super().__init__()
            self.go = asyncio.Event()
            self.seen: list[str] = []

        async def write_batch(self, records: Any) -> Stored:
            values = [r.value.raw for r in records]
            self.seen.append(f"begins {values}")
            if not self.go.is_set():
                await self.go.wait()
            stored = await super().write_batch(records)
            self.seen.append(f"ends {values}")
            return stored

    store = Slow()
    hub = a_hub(store, batch_size=1)
    sid = await session(hub)
    await hub.begin_ingest(sid)
    first = asyncio.create_task(hub.receive_record(sid, said("line/state", "Running")))
    await asyncio.sleep(0)  # the first batch is being written
    state = hub.session_state(sid)
    state.buffer.append(record("line/state", "Stopped", 5))
    second = asyncio.create_task(hub.end_of_stream(sid))  # the stream ends meanwhile
    await asyncio.sleep(0.01)
    assert store.seen == ["begins ['Running']"], "the second batch did not wait for the first"
    store.go.set()
    await asyncio.gather(first, second)
    assert store.seen == [
        "begins ['Running']",
        "ends ['Running']",
        "begins ['Stopped']",
        "ends ['Stopped']",
    ]


async def test_records_with_no_session_are_not_compared() -> None:
    """A pull, a subscription and what the hub derives itself have no session: nothing is
    looked at, and they are written as before."""
    store = MemoryRecordStore()
    pipeline = IngestPipeline(fallback_sink=store)
    for _ in range(2):
        outcome = await pipeline.ingest([record("line/state", "Running")], adapter_id="forge-mes")
        assert (outcome.persisted, outcome.already_held) == (1, 0)
    assert await pipeline.persist([record("line/state", "Running")]) == 1
    assert (len(store.records), store.describe()["read_again"]) == (3, 0)


async def test_a_value_read_again_is_stored_once_across_a_goodbye_and_a_return() -> None:
    """Found by the review of FB-459. A tag's value is stored, and the module says goodbye. It
    starts again and reports the tag as it stands (read again), then the machine changes it;
    its goodbye reaches the hub while that stream is still open. The goodbye stores nothing
    and the stream is refused, so the module sends it again under its next session, where it
    is judged once: the value read again is held already, the change is stored. A later stop
    and start reads the changed value again, and it is held already too. The store holds
    [1.0, 2.0]. When the goodbye stored the buffer itself it judged the value read again in the
    session that ended, and the store came to hold [1.0, 1.0, 2.0, 2.0]."""
    store = MemoryRecordStore()
    hub = a_hub(store)
    sid = await session(hub)
    assert await stream(hub, sid, [said("line/x", 1.0)]) == (
        "accepted=1 rejected=0 persisted=1 failed=0"
    )
    await hub.stop("forge-mes", sid)

    sid = await session(hub)
    as_it_stands, changed = said("line/x", 1.0), said("line/x", 2.0, 60)
    await hub.begin_ingest(sid)
    for one in (as_it_stands, changed):
        await hub.receive_record(sid, one)
    await hub.stop("forge-mes", sid)  # the goodbye, while the stream is open
    with pytest.raises(SessionRefusedError):
        await hub.end_of_stream(sid)  # not answered: the module keeps what it sent

    sid = await session(hub)  # it comes back and sends again what was not answered
    assert await stream(hub, sid, [as_it_stands, changed]) == (
        "accepted=2 rejected=0 persisted=1 failed=0 already_held=1"
    )
    await hub.stop("forge-mes", sid)
    sid = await session(hub)  # a later planned stop and start: the tag as it stands
    assert await stream(hub, sid, [said("line/x", 2.0, 60)]) == (
        "accepted=1 rejected=0 persisted=0 failed=0 already_held=1"
    )
    assert [raw for raw, _ in held(store, "line/x")] == [1.0, 2.0]
