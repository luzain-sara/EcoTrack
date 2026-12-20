"""Phase 3 pure logic: eligibility, ranking, routing, the demo scenario. No database, no network."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from app.fleet.services.eligibility import TruckFacts, evaluate
from app.fleet.services.ranking import rank, score_truck
from app.fleet.services.recommendation import build
from app.fleet.services.routing import RoutingService, haversine_km
from app.fleet.settings import FleetSettings

NOW = datetime(2026, 12, 20, 9, 30, tzinfo=timezone.utc)
SETTINGS = FleetSettings(_env_file=None)       # defaults, independent of backend/.env
VECTORS = json.loads((Path(__file__).resolve().parents[2] / "supabase" / "tests" / "fleet_vectors.json").read_text("utf8"))


def truck(code="TR-001", *, load=100, reserved=0, status="ACTIVE", driver="driver", gps_age_s=30, waste=("GENERAL",),
          active=0, lat=12.9719, lon=77.6412, max_kg=500, mine=False):
    return TruckFacts(code=code, registration=f"KA-{code}", status=status, max_capacity_kg=max_kg, current_load_kg=load,
                      reserved_kg=reserved, waste_types=tuple(waste), lat=None if gps_age_s is None else lat,
                      lon=None if gps_age_s is None else lon,
                      gps_at=None if gps_age_s is None else NOW - timedelta(seconds=gps_age_s),
                      driver_id=None if driver == "none" else f"d-{code}", driver_name=None if driver == "none" else f"Driver {code}",
                      driver_is_driver=driver == "driver", active_assignments=active, has_active_for_request=mine)


def request(**kw):
    return {"id": "r1", "category": "OVERFLOWING_BIN", "estimated_kg": 180, "lat": 12.9784, "lon": 77.6408,
            "priority": "MEDIUM", **kw}


def run(trucks, req=None, routing=None):
    return build(request=req or request(), trucks=trucks, now=NOW, settings=SETTINGS, routing=routing or RoutingService())


def demo_fleet():
    return [truck("TR-001", load=450, reserved=0, lat=12.9719, lon=77.6412),
            truck("TR-002", load=200, reserved=100, lat=12.9805, lon=77.6340, active=1),
            truck("TR-003", load=100, reserved=50, lat=12.9609, lon=77.6387, active=1)]


# ----------------------------------------------------------------------------- AC-01: the documented demo
def test_demo_scenario_pins_the_documented_numbers():
    rec = run(demo_fleet())
    assert [(c["truck_id"], c["score"]) for c in rec.candidates] == [("TR-002", 8.25), ("TR-003", 11.23)]
    first, second = rec.candidates
    assert (first["distance_km"], first["eta_minutes"], first["available_capacity_kg"], first["available_after_kg"]) == (1.08, 3.25, 200, 20)
    assert (second["distance_km"], second["eta_minutes"], second["available_capacity_kg"], second["available_after_kg"]) == (2.74, 8.23, 350, 170)
    assert rec.routing_method == "STRAIGHT_LINE_ESTIMATE" and rec.routing_fallback_reason is None
    assert [r["rank"] for r in rec.candidates] == [1, 2]


def test_demo_closest_truck_is_rejected_for_capacity_with_a_readable_reason():
    rejected = {r["truck_id"]: r["reasons"] for r in run(demo_fleet()).rejected}
    assert list(rejected) == ["TR-001"]
    assert rejected["TR-001"] == [{"code": "INSUFFICIENT_CAPACITY",
                                   "message": "Needs 180 kg but only 50 kg free (500 max − 450 load − 0 reserved)"}]


def test_demo_reasons_are_templated_sentences():
    reasons = run(demo_fleet()).candidates[0]["reasons"]
    assert reasons[0].startswith("Closest eligible truck: about 3 min (1.1 km, straight-line estimate)")
    assert "Has 200 kg free; this job needs 180 kg, leaving 20 kg" in reasons
    assert "Carries 1 other active task (+3 min workload penalty)" in reasons
    assert "Would be left with under 10% free capacity (+2 min penalty)" in reasons


def test_recommendation_never_mutates_its_inputs():
    fleet = demo_fleet()
    before = [(t.current_load_kg, t.reserved_kg, t.active_assignments) for t in fleet]
    run(fleet); run(fleet)
    assert [(t.current_load_kg, t.reserved_kg, t.active_assignments) for t in fleet] == before


# ----------------------------------------------------------------------------- explicit outcomes
def test_all_trucks_full_is_an_explicit_empty_result_not_an_error():
    rec = run([truck("TR-001", load=480), truck("TR-002", load=450, reserved=40)])
    assert rec.best is None and rec.candidates == []
    assert {r["truck_id"] for r in rec.rejected} == {"TR-001", "TR-002"}
    assert all(r["reasons"][0]["code"] == "INSUFFICIENT_CAPACITY" for r in rec.rejected)


def test_no_trucks_at_all_is_an_empty_result():
    rec = run([])
    assert rec.best is None and rec.rejected == []


def test_exceeding_the_largest_truck_says_split_the_job():
    rec = run([truck()], request(estimated_kg=900))
    assert rec.rejected[0]["reasons"][0]["code"] == "EXCEEDS_MAX_CAPACITY"
    assert "split" in rec.rejected[0]["reasons"][0]["message"]


def test_stale_gps_truck_is_rejected_even_if_it_is_the_closest():
    rec = run([truck("TR-001", gps_age_s=500), truck("TR-002", lat=12.99, lon=77.60)])
    assert [c["truck_id"] for c in rec.candidates] == ["TR-002"]
    assert rec.rejected[0]["reasons"][0]["code"] == "GPS_NOT_FRESH"


def test_gps_exactly_at_the_threshold_is_still_fresh():
    assert evaluate(truck(gps_age_s=120), category="OTHER", required_kg=10, now=NOW, stale_after_seconds=120, max_active=3) == []
    assert evaluate(truck(gps_age_s=121), category="OTHER", required_kg=10, now=NOW, stale_after_seconds=120, max_active=3)[0].code == "GPS_NOT_FRESH"


@pytest.mark.parametrize("kw,code", [({"driver": "none"}, "NO_DRIVER"), ({"driver": "citizen"}, "NO_DRIVER"),
                                     ({"status": "MAINTENANCE"}, "TRUCK_NOT_ACTIVE"), ({"status": "OFFLINE"}, "TRUCK_NOT_ACTIVE"),
                                     ({"status": "UNAVAILABLE"}, "TRUCK_NOT_ACTIVE"), ({"active": 3}, "TOO_MANY_ASSIGNMENTS"),
                                     ({"mine": True}, "ALREADY_ASSIGNED_TO_REQUEST")])
def test_unavailable_trucks_are_rejected_with_their_code(kw, code):
    rec = run([truck(**kw)], request(estimated_kg=50))
    assert rec.best is None and rec.rejected[0]["reasons"][0]["code"] == code


def test_hazardous_waste_only_goes_to_hazardous_trucks():
    rec = run([truck("TR-001"), truck("TR-002", waste=("GENERAL", "HAZARDOUS"))], request(category="HAZARDOUS_WASTE", estimated_kg=50))
    assert [c["truck_id"] for c in rec.candidates] == ["TR-002"]
    assert rec.rejected[0]["reasons"][0]["code"] == "WASTE_TYPE_MISMATCH"


# ----------------------------------------------------------------------------- ranking
def _score(**kw):
    base = dict(code="T", registration="R", driver_name=None, distance_km=1, eta_minutes=3.25, available_kg=200,
                required_kg=100, max_capacity_kg=500, active_assignments=0, priority="MEDIUM")
    return score_truck(**{**base, **kw})


@pytest.mark.parametrize("priority,w", [("HIGH", 1.5), ("MEDIUM", 3.0), ("LOW", 6.0)])
def test_workload_penalty_depends_on_priority(priority, w):
    assert _score(active_assignments=2, priority=priority).workload_penalty == 2 * w


def test_tight_fit_penalty_boundary_is_strictly_below_ten_percent():
    assert _score(available_kg=150, required_kg=100).tight_fit_penalty == 0         # 50 left = exactly 10 %
    assert _score(available_kg=149, required_kg=100).tight_fit_penalty == 2         # 49 left < 10 %


def test_scores_are_rounded_to_two_places_before_comparison():
    assert _score(eta_minutes=3.2549).eta_minutes == 3.25 and _score(eta_minutes=3.2549).score == 3.25


def test_ties_break_on_the_lower_truck_code_regardless_of_input_order():
    a, b = _score(code="TR-009"), _score(code="TR-002")
    assert [s.code for s in rank([a, b])] == ["TR-002", "TR-009"] == [s.code for s in rank([b, a])]


def test_ranking_is_deterministic_across_shuffled_input():
    fleet = [truck(c, lat=12.97 + i / 100, lon=77.64) for i, c in enumerate(["TR-005", "TR-001", "TR-003", "TR-002"])]
    order = lambda f: [c["truck_id"] for c in run(f, request(estimated_kg=10)).candidates]
    assert order(fleet) == order(list(reversed(fleet))) == order(sorted(fleet, key=lambda t: t.code))


def test_travel_time_dominates_extra_capacity():
    far_roomy = truck("TR-001", load=0, lat=13.05, lon=77.70)
    near_snug = truck("TR-002", load=300, lat=12.9786, lon=77.6410)
    assert run([far_roomy, near_snug], request(estimated_kg=180)).best["truck_id"] == "TR-002"


def test_a_busy_but_close_truck_still_wins_when_workload_is_small():
    busy_near = truck("TR-001", active=2, lat=12.9785, lon=77.6409)
    idle_far = truck("TR-002", lat=13.02, lon=77.70)
    assert run([busy_near, idle_far], request(estimated_kg=10, priority="HIGH")).best["truck_id"] == "TR-001"


# ----------------------------------------------------------------------------- shared SQL/Python vectors
def _vector_truck(spec):
    d = {**VECTORS["truck_defaults"], **spec}
    return truck(load=d["load"], reserved=d["reserved"], status=d["status"], driver=d["driver"], gps_age_s=d["gps_age_s"],
                 waste=d["waste"], active=d["active"], max_kg=d["max"])


def unified_outcome(reasons):
    codes = {r.code for r in reasons}
    capacity = {"INSUFFICIENT_CAPACITY", "EXCEEDS_MAX_CAPACITY"} & codes
    others = codes - capacity - {"ALREADY_ASSIGNED_TO_REQUEST"}
    if others:
        return sorted(others)
    return ["INSUFFICIENT_CAPACITY"] if capacity else []


@pytest.mark.parametrize("case", VECTORS["cases"], ids=lambda c: c["name"])
def test_shared_vectors_python_side(case):
    req = {**VECTORS["request_defaults"], **case.get("request", {})}
    reasons = evaluate(_vector_truck(case.get("truck", {})), category=req["category"], required_kg=req["kg"], now=NOW,
                       stale_after_seconds=120, max_active=3)
    assert unified_outcome(reasons) == case["expect"]


# ----------------------------------------------------------------------------- routing
def test_haversine_known_distance():
    assert haversine_km(12.9716, 77.5946, 13.0827, 80.2707) == pytest.approx(290.4, abs=1.5)      # Bengaluru -> Chennai
    assert haversine_km(1, 1, 1, 1) == 0


def osrm(handler, **kw):
    return RoutingService(osrm_base_url="http://osrm.invalid", transport=httpx.MockTransport(handler), **kw)


def ok_table(request):
    n = len(str(request.url.params["sources"]).split(";"))
    return httpx.Response(200, json={"code": "Ok", "durations": [[120.0 + 60 * i] for i in range(n)],
                                     "distances": [[1000.0 * (i + 1)] for i in range(n)]})


def test_osrm_success_uses_road_numbers_for_every_candidate():
    rec = run(demo_fleet()[1:], routing=osrm(ok_table))
    assert rec.routing_method == "ROAD_OSRM" and rec.routing_fallback_reason is None
    assert [(c["truck_id"], c["eta_minutes"], c["distance_km"]) for c in rec.candidates] == [("TR-003", 3.0, 2.0), ("TR-002", 2.0, 1.0)]   # road numbers can legitimately reorder
    assert "road estimate" in rec.candidates[0]["reasons"][0]


@pytest.mark.parametrize("handler", [
    lambda r: httpx.Response(500),
    lambda r: httpx.Response(200, json={"code": "NoRoute"}),
    lambda r: httpx.Response(200, text="not json"),
    lambda r: httpx.Response(200, json={"code": "Ok", "durations": [[60.0], [None]], "distances": [[900.0], [None]]}),   # partial
    lambda r: (_ for _ in ()).throw(httpx.ConnectError("refused")),
    lambda r: (_ for _ in ()).throw(httpx.ReadTimeout("slow")),
], ids=["http500", "noroute", "badjson", "partial", "refused", "timeout"])
def test_any_routing_failure_falls_back_for_ALL_candidates(handler):
    rec = run(demo_fleet()[1:], routing=osrm(handler))
    assert rec.routing_method == "STRAIGHT_LINE_ESTIMATE" and rec.routing_fallback_reason
    assert [(c["truck_id"], c["score"]) for c in rec.candidates] == [("TR-002", 8.25), ("TR-003", 11.23)]     # same numbers as no-OSRM


def test_the_retry_shares_one_deadline_and_stops_when_time_is_up():
    calls, ticks = [], iter([0.0, 0.0, 5.0, 5.0, 5.0, 5.0])
    def handler(r):
        calls.append(1)
        return httpx.Response(503)
    rec = run(demo_fleet()[1:], routing=osrm(handler, timeout_seconds=2.0, clock=lambda: next(ticks)))
    assert rec.routing_method == "STRAIGHT_LINE_ESTIMATE" and len(calls) == 1          # second attempt skipped: budget spent


def test_a_flaky_first_attempt_is_retried_once():
    calls = []
    def handler(r):
        calls.append(1)
        return httpx.Response(503) if len(calls) == 1 else ok_table(r)
    assert run(demo_fleet()[1:], routing=osrm(handler)).routing_method == "ROAD_OSRM" and len(calls) == 2


def test_osrm_answers_are_cached_for_a_minute():
    calls = []
    def handler(r):
        calls.append(1)
        return ok_table(r)
    svc = osrm(handler)
    run(demo_fleet()[1:], routing=svc); run(demo_fleet()[1:], routing=svc)
    assert len(calls) == 1


def test_no_osrm_url_never_touches_the_network():
    def boom(r):
        raise AssertionError("network used")
    assert run(demo_fleet(), routing=RoutingService(transport=httpx.MockTransport(boom))).routing_method == "STRAIGHT_LINE_ESTIMATE"
