"""Phase 3 through the REAL routers: create-with-recommendation, refresh, quote semantics, approval
revalidation, no substitution, dynamic dispatch, callbacks endpoints. Database = ScriptedDatabase
(rpc results scripted and name-checked against migrations 003/004), fleet rows = in-memory tables."""
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app.fleet.routers.dispatch import get_routing
from app.fleet.services.routing import RoutingService
from app.main import app
from tests.conftest import auth
from tests.test_fleet_operations_api import M1_KEY, M3_KEY, client, key, member3_create_payload, sdb  # noqa: F401 (fixtures)


@pytest.fixture(autouse=True)
def _default_engine_settings(monkeypatch):
    """The pinned numbers must not depend on a developer's backend/.env."""
    from app.fleet.settings import get_fleet_settings
    cfg = get_fleet_settings()
    for name, value in dict(road_factor=1.4, average_speed_kmh=20.0, gps_stale_after_seconds=120, max_active_assignments=3,
                            osrm_base_url="", collection_status_url="", routing_timeout_seconds=2.0).items():
        monkeypatch.setattr(cfg, name, value)


def now_iso(offset_s=0):
    return (datetime.now(timezone.utc) - timedelta(seconds=offset_s)).isoformat()


def add_truck(sdb, code, *, load, reserved, lat, lon, gps_age=20, status="ACTIVE", driver="ok", active=0, waste=("GENERAL",)):
    tid = "t-" + code
    driver_id = None
    if driver != "none":
        driver_id = "d-" + code
        sdb.rows("profiles").append({"id": driver_id, "full_name": f"Driver {code}", "role": "driver" if driver == "ok" else "citizen"})
    sdb.rows("fleet_trucks").append({"id": tid, "truck_code": code, "registration": f"KA-{code}", "status": status,
                                     "max_capacity_kg": 500, "current_load_kg": load, "reserved_kg": reserved,
                                     "waste_types": list(waste), "driver_id": driver_id, "last_lat": lat, "last_lon": lon,
                                     "last_gps_at": None if gps_age is None else now_iso(gps_age)})
    for i in range(active):
        sdb.rows("fleet_assignments").append({"id": f"a-{code}-{i}", "truck_id": tid, "request_id": f"other-{code}-{i}", "status": "ASSIGNED"})


def demo_fleet(sdb):
    add_truck(sdb, "TR-001", load=450, reserved=0, lat=12.9719, lon=77.6412)
    add_truck(sdb, "TR-002", load=200, reserved=100, lat=12.9805, lon=77.6340, active=1)
    add_truck(sdb, "TR-003", load=100, reserved=50, lat=12.9609, lon=77.6387, active=1)


def stateful_save(sdb, req):
    """fleet_save_recommendation as the SQL behaves (status guard, quote only for key callers)."""
    state = {"version": 0, "quoted": None}

    def save(p):
        if req["status"] not in ("OPEN", "PENDING_APPROVAL", "NO_TRUCK_AVAILABLE"):
            return {"ok": True, "saved": False, "request": dict(req), "recommendation_version": state["version"], "quoted_truck_id": state["quoted"]}
        req["status"] = "PENDING_APPROVAL" if p["p_truck_code"] else "NO_TRUCK_AVAILABLE"
        if p["p_quote"]:
            state["version"] += 1
            state["quoted"] = p["p_truck_code"]
        return {"ok": True, "saved": True, "request": dict(req), "recommendation_version": state["version"], "quoted_truck_id": state["quoted"]}
    sdb.script("fleet_save_recommendation", save)
    return state


def primary_request(**kw):
    return {"id": str(uuid.uuid4()), "request_id": "DR-5001", "public_id": "DR-5001", "status": "OPEN", "estimated_kg": 180,
            "estimated_kg_source": "PROVIDED", "lat": 12.9784, "lon": 77.6408, "category": "OVERFLOWING_BIN",
            "priority": "MEDIUM", "source_type": "CITIZEN_COMPLAINT", "source_id": "c-1", **kw}


def create(client, sdb, req, headers=None, **payload):
    sdb.script("fleet_create_request", {"ok": True, "is_new": True, "request": req})
    body = member3_create_payload(**{"estimated_quantity_kg": 180, "category": "OVERFLOWING_BIN", "latitude": 12.9784,
                                     "longitude": 77.6408, **payload})
    return client.post("/api/dispatch/requests", json=body, headers=headers or key(M3_KEY))


# ----------------------------------------------------------------------------- the documented demo through the API
def test_demo_scenario_over_the_api(client, sdb):
    demo_fleet(sdb)
    req = primary_request(); stateful_save(sdb, req)
    response = create(client, sdb, req)
    assert response.status_code == 201, response.text          # a NEW request is 201 (contract); a repeat is 200
    body = response.json()
    assert body["status"] == "PENDING_APPROVAL" and body["routing_method"] == "STRAIGHT_LINE_ESTIMATE"
    assert [(c["truck_id"], c["score"]) for c in body["candidates"]] == [("TR-002", 8.25), ("TR-003", 11.23)]
    assert body["rejected"][0]["truck_id"] == "TR-001" and body["rejected"][0]["reasons"][0]["code"] == "INSUFFICIENT_CAPACITY"
    # Member 3 reads exactly these six fields from recommended_truck and stores the whole object
    assert body["recommended_truck"] == {"truck_id": "TR-002", "registration": "KA-TR-002", "driver_name": "Driver TR-002",
                                         "distance_km": 1.08, "available_capacity_kg": 200, "eta_minutes": 3}
    assert body["recommendation_version"] == 1 and body["recommended_at"]


def test_a_recommendation_never_reserves_or_changes_capacity(client, sdb):
    demo_fleet(sdb)
    req = primary_request(); stateful_save(sdb, req)
    before = [dict(t) for t in sdb.rows("fleet_trucks")]
    create(client, sdb, req)
    client.post("/api/dispatch/requests/DR-5001/recommendation", headers=auth("admin"))
    assert sdb.rows("fleet_trucks") == before
    assert {n for n, _ in sdb.calls} <= {"fleet_create_request", "fleet_save_recommendation"}    # no approve/reserve/adjust call


# ----------------------------------------------------------------------------- quote semantics (BR-16)
def test_only_a_key_caller_changes_the_quoted_truck_and_version(client, sdb):
    demo_fleet(sdb)
    req = primary_request(); state = stateful_save(sdb, req)
    create(client, sdb, req)
    assert (state["quoted"], state["version"]) == ("TR-002", 1)
    sdb.rows("fleet_collection_requests").append({**req, "recommendation_version": 1})
    for _ in range(3):                                                  # dashboard refreshes
        assert client.post("/api/dispatch/requests/DR-5001/recommendation", headers=auth("admin")).status_code == 200
    assert (state["quoted"], state["version"]) == ("TR-002", 1)
    quotes = [p["p_quote"] for n, p in sdb.calls if n == "fleet_save_recommendation"]
    assert quotes == [True, False, False, False]


def test_an_admin_created_bin_request_is_not_quoted(client, sdb):
    demo_fleet(sdb)
    req = primary_request(source_type="SMART_BIN"); stateful_save(sdb, req)
    create(client, sdb, req, headers=auth("admin"), source="SMART_BIN")
    assert sdb.last("fleet_save_recommendation")["p_quote"] is False


def test_refresh_is_refused_once_a_request_is_assigned(client, sdb):
    sdb.rows("fleet_collection_requests").append(primary_request(status="ASSIGNED"))
    r = client.post("/api/dispatch/requests/DR-5001/recommendation", headers=auth("admin"))
    assert r.status_code == 409 and r.json()["code"] == "REQUEST_NOT_APPROVABLE"
    assert sdb.calls == []


def test_refresh_requires_a_login_or_key_and_respects_key_scope(client, sdb):
    sdb.rows("fleet_collection_requests").append(primary_request(source_type="CITIZEN_COMPLAINT"))
    assert client.post("/api/dispatch/requests/DR-5001/recommendation").status_code in (401, 503)
    assert client.post("/api/dispatch/requests/DR-5001/recommendation", headers=auth("asha")).status_code == 403
    assert client.post("/api/dispatch/requests/DR-5001/recommendation", headers=key(M1_KEY)).status_code == 404   # bins key cannot see complaints


# ----------------------------------------------------------------------------- explicit outcomes
def test_no_eligible_truck_is_an_http_200_with_reasons(client, sdb):
    add_truck(sdb, "TR-001", load=480, reserved=0, lat=12.97, lon=77.64)
    add_truck(sdb, "TR-002", load=100, reserved=0, lat=12.98, lon=77.64, gps_age=900)
    add_truck(sdb, "TR-003", load=100, reserved=0, lat=12.98, lon=77.64, driver="none")
    add_truck(sdb, "TR-004", load=100, reserved=0, lat=12.98, lon=77.64, status="MAINTENANCE")
    req = primary_request(); stateful_save(sdb, req)
    body = create(client, sdb, req).json()
    assert body["status"] == "NO_TRUCK_AVAILABLE" and body["recommended_truck"] is None and body["candidates"] == []
    codes = {r["truck_id"]: r["reasons"][0]["code"] for r in body["rejected"]}
    assert codes == {"TR-001": "INSUFFICIENT_CAPACITY", "TR-002": "GPS_NOT_FRESH", "TR-003": "NO_DRIVER", "TR-004": "TRUCK_NOT_ACTIVE"}
    assert sdb.last("fleet_save_recommendation")["p_truck_code"] is None


def test_a_driver_profile_with_the_wrong_role_is_not_available(client, sdb):
    add_truck(sdb, "TR-001", load=0, reserved=0, lat=12.97, lon=77.64, driver="citizen")
    req = primary_request(); stateful_save(sdb, req)
    assert create(client, sdb, req).json()["rejected"][0]["reasons"][0]["code"] == "NO_DRIVER"


def test_a_truck_with_a_stale_gps_loses_to_a_farther_fresh_one(client, sdb):
    add_truck(sdb, "TR-001", load=0, reserved=0, lat=12.9785, lon=77.6409, gps_age=3000)
    add_truck(sdb, "TR-002", load=0, reserved=0, lat=13.0, lon=77.7)
    req = primary_request(); stateful_save(sdb, req)
    assert create(client, sdb, req).json()["recommended_truck"]["truck_id"] == "TR-002"


# ----------------------------------------------------------------------------- routing failure
def test_routing_failure_falls_back_and_says_so(client, sdb):
    demo_fleet(sdb)
    app.dependency_overrides[get_routing] = lambda: RoutingService(
        osrm_base_url="http://osrm.invalid", transport=httpx.MockTransport(lambda r: httpx.Response(500)))
    req = primary_request(); stateful_save(sdb, req)
    body = create(client, sdb, req).json()
    assert body["routing_method"] == "STRAIGHT_LINE_ESTIMATE" and "OSRM unavailable" in body["routing_fallback_reason"]
    assert [c["truck_id"] for c in body["candidates"]] == ["TR-002", "TR-003"]


# ----------------------------------------------------------------------------- duplicates and dynamic dispatch
def test_a_repeat_post_for_an_assigned_request_returns_the_assigned_truck_without_recomputing(client, sdb):
    demo_fleet(sdb)
    req = primary_request(status="ASSIGNED")
    sdb.rows("fleet_assignments").append({"id": "a1", "request_id": req["id"], "truck_id": "t-TR-002", "status": "ASSIGNED"})
    sdb.script("fleet_create_request", {"ok": True, "is_new": False, "request": req})
    body = client.post("/api/dispatch/requests", json=member3_create_payload(), headers=key(M3_KEY)).json()
    assert body["status"] == "ASSIGNED" and body["is_new"] is False and body["recommended_truck"]["truck_id"] == "TR-002"
    assert body["candidates"] == [] and body["routing_method"] is None
    assert not [n for n, _ in sdb.calls if n == "fleet_save_recommendation"]


def test_a_new_request_while_trucks_are_busy_counts_their_commitments(client, sdb):
    """Dynamic dispatch: TR-002 already carries 2 tasks (reserved), the new job still ranks it with workload penalty."""
    add_truck(sdb, "TR-002", load=100, reserved=200, lat=12.9786, lon=77.6410, active=2)
    add_truck(sdb, "TR-003", load=100, reserved=0, lat=12.9609, lon=77.6387, active=0)
    req = primary_request(estimated_kg=100); stateful_save(sdb, req)
    body = create(client, sdb, req, estimated_quantity_kg=100).json()
    scores = {c["truck_id"]: c for c in body["candidates"]}
    assert scores["TR-002"]["available_capacity_kg"] == 200 and scores["TR-002"]["available_after_kg"] == 100
    assert any("2 other active tasks (+6 min" in r for r in scores["TR-002"]["reasons"])


def test_a_saturated_truck_is_excluded_from_further_assignments(client, sdb):
    add_truck(sdb, "TR-001", load=0, reserved=0, lat=12.9785, lon=77.6409, active=3)
    req = primary_request(); stateful_save(sdb, req)
    assert create(client, sdb, req).json()["rejected"][0]["reasons"][0]["code"] == "TOO_MANY_ASSIGNMENTS"


def test_recommendation_that_lost_the_race_reports_the_current_state_and_never_overwrites(client, sdb):
    demo_fleet(sdb)
    req = primary_request()
    sdb.script("fleet_save_recommendation", {"ok": True, "saved": False, "recommendation_version": 4, "quoted_truck_id": None,
                                             "request": {**req, "status": "ASSIGNED"}})
    sdb.script("fleet_create_request", {"ok": True, "is_new": False, "request": req})
    body = client.post("/api/dispatch/requests", json=member3_create_payload(), headers=key(M3_KEY)).json()
    assert body["status"] == "ASSIGNED" and body["recommended_truck"] is None and body["candidates"] == []


# ----------------------------------------------------------------------------- approval: revalidation, no substitution
def put_quoted(sdb, truck_code="TR-002", version=1, **kw):
    sdb.rows("fleet_trucks").append({"id": "t-" + truck_code, "truck_code": truck_code})
    row = primary_request(quoted_truck_id="t-" + truck_code, recommendation_version=version, **kw)
    sdb.rows("fleet_collection_requests").append(row)
    return row


def test_a_body_less_approve_reserves_only_the_quoted_truck(client, sdb):
    row = put_quoted(sdb)
    sdb.script("fleet_approve_quoted", {"ok": True, "idempotent_replay": False, "request": {"status": "ASSIGNED"},
                                            "truck": {"truck_id": "TR-002"}, "assignment": {"id": "a1", "reserved_kg": 180}})
    assert client.post("/api/dispatch/requests/DR-5001/approve", headers=key(M3_KEY)).status_code == 200
    assert sdb.last("fleet_approve_quoted")["p_truck_code"] is None          # resolved in SQL under the request lock


def test_capacity_changed_before_approval_is_a_409_and_no_other_truck_is_substituted(client, sdb):
    put_quoted(sdb)
    sdb.rows("fleet_trucks").append({"id": "t-TR-003", "truck_code": "TR-003"})          # a perfectly good alternative exists
    sdb.script("fleet_approve_quoted", {"ok": False, "code": "INSUFFICIENT_CAPACITY", "message": "The truck does not have enough free capacity",
                                            "extra": {"available_kg": 20, "required_kg": 180}})
    r = client.post("/api/dispatch/requests/DR-5001/approve", headers=key(M3_KEY))
    assert r.status_code == 409 and r.json()["code"] == "INSUFFICIENT_CAPACITY" and r.json()["extra"]["available_kg"] == 20
    assert [p["p_truck_code"] for n, p in sdb.calls if n == "fleet_approve_quoted"] == [None]   # exactly one attempt; no retry on another truck


def test_an_ineligible_quoted_truck_returns_the_failing_codes(client, sdb):
    put_quoted(sdb)
    sdb.script("fleet_approve_quoted", {"ok": False, "code": "TRUCK_NOT_ELIGIBLE", "message": "not eligible",
                                            "extra": {"reasons": [{"code": "GPS_NOT_FRESH", "message": "No recent GPS position"}]}})
    r = client.post("/api/dispatch/requests/DR-5001/approve", headers=key(M3_KEY))
    assert r.status_code == 409 and r.json()["extra"]["reasons"][0]["code"] == "GPS_NOT_FRESH"


def test_approving_a_stale_recommendation_version_is_refused_before_any_reservation(client, sdb):
    put_quoted(sdb, version=3)
    sdb.script("fleet_approve_quoted", {"ok": False, "code": "STALE_RECOMMENDATION", "message": "changed", "extra": {"current_version": 3}})
    r = client.post("/api/dispatch/requests/DR-5001/approve", headers=key(M3_KEY), json={"recommendation_version": 2})
    assert r.status_code == 409 and r.json()["code"] == "STALE_RECOMMENDATION" and r.json()["extra"]["current_version"] == 3
    assert sdb.last("fleet_approve_quoted")["p_expected_version"] == 2          # compared in SQL, under the lock


def test_approving_the_current_recommendation_version_goes_through(client, sdb):
    put_quoted(sdb, version=3)
    sdb.script("fleet_approve_quoted", {"ok": True, "idempotent_replay": False, "request": {"status": "ASSIGNED"},
                                            "truck": {"truck_id": "TR-002"}, "assignment": {"id": "a1", "reserved_kg": 180}})
    assert client.post("/api/dispatch/requests/DR-5001/approve", headers=key(M3_KEY), json={"recommendation_version": 3}).status_code == 200
    assert sdb.last("fleet_approve_quoted")["p_expected_version"] == 3


def test_duplicate_approve_is_an_idempotent_replay(client, sdb):
    put_quoted(sdb)
    sdb.script("fleet_approve_quoted", {"ok": True, "idempotent_replay": True, "request": {"status": "ASSIGNED"},
                                            "truck": {"truck_id": "TR-002"}, "assignment": {"id": "a1", "reserved_kg": 180}})
    r = client.post("/api/dispatch/requests/DR-5001/approve", headers=key(M3_KEY))
    assert r.status_code == 200 and r.json()["idempotent_replay"] is True


# ----------------------------------------------------------------------------- reassignment suggestion (cancel -> advisory)
def test_cancelling_an_assignment_attaches_a_fresh_suggestion_but_reserves_nothing(client, sdb):
    demo_fleet(sdb)
    req = primary_request(); stateful_save(sdb, req)
    sdb.rows("fleet_collection_requests").append(req)
    a = str(uuid.uuid4())
    sdb.script("fleet_cancel_assignment", {"ok": True, "released_kg": 180, "idempotent_replay": False,
                                           "assignment": {"status": "CANCELLED", "request_uuid": req["id"]}})
    r = client.post(f"/api/fleet/assignments/{a}/cancel", headers=auth("admin"), json={"reason": "breakdown"})
    assert r.status_code == 200 and r.json()["released_kg"] == 180
    suggestion = r.json()["reassignment_suggestion"]
    assert suggestion["recommended_truck"]["truck_id"] == "TR-002" and suggestion["status"] == "PENDING_APPROVAL"
    assert not [n for n, _ in sdb.calls if n == "fleet_approve_quoted"]      # a NEW approval is still required


def test_a_failing_suggestion_never_undoes_the_cancellation(client, sdb):
    sdb.script("fleet_cancel_assignment", {"ok": True, "released_kg": 5, "idempotent_replay": False,
                                           "assignment": {"status": "CANCELLED", "request_uuid": "missing"}})
    r = client.post(f"/api/fleet/assignments/{uuid.uuid4()}/cancel", headers=auth("admin"), json={"reason": "x"})
    assert r.status_code == 200 and r.json()["reassignment_suggestion"] is None


# ----------------------------------------------------------------------------- callbacks endpoints
def test_callback_endpoints_are_staff_only(client, sdb):
    for call in (lambda h: client.get("/api/dispatch/callbacks", headers=h), lambda h: client.post("/api/dispatch/callbacks/retry", headers=h)):
        assert call(auth("asha")).status_code == 403 and call(auth("driver")).status_code == 403
        assert call(key(M3_KEY)).status_code in (401, 403)


def test_callbacks_listing_and_retry_when_disabled(client, sdb):
    sdb.rows("fleet_collection_requests").append(primary_request(callback_pending="COLLECTED", callback_attempts=1000,
                                                                 updated_at=now_iso()))
    listing = client.get("/api/dispatch/callbacks", headers=auth("admin")).json()
    assert listing["configured"] is False and listing["items"] == [{"request_id": "DR-5001", "status": "COLLECTED", "attempts": 1000, "parked": True}]
    assert client.post("/api/dispatch/callbacks/retry", headers=auth("admin")).json() == {
        "configured": False, "attempted": 0, "delivered": 0, "retry": 0, "parked": 0}
