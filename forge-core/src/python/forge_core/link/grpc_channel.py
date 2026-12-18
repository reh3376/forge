"""Hardened gRPC channel — compiled protobuf stub client for spoke-side comms.

Implements TransportChannel using the compiled AdapterServiceStub from
grpcio-tools. All messages are serialized as binary protobuf on the wire.
The proto_bridge module converts between Pydantic models and proto messages
at the boundary.

Architecture:
    SpokeClient
        ──dict interface──►
    GrpcChannel (this module)
        ──proto_bridge──►
    AdapterServiceStub (compiled)
        ──binary protobuf over TCP/HTTP2──►
    GrpcServer

Wire format: Protobuf binary (schema-enforced, type-safe)
Client stub: Compiled from adapter_service.proto via grpcio-tools
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Iterable, Sequence

    from forge_core.releases import Release

import grpc
import grpc.aio

from forge_core import admission
from forge_core.clock import REFUSAL_CAUSE_HEADER, ClockRefusedError
from forge_core.link.codes import CodeNotDefined, ValueRefusedError
from forge_core.link.proto_bridge import (
    contextual_record_to_proto,
    dt_to_timestamp,
    manifest_to_proto,
    proto_to_hub_time,
    set_typed_value,
    spoke_time_to_proto,
)
from forge_core.link.reader import cause, read_health, read_manifest, read_record
from forge_core.link.spoke_client import ChannelTls, TransportChannel, clock_refusal_cause
from forge_core.proto_gen.forge.v1 import adapter_service_pb2 as service_msg
from forge_core.proto_gen.forge.v1 import adapter_service_pb2_grpc as service_grpc
from forge_core.proto_gen.forge.v1 import contextual_record_pb2 as record_msg

logger = logging.getLogger(__name__)


class GrpcChannel(TransportChannel):
    """Hardened gRPC transport channel using compiled protobuf stubs.

    Connects to a GrpcServer and dispatches RPCs using the compiled
    AdapterServiceStub. The stub handles binary protobuf serialization
    and deserialization — no JSON on the wire.

    The TransportChannel interface uses dicts for compatibility with
    InMemoryChannel and SpokeClient. GrpcChannel converts these dicts
    to/from proto messages at the boundary via proto_bridge.
    """

    def __init__(
        self,
        target: str,
        *,
        tls: ChannelTls | None = None,
        options: Sequence[tuple[str, Any]] | None = None,
    ) -> None:
        """Args: target — gRPC server address (e.g. 'localhost:50051');
        tls — client TLS material (plaintext when None);
        options — gRPC channel arguments, such as how long it waits before it dials again."""
        self._target = target
        self._tls = tls
        self._options = list(options or ())
        self._channel: grpc.aio.Channel | None = None
        self._stub: service_grpc.AdapterServiceStub | None = None
        self._closed = False
        self.metadata = []

    @property
    def target(self) -> str:
        return self._target

    async def connect(self) -> None:
        """Open the gRPC channel and create the compiled stub."""
        if self._tls is not None:
            self._channel = grpc.aio.secure_channel(
                self._target, self._tls.credentials(), options=self._options
            )
        else:
            self._channel = grpc.aio.insecure_channel(self._target, options=self._options)
        self._stub = service_grpc.AdapterServiceStub(self._channel)
        self._closed = False
        logger.info(
            "gRPC channel connected to %s (protobuf binary, %s)",
            self._target,
            "TLS" if self._tls is not None else "plaintext",
        )

    @property
    def tls(self) -> ChannelTls | None:
        return self._tls

    def _ensure_connected(self) -> service_grpc.AdapterServiceStub:
        """Return the stub, raising if not connected or closed."""
        if self._closed:
            msg = "Channel is closed"
            raise RuntimeError(msg)
        if self._stub is None:
            msg = "Channel not connected — call connect() first"
            raise RuntimeError(msg)
        return self._stub

    async def send_unary(
        self,
        method: str,
        request: dict[str, Any],
        *,
        release: Release | None = None,
    ) -> dict[str, Any]:
        """Send a unary-unary RPC using compiled protobuf messages.

        Converts the request dict to a proto message, sends via the
        compiled stub, and converts the response back to a dict. A write's readback is read
        under ``release``, the release the module agreed (FB-428).
        """
        stub = self._ensure_connected()

        if method == "Register":
            return await self._call_register(stub, request)
        if method == "Configure":
            return await self._call_configure(stub, request)
        if method == "Start":
            return await self._call_start(stub, request)
        if method == "Stop":
            return await self._call_stop(stub, request)
        if method == "Health":
            return await self._call_health(stub, request)
        if method == "Write":
            return await self._call_write(stub, request, release)
        if method == "Discover":
            return await self._call_discover(stub, request)
        if method == "Unsubscribe":
            return await self._call_unsubscribe(stub, request)

        msg = f"Unknown unary RPC method: {method}"
        raise ValueError(msg)

    async def send_stream(
        self,
        method: str,
        records: AsyncIterator[dict[str, Any]],
        *,
        metadata: Iterable[tuple[str, str]] | None = None,
    ) -> dict[str, Any] | None:
        """Send a client-streaming RPC using compiled protobuf messages.

        Each record dict is converted to a proto ContextualRecord,
        and the compiled stub handles binary serialization on the wire.
        ``metadata`` rides on this call only (T1 of the time exchange, FB-092);
        the hub's ``IngestResponse`` comes back as a proto dict.
        """
        stub = self._ensure_connected()

        # "Collect" is the legacy alias for the spoke→hub push; the hub-side pull is
        # ``receive_stream("Collect")`` (FB-071).
        if method in ("Ingest", "Collect"):
            return await self._call_ingest(stub, records, metadata)
        msg = f"Streaming not implemented for method: {method}"
        raise ValueError(msg)

    async def receive_stream(
        self,
        method: str,
        request: dict[str, Any],
        *,
        release: Release | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """Server-streaming pull RPCs on the spoke (FB-061, FB-071).

        ``Backfill`` and ``Collect`` yield record dicts; ``Subscribe`` yields
        the control dict ``{"subscription_id": ...}`` (from the initial
        metadata) and then record dicts until the spoke ends the stream. Each record is read under
        ``release``, the release the module agreed (FB-428): one it does not define ends the
        stream with :class:`~forge_core.link.codes.NotInRelease`.
        """
        stub = self._ensure_connected()
        if method == "Backfill":
            async for item in self._call_backfill(stub, request, release):
                yield item
        elif method == "Subscribe":
            async for item in self._call_subscribe(stub, request, release):
                yield item
        elif method == "Collect":
            async for item in self._call_collect(stub, request, release):
                yield item
        else:
            msg = f"Server streaming not implemented for method: {method}"
            raise ValueError(msg)

    async def close(self) -> None:
        """Close the gRPC channel."""
        if self._channel:
            await self._channel.close()
        self._stub = None
        self._closed = True
        logger.info("gRPC channel closed")

    # ── Typed RPC callers ────────────────────────────────────────────────

    async def _call_register(
        self,
        stub: service_grpc.AdapterServiceStub,
        request: dict[str, Any],
    ) -> dict[str, Any]:
        """Register RPC: dict → RegisterRequest → RegisterResponse → dict.

        The request carries the manifest and the agreement the module presents (the contract
        releases it holds, its kind, its instance id and its specs' hashes, FB-164), as given:
        an absent value is sent empty, as proto3 has it. The answer's agreed release, cause,
        reaction and the releases the hub holds come back in the dict.
        """
        manifest_dict = request.get("manifest", {})
        manifest_model = read_manifest(manifest_dict)
        proto_manifest = manifest_to_proto(manifest_model)

        proto_request = service_msg.RegisterRequest(
            manifest=proto_manifest,
            releases=[
                service_msg.ContractRelease(
                    name=item.get("name") or "", hash=item.get("hash") or ""
                )
                for item in request.get("releases") or ()
            ],
            **{
                name: request.get(name) or ""
                for name in ("kind", "instance_id", "facts_spec_hash", "module_spec_hash")
            },
        )
        self._set_spoke_time(proto_request, request)
        call = stub.Register(proto_request, metadata=self.metadata)
        response: service_msg.RegisterResponse = await call
        result: dict[str, Any] = {
            "accepted": response.accepted,
            "message": response.message,
            "session_id": response.session_id,
            "held": [{"name": r.name, "hash": r.hash} for r in response.held],
        }
        if response.HasField("agreed"):
            result["agreed"] = {"name": response.agreed.name, "hash": response.agreed.hash}
        if response.cause:
            result["cause"] = response.cause
            result["reaction"] = response.reaction
        # a refused registration names its cause in the trailer (FB-093)
        cause = self._refusal_cause(await call.trailing_metadata())
        if cause:
            result["refusal_cause"] = cause
        return self._with_hub_time(result, response)

    @staticmethod
    def _refusal_cause(trailing: Any) -> str | None:
        """The ``x-forge-refusal-cause`` trailer of a refused call, when the hub sent one."""
        for key, value in trailing or ():
            if key == REFUSAL_CAUSE_HEADER:
                return value.decode() if isinstance(value, bytes) else str(value)
        return None

    @staticmethod
    def _set_spoke_time(proto_request: Any, request: dict[str, Any]) -> None:
        """Put the request dict's ``spoke_time`` (T1 and the last exchange) on the wire."""
        from forge_core.link.serialization import proto_to_spoke_time

        spoke_time = proto_to_spoke_time(request.get("spoke_time"))
        if spoke_time is not None:
            proto_request.spoke_time.CopyFrom(spoke_time_to_proto(spoke_time))

    @staticmethod
    def _with_hub_time(result: dict[str, Any], response: Any) -> dict[str, Any]:
        """Add the response's ``hub_time`` (T2, T3) to the dict, when the hub sent one."""
        from forge_core.link.serialization import hub_time_to_proto

        hub_time = proto_to_hub_time(response.hub_time) if response.HasField("hub_time") else None
        if hub_time is not None:
            result["hub_time"] = hub_time_to_proto(hub_time)
        return result

    async def _call_configure(
        self,
        stub: service_grpc.AdapterServiceStub,
        request: dict[str, Any],
    ) -> dict[str, Any]:
        """Configure RPC: dict → ConfigureRequest → ConfigureResponse → dict."""
        proto_request = service_msg.ConfigureRequest(
            adapter_id=request.get("adapter_id", ""),
            session_id=request.get("session_id", ""),
            params=request.get("params", {}),
        )
        response: service_msg.ConfigureResponse = await stub.Configure(
            proto_request, metadata=self.metadata
        )
        return {"success": response.success, "message": response.message}

    async def _call_start(
        self,
        stub: service_grpc.AdapterServiceStub,
        request: dict[str, Any],
    ) -> dict[str, Any]:
        """Start RPC: dict → StartRequest → StartResponse → dict."""
        proto_request = service_msg.StartRequest(
            adapter_id=request.get("adapter_id", ""),
            session_id=request.get("session_id", ""),
        )
        response: service_msg.StartResponse = await stub.Start(
            proto_request, metadata=self.metadata
        )
        return {"success": response.success, "message": response.message}

    async def _call_stop(
        self,
        stub: service_grpc.AdapterServiceStub,
        request: dict[str, Any],
    ) -> dict[str, Any]:
        """Stop RPC: dict → StopRequest → StopResponse → dict."""
        proto_request = service_msg.StopRequest(
            adapter_id=request.get("adapter_id", ""),
            session_id=request.get("session_id", ""),
            graceful=request.get("graceful", True),
        )
        response: service_msg.StopResponse = await stub.Stop(proto_request, metadata=self.metadata)
        return {
            "success": response.success,
            "message": response.message,
            "records_flushed": response.records_flushed,
        }

    async def _call_health(
        self,
        stub: service_grpc.AdapterServiceStub,
        request: dict[str, Any],
    ) -> dict[str, Any]:
        """Health RPC: dict → HealthRequest → AdapterHealth → dict.

        Every Health is also a time exchange (FB-092), and nothing on the module reads the
        answer's state. An answer whose state is not a defined code (unset, or a number no
        member names) is not dropped whole, which would take its time with it and get the
        module refused for its clock (FB-428, the design record's §3.4): the dict carries the
        answer's ``hub_time`` and ``state_not_read`` with its cause, and no state.
        """
        from forge_core.link.serialization import pydantic_to_proto

        proto_request = service_msg.HealthRequest(
            adapter_id=request.get("adapter_id", ""),
            session_id=request.get("session_id", ""),
        )
        self._set_spoke_time(proto_request, request)
        response = await stub.Health(proto_request, metadata=self.metadata)
        try:
            health_model = read_health(response)
        except CodeNotDefined as not_read:
            logger.warning("The Health answer's state was not read: %s", not_read)
            answer = {"adapter_id": response.adapter_id, "state_not_read": str(not_read)}
            return self._with_hub_time(answer, response)
        return pydantic_to_proto(health_model)

    async def _call_write(
        self,
        stub: service_grpc.AdapterServiceStub,
        request: dict[str, Any],
        release: Release | None = None,
    ) -> dict[str, Any]:
        """Write RPC (hub → spoke): dict → WriteRequest → WriteResponse → dict.

        ``request["value"]`` is a plain Python value; it lands in the same
        ``typed_value`` oneof a RecordValue uses. A read-back record, when
        the spoke returns one, comes back as a proto-compatible dict.

        The write is the module's answer: ``success`` and its message. A readback the hub
        cannot read, for any reason, never changes it (FB-428, the owner's Q-3): it is not
        taken, and ``readback_not_taken`` says why.
        """
        proto_request = service_msg.WriteRequest(
            adapter_id=request.get("adapter_id", ""),
            session_id=request.get("session_id", ""),
            tag_path=request.get("tag_path", ""),
            confirm=bool(request.get("confirm", False)),
        )
        set_typed_value(proto_request, request.get("value"))
        response: service_msg.WriteResponse = await stub.Write(
            proto_request, metadata=self.metadata
        )
        result: dict[str, Any] = {
            "success": response.success,
            "message": response.message,
            "readback": None,
        }
        if response.HasField("readback"):
            from forge_core.link.serialization import pydantic_to_proto

            try:
                readback = read_record(response.readback, release=release)
                result["readback"] = pydantic_to_proto(readback)
            except Exception as not_read:  # any reason at all: the write stands as answered
                result["readback_not_taken"] = cause(not_read)
        return result

    async def _call_discover(
        self,
        stub: service_grpc.AdapterServiceStub,
        request: dict[str, Any],
    ) -> dict[str, Any]:
        """Discover RPC (hub → spoke): DiscoverResponse → {"tags": [...]}."""
        from google.protobuf.json_format import MessageToDict

        proto_request = service_msg.DiscoverRequest(
            adapter_id=request.get("adapter_id", ""),
            session_id=request.get("session_id", ""),
        )
        response: service_msg.DiscoverResponse = await stub.Discover(
            proto_request, metadata=self.metadata
        )
        tags = [
            {
                "tag_path": tag.tag_path,
                "data_type": tag.data_type,
                "description": tag.description,
                "engineering_units": tag.engineering_units,
                "metadata": MessageToDict(tag.metadata) if tag.HasField("metadata") else {},
            }
            for tag in response.tags
        ]
        return {"tags": tags}

    async def _call_unsubscribe(
        self,
        stub: service_grpc.AdapterServiceStub,
        request: dict[str, Any],
    ) -> dict[str, Any]:
        response: service_msg.UnsubscribeResponse = await stub.Unsubscribe(
            service_msg.UnsubscribeRequest(
                adapter_id=request.get("adapter_id", ""),
                session_id=request.get("session_id", ""),
                subscription_id=request.get("subscription_id", ""),
            ),
            metadata=self.metadata,
        )
        return {"success": response.success, "message": response.message}

    async def _call_backfill(
        self,
        stub: service_grpc.AdapterServiceStub,
        request: dict[str, Any],
        release: Release | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        from forge_core.link.serialization import pydantic_to_proto

        proto_request = service_msg.BackfillRequest(
            adapter_id=request.get("adapter_id", ""),
            session_id=request.get("session_id", ""),
            tags=[str(t) for t in request.get("tags") or []],
            max_records=int(request.get("max_records") or 0),
        )
        for field_name in ("start_time", "end_time"):
            ts = dt_to_timestamp(request.get(field_name))
            if ts is not None:
                getattr(proto_request, field_name).CopyFrom(ts)
        call = stub.Backfill(proto_request, metadata=self.metadata)
        try:
            async for message in call:
                yield pydantic_to_proto(read_record(message, release=release))
        finally:
            # However the reading ends (a record refused, the caller satisfied, an error),
            # the module's stream ends with it. Left open, the module goes on handing over
            # records that nobody reads, until the connection's window is full (FB-428).
            call.cancel()

    async def _call_collect(
        self,
        stub: service_grpc.AdapterServiceStub,
        request: dict[str, Any],
        release: Release | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        from forge_core.link.serialization import pydantic_to_proto

        proto_request = service_msg.CollectRequest(
            adapter_id=request.get("adapter_id", ""),
            session_id=request.get("session_id", ""),
            max_batch_size=int(request.get("max_batch_size") or 0),
        )
        call = stub.Collect(proto_request, metadata=self.metadata)
        try:
            async for message in call:
                yield pydantic_to_proto(read_record(message, release=release))
        finally:
            # However the reading ends (a record refused, the caller satisfied, an error),
            # the module's stream ends with it. Left open, the module goes on handing over
            # records that nobody reads, until the connection's window is full (FB-428).
            call.cancel()

    async def _call_subscribe(
        self,
        stub: service_grpc.AdapterServiceStub,
        request: dict[str, Any],
        release: Release | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        from forge_core.link.serialization import pydantic_to_proto

        call = stub.Subscribe(
            service_msg.SubscribeRequest(
                adapter_id=request.get("adapter_id", ""),
                session_id=request.get("session_id", ""),
                tags=[str(t) for t in request.get("tags") or []],
            ),
            metadata=self.metadata,
        )
        try:
            metadata = await call.initial_metadata()
            subscription_id = ""
            for key, value in metadata:
                if key == "subscription-id":
                    subscription_id = value if isinstance(value, str) else value.decode()
            yield {"subscription_id": subscription_id}
            async for message in call:
                yield pydantic_to_proto(read_record(message, release=release))
        finally:
            # However the reading ends (a record refused, the caller satisfied, an error),
            # the module's stream ends with it. Left open, the module goes on handing over
            # records that nobody reads, until the connection's window is full (FB-428).
            call.cancel()

    async def _call_ingest(
        self,
        stub: service_grpc.AdapterServiceStub,
        records: AsyncIterator[dict[str, Any]],
        metadata: Iterable[tuple[str, str]] | None = None,
    ) -> dict[str, Any]:
        """Ingest RPC: stream of record dicts → proto ContextualRecords.

        Passes adapter_id and session_id via gRPC metadata headers, with the
        call's own ``metadata`` (T1 of the time exchange) after them.
        """

        async def _proto_stream() -> AsyncIterator[record_msg.ContextualRecord]:
            async for record_dict in records:
                yield contextual_record_to_proto(read_record(record_dict))

        try:
            response: service_msg.IngestResponse = await stub.Ingest(
                _proto_stream(),
                metadata=[*self.metadata, *((str(k), str(v)) for k, v in (metadata or ()))],
            )
        except grpc.aio.AioRpcError as exc:
            # The hub refuses a spoke whose clock it does not trust with
            # FAILED_PRECONDITION and the cause in the trailer (FB-093): that is a
            # refusal the caller acts on, not a transport fault.
            if exc.code() == grpc.StatusCode.FAILED_PRECONDITION:
                details = exc.details() or ""
                named = self._refusal_cause(exc.trailing_metadata())
                cause = clock_refusal_cause(named, details)
                if cause is not None:
                    raise ClockRefusedError(f"Ingest refused: {details}", cause=cause) from exc
                if named == admission.VALUE_NOT_IN_RELEASE:
                    # a record held a value the agreed release does not define (FB-428): the
                    # same error the in-process door raises, so both ends read one cause
                    raise ValueRefusedError(f"Ingest refused: {details}", cause=named) from exc
            raise
        logger.info(
            "Ingest RPC completed: %d records acknowledged",
            response.records_received,
        )
        return self._with_hub_time(
            {
                "records_received": response.records_received,
                "success": response.success,
                "message": response.message,
            },
            response,
        )
