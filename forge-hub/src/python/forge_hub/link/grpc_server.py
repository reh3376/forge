# ruff: noqa: N802
"""Hardened gRPC server — compiled protobuf servicer for hub-side AdapterService.

Wraps the existing AdapterServiceServicer in a real grpc.aio server using
compiled protobuf stubs. All messages are serialized/deserialized as binary
protobuf — no JSON on the wire. The proto_bridge module converts between
protobuf message objects and Pydantic domain models at the boundary.

Architecture:
    Spoke (GrpcChannel + AdapterServiceStub)
        ──binary protobuf over TCP/HTTP2──►
    GrpcServer (ForgeAdapterServiceServicer)
        ──proto_bridge──►
    AdapterServiceServicer (hub_server.py)

Wire format: Protobuf binary (schema-enforced, type-safe)
Serialization: Compiled stubs via grpcio-tools (not hand-rolled JSON)
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from datetime import datetime

import grpc
import grpc.aio

from forge_core.clock import REFUSAL_CAUSE_HEADER, ClockRefusedError
from forge_core.coerce import boolean
from forge_core.link.codes import NotInRelease, ValueRefusedError
from forge_core.link.proto_bridge import (
    health_to_proto,
    hub_time_to_proto,
    proto_to_spoke_time,
)
from forge_core.link.reader import read_health, read_record
from forge_core.link.serialization import headers_to_spoke_time
from forge_core.link.session_label import label
from forge_core.models.adapter import HubTime
from forge_core.proto_gen.forge.v1 import adapter_pb2 as adapter_msg
from forge_core.proto_gen.forge.v1 import adapter_service_pb2 as service_msg
from forge_core.proto_gen.forge.v1 import adapter_service_pb2_grpc as service_grpc
from forge_core.proto_gen.forge.v1 import contextual_record_pb2 as record_msg
from forge_hub.link.hub_server import SESSION_MISSING, AdapterServiceServicer, SessionRefusedError
from forge_hub.storage.record_store import StoreUnavailableError

#: The cause a module is given when the hub could not store what it sent (FB-374).
STORAGE_UNAVAILABLE = "STORAGE_UNAVAILABLE"

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ServerTls:
    """TLS material for the hub's gRPC listener (spoke → hub direction, FB-072).

    ``cert_path`` + ``key_path`` serve the port; ``ca_path`` makes the hub
    require a client certificate signed by that CA (mTLS) unless
    ``require_client_cert`` says otherwise. Built from ``<prefix>_CERT`` /
    ``_KEY`` / ``_CA`` by :meth:`from_env`. Pairs with the spoke side's
    ``FORGE_HUB_TLS_*`` (NestJS backend) and ``ChannelTls`` (Python spokes).

    Requiring client certificates with no CA to check them against cannot be built:
    it used to reach the server's start, where the error was logged and the hub ran
    on without its module link (FB-296, FB-300).
    """

    cert_path: str
    key_path: str
    ca_path: str | None = None
    require_client_cert: bool | None = None

    def __post_init__(self) -> None:
        if self.require_client_cert is True and not self.ca_path:
            msg = (
                "client certificates are required but no CA is set to verify them against "
                "(set FORGE_GRPC_TLS_CA, or FORGE_GRPC_TLS_REQUIRE_CLIENT_CERT=false)"
            )
            raise ValueError(msg)

    @classmethod
    def from_env(cls, prefix: str = "FORGE_GRPC_TLS") -> ServerTls | None:
        cert = os.getenv(f"{prefix}_CERT", "").strip() or None
        key = os.getenv(f"{prefix}_KEY", "").strip() or None
        ca = os.getenv(f"{prefix}_CA", "").strip() or None
        if cert is None and key is None:
            return None
        if cert is None or key is None:
            msg = f"{prefix}_CERT and {prefix}_KEY must both be set for a TLS gRPC server"
            raise ValueError(msg)
        # The one boolean rule: an unclear word stops the hub with its cause; it used to
        # be read as "no", which turned client certificates off without a word (FB-296).
        name = f"{prefix}_REQUIRE_CLIENT_CERT"
        raw = os.getenv(name, "")
        require = None if raw.strip() == "" else boolean(raw, name=name)
        return cls(cert_path=cert, key_path=key, ca_path=ca, require_client_cert=require)

    @property
    def mtls(self) -> bool:
        return bool(self.ca_path) if self.require_client_cert is None else self.require_client_cert

    def credentials(self) -> grpc.ServerCredentials:
        cert = Path(self.cert_path).read_bytes()
        key = Path(self.key_path).read_bytes()
        ca = Path(self.ca_path).read_bytes() if self.ca_path else None
        return grpc.ssl_server_credentials(
            [(key, cert)], root_certificates=ca, require_client_auth=self.mtls
        )

    def describe(self) -> dict[str, Any]:
        return {"enabled": True, "mtls": self.mtls, "ca": bool(self.ca_path)}


class ForgeAdapterServiceServicer(service_grpc.AdapterServiceServicer):
    """Compiled protobuf servicer bridging gRPC to the hub's AdapterServiceServicer.

    Each RPC method:
    1. Receives a compiled protobuf request message (deserialized from binary by grpc)
    2. Converts to Pydantic models / dicts via proto_bridge
    3. Delegates to the existing AdapterServiceServicer (hub_server.py)
    4. Converts the response back to a compiled protobuf message
    5. Returns the proto message (serialized to binary by grpc)
    """

    def __init__(self, servicer: AdapterServiceServicer) -> None:
        self._servicer = servicer

    def _refuse_session(self, context: grpc.aio.ServicerContext, exc: SessionRefusedError) -> None:
        """A session refused by name (FB-292): the cause in the trailer, never INTERNAL."""
        context.set_trailing_metadata(((REFUSAL_CAUSE_HEADER, exc.cause),))
        code = (
            grpc.StatusCode.FAILED_PRECONDITION
            if exc.cause == SESSION_MISSING
            else grpc.StatusCode.PERMISSION_DENIED
        )
        context.set_code(code)
        context.set_details(str(exc))

    def _hub_time(self, received_at: datetime) -> adapter_msg.HubTime:
        """T2 (``received_at``) and T3 (now) for a response (one clock, FB-092)."""
        return hub_time_to_proto(
            HubTime(receive_time=received_at, transmit_time=self._servicer.clock())
        )

    # ── Control plane ────────────────────────────────────────────────────

    async def Register(
        self,
        request: service_msg.RegisterRequest,
        context: grpc.aio.ServicerContext,
    ) -> service_msg.RegisterResponse:
        """Register a module with the hub.

        The manifest is handed on as it came, with the request itself as the agreement the
        module presents (FB-164): the hub's decision reads the agreement before it decodes the
        manifest, so a manifest that does not decode is a refusal with its cause
        (``manifest-unreadable``), never an internal error.
        """
        received_at = self._servicer.clock()  # T2 of the time exchange (FB-092)
        try:
            result = await self._servicer.register(
                request.manifest if request.HasField("manifest") else None,
                agreement=request,
                # T1, and the measurement of a spoke that has completed an exchange: a
                # refused spoke proves its clock with it and is readmitted (FB-093)
                spoke_time=proto_to_spoke_time(request.spoke_time),
                # the session is bound to the identity that opened it (FB-292)
                peer=peer_identity(context),
            )
            cause = result.get("refusal_cause")
            if cause:
                # the cause by name, for a client that acts on it; the message says it too
                context.set_trailing_metadata(((REFUSAL_CAUSE_HEADER, str(cause)),))
            agreed = result.get("agreed")
            return service_msg.RegisterResponse(
                accepted=result.get("accepted", False),
                message=result.get("message", ""),
                session_id=result.get("session_id", ""),
                hub_time=self._hub_time(received_at),
                agreed=service_msg.ContractRelease(**agreed) if agreed else None,
                cause=result.get("cause", ""),
                reaction=result.get("reaction", ""),
                held=[service_msg.ContractRelease(**item) for item in result.get("held", ())],
            )
        except Exception as exc:
            logger.exception("Register RPC failed")
            context.set_code(grpc.StatusCode.INTERNAL)
            context.set_details(str(exc))
            return service_msg.RegisterResponse(
                accepted=False,
                message=str(exc),
            )

    async def Configure(
        self,
        request: service_msg.ConfigureRequest,
        context: grpc.aio.ServicerContext,
    ) -> service_msg.ConfigureResponse:
        """Configure an adapter with connection parameters."""
        try:
            self._servicer.check_session(
                request.adapter_id, request.session_id, peer_identity(context)
            )
            params = dict(request.params)
            result = await self._servicer.configure(
                request.adapter_id,
                request.session_id,
                params,
            )
            return service_msg.ConfigureResponse(
                success=result.get("success", False),
                message=result.get("message", ""),
            )
        except SessionRefusedError as exc:
            self._refuse_session(context, exc)
            return service_msg.ConfigureResponse(success=False, message=str(exc))
        except Exception as exc:
            logger.exception("Configure RPC failed")
            context.set_code(grpc.StatusCode.INTERNAL)
            context.set_details(str(exc))
            return service_msg.ConfigureResponse(
                success=False,
                message=str(exc),
            )

    async def Start(
        self,
        request: service_msg.StartRequest,
        context: grpc.aio.ServicerContext,
    ) -> service_msg.StartResponse:
        """Start an adapter."""
        try:
            self._servicer.check_session(
                request.adapter_id, request.session_id, peer_identity(context)
            )
            result = await self._servicer.start(
                request.adapter_id,
                request.session_id,
            )
            return service_msg.StartResponse(
                success=result.get("success", False),
                message=result.get("message", ""),
            )
        except SessionRefusedError as exc:
            self._refuse_session(context, exc)
            return service_msg.StartResponse(success=False, message=str(exc))
        except Exception as exc:
            logger.exception("Start RPC failed")
            context.set_code(grpc.StatusCode.INTERNAL)
            context.set_details(str(exc))
            return service_msg.StartResponse(
                success=False,
                message=str(exc),
            )

    async def Stop(
        self,
        request: service_msg.StopRequest,
        context: grpc.aio.ServicerContext,
    ) -> service_msg.StopResponse:
        """Stop an adapter."""
        try:
            self._servicer.check_session(
                request.adapter_id, request.session_id, peer_identity(context)
            )
            result = await self._servicer.stop(
                request.adapter_id,
                request.session_id,
                request.graceful,
            )
            return service_msg.StopResponse(
                success=result.get("success", False),
                message=result.get("message", ""),
                records_flushed=result.get("records_flushed", 0),
            )
        except SessionRefusedError as exc:
            self._refuse_session(context, exc)
            return service_msg.StopResponse(success=False, message=str(exc))
        except Exception as exc:
            logger.exception("Stop RPC failed")
            context.set_code(grpc.StatusCode.INTERNAL)
            context.set_details(str(exc))
            return service_msg.StopResponse(
                success=False,
                message=str(exc),
            )

    async def Health(
        self,
        request: service_msg.HealthRequest,
        context: grpc.aio.ServicerContext,
    ) -> adapter_msg.AdapterHealth:
        """Return adapter health status."""
        received_at = self._servicer.clock()  # T2 of the time exchange (FB-092)
        try:
            self._servicer.check_session(
                request.adapter_id, request.session_id, peer_identity(context)
            )
            result_dict = await self._servicer.health(
                request.adapter_id,
                request.session_id,
                # T1, and the offset and round trip the spoke measured in its last exchange
                spoke_time=proto_to_spoke_time(request.spoke_time),
            )
            # result_dict is already a proto-compatible dict from hub_server
            # Convert it to a proper proto message via the Pydantic model
            health_model = read_health(result_dict)
            response = health_to_proto(health_model)
            response.hub_time.CopyFrom(self._hub_time(received_at))
            return response
        except SessionRefusedError as exc:
            self._refuse_session(context, exc)
            return adapter_msg.AdapterHealth()
        except Exception as exc:
            logger.exception("Health RPC failed")
            context.set_code(grpc.StatusCode.INTERNAL)
            context.set_details(str(exc))
            return adapter_msg.AdapterHealth()

    # ── Data plane ───────────────────────────────────────────────────────

    async def Ingest(
        self,
        request_iterator: AsyncIterator[record_msg.ContextualRecord],
        context: grpc.aio.ServicerContext,
    ) -> service_msg.IngestResponse:
        """Client-streaming: spoke pushes ContextualRecords to hub.

        adapter_id and session_id are passed via gRPC metadata headers:
            x-forge-adapter-id, x-forge-session-id
        """
        received_at = self._servicer.clock()  # T2 of the time exchange (FB-092)
        # Extract metadata
        metadata = dict(context.invocation_metadata())
        session_id = metadata.get("x-forge-session-id")
        adapter_id = metadata.get("x-forge-adapter-id")
        # T1 and the spoke's last measurement arrive in headers because the request is
        # a stream of records (FB-092). The measurement is the probe of the spoke's
        # clock for this call (FB-093); a call without one counts as unreadable.
        spoke_time = headers_to_spoke_time(metadata)

        # The stream names its session and its module, and both must agree with the
        # connection that opened the session; nothing is guessed (FB-292).
        try:
            self._servicer.check_session(adapter_id, session_id, peer_identity(context))
        except SessionRefusedError as exc:
            self._refuse_session(context, exc)
            return service_msg.IngestResponse(records_received=0, success=False, message=str(exc))

        count = 0
        # Each record is read under the release the session's module agreed (FB-428): fixed for
        # the stream as it opens. The servicer says what a value outside it is.
        release = self._servicer.agreed_release(session_id)
        try:
            begin = getattr(self._servicer, "begin_ingest", None)
            if callable(begin):
                # refuses a spoke whose clock is not trusted before a record is read
                await begin(session_id, spoke_time=spoke_time)
            async for proto_record in request_iterator:
                # Convert proto message to dict for the existing servicer
                try:
                    pydantic_record = read_record(proto_record, release=release)
                except NotInRelease as not_in:
                    # refused by its cause where the release carries it; raised as it is (a
                    # record this door cannot read, INTERNAL, FB-441) where it does not
                    await self._servicer.refuse_value(session_id, not_in)
                from forge_core.link.serialization import pydantic_to_proto

                record_dict = pydantic_to_proto(pydantic_record)
                await self._servicer.receive_record(session_id, record_dict)
                count += 1

            message = "OK"
            end_hook = getattr(self._servicer, "end_of_stream", None)
            if callable(end_hook):
                message = str(await end_hook(session_id))
            logger.info(
                "Ingest stream completed: %d records from session %s (%s)",
                count,
                label(session_id or ""),
                message,
            )
            return service_msg.IngestResponse(
                records_received=count,
                success=True,
                message=message,
                hub_time=self._hub_time(received_at),
            )
        except SessionRefusedError as exc:
            # The session ended while the stream was open, by its module's goodbye or replaced
            # (FB-459): nothing of the stream is taken, and the cause is named, never INTERNAL.
            self._refuse_session(context, exc)
            return service_msg.IngestResponse(records_received=0, success=False, message=str(exc))
        except (ClockRefusedError, ValueRefusedError) as exc:
            # A refusal, not a fault (one-clock record P-5): FAILED_PRECONDITION, so no
            # client can take it for delivery, with the cause by name in the trailer.
            # The spoke's Health and Register still return the hub's time, so it goes on
            # measuring and is readmitted after three good probes. A value the agreed release
            # does not define is answered the same way, with its own cause (FB-428).
            logger.warning("Ingest from session %s refused: %s", label(session_id or ""), exc)
            context.set_trailing_metadata(((REFUSAL_CAUSE_HEADER, exc.cause),))
            context.set_code(grpc.StatusCode.FAILED_PRECONDITION)
            context.set_details(str(exc))
            return service_msg.IngestResponse(
                records_received=count,
                success=False,
                message=str(exc),
            )
        except StoreUnavailableError as exc:
            # The hub answers a batch as taken only when it is stored (transport contract
            # T-5: records go up at least once). It could not store this one, so nothing of
            # the stream is taken: UNAVAILABLE with the cause by name, and the module keeps
            # the batch and sends it again. What was stored before the fault is held
            # already when it comes again.
            logger.error("Ingest from session %s not stored: %s", label(session_id or ""), exc)
            context.set_trailing_metadata(((REFUSAL_CAUSE_HEADER, STORAGE_UNAVAILABLE),))
            context.set_code(grpc.StatusCode.UNAVAILABLE)
            context.set_details(f"{STORAGE_UNAVAILABLE}: {exc}")
            return service_msg.IngestResponse(
                records_received=0,
                success=False,
                message=f"{STORAGE_UNAVAILABLE}: {exc}",
            )
        except Exception as exc:
            logger.exception("Ingest RPC failed after %d records", count)
            context.set_code(grpc.StatusCode.INTERNAL)
            context.set_details(str(exc))
            return service_msg.IngestResponse(
                records_received=count,
                success=False,
                message=str(exc),
            )


class GrpcServer:
    """Hardened gRPC server backed by grpc.aio with compiled protobuf stubs.

    Uses `add_AdapterServiceServicer_to_server` from compiled grpc stubs
    to register the servicer — binary protobuf serialization on the wire,
    schema-enforced message types, proper gRPC status codes.

    Usage:
        servicer = InMemoryServicer()
        server = GrpcServer(servicer, port=50051)
        await server.start()
        # ... clients connect with compiled stubs ...
        await server.stop()
    """

    def __init__(
        self,
        servicer: AdapterServiceServicer,
        port: int = 50051,
        host: str = "[::]",
        *,
        tls: ServerTls | None = None,
        require_tls: bool = False,
    ) -> None:
        """Args: tls — serve the port with TLS/mTLS (plaintext when None);
        require_tls — refuse to start in plaintext (production guard)."""
        self._servicer = servicer
        self._port = port
        self._host = host
        self._tls = tls
        self._require_tls = require_tls
        self._server: grpc.aio.Server | None = None
        self._proto_servicer = ForgeAdapterServiceServicer(servicer)

    @property
    def tls(self) -> ServerTls | None:
        return self._tls

    def describe(self) -> dict[str, Any]:
        return {
            "address": self.address,
            "require_tls": self._require_tls,
            "tls": self._tls.describe() if self._tls is not None else {"enabled": False},
        }

    @property
    def port(self) -> int:
        return self._port

    @property
    def address(self) -> str:
        return f"{self._host}:{self._port}"

    async def start(self) -> int:
        """Start the gRPC server. Returns the actual port bound.

        If port=0, the OS assigns a free port (useful for testing).
        """
        if self._tls is None and self._require_tls:
            msg = (
                "gRPC server refuses to start in plaintext: FORGE_GRPC_REQUIRE_TLS is on but "
                "FORGE_GRPC_TLS_CERT/_KEY are not set"
            )
            raise RuntimeError(msg)
        self._server = grpc.aio.server()
        # Use compiled stub registration — proper protobuf serializers
        service_grpc.add_AdapterServiceServicer_to_server(
            self._proto_servicer,
            self._server,
        )
        address = f"{self._host}:{self._port}"
        if self._tls is not None:
            actual_port = self._server.add_secure_port(address, self._tls.credentials())
        else:
            actual_port = self._server.add_insecure_port(address)
            logger.warning(
                "gRPC server on %s is plaintext; set FORGE_GRPC_TLS_CERT/_KEY (and _CA for mTLS)",
                address,
            )
        self._port = actual_port
        await self._server.start()
        logger.info(
            "gRPC server started on port %d (protobuf binary, %s)",
            actual_port,
            "mTLS"
            if self._tls is not None and self._tls.mtls
            else "TLS"
            if self._tls
            else "plaintext",
        )
        return actual_port

    async def stop(self, grace: float = 5.0) -> None:
        """Gracefully stop the server."""
        if self._server:
            await self._server.stop(grace)
            logger.info("gRPC server stopped")

    async def wait_for_termination(self, timeout: float | None = None) -> None:
        """Block until the server terminates."""
        if self._server:
            await self._server.wait_for_termination(timeout)


def peer_identity(context: grpc.aio.ServicerContext) -> str | None:
    """The connection's identity under mutual TLS: its certificate's first subject
    alternative name, else its common name; ``None`` on a link without a client
    certificate (FB-292). D-21's machine identity binds this to the module's id."""
    try:
        auth = context.auth_context() or {}
    except Exception:  # an in-process or test context has none
        return None
    for key in ("x509_subject_alternative_name", "x509_common_name"):
        values = auth.get(key) or []
        if values:
            value = values[0]
            return "x509:" + (value.decode() if isinstance(value, bytes) else str(value))
    return None
