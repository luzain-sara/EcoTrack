"""Read-side queries and response shaping. Nothing here writes: every change goes through rpc.py."""
import uuid
from datetime import datetime
from typing import Any

from app.fleet.constants import ACTIVE_ASSIGNMENT_STATUSES
from app.fleet.domain import gps_freshness, to_utc, utc_now
from app.fleet.errors import FleetError
from app.fleet.schemas import LocationOut, TruckOut

ACTIVE = sorted(ACTIVE_ASSIGNMENT_STATUSES)


def parse_uuid(value: str, code: str, what: str) -> str:
    """Path ids that are not UUIDs are simply 'not found' (never a database error)."""
    try:
        return str(uuid.UUID(str(value)))
    except ValueError:
        raise FleetError(404, code, f"{what} not found") from None


def _ts(value: Any) -> datetime | None:
    if value is None:
        return None
    return to_utc(value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace("Z", "+00:00")))


def truck_out(row: dict, *, now: datetime, stale_after: int, active: list[dict] | None = None,
              driver_name: str | None = None) -> TruckOut:
    """Accepts a fleet_trucks row (truck_code) or the SQL functions' truck json (truck_id)."""
    code = row.get("truck_id") or row["truck_code"]
    gps_at = _ts(row.get("last_gps_at"))
    location = None
    if gps_at is not None and row.get("last_lat") is not None:
        age = max(int((now - gps_at).total_seconds()), 0)
        location = LocationOut(
            latitude=row["last_lat"], longitude=row["last_lon"], recorded_at=gps_at, age_seconds=age,
            freshness=gps_freshness(gps_at, None, now, stale_after), source=row.get("last_gps_source") or "API")
    statuses = {a["status"] for a in (active or [])}
    return TruckOut(
        truck_id=code, registration=row["registration"], status=row["status"],
        activity="AT_SITE" if "ARRIVED" in statuses else "EN_ROUTE" if "EN_ROUTE" in statuses else "IDLE",
        max_capacity_kg=float(row["max_capacity_kg"]), current_load_kg=float(row["current_load_kg"]),
        reserved_kg=float(row["reserved_kg"]), waste_types=row.get("waste_types") or ["GENERAL"],
        home_area=row.get("home_area"), location=location, active_assignments=len(active or []),
        driver_id=row.get("driver_id"), driver_name=driver_name, last_gps_at=gps_at)


def _active_by_truck(db, truck_ids: list[str] | None = None) -> dict[str, list[dict]]:
    query = db.table("fleet_assignments").select("id, truck_id, status").in_("status", ACTIVE)
    if truck_ids is not None:
        query = query.in_("truck_id", truck_ids)
    grouped: dict[str, list[dict]] = {}
    for row in query.execute().data or []:
        grouped.setdefault(row["truck_id"], []).append(row)
    return grouped


def _driver_names(db, rows: list[dict]) -> dict[str, str]:
    ids = sorted({r["driver_id"] for r in rows if r.get("driver_id")})
    if not ids:
        return {}
    data = db.table("profiles").select("id, full_name").in_("id", ids).execute().data or []
    return {p["id"]: p["full_name"] for p in data}


def list_trucks(db, stale_after: int) -> list[TruckOut]:
    rows = db.table("fleet_trucks").select("*").order("truck_code").execute().data or []
    active, names, now = _active_by_truck(db), _driver_names(db, rows), utc_now()
    return [truck_out(r, now=now, stale_after=stale_after, active=active.get(r["id"]),
                      driver_name=names.get(r.get("driver_id"))) for r in rows]


def get_truck_row(db, code: str) -> dict:
    rows = db.table("fleet_trucks").select("*").eq("truck_code", code).execute().data or []
    if not rows:
        raise FleetError(404, "TRUCK_NOT_FOUND", "Truck not found")
    return rows[0]


def get_truck(db, code: str, stale_after: int) -> TruckOut:
    row = get_truck_row(db, code)
    return truck_out(row, now=utc_now(), stale_after=stale_after, active=_active_by_truck(db, [row["id"]]).get(row["id"]),
                     driver_name=_driver_names(db, [row]).get(row.get("driver_id")))


def truck_for_driver(db, driver_id: str) -> dict | None:
    rows = db.table("fleet_trucks").select("*").eq("driver_id", driver_id).execute().data or []
    return rows[0] if rows else None


def get_request_by_public_id(db, public_id: str) -> dict:
    rows = db.table("fleet_collection_requests").select("*").eq("public_id", public_id).execute().data or []
    if not rows:
        raise FleetError(404, "REQUEST_NOT_FOUND", "Request not found")
    return rows[0]


def request_view(row: dict) -> dict:
    return {
        "request_id": row["public_id"], "source": row["source_type"], "source_id": row["source_id"],
        "reference": row.get("reference"), "status": row["status"], "category": row["category"],
        "priority": row["priority"], "estimated_quantity_kg": float(row["estimated_kg"]),
        "estimated_quantity_source": row["estimated_kg_source"], "latitude": row["lat"], "longitude": row["lon"],
        "area": row.get("area"), "address": row.get("address"), "created_at": row.get("created_at"),
    }


def assignment_view(row: dict, request: dict | None = None, truck_code: str | None = None) -> dict:
    out = {
        "id": row["id"], "status": row["status"], "reserved_kg": float(row["reserved_kg"]),
        "actual_kg": None if row.get("actual_kg") is None else float(row["actual_kg"]),
        "leftover_kg": None if row.get("leftover_kg") is None else float(row["leftover_kg"]),
        "assigned_at": row.get("assigned_at"), "completed_at": row.get("completed_at"),
        "truck_id": truck_code,
    }
    if request:
        out["request"] = request_view(request)
    return out


def assignments_with_context(db, rows: list[dict]) -> list[dict]:
    if not rows:
        return []
    reqs = {r["id"]: r for r in db.table("fleet_collection_requests").select("*")
            .in_("id", sorted({a["request_id"] for a in rows})).execute().data or []}
    trucks = {t["id"]: t["truck_code"] for t in db.table("fleet_trucks").select("id, truck_code")
              .in_("id", sorted({a["truck_id"] for a in rows})).execute().data or []}
    return [assignment_view(a, reqs.get(a["request_id"]), trucks.get(a["truck_id"])) for a in rows]
