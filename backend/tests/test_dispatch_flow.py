"""M3-R1 (dispatch errors, fresh recommendation, duplicates, stale approvals) and M3-R3 (cancellation
sync, late callbacks, consistency), driven through the real API against tests/dispatch_fakes.FakeFleet.

FakeFleet is a MOCK of Member 2 that follows their documented contract. These tests prove OUR behaviour
given that contract; tests/integration_member2 checks our adapter against their real routes."""
from datetime import timedelta

import httpx
import pytest

from app.config import get_settings
from app.main import app
from app.services import complaints as complaints_service
from app.services import dispatch, dispatch_state
from app.services.dispatch import HttpDispatchClient, get_dispatch_client
from tests.conftest import INTEGRATION_KEY, auth, submit_complaint
from tests.dispatch_fakes import FakeFleet, refusal, timeout, unreachable, upstream_failure

ADMIN = auth("admin")
CALLBACK_HEADERS = {"X-Integration-Key": INTEGRATION_KEY}
REJECT_REASON = "Complaint rejected by the municipal officer"


@pytest.fixture
def fleet():
    fake = FakeFleet()
    app.dependency_overrides[get_dispatch_client] = lambda: fake
    return fake


# ---------------------------------------------------------------- helpers
def row(db, cid):
    return next(r for r in db.rows("complaints") if r["id"] == cid)


def verified(client):
    cid = submit_complaint(client)["id"]
    assert client.post(f"/api/complaints/{cid}/verify", headers=ADMIN, json={"decision": "VERIFIED"}).status_code == 200
    return cid


def recommend(client, cid, path="dispatch"):
    return client.post(f"/api/complaints/{cid}/{path}", headers=ADMIN)


def approve(client, cid):
    return client.post(f"/api/complaints/{cid}/dispatch/approve", headers=ADMIN)


def reject(client, cid, note="Not a real problem"):
    return client.post(f"/api/complaints/{cid}/verify", headers=ADMIN, json={"decision": "REJECTED", "note": note})


def mark_duplicate(client, cid, original):
    return client.post(f"/api/complaints/{cid}/verify", headers=ADMIN, json={"decision": "DUPLICATE", "duplicate_of": original})


def recommended(client):
    cid = verified(client)
    assert recommend(client, cid).status_code == 200
    return cid


def assigned(client):
    cid = recommended(client)
    assert approve(client, cid).status_code == 200
    return cid


def callback(client, db, cid, status, **overrides):
    body = {"source_id": cid, "request_id": row(db, cid)["dispatch_request_id"], "status": status, "notes": "", **overrides}
    return client.post("/api/integrations/collection-status", json=body, headers=CALLBACK_HEADERS)


def audit(db, action):
    return [r for r in db.rows("audit_logs") if r["action"] == action]


def notifications_for(db, cid):
    citizen = row(db, cid)["citizen_id"]
    return [n for n in db.rows("notifications") if n["user_id"] == citizen]


def history(db, cid, new_status):
    return [h for h in db.rows("complaint_history") if h["complaint_id"] == cid and h["new_status"] == new_status]


def status_of(db, cid):
    return row(db, cid)["status"]


# ================================================================ M3-R1: errors you can act on
def test_no_eligible_truck_is_explained_and_is_not_a_failure(client, db, fleet):
    fleet.free = {"TR-001": 50, "TR-002": 20, "TR-003": 0}
    cid = verified(client)
    response = recommend(client, cid)
    assert response.status_code == 200
    dispatch_view = response.json()["dispatch"]
    assert dispatch_view["outcome"] == "NO_TRUCK_AVAILABLE" and dispatch_view["truck"] is None
    assert "3 trucks with too little free capacity" in dispatch_view["message"]
    assert {r["truck_id"] for r in dispatch_view["rejected"]} == {"TR-001", "TR-002", "TR-003"}
    assert dispatch_view["request_id"] == "DR-5001"
    assert any("No truck can take this collection" in (h["note"] or "") for h in db.rows("complaint_history") if h["is_internal"])
    refused = approve(client, cid)                                    # nothing to approve, and it says so
    assert refused.status_code == 409 and "has not recommended a truck" in refused.json()["detail"]
    assert fleet.count("approve") == 0


def test_asking_again_after_no_truck_finds_one_once_capacity_returns(client, db, fleet):
    fleet.free = {"TR-001": 50}
    cid = verified(client)
    assert recommend(client, cid).json()["dispatch"]["outcome"] == "NO_TRUCK_AVAILABLE"
    fleet.free["TR-001"] = 400
    after = recommend(client, cid).json()["dispatch"]                 # the existing "ask again" button
    assert after["outcome"] == "RECOMMENDED" and after["truck"]["truck_id"] == "TR-001"
    assert len(fleet.requests) == 1


def test_unavailable_recommendation_is_reported_as_such(client, db, fleet):
    fleet.request_recommendation = lambda payload: {"request_id": "DR-5001", "status": "OPEN", "recommended_truck": None}
    cid = verified(client)
    view = recommend(client, cid).json()["dispatch"]
    assert view["outcome"] == "UNAVAILABLE" and "not produced a truck recommendation" in view["message"] and view["truck"] is None


def test_insufficient_capacity_at_approval_keeps_the_meaning_and_discards_the_stale_truck(client, db, fleet):
    cid = recommended(client)
    fleet.free["TR-002"] = 100                                        # someone else's job took the space
    response = approve(client, cid)
    body = response.json()
    assert response.status_code == 409
    assert (body["code"], body["kind"], body["retryable"], body["outcome_uncertain"]) == ("INSUFFICIENT_CAPACITY", "BUSINESS", False, False)
    assert "needs 180 kg, 100 kg free" in body["detail"] and "new recommendation" in body["detail"]
    assert status_of(db, cid) == "VERIFIED" and row(db, cid)["assigned_truck_info"] is None      # cannot be approved again by accident
    assert row(db, cid)["dispatch_meta"]["outcome"] == "INVALIDATED" and row(db, cid)["dispatch_meta"]["recommendation_version"] is None
    assert row(db, cid)["dispatch_request_id"] == "DR-5001"            # the request itself is kept
    assert approve(client, cid).status_code == 409 and fleet.count("approve") == 1       # no second doomed call
    assert fleet.reserved() == 0 and audit(db, "DISPATCH_APPROVE_FAILED")[0]["details"]["code"] == "INSUFFICIENT_CAPACITY"


def test_a_fresh_recommendation_after_a_refusal_reuses_the_same_request_and_can_be_approved(client, db, fleet):
    cid = recommended(client)
    fleet.free["TR-002"] = 100
    assert approve(client, cid).status_code == 409
    fresh = recommend(client, cid, "dispatch/refresh")
    assert fresh.status_code == 200 and fresh.json()["dispatch"]["truck"]["truck_id"] == "TR-003"
    assert approve(client, cid).status_code == 200
    assert status_of(db, cid) == "ASSIGNED" and fleet.reserved() == 180
    assert len(fleet.requests) == 1 and fleet.count("create") == 2    # two asks, ONE collection request
    assert fresh.json()["dispatch"]["request_id"] == "DR-5001"


def test_stale_recommendation_cannot_be_approved(client, db, fleet):
    cid = recommended(client)
    fleet.request_recommendation({"source_id": cid})                  # another session re-quoted: version moved on
    response = approve(client, cid)
    assert response.status_code == 409 and response.json()["code"] == "STALE_RECOMMENDATION"
    assert "changed after you opened" in response.json()["detail"]
    assert status_of(db, cid) == "VERIFIED" and row(db, cid)["assigned_truck_info"] is None and fleet.reserved() == 0
    assert approve(client, cid).status_code == 409                    # still blocked until a fresh one is requested
    assert recommend(client, cid, "dispatch/refresh").status_code == 200 and approve(client, cid).status_code == 200


def test_an_expired_recommendation_is_refused_locally_before_calling_the_fleet_service(client, db, fleet):
    cid = recommended(client)
    meta = row(db, cid)["dispatch_meta"]
    meta["recommended_at"] = (dispatch_state.utc_now() - timedelta(minutes=20)).isoformat()
    assert client.get(f"/api/complaints/{cid}", headers=ADMIN).json()["dispatch"]["expired"] is True
    response = approve(client, cid)
    assert response.status_code == 409 and response.json()["code"] == "RECOMMENDATION_EXPIRED"
    assert "20 minutes old" in response.json()["detail"]
    assert fleet.count("approve") == 0 and row(db, cid)["assigned_truck_info"] is None
    assert row(db, cid)["dispatch_meta"]["outcome"] == "EXPIRED"
    assert recommend(client, cid, "dispatch/refresh").status_code == 200 and approve(client, cid).status_code == 200


def test_the_expiry_age_is_configurable_and_a_recommendation_inside_it_is_approved(client, db, fleet, monkeypatch):
    cid = recommended(client)
    assert client.get(f"/api/complaints/{cid}", headers=ADMIN).json()["dispatch"]["expired"] is False
    row(db, cid)["dispatch_meta"]["recommended_at"] = (dispatch_state.utc_now() - timedelta(seconds=30)).isoformat()
    monkeypatch.setattr(get_settings(), "dispatch_recommendation_max_age_seconds", 10)       # 30 s old, 10 s allowed
    expired = approve(client, cid)
    assert expired.status_code == 409 and expired.json()["code"] == "RECOMMENDATION_EXPIRED" and fleet.count("approve") == 0
    assert recommend(client, cid, "dispatch/refresh").status_code == 200                    # a new one is inside the limit
    assert approve(client, cid).json()["status"] == "ASSIGNED" and fleet.count("approve") == 1


def test_approve_pins_the_truck_the_officer_saw_and_its_version(client, db, fleet):
    cid = recommended(client)
    approve(client, cid)
    call = dict(fleet.calls)["approve"]
    assert call["truck_id"] == "TR-002" and call["version"] == fleet.version


def test_a_request_the_fleet_already_assigned_can_be_confirmed_without_a_version(client, db, fleet):
    """Approval timed out AFTER taking effect, then the officer asks for a recommendation again."""
    cid = recommended(client)
    fleet.fail("approve", timeout(), applied=True)
    assert approve(client, cid).status_code == 504
    row(db, cid)["assigned_truck_info"] = None                        # e.g. the officer discarded the card
    again = recommend(client, cid).json()["dispatch"]
    assert again["truck"]["truck_id"] == "TR-002" and "already shows" in again["message"]
    assert row(db, cid)["dispatch_meta"]["recommendation_version"] is None
    assert approve(client, cid).status_code == 200 and status_of(db, cid) == "ASSIGNED"
    assert fleet.reserved() == 180


# ---------------------------------------------------------------- timeouts, retries, outages
def test_a_slow_recommendation_is_a_504_that_changes_nothing_and_a_retry_never_duplicates(client, db, fleet):
    fleet.fail("create", timeout(), applied=True)                     # worst case: it WAS created, the answer was lost
    cid = verified(client)
    response = recommend(client, cid)
    assert response.status_code == 504
    assert response.json()["code"] == "DISPATCH_TIMEOUT"
    assert response.json()["retryable"] is True and response.json()["outcome_uncertain"] is True
    assert row(db, cid)["assigned_truck_info"] is None and row(db, cid)["dispatch_request_id"] is None
    retry = recommend(client, cid)
    assert retry.status_code == 200 and retry.json()["dispatch"]["request_id"] == "DR-5001"
    assert len(fleet.requests) == 1                                   # the retry found the request that already existed


def test_a_slow_approval_may_have_reserved_and_repeating_it_is_safe(client, db, fleet):
    cid = recommended(client)
    fleet.fail("approve", timeout(), applied=True)
    first = approve(client, cid)
    body = first.json()
    assert first.status_code == 504 and body["outcome_uncertain"] is True and "may or may not have gone through" in body["detail"]
    assert status_of(db, cid) == "VERIFIED" and row(db, cid)["assigned_truck_info"] is not None     # recommendation kept
    assert fleet.reserved() == 180                                    # the uncertainty is real: the truck IS reserved
    retry = approve(client, cid)
    assert retry.status_code == 200 and status_of(db, cid) == "ASSIGNED"
    assert fleet.reserved() == 180 and fleet.free["TR-002"] == 20     # reserved once, not twice


def test_unreachable_service_and_server_errors_are_reported_without_internal_text(client, db, fleet):
    cid = recommended(client)
    fleet.fail("approve", unreachable())
    down = approve(client, cid)
    assert down.status_code == 502 and down.json()["code"] == "DISPATCH_UNREACHABLE" and down.json()["outcome_uncertain"] is False
    fleet.fail("approve", upstream_failure())
    broken = approve(client, cid)
    assert broken.status_code == 502 and broken.json()["code"] == "DISPATCH_UPSTREAM_ERROR" and broken.json()["retryable"] is True
    assert row(db, cid)["assigned_truck_info"] is not None and status_of(db, cid) == "VERIFIED"
    assert approve(client, cid).status_code == 200


def test_a_key_problem_is_a_setup_message(client, db, fleet):
    cid = verified(client)
    fleet.fail("create", dispatch._failure(dispatch.AUTH, write=True, upstream_status=401))
    response = recommend(client, cid)
    assert response.status_code == 502 and response.json()["code"] == "DISPATCH_AUTH_ERROR" and "administrator" in response.json()["detail"]


def test_every_error_keeps_detail_a_plain_string_for_existing_clients(client, db, fleet):
    cid = recommended(client)
    for error in (timeout(), unreachable(), upstream_failure(), refusal(409, "TRY_AGAIN")):
        fleet.fail("approve", error)
        body = approve(client, cid).json()
        assert isinstance(body["detail"], str) and body["code"] and "kind" in body


def test_keys_are_not_in_error_responses_when_the_real_client_is_used(client, db, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "dispatch_api_key", "OUTGOING-dispatch-key-xyz")
    monkeypatch.setattr(settings, "integration_api_key", INTEGRATION_KEY)

    def handler(request):
        assert request.headers["x-integration-key"] == "OUTGOING-dispatch-key-xyz"
        return httpx.Response(500, json={"detail": "boom OUTGOING-dispatch-key-xyz " + INTEGRATION_KEY, "code": "DATABASE_ERROR"})

    real = HttpDispatchClient("https://fleet.invalid", "OUTGOING-dispatch-key-xyz", http=httpx.Client(transport=httpx.MockTransport(handler)))
    app.dependency_overrides[get_dispatch_client] = lambda: real
    cid = verified(client)
    response = recommend(client, cid)
    assert response.status_code == 502
    assert "OUTGOING-dispatch-key-xyz" not in response.text and INTEGRATION_KEY not in response.text


# ---------------------------------------------------------------- no duplicate collection requests
def test_repeated_clicks_on_ask_again_never_create_a_second_request(client, db, fleet):
    cid = verified(client)
    for _ in range(3):
        assert recommend(client, cid, "dispatch/refresh").status_code == 200
    assert len(fleet.requests) == 1
    assert {payload["payload"]["source_id"] for name, payload in fleet.calls if name == "create"} == {cid}
    assert row(db, cid)["dispatch_request_id"] == "DR-5001"


def test_a_different_request_id_is_refused_because_it_would_mean_a_duplicate(client, db, fleet):
    cid = recommended(client)
    original = fleet.request_recommendation
    fleet.request_recommendation = lambda payload: {**original(payload), "request_id": "DR-9999"}
    response = recommend(client, cid, "dispatch/refresh")
    assert response.status_code == 502 and response.json()["code"] == "DISPATCH_REQUEST_ID_CHANGED"
    assert row(db, cid)["dispatch_request_id"] == "DR-5001"          # never overwritten (the callback check depends on it)
    assert audit(db, "DISPATCH_REQUEST_ID_CHANGED")[0]["details"] == {"stored": "DR-5001", "returned": "DR-9999"}


def test_a_sample_request_id_from_the_mock_is_replaced_by_the_real_one(client, db, fleet):
    cid = verified(client)
    row(db, cid)["dispatch_request_id"] = "MOCK-BLR-CMP-1001"
    assert recommend(client, cid).json()["dispatch"]["request_id"] == "DR-5001"


def test_repeated_approve_clicks_assign_once(client, db, fleet):
    cid = recommended(client)
    first, second = approve(client, cid), approve(client, cid)
    assert first.status_code == second.status_code == 200 and second.json()["status"] == "ASSIGNED"
    assert fleet.count("approve") == 1 and len(history(db, cid, "ASSIGNED")) == 1
    assert len([n for n in notifications_for(db, cid) if "truck is assigned" in n["message"]]) == 1


def test_two_officers_approving_at_once_end_in_one_assignment(client, db, fleet):
    cid = recommended(client)
    real_approve = fleet.approve

    def approve_while_the_other_click_finishes(request_id, **kwargs):
        result = real_approve(request_id, **kwargs)
        other = row(db, cid)                                          # the other click commits between our two steps
        other.update(status="ASSIGNED", assigned_at=complaints_service.now_iso())
        return result

    fleet.approve = approve_while_the_other_click_finishes
    response = approve(client, cid)
    assert response.status_code == 200 and response.json()["status"] == "ASSIGNED"
    assert fleet.reserved() == 180 and len(history(db, cid, "ASSIGNED")) == 0      # this click did not write a second transition


def test_refresh_is_only_for_verified_complaints_and_never_touches_an_assigned_one(client, db, fleet):
    cid = assigned(client)
    response = recommend(client, cid, "dispatch/refresh")
    assert response.status_code == 409 and fleet.count("create") == 1
    assert fleet.reserved() == 180 and status_of(db, cid) == "ASSIGNED"


def test_refresh_replaces_the_truck_that_is_shown(client, db, fleet):
    cid = recommended(client)
    assert row(db, cid)["assigned_truck_id"] == "TR-002"
    fleet.free["TR-002"] = 0
    assert recommend(client, cid, "dispatch/refresh").json()["dispatch"]["truck"]["truck_id"] == "TR-003"
    assert row(db, cid)["assigned_truck_id"] == "TR-003"
    assert recommend(client, cid).json()["dispatch"]["truck"]["truck_id"] == "TR-003"      # plain "dispatch" does not re-ask


# ---------------------------------------------------------------- status transitions are preserved
def test_valid_transitions_still_work_and_invalid_ones_still_do_not(client, db, fleet):
    cid = assigned(client)
    assert client.patch(f"/api/complaints/{cid}", headers=ADMIN, json={"status": "IN_PROGRESS"}).status_code == 200
    assert client.patch(f"/api/complaints/{cid}", headers=ADMIN, json={"status": "RESOLVED"}).status_code == 200
    assert status_of(db, cid) == "RESOLVED"
    assert client.post(f"/api/complaints/{cid}/verify", headers=ADMIN, json={"decision": "VERIFIED"}).status_code == 409
    assert client.post(f"/api/complaints/{cid}/dispatch", headers=ADMIN).status_code == 409


def test_an_assigned_complaint_cannot_go_back_to_verified(client, db, fleet):
    cid = assigned(client)
    assert client.post(f"/api/complaints/{cid}/verify", headers=ADMIN, json={"decision": "VERIFIED"}).status_code == 409
    assert status_of(db, cid) == "ASSIGNED"


# ================================================================ M3-R3: cancellation
def test_rejecting_an_assigned_complaint_cancels_the_request_and_releases_the_truck(client, db, fleet):
    cid = assigned(client)
    request_id = row(db, cid)["dispatch_request_id"]
    assert fleet.reserved() == 180 and fleet.free["TR-002"] == 20
    response = reject(client, cid, note="Not a real problem, call me on 98450 12345")
    assert response.status_code == 200 and response.json()["status"] == "REJECTED"
    assert fleet.requests[request_id]["status"] == "CANCELLED" and fleet.reserved() == 0 and fleet.free["TR-002"] == 200
    call = dict(fleet.calls)["cancel"]
    assert call["request_id"] == request_id and call["reason"] == REJECT_REASON       # fixed wording, no officer text / phone
    stored = row(db, cid)
    assert stored["dispatch_cancel_status"] == "CONFIRMED" and stored["dispatch_cancelled_at"] and stored["dispatch_cancel_attempts"] == 1
    entry = audit(db, "DISPATCH_CANCEL_ATTEMPT")[0]["details"]
    assert (entry["outcome"], entry["released_kg"], entry["request_id"], entry["attempt"]) == ("CONFIRMED", 180, request_id, 1)
    assert any("not accepted" in n["message"] for n in notifications_for(db, cid))
    assert any("cancelled with the fleet service (released 180 kg)" in (h["note"] or "") for h in db.rows("complaint_history"))
    view = client.get(f"/api/complaints/{cid}", headers=ADMIN).json()["dispatch"]
    assert view["cancellation"]["status"] == "CONFIRMED"


def test_marking_an_assigned_complaint_duplicate_cancels_it_too(client, db, fleet):
    original = submit_complaint(client)["tracking_id"]
    cid = assigned(client)
    response = mark_duplicate(client, cid, original)
    assert response.status_code == 200 and response.json()["status"] == "DUPLICATE"
    assert dict(fleet.calls)["cancel"]["reason"] == "Complaint marked as a duplicate of another complaint"
    assert fleet.reserved() == 0 and row(db, cid)["dispatch_cancel_status"] == "CONFIRMED"


def test_rejecting_while_only_a_recommendation_exists_withdraws_the_open_request(client, db, fleet):
    cid = recommended(client)
    assert reject(client, cid).status_code == 200
    assert fleet.requests["DR-5001"]["status"] == "CANCELLED" and fleet.count("cancel") == 1


def test_a_complaint_that_was_never_dispatched_does_not_call_the_fleet_service(client, db, fleet):
    cid = verified(client)
    assert reject(client, cid).status_code == 200
    assert fleet.calls == [] and row(db, cid)["dispatch_cancel_status"] is None


def test_the_built_in_mock_goes_through_the_same_path(client, db):
    cid = verified(client)
    recommend(client, cid)
    approve(client, cid)
    assert reject(client, cid).status_code == 200
    assert row(db, cid)["dispatch_cancel_status"] == "CONFIRMED" and status_of(db, cid) == "REJECTED"


def test_a_leftover_mock_request_id_does_not_block_rejection_once_member_2_is_connected(client, db, fleet):
    cid = verified(client)
    row(db, cid).update(dispatch_request_id="MOCK-BLR-CMP-1001")
    assert reject(client, cid).status_code == 200 and row(db, cid)["dispatch_cancel_status"] == "CONFIRMED"


def test_a_real_request_the_fleet_does_not_know_is_not_silently_cancelled(client, db, fleet):
    cid = verified(client)
    row(db, cid).update(dispatch_request_id="DR-4242")
    response = reject(client, cid)
    assert response.status_code == 409 and response.json()["code"] == "REQUEST_NOT_FOUND"
    assert status_of(db, cid) == "VERIFIED" and row(db, cid)["dispatch_cancel_status"] is None


def test_a_collection_that_is_already_done_cannot_be_cancelled_and_nothing_is_reported_as_cancelled(client, db, fleet):
    cid = assigned(client)
    request_id = row(db, cid)["dispatch_request_id"]
    fleet.collect(request_id)                                         # the driver finished; the callback has not arrived yet
    before = len(notifications_for(db, cid))
    response = reject(client, cid)
    assert response.status_code == 409 and response.json()["code"] == "REQUEST_ALREADY_COLLECTED"
    assert "already collected" in response.json()["detail"]
    assert status_of(db, cid) == "ASSIGNED" and row(db, cid)["dispatch_cancel_status"] is None
    assert len(notifications_for(db, cid)) == before                  # the citizen is not told it was rejected
    assert audit(db, "DISPATCH_CANCEL_ATTEMPT")[0]["details"]["outcome"] == "FAILED"
    assert callback(client, db, cid, "COLLECTED").status_code == 200 and status_of(db, cid) == "RESOLVED"


def test_a_collection_in_progress_or_resolved_cannot_be_rejected_at_all(client, db, fleet):
    cid = assigned(client)
    fleet.start(row(db, cid)["dispatch_request_id"])
    assert callback(client, db, cid, "IN_PROGRESS").status_code == 200
    assert reject(client, cid).status_code == 409
    assert fleet.count("cancel") == 0 and status_of(db, cid) == "IN_PROGRESS"
    fleet.collect(row(db, cid)["dispatch_request_id"])
    assert callback(client, db, cid, "COLLECTED").status_code == 200
    assert reject(client, cid).status_code == 409 and mark_duplicate(client, cid, "BLR-CMP-1001").status_code in {409, 422}
    assert fleet.count("cancel") == 0 and status_of(db, cid) == "RESOLVED"


def test_a_failed_cancellation_leaves_everything_as_it_was_and_a_retry_completes_it(client, db, fleet):
    cid = assigned(client)
    fleet.fail("cancel", unreachable())
    before = len(notifications_for(db, cid))
    failed = reject(client, cid)
    assert failed.status_code == 502 and failed.json()["code"] == "DISPATCH_UNREACHABLE" and "cannot be reached" in failed.json()["detail"]
    assert status_of(db, cid) == "ASSIGNED" and fleet.reserved() == 180                    # still consistent: both sides active
    assert row(db, cid)["dispatch_cancel_status"] is None and len(notifications_for(db, cid)) == before
    assert row(db, cid).get("rejection_reason") is None
    retry = reject(client, cid)
    assert retry.status_code == 200 and fleet.reserved() == 0
    assert row(db, cid)["dispatch_cancel_attempts"] == 2
    assert [e["details"]["outcome"] for e in audit(db, "DISPATCH_CANCEL_ATTEMPT")] == ["FAILED", "CONFIRMED"]


@pytest.mark.parametrize("applied", [False, True], ids=["lost-before-effect", "lost-after-effect"])
def test_an_uncertain_cancellation_is_marked_pending_blocks_other_changes_and_retries_safely(client, db, fleet, applied):
    cid = assigned(client)
    fleet.fail("cancel", timeout(), applied=applied)
    response = reject(client, cid)
    body = response.json()
    assert response.status_code == 504 and body["outcome_uncertain"] is True and body["code"] == "DISPATCH_TIMEOUT"
    stored = row(db, cid)
    assert stored["status"] == "ASSIGNED" and stored["dispatch_cancel_status"] == "PENDING" and stored["dispatch_cancel_error"] == "DISPATCH_TIMEOUT"
    assert not any("not accepted" in n["message"] for n in notifications_for(db, cid))          # the citizen is not told
    assert audit(db, "DISPATCH_CANCEL_ATTEMPT")[0]["details"]["outcome"] == "UNCERTAIN"

    # while it is unresolved nothing else may move the complaint
    assert client.patch(f"/api/complaints/{cid}", headers=ADMIN, json={"status": "IN_PROGRESS"}).status_code == 409
    assert callback(client, db, cid, "IN_PROGRESS").status_code == 409
    assert client.post(f"/api/complaints/{cid}/dispatch", headers=ADMIN).status_code == 409
    assert status_of(db, cid) == "ASSIGNED"

    retry = reject(client, cid)
    assert retry.status_code == 200 and status_of(db, cid) == "REJECTED"
    assert fleet.requests["DR-5001"]["status"] == "CANCELLED" and fleet.reserved() == 0
    assert fleet.free["TR-002"] == 200                                # released exactly once, even when it was applied twice
    assert row(db, cid)["dispatch_cancel_status"] == "CONFIRMED" and row(db, cid)["dispatch_cancel_error"] is None


def test_a_server_error_during_cancellation_is_treated_as_uncertain_not_as_failure_to_ignore(client, db, fleet):
    cid = assigned(client)
    fleet.fail("cancel", upstream_failure(), applied=True)
    response = reject(client, cid)
    assert response.status_code == 502 and response.json()["outcome_uncertain"] is True
    assert row(db, cid)["dispatch_cancel_status"] == "PENDING" and fleet.requests["DR-5001"]["status"] == "CANCELLED"   # inconsistent, but FLAGGED
    assert reject(client, cid).status_code == 200


def test_repeating_a_completed_cancellation_does_nothing_more(client, db, fleet):
    cid = assigned(client)
    assert reject(client, cid).status_code == 200
    assert reject(client, cid).status_code == 409                     # REJECTED -> REJECTED is not a transition
    assert mark_duplicate(client, cid, "BLR-CMP-1001").status_code in {409, 422}
    assert fleet.count("cancel") == 1 and len(history(db, cid, "REJECTED")) == 1
    assert len([n for n in notifications_for(db, cid) if "not accepted" in n["message"]]) == 1


def test_a_crash_after_the_fleet_confirmed_is_finished_by_a_retry_without_asking_again(client, db, fleet, monkeypatch):
    cid = assigned(client)
    real = complaints_service.change_status

    def crash(*args, **kwargs):
        raise RuntimeError("database went away")

    monkeypatch.setattr(complaints_service, "change_status", crash)
    with pytest.raises(RuntimeError):
        reject(client, cid)
    monkeypatch.setattr(complaints_service, "change_status", real)
    stored = row(db, cid)
    assert stored["status"] == "ASSIGNED" and stored["dispatch_cancel_status"] == "CONFIRMED"      # flagged: fleet cancelled, complaint not yet
    assert fleet.requests["DR-5001"]["status"] == "CANCELLED"
    assert callback(client, db, cid, "IN_PROGRESS").status_code == 409                              # cannot be revived meanwhile
    assert client.patch(f"/api/complaints/{cid}", headers=ADMIN, json={"status": "IN_PROGRESS"}).status_code == 409
    assert reject(client, cid).status_code == 200
    assert fleet.count("cancel") == 1 and status_of(db, cid) == "REJECTED"


def test_two_simultaneous_rejects_produce_one_rejection(client, db, fleet):
    cid = assigned(client)
    real_cancel = fleet.cancel
    nested = {}

    def cancel_while_the_other_officer_also_clicks(request_id, reason):
        if "done" not in nested:
            nested["done"] = True
            nested["response"] = reject(client, cid)                  # the second click runs to completion inside the first
        return real_cancel(request_id, reason)

    fleet.cancel = cancel_while_the_other_officer_also_clicks
    outer = reject(client, cid)
    assert nested["response"].status_code == 200
    assert outer.status_code == 409                                   # lost the race cleanly
    assert status_of(db, cid) == "REJECTED" and len(history(db, cid, "REJECTED")) == 1
    assert len([n for n in notifications_for(db, cid) if "not accepted" in n["message"]]) == 1
    assert fleet.reserved() == 0 and fleet.free["TR-002"] == 200


def test_cancellation_is_tied_to_the_right_complaint_and_request(client, db, fleet):
    first, second = assigned(client), assigned(client)
    first_id, second_id = row(db, first)["dispatch_request_id"], row(db, second)["dispatch_request_id"]
    assert first_id != second_id
    assert reject(client, first).status_code == 200
    assert [c["request_id"] for n, c in fleet.calls if n == "cancel"] == [first_id]
    assert fleet.requests[second_id]["status"] == "ASSIGNED" and status_of(db, second) == "ASSIGNED"
    assert row(db, second)["dispatch_cancel_status"] is None


# ---------------------------------------------------------------- callbacks during / after cancellation
def test_a_callback_that_arrives_during_the_cancellation_is_deferred_not_applied(client, db, fleet):
    cid = assigned(client)
    real_cancel = fleet.cancel
    seen = {}

    def cancel_with_a_callback_in_flight(request_id, reason):
        seen["during"] = callback(client, db, cid, "IN_PROGRESS")
        return real_cancel(request_id, reason)

    fleet.cancel = cancel_with_a_callback_in_flight
    assert reject(client, cid).status_code == 200
    assert seen["during"].status_code == 409 and seen["during"].json()["code"] == "CANCELLATION_IN_PROGRESS"
    assert status_of(db, cid) == "REJECTED"
    assert audit(db, "COLLECTION_STATUS_DEFERRED")


@pytest.mark.parametrize("late", ["IN_PROGRESS", "COLLECTED"])
def test_a_late_callback_after_a_confirmed_cancellation_is_acknowledged_and_ignored(client, db, fleet, late):
    cid = assigned(client)
    assert reject(client, cid).status_code == 200
    before = (len(notifications_for(db, cid)), len(db.rows("complaint_history")))
    response = callback(client, db, cid, late, notes="Collected by crew")
    assert response.status_code == 200 and response.json() == {"status": "CANCELLED", "ignored": True}
    assert status_of(db, cid) == "REJECTED" and row(db, cid).get("resolved_at") is None and row(db, cid).get("resolution_notes") is None
    assert (len(notifications_for(db, cid)), len(db.rows("complaint_history"))) == before     # nothing changed, nobody told
    assert audit(db, "COLLECTION_STATUS_IGNORED")[-1]["details"]["complaint_status"] == "REJECTED"


def test_a_cancelled_complaint_cannot_be_revived_by_any_route(client, db, fleet):
    cid = assigned(client)
    assert reject(client, cid).status_code == 200
    callback(client, db, cid, "IN_PROGRESS")
    callback(client, db, cid, "COLLECTED")
    for body in ({"status": "IN_PROGRESS"}, {"status": "RESOLVED"}, {"status": "UNDER_REVIEW"}):
        assert client.patch(f"/api/complaints/{cid}", headers=ADMIN, json=body).status_code in {409, 422}
    assert client.post(f"/api/complaints/{cid}/verify", headers=ADMIN, json={"decision": "VERIFIED"}).status_code == 409
    assert client.post(f"/api/complaints/{cid}/dispatch", headers=ADMIN).status_code == 409
    assert approve(client, cid).status_code == 409
    assert status_of(db, cid) == "REJECTED"


def test_a_callback_for_a_closed_complaint_whose_cancel_was_never_confirmed_is_refused_visibly(client, db, fleet):
    """A complaint rejected before this feature existed: the fleet request may still be live."""
    cid = verified(client)
    row(db, cid).update(dispatch_request_id="DR-5001", status="REJECTED")
    response = callback(client, db, cid, "COLLECTED")
    assert response.status_code == 409 and response.json()["code"] == "COMPLAINT_CANCELLED"
    assert status_of(db, cid) == "REJECTED" and audit(db, "COLLECTION_STATUS_REFUSED")


def test_callback_authentication_and_matching_are_unchanged(client, db, fleet):
    cid = assigned(client)
    body = {"source_id": cid, "request_id": row(db, cid)["dispatch_request_id"], "status": "IN_PROGRESS"}
    url = "/api/integrations/collection-status"
    assert client.post(url, json=body).status_code == 401
    assert client.post(url, json=body, headers={"X-Integration-Key": "dispatch-key"}).status_code == 401
    assert client.post(url, json={**body, "request_id": "DR-0"}, headers=CALLBACK_HEADERS).status_code == 409
    assert callback(client, db, cid, "IN_PROGRESS").status_code == 200


# ---------------------------------------------------------------- who may cancel
@pytest.mark.parametrize("who", ["asha", "bala", "driver"])
def test_only_officials_can_reject_or_cancel(client, db, fleet, who):
    cid = assigned(client)
    assert client.post(f"/api/complaints/{cid}/verify", headers=auth(who), json={"decision": "REJECTED", "note": "x"}).status_code == 403
    assert client.post(f"/api/complaints/{cid}/dispatch/reconcile", headers=auth(who)).status_code == 403
    assert client.post(f"/api/complaints/{cid}/dispatch/refresh", headers=auth(who)).status_code == 403
    assert fleet.count("cancel") == 0 and fleet.reserved() == 180 and status_of(db, cid) == "ASSIGNED"


def test_anonymous_and_integration_key_callers_cannot_cancel(client, db, fleet):
    cid = assigned(client)
    body = {"decision": "REJECTED", "note": "x"}
    assert client.post(f"/api/complaints/{cid}/verify", json=body).status_code == 401
    assert client.post(f"/api/complaints/{cid}/verify", json=body, headers=CALLBACK_HEADERS).status_code == 401
    assert client.post(f"/api/complaints/{cid}/verify", json=body, headers={"X-Integration-Key": "dispatch-key"}).status_code == 401
    assert fleet.count("cancel") == 0 and status_of(db, cid) == "ASSIGNED"


# ---------------------------------------------------------------- reconciliation
def test_reconcile_settles_an_unconfirmed_cancellation_the_fleet_did_apply(client, db, fleet):
    cid = assigned(client)
    fleet.fail("cancel", timeout(), applied=True)
    assert reject(client, cid).status_code == 504
    result = client.post(f"/api/complaints/{cid}/dispatch/reconcile", headers=ADMIN)
    report = result.json()["dispatch"]["reconciliation"]
    assert result.status_code == 200 and report["upstream_status"] == "CANCELLED" and "Press Reject" in report["message"]
    assert row(db, cid)["dispatch_cancel_status"] == "CONFIRMED"
    assert reject(client, cid).status_code == 200 and fleet.count("cancel") == 1                  # no second cancel needed


def test_reconcile_clears_a_marker_when_the_fleet_never_cancelled(client, db, fleet):
    cid = assigned(client)
    fleet.fail("cancel", timeout(), applied=False)
    assert reject(client, cid).status_code == 504
    report = client.post(f"/api/complaints/{cid}/dispatch/reconcile", headers=ADMIN).json()["dispatch"]["reconciliation"]
    assert report["upstream_status"] == "ASSIGNED" and "did not take effect" in report["message"]
    assert row(db, cid)["dispatch_cancel_status"] is None
    assert callback(client, db, cid, "IN_PROGRESS").status_code == 200                              # the complaint is live again


def test_reconcile_reports_a_mismatch_it_cannot_fix_instead_of_hiding_it(client, db, fleet):
    cid = assigned(client)
    fleet.requests["DR-5001"]["status"] = "CANCELLED"                 # the fleet team cancelled it on their side
    report = client.post(f"/api/complaints/{cid}/dispatch/reconcile", headers=ADMIN).json()["dispatch"]["reconciliation"]
    assert report["consistent"] is False and "still Assigned" in report["message"]
    assert status_of(db, cid) == "ASSIGNED"                           # we do not auto-change a complaint


def test_reconcile_failure_changes_nothing(client, db, fleet):
    cid = assigned(client)
    fleet.fail("cancel", timeout())
    reject(client, cid)
    fleet.fail("status", timeout())
    response = client.post(f"/api/complaints/{cid}/dispatch/reconcile", headers=ADMIN)
    assert response.status_code == 504 and row(db, cid)["dispatch_cancel_status"] == "PENDING"


# ---------------------------------------------------------------- complaint <-> fleet consistency
FAILURES = {
    "none": None,
    "unreachable": (unreachable(), False),
    "timeout, not applied": (timeout(), False),
    "timeout, applied": (timeout(), True),
    "5xx, applied": (upstream_failure(), True),
}


def assert_never_silently_inconsistent(db, fleet, cid):
    """The invariant behind M3-R3: whenever the two sides disagree, the complaint SAYS so (a marker)."""
    stored = row(db, cid)
    request = fleet.by_source(cid)
    if request is None:
        return
    fleet_cancelled, fleet_active = request["status"] == "CANCELLED", request["status"] in {"ASSIGNED", "IN_PROGRESS"}
    complaint_closed, complaint_active = stored["status"] in {"REJECTED", "DUPLICATE"}, stored["status"] in {"ASSIGNED", "IN_PROGRESS"}
    if complaint_closed:
        assert fleet_cancelled and stored["dispatch_cancel_status"] == "CONFIRMED"         # closed => fleet released
    if complaint_active and fleet_cancelled:
        assert stored["dispatch_cancel_status"] in {"PENDING", "CONFIRMED"}                # flagged, never silent
    if complaint_closed is False and stored["dispatch_cancel_status"] is None and fleet_active:
        assert stored["status"] in {"ASSIGNED", "IN_PROGRESS", "VERIFIED"}
    # capacity: what the fleet holds reserved belongs to requests that are still active
    assert fleet.reserved() == sum(r["reserved"] for r in fleet.requests.values() if r["status"] in {"ASSIGNED", "IN_PROGRESS"})


@pytest.mark.parametrize("failure", list(FAILURES))
@pytest.mark.parametrize("stage", ["recommended", "assigned"])
def test_complaint_and_fleet_never_silently_disagree_and_always_converge(client, db, fleet, stage, failure):
    cid = recommended(client) if stage == "recommended" else assigned(client)
    if FAILURES[failure]:
        error, applied = FAILURES[failure]
        fleet.fail("cancel", error, applied=applied)
    first = reject(client, cid)
    assert_never_silently_inconsistent(db, fleet, cid)
    if failure != "none":
        assert first.status_code in {502, 504} and status_of(db, cid) != "REJECTED"
        assert first.json()["code"] and "detail" in first.json()                            # the officer is told
        for _ in range(2):                                                                  # a retry (or two) always finishes it
            if status_of(db, cid) == "REJECTED":
                break
            reject(client, cid)
            assert_never_silently_inconsistent(db, fleet, cid)
    assert status_of(db, cid) == "REJECTED" and row(db, cid)["dispatch_cancel_status"] == "CONFIRMED"
    assert fleet.by_source(cid)["status"] == "CANCELLED" and fleet.reserved() == 0
    assert fleet.free == {"TR-001": 50, "TR-002": 200, "TR-003": 300}                       # every kg released, exactly once


# ---------------------------------------------------------------- rollout safety & privacy
def test_without_migration_005_ordinary_flows_work_and_cancellation_refuses_safely(client, db, fleet):
    for key in ("dispatch_meta", "dispatch_cancel_status", "dispatch_cancel_attempts", "dispatch_cancel_error", "dispatch_cancelled_at"):
        for r in db.rows("complaints"):
            r.pop(key, None)
    cid = verified(client)
    for r in db.rows("complaints"):                                   # rows created after the strip lack the columns too
        for key in ("dispatch_meta", "dispatch_cancel_status", "dispatch_cancel_attempts", "dispatch_cancel_error", "dispatch_cancelled_at"):
            r.pop(key, None)
    assert recommend(client, cid).status_code == 200
    assert approve(client, cid).status_code == 200 and status_of(db, cid) == "ASSIGNED"
    response = reject(client, cid)
    assert response.status_code == 503 and "005_member3_dispatch_sync" in response.json()["detail"]
    assert status_of(db, cid) == "ASSIGNED" and fleet.count("cancel") == 0 and fleet.reserved() == 180
    other = submit_complaint(client)["id"]                             # a complaint that never reached dispatch is unaffected
    for r in db.rows("complaints"):
        for key in ("dispatch_meta", "dispatch_cancel_status", "dispatch_cancel_attempts", "dispatch_cancel_error", "dispatch_cancelled_at"):
            r.pop(key, None)
    assert reject(client, other).status_code == 200


def test_citizens_never_see_dispatch_internals_or_cancellation_state(client, db, fleet):
    cid = assigned(client)
    mine = client.get(f"/api/complaints/{cid}", headers=auth("asha")).json()
    assert mine["dispatch"] is None                                   # staff-only view
    assert set(mine) & {"dispatch_meta", "dispatch_cancel_status", "dispatch_request_id", "assigned_truck_info"} == set()
    reject(client, cid)
    text = client.get(f"/api/complaints/{cid}", headers=auth("asha")).text
    for secret in ("DR-5001", "dispatch_cancel", "TR-002", "released_kg"):
        assert secret not in text
    assert "DISPATCH" not in " ".join(n["message"] for n in notifications_for(db, cid))
