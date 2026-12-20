"""Phase 6B: Member 3's REAL code (routes, HttpDispatchClient, reconcile) against Member 2's REAL routes, for the flow
"the fleet withdrew or swapped the truck on an ASSIGNED complaint". Member 3's own tests of the same flow use fakes
(test_dispatch_cancel_reassign.py) or a scripted status row (test_integration_member2_real_routes.py). What is added here:
  * the whole round trip after the withdrawal, through our real create/approve routes (same request, new version, one more
    reservation call, history kept), and after a SWAP (the answer for an ASSIGNED request has no version and names the
    fleet's truck, which Member 3 must be able to adopt);
  * drift guards: Member 3's enums, truck-code pattern and eligibility sentences against OUR constraints and codes
    (a mismatch would silently switch their precheck / withdrawal detection off);
  * the parked-callback flow: why a callback parks while their complaint is VERIFIED, and the staff requeue (migration 007) that
    recovers it once their receiver is fixed (they implement that side; until then a requeue just parks again).
Their fixtures are imported read-only; only the scripted SQL answers differ per test."""
import itertools
import re

import pytest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import get_args

from app.fleet.constants import RequestStatus
from app.fleet.routers.dispatch import RECOMMENDABLE
from app.fleet.schemas import TruckCode
from app.fleet.services import eligibility
from app.fleet.services.callbacks import backoff_seconds, deliver_pending
from app.services import dispatch as member3
from tests.test_integration_member2_real_routes import (ADMIN, approved_ok, client, complaint_row, real, seeded,  # noqa: F401
                                                        sdb, with_assignment)

MIGRATIONS = Path(__file__).resolve().parents[2] / "supabase" / "migrations"
SQL_002 = (MIGRATIONS / "002_member2_fleet_dispatch.sql").read_text(encoding="utf-8")
SQL_003 = (MIGRATIONS / "003_member2_fleet_operations.sql").read_text(encoding="utf-8")
SQL_006 = (MIGRATIONS / "006_member2_cancel_guard.sql").read_text(encoding="utf-8")
SQL_007 = (MIGRATIONS / "007_member2_quote_guard_and_callback_recovery.sql").read_text(encoding="utf-8")


def history(sdb, cid):
    return [(h["old_status"], h["new_status"]) for h in sdb.rows("complaint_history") if h["complaint_id"] == cid and h["event_type"] == "STATUS_CHANGE"]


def assigned(client, sdb):
    """A complaint ASSIGNED to TR-002 through their real recommend + approve routes; returns (cid, our request dict, our row)."""
    cid, req, row, state = seeded(client, sdb)
    assert client.post(f"/api/complaints/{cid}/dispatch", headers=ADMIN).status_code == 200
    approved_ok(sdb)
    assert client.post(f"/api/complaints/{cid}/dispatch/approve", headers=ADMIN).status_code == 200
    row["status"] = req["status"] = "ASSIGNED"
    with_assignment(sdb, row, "TR-002", "ASSIGNED")
    return cid, req, row


def withdraw(sdb, req, row):
    """What fleet_cancel_assignment does to the request our GET reads (003: release -> 'OPEN')."""
    sdb.rows("fleet_assignments")[-1]["status"] = "CANCELLED"
    row["status"] = req["status"] = "OPEN"


def reconcile(client, cid):
    response = client.post(f"/api/complaints/{cid}/dispatch/reconcile", headers=ADMIN)
    assert response.status_code == 200, response.text
    return response.json()


# ====================================================================== ASSIGNED -> VERIFIED, then a new approval
def test_withdrawal_round_trip_same_request_new_version_history_kept(client, sdb, real):
    cid, req, row = assigned(client, sdb)
    first_version = complaint_row(sdb, cid)["dispatch_meta"]["recommendation_version"]
    withdraw(sdb, req, row)
    detail = reconcile(client, cid)
    assert detail["status"] == "VERIFIED" and detail["dispatch"]["reconciliation"]["reassigned"] is True
    stored = complaint_row(sdb, cid)
    assert stored["dispatch_request_id"] == "DR-5001"                                                   # request identity kept
    assert stored["assigned_truck_id"] is None and stored["assigned_truck_info"] is None and stored["assigned_at"] is None
    assert stored["dispatch_meta"]["outcome"] == "REASSIGNED" and stored["dispatch_meta"]["recommendation_version"] is None
    assert stored["dispatch_meta"]["previous_truck_id"] == "TR-002"
    assert ("ASSIGNED", "VERIFIED") in history(sdb, cid)                                                # history kept, not rewritten
    assert "TR-002" not in str([h for h in sdb.rows("complaint_history") if h["complaint_id"] == cid and not h["is_internal"]]), \
        "the citizen-visible history must not name trucks"

    # the officer asks again: OUR real route answers for the SAME request and Member 3 stores a NEWER version
    creates = len([c for c in sdb.calls if c[0] == "fleet_create_request"])
    shown = client.post(f"/api/complaints/{cid}/dispatch", headers=ADMIN)
    assert shown.status_code == 200, shown.text
    assert sdb.last("fleet_create_request")["p_source_id"] == cid and len([c for c in sdb.calls if c[0] == "fleet_create_request"]) == creates + 1
    again = complaint_row(sdb, cid)
    assert again["dispatch_request_id"] == "DR-5001" and again["status"] == "VERIFIED"
    assert again["dispatch_meta"]["recommendation_version"] == first_version + 1 and again["assigned_truck_id"]

    # ... and approves it: the truck and the NEW version are what we get to reserve (an older version would be STALE)
    approved_ok(sdb, again["assigned_truck_id"])
    assert client.post(f"/api/complaints/{cid}/dispatch/approve", headers=ADMIN).status_code == 200
    sent = sdb.last("fleet_approve_quoted")
    assert (sent["p_truck_code"], sent["p_expected_version"], sent["p_actor_kind"]) == (again["assigned_truck_id"], first_version + 1, "INTEGRATION")
    assert complaint_row(sdb, cid)["status"] == "ASSIGNED"
    assert history(sdb, cid).count(("VERIFIED", "ASSIGNED")) == 2                                      # once per approval, nothing lost


def test_a_second_check_after_the_withdrawal_changes_nothing_and_never_reserves(client, sdb, real):
    cid, req, row = assigned(client, sdb)
    withdraw(sdb, req, row)
    reconcile(client, cid)
    snapshot = repr(complaint_row(sdb, cid)), len(sdb.rows("complaint_history"))
    approvals = len([c for c in sdb.calls if c[0] == "fleet_approve_quoted"])
    detail = reconcile(client, cid)
    assert detail["status"] == "VERIFIED" and detail["dispatch"]["reconciliation"]["reassigned"] is False
    assert (repr(complaint_row(sdb, cid)), len(sdb.rows("complaint_history"))) == snapshot
    assert len([c for c in sdb.calls if c[0] == "fleet_approve_quoted"]) == approvals                  # a read never approves


# ====================================================================== the swap: the fleet already chose another truck
def test_after_a_swap_the_answer_for_an_assigned_request_is_adopted_with_no_version(client, sdb, real):
    cid, req, row = assigned(client, sdb)
    sdb.rows("fleet_assignments")[-1]["status"] = "CANCELLED"                                           # officer withdrew TR-002 ...
    with_assignment(sdb, row, "TR-003", "ASSIGNED")                                                     # ... and approved TR-003 on the dashboard
    assert reconcile(client, cid)["status"] == "VERIFIED"
    assert complaint_row(sdb, cid)["dispatch_meta"]["outcome"] == "REASSIGNED"

    # their real create route answers an ASSIGNED request with the assigned truck and NO recommendation (never recomputed, BR-07)
    sdb.script("fleet_create_request", {"ok": True, "is_new": False, "request": {**req, "status": "ASSIGNED"}})
    shown = client.post(f"/api/complaints/{cid}/dispatch", headers=ADMIN)
    assert shown.status_code == 200, shown.text
    adopted = complaint_row(sdb, cid)
    assert adopted["assigned_truck_id"] == "TR-003" and adopted["status"] == "VERIFIED"                # shows the truck the fleet assigned
    assert adopted["dispatch_meta"]["recommendation_version"] is None                                   # nothing to compare: the version is absent

    sdb.script("fleet_approve_quoted", {"ok": True, "idempotent_replay": True, "request": {"status": "ASSIGNED"},
                                        "truck": {"truck_id": "TR-003"}, "assignment": {"id": sdb.rows("fleet_assignments")[-1]["id"], "reserved_kg": 180}})
    assert client.post(f"/api/complaints/{cid}/dispatch/approve", headers=ADMIN).status_code == 200
    sent = sdb.last("fleet_approve_quoted")
    assert (sent["p_truck_code"], sent["p_expected_version"]) == ("TR-003", None)                       # explicit truck, no version: a replay in SQL
    assert complaint_row(sdb, cid)["status"] == "ASSIGNED" and complaint_row(sdb, cid)["assigned_truck_id"] == "TR-003"
    # (the one-reservation guarantee is the SQL's, tested in fleet_withdraw.test.mjs; scripted rows here prove only what Member 3 sends)


# ====================================================================== drift guards: their reading vs OUR constraints / codes
def sql_list(text, anchor):
    block = text[text.index(anchor):]
    return set(re.findall(r"'([A-Z_]+)'", block[:block.index(")")]))


def test_their_request_status_set_is_exactly_ours():
    assert set(get_args(RequestStatus)) == member3.REQUEST_STATUSES == sql_list(SQL_002, "status                text not null default 'OPEN' check (status in (")


def test_their_assignment_status_set_is_exactly_ours():
    assert member3.ASSIGNMENT_STATUSES == sql_list(SQL_002, "status                    text not null default 'ASSIGNED' check (status in (")


def test_what_they_call_awaiting_underway_and_withdrawn_matches_what_our_sql_does():
    assert member3.AWAITING_REQUEST_STATUSES == set(RECOMMENDABLE)                                        # the statuses a truck can be approved from
    assert "fleet_release_assignment(a.id, 'CANCELLED', p_reason, p_actor, p_actor_kind, 'OPEN')" in SQL_003    # a withdrawn truck puts the request back to OPEN
    body = SQL_006[SQL_006.index("create function public.fleet_cancel_request_guarded"):]
    body = "\n".join(line.split("--")[0] for line in body.splitlines())                                   # code only, no comments
    guard_states = set(re.findall(r"'(EN_ROUTE|ARRIVED)'", body))
    assert member3.UNDERWAY_ASSIGNMENT_STATUSES == guard_states == {"EN_ROUTE", "ARRIVED"}               # the states our guard refuses = the states their precheck refuses


def test_every_truck_code_we_accept_is_a_truck_code_they_read():
    """Migration 007 closed the mismatch: a code must start with a letter or digit, which is what their regexp needs."""
    pattern = re.search(r"check \(truck_code ~ '([^']+)'\)", SQL_007).group(1)                                          # the database's own rule (007's CHECK)
    ours = re.compile(pattern)
    assert pattern == r"^[A-Z0-9][A-Z0-9-]{1,19}$" and TruckCode.__metadata__[0].metadata[0].pattern == pattern        # schema and SQL agree
    for code in ["TR-001", "TR-003", "DM-TR-01", "ZMA-3F2A1B", "A1", "AB", "9-9", "A" * 20, "TR--1", "TR-"]:
        assert ours.match(code) and member3._TRUCK_CODE.match(code), code
    for code in ["-AB", "--", "-1-2"]:                                                                                  # legal before 007, unreadable for them: now refused here
        assert not ours.match(code) and not member3._TRUCK_CODE.match(code), code
    # exhaustive over every 2-3 character string of the alphabet we allow: nothing we accept is unreadable for them
    alphabet = "AZ09-"
    for n in (2, 3):
        for chars in itertools.product(alphabet, repeat=n):
            code = "".join(chars)
            if ours.match(code):
                assert member3._TRUCK_CODE.match(code), code


def test_every_eligibility_code_we_emit_has_their_sentence():
    emitted = set(re.findall(r'Reason\("([A-Z_]+)"', Path(eligibility.__file__).read_text(encoding="utf-8")))
    in_sql = set(re.findall(r"'code', '([A-Z_]+)'", SQL_003))
    assert emitted and emitted == set(member3.ELIGIBILITY_PHRASES)                                       # engine reasons: exactly their eight sentences
    assert in_sql <= set(member3.ELIGIBILITY_PHRASES)                                                    # approve-time reasons are a subset


# ====================================================================== parked callbacks: why they park, and the staff recovery (007)
NOW = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)


class Settings:
    callback_max_attempts = 8


@pytest.mark.parametrize("pending", ["IN_PROGRESS", "COLLECTED"])
def test_a_callback_refused_while_the_complaint_is_verified_parks_and_staff_can_requeue_it_after_the_receiver_is_fixed(client, sdb, pending):
    """STAND-IN receiver: it refuses every report with 409 (the behaviour of Member 3's receiver BEFORE 7346ce3, and still what the
    real one answers while our fleet status is unreadable or unconfirmed). We classify 409 as RETRY, so the callback burns all its
    attempts and is PARKED (callback_attempts = 1000 in SQL): neither the scheduler nor POST /api/dispatch/callbacks/retry selects it
    again. Recovery (Opus review I2, migration 007): staff POST /api/dispatch/callbacks/{id}/requeue once the refusal is cured; the
    normal pass then delivers it exactly once. The REAL receiver (which now reconciles a VERIFIED complaint from our GET) is
    exercised in test_fleet_phase6b_receiver_e2e.py."""
    row = {"id": "r1", "public_id": "DR-5001", "source_id": "c-1", "source_type": "CITIZEN_COMPLAINT", "callback_pending": pending,
           "callback_attempts": 0, "updated_at": NOW.isoformat()}
    sdb.rows("fleet_collection_requests").append(row)
    clock = {"now": NOW}

    def ack(p):                                               # fleet_ack_callback: compare-and-clear / count (updated_at moves on every write)
        if row["callback_pending"] == p["p_sent"]:
            if p["p_delivered"]:
                row["callback_pending"] = None
            else:
                row["callback_attempts"] += 1
            row["updated_at"] = clock["now"].isoformat()
        return {"ok": True, "updated": True}

    def giveup(p):                                            # fleet_callback_giveup: attempts = 1000, callback_pending stays set
        if row["callback_pending"] == p["p_sent"]:
            row["callback_attempts"] = 1000
        return {"ok": True, "updated": True}

    def requeue(p):                                           # stand-in for fleet_callback_requeue (007; the SQL is proven on Postgres)
        assert p["p_expected"] == row["callback_pending"] and row["callback_attempts"] >= p["p_max_attempts"]
        previous, row["callback_attempts"] = row["callback_attempts"], 0
        return {"ok": True, "requeued": True, "status": row["callback_pending"], "previous_attempts": previous}

    sdb.script("fleet_ack_callback", ack)
    sdb.script("fleet_callback_giveup", giveup)
    sdb.script("fleet_callback_requeue", requeue)
    sent = []

    def refused(payload):
        sent.append(payload["status"])
        return 409                                            # COMPLAINT_NOT_ASSIGNED

    ticks = 0
    while row["callback_attempts"] < 1000 and ticks < 100:    # the scheduler: a pass every 60 s
        deliver_pending(sdb, refused, Settings(), now=clock["now"])
        clock["now"] += timedelta(seconds=60)
        ticks += 1
    assert row["callback_attempts"] == 1000 and row["callback_pending"] == pending                       # parked, still visible
    assert len(sent) == Settings.callback_max_attempts
    horizon = (clock["now"] - NOW).total_seconds()
    expected = sum(backoff_seconds(n) for n in range(1, Settings.callback_max_attempts))                 # waits between the 8 tries
    assert expected <= horizon <= expected + 8 * 60 and 12 * 60 <= horizon <= 20 * 60                    # about 15 minutes, never days

    # the receiver is fixed: nothing sends the parked report on its own, not the scheduler and not the explicit retry route
    accepted = []
    for ignore_backoff in (False, True):
        result = deliver_pending(sdb, lambda payload: accepted.append(payload) or 200, Settings(), now=clock["now"] + timedelta(days=1),
                                 ignore_backoff=ignore_backoff)
        assert result["attempted"] == 0
    assert accepted == [] and row["callback_pending"] == pending

    # staff requeue it (admin only), and the next normal pass delivers it exactly once
    response = client.post("/api/dispatch/callbacks/DR-5001/requeue", headers=ADMIN, json={"status": pending, "reason": "Receiver fix deployed"})
    assert response.status_code == 200 and response.json()["previous_attempts"] == 1000, response.text
    assert row["callback_attempts"] == 0 and row["callback_pending"] == pending
    result = deliver_pending(sdb, lambda payload: accepted.append(payload["status"]) or 200, Settings(), now=clock["now"] + timedelta(days=1))
    assert result["delivered"] == 1 and accepted == [pending] and row["callback_pending"] is None
    assert deliver_pending(sdb, lambda payload: accepted.append("again") or 200, Settings(), now=clock["now"] + timedelta(days=2))["attempted"] == 0
    assert accepted == [pending]
