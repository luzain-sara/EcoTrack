"""Phase 2 API tests (Member 2) against the REAL app and routers.

The database is a ScriptedDatabase: rpc results are scripted, and every rpc call is checked against
the parameter names in migration 003. So these tests prove routing, authorisation, key scope,
request shaping and error mapping. They do NOT prove the SQL logic: that is supabase/tests/fleet_ops.test.mjs.
"""
import re
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.db import get_db
from app.fleet import rpc
from app.fleet.settings import get_fleet_settings
from app.main import app
from tests.conftest import auth
from tests.fleet_helpers import MIGRATION, MIGRATION_006, MIGRATION_007, ScriptedDatabase, Seq, ok_truck, pg_error, sql_signatures

M3_KEY, M1_KEY, GPS_KEY = "m3-key-for-tests", "m1-key-for-tests", "gps-key-for-tests"
A_UUID = str(uuid.uuid4())


def key(value):
    return {"X-Integration-Key": value}


@pytest.fixture
def sdb(monkeypatch):
    monkeypatch.setattr(get_settings(), "dispatch_api_key", M3_KEY)
    monkeypatch.setattr(get_fleet_settings(), "fleet_member1_key", M1_KEY)
    monkeypatch.setattr(get_fleet_settings(), "fleet_gps_key", GPS_KEY)
    fake = ScriptedDatabase()
    fake.add_user("admin", role="admin", name="Admin")
    fake.add_user("asha", name="Asha")
    fake.add_user("driver", role="driver", name="Driver One")
    fake.add_user("driver2", role="driver", name="Driver Two")
    app.dependency_overrides[get_db] = lambda: fake
    yield fake
    app.dependency_overrides.clear()


@pytest.fixture
def client(sdb):
    return TestClient(app)


def member3_create_payload(**kw):
    return {"source": "CITIZEN_COMPLAINT", "source_id": "complaint-1", "reference": "BLR-CMP-1001",
            "latitude": 12.9719, "longitude": 77.6412, "category": "ROAD_DUMPING", "priority": "MEDIUM", **kw}


def request_json(**kw):
    return {"id": str(uuid.uuid4()), "request_id": "DR-5001", "status": "OPEN", "estimated_kg": 200,
            "estimated_kg_source": "CATEGORY_DEFAULT", "lat": 12.9719, "lon": 77.6412, "category": "ROAD_DUMPING",
            "priority": "MEDIUM", **kw}


@pytest.fixture(autouse=True)
def _default_save_recommendation(sdb):
    """The SQL function's behaviour for a fresh request: PENDING_APPROVAL with a truck, else NO_TRUCK_AVAILABLE."""
    sdb.script("fleet_save_recommendation", lambda p: {
        "ok": True, "saved": True, "recommendation_version": 1 if p["p_quote"] else 0, "quoted_truck_id": None,
        "request": request_json(status="PENDING_APPROVAL" if p["p_truck_code"] else "NO_TRUCK_AVAILABLE")})


# ===================================================================== authorisation
FLEET_ROUTES = [
    ("get", "/api/fleet/trucks"), ("post", "/api/fleet/trucks"), ("get", "/api/fleet/trucks/TR-001"),
    ("patch", "/api/fleet/trucks/TR-001"), ("post", "/api/fleet/trucks/TR-001/load-adjustment"),
    ("get", "/api/fleet/trucks/TR-001/locations"), ("get", "/api/fleet/assignments"),
    ("get", f"/api/fleet/assignments/{A_UUID}"), ("post", f"/api/fleet/assignments/{A_UUID}/cancel"),
    ("get", "/api/fleet/assistance-requests"), ("get", "/api/fleet/invariants"), ("get", "/api/fleet/drivers"),
]


@pytest.mark.parametrize("method,path", FLEET_ROUTES)
def test_fleet_routes_need_an_admin(client, sdb, method, path):
    assert getattr(client, method)(path).status_code == 401
    for who in ("asha", "driver"):
        response = getattr(client, method)(path, headers=auth(who))
        assert response.status_code == 403, (who, path)
    assert sdb.calls == []


DRIVER_ROUTES = [
    ("get", "/api/driver/me"), ("post", f"/api/driver/assignments/{A_UUID}/accept"),
    ("post", f"/api/driver/assignments/{A_UUID}/decline"), ("post", f"/api/driver/assignments/{A_UUID}/en-route"),
    ("post", f"/api/driver/assignments/{A_UUID}/arrive"), ("post", f"/api/driver/assignments/{A_UUID}/complete"),
    ("post", "/api/driver/assistance"), ("post", "/api/driver/location"), ("post", "/api/driver/truck/unload"),
]


@pytest.mark.parametrize("method,path", DRIVER_ROUTES)
def test_driver_routes_are_for_drivers_only(client, sdb, method, path):
    assert getattr(client, method)(path).status_code == 401
    for who in ("asha", "admin"):
        assert getattr(client, method)(path, headers=auth(who)).status_code == 403
    assert sdb.calls == []


@pytest.mark.parametrize("method,path", [("post", "/api/dispatch/requests"), ("get", "/api/dispatch/requests"),
                                         ("get", "/api/dispatch/requests/DR-5001"),
                                         ("post", "/api/dispatch/requests/DR-5001/approve"),
                                         ("post", "/api/dispatch/requests/DR-5001/cancel")])
def test_dispatch_routes_reject_missing_wrong_and_empty_keys(client, sdb, method, path):
    send = getattr(client, method)
    assert send(path).status_code == 401
    assert send(path, headers=key("wrong")).status_code == 401
    assert send(path, headers=key("")).status_code == 401
    assert send(path, headers=key(GPS_KEY)).status_code == 401           # the gps key has no dispatch scope
    assert send(path, headers=auth("asha")).status_code == 403            # a citizen is not staff
    assert sdb.calls == []


def test_unconfigured_keys_never_authenticate(client, sdb, monkeypatch):
    monkeypatch.setattr(get_settings(), "dispatch_api_key", "")
    monkeypatch.setattr(get_fleet_settings(), "fleet_member1_key", "")
    response = client.post("/api/dispatch/requests", json=member3_create_payload(), headers=key(""))
    assert response.status_code == 503 and response.json()["code"] == "NOT_CONFIGURED"
    assert sdb.calls == []


# ===================================================================== dispatch: create
def test_member3_create_payload_is_accepted_and_no_eligible_truck_is_an_explicit_200(client, sdb):
    sdb.script("fleet_create_request", {"ok": True, "is_new": True, "reopened": False, "request": request_json()})
    response = client.post("/api/dispatch/requests", json=member3_create_payload(), headers=key(M3_KEY))
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["request_id"] == "DR-5001" and body["status"] == "NO_TRUCK_AVAILABLE" and body["is_new"] is True
    assert body["recommended_truck"] is None and body["candidates"] == [] and body["routing_method"] == "STRAIGHT_LINE_ESTIMATE"
    assert sdb.last("fleet_save_recommendation")["p_truck_code"] is None
    assert body["estimated_quantity_kg"] == 200 and body["estimated_quantity_source"] == "CATEGORY_DEFAULT"
    sent = sdb.last("fleet_create_request")
    assert sent["p_source"] == "CITIZEN_COMPLAINT" and sent["p_source_id"] == "complaint-1"
    assert sent["p_estimated_kg"] == 200 and sent["p_estimated_kg_source"] == "CATEGORY_DEFAULT"
    assert sent["p_actor_kind"] == "INTEGRATION"
    assert not any(n == "fleet_approve_quoted" for n, _ in sdb.calls)            # creating never reserves


def test_a_provided_estimate_is_used_and_labelled(client, sdb):
    sdb.script("fleet_create_request", {"ok": True, "is_new": True, "request": request_json(estimated_kg=75, estimated_kg_source="PROVIDED")})
    client.post("/api/dispatch/requests", json=member3_create_payload(source="SMART_BIN", source_id="bin-1", reference="bin-1-C1", estimated_quantity_kg=75), headers=key(M1_KEY))
    sent = sdb.last("fleet_create_request")
    assert (sent["p_estimated_kg"], sent["p_estimated_kg_source"]) == (75, "PROVIDED")


@pytest.mark.parametrize("category", ["SUSPICIOUS_OBJECT", "POSSIBLE_HUMAN_REMAINS", "BIOMEDICAL_WASTE", "CHEMICAL_HAZARD"])
def test_serious_incidents_are_rejected_with_their_own_error_code(client, sdb, category):
    response = client.post("/api/dispatch/requests", json=member3_create_payload(category=category), headers=key(M3_KEY))
    assert response.status_code == 422
    assert response.json()["code"] == "SERIOUS_INCIDENT_NOT_DISPATCHABLE"
    assert sdb.calls == []


@pytest.mark.parametrize("override", [{"latitude": 200}, {"longitude": -181}, {"source_id": ""}, {"category": "NOPE"},
                                      {"priority": "URGENT"}, {"source": "MOON"}, {"estimated_quantity_kg": -5}])
def test_invalid_create_bodies_keep_the_standard_422_shape(client, sdb, override):
    response = client.post("/api/dispatch/requests", json=member3_create_payload(**override), headers=key(M3_KEY))
    assert response.status_code == 422
    assert isinstance(response.json()["detail"], list)
    assert sdb.calls == []


def test_a_key_can_only_create_requests_for_its_own_source(client, sdb):
    complaint, bin_ = member3_create_payload(), member3_create_payload(source="SMART_BIN", source_id="bin-1")
    assert client.post("/api/dispatch/requests", json=complaint, headers=key(M1_KEY)).status_code == 403
    assert client.post("/api/dispatch/requests", json=bin_, headers=key(M3_KEY)).status_code == 403
    assert client.post("/api/dispatch/requests", json=complaint, headers=auth("admin")).status_code == 403
    assert sdb.calls == []


def test_an_admin_can_create_bin_requests(client, sdb):
    sdb.script("fleet_create_request", {"ok": True, "is_new": True, "request": request_json()})
    response = client.post("/api/dispatch/requests", json=member3_create_payload(source="SMART_BIN"), headers=auth("admin"))
    assert response.status_code == 201
    assert sdb.last("fleet_create_request")["p_actor_kind"] == "USER"


def test_a_collected_complaint_is_not_dispatched_again(client, sdb):
    sdb.script("fleet_create_request", {"ok": False, "code": "REQUEST_ALREADY_COLLECTED", "message": "already collected", "extra": {}})
    response = client.post("/api/dispatch/requests", json=member3_create_payload(), headers=key(M3_KEY))
    assert response.status_code == 409 and response.json()["code"] == "REQUEST_ALREADY_COLLECTED"


# ===================================================================== dispatch: approve / cancel / read
def put_request(sdb, source="CITIZEN_COMPLAINT", **kw):
    row = {"id": str(uuid.uuid4()), "public_id": "DR-5001", "source_type": source, "source_id": "x", "reference": None,
           "status": "OPEN", "category": "OTHER", "priority": "LOW", "estimated_kg": 50, "estimated_kg_source": "PROVIDED",
           "lat": 1.0, "lon": 1.0, "quoted_truck_id": None, "created_at": "2026-12-19T09:00:00+00:00", **kw}
    sdb.rows("fleet_collection_requests").append(row)
    return row


def test_approve_without_a_body_and_without_a_recommendation_is_refused_cleanly(client, sdb):
    put_request(sdb)
    sdb.script("fleet_approve_quoted", {"ok": False, "code": "NO_RECOMMENDATION", "message": "No truck has been recommended for this request yet"})
    response = client.post("/api/dispatch/requests/DR-5001/approve", headers=key(M3_KEY))
    assert response.status_code == 409 and response.json()["code"] == "NO_RECOMMENDATION"
    assert sdb.last("fleet_approve_quoted")["p_truck_code"] is None          # the database decides, under the lock


def test_approve_without_a_body_uses_the_quoted_truck(client, sdb):
    truck_id = str(uuid.uuid4())
    sdb.rows("fleet_trucks").append({"id": truck_id, "truck_code": "TR-002"})
    req = put_request(sdb, quoted_truck_id=truck_id)
    sdb.script("fleet_approve_quoted", {"ok": True, "idempotent_replay": False, "request": {"status": "ASSIGNED"},
                                            "truck": {"truck_id": "TR-002"}, "assignment": {"id": A_UUID, "reserved_kg": 50}})
    response = client.post("/api/dispatch/requests/DR-5001/approve", headers=key(M3_KEY))
    assert response.status_code == 200, response.text
    assert response.json()["truck_id"] == "TR-002" and response.json()["reserved_kg"] == 50
    sent = sdb.last("fleet_approve_quoted")
    # the quote is NEVER resolved in Python (that was a read-then-approve race): the SQL reads it under the row lock
    assert (sent["p_request"], sent["p_truck_code"], sent["p_expected_version"]) == (req["id"], None, None)
    assert (sent["p_actor"], sent["p_actor_kind"], sent["p_asserted_by"]) == (None, "INTEGRATION", "complaints")


def test_approval_failures_map_to_http_errors_with_details(client, sdb):
    put_request(sdb)
    sdb.script("fleet_approve_quoted", {"ok": False, "code": "TRUCK_NOT_ELIGIBLE", "message": "not eligible",
                                            "extra": {"reasons": [{"code": "GPS_NOT_FRESH", "message": "x"}]}})
    response = client.post("/api/dispatch/requests/DR-5001/approve", json={"truck_id": "TR-001"}, headers=key(M3_KEY))
    assert response.status_code == 409 and response.json()["code"] == "TRUCK_NOT_ELIGIBLE"
    assert response.json()["extra"]["reasons"][0]["code"] == "GPS_NOT_FRESH"


def test_an_admin_clicking_approve_on_a_complaint_is_left_to_the_database_rule(client, sdb):
    put_request(sdb)
    sdb.script("fleet_approve_quoted", {"ok": False, "code": "APPROVAL_VIA_SOURCE_REQUIRED", "message": "use the complaint page"})
    response = client.post("/api/dispatch/requests/DR-5001/approve", json={"truck_id": "TR-001"}, headers=auth("admin"))
    assert response.status_code == 403 and response.json()["code"] == "APPROVAL_VIA_SOURCE_REQUIRED"
    assert sdb.last("fleet_approve_quoted")["p_actor_kind"] == "USER"


def test_a_key_cannot_reach_another_sources_requests(client, sdb):
    put_request(sdb, source="SMART_BIN")
    for send, path in ((client.get, "/api/dispatch/requests/DR-5001"), (client.post, "/api/dispatch/requests/DR-5001/approve"),
                       (client.post, "/api/dispatch/requests/DR-5001/cancel")):
        response = send(path, headers=key(M3_KEY), **({"json": {"reason": "x"}} if path.endswith("cancel") else {}))
        assert response.status_code == 404 and response.json()["code"] == "REQUEST_NOT_FOUND", path
    assert sdb.calls == []


def test_staff_can_cancel_assistance_children_but_not_complaints(client, sdb):
    put_request(sdb, source="DRIVER_ASSISTANCE", public_id="DR-7")
    put_request(sdb, source="CITIZEN_COMPLAINT", public_id="DR-8")
    sdb.script("fleet_cancel_request", {"ok": True, "released_kg": 0, "request": {"status": "CANCELLED"}})
    assert client.post("/api/dispatch/requests/DR-7/cancel", json={"reason": "spurious"}, headers=auth("admin")).status_code == 200
    refused = client.post("/api/dispatch/requests/DR-8/cancel", json={"reason": "x"}, headers=auth("admin"))
    assert refused.status_code == 403 and refused.json()["code"] == "SOURCE_NOT_ALLOWED"
    assert client.get("/api/dispatch/requests/DR-7", headers=auth("admin")).status_code == 200


def test_serious_category_with_stray_whitespace_or_case_is_still_caught(client, sdb):
    response = client.post("/api/dispatch/requests", json=member3_create_payload(category=" chemical_hazard "), headers=key(M3_KEY))
    assert response.json()["code"] == "SERIOUS_INCIDENT_NOT_DISPATCHABLE"


def test_unknown_request_is_404(client, sdb):
    assert client.get("/api/dispatch/requests/DR-9999", headers=key(M3_KEY)).status_code == 404


def test_listing_is_limited_to_the_callers_sources(client, sdb):
    put_request(sdb, source="SMART_BIN", public_id="DR-1")
    put_request(sdb, source="CITIZEN_COMPLAINT", public_id="DR-2")
    mine = client.get("/api/dispatch/requests", headers=key(M3_KEY)).json()
    assert [r["request_id"] for r in mine] == ["DR-2"]
    admin_view = client.get("/api/dispatch/requests", headers=auth("admin")).json()
    assert sorted(r["request_id"] for r in admin_view) == ["DR-1", "DR-2"]       # staff see every source
    put_request(sdb, source="DRIVER_ASSISTANCE", public_id="DR-3")
    only = client.get("/api/dispatch/requests?source=DRIVER_ASSISTANCE", headers=auth("admin")).json()
    assert [r["request_id"] for r in only] == ["DR-3"]
    assert client.get("/api/dispatch/requests?source=DRIVER_ASSISTANCE", headers=key(M3_KEY)).json() == []
    assert client.get("/api/dispatch/requests?limit=101", headers=key(M3_KEY)).status_code == 422


def test_cancel_passes_reason_and_releases(client, sdb):
    put_request(sdb)
    sdb.script("fleet_cancel_request_guarded", {"ok": True, "released_kg": 50, "request": {"status": "CANCELLED"}})
    response = client.post("/api/dispatch/requests/DR-5001/cancel", json={"reason": "complaint rejected"}, headers=key(M3_KEY))
    assert response.status_code == 200 and response.json() == {"request_id": "DR-5001", "status": "CANCELLED", "released_kg": 50}
    sent = sdb.last("fleet_cancel_request_guarded")
    assert sent["p_reason"] == "complaint rejected" and sent["p_actor_kind"] == "INTEGRATION"
    assert sent["p_block_in_progress"] is True            # a source key is always guarded
    assert not [n for n, _ in sdb.calls if n == "fleet_cancel_request"]
    assert client.post("/api/dispatch/requests/DR-5001/cancel", json={}, headers=key(M3_KEY)).status_code == 422


def test_a_source_key_cannot_cancel_a_started_collection(client, sdb):
    """Phase 6A: EN_ROUTE / ARRIVED -> 409 REQUEST_IN_PROGRESS in Member 3's exact error shape; nothing else is called."""
    put_request(sdb)
    sdb.script("fleet_cancel_request_guarded", {
        "ok": False, "code": "REQUEST_IN_PROGRESS", "message": "Collection has already started for this request; a fleet officer must cancel it",
        "extra": {"status": "IN_PROGRESS", "assignment_status": "EN_ROUTE"}})
    response = client.post("/api/dispatch/requests/DR-5001/cancel", json={"reason": "complaint rejected"}, headers=key(M3_KEY))
    assert response.status_code == 409
    assert response.json() == {"detail": "Collection has already started for this request; a fleet officer must cancel it",
                               "code": "REQUEST_IN_PROGRESS", "extra": {"status": "IN_PROGRESS", "assignment_status": "EN_ROUTE"}}
    assert [n for n, _ in sdb.calls if n.startswith("fleet_cancel")] == ["fleet_cancel_request_guarded"]


def test_staff_cancellation_is_never_guarded(client, sdb):
    put_request(sdb, source="SMART_BIN", source_id="BIN-1")
    sdb.script("fleet_cancel_request", {"ok": True, "released_kg": 20, "request": {"status": "CANCELLED"}})
    response = client.post("/api/dispatch/requests/DR-5001/cancel", json={"reason": "bin emptied"}, headers=auth("admin"))
    assert response.status_code == 200 and response.json()["released_kg"] == 20
    assert sdb.last("fleet_cancel_request")["p_actor_kind"] == "USER"
    assert not [n for n, _ in sdb.calls if n == "fleet_cancel_request_guarded"]


def test_key_cancel_fails_closed_when_migration_006_is_not_applied(client, sdb):
    put_request(sdb)
    sdb.script("fleet_cancel_request_guarded", pg_error("PGRST202", "Could not find the function public.fleet_cancel_request_guarded"))
    response = client.post("/api/dispatch/requests/DR-5001/cancel", json={"reason": "x"}, headers=key(M3_KEY))
    assert response.status_code == 503 and response.json()["code"] == "MIGRATION_REQUIRED"
    assert not [n for n, _ in sdb.calls if n == "fleet_cancel_request"]       # no silent unguarded fallback
    assert "fleet_cancel_request_guarded" not in response.text


# ===================================================================== fleet management
def truck_row(code="TR-001", **kw):
    return {"id": "id-" + code, "truck_code": code, "registration": "KA-01-1000", "status": "ACTIVE", "max_capacity_kg": 500,
            "current_load_kg": 0, "reserved_kg": 0, "waste_types": ["GENERAL"], **kw}


def test_register_a_truck(client, sdb):
    sdb.script("fleet_create_truck", {"ok": True, "truck": ok_truck("TR-100")})
    sdb.rows("fleet_trucks").append(truck_row("TR-100", max_capacity_kg=800))
    response = client.post("/api/fleet/trucks", headers=auth("admin"), json={
        "truck_id": "TR-100", "registration": "KA-01-1000", "max_capacity_kg": 800})
    assert response.status_code == 201, response.text
    assert response.json()["truck_id"] == "TR-100" and response.json()["max_capacity_kg"] == 800
    sent = sdb.last("fleet_create_truck")
    assert sent["p_truck_code"] == "TR-100" and sent["p_waste_types"] == ["GENERAL"]


def test_truck_response_carries_the_capacity_fields_the_contract_promises(client, sdb):
    # regression (found by the hosted run): properties were not serialized, so they were missing
    sdb.rows("fleet_trucks").append(truck_row("TR-100", max_capacity_kg=500, current_load_kg=200, reserved_kg=100))
    body = client.get("/api/fleet/trucks/TR-100", headers=auth("admin")).json()
    assert (body["available_capacity_kg"], body["utilization_pct"], body["committed_pct"]) == (200, 40.0, 60.0)


@pytest.mark.parametrize("body", [{"truck_id": "bad code", "registration": "KA-01", "max_capacity_kg": 100},
                                  {"truck_id": "TR-1", "registration": "KA-01-1", "max_capacity_kg": 0},
                                  {"truck_id": "TR-1", "registration": "KA-01-1", "max_capacity_kg": 100, "reserved_kg": 5},
                                  {"truck_id": "TR-1", "registration": "KA-01-1", "max_capacity_kg": 100, "waste_types": ["TOXIC"]}])
def test_register_validation(client, sdb, body):
    assert client.post("/api/fleet/trucks", headers=auth("admin"), json=body).status_code == 422
    assert sdb.calls == []


def test_duplicate_truck_is_a_409(client, sdb):
    sdb.script("fleet_create_truck", {"ok": False, "code": "DUPLICATE_TRUCK", "message": "exists"})
    response = client.post("/api/fleet/trucks", headers=auth("admin"),
                           json={"truck_id": "TR-1", "registration": "KA-01-1", "max_capacity_kg": 100})
    assert response.status_code == 409 and response.json()["code"] == "DUPLICATE_TRUCK"


@pytest.mark.parametrize("field", ["reserved_kg", "current_load_kg", "last_lat", "last_gps_at", "truck_id"])
def test_a_truck_patch_can_never_set_reserved_load_or_gps(client, sdb, field):
    response = client.patch("/api/fleet/trucks/TR-001", headers=auth("admin"), json={field: 1})
    assert response.status_code == 422
    assert sdb.calls == []


def test_patch_sends_only_what_was_given(client, sdb):
    sdb.script("fleet_update_truck", {"ok": True, "truck": ok_truck(), "released_kg": 0})
    sdb.rows("fleet_trucks").append(truck_row(status="MAINTENANCE"))
    response = client.patch("/api/fleet/trucks/TR-001", headers=auth("admin"), json={"status": "MAINTENANCE", "cancel_assignments": True})
    assert response.status_code == 200, response.text
    sent = sdb.last("fleet_update_truck")
    assert sent["p_changes"] == {"status": "MAINTENANCE"} and sent["p_cancel_assignments"] is True


def test_capacity_below_commitments_is_reported(client, sdb):
    sdb.script("fleet_update_truck", {"ok": False, "code": "CAPACITY_BELOW_COMMITMENTS", "message": "too low",
                                      "extra": {"current_load_kg": 200, "reserved_kg": 100}})
    response = client.patch("/api/fleet/trucks/TR-002", headers=auth("admin"), json={"max_capacity_kg": 250})
    assert response.status_code == 409 and response.json()["extra"]["reserved_kg"] == 100


def test_there_is_no_way_to_delete_a_truck(client, sdb):
    assert client.delete("/api/fleet/trucks/TR-001", headers=auth("admin")).status_code == 405


def test_truck_list_reports_freshness_capacity_and_workload(client, sdb):
    now = datetime.now(timezone.utc)
    gps = {"last_lat": 12.9, "last_lon": 77.6, "last_gps_source": "SIMULATOR"}
    sdb.rows("fleet_trucks").extend([
        truck_row("TR-001", id="a", current_load_kg=450, last_gps_at=(now - timedelta(seconds=10)).isoformat(), **gps),
        truck_row("TR-002", id="b", current_load_kg=200, reserved_kg=100, last_gps_at=(now - timedelta(seconds=600)).isoformat(), **gps),
        truck_row("TR-003", id="c", status="OFFLINE", last_gps_at=None)])
    sdb.rows("fleet_assignments").extend([{"id": "x", "truck_id": "b", "status": "EN_ROUTE"}, {"id": "y", "truck_id": "b", "status": "COMPLETED"}])
    trucks = {t["truck_id"]: t for t in client.get("/api/fleet/trucks", headers=auth("admin")).json()}
    assert trucks["TR-001"]["location"]["freshness"] == "FRESH"
    assert trucks["TR-002"]["location"]["freshness"] == "STALE"
    assert trucks["TR-003"]["location"] is None
    assert (trucks["TR-002"]["active_assignments"], trucks["TR-002"]["activity"]) == (1, "EN_ROUTE")
    assert trucks["TR-002"]["current_load_kg"] == 200 and trucks["TR-002"]["reserved_kg"] == 100


def test_unknown_truck_is_404(client, sdb):
    assert client.get("/api/fleet/trucks/NOPE", headers=auth("admin")).json()["code"] == "TRUCK_NOT_FOUND"


def test_load_adjustment_and_reason(client, sdb):
    sdb.script("fleet_adjust_load", {"ok": False, "code": "LOAD_EXCEEDS_CAPACITY", "message": "too much", "extra": {"max_load_kg": 400}})
    response = client.post("/api/fleet/trucks/TR-001/load-adjustment", headers=auth("admin"), json={"new_load_kg": 900, "reason": "x"})
    assert response.status_code == 409
    assert client.post("/api/fleet/trucks/TR-001/load-adjustment", headers=auth("admin"), json={"new_load_kg": -1, "reason": "x"}).status_code == 422
    assert client.post("/api/fleet/trucks/TR-001/load-adjustment", headers=auth("admin"), json={"new_load_kg": 1, "reason": ""}).status_code == 422


def test_assignment_cancel_validates_the_id_and_reports_release(client, sdb):
    assert client.post("/api/fleet/assignments/not-a-uuid/cancel", headers=auth("admin"), json={"reason": "x"}).status_code == 404
    assert sdb.calls == []
    sdb.script("fleet_cancel_assignment", {"ok": True, "released_kg": 0, "idempotent_replay": True, "assignment": {"status": "CANCELLED"}})
    response = client.post(f"/api/fleet/assignments/{A_UUID}/cancel", headers=auth("admin"), json={"reason": "again"})
    assert response.json() == {"assignment_id": A_UUID, "status": "CANCELLED", "released_kg": 0, "idempotent_replay": True,
                               "reassignment_suggestion": None}


def test_invariants_endpoint(client, sdb):
    sdb.script("fleet_check_invariants", [])
    assert client.get("/api/fleet/invariants", headers=auth("admin")).json() == {"ok": True, "violations": []}
    sdb.script("fleet_check_invariants", [{"truck_code": "TR-001", "problem": "RESERVED_KG_MISMATCH"}])
    assert client.get("/api/fleet/invariants", headers=auth("admin")).json()["ok"] is False


# ===================================================================== GPS
GPS_BODY = {"latitude": 12.97, "longitude": 77.6, "recorded_at": "2026-12-19T09:00:00Z", "source": "SIMULATOR"}


def test_gps_ingest_with_the_gps_key(client, sdb):
    sdb.script("fleet_record_gps", {"ok": True, "accepted": True, "recorded_at": datetime.now(timezone.utc).isoformat()})
    response = client.post("/api/fleet/trucks/TR-001/location", json=GPS_BODY, headers=key(GPS_KEY))
    assert response.status_code == 200 and response.json()["accepted"] is True
    sent = sdb.last("fleet_record_gps")
    assert sent["p_truck_code"] == "TR-001" and sent["p_source"] == "SIMULATOR" and sent["p_future_tolerance_s"] == 60
    assert sent["p_recorded_at"].startswith("2026-12-19T09:00:00")


def test_gps_ingest_authorisation(client, sdb):
    assert client.post("/api/fleet/trucks/TR-001/location", json=GPS_BODY).status_code == 401
    assert client.post("/api/fleet/trucks/TR-001/location", json=GPS_BODY, headers=key("")).status_code == 401
    assert client.post("/api/fleet/trucks/TR-001/location", json=GPS_BODY, headers=key(M3_KEY)).status_code == 401
    assert client.post("/api/fleet/trucks/TR-001/location", json=GPS_BODY, headers=auth("driver")).status_code == 403
    assert sdb.calls == []


def test_an_accepted_but_old_gps_point_is_reported_stale(client, sdb):
    old = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
    sdb.script("fleet_record_gps", {"ok": True, "accepted": True, "recorded_at": old})
    assert client.post("/api/fleet/trucks/TR-001/location", json=GPS_BODY, headers=key(GPS_KEY)).json()["freshness"] == "STALE"
    fresh = datetime.now(timezone.utc).isoformat()
    sdb.script("fleet_record_gps", {"ok": True, "accepted": True, "recorded_at": fresh})
    assert client.post("/api/fleet/trucks/TR-001/location", json=GPS_BODY, headers=key(GPS_KEY)).json()["freshness"] == "FRESH"


def test_gps_out_of_order_is_reported_not_an_error(client, sdb):
    sdb.script("fleet_record_gps", {"ok": True, "accepted": False, "reason": "OUT_OF_ORDER", "last_recorded_at": "2026-12-19T09:05:00+00:00"})
    body = client.post("/api/fleet/trucks/TR-001/location", json=GPS_BODY, headers=key(GPS_KEY)).json()
    assert body["accepted"] is False and body["reason"] == "OUT_OF_ORDER"


def test_gps_future_timestamp_and_bad_input(client, sdb):
    sdb.script("fleet_record_gps", {"ok": False, "code": "TIMESTAMP_IN_FUTURE", "message": "future"})
    assert client.post("/api/fleet/trucks/TR-001/location", json=GPS_BODY, headers=key(GPS_KEY)).status_code == 422
    sdb.calls.clear()
    for bad in ({**GPS_BODY, "latitude": 91}, {**GPS_BODY, "recorded_at": "2026-12-19T09:00:00"}, {**GPS_BODY, "source": "X"},
                {**GPS_BODY, "extra": 1}):
        assert client.post("/api/fleet/trucks/TR-001/location", json=bad, headers=key(GPS_KEY)).status_code == 422
    assert sdb.calls == []


def test_location_history_is_bounded(client, sdb):
    sdb.rows("fleet_trucks").append(truck_row())
    assert client.get("/api/fleet/trucks/TR-001/locations?limit=201", headers=auth("admin")).status_code == 422
    assert client.get("/api/fleet/trucks/TR-001/locations?limit=5", headers=auth("admin")).status_code == 200


# ===================================================================== driver
def link_driver(sdb, token="driver", code="TR-001"):
    user_id = sdb.tokens[token]
    sdb.rows("fleet_trucks").append(truck_row(code, id="t-" + code, current_load_kg=100, reserved_kg=50, driver_id=user_id))
    return user_id


def test_driver_without_a_truck(client, sdb):
    body = client.get("/api/driver/me", headers=auth("driver")).json()
    assert body["truck"] is None and body["tasks"] == []
    assert client.post("/api/driver/location", json=GPS_BODY, headers=auth("driver")).status_code == 404
    assert sdb.calls == []


def test_driver_sees_only_their_own_truck_and_tasks(client, sdb):
    link_driver(sdb)
    sdb.rows("fleet_collection_requests").append({
        "id": "r1", "public_id": "DR-1", "source_type": "SMART_BIN", "source_id": "b", "status": "ASSIGNED", "category": "OTHER",
        "priority": "LOW", "estimated_kg": 50, "estimated_kg_source": "PROVIDED", "lat": 1, "lon": 1})
    sdb.rows("fleet_assignments").extend([
        {"id": "a1", "request_id": "r1", "truck_id": "t-TR-001", "status": "ASSIGNED", "reserved_kg": 50, "created_at": "2026-12-19T09:00:00+00:00"},
        {"id": "a2", "request_id": "r1", "truck_id": "someone-else", "status": "ASSIGNED", "reserved_kg": 10, "created_at": "2026-12-19T09:00:00+00:00"}])
    body = client.get("/api/driver/me", headers=auth("driver")).json()
    assert body["truck"]["truck_id"] == "TR-001" and [a["id"] for a in body["tasks"]] == ["a1"]
    assert client.get("/api/driver/me", headers=auth("driver2")).json()["truck"] is None


@pytest.mark.parametrize("action,to", [("accept", "ACCEPTED"), ("en-route", "EN_ROUTE"), ("arrive", "ARRIVED"), ("decline", "DECLINED")])
def test_driver_transitions_send_the_drivers_identity(client, sdb, action, to):
    uid = link_driver(sdb)
    sdb.script("fleet_transition_assignment", {"ok": True, "idempotent_replay": False, "assignment": {"status": to}})
    response = client.post(f"/api/driver/assignments/{A_UUID}/{action}", headers=auth("driver"))
    assert response.status_code == 200 and response.json()["status"] == to
    sent = sdb.last("fleet_transition_assignment")
    assert (sent["p_to"], sent["p_driver_id"], sent["p_actor"]) == (to, uid, uid)


def test_another_drivers_assignment_is_404(client, sdb):
    sdb.script("fleet_transition_assignment", {"ok": False, "code": "ASSIGNMENT_NOT_FOUND", "message": "Assignment not found"})
    response = client.post(f"/api/driver/assignments/{A_UUID}/accept", headers=auth("driver2"))
    assert response.status_code == 404 and response.json()["code"] == "ASSIGNMENT_NOT_FOUND"
    assert client.post("/api/driver/assignments/not-a-uuid/accept", headers=auth("driver")).status_code == 404


def test_complete_validates_the_weight_and_reports_overload(client, sdb):
    link_driver(sdb)
    url = f"/api/driver/assignments/{A_UUID}/complete"
    for bad in ({"actual_kg": 0}, {"actual_kg": -3}, {}, {"actual_kg": 5, "leftover_kg": -1}, {"actual_kg": 5, "extra": 1}):
        assert client.post(url, json=bad, headers=auth("driver")).status_code == 422
    assert sdb.calls == []
    sdb.script("fleet_complete_assignment", {"ok": False, "code": "LOAD_EXCEEDS_CAPACITY", "message": "does not fit",
                                             "extra": {"max_actual_kg": 120}})
    response = client.post(url, json={"actual_kg": 500}, headers=auth("driver"))
    assert response.status_code == 409 and response.json()["extra"]["max_actual_kg"] == 120


def test_complete_success_reports_leftover_request(client, sdb):
    uid = link_driver(sdb)
    sdb.script("fleet_complete_assignment", {
        "ok": True, "idempotent_replay": False, "assignment": {"status": "COMPLETED", "actual_kg": 80},
        "truck": {"current_load_kg": 180, "reserved_kg": 0, "available_capacity_kg": 320},
        "leftover_request": {"request_id": "DR-5002"}})
    body = client.post(f"/api/driver/assignments/{A_UUID}/complete", json={"actual_kg": 80, "leftover_kg": 40}, headers=auth("driver")).json()
    assert body["status"] == "COMPLETED" and body["leftover_request_id"] == "DR-5002"
    sent = sdb.last("fleet_complete_assignment")
    assert (sent["p_actual_kg"], sent["p_leftover_kg"], sent["p_driver_id"]) == (80, 40, uid)


def test_driver_assistance_and_unload(client, sdb):
    uid = link_driver(sdb)
    sdb.script("fleet_create_assistance", {"ok": True, "assistance_id": "as1", "request": None})
    response = client.post("/api/driver/assistance", headers=auth("driver"),
                           json={"assignment_id": A_UUID, "kind": "BREAKDOWN", "note": "flat tyre"})
    assert response.status_code == 201 and response.json() == {"assistance_id": "as1", "request_id": None}
    assert sdb.last("fleet_create_assistance")["p_driver_id"] == uid
    assert client.post("/api/driver/assistance", headers=auth("driver"), json={"assignment_id": A_UUID, "kind": "NOPE"}).status_code == 422
    assert client.post("/api/driver/truck/unload", headers=auth("driver"), json={"new_load_kg": 400, "reason": "load up"}).status_code == 422   # drivers can only unload
    sdb.script("fleet_adjust_load", {"ok": True, "truck": ok_truck(current_load_kg=0, available_capacity_kg=450)})
    response = client.post("/api/driver/truck/unload", headers=auth("driver"), json={"new_load_kg": 0, "reason": "depot"})
    assert response.status_code == 200
    sent = sdb.last("fleet_adjust_load")
    assert (sent["p_truck_code"], sent["p_driver_id"]) == ("TR-001", uid)


def test_driver_location_always_targets_their_own_truck(client, sdb):
    link_driver(sdb, code="TR-007")
    sdb.script("fleet_record_gps", {"ok": True, "accepted": True, "recorded_at": datetime.now(timezone.utc).isoformat()})
    client.post("/api/driver/location", json={"latitude": 1, "longitude": 1, "source": "SIMULATOR"}, headers=auth("driver"))
    sent = sdb.last("fleet_record_gps")
    assert sent["p_truck_code"] == "TR-007" and sent["p_source"] == "DRIVER_PHONE"


# ===================================================================== rpc wrapper: database failures
def test_a_deadlock_is_retried_once(client, sdb):
    sdb.script("fleet_cancel_request_guarded", Seq([pg_error("40P01"), {"ok": True, "released_kg": 0, "request": {"status": "CANCELLED"}}]))
    put_request(sdb)
    assert client.post("/api/dispatch/requests/DR-5001/cancel", json={"reason": "x"}, headers=key(M3_KEY)).status_code == 200
    assert len([n for n, _ in sdb.calls if n == "fleet_cancel_request_guarded"]) == 2


def test_a_second_deadlock_becomes_try_again(client, sdb):
    sdb.script("fleet_cancel_request_guarded", Seq([pg_error("40P01"), pg_error("40001")]))
    put_request(sdb)
    response = client.post("/api/dispatch/requests/DR-5001/cancel", json={"reason": "x"}, headers=key(M3_KEY))
    assert response.status_code == 409 and response.json()["code"] == "TRY_AGAIN"


def test_constraint_and_unknown_database_errors_never_leak_sql_text(client, sdb):
    put_request(sdb)
    for error, status, code in ((pg_error("23514", "violates check constraint fleet_trucks_capacity_invariant"), 409, "CONFLICT"),
                                (pg_error("XX000", "internal"), 503, "DATABASE_ERROR"),
                                (ConnectionError("db down at 10.0.0.5"), 503, "DATABASE_UNAVAILABLE")):
        sdb.script("fleet_cancel_request_guarded", error)
        response = client.post("/api/dispatch/requests/DR-5001/cancel", json={"reason": "x"}, headers=key(M3_KEY))
        assert (response.status_code, response.json()["code"]) == (status, code)
        assert "fleet_trucks" not in response.text and "10.0.0.5" not in response.text and "secret" not in response.text


def test_a_malformed_function_result_is_a_502(client, sdb):
    put_request(sdb)
    sdb.script("fleet_cancel_request_guarded", {"unexpected": True})
    assert client.post("/api/dispatch/requests/DR-5001/cancel", json={"reason": "x"}, headers=key(M3_KEY)).status_code == 502


# ===================================================================== static contract with migration 003
SQL = MIGRATION.read_text(encoding="utf8")
SQL_006 = MIGRATION_006.read_text(encoding="utf8")
SQL_007 = MIGRATION_007.read_text(encoding="utf8")


def test_python_parameter_names_match_the_sql_signatures():
    signatures = sql_signatures()
    for name, params in rpc.PARAMS.items():
        assert signatures[name] == params, name


def test_every_business_code_in_sql_has_an_http_status():
    codes = set(re.findall(r"fleet_fail\('([A-Z_]+)'", SQL + SQL_006 + SQL_007))
    assert codes, "no codes found: the regex is stale"
    assert codes <= set(rpc.CODE_STATUS), sorted(codes - set(rpc.CODE_STATUS))


def test_every_rpc_function_is_revoked_from_browser_roles_by_the_catalog_loop():
    assert "p.proname like 'fleet\\_%'" in SQL and "to service_role" in SQL
    assert "from public, anon, authenticated" in SQL


def test_the_sql_never_uses_dynamic_sql_or_security_definer():
    body = re.sub(r"--.*", "", SQL)
    assert "security definer" not in body.lower()
    assert body.lower().count("execute format(") == 2        # the two privilege statements, nothing else
    assert "execute '" not in body.lower()


# ===================================================================== Member 3's real code against our real route
def test_member3_dispatch_request_with_a_null_recommendation_is_safe(client, sdb):
    """Their request_dispatch indexes `result.get("recommended_truck")` safely; approve then refuses on THEIR side (409), no 500."""
    from app.services.dispatch import get_dispatch_client
    from tests.conftest import submit_complaint

    class Bridge:
        is_mock = False

        def request_recommendation(self, payload):
            response = client.post("/api/dispatch/requests", json=payload, headers=key(M3_KEY))
            assert response.status_code in (200, 201), response.text
            return response.json()

        def approve(self, request_id):          # never reached while there is no recommendation
            raise AssertionError("approve must not be called without a recommendation")

    sdb.script("fleet_create_request", {"ok": True, "is_new": True, "request": request_json()})
    app.dependency_overrides[get_dispatch_client] = lambda: Bridge()
    cid = submit_complaint(client)["id"]
    assert client.post(f"/api/complaints/{cid}/verify", headers=auth("admin"), json={"decision": "VERIFIED"}).status_code == 200
    shown = client.post(f"/api/complaints/{cid}/dispatch", headers=auth("admin"))
    assert shown.status_code == 200, shown.text
    assert sdb.last("fleet_create_request")["p_source_id"] == cid
    approve = client.post(f"/api/complaints/{cid}/dispatch/approve", headers=auth("admin"))
    assert approve.status_code == 409          # their own guard: "has not recommended a truck"


# ===================================================================== driver picker (Phase 4)
def test_driver_list_is_admin_only_and_exposes_only_id_name_and_truck(client, sdb):
    link_driver(sdb)                                   # driver -> TR-001
    body = client.get("/api/fleet/drivers", headers=auth("admin")).json()
    by_name = {d["full_name"]: d for d in body}
    assert set(by_name) == {"Driver One", "Driver Two"}                 # citizens and admins are not drivers
    assert by_name["Driver One"]["truck_id"] == "TR-001" and by_name["Driver Two"]["truck_id"] is None
    assert all(set(d) == {"id", "full_name", "truck_id"} for d in body)  # no e-mail / phone / role leakage
    for who in ("asha", "driver"):
        assert client.get("/api/fleet/drivers", headers=auth(who)).status_code == 403
    assert client.get("/api/fleet/drivers").status_code == 401
