"""Context enrichment pipeline.

Takes a ContextualRecord with partial context and fills in missing
fields by cross-referencing the equipment registry, batch tracker,
and operating mode state.

Pipeline steps (executed in order):
    1. Validate required fields via ContextFieldRegistry
    2. Resolve equipment hierarchy (site, area from equipment_id)
    3. Attach active batch/lot context
    4. Detect operating mode

A shift is not filled in: ``forge_hub.context.calendar`` works it out on request (FB-375).

Supports both real-time enrichment (called by adapters at ingestion)
and query-time enrichment (retrospective context for historical data).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from forge_hub.context.mode import infer_mode

if TYPE_CHECKING:
    from forge_core.models.contextual_record import RecordContext
    from forge_hub.context.batch import BatchStore
    from forge_hub.context.equipment import EquipmentStore
    from forge_hub.context.mode import ModeStore

logger = logging.getLogger(__name__)


@dataclass
class EnrichmentResult:
    """Result of context enrichment."""

    context: RecordContext
    fields_added: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


class ContextEnricher:
    """Pipeline that enriches a RecordContext with missing fields.

    Parameters
    ----------
    equipment_store:
        Equipment registry for hierarchy lookups.
    batch_store:
        Batch tracker for active production run lookups.
    mode_store:
        Operating mode state store.
    """

    def __init__(
        self,
        equipment_store: EquipmentStore,
        batch_store: BatchStore,
        mode_store: ModeStore,
    ) -> None:
        self._equipment = equipment_store
        self._batches = batch_store
        self._modes = mode_store

    async def enrich(self, context: RecordContext) -> EnrichmentResult:
        """Enrich *context* by filling in missing fields (it is changed in place).

        A shift is not among them (FB-375): it is worked out from a value's time, its margin
        and a version of the site's calendar when it is asked for, and never stored.
        """
        added: list[str] = []
        warnings: list[str] = []

        # 1. Equipment hierarchy
        if context.equipment_id:
            eq = await self._equipment.get(context.equipment_id)
            if eq:
                if not context.site:
                    context.site = eq.site
                    added.append("site")
                if not context.area and eq.area:
                    context.area = eq.area
                    added.append("area")
            else:
                warnings.append(f"Equipment '{context.equipment_id}' not found in registry")

        # 2. Batch / lot
        if context.equipment_id and not context.batch_id:
            batch = await self._batches.get_active_for_equipment(context.equipment_id)
            if batch:
                context.batch_id = batch.batch_id
                added.append("batch_id")
                if not context.lot_id and batch.lot_id:
                    context.lot_id = batch.lot_id
                    added.append("lot_id")
                if not context.recipe_id and batch.recipe_id:
                    context.recipe_id = batch.recipe_id
                    added.append("recipe_id")

        # A shift is not filled in (FB-375): it is worked out from a value's time, its
        # margin and a version of the site's calendar when it is asked for
        # (``forge_hub.context.calendar``), and is never stored on a record.

        # 4. Operating mode
        if context.equipment_id and not context.operating_mode:
            mode_state = await self._modes.get_mode(context.equipment_id)
            if mode_state:
                context.operating_mode = mode_state.mode.value
                added.append("operating_mode")
            else:
                # Infer from batch state + equipment status
                eq = await self._equipment.get(context.equipment_id)
                batch = await self._batches.get_active_for_equipment(context.equipment_id)
                eq_status = eq.status.value if eq else "active"
                inferred = infer_mode(
                    batch_active=batch is not None,
                    equipment_status=eq_status,
                )
                context.operating_mode = inferred.value
                added.append("operating_mode")

        if added:
            logger.debug(
                "Enriched context for equipment=%s: +%s",
                context.equipment_id,
                ", ".join(added),
            )

        return EnrichmentResult(
            context=context,
            fields_added=added,
            warnings=warnings,
        )
