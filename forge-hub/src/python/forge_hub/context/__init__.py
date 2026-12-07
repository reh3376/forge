"""forge_hub.context — F21 Context Engine Service.

Public API:
    Equipment, Batch, ModeState — domain models
    ShiftCalendar, Calendars — a site's versioned shift calendar and its reader
    EquipmentStore, BatchStore, ModeStore — storage ABCs
    ContextEnricher — enrichment pipeline
    create_context_app — FastAPI application factory
"""

from forge_hub.context.batch import BatchStore, InMemoryBatchStore
from forge_hub.context.calendar import Calendars, ShiftCalendar
from forge_hub.context.enrichment import ContextEnricher, EnrichmentResult
from forge_hub.context.equipment import (
    EquipmentStore,
    InMemoryEquipmentStore,
    PostgresEquipmentStore,
)
from forge_hub.context.mode import InMemoryModeStore, ModeStore
from forge_hub.context.models import (
    Batch,
    BatchStatus,
    Equipment,
    EquipmentStatus,
    ModeState,
    OperatingMode,
)
from forge_hub.context.service import build_context_router, create_context_app

__all__ = [
    "Batch",
    "BatchStatus",
    "BatchStore",
    "Calendars",
    "ContextEnricher",
    "EnrichmentResult",
    "Equipment",
    "EquipmentStatus",
    "EquipmentStore",
    "InMemoryBatchStore",
    "InMemoryEquipmentStore",
    "InMemoryModeStore",
    "ModeState",
    "ModeStore",
    "OperatingMode",
    "PostgresEquipmentStore",
    "ShiftCalendar",
    "build_context_router",
    "create_context_app",
]
