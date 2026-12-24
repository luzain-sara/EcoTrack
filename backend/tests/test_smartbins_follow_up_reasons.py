"""FOLLOW_UP_OPEN is three different answers, and a competing live request is a fourth (finalized fleet contract, migration 010).

  OPEN_FOLLOW_UP             temporary: the cycle waits as PENDING_SEND, durably, asks again on a capped backoff, never uses up an attempt;
  CHAIN_TOO_DEEP / CHAIN_MALFORMED   structural: waiting cannot fix it, so the cycle is parked FAILED with its own code, never retried
                             automatically, and an official is told what to do;
  anything else (no reason, a word we do not know)   never guessed at: parked exactly like the structural ones;
  ACTIVE_REQUEST_EXISTS      the bin holds another live request: never adopted, overwritten or cancelled, parked with a dedicated code.

In every case the frozen payload, the cycle key and the audit history are untouched, and nothing here approves a truck. The same answers are also
tested through the REAL client against a paged HTTP stand-in (test_smartbins_recovery_and_paging.py) and, where Member 2's finalized routes are
present, through her real routes (test_smartbins_blockers_real_routes.py).
"""
from pathlib import Path

import pytest

from app.smartbins import collection as rules
from app.smartbins.settings import get_bin_settings
from tests.bins_fakes import ADMIN, auto_rearm, bdb, api, issue_key, reading, register_bin, send, tick  # noqa: F401
from tests.bins_fleet_fake import FakeFleet, cycle, enabled, fleet, push, refusal, rows, run, timeout, unit  # noqa: F401

API = "/api/smart-bins"
STRUCTURAL = [("CHAIN_TOO_DEEP", "FLEET_FOLLOW_UP_CHAIN_TOO_DEEP"), ("CHAIN_MALFORMED", "FLEET_FOLLOW_UP_CHAIN_MALFORMED")]


def shown(unit):
    return unit.api.get(f"{API}/IND-001/collection", headers=ADMIN).json()["current"]


def first_collected(unit, enabled, *, leftover=None):
    """Cycle 1 sent, then collected (optionally leaving a leftover child request behind), and closed by the poller."""
    push(unit, weight=9.5)
    run(unit, enabled)
    if leftover:
        enabled.leave_leftover("DR-5001", leftover)
    enabled.collect("DR-5001")
    run(unit, enabled, advance=61)
    assert cycle(unit)["state"] == "COLLECTED"


def second_cycle(unit):
    push(unit, weight=1.0)
    push(unit, weight=9.6)
    assert [r["cycle_no"] for r in rows(unit)][-1] == 2
    return cycle(unit)


# ================================================================ OPEN_FOLLOW_UP: a temporary, durable hold
def test_an_open_follow_up_is_a_hold_that_never_uses_up_the_attempts(unit, enabled):
    enabled.follow_up_open.add("IND-001")
    push(unit, weight=9.5)
    frozen, key = dict(cycle(unit)["payload"]), cycle(unit)["cycle_key"]
    limit = get_bin_settings().bin_dispatch_max_attempts
    for _ in range(limit + 4):                                                                 # far more checks than there are attempts
        run(unit, enabled, advance=901)
    held = cycle(unit)
    assert held["state"] == "PENDING_SEND" and held["attempts"] == 0 and held["last_error_code"] == "FLEET_FOLLOW_UP_OPEN"
    assert held["follow_up_checks"] == limit + 4 and held["follow_up_blocked_since"] is not None and held["fleet_request_id"] is None
    assert held["payload"] == frozen and held["cycle_key"] == key and held["send_uncertain"] is False
    assert len(enabled.requests) == 0 and shown(unit)["stage"] == "BLOCKED_BY_FOLLOW_UP"
    assert len(enabled.calls_of("LIST")) == limit + 3, "after the first hold the fleet is asked what it holds before every later POST"
    enabled.follow_up_open.clear()
    run(unit, enabled, advance=901)
    sent = cycle(unit)
    assert sent["state"] == "ACTIVE" and sent["fleet_request_id"] == "DR-5001" and sent["payload"] == frozen
    assert enabled.calls_of("POST")[-1] == frozen and sent["follow_up_checks"] == limit + 4, "the hold history is kept"


def test_the_hold_polling_is_bounded_by_the_backoff_cap(unit, enabled):
    enabled.follow_up_open.add("IND-001")
    push(unit, weight=9.5)
    cap = get_bin_settings().bin_dispatch_backoff_max_seconds
    previous = None
    for _ in range(12):
        run(unit, enabled, advance=cap + 1)
        gap = (rules_clock(cycle(unit)["next_attempt_at"]) - rules_clock(cycle(unit)["last_attempt_at"])).total_seconds()
        assert gap <= cap
        previous = gap
    assert previous == cap


def rules_clock(value):
    from app.smartbins import clock
    return clock.parse(value)


def test_the_hold_survives_a_restart_and_the_open_count_is_shown(unit, enabled, auto_rearm):
    first_collected(unit, enabled, leftover="OPEN")
    second_cycle(unit)
    run(unit, enabled, advance=1)
    held = cycle(unit)
    assert held["last_error_code"] == "FLEET_FOLLOW_UP_OPEN" and held["follow_up_open_count"] == 1 and held["attempts"] == 0
    restarted = FakeFleet(unit.tick)                                                            # a new process: nothing in memory, only the database row
    restarted.requests, restarted.children, restarted.seq = enabled.requests, enabled.children, enabled.seq
    run(unit, restarted, advance=901)
    assert cycle(unit)["follow_up_checks"] == 2 and cycle(unit)["state"] == "PENDING_SEND"
    view = shown(unit)
    assert view["stage"] == "BLOCKED_BY_FOLLOW_UP" and view["follow_up"]["open_follow_ups"] == 1 and view["follow_up"]["blocked"] is True
    restarted.settle_leftover(enabled.children[0]["request_id"], "COLLECTED")
    run(unit, restarted, advance=901)
    assert cycle(unit)["state"] == "ACTIVE" and cycle(unit)["fleet_request_id"] == "DR-5002"


def test_a_cancelled_leftover_does_not_hold_a_new_request(unit, enabled, auto_rearm):
    first_collected(unit, enabled, leftover="CANCELLED")
    second_cycle(unit)
    run(unit, enabled, advance=1)
    assert cycle(unit)["state"] == "ACTIVE" and cycle(unit)["follow_up_checks"] == 0


# ================================================================ CHAIN_TOO_DEEP / CHAIN_MALFORMED: structural, parked, never auto-retried
@pytest.mark.parametrize("reason,code", STRUCTURAL)
def test_a_structural_follow_up_answer_parks_the_cycle_and_is_never_retried_automatically(unit, enabled, reason, code):
    enabled.chain_problem["IND-001"] = reason
    push(unit, weight=9.5)
    frozen, key = dict(cycle(unit)["payload"]), cycle(unit)["cycle_key"]
    summary = run(unit, enabled)
    parked = cycle(unit)
    assert summary["failed"] == 1 and summary["held"] == 0
    assert parked["state"] == "FAILED" and parked["last_error_code"] == code and parked["attempts"] == 1 and parked["next_attempt_at"] is None
    assert parked["follow_up_checks"] == 0 and parked["fleet_request_id"] is None
    assert parked["payload"] == frozen and parked["cycle_key"] == key
    for _ in range(8):
        run(unit, enabled, advance=3601)
    assert len(enabled.calls_of("POST")) == 1, "no automatic retry of a structural problem"
    view = shown(unit)
    assert view["stage"] == "NEEDS_INVESTIGATION" and view["needs_attention"] is True and view["can_retry"] is True
    assert "fleet team" in view["message"] and "NOT retried automatically" in view["message"]


@pytest.mark.parametrize("reason,code", STRUCTURAL)
def test_an_official_retry_sends_the_same_frozen_request_once_the_fleet_is_repaired(unit, enabled, reason, code):
    enabled.chain_problem["IND-001"] = reason
    push(unit, weight=9.5)
    frozen = dict(cycle(unit)["payload"])
    run(unit, enabled)
    assert unit.api.post(f"{API}/IND-001/collection/retry", headers=ADMIN).status_code == 200
    assert cycle(unit)["state"] == "FAILED" and cycle(unit)["last_error_code"] == code and len(enabled.calls_of("POST")) == 2
    del enabled.chain_problem["IND-001"]
    assert unit.api.post(f"{API}/IND-001/collection/retry", headers=ADMIN).status_code == 200
    done = cycle(unit)
    assert done["state"] == "ACTIVE" and done["fleet_request_id"] == "DR-5001" and done["payload"] == frozen
    assert [p == frozen for p in enabled.calls_of("POST")] == [True, True, True]


@pytest.mark.parametrize("extra", [{}, {"open_follow_ups": 2}, {"reason": "SOMETHING_NEW"}, {"reason": "open_follow_up"}, {"reason": 7}, {"reason": None},
                                    {"reason": ["OPEN_FOLLOW_UP"]}, {"reason": "OPEN_FOLLOW_UP "}, {"reason": "x" * 80}])
def test_a_missing_or_unknown_reason_is_never_guessed_at_it_is_parked(unit, enabled, extra):
    push(unit, weight=9.5)
    enabled.fail("POST", refusal(409, "FOLLOW_UP_OPEN", "An earlier collection of this bin still has an open follow-up request", extra or None), times=3)
    run(unit, enabled)
    parked = cycle(unit)
    assert parked["state"] == "FAILED" and parked["last_error_code"] == "FLEET_FOLLOW_UP_UNKNOWN_REASON" and parked["follow_up_checks"] == 0
    run(unit, enabled, advance=3601)
    assert len(enabled.calls_of("POST")) == 1
    assert shown(unit)["stage"] == "NEEDS_INVESTIGATION"


def test_the_fleets_own_wording_is_never_shown_to_an_official(unit, enabled):
    push(unit, weight=9.5)
    enabled.fail("POST", refusal(409, "FOLLOW_UP_OPEN", "SECRET-FLEET-WORDING http://internal.example/trace", {"reason": "CHAIN_TOO_DEEP"}))
    run(unit, enabled)
    assert "SECRET" not in str(cycle(unit)) and "internal.example" not in str(shown(unit))


def test_the_code_on_another_status_is_not_a_follow_up_answer(unit, enabled):
    push(unit, weight=9.5)
    enabled.fail("POST", refusal(422, "FOLLOW_UP_OPEN", "x", {"reason": "OPEN_FOLLOW_UP", "open_follow_ups": 1}))
    run(unit, enabled)
    assert cycle(unit)["state"] == "FAILED" and cycle(unit)["last_error_code"] == "FLEET_REJECTED_REQUEST" and cycle(unit)["follow_up_checks"] == 0


# ---------------------------------------------------------------- the same answer from a READ is never a hold
@pytest.mark.parametrize("reason,code", STRUCTURAL)
def test_a_broken_chain_met_while_looking_up_the_bin_parks_the_cycle_it_is_not_a_hold(unit, enabled, reason, code):
    push(unit, weight=9.5)
    enabled.fail("POST", timeout(), after_effect=True)                                          # uncertain: the next send must look first
    run(unit, enabled)
    enabled.chain_problem["IND-001"] = reason                                                   # the LIST read now fails closed
    run(unit, enabled, advance=31)
    parked = cycle(unit)
    assert parked["state"] == "FAILED" and parked["last_error_code"] == code and parked["follow_up_checks"] == 0 and parked["send_uncertain"] is True
    assert len(enabled.calls_of("POST")) == 1 and len(enabled.requests) == 1
    run(unit, enabled, advance=3601)
    assert len(enabled.calls_of("LIST")) == 1, "not even the lookup is repeated automatically"


def test_an_open_follow_up_answer_to_a_read_is_unexpected_and_parked_not_waited_for(unit, enabled):
    push(unit, weight=9.5)
    enabled.fail("POST", timeout())
    run(unit, enabled)
    enabled.fail("LIST", refusal(409, "FOLLOW_UP_OPEN", "x", {"reason": "OPEN_FOLLOW_UP", "open_follow_ups": 1}))
    run(unit, enabled, advance=31)
    assert cycle(unit)["state"] == "FAILED" and cycle(unit)["last_error_code"] == "FLEET_FOLLOW_UP_UNKNOWN_REASON"


@pytest.mark.parametrize("reason,code", STRUCTURAL)
def test_a_poll_that_meets_a_broken_chain_is_flagged_and_keeps_the_request(unit, enabled, reason, code):
    push(unit, weight=9.5)
    run(unit, enabled)
    enabled.chain_problem["IND-001"] = reason
    run(unit, enabled, advance=61)
    seen = cycle(unit)
    assert seen["state"] == "ACTIVE" and seen["last_error_code"] == code.replace("FLEET_", "FLEET_POLL_", 1) and seen["poll_failures"] == 1
    assert seen["fleet_request_id"] == "DR-5001" and shown(unit)["needs_attention"] is True
    assert "fleet team" in seen["last_error_message"] and "will be sent automatically" not in seen["last_error_message"]
    del enabled.chain_problem["IND-001"]
    run(unit, enabled, advance=3601)
    assert cycle(unit)["last_error_code"] is None and cycle(unit)["poll_failures"] == 0


# ================================================================ ACTIVE_REQUEST_EXISTS
def test_a_competing_staff_request_is_never_adopted_overwritten_or_cancelled(unit, enabled):
    enabled.requests.append({"request_id": "DR-9100", "source": "SMART_BIN", "source_id": "IND-001", "reference": None, "status": "ASSIGNED",
                             "estimated_quantity_kg": 3.0, "created_at": "2026-03-01T11:00:00+00:00", "truck_id": "TR-009",
                             "assignment_status": "ASSIGNED", "cancelled_at": None})
    before = dict(enabled.requests[0])
    push(unit, weight=9.5)
    frozen = dict(cycle(unit)["payload"])
    run(unit, enabled)
    parked = cycle(unit)
    assert parked["state"] == "FAILED" and parked["last_error_code"] == "FLEET_ACTIVE_REQUEST_EXISTS" and parked["fleet_request_id"] is None
    assert "DR-9100" in parked["last_error_message"] and "ASSIGNED" in parked["last_error_message"] and "earlier collection" not in parked["last_error_message"]
    assert enabled.requests == [before] and not enabled.calls_of("CANCEL") and parked["payload"] == frozen
    view = shown(unit)
    assert view["stage"] == "COMPETING_REQUEST" and view["needs_attention"] is True and "Nothing was sent" in view["message"]
    run(unit, enabled, advance=7200)
    assert len(enabled.calls_of("POST")) == 1
    enabled.collect("DR-9100")
    assert unit.api.post(f"{API}/IND-001/collection/retry", headers=ADMIN).status_code == 200
    assert cycle(unit)["state"] == "ACTIVE" and cycle(unit)["fleet_request_id"] == "DR-5001" and enabled.calls_of("POST")[-1] == frozen


def test_a_competing_request_found_by_the_lookup_blocks_the_post_without_touching_it(unit, enabled):
    push(unit, weight=9.5)
    enabled.fail("POST", timeout())
    run(unit, enabled)
    enabled.requests.append({"request_id": "DR-9101", "source": "SMART_BIN", "source_id": "IND-001", "reference": "IND-001-C7", "status": "OPEN",
                             "estimated_quantity_kg": 3.0, "created_at": "2026-03-01T12:30:00+00:00", "truck_id": None, "assignment_status": None,
                             "cancelled_at": None})
    run(unit, enabled, advance=31)
    assert len(enabled.calls_of("POST")) == 1 and cycle(unit)["fleet_request_id"] is None and enabled.requests[0]["estimated_quantity_kg"] == 3.0


def test_nothing_in_the_sender_can_approve_a_truck(unit, enabled):
    push(unit, weight=9.5)
    run(unit, enabled)
    run(unit, enabled, advance=61)
    assert not hasattr(enabled, "approve") and cycle(unit)["fleet_status"] == "PENDING_APPROVAL"
    for name in ("dispatcher.py", "fleet_client.py", "cycles.py", "collection_routes.py"):
        text = (Path(__file__).resolve().parents[1] / "app" / "smartbins" / name).read_text(encoding="utf-8")
        assert ".approve(" not in text and "/approve\"" not in text and "/approve'" not in text, name


# ================================================================ the fleet's follow-up counts: shown accurately, consumed by the re-arm
@pytest.mark.parametrize("leftover,expected,opened,cancelled", [(None, "NONE", 0, 0), ("OPEN", "OPEN", 1, 0), ("CANCELLED", "CANCELLED_ONLY", 0, 1)])
def test_the_counts_read_when_the_request_is_collected_are_stored_and_shown(unit, enabled, leftover, expected, opened, cancelled):
    first_collected(unit, enabled, leftover=leftover)
    done = cycle(unit)
    assert (done["fleet_open_follow_ups"], done["fleet_cancelled_follow_ups"]) == (opened, cancelled) and done["fleet_follow_ups_read_at"] is not None
    view = shown(unit)
    assert view["leftover_status"] == expected and view["leftovers"]["open"] == opened and view["leftovers"]["cancelled"] == cancelled
    if opened:
        assert "1 follow-up request(s)" in view["message"] and "still open" in view["message"]
    if cancelled:
        assert "1 cancelled" in view["message"]


def test_an_older_fleet_without_counts_leaves_them_unknown_never_zero(unit, enabled):
    enabled.omit_counts = True
    first_collected(unit, enabled)
    done = cycle(unit)
    assert done["state"] == "COLLECTED" and done["fleet_open_follow_ups"] is None and done["fleet_cancelled_follow_ups"] is None
    assert shown(unit)["leftover_status"] == "NOT_VISIBLE_TO_THIS_KEY" and shown(unit)["leftovers"] is None


def test_the_rearm_is_refused_while_a_follow_up_is_open_and_the_fresh_counts_are_kept(unit, enabled):
    first_collected(unit, enabled)                                                              # no leftover yet when it was collected ...
    enabled.leave_leftover("DR-5001", "OPEN")                                                   # ... one appears afterwards
    push(unit, weight=1.0)
    url = f"{API}/IND-001/collection/rearm"
    refused = unit.api.post(url, headers=ADMIN, json={"confirm_no_related_work": True})
    assert refused.status_code == 409 and refused.json()["code"] == "FOLLOW_UP_OPEN_REMAINS"
    assert "1 open follow-up" in refused.json()["detail"] and "Close them in the fleet dashboard" in refused.json()["detail"]
    assert rows(unit)[0]["rearmed_at"] is None and rows(unit)[0]["fleet_open_follow_ups"] == 1, "the refusal refreshes what is shown"
    assert shown(unit)["leftover_status"] == "OPEN"
    enabled.settle_leftover(enabled.children[0]["request_id"], "COLLECTED")
    ok = unit.api.post(url, headers=ADMIN, json={"confirm_no_related_work": True})
    assert ok.status_code == 200 and rows(unit)[0]["rearmed_at"] is not None and rows(unit)[0]["fleet_open_follow_ups"] == 0


def test_only_cancelled_follow_ups_do_not_stop_the_rearm_but_are_shown_and_audited(unit, enabled):
    first_collected(unit, enabled, leftover="CANCELLED")
    push(unit, weight=1.0)
    done = unit.api.post(f"{API}/IND-001/collection/rearm", headers=ADMIN, json={"confirm_no_related_work": True})
    assert done.status_code == 200 and rows(unit)[0]["rearmed_at"] is not None
    assert rows(unit)[0]["fleet_cancelled_follow_ups"] == 1 and rows(unit)[0]["fleet_open_follow_ups"] == 0


@pytest.mark.parametrize("trouble", ["unknown_counts", "fleet_down", "broken_chain", "other_request"])
def test_the_rearm_fails_safe_when_the_counts_cannot_be_read(unit, enabled, trouble):
    first_collected(unit, enabled)
    push(unit, weight=1.0)
    if trouble == "unknown_counts":
        enabled.omit_counts = True
    elif trouble == "fleet_down":
        enabled.fail("GET", timeout())
    elif trouble == "broken_chain":
        enabled.chain_problem["IND-001"] = "CHAIN_TOO_DEEP"
    else:
        real = enabled.get_status
        enabled.get_status = lambda rid: {**real(rid), "request_id": "DR-7777"}
    answer = unit.api.post(f"{API}/IND-001/collection/rearm", headers=ADMIN, json={"confirm_no_related_work": True})
    assert answer.status_code in (409, 502) and rows(unit)[0]["rearmed_at"] is None
    expected = {"unknown_counts": "FLEET_FOLLOW_UPS_UNKNOWN", "fleet_down": "FLEET_FOLLOW_UPS_UNREADABLE", "broken_chain": "FOLLOW_UP_CHAIN_UNREADABLE",
                "other_request": "FLEET_FOLLOW_UPS_UNREADABLE"}[trouble]
    assert answer.json()["code"] == expected


def test_with_the_integration_off_the_officials_confirmation_alone_is_the_check(unit):
    from tests.bins_fakes import ADMIN as _admin  # noqa: F401
    push(unit, weight=9.5)
    row = cycle(unit)
    row.update(state="COLLECTED", fleet_request_id="DR-5001", fleet_status="COLLECTED", collected_at="2026-03-01T12:10:00+00:00",
               closed_at="2026-03-01T12:10:00+00:00", claim_token=None, claim_until=None)
    push(unit, weight=1.0)
    done = unit.api.post(f"{API}/IND-001/collection/rearm", headers=ADMIN, json={"confirm_no_related_work": True})
    assert done.status_code == 200 and rows(unit)[0]["rearmed_at"] is not None


def test_a_cycle_rearmed_by_the_official_still_needs_the_next_cycle_to_be_approved_by_a_person(unit, enabled):
    first_collected(unit, enabled)
    push(unit, weight=1.0)
    assert unit.api.post(f"{API}/IND-001/collection/rearm", headers=ADMIN, json={"confirm_no_related_work": True}).status_code == 200
    push(unit, weight=9.5)
    run(unit, enabled)
    assert cycle(unit)["fleet_status"] == "PENDING_APPROVAL" and enabled.requests[-1]["status"] == "PENDING_APPROVAL" and enabled.requests[-1]["truck_id"] is None
