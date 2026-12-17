"""Hub-side consumers of the spoke-hosted pull RPCs (BACKLOG FB-061).

The hub reaches a spoke through the callback target it advertised on
Configure (see :mod:`forge_core.link.spoke_callback`). Two pull modes sit
on top of that:

* :func:`backfill_into_pipeline` — ``Backfill`` for a time range, streamed
  into the :class:`~forge_hub.ingest.pipeline.IngestPipeline` in batches, with
  one ingest-log row per batch (session ``backfill``).
* :func:`collect_into_pipeline` — ``Collect`` (FB-071): a one-shot pull of
  what the spoke has queued for push, each record delivered once (session
  ``collect``).
* :class:`SubscriptionManager` — ``Subscribe`` as a background task per
  subscription: records arrive as the spoke queues them for its own push
  path and are ingested in small batches; ``Unsubscribe`` ends the stream.

All are driven from the hub REST API (``/v1/adapters/{id}/backfill``,
``/v1/adapters/{id}/collect`` and ``/v1/adapters/{id}/subscriptions``).
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from forge_core import admission as causes
from forge_core.link.codes import NotInRelease, carries_cause
from forge_hub.storage.record_store import StoreUnavailableError

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable, Iterable

    from forge_core.link.spoke_callback import WriteDispatcher
    from forge_core.models.adapter import AdapterManifest
    from forge_core.models.contextual_record import ContextualRecord
    from forge_core.releases import Release
    from forge_hub.ingest.pipeline import IngestOutcome, IngestPipeline

logger = logging.getLogger(__name__)

BACKFILL_SESSION = "backfill"
COLLECT_SESSION = "collect"
#: A subscription's batches are logged under this, followed by the subscription's id.
SUBSCRIPTION_PREFIX = "subscription:"


def is_pull(name: str) -> bool:
    """Whether an ingest-log row's session names a pull, where a session's batches carry the
    session's label (FB-459)."""
    return name in (BACKFILL_SESSION, COLLECT_SESSION) or name.startswith(SUBSCRIPTION_PREFIX)


async def _maybe_await(result: Any) -> Any:
    if inspect.isawaitable(result):
        return await result
    return result


# ---------------------------------------------------------------------------
# Backfill
# ---------------------------------------------------------------------------


@dataclass
class PullOutcome:
    """What a backfill (or a subscription so far) delivered."""

    adapter_id: str
    mode: str
    received: int = 0
    accepted: int = 0
    rejected: int = 0
    persisted: int = 0
    failed: int = 0
    batches: int = 0
    errors: list[str] = field(default_factory=list)
    started_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    completed_at: datetime | None = None

    def add(self, outcome: IngestOutcome) -> None:
        self.received += outcome.received
        self.accepted += outcome.accepted
        self.rejected += outcome.rejected
        self.persisted += outcome.persisted
        self.failed += outcome.failed
        self.batches += 1
        self.errors.extend(outcome.errors[:5])

    def to_dict(self) -> dict[str, Any]:
        return {
            "adapter_id": self.adapter_id,
            "mode": self.mode,
            "received": self.received,
            "accepted": self.accepted,
            "rejected": self.rejected,
            "persisted": self.persisted,
            "failed": self.failed,
            "batches": self.batches,
            "errors": list(self.errors[:20]),
            "started_at": self.started_at.isoformat(),
            "completed_at": self.completed_at.isoformat() if self.completed_at else None,
        }


async def _pump(
    stream: AsyncIterator[ContextualRecord],
    pipeline: IngestPipeline,
    outcome: PullOutcome,
    *,
    session: str,
    manifest: AdapterManifest | None,
    batch_size: int,
    on_batch: Callable[[str, str, IngestOutcome], Any] | None,
) -> PullOutcome:
    """Ingest ``stream`` in batches, logging each batch under ``session``."""
    batch: list[ContextualRecord] = []

    async def flush() -> None:
        if not batch:
            return
        result = await pipeline.ingest(
            list(batch), adapter_id=outcome.adapter_id, manifest=manifest
        )
        batch.clear()
        outcome.add(result)
        if on_batch is not None:
            try:
                await _maybe_await(on_batch(outcome.adapter_id, session, result))
            except Exception:  # pragma: no cover - logging never blocks the pull
                logger.exception("%s on_batch callback failed for %s", session, outcome.adapter_id)

    try:
        async for record in stream:
            batch.append(record)
            if len(batch) >= max(batch_size, 1):
                await flush()
    finally:
        await flush()
        outcome.completed_at = datetime.now(UTC)
    logger.info(
        "%s from %s: %d received, %d persisted in %d batches",
        session.capitalize(),
        outcome.adapter_id,
        outcome.received,
        outcome.persisted,
        outcome.batches,
    )
    return outcome


async def backfill_into_pipeline(
    dispatcher: WriteDispatcher,
    pipeline: IngestPipeline,
    *,
    adapter_id: str,
    start: datetime,
    end: datetime,
    tags: Iterable[str] = (),
    max_records: int = 0,
    manifest: AdapterManifest | None = None,
    batch_size: int = 100,
    on_batch: Callable[[str, str, IngestOutcome], Any] | None = None,
    release: Release | None = None,
) -> PullOutcome:
    """Replay ``[start, end]`` from the spoke into the ingest pipeline, each record read under
    ``release``, the release the module agreed (FB-428).

    Raises :class:`~forge_core.link.spoke_callback.WriteDispatchError` when
    the spoke cannot be reached; records already ingested stay ingested. Raises
    StoreUnavailableError, before the spoke is asked, while the hub has not read its
    kept clock judgements (FB-460). Raises :class:`~forge_core.link.codes.NotInRelease` at a
    record the release does not define, where it carries ``value-not-in-release``: the pull
    ends there.
    """
    # Nothing is asked of the module that the hub already knows it will not take (FB-460):
    # no record is taken before the hub has read its kept clock judgements, and a replay
    # asked for then is work for nothing.
    await pipeline.judgements_read()
    stream = dispatcher.backfill(
        adapter_id, start, end, tags=list(tags), max_records=max_records, release=release
    )
    return await _pump(
        stream,
        pipeline,
        PullOutcome(adapter_id=adapter_id, mode="backfill"),
        session=BACKFILL_SESSION,
        manifest=manifest,
        batch_size=batch_size,
        on_batch=on_batch,
    )


async def collect_into_pipeline(
    dispatcher: WriteDispatcher,
    pipeline: IngestPipeline,
    *,
    adapter_id: str,
    max_records: int = 0,
    manifest: AdapterManifest | None = None,
    batch_size: int = 100,
    on_batch: Callable[[str, str, IngestOutcome], Any] | None = None,
    release: Release | None = None,
) -> PullOutcome:
    """Pull what the spoke has queued for push (``Collect``, FB-071), each record read under
    ``release`` as :func:`backfill_into_pipeline` reads it.

    The spoke hands each record over once (it leaves the spoke's push queue),
    so this is the pull-model counterpart of the push ``Ingest`` stream.
    Batches are logged under session ``collect``; ``max_records`` 0 = all. While the hub
    has not read its kept clock judgements it takes no record (FB-460): the spoke is not
    asked, keeps its queue, and StoreUnavailableError says why.
    """
    # Nothing is asked of the module that the hub already knows it will not take (FB-460):
    # no record is taken before the hub has read its kept clock judgements, and what a module
    # hands over in a collect it holds no more (FB-394).
    await pipeline.judgements_read()
    stream = dispatcher.collect(adapter_id, max_records=max_records, release=release)
    return await _pump(
        stream,
        pipeline,
        PullOutcome(adapter_id=adapter_id, mode="collect"),
        session=COLLECT_SESSION,
        manifest=manifest,
        batch_size=batch_size,
        on_batch=on_batch,
    )


# ---------------------------------------------------------------------------
# Subscriptions
# ---------------------------------------------------------------------------


@dataclass
class SubscriptionHandle:
    adapter_id: str
    subscription_id: str
    tags: list[str]
    outcome: PullOutcome
    buffer: list[ContextualRecord] = field(default_factory=list)
    task: asyncio.Task[None] | None = None
    flusher: asyncio.Task[None] | None = None
    ended: bool = False
    last_error: str | None = None
    #: Records let go for want of room while the store could not be reached (FB-374).
    dropped: int = 0
    #: No flush is tried before this moment of the loop's clock: a store that just
    #: refused is asked again on the flusher's next round, not for every record.
    retry_after: float = 0.0
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    #: The release the module agreed, fixed as the subscription opened: each record is read
    #: under it (FB-428).
    release: Release | None = None
    #: Where a record the release does not define is noted, when the release carries the cause:
    #: it returns what the subscription's ``last_error`` says.
    on_value_refused: Callable[[NotInRelease], str] | None = None

    @property
    def key(self) -> tuple[str, str]:
        return (self.adapter_id, self.subscription_id)

    def to_dict(self) -> dict[str, Any]:
        return {
            **self.outcome.to_dict(),
            "subscription_id": self.subscription_id,
            "tags": list(self.tags),
            "active": not self.ended,
            "buffered": len(self.buffer),
            "dropped": self.dropped,
            "last_error": self.last_error,
        }


class SubscriptionManager:
    """Run spoke subscriptions as background tasks feeding the pipeline."""

    def __init__(
        self,
        dispatcher: WriteDispatcher,
        pipeline: IngestPipeline,
        *,
        manifest_for: Callable[[str], AdapterManifest | None] | None = None,
        on_batch: Callable[[str, str, IngestOutcome], Any] | None = None,
        batch_size: int = 50,
        flush_interval: float = 1.0,
        buffer_limit: int = 10_000,
    ) -> None:
        self._dispatcher = dispatcher
        self._pipeline = pipeline
        self._manifest_for = manifest_for
        self._on_batch = on_batch
        self._batch_size = max(batch_size, 1)
        self._flush_interval = flush_interval
        self._buffer_limit = max(buffer_limit, self._batch_size)
        self._handles: dict[tuple[str, str], SubscriptionHandle] = {}

    # -- lifecycle ------------------------------------------------------------

    async def start(
        self,
        adapter_id: str,
        tags: Iterable[str] = (),
        *,
        release: Release | None = None,
        on_value_refused: Callable[[NotInRelease], str] | None = None,
    ) -> SubscriptionHandle:
        """Open a ``Subscribe`` stream and ingest it until stopped. Each record is read under
        ``release``, the release the module agreed (FB-428); a record it does not define, where
        it carries ``value-not-in-release``, ends the subscription, noted by
        ``on_value_refused``, which says what its ``last_error`` shows."""
        tag_list = [str(t) for t in tags]
        subscription_id, stream = await self._dispatcher.subscribe(
            adapter_id, tag_list, release=release
        )
        handle = SubscriptionHandle(
            adapter_id=adapter_id,
            subscription_id=subscription_id,
            tags=tag_list,
            outcome=PullOutcome(adapter_id=adapter_id, mode="subscription"),
            release=release,
            on_value_refused=on_value_refused,
        )
        self._handles[handle.key] = handle
        handle.task = asyncio.create_task(
            self._consume(handle, stream), name=f"forge-subscription-{subscription_id}"
        )
        if self._flush_interval > 0:
            handle.flusher = asyncio.create_task(
                self._flush_periodically(handle), name=f"forge-subscription-flush-{subscription_id}"
            )
        logger.info(
            "Subscription %s to %s started (tags=%s)", subscription_id, adapter_id, tag_list
        )
        return handle

    async def stop(self, adapter_id: str, subscription_id: str) -> SubscriptionHandle:
        """Unsubscribe at the spoke (best effort), stop the task, flush what is buffered."""
        handle = self._handles.pop((adapter_id, subscription_id), None)
        if handle is None:
            msg = f"unknown subscription '{subscription_id}' for adapter '{adapter_id}'"
            raise KeyError(msg)
        try:
            await self._dispatcher.unsubscribe(adapter_id, subscription_id)
        except Exception as exc:
            handle.last_error = f"unsubscribe: {type(exc).__name__}: {exc}"
            logger.warning("Unsubscribe %s at %s failed: %s", subscription_id, adapter_id, exc)
        await self._cancel(handle)
        await self._flush(handle)
        handle.ended = True
        handle.outcome.completed_at = datetime.now(UTC)
        return handle

    async def close(self) -> None:
        for key in list(self._handles):
            with contextlib.suppress(Exception):
                await self.stop(*key)

    # -- introspection --------------------------------------------------------

    def get(self, adapter_id: str, subscription_id: str) -> SubscriptionHandle | None:
        return self._handles.get((adapter_id, subscription_id))

    def list(self, adapter_id: str | None = None) -> list[SubscriptionHandle]:
        return [
            h for h in self._handles.values() if adapter_id is None or h.adapter_id == adapter_id
        ]

    def snapshot(self) -> dict[str, Any]:
        return {
            "active": sum(1 for h in self._handles.values() if not h.ended),
            "subscriptions": [h.to_dict() for h in self._handles.values()],
        }

    # -- internals ------------------------------------------------------------

    async def _consume(
        self, handle: SubscriptionHandle, stream: AsyncIterator[ContextualRecord]
    ) -> None:
        try:
            async for record in stream:
                handle.buffer.append(record)
                waiting = asyncio.get_running_loop().time() < handle.retry_after
                if len(handle.buffer) >= self._batch_size and not waiting:
                    await self._flush(handle)
                elif len(handle.buffer) > self._buffer_limit:
                    del handle.buffer[0]  # the oldest goes, and is counted
                    handle.dropped += 1
            await self._flush(handle)
        except asyncio.CancelledError:
            raise
        except NotInRelease as not_in:
            # a value the agreed release does not define: told by its cause where the release
            # carries it (FB-428), the subscription ending there; else as any record it cannot read
            if handle.on_value_refused is not None and carries_cause(
                handle.release, causes.VALUE_NOT_IN_RELEASE
            ):
                handle.last_error = handle.on_value_refused(not_in)
            else:
                handle.last_error = f"{type(not_in).__name__}: {not_in}"
            logger.warning(
                "Subscription %s to %s ended at a record it refused: %s",
                handle.subscription_id,
                handle.adapter_id,
                handle.last_error,
            )
        except Exception as exc:
            handle.last_error = f"{type(exc).__name__}: {exc}"
            logger.warning(
                "Subscription %s to %s ended with an error: %s",
                handle.subscription_id,
                handle.adapter_id,
                handle.last_error,
            )
        finally:
            handle.ended = True
            handle.outcome.completed_at = datetime.now(UTC)
            if handle.flusher is not None and not handle.flusher.done():
                handle.flusher.cancel()

    async def _flush_periodically(self, handle: SubscriptionHandle) -> None:
        while not handle.ended:
            await asyncio.sleep(self._flush_interval)
            await self._flush(handle)

    async def _flush(self, handle: SubscriptionHandle) -> None:
        async with handle.lock:
            if not handle.buffer:
                return
            batch, handle.buffer = handle.buffer, []
            manifest = self._manifest_for(handle.adapter_id) if self._manifest_for else None
            try:
                result = await self._pipeline.ingest(
                    batch, adapter_id=handle.adapter_id, manifest=manifest
                )
            except StoreUnavailableError as exc:
                # Not stored. The module handed these over and holds them no more, so the
                # hub keeps them, ahead of what came since, and says so; the flusher asks
                # the store again on its next round. Before FB-374 they went to memory
                # with no word; for a time after it the flusher ended here, for good.
                handle.buffer[:0] = batch
                handle.last_error = f"not stored: {exc}"
                handle.retry_after = asyncio.get_running_loop().time() + self._flush_interval
                return
            if handle.last_error is not None and handle.last_error.startswith("not stored:"):
                handle.last_error = None
            handle.outcome.add(result)
            if self._on_batch is not None:
                try:
                    await _maybe_await(
                        self._on_batch(
                            handle.adapter_id,
                            f"{SUBSCRIPTION_PREFIX}{handle.subscription_id}",
                            result,
                        )
                    )
                except Exception:  # pragma: no cover - logging never blocks ingestion
                    logger.exception("subscription on_batch callback failed")

    async def _cancel(self, handle: SubscriptionHandle) -> None:
        for task in (handle.task, handle.flusher):
            if task is not None and not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task
