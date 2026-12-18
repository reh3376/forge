"""Laws H-1 and H-2 of FB-428, exhaustively over their bound, on the real doors (the design
record's §7; ``.claude/skills/verify-coded-values``).

**H-1 (never).** A value outside the agreed release becomes a stored value or admits a module.
Every held field, by every value its release defines, one it does not, and none, at every door
that takes it: a record's quality and its time doubt at the gRPC Ingest door, the in-process
door, the three pulls (collect, backfill, a subscription), the write readback and the curation
route; a manifest's tier at Register. Against each release a hub holds alone in the tree (1.0.0,
1.1.0) and a scratch release derived from the newest whose ``time-doubts`` lacks ``moved``, so
the list check itself is exercised and not only the compiled twin.

**H-4, read at the same runs.** Where the agreed release carries ``value-not-in-release`` a
refused value is named by it (the trailer, the 409, the subscription's ``last_error``, the hub's
admission record); where it does not, nothing names it.

**H-2 (always).** What the module's check passes, the hub's check passes, and what it refuses,
the hub refuses: every record the module can build (each quality, each time doubt the image knows,
and none), through the module's check and the hub's reader on both forms, against each release.

The oracle shares no code with the check: a quality is defined when the writer puts it on the wire
for a member of the model's enum; a time doubt when the release's frozen list, read here as JSON,
has it; none is always defined (the model says when one is required).

**Able to fail** (``test_a_broken_check_is_caught``): copies of the real reader made in a scratch
folder (never in the tree), each with one line broken, put in place of the real one for a run.
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib
import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import grpc
import pytest
from httpx import ASGITransport, AsyncClient
from tests.admission_specs import LINK_SERVER, presenting_for, running, specs_stating
from tests.contract_releases import (
    LACKED_DOUBT,
    first_release_only,
    releases_holding,
    releases_with_scratch,
)
from tests.samples import sample_record

from forge_core.clock import TimeDoubt, TimeQuality, utc_now
from forge_core.link import reader
from forge_core.link.codes import NotInRelease
from forge_core.link.grpc_channel import GrpcChannel
from forge_core.link.proto_bridge import (
    contextual_record_to_proto,
    manifest_to_proto,
    record_value_to_proto,
)
from forge_core.link.serialization import pydantic_to_proto, spoke_time_to_headers
from forge_core.link.spoke_callback import CALLBACK_PARAM
from forge_core.link.spoke_client import InMemoryChannel, SpokeClient
from forge_core.models.adapter import (
    AdapterCapabilities,
    AdapterManifest,
    AdapterTier,
    DataContract,
    SpokeTime,
    TimeGovernance,
)
from forge_core.models.contextual_record import QualityCode, RecordValue
from forge_core.proto_gen.forge.v1 import adapter_service_pb2 as service_msg
from forge_core.proto_gen.forge.v1 import adapter_service_pb2_grpc as service_grpc
from forge_hub.api.main import create_app
from forge_hub.storage.adapter_registry import InMemoryAdapterRegistryStore
from forge_hub.storage.config import StorageConfig
from forge_hub.storage.record_store import MemoryRecordStore

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable

    from fastapi import FastAPI

    from forge_core.releases import Release, ReleaseSource

MES = "forge-mes"
CAUSE = "value-not-in-release"
SCHEMA = "forge://schemas/forge-mes/v0.1.0"
QUALITY = "forge.v1.RecordValue.quality"
DOUBT = "forge.v1.TimeQuality.doubt"
TIER = "forge.v1.AdapterManifest.tier"
DOORS = ("grpc-ingest", "in-process", "collect", "backfill", "subscription", "readback", "curate")

#: The hubs of the bound: each holds the releases named, and its module offers the same; the
#: release they agree is the last.
HUBS: dict[str, Callable[[], ReleaseSource]] = {
    "1.0.0": first_release_only,
    "1.1.0": lambda: releases_holding("1.0.0", "1.1.0"),
    "1.2.0": releases_with_scratch,
}


# --------------------------------------------------------------------------------------------
# The oracle
# --------------------------------------------------------------------------------------------


def _quality_numbers() -> dict[int, str]:
    return {
        record_value_to_proto(RecordValue(raw=None, quality=member)).quality: member.value
        for member in QualityCode
    }


def _tier_numbers() -> dict[int, str]:
    manifest = _manifest()
    return {
        manifest_to_proto(manifest.model_copy(update={"tier": member})).tier: member.value
        for member in AdapterTier
    }


def _doubts_of(release: Release, source: ReleaseSource) -> set[str]:
    """The time doubts the release's frozen list holds, read as JSON from its folder."""
    path = source.folder / release.name / "lists" / "time-doubts.list.json"
    return {entry["id"] for entry in json.loads(path.read_text("utf-8"))["entries"]}


@dataclass(frozen=True)
class Case:
    field: str
    value: Any  # a number for a code; text or None for a doubt

    @property
    def name(self) -> str:
        return f"{self.field.rsplit('.', 1)[-1]}={self.value!r}"


def cases(doubts: set[str]) -> list[Case]:
    """Every value of the bound: each the release defines, ones it does not, and none."""
    numbers = sorted(_quality_numbers())
    found = [Case(QUALITY, n) for n in (*numbers, 0, max(numbers) + 1, 99)]
    known = sorted({member.value for member in TimeDoubt} | doubts)
    found += [Case(DOUBT, value) for value in (None, *known, "drifted")]
    return found


def _buildable(case: Case) -> bool:
    """A value the image's own record model can hold."""
    if case.field == QUALITY:
        return case.value in _quality_numbers()
    return case.value is None or case.value in {member.value for member in TimeDoubt}


def defined(case: Case, doubts: set[str]) -> bool:
    if case.field == QUALITY:
        return case.value in _quality_numbers()
    return case.value is None or case.value in doubts


# --------------------------------------------------------------------------------------------
# The hub, the module, and the doors
# --------------------------------------------------------------------------------------------


def _manifest() -> AdapterManifest:
    return AdapterManifest(
        adapter_id=MES,
        name="Test forge-mes",
        version="0.1.0",
        tier="MES_MOM",
        protocol="grpc",
        capabilities=AdapterCapabilities(read=True, write=True),
        data_contract=DataContract(schema_ref=SCHEMA),
        time_governance=TimeGovernance(
            time_source="hub-ntp",
            sync_protocol="ntp",
            source_timestamp_origin="server",
            tolerance_class="it-lan",
        ),
    )


def _model(n: int, doubt: str | None) -> Any:
    record = sample_record().model_copy(deep=True)
    record.record_id = record.record_id.__class__(int=record.record_id.int + 10_000 + n)
    record.source.adapter_id = record.lineage.adapter_id = MES
    record.source.system = MES
    record.source.tag_path = f"case/{n}"
    record.lineage.schema_ref = SCHEMA
    if doubt is not None and doubt in {member.value for member in TimeDoubt}:
        mark = TimeQuality(synchronized=False, doubt=TimeDoubt(doubt))
        record.timestamp = record.timestamp.model_copy(update={"time_quality": mark})
    return record


def _message(n: int, case: Case) -> Any:
    doubt = case.value if case.field == DOUBT else None
    message = contextual_record_to_proto(_model(n, doubt if doubt is not None else None))
    if case.field == QUALITY:
        message.value.quality = case.value
    elif case.value is not None:
        message.timestamp.time_quality.synchronized = False
        message.timestamp.time_quality.doubt = case.value
    return message


def _form(n: int, case: Case) -> dict[str, Any]:
    doubt = case.value if case.field == DOUBT else None
    form = pydantic_to_proto(_model(n, doubt if doubt in {m.value for m in TimeDoubt} else None))
    if case.field == QUALITY:
        form["value"]["quality"] = case.value
    elif case.value is not None:
        form["timestamp"]["time_quality"] = {"synchronized": False, "doubt": case.value}
    return form


def _json(n: int, case: Case) -> dict[str, Any]:
    """The record as the curation route takes it: JSON, the quality as the model's word, or the
    number where no member has it."""
    form = _model(n, None).model_dump(mode="json")
    if case.field == QUALITY:
        form["value"]["quality"] = _quality_numbers().get(case.value, case.value)
    elif case.value is not None:
        form["timestamp"]["time_quality"] = {"synchronized": False, "doubt": case.value}
    return form


class StandIn(service_grpc.AdapterServiceServicer):
    """A stand-in module: each pull hands over ``records``, a write answers with ``readback``."""

    def __init__(self) -> None:
        self.records: list[Any] = []
        self.readback: Any = None

    async def Collect(self, request, context):  # noqa: N802
        for record in self.records:
            yield record

    async def Backfill(self, request, context):  # noqa: N802
        for record in self.records:
            yield record

    async def Subscribe(self, request, context):  # noqa: N802
        await context.send_initial_metadata((("subscription-id", "s"),))
        for record in self.records:
            yield record
        await asyncio.sleep(30)

    async def Unsubscribe(self, request, context):  # noqa: N802
        return service_msg.UnsubscribeResponse(success=True, message="ended")

    async def Write(self, request, context):  # noqa: N802
        answer = service_msg.WriteResponse(success=True, message="written")
        answer.readback.CopyFrom(self.readback)
        return answer


@dataclass
class Hub:
    app: FastAPI
    store: MemoryRecordStore
    client: AsyncClient
    module: StandIn
    session: str
    product: str
    release: Release
    doubts: set[str]


@contextlib.asynccontextmanager
async def hub_on(name: str, tmp_path: Path) -> AsyncIterator[Hub]:
    source = HUBS[name]()
    module = StandIn()
    server = grpc.aio.server()
    service_grpc.add_AdapterServiceServicer_to_server(module, server)
    port = server.add_insecure_port("localhost:0")
    await server.start()
    store = MemoryRecordStore()
    with patch.dict(os.environ, LINK_SERVER):
        app = create_app(
            storage_config=StorageConfig(),
            adapter_registry_store=InMemoryAdapterRegistryStore(),
            spec_source=specs_stating(tmp_path, _manifest()),
            release_source=source,
            record_store=store,
        )
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    try:
        async with running(app), AsyncClient(transport=transport, base_url="http://hub") as c:
            channel = GrpcChannel(f"localhost:{app.state.grpc_server.port}")
            await channel.connect()
            spoke = SpokeClient(
                channel=channel,
                presenting=presenting_for(
                    MES, app.state.adapter_registry.admissions.specs, releases=source
                ),
            )
            session = await spoke.register(_manifest())
            await spoke.configure({CALLBACK_PARAM: f"localhost:{port}"})
            await spoke.start()
            release = app.state.adapter_registry.admission(MES).release
            assert release is not None and release.name == name
            made = await c.post(
                "/curation/products",
                json={"name": "p", "description": "d", "owner": "o", "schema_ref": SCHEMA},
            )
            try:
                yield Hub(
                    app,
                    store,
                    c,
                    module,
                    session,
                    made.json()["product_id"],
                    release,
                    _doubts_of(release, source),
                )
            finally:
                await channel.close()
    finally:
        await server.stop(grace=0.1)


def _headers(session: str) -> list[tuple[str, str]]:
    now = utc_now()
    reading = SpokeTime(
        transmit_time=now, offset_seconds=0.001, round_trip_seconds=0.001, measured_at=now
    )
    return [
        ("x-forge-adapter-id", MES),
        ("x-forge-session-id", session),
        *spoke_time_to_headers(reading),
    ]


@dataclass
class Outcome:
    taken: bool  # stored, or for the readback taken
    named: bool  # the refusal named value-not-in-release
    said: str


async def through(hub: Hub, door: str, n: int, case: Case) -> Outcome:
    """One case at one door: whether the value was taken, and whether its refusal named the
    cause."""
    tag = f"case/{n}"
    before = len(hub.store.records)
    if door == "grpc-ingest":

        async def stream() -> AsyncIterator[Any]:
            yield _message(n, case)

        port = hub.app.state.grpc_server.port
        said, named = "taken", False
        async with grpc.aio.insecure_channel(f"localhost:{port}") as raw:
            try:
                await service_grpc.AdapterServiceStub(raw).Ingest(
                    stream(), metadata=_headers(hub.session), timeout=10
                )
            except grpc.aio.AioRpcError as ended:
                trailer = dict(ended.trailing_metadata() or ())
                named = trailer.get("x-forge-refusal-cause") == CAUSE
                said = f"{ended.code().name}: {ended.details()}"
        return Outcome(_stored(hub, tag, before), named, said)
    if door == "in-process":

        async def forms() -> AsyncIterator[dict[str, Any]]:
            yield _form(n, case)

        servicer = hub.app.state.grpc_server._servicer
        try:
            await InMemoryChannel(servicer).send_stream(
                "Collect", forms(), metadata=_headers(hub.session)
            )
            said, named = "taken", False
        except Exception as refused:
            said, named = str(refused), getattr(refused, "cause", None) == CAUSE
        return Outcome(_stored(hub, tag, before), named, said)
    if door in ("collect", "backfill", "subscription"):
        hub.module.records = [_message(n, case)]
        return await _pull(hub, door, tag, before)
    if door == "readback":
        hub.module.readback = _message(n, case)
        answer = await hub.client.post(
            f"/v1/adapters/{MES}/write", json={"tag_path": tag, "value": 1, "confirm": True}
        )
        body = answer.json()
        assert answer.status_code == 200 and body["success"] is True, body  # H-5
        return Outcome(body["readback"] is not None, CAUSE in body["message"], body["message"])
    assert door == "curate"
    answer = await hub.client.post(
        "/curation/curate", json={"product_id": hub.product, "records": [_json(n, case)]}
    )
    detail = answer.json().get("detail")
    named = isinstance(detail, dict) and detail.get("cause") == CAUSE
    return Outcome(answer.status_code == 200, named, str(detail))


async def _pull(hub: Hub, door: str, tag: str, before: int) -> Outcome:
    if door == "subscription":
        opened = await hub.client.post(f"/v1/adapters/{MES}/subscriptions", json={"tags": []})
        assert opened.status_code == 200, opened.text
        sid = opened.json()["subscription_id"]
        shown: dict[str, Any] = {}
        for _ in range(200):
            shown = next(
                s
                for s in (await hub.client.get("/v1/subscriptions")).json()["subscriptions"]
                if s["subscription_id"] == sid
            )
            if shown["last_error"] or shown["buffered"] or shown["persisted"]:
                break
            await asyncio.sleep(0.01)
        # the stop flushes what the subscription buffered
        await hub.client.delete(f"/v1/adapters/{MES}/subscriptions/{sid}")
        error = shown.get("last_error") or ""
        return Outcome(_stored(hub, tag, before), error.startswith(CAUSE), error)
    body = (
        {"start_time": "2026-01-01T00:00:00Z", "end_time": "2026-12-31T00:00:00Z"}
        if door == "backfill"
        else {}
    )
    answer = await hub.client.post(f"/v1/adapters/{MES}/{door}", json=body)
    detail = answer.json().get("detail") if answer.status_code >= 400 else None
    named = answer.status_code == 409 and isinstance(detail, dict) and detail["cause"] == CAUSE
    return Outcome(_stored(hub, tag, before), named, str(detail))


def _stored(hub: Hub, tag: str, before: int) -> bool:
    return any(record.source.tag_path == tag for record in hub.store.records[before:])


async def judge_hub(name: str, tmp_path: Path) -> tuple[list[str], int]:
    """Every case at every door of one hub: what broke H-1 and H-4, and how many runs."""
    wrong: list[str] = []
    runs = 0
    async with hub_on(name, tmp_path) as hub:
        tells = CAUSE in (hub.release.carried("forge.v1.RegisterResponse.cause") or ())
        n = 0
        for case in cases(hub.doubts):
            want = defined(case, hub.doubts)
            for door in DOORS:
                n += 1
                runs += 1
                got = await through(hub, door, n, case)
                where = f"release {name}, {door}, {case.name}"
                if got.taken != want:
                    wrong.append(f"{where}: taken {got.taken}, defined {want} ({got.said})")
                # the curation route takes JSON built by the record model: a value the image's
                # model cannot hold (no member's number, a doubt no release has) is its 422
                expressible = door != "curate" or want or _buildable(case)
                # H-4: a refusal names the cause exactly where the release carries it; the
                # readback is never refused, and the curation route names it only for a value
                # its model can hold
                if not want and door != "readback" and expressible and got.named != tells:
                    wrong.append(f"{where}: named the cause {got.named}, told {tells}")
                if (want or not tells) and got.named:
                    wrong.append(f"{where}: named the cause where it may not ({got.said})")
    return wrong, runs


@pytest.mark.parametrize("name", list(HUBS))
async def test_h1_no_value_outside_the_agreed_release_is_taken_at_any_door(
    name: str, tmp_path: Path
) -> None:
    wrong, runs = await judge_hub(name, tmp_path)
    assert wrong == [], "\n".join(wrong[:12])
    # 7 qualities (4 members, unset, one past the last, 99) and 12 doubts (none, the image's 10,
    # one no release has) at 7 doors
    assert runs == len(DOORS) * (7 + 12) == 133


# --------------------------------------------------------------------------------------------
# H-1 at Register: a tier outside the release admits no module
# --------------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", list(HUBS))
async def test_h1_no_tier_outside_the_release_admits_a_module(name: str, tmp_path: Path) -> None:
    source = HUBS[name]()
    numbers = sorted(_tier_numbers())
    mes_tier = manifest_to_proto(_manifest()).tier
    with patch.dict(os.environ, LINK_SERVER):
        app = create_app(
            storage_config=StorageConfig(),
            adapter_registry_store=InMemoryAdapterRegistryStore(),
            spec_source=specs_stating(tmp_path, _manifest()),
            release_source=source,
        )
    wrong = []
    async with running(app):
        admissions = app.state.adapter_registry.admissions
        wire = presenting_for(MES, admissions.specs, releases=source).wire()
        for tier in (*numbers, 0, max(numbers) + 1, 99):
            request = service_msg.RegisterRequest(
                manifest=manifest_to_proto(_manifest()),
                releases=[service_msg.ContractRelease(**r) for r in wire["releases"]],
                kind=wire["kind"],
                instance_id=f"i-{tier}",
                facts_spec_hash=wire["facts_spec_hash"],
                module_spec_hash=wire["module_spec_hash"],
            )
            request.manifest.tier = tier
            port = app.state.grpc_server.port
            async with grpc.aio.insecure_channel(f"localhost:{port}") as raw:
                answer = await service_grpc.AdapterServiceStub(raw).Register(request, timeout=10)
            # the spec states MES_MOM: only that member admits; an undefined one never does
            if answer.accepted != (tier == mes_tier):
                wrong.append(f"release {name}, tier {tier}: accepted {answer.accepted}")
            if tier not in _tier_numbers() and answer.cause != "manifest-unreadable":
                wrong.append(f"release {name}, tier {tier}: refused {answer.cause!r}")
            if answer.accepted:
                stop = service_msg.StopRequest(adapter_id=MES, session_id=answer.session_id)
                async with grpc.aio.insecure_channel(f"localhost:{port}") as raw:
                    await service_grpc.AdapterServiceStub(raw).Stop(stop, timeout=10)
    assert wrong == [], "\n".join(wrong)


# --------------------------------------------------------------------------------------------
# H-2: the module's check and the hub's are one
# --------------------------------------------------------------------------------------------


def _releases_of_the_bound() -> list[Release]:
    held = releases_with_scratch().hold().held
    assert [release.name for release in held] == ["1.0.0", "1.1.0", "1.2.0"]
    return list(held)


def h2_disagreements(module_check: Callable[[Any, Release], Any]) -> tuple[list[str], int]:
    wrong, count = [], 0
    qualities = list(QualityCode)
    for release in _releases_of_the_bound():
        for doubt in (None, *(member.value for member in TimeDoubt)):
            for quality in qualities:
                count += 1
                record = _model(count, doubt)
                record.value.quality = quality
                try:
                    module_check(record, release)
                    module = True
                except NotInRelease:
                    module = False
                hub = []
                for raw in (contextual_record_to_proto(record), pydantic_to_proto(record)):
                    try:
                        reader.read_record(raw, release=release)
                        hub.append(True)
                    except NotInRelease:
                        hub.append(False)
                if hub != [module, module]:
                    wrong.append(
                        f"release {release.name}, doubt {doubt!r}, quality {quality.value}: the "
                        f"module's check {module}, the hub's {hub}"
                    )
    return wrong, count


def test_h2_what_the_module_passes_the_hub_passes_and_what_it_refuses_the_hub_refuses() -> None:
    from forge_core.link import spoke_client

    wrong, count = h2_disagreements(spoke_client.held_to_release)
    assert wrong == [], "\n".join(wrong[:12])
    assert count == 3 * (1 + len(TimeDoubt)) * len(QualityCode) == 132
    # and the module's own check refuses exactly the scratch release's lacked doubt
    refused = []
    for release in _releases_of_the_bound():
        for doubt in (member.value for member in TimeDoubt):
            with contextlib.suppress(NotInRelease):
                spoke_client.held_to_release(_model(0, doubt), release)
                continue
            refused.append((release.name, doubt))
    assert refused == [("1.2.0", LACKED_DOUBT)]


# --------------------------------------------------------------------------------------------
# Able to fail
# --------------------------------------------------------------------------------------------

LINK = Path(reader.__file__).parent

BROKEN = (
    (
        "the check passes every value (H-1)",
        "    raise NotInRelease(name, shown(value), why)\n",
        "    return\n",
    ),
    (
        "the raw values are not held before the model is built (H-4: a validation error)",
        "    is_message = isinstance(form, Message)\n    for path in _paths(root):\n",
        "    is_message = isinstance(form, Message)\n    for path in ():\n",
    ),
    (
        "the doubts compiled into the image held in place of the release's list (H-1)",
        "    allowed = _allowed(name, release)\n",
        "    from forge_core.clock import TimeDoubt\n\n"
        "    allowed = tuple(member.value for member in TimeDoubt)\n",
    ),
)


def _broken_reader(scratch: Path, package: str, now: str, before: str) -> Any:
    folder = scratch / package
    folder.mkdir()
    (folder / "__init__.py").write_text("", encoding="utf-8")
    text = (LINK / "reader.py").read_text(encoding="utf-8")
    assert text.count(now) == 1, f"reader.py no longer holds {now!r}: update BROKEN"
    (folder / "reader.py").write_text(text.replace(now, before), encoding="utf-8")
    return importlib.import_module(f"{package}.reader")


def _put_in_place(monkeypatch: pytest.MonkeyPatch, broken: Any) -> None:
    """The broken copy's functions in place of the real reader's, so every door that reads
    through the real reader reads through them."""
    for name in ("_hold", "_held_as_it_came", "held_to"):
        monkeypatch.setattr(reader, name, getattr(broken, name))


async def test_a_broken_check_is_caught(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sys.path.insert(0, str(tmp_path))
    try:
        for n, (what, now, before) in enumerate(BROKEN):
            broken = _broken_reader(tmp_path, f"fb428_part2_broken_{n}", now, before)
            with monkeypatch.context() as patched:
                _put_in_place(patched, broken)
                wrong, _ = await judge_hub("1.2.0", tmp_path / f"specs-{n}")
            assert wrong, f"the check did not catch: {what}"
        # H-2: the module's check alone broken (it passes every value) is caught
        broken = _broken_reader(tmp_path, "fb428_part2_broken_h2", *BROKEN[0][1:])
        wrong, _ = h2_disagreements(broken.held_to)
        assert wrong, "the check did not catch a module whose check passes every value"
    finally:
        sys.path.remove(str(tmp_path))
