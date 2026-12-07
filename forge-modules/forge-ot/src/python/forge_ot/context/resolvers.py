"""Context: where a tag's value belongs, and what was going on there.

Where a value belongs is declared, never read from the shape of a tag path (FB-375):

    the machine and the area  by the tag itself (``BaseTag.equipment_id``, ``BaseTag.area``)
    the site                  by the module's configuration (``OTControlConfig.site``)

What changes with production is resolved live for the tag's area:

    BatchContextResolver   area -> (batch_id, lot_id, recipe_id)
    OperatingModeResolver  area -> operating mode

The EnrichmentPipeline puts them together into an EnrichmentContext for the record
builder. A tag that declares no machine or no area never reaches it: its definition is
refused when it is loaded, with its cause (``tag_engine.persistence``).
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, Field

if TYPE_CHECKING:
    from forge_ot.tag_engine.models import BaseTag

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Enrichment context — output of the full pipeline
# ---------------------------------------------------------------------------


class EnrichmentContext(BaseModel):
    """Complete operational context resolved for a tag value.

    This is the intermediate representation between raw resolution
    and the final RecordContext. The record builder maps this into
    the ContextualRecord.
    """

    site: str | None = None
    area: str | None = None
    equipment_id: str | None = None
    batch_id: str | None = None
    lot_id: str | None = None
    recipe_id: str | None = None
    operating_mode: str | None = None
    shift_id: str | None = None
    operator_id: str | None = None
    extra: dict[str, Any] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# Batch/Recipe Context Resolver (2A.4.3)
# ---------------------------------------------------------------------------


class BatchContext(BaseModel):
    """Batch/recipe context for an area or equipment."""

    batch_id: str | None = None
    lot_id: str | None = None
    recipe_id: str | None = None


class BatchContextResolver:
    """Resolves current batch/recipe context for an area.

    In production, this queries MES for active production orders.
    For now, it uses a configurable static mapping (populated by
    MES webhook or periodic poll).

    The resolver is area-keyed: each area can have one active batch.
    """

    def __init__(self) -> None:
        # area → BatchContext (updated by MES events or polling)
        self._active_batches: dict[str, BatchContext] = {}

    def set_active_batch(
        self,
        area: str,
        batch_id: str | None = None,
        lot_id: str | None = None,
        recipe_id: str | None = None,
    ) -> None:
        """Update the active batch for an area (called by MES integration)."""
        self._active_batches[area] = BatchContext(
            batch_id=batch_id,
            lot_id=lot_id,
            recipe_id=recipe_id,
        )

    def clear_active_batch(self, area: str) -> None:
        """Clear the active batch for an area (batch completed/cancelled)."""
        self._active_batches.pop(area, None)

    def resolve(self, area: str | None) -> BatchContext:
        """Get the current batch context for an area."""
        if area and area in self._active_batches:
            return self._active_batches[area]
        return BatchContext()

    @property
    def active_areas(self) -> list[str]:
        """List areas with active batches."""
        return list(self._active_batches.keys())


# ---------------------------------------------------------------------------
# Operating Mode Resolver (2A.4.5)
# ---------------------------------------------------------------------------


class OperatingModeResolver:
    """Resolves current operating mode for an area or equipment.

    Operating modes per ISA-88/95:
        PRODUCTION  — normal manufacturing
        CIP         — clean-in-place cycle
        IDLE        — equipment available but not producing
        STARTUP     — transition to production
        SHUTDOWN    — transition to idle
        MAINTENANCE — planned maintenance
        ERROR       — faulted state

    Mode can come from:
        1. A dedicated PLC tag (e.g., Area/OperatingMode)
        2. MES status (via BatchContextResolver or direct query)
        3. Manual override

    The resolver uses a priority-based source: PLC tag > MES > manual.
    """

    def __init__(self) -> None:
        # area → (mode, source, timestamp)
        self._modes: dict[str, tuple[str, str, datetime]] = {}

    def set_mode(
        self,
        area: str,
        mode: str,
        source: str = "manual",
    ) -> None:
        """Update the operating mode for an area.

        Args:
            area: Area name
            mode: Operating mode string (PRODUCTION, CIP, IDLE, etc.)
            source: Where this mode came from (plc, mes, manual)
        """
        self._modes[area] = (mode.upper(), source, datetime.now(UTC))

    def resolve(self, area: str | None) -> str | None:
        """Get current operating mode for an area."""
        if area and area in self._modes:
            return self._modes[area][0]
        return None

    def get_mode_detail(self, area: str) -> dict[str, Any] | None:
        """Get mode with metadata (source and timestamp)."""
        if area in self._modes:
            mode, source, ts = self._modes[area]
            return {"mode": mode, "source": source, "since": ts.isoformat()}
        return None


# ---------------------------------------------------------------------------
# Enrichment Pipeline (2A.4.6 orchestration)
# ---------------------------------------------------------------------------


class EnrichmentPipeline:
    """Gives a tag's value its context.

    The machine and the area are what the tag declares, and the site is what the module's
    configuration declares (FB-375). Nothing is read from the shape of the tag's path. The
    batch and the operating mode change with production, so they are resolved live for the
    tag's area at every call.
    """

    def __init__(
        self,
        *,
        site: str | None = None,
        batch_resolver: BatchContextResolver | None = None,
        mode_resolver: OperatingModeResolver | None = None,
    ) -> None:
        self._site = site
        self._batch = batch_resolver or BatchContextResolver()
        self._mode = mode_resolver or OperatingModeResolver()

    @property
    def site(self) -> str | None:
        """The site the module's configuration declares, or None before it is configured."""
        return self._site

    @property
    def batch_resolver(self) -> BatchContextResolver:
        return self._batch

    @property
    def mode_resolver(self) -> OperatingModeResolver:
        return self._mode

    def at_site(self, site: str) -> EnrichmentPipeline:
        """The same pipeline for the site a configuration declares."""
        return EnrichmentPipeline(site=site, batch_resolver=self._batch, mode_resolver=self._mode)

    def enrich(self, tag: BaseTag) -> EnrichmentContext:
        """The context of a value of ``tag``, as declared and as production stands now."""
        area = tag.area or None
        batch_ctx = self._batch.resolve(area)
        return EnrichmentContext(
            site=self._site,
            area=area,
            equipment_id=tag.equipment_id or None,
            batch_id=batch_ctx.batch_id,
            lot_id=batch_ctx.lot_id,
            recipe_id=batch_ctx.recipe_id,
            operating_mode=self._mode.resolve(area),
        )
