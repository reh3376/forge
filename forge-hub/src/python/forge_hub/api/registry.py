"""Hub adapter registry: in-memory cache with write-through persistence (FB-060).

The REST and gRPC paths keep calling the synchronous cache API
(``register``, ``update_health``, ``list_all``, ``get_manifest``); the
durable variants (``registered``, ``health_reported``, ``log_batch``) also
write through to an :class:`~forge_hub.storage.adapter_registry.AdapterRegistryStore`.
``load`` fills the cache from the store at start-up, so a hub restart
remembers every spoke that ever registered, with its last known state.

What is put back at start is kept for display and grants nothing (D-18 §12, the sixth door):
a module is admitted in this process only by a door that registers it with an
:class:`~forge_hub.admission.Admission` (gRPC Register, the hosted module's mount; the REST
register is retired, FB-123). The registry is the one place that says whether a module is
admitted now; the hub's pulls, its subscriptions, its writes and the curation service ask it,
and a module it does not hold as admitted is refused as ``not-admitted`` (FB-256).

Heartbeats arrive every few seconds per spoke; they update the cache at
once but reach the store only when the state changed or
``health_persist_interval`` elapsed, so a busy site does not turn its
registry table into a write-heavy metrics table.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel

from forge_core.admission import NOT_ADMITTED
from forge_core.link.session_label import is_label, label
from forge_core.models.adapter import AdapterHealth, AdapterManifest, AdapterState
from forge_hub.admission import Admission, AdmissionRefused, Admissions, shown_id
from forge_hub.storage.adapter_registry import (
    AdapterRow,
    IngestBatchRow,
    InMemoryAdapterRegistryStore,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from forge_hub.ingest.pipeline import IngestOutcome
    from forge_hub.storage.adapter_registry import AdapterRegistryStore

logger = logging.getLogger(__name__)


class AdapterListItem(BaseModel):
    adapter_id: str
    name: str
    state: str
    records_collected: int = 0
    #: Admitted in this process. A module the hub put back from its store at start is shown
    #: and is not admitted until it registers (D-18 §12).
    admitted: bool = False
    #: The instance admitted, and the contract release agreed with it (D-15 T-3, T-4; FB-164).
    instance_id: str | None = None
    release: str | None = None


class AdapterRegistry:
    """Cache + store for the hub's view of its spokes."""

    def __init__(
        self,
        store: AdapterRegistryStore | None = None,
        *,
        admissions: Admissions | None = None,
        health_persist_interval: float = 30.0,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self._store: AdapterRegistryStore = (
            store if store is not None else InMemoryAdapterRegistryStore()
        )
        #: The hub's decision and its record of refusals, shared with every door.
        self.admissions = admissions if admissions is not None else Admissions()
        #: The modules admitted in this process, each with its admission and the agreement made
        #: with the instance that registered (D-18 law 1; D-15 T-3, T-4; FB-164). In memory: it
        #: starts empty with the hub, and a module is admitted again, and its agreement made
        #: again, when it registers again (A-25 HS-6); nothing here must outlive the process.
        self._admitted: dict[str, Admission] = {}
        #: The modules whose admission in this process ended at their goodbye (FB-459): known,
        #: stopped, and not admitted until they register again. In memory, as the admissions are.
        self._admitted_before: set[str] = set()
        self._interval = health_persist_interval
        self._now = now or (lambda: datetime.now(UTC))
        self._adapters: dict[str, AdapterManifest] = {}
        self._health: dict[str, AdapterHealth] = {}
        self._state: dict[str, AdapterState] = {}
        self._registered_at: dict[str, datetime] = {}
        self._dirty: set[str] = set()
        self._last_persisted: dict[str, tuple[datetime, str]] = {}
        self.loaded = 0
        self.persisted = 0
        self.persist_failures = 0
        self.batches_logged = 0

    # -- cache API (synchronous, unchanged contract) ---------------------------

    def register(self, admission: Admission) -> None:
        """Put an admitted module in the registry: only an admission puts one there."""
        if not isinstance(admission, Admission):
            msg = f"only an admission registers a module, not a {type(admission).__name__}"
            raise TypeError(msg)
        manifest = admission.manifest
        self._admitted[manifest.adapter_id] = admission
        self._admitted_before.discard(manifest.adapter_id)
        self._adapters[manifest.adapter_id] = manifest
        self._state[manifest.adapter_id] = AdapterState.REGISTERED
        self._health[manifest.adapter_id] = AdapterHealth(
            adapter_id=manifest.adapter_id,
            state=AdapterState.REGISTERED,
        )
        self._registered_at.setdefault(manifest.adapter_id, self._now())
        self._dirty.add(manifest.adapter_id)

    def list_all(self) -> list[AdapterListItem]:
        items = []
        for aid, manifest in self._adapters.items():
            health = self._health.get(aid)
            admission = self._admitted.get(aid)
            items.append(
                AdapterListItem(
                    adapter_id=aid,
                    name=manifest.name,
                    state=self._state.get(aid, AdapterState.REGISTERED).value,
                    records_collected=health.records_collected if health else 0,
                    admitted=admission is not None,
                    instance_id=admission.agreement.instance_id if admission else None,
                    release=admission.agreement.release if admission else None,
                )
            )
        return items

    def get_health(self, adapter_id: str) -> AdapterHealth | None:
        """The module's health. For an id this registry does not know, a refusal lives only in
        the bounded admission record, and its health is built from that record while the
        record holds it (FB-256); otherwise there is none."""
        health = self._health.get(adapter_id)
        if health is None and adapter_id not in self._adapters:
            return self.admissions.health_of(adapter_id)
        admission = self._admitted.get(adapter_id)
        if health is not None and admission is not None:
            # the agreement of the admission in this process, as it stands now (FB-164)
            return health.model_copy(update={"agreement": admission.agreement.describe()})
        return health

    def update_health(self, adapter_id: str, health: AdapterHealth) -> None:
        self._health[adapter_id] = health
        self._state[adapter_id] = health.state
        self._dirty.add(adapter_id)

    def get_manifest(self, adapter_id: str) -> AdapterManifest | None:
        """The manifest shown for the module: admitted, or put back at start. It grants nothing:
        what grants is :meth:`admission`."""
        return self._adapters.get(adapter_id)

    def admission(self, adapter_id: str) -> Admission | None:
        """The module's admission in this process, or None."""
        return self._admitted.get(adapter_id)

    def admitted_manifest(self, adapter_id: str) -> AdapterManifest | None:
        """The manifest the module was admitted with in this process, or None."""
        admission = self._admitted.get(adapter_id)
        return admission.manifest if admission is not None else None

    def require_admitted(self, adapter_id: str, door: str) -> Admission:
        """The module's admission, or :class:`AdmissionRefused` as ``not-admitted``, recorded.

        For the doors that do not register a module: records, a pull, a subscription or a write
        for a module the hub has not admitted since it started (D-18 AD-2, §12).
        """
        admission = self._admitted.get(adapter_id)
        if admission is not None:
            return admission
        if adapter_id in self._admitted_before:
            # its goodbye ended its admission with its session (FB-459)
            known = ": it said goodbye, and grants nothing until it registers again"
        elif adapter_id in self._adapters:
            known = (
                " since it started: it is known from before this start and grants nothing until "
                "it registers again"
            )
        else:
            known = " since it started: it has not registered"
        # the id as the hub shows it: short and ASCII, whatever was sent (FB-256)
        refused = AdmissionRefused(
            NOT_ADMITTED,
            f"{shown_id(adapter_id)} is not admitted by this hub{known}",
            adapter_id=adapter_id,
            door=door,
        )
        self.admissions.note(refused)
        raise refused

    @property
    def store(self) -> AdapterRegistryStore:
        return self._store

    # -- durable API --------------------------------------------------------------

    async def registered(self, admission: Admission) -> None:
        """Register and persist at once (the Register RPC)."""
        self.register(admission)
        await self._persist(admission.adapter_id)

    def said_goodbye(self, admission: Admission) -> None:
        """The module's goodbye ended the session ``admission`` opened (D-15 T-8, FB-459): the
        admission ends with it, and the asking doors refuse the module ``not-admitted`` until it
        registers again, as after the hub's restart. The module stays in the registry, stopped;
        the hub tells its health next. An admission made since by a newer Register is kept."""
        adapter_id = admission.adapter_id
        if self._admitted.get(adapter_id) is admission:
            del self._admitted[adapter_id]
            self._admitted_before.add(adapter_id)
            self._state[adapter_id] = AdapterState.STOPPED
            self._dirty.add(adapter_id)

    async def refused(self, refused: AdmissionRefused, health: AdapterHealth) -> None:
        """Show an admission refusal on a module's health, where it may be shown (FB-256).

        Only for a module this registry knows and has not admitted in this process: one put
        back from its store at start. A refusal never changes the health or the state of a
        module admitted in this process (a stranger refused under its id is no news of the
        module), and an id the registry does not know is kept nowhere but the bounded
        admission record: :meth:`get_health` reads it there.
        """
        adapter_id = refused.adapter_id
        if adapter_id in self._admitted or adapter_id not in self._adapters:
            return
        await self.health_reported(adapter_id, health)

    async def health_reported(self, adapter_id: str, health: AdapterHealth) -> None:
        """Heartbeat: cache now, persist on state change or every interval."""
        self.update_health(adapter_id, health)
        if adapter_id not in self._adapters:
            return
        last = self._last_persisted.get(adapter_id)
        due = (
            last is None
            or last[1] != health.state.value
            or (self._now() - last[0]).total_seconds() >= self._interval
        )
        if due:
            await self._persist(adapter_id)

    async def log_batch(self, adapter_id: str, session_id: str, outcome: IngestOutcome) -> None:
        """One ``records_log`` row per ingested batch."""
        batch = IngestBatchRow(
            adapter_id=adapter_id,
            session_id=session_id,
            batch_size=outcome.received,
            accepted=outcome.accepted,
            rejected=outcome.rejected,
            persisted=outcome.persisted,
            failed=outcome.failed,
            errors=list(outcome.errors)[:20],
            ingested_at=self._now(),
        )
        try:
            await self._store.log_batch(batch)
            self.batches_logged += 1
        except Exception:
            self.persist_failures += 1
            logger.exception("Could not log ingest batch for %s", adapter_id)

    async def ingest_log(self, adapter_id: str | None = None, *, limit: int = 100) -> list[dict]:
        """The ingest log, newest first. Each row names what its batch came under: a session's
        label, or a pull's name (``backfill``, ``collect``, ``subscription:<id>``). A row
        stored before FB-459 holds the id of a session that has ended: it is shown as its
        label, computed here, never as it was stored."""
        rows = await self._store.list_batches(adapter_id, limit=limit)
        return [{**row.to_dict(), "session_id": _shown(row.session_id)} for row in rows]

    async def load(self) -> int:
        """Fill the cache from the store; cached entries win over stored ones.

        What is put back is shown and admits nothing: its module is not admitted until it
        registers in this process (D-18 §12).
        """
        try:
            rows = await self._store.list_adapters()
        except Exception:
            self.persist_failures += 1
            logger.exception("Could not load the adapter registry")
            return 0
        loaded = 0
        for row in rows:
            if row.adapter_id in self._adapters:
                continue
            try:
                manifest = AdapterManifest.model_validate(row.manifest)
            except Exception:
                logger.warning("Stored manifest for %s is not loadable; skipped", row.adapter_id)
                continue
            self._adapters[row.adapter_id] = manifest
            try:
                state = AdapterState(row.state)
            except ValueError:
                state = AdapterState.REGISTERED
            health = None
            if row.health:
                try:
                    health = AdapterHealth.model_validate(row.health)
                except Exception:
                    health = None
            # A refusal this process gave the module wins over what is stored: a hosted module
            # refused at mount is refused before the store is read (FB-256).
            held = self.admissions.health_of(row.adapter_id)
            self._state[row.adapter_id] = held.state if held is not None else state
            self._health[row.adapter_id] = (
                held or health or AdapterHealth(adapter_id=row.adapter_id, state=state)
            )
            self._registered_at[row.adapter_id] = row.registered_at
            self._last_persisted[row.adapter_id] = (
                row.last_health_at or row.registered_at,
                state.value,
            )
            loaded += 1
        self.loaded = loaded
        if loaded:
            logger.info("Adapter registry: %d adapter(s) restored from the store", loaded)
        return loaded

    async def flush(self) -> int:
        """Persist everything registered or updated since the last persist."""
        count = 0
        for adapter_id in sorted(self._dirty):
            await self._persist(adapter_id)
            count += 1
        return count

    async def _persist(self, adapter_id: str) -> None:
        manifest = self._adapters.get(adapter_id)
        if manifest is None:
            self._dirty.discard(adapter_id)
            return
        health = self._health.get(adapter_id)
        state = self._state.get(adapter_id, AdapterState.REGISTERED)
        row = AdapterRow(
            adapter_id=adapter_id,
            name=manifest.name,
            version=manifest.version,
            type=manifest.type,
            tier=manifest.tier.value if hasattr(manifest.tier, "value") else str(manifest.tier),
            protocol=manifest.protocol,
            state=state.value,
            manifest=manifest.model_dump(mode="json"),
            health=health.model_dump(mode="json") if health is not None else None,
            registered_at=self._registered_at.get(adapter_id, self._now()),
            last_health_at=health.last_check if health is not None else None,
        )
        try:
            await self._store.save_adapter(row)
        except Exception:
            self.persist_failures += 1
            logger.exception("Could not persist adapter %s", adapter_id)
            return
        self.persisted += 1
        self._dirty.discard(adapter_id)
        self._last_persisted[adapter_id] = (self._now(), state.value)

    def describe(self) -> dict[str, Any]:
        return {
            "store": type(self._store).__name__,
            "adapters": len(self._adapters),
            "admitted": len(self._admitted),
            "restored": self.loaded,
            "persisted": self.persisted,
            "persist_failures": self.persist_failures,
            "batches_logged": self.batches_logged,
            "pending": len(self._dirty),
        }


def _shown(stored: str) -> str:
    """What the ingest log shows of what a batch came under: a label or a pull's name as it is,
    anything else (a session id stored before FB-459) as its label."""
    from forge_hub.link.spoke_pull import is_pull

    if not stored or is_label(stored) or is_pull(stored):
        return stored
    return label(stored)
