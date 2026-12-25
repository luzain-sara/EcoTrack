"""Member 3's REAL code against Member 2's REAL Phase 3 routes (read-only use of their modules):
a real recommendation flows into their complaint, their body-less approve reserves the quoted truck,
and our callback sender talks to THEIR callback route (409 before approval is retried, never 'delivered')."""
import importlib
import uuid

import pytest

from app.config import get_settings
from app.fleet.services.callbacks import deliver_pending
from app.main import app
from tests.conftest import auth, submit_complaint
from tests.test_fleet_dispatch_engine_api import (_default_engine_settings, add_truck, demo_fleet, primary_request,  # noqa: F401
                                                  stateful_save)
from tests.test_fleet_operations_api import M3_KEY, client, key, sdb  # noqa: F401 (fixtures)

CALLBACK_KEY = "callback-key-for-tests"

# The finalized contract (migration 010) reports follow-up counts. An older copy of their fleet service does not, so it cannot confirm
# that a collection is complete and the complaint must stay open.
FLEET_REPORTS_FOLLOW_UPS = hasattr(importlib.import_module("app.fleet.repository"), "follow_up_counts")


@pytest.fixture
def flow(client, sdb, monkeypatch):
    """A verified complaint dispatched through their real request_dispatch -> our real create route."""
    from app.services.dispatch import get_dispatch_client
    monkeypatch.setattr(get_settings(), "integration_api_key", CALLBACK_KEY)
    demo_fleet(sdb)
    req = primary_request(); state = stateful_save(sdb, req)
    created = []

    class Bridge:
        is_mock = False

        def request_recommendation(self, payload):
            req["source_id"] = payload["source_id"]
            sdb.script("fleet_create_request", {"ok": True, "is_new": True, "request": req})
            response = client.post("/api/dispatch/requests", json={**payload, "estimated_quantity_kg": 180}, headers=key(M3_KEY))
            assert response.status_code == 201, response.text
            row = {**req, "recommendation_version": state["version"],
                   "quoted_truck_id": None if not state["quoted"] else "t-" + state["quoted"]}
            sdb.rows("fleet_collection_requests").append(row)
            created.append(row)
            return response.json()

        def approve(self, request_id, truck_id=None, recommendation_version=None):     # same body rules as their HttpDispatchClient
            body = {}
            if truck_id:
                body["truck_id"] = truck_id
            if recommendation_version is not None:
                body["recommendation_version"] = recommendation_version
            sdb.script("fleet_approve_quoted", {"ok": True, "idempotent_replay": False, "request": {"status": "ASSIGNED"},
                                                    "truck": {"truck_id": "TR-002"}, "assignment": {"id": str(uuid.uuid4()), "reserved_kg": 180}})
            response = client.post(f"/api/dispatch/requests/{request_id}/approve", json=body or None, headers=key(M3_KEY))
            assert response.status_code == 200, response.text
            return response.json()

        def get_status(self, request_id):                                               # their real GET route, as our HttpDispatchClient reads it
            response = client.get(f"/api/dispatch/requests/{request_id}", headers=key(M3_KEY))
            assert response.status_code == 200, response.text
            return response.json()

    app.dependency_overrides[get_dispatch_client] = lambda: Bridge()
    cid = submit_complaint(client)["id"]
    assert client.post(f"/api/complaints/{cid}/verify", headers=auth("admin"), json={"decision": "VERIFIED"}).status_code == 200
    return {"cid": cid, "req": req, "state": state, "rows": created}


def test_their_real_request_dispatch_stores_our_six_field_recommendation(client, sdb, flow):
    shown = client.post(f"/api/complaints/{flow['cid']}/dispatch", headers=auth("admin"))
    assert shown.status_code == 200, shown.text
    stored = sdb.rows("complaints")[0]["assigned_truck_info"]
    six = {"truck_id": "TR-002", "registration": "KA-TR-002", "driver_name": "Driver TR-002",
           "distance_km": 1.08, "available_capacity_kg": 200, "eta_minutes": 3}
    assert {k: stored[k] for k in six} == six
    assert set(stored) - set(six) == {"is_mock"}          # the only extra key is THEIR own flag; we leak nothing else
    assert sdb.rows("complaints")[0]["dispatch_request_id"] == "DR-5001"


def test_their_real_approve_names_the_quoted_truck_and_version_and_assigns_the_complaint(client, sdb, flow):
    client.post(f"/api/complaints/{flow['cid']}/dispatch", headers=auth("admin"))
    approved = client.post(f"/api/complaints/{flow['cid']}/dispatch/approve", headers=auth("admin"))
    assert approved.status_code == 200, approved.text
    assert sdb.last("fleet_approve_quoted")["p_truck_code"] == "TR-002"       # M3-R2: the truck the official was shown (= the quoted one)
    assert sdb.last("fleet_approve_quoted")["p_expected_version"] == flow["rows"][0]["recommendation_version"]   # M3-R1: guards a stale quote
    assert sdb.last("fleet_approve_quoted")["p_actor_kind"] == "INTEGRATION"
    assert client.get(f"/api/complaints/{flow['cid']}", headers=auth("asha")).json()["status"] == "ASSIGNED"


def test_a_failed_approval_is_a_visible_409_on_their_side_and_leaves_the_complaint_verified(client, sdb, flow):
    """Capacity vanished between recommendation and approval: we answer 409; they must not mark ASSIGNED."""
    client.post(f"/api/complaints/{flow['cid']}/dispatch", headers=auth("admin"))
    from app.services.dispatch import get_dispatch_client

    class Failing:
        is_mock = False

        def approve(self, request_id, truck_id=None, recommendation_version=None):
            sdb.script("fleet_approve_quoted", {"ok": False, "code": "INSUFFICIENT_CAPACITY", "message": "no room", "extra": {}})
            response = client.post(f"/api/dispatch/requests/{request_id}/approve", headers=key(M3_KEY))
            assert response.status_code == 409 and response.json()["code"] == "INSUFFICIENT_CAPACITY"
            raise RuntimeError("upstream refused")          # what their HttpDispatchClient does for non-2xx

    app.dependency_overrides[get_dispatch_client] = lambda: Failing()
    with pytest.raises(RuntimeError):
        client.post(f"/api/complaints/{flow['cid']}/dispatch/approve", headers=auth("admin"))
    assert client.get(f"/api/complaints/{flow['cid']}", headers=auth("asha")).json()["status"] == "VERIFIED"


def test_our_sender_against_their_real_callback_route(client, sdb, flow):
    cid = flow["cid"]
    client.post(f"/api/complaints/{cid}/dispatch", headers=auth("admin"))
    row = flow["rows"][0]
    row.update(callback_pending="IN_PROGRESS", callback_attempts=0, updated_at="2020-01-01T00:00:00+00:00", source_id=cid)
    sdb.script("fleet_ack_callback", {"ok": True, "updated": True})
    cfg = type("S", (), {"callback_max_attempts": 8})()

    def send(payload):
        return client.post("/api/integrations/collection-status", json=payload, headers={"X-Integration-Key": CALLBACK_KEY}).status_code

    # 1. before THEIR approval the complaint is VERIFIED: they answer 409; we must treat that as NOT delivered
    first = deliver_pending(sdb, send, cfg, ignore_backoff=True)
    assert (first["retry"], first["delivered"]) == (1, 0)
    assert [p["p_delivered"] for n, p in sdb.calls if n == "fleet_ack_callback"] == [False]

    # 2. after their approval the same state is accepted (200) and acknowledged by compare-and-clear
    assert client.post(f"/api/complaints/{cid}/dispatch/approve", headers=auth("admin")).status_code == 200
    second = deliver_pending(sdb, send, cfg, ignore_backoff=True)
    assert (second["delivered"], second["retry"]) == (1, 0)
    ack = [p for n, p in sdb.calls if n == "fleet_ack_callback"][-1]
    assert (ack["p_sent"], ack["p_delivered"]) == ("IN_PROGRESS", True)
    assert client.get(f"/api/complaints/{cid}", headers=auth("asha")).json()["status"] == "IN_PROGRESS"

    # 3. COLLECTED resolves the complaint with OUR fixed template as the citizen-visible note
    row.update(callback_pending="COLLECTED", callback_attempts=0, status="COLLECTED")   # their completion: request and assignment together
    sdb.rows("fleet_assignments").append({"id": "done-a", "request_id": row["id"], "truck_id": "t-TR-002", "status": "COMPLETED",
                                          "reserved_kg": 180, "assigned_at": "2026-12-20T09:00:00+00:00"})
    third = deliver_pending(sdb, send, cfg, ignore_backoff=True)
    body = client.get(f"/api/complaints/{cid}", headers=auth("asha")).json()
    if not FLEET_REPORTS_FOLLOW_UPS:
        assert (third["delivered"], body["status"]) == (0, "IN_PROGRESS")
        return
    assert third["delivered"] == 1
    assert body["status"] == "RESOLVED"
    assert "The waste has been collected." in str(body)


def test_a_wrong_key_is_retried_not_dropped(client, sdb, flow):
    client.post(f"/api/complaints/{flow['cid']}/dispatch", headers=auth("admin"))
    flow["rows"][0].update(callback_pending="IN_PROGRESS", callback_attempts=0, updated_at="2020-01-01T00:00:00+00:00")
    sdb.script("fleet_ack_callback", {"ok": True, "updated": True})
    send = lambda p: client.post("/api/integrations/collection-status", json=p, headers={"X-Integration-Key": "wrong"}).status_code
    out = deliver_pending(sdb, send, type("S", (), {"callback_max_attempts": 8})(), ignore_backoff=True)
    assert out["retry"] == 1 and out["parked"] == 0          # 401 = configuration problem, fixable: keep the state


# ----------------------------------------------------------------------------- additional collection (child request)
def test_an_additional_collection_child_never_disturbs_the_parent_assignment(client, sdb):
    """Leftover/extra waste opens a linked request: staff refresh it (never quoted), approve it explicitly,
    and the parent's assignment and reservation are untouched (BR-11)."""
    demo_fleet(sdb)
    parent = primary_request(status="ASSIGNED", public_id="DR-5001", request_id="DR-5001")
    child = primary_request(public_id="DR-5002", request_id="DR-5002", source_type="DRIVER_ASSISTANCE", source_id="as-1",
                            parent_request_id=parent["id"], estimated_kg=40)
    sdb.rows("fleet_collection_requests").extend([parent, child])
    sdb.rows("fleet_assignments").append({"id": "parent-a", "request_id": parent["id"], "truck_id": "t-TR-003", "status": "ACCEPTED",
                                          "reserved_kg": 180})
    state = stateful_save(sdb, child)
    refreshed = client.post("/api/dispatch/requests/DR-5002/recommendation", headers=auth("admin"))
    assert refreshed.status_code == 200 and refreshed.json()["recommended_truck"]["truck_id"] in {"TR-001", "TR-002", "TR-003"}
    assert sdb.last("fleet_save_recommendation")["p_quote"] is False and state["quoted"] is None
    sdb.script("fleet_approve_quoted", {"ok": True, "idempotent_replay": False, "request": {"status": "ASSIGNED"},
                                            "truck": {"truck_id": "TR-002"}, "assignment": {"id": "child-a", "reserved_kg": 40}})
    approved = client.post("/api/dispatch/requests/DR-5002/approve", headers=auth("admin"), json={"truck_id": "TR-003"})
    assert approved.status_code == 200 and sdb.last("fleet_approve_quoted")["p_request"] == child["id"]
    assert sdb.last("fleet_approve_quoted")["p_truck_code"] == "TR-003"
    # nothing in this flow touched the parent
    assert [a for a in sdb.rows("fleet_assignments") if a["id"] == "parent-a"][0] == {"id": "parent-a", "request_id": parent["id"], "truck_id": "t-TR-003",
                                                "status": "ACCEPTED", "reserved_kg": 180}
    assert all(p["p_request"] != parent["id"] for n, p in sdb.calls if n in ("fleet_approve_quoted", "fleet_cancel_request", "fleet_cancel_request_guarded", "fleet_cancel_assignment"))
    assert not [n for n, _ in sdb.calls if n in ("fleet_cancel_assignment", "fleet_cancel_request", "fleet_cancel_request_guarded")]
