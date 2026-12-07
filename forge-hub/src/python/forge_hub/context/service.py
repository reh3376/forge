"""forge-context FastAPI service — Context Engine REST API.

``build_context_router`` builds the routes once; the hub app includes them
(FB-001) and ``create_context_app`` wraps the same router as a standalone
service.  Routes that change state (equipment, batches, modes) take the
``write_dependencies`` the caller passes — the hub passes its
``context:write`` scope check, the standalone app passes none.

Endpoints:
    POST   /v1/context/enrich              — Enrich a record's context
    POST   /v1/context/equipment           — Register equipment
    GET    /v1/context/equipment           — List equipment by site
    GET    /v1/context/equipment/{id}      — Get equipment by ID
    DELETE /v1/context/equipment/{id}      — Delete equipment
    GET    /v1/context/equipment/{id}/children — Get child equipment
    POST   /v1/context/batches             — Register a batch
    GET    /v1/context/batches/active       — List active batches
    POST   /v1/context/batches/{id}/complete — Complete a batch
    POST   /v1/context/modes               — Set equipment mode
    GET    /v1/context/modes/{equipment_id} — Get equipment mode
    POST   /v1/context/shifts/resolve       — The shift an instant falls in, by the site's calendar
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, FastAPI, HTTPException, Query
from pydantic import AliasChoices, AwareDatetime, BaseModel, Field

from forge_core.models.contextual_record import RecordContext
from forge_hub.context.batch import BatchStore, InMemoryBatchStore
from forge_hub.context.calendar import Calendars, NoCalendarError, NotCoveredError, ShiftInstance
from forge_hub.context.enrichment import ContextEnricher
from forge_hub.context.equipment import EquipmentStore, InMemoryEquipmentStore
from forge_hub.context.mode import InMemoryModeStore, ModeStore
from forge_hub.context.models import (
    Batch,
    Equipment,
    EquipmentStatus,
    ModeState,
    OperatingMode,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

# ---------------------------------------------------------------------------
# Request / Response models
# ---------------------------------------------------------------------------


class EnrichRequest(BaseModel):
    """Request to enrich a record's context."""

    equipment_id: str | None = None
    area: str | None = None
    site: str | None = None
    batch_id: str | None = None
    lot_id: str | None = None
    recipe_id: str | None = None
    operating_mode: str | None = None
    shift_id: str | None = Field(default=None, validation_alias=AliasChoices("shift_id", "shift"))
    operator_id: str | None = None
    event_type: str | None = None
    event_timestamp: datetime | None = None
    work_order_id: str | None = None
    extra: dict[str, Any] = Field(default_factory=dict)


class EnrichResponse(BaseModel):
    """Response from context enrichment."""

    equipment_id: str | None = None
    area: str | None = None
    site: str | None = None
    batch_id: str | None = None
    lot_id: str | None = None
    recipe_id: str | None = None
    operating_mode: str | None = None
    shift_id: str | None = None
    operator_id: str | None = None
    event_type: str | None = None
    event_timestamp: datetime | None = None
    work_order_id: str | None = None
    extra: dict[str, Any] = Field(default_factory=dict)
    fields_added: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class EquipmentRequest(BaseModel):
    """Request to register equipment."""

    equipment_id: str
    name: str
    site: str
    area: str = ""
    parent_id: str | None = None
    equipment_type: str = ""
    status: EquipmentStatus = EquipmentStatus.ACTIVE
    attributes: dict[str, Any] = Field(default_factory=dict)


class EquipmentResponse(BaseModel):
    """Equipment response."""

    equipment_id: str
    name: str
    site: str
    area: str
    parent_id: str | None
    equipment_type: str
    status: str
    attributes: dict[str, Any]
    created_at: datetime
    updated_at: datetime


class BatchRequest(BaseModel):
    """Request to register a batch."""

    batch_id: str
    equipment_id: str
    recipe_id: str = ""
    lot_id: str = ""
    material_ids: list[str] = Field(default_factory=list)
    attributes: dict[str, Any] = Field(default_factory=dict)


class BatchResponse(BaseModel):
    """Batch response."""

    batch_id: str
    equipment_id: str
    recipe_id: str
    lot_id: str
    status: str
    started_at: datetime
    ended_at: datetime | None
    material_ids: list[str]


class ModeRequest(BaseModel):
    """Request to set equipment operating mode."""

    equipment_id: str
    mode: OperatingMode
    source: str = "manual"


class ModeResponse(BaseModel):
    """Operating mode response."""

    equipment_id: str
    mode: str
    since: datetime
    source: str


class ShiftResolveRequest(BaseModel):
    """Which shift does an instant fall in, by a site's calendar (FB-375)?"""

    #: the instant, with its zone; one without a zone is refused, never guessed (one clock)
    at: AwareDatetime
    #: how far the instant may lie from ``at``, either way: a record's
    #: ``source_uncertainty_seconds``
    margin_seconds: float = Field(default=0.0, ge=0.0, allow_inf_nan=False)
    #: the site; may be left out when the hub holds the calendar of one site
    site: str | None = None
    #: the calendar version; the newest when left out
    version: int | None = Field(default=None, ge=1)


class ShiftOut(BaseModel):
    """One shift on one date."""

    name: str
    date: date
    start: datetime
    end: datetime


class ShiftResolveResponse(BaseModel):
    """The shift of an instant, and the calendar version that says so.

    ``certain`` with a ``shift``: the whole margin lies in that shift. ``certain`` with no
    shift: the calendar plans none in the margin. Not ``certain``: the margin touches each
    of ``candidates`` and, when ``none_planned`` is set, a time with no shift.
    """

    site: str
    calendar_version: int
    calendar_hash: str
    at: datetime
    margin_seconds: float
    certain: bool
    shift: ShiftOut | None
    candidates: list[ShiftOut]
    none_planned: bool


def _shift_out(instance: ShiftInstance) -> ShiftOut:
    return ShiftOut(name=instance.name, date=instance.date, start=instance.start, end=instance.end)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _equipment_to_response(e: Equipment) -> EquipmentResponse:
    return EquipmentResponse(
        equipment_id=e.equipment_id,
        name=e.name,
        site=e.site,
        area=e.area,
        parent_id=e.parent_id,
        equipment_type=e.equipment_type,
        status=e.status.value,
        attributes=e.attributes,
        created_at=e.created_at,
        updated_at=e.updated_at,
    )


def _batch_to_response(b: Batch) -> BatchResponse:
    return BatchResponse(
        batch_id=b.batch_id,
        equipment_id=b.equipment_id,
        recipe_id=b.recipe_id,
        lot_id=b.lot_id,
        status=b.status.value,
        started_at=b.started_at,
        ended_at=b.ended_at,
        material_ids=b.material_ids,
    )


# ---------------------------------------------------------------------------
# Router and app factories
# ---------------------------------------------------------------------------


def build_context_router(
    equipment_store: EquipmentStore | None = None,
    batch_store: BatchStore | None = None,
    mode_store: ModeStore | None = None,
    calendars: Calendars | None = None,
    *,
    write_dependencies: Sequence[Any] | None = None,
) -> APIRouter:
    """Build the Context Engine routes over the given stores.

    ``write_dependencies`` (FastAPI ``Depends(...)`` objects) guard every
    route that changes state; ``enrich`` and ``shifts/resolve`` only compute
    and stay open to any authenticated caller. ``calendars`` are the shift
    calendars the hub holds; with none, ``shifts/resolve`` says why it cannot answer.
    """
    _equipment: EquipmentStore = equipment_store or InMemoryEquipmentStore()
    _batches: BatchStore = batch_store or InMemoryBatchStore()
    _modes: ModeStore = mode_store or InMemoryModeStore()
    _calendars: Calendars = calendars if calendars is not None else Calendars()
    write = list(write_dependencies or ())

    _enricher = ContextEnricher(_equipment, _batches, _modes)

    router = APIRouter(tags=["context"])

    # -- Enrich --------------------------------------------------------------

    @router.post("/v1/context/enrich", response_model=EnrichResponse)
    async def enrich_context(req: EnrichRequest) -> EnrichResponse:
        context = RecordContext(
            equipment_id=req.equipment_id,
            area=req.area,
            site=req.site,
            batch_id=req.batch_id,
            lot_id=req.lot_id,
            recipe_id=req.recipe_id,
            operating_mode=req.operating_mode,
            shift_id=req.shift_id,
            operator_id=req.operator_id,
            event_type=req.event_type,
            event_timestamp=req.event_timestamp,
            work_order_id=req.work_order_id,
            extra=req.extra,
        )
        result = await _enricher.enrich(context)
        ctx = result.context
        return EnrichResponse(
            equipment_id=ctx.equipment_id,
            area=ctx.area,
            site=ctx.site,
            batch_id=ctx.batch_id,
            lot_id=ctx.lot_id,
            recipe_id=ctx.recipe_id,
            operating_mode=ctx.operating_mode,
            shift_id=ctx.shift_id,
            operator_id=ctx.operator_id,
            event_type=ctx.event_type,
            event_timestamp=ctx.event_timestamp,
            work_order_id=ctx.work_order_id,
            extra=ctx.extra,
            fields_added=result.fields_added,
            warnings=result.warnings,
        )

    # -- Equipment CRUD ------------------------------------------------------

    @router.post(
        "/v1/context/equipment",
        response_model=EquipmentResponse,
        status_code=201,
        dependencies=write,
    )
    async def register_equipment(req: EquipmentRequest) -> EquipmentResponse:
        eq = Equipment(
            equipment_id=req.equipment_id,
            name=req.name,
            site=req.site,
            area=req.area,
            parent_id=req.parent_id,
            equipment_type=req.equipment_type,
            status=EquipmentStatus(req.status),
            attributes=req.attributes,
        )
        await _equipment.save(eq)
        return _equipment_to_response(eq)

    @router.get("/v1/context/equipment", response_model=list[EquipmentResponse])
    async def list_equipment(
        site: str = Query(...),
        area: str | None = Query(None),
    ) -> list[EquipmentResponse]:
        if area:
            results = await _equipment.list_by_area(site, area)
        else:
            results = await _equipment.list_by_site(site)
        return [_equipment_to_response(e) for e in results]

    @router.get(
        "/v1/context/equipment/{equipment_id}/children",
        response_model=list[EquipmentResponse],
    )
    async def get_equipment_children(
        equipment_id: str,
    ) -> list[EquipmentResponse]:
        children = await _equipment.get_children(equipment_id)
        return [_equipment_to_response(c) for c in children]

    @router.get(
        "/v1/context/equipment/{equipment_id}",
        response_model=EquipmentResponse,
    )
    async def get_equipment(equipment_id: str) -> EquipmentResponse:
        eq = await _equipment.get(equipment_id)
        if eq is None:
            raise HTTPException(404, f"Equipment '{equipment_id}' not found")
        return _equipment_to_response(eq)

    @router.delete("/v1/context/equipment/{equipment_id}", status_code=204, dependencies=write)
    async def delete_equipment(equipment_id: str) -> None:
        deleted = await _equipment.delete(equipment_id)
        if not deleted:
            raise HTTPException(404, f"Equipment '{equipment_id}' not found")

    # -- Batch CRUD ----------------------------------------------------------

    @router.post(
        "/v1/context/batches",
        response_model=BatchResponse,
        status_code=201,
        dependencies=write,
    )
    async def register_batch(req: BatchRequest) -> BatchResponse:
        batch = Batch(
            batch_id=req.batch_id,
            equipment_id=req.equipment_id,
            recipe_id=req.recipe_id,
            lot_id=req.lot_id,
            material_ids=req.material_ids,
            attributes=req.attributes,
        )
        await _batches.save(batch)
        return _batch_to_response(batch)

    @router.get("/v1/context/batches/active", response_model=list[BatchResponse])
    async def list_active_batches() -> list[BatchResponse]:
        batches = await _batches.list_active()
        return [_batch_to_response(b) for b in batches]

    @router.post("/v1/context/batches/{batch_id}/complete", status_code=200, dependencies=write)
    async def complete_batch(batch_id: str) -> BatchResponse:
        success = await _batches.complete(batch_id)
        if not success:
            raise HTTPException(404, f"Batch '{batch_id}' not found")
        batch = await _batches.get(batch_id)
        if batch is None:
            raise HTTPException(404, f"Batch '{batch_id}' not found")
        return _batch_to_response(batch)

    # -- Mode ----------------------------------------------------------------

    @router.post(
        "/v1/context/modes",
        response_model=ModeResponse,
        status_code=201,
        dependencies=write,
    )
    async def set_mode(req: ModeRequest) -> ModeResponse:
        state = ModeState(
            equipment_id=req.equipment_id,
            mode=OperatingMode(req.mode),
            source=req.source,
        )
        await _modes.set_mode(state)
        return ModeResponse(
            equipment_id=state.equipment_id,
            mode=state.mode.value,
            since=state.since,
            source=state.source,
        )

    @router.get(
        "/v1/context/modes/{equipment_id}",
        response_model=ModeResponse,
    )
    async def get_mode(equipment_id: str) -> ModeResponse:
        state = await _modes.get_mode(equipment_id)
        if state is None:
            raise HTTPException(404, f"No mode set for equipment '{equipment_id}'")
        return ModeResponse(
            equipment_id=state.equipment_id,
            mode=state.mode.value,
            since=state.since,
            source=state.source,
        )

    # -- Shift ---------------------------------------------------------------

    @router.post(
        "/v1/context/shifts/resolve",
        response_model=ShiftResolveResponse,
    )
    async def resolve_shift_endpoint(
        req: ShiftResolveRequest,
    ) -> ShiftResolveResponse:
        """The shift an instant falls in, worked out from the site's calendar (FB-375).

        Nothing is read from a record and nothing is stored: the answer names the calendar
        version and its hash, so whoever keeps it can say which calendar it came from.
        """
        try:
            calendar = _calendars.get(req.site, req.version)
        except NoCalendarError as error:
            status = 503 if error.missing == "calendar" else 404
            raise HTTPException(status_code=status, detail=str(error)) from error
        try:
            answer = calendar.shift_of(req.at, timedelta(seconds=req.margin_seconds))
        except NotCoveredError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        return ShiftResolveResponse(
            site=calendar.site,
            calendar_version=calendar.version,
            calendar_hash=calendar.hash,
            at=req.at,
            margin_seconds=req.margin_seconds,
            certain=answer.certain,
            shift=_shift_out(answer.shift) if answer.shift is not None else None,
            candidates=[_shift_out(candidate) for candidate in answer.candidates],
            none_planned=answer.none_planned,
        )

    return router


def create_context_app(
    equipment_store: EquipmentStore | None = None,
    batch_store: BatchStore | None = None,
    mode_store: ModeStore | None = None,
    calendars: Calendars | None = None,
) -> FastAPI:
    """Create the Context Engine as a standalone FastAPI application."""
    app = FastAPI(
        title="Forge Context Engine",
        description="F21 — Context Engine Service for Forge",
        version="0.1.0",
    )
    app.include_router(build_context_router(equipment_store, batch_store, mode_store, calendars))
    return app
