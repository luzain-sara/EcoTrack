"""Member 1's sender against Member 2's REAL fleet routes (her code, not a mock): her authentication and key scoping, her request validation,
her error serialisation and her read model, called through the SMART_BIN client exactly as in production.

Runs only where Member 2's code is present. Still SCRIPTED, like her own API tests: the Postgres functions behind her routes (fleet_create_request,
fleet_cancel_request_guarded ...). Her SQL is covered by supabase/tests/fleet_*.test.mjs. NOT covered anywhere yet: two real services over HTTP
against a shared Supabase project (docs/HOSTED_VERIFICATION_CHECKLIST.md)."""
import pytest

pytest.importorskip("app.fleet", reason="Member 2's code is not on this branch")

import uuid  # noqa: E402

from app.fleet.settings import get_fleet_settings  # noqa: E402,F401
from app.smartbins import clock, cycles, dispatcher  # noqa: E402
from app.smartbins import collection as rules  # noqa: E402
from app.smartbins.errors import BinError  # noqa: E402
from app.smartbins.fleet_client import FleetClient  # noqa: E402
from tests.bins_fakes import BinsDatabase, Clock  # noqa: E402
from tests.test_fleet_operations_api import (M1_KEY, M3_KEY, _default_save_recommendation, client, key, put_request, sdb)  # noqa: E402,F401  (fixtures; the autouse one scripts her engine)
from tests.fleet_helpers import pg_error  # noqa: E402
from app.smartbins.settings import get_bin_settings  # noqa: E402

BIN = {"id": "uuid-bin-1", "bin_id": "IND-001", "label": "100 Feet Road", "area": "Indiranagar", "address": "100 Feet Road", "latitude": 12.9719,
       "longitude": 77.6412, "is_active": True, "capacity_kg": 10, "offline_after_seconds": 90}


@pytest.fixture
def real(client, sdb, monkeypatch):
    """The SMART_BIN client pointed at THEIR app (same process), authenticating with the Member 1 key; a cycle store of our own."""
    cfg = get_bin_settings()
    monkeypatch.setattr(cfg, "bin_fleet_url", "http://testserver")
    monkeypatch.setattr(cfg, "fleet_member1_key", M1_KEY)
    mine = BinsDatabase()
    mine.rows("smart_bins").append(dict(BIN))
    tick = Clock()
    monkeypatch.setattr(clock, "now", tick.now)
    return type("Real", (), {"client": FleetClient("http://testserver", M1_KEY, http=client), "db": mine, "tick": tick, "sdb": sdb})


def new_cycle(real, kg=9.5):
    hit = rules.Crossing("WEIGHT", kg, kg * 10, None, rules.Signals(kg, kg * 10, real.tick.now(), None, None))
    created, ok = cycles._create(real.db, BIN, real.tick.now(), source="WEIGHT", hit=hit, kg=kg, estimate_source="SENSOR_NET_WEIGHT", priority="MEDIUM", problem=None)
    assert ok
    return created


def script_create(sdb, status="PENDING_APPROVAL", is_new=True, **extra):
    row = {"id": str(uuid.uuid4()), "request_id": "DR-5001", "public_id": "DR-5001", "status": status, "estimated_kg": 9.5, "estimated_kg_source": "PROVIDED",
           "lat": 12.9719, "lon": 77.6412, "category": "OVERFLOWING_BIN", "priority": "MEDIUM", "source_type": "SMART_BIN", "source_id": "IND-001", **extra}
    sdb.script("fleet_create_request", {"ok": True, "is_new": is_new, "request": row})
    return row


# ================================================================ create
def test_her_real_create_route_accepts_the_frozen_payload_and_receives_the_right_identity(real):
    created = new_cycle(real)
    script_create(real.sdb)
    answer = real.client.request_recommendation(created["payload"])
    assert answer["request_id"] == "DR-5001" and answer["is_new"] is True
    params = real.sdb.last("fleet_create_request")
    assert (params["p_source"], params["p_source_id"], params["p_reference"], params["p_category"], params["p_priority"]) == \
           ("SMART_BIN", "IND-001", "IND-001-C1", "OVERFLOWING_BIN", "MEDIUM")
    assert (params["p_estimated_kg"], params["p_estimated_kg_source"], params["p_lat"], params["p_lon"], params["p_area"]) == \
           (9.5, "PROVIDED", 12.9719, 77.6412, "Indiranagar")


def test_the_quantity_limits_are_the_ones_her_real_route_enforces(real):
    base = new_cycle(real)["payload"]
    script_create(real.sdb)
    for accepted in (0.01, 9.5, 2000):
        assert real.client.request_recommendation({**base, "estimated_quantity_kg": accepted})["request_id"] == "DR-5001", accepted
    for refused in (0, -1, 2000.01):
        with pytest.raises(Exception) as caught:
            real.client.request_recommendation({**base, "estimated_quantity_kg": refused})
        assert getattr(caught.value, "code", "") == "DISPATCH_CONTRACT_ERROR", refused
    assert rules.estimate_kg(0.004) is None and rules.estimate_kg(0.005) == 0.01 and rules.estimate_kg(2000) == 2000.0 and rules.estimate_kg(2000.01) is None


def test_a_repeat_post_for_the_same_bin_is_her_200_and_not_a_new_request(real, client):
    created = new_cycle(real)
    script_create(real.sdb, is_new=True)
    assert client.post("/api/dispatch/requests", json=created["payload"], headers=key(M1_KEY)).status_code == 201
    script_create(real.sdb, is_new=False)
    assert client.post("/api/dispatch/requests", json=created["payload"], headers=key(M1_KEY)).status_code == 200


def test_the_sender_end_to_end_against_her_routes(real):
    created = new_cycle(real)
    script_create(real.sdb)
    assert dispatcher.send_one(real.db, real.client, created, real.tick.now()) == "sent"
    done = real.db.rows(cycles.TABLE)[0]
    # her engine has no truck in this scenario: NO_TRUCK_AVAILABLE is a normal 200 answer, so the cycle is ACTIVE and shown as "no truck"
    assert (done["state"], done["fleet_request_id"], done["fleet_status"]) == ("ACTIVE", "DR-5001", "NO_TRUCK_AVAILABLE")
    assert rules.stage(done, True) == "NO_TRUCK"


def test_a_wrong_or_missing_key_is_a_failed_cycle_with_no_retry_and_no_leak(real, client, monkeypatch):
    created = new_cycle(real)
    script_create(real.sdb)
    bad = FleetClient("http://testserver", "not-the-key", http=client)
    assert dispatcher.send_one(real.db, bad, created, real.tick.now()) == "failed"
    done = real.db.rows(cycles.TABLE)[0]
    assert done["state"] == "FAILED" and done["last_error_code"] == "FLEET_AUTH_REJECTED" and "not-the-key" not in str(done) and M1_KEY not in str(done)
    assert [n for n, _ in real.sdb.calls] == []                                                  # her route refused before touching the database


def test_the_member_1_key_cannot_create_a_complaint_request(real, client):
    payload = {**new_cycle(real)["payload"], "source": "CITIZEN_COMPLAINT"}
    response = client.post("/api/dispatch/requests", json=payload, headers=key(M1_KEY))
    assert response.status_code == 403 and response.json()["code"] == "SOURCE_NOT_ALLOWED"


# ================================================================ read (polling and the lookup)
def test_polling_reads_her_flat_status_with_truck_and_assignment(real):
    created = new_cycle(real)
    script_create(real.sdb)
    dispatcher.send_one(real.db, real.client, created, real.tick.now())
    request = put_request(real.sdb, source="SMART_BIN", source_id="IND-001", status="IN_PROGRESS")
    real.sdb.rows("fleet_trucks").append({"id": "t-2", "truck_code": "TR-002"})
    real.sdb.rows("fleet_assignments").append({"id": "a-1", "request_id": request["id"], "truck_id": "t-2", "status": "EN_ROUTE", "assigned_at": "2026-12-20T09:00:00+00:00"})
    stored = real.db.rows(cycles.TABLE)[0]
    real.tick.advance(61)
    assert dispatcher.poll_one(real.db, real.client, stored, real.tick.now()) == "polled"
    done = real.db.rows(cycles.TABLE)[0]
    assert (done["fleet_status"], done["fleet_truck_id"], done["fleet_assignment_status"]) == ("IN_PROGRESS", "TR-002", "EN_ROUTE")


def test_polling_a_collected_request_closes_the_cycle(real):
    created = new_cycle(real)
    script_create(real.sdb)
    dispatcher.send_one(real.db, real.client, created, real.tick.now())
    put_request(real.sdb, source="SMART_BIN", source_id="IND-001", status="COLLECTED")
    real.tick.advance(61)
    assert dispatcher.poll_one(real.db, real.client, real.db.rows(cycles.TABLE)[0], real.tick.now()) == "collected"
    assert real.db.rows(cycles.TABLE)[0]["state"] == "COLLECTED"


def test_her_list_route_returns_this_bins_requests_only_and_never_another_sources(real):
    put_request(real.sdb, source="SMART_BIN", source_id="IND-001", public_id="DR-1", status="COLLECTED", created_at="2026-12-19T09:00:00+00:00")
    put_request(real.sdb, source="SMART_BIN", source_id="IND-001", public_id="DR-2", status="PENDING_APPROVAL", created_at="2026-12-20T09:00:00+00:00")
    put_request(real.sdb, source="SMART_BIN", source_id="IND-002", public_id="DR-3")
    put_request(real.sdb, source="CITIZEN_COMPLAINT", source_id="IND-001", public_id="DR-4")
    items = real.client.list_requests("IND-001")
    assert [i["request_id"] for i in items] == ["DR-2", "DR-1"]                                  # newest first, this bin, SMART_BIN only


def test_a_leftover_child_request_of_a_driver_is_invisible_to_this_key(real):
    """CONTRACT QUESTION FOR MEMBER 2 (docs/SMART_BIN_DISPATCH_PROPOSAL.md): a DRIVER_ASSISTANCE child created for leftover waste cannot be seen
    with the Member 1 key, and her read model carries no parent / leftover fields. Until she exposes them, leftover cannot be tracked here."""
    parent = put_request(real.sdb, source="SMART_BIN", source_id="IND-001", public_id="DR-1", status="COLLECTED")
    put_request(real.sdb, source="DRIVER_ASSISTANCE", source_id=str(uuid.uuid4()), public_id="DR-2", status="OPEN", parent_request_id=parent["id"])
    assert [i["request_id"] for i in real.client.list_requests("IND-001")] == ["DR-1"]
    body = real.client.get_status("DR-1")
    assert not {"parent_request_id", "leftover_kg", "actual_kg", "children", "leftover_request"} & set(body)
    with pytest.raises(Exception) as caught:
        real.client.get_status("DR-2")
    assert caught.value.code == "REQUEST_NOT_FOUND"


# ================================================================ cancel
def test_an_official_cancel_goes_through_her_guarded_cancel_route(real):
    created = new_cycle(real)
    script_create(real.sdb)
    dispatcher.send_one(real.db, real.client, created, real.tick.now())
    put_request(real.sdb, source="SMART_BIN", source_id="IND-001")
    real.sdb.script("fleet_cancel_request_guarded", {"ok": True, "released_kg": 9.5, "request": {"status": "CANCELLED"}})
    done = dispatcher.cancel_cycle(real.db, real.client, real.db.rows(cycles.TABLE)[0], "admin-1", "bin removed", real.tick.now())
    assert done["state"] == "CANCELLED" and done["cancel_state"] == "DONE"
    sent = real.sdb.last("fleet_cancel_request_guarded")
    assert sent["p_reason"] == "bin removed" and not [n for n, _ in real.sdb.calls if n == "fleet_cancel_request"]


def test_her_in_progress_refusal_reaches_the_official_unchanged(real):
    created = new_cycle(real)
    script_create(real.sdb)
    dispatcher.send_one(real.db, real.client, created, real.tick.now())
    put_request(real.sdb, source="SMART_BIN", source_id="IND-001", status="IN_PROGRESS")
    real.sdb.script("fleet_cancel_request_guarded", {"ok": False, "code": "REQUEST_IN_PROGRESS", "message": "Collection has already started",
                                                       "extra": {"status": "IN_PROGRESS", "assignment_status": "EN_ROUTE"}})
    with pytest.raises(BinError) as refused:
        dispatcher.cancel_cycle(real.db, real.client, real.db.rows(cycles.TABLE)[0], "admin-1", "x", real.tick.now())
    assert refused.value.status == 409 and refused.value.code == "REQUEST_IN_PROGRESS"
    stored = real.db.rows(cycles.TABLE)[0]
    assert stored["state"] == "ACTIVE" and stored["cancel_state"] == "REFUSED"


def test_a_missing_migration_006_never_cancels_the_cycle_here(real):
    created = new_cycle(real)
    script_create(real.sdb)
    dispatcher.send_one(real.db, real.client, created, real.tick.now())
    put_request(real.sdb, source="SMART_BIN", source_id="IND-001")
    real.sdb.script("fleet_cancel_request_guarded", pg_error("PGRST202", "Could not find the function public.fleet_cancel_request_guarded"))
    with pytest.raises(BinError):
        dispatcher.cancel_cycle(real.db, real.client, real.db.rows(cycles.TABLE)[0], "admin-1", "x", real.tick.now())
    assert real.db.rows(cycles.TABLE)[0]["state"] == "ACTIVE"
