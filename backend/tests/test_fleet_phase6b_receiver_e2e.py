"""Phase 6B final integration (Member 3 `23b33d4`): Member 3's REAL receiver (POST /api/integrations/collection-status with
their `collection_reconcile`) + their REAL HttpDispatchClient reading OUR REAL GET /api/dispatch/requests/{id}, with OUR REAL
outbox sender (`deliver_pending`) and OUR REAL staff requeue route, all in one process.
Their own tests (test_collection_reconcile.py) run the receiver against `FakeFleet`, a mock of our contract. These prove that the
contract they assumed is what our real routes answer, and that the requeue (migration 007) really recovers a parked report.

STILL SCRIPTED (and where it is proven instead): the Postgres functions. `fleet_ack_callback`, `fleet_callback_giveup` and
`fleet_callback_requeue` below are faithful Python stand-ins; the SQL itself is proven on a real Postgres engine in
supabase/tests/fleet_recovery.test.mjs and fleet_withdraw.test.mjs (incl. "the collection after a withdrawal and a new approval").
NOT covered anywhere yet: two real services over HTTP on the shared project, and true multi-connection concurrency (hosted check)."""
import itertools

import pytest

from app.fleet.services.callbacks import deliver_pending
from app.services.dispatch import get_dispatch_client
from app.main import app
from tests.conftest import INTEGRATION_KEY, auth
from tests.dispatch_fakes import timeout
from tests.fleet_helpers import ScriptedDatabase  # noqa: F401
from tests.test_fleet_operations_api import M1_KEY, M3_KEY, key
from tests.test_fleet_phase6b_member3_flow import assigned, complaint_row, history, reconcile, withdraw
from tests.test_integration_member2_real_routes import ADMIN, client, real, sdb, with_assignment  # noqa: F401

RECEIVER = "/api/integrations/collection-status"
CFG = type("Cfg", (), {"callback_max_attempts": 8})()
FLEET_WRITES = {"fleet_approve_quoted", "fleet_approve_assignment", "fleet_transition_assignment", "fleet_cancel_request",
                "fleet_cancel_request_guarded", "fleet_cancel_assignment", "fleet_complete_assignment", "fleet_create_request",
                "fleet_save_recommendation", "fleet_adjust_load", "fleet_update_truck"}
_clock = itertools.count(1)


class Outbox:
    """Stand-ins for the three outbox functions of 003 / 004 / 007 acting on one fleet request row."""

    def __init__(self, sdb, row):
        self.row, self.sent, self.responses = row, [], []
        sdb.script("fleet_ack_callback", self.ack)
        sdb.script("fleet_callback_giveup", self.giveup)
        sdb.script("fleet_callback_requeue", self.requeue)

    def ack(self, p):
        if self.row["callback_pending"] == p["p_sent"]:
            if p["p_delivered"]:
                self.row["callback_pending"] = None
            else:
                self.row["callback_attempts"] += 1
        return {"ok": True, "updated": True}

    def giveup(self, p):
        if self.row["callback_pending"] == p["p_sent"]:
            self.row["callback_attempts"] = 1000
        return {"ok": True, "updated": True}

    def requeue(self, p):                                        # 007: compare-and-set, parked only, consistent with the request
        r = self.row
        fail = lambda code, **extra: {"ok": False, "code": code, "message": code, "extra": extra}   # noqa: E731
        if r["callback_pending"] is None:
            return fail("CALLBACK_NOT_PENDING")
        if r["callback_pending"] != p["p_expected"]:
            return fail("CALLBACK_CHANGED", status=r["callback_pending"])
        if r["callback_attempts"] < p["p_max_attempts"]:
            return fail("CALLBACK_NOT_PARKED", attempts=r["callback_attempts"], max_attempts=p["p_max_attempts"])
        if not ((r["callback_pending"] == "COLLECTED" and r["status"] == "COLLECTED")
                or (r["callback_pending"] == "IN_PROGRESS" and r["status"] in ("IN_PROGRESS", "COLLECTED"))):
            return fail("CALLBACK_NOT_REQUEUEABLE", status=r["status"], callback=r["callback_pending"])
        previous, r["callback_attempts"] = r["callback_attempts"], 0
        return {"ok": True, "requeued": True, "status": r["callback_pending"], "previous_attempts": previous}

    def sender(self, client, headers=None):
        def send(payload):
            self.sent.append(payload["status"])
            response = client.post(RECEIVER, json=payload, headers=headers or {"X-Integration-Key": INTEGRATION_KEY})
            self.responses.append((response.status_code, response.json() if response.content else None))
            return response.status_code
        return send

    def pass_(self, sdb, send):
        return deliver_pending(sdb, send, CFG, ignore_backoff=True)


def queue(row, status):
    row.update(callback_pending=status, callback_attempts=0)


def fleet_assign(sdb, row, truck, status):
    with_assignment(sdb, row, truck, status)
    sdb.rows("fleet_assignments")[-1]["assigned_at"] = f"2026-12-20T10:00:{next(_clock):02d}+00:00"      # strictly later than every earlier one
    row["status"] = {"ASSIGNED": "ASSIGNED", "EN_ROUTE": "IN_PROGRESS", "ARRIVED": "IN_PROGRESS", "COMPLETED": "COLLECTED"}[status]


def set_assignment(sdb, status):
    sdb.rows("fleet_assignments")[-1]["status"] = status


def reassigned(client, sdb):
    """ASSIGNED on TR-002 through the real routes -> the fleet withdrew it -> Member 3's real reconcile put the complaint back to
    VERIFIED -> the fleet approved TR-003 from its own dashboard. Nobody adopted it on the complaint page."""
    cid, req, row = assigned(client, sdb)
    withdraw(sdb, req, row)
    assert reconcile(client, cid)["status"] == "VERIFIED"
    fleet_assign(sdb, row, "TR-003", "ASSIGNED")
    return cid, req, row


def status_of(sdb, cid):
    return complaint_row(sdb, cid)["status"]


def fleet_calls(sdb, since=0):
    return {n for n, _ in sdb.calls[since:] if n in FLEET_WRITES}


# ====================================================================== 1. the legitimate lifecycle after a reassignment
def test_the_real_receiver_adopts_the_new_truck_in_progress_then_resolves_in_order(client, sdb, real):
    cid, req, row = reassigned(client, sdb)
    outbox = Outbox(sdb, row)
    send = outbox.sender(client)
    mark = len(sdb.calls)

    set_assignment(sdb, "EN_ROUTE"); row["status"] = "IN_PROGRESS"; queue(row, "IN_PROGRESS")
    first = outbox.pass_(sdb, send)
    assert (first["delivered"], first["retry"], first["parked"]) == (1, 0, 0)
    stored = complaint_row(sdb, cid)
    assert stored["status"] == "IN_PROGRESS" and stored["assigned_truck_id"] == "TR-003"             # the truck that is really coming
    assert stored["dispatch_request_id"] == "DR-5001" and row["callback_pending"] is None            # same request, delivered and cleared

    set_assignment(sdb, "COMPLETED"); row["status"] = "COLLECTED"; queue(row, "COLLECTED")
    second = outbox.pass_(sdb, send)
    assert second["delivered"] == 1 and status_of(sdb, cid) == "RESOLVED"
    assert outbox.sent == ["IN_PROGRESS", "COLLECTED"], "ordering: the fleet's states arrive in the order they happened"
    assert [r[0] for r in outbox.responses] == [200, 200]
    seq = history(sdb, cid)
    assert seq.count(("VERIFIED", "ASSIGNED")) == 2 and ("ASSIGNED", "IN_PROGRESS") in seq and ("IN_PROGRESS", "RESOLVED") in seq
    assert ("VERIFIED", "RESOLVED") not in seq, "the illegal move is never made directly"
    assert fleet_calls(sdb, mark) == set(), "the receiver only READS the fleet: no reservation, transition or capacity change"


def test_a_collected_report_alone_resolves_a_verified_complaint_and_a_duplicate_adds_nothing(client, sdb, real):
    cid, req, row = reassigned(client, sdb)
    outbox = Outbox(sdb, row); send = outbox.sender(client)
    set_assignment(sdb, "COMPLETED"); row["status"] = "COLLECTED"; queue(row, "COLLECTED")
    assert outbox.pass_(sdb, send)["delivered"] == 1 and status_of(sdb, cid) == "RESOLVED"
    before = (len(history(sdb, cid)), len(sdb.rows("notifications")), repr(complaint_row(sdb, cid)))
    payload = {"source_id": cid, "request_id": "DR-5001", "status": "COLLECTED", "notes": "The waste has been collected."}
    for _ in range(2):                                                           # at-least-once delivery: the same report again
        assert send(payload) == 200
    assert (len(history(sdb, cid)), len(sdb.rows("notifications")), repr(complaint_row(sdb, cid))) == before
    assert row["callback_pending"] is None


# ====================================================================== 2. parked, then recovered through OUR requeue
def test_a_report_parked_while_the_fleet_could_not_be_read_is_recovered_by_the_staff_requeue(client, sdb, real):
    cid, req, row = reassigned(client, sdb)
    set_assignment(sdb, "COMPLETED"); row["status"] = "COLLECTED"; queue(row, "COLLECTED")
    outbox = Outbox(sdb, row); send = outbox.sender(client)

    class Down:                                                                  # the fleet's status read fails (outage) for about 15 minutes
        def __init__(self, inner): self.inner, self.down = inner, True
        is_mock = False
        def get_status(self, request_id):
            if self.down:
                raise timeout()
            return self.inner.get_status(request_id)
    flaky = Down(real)
    app.dependency_overrides[get_dispatch_client] = lambda: flaky

    for _ in range(12):
        outbox.pass_(sdb, send)
    assert row["callback_attempts"] == 1000 and row["callback_pending"] == "COLLECTED"                  # parked after exactly 8 tries
    assert outbox.sent == ["COLLECTED"] * 8 and {code for code, _ in outbox.responses} == {409}
    assert [b["code"] for _, b in outbox.responses] == ["FLEET_STATUS_UNAVAILABLE"] * 8
    assert status_of(sdb, cid) == "VERIFIED"                                                            # an unreadable answer never resolves anything
    assert outbox.pass_(sdb, send)["attempted"] == 0                                                    # nothing re-sends a parked row on its own

    flaky.down = False
    # the operator must name the status they saw; a wrong one, or a non-admin, changes nothing
    assert client.post("/api/dispatch/callbacks/DR-5001/requeue", headers=ADMIN, json={"status": "IN_PROGRESS", "reason": "x"}).json()["code"] == "CALLBACK_CHANGED"
    for headers in ({}, key(M3_KEY), key(M1_KEY), auth("asha"), auth("driver")):
        assert client.post("/api/dispatch/callbacks/DR-5001/requeue", headers=headers, json={"status": "COLLECTED", "reason": "x"}).status_code in (401, 403)
    assert row["callback_attempts"] == 1000

    done = client.post("/api/dispatch/callbacks/DR-5001/requeue", headers=ADMIN, json={"status": "COLLECTED", "reason": "Fleet read restored"})
    assert done.status_code == 200 and done.json()["previous_attempts"] == 1000 and row["callback_attempts"] == 0
    assert outbox.pass_(sdb, send)["delivered"] == 1
    assert outbox.sent == ["COLLECTED"] * 9, "exactly ONE more send after the requeue"
    assert status_of(sdb, cid) == "RESOLVED" and row["callback_pending"] is None
    again = client.post("/api/dispatch/callbacks/DR-5001/requeue", headers=ADMIN, json={"status": "COLLECTED", "reason": "double click"})
    assert again.status_code == 409 and again.json()["code"] == "CALLBACK_NOT_PENDING"
    assert outbox.pass_(sdb, send)["attempted"] == 0 and len(outbox.sent) == 9


def test_requeueing_before_the_fleet_confirms_just_parks_again_and_changes_nothing(client, sdb, real):
    cid, req, row = reassigned(client, sdb)
    queue(row, "COLLECTED"); row["status"] = "COLLECTED"                        # a marker whose assignment does not yet agree (hand-edited or mid-write)
    set_assignment(sdb, "ASSIGNED")
    outbox = Outbox(sdb, row); send = outbox.sender(client)
    for _ in range(9):
        outbox.pass_(sdb, send)
    assert row["callback_attempts"] == 1000 and status_of(sdb, cid) == "VERIFIED"
    assert {code for code, _ in outbox.responses} == {409}, "a refusal the fleet can still cure is retryable, never permanent"
    assert {b["code"] for _, b in outbox.responses} <= {"COLLECTION_NOT_CONFIRMED", "COMPLAINT_NOT_ASSIGNED"}
    assert client.post("/api/dispatch/callbacks/DR-5001/requeue", headers=ADMIN, json={"status": "COLLECTED", "reason": "try"}).status_code == 200
    for _ in range(9):
        outbox.pass_(sdb, send)
    assert len(outbox.sent) == 16 and row["callback_attempts"] == 1000 and status_of(sdb, cid) == "VERIFIED"      # 8 + 8: bounded, not a loop
    set_assignment(sdb, "COMPLETED")                                             # the fleet's records now agree
    assert client.post("/api/dispatch/callbacks/DR-5001/requeue", headers=ADMIN, json={"status": "COLLECTED", "reason": "now"}).status_code == 200
    assert outbox.pass_(sdb, send)["delivered"] == 1 and status_of(sdb, cid) == "RESOLVED"


# ====================================================================== 3. stale, partial and out-of-order reports
def test_a_stale_in_progress_after_the_fleet_collected_is_acknowledged_and_the_collected_report_resolves(client, sdb, real):
    cid, req, row = reassigned(client, sdb)
    set_assignment(sdb, "COMPLETED"); row["status"] = "COLLECTED"
    outbox = Outbox(sdb, row); send = outbox.sender(client)
    queue(row, "IN_PROGRESS")
    assert outbox.pass_(sdb, send)["delivered"] == 1                              # the IN_PROGRESS the fleet has moved past: 200 ignored, cleared
    assert outbox.responses[-1][1].get("ignored") is True and status_of(sdb, cid) == "VERIFIED"
    queue(row, "COLLECTED")
    assert outbox.pass_(sdb, send)["delivered"] == 1 and status_of(sdb, cid) == "RESOLVED"
    assert outbox.sent == ["IN_PROGRESS", "COLLECTED"]


def test_partial_collection_the_complaint_is_not_resolved_until_the_whole_chain_is_collected(client, sdb, real):
    """A leftover child request is open: the root is COLLECTED but our COLLECTED report is deliberately withheld. Only the
    IN_PROGRESS report is owed; Member 3 acknowledges it WITHOUT applying it, so the complaint stays VERIFIED until the chain is done."""
    cid, req, row = reassigned(client, sdb)
    set_assignment(sdb, "COMPLETED"); row["status"] = "COLLECTED"; queue(row, "IN_PROGRESS")
    outbox = Outbox(sdb, row); send = outbox.sender(client)
    assert outbox.pass_(sdb, send)["delivered"] == 1
    assert status_of(sdb, cid) == "VERIFIED" and row["callback_pending"] is None
    queue(row, "COLLECTED")                                                       # the child is collected later: the chain is complete
    assert outbox.pass_(sdb, send)["delivered"] == 1 and status_of(sdb, cid) == "RESOLVED"


# ====================================================================== 4. identities and scopes
def test_a_request_our_real_route_attributes_to_another_complaint_is_never_adopted(client, sdb, real):
    cid, req, row = reassigned(client, sdb)
    set_assignment(sdb, "COMPLETED"); row["status"] = "COLLECTED"; queue(row, "COLLECTED")
    row["source_id"] = "00000000-0000-4000-8000-0000000000aa"                    # the fleet's request belongs to somebody else
    outbox = Outbox(sdb, row)
    post = outbox.sender(client)
    send = lambda payload: post({**payload, "source_id": cid})                    # Member 3's callback still names the real complaint
    assert outbox.pass_(sdb, send)["retry"] == 1
    assert outbox.responses[-1][0] == 409 and outbox.responses[-1][1]["code"] == "REQUEST_MISMATCH"
    assert status_of(sdb, cid) == "VERIFIED" and complaint_row(sdb, cid)["assigned_truck_id"] is None


def test_a_request_of_another_source_is_invisible_to_their_key_so_nothing_is_adopted(client, sdb, real):
    cid, req, row = reassigned(client, sdb)
    set_assignment(sdb, "COMPLETED"); row["status"] = "COLLECTED"; queue(row, "COLLECTED")
    row["source_type"] = "SMART_BIN"                                              # a bin request id: the complaints key must not read it
    assert client.get("/api/dispatch/requests/DR-5001", headers=key(M3_KEY)).status_code == 404
    outbox = Outbox(sdb, row)
    outbox.pass_(sdb, outbox.sender(client))
    assert outbox.responses[-1][0] == 409 and outbox.responses[-1][1]["code"] == "FLEET_STATUS_UNAVAILABLE"
    assert status_of(sdb, cid) == "VERIFIED"


def test_the_callback_and_dispatch_keys_are_not_interchangeable(client, sdb, real):
    cid, req, row = reassigned(client, sdb)
    payload = {"source_id": cid, "request_id": "DR-5001", "status": "COLLECTED", "notes": ""}
    assert client.post(RECEIVER, json=payload, headers=key(M3_KEY)).status_code == 401                    # our dispatch key cannot call their receiver
    assert client.post(RECEIVER, json=payload, headers=key(M1_KEY)).status_code == 401
    assert client.post(RECEIVER, json=payload).status_code == 401
    assert client.get("/api/dispatch/requests/DR-5001", headers={"X-Integration-Key": INTEGRATION_KEY}).status_code == 401      # their callback key cannot read our requests
    assert client.get("/api/dispatch/requests/DR-5001", headers=key(M1_KEY)).status_code == 404            # Member 1's scope never sees a complaint request
    assert status_of(sdb, cid) == "VERIFIED"


# ====================================================================== 5. cancellation and withdrawal
def test_a_cancelled_or_still_withdrawn_request_never_advances_the_complaint(client, sdb, real):
    cid, req, row = reassigned(client, sdb)
    mark = len(sdb.calls)
    for fleet_state, assignment, code in (("CANCELLED", "CANCELLED", "COMPLAINT_NOT_ASSIGNED"), ("OPEN", "CANCELLED", "COMPLAINT_NOT_ASSIGNED")):
        row["status"] = fleet_state; set_assignment(sdb, assignment); queue(row, "COLLECTED")
        outbox = Outbox(sdb, row)
        outbox.pass_(sdb, outbox.sender(client))
        assert outbox.responses[-1][0] == 409 and outbox.responses[-1][1]["code"] == code, (fleet_state, outbox.responses[-1])
        assert status_of(sdb, cid) == "VERIFIED"
    assert not [n for n, _ in sdb.calls[mark:] if n in FLEET_WRITES], "nothing was written to the fleet"


def test_a_withdrawal_after_the_report_was_adopted_is_reported_never_reverted(client, sdb, real):
    """The documented limit C6: once IN_PROGRESS, a later withdrawal is not reverted by Member 3 (and a fresh report still resolves it)."""
    cid, req, row = reassigned(client, sdb)
    set_assignment(sdb, "EN_ROUTE"); row["status"] = "IN_PROGRESS"; queue(row, "IN_PROGRESS")
    outbox = Outbox(sdb, row); send = outbox.sender(client)
    assert outbox.pass_(sdb, send)["delivered"] == 1 and status_of(sdb, cid) == "IN_PROGRESS"
    withdraw(sdb, req, row)
    assert reconcile(client, cid)["status"] == "IN_PROGRESS"                      # reported, not reverted
    fleet_assign(sdb, row, "TR-002", "EN_ROUTE"); set_assignment(sdb, "COMPLETED"); row["status"] = "COLLECTED"; queue(row, "COLLECTED")
    assert outbox.pass_(sdb, send)["delivered"] == 1 and status_of(sdb, cid) == "RESOLVED"
    assert complaint_row(sdb, cid)["assigned_truck_id"] == "TR-002"


def test_two_bookings_with_identical_timestamps_report_the_one_that_supersedes(client, sdb, real):
    """Review finding: `assigned_at` defaults to now(), so two bookings in one transaction tie. The GET Member 3 reads must then
    still describe the NEWER assignment (the one that supersedes the other), never the withdrawn one."""
    cid, req, row = reassigned(client, sdb)
    old, new = sdb.rows("fleet_assignments")[-2:]
    assert (old["status"], new["status"]) == ("CANCELLED", "ASSIGNED")
    new["status"] = "COMPLETED"                                                   # no ACTIVE assignment: the choice rests on the ordering alone
    old["assigned_at"] = new["assigned_at"] = "2026-12-20T09:00:00+00:00"
    old["created_at"] = new["created_at"] = "2026-12-20T09:00:00+00:00"          # a real transaction stamps BOTH columns with now()
    new["supersedes_assignment_id"] = old["id"]                                   # the only thing that orders them: set when the fleet re-approves
    body = client.get("/api/dispatch/requests/DR-5001", headers=key(M3_KEY)).json()
    assert body["assignment_status"] == "COMPLETED"
