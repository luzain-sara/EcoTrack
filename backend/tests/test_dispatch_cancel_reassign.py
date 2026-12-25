"""Final integration corrections: cancellation safety, structured eligibility errors, reassignment.

Driven through the real API against tests/dispatch_fakes.FakeFleet. FakeFleet follows Member 2's PUSHED
contract (docs/member2/API_CONTRACT.md @ 8f4dc7d) plus what Luzain has AGREED BUT NOT YET PUSHED:
transactional 409 REQUEST_IN_PROGRESS on a source-key cancel while EN_ROUTE / ARRIVED, and the additive status
fields truck_id / assignment_status / cancelled_at. Those two are MOCK-TESTED here, not integrated.
The scratch merge (docs/INTEGRATION_GUIDE.md) shows what is actually in her code today.
"""
import pytest

from app.main import app
from app.services import dispatch
from app.services.dispatch import clean_reasons, get_dispatch_client, interpret_error, interpret_fleet_status
from tests.conftest import INTEGRATION_KEY, auth, submit_complaint
from tests.dispatch_fakes import FakeFleet, read_timeout, refusal, timeout, upstream_failure
from tests.test_dispatch_flow import (ADMIN, approve, assigned, audit, callback, history, notifications_for, recommend,
                                      recommended, reject, row, status_of, verified)

IN_PROGRESS_SENTENCE = "already on its way"


@pytest.fixture(params=[True, False], ids=["additive-fields", "pushed-shape"])
def fleet(request):
    """True: the status answer carries assignment_status / truck_id / cancelled_at. False: only what Member 2's
    pushed code returns today (the request status). Every test below must hold for both."""
    fake = FakeFleet(additive_fields=request.param)
    app.dependency_overrides[get_dispatch_client] = lambda: fake
    return fake


def request_id_of(db, cid):
    return row(db, cid)["dispatch_request_id"]


def reconcile(client, cid):
    return client.post(f"/api/complaints/{cid}/dispatch/reconcile", headers=ADMIN)


def assert_untouched_by_refused_cancel(db, fleet, cid, *, reserved=180):
    """The complaint is exactly as before: not rejected, no marker, nobody told it was rejected."""
    stored = row(db, cid)
    assert stored["status"] == "ASSIGNED" and stored["dispatch_cancel_status"] is None
    assert stored.get("rejection_reason") is None and stored["assigned_truck_id"] == "TR-002"
    assert not history(db, cid, "REJECTED") and not history(db, cid, "DUPLICATE")
    assert not any("not accepted" in n["message"] for n in notifications_for(db, cid))
    assert fleet.reserved() == reserved                                    # the truck's space is still held


# ================================================================ 1-2: pre-check sees a collection under way
@pytest.mark.parametrize("stage", ["en_route", "arrived"])
@pytest.mark.parametrize("decision", ["REJECTED", "DUPLICATE"])
def test_the_precheck_refuses_while_the_truck_is_en_route_or_arrived_and_calls_nothing(client, db, fleet, stage, decision):
    other = submit_complaint(client)["tracking_id"]
    cid = assigned(client)                                                 # the complaint still says ASSIGNED: its callback lags
    fleet.start(request_id_of(db, cid))
    if stage == "arrived":
        fleet.arrive(request_id_of(db, cid))
    body = {"decision": "REJECTED", "note": "Not real"} if decision == "REJECTED" else {"decision": "DUPLICATE", "duplicate_of": other}
    response = client.post(f"/api/complaints/{cid}/verify", headers=ADMIN, json=body)
    assert response.status_code == 409
    data = response.json()
    assert data["code"] == "REQUEST_IN_PROGRESS" and data["kind"] == "BUSINESS"
    assert IN_PROGRESS_SENTENCE in data["detail"] and "has not been changed" in data["detail"]
    assert "fleet officer" in data["detail"]        # Member 2's real-flow test (test_fleet_phase6a_member3_flow.py) reads this phrase
    assert data["retryable"] is False and data["outcome_uncertain"] is False
    assert fleet.count("status") >= 1 and fleet.count("cancel") == 0       # read, but never asked to cancel
    assert_untouched_by_refused_cancel(db, fleet, cid)
    assert row(db, cid)["dispatch_cancel_attempts"] == 0
    refused = audit(db, "DISPATCH_CANCEL_REFUSED")[0]["details"]
    assert refused["source"] == "precheck" and refused["decision"] == decision


def test_the_precheck_reads_assignment_status_even_when_the_request_status_has_not_moved(client, db):
    """Additive fields only: the request still says ASSIGNED but the assignment is EN_ROUTE."""
    fake = FakeFleet(additive_fields=True)
    app.dependency_overrides[get_dispatch_client] = lambda: fake
    cid = assigned(client)
    fake.requests[request_id_of(db, cid)]["assignment_status"] = "ARRIVED"
    assert fake.requests[request_id_of(db, cid)]["status"] == "ASSIGNED"
    response = reject(client, cid)
    assert response.status_code == 409 and response.json()["code"] == "REQUEST_IN_PROGRESS"
    assert fake.count("cancel") == 0


def test_a_truck_that_has_only_accepted_is_not_underway_and_the_cancel_goes_ahead(client, db, fleet):
    cid = assigned(client)
    if fleet.additive_fields:
        fleet.requests[request_id_of(db, cid)]["assignment_status"] = "ACCEPTED"
    assert reject(client, cid).status_code == 200
    assert fleet.count("status") == 1 and fleet.count("cancel") == 1 and status_of(db, cid) == "REJECTED"
    assert fleet.reserved() == 0


def test_the_complaint_is_not_advanced_by_the_refusal_and_the_late_callback_still_works(client, db, fleet):
    cid = assigned(client)
    fleet.start(request_id_of(db, cid))
    assert reject(client, cid).status_code == 409
    assert status_of(db, cid) == "ASSIGNED"                               # we do not guess; the callback decides
    assert callback(client, db, cid, "IN_PROGRESS").status_code == 200 and status_of(db, cid) == "IN_PROGRESS"
    assert reject(client, cid).status_code == 409 and fleet.count("cancel") == 0     # now the status table refuses it too
    fleet.collect(request_id_of(db, cid))                                 # the driver finishes: the report below is true
    assert callback(client, db, cid, "COLLECTED").status_code == 200 and status_of(db, cid) == "RESOLVED"


def test_a_leftover_marker_from_an_unconfirmed_attempt_is_cleared_when_the_precheck_proves_it_did_not_apply(client, db, fleet):
    cid = assigned(client)
    fleet.fail("cancel", timeout(), applied=False)
    assert reject(client, cid).status_code == 504 and row(db, cid)["dispatch_cancel_status"] == "PENDING"
    fleet.start(request_id_of(db, cid))                                    # the driver set off meanwhile
    response = reject(client, cid)
    assert response.status_code == 409 and response.json()["code"] == "REQUEST_IN_PROGRESS"
    assert row(db, cid)["dispatch_cancel_status"] is None                  # collection callbacks are no longer blocked
    assert callback(client, db, cid, "IN_PROGRESS").status_code == 200


# ================================================================ 3-4: the truck moves after a good pre-check; Member 2 decides
def test_the_fleet_changes_after_a_successful_precheck_and_the_cancel_answer_wins(client, db, fleet, monkeypatch):
    cid = assigned(client)
    rid = request_id_of(db, cid)
    read = fleet.get_status

    def read_then_driver_sets_off(request_id):
        answer = read(request_id)                                          # the pre-check sees an assigned, idle truck ...
        fleet.start(rid)                                                   # ... and the driver sets off before our cancel lands
        return answer

    monkeypatch.setattr(fleet, "get_status", read_then_driver_sets_off)
    response = reject(client, cid)
    assert fleet.count("cancel") == 1                                      # it WAS attempted: the pre-check could not know
    assert response.status_code == 409 and response.json()["code"] == "REQUEST_IN_PROGRESS"
    assert_untouched_by_refused_cancel(db, fleet, cid)
    attempt = audit(db, "DISPATCH_CANCEL_ATTEMPT")[0]["details"]
    assert attempt["outcome"] == "REFUSED" and attempt["code"] == "REQUEST_IN_PROGRESS" and attempt["upstream_status"] == 409
    assert row(db, cid)["dispatch_cancel_status"] is None and row(db, cid)["dispatch_cancel_attempts"] == 1
    assert callback(client, db, cid, "IN_PROGRESS").status_code == 200     # not blocked by a marker


def test_the_authoritative_409_is_handled_even_if_the_precheck_saw_nothing_wrong(client, db, fleet):
    cid = assigned(client)
    fleet.fail("cancel", refusal(409, "REQUEST_IN_PROGRESS", "The driver is already en route", {"status": "EN_ROUTE"}))
    response = reject(client, cid)
    data = response.json()
    assert response.status_code == 409 and data["code"] == "REQUEST_IN_PROGRESS" and data["kind"] == "BUSINESS"
    assert data["extra"] == {"status": "EN_ROUTE"} and IN_PROGRESS_SENTENCE in data["detail"]
    assert "The driver is already en route" not in data["detail"]           # our wording, not theirs
    assert data["retryable"] is False and data["outcome_uncertain"] is False
    assert_untouched_by_refused_cancel(db, fleet, cid)


def test_after_the_refusal_the_officer_can_still_use_the_fleet_check_and_nothing_is_wedged(client, db, fleet):
    cid = assigned(client)
    fleet.fail("cancel", refusal(409, "REQUEST_IN_PROGRESS"))
    assert reject(client, cid).status_code == 409
    report = reconcile(client, cid).json()["dispatch"]["reconciliation"]
    assert report["consistent"] is True and status_of(db, cid) == "ASSIGNED"
    assert reject(client, cid).status_code == 200                          # the refusal was momentary in this scenario


def test_we_never_bypass_the_fleet_guard_by_a_second_route(client, db, fleet):
    """No other complaint route can end an under-way collection: PATCH and verify both refuse, call nothing."""
    cid = assigned(client)
    fleet.start(request_id_of(db, cid))
    assert callback(client, db, cid, "IN_PROGRESS").status_code == 200
    for body in ({"status": "REJECTED"}, {"status": "DUPLICATE"}, {"status": "VERIFIED"}):
        assert client.patch(f"/api/complaints/{cid}", headers=ADMIN, json=body).status_code in {409, 422}
    assert client.post(f"/api/complaints/{cid}/verify", headers=ADMIN, json={"decision": "VERIFIED"}).status_code == 409
    assert fleet.count("cancel") == 0 and status_of(db, cid) == "IN_PROGRESS"


# ================================================================ 13: retries and uncertain outcomes (with the pre-check in front)
def test_a_failed_precheck_fails_closed_without_a_marker_and_a_retry_completes(client, db, fleet):
    cid = assigned(client)
    fleet.fail("status", read_timeout())
    response = reject(client, cid)
    assert response.status_code == 504 and response.json()["code"] == "DISPATCH_TIMEOUT"
    assert response.json()["outcome_uncertain"] is False                   # a read cannot have changed anything
    assert fleet.count("cancel") == 0 and row(db, cid)["dispatch_cancel_status"] is None and status_of(db, cid) == "ASSIGNED"
    assert audit(db, "DISPATCH_CANCEL_PRECHECK")[0]["details"]["outcome"] == "FAILED"
    assert reject(client, cid).status_code == 200 and fleet.reserved() == 0


def test_a_server_error_on_the_precheck_is_reported_without_their_text(client, db, fleet):
    cid = assigned(client)
    fleet.fail("status", upstream_failure())
    response = reject(client, cid)
    assert response.status_code == 502 and response.json()["code"] == "DISPATCH_UPSTREAM_ERROR"
    assert fleet.count("cancel") == 0 and status_of(db, cid) == "ASSIGNED"


@pytest.mark.parametrize("applied", [True, False])
def test_an_uncertain_cancel_is_retried_through_the_precheck_and_converges(client, db, fleet, applied):
    cid = assigned(client)
    fleet.fail("cancel", timeout(), applied=applied)
    first = reject(client, cid)
    assert first.status_code == 504 and first.json()["outcome_uncertain"] is True
    assert row(db, cid)["dispatch_cancel_status"] == "PENDING" and status_of(db, cid) == "ASSIGNED"
    second = reject(client, cid)                                          # pre-check: CANCELLED (applied) or ASSIGNED (not)
    assert second.status_code == 200 and status_of(db, cid) == "REJECTED"
    assert row(db, cid)["dispatch_cancel_status"] == "CONFIRMED" and fleet.reserved() == 0
    assert fleet.free == {"TR-001": 50, "TR-002": 200, "TR-003": 300}      # released exactly once


def test_a_retry_after_an_uncertain_cancel_that_the_fleet_then_refused_leaves_a_clean_complaint(client, db, fleet):
    cid = assigned(client)
    fleet.fail("cancel", timeout(), applied=False)
    assert reject(client, cid).status_code == 504
    fleet.fail("cancel", refusal(409, "REQUEST_IN_PROGRESS"))              # their guard fired on the retry
    assert reject(client, cid).status_code == 409
    assert row(db, cid)["dispatch_cancel_status"] is None and status_of(db, cid) == "ASSIGNED"
    assert row(db, cid)["dispatch_cancel_attempts"] == 2


def test_a_recommendation_only_complaint_is_still_cancelled_without_surprises(client, db, fleet):
    cid = recommended(client)
    assert reject(client, cid).status_code == 200 and fleet.by_source(cid)["status"] == "CANCELLED"


def test_the_built_in_sample_client_still_rejects_normally(client, db):
    app.dependency_overrides.pop(get_dispatch_client, None)
    cid = assigned(client)
    assert reject(client, cid).status_code == 200 and status_of(db, cid) == "REJECTED"


# ================================================================ 6-7: structured eligibility reasons
ELIGIBLE_REASONS = [{"code": "GPS_NOT_FRESH", "message": "No recent GPS position"},
                    {"code": "NO_DRIVER", "message": "No driver is linked to this truck"}]


def test_object_reasons_become_readable_sentences_and_stay_objects(client, db, fleet):
    cid = recommended(client)
    fleet.fail("approve", refusal(409, "TRUCK_NOT_ELIGIBLE", "Truck TR-002 is not eligible", {"reasons": ELIGIBLE_REASONS}))
    response = approve(client, cid)
    data = response.json()
    assert response.status_code == 409 and data["code"] == "TRUCK_NOT_ELIGIBLE"
    assert data["detail"] == ("The recommended truck can no longer take this job: the truck has no recent GPS position; "
                              "the truck has no driver linked. Request a new recommendation.")
    assert "[object Object]" not in response.text and "{" not in data["detail"]
    assert data["extra"]["reasons"] == [{"code": "GPS_NOT_FRESH", "message": "The truck has no recent GPS position."},
                                        {"code": "NO_DRIVER", "message": "The truck has no driver linked."}]
    assert row(db, cid)["assigned_truck_info"] is None                     # still discarded, as before
    assert recommend(client, cid, "dispatch/refresh").status_code == 200


def test_every_documented_eligibility_code_has_our_own_sentence():
    for code in ("TRUCK_NOT_ACTIVE", "GPS_NOT_FRESH", "NO_DRIVER", "WASTE_TYPE_MISMATCH", "TOO_MANY_ASSIGNMENTS",
                 "INSUFFICIENT_CAPACITY", "EXCEEDS_MAX_CAPACITY", "ALREADY_ASSIGNED_TO_REQUEST"):
        [reason] = clean_reasons([{"code": code, "message": "whatever they wrote"}])
        assert reason["message"].endswith(".") and "whatever" not in reason["message"] and code not in reason["message"]


def test_the_older_list_of_bare_codes_still_works():
    error = interpret_error(409, {"detail": "x", "code": "TRUCK_NOT_ELIGIBLE", "extra": {"reasons": ["TRUCK_NOT_ACTIVE"]}}, write=True)
    assert "not on duty" in error.message and error.extra["reasons"][0]["code"] == "TRUCK_NOT_ACTIVE"


def test_upstream_text_in_reasons_is_never_exposed():
    hostile = [{"code": "GPS_NOT_FRESH", "message": "<script>alert(1)</script> key=sk-secret"},
               {"code": "SOME_NEW_RULE", "message": "internal host db-7.private token=abc"}]
    error = interpret_error(409, {"detail": "Truck TR-9 at db-7.private", "code": "TRUCK_NOT_ELIGIBLE", "extra": {"reasons": hostile}}, write=True)
    text = error.message + str(error.extra)
    for leaked in ("script", "sk-secret", "db-7", "token=abc", "TR-9"):
        assert leaked not in text, leaked
    assert error.extra["reasons"][1] == {"code": "SOME_NEW_RULE", "message": "Not eligible (SOME_NEW_RULE)."}


@pytest.mark.parametrize("extra", [
    None, {}, {"reasons": None}, {"reasons": []}, {"reasons": "GPS_NOT_FRESH"}, {"reasons": {"code": "GPS_NOT_FRESH"}},
    {"reasons": [None, 5, True, [], {}, {"message": "no code"}, {"code": 7}, {"code": "lowercase"}, {"code": ""}, {"code": "A"}]},
    "reasons", ["GPS_NOT_FRESH"], 42,
], ids=lambda e: repr(e)[:40])
def test_missing_or_malformed_reasons_fall_back_to_the_general_sentence(client, db, fleet, extra):
    cid = recommended(client)
    fleet.fail("approve", refusal(409, "TRUCK_NOT_ELIGIBLE", "x", extra))
    response = approve(client, cid)
    data = response.json()
    assert response.status_code == 409 and data["code"] == "TRUCK_NOT_ELIGIBLE"
    assert "off duty" in data["detail"] and "[object Object]" not in response.text
    assert "reasons" not in data.get("extra", {})
    assert row(db, cid)["assigned_truck_info"] is None


def test_a_partly_valid_list_keeps_only_the_valid_distinct_entries_and_is_capped():
    mixed = [{"code": "NO_DRIVER"}, None, {"code": "NO_DRIVER", "message": "again"}, "TRUCK_NOT_ACTIVE", {"code": 3}]
    assert [r["code"] for r in clean_reasons(mixed)] == ["NO_DRIVER", "TRUCK_NOT_ACTIVE"]
    many = [{"code": f"RULE_{n:02d}"} for n in range(40)]
    assert len(clean_reasons(many)) == 10


def test_other_dispatch_errors_are_unchanged_by_the_new_parser(client, db, fleet):
    cid = recommended(client)
    fleet.fail("approve", refusal(409, "INSUFFICIENT_CAPACITY", "x", {"available_kg": 50, "required_kg": 180}))
    data = approve(client, cid).json()
    assert data["code"] == "INSUFFICIENT_CAPACITY" and "needs 180 kg, 50 kg free" in data["detail"]
    assert data["extra"] == {"available_kg": 50, "required_kg": 180}
    assert interpret_error(409, {"code": "STALE_RECOMMENDATION", "extra": {"current_version": 4}}, write=True).extra == {"current_version": 4}


# ================================================================ reading the fleet status
def test_fleet_status_reading_handles_every_shape():
    additive = interpret_fleet_status({"status": "OPEN", "truck_id": "TR-002", "assignment_status": "CANCELLED", "cancelled_at": "2026-12-20T10:00:00Z"})
    assert additive == {"request_status": "OPEN", "assignment_status": "CANCELLED", "truck_id": "TR-002",
                        "cancelled_at": "2026-12-20T10:00:00Z", "underway": False, "awaiting": True}
    nested = interpret_fleet_status({"status": "ASSIGNED", "assignment": {"status": "ARRIVED", "truck_id": "TR-003"}})
    assert nested["assignment_status"] == "ARRIVED" and nested["truck_id"] == "TR-003" and nested["underway"] is True
    pushed = interpret_fleet_status({"request_id": "DR-1", "status": "IN_PROGRESS"})
    assert pushed["underway"] is True and pushed["assignment_status"] is None
    assert interpret_fleet_status({"status": "PENDING_APPROVAL"})["awaiting"] is True
    assert interpret_fleet_status({"status": "ASSIGNED"}) | {} == {"request_status": "ASSIGNED", "assignment_status": None, "truck_id": None,
                                                                  "cancelled_at": None, "underway": False, "awaiting": False}


@pytest.mark.parametrize("body", [None, [], "x", 5, {}, {"status": 7}, {"status": "WHATEVER", "assignment_status": {"a": 1}, "truck_id": ["x"],
                                                                         "cancelled_at": 12, "assignment": "no"},
                                  {"status": "OPEN", "truck_id": "<b>x</b>", "assignment": {"truck_id": "../../etc"}}])
def test_fleet_status_reading_never_raises_and_drops_unknown_values(body):
    info = interpret_fleet_status(body)
    assert info["request_status"] in {None, "OPEN"} and info["assignment_status"] is None
    assert info["truck_id"] is None and info["underway"] is False


# ================================================================ 8-9: reassignment, ASSIGNED -> OPEN / PENDING_APPROVAL
def withdrawn(client, db, fleet, then="OPEN"):
    cid = assigned(client)
    fleet.admin_cancel_assignment(request_id_of(db, cid), then=then)
    return cid


@pytest.mark.parametrize("then", ["OPEN", "PENDING_APPROVAL", "NO_TRUCK_AVAILABLE"])
def test_an_assigned_complaint_whose_truck_the_fleet_withdrew_goes_back_to_verified_cleanly(client, db, fleet, then):
    cid = withdrawn(client, db, fleet, then)
    before_requests = dict(fleet.requests)
    response = reconcile(client, cid)
    assert response.status_code == 200
    detail = response.json()
    assert detail["status"] == "VERIFIED" and detail["dispatch"]["reconciliation"]["reassigned"] is True
    assert detail["dispatch"]["reconciliation"]["consistent"] is True and "back to Verified" in detail["dispatch"]["reconciliation"]["message"]
    stored = row(db, cid)
    assert (stored["status"], stored["assigned_truck_id"], stored["assigned_truck_info"], stored["assigned_at"]) == ("VERIFIED", None, None, None)
    assert stored["dispatch_request_id"] == "DR-5001"                      # the request is kept: no duplicate will ever be made
    meta = stored["dispatch_meta"]
    assert meta["outcome"] == "REASSIGNED" and meta["recommendation_version"] is None and "recommended_at" not in meta
    assert meta["previous_truck_id"] == "TR-002"
    assert detail["dispatch"]["truck"] is None and detail["dispatch"]["approved"] is False and detail["dispatch"]["outcome"] == "REASSIGNED"
    assert fleet.requests == before_requests                               # reading and reverting changed nothing on their side
    assert fleet.count("cancel") == 0


def test_reassignment_keeps_history_and_audit_and_tells_the_citizen_without_internals(client, db, fleet):
    cid = withdrawn(client, db, fleet)
    reconcile(client, cid)
    [entry] = history(db, cid, "VERIFIED")[-1:]
    assert entry["old_status"] == "ASSIGNED" and entry["is_internal"] is False and "replaced" in entry["note"]
    assert len(history(db, cid, "ASSIGNED")) == 1                          # the original approval is still on record
    assert audit(db, "DISPATCH_APPROVED") and audit(db, "DISPATCH_RECONCILED")
    [withdrawn_audit] = audit(db, "DISPATCH_ASSIGNMENT_WITHDRAWN")
    assert withdrawn_audit["details"]["previous_truck_id"] == "TR-002" and withdrawn_audit["details"]["request_id"] == "DR-5001"
    assert any(n["title"] == "Truck being reassigned" for n in notifications_for(db, cid))
    mine = client.get(f"/api/complaints/{cid}", headers=auth("asha"))
    text = mine.text
    assert mine.json()["status"] == "VERIFIED" and mine.json().get("collection") is None
    for secret in ("TR-002", "KA-01", "DR-5001", "REASSIGNED", "dispatch_meta"):
        assert secret not in text, secret
    assert all("TR-002" not in n["message"] for n in notifications_for(db, cid))


def test_reconcile_is_idempotent_a_second_check_changes_nothing(client, db, fleet):
    cid = withdrawn(client, db, fleet)
    reconcile(client, cid)
    snapshot = (dict(row(db, cid)), len(db.rows("complaint_history")), len(audit(db, "DISPATCH_ASSIGNMENT_WITHDRAWN")))
    again = reconcile(client, cid)
    assert again.status_code == 200 and again.json()["dispatch"]["reconciliation"]["reassigned"] is False
    assert (row(db, cid), len(db.rows("complaint_history")), len(audit(db, "DISPATCH_ASSIGNMENT_WITHDRAWN"))) == (snapshot[0], snapshot[1], snapshot[2])


def test_a_withdrawn_truck_is_not_detected_by_a_plain_page_read_only_by_a_check(client, db, fleet):
    cid = withdrawn(client, db, fleet)
    assert client.get(f"/api/complaints/{cid}", headers=ADMIN).json()["status"] == "ASSIGNED"      # reads never call the fleet
    assert fleet.count("status") == 0


def test_the_sample_client_is_never_read_as_a_withdrawn_truck(client, db):
    app.dependency_overrides.pop(get_dispatch_client, None)               # the built-in sample answers PENDING_APPROVAL to everything
    cid = assigned(client)
    report = reconcile(client, cid).json()["dispatch"]["reconciliation"]
    assert report["reassigned"] is False and status_of(db, cid) == "ASSIGNED"


def test_a_collection_already_in_progress_is_reported_but_never_reverted(client, db, fleet):
    cid = assigned(client)
    fleet.start(request_id_of(db, cid))
    assert callback(client, db, cid, "IN_PROGRESS").status_code == 200
    fleet.requests[request_id_of(db, cid)]["status"] = "OPEN"              # the fleet says: waiting for a truck
    report = reconcile(client, cid).json()["dispatch"]["reconciliation"]
    assert report["consistent"] is False and "does not change a collection that was started" in report["message"]
    assert status_of(db, cid) == "IN_PROGRESS" and row(db, cid)["assigned_truck_id"] == "TR-002"
    assert not audit(db, "DISPATCH_ASSIGNMENT_WITHDRAWN")


def test_a_complaint_that_changed_while_it_was_being_checked_is_left_alone(client, db, fleet, monkeypatch):
    cid = withdrawn(client, db, fleet)
    read = fleet.get_status

    def read_then_callback_lands(request_id):
        answer = read(request_id)
        db.table("complaints").update({"status": "IN_PROGRESS"}).eq("id", cid).execute()      # a callback got in first
        return answer

    monkeypatch.setattr(fleet, "get_status", read_then_callback_lands)
    report = reconcile(client, cid).json()["dispatch"]["reconciliation"]
    assert report["consistent"] is False and report["reassigned"] is False and "changed by someone else" in report["message"]
    stored = row(db, cid)
    assert stored["status"] == "IN_PROGRESS" and stored["assigned_truck_id"] == "TR-002" and stored["assigned_truck_info"]
    assert not audit(db, "DISPATCH_ASSIGNMENT_WITHDRAWN")


def test_a_reassignment_during_an_unconfirmed_cancellation_waits_for_the_cancellation_to_be_settled(client, db, fleet):
    cid = assigned(client)
    fleet.fail("cancel", timeout(), applied=False)
    assert reject(client, cid).status_code == 504 and row(db, cid)["dispatch_cancel_status"] == "PENDING"
    fleet.admin_cancel_assignment(request_id_of(db, cid))
    report = reconcile(client, cid).json()["dispatch"]["reconciliation"]       # the marker is settled first, then the truck is reverted
    assert row(db, cid)["dispatch_cancel_status"] is None and report["reassigned"] is True and status_of(db, cid) == "VERIFIED"


def test_without_migration_005_a_reassignment_is_not_attempted(client, db, fleet):
    cid = withdrawn(client, db, fleet)
    for r in db.rows("complaints"):
        for key in ("dispatch_meta", "dispatch_cancel_status", "dispatch_cancel_attempts", "dispatch_cancel_error", "dispatch_cancelled_at"):
            r.pop(key, None)
    assert reconcile(client, cid).status_code == 503 and status_of(db, cid) == "ASSIGNED"


# ================================================================ 10-11: fresh recommendation, no duplicate request
def test_after_reassignment_a_fresh_recommendation_can_be_requested_and_approved(client, db, fleet):
    cid = withdrawn(client, db, fleet)
    fleet.free["TR-002"] = 50                                             # the old truck was given other work meanwhile
    reconcile(client, cid)
    old_version = fleet.requests["DR-5001"]["version"]
    asked = recommend(client, cid)                                        # the normal "request recommendation" button
    assert asked.status_code == 200
    truck = asked.json()["dispatch"]["truck"]
    assert truck["truck_id"] == "TR-003" and asked.json()["dispatch"]["outcome"] == "RECOMMENDED"
    meta = row(db, cid)["dispatch_meta"]
    assert meta["recommendation_version"] == fleet.requests["DR-5001"]["version"] > old_version and meta["recommended_at"]
    assert "reassigned_at" not in meta and asked.json()["dispatch"]["reassigned_at"] is None
    assert approve(client, cid).status_code == 200
    assert status_of(db, cid) == "ASSIGNED" and row(db, cid)["assigned_truck_id"] == "TR-003"
    last = [c for c in fleet.calls if c[0] == "approve"][-1][1]
    assert last["truck_id"] == "TR-003" and last["version"] == meta["recommendation_version"]
    assert fleet.requests["DR-5001"]["truck"] == "TR-003" and fleet.reserved() == 180
    assert callback(client, db, cid, "IN_PROGRESS").status_code == 200 and status_of(db, cid) == "IN_PROGRESS"


def test_after_reassignment_the_same_truck_may_come_back_if_it_is_still_the_best(client, db, fleet):
    cid = withdrawn(client, db, fleet)
    reconcile(client, cid)
    assert recommend(client, cid).json()["dispatch"]["truck"]["truck_id"] == "TR-002"
    assert approve(client, cid).status_code == 200 and status_of(db, cid) == "ASSIGNED"


def test_reassignment_never_creates_a_second_collection_request(client, db, fleet):
    cid = withdrawn(client, db, fleet)
    for _ in range(2):
        reconcile(client, cid)
    for _ in range(3):
        recommend(client, cid)
    recommend(client, cid, "dispatch/refresh")
    approve(client, cid)
    approve(client, cid)                                                  # double click
    reconcile(client, cid)
    assert len(fleet.requests) == 1 and list(fleet.requests) == ["DR-5001"]
    assert row(db, cid)["dispatch_request_id"] == "DR-5001" and fleet.reserved() == 180
    assert {c[1]["payload"]["source_id"] for c in fleet.calls if c[0] == "create"} == {cid}
    assert status_of(db, cid) == "ASSIGNED"


def test_the_fleet_re_approving_from_its_dashboard_converges_with_our_next_steps(client, db, fleet):
    cid = withdrawn(client, db, fleet)
    reconcile(client, cid)
    fleet.admin_approve("DR-5001", "TR-003")                              # their dashboard assigns TR-003 (allowed after a cancel)
    report = reconcile(client, cid).json()["dispatch"]["reconciliation"]
    assert report["consistent"] is False and "recommendation" in report["message"] and status_of(db, cid) == "VERIFIED"
    shown = recommend(client, cid).json()["dispatch"]
    assert shown["truck"]["truck_id"] == "TR-003" and "already shows this request as assigned" in shown["message"]
    assert approve(client, cid).status_code == 200
    assert row(db, cid)["assigned_truck_id"] == "TR-003" and fleet.reserved() == 180 and len(fleet.requests) == 1


# ================================================================ 12: stale recommendations and callbacks
def test_a_stale_page_cannot_approve_a_truck_that_was_withdrawn(client, db, fleet):
    cid = withdrawn(client, db, fleet)
    reconcile(client, cid)
    approves = fleet.count("approve")
    response = approve(client, cid)                                       # an old tab still shows "Approve dispatch"
    assert response.status_code == 409 and fleet.count("approve") == approves
    assert status_of(db, cid) == "VERIFIED" and row(db, cid)["assigned_truck_id"] is None


def test_a_stale_version_from_before_the_reassignment_is_never_sent_again(client, db, fleet):
    cid = recommended(client)
    stale_version = row(db, cid)["dispatch_meta"]["recommendation_version"]
    assert approve(client, cid).status_code == 200
    fleet.admin_cancel_assignment(request_id_of(db, cid))
    reconcile(client, cid)
    recommend(client, cid)
    approve(client, cid)
    sent = [c[1]["version"] for c in fleet.calls if c[0] == "approve"]
    assert sent[0] == stale_version and sent[-1] > stale_version and None not in sent


def test_the_recommendation_is_not_trusted_past_900_seconds_after_a_reassignment_either(client, db, fleet, monkeypatch):
    from datetime import timedelta
    from app.services import dispatch_state
    cid = withdrawn(client, db, fleet)
    reconcile(client, cid)
    recommend(client, cid)
    later = dispatch_state.utc_now() + timedelta(seconds=901)
    monkeypatch.setattr(dispatch_state, "utc_now", lambda: later)
    approves = fleet.count("approve")
    response = approve(client, cid)
    assert response.status_code == 409 and response.json()["code"] == "RECOMMENDATION_EXPIRED" and fleet.count("approve") == approves


def test_an_old_collection_report_cannot_put_a_reassigned_complaint_back_on_a_truck(client, db, fleet):
    cid = withdrawn(client, db, fleet)
    reconcile(client, cid)
    for status in ("IN_PROGRESS", "COLLECTED"):
        response = callback(client, db, cid, status)
        assert response.status_code == 409 and response.json()["code"] == "COMPLAINT_NOT_ASSIGNED"      # the sender retries a 409, never counts it delivered
    stored = row(db, cid)
    assert (stored["status"], stored["assigned_truck_id"], stored["assigned_truck_info"]) == ("VERIFIED", None, None)
    refused = audit(db, "COLLECTION_STATUS_REFUSED")
    assert len(refused) == 2 and refused[0]["details"]["reason"] == "not_assigned"
    assert not history(db, cid, "IN_PROGRESS") and not history(db, cid, "RESOLVED")
    recommend(client, cid)
    approve(client, cid)                                                  # once a new truck is approved the retry is accepted
    assert callback(client, db, cid, "IN_PROGRESS").status_code == 200 and status_of(db, cid) == "IN_PROGRESS"


def test_callbacks_for_complaints_that_were_never_assigned_are_refused_with_the_same_code(client, db, fleet):
    cid = recommended(client)
    response = callback(client, db, cid, "IN_PROGRESS")
    assert response.status_code == 409 and response.json()["code"] == "COMPLAINT_NOT_ASSIGNED" and status_of(db, cid) == "VERIFIED"


def test_callback_matching_and_authentication_are_unchanged(client, db, fleet):
    cid = assigned(client)
    assert callback(client, db, cid, "IN_PROGRESS", request_id="DR-9999").status_code == 409
    assert client.post("/api/integrations/collection-status", headers={"X-Integration-Key": "wrong"},
                       json={"source_id": cid, "request_id": "DR-5001", "status": "IN_PROGRESS", "notes": ""}).status_code == 401
    assert callback(client, db, cid, "IN_PROGRESS").status_code == 200 and callback(client, db, cid, "IN_PROGRESS").status_code == 200


def test_reassignment_and_cancellation_do_not_interleave_into_a_wrong_state(client, db, fleet):
    """Withdraw, then reject: the request is awaiting a truck, so the cancel is accepted and the complaint closes cleanly."""
    cid = withdrawn(client, db, fleet)
    reconcile(client, cid)
    assert reject(client, cid).status_code == 200
    assert status_of(db, cid) == "REJECTED" and fleet.requests["DR-5001"]["status"] == "CANCELLED" and fleet.reserved() == 0
    assert callback(client, db, cid, "IN_PROGRESS").status_code == 200      # a late report is acknowledged and ignored
    assert status_of(db, cid) == "REJECTED"


def test_officers_only(client, db, fleet):
    cid = withdrawn(client, db, fleet)
    for who in ("asha", "driver"):
        assert client.post(f"/api/complaints/{cid}/dispatch/reconcile", headers=auth(who)).status_code == 403
    assert client.post(f"/api/complaints/{cid}/dispatch/reconcile").status_code == 401
    assert client.post(f"/api/complaints/{cid}/dispatch/reconcile", headers={"X-Integration-Key": INTEGRATION_KEY}).status_code == 401
    assert status_of(db, cid) == "ASSIGNED"


# ================================================================ late / repeated / out-of-order callbacks
def test_a_late_in_progress_after_collected_is_acknowledged_and_ignored_not_retried_forever(client, db, fleet):
    cid = assigned(client)
    assert callback(client, db, cid, "IN_PROGRESS").status_code == 200
    fleet.collect(request_id_of(db, cid))
    assert callback(client, db, cid, "COLLECTED").status_code == 200 and status_of(db, cid) == "RESOLVED"
    late = callback(client, db, cid, "IN_PROGRESS")                        # a 409 here would be retried and parked by their sender
    assert late.status_code == 200 and late.json() == {"status": "RESOLVED", "ignored": True}
    assert status_of(db, cid) == "RESOLVED" and len(history(db, cid, "RESOLVED")) == 1
    assert audit(db, "COLLECTION_STATUS_IGNORED")[-1]["details"]["reason"] == "superseded"
    assert callback(client, db, cid, "COLLECTED").status_code == 200       # a repeat of the final report is still harmless
    assert len(history(db, cid, "RESOLVED")) == 1 and len([n for n in notifications_for(db, cid) if n["title"] == "Complaint resolved"]) == 1


def test_collected_without_a_prior_in_progress_and_repeated_reports_end_in_one_resolution(client, db, fleet):
    cid = assigned(client)
    fleet.collect(request_id_of(db, cid))
    for status in ("COLLECTED", "COLLECTED", "IN_PROGRESS", "COLLECTED"):
        assert callback(client, db, cid, status).status_code == 200
    assert status_of(db, cid) == "RESOLVED" and len(history(db, cid, "RESOLVED")) == 1 and len(history(db, cid, "IN_PROGRESS")) == 1


# ================================================================ 8b: the officer SWAPPED the truck between two checks
# (Member 2's handoff: "a reassignment shows as a different truck_id"; the request never looks "waiting" to us)
def swapped(client, db, fleet, new_truck="TR-003"):
    cid = assigned(client)
    fleet.admin_cancel_assignment(request_id_of(db, cid))
    fleet.admin_approve(request_id_of(db, cid), new_truck)
    return cid


def test_a_truck_swapped_by_the_fleet_is_detected_and_the_complaint_goes_back_to_verified(client, db, fleet):
    if not fleet.additive_fields:
        pytest.skip("the swap is only visible through Member 2's additive truck_id (their pushed shape cannot show it)")
    cid = swapped(client, db, fleet)
    response = reconcile(client, cid)
    detail = response.json()
    assert response.status_code == 200 and detail["status"] == "VERIFIED"
    recon = detail["dispatch"]["reconciliation"]
    assert recon["reassigned"] is True and "replaced the truck" in recon["message"]
    stored = row(db, cid)
    assert (stored["assigned_truck_id"], stored["assigned_truck_info"], stored["assigned_at"]) == (None, None, None)
    assert stored["dispatch_request_id"] == "DR-5001" and stored["dispatch_meta"]["previous_truck_id"] == "TR-002"
    assert fleet.requests["DR-5001"]["truck"] == "TR-003" and fleet.count("cancel") == 0     # their assignment was never touched
    mine = client.get(f"/api/complaints/{cid}", headers=auth("asha"))
    assert mine.json()["status"] == "VERIFIED" and all(secret not in mine.text for secret in ("TR-002", "TR-003", "KA-01", "DR-5001"))
    [entry] = audit(db, "DISPATCH_ASSIGNMENT_WITHDRAWN")
    assert entry["details"]["fleet_truck_id"] == "TR-003" and entry["details"]["previous_truck_id"] == "TR-002"


def test_after_a_swap_the_officer_adopts_the_truck_the_fleet_chose_without_a_second_reservation(client, db, fleet):
    if not fleet.additive_fields:
        pytest.skip("needs the additive truck_id")
    cid = swapped(client, db, fleet)
    reconcile(client, cid)
    reserved_before = fleet.reserved()
    assert recommend(client, cid).json()["dispatch"]["truck"]["truck_id"] == "TR-003"        # the assigned truck is quoted back
    assert approve(client, cid).status_code == 200
    assert status_of(db, cid) == "ASSIGNED" and row(db, cid)["assigned_truck_id"] == "TR-003"
    assert fleet.reserved() == reserved_before == 180 and len([r for r in fleet.requests.values()]) == 1


def test_cancelled_and_re_approved_with_the_same_truck_is_not_a_change(client, db, fleet):
    cid = assigned(client)
    fleet.admin_cancel_assignment(request_id_of(db, cid))
    fleet.admin_approve(request_id_of(db, cid), "TR-002")
    detail = reconcile(client, cid).json()
    assert detail["status"] == "ASSIGNED" and detail["dispatch"]["reconciliation"]["reassigned"] is False
    assert row(db, cid)["assigned_truck_id"] == "TR-002" and not audit(db, "DISPATCH_ASSIGNMENT_WITHDRAWN")


def test_a_swap_after_the_truck_set_off_is_reported_never_reverted(client, db, fleet):
    cid = swapped(client, db, fleet)
    fleet.start(request_id_of(db, cid))
    detail = reconcile(client, cid).json()
    assert detail["status"] == "ASSIGNED" and row(db, cid)["assigned_truck_id"] == "TR-002"
    assert detail["dispatch"]["reconciliation"]["reassigned"] is False and not audit(db, "DISPATCH_ASSIGNMENT_WITHDRAWN")


def test_a_swap_during_an_unconfirmed_cancellation_settles_the_marker_first_then_reverts(client, db, fleet):
    if not fleet.additive_fields:
        pytest.skip("needs the additive truck_id")
    cid = assigned(client)
    fleet.fail("cancel", timeout(), applied=False)
    assert reject(client, cid).status_code == 504 and row(db, cid)["dispatch_cancel_status"] == "PENDING"
    fleet.admin_cancel_assignment(request_id_of(db, cid))
    fleet.admin_approve(request_id_of(db, cid), "TR-003")
    report = reconcile(client, cid).json()["dispatch"]["reconciliation"]
    assert row(db, cid)["dispatch_cancel_status"] is None and report["reassigned"] is True and status_of(db, cid) == "VERIFIED"
