"""Member 3's adapter and routes against Member 2's REAL fleet routes (their code, not a mock).

Runs only where Member 2's code is present (after `feature/truck-dispatch` is merged); on a branch
without it the whole module is skipped. It uses their FastAPI routers, their authentication and key
scoping, their request validation (extra fields are forbidden), their error serialisation and their
recommendation engine, called through our HttpDispatchClient exactly as in production.

What is still SCRIPTED (same as their own API tests): the Postgres functions behind their routes
(fleet_approve_quoted, fleet_cancel_request_guarded (migration 006), ...). Their SQL is covered by supabase/tests/fleet_ops.test.mjs.
NOT covered anywhere yet: two real services over HTTP against the shared Supabase project.
"""
import pytest

pytest.importorskip("app.fleet", reason="Member 2's code is not on this branch")

import importlib  # noqa: E402
import uuid  # noqa: E402

import httpx  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.fleet.rpc import CODE_STATUS  # noqa: E402
from app.fleet.services.callbacks import deliver_pending  # noqa: E402
from app.main import app  # noqa: E402
from app.services.dispatch import AUTH, BUSINESS, CONTRACT, DispatchError, HttpDispatchClient, get_dispatch_client  # noqa: E402
from tests.conftest import INTEGRATION_KEY, auth, submit_complaint  # noqa: E402
from tests.test_fleet_dispatch_engine_api import (_default_engine_settings, add_truck, demo_fleet,  # noqa: E402,F401
                                                  primary_request, stateful_save)
from tests.test_fleet_operations_api import M1_KEY, M3_KEY, client, key, sdb  # noqa: E402,F401  (fixtures)

ADMIN = auth("admin")
REJECT_REASON = "Complaint rejected by the municipal officer"

# The finalized contract (migration 010) reports follow-up counts. An older copy of their fleet service does not, so it cannot confirm
# that a collection is complete and the complaint must stay open.
FLEET_REPORTS_FOLLOW_UPS = hasattr(importlib.import_module("app.fleet.repository"), "follow_up_counts")


@pytest.fixture
def real(client, sdb, monkeypatch):
    """Our adapter pointed at THEIR app (same process). Returns the adapter."""
    monkeypatch.setattr(get_settings(), "integration_api_key", INTEGRATION_KEY)
    adapter = HttpDispatchClient("http://testserver", M3_KEY, http=client)
    app.dependency_overrides[get_dispatch_client] = lambda: adapter
    return adapter


def seeded(client, sdb, **overrides):
    """A verified complaint plus the fleet row their routes will look up for it."""
    cid = submit_complaint(client)["id"]
    assert client.post(f"/api/complaints/{cid}/verify", headers=ADMIN, json={"decision": "VERIFIED"}).status_code == 200
    demo_fleet(sdb)
    req = primary_request(source_id=cid, **overrides)
    state = stateful_save(sdb, req)
    sdb.script("fleet_create_request", {"ok": True, "is_new": True, "request": req})
    row = {**req, "recommendation_version": 0, "quoted_truck_id": None, "callback_pending": None, "callback_attempts": 0,
           "updated_at": "2020-01-01T00:00:00+00:00"}
    sdb.rows("fleet_collection_requests").append(row)
    return cid, req, row, state


def approved_ok(sdb, truck="TR-002"):
    sdb.script("fleet_approve_quoted", {"ok": True, "idempotent_replay": False, "request": {"status": "ASSIGNED"},
                                        "truck": {"truck_id": truck}, "assignment": {"id": str(uuid.uuid4()), "reserved_kg": 180}})


def cancelled_ok(sdb, released=180):
    sdb.script("fleet_cancel_request_guarded", {"ok": True, "released_kg": released, "request": {"status": "CANCELLED"}})


def refuse(sdb, function, code, message="refused", extra=None):
    sdb.script(function, {"ok": False, "code": code, "message": message, **({"extra": extra} if extra else {})})


def complaint_row(sdb, cid):
    return next(r for r in sdb.rows("complaints") if r["id"] == cid)


# ================================================================ the whole flow, our routes -> their routes
def test_recommend_approve_and_reject_through_their_real_routes(client, sdb, real):
    cid, req, row, state = seeded(client, sdb)
    shown = client.post(f"/api/complaints/{cid}/dispatch", headers=ADMIN)
    assert shown.status_code == 200, shown.text
    stored = complaint_row(sdb, cid)
    assert stored["dispatch_request_id"] == "DR-5001" and stored["assigned_truck_id"] == "TR-002"
    assert stored["dispatch_meta"]["outcome"] == "RECOMMENDED" and stored["dispatch_meta"]["recommendation_version"] == 1
    assert sdb.last("fleet_create_request")["p_source_id"] == cid and sdb.last("fleet_create_request")["p_source"] == "CITIZEN_COMPLAINT"

    approved_ok(sdb)
    assert client.post(f"/api/complaints/{cid}/dispatch/approve", headers=ADMIN).status_code == 200
    sent = sdb.last("fleet_approve_quoted")
    assert (sent["p_truck_code"], sent["p_expected_version"], sent["p_actor_kind"]) == ("TR-002", 1, "INTEGRATION")   # M3-R2 + the stale guard

    cancelled_ok(sdb)
    rejected = client.post(f"/api/complaints/{cid}/verify", headers=ADMIN, json={"decision": "REJECTED", "note": "Duplicate pile, already removed"})
    assert rejected.status_code == 200 and rejected.json()["status"] == "REJECTED"
    cancel = sdb.last("fleet_cancel_request_guarded")
    assert cancel["p_request"] == req["id"] and cancel["p_reason"] == REJECT_REASON
    assert (cancel["p_actor"], cancel["p_actor_kind"]) == (None, "INTEGRATION")                                          # an integration, not an officer
    assert complaint_row(sdb, cid)["dispatch_cancel_status"] == "CONFIRMED"


def test_a_fresh_recommendation_from_their_real_engine_replaces_the_old_one(client, sdb, real):
    cid, req, row, state = seeded(client, sdb)
    client.post(f"/api/complaints/{cid}/dispatch", headers=ADMIN)
    assert complaint_row(sdb, cid)["assigned_truck_id"] == "TR-002"
    next(t for t in sdb.rows("fleet_trucks") if t["truck_code"] == "TR-002")["reserved_kg"] = 400        # their live data changes
    sdb.script("fleet_create_request", {"ok": True, "is_new": False, "request": req})
    fresh = client.post(f"/api/complaints/{cid}/dispatch/refresh", headers=ADMIN)
    assert fresh.status_code == 200, fresh.text
    assert complaint_row(sdb, cid)["dispatch_meta"]["recommendation_version"] == 2
    assert complaint_row(sdb, cid)["dispatch_request_id"] == "DR-5001"                                      # same request, no duplicate


def test_no_eligible_truck_from_their_real_engine_is_explained(client, sdb, real):
    cid = submit_complaint(client)["id"]
    client.post(f"/api/complaints/{cid}/verify", headers=ADMIN, json={"decision": "VERIFIED"})
    add_truck(sdb, "TR-001", load=450, reserved=0, lat=12.9719, lon=77.6412)                                # only 50 kg free
    add_truck(sdb, "TR-004", load=0, reserved=0, lat=12.97, lon=77.64, status="MAINTENANCE")
    req = primary_request(source_id=cid)
    stateful_save(sdb, req)
    sdb.script("fleet_create_request", {"ok": True, "is_new": True, "request": req})
    view = client.post(f"/api/complaints/{cid}/dispatch", headers=ADMIN).json()["dispatch"]
    assert view["outcome"] == "NO_TRUCK_AVAILABLE" and view["truck"] is None
    codes = {r["code"] for item in view["rejected"] for r in item["reasons"]}
    assert "INSUFFICIENT_CAPACITY" in codes and "TRUCK_NOT_ACTIVE" in codes
    assert "No truck can take this collection right now" in view["message"]


# ================================================================ every error code THEY can emit is understood
@pytest.mark.parametrize("code,http", sorted(CODE_STATUS.items()))
def test_every_error_code_their_routes_can_return_is_classified_sensibly(client, sdb, real, code, http):
    cid, req, row, state = seeded(client, sdb)
    refuse(sdb, "fleet_approve_quoted", code, "Their sentence", {"available_kg": 50, "required_kg": 180})
    with pytest.raises(DispatchError) as caught:
        real.approve("DR-5001", truck_id="TR-002", recommendation_version=1)
    error = caught.value
    assert error.upstream_status == http
    expected = {403: AUTH, 422: CONTRACT}.get(http, BUSINESS)
    if http == 422 and code in {"INVALID_COORDINATES"}:
        expected = BUSINESS
    assert error.kind == expected, (code, error.kind)
    if error.kind == BUSINESS:
        assert error.code == code and error.message                       # their code survives; the text is ours or cleaned
    assert "Their sentence" not in error.message or code not in {"INSUFFICIENT_CAPACITY", "TRUCK_NOT_ELIGIBLE", "STALE_RECOMMENDATION"}


def test_their_capacity_numbers_reach_the_officer_through_the_complaint_route(client, sdb, real):
    cid, req, row, state = seeded(client, sdb)
    client.post(f"/api/complaints/{cid}/dispatch", headers=ADMIN)
    refuse(sdb, "fleet_approve_quoted", "INSUFFICIENT_CAPACITY", "Truck TR-002 has 100 kg free", {"available_kg": 100, "required_kg": 180})
    response = client.post(f"/api/complaints/{cid}/dispatch/approve", headers=ADMIN)
    assert response.status_code == 409 and response.json()["code"] == "INSUFFICIENT_CAPACITY"
    assert "needs 180 kg, 100 kg free" in response.json()["detail"]
    assert complaint_row(sdb, cid)["assigned_truck_info"] is None and complaint_row(sdb, cid)["status"] == "VERIFIED"


def test_a_stale_version_is_refused_by_their_sql_and_we_discard_the_truck(client, sdb, real):
    cid, req, row, state = seeded(client, sdb)
    client.post(f"/api/complaints/{cid}/dispatch", headers=ADMIN)
    refuse(sdb, "fleet_approve_quoted", "STALE_RECOMMENDATION", "changed", {"current_version": 7})
    response = client.post(f"/api/complaints/{cid}/dispatch/approve", headers=ADMIN)
    assert response.status_code == 409 and response.json()["code"] == "STALE_RECOMMENDATION"
    assert response.json()["extra"] == {"current_version": 7} and complaint_row(sdb, cid)["assigned_truck_info"] is None


def test_their_database_outage_is_an_uncertain_upstream_failure_without_their_internals(client, sdb, real):
    from tests.fleet_helpers import pg_error
    cid, req, row, state = seeded(client, sdb)
    client.post(f"/api/complaints/{cid}/dispatch", headers=ADMIN)
    sdb.script("fleet_approve_quoted", pg_error("XX000"))
    response = client.post(f"/api/complaints/{cid}/dispatch/approve", headers=ADMIN)
    assert response.status_code == 502 and response.json()["outcome_uncertain"] is True
    assert "secret table detail" not in response.text and complaint_row(sdb, cid)["status"] == "VERIFIED"


# ================================================================ authentication against THEIR key checks
def test_their_auth_accepts_our_dispatch_key_and_refuses_everything_else(client, sdb, real):
    seeded(client, sdb)
    cancelled_ok(sdb)
    assert real.cancel("DR-5001", REJECT_REASON)["status"] == "CANCELLED"
    for wrong in (INTEGRATION_KEY, "nonsense", ""):                          # the callback key must NOT work as a dispatch key
        with pytest.raises(DispatchError) as caught:
            HttpDispatchClient("http://testserver", wrong, http=client).cancel("DR-5001", REJECT_REASON)
        assert caught.value.kind == AUTH and caught.value.http_status == 502
    # Member 1's key IS a valid key on their side (scope: bins), so it authenticates but cannot see our requests
    with pytest.raises(DispatchError) as caught:
        HttpDispatchClient("http://testserver", M1_KEY, http=client).cancel("DR-5001", REJECT_REASON)
    assert caught.value.kind == BUSINESS and caught.value.code == "REQUEST_NOT_FOUND"


def test_their_key_scoping_keeps_us_inside_our_own_requests(client, sdb, real):
    cid, req, row, state = seeded(client, sdb)
    bin_row = {**primary_request(public_id="DR-5002", request_id="DR-5002", source_type="SMART_BIN", source_id="BIN-1"),
               "recommendation_version": 0}
    sdb.rows("fleet_collection_requests").append(bin_row)
    cancelled_ok(sdb)
    with pytest.raises(DispatchError) as caught:
        real.cancel("DR-5002", REJECT_REASON)                                # a smart-bin request is not ours to cancel
    assert caught.value.code == "REQUEST_NOT_FOUND" and caught.value.kind == BUSINESS
    assert not [n for n, p in sdb.calls if n == "fleet_cancel_request_guarded"]


def test_without_a_configured_key_on_their_side_we_report_a_setup_problem(client, sdb, real, monkeypatch):
    seeded(client, sdb)
    monkeypatch.setattr(get_settings(), "dispatch_api_key", "")             # their side has no key at all
    with pytest.raises(DispatchError) as caught:
        real.cancel("DR-5001", REJECT_REASON)
    assert caught.value.kind == AUTH and caught.value.code == "DISPATCH_AUTH_ERROR"


# ================================================================ cancel contract (their documented endpoint)
def test_cancel_body_is_accepted_by_their_strict_model_and_replays_are_ok(client, sdb, real):
    seeded(client, sdb)
    cancelled_ok(sdb, released=180)
    first = real.cancel("DR-5001", REJECT_REASON)
    cancelled_ok(sdb, released=0)
    again = real.cancel("DR-5001", REJECT_REASON)
    assert (first["released_kg"], first["status"], again["released_kg"], again["status"]) == (180, "CANCELLED", 0, "CANCELLED")
    assert sdb.last("fleet_cancel_request_guarded")["p_reason"] == REJECT_REASON


def test_cancelling_a_collected_request_is_a_business_refusal_and_the_complaint_stays_put(client, sdb, real):
    cid, req, row, state = seeded(client, sdb)
    client.post(f"/api/complaints/{cid}/dispatch", headers=ADMIN)
    approved_ok(sdb)
    client.post(f"/api/complaints/{cid}/dispatch/approve", headers=ADMIN)
    refuse(sdb, "fleet_cancel_request_guarded", "REQUEST_ALREADY_COLLECTED")
    response = client.post(f"/api/complaints/{cid}/verify", headers=ADMIN, json={"decision": "REJECTED", "note": "x"})
    assert response.status_code == 409 and response.json()["code"] == "REQUEST_ALREADY_COLLECTED"
    assert complaint_row(sdb, cid)["status"] == "ASSIGNED" and complaint_row(sdb, cid)["dispatch_cancel_status"] is None


def test_their_status_endpoint_has_what_reconcile_reads(client, sdb, real):
    seeded(client, sdb)
    status = real.get_status("DR-5001")
    assert status["request_id"] == "DR-5001" and status["status"] == "OPEN" and status["source"] == "CITIZEN_COMPLAINT"


def test_the_cancel_precheck_reads_their_real_status_route_and_stops_a_collection_that_is_under_way(client, sdb, real):
    """Their SQL sets the request to IN_PROGRESS when the driver goes en route. Their transactional REQUEST_IN_PROGRESS guard
    (migration 006) is the authoritative check; this read-before-write pre-check is the friendly early refusal and the
    protection that still works while 006 is not applied."""
    cid, req, row, state = seeded(client, sdb)
    client.post(f"/api/complaints/{cid}/dispatch", headers=ADMIN)
    approved_ok(sdb)
    client.post(f"/api/complaints/{cid}/dispatch/approve", headers=ADMIN)
    row["status"] = "IN_PROGRESS"                                                       # the driver is en route; the complaint has not heard yet
    cancels = len([n for n, _ in sdb.calls if n.startswith("fleet_cancel_request")])    # either RPC name
    response = client.post(f"/api/complaints/{cid}/verify", headers=ADMIN, json={"decision": "REJECTED", "note": "x"})
    assert response.status_code == 409 and response.json()["code"] == "REQUEST_IN_PROGRESS"
    assert len([n for n, _ in sdb.calls if n.startswith("fleet_cancel_request")]) == cancels      # their cancel was never called
    assert complaint_row(sdb, cid)["status"] == "ASSIGNED" and complaint_row(sdb, cid)["dispatch_cancel_status"] is None


def test_a_request_their_dashboard_returned_to_open_is_detected_through_their_real_status_route(client, sdb, real):
    cid, req, row, state = seeded(client, sdb)
    client.post(f"/api/complaints/{cid}/dispatch", headers=ADMIN)
    approved_ok(sdb)
    client.post(f"/api/complaints/{cid}/dispatch/approve", headers=ADMIN)
    assert complaint_row(sdb, cid)["status"] == "ASSIGNED"
    row["status"] = "OPEN"                                                              # fleet_cancel_assignment: the request returns to OPEN
    detail = client.post(f"/api/complaints/{cid}/dispatch/reconcile", headers=ADMIN).json()
    assert detail["status"] == "VERIFIED" and detail["dispatch"]["reconciliation"]["reassigned"] is True
    stored = complaint_row(sdb, cid)
    assert stored["assigned_truck_id"] is None and stored["assigned_truck_info"] is None and stored["dispatch_request_id"] == "DR-5001"


def with_assignment(sdb, row, truck_code, status):
    """Their `fleet_assignments` row, as their real GET /requests/{id} reads it (Phase 6A additive fields)."""
    truck = next(t for t in sdb.rows("fleet_trucks") if t["truck_code"] == truck_code)
    sdb.rows("fleet_assignments").append({"id": str(uuid.uuid4()), "request_id": row["id"], "truck_id": truck["id"],
                                          "status": status, "reserved_kg": 180, "assigned_at": "2026-12-20T09:00:00+00:00"})


def assigned_through_real_routes(client, sdb):
    cid, req, row, state = seeded(client, sdb)
    client.post(f"/api/complaints/{cid}/dispatch", headers=ADMIN)
    approved_ok(sdb)
    client.post(f"/api/complaints/{cid}/dispatch/approve", headers=ADMIN)
    row["status"] = "ASSIGNED"
    with_assignment(sdb, row, "TR-002", "ASSIGNED")
    return cid, row


def test_their_real_status_route_now_carries_the_assignment_fields_we_read(client, sdb, real):
    cid, row = assigned_through_real_routes(client, sdb)
    status = real.get_status("DR-5001")
    assert (status["status"], status["truck_id"], status["assignment_status"], status["cancelled_at"]) == ("ASSIGNED", "TR-002", "ASSIGNED", None)


def test_the_precheck_names_the_assignment_status_their_real_route_reports(client, sdb, real):
    cid, row = assigned_through_real_routes(client, sdb)
    row["status"] = "IN_PROGRESS"
    sdb.rows("fleet_assignments")[-1]["status"] = "ARRIVED"
    cancels = len([n for n, _ in sdb.calls if n.startswith("fleet_cancel_request")])
    response = client.post(f"/api/complaints/{cid}/verify", headers=ADMIN, json={"decision": "REJECTED", "note": "x"})
    body = response.json()
    assert response.status_code == 409 and body["code"] == "REQUEST_IN_PROGRESS" and "fleet officer" in body["detail"]
    assert len([n for n, _ in sdb.calls if n.startswith("fleet_cancel_request")]) == cancels
    assert complaint_row(sdb, cid)["status"] == "ASSIGNED"


def test_a_truck_swapped_on_their_dashboard_is_detected_through_their_real_status_route(client, sdb, real):
    cid, row = assigned_through_real_routes(client, sdb)
    sdb.rows("fleet_assignments")[-1]["status"] = "CANCELLED"                           # the officer cancelled the first assignment ...
    with_assignment(sdb, row, "TR-003", "ASSIGNED")                                     # ... and approved another truck
    detail = client.post(f"/api/complaints/{cid}/dispatch/reconcile", headers=ADMIN).json()
    assert detail["status"] == "VERIFIED" and detail["dispatch"]["reconciliation"]["reassigned"] is True
    stored = complaint_row(sdb, cid)
    assert stored["assigned_truck_id"] is None and stored["dispatch_request_id"] == "DR-5001"


def test_a_cancelled_assignment_still_names_its_truck_but_is_read_as_withdrawn_not_as_a_live_truck(client, sdb, real):
    cid, row = assigned_through_real_routes(client, sdb)
    sdb.rows("fleet_assignments")[-1]["status"] = "CANCELLED"
    row["status"] = "OPEN"                                                              # their `truck_id` is the most recent truck even now
    status = real.get_status("DR-5001")
    assert status["truck_id"] == "TR-002" and status["assignment_status"] == "CANCELLED" and status["status"] == "OPEN"
    detail = client.post(f"/api/complaints/{cid}/dispatch/reconcile", headers=ADMIN).json()
    assert detail["status"] == "VERIFIED" and detail["dispatch"]["reconciliation"]["reassigned"] is True


# ================================================================ THEIR callback sender -> OUR callback route
def config():
    return type("Settings", (), {"callback_max_attempts": 8})()


def queue_callback(sdb, row, cid, status):
    row.update(callback_pending=status, callback_attempts=0, source_id=cid, updated_at="2020-01-01T00:00:00+00:00")
    sdb.script("fleet_ack_callback", {"ok": True, "updated": True})


def sender(client):
    return lambda payload: client.post("/api/integrations/collection-status", json=payload, headers={"X-Integration-Key": INTEGRATION_KEY}).status_code


def acks(sdb):
    return [p["p_delivered"] for n, p in sdb.calls if n == "fleet_ack_callback"]


def test_their_sender_is_told_to_retry_while_a_cancellation_is_unfinished(client, sdb, real):
    cid, req, row, state = seeded(client, sdb)
    client.post(f"/api/complaints/{cid}/dispatch", headers=ADMIN)
    approved_ok(sdb)
    client.post(f"/api/complaints/{cid}/dispatch/approve", headers=ADMIN)
    refuse(sdb, "fleet_cancel_request_guarded", "TRY_AGAIN")                                  # not uncertain: nothing was marked pending
    complaint_row(sdb, cid).update(dispatch_cancel_status="PENDING", dispatch_cancel_attempts=1)    # an uncertain attempt
    queue_callback(sdb, row, cid, "IN_PROGRESS")
    outcome = deliver_pending(sdb, sender(client), config(), ignore_backoff=True)
    assert (outcome["retry"], outcome["delivered"], outcome["parked"]) == (1, 0, 0)    # their classify(409) = RETRY: kept, not lost
    assert acks(sdb) == [False] and complaint_row(sdb, cid)["status"] == "ASSIGNED"


def test_their_sender_counts_a_late_report_for_a_cancelled_complaint_as_delivered(client, sdb, real):
    cid, req, row, state = seeded(client, sdb)
    client.post(f"/api/complaints/{cid}/dispatch", headers=ADMIN)
    approved_ok(sdb)
    client.post(f"/api/complaints/{cid}/dispatch/approve", headers=ADMIN)
    cancelled_ok(sdb)
    assert client.post(f"/api/complaints/{cid}/verify", headers=ADMIN, json={"decision": "REJECTED", "note": "x"}).status_code == 200
    queue_callback(sdb, row, cid, "COLLECTED")                                         # a report that was already in flight
    outcome = deliver_pending(sdb, sender(client), config(), ignore_backoff=True)
    assert (outcome["delivered"], outcome["retry"], outcome["parked"]) == (1, 0, 0)    # 200 -> acknowledged -> their retries stop
    assert acks(sdb) == [True] and complaint_row(sdb, cid)["status"] == "REJECTED"


def test_a_closed_complaint_with_no_confirmed_cancel_is_retried_by_their_sender_not_hidden(client, sdb, real):
    cid, req, row, state = seeded(client, sdb)
    complaint_row(sdb, cid).update(dispatch_request_id="DR-5001", status="REJECTED")  # closed before this feature existed
    queue_callback(sdb, row, cid, "COLLECTED")
    outcome = deliver_pending(sdb, sender(client), config(), ignore_backoff=True)
    assert (outcome["delivered"], outcome["retry"]) == (0, 1)
    assert complaint_row(sdb, cid)["status"] == "REJECTED"


def test_their_sender_still_works_for_a_normal_collection(client, sdb, real):
    cid, req, row, state = seeded(client, sdb)
    client.post(f"/api/complaints/{cid}/dispatch", headers=ADMIN)
    approved_ok(sdb)
    client.post(f"/api/complaints/{cid}/dispatch/approve", headers=ADMIN)
    queue_callback(sdb, row, cid, "IN_PROGRESS")
    assert deliver_pending(sdb, sender(client), config(), ignore_backoff=True)["delivered"] == 1
    assert complaint_row(sdb, cid)["status"] == "IN_PROGRESS"
    row["status"] = "COLLECTED"                               # their SQL completes the assignment in the same step that queues the report
    with_assignment(sdb, row, "TR-002", "COMPLETED")
    queue_callback(sdb, row, cid, "COLLECTED")
    delivered = deliver_pending(sdb, sender(client), config(), ignore_backoff=True)["delivered"]
    assert (delivered, complaint_row(sdb, cid)["status"]) == ((1, "RESOLVED") if FLEET_REPORTS_FOLLOW_UPS else (0, "IN_PROGRESS"))


@pytest.mark.parametrize("status, assignment", [("ASSIGNED", "ASSIGNED"), ("IN_PROGRESS", "EN_ROUTE"), ("IN_PROGRESS", "ARRIVED"),
                                                ("OPEN", "CANCELLED"), ("PENDING_APPROVAL", "CANCELLED"), ("CANCELLED", "CANCELLED")])
def test_a_completion_report_their_real_status_route_contradicts_is_not_applied(client, sdb, real, status, assignment):
    cid, row = assigned_through_real_routes(client, sdb)
    row["status"] = status
    sdb.rows("fleet_assignments")[-1]["status"] = assignment
    queue_callback(sdb, row, cid, "COLLECTED")
    summary = deliver_pending(sdb, sender(client), config(), ignore_backoff=True)
    assert (summary["delivered"], summary["retry"]) == (0, 1)
    assert complaint_row(sdb, cid)["status"] == "ASSIGNED" and not complaint_row(sdb, cid).get("resolved_at")
