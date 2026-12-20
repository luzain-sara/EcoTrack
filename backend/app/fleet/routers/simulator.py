"""GPS simulator controls for the demo dashboard. Off unless DEMO_MODE=true (then 404, as if absent).

Safe by design:
- admin JWT only (drivers, citizens and integration keys are refused); no secret ever reaches the browser;
- it moves ONLY the trucks named in the request (never "all trucks"), at most 20, and only ACTIVE ones, so
  the seed trucks are never touched unless an officer picks them on purpose;
- stateless: "freeze" means leaving a truck out of the next tick, so its GPS goes stale after
  GPS_STALE_AFTER_SECONDS. There is no background scheduler (the dashboard or scripts/simulate_gps.py ticks);
- it only writes GPS through the same fleet_record_gps function as every other source (source=SIMULATOR) and
  never changes assignments, requests or capacity.
"""
import logging

from fastapi import APIRouter, Depends
from pydantic import Field

from app.db import get_db
from app.fleet import repository as repo
from app.fleet.deps import require_admin
from app.fleet.errors import FleetError
from app.fleet.routers.fleet import record_location
from app.fleet.schemas import GpsUpdate, _Strict
from app.fleet.services import simulator as sim
from app.fleet.settings import get_fleet_settings

log = logging.getLogger(__name__)
router = APIRouter(prefix="/fleet/simulator", tags=["simulator"])

MOVING = ("ASSIGNED", "ACCEPTED", "EN_ROUTE")      # an ARRIVED truck stays put (heartbeat only)


def require_demo_mode(admin=Depends(require_admin)):
    if not get_fleet_settings().demo_mode:
        raise FleetError(404, "NOT_FOUND", "Not found")        # indistinguishable from a route that does not exist
    return admin


class TickBody(_Strict):
    truck_ids: list[str] = Field(min_length=1, max_length=sim.MAX_TRUCKS_PER_TICK)
    step_m: int = Field(sim.DEFAULT_STEP_M, ge=sim.MIN_STEP_M, le=sim.MAX_STEP_M)
    heartbeat_only: bool = False


@router.get("/status")
def status(admin=Depends(require_demo_mode)):
    cfg = get_fleet_settings()
    return {"enabled": True, "default_step_m": sim.DEFAULT_STEP_M, "min_step_m": sim.MIN_STEP_M,
            "max_step_m": sim.MAX_STEP_M, "max_trucks_per_tick": sim.MAX_TRUCKS_PER_TICK,
            "gps_stale_after_seconds": cfg.gps_stale_after_seconds}


def _target(db, truck_row: dict) -> tuple[tuple[float, float] | None, bool]:
    """(where the truck should head, whether it has already arrived)."""
    rows = (db.table("fleet_assignments").select("request_id, status").eq("truck_id", truck_row["id"])
            .in_("status", repo.ACTIVE).order("created_at").execute().data or [])
    if any(r["status"] == "ARRIVED" for r in rows):
        return None, True
    moving = [r for r in rows if r["status"] in MOVING]
    if not moving:
        return None, False
    req = (db.table("fleet_collection_requests").select("lat, lon").eq("id", moving[0]["request_id"]).execute().data or [])
    return ((float(req[0]["lat"]), float(req[0]["lon"])) if req else None), False


@router.post("/tick")
def tick(body: TickBody, admin=Depends(require_demo_mode), db=Depends(get_db)):
    results, seen = [], set()
    for code in body.truck_ids:
        if code in seen:
            continue
        seen.add(code)
        rows = db.table("fleet_trucks").select("*").eq("truck_code", code).execute().data or []
        if not rows:
            results.append({"truck_id": code, "outcome": "NOT_FOUND"})
            continue
        row = rows[0]
        if row["status"] != "ACTIVE":
            results.append({"truck_id": code, "outcome": "SKIPPED_NOT_ACTIVE"})
            continue
        here = (float(row["last_lat"]), float(row["last_lon"])) if row.get("last_lat") is not None else None
        target, arrived = _target(db, row)
        if here is None:
            point, outcome, remaining = sim.depot_for(row.get("home_area")), "PLACED_AT_DEPOT", None
        elif body.heartbeat_only or target is None:
            point, outcome, remaining = here, ("AT_SITE" if arrived else "HEARTBEAT"), None
        else:
            move = sim.step_towards(here, target, body.step_m)
            point, outcome, remaining = (move.latitude, move.longitude), ("REACHED_TARGET" if move.arrived else "MOVED"), move.remaining_m
        sent = record_location(db, code, GpsUpdate(latitude=point[0], longitude=point[1], source="SIMULATOR"), "SIMULATOR")
        results.append({"truck_id": code, "outcome": outcome, "latitude": point[0], "longitude": point[1],
                        "remaining_m": remaining, "accepted": sent.accepted, "freshness": sent.freshness})
    log.info("simulator tick: %d trucks", len(results))
    return {"results": results}
