"""Collection-request intake and assignment approval.

Member 3's contract (create / approve without body / callback) is preserved.

Phase 3: creating (or re-posting) an open request computes a recommendation (eligibility -> routing ->
ranking), stores the snapshot through fleet_save_recommendation and answers with the best truck, the
ranked candidates and the rejected trucks with reasons. NO_TRUCK_AVAILABLE is an HTTP 200 outcome
(`recommended_truck: null`), never an error. A recommendation NEVER reserves capacity: only approval
does (fleet_approve_assignment, which revalidates everything under locks). The truck quoted to a KEY
caller is the one a body-less approve reserves (BR-16); a dashboard refresh never changes it.
"""
import re
from typing import Any

from fastapi import APIRouter, Body, Depends, Query, Response
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError

from app.db import get_db
from app.fleet import repository as repo
from app.fleet import rpc
from app.fleet.constants import SERIOUS_INCIDENT_CATEGORIES
from app.fleet.deps import Caller, admin_or_integration, require_admin
from app.fleet.domain import default_estimate_kg
from app.fleet.errors import FleetError
from app.fleet.schemas import ApproveBody, CancelBody, DispatchRequestCreate, DispatchRequestResponse, RequeueBody
from app.fleet.services import callbacks as outbox
from app.fleet.services import recommendation as engine
from app.fleet.services.routing import RoutingService
from app.fleet.integration.member3 import to_member3_truck
from app.fleet.settings import get_fleet_settings

router = APIRouter(prefix="/dispatch", tags=["dispatch"])
caller_dep = admin_or_integration("complaints", "bins")

STATUS_FILTERS = {"OPEN", "PENDING_APPROVAL", "NO_TRUCK_AVAILABLE", "ASSIGNED", "IN_PROGRESS", "COLLECTED", "CANCELLED"}


def _actor(caller: Caller) -> tuple[str | None, str]:
    return (caller.user.id, "USER") if caller.kind == "USER" else (None, "INTEGRATION")


STAFF_CANCELLABLE = frozenset({"SMART_BIN", "DRIVER_ASSISTANCE"})
RECOMMENDABLE = frozenset({"OPEN", "PENDING_APPROVAL", "NO_TRUCK_AVAILABLE"})


def get_routing() -> RoutingService:
    """One place to swap the routing implementation (tests override this dependency)."""
    cfg = get_fleet_settings()
    return RoutingService(osrm_base_url=cfg.osrm_base_url, timeout_seconds=cfg.routing_timeout_seconds,
                          road_factor=cfg.road_factor, speed_kmh=cfg.average_speed_kmh)


def recommend_response(db, request: dict, caller: Caller, routing: RoutingService, *, is_new: bool) -> DispatchRequestResponse:
    """Compute + persist + shape. `request` is a fleet_request_json dict (has id, lat, lon, category, ...)."""
    base = dict(request_id=request["request_id"], is_new=is_new, estimated_quantity_kg=float(request["estimated_kg"]),
                estimated_quantity_source=request["estimated_kg_source"])
    if request["status"] not in RECOMMENDABLE:
        # assigned / in progress: answer with the assigned truck, never recompute (BR-07)
        return DispatchRequestResponse(status=request["status"], recommended_truck=_assigned_truck(db, request),
                                       **base)
    rec = engine.recommend_for_request(db, request, get_fleet_settings(), routing)
    saved = engine.save(db, request["id"], rec, quote=caller.kind == "INTEGRATION")
    current = saved["request"]
    if not saved["saved"]:                         # the request moved on while we computed: report current state only
        return DispatchRequestResponse(status=current["status"], recommended_truck=None, **base)
    best = rec.best
    return DispatchRequestResponse(
        status=current["status"], recommended_truck=to_member3_truck(best) if best else None,
        candidates=rec.candidates, rejected=rec.rejected, routing_method=rec.routing_method,
        routing_fallback_reason=rec.routing_fallback_reason, recommendation_version=saved["recommendation_version"],
        recommended_at=engine.utc_now(), **{**base, "estimated_quantity_kg": float(current["estimated_kg"])})


def _assigned_truck(db, request: dict) -> dict | None:
    """The truck of the active assignment, in Member 3's six-field shape (straight-line distance only)."""
    from app.fleet.services.routing import haversine_km
    rows = (db.table("fleet_assignments").select("*").eq("request_id", request["id"])
            .in_("status", repo.ACTIVE).limit(1).execute().data or [])
    if not rows:
        return None
    trucks = db.table("fleet_trucks").select("*").eq("id", rows[0]["truck_id"]).execute().data or []
    if not trucks:
        return None
    t = trucks[0]
    names = repo._driver_names(db, [t])
    km = haversine_km(t["last_lat"], t["last_lon"], request["lat"], request["lon"]) * get_fleet_settings().road_factor \
        if t.get("last_lat") is not None else 0.0
    return to_member3_truck({
        "truck_id": t["truck_code"], "registration": t["registration"], "driver_name": names.get(t.get("driver_id")),
        "distance_km": km, "eta_minutes": km / get_fleet_settings().average_speed_kmh * 60,
        "available_capacity_kg": float(t["max_capacity_kg"]) - float(t["current_load_kg"]) - float(t["reserved_kg"])})


def _allowed(caller: Caller, source_type: str) -> bool:
    """Creation: admin JWTs may create SMART_BIN requests only; complaints come from Member 3's key."""
    if caller.kind == "USER":
        return source_type == "SMART_BIN"
    return caller.integration.may_use_source(source_type)


_CYCLE_DIGITS = re.compile(r"[0-9]{1,9}")


def is_cycle_key(source_id: str, reference: str | None) -> bool:
    """The finalized collection-cycle key contract: exactly '<source_id>-C<1-9 ASCII digits>' (case and zeros significant).
    Mirrors migration 010's v_keyed test, which is what makes a retry of a finished cycle a replay instead of a new request."""
    prefix = f"{source_id}-C"
    return reference is not None and reference.startswith(prefix) and _CYCLE_DIGITS.fullmatch(reference[len(prefix):]) is not None


def _require_bin_identity_and_weight(body: DispatchRequestCreate) -> None:
    """Phase 6C.2: a SMART_BIN request made with FLEET_MEMBER1_KEY MUST carry its collection-cycle key as `reference` and an explicit
    `estimated_quantity_kg`: without the key a delayed retry cannot be recognised as a replay, and without the weight a 120 kg category
    default would silently be reserved for a bin that holds a few kilograms. 422 in the standard validation shape, before any database
    call. (A weight that is present but out of range was already refused by the request model: 0.01 <= kg <= 2000, two decimals.)"""
    errors = []
    if body.reference is None or not is_cycle_key(body.source_id, body.reference):
        errors.append({"type": "value_error", "loc": ["reference"],
                       "msg": f"a SMART_BIN request must carry its collection-cycle key as reference: '<source_id>-C<digits>' (1-9 digits), here '{body.source_id}-C<digits>'"})
    if body.estimated_quantity_kg is None:
        errors.append({"type": "missing", "loc": ["estimated_quantity_kg"],
                       "msg": "a SMART_BIN request must carry an explicit estimated_quantity_kg (0.01-2000); no category default is substituted"})
    if errors:
        raise RequestValidationError(errors)


def _scoped_request(db, caller: Caller, request_id: str) -> dict:
    row = repo.get_request_by_public_id(db, request_id)
    if caller.kind == "INTEGRATION" and not caller.integration.may_use_source(row["source_type"]):
        raise FleetError(404, "REQUEST_NOT_FOUND", "Request not found")      # never reveal other sources' ids
    return row


@router.post("/requests", response_model=DispatchRequestResponse)
def create_request(response: Response, payload: dict[str, Any] = Body(...), caller: Caller = Depends(caller_dep),
                   db=Depends(get_db), routing: RoutingService = Depends(get_routing)):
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
    if caller.kind == "INTEGRATION" and body.source == "SMART_BIN":
        _require_bin_identity_and_weight(body)             # Member 1's key only: staff and every other source keep their behaviour

    provided = body.estimated_quantity_kg
    _, actor_kind = _actor(caller)
    result = rpc.call(
        db, "fleet_create_request", source=body.source, source_id=body.source_id, reference=body.reference,
        lat=body.latitude, lon=body.longitude, area=body.area, address=body.address, category=body.category,
        priority=body.priority, estimated_kg=provided if provided is not None else default_estimate_kg(body.category),
        estimated_kg_source="PROVIDED" if provided is not None else "CATEGORY_DEFAULT", actor_kind=actor_kind)
    if result["is_new"]:
        response.status_code = 201                 # contract: 201 for a new request, 200 for an existing one
    return recommend_response(db, result["request"], caller, routing, is_new=bool(result["is_new"]))


@router.post("/requests/{request_id}/recommendation", response_model=DispatchRequestResponse)
def refresh_recommendation(request_id: str, caller: Caller = Depends(caller_dep), db=Depends(get_db),
                           routing: RoutingService = Depends(get_routing)):
    """Recompute against live data. Never reserves. Only a KEY caller's answer becomes the quoted truck."""
    row = _scoped_request(db, caller, request_id)
    if row["status"] not in RECOMMENDABLE:
        raise FleetError(409, "REQUEST_NOT_APPROVABLE", f"A recommendation cannot be refreshed in status {row['status']}",
                         {"status": row["status"]})
    as_json = {**row, "request_id": row["public_id"]}
    return recommend_response(db, as_json, caller, routing, is_new=False)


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
    rows = query.order("created_at", desc=True).order("id").range(offset, offset + limit - 1).execute().data or []
    return repo.request_details(db, rows)


@router.get("/requests/{request_id}")
def get_request(request_id: str, caller: Caller = Depends(caller_dep), db=Depends(get_db)):
    """Member 3's reconcile read. Staff may read every source. Fields are additive (Phase 6A): truck_id,
    assignment_status, cancelled_at (see repository.request_details)."""
    return repo.request_details(db, [_scoped_request(db, caller, request_id)])[0]


@router.post("/requests/{request_id}/approve")
def approve_request(request_id: str, body: ApproveBody | None = Body(None), caller: Caller = Depends(caller_dep),
                    db=Depends(get_db)):
    """Member 3 calls this with NO body: the truck QUOTED to them is reserved (resolved in SQL under the request
    lock), otherwise 409 NO_RECOMMENDATION. An explicit truck_id lets staff pick a listed alternative."""
    row = _scoped_request(db, caller, request_id)
    body = body or ApproveBody()
    actor, actor_kind = _actor(caller)
    settings = get_fleet_settings()
    asserted = body.approved_by or ('dispatcher' if caller.user else caller.integration.scope)   # no personal names
    # Which truck (the quote when none is named) and the recommendation-version check are decided INSIDE the
    # database transaction, under the request's row lock: no read-then-approve race on the quote.
    # fleet_approve_quoted (migration 007): when a SOURCE KEY names a truck, it must be the one currently quoted to it, so an
    # answer shown before a withdrawal can never re-reserve that truck. Staff (USER) are exempt: an administrator may
    # still pick any eligible truck.
    result = rpc.call(
        db, "fleet_approve_quoted", request=row["id"], truck_code=body.truck_id,
        expected_version=body.recommendation_version, actor=actor, actor_kind=actor_kind, asserted_by=asserted,
        stale_s=settings.gps_stale_after_seconds, max_active=settings.max_active_assignments)
    return {"request_id": row["public_id"], "status": result["request"]["status"], "truck_id": result["truck"]["truck_id"],
            "assignment_id": result["assignment"]["id"], "reserved_kg": result["assignment"]["reserved_kg"],
            "idempotent_replay": bool(result.get("idempotent_replay"))}


@router.post("/requests/{request_id}/cancel")
def cancel_request(request_id: str, body: CancelBody, caller: Caller = Depends(caller_dep), db=Depends(get_db)):
    row = _scoped_request(db, caller, request_id)
    if caller.kind == "USER" and row["source_type"] not in STAFF_CANCELLABLE:
        # complaints are cancelled by their owner (Member 3) through its key
        raise FleetError(403, "SOURCE_NOT_ALLOWED", "Cancel complaint requests from the complaint review page")
    actor, actor_kind = _actor(caller)
    if caller.kind == "INTEGRATION":
        # A source key must not recall a truck that has started (its own status lags ours): refused inside the
        # transaction, under the request lock, with 409 REQUEST_IN_PROGRESS (migration 006). Fail closed (503
        # MIGRATION_REQUIRED) if 006 is not applied. Staff keep the unguarded path.
        result = rpc.call(db, "fleet_cancel_request_guarded", request=row["id"], reason=body.reason, actor=actor,
                          actor_kind=actor_kind, block_in_progress=True)
    else:
        result = rpc.call(db, "fleet_cancel_request", request=row["id"], reason=body.reason, actor=actor,
                          actor_kind=actor_kind)
    return {"request_id": row["public_id"], "status": result["request"]["status"], "released_kg": result["released_kg"]}


# ---------------------------------------------------------------- outbound callbacks (staff only)
@router.get("/callbacks")
def list_callbacks(admin=Depends(require_admin), db=Depends(get_db)):
    """Queued / parked callbacks (no secrets, no citizen text). attempts >= max = parked for a human."""
    cfg = get_fleet_settings()
    rows = (db.table("fleet_collection_requests").select("*").in_("callback_pending", ["IN_PROGRESS", "COLLECTED"])
            .order("updated_at").limit(100).execute().data or [])
    return {"configured": bool(cfg.collection_status_url), "max_attempts": cfg.callback_max_attempts,
            "items": [{"request_id": r["public_id"], "status": r["callback_pending"], "attempts": r["callback_attempts"],
                       "parked": r["callback_attempts"] >= cfg.callback_max_attempts} for r in rows]}


@router.post("/callbacks/{request_id}/requeue")
def requeue_callback(request_id: str, body: RequeueBody, admin=Depends(require_admin), db=Depends(get_db)):
    """Staff recovery of a PARKED callback (migration 007). Resets only the attempt counter, under the request lock and
    only if the parked status is the one the operator saw and still matches the request's state. It never changes the
    request, its assignment or capacity and sends nothing itself: the normal outbox pass delivers it with the usual
    backoff, attempt limit and parking. Not available to integration keys."""
    row = repo.get_request_by_public_id(db, request_id)
    cfg = get_fleet_settings()
    result = rpc.call(db, "fleet_callback_requeue", request=row["id"], expected=body.status,
                      max_attempts=cfg.callback_max_attempts, reason=body.reason, actor=admin.id)
    return {"request_id": row["public_id"], "status": result["status"], "requeued": True,
            "previous_attempts": result["previous_attempts"], "configured": bool(cfg.collection_status_url)}


@router.post("/callbacks/retry")
def retry_callbacks(admin=Depends(require_admin), db=Depends(get_db)):
    """Explicit delivery pass (ignores the backoff clock). Never triggered by a GET."""
    return outbox.deliver_pending(db, outbox.sender_from_settings(), get_fleet_settings(), ignore_backoff=True)
