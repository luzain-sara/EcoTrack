"""Phase 6C.2: Member 1's REAL collection code (cycles + dispatcher + client) against Member 2's REAL routes, with the follow-up fields.

What is real: Member 1's trigger/cycle rules, frozen payload, sender, poller, lookup-before-retry and cancel; Member 2's authentication,
key scoping, validation, error serialisation and read model (incl. `open_follow_ups` / `cancelled_follow_ups`).
What is scripted (and where it is proven instead): the Postgres functions behind Member 2's routes (supabase/tests/fleet_*.test.mjs and
fleet_smart_bin_followups.test.mjs run the REAL migrations 001-009), and Member 1's own tables (an in-memory twin that enforces migration
009's unique indexes and guard trigger, proven for real in supabase/tests/smart_bin_dispatch.test.mjs).
NOT covered anywhere: two real services over HTTP on one hosted database, and true multi-connection concurrency (hosted check).

Tests that name Member 1's "current" sender behaviour pin what it does TODAY where a correction is still owed (listed in docs/member2/INTEGRATION_HANDOFF.md)."""
import pytest

pytest.importorskip("app.smartbins", reason="Member 1's code is not on this branch")

from app.smartbins import clock, cycles, dispatcher  # noqa: E402
from app.smartbins import collection as rules  # noqa: E402
from tests.test_fleet_operations_api import M1_KEY, M3_KEY, _default_save_recommendation, client, key, put_request, sdb  # noqa: E402,F401
from tests.test_smartbins_real_fleet_routes import BIN, new_cycle, real, script_create  # noqa: E402,F401

THRESHOLDS = {"collect_weight_percent": 90, "collect_fill_percent": 90, "rearm_weight_percent": 70, "rearm_fill_percent": 70,
              "tare_kg": 0, "rated_kg": 20}


@pytest.fixture
def bin_state(real):
    """Telemetry stand-in: what ingestion writes to the bin row, then the hook ingestion calls (`cycles.on_reading`)."""
    row = real.db.rows("smart_bins")[0]
    row.update(THRESHOLDS)

    def telemetry(weight, fill=None):
        now = real.tick.now()
        row.update(last_weight_kg=weight, last_weight_at=clock.iso(now), last_received_at=clock.iso(now))
        if fill is not None:
            row.update(last_fill_percent=fill, last_fill_at=clock.iso(now))
        return cycles.on_reading(real.db, row["id"], now)
    return telemetry


def stored(real):
    return real.db.rows(cycles.TABLE)


def children(real, parent, *statuses):
    for status in statuses:
        put_request(real.sdb, source="DRIVER_ASSISTANCE", source_id=f"assist-{status}-{len(real.sdb.rows('fleet_collection_requests'))}",
                    public_id=f"DR-6{len(real.sdb.rows('fleet_collection_requests')):03d}", status=status, parent_request_id=parent["id"])


def drive_to_collected(real, bin_state, kg=9.2):
    """telemetry -> cycle -> POST through the real route -> the fleet request exists and is collected; the poller closes the cycle."""
    assert bin_state(kg)["action"] == "created"
    script_create(real.sdb, status="PENDING_APPROVAL", estimated_kg=kg)
    assert dispatcher.send_one(real.db, real.client, stored(real)[-1], real.tick.now()) == "sent"
    request = put_request(real.sdb, source="SMART_BIN", source_id="IND-001", status="COLLECTED", reference=stored(real)[-1]["cycle_key"])
    real.tick.advance(61)
    assert dispatcher.poll_one(real.db, real.client, stored(real)[-1], real.tick.now()) == "collected"
    return request


# ================================================================ the journey, with the real read model
def test_telemetry_to_collected_through_the_real_routes_sends_the_frozen_quantity_and_reads_back_the_follow_up_counts(real, bin_state):
    request = drive_to_collected(real, bin_state)
    cycle = stored(real)[0]
    assert (cycle["state"], cycle["fleet_request_id"], cycle["estimated_kg"]) == ("COLLECTED", "DR-5001", 9.2)
    sent = real.sdb.last("fleet_create_request")
    assert (sent["p_source"], sent["p_source_id"], sent["p_reference"], float(sent["p_estimated_kg"]), sent["p_estimated_kg_source"]) == \
        ("SMART_BIN", "IND-001", "IND-001-C1", 9.2, "PROVIDED")
    body = real.client.get_status("DR-5001")
    assert (body["open_follow_ups"], body["cancelled_follow_ups"]) == (0, 0) and request["status"] == "COLLECTED"


def test_a_partial_collection_is_visible_to_the_member_1_key_as_an_open_follow_up_and_nothing_else(real, bin_state):
    request = drive_to_collected(real, bin_state)
    children(real, request, "OPEN")
    body = real.client.get_status("DR-5001")
    assert (body["status"], body["open_follow_ups"], body["cancelled_follow_ups"]) == ("COLLECTED", 1, 0)
    assert [i["request_id"] for i in real.client.list_requests("IND-001")] == ["DR-5001"]            # the child itself stays invisible
    assert "DRIVER_ASSISTANCE" not in str(body)


def test_a_cancelled_leftover_is_counted_as_cancelled_so_the_bin_is_not_left_waiting_for_it(real, bin_state):
    request = drive_to_collected(real, bin_state)
    children(real, request, "CANCELLED")
    body = real.client.get_status("DR-5001")
    assert (body["open_follow_ups"], body["cancelled_follow_ups"]) == (0, 1) and body["status"] == "COLLECTED"      # root is never reopened


def test_member_3s_key_reads_the_same_counts_for_its_own_complaint_chain_and_never_for_a_bin(real, client, bin_state):
    complaint = put_request(real.sdb, source="CITIZEN_COMPLAINT", source_id="cmp-1", public_id="DR-5900", status="COLLECTED")
    children(real, complaint, "OPEN", "CANCELLED")
    body = client.get("/api/dispatch/requests/DR-5900", headers=key(M3_KEY)).json()
    assert (body["open_follow_ups"], body["cancelled_follow_ups"]) == (1, 1)
    put_request(real.sdb, source="SMART_BIN", source_id="IND-001", public_id="DR-5901")
    assert client.get("/api/dispatch/requests/DR-5901", headers=key(M3_KEY)).status_code == 404


# ================================================================ rearm, next cycle, duplicates
def test_after_a_confirmed_empty_bin_the_next_cycle_gets_its_own_key_and_a_fresh_post(real, bin_state):
    drive_to_collected(real, bin_state)
    real.tick.advance(900)
    bin_state(2.0)                                                                      # a low reading re-arms cycle 1
    assert stored(real)[0]["rearmed_at"] is not None
    real.tick.advance(900)
    assert bin_state(9.4)["action"] == "created"
    second = stored(real)[1]
    assert (second["cycle_key"], second["cycle_no"], second["state"]) == ("IND-001-C2", 2, "PENDING_SEND")
    assert second["payload"]["reference"] == "IND-001-C2" and second["payload"]["estimated_quantity_kg"] == 9.4


def test_a_bin_that_stays_full_after_collection_is_not_re_requested_until_it_was_seen_below_the_rearm_level(real, bin_state):
    drive_to_collected(real, bin_state)
    real.tick.advance(900)
    assert bin_state(9.6)["action"] == "not_rearmed" and len(stored(real)) == 1


def test_member_1_re_arms_and_opens_a_new_cycle_while_the_leftover_is_open_but_the_fleet_now_refuses_it_and_member_1s_current_sender_parks_it(real, bin_state):
    """The duplicate the follow-up fields exist to prevent. Migration 010 makes the FLEET refuse it transactionally (FOLLOW_UP_OPEN, 409, proven on
    the real SQL in supabase/tests/fleet_smart_bin_010.test.mjs and scripted here exactly as that SQL answers). Member 1's re-arm still does not read
    the counts, and its sender classifies an unknown business 409 as PERMANENT: the cycle is parked FAILED at attempt 1. REQUIRED MEMBER 1 CHANGE
    (docs/member2/INTEGRATION_HANDOFF.md): treat FOLLOW_UP_OPEN as a temporary blocked condition (wait, do not count an attempt, do not park)."""
    request = drive_to_collected(real, bin_state)
    children(real, request, "OPEN")
    real.tick.advance(900); bin_state(2.0)                    # the bin reads empty (the leftover is in the truck's backlog, not in the bin)
    real.tick.advance(900)
    assert bin_state(9.4)["action"] == "created"              # Member 1 opens cycle 2
    real.sdb.script("fleet_create_request", {"ok": False, "code": "FOLLOW_UP_OPEN", "message": "blocked", "extra": {"reason": "OPEN_FOLLOW_UP", "open_follow_ups": 1}})
    assert dispatcher.send_one(real.db, real.client, stored(real)[1], real.tick.now()) == "failed"       # CURRENT Member 1 behaviour (to be corrected)
    cycle2 = stored(real)[1]
    assert (cycle2["state"], cycle2["attempts"], cycle2["fleet_request_id"]) == ("FAILED", 1, None)
    assert real.client.get_status("DR-5001")["open_follow_ups"] == 1                    # the signal to wait is available to Member 1 today


# ================================================================ lost responses
def test_a_lost_create_answer_after_the_collection_is_adopted_by_lookup_and_never_posted_twice(real, bin_state):
    assert bin_state(9.2)["action"] == "created"
    cycle = stored(real)[0]
    cycle.update(send_uncertain=True, attempts=1)             # the first POST timed out; the fleet DID create and collect it meanwhile
    put_request(real.sdb, source="SMART_BIN", source_id="IND-001", status="COLLECTED", public_id="DR-5001",
                reference="IND-001-C1", created_at=clock.iso(real.tick.now()))
    real.sdb.calls.clear()
    assert dispatcher.send_one(real.db, real.client, cycle, real.tick.now()) == "sent"
    assert not [n for n, _ in real.sdb.calls if n == "fleet_create_request"]            # looked up, never posted again
    done = stored(real)[0]
    assert (done["state"], done["fleet_request_id"], done["fleet_status"]) == ("ACTIVE", "DR-5001", "COLLECTED")
    real.tick.advance(1)
    assert dispatcher.poll_one(real.db, real.client, done, real.tick.now()) == "collected"
    assert stored(real)[0]["state"] == "COLLECTED"


def test_after_an_official_cancel_the_next_cycle_gets_a_NEW_request_id_and_stores_it(real, bin_state):
    """Cycle 1's fleet request was cancelled by an official. With migration 010 cycle 2's POST creates a NEW request (before 010 the SAME DR id
    was reopened and Member 1's unique index refused to store it: proven in git history of fleet_smart_bin_followups.test.mjs). Member 2's side
    is scripted exactly as the real SQL answers (is_new true, a new DR id)."""
    assert bin_state(9.2)["action"] == "created"
    script_create(real.sdb, status="PENDING_APPROVAL")
    dispatcher.send_one(real.db, real.client, stored(real)[0], real.tick.now())
    put_request(real.sdb, source="SMART_BIN", source_id="IND-001", status="CANCELLED", reference="IND-001-C1")
    real.sdb.script("fleet_cancel_request_guarded", {"ok": True, "released_kg": 0, "request": {"status": "CANCELLED"}})
    dispatcher.cancel_cycle(real.db, real.client, stored(real)[0], "admin-1", "bin removed", real.tick.now())
    assert stored(real)[0]["state"] == "CANCELLED"
    real.tick.advance(900); bin_state(2.0)
    real.tick.advance(900)
    assert bin_state(9.4)["action"] == "created"
    script_create(real.sdb, status="PENDING_APPROVAL", is_new=True, request_id="DR-5002", public_id="DR-5002")      # 010: a NEW request, never the reopened DR-5001
    assert dispatcher.send_one(real.db, real.client, stored(real)[1], real.tick.now()) == "sent"
    second = stored(real)[1]
    assert (second["state"], second["fleet_request_id"], second["claim_token"]) == ("ACTIVE", "DR-5002", None)
    assert stored(real)[0]["fleet_request_id"] == "DR-5001"


def test_a_competing_cycle_refusal_is_a_409_conflict_that_current_member_1_code_parks_never_adopting_the_other_cycles_request(real, bin_state):
    """A second cycle reaching the fleet while another cycle's request is live gets ACTIVE_REQUEST_EXISTS with the live request's id in `extra`.
    Member 1 must not adopt it (current code does not: it parks the cycle); the supported recovery is lookup by reference."""
    assert bin_state(9.2)["action"] == "created"
    real.sdb.script("fleet_create_request", {"ok": False, "code": "ACTIVE_REQUEST_EXISTS", "message": "other cycle",
                                             "extra": {"request_id": "DR-5001", "status": "ASSIGNED", "reference": "IND-001-C0"}})
    assert dispatcher.send_one(real.db, real.client, stored(real)[0], real.tick.now()) == "failed"
    assert stored(real)[0]["fleet_request_id"] is None


def test_the_follow_up_fields_do_not_disturb_the_polling_contract_member_1_reads(real, bin_state):
    request = drive_to_collected(real, bin_state)
    children(real, request, "OPEN", "OPEN", "CANCELLED")
    body = real.client.get_status("DR-5001")
    assert {"request_id", "source", "source_id", "status", "truck_id", "assignment_status", "cancelled_at"} <= set(body)
    assert rules.stage(stored(real)[0], True) == "COLLECTED"
