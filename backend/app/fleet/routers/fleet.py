"""Fleet management API (admin = municipal dispatcher). Every route authorises on the server."""
from datetime import datetime

from fastapi import APIRouter, Depends, Query

from app.db import get_db
from app.fleet import repository as repo
from app.fleet import rpc
from app.fleet.deps import Caller, admin_or_integration, require_admin
from app.fleet.domain import gps_freshness, utc_now
from app.fleet.errors import FleetError
from app.fleet.schemas import CancelBody, GpsResult, GpsUpdate, LoadAdjustment, TruckCreate, TruckOut, TruckPatch
from app.fleet.settings import get_fleet_settings

router = APIRouter(prefix="/fleet", tags=["fleet"])


def _stale() -> int:
    return get_fleet_settings().gps_stale_after_seconds


def _truck_response(db, code: str) -> TruckOut:
    return repo.get_truck(db, code, _stale())


@router.post("/trucks", status_code=201, response_model=TruckOut)
def register_truck(body: TruckCreate, admin=Depends(require_admin), db=Depends(get_db)):
    rpc.call(db, "fleet_create_truck", truck_code=body.truck_id, registration=body.registration,
             max_capacity_kg=body.max_capacity_kg, waste_types=body.waste_types, home_area=body.home_area,
             actor=admin.id)
    return _truck_response(db, body.truck_id)


@router.get("/trucks", response_model=list[TruckOut])
def list_trucks(admin=Depends(require_admin), db=Depends(get_db)):
    return repo.list_trucks(db, _stale())


@router.get("/trucks/{truck_id}", response_model=TruckOut)
def get_truck(truck_id: str, admin=Depends(require_admin), db=Depends(get_db)):
    return _truck_response(db, truck_id)


@router.patch("/trucks/{truck_id}", response_model=TruckOut)
def update_truck(truck_id: str, body: TruckPatch, admin=Depends(require_admin), db=Depends(get_db)):
    changes = body.model_dump(exclude_unset=True, exclude={"cancel_assignments"})
    rpc.call(db, "fleet_update_truck", truck_code=truck_id, changes=changes,
             cancel_assignments=body.cancel_assignments, actor=admin.id)
    return _truck_response(db, truck_id)


@router.get("/drivers")
def list_drivers(admin=Depends(require_admin), db=Depends(get_db)):
    """Driver accounts a dispatcher may link to a truck (id + name only, no contact details), with the truck
    each one currently drives. Read-only; the link itself is made with PATCH /fleet/trucks/{code}."""
    drivers = (db.table("profiles").select("id, full_name").eq("role", "driver").order("full_name")
               .limit(200).execute().data or [])
    linked = {t["driver_id"]: t["truck_code"] for t in db.table("fleet_trucks").select("truck_code, driver_id")
              .execute().data or [] if t.get("driver_id")}
    return [{"id": d["id"], "full_name": d.get("full_name") or "Unnamed driver", "truck_id": linked.get(d["id"])}
            for d in drivers]


@router.post("/trucks/{truck_id}/load-adjustment", response_model=TruckOut)
def adjust_load(truck_id: str, body: LoadAdjustment, admin=Depends(require_admin), db=Depends(get_db)):
    rpc.call(db, "fleet_adjust_load", truck_code=truck_id, new_load_kg=body.new_load_kg, reason=body.reason,
             actor=admin.id, actor_kind="USER", driver_id=None)
    return _truck_response(db, truck_id)


def record_location(db, truck_code: str, body: GpsUpdate, source: str) -> GpsResult:
    """Shared by the fleet and driver endpoints. Ordering, clamping and the future check are in SQL."""
    settings = get_fleet_settings()
    result = rpc.call(db, "fleet_record_gps", truck_code=truck_code, lat=body.latitude, lon=body.longitude,
                      recorded_at=None if body.recorded_at is None else body.recorded_at.isoformat(),
                      source=source, future_tolerance_s=settings.gps_future_tolerance_seconds)
    freshness = None
    if result["accepted"]:       # an accepted but old point is STALE, not FRESH
        freshness = gps_freshness(datetime.fromisoformat(str(result["recorded_at"]).replace("Z", "+00:00")),
                                  None, utc_now(), settings.gps_stale_after_seconds)
    return GpsResult(accepted=bool(result["accepted"]), freshness=freshness,
                     reason=result.get("reason"), last_recorded_at=result.get("last_recorded_at"))


@router.post("/trucks/{truck_id}/location", response_model=GpsResult)
def post_location(truck_id: str, body: GpsUpdate, caller: Caller = Depends(admin_or_integration("gps")),
                  db=Depends(get_db)):
    # NOTE: the gps key is not bound to specific trucks (documented limitation).
    return record_location(db, truck_id, body, body.source)


@router.get("/trucks/{truck_id}/locations")
def location_history(truck_id: str, limit: int = Query(50, ge=1, le=200), admin=Depends(require_admin),
                     db=Depends(get_db)):
    truck = repo.get_truck_row(db, truck_id)
    rows = (db.table("fleet_truck_locations").select("lat, lon, recorded_at, received_at, source")
            .eq("truck_id", truck["id"]).order("recorded_at", desc=True).limit(limit).execute().data or [])
    return [{"latitude": r["lat"], "longitude": r["lon"], "recorded_at": r["recorded_at"], "source": r["source"]}
            for r in rows]


@router.get("/assignments")
def list_assignments(status: str | None = Query(None, max_length=20), limit: int = Query(50, ge=1, le=100),
                     offset: int = Query(0, ge=0), admin=Depends(require_admin), db=Depends(get_db)):
    query = db.table("fleet_assignments").select("*")
    if status:
        query = query.eq("status", status)
    rows = query.order("created_at", desc=True).range(offset, offset + limit - 1).execute().data or []
    return repo.assignments_with_context(db, rows)


@router.get("/assignments/{assignment_id}")
def get_assignment(assignment_id: str, admin=Depends(require_admin), db=Depends(get_db)):
    aid = repo.parse_uuid(assignment_id, "ASSIGNMENT_NOT_FOUND", "Assignment")
    rows = db.table("fleet_assignments").select("*").eq("id", aid).execute().data or []
    if not rows:
        raise FleetError(404, "ASSIGNMENT_NOT_FOUND", "Assignment not found")
    return repo.assignments_with_context(db, rows)[0]


@router.post("/assignments/{assignment_id}/cancel")
def cancel_assignment(assignment_id: str, body: CancelBody, admin=Depends(require_admin), db=Depends(get_db)):
    aid = repo.parse_uuid(assignment_id, "ASSIGNMENT_NOT_FOUND", "Assignment")
    result = rpc.call(db, "fleet_cancel_assignment", assignment=aid, reason=body.reason, actor=admin.id, actor_kind="USER")
    return {"assignment_id": aid, "status": result["assignment"]["status"], "released_kg": result["released_kg"],
            "idempotent_replay": bool(result.get("idempotent_replay")),
            "reassignment_suggestion": _suggestion(db, result)}


def _suggestion(db, result: dict) -> dict | None:
    """Fresh recommendation for the request that just lost its truck. Advisory only: a NEW approval is
    required (BR-11), nothing is reserved, and a failure here never undoes the cancellation."""
    from app.fleet.routers.dispatch import get_routing, recommend_response
    try:
        request_uuid = result["assignment"]["request_uuid"]
        rows = db.table("fleet_collection_requests").select("*").eq("id", request_uuid).execute().data or []
        if not rows or rows[0]["status"] not in ("OPEN", "PENDING_APPROVAL", "NO_TRUCK_AVAILABLE"):
            return None
        caller = Caller(kind="USER")
        as_json = {**rows[0], "request_id": rows[0]["public_id"]}
        return recommend_response(db, as_json, caller, get_routing(), is_new=False).model_dump(mode="json")
    except Exception:
        return None


@router.get("/assistance-requests")
def list_assistance(limit: int = Query(50, ge=1, le=100), admin=Depends(require_admin), db=Depends(get_db)):
    return (db.table("fleet_assistance_requests").select("*").order("created_at", desc=True).limit(limit)
            .execute().data or [])


@router.get("/invariants")
def invariants(admin=Depends(require_admin), db=Depends(get_db)):
    """Consistency check (reserved_kg == sum of active reservations, ...). Healthy = `{"ok": true, "violations": []}`."""
    rows = db.rpc("fleet_check_invariants", {}).execute().data or []
    return {"ok": not rows, "violations": rows}

