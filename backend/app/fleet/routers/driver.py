"""Driver portal API. A driver sees and changes only their own truck's tasks; anything else is 404.
Ownership is enforced twice: here (404 before any write) and inside the SQL functions (p_driver_id)."""
from fastapi import APIRouter, BackgroundTasks, Depends

from app.db import get_db
from app.fleet import repository as repo
from app.fleet import rpc
from app.fleet.constants import TERMINAL_ASSIGNMENT_STATUSES
from app.fleet.deps import require_driver
from app.fleet.errors import FleetError
from app.fleet.routers.fleet import record_location
from app.fleet.schemas import AssistanceBody, CompleteBody, DeclineBody, GpsResult, GpsUpdate, LoadAdjustment
from app.fleet.services.callbacks import deliver_in_background
from app.fleet.settings import get_fleet_settings

router = APIRouter(prefix="/driver", tags=["driver"])


def _own_truck(db, driver) -> dict:
    truck = repo.truck_for_driver(db, driver.id)
    if truck is None:
        raise FleetError(404, "TRUCK_NOT_FOUND", "No truck is linked to your account")
    return truck


HISTORY_LIMIT = 10
TERMINAL = sorted(TERMINAL_ASSIGNMENT_STATUSES)


def task_view(assignment: dict) -> dict:
    """What a driver may see of an assignment: where to go, how much, how urgent. Deliberately flat and
    small: no complaint/bin source ids, no references, no citizen or incident data, nothing about other trucks."""
    request = assignment.get("request") or {}
    lat, lon = request.get("latitude"), request.get("longitude")
    task = {
        "id": assignment["id"], "request_id": request.get("request_id"), "status": assignment["status"],
        "truck_id": assignment.get("truck_id"), "reserved_kg": assignment["reserved_kg"],
        "actual_kg": assignment.get("actual_kg"), "leftover_kg": assignment.get("leftover_kg"),
        "assigned_at": assignment.get("assigned_at"), "completed_at": assignment.get("completed_at"),
        "category": request.get("category"), "priority": request.get("priority"), "area": request.get("area"),
        "address": request.get("address"), "latitude": lat, "longitude": lon,
        "estimated_quantity_kg": request.get("estimated_quantity_kg"), "navigation": None,
    }
    if lat is not None and lon is not None:
        task["navigation"] = {"google_maps_url": f"https://www.google.com/maps/dir/?api=1&destination={lat},{lon}",
                              "geo_uri": f"geo:{lat},{lon}"}
    return task


def _own_assignment(db, truck_row: dict, assignment_id: str) -> dict:
    aid = repo.parse_uuid(assignment_id, "ASSIGNMENT_NOT_FOUND", "Assignment")
    rows = (db.table("fleet_assignments").select("*").eq("id", aid).eq("truck_id", truck_row["id"]).execute().data or [])
    if not rows:
        raise FleetError(404, "ASSIGNMENT_NOT_FOUND", "Assignment not found")      # someone else's = not found
    return rows[0]


@router.get("/me")
def me(driver=Depends(require_driver), db=Depends(get_db)):
    truck_row = repo.truck_for_driver(db, driver.id)
    who = {"id": driver.id, "name": driver.full_name}
    if truck_row is None:
        return {"driver": who, "truck": None, "tasks": [], "history": [], "open_assistance": []}
    active = (db.table("fleet_assignments").select("*").eq("truck_id", truck_row["id"])
              .in_("status", repo.ACTIVE).order("created_at").execute().data or [])
    past = (db.table("fleet_assignments").select("*").eq("truck_id", truck_row["id"])
            .in_("status", TERMINAL).order("created_at", desc=True).limit(HISTORY_LIMIT).execute().data or [])
    helping = (db.table("fleet_assistance_requests").select("*").eq("driver_id", driver.id).eq("status", "OPEN")
               .order("created_at", desc=True).limit(20).execute().data or [])
    truck = repo.truck_out(truck_row, now=repo.utc_now(), stale_after=get_fleet_settings().gps_stale_after_seconds,
                           active=active, driver_name=driver.full_name)
    return {"driver": who, "truck": truck.model_dump(mode="json"),
            "tasks": [task_view(a) for a in repo.assignments_with_context(db, active)],
            "history": [task_view(a) for a in repo.assignments_with_context(db, past)],
            "open_assistance": [{"id": h["id"], "assignment_id": h["assignment_id"], "kind": h["kind"],
                                 "estimated_extra_kg": h.get("estimated_extra_kg"), "note": h.get("note"),
                                 "created_at": h.get("created_at"), "follow_up_created": bool(h.get("spawned_request_id"))}
                                for h in helping]}


@router.get("/assignments/{assignment_id}")
def get_task(assignment_id: str, driver=Depends(require_driver), db=Depends(get_db)):
    row = _own_assignment(db, _own_truck(db, driver), assignment_id)
    return task_view(repo.assignments_with_context(db, [row])[0])


def _transition(db, driver, assignment_id: str, to: str, reason: str | None = None) -> dict:
    aid = repo.parse_uuid(assignment_id, "ASSIGNMENT_NOT_FOUND", "Assignment")
    result = rpc.call(db, "fleet_transition_assignment", assignment=aid, to=to, actor=driver.id, actor_kind="USER",
                      driver_id=driver.id, reason=reason)
    return {"assignment_id": aid, "status": result["assignment"]["status"],
            "idempotent_replay": bool(result.get("idempotent_replay"))}


@router.post("/assignments/{assignment_id}/accept")
def accept(assignment_id: str, driver=Depends(require_driver), db=Depends(get_db)):
    return _transition(db, driver, assignment_id, "ACCEPTED")


@router.post("/assignments/{assignment_id}/decline")
def decline(assignment_id: str, body: DeclineBody | None = None, driver=Depends(require_driver), db=Depends(get_db)):
    return _transition(db, driver, assignment_id, "DECLINED", body.reason if body else None)


@router.post("/assignments/{assignment_id}/en-route")
def en_route(assignment_id: str, background: BackgroundTasks, driver=Depends(require_driver), db=Depends(get_db)):
    result = _transition(db, driver, assignment_id, "EN_ROUTE")
    background.add_task(deliver_in_background)          # no-op unless COLLECTION_STATUS_URL is configured
    return result


@router.post("/assignments/{assignment_id}/arrive")
def arrive(assignment_id: str, driver=Depends(require_driver), db=Depends(get_db)):
    return _transition(db, driver, assignment_id, "ARRIVED")


@router.post("/assignments/{assignment_id}/complete")
def complete(assignment_id: str, body: CompleteBody, background: BackgroundTasks, driver=Depends(require_driver),
             db=Depends(get_db)):
    aid = repo.parse_uuid(assignment_id, "ASSIGNMENT_NOT_FOUND", "Assignment")
    result = rpc.call(db, "fleet_complete_assignment", assignment=aid, actual_kg=body.actual_kg,
                      leftover_kg=body.leftover_kg, actor=driver.id, actor_kind="USER", driver_id=driver.id)
    child = result.get("leftover_request")
    background.add_task(deliver_in_background)
    return {"assignment_id": aid, "status": result["assignment"]["status"],
            "actual_kg": result["assignment"]["actual_kg"], "idempotent_replay": bool(result.get("idempotent_replay")),
            "leftover_request_id": child["request_id"] if child else None,
            "truck": None if "truck" not in result else {
                "current_load_kg": result["truck"]["current_load_kg"], "reserved_kg": result["truck"]["reserved_kg"],
                "available_capacity_kg": result["truck"]["available_capacity_kg"]}}


@router.post("/assistance", status_code=201)
def assistance(body: AssistanceBody, driver=Depends(require_driver), db=Depends(get_db)):
    aid = repo.parse_uuid(body.assignment_id, "ASSIGNMENT_NOT_FOUND", "Assignment")
    result = rpc.call(db, "fleet_create_assistance", assignment=aid, driver_id=driver.id, kind=body.kind,
                      extra_kg=body.estimated_extra_kg, note=body.note)
    request = result.get("request")
    return {"assistance_id": result["assistance_id"], "request_id": request["request_id"] if request else None}


@router.post("/location", response_model=GpsResult)
def location(body: GpsUpdate, driver=Depends(require_driver), db=Depends(get_db)):
    truck = _own_truck(db, driver)
    return record_location(db, truck["truck_code"], body, "DRIVER_PHONE")


@router.post("/truck/unload")
def unload(body: LoadAdjustment, driver=Depends(require_driver), db=Depends(get_db)):
    truck = _own_truck(db, driver)
    if body.new_load_kg > float(truck["current_load_kg"]):
        raise FleetError(422, "VALIDATION_ERROR", "Drivers can only unload; loading is recorded by completing a collection")
    result = rpc.call(db, "fleet_adjust_load", truck_code=truck["truck_code"], new_load_kg=body.new_load_kg,
                      reason=body.reason, actor=driver.id, actor_kind="USER", driver_id=driver.id)
    return {"truck_id": truck["truck_code"], "current_load_kg": result["truck"]["current_load_kg"],
            "available_capacity_kg": result["truck"]["available_capacity_kg"]}
