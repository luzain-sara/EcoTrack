"""Recommendation = eligibility -> routing -> ranking -> snapshot. NEVER mutates capacity (BR-02).

`build()` is pure given its inputs. `recommend_for_request()` reads the live fleet and `save()` stores
the snapshot through fleet_save_recommendation (status-guarded SQL). Approval always revalidates in SQL.
"""
from dataclasses import dataclass, field
from typing import Any

from app.fleet import rpc
from app.fleet.constants import ACTIVE_ASSIGNMENT_STATUSES
from app.fleet.domain import utc_now
from app.fleet.services.eligibility import TruckFacts, evaluate
from app.fleet.services.ranking import explain, rank, score_truck
from app.fleet.services.routing import RoutingService
from app.fleet.settings import FleetSettings


@dataclass
class Recommendation:
    candidates: list[dict[str, Any]] = field(default_factory=list)
    rejected: list[dict[str, Any]] = field(default_factory=list)
    routing_method: str = "STRAIGHT_LINE_ESTIMATE"
    routing_fallback_reason: str | None = None

    @property
    def best(self) -> dict[str, Any] | None:
        return self.candidates[0] if self.candidates else None


def build(*, request: dict, trucks: list[TruckFacts], now, settings: FleetSettings, routing: RoutingService) -> Recommendation:
    required = float(request["estimated_kg"])
    eligible, rejected = [], []
    for t in sorted(trucks, key=lambda x: x.code):
        reasons = evaluate(t, category=request["category"], required_kg=required, now=now,
                           stale_after_seconds=settings.gps_stale_after_seconds, max_active=settings.max_active_assignments)
        if reasons:
            rejected.append({"truck_id": t.code, "reasons": [{"code": r.code, "message": r.message} for r in reasons]})
        else:
            eligible.append(t)
    if not eligible:
        return Recommendation(rejected=rejected)

    route = routing.route([(t.code, t.lat, t.lon) for t in eligible], request["lat"], request["lon"])
    scored = [score_truck(code=t.code, registration=t.registration, driver_name=t.driver_name,
                          distance_km=route.legs[t.code][0], eta_minutes=route.legs[t.code][1],
                          available_kg=t.available_kg, required_kg=required, max_capacity_kg=t.max_capacity_kg,
                          active_assignments=t.active_assignments, priority=request["priority"]) for t in eligible]
    candidates = []
    for n, s in enumerate(rank(scored), start=1):
        candidates.append({"rank": n, "truck_id": s.code, "registration": s.registration, "driver_name": s.driver_name,
                           "distance_km": s.distance_km, "eta_minutes": s.eta_minutes,
                           "available_capacity_kg": s.available_kg, "available_after_kg": s.available_after_kg,
                           "score": s.score, "reasons": explain(s, rank_no=n, required_kg=required, method=route.method)})
    return Recommendation(candidates, rejected, route.method, route.fallback_reason)


def load_truck_facts(db, request: dict) -> list[TruckFacts]:
    """One read of the live fleet. Role check for E6 and the active-task counts come from the database."""
    rows = db.table("fleet_trucks").select("*").execute().data or []
    active = db.table("fleet_assignments").select("truck_id, request_id, status").in_(
        "status", sorted(ACTIVE_ASSIGNMENT_STATUSES)).execute().data or []
    driver_ids = sorted({r["driver_id"] for r in rows if r.get("driver_id")})
    profiles = {p["id"]: p for p in (db.table("profiles").select("id, full_name, role").in_("id", driver_ids)
                                     .execute().data or [])} if driver_ids else {}
    out = []
    for r in rows:
        mine = [a for a in active if a["truck_id"] == r["id"]]
        p = profiles.get(r.get("driver_id"))
        out.append(TruckFacts(
            code=r["truck_code"], registration=r["registration"], status=r["status"],
            max_capacity_kg=float(r["max_capacity_kg"]), current_load_kg=float(r["current_load_kg"]),
            reserved_kg=float(r["reserved_kg"]), waste_types=tuple(r.get("waste_types") or ()),
            lat=r.get("last_lat"), lon=r.get("last_lon"), gps_at=_ts(r.get("last_gps_at")),
            driver_id=r.get("driver_id"), driver_name=(p or {}).get("full_name"),
            driver_is_driver=bool(p and p.get("role") == "driver"),
            active_assignments=len(mine), has_active_for_request=any(a["request_id"] == request["id"] for a in mine)))
    return out


def _ts(value):
    from app.fleet.repository import _ts as parse
    return parse(value)


def recommend_for_request(db, request: dict, settings: FleetSettings, routing: RoutingService) -> Recommendation:
    return build(request=request, trucks=load_truck_facts(db, request), now=utc_now(), settings=settings, routing=routing)


def snapshot(rec: Recommendation, now) -> dict[str, Any]:
    return {"candidates": rec.candidates, "rejected": rec.rejected, "routing_method": rec.routing_method,
            "routing_fallback_reason": rec.routing_fallback_reason, "generated_at": now.isoformat()}


def save(db, request_uuid: str, rec: Recommendation, *, quote: bool) -> dict:
    """Persist through SQL. `saved` is False when the request moved on (never overwritten)."""
    best = rec.best
    return rpc.call(db, "fleet_save_recommendation", request=request_uuid, snapshot=snapshot(rec, utc_now()),
                    truck_code=best["truck_id"] if best else None, quote=quote)
