"""Phase 6A: Member 3's REAL reject flow (their routes + their HttpDispatchClient + our real key route) against the two new
answers of the source-key cancel: 409 REQUEST_IN_PROGRESS (guard, migration 006) and 503 MIGRATION_REQUIRED (006 missing).
Uses their fixtures read-only (imported); only the stubbed SQL function result differs per test."""
from app.config import get_settings  # noqa: F401
from tests.fleet_helpers import pg_error
from tests.test_integration_member2_real_routes import (ADMIN, REJECT_REASON, approved_ok, cancelled_ok, client,  # noqa: F401
                                                        complaint_row, real, refuse, sdb, seeded)

REJECT = {"decision": "REJECTED", "note": "Duplicate pile, already removed"}


def assigned_complaint(client, sdb):
    cid, req, row, state = seeded(client, sdb)
    assert client.post(f"/api/complaints/{cid}/dispatch", headers=ADMIN).status_code == 200
    approved_ok(sdb)
    assert client.post(f"/api/complaints/{cid}/dispatch/approve", headers=ADMIN).status_code == 200
    assert complaint_row(sdb, cid)["status"] == "ASSIGNED"
    return cid


def reject(client, cid):
    return client.post(f"/api/complaints/{cid}/verify", headers=ADMIN, json=REJECT)


def test_request_in_progress_keeps_the_complaint_assigned_and_a_later_reject_succeeds(client, sdb, real):
    cid = assigned_complaint(client, sdb)
    refuse(sdb, "fleet_cancel_request_guarded", "REQUEST_IN_PROGRESS", "Collection has already started for this request; a fleet officer must cancel it",
           {"status": "IN_PROGRESS", "assignment_status": "EN_ROUTE"})
    response = reject(client, cid)
    body = response.json()
    assert response.status_code == 409 and body["code"] == "REQUEST_IN_PROGRESS"
    assert (body["kind"], body["retryable"], body["outcome_uncertain"]) == ("BUSINESS", False, False)     # the officer is told, nothing is retried
    assert "fleet officer" in body["detail"]                                                           # what the officer reads
    assert complaint_row(sdb, cid)["status"] == "ASSIGNED"                              # nothing rejected, truck keeps its job
    assert complaint_row(sdb, cid)["dispatch_cancel_status"] is None                    # a business refusal is not "pending"
    # the fleet officer cancelled the assignment on the dashboard (or the job ended): the same reject now goes through
    cancelled_ok(sdb)
    again = reject(client, cid)
    assert again.status_code == 200 and again.json()["status"] == "REJECTED"
    assert complaint_row(sdb, cid)["dispatch_cancel_status"] == "CONFIRMED"


def test_migration_missing_is_an_uncertain_upstream_failure_and_a_retry_after_apply_succeeds(client, sdb, real):
    cid = assigned_complaint(client, sdb)
    sdb.script("fleet_cancel_request_guarded", pg_error("PGRST202", "Could not find the function public.fleet_cancel_request_guarded"))
    response = reject(client, cid)
    row = complaint_row(sdb, cid)
    body = response.json()
    assert response.status_code == 502 and body["code"] == "DISPATCH_UPSTREAM_ERROR"
    assert (body["kind"], body["retryable"], body["outcome_uncertain"]) == ("UPSTREAM", True, True)    # "may or may not have gone through; repeating is safe"
    assert "fleet_cancel_request_guarded" not in response.text and "MIGRATION" not in response.text and "secret" not in response.text
    assert row["status"] == "ASSIGNED"                                                  # fail closed: never rejected while the cancel is unconfirmed
    assert row["dispatch_cancel_status"] == "PENDING"                                   # remembered, so the retry re-sends the cancel
    cancelled_ok(sdb)                                                                   # 006 applied
    again = reject(client, cid)
    assert again.status_code == 200 and again.json()["status"] == "REJECTED"
    assert complaint_row(sdb, cid)["dispatch_cancel_status"] == "CONFIRMED"             # nothing stays stuck PENDING
