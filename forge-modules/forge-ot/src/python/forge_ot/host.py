"""Run the OT module inside the hub process (FB-065).

The OT module is not a remote spoke: it needs the hub's ``WriteDispatcher``
to reach the MES and the hub's ingest pipeline for its audit records, so
the hub hosts it. ``create_app`` builds an :class:`OTModuleHost` when
``FORGE_OT_CONTROL_CONFIG`` names a control configuration file:

    FORGE_OT_CONTROL_CONFIG   OTControlConfig JSON (see control/config.py)
    FORGE_OT_TAGS_DIR         optional directory of ``*.tags.json`` definitions
    FORGE_OT_INSTANCE_ID      this running process's instance id, required (FB-164): a name
                              of a-z, 0-9 and inner hyphens; in Kubernetes the pod's name

The host owns the tag registry, the acquisition engine the PLC providers
register on (FB-069) and the adapter, starts them in the app lifespan,
registers the adapter's manifest with the hub registry and mounts the
control and i3X routers under ``/api/v1/ot``.

It presents the agreement at Register (D-15 T-3, T-4; FB-164) from what it holds in process: its
instance id, its own two specs read strictly from its own ``fxts`` folder and verified (their
recorded hashes and its module spec's kind), and the releases its hub holds, by the one reader.
The hub admits it at mount on that agreement, and its link presents the same at every Register.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any

from forge_core.agreement import (
    ModuleSpecs,
    Presentation,
    module_spec_paths,
    raw_presentation,
    read_module_specs,
)
from forge_core.link.grpc_channel import GrpcChannel
from forge_core.link.module_link import ModuleLink, channel_options
from forge_core.releases import ReleaseSource
from forge_ot.adapter import OTModuleAdapter
from forge_ot.control.api import ScopeCheck, create_control_router
from forge_ot.control.runtime import ControlDependencies
from forge_ot.tag_engine.providers.acquisition import AcquisitionEngine
from forge_ot.tag_engine.registry import TagRegistry

if TYPE_CHECKING:
    from fastapi import FastAPI

    from forge_ot.control.runtime import ControlRuntime
    from forge_ot.tag_engine.persistence import TagRefusal

logger = logging.getLogger(__name__)

#: How many refused tag definitions the status shows in full; the count is always whole.
_REFUSALS_SHOWN = 50

CONFIG_ENV = "FORGE_OT_CONTROL_CONFIG"
TAGS_DIR_ENV = "FORGE_OT_TAGS_DIR"
INSTANCE_ENV = "FORGE_OT_INSTANCE_ID"
#: The module's own ``fxts`` folder: forge-modules/forge-ot/fxts (D-17 A-3).
OWN_FXTS = Path(__file__).resolve().parents[3] / "fxts"


class OTModuleHost:
    """Lifecycle wrapper the hub app drives."""

    def __init__(
        self,
        *,
        config_path: str | Path,
        tags_dir: str | Path | None,
        write_dispatcher: Any,
        record_sink: Any | None,
        broker: Any | None = None,
        publisher: Any | None = None,
        registry: TagRegistry | None = None,
        instance_id: str = "",
        releases: ReleaseSource | None = None,
    ) -> None:
        self.config_path = Path(config_path)
        #: This process's instance id, as it was set: the hub's decision checks it at the mount
        #: (``agreement-incomplete`` when it is missing or not a name), and the link presents it.
        self.instance_id = instance_id
        #: The releases this module holds: in process, its hub's.
        self.releases = releases if releases is not None else ReleaseSource()
        self.tags_dir = Path(tags_dir) if tags_dir else None
        self.registry = registry or TagRegistry()
        # Shared by the PLC providers (FB-069) and the i3X namespace listing.
        self.acquisition = AcquisitionEngine()
        self.adapter = OTModuleAdapter(
            self.registry,
            control=ControlDependencies(
                write_dispatcher=write_dispatcher,
                record_sink=record_sink,
                broker=broker,
                publisher=publisher,
                acquisition=self.acquisition,
            ),
        )
        self.tags_loaded = 0
        self.tags_refused: list[TagRefusal] = []
        self.started = False
        # The module's link to its hub (FB-373): made at start, when the hub gives its address.
        self.link: ModuleLink | None = None
        self._link_channel: GrpcChannel | None = None
        self._link_task: asyncio.Task[None] | None = None
        self._not_linked = "the module has not started"

    @property
    def control_runtime(self) -> ControlRuntime | None:
        return self.adapter.control_runtime

    def module_specs(self) -> ModuleSpecs:
        """Its own two specs, read strictly from its own ``fxts`` folder and verified (FB-164).
        Raises ``ModuleSpecsUnreadable`` with the cause."""
        return read_module_specs(*module_spec_paths(OWN_FXTS, self.adapter.manifest.adapter_id))

    def agreement_fields(self) -> dict[str, Any]:
        """The agreement it presents at its mount, as a Register carries it: not checked here,
        the hub's decision checks it."""
        return raw_presentation(
            instance_id=self.instance_id, specs=self.module_specs(), releases=self.releases
        )

    def presentation(self) -> Presentation:
        """What its link presents at every Register: the same agreement, its instance id checked."""
        return Presentation(
            instance_id=self.instance_id, specs=self.module_specs(), releases=self.releases
        )

    async def start(self, *, hub_target: str | None = None, hub_link_tls: bool = False) -> None:
        """Start the module. The hub gives its link address, and says whether that link is TLS.

        With an address the module registers over the link and every record it builds goes
        up through it (A-1, D-12 M-1). With none it runs and sends nothing, and says so. The
        module being unable to link never stops it, or its hub, from starting.
        """
        if self.tags_dir is not None:
            from forge_ot.tag_engine.persistence import load_tags_from_directory

            load = await load_tags_from_directory(self.registry, self.tags_dir)
            self.tags_loaded = load.loaded
            # A definition that was refused is on the module's status and on its health, each
            # with its cause (FB-375): the module is not reading what the site declared.
            self.tags_refused = list(load.refused)
            self.adapter.tags_refused(self.tags_refused)
            logger.info(
                "OT module: %d tag definitions loaded from %s", self.tags_loaded, self.tags_dir
            )
        await self.adapter.configure({"control_config_path": str(self.config_path)})
        # The link is made before the module starts: every record it builds has a link to be
        # offered to, the first values of its controllers included (FB-389 part 2).
        await self._link(hub_target, hub_link_tls)
        try:
            await self.adapter.start()
        except BaseException:
            await self._unlink()
            raise
        self.started = True
        logger.info("OT module started from %s", self.config_path)
        if self.link is None:
            logger.warning("OT module is not linked to its hub: %s", self._not_linked)

    async def _link(self, hub_target: str | None, hub_link_tls: bool) -> None:
        """Make the module's link, or say why there is none. A link that cannot be made
        stops neither the module nor its hub."""
        if not hub_target:
            self._not_linked = "the hub gave no link address: its link server is not running"
        elif hub_link_tls:
            # The hub's own settings for calling modules back (FORGE_SPOKE_TLS_*) are not this
            # link's, and the hosted module has no certificate of its own until machine
            # identity is built (D-21 step 2, FB-385). It says so; it does not guess.
            self._not_linked = (
                "the hub's link server uses TLS and the hosted module has no certificate "
                "for it: machine identity is not built (D-21, FB-385)"
            )
        else:
            try:
                await self._link_to(hub_target)
            except Exception as error:
                await self._unlink()
                self._not_linked = f"the link could not be made: {type(error).__name__}: {error}"

    async def _link_to(self, hub_target: str) -> None:
        self._link_channel = GrpcChannel(hub_target, options=channel_options())
        await self._link_channel.connect()
        self.link = ModuleLink(
            self.adapter.manifest, self._link_channel, presenting=self.presentation()
        )
        self.adapter.send_records_to(self.link.offer)
        self._link_task = asyncio.create_task(self.link.run(), name="forge-ot-hub-link")
        self._link_task.add_done_callback(self._link_ended)
        logger.info("OT module links to its hub at %s", hub_target)

    async def _unlink(self) -> None:
        """End the link's task and channel. What the link still held stays on its status."""
        self.adapter.send_records_to(None)
        if self._link_task is not None:
            self._link_task.cancel()
            await asyncio.gather(self._link_task, return_exceptions=True)
            self._link_task = None
        if self._link_channel is not None:
            with contextlib.suppress(Exception):
                await self._link_channel.close()
            self._link_channel = None

    def _link_ended(self, task: asyncio.Task[None]) -> None:
        """The link's one task must not end in silence: its end is on the status."""
        if task.cancelled():
            return
        error = task.exception()
        if error is not None:
            self._not_linked = f"the link stopped: {type(error).__name__}: {error}"
            logger.error("OT module: %s", self._not_linked, exc_info=error)
        elif self.link is not None and self.link.status()["waits_for_operator"]:
            # the hub refused the module's admission: the link tried no more (D-18 AD-8)
            self._not_linked = (
                f"the hub refused the module ({self.link.status()['last_failure']}); it waits "
                "for an operator"
            )
            logger.error("OT module: %s", self._not_linked)

    async def stop(self) -> None:
        if not self.started:
            return
        # The module stops building records first, so every record it built has been offered
        # to the link. Then the link lets what waits go up for a moment and says goodbye.
        await self.adapter.stop()
        if self.link is not None:
            await self.link.close()
        await self._unlink()
        self.started = False
        logger.info("OT module stopped")

    def mount(self, app: FastAPI, *, require_scope: ScopeCheck) -> None:
        """Mount the control API (and i3X browse) on the hub app."""
        app.include_router(
            create_control_router(lambda: self.adapter.control_runtime, require_scope=require_scope)
        )
        try:
            from forge_ot.i3x.router import create_i3x_router
            from forge_ot.tag_engine.builtin_templates import create_builtin_registry

            app.include_router(
                create_i3x_router(
                    registry=self.registry,
                    template_registry=create_builtin_registry(),
                    acquisition_engine=self.acquisition,
                    time_of=self.adapter.time_of,
                )
            )
        except Exception:  # pragma: no cover — browse API is optional
            logger.exception("i3X browse router not mounted")
        app.state.ot_module = self

    def status(self) -> dict[str, Any]:
        runtime = self.adapter.control_runtime
        return {
            "started": self.started,
            "instance_id": self.instance_id,
            "config_path": str(self.config_path),
            "tags_dir": str(self.tags_dir) if self.tags_dir else None,
            "tags_loaded": self.tags_loaded,
            # every tag definition that was not loaded, with its cause; the first of them in
            # full, since a site's whole tag file can be wrong at once
            "tags_refused": {
                "count": len(self.tags_refused),
                "first": [refusal.describe() for refusal in self.tags_refused[:_REFUSALS_SHOWN]],
            },
            "adapter_state": self.adapter.state.value,
            # values stored as not reliable for sequence, and values let go before the next
            # reading of their clock, by cause (FB-389; the alert and the issue are FB-420)
            "not_reliable": dict(self.adapter.not_reliable),
            "released_early": dict(self.adapter.released_early),
            "control": runtime.status() if runtime is not None else None,
            "hub_link": self._link_status(),
        }

    def _link_status(self) -> dict[str, Any]:
        """The link to the hub as it stands; a module that is not linked says why."""
        if self.link is None:
            return {"state": "not linked", "cause": self._not_linked}
        status = self.link.status()
        if (
            self._link_task is not None
            and self._link_task.done()
            and status["state"] != "closed"
            and not status["waits_for_operator"]  # refused: the link's own state says it
        ):
            status.update(state="stopped", cause=self._not_linked)
        return status
