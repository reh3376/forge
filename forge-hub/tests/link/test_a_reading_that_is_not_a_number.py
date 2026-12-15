"""An offset that is not a number never opens the hub's gate on a module's clock (FB-517).

On the real hub app with its own link server, by Health requests sent over a real gRPC channel
as a module of any language could send them: the proto's ``offset_seconds`` is a double, and a
value that is not a number survives the wire. Until FB-517 the hub counted such a probe as good
(the comparison with the class's tolerance is false for it), so three of them cleared a refusal,
and since FB-460 the clearing was also kept. The rule and every door: ``forge-core/tests/core/
test_time_report_is_read_once.py``.
"""

from __future__ import annotations

import math
import os
import sys
from datetime import timedelta
from typing import Any
from unittest.mock import patch

import grpc
import pytest
from httpx import ASGITransport, AsyncClient
from tests.admission_specs import LINK_SERVER, presenting_for, running, specs_of
from tests.contract_releases import releases_for_tests
from tests.samples import module_manifest

from forge_core.clock import CLOCK_OUT_OF_TOLERANCE, CLOCK_UNREADABLE, utc_now
from forge_core.link.grpc_channel import GrpcChannel
from forge_core.link.spoke_client import SpokeClient
from forge_core.proto_gen.forge.v1 import adapter_service_pb2 as service_msg
from forge_core.proto_gen.forge.v1 import adapter_service_pb2_grpc as service_grpc
from forge_hub.api.main import create_app
from forge_hub.storage.adapter_registry import InMemoryAdapterRegistryStore
from forge_hub.storage.config import StorageConfig
from forge_hub.storage.record_store import MemoryRecordStore

MODULE = "forge-mes"


def hub() -> Any:
    with patch.dict(os.environ, LINK_SERVER):
        app = create_app(
            storage_config=StorageConfig(),
            adapter_registry_store=InMemoryAdapterRegistryStore(),
            spec_source=specs_of(MODULE),
            release_source=releases_for_tests(),
            record_store=MemoryRecordStore(),
        )
    # every request is a probe here: the test spaces nothing, and gives each its own T4
    app.state.ingest_pipeline.gates.min_probe_interval_seconds = 0.0
    return app


class Sender:
    """A module that registered properly, and then sends Health as its bytes go on the wire."""

    def __init__(self) -> None:
        self.tick = 0

    async def to(self, app: Any) -> None:
        port = app.state.grpc_server.port
        self.link = GrpcChannel(f"localhost:{port}")
        await self.link.connect()
        admissions = app.state.adapter_registry.admissions
        presenting = presenting_for(MODULE, admissions.specs, releases=admissions.releases)
        client = SpokeClient(channel=self.link, presenting=presenting)
        await client.register(module_manifest(MODULE))
        self.session = client.session_id
        self.raw = grpc.aio.insecure_channel(f"localhost:{port}")
        self.stub = service_grpc.AdapterServiceStub(self.raw)

    async def health(self, offset: float) -> None:
        """One Health reporting ``offset`` (hub clock minus the module's), each a measurement
        of its own."""
        self.tick += 1
        now = utc_now()
        request = service_msg.HealthRequest(adapter_id=MODULE, session_id=self.session)
        request.spoke_time.transmit_time.FromDatetime(now)
        request.spoke_time.offset_seconds = offset
        request.spoke_time.round_trip_seconds = 0.001
        request.spoke_time.measured_at.FromDatetime(now - timedelta(milliseconds=self.tick))
        await self.stub.Health(request, timeout=5)

    async def close(self) -> None:
        await self.raw.close()
        await self.link.close()


async def _health(app: Any) -> dict[str, Any]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        answer = await http.get(f"/v1/adapters/{MODULE}/health")
    assert answer.status_code == 200, answer.text
    return answer.json()


LARGEST = sys.float_info.max  # finite, and no difference between two times


@pytest.mark.parametrize("not_a_number", [math.nan, math.inf, -math.inf, LARGEST])
async def test_it_does_not_clear_a_refusal(not_a_number: float) -> None:
    """The fault as found: a module refused for its clock sends three such offsets. The largest
    float is finite, and before FB-517 two of them made the offset series' mean and estimate
    overflow, so a module's clock estimate went blank on its health (the gate-2 review)."""
    app, module = hub(), Sender()
    gates = app.state.ingest_pipeline.gates
    async with running(app):
        await module.to(app)
        for _ in range(3):
            await module.health(0.25)  # a quarter of a second off, in a class that allows 10 ms
        assert gates.state(MODULE) == CLOCK_OUT_OF_TOLERANCE
        for sign in (1.0, -1.0, 1.0):  # the signs that overflowed the series' estimate
            await module.health(sign * not_a_number)
        # before FB-517: OK, "back inside tolerance class it-lan (+nan s) after 3 good probes"
        assert gates.refusal(MODULE) is not None
        assert gates.state(MODULE) == CLOCK_UNREADABLE  # three requests with no reading
        shown = await _health(app)
        assert shown["state"] == "DEGRADED" and shown["clock_state"] == CLOCK_UNREADABLE
        why = "is larger than any difference" if not_a_number == LARGEST else "is not a finite"
        assert f"offset_seconds {why}" in shown["error_message"]
        # nothing of it reached the two-way series an operator reads the module's clock from:
        # every number the series shows is finite, and its estimate is there
        series = shown["clock"]["spoke"]
        numbers = [value for value in series.values() if isinstance(value, float)]
        assert numbers and all(math.isfinite(value) for value in numbers), series
        assert series["estimate_seconds"] is not None, series
        for _ in range(3):
            await module.health(0.002)  # three real readings bring it back
        assert gates.refusal(MODULE) is None
        await module.close()


async def test_it_refuses_a_trusted_module_after_three() -> None:
    app, module = hub(), Sender()
    gates = app.state.ingest_pipeline.gates
    async with running(app):
        await module.to(app)
        await module.health(0.002)
        assert gates.refusal(MODULE) is None
        for sent in range(1, 4):
            await module.health(math.nan)
            assert (gates.refusal(MODULE) is not None) == (sent == 3)
        assert gates.state(MODULE) == CLOCK_UNREADABLE
        assert "offset_seconds is not a finite number" in str(gates.refusal(MODULE))
        await module.close()
