"""FOLLOW_UP_OPEN handling in the SMART_BIN sender, and the official's measured quantity.

PROVISIONAL CONTRACT (Luzain's migration 010 is not finished): the fleet answers HTTP 409 with the structured code FOLLOW_UP_OPEN to the create
call of a NEW collection cycle while an earlier collection of the same bin still has an open descendant request. These tests model exactly
that (a 409 and its code, tests/bins_fleet_fake.py `follow_up_open`) and nothing more: no other code and no other response field is invented.

  1. the code is recognised, and only the code: other 409s keep their own handling;
  2. a held cycle is PENDING_SEND (never FAILED) with its hold stored in the row, so it survives a restart, and is retried on the existing
     backoff schedule, bounded, without using up its attempts;
  3. before every retry of a held cycle the fleet is asked what it holds: a request of this cycle is adopted (COLLECTED and CANCELLED ones
     stay finished, nothing is created twice or reopened), another cycle's request is never adopted or overwritten;
  4. when the hold clears the very same payload and reference are sent; the cycle's identity never changes;
  5. concurrent or stale workers cannot send twice, and a superseded cycle is never posted;
  6. the sender uses no other fleet capability (no DRIVER_ASSISTANCE access);
  7. an official may enter a MEASURED quantity only while no valid sensor weight exists, attributed and audited, never defaulted.
"""
import json
import re
import threading
from pathlib import Path

import pytest

from app.smartbins import clock, cycles, dispatcher
from app.smartbins import collection as rules
from app.smartbins.fleet_client import FleetClient
from app.smartbins.settings import get_bin_settings
from tests.bins_fakes import ADMIN, CITIZEN, DRIVER, api, auto_rearm, bdb, bin_row, tick  # noqa: F401  (fixtures)
from tests.bins_fleet_fake import (FLEET_KEY, FakeFleet, cycle, enabled, fleet, push, refusal, rows, run, timeout, unit,  # noqa: F401
                                   unreachable, upstream_failure)

API = "/api/smart-bins"
HELD = "FLEET_FOLLOW_UP_OPEN"


def calls(fleet):
    return [name for name, _ in fleet.calls]


def held(unit, enabled, weight=9.5):
    """A cycle that has been refused once with FOLLOW_UP_OPEN."""
    enabled.follow_up_open.add("IND-001")
    push(unit, weight=weight)
    assert cycle(unit)["state"] == "PENDING_SEND"
    run(unit, enabled)
    return cycle(unit)


def view(unit):
    return unit.api.get(f"{API}/IND-001/collection", headers=ADMIN).json()["current"]


def fleet_copy(old: FakeFleet, clock_source) -> FakeFleet:
    """A fresh client object talking to the same fleet state (what a restarted backend process sees)."""
    new = FakeFleet(clock_source)
    new.requests, new.seq, new.follow_up_open = old.requests, old.seq, old.follow_up_open
    return new


# ================================================================ 1. only the structured code, only with HTTP 409
def test_follow_up_open_is_recognised_only_as_a_409_with_exactly_that_code():
    assert dispatcher.is_follow_up_open(refusal(409, "FOLLOW_UP_OPEN"))
    for other in (refusal(409, "CONFLICT"), refusal(409, "REQUEST_ALREADY_COLLECTED"), refusal(409, "FOLLOW_UP_OPEN_X"), refusal(409, "SOMETHING_ELSE"),
                  refusal(404, "FOLLOW_UP_OPEN"), refusal(422, "FOLLOW_UP_OPEN"), refusal(409, "INVALID_COORDINATES"), timeout(), unreachable(), upstream_failure()):
        assert not dispatcher.is_follow_up_open(other), other.code


def test_a_409_without_a_structured_code_is_not_a_hold(unit, enabled):
    push(unit, weight=9.5)
    enabled.fail("POST", refusal(409, "x"))                                                      # not a valid code shape: the generic contract refusal
    run(unit, enabled)
    assert cycle(unit)["state"] == "FAILED" and cycle(unit)["last_error_code"] == "FLEET_REJECTED_REQUEST" and cycle(unit)["follow_up_checks"] == 0


@pytest.mark.parametrize("code, state, shown, retried", [
    ("REQUEST_ALREADY_COLLECTED", "FAILED", "FLEET_REFUSED_REQUEST_ALREADY_COLLECTED", False),
    ("REQUEST_IN_PROGRESS", "FAILED", "FLEET_REFUSED_REQUEST_IN_PROGRESS", False),
    ("SOME_NEW_CONFLICT", "FAILED", "FLEET_REFUSED_SOME_NEW_CONFLICT", False),
    ("CONFLICT", "PENDING_SEND", "FLEET_BUSY", True),                                           # the existing retryable 409
])
def test_other_409_conflict_codes_keep_their_own_behaviour(unit, enabled, code, state, shown, retried):
    push(unit, weight=9.5)
    enabled.fail("POST", refusal(409, code))
    run(unit, enabled)
    done = cycle(unit)
    assert (done["state"], done["last_error_code"]) == (state, shown)
    assert done["attempts"] == 1 and done["follow_up_checks"] == 0 and done["follow_up_blocked_since"] is None
    assert (done["next_attempt_at"] is not None) is retried
    assert rules.stage(done, True) != "BLOCKED_BY_FOLLOW_UP"


@pytest.mark.parametrize("status", [404, 422])
def test_the_follow_up_code_on_another_http_status_is_not_a_hold(unit, enabled, status):
    push(unit, weight=9.5)
    enabled.fail("POST", refusal(status, "FOLLOW_UP_OPEN"))
    run(unit, enabled)
    assert cycle(unit)["state"] == "FAILED" and cycle(unit)["follow_up_checks"] == 0 and cycle(unit)["last_error_code"] != HELD


# ================================================================ 2. a temporary, persistent hold
def test_follow_up_open_holds_the_cycle_it_does_not_fail_it(unit, enabled):
    enabled.follow_up_open.add("IND-001")
    push(unit, weight=9.5)
    frozen = dict(cycle(unit)["payload"])
    summary = run(unit, enabled)
    done = cycle(unit)
    assert summary["held"] == 1 and summary["failed"] == 0 and summary["sent"] == 0
    assert done["state"] == "PENDING_SEND" and done["last_error_code"] == HELD == rules.FOLLOW_UP_ERROR_CODE and done["last_http_status"] == 409
    assert done["attempts"] == 0, "a hold must not use up the retries"
    assert done["follow_up_checks"] == 1 and done["follow_up_blocked_since"] is not None and done["send_uncertain"] is False
    assert done["claim_token"] is None and done["claim_until"] is None and done["fleet_request_id"] is None and enabled.requests == []
    assert clock.parse(done["next_attempt_at"]) > unit.tick.now() and done["payload"] == frozen
    assert "will be sent automatically" in done["last_error_message"] and "refused" not in done["last_error_message"].lower()


def test_officials_see_a_blocked_status_in_words_not_a_failure(unit, enabled):
    held(unit, enabled)
    current = view(unit)
    assert current["stage"] == "BLOCKED_BY_FOLLOW_UP" and current["stage_label"] == "Waiting for earlier follow-up work to close"
    assert "follow-up work open" in current["message"] and "nothing needs to be entered again" in current["message"]
    assert current["follow_up"]["blocked"] is True and current["follow_up"]["checks"] == 1 and current["follow_up"]["since"]
    assert current["follow_up"]["next_check_at"] == cycle(unit)["next_attempt_at"] and current["needs_attention"] is False
    assert current["send"]["attempts"] == 0 and current["can_retry"] and current["can_cancel"] and current["waiting_for_truck"] is False
    assert current["error"]["code"] == HELD
    listed = unit.api.get(f"{API}/collections", headers=ADMIN).json()
    assert [i["stage"] for i in listed["items"]] == ["BLOCKED_BY_FOLLOW_UP"]


def test_with_the_integration_switched_off_the_stage_says_so_not_blocked(unit, enabled, monkeypatch):
    held(unit, enabled)
    monkeypatch.setattr(get_bin_settings(), "bin_fleet_url", "")
    assert view(unit)["stage"] == "INTEGRATION_OFF"


def test_the_hold_survives_a_backend_restart_and_is_resumed_from_the_database_alone(unit, enabled, monkeypatch):
    held(unit, enabled)
    persisted = dict(cycle(unit))
    restarted = fleet_copy(enabled, unit.tick)                                                   # a new process: no memory of the first one
    monkeypatch.setattr(dispatcher, "_pass_lock", threading.Lock())
    try:
        assert dispatcher.run_pass(unit.db, unit.tick.now(), client=restarted)["held"] == 0     # not due yet: nothing is asked
        assert restarted.calls == []
        assert dict(cycle(unit)) == persisted
        unit.tick.advance(31)
        assert dispatcher.run_pass(unit.db, unit.tick.now(), client=restarted)["held"] == 1     # due: asked again, still held
        assert calls(restarted) == ["LIST", "POST"] and cycle(unit)["follow_up_checks"] == 2
        assert cycle(unit)["follow_up_blocked_since"] == persisted["follow_up_blocked_since"], "the hold started once"
        restarted.follow_up_open.clear()
        unit.tick.advance(61)
        assert dispatcher.run_pass(unit.db, unit.tick.now(), client=restarted)["sent"] == 1
    finally:
        pass
    assert cycle(unit)["state"] == "ACTIVE" and cycle(unit)["fleet_request_id"] == "DR-5001"


def test_the_retry_delay_follows_the_existing_backoff_and_is_capped(unit, enabled):
    cfg = get_bin_settings()
    base, cap = cfg.bin_dispatch_backoff_base_seconds, cfg.bin_dispatch_backoff_max_seconds
    enabled.follow_up_open.add("IND-001")
    push(unit, weight=9.5)
    seen = []
    for expected_check in range(1, 11):
        run(unit, enabled)
        done = cycle(unit)
        delay = int((clock.parse(done["next_attempt_at"]) - unit.tick.now()).total_seconds())
        seen.append(delay)
        assert done["follow_up_checks"] == expected_check
        unit.tick.advance(delay)
    assert seen == [min(cap, base * 2 ** (n - 1)) for n in range(1, 11)] and max(seen) == cap


def test_a_long_hold_never_exhausts_the_retries_and_never_fails(unit, enabled):
    cfg = get_bin_settings()
    enabled.follow_up_open.add("IND-001")
    push(unit, weight=9.5)
    for _ in range(cfg.bin_dispatch_max_attempts * 3):
        run(unit, enabled)
        unit.tick.advance(cfg.bin_dispatch_backoff_max_seconds)
    done = cycle(unit)
    assert done["state"] == "PENDING_SEND" and done["attempts"] == 0 and done["follow_up_checks"] == cfg.bin_dispatch_max_attempts * 3
    assert len(enabled.calls_of("POST")) == cfg.bin_dispatch_max_attempts * 3 and enabled.requests == []
    enabled.follow_up_open.clear()                                                               # and it still goes out once the hold is over
    run(unit, enabled)
    assert cycle(unit)["state"] == "ACTIVE"


def test_a_hold_does_not_hide_a_later_ordinary_failure_or_count_against_it(unit, enabled):
    held(unit, enabled)
    enabled.follow_up_open.clear()
    enabled.fail("POST", upstream_failure())
    run(unit, enabled, advance=31)
    done = cycle(unit)
    assert done["state"] == "PENDING_SEND" and done["attempts"] == 1 and done["last_error_code"] == "FLEET_UPSTREAM_ERROR"
    assert done["follow_up_checks"] == 1 and rules.stage(done, True) == "RETRYING"


def test_an_officials_retry_asks_at_once_and_stays_held_while_the_fleet_still_says_so(unit, enabled):
    held(unit, enabled)
    response = unit.api.post(f"{API}/IND-001/collection/retry", headers=ADMIN)
    assert response.status_code == 200 and response.json()["stage"] == "BLOCKED_BY_FOLLOW_UP" and response.json()["follow_up"]["checks"] == 2
    assert calls(enabled) == ["POST", "LIST", "POST"] and len(rows(unit)) == 1


# ================================================================ 3. reconcile before retrying
def test_before_every_retry_of_a_held_cycle_the_fleet_is_asked_what_it_already_holds(unit, enabled):
    held(unit, enabled)
    assert calls(enabled) == ["POST"]
    run(unit, enabled, advance=31)
    run(unit, enabled, advance=61)
    assert calls(enabled) == ["POST", "LIST", "POST", "LIST", "POST"]


def test_when_the_hold_clears_the_same_payload_and_reference_are_sent_once(unit, enabled):
    first = held(unit, enabled)
    original = {"id": first["id"], "key": first["cycle_key"], "no": first["cycle_no"], "payload": json.dumps(first["payload"], sort_keys=True)}
    run(unit, enabled, advance=31)
    enabled.follow_up_open.clear()
    summary = run(unit, enabled, advance=61)
    done = cycle(unit)
    assert summary["sent"] == 1 and done["state"] == "ACTIVE" and done["fleet_request_id"] == "DR-5001" and done["last_error_code"] is None
    assert len(rows(unit)) == 1 and len(enabled.requests) == 1 and enabled.requests[0]["reference"] == original["key"] == "IND-001-C1"
    assert {json.dumps(p, sort_keys=True) for p in enabled.calls_of("POST")} == {original["payload"]}, "every POST carried the identical frozen payload"
    assert (done["id"], done["cycle_key"], done["cycle_no"]) == (original["id"], original["key"], original["no"])
    assert done["follow_up_checks"] == 2 and done["follow_up_blocked_since"] == first["follow_up_blocked_since"], "the history of the hold is kept"
    assert view(unit)["stage"] in ("PENDING_APPROVAL", "RECOMMENDING") and view(unit)["follow_up"]["blocked"] is False


def own_request(enabled, unit, status, reference="IND-001-C1", request_id="DR-9200", **extra):
    record = {"request_id": request_id, "source": "SMART_BIN", "source_id": "IND-001", "reference": reference, "status": status,
              "estimated_quantity_kg": 9.5, "created_at": clock.iso(unit.tick.now()), "truck_id": None, "assignment_status": None,
              "cancelled_at": None, **extra}
    enabled.requests.append(record)
    return record


@pytest.mark.parametrize("status, closes_as", [("COLLECTED", "COLLECTED"), ("CANCELLED", "CANCELLED")])
def test_a_request_this_cycle_already_has_in_the_fleet_is_adopted_and_closed_never_created_again_or_reopened(unit, enabled, status, closes_as):
    held(unit, enabled)
    record = own_request(enabled, unit, status, cancelled_at=clock.iso(unit.tick.now()) if status == "CANCELLED" else None)
    enabled.follow_up_open.clear()                                                               # the hold is over, and a blind POST would now succeed
    run(unit, enabled, advance=31)
    done = cycle(unit)
    assert done["state"] == closes_as and done["fleet_request_id"] == "DR-9200" and done["closed_at"] is not None
    assert len(enabled.calls_of("POST")) == 1, "only the refused POST: nothing was posted again"
    assert enabled.requests == [record] and record["status"] == status, "no second request, and the finished one was not reopened"
    assert len(rows(unit)) == 1


def test_a_cycle_that_is_a_finished_request_in_the_fleet_is_never_retried_as_a_new_one_by_an_official_either(unit, enabled):
    held(unit, enabled)
    own_request(enabled, unit, "COLLECTED")
    run(unit, enabled, advance=31)
    assert cycle(unit)["state"] == "COLLECTED"
    assert unit.api.post(f"{API}/IND-001/collection/retry", headers=ADMIN).status_code == 404       # a closed cycle has no open collection to retry
    assert len(enabled.calls_of("POST")) == 1 and len(rows(unit)) == 1


def test_another_cycles_open_request_is_not_adopted_and_not_overwritten_by_a_stale_payload(unit, enabled):
    held(unit, enabled)
    other = own_request(enabled, unit, "OPEN", reference="IND-001-C9", request_id="DR-9300", estimated_quantity_kg=3.0)
    enabled.follow_up_open.clear()                                                               # a POST would now just UPDATE that request
    run(unit, enabled, advance=31)
    done = cycle(unit)
    assert done["state"] == "PENDING_SEND" and done["fleet_request_id"] is None and done["last_error_code"] == "FLEET_OTHER_OPEN_REQUEST"
    assert len(enabled.calls_of("POST")) == 1 and other["estimated_quantity_kg"] == 3.0 and len(enabled.requests) == 1
    other["status"] = "COLLECTED"                                                                # once that one is finished this cycle is sent
    run(unit, enabled, advance=961)
    assert cycle(unit)["state"] == "ACTIVE" and cycle(unit)["fleet_request_id"] == "DR-5001" and len(enabled.requests) == 2


def test_a_finished_request_of_another_cycle_is_history_not_an_obstacle(unit, enabled):
    held(unit, enabled)
    own_request(enabled, unit, "COLLECTED", reference="IND-001-C0", request_id="DR-9100")
    enabled.follow_up_open.clear()
    run(unit, enabled, advance=31)
    assert cycle(unit)["state"] == "ACTIVE" and cycle(unit)["fleet_request_id"] == "DR-5001"


def test_a_lookup_that_fails_after_a_hold_posts_nothing(unit, enabled):
    held(unit, enabled)
    enabled.follow_up_open.clear()
    enabled.fail("LIST", unreachable())
    run(unit, enabled, advance=31)
    assert calls(enabled) == ["POST", "LIST"] and cycle(unit)["state"] == "PENDING_SEND" and cycle(unit)["fleet_request_id"] is None
    run(unit, enabled, advance=61)                                                               # next time the lookup works and the send goes out
    assert cycle(unit)["state"] == "ACTIVE" and len(enabled.calls_of("POST")) == 2


# ================================================================ 4. historical cycles stay historical
def test_a_cancelled_held_cycle_is_never_sent_afterwards(unit, enabled):
    first = held(unit, enabled)
    response = unit.api.post(f"{API}/IND-001/collection/cancel", headers=ADMIN, json={"reason": "no longer needed"})
    assert response.status_code == 200 and cycle(unit)["state"] == "CANCELLED"
    enabled.follow_up_open.clear()
    for advance in (31, 961, 5000):
        run(unit, enabled, advance=advance)
    assert len(enabled.calls_of("POST")) == 1 and enabled.requests == [] and cycle(unit)["state"] == "CANCELLED"
    assert unit.api.post(f"{API}/IND-001/collection/retry", headers=ADMIN).status_code == 404
    assert cycle(unit)["id"] == first["id"] and cycle(unit)["follow_up_checks"] == 1, "its history stays"


def test_a_new_cycle_after_a_cancelled_one_gets_its_own_identity_and_is_not_confused_with_it(unit, enabled):
    held(unit, enabled)
    unit.api.post(f"{API}/IND-001/collection/cancel", headers=ADMIN, json={"reason": "x"})
    push(unit, weight=1.0)                                                                       # the bin is seen empty: re-armed
    enabled.follow_up_open.discard("IND-001")
    push(unit, weight=9.6)
    assert [r["cycle_key"] for r in rows(unit)] == ["IND-001-C1", "IND-001-C2"] and rows(unit)[1]["state"] == "PENDING_SEND"
    run(unit, enabled)
    assert rows(unit)[0]["state"] == "CANCELLED" and rows(unit)[1]["state"] == "ACTIVE" and enabled.requests[0]["reference"] == "IND-001-C2"


def test_a_collected_cycle_is_closed_history_and_cannot_be_sent_again(unit, enabled):
    push(unit, weight=9.5)
    run(unit, enabled)
    enabled.collect("DR-5001")
    run(unit, enabled, advance=61)
    done = dict(cycle(unit))
    assert done["state"] == "COLLECTED"
    dispatcher.send_one(unit.db, enabled, dict(done), unit.tick.now())                           # even a stale worker holding this row can only be told "busy"
    assert len(enabled.calls_of("POST")) == 1 and len(enabled.requests) == 1
    with pytest.raises(Exception):
        cycles.retry_now(unit.db, done, unit.tick.now())


# ================================================================ 5. duplicate and stale workers
def test_a_second_worker_holding_the_stale_row_cannot_ask_again_straight_after_a_hold(unit, enabled):
    enabled.follow_up_open.add("IND-001")
    push(unit, weight=9.5)
    stale_for_a, stale_for_b = dict(cycle(unit)), dict(cycle(unit))
    now = unit.tick.now()
    assert dispatcher.send_one(unit.db, enabled, stale_for_a, now) == "held"
    assert dispatcher.send_one(unit.db, enabled, stale_for_b, now) == "busy"
    assert len(enabled.calls_of("POST")) == 1 and cycle(unit)["follow_up_checks"] == 1


def test_a_worker_arriving_while_another_is_mid_post_is_turned_away(unit, enabled):
    enabled.follow_up_open.add("IND-001")
    push(unit, weight=9.5)
    stale = dict(cycle(unit))
    results = []
    enabled.during_post = lambda: results.append(dispatcher.send_one(unit.db, enabled, dict(stale), unit.tick.now()))
    run(unit, enabled)
    assert results == ["busy"] and len(enabled.calls_of("POST")) == 1 and cycle(unit)["follow_up_checks"] == 1


def test_two_whole_passes_in_a_row_ask_the_fleet_only_once_per_due_time(unit, enabled):
    enabled.follow_up_open.add("IND-001")
    push(unit, weight=9.5)
    first = run(unit, enabled)
    second = run(unit, enabled)
    assert first["held"] == 1 and second["held"] == 0 and len(enabled.calls_of("POST")) == 1


def test_a_cycle_cancelled_or_replaced_while_the_sender_was_looking_is_never_posted(unit, enabled):
    held(unit, enabled)
    enabled.follow_up_open.clear()                                                               # a wrongly sent POST would now succeed
    original_list = enabled.list_requests

    def list_then_lose_the_cycle(source_id):
        result = original_list(source_id)
        now = clock.iso(unit.tick.now())
        cycles.update(unit.db, cycle(unit)["id"], {"state": "CANCELLED", "cancelled_at": now, "closed_at": now, "claim_token": None, "claim_until": None}, {})
        return result

    enabled.list_requests = list_then_lose_the_cycle
    run(unit, enabled, advance=31)
    assert len(enabled.calls_of("POST")) == 1 and enabled.requests == [] and cycle(unit)["state"] == "CANCELLED"


def test_a_cycle_that_lost_its_lease_to_another_worker_during_the_lookup_is_not_posted(unit, enabled):
    held(unit, enabled)
    enabled.follow_up_open.clear()
    original_list = enabled.list_requests

    def list_then_get_taken_over(source_id):
        result = original_list(source_id)
        cycles.update(unit.db, cycle(unit)["id"], {"claim_token": "11111111-1111-1111-1111-111111111111"}, {})
        return result

    enabled.list_requests = list_then_get_taken_over
    run(unit, enabled, advance=31)
    assert len(enabled.calls_of("POST")) == 1 and enabled.requests == []


# ================================================================ 6. no DRIVER_ASSISTANCE access, key stays server-side
def test_the_sender_asks_only_for_smart_bin_requests_of_its_own_bin(monkeypatch):
    client = FleetClient("http://fleet.test", FLEET_KEY, timeout=1)
    seen = []

    class Answer:
        status_code = 200

        def json(self):
            return []

    monkeypatch.setattr(client, "_request", lambda method, url, body: seen.append((method, url)) or Answer())
    client.list_requests("IND-001")
    assert len(seen) == 1 and seen[0][0] == "GET"
    query = dict(part.split("=") for part in seen[0][1].split("?", 1)[1].split("&"))
    assert query["source"] == "SMART_BIN" and query["source_id"] == "IND-001" and "DRIVER" not in seen[0][1] and "parent" not in seen[0][1]


def test_the_client_has_no_call_for_driver_assistance_or_child_requests():
    own = {name for name in vars(FleetClient) if not name.startswith("_")}
    assert own == {"list_requests"}, own                                                         # the only addition to Member 3's client
    assert not [name for name in dir(FleetClient) if re.search(r"child|descend|assist|parent|chain", name, re.I)]
    code = re.sub(r'""".*?"""|#.*', "", Path(dispatcher.__file__).read_text(encoding="utf-8"), flags=re.S)
    assert not re.search(r"client\.(approve|reserve|assign)", code)                              # the inherited approve() is never called here


def test_nothing_in_the_sender_reads_or_names_a_chain_field_or_driver_assistance_request():
    root = Path(dispatcher.__file__).parent
    code = "\n".join(re.sub(r'""".*?"""|#.*', "", p.read_text(encoding="utf-8"), flags=re.S) for p in root.glob("*.py"))
    for forbidden in ("parent_request", "root_request", "chain_", "descendant_", "follow_up_request", "children"):
        assert forbidden not in code, forbidden
    assert not re.search(r"source\s*=\s*DRIVER|\"DRIVER_ASSISTANCE\"|'DRIVER_ASSISTANCE'", code)
    assert "/approve" not in code


def test_a_driver_assistance_item_in_the_list_is_never_adopted_even_with_this_cycles_reference(unit, enabled):
    held(unit, enabled)
    own_request(enabled, unit, "OPEN", request_id="DR-9400")
    enabled.requests[0]["source"] = "DRIVER_ASSISTANCE"                                           # not a SMART_BIN request: the fake lists by source, so inject it directly
    enabled.follow_up_open.clear()
    item = dispatcher._matching_request(type("C", (), {"list_requests": staticmethod(lambda _bin: [dict(enabled.requests[0])])})(), cycle(unit), "IND-001", set())
    assert item is None


def test_the_integration_key_is_never_in_what_officials_see_or_in_the_stored_hold(unit, enabled):
    held(unit, enabled)
    for text in (json.dumps(view(unit)), json.dumps(unit.api.get(f"{API}/collections", headers=ADMIN).json()), json.dumps(dict(cycle(unit)), default=str)):
        assert FLEET_KEY not in text and "X-Integration-Key" not in text
    assert "payload" not in view(unit)


# ================================================================ 7. an official's MEASURED quantity
def waiting(unit):
    push(unit, fill=95)                                                                          # a fill-only trigger: no weight, so it waits
    assert cycle(unit)["state"] == "AWAITING_WEIGHT" and cycle(unit)["estimated_kg"] is None
    return cycle(unit)


def enter(unit, quantity, confirm=True, **extra):
    return unit.api.post(f"{API}/IND-001/collection", headers=ADMIN, json={"measured_quantity_kg": quantity, "confirm_measured": confirm, **extra})


def test_a_waiting_cycle_stays_waiting_nothing_is_substituted(unit, enabled):
    waiting(unit)
    for advance in (31, 600, 3600):
        run(unit, enabled, advance=advance)
    assert cycle(unit)["state"] == "AWAITING_WEIGHT" and cycle(unit)["payload"] is None and enabled.calls == []
    assert view(unit)["can_enter_quantity"] is True and "measured quantity" in view(unit)["message"]


def test_an_official_completes_a_waiting_cycle_with_a_measured_quantity_that_is_attributed_and_audited(unit, enabled):
    waiting(unit)
    response = enter(unit, 12.345, note="  weighed on the depot scale  ")
    assert response.status_code == 201, response.text
    done = cycle(unit)
    assert done["state"] in ("PENDING_SEND", "ACTIVE") and done["estimated_kg"] == 12.35 and done["estimate_source"] == "OFFICIAL"
    assert done["payload"]["estimated_quantity_kg"] == 12.35 and enabled.calls_of("POST")[0]["estimated_quantity_kg"] == 12.35
    assert done["estimate_entered_by"] and done["estimate_entered_at"] and done["estimate_note"] == "weighed on the depot scale"
    body = response.json()
    assert body["estimate_source"] == "OFFICIAL" and body["estimated_quantity_kg"] == 12.35
    assert body["estimate_entry"] == {"entered_by": done["estimate_entered_by"], "entered_at": done["estimate_entered_at"], "note": "weighed on the depot scale"}
    audit = [a for a in unit.db.rows("audit_logs") if a["action"] == "SMART_BIN_COLLECTION_REQUESTED"][-1]
    assert audit["actor_id"] == done["estimate_entered_by"] and audit["details"]["quantity_kg"] == 12.35 and audit["details"]["estimate_source"] == "OFFICIAL"
    assert audit["details"]["outcome"] == "payload_set"
    assert done["payload"]["reference"] == done["cycle_key"] and done["cycle_no"] == 1, "the cycle that was waiting is the one that is sent"
    assert len(rows(unit)) == 1


def test_an_official_can_also_open_a_collection_with_a_measured_quantity_when_the_bin_has_no_valid_weight(unit, enabled):
    push(unit, fill=50)                                                                          # readings without a weight
    refused = unit.api.post(f"{API}/IND-001/collection", headers=ADMIN)
    assert refused.status_code == 409 and refused.json()["code"] == "NO_VALID_WEIGHT" and rows(unit) == [], "no default quantity exists"
    created = enter(unit, 4.5)
    assert created.status_code == 201 and cycle(unit)["estimate_source"] == "OFFICIAL" and cycle(unit)["trigger_source"] == "MANUAL"
    assert cycle(unit)["estimated_kg"] == 4.5 and cycle(unit)["payload"]["priority"] == "HIGH"


@pytest.mark.parametrize("quantity, kept", [(0.01, 0.01), (0.014, 0.01), (0.015, 0.02), (2000, 2000.0), (2000.0, 2000.0), (7, 7.0), (123.456, 123.46)])
def test_the_accepted_range_and_two_decimal_rounding_match_the_fleets(unit, enabled, quantity, kept):
    waiting(unit)
    assert enter(unit, quantity).status_code == 201 and cycle(unit)["estimated_kg"] == kept


@pytest.mark.parametrize("quantity", [0, 0.0, 0.009, 0.005, -1, -0.01, 2000.01, 2001, 120000, "12", "x", "", True, False, [], {}, float("nan"), float("inf")])
def test_a_quantity_outside_the_fleets_range_or_of_the_wrong_type_is_refused_and_changes_nothing(unit, enabled, quantity):
    waiting(unit)
    before = dict(cycle(unit))
    response = unit.api.post(f"{API}/IND-001/collection", headers={**ADMIN, "Content-Type": "application/json"},
                             content=json.dumps({"measured_quantity_kg": quantity, "confirm_measured": True}))        # raw JSON so NaN / Infinity reach the server
    assert response.status_code == 422 and response.json()["code"] in ("QUANTITY_INVALID", "QUANTITY_OUT_OF_RANGE"), response.text
    assert dict(cycle(unit)) == before and enabled.calls == []


def test_the_official_must_say_the_quantity_was_measured(unit, enabled):
    waiting(unit)
    for confirm in (False,):
        response = enter(unit, 5.0, confirm=confirm)
        assert response.status_code == 422 and response.json()["code"] == "MEASUREMENT_CONFIRMATION_REQUIRED"
    assert unit.api.post(f"{API}/IND-001/collection", headers=ADMIN, json={"measured_quantity_kg": 5.0}).status_code == 422
    assert cycle(unit)["state"] == "AWAITING_WEIGHT" and enabled.calls == []


def test_a_valid_sensor_weight_wins_and_the_typed_quantity_is_refused(unit, enabled):
    push(unit, weight=4.4)
    response = enter(unit, 20.0)
    assert response.status_code == 409 and response.json()["code"] == "SENSOR_WEIGHT_AVAILABLE" and rows(unit) == []


def test_a_stale_weight_does_not_count_as_a_sensor_weight(unit, enabled):
    push(unit, weight=4.4)
    window = bin_row(unit.db)["offline_after_seconds"]
    push(unit, fill=50, advance=window + 60)
    response = enter(unit, 6.5)
    assert response.status_code == 201 and cycle(unit)["estimate_source"] == "OFFICIAL" and cycle(unit)["estimated_kg"] == 6.5


def test_a_typed_quantity_does_not_overwrite_a_frozen_payload_and_the_attribution_is_frozen_too(unit, enabled):
    waiting(unit)
    assert enter(unit, 8.0).status_code == 201
    again = enter(unit, 9.0)
    assert again.status_code == 409 and again.json()["code"] == "COLLECTION_ALREADY_OPEN"
    assert cycle(unit)["estimated_kg"] == 8.0 and cycle(unit)["payload"]["estimated_quantity_kg"] == 8.0
    for column, value in (("estimate_source", "SENSOR_NET_WEIGHT"), ("estimate_note", "changed"), ("estimate_entered_at", "2030-01-01T00:00:00+00:00")):
        with pytest.raises(Exception, match="frozen"):
            cycles.update(unit.db, cycle(unit)["id"], {column: value}, {})


def test_a_held_cycle_keeps_the_officials_quantity_and_its_attribution_through_the_whole_hold(unit, enabled):
    enabled.follow_up_open.add("IND-001")
    waiting(unit)
    assert enter(unit, 8.0).status_code == 201
    run(unit, enabled, advance=31)
    run(unit, enabled, advance=61)
    enabled.follow_up_open.clear()
    run(unit, enabled, advance=121)
    done = cycle(unit)
    assert done["state"] == "ACTIVE" and done["estimate_source"] == "OFFICIAL" and enabled.requests[0]["estimated_quantity_kg"] == 8.0
    assert done["estimate_entered_by"] and done["follow_up_checks"] >= 2


def test_only_an_admin_may_enter_a_quantity(unit, enabled):
    waiting(unit)
    for headers, expected in (({}, 401), (CITIZEN, 403), (DRIVER, 403)):
        response = unit.api.post(f"{API}/IND-001/collection", headers=headers, json={"measured_quantity_kg": 5.0, "confirm_measured": True})
        assert response.status_code == expected
    assert cycle(unit)["state"] == "AWAITING_WEIGHT"


def test_the_old_field_name_is_not_a_back_door(unit, enabled):
    waiting(unit)
    response = unit.api.post(f"{API}/IND-001/collection", headers=ADMIN, json={"estimated_quantity_kg": 5.0, "confirm_measured": True})
    assert response.status_code == 422 and cycle(unit)["state"] == "AWAITING_WEIGHT"


def test_a_sensor_weight_arriving_after_a_wait_is_still_labelled_as_the_sensors(unit, enabled):
    waiting(unit)
    push(unit, weight=7.5, fill=95)
    assert cycle(unit)["estimate_source"] == "SENSOR_NET_WEIGHT" and cycle(unit)["estimate_entered_at"] is None and cycle(unit)["estimate_entered_by"] is None
