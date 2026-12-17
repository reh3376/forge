"""A Health answer whose state the module cannot read still completes the time exchange (FB-428
part 1; the design record's §3.4).

Every Health a module sends is also a time exchange: it sends T1, the hub answers with T2 and T3,
and the module measures its clock against the hub's (FB-092). The module's next requests carry
that measurement, and the hub refuses a module after three requests without one (FB-093).
Nothing on the module reads the answer's state. So an answer whose state is not a defined code
(unset, or a number no member names) is not refused whole, which would drop its hub time with it
and get the module refused for its clock: the call returns the answer's hub time and says the
state was not read, with its cause, and does not raise.

Here a stand-in hub answers over a real gRPC channel on port 0; nothing else runs.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import grpc.aio
import pytest
from tests.admission_specs import mes_presenting
from tests.samples import module_manifest

from forge_core.link.grpc_channel import GrpcChannel
from forge_core.link.spoke_client import SpokeClient
from forge_core.proto_gen.forge.v1 import adapter_pb2 as adapter_msg
from forge_core.proto_gen.forge.v1 import adapter_service_pb2 as service_msg
from forge_core.proto_gen.forge.v1 import adapter_service_pb2_grpc as service_grpc
from forge_core.proto_gen.forge.v1 import enums_pb2 as enums

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

#: The hub's clock runs this far ahead of the module's in the stand-in.
AHEAD = timedelta(seconds=2)


class StandInHub(service_grpc.AdapterServiceServicer):
    """Answers Register, and Health with the state the test sets and its own time."""

    def __init__(self) -> None:
        self.state = enums.ADAPTER_STATE_HEALTHY

    async def Register(self, request, context):  # noqa: N802
        return service_msg.RegisterResponse(accepted=True, session_id="session-1")

    async def Health(self, request, context):  # noqa: N802
        received = datetime.now(UTC) + AHEAD
        answer = adapter_msg.AdapterHealth(adapter_id=request.adapter_id, state=self.state)
        answer.hub_time.receive_time.FromDatetime(received)
        answer.hub_time.transmit_time.FromDatetime(received + timedelta(milliseconds=1))
        return answer


@pytest.fixture()
async def hub() -> AsyncIterator[tuple[StandInHub, int]]:
    stand_in = StandInHub()
    server = grpc.aio.server()
    service_grpc.add_AdapterServiceServicer_to_server(stand_in, server)
    port = server.add_insecure_port("localhost:0")
    await server.start()
    yield stand_in, port
    await server.stop(grace=0.5)


async def _client(port: int) -> SpokeClient:
    channel = GrpcChannel(f"localhost:{port}")
    await channel.connect()
    client = SpokeClient(channel=channel, presenting=mes_presenting())
    await client.register(module_manifest("forge-mes"))
    return client


@pytest.mark.parametrize(
    "state",
    [enums.ADAPTER_STATE_UNSPECIFIED, 7, 99, -1],
    ids=["unset", "one past the last member", "99", "negative"],
)
async def test_a_state_not_defined_is_not_read_and_the_exchange_completes(
    hub: tuple[StandInHub, int], state: int
) -> None:
    stand_in, port = hub
    client = await _client(port)
    try:
        stand_in.state = state
        before = client.exchanges
        answer: dict[str, Any] = await client.health()  # does not raise
        assert "state" not in answer  # nothing is read into the unset or unknown code
        assert answer["state_not_read"].startswith(
            f"forge.v1.AdapterHealth.state is not a defined code: {state}"
        )
        assert "hub_time" in answer
        assert client.exchanges == before + 1  # the time exchange completed
        assert client.last_exchange is not None
        assert client.hub_offset_seconds == pytest.approx(AHEAD.total_seconds(), abs=0.5)
    finally:
        await client.close()


async def test_a_defined_state_is_read_as_before(hub: tuple[StandInHub, int]) -> None:
    stand_in, port = hub
    client = await _client(port)
    try:
        for state in (enums.ADAPTER_STATE_HEALTHY, enums.ADAPTER_STATE_STOPPED):
            stand_in.state = state
            answer = await client.health()
            assert answer["state"] == state and "state_not_read" not in answer
            assert "hub_time" in answer
        assert client.exchanges == 2  # the two Healths (the stand-in's Register carries no time)
    finally:
        await client.close()
