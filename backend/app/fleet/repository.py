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


FOLLOW_UP_MAX_DEPTH = 50          # the same cap fleet_chain_root uses; a real chain is 1-3 deep
_FINISHED = ("COLLECTED", "CANCELLED")
_IN_BATCH = 100
_FOLLOW_UP_PAGE = 100


def follow_up_counts(db, rows: list[dict]) -> dict[str, dict[str, int]]:
    """Counts of the follow-up requests (the whole descendant chain) of each request, by internal id. COUNTS ONLY: a child's id,
    source and details are never returned, so a source-scoped key learns nothing it may not read.

    A follow-up is a request whose parent_request_id leads back to this request: the DRIVER_ASSISTANCE leftover a partial
    collection creates, its own leftover, an EXTRA_WASTE / TRUCK_FULL assistance request while the parent is still being served.
      open_follow_ups       descendants (any depth) not yet COLLECTED or CANCELLED: waste is still owed or on its way
      cancelled_follow_ups  descendants (any depth) that an official CANCELLED: that leftover will not be collected by the fleet
    The walk passes through finished intermediate requests (a CANCELLED child's own children still count). One query per level for
    ALL requests of the page (no N+1), paginated children, a visited set, and the 50-level cap.
    Incomplete or looping chains fail closed instead of returning a misleading zero."""
    counts = {r["id"]: {"open_follow_ups": 0, "cancelled_follow_ups": 0} for r in rows}
    # (request id, the listed request whose chain it belongs to). A listed request may also be the child of another listed one, so
    # each listed request keeps its own visited set: the page's order and contents never change a request's counts.
    frontier = {(r["id"], r["id"]) for r in rows}
    seen = set(frontier)
    for depth in range(FOLLOW_UP_MAX_DEPTH + 1):
        if not frontier:
            break
        tops_of: dict[str, list[str]] = {}
        for node, top in frontier:
            tops_of.setdefault(node, []).append(top)
        ids = sorted(tops_of)
        found: list[dict] = []
        for i in range(0, len(ids), _IN_BATCH):
            offset = 0
            while True:
                page = (db.table("fleet_collection_requests").select("id, parent_request_id, status")
                        .in_("parent_request_id", ids[i:i + _IN_BATCH]).order("id")
                        .range(offset, offset + _FOLLOW_UP_PAGE - 1).execute().data or [])
                if not page:
                    break
                found += page
                offset += len(page)
        if found and depth == FOLLOW_UP_MAX_DEPTH:
            raise FleetError(409, "FOLLOW_UP_OPEN", "The follow-up chain exceeds the supported depth",
                             {"reason": "CHAIN_TOO_DEEP"})
        frontier = set()
        for child in found:
            for top in tops_of.get(child["parent_request_id"], []):
                if (child["id"], top) in seen:
                    raise FleetError(409, "FOLLOW_UP_OPEN", "The follow-up chain contains a parent loop",
                                     {"reason": "CHAIN_MALFORMED"})
                seen.add((child["id"], top))
                frontier.add((child["id"], top))
                if child["status"] == "CANCELLED":
                    counts[top]["cancelled_follow_ups"] += 1
                elif child["status"] not in _FINISHED:
                    counts[top]["open_follow_ups"] += 1
    return counts


def request_details(db, rows: list[dict]) -> list[dict]:
    """`request_view` plus the reconciliation fields Member 3 reads (additive, Phase 6A), batched (no N+1):
      truck_id           truck of the CURRENT assignment (the active one; else the most recent one), null if never assigned
      assignment_status  that assignment's status (ASSIGNED/ACCEPTED/EN_ROUTE/ARRIVED/COMPLETED/CANCELLED/DECLINED), null if none
      cancelled_at       when the REQUEST was cancelled (status CANCELLED only), from the audit trail; null otherwise
      collected_at       (Phase 6C.2) when this request's own collection finished: completed_at of its COMPLETED assignment, only while
                         status is COLLECTED; null otherwise (the leftover chain is NOT included)
      open_follow_ups / cancelled_follow_ups   counts over the whole follow-up chain (Phase 6C.2, see follow_up_counts)
    A reassignment shows up as a new truck_id, an officer cancelling an assignment as assignment_status CANCELLED
    while the request goes back to OPEN / PENDING_APPROVAL."""
    if not rows:
        return []
    follow_ups = follow_up_counts(db, rows)
    ids = sorted({r["id"] for r in rows})
    by_request: dict[str, list[dict]] = {}
    for a in (db.table("fleet_assignments").select("*").in_("request_id", ids).order("assigned_at", desc=True)
              .execute().data or []):
        by_request.setdefault(a["request_id"], []).append(a)
    for lst in by_request.values():       # newest first; a tie on assigned_at and created_at (one transaction) is broken by supersedes_assignment_id
        lst.sort(key=lambda a: (str(a.get("assigned_at") or ""), str(a.get("created_at") or ""),
                                1 if a.get("supersedes_assignment_id") else 0), reverse=True)     # a row that supersedes another is newer
    trucks = {t["id"]: t["truck_code"] for t in db.table("fleet_trucks").select("id, truck_code")
              .in_("id", sorted({a["truck_id"] for lst in by_request.values() for a in lst})).execute().data or []} \
        if by_request else {}
    cancelled = sorted({r["id"] for r in rows if r["status"] == "CANCELLED"})
    cancelled_at: dict[str, Any] = {}
    if cancelled:
        for log in (db.table("audit_logs").select("entity_id, created_at").eq("action", "REQUEST_CANCELLED")
                    .eq("entity_type", "collection_request").in_("entity_id", cancelled)
                    .order("created_at", desc=True).execute().data or []):
            cancelled_at.setdefault(log["entity_id"], log["created_at"])      # newest first: the latest cancellation wins
    out = []
    for r in rows:
        mine = by_request.get(r["id"], [])
        current = next((a for a in mine if a["status"] in ACTIVE_ASSIGNMENT_STATUSES), mine[0] if mine else None)
        done = [str(a["completed_at"]) for a in mine if a["status"] == "COMPLETED" and a.get("completed_at")]
        out.append({**request_view(r),
                    "collected_at": max(done) if r["status"] == "COLLECTED" and done else None,
                    "truck_id": trucks.get(current["truck_id"]) if current else None,
                    "assignment_status": current["status"] if current else None,
                    "cancelled_at": cancelled_at.get(r["id"]), **follow_ups[r["id"]]})
    return out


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
