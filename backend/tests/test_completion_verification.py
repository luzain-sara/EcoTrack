"""A collection report never resolves a complaint unless the fleet service's own record confirms the collection (P0, 2026-12-25).

THE DEFECT. For an ASSIGNED / IN_PROGRESS complaint the receiver asked the fleet, but only objected when the fleet said COLLECTED with leftovers.
When the fleet said anything else (truck not set off, under way, assignment withdrawn, reassigned, waiting for a recommendation, cancelled) the
COLLECTED callback was applied and the complaint was RESOLVED. The same happened, unasked, for a real request id while no fleet service was
configured.

These are Member 3's own regressions for Member 2's reported scenarios; they are NOT Member 2's seven original tests, which were not available.
FakeFleet is a mock of her service; her real routes are exercised in test_integration_member2_real_routes.py when her code is present.
"""
import pytest

from app.main import app
from app.services.dispatch import MockDispatchClient, get_dispatch_client
from tests.dispatch_fakes import FakeFleet, read_timeout, refusal, timeout, unreachable
from tests.dispatch_fakes import upstream_failure as server_error
from tests.test_collection_reconcile import NEW_TRUCK, reassigned, rid_of
from tests.test_dispatch_flow import ADMIN, assigned, audit, callback, history, notifications_for, row, status_of

STATES = ["ASSIGNED", "IN_PROGRESS"]


@pytest.fixture
def fleet():
    fake = FakeFleet()
    app.dependency_overrides[get_dispatch_client] = lambda: fake
    return fake


def complaint_in(client, db, fleet, state):
    """An approved complaint, ASSIGNED or IN_PROGRESS, whose fleet request is still only booked."""
    cid = assigned(client)
    if state == "IN_PROGRESS":
        assert callback(client, db, cid, "IN_PROGRESS").status_code == 200
    return cid


def snapshot(db, cid):
    """Everything a resolution would leave behind."""
    stored = row(db, cid)
    return {"status": stored["status"], "resolved_at": stored.get("resolved_at"), "notes": stored.get("resolution_notes"),
            "history": [(h["old_status"], h["new_status"]) for h in db.rows("complaint_history")
                        if h["complaint_id"] == cid and h.get("new_status")],
            "notifications": [n["title"] for n in notifications_for(db, cid)]}


def refused(client, db, cid, code):
    before = snapshot(db, cid)
    response = callback(client, db, cid, "COLLECTED", notes="The waste has been collected.")
    assert response.status_code == 409, response.text
    assert response.json()["code"] == code, response.text
    after = snapshot(db, cid)
    assert after == before                                     # same status, no resolution history, no notification, no notes
    assert audit(db, "COLLECTION_STATUS_REFUSED"), "a refusal is audited"
    return response


def resolved_once(db, cid):
    assert status_of(db, cid) == "RESOLVED"
    assert len(history(db, cid, "RESOLVED")) == 1 and len(history(db, cid, "IN_PROGRESS")) == 1
    assert [n["title"] for n in notifications_for(db, cid)].count("Complaint resolved") == 1


# ---------------------------------------------------------------- authoritative non-completion never resolves
def booked(fleet, rid):
    pass


def en_route(fleet, rid):
    fleet.start(rid)


def arrived(fleet, rid):
    fleet.start(rid)
    fleet.arrive(rid)


def withdrawn(fleet, rid):
    fleet.admin_cancel_assignment(rid)


def pending_recommendation(fleet, rid):
    fleet.admin_cancel_assignment(rid, then="PENDING_APPROVAL")


def no_truck(fleet, rid):
    fleet.admin_cancel_assignment(rid, then="NO_TRUCK_AVAILABLE")


def reassigned_not_finished(fleet, rid):
    fleet.admin_cancel_assignment(rid)
    fleet.admin_approve(rid, NEW_TRUCK)


def reassigned_under_way(fleet, rid):
    reassigned_not_finished(fleet, rid)
    fleet.start(rid)


def cancelled(fleet, rid):
    fleet.cancel(rid, "cancelled on the fleet dashboard")


@pytest.mark.parametrize("state", STATES)
@pytest.mark.parametrize("situation", [booked, en_route, arrived, withdrawn, pending_recommendation, no_truck, reassigned_not_finished,
                                       reassigned_under_way, cancelled])
def test_a_completion_report_never_resolves_while_the_fleet_does_not_show_it_complete(client, db, fleet, state, situation):
    cid = complaint_in(client, db, fleet, state)
    situation(fleet, rid_of(db, cid))
    refused(client, db, cid, "COLLECTION_NOT_CONFIRMED")


@pytest.mark.parametrize("state", STATES)
@pytest.mark.parametrize("counts, code", [({"open": 1, "cancelled": 0}, "COLLECTION_PARTIAL"),
                                          ({"open": 0, "cancelled": 1}, "COLLECTION_INCOMPLETE"),
                                          ({"open": 2, "cancelled": 1}, "COLLECTION_PARTIAL")])
def test_leftover_work_open_or_cancelled_never_resolves_and_reaches_the_officer(client, db, fleet, state, counts, code):
    cid = complaint_in(client, db, fleet, state)
    rid = rid_of(db, cid)
    fleet.collect(rid)
    fleet.follow_ups[rid] = counts
    for _ in range(3):                                          # the sender's retries
        response = callback(client, db, cid, "COLLECTED")
        assert response.status_code == 409 and response.json()["code"] == code
    assert status_of(db, cid) == "IN_PROGRESS" and not row(db, cid).get("resolved_at") and history(db, cid, "RESOLVED") == []
    assert len(history(db, cid, "IN_PROGRESS")) == 1
    notes = [h for h in db.rows("complaint_history") if h["complaint_id"] == cid and h["is_internal"] and "part of this waste" in (h.get("note") or "")]
    assert len(notes) == 1
    assert "Complaint resolved" not in [n["title"] for n in notifications_for(db, cid)]


# ---------------------------------------------------------------- the record itself: missing, inconsistent, someone else's
class Tampered(FakeFleet):
    """The fleet's answer with some fields replaced or removed."""
    change: dict = {}
    drop: tuple = ()

    def _status(self, request_id):
        out = {**super()._status(request_id), **self.change}
        for key in self.drop:
            out.pop(key, None)
        return out


@pytest.fixture
def tampered():
    fake = Tampered()
    app.dependency_overrides[get_dispatch_client] = lambda: fake
    return fake


@pytest.mark.parametrize("state", STATES)
@pytest.mark.parametrize("drop, change, code", [
    (("open_follow_ups", "cancelled_follow_ups"), {}, "FLEET_STATUS_UNAVAILABLE"),
    (("open_follow_ups",), {}, "FLEET_STATUS_UNAVAILABLE"),
    (("cancelled_follow_ups",), {}, "FLEET_STATUS_UNAVAILABLE"),
    ((), {"open_follow_ups": "0"}, "FLEET_STATUS_UNAVAILABLE"),
    ((), {"cancelled_follow_ups": None}, "FLEET_STATUS_UNAVAILABLE"),
    (("assignment_status",), {}, "FLEET_STATUS_UNAVAILABLE"),
    ((), {"assignment_status": None}, "FLEET_STATUS_UNAVAILABLE"),
    (("truck_id",), {}, "FLEET_STATUS_UNAVAILABLE"),
    ((), {"truck_id": "not a truck code!"}, "FLEET_STATUS_UNAVAILABLE"),
    ((), {"assignment_status": "ARRIVED"}, "COLLECTION_NOT_CONFIRMED"),
    ((), {"assignment_status": "CANCELLED"}, "COLLECTION_NOT_CONFIRMED"),
    ((), {"cancelled_at": "2026-12-25T10:00:00Z"}, "COLLECTION_NOT_CONFIRMED"),
    (("status",), {}, "COLLECTION_NOT_CONFIRMED"),
    ((), {"status": "DONE"}, "COLLECTION_NOT_CONFIRMED"),
    (("request_id",), {}, "REQUEST_MISMATCH"),
    ((), {"request_id": "DR-1"}, "REQUEST_MISMATCH"),
    ((), {"source": "SMART_BIN"}, "REQUEST_MISMATCH"),
    (("source",), {}, "REQUEST_MISMATCH"),
    ((), {"source_id": "00000000-0000-0000-0000-000000000000"}, "REQUEST_MISMATCH"),
    (("source_id",), {}, "REQUEST_MISMATCH"),
])
def test_a_missing_inconsistent_or_foreign_record_never_resolves(client, db, tampered, state, drop, change, code):
    cid = complaint_in(client, db, tampered, state)
    tampered.collect(rid_of(db, cid))
    tampered.drop, tampered.change = drop, change
    refused(client, db, cid, code)
    tampered.drop, tampered.change = (), {}                     # the service answers properly again: the retry succeeds
    assert callback(client, db, cid, "COLLECTED").status_code == 200
    resolved_once(db, cid)


@pytest.mark.parametrize("field, value", [("request_id", "DR-999999"), ("source_id", "00000000-0000-0000-0000-000000000000")])
def test_a_report_naming_another_request_or_complaint_is_rejected(client, db, fleet, field, value):
    cid = assigned(client)
    fleet.collect(rid_of(db, cid))
    before = snapshot(db, cid)
    assert callback(client, db, cid, "COLLECTED", **{field: value}).status_code in {404, 409}
    assert snapshot(db, cid) == before


# ---------------------------------------------------------------- verification unavailable, then recovery
@pytest.mark.parametrize("state", STATES)
@pytest.mark.parametrize("failure", [timeout, read_timeout, unreachable, server_error,
                                     lambda: refusal(404, "REQUEST_NOT_FOUND"), lambda: RuntimeError("odd client")],
                         ids=["timeout", "read-timeout", "unreachable", "server-error", "not-found", "unexpected"])
def test_an_unavailable_status_endpoint_never_resolves_and_a_later_retry_does(client, db, fleet, state, failure):
    cid = complaint_in(client, db, fleet, state)
    fleet.collect(rid_of(db, cid))
    fleet.fail("status", failure())
    refused(client, db, cid, "FLEET_STATUS_UNAVAILABLE")
    assert callback(client, db, cid, "COLLECTED").status_code == 200
    resolved_once(db, cid)


@pytest.mark.parametrize("state", STATES)
def test_a_real_request_is_not_resolved_while_no_fleet_service_is_configured(client, db, fleet, state):
    cid = complaint_in(client, db, fleet, state)
    fleet.collect(rid_of(db, cid))
    app.dependency_overrides[get_dispatch_client] = MockDispatchClient          # the URL was removed afterwards
    refused(client, db, cid, "FLEET_STATUS_UNAVAILABLE")


def test_a_sample_request_is_never_confirmed_by_a_real_fleet_service(client, db, fleet):
    cid = assigned(client)
    row(db, cid)["dispatch_request_id"] = "MOCK-" + row(db, cid)["tracking_id"]
    refused(client, db, cid, "COLLECTION_NOT_CONFIRMED")


# ---------------------------------------------------------------- legitimate completion, repeats and races
@pytest.mark.parametrize("state", STATES)
def test_a_confirmed_completion_resolves_once_and_repeats_are_harmless(client, db, fleet, state):
    cid = complaint_in(client, db, fleet, state)
    fleet.start(rid_of(db, cid))
    fleet.collect(rid_of(db, cid))
    first = callback(client, db, cid, "COLLECTED", notes="The waste has been collected.")
    assert first.status_code == 200 and first.json() == {"status": "RESOLVED"}
    assert row(db, cid)["resolution_notes"] == "The waste has been collected." and row(db, cid)["resolved_at"]
    after = snapshot(db, cid)
    for report in ("COLLECTED", "COLLECTED", "IN_PROGRESS"):
        assert callback(client, db, cid, report).status_code == 200
    assert snapshot(db, cid) == after
    resolved_once(db, cid)


def test_the_truck_stored_is_the_one_the_fleet_says_completed_the_job(client, db, fleet):
    cid = assigned(client)
    reassigned_not_finished(fleet, rid_of(db, cid))
    refused(client, db, cid, "COLLECTION_NOT_CONFIRMED")        # the old truck's report, while the new one has not finished
    fleet.collect(rid_of(db, cid))
    assert callback(client, db, cid, "COLLECTED").status_code == 200
    assert status_of(db, cid) == "RESOLVED" and row(db, cid)["assigned_truck_id"] == NEW_TRUCK


@pytest.mark.parametrize("state", ["VERIFIED", *STATES])
def test_concurrent_completion_reports_resolve_exactly_once(client, db, fleet, state):
    if state == "VERIFIED":
        cid = reassigned(client, db, fleet)
    else:
        cid = complaint_in(client, db, fleet, state)
    fleet.collect(rid_of(db, cid))
    resolved_before = len(history(db, cid, "IN_PROGRESS"))
    real, inner = fleet.get_status, []

    def second_report_arrives_during_the_read(request_id):
        answer = real(request_id)
        if not inner:
            inner.append(None)
            inner[0] = callback(client, db, cid, "COLLECTED")
        return answer

    fleet.get_status = second_report_arrives_during_the_read
    outer = callback(client, db, cid, "COLLECTED")
    assert (inner[0].status_code, outer.status_code) == (200, 200), (inner[0].text, outer.text)
    assert status_of(db, cid) == "RESOLVED" and len(history(db, cid, "RESOLVED")) == 1
    assert len(history(db, cid, "IN_PROGRESS")) == max(resolved_before, 1)
    assert [n["title"] for n in notifications_for(db, cid)].count("Complaint resolved") == 1


def relinked(db, cid):
    row(db, cid)["dispatch_request_id"] = "DR-777777"


def rejected(db, cid):
    row(db, cid)["status"] = "REJECTED"


def cancelling(db, cid):
    row(db, cid)["dispatch_cancel_status"] = "PENDING"


@pytest.mark.parametrize("state", STATES)
@pytest.mark.parametrize("change", [relinked, rejected, cancelling])
def test_a_complaint_changed_while_the_fleet_was_being_asked_is_not_resolved(client, db, fleet, state, change):
    cid = complaint_in(client, db, fleet, state)
    row(db, cid).setdefault("dispatch_cancel_status", None)
    fleet.collect(rid_of(db, cid))
    real = fleet.get_status

    def the_complaint_changes_during_the_read(request_id):
        answer = real(request_id)
        change(db, cid)
        return answer

    fleet.get_status = the_complaint_changes_during_the_read
    response = callback(client, db, cid, "COLLECTED")
    assert response.status_code == 409, response.text
    assert status_of(db, cid) != "RESOLVED" and history(db, cid, "RESOLVED") == [] and not row(db, cid).get("resolved_at")
    assert "Complaint resolved" not in [n["title"] for n in notifications_for(db, cid)]


def test_an_officer_can_still_close_a_complaint_with_cancelled_leftovers(client, db, fleet):
    cid = assigned(client)
    fleet.collect(rid_of(db, cid))
    fleet.follow_ups[rid_of(db, cid)] = {"open": 0, "cancelled": 1}
    assert callback(client, db, cid, "COLLECTED").status_code == 409
    done = client.patch(f"/api/complaints/{cid}", headers=ADMIN,
                        json={"status": "RESOLVED", "resolution_notes": "Cleared by the ward team"})
    assert done.status_code == 200 and status_of(db, cid) == "RESOLVED"
