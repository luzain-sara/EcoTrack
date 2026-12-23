"""Partial-collection reconciliation of a complaint (finalized Member 2 contract, checkpoint 58db937).

THE DEFECTS (from Member 2's CONTINUATION_REPORT_2026-12-23.md section H, reproduced here against the receiver as it was at 81fb855):
  1. A VERIFIED complaint whose fleet request is COLLECTED with leftover work (the driver left waste behind) stayed VERIFIED: the IN_PROGRESS
     report was "acknowledged and ignored", and the COLLECTED report is withheld by the fleet while leftovers exist. Nobody could resolve it
     (VERIFIED -> RESOLVED is illegal) and nothing told an officer.
  2. When the leftover was CANCELLED the complaint stayed that way indefinitely: the fleet never sends COLLECTED for it.
  3. The receiver was count-blind: a COLLECTED report (a retry, or a staff requeue) resolved the complaint while leftover work was still open.

THE RULE under test (services/collection_reconcile.py): the fleet's own answer carries `open_follow_ups` and `cancelled_follow_ups`; a COLLECTED
report resolves the complaint only when both are 0. Otherwise the complaint is moved forward to IN_PROGRESS with the ordinary transitions (never
RESOLVED), the report is answered 409 COLLECTION_PARTIAL / COLLECTION_INCOMPLETE (so the fleet's sender retries, bounded), and the officer gets
an audit row and ONE internal note. A count that is missing or malformed is never read as 0. No complaint transition is added.

Driven through the real API against tests/dispatch_fakes.FakeFleet, which models the finalized answer (a MOCK of Member 2's service; the real
fleet routes are exercised separately, see test_integration_member2_real_routes.py).
"""
import pytest

from app.constants import COMPLAINT_TRANSITIONS
from app.main import app
from app.services import collection_reconcile
from app.services.dispatch import get_dispatch_client, interpret_follow_ups
from tests.conftest import INTEGRATION_KEY, auth
from tests.dispatch_fakes import FakeFleet, unreachable
from tests.test_collection_reconcile import back_to_verified, reassigned, rid_of, seen
from tests.test_dispatch_flow import ADMIN, assigned, audit, callback, history, notifications_for, row, status_of

NEW_TRUCK = "TR-003"


@pytest.fixture(params=[True, False], ids=["additive-fields", "pushed-shape"])
def fleet(request):
    fake = FakeFleet(additive_fields=request.param)
    app.dependency_overrides[get_dispatch_client] = lambda: fake
    return fake


def partial_notes(db, cid):
    return [h for h in db.rows("complaint_history") if h["complaint_id"] == cid and h.get("event_type") == "NOTE" and h["is_internal"]
            and "part of this waste" in (h.get("note") or "")]


def citizen_titles(db, cid):
    return [n["title"] for n in notifications_for(db, cid)]


def partial_on_the_fleet(fleet, rid, *, leftovers=1):
    """The driver went en route, collected part of the waste and left `leftovers` leftover request(s) behind."""
    fleet.start(rid)
    fleet.collect(rid)
    fleet.leave_leftover(rid, leftovers)


# ================================================================ unit: the finalized counts are read strictly
@pytest.mark.parametrize("body, expected", [
    ({"open_follow_ups": 0, "cancelled_follow_ups": 0}, (0, 0, True)),
    ({"open_follow_ups": 3, "cancelled_follow_ups": 1}, (3, 1, True)),
    ({}, (None, None, False)),
    ({"open_follow_ups": 1}, (1, None, False)),
    ({"cancelled_follow_ups": 1}, (None, 1, False)),
    ({"open_follow_ups": "1", "cancelled_follow_ups": 0}, (None, 0, False)),
    ({"open_follow_ups": True, "cancelled_follow_ups": 0}, (None, 0, False)),
    ({"open_follow_ups": 1.0, "cancelled_follow_ups": 0}, (None, 0, False)),
    ({"open_follow_ups": -1, "cancelled_follow_ups": 0}, (None, 0, False)),
    ({"open_follow_ups": None, "cancelled_follow_ups": None}, (None, None, False)),
    ({"open_follow_ups": 10 ** 9, "cancelled_follow_ups": 0}, (None, 0, False)),
    (None, (None, None, False)),
    ([], (None, None, False)),
    ("1", (None, None, False)),
])
def test_follow_up_counts_are_only_ever_valid_whole_numbers_and_a_missing_one_is_never_zero(body, expected):
    left = interpret_follow_ups(body)
    assert (left["open"], left["cancelled"], left["known"]) == expected


# ================================================================ defect 1: a VERIFIED complaint with a partial collection is not stuck
def test_defect_1_an_in_progress_report_for_a_partially_collected_request_moves_a_verified_complaint_forward(client, db, fleet):
    cid = reassigned(client, db, fleet)
    rid = rid_of(db, cid)
    partial_on_the_fleet(fleet, rid)
    response = callback(client, db, cid, "IN_PROGRESS")
    assert response.status_code == 200 and response.json() == {"status": "IN_PROGRESS"}      # it used to be {"status": "IN_PROGRESS", "ignored": True}
    stored = row(db, cid)
    assert stored["status"] == "IN_PROGRESS" and stored["dispatch_request_id"] == rid
    if fleet.additive_fields:
        assert stored["assigned_truck_id"] == NEW_TRUCK                                       # the truck that really came
    assert fleet.count("create") == 1                                                          # the same request: never a second one
    assert len(audit(db, "COLLECTION_STATUS_PARTIAL")) == 1 and len(partial_notes(db, cid)) == 1
    assert audit(db, "COLLECTION_STATUS_IGNORED") == []


def test_a_collected_report_while_leftover_work_is_open_never_resolves_the_complaint(client, db, fleet):
    cid = reassigned(client, db, fleet)
    rid = rid_of(db, cid)
    partial_on_the_fleet(fleet, rid, leftovers=2)
    response = callback(client, db, cid, "COLLECTED", notes="done")
    assert response.status_code == 409 and response.json()["code"] == collection_reconcile.PARTIAL == "COLLECTION_PARTIAL"
    assert "2 follow-up requests" in response.json()["detail"]
    stored = row(db, cid)
    assert stored["status"] == "IN_PROGRESS" and not stored.get("resolved_at") and not stored.get("resolution_notes")
    assert history(db, cid, "RESOLVED") == [] and "Complaint resolved" not in citizen_titles(db, cid)
    assert COMPLAINT_TRANSITIONS["VERIFIED"] == {"ASSIGNED", "REJECTED", "DUPLICATE"}         # nothing new was allowed


def test_the_whole_partial_story_ends_in_exactly_one_resolution_with_no_duplicate_history_or_notification(client, db, fleet):
    cid = reassigned(client, db, fleet)
    rid = rid_of(db, cid)
    partial_on_the_fleet(fleet, rid, leftovers=2)
    for report in ("IN_PROGRESS", "COLLECTED", "IN_PROGRESS", "COLLECTED", "COLLECTED"):         # repeated and out-of-order reports
        callback(client, db, cid, report)
    assert status_of(db, cid) == "IN_PROGRESS"
    assert len(history(db, cid, "ASSIGNED")) == 2 and len(history(db, cid, "IN_PROGRESS")) == 1      # (ASSIGNED once before the withdrawal, once now)
    assert len(partial_notes(db, cid)) == 1, "the sender's retries must not pile up identical notes"
    before = citizen_titles(db, cid)
    fleet.collect_leftover(rid)
    assert callback(client, db, cid, "COLLECTED").status_code == 409                           # one leftover is still open
    fleet.collect_leftover(rid)
    done = callback(client, db, cid, "COLLECTED", notes="all collected")
    assert done.status_code == 200 and done.json() == {"status": "RESOLVED"}
    assert row(db, cid)["status"] == "RESOLVED" and row(db, cid)["resolution_notes"] == "all collected"
    assert len(history(db, cid, "RESOLVED")) == 1 and len(history(db, cid, "IN_PROGRESS")) == 1
    assert citizen_titles(db, cid) == before + ["Complaint resolved"]                           # one more notification, no repeats
    assert row(db, cid)["dispatch_request_id"] == rid and fleet.count("create") == 1
    again = callback(client, db, cid, "COLLECTED")                                             # a repeat of the final report is harmless
    assert again.status_code == 200 and len(history(db, cid, "RESOLVED")) == 1


def test_a_driver_assistance_leftover_is_only_ever_seen_as_a_count_never_read_or_exposed(client, db, fleet):
    """The complaints key cannot read a DRIVER_ASSISTANCE child (404). The receiver must work from the parent's counts alone."""
    cid = reassigned(client, db, fleet)
    rid = rid_of(db, cid)
    partial_on_the_fleet(fleet, rid)
    with pytest.raises(Exception) as hidden:
        fleet.child_status("DR-9999")
    assert getattr(hidden.value, "code", "") == "REQUEST_NOT_FOUND"
    callback(client, db, cid, "IN_PROGRESS")
    callback(client, db, cid, "COLLECTED")
    asked = {args["request_id"] for op, args in fleet.calls if op == "status"}
    assert asked == {rid}                                                                       # only the complaint's own request was ever read
    citizen = client.get(f"/api/complaints/{cid}", headers=auth("asha")).text
    assert "follow-up" not in citizen and "leftover" not in citizen.lower()                     # nothing about it reaches a citizen


def test_a_truck_reassignment_before_the_partial_collection_keeps_the_complaint_and_dispatch_identity(client, db, fleet):
    cid = reassigned(client, db, fleet)
    rid, citizen = rid_of(db, cid), row(db, cid)["citizen_id"]
    partial_on_the_fleet(fleet, rid)
    callback(client, db, cid, "COLLECTED")
    stored = row(db, cid)
    assert (stored["id"], stored["dispatch_request_id"], stored["citizen_id"]) == (cid, rid, citizen)
    assert stored["status"] == "IN_PROGRESS"


# ================================================================ defect 2: a cancelled leftover must not leave the complaint stuck
def test_defect_2_a_cancelled_leftover_is_visible_to_the_officer_who_can_then_resolve_by_the_ordinary_transition(client, db, fleet):
    cid = reassigned(client, db, fleet)
    rid = rid_of(db, cid)
    partial_on_the_fleet(fleet, rid)
    fleet.cancel_leftover(rid)                                                                  # an official cancelled the leftover request
    assert callback(client, db, cid, "IN_PROGRESS").json() == {"status": "IN_PROGRESS"}        # used to be: acknowledged, ignored, stuck VERIFIED
    blocked = callback(client, db, cid, "COLLECTED")
    assert blocked.status_code == 409 and blocked.json()["code"] == collection_reconcile.INCOMPLETE == "COLLECTION_INCOMPLETE"
    assert "will not collect all of it" in blocked.json()["detail"]
    assert status_of(db, cid) == "IN_PROGRESS"                                                  # never resolved by itself
    notes = partial_notes(db, cid)
    assert len(notes) == 1 and "cancelled" in notes[0]["note"] and "officer must decide" in notes[0]["note"]
    audits = audit(db, "COLLECTION_STATUS_PARTIAL")
    assert audits and audits[-1]["details"]["cancelled_follow_ups"] == 1 and audits[-1]["details"]["open_follow_ups"] == 0
    # the officer's ordinary, already-existing transition IN_PROGRESS -> RESOLVED is the way out: nothing was added
    done = client.patch(f"/api/complaints/{cid}", headers=ADMIN, json={"status": "RESOLVED", "resolution_notes": "Part collected; rest cancelled"})
    assert done.status_code == 200 and done.json()["status"] == "RESOLVED"
    assert COMPLAINT_TRANSITIONS["IN_PROGRESS"] == {"RESOLVED"} and COMPLAINT_TRANSITIONS["VERIFIED"] == {"ASSIGNED", "REJECTED", "DUPLICATE"}
    assert callback(client, db, cid, "COLLECTED").status_code == 200                           # a late retry afterwards is acknowledged, not 409
    assert len(history(db, cid, "RESOLVED")) == 1


def test_open_and_cancelled_leftovers_together_are_still_partial_and_name_both_counts(client, db, fleet):
    cid = reassigned(client, db, fleet)
    rid = rid_of(db, cid)
    partial_on_the_fleet(fleet, rid, leftovers=2)
    fleet.cancel_leftover(rid)
    blocked = callback(client, db, cid, "COLLECTED")
    assert blocked.status_code == 409 and blocked.json()["code"] == "COLLECTION_PARTIAL"       # work is still owed: partial first
    audits = audit(db, "COLLECTION_STATUS_PARTIAL")[-1]["details"]
    assert (audits["open_follow_ups"], audits["cancelled_follow_ups"]) == (1, 1)
    fleet.collect_leftover(rid)                                                                 # the open one is done: only the cancelled one remains
    again = callback(client, db, cid, "COLLECTED")
    assert again.status_code == 409 and again.json()["code"] == "COLLECTION_INCOMPLETE" and status_of(db, cid) == "IN_PROGRESS"


# ================================================================ defect 3: count-blind resolution on the ordinary path
def collected_partial_after_normal_flow(client, db, fleet, *, report_in_progress=True):
    cid = assigned(client)
    rid = row(db, cid)["dispatch_request_id"]
    fleet.start(rid)
    if report_in_progress:
        assert callback(client, db, cid, "IN_PROGRESS").status_code == 200
    fleet.collect(rid)
    fleet.leave_leftover(rid)
    return cid, rid


def test_defect_3_a_collected_report_does_not_resolve_an_in_progress_complaint_while_leftover_is_open(client, db, fleet):
    cid, rid = collected_partial_after_normal_flow(client, db, fleet)
    response = callback(client, db, cid, "COLLECTED")
    assert response.status_code == 409 and response.json()["code"] == "COLLECTION_PARTIAL"
    assert status_of(db, cid) == "IN_PROGRESS" and history(db, cid, "RESOLVED") == []
    fleet.collect_leftover(rid)
    done = callback(client, db, cid, "COLLECTED")                                               # the retry the sender makes
    assert done.status_code == 200 and done.json() == {"status": "RESOLVED"} and len(history(db, cid, "RESOLVED")) == 1


def test_a_collected_report_without_a_prior_in_progress_still_advances_an_assigned_complaint_before_refusing(client, db, fleet):
    cid, rid = collected_partial_after_normal_flow(client, db, fleet, report_in_progress=False)
    assert status_of(db, cid) == "ASSIGNED"
    response = callback(client, db, cid, "COLLECTED")
    assert response.status_code == 409 and response.json()["code"] == "COLLECTION_PARTIAL"
    assert status_of(db, cid) == "IN_PROGRESS" and len(history(db, cid, "IN_PROGRESS")) == 1    # the collection did start
    callback(client, db, cid, "COLLECTED")
    assert len(history(db, cid, "IN_PROGRESS")) == 1                                            # a retry never repeats the step or its notification
    assert len([t for t in citizen_titles(db, cid) if t == "Complaint in progress"]) == 1


def test_a_cancelled_leftover_on_the_ordinary_path_is_incomplete_not_resolved(client, db, fleet):
    cid, rid = collected_partial_after_normal_flow(client, db, fleet)
    fleet.cancel_leftover(rid)
    blocked = callback(client, db, cid, "COLLECTED")
    assert blocked.status_code == 409 and blocked.json()["code"] == "COLLECTION_INCOMPLETE"
    assert status_of(db, cid) == "IN_PROGRESS" and len(partial_notes(db, cid)) == 1


def test_an_assistance_request_asked_while_the_request_is_still_served_does_not_disturb_the_normal_flow(client, db, fleet):
    """EXTRA_WASTE asked mid-collection: the request is still IN_PROGRESS with open_follow_ups = 1. Nothing here may react to the count."""
    cid = assigned(client)
    rid = row(db, cid)["dispatch_request_id"]
    fleet.start(rid)
    fleet.ask_assistance(rid)
    assert callback(client, db, cid, "IN_PROGRESS").json() == {"status": "IN_PROGRESS"}
    assert audit(db, "COLLECTION_STATUS_PARTIAL") == [] and partial_notes(db, cid) == []
    fleet.collect(rid)                                                                          # collected: its own assistance child is the leftover
    assert callback(client, db, cid, "COLLECTED").status_code == 409
    fleet.collect_leftover(rid)
    assert callback(client, db, cid, "COLLECTED").status_code == 200 and status_of(db, cid) == "RESOLVED"


def test_complete_collection_with_no_leftover_resolves_exactly_as_before(client, db, fleet):
    cid = assigned(client)
    rid = row(db, cid)["dispatch_request_id"]
    fleet.start(rid)
    fleet.collect(rid)
    done = callback(client, db, cid, "COLLECTED", notes="all of it")
    assert done.status_code == 200 and done.json() == {"status": "RESOLVED"}
    assert audit(db, "COLLECTION_STATUS_PARTIAL") == [] and partial_notes(db, cid) == []


# ================================================================ unknown, malformed or unreadable answers fail safely
BAD_COUNTS = [
    pytest.param({}, id="both-missing"),
    pytest.param({"open_follow_ups": 0}, id="cancelled-missing"),
    pytest.param({"cancelled_follow_ups": 0}, id="open-missing"),
    pytest.param({"open_follow_ups": "0", "cancelled_follow_ups": 0}, id="string"),
    pytest.param({"open_follow_ups": None, "cancelled_follow_ups": 0}, id="null"),
    pytest.param({"open_follow_ups": -1, "cancelled_follow_ups": 0}, id="negative"),
    pytest.param({"open_follow_ups": 0, "cancelled_follow_ups": True}, id="boolean"),
    pytest.param({"open_follow_ups": 0.5, "cancelled_follow_ups": 0}, id="fraction"),
]


@pytest.mark.parametrize("counts", BAD_COUNTS)
def test_a_missing_or_malformed_count_never_resolves_a_verified_complaint(client, db, fleet, counts):
    cid = reassigned(client, db, fleet)
    rid = rid_of(db, cid)
    fleet.start(rid)
    fleet.collect(rid)
    fleet.raw_counts[rid] = counts
    before = seen(db, cid)
    for report in ("COLLECTED", "IN_PROGRESS"):
        response = callback(client, db, cid, report)
        assert response.status_code == 409 and response.json()["code"] == "FLEET_STATUS_UNAVAILABLE", report
    assert seen(db, cid) == before and status_of(db, cid) == "VERIFIED"
    fleet.raw_counts.pop(rid)                                                                   # the fleet answers properly again: it works
    assert callback(client, db, cid, "COLLECTED").status_code == 200 and status_of(db, cid) == "RESOLVED"


@pytest.mark.parametrize("counts", BAD_COUNTS)
def test_a_missing_or_malformed_count_never_resolves_an_in_progress_complaint(client, db, fleet, counts):
    cid = assigned(client)
    rid = row(db, cid)["dispatch_request_id"]
    fleet.start(rid)
    callback(client, db, cid, "IN_PROGRESS")
    fleet.collect(rid)
    fleet.raw_counts[rid] = counts
    response = callback(client, db, cid, "COLLECTED")
    assert response.status_code == 409 and response.json()["code"] == "FLEET_STATUS_UNAVAILABLE"
    assert status_of(db, cid) == "IN_PROGRESS" and history(db, cid, "RESOLVED") == []


def test_an_older_fleet_answer_without_counts_is_refused_not_trusted(client, db):
    older = FakeFleet(follow_up_counts=False)
    app.dependency_overrides[get_dispatch_client] = lambda: older
    cid = assigned(client)
    rid = row(db, cid)["dispatch_request_id"]
    older.start(rid)
    callback(client, db, cid, "IN_PROGRESS")
    older.collect(rid)
    assert callback(client, db, cid, "COLLECTED").status_code == 409 and status_of(db, cid) == "IN_PROGRESS"


def test_an_unreadable_fleet_never_resolves_an_in_progress_complaint_and_the_retry_works(client, db, fleet):
    cid = assigned(client)
    rid = row(db, cid)["dispatch_request_id"]
    fleet.start(rid)
    callback(client, db, cid, "IN_PROGRESS")
    fleet.collect(rid)
    fleet.fail("status", unreachable(), applied=False)       # (1) the best-effort truck refresh swallows its failure ...
    fleet.fail("status", unreachable(), applied=False)       # (2) ... the read that decides does not
    response = callback(client, db, cid, "COLLECTED")
    assert response.status_code == 409 and response.json()["code"] == "FLEET_STATUS_UNAVAILABLE" and status_of(db, cid) == "IN_PROGRESS"
    assert callback(client, db, cid, "COLLECTED").status_code == 200 and status_of(db, cid) == "RESOLVED"


def test_an_answer_about_another_request_or_complaint_is_never_applied_on_the_ordinary_path(client, db, fleet):
    cid = assigned(client)
    other = assigned(client)
    rid = row(db, cid)["dispatch_request_id"]
    fleet.start(rid)
    callback(client, db, cid, "IN_PROGRESS")
    fleet.collect(rid)
    fleet.requests[rid]["source_id"] = other                                                    # the fleet's record belongs to another complaint
    response = callback(client, db, cid, "COLLECTED")
    assert response.status_code == 409 and response.json()["code"] == "REQUEST_MISMATCH" and status_of(db, cid) == "IN_PROGRESS"


# ================================================================ the existing safeguards still win
def test_a_cancellation_in_progress_still_blocks_every_report_even_a_partial_one(client, db, fleet):
    cid = reassigned(client, db, fleet)
    rid = rid_of(db, cid)
    partial_on_the_fleet(fleet, rid)
    row(db, cid)["dispatch_cancel_status"] = "PENDING"
    before = seen(db, cid)
    for report in ("IN_PROGRESS", "COLLECTED"):
        response = callback(client, db, cid, report)
        assert response.status_code == 409 and response.json()["code"] == "CANCELLATION_IN_PROGRESS"
    assert seen(db, cid) == before and audit(db, "COLLECTION_STATUS_PARTIAL") == []


def test_a_rejected_complaint_ignores_a_partial_collection_report(client, db, fleet):
    cid = assigned(client)
    rid = row(db, cid)["dispatch_request_id"]
    fleet.start(rid)
    fleet.collect(rid)
    fleet.leave_leftover(rid)
    stored = row(db, cid)
    stored["status"], stored["dispatch_cancel_status"] = "REJECTED", "CONFIRMED"
    response = callback(client, db, cid, "COLLECTED")
    assert response.status_code == 200 and response.json() == {"status": "CANCELLED", "ignored": True}
    assert status_of(db, cid) == "REJECTED" and audit(db, "COLLECTION_STATUS_PARTIAL") == []


def test_a_wrong_request_id_is_still_a_409_before_anything_is_read(client, db, fleet):
    cid = assigned(client)
    response = client.post("/api/integrations/collection-status", headers={"X-Integration-Key": INTEGRATION_KEY},
                           json={"source_id": cid, "request_id": "DR-9", "status": "COLLECTED", "notes": ""})
    assert response.status_code == 409 and fleet.count("status") == 0


# ================================================================ what "Check fleet status" tells the officer
def reconcile_message(client, cid):
    response = client.post(f"/api/complaints/{cid}/dispatch/reconcile", headers=ADMIN)
    assert response.status_code == 200
    return response.json()["dispatch"]["reconciliation"]


def test_check_fleet_status_explains_an_open_leftover_and_a_cancelled_one_and_never_a_missing_count(client, db, fleet):
    cid, rid = collected_partial_after_normal_flow(client, db, fleet)
    report = reconcile_message(client, cid)
    assert "collected part of the waste and 1 follow-up request for the rest is still open" in report["message"] and report["consistent"] is True
    fleet.cancel_leftover(rid)
    report = reconcile_message(client, cid)
    assert "was cancelled" in report["message"] and "will not resolve by itself" in report["message"] and report["consistent"] is False
    fleet.raw_counts[rid] = {}
    report = reconcile_message(client, cid)
    assert "did not say whether any leftover work remains" in report["message"] and report["consistent"] is False
    fleet.raw_counts.pop(rid)
    fleet.follow_ups[rid] = {"open": 0, "cancelled": 0}
    assert "resend the collection report" in reconcile_message(client, cid)["message"]
    assert status_of(db, cid) == "IN_PROGRESS"                                                  # reporting never changes a complaint here
