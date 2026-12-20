"""Phase 6B receiver-side reconciliation: a collection report that reaches a complaint that is back in VERIFIED.

THE BUG. The fleet team withdraws a truck: the complaint goes ASSIGNED -> VERIFIED and the SAME fleet request lives on. A fleet
officer assigns another truck from THEIR dashboard and the driver collects before anyone here adopts it. The IN_PROGRESS /
COLLECTED callbacks used to be answered 409 COMPLAINT_NOT_ASSIGNED, retried, and parked: the complaint could not resolve
(VERIFIED -> RESOLVED is illegal) and could not get a new request (the old one was collected).

THE RULE under test (services/collection_reconcile.py): the report is applied only when the fleet service ITSELF confirms it
(GET /api/dispatch/requests/{id}: same request, same complaint, not cancelled, not superseded, far enough along) and is then
applied as the ordinary chain VERIFIED -> ASSIGNED -> IN_PROGRESS [-> RESOLVED]. COMPLAINT_TRANSITIONS is unchanged.

Driven through the real API against tests/dispatch_fakes.FakeFleet, which follows Member 2's documented contract (a MOCK of
their service: these tests prove OUR behaviour given that contract, not hosted connectivity). Every test runs for both the
additive-fields status answer and the pushed shape (request status only).
"""
import pytest

from app.constants import COMPLAINT_TRANSITIONS
from app.main import app
from app.services.dispatch import get_dispatch_client
from tests.conftest import INTEGRATION_KEY, auth
from tests.dispatch_fakes import FakeFleet, read_timeout, refusal, timeout, unreachable, upstream_failure
from tests.test_dispatch_flow import (ADMIN, assigned, audit, callback, history, notifications_for, row, status_of, verified)

OLD_TRUCK, NEW_TRUCK = "TR-002", "TR-003"


@pytest.fixture(params=[True, False], ids=["additive-fields", "pushed-shape"])
def fleet(request):
    fake = FakeFleet(additive_fields=request.param)
    app.dependency_overrides[get_dispatch_client] = lambda: fake
    return fake


def rid_of(db, cid):
    return row(db, cid)["dispatch_request_id"]


def back_to_verified(client, db, fleet):
    """An assigned complaint whose truck the fleet withdrew; the officer's reconcile moved it back to VERIFIED (the request stays)."""
    cid = assigned(client)
    fleet.admin_cancel_assignment(rid_of(db, cid))
    assert client.post(f"/api/complaints/{cid}/dispatch/reconcile", headers=ADMIN).status_code == 200
    assert status_of(db, cid) == "VERIFIED" and rid_of(db, cid)
    return cid


def reassigned(client, db, fleet, truck=NEW_TRUCK):
    """... and the fleet then assigned another truck from its own dashboard. The complaint side heard nothing."""
    cid = back_to_verified(client, db, fleet)
    fleet.admin_approve(rid_of(db, cid), truck)
    return cid


def seen(db, cid):
    """Everything a citizen or an officer can see about this complaint, so 'nothing changed' is one comparison."""
    stored = row(db, cid)
    return {"status": stored["status"], "truck": stored.get("assigned_truck_id"), "request": stored["dispatch_request_id"],
            "history": len([h for h in db.rows("complaint_history") if h["complaint_id"] == cid]),
            "notifications": len(notifications_for(db, cid)), "reconciled": len(audit(db, "COLLECTION_STATUS_RECONCILED"))}


def moves(db, cid, new_status):
    return len(history(db, cid, new_status))


def reason_of(db, action):
    return [r["details"]["reason"] for r in audit(db, action)]


# ================================================================ 1-3: the bug, fixed, through the real routes
def test_the_original_bug_a_collected_report_after_reassignment_now_resolves_the_complaint(client, db, fleet):
    cid = reassigned(client, db, fleet)
    rid = rid_of(db, cid)
    fleet.start(rid)
    fleet.collect(rid)                                                       # all of it before this side adopted the new truck
    assigned_before, resolved_before = moves(db, cid, "ASSIGNED"), moves(db, cid, "RESOLVED")
    response = callback(client, db, cid, "COLLECTED", notes="Collected, 30 kg")
    assert response.status_code == 200 and response.json() == {"status": "RESOLVED"}
    stored = row(db, cid)
    assert stored["status"] == "RESOLVED" and stored["resolution_notes"] == "Collected, 30 kg"
    assert stored["dispatch_request_id"] == rid and fleet.count("create") == 1       # the SAME request: never a second one
    assert moves(db, cid, "ASSIGNED") == assigned_before + 1 and moves(db, cid, "IN_PROGRESS") == 1
    assert moves(db, cid, "RESOLVED") == resolved_before + 1                         # history for every step of the real chain
    if fleet.additive_fields:
        assert stored["assigned_truck_id"] == NEW_TRUCK and stored["assigned_truck_info"]["truck_id"] == NEW_TRUCK
        assert stored["assigned_truck_info"]["registration"] is None                # never invented
    assert any("resolved" in n["message"] for n in notifications_for(db, cid))


def test_an_in_progress_report_after_reassignment_moves_the_complaint_onto_the_new_truck(client, db, fleet):
    cid = reassigned(client, db, fleet)
    fleet.start(rid_of(db, cid))
    response = callback(client, db, cid, "IN_PROGRESS")
    assert response.status_code == 200 and response.json() == {"status": "IN_PROGRESS"}
    stored = row(db, cid)
    assert stored["status"] == "IN_PROGRESS" and stored["assigned_at"]
    if fleet.additive_fields:
        assert stored["assigned_truck_id"] == NEW_TRUCK
    recon = audit(db, "COLLECTION_STATUS_RECONCILED")
    assert len(recon) == 1 and recon[0]["details"]["reported"] == "IN_PROGRESS" and recon[0]["details"]["request_id"] == rid_of(db, cid)
    notes = [h for h in db.rows("complaint_history") if h["complaint_id"] == cid and h.get("event_type") == "NOTE"]
    assert notes and all(n["is_internal"] for n in notes if "fleet service confirmed" in (n.get("note") or ""))
    # the normal COLLECTED report then finishes it with the ordinary rules
    fleet.collect(rid_of(db, cid))
    assert callback(client, db, cid, "COLLECTED").status_code == 200 and status_of(db, cid) == "RESOLVED"
    assert len(audit(db, "COLLECTION_STATUS_RECONCILED")) == 1                      # only the VERIFIED -> ASSIGNED step is reconciliation


def test_collection_finished_before_an_officer_ever_looked_at_the_complaint(client, db, fleet):
    """The full driver journey happens on the fleet side; only the final report arrives, or IN_PROGRESS arrives late."""
    cid = reassigned(client, db, fleet)
    rid = rid_of(db, cid)
    fleet.start(rid)
    fleet.arrive(rid)
    fleet.collect(rid)
    assert status_of(db, cid) == "VERIFIED"                                          # nobody here knew
    assert callback(client, db, cid, "COLLECTED").status_code == 200 and status_of(db, cid) == "RESOLVED"
    # the earlier IN_PROGRESS report straggles in afterwards: acknowledged, nothing moves
    before = seen(db, cid)
    late = callback(client, db, cid, "IN_PROGRESS")
    assert late.status_code == 200 and late.json()["ignored"] is True
    assert seen(db, cid) == before and "superseded" in reason_of(db, "COLLECTION_STATUS_IGNORED")


def test_an_in_progress_report_for_a_collection_the_fleet_has_already_finished_is_acknowledged_not_applied(client, db, fleet):
    cid = reassigned(client, db, fleet)
    fleet.start(rid_of(db, cid))
    fleet.collect(rid_of(db, cid))
    before = seen(db, cid)
    response = callback(client, db, cid, "IN_PROGRESS")                              # out of order: the COLLECTED report has not arrived yet
    assert response.status_code == 200 and response.json()["ignored"] is True
    assert seen(db, cid) == before and status_of(db, cid) == "VERIFIED"              # still waiting for the report that matters
    assert callback(client, db, cid, "COLLECTED").status_code == 200 and status_of(db, cid) == "RESOLVED"


# ================================================================ 4: it can never be used to resolve something the fleet did not do
def test_a_verified_complaint_is_still_never_resolved_by_hand_or_by_an_unconfirmed_report(client, db, fleet):
    cid = verified(client)
    assert COMPLAINT_TRANSITIONS["VERIFIED"] == {"ASSIGNED", "REJECTED", "DUPLICATE"}                 # no VERIFIED -> RESOLVED, ever
    assert client.patch(f"/api/complaints/{cid}", headers=ADMIN, json={"status": "RESOLVED"}).status_code == 409
    assert client.patch(f"/api/complaints/{cid}", headers=ADMIN, json={"status": "IN_PROGRESS"}).status_code == 409
    assert status_of(db, cid) == "VERIFIED"


def test_a_collected_report_with_no_request_at_all_resolves_nothing(client, db, fleet):
    cid = verified(client)                                                           # never dispatched: no request exists
    response = client.post("/api/integrations/collection-status", headers={"X-Integration-Key": INTEGRATION_KEY},
                           json={"source_id": cid, "request_id": "DR-9999", "status": "COLLECTED"})
    assert response.status_code == 409 and status_of(db, cid) == "VERIFIED"
    assert fleet.count("status") == 0                                                # refused before asking anyone


def test_a_report_the_fleet_does_not_confirm_is_refused_with_the_code_the_sender_already_retries(client, db, fleet):
    cid = back_to_verified(client, db, fleet)                                        # the truck is still withdrawn: the request is OPEN
    before = seen(db, cid)
    for status in ("IN_PROGRESS", "COLLECTED"):
        response = callback(client, db, cid, status)
        assert response.status_code == 409 and response.json()["code"] == "COMPLAINT_NOT_ASSIGNED"
    assert seen(db, cid) == before
    assert reason_of(db, "COLLECTION_STATUS_REFUSED") == ["not_assigned", "not_assigned"]


def test_a_collected_report_is_refused_while_the_fleet_shows_the_truck_only_under_way(client, db, fleet):
    cid = reassigned(client, db, fleet)
    fleet.start(rid_of(db, cid))
    before = seen(db, cid)
    response = callback(client, db, cid, "COLLECTED")                                # the sender is early or lying
    assert response.status_code == 409 and response.json()["code"] == "COLLECTION_NOT_CONFIRMED"
    assert seen(db, cid) == before and reason_of(db, "COLLECTION_STATUS_REFUSED") == ["collection_not_confirmed"]


def test_an_in_progress_report_is_refused_while_the_new_truck_has_not_set_off(client, db, fleet):
    cid = reassigned(client, db, fleet)                                              # ASSIGNED on the fleet side, nobody en route
    before = seen(db, cid)
    response = callback(client, db, cid, "IN_PROGRESS")
    assert response.status_code == 409 and response.json()["code"] == "COLLECTION_NOT_CONFIRMED"
    assert seen(db, cid) == before


# ================================================================ 5-6: unrelated, mismatched, superseded, cancelled
def test_a_callback_naming_another_request_never_reaches_the_fleet_or_the_complaint(client, db, fleet):
    cid = reassigned(client, db, fleet)
    fleet.start(rid_of(db, cid))
    before, reads = seen(db, cid), fleet.count("status")
    response = callback(client, db, cid, "IN_PROGRESS", request_id="DR-0001")
    assert response.status_code == 409 and "request_id does not match" in response.json()["detail"]
    assert seen(db, cid) == before and fleet.count("status") == reads


def test_a_request_the_fleet_attributes_to_another_complaint_is_refused(client, db, fleet):
    cid = reassigned(client, db, fleet)
    fleet.start(rid_of(db, cid))
    fleet.requests[rid_of(db, cid)]["source_id"] = "00000000-0000-0000-0000-000000000099"   # wrong association
    before = seen(db, cid)
    response = callback(client, db, cid, "IN_PROGRESS")
    assert response.status_code == 409 and response.json()["code"] == "REQUEST_MISMATCH"
    assert seen(db, cid) == before and reason_of(db, "COLLECTION_STATUS_REFUSED") == ["request_mismatch"]


def test_the_fleet_answering_for_a_different_request_or_source_is_refused(client, db, fleet, monkeypatch):
    cid = reassigned(client, db, fleet)
    fleet.start(rid_of(db, cid))
    real = fleet.get_status
    for tweak in ({"request_id": "DR-7777"}, {"source": "BIN_ALERT"}, {"source": None}, {"request_id": None}):
        monkeypatch.setattr(fleet, "get_status", lambda request_id, tweak=tweak: {**real(request_id), **tweak})
        before = seen(db, cid)
        response = callback(client, db, cid, "IN_PROGRESS")
        assert response.status_code == 409 and response.json()["code"] == "REQUEST_MISMATCH", tweak
        assert seen(db, cid) == before


def test_a_superseded_assignment_is_refused(client, db, fleet):
    """The new truck was withdrawn again before anything was collected: the request is back to OPEN and awaits a third decision."""
    cid = reassigned(client, db, fleet)
    fleet.start(rid_of(db, cid))
    fleet.admin_cancel_assignment(rid_of(db, cid))
    before = seen(db, cid)
    for status in ("IN_PROGRESS", "COLLECTED"):
        assert callback(client, db, cid, status).status_code == 409
    assert seen(db, cid) == before


@pytest.mark.parametrize("assignment", ["CANCELLED", "DECLINED"])
def test_a_withdrawn_assignment_on_a_live_request_is_refused_even_when_the_request_looks_under_way(client, db, fleet, assignment):
    if not fleet.additive_fields:
        pytest.skip("the assignment status is only visible through Member 2's additive fields")
    cid = reassigned(client, db, fleet)
    fleet.start(rid_of(db, cid))
    fleet.requests[rid_of(db, cid)]["assignment_status"] = assignment
    before = seen(db, cid)
    assert callback(client, db, cid, "IN_PROGRESS").status_code == 409
    assert seen(db, cid) == before and reason_of(db, "COLLECTION_STATUS_REFUSED") == ["assignment_superseded"]


def test_a_collected_request_whose_assignment_did_not_complete_is_not_trusted(client, db, fleet):
    if not fleet.additive_fields:
        pytest.skip("the assignment status is only visible through Member 2's additive fields")
    cid = reassigned(client, db, fleet)
    fleet.start(rid_of(db, cid))
    fleet.collect(rid_of(db, cid))
    fleet.requests[rid_of(db, cid)]["assignment_status"] = "EN_ROUTE"                # contradictory
    before = seen(db, cid)
    assert callback(client, db, cid, "COLLECTED").status_code == 409
    assert seen(db, cid) == before and reason_of(db, "COLLECTION_STATUS_REFUSED") == ["inconsistent_fleet_state"]
    fleet.requests[rid_of(db, cid)]["assignment_status"] = "COMPLETED"               # once consistent, the same report is accepted
    assert callback(client, db, cid, "COLLECTED").status_code == 200 and status_of(db, cid) == "RESOLVED"


@pytest.mark.parametrize("update", ["IN_PROGRESS", "COLLECTED"])
def test_a_cancelled_request_never_resolves_or_advances_a_complaint(client, db, fleet, update):
    cid = reassigned(client, db, fleet)
    fleet.start(rid_of(db, cid))
    fleet.requests[rid_of(db, cid)]["status"] = "CANCELLED"
    before = seen(db, cid)
    response = callback(client, db, cid, update)
    assert response.status_code == 409 and response.json()["code"] == "COMPLAINT_NOT_ASSIGNED"
    assert seen(db, cid) == before and reason_of(db, "COLLECTION_STATUS_REFUSED") == ["request_cancelled"]


def test_an_unfinished_cancellation_marker_blocks_adoption_even_if_the_fleet_says_collected(client, db, fleet):
    cid = reassigned(client, db, fleet)
    fleet.start(rid_of(db, cid))
    fleet.collect(rid_of(db, cid))
    db.table("complaints").update({"dispatch_cancel_status": "PENDING"}).eq("id", cid).execute()
    before, reads = seen(db, cid), fleet.count("status")
    response = callback(client, db, cid, "COLLECTED")
    assert response.status_code == 409 and response.json()["code"] == "CANCELLATION_IN_PROGRESS"
    assert seen(db, cid) == before and fleet.count("status") == reads                    # the cancellation guard runs first
    db.table("complaints").update({"dispatch_cancel_status": None}).eq("id", cid).execute()
    assert callback(client, db, cid, "COLLECTED").status_code == 200 and status_of(db, cid) == "RESOLVED"


def test_a_rejected_complaint_with_a_confirmed_cancel_still_ignores_reports(client, db, fleet):
    cid = assigned(client)
    assert client.post(f"/api/complaints/{cid}/verify", headers=ADMIN,
                       json={"decision": "REJECTED", "note": "Not a real problem"}).status_code == 200
    before = seen(db, cid)
    response = callback(client, db, cid, "COLLECTED")
    assert response.status_code == 200 and response.json() == {"status": "CANCELLED", "ignored": True}
    assert seen(db, cid) == before and status_of(db, cid) == "REJECTED"


def test_the_old_sample_client_never_vouches_for_anything(client, db):
    app.dependency_overrides.pop(get_dispatch_client, None)                          # the real default with no URL = the sample client
    cid = verified(client)
    db.table("complaints").update({"dispatch_request_id": "MOCK-REF"}).eq("id", cid).execute()
    response = client.post("/api/integrations/collection-status", headers={"X-Integration-Key": INTEGRATION_KEY},
                           json={"source_id": cid, "request_id": "MOCK-REF", "status": "COLLECTED"})
    assert response.status_code == 409 and response.json()["code"] == "COMPLAINT_NOT_ASSIGNED" and status_of(db, cid) == "VERIFIED"


# ================================================================ 7: repeated, concurrent and out-of-order callbacks
def test_a_repeated_callback_is_idempotent_and_adds_no_history_audit_or_notification(client, db, fleet):
    cid = reassigned(client, db, fleet)
    fleet.start(rid_of(db, cid))
    fleet.collect(rid_of(db, cid))
    assert callback(client, db, cid, "COLLECTED").status_code == 200
    after_first = seen(db, cid)
    for _ in range(3):
        repeat = callback(client, db, cid, "COLLECTED")
        assert repeat.status_code == 200 and repeat.json() == {"status": "RESOLVED"}
    assert seen(db, cid) == after_first and after_first["reconciled"] == 1
    assert moves(db, cid, "RESOLVED") == 1


def test_a_repeated_in_progress_callback_is_idempotent(client, db, fleet):
    cid = reassigned(client, db, fleet)
    fleet.start(rid_of(db, cid))
    assert callback(client, db, cid, "IN_PROGRESS").status_code == 200
    after_first = seen(db, cid)
    assert callback(client, db, cid, "IN_PROGRESS").status_code == 200 and seen(db, cid) == after_first


def test_two_callbacks_racing_each_other_apply_the_chain_exactly_once(client, db, fleet):
    """The second report is delivered while the first is still reading the fleet's answer, so both decided on a VERIFIED row."""
    cid = reassigned(client, db, fleet)
    fleet.start(rid_of(db, cid))
    fleet.collect(rid_of(db, cid))
    real, state = fleet.get_status, {"nested": False}

    def racing(request_id):
        answer = real(request_id)
        if not state["nested"]:
            state["nested"] = True
            assert callback(client, db, cid, "COLLECTED").status_code == 200        # the rival wins the race completely
        return answer

    fleet.get_status = racing
    assigned_before, resolved_before = moves(db, cid, "ASSIGNED"), moves(db, cid, "RESOLVED")
    response = callback(client, db, cid, "COLLECTED")                                # the loser still holds a stale VERIFIED row
    assert response.status_code == 200 and status_of(db, cid) == "RESOLVED"
    assert moves(db, cid, "ASSIGNED") == assigned_before + 1 and moves(db, cid, "IN_PROGRESS") == 1
    assert moves(db, cid, "RESOLVED") == resolved_before + 1
    assert len(audit(db, "COLLECTION_STATUS_RECONCILED")) == 1                       # one reconciliation, one note, one set of notifications
    messages = [n["message"] for n in notifications_for(db, cid)]
    assert len([m for m in messages if "resolved" in m]) == 1


def test_a_cancellation_that_lands_during_the_lookup_wins(client, db, fleet):
    """An officer rejects the complaint while the fleet is being asked: the late report must not move a rejected complaint."""
    cid = reassigned(client, db, fleet)
    fleet.start(rid_of(db, cid))
    fleet.collect(rid_of(db, cid))
    real = fleet.get_status

    def rejected_meanwhile(request_id):
        answer = real(request_id)
        db.table("complaints").update({"status": "REJECTED", "dispatch_cancel_status": "CONFIRMED"}).eq("id", cid).execute()
        return answer

    fleet.get_status = rejected_meanwhile
    response = callback(client, db, cid, "COLLECTED")
    assert response.status_code == 409 and status_of(db, cid) == "REJECTED"
    assert moves(db, cid, "RESOLVED") == 0


# ================================================================ 8: the fleet cannot be read
@pytest.mark.parametrize("failure", [timeout, read_timeout, unreachable, upstream_failure],
                         ids=["timeout", "read-timeout", "unreachable", "server-error"])
def test_when_the_fleet_cannot_be_read_nothing_is_resolved_and_a_retry_succeeds(client, db, fleet, failure):
    cid = reassigned(client, db, fleet)
    fleet.start(rid_of(db, cid))
    fleet.collect(rid_of(db, cid))
    fleet.fail("status", failure())
    before = seen(db, cid)
    response = callback(client, db, cid, "COLLECTED")
    assert response.status_code == 409 and response.json()["code"] == "FLEET_STATUS_UNAVAILABLE"
    assert seen(db, cid) == before and status_of(db, cid) == "VERIFIED"              # an unreadable answer never resolves a complaint
    assert reason_of(db, "COLLECTION_STATUS_REFUSED") == ["fleet_status_unavailable"]
    retry = callback(client, db, cid, "COLLECTED")                                   # the sender's own retry
    assert retry.status_code == 200 and status_of(db, cid) == "RESOLVED"


def test_a_refused_lookup_is_also_not_trusted(client, db, fleet):
    cid = reassigned(client, db, fleet)
    fleet.start(rid_of(db, cid))
    fleet.fail("status", refusal(404, "REQUEST_NOT_FOUND", "Request not found"))
    response = callback(client, db, cid, "IN_PROGRESS")
    assert response.status_code == 409 and response.json()["code"] == "FLEET_STATUS_UNAVAILABLE" and status_of(db, cid) == "VERIFIED"


# ================================================================ 9: a parked callback is recovered by sending it again
def test_a_callback_parked_by_the_bug_is_recovered_when_it_is_sent_again(client, db, fleet):
    """Member 2's retry/requeue sends the SAME body to the SAME route. Everything the sender needs is in that one request."""
    cid = back_to_verified(client, db, fleet)
    fleet.admin_approve(rid_of(db, cid), NEW_TRUCK)
    fleet.start(rid_of(db, cid))
    fleet.collect(rid_of(db, cid))
    body = {"source_id": cid, "request_id": rid_of(db, cid), "status": "COLLECTED", "notes": "30 kg"}
    headers = {"X-Integration-Key": INTEGRATION_KEY}
    # while the fleet was still unreadable, the sender retried and finally parked it ...
    fleet.fail("status", timeout())
    assert client.post("/api/integrations/collection-status", json=body, headers=headers).status_code == 409
    assert status_of(db, cid) == "VERIFIED"
    # ... staff requeue it later: byte for byte the same request is now accepted
    again = client.post("/api/integrations/collection-status", json=body, headers=headers)
    assert again.status_code == 200 and again.json() == {"status": "RESOLVED"}
    assert row(db, cid)["resolution_notes"] == "30 kg" and rid_of(db, cid) == body["request_id"]
    assert client.post("/api/integrations/collection-status", json=body, headers=headers).json() == {"status": "RESOLVED"}


def test_a_callback_parked_because_the_truck_was_still_withdrawn_recovers_after_the_new_assignment(client, db, fleet):
    cid = back_to_verified(client, db, fleet)
    body = {"source_id": cid, "request_id": rid_of(db, cid), "status": "IN_PROGRESS", "notes": ""}
    headers = {"X-Integration-Key": INTEGRATION_KEY}
    assert client.post("/api/integrations/collection-status", json=body, headers=headers).status_code == 409
    fleet.admin_approve(rid_of(db, cid), NEW_TRUCK)
    fleet.start(rid_of(db, cid))
    assert client.post("/api/integrations/collection-status", json=body, headers=headers).status_code == 200
    assert status_of(db, cid) == "IN_PROGRESS"


# ================================================================ 10: the ordinary lifecycle is untouched
def test_the_normal_lifecycle_never_asks_the_fleet_anything_extra_for_a_matching_truck(client, db, fleet):
    cid = assigned(client)
    fleet.start(rid_of(db, cid))
    assert callback(client, db, cid, "IN_PROGRESS").status_code == 200 and status_of(db, cid) == "IN_PROGRESS"
    fleet.collect(rid_of(db, cid))
    assert callback(client, db, cid, "COLLECTED", notes="done").status_code == 200
    stored = row(db, cid)
    assert stored["status"] == "RESOLVED" and stored["resolution_notes"] == "done" and stored["assigned_truck_id"] == OLD_TRUCK
    assert not audit(db, "COLLECTION_STATUS_RECONCILED") and not audit(db, "DISPATCH_TRUCK_RECONCILED")
    assert len(audit(db, "COLLECTION_STATUS_RECEIVED")) == 2
    assert callback(client, db, cid, "IN_PROGRESS").json()["ignored"] is True        # the old out-of-order rule still holds


def test_a_driver_may_report_collected_without_reporting_in_progress_first(client, db, fleet):
    cid = assigned(client)
    fleet.start(rid_of(db, cid))
    fleet.collect(rid_of(db, cid))
    assert callback(client, db, cid, "COLLECTED").status_code == 200 and status_of(db, cid) == "RESOLVED"
    assert moves(db, cid, "IN_PROGRESS") == 1


def test_an_assigned_complaint_shows_the_truck_the_fleet_swapped_in_when_the_first_report_arrives(client, db, fleet):
    if not fleet.additive_fields:
        pytest.skip("the swap is only visible through Member 2's additive truck_id")
    cid = assigned(client)
    rid = rid_of(db, cid)
    fleet.admin_cancel_assignment(rid)
    fleet.admin_approve(rid, NEW_TRUCK)                                              # swapped; this side has not reconciled
    fleet.start(rid)
    assert callback(client, db, cid, "IN_PROGRESS").status_code == 200
    stored = row(db, cid)
    assert stored["status"] == "IN_PROGRESS" and stored["assigned_truck_id"] == NEW_TRUCK
    assert stored["assigned_truck_info"]["truck_id"] == NEW_TRUCK
    swapped = audit(db, "DISPATCH_TRUCK_RECONCILED")
    assert len(swapped) == 1 and swapped[0]["details"]["previous_truck_id"] == OLD_TRUCK and swapped[0]["details"]["fleet_truck_id"] == NEW_TRUCK
    assert callback(client, db, cid, "IN_PROGRESS").status_code == 200 and len(audit(db, "DISPATCH_TRUCK_RECONCILED")) == 1


def test_a_truck_refresh_that_cannot_read_the_fleet_never_blocks_the_report(client, db, fleet):
    cid = assigned(client)
    fleet.start(rid_of(db, cid))
    fleet.fail("status", timeout())
    assert callback(client, db, cid, "IN_PROGRESS").status_code == 200 and status_of(db, cid) == "IN_PROGRESS"
    assert row(db, cid)["assigned_truck_id"] == OLD_TRUCK


def test_the_truck_refresh_does_not_trust_an_answer_about_another_complaint(client, db, fleet):
    if not fleet.additive_fields:
        pytest.skip("needs the additive truck_id")
    cid = assigned(client)
    fleet.start(rid_of(db, cid))
    fleet.requests[rid_of(db, cid)].update(truck=NEW_TRUCK, source_id="00000000-0000-0000-0000-000000000099")
    assert callback(client, db, cid, "IN_PROGRESS").status_code == 200
    assert row(db, cid)["assigned_truck_id"] == OLD_TRUCK and not audit(db, "DISPATCH_TRUCK_RECONCILED")


# ================================================================ a client that cannot read the status never vouches for a report
@pytest.mark.parametrize("kind", ["no-get-status", "unexpected-error"])
def test_a_dispatch_client_that_cannot_read_the_status_is_a_retryable_refusal_not_a_500(client, db, fleet, kind):
    cid = reassigned(client, db, fleet)
    fleet.start(rid_of(db, cid))
    if kind == "no-get-status":
        class Silent:                                                    # e.g. a recording stand-in with only the write calls
            is_mock = False
        app.dependency_overrides[get_dispatch_client] = lambda: Silent()
    else:
        def boom(request_id):
            raise RuntimeError("socket exploded with a secret in its text")
        fleet.get_status = boom
    before = seen(db, cid)
    response = callback(client, db, cid, "IN_PROGRESS")
    assert response.status_code == 409 and response.json()["code"] == "FLEET_STATUS_UNAVAILABLE"
    assert "secret" not in response.text and seen(db, cid) == before
