"""A readback the hub cannot read never changes a write's outcome (FB-428 part 1; the design
record's §3.4, the owner's Q-3 of 2026-12-16; law H-5). The plant write path.

A write with ``confirm`` asks the module to read the value back and return it as a record. The
write is the module's answer: ``success`` and its message. The readback is what the hub reads of
that record. Until FB-428 a readback the hub could not read raised out of the call, and a write
the module answered ``success=True`` was counted failed and answered as a transport failure
(HTTP 502); a readback whose quality was not set was read as GOOD.

Law H-5 (always): a readback the hub cannot read leaves the write's outcome as the module answered
it. The write is reported with the module's ``success`` and message; the message carries
"readback not taken: <cause>"; the readback is not set; and the target counts it
(``readbacks_not_taken``, on ``GET /v1/writes``). A readback that reads is given as before.

Held over every readback case of law H-3's bound (``test_coded_values.py``), each answered with
``success`` true and false: by a stand-in module over a real gRPC channel on port 0 (the proto
form: ``GrpcChannel._call_write``) and by an in-process module (the dict form:
``WriteDispatcher.write``). Nothing else on the write path is touched.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import grpc.aio
import pytest
from tests import samples

from forge_core.link.proto_bridge import contextual_record_to_proto
from forge_core.link.serialization import pydantic_to_proto
from forge_core.link.spoke_callback import CALLBACK_PARAM, WriteDispatcher
from forge_core.link.spoke_client import InMemoryChannel
from forge_core.models.contextual_record import QualityCode
from forge_core.proto_gen.forge.v1 import adapter_service_pb2 as service_msg
from forge_core.proto_gen.forge.v1 import adapter_service_pb2_grpc as service_grpc

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

MODULE, TAG = "forge-x", "Area1/Valve7/Open"
ANSWERED = {True: "written", False: "refused by the controller"}
#: The quality numbers a readback reads as (the writer's, QualityCode's members).
READ = {1: "GOOD", 2: "UNCERTAIN", 3: "BAD", 4: "NOT_AVAILABLE"}
ABSENT = object()


def _proto_readback(quality: int | None, fault: str | None = None) -> Any:
    record = contextual_record_to_proto(samples.sample_record())
    if quality is not None:
        record.value.quality = quality
    if fault == "record id":
        record.record_id = "not-a-uuid"
    elif fault == "doubt":  # a reason a later release may carry, not this image's
        record.timestamp.time_quality.synchronized = False
        record.timestamp.time_quality.doubt = "a-reason-of-a-later-release"
    return record


#: (case, readback or None, the quality it reads as or None when the hub cannot read it).
PROTO_CASES: list[tuple[str, Any, str | None]] = [
    *((f"quality {n}", _proto_readback(n), READ.get(n)) for n in (0, 1, 2, 3, 4, 5, 99, -1)),
    ("a record id that is not one", _proto_readback(1, "record id"), None),
    ("a time doubt of a later release", _proto_readback(1, "doubt"), None),
]


class StandInModule(service_grpc.AdapterServiceServicer):
    """A module that answers each Write as the test says, with the readback the test gives."""

    def __init__(self) -> None:
        self.success = True
        self.readback: Any = None
        self.writes = 0

    async def Write(self, request, context):  # noqa: N802
        self.writes += 1
        answer = service_msg.WriteResponse(success=self.success, message=ANSWERED[self.success])
        if self.readback is not None:
            answer.readback.CopyFrom(self.readback)
        return answer


@pytest.fixture()
async def module() -> AsyncIterator[tuple[StandInModule, int]]:
    stand_in = StandInModule()
    server = grpc.aio.server()
    service_grpc.add_AdapterServiceServicer_to_server(stand_in, server)
    port = server.add_insecure_port("localhost:0")
    await server.start()
    yield stand_in, port
    await server.stop(grace=0.5)


def _check(outcome: Any, success: bool, reads_as: str | None, readback: bool) -> list[str]:
    """What differs from law H-5 in one outcome."""
    found = []
    if outcome.success is not success:
        found.append(f"success {outcome.success}; the module answered {success}")
    if not readback:
        if outcome.readback is not None or outcome.message != ANSWERED[success]:
            found.append(f"no readback sent, yet {outcome.message!r}, {outcome.readback!r}")
    elif reads_as is not None:
        if outcome.readback is None or outcome.readback.value.quality != QualityCode(reads_as):
            found.append(f"the readback reads as {reads_as}, given {outcome.readback!r}")
        if outcome.message != ANSWERED[success]:
            found.append(f"the message {outcome.message!r} is not the module's")
    else:
        if outcome.readback is not None:
            found.append(f"a readback the hub cannot read was set: {outcome.readback!r}")
        if not outcome.message.startswith(f"{ANSWERED[success]}; readback not taken: "):
            found.append(f"the message {outcome.message!r} does not say the readback was not taken")
    return found


async def test_every_readback_over_the_real_channel_leaves_the_outcome_as_answered(
    module: tuple[StandInModule, int],
) -> None:
    stand_in, port = module
    dispatcher = WriteDispatcher()
    dispatcher.register_callback(MODULE, "session-1", {CALLBACK_PARAM: f"localhost:{port}"})
    found, not_taken, cases = [], 0, 0
    try:
        for success in (True, False):
            for case, readback, reads_as in [*PROTO_CASES, ("no readback", None, None)]:
                stand_in.success, stand_in.readback = success, readback
                cases += 1
                outcome = await dispatcher.write(MODULE, TAG, 1, confirm=True)  # never raises
                not_taken += readback is not None and reads_as is None
                found += [
                    f"{case}, answered success={success}: {fault}"
                    for fault in _check(outcome, success, reads_as, readback is not None)
                ]
        target = dispatcher.snapshot()["targets"][0]
    finally:
        await dispatcher.close()
    assert found == [], "\n".join(found)
    assert cases == stand_in.writes == 22  # each write sent once, none sent again
    assert (target["writes"], target["succeeded"], target["failed"]) == (22, 11, 11)
    assert target["readbacks_not_taken"] == not_taken == 12


async def test_the_cause_is_said_beside_the_write(module: tuple[StandInModule, int]) -> None:
    stand_in, port = module
    dispatcher = WriteDispatcher()
    dispatcher.register_callback(MODULE, "session-1", {CALLBACK_PARAM: f"localhost:{port}"})
    try:
        stand_in.readback = _proto_readback(0)
        outcome = await dispatcher.write(MODULE, TAG, 1, confirm=True)
        target = dispatcher.snapshot()["targets"][0]
    finally:
        await dispatcher.close()
    assert outcome.success and outcome.readback is None
    assert outcome.message == (
        "written; readback not taken: forge.v1.RecordValue.quality is not a defined code: "
        "0 (unset: its zero member, QUALITY_CODE_UNSPECIFIED)"
    )
    assert target["last_outcome"]["message"] == outcome.message
    assert target["last_outcome"]["readback"] is None
    assert target["readbacks_not_taken"] == 1 and target["last_error"] is None


async def test_a_readback_the_hub_reads_but_cannot_show_is_not_taken(
    module: tuple[StandInModule, int],
) -> None:
    """Found by the gate-2 review, and already so before FB-428: a byte value that is not text
    reads as a record, and the record cannot be written as JSON. The write's outcome and
    ``GET /v1/writes`` are shown as JSON, so a write the module had made was answered as a server
    error, and the writes' status with it until the next write. A readback is taken only when it
    can be shown; otherwise the write stands as answered and says why (law H-5: for any reason)."""
    stand_in, port = module
    dispatcher = WriteDispatcher()
    dispatcher.register_callback(MODULE, "session-1", {CALLBACK_PARAM: f"localhost:{port}"})
    readback = _proto_readback(1)
    readback.value.bytes_value = b"\x00\xff\x10\x80"  # a byte array tag; not UTF-8
    readback.value.data_type = "bytes"
    try:
        for success in (True, False):
            stand_in.success, stand_in.readback = success, readback
            outcome = await dispatcher.write(MODULE, TAG, 1, confirm=True)
            assert outcome.success is success
            assert outcome.readback is None
            assert outcome.message.startswith(f"{ANSWERED[success]}; readback not taken: ")
            assert "cannot be shown" in outcome.message
            json.dumps(outcome.to_dict())  # what the route answers with
            json.dumps(dispatcher.snapshot())  # what GET /v1/writes answers with
        target = dispatcher.snapshot()["targets"][0]
    finally:
        await dispatcher.close()
    assert stand_in.writes == 2  # each write sent once
    assert (target["writes"], target["succeeded"], target["failed"]) == (2, 1, 1)
    assert target["readbacks_not_taken"] == 2


# --------------------------------------------------------------------------------------------
# The dict form: a module in process
# --------------------------------------------------------------------------------------------


def _form_readback(quality: object) -> dict[str, Any]:
    form = pydantic_to_proto(samples.sample_record())
    if quality is ABSENT:
        del form["value"]["quality"]
    else:
        form["value"]["quality"] = quality
    return form


def _form_reads_as(quality: object) -> str | None:
    return READ.get(quality) if type(quality) is int else None  # type: ignore[call-overload]


FORM_QUALITIES: list[object] = [
    0,
    1,
    2,
    3,
    4,
    5,
    99,
    -1,
    ABSENT,
    "GOOD",
    "BAD",
    "1",
    True,
    False,
    1.0,
    None,
]


class InProcessModule:
    """A module in the hub's process, answering ``write`` as the in-process channel calls it."""

    def __init__(self) -> None:
        self.success = True
        self.readback: Any = None

    async def write(self, adapter_id, session_id, tag_path, value, confirm):
        return {
            "success": self.success,
            "message": ANSWERED[self.success],
            "readback": self.readback,
        }


async def test_every_readback_in_process_leaves_the_outcome_as_answered() -> None:
    stand_in = InProcessModule()

    async def factory(url: str) -> InMemoryChannel:
        return InMemoryChannel(stand_in)

    dispatcher = WriteDispatcher(channel_factory=factory)
    dispatcher.register_callback(MODULE, "session-1", {CALLBACK_PARAM: "in-process"})
    cases: list[tuple[str, Any, str | None]] = [
        *((repr(q), _form_readback(q), _form_reads_as(q)) for q in FORM_QUALITIES),
        ("not a record", "a readback in words", None),
        # a readback given, and empty: not taken and said, as an empty message is on the wire
        # (the gate-2 review: these three were dropped without a word)
        ("an empty record", {}, None),
        ("an empty list", [], None),
        ("zero", 0, None),
        (
            "a record without its id",
            {k: v for k, v in _form_readback(1).items() if k != "record_id"},
            None,
        ),
    ]
    found, not_taken = [], 0
    for success in (True, False):
        for case, readback, reads_as in cases:
            stand_in.success, stand_in.readback = success, readback
            outcome = await dispatcher.write(MODULE, TAG, 1, confirm=True)  # never raises
            not_taken += reads_as is None
            found += [
                f"{case}, answered success={success}: {fault}"
                for fault in _check(outcome, success, reads_as, True)
            ]
    target = dispatcher.snapshot()["targets"][0]
    assert found == [], "\n".join(found)
    assert (target["writes"], target["succeeded"], target["failed"]) == (42, 21, 21)
    assert target["readbacks_not_taken"] == not_taken == 34


async def test_the_count_survives_a_new_callback_of_the_same_module() -> None:
    """A module that configures again keeps its counts on the hub, this one with the others."""
    stand_in = InProcessModule()

    async def factory(url: str) -> InMemoryChannel:
        return InMemoryChannel(stand_in)

    dispatcher = WriteDispatcher(channel_factory=factory)
    dispatcher.register_callback(MODULE, "session-1", {CALLBACK_PARAM: "in-process"})
    stand_in.readback = _form_readback(0)
    await dispatcher.write(MODULE, TAG, 1, confirm=True)
    dispatcher.register_callback(MODULE, "session-1", {CALLBACK_PARAM: "in-process-2"})
    target = dispatcher.snapshot()["targets"][0]
    assert (target["writes"], target["succeeded"], target["readbacks_not_taken"]) == (1, 1, 1)
