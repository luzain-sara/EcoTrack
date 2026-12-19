"""Collection-request intake and assignment approval.

Member 3's contract (create / approve without body / callback) is preserved. In Phase 2 there is
NO recommendation engine: create stores the request as OPEN with `recommended_truck: null` and
`routing_method: null` ("not evaluated yet"), which is different from NO_TRUCK_AVAILABLE.
Capacity is only ever reserved by approval (fleet_approve_assignment).
"""
from typing import Any

from fastapi import APIRouter, Body, Depends, Query
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError

from app.db import get_db
from app.fleet import repository as repo
from app.fleet import rpc
from app.fleet.constants import SERIOUS_INCIDENT_CATEGORIES
from app.fleet.deps import Caller, admin_or_integration
from app.fleet.domain import default_estimate_kg
from app.fleet.errors import FleetError
from app.fleet.schemas import ApproveBody, CancelBody, DispatchRequestCreate, DispatchRequestResponse
from app.fleet.settings import get_fleet_settings

router = APIRouter(prefix="/dispatch", tags=["dispatch"])
caller_dep = admin_or_integration("complaints", "bins")

STATUS_FILTERS = {"OPEN", "PENDING_APPROVAL", "NO_TRUCK_AVAILABLE", "ASSIGNED", "IN_PROGRESS", "COLLECTED", "CANCELLED"}


def _actor(caller: Caller) -> tuple[str | None, str]:
    return (caller.user.id, "USER") if caller.kind == "USER" else (None, "INTEGRATION")


STAFF_CANCELLABLE = frozenset({"SMART_BIN", "DRIVER_ASSISTANCE"})


def _allowed(caller: Caller, source_type: str) -> bool:
    """Creation: admin JWTs may create SMART_BIN requests only; complaints come from Member 3's key."""
    if caller.kind == "USER":
        return source_type == "SMART_BIN"
    return caller.integration.may_use_source(source_type)


def _scoped_request(db, caller: Caller, request_id: str) -> dict:
    row = repo.get_request_by_public_id(db, request_id)
    if caller.kind == "INTEGRATION" and not caller.integration.may_use_source(row["source_type"]):
        raise FleetError(404, "REQUEST_NOT_FOUND", "Request not found")      # never reveal other sources' ids
    return row


@router.post("/requests", response_model=DispatchRequestResponse)
def create_request(payload: dict[str, Any] = Body(...), caller: Caller = Depends(caller_dep), db=Depends(get_db)):
    category = payload.get("category")
    if isinstance(category, str) and category.strip().upper() in SERIOUS_INCIDENT_CATEGORIES:
        raise FleetError(422, "SERIOUS_INCIDENT_NOT_DISPATCHABLE",
                         "Serious incidents are never dispatched as waste collections")
    try:
        body = DispatchRequestCreate.model_validate(payload)
    except ValidationError as error:
        raise RequestValidationError(error.errors(include_url=False, include_context=False)) from None
    if not _allowed(caller, body.source):
        raise FleetError(403, "SOURCE_NOT_ALLOWED", "This caller may not create requests for this source")

    provided = body.estimated_quantity_kg
    _, actor_kind = _actor(caller)
    result = rpc.call(
        db, "fleet_create_request", source=body.source, source_id=body.source_id, reference=body.reference,
        lat=body.latitude, lon=body.longitude, area=body.area, address=body.address, category=body.category,
        priority=body.priority, estimated_kg=provided if provided is not None else default_estimate_kg(body.category),
        estimated_kg_source="PROVIDED" if provided is not None else "CATEGORY_DEFAULT", actor_kind=actor_kind)
    request = result["request"]
    return DispatchRequestResponse(
        request_id=request["request_id"], status=request["status"], is_new=bool(result["is_new"]),
        recommended_truck=None, estimated_quantity_kg=request["estimated_kg"],
        estimated_quantity_source=request["estimated_kg_source"], routing_method=None)


@router.get("/requests")
def list_requests(source: str | None = Query(None, max_length=20), source_id: str | None = Query(None, max_length=64),
                  status: str | None = Query(None, max_length=20), limit: int = Query(50, ge=1, le=100),
                  offset: int = Query(0, ge=0), caller: Caller = Depends(caller_dep), db=Depends(get_db)):
    if status and status not in STATUS_FILTERS:
        raise FleetError(422, "VALIDATION_ERROR", "Unknown status filter")
    query = db.table("fleet_collection_requests").select("*")
    if source:
        query = query.eq("source_type", source)
    if source_id:
        query = query.eq("source_id", source_id)
    if status:
        query = query.eq("status", status)
    if caller.kind == "INTEGRATION":
        query = query.in_("source_type", sorted(caller.integration.allowed_sources))
    rows = query.order("created_at", desc=True).range(offset, offset + limit - 1).execute().data or []
    return [repo.request_view(r) for r in rows]


@router.get("/requests/{request_id}")
def get_request(request_id: str, caller: Caller = Depends(caller_dep), db=Depends(get_db)):
    return repo.request_view(_scoped_request(db, caller, request_id))      # staff may read every source


@router.post("/requests/{request_id}/approve")
def approve_request(request_id: str, body: ApproveBody | None = Body(None), caller: Caller = Depends(caller_dep),
                    db=Depends(get_db)):
    """Member 3 calls this with NO body. Without an explicit truck it uses the truck that was quoted
    (none exists until the Phase 3 recommendation engine), otherwise 409 NO_RECOMMENDATION."""
    row = _scoped_request(db, caller, request_id)
    body = body or ApproveBody()
    code = body.truck_id
    if code is None:
        if not row.get("quoted_truck_id"):
            raise FleetError(409, "NO_RECOMMENDATION", "No truck has been recommended for this request yet")
        trucks = db.table("fleet_trucks").select("truck_code").eq("id", row["quoted_truck_id"]).execute().data or []
        if not trucks:
            raise FleetError(409, "NO_RECOMMENDATION", "The recommended truck no longer exists")
        code = trucks[0]["truck_code"]
    actor, actor_kind = _actor(caller)
    settings = get_fleet_settings()
    asserted = body.approved_by or ('dispatcher' if caller.user else caller.integration.scope)   # no personal names
    result = rpc.call(
        db, "fleet_approve_assignment", request=row["id"], truck_code=code, actor=actor, actor_kind=actor_kind,
        asserted_by=asserted, stale_s=settings.gps_stale_after_seconds, max_active=settings.max_active_assignments)
    return {"request_id": row["public_id"], "status": result["request"]["status"], "truck_id": code,
            "assignment_id": result["assignment"]["id"], "reserved_kg": result["assignment"]["reserved_kg"],
            "idempotent_replay": bool(result.get("idempotent_replay"))}


@router.post("/requests/{request_id}/cancel")
def cancel_request(request_id: str, body: CancelBody, caller: Caller = Depends(caller_dep), db=Depends(get_db)):
    row = _scoped_request(db, caller, request_id)
    if caller.kind == "USER" and row["source_type"] not in STAFF_CANCELLABLE:
        # complaints are cancelled by their owner (Member 3) through its key
        raise FleetError(403, "SOURCE_NOT_ALLOWED", "Cancel complaint requests from the complaint review page")
    actor, actor_kind = _actor(caller)
    result = rpc.call(db, "fleet_cancel_request", request=row["id"], reason=body.reason, actor=actor,
                      actor_kind=actor_kind)
    return {"request_id": row["public_id"], "status": result["request"]["status"], "released_kg": result["released_kg"]}
