"""Reading the fleet's side of a collection request (polling, against a mock of Member 2's behaviour) and what it means for the next cycle:
approval, assignment, reassignment, progress, completion, cancellation, partial collection and repeat cycles."""
import pytest

from app.smartbins import clock, dispatcher
from tests.bins_fakes import ADMIN, api, auto_rearm, bdb, bin_row, tick  # noqa: F401  (fixtures)
from tests.bins_fleet_fake import cycle, enabled, fleet, push, refusal, rows, run, timeout, unit, unreachable, upstream_failure  # noqa: F401

API = "/api/smart-bins"


@pytest.fixture
def live(unit, enabled):
    """A bin whose cycle 1 was sent: DR-5001 is waiting for a fleet officer."""
    push(unit, weight=9.5)
    run(unit, enabled)
    assert cycle(unit)["state"] == "ACTIVE"
    unit.fleet = enabled
    return unit


def stage(unit):
    return unit.api.get(f"{API}/IND-001/collection", headers=ADMIN).json()["current"]["stage"]


def poll(unit, advance=61):
    return run(unit, unit.fleet, advance=advance)


# ================================================================ following the request through the fleet
def test_a_request_is_followed_from_recommendation_to_collection(live):
    assert stage(live) == "PENDING_APPROVAL"
    live.fleet.assign("DR-5001", "TR-001")
    poll(live)
    assert (cycle(live)["fleet_status"], cycle(live)["fleet_truck_id"], cycle(live)["fleet_assignment_status"]) == ("ASSIGNED", "TR-001", "ASSIGNED")
    assert stage(live) == "ASSIGNED"
    live.fleet.start("DR-5001")
    poll(live)
    assert stage(live) == "EN_ROUTE" and cycle(live)["fleet_status"] == "IN_PROGRESS"
    live.fleet.collect("DR-5001")
    poll(live)
    done = cycle(live)
    assert done["state"] == "COLLECTED" and done["closed_at"] is not None and done["collected_at"] is not None and done["next_poll_at"] is None
    view = live.api.get(f"{API}/IND-001/collection", headers=ADMIN).json()
    assert view["current"]["stage"] == "COLLECTED" and view["current"]["rearm"]["held"] is True        # waits for an official to confirm no leftover work
    assert view["history"] == []


def test_only_get_requests_for_the_stored_request_id_are_made_while_polling(live):
    live.fleet.calls.clear()
    poll(live)
    poll(live)
    assert live.fleet.calls == [("GET", "DR-5001"), ("GET", "DR-5001")]


def test_the_status_is_not_read_more_often_than_the_poll_interval(live):
    live.fleet.calls.clear()
    poll(live, advance=0)
    poll(live, advance=30)
    assert live.fleet.calls_of("GET") == []
    poll(live, advance=31)
    assert len(live.fleet.calls_of("GET")) == 1


def test_a_reassignment_is_counted_and_shown(live):
    live.fleet.assign("DR-5001", "TR-001")
    poll(live)
    live.fleet.cancel_assignment("DR-5001")                                                   # a fleet officer takes the truck off the job
    poll(live)
    assert stage(live) == "RECOMMENDING" and cycle(live)["fleet_assignment_status"] == "CANCELLED" and cycle(live)["truck_changes"] == 0
    live.fleet.reassign("DR-5001", "TR-002")
    poll(live)
    assert (cycle(live)["fleet_truck_id"], cycle(live)["truck_changes"], stage(live)) == ("TR-002", 1, "ASSIGNED")
    view = live.api.get(f"{API}/IND-001/collection", headers=ADMIN).json()["current"]
    assert view["fleet"]["reassignments"] == 1 and "changed 1 time" in view["message"]
    assert len(live.fleet.calls_of("POST")) == 1 and live.fleet.calls_of("CANCEL") == []         # we followed along; we changed nothing


def test_the_estimate_sent_stays_frozen_while_the_bin_keeps_filling(live):
    for weight in (9.8, 9.9, 9.95):
        push(live, weight=weight)
    poll(live)
    assert len(live.fleet.calls_of("POST")) == 1 and cycle(live)["estimated_kg"] == 9.5
    view = live.api.get(f"{API}/IND-001/collection", headers=ADMIN).json()["current"]
    assert view["estimated_quantity_kg"] == 9.5 and view["current"]["weight_kg"] == 9.95        # officials can see the difference


# ================================================================ a failing fleet never closes or changes a cycle
@pytest.mark.parametrize("error_factory", [timeout, unreachable, upstream_failure, lambda: refusal(401, "INVALID_INTEGRATION_KEY"),
                                           lambda: refusal(503, "NOT_CONFIGURED")])
def test_a_failed_status_read_keeps_the_cycle_open_and_unchanged(live, error_factory):
    before = {k: cycle(live)[k] for k in ("state", "fleet_request_id", "fleet_status", "payload", "estimated_kg")}
    live.fleet.fail("GET", error_factory(), times=3)
    for _ in range(3):
        poll(live, advance=901)
    done = cycle(live)
    assert {k: done[k] for k in before} == before and done["poll_failures"] == 3 and done["closed_at"] is None
    assert done["last_error_code"].startswith("FLEET_POLL_") and "will be checked again" in done["last_error_message"]
    assert live.api.get(f"{API}/IND-001/collection", headers=ADMIN).json()["current"]["error"]["code"].startswith("FLEET_POLL_")
    poll(live, advance=901)                                                                      # the fleet is back
    assert cycle(live)["poll_failures"] == 0 and cycle(live)["last_error_code"] is None


def test_status_read_failures_back_off_up_to_15_minutes(live):
    live.fleet.fail("GET", unreachable(), times=20)
    delays = []
    for _ in range(7):
        poll(live, advance=delays[-1] if delays else 61)
        delays.append(int((clock.parse(cycle(live)["next_poll_at"]) - live.tick.now()).total_seconds()))
    assert delays == [120, 240, 480, 900, 900, 900, 900]


def test_a_request_the_fleet_does_not_know_is_flagged_not_closed(live):
    live.fleet.fail("GET", refusal(404, "REQUEST_NOT_FOUND"), times=1)
    poll(live)
    done = cycle(live)
    assert done["state"] == "ACTIVE" and done["last_error_code"] == "FLEET_POLL_NOT_FOUND" and "Ask the fleet team" in done["last_error_message"]


def test_an_answer_about_another_request_or_an_unreadable_status_is_not_trusted(live, monkeypatch):
    monkeypatch.setattr(live.fleet, "get_status", lambda rid: {"request_id": "DR-9999", "status": "COLLECTED"})
    poll(live)
    assert cycle(live)["state"] == "ACTIVE" and cycle(live)["poll_failures"] == 1
    monkeypatch.setattr(live.fleet, "get_status", lambda rid: {"request_id": rid, "status": "SOMETHING_NEW"})
    poll(live, advance=901)
    assert cycle(live)["state"] == "ACTIVE" and cycle(live)["poll_failures"] == 2


def test_two_workers_polling_the_same_cycle_apply_one_result(live):
    live.fleet.assign("DR-5001", "TR-001")
    snapshot_a, snapshot_b = dict(cycle(live)), dict(cycle(live))
    now = live.tick.advance(61)
    assert dispatcher.poll_one(live.db, live.fleet, snapshot_a, now) == "polled"
    assert dispatcher.poll_one(live.db, live.fleet, snapshot_b, now) == "lost"
    assert cycle(live)["fleet_truck_id"] == "TR-001" and cycle(live)["truck_changes"] == 0


def test_a_closed_cycle_is_never_polled_or_reopened(live):
    live.fleet.collect("DR-5001")
    poll(live)
    live.fleet.calls.clear()
    live.fleet.cancel_assignment("DR-5001")                                                      # whatever the fleet does later to that old request
    poll(live)
    poll(live)
    assert live.fleet.calls_of("GET") == [] and cycle(live)["state"] == "COLLECTED"


# ================================================================ cancellation by someone else in the fleet
def test_a_request_cancelled_in_the_fleet_closes_the_cycle_without_a_new_automatic_request(live):
    live.fleet.cancel_in_fleet("DR-5001")
    poll(live)
    done = cycle(live)
    assert done["state"] == "CANCELLED" and done["cancel_state"] == "NONE" and done["cancelled_at"] is not None
    push(live, weight=9.9)
    assert len(rows(live)) == 1 and len(live.fleet.requests) == 1
    assert "No new request is created automatically" in live.api.get(f"{API}/IND-001/collection", headers=ADMIN).json()["history"][0]["message"]


# ================================================================ repeat cycles
def test_a_bin_that_is_emptied_and_fills_again_gets_a_second_request_with_its_own_identity(live, auto_rearm):
    live.fleet.assign("DR-5001", "TR-001")
    live.fleet.collect("DR-5001")
    push(live, weight=1.0)                                                                        # emptied BEFORE the poller noticed the collection
    poll(live)
    assert cycle(live)["state"] == "COLLECTED" and cycle(live)["rearmed_at"] is not None          # the low reading counts at the moment the cycle closes
    push(live, weight=9.3)
    run(live, live.fleet)
    assert [(r["cycle_no"], r["fleet_request_id"]) for r in rows(live)] == [(1, "DR-5001"), (2, "DR-5002")]
    assert [payload["reference"] for payload in live.fleet.calls_of("POST")] == ["IND-001-C1", "IND-001-C2"] and len(live.fleet.requests) == 2


def test_collected_but_the_bin_still_reads_full_is_flagged_and_creates_nothing(live):
    live.fleet.collect("DR-5001")
    poll(live)
    push(live, weight=9.6)                                                                        # right after the truck left: not judged yet
    assert cycle(live)["still_full_at"] is None
    push(live, weight=9.6, advance=600)
    assert cycle(live)["still_full_at"] is not None and len(rows(live)) == 1
    run(live, live.fleet, advance=61)
    assert len(live.fleet.requests) == 1 and len(live.fleet.calls_of("POST")) == 1
    body = live.api.get(f"{API}/smart-bins/IND-001" if False else f"{API}/IND-001/collection", headers=ADMIN).json()
    assert body["current"]["stage"] == "COLLECTED" and body["current"]["still_full"] and body["current"]["needs_attention"]


def test_a_partial_collection_leaves_the_bin_unarmed_until_it_is_seen_empty(live):
    live.fleet.collect("DR-5001")
    poll(live)
    push(live, weight=7.4, advance=120)                                                           # the truck took only part of it
    for weight in (8.0, 9.2, 9.8):
        push(live, weight=weight)
    assert len(rows(live)) == 1 and cycle(live)["rearmed_at"] is None
    shown = live.api.get(f"{API}/IND-001/collection", headers=ADMIN).json()
    assert shown["current"]["leftover_status"] == "NONE" and shown["current"]["rearm"]["held"] is True        # the fleet reported 0 open / 0 cancelled follow-ups


def test_a_leftover_request_created_by_a_driver_is_not_visible_to_this_key_so_the_bin_must_read_empty_first(live, enabled):
    """Member 2 creates a separate DRIVER_ASSISTANCE request for leftover waste; the SMART_BIN key cannot see it. Until Member 2 exposes it, the only
    evidence available is the bin itself: no automatic request while it reads above the re-arm level."""
    enabled.collect("DR-5001")
    poll(live)
    assert "DRIVER_ASSISTANCE" not in str(live.fleet.calls)
    push(live, weight=9.0, advance=900)
    assert len(rows(live)) == 1 and cycle(live)["rearmed_at"] is None


def test_the_bin_readings_are_never_changed_by_a_collection(live):
    push(live, weight=9.5, fill=95)
    live.fleet.collect("DR-5001")
    poll(live)
    row = bin_row(live.db)
    assert float(row["last_weight_kg"]) == 9.5 and row["last_fill_percent"] == 95
    assert live.api.get(f"{API}/IND-001", headers=ADMIN).json()["weight_kg"] == 9.5


def test_a_failed_send_keeps_the_bin_from_starting_another_cycle(unit, enabled):
    push(unit, weight=9.5)
    enabled.fail("POST", refusal(401, "INVALID_INTEGRATION_KEY"))
    run(unit, enabled)
    assert cycle(unit)["state"] == "FAILED"
    push(unit, weight=1.0)
    push(unit, weight=9.7)
    assert len(rows(unit)) == 1                                                                   # one open (failed) cycle per bin, always
