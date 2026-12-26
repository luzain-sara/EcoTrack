"""The SMART_BIN hand-off to Member 2's fleet service (against a mock of her behaviour, see tests/bins_fleet_fake.py): sending, durable
retries, restarts, concurrent workers, uncertain outcomes, the lost-response edge case, failures, cancellation and manual approval."""
import json
import logging
import re
from datetime import timedelta
from pathlib import Path

import pytest

from app.fleet.schemas import DispatchRequestCreate
from app.smartbins import clock, dispatcher
from tests.bins_fakes import ADMIN, CITIZEN, DRIVER, api, auto_rearm, bdb, bin_row, tick  # noqa: F401  (fixtures)
from tests.bins_fleet_fake import FLEET_KEY, cycle, enabled, fleet, push, refusal, rows, run, timeout, unit, unreachable, upstream_failure  # noqa: F401

API = "/api/smart-bins"


def triggered(unit, weight=9.5):
    push(unit, weight=weight)
    assert cycle(unit)["state"] == "PENDING_SEND"
    return cycle(unit)


# ================================================================ the first send
def test_the_frozen_payload_is_posted_once_and_the_fleet_identity_is_stored(unit, enabled):
    stored = triggered(unit)["payload"]
    summary = run(unit, enabled)
    assert summary["sent"] == 1 and enabled.calls_of("POST") == [stored]
    done = cycle(unit)
    assert (done["state"], done["fleet_request_id"], done["fleet_status"], done["attempts"]) == ("ACTIVE", "DR-5001", "PENDING_APPROVAL", 1)
    assert done["claim_token"] is None and done["send_uncertain"] is False and done["last_error_code"] is None
    assert (done["payload"]["source"], done["payload"]["source_id"], done["payload"]["reference"]) == ("SMART_BIN", "IND-001", "IND-001-C1")


def test_the_payload_is_exactly_what_member_2s_real_schema_accepts(unit, enabled):
    payload = triggered(unit)["payload"]
    parsed = DispatchRequestCreate.model_validate(payload)
    assert (parsed.source, parsed.source_id, parsed.category, parsed.priority, parsed.estimated_quantity_kg) == ("SMART_BIN", "IND-001", "OVERFLOWING_BIN", "HIGH", 9.5)
    assert set(payload) == {"source", "source_id", "reference", "latitude", "longitude", "category", "priority", "estimated_quantity_kg", "area"}
    assert not any(k in payload for k in ("truck_id", "approved", "capacity", "recommendation_version"))


def test_a_sent_cycle_is_not_posted_again_by_later_passes(unit, enabled):
    triggered(unit)
    run(unit, enabled)
    for _ in range(4):
        run(unit, enabled, advance=61)
    assert len(enabled.calls_of("POST")) == 1 and len(enabled.requests) == 1


def test_nothing_is_ever_approved_or_reserved_and_the_text_says_a_person_must(unit, enabled):
    triggered(unit)
    run(unit, enabled)
    assert not hasattr(enabled, "approve")
    assert {name for name, _ in enabled.calls} == {"POST"}
    view = unit.api.get(f"{API}/IND-001/collection", headers=ADMIN).json()["current"]
    assert view["stage"] == "PENDING_APPROVAL" and "fleet officer must approve" in view["message"] and "nothing is assigned automatically" in view["message"]
    source = "\n".join(p.read_text(encoding="utf-8") for p in Path(dispatcher.__file__).parent.glob("*.py"))
    assert not re.search(r"\.approve\(|/approve[\"'/]|recommend(ed)?_truck_id", source)


def test_no_truck_available_is_a_normal_active_state_not_an_error(unit, enabled):
    enabled.no_truck = True
    triggered(unit)
    run(unit, enabled)
    done = cycle(unit)
    assert (done["state"], done["fleet_status"]) == ("ACTIVE", "NO_TRUCK_AVAILABLE")
    view = unit.api.get(f"{API}/IND-001/collection", headers=ADMIN).json()["current"]
    assert view["stage"] == "NO_TRUCK" and view["waiting_for_truck"] is True and view["error"] is None
    run(unit, enabled, advance=61)
    assert len(enabled.calls_of("POST")) == 1 and cycle(unit)["state"] == "ACTIVE"            # it is read, not re-sent


# ================================================================ the integration is off by default
def test_with_the_integration_off_nothing_is_sent_and_the_cycle_waits(unit, fleet):
    triggered(unit)
    assert dispatcher.run_pass(unit.db, unit.tick.now()) == {"enabled": False}
    assert dispatcher.background_pass() is None and fleet.calls == []
    view = unit.api.get(f"{API}/IND-001/collection", headers=ADMIN).json()
    assert view["integration"]["enabled"] is False
    assert view["current"]["stage"] == "INTEGRATION_OFF" and "switched off" in view["current"]["message"]
    assert cycle(unit)["state"] == "PENDING_SEND" and cycle(unit)["attempts"] == 0


def test_the_integration_is_off_in_the_shipped_defaults():
    from app.smartbins.settings import BinSettings
    defaults = BinSettings(_env_file=None)
    assert defaults.bin_fleet_url == "" and defaults.fleet_member1_key == ""
    assert dispatcher.pass_interval() == 60


def test_a_url_without_a_key_waits_without_burning_attempts(unit, enabled, monkeypatch):
    from app.smartbins.settings import get_bin_settings
    monkeypatch.setattr(get_bin_settings(), "fleet_member1_key", "")
    triggered(unit)
    assert run(unit, enabled)["other"] == 1 or enabled.calls == []
    done = cycle(unit)
    assert enabled.calls == [] and done["attempts"] == 0 and done["last_error_code"] == "FLEET_KEY_MISSING"
    assert done["state"] == "PENDING_SEND" and "FLEET_MEMBER1_KEY" in done["last_error_message"]


def test_telemetry_is_accepted_while_the_fleet_is_down_and_never_calls_it(unit, enabled):
    enabled.fail("POST", unreachable(), times=50)
    for weight in (9.1, 9.3, 9.6):
        push(unit, weight=weight)
    assert enabled.calls == []                                                                 # ingestion never touches the fleet
    assert len(unit.db.rows("smart_bin_readings")) == 3 and len(rows(unit)) == 1
    run(unit, enabled)
    assert len(unit.db.rows("smart_bin_readings")) == 3 and cycle(unit)["state"] == "PENDING_SEND"
    push(unit, weight=9.7)                                                                      # and telemetry still flows
    assert len(unit.db.rows("smart_bin_readings")) == 4


# ================================================================ durable retries
@pytest.mark.parametrize("error_factory, uncertain", [(timeout, True), (unreachable, False), (upstream_failure, True),
                                                       (lambda: refusal(409, "TRY_AGAIN"), False), (lambda: refusal(409, "CONFLICT"), False)])
def test_temporary_failures_are_retried_with_the_same_frozen_payload(unit, enabled, error_factory, uncertain):
    frozen = triggered(unit)["payload"]
    enabled.fail("POST", error_factory(), times=3)
    for step in range(3):
        run(unit, enabled, advance=0 if step == 0 else 901)
        assert cycle(unit)["state"] == "PENDING_SEND" and cycle(unit)["attempts"] == step + 1
    assert cycle(unit)["send_uncertain"] is uncertain
    run(unit, enabled, advance=901)
    assert cycle(unit)["state"] == "ACTIVE" and len(enabled.requests) == 1
    assert all(sent == frozen for sent in enabled.calls_of("POST")) and len(enabled.calls_of("POST")) == 4


def test_retries_wait_30_60_120_seconds_and_never_more_than_15_minutes(unit, enabled):
    triggered(unit)
    enabled.fail("POST", unreachable(), times=20)
    delays = []
    for _ in range(7):
        run(unit, enabled)
        delays.append(int((clock.parse(cycle(unit)["next_attempt_at"]) - unit.tick.now()).total_seconds()))
        unit.tick.advance(delays[-1])
    assert delays == [30, 60, 120, 240, 480, 900, 900]


def test_a_cycle_that_is_not_due_yet_is_left_alone(unit, enabled):
    triggered(unit)
    enabled.fail("POST", unreachable(), times=1)
    run(unit, enabled)
    assert cycle(unit)["attempts"] == 1
    run(unit, enabled, advance=29)
    assert cycle(unit)["attempts"] == 1 and len(enabled.calls_of("POST")) == 1
    run(unit, enabled, advance=2)
    assert cycle(unit)["state"] == "ACTIVE"


def test_the_send_state_survives_a_restart_and_nothing_is_resent_from_memory(unit, enabled):
    frozen = triggered(unit)["payload"]
    enabled.fail("POST", timeout(), times=1)
    run(unit, enabled)
    row_before = dict(cycle(unit))
    # the process dies here: everything in memory is gone; only the database remains
    unit.tick.advance(31)
    summary = dispatcher.run_pass(unit.db, unit.tick.now(), client=enabled)
    assert summary["sent"] == 1 and cycle(unit)["state"] == "ACTIVE"
    assert cycle(unit)["payload"] == frozen == row_before["payload"] and cycle(unit)["cycle_key"] == row_before["cycle_key"]
    assert len(enabled.requests) == 1


def test_after_8_failed_attempts_the_cycle_is_parked_for_an_official_who_can_retry_it(unit, enabled):
    frozen = triggered(unit)["payload"]
    enabled.fail("POST", unreachable(), times=8)
    for _ in range(8):
        run(unit, enabled, advance=901)
    done = cycle(unit)
    assert done["state"] == "FAILED" and done["attempts"] == 8 and done["last_error_code"] == "FLEET_RETRIES_EXHAUSTED" and "8 times" in done["last_error_message"]
    posts = len(enabled.calls_of("POST"))
    run(unit, enabled, advance=3600)
    assert len(enabled.calls_of("POST")) == posts                                              # parked: no more automatic attempts
    view = unit.api.get(f"{API}/IND-001/collection", headers=ADMIN).json()["current"]
    assert view["stage"] == "SEND_FAILED" and view["needs_attention"] and view["can_retry"] and "press Retry" in view["message"]
    response = unit.api.post(f"{API}/IND-001/collection/retry", headers=ADMIN)
    assert response.status_code == 200 and response.json()["fleet"]["request_id"] == "DR-5001" and response.json()["send"]["attempts"] == 1
    assert enabled.calls_of("POST")[-1] == frozen and len(enabled.requests) == 1


# ================================================================ permanent failures
def test_a_refused_key_stops_at_once_with_an_actionable_message_and_no_secret(unit, enabled, caplog):
    triggered(unit)
    enabled.fail("POST", refusal(401, "INVALID_INTEGRATION_KEY"), times=5)
    with caplog.at_level(logging.DEBUG):
        run(unit, enabled)
        run(unit, enabled, advance=3600)
    done = cycle(unit)
    assert done["state"] == "FAILED" and done["attempts"] == 1 and len(enabled.calls_of("POST")) == 1
    assert done["last_error_code"] == "FLEET_AUTH_REJECTED" and "FLEET_MEMBER1_KEY" in done["last_error_message"]
    everything = json.dumps(rows(unit), default=str) + json.dumps(unit.api.get(f"{API}/IND-001/collection", headers=ADMIN).json()) + caplog.text
    assert FLEET_KEY not in everything and "fleet.test" not in everything


def test_a_rejected_payload_is_a_setup_problem_and_is_not_retried(unit, enabled):
    triggered(unit)
    enabled.fail("POST", refusal(422, "VALIDATION_ERROR"), times=5)
    run(unit, enabled)
    run(unit, enabled, advance=3600)
    done = cycle(unit)
    assert done["state"] == "FAILED" and done["last_error_code"] == "FLEET_REJECTED_REQUEST" and len(enabled.calls_of("POST")) == 1
    assert "system administrator" in done["last_error_message"]


def test_an_unknown_refusal_shows_only_its_code_never_the_fleets_free_text(unit, enabled):
    triggered(unit)
    enabled.fail("POST", refusal(409, "WEIRD_RULE", "internal host db.internal:5432 password=hunter2 trace"), times=1)
    run(unit, enabled)
    done = cycle(unit)
    assert done["state"] == "FAILED" and "WEIRD_RULE" in done["last_error_message"]
    assert "hunter2" not in done["last_error_message"] and "db.internal" not in done["last_error_message"]


def test_an_answer_about_another_bin_is_refused_not_adopted(unit, enabled, monkeypatch):
    triggered(unit)
    real = enabled.request_recommendation
    monkeypatch.setattr(enabled, "request_recommendation", lambda payload: {**real(payload), "source_id": "OTHER-9"})
    run(unit, enabled)
    assert cycle(unit)["state"] == "FAILED" and cycle(unit)["fleet_request_id"] is None


def test_an_answer_with_no_usable_request_id_is_uncertain_and_retried(unit, enabled, monkeypatch):
    triggered(unit)
    monkeypatch.setattr(enabled, "request_recommendation", lambda payload: {"status": "OPEN"})
    run(unit, enabled)
    assert cycle(unit)["state"] == "PENDING_SEND" and cycle(unit)["send_uncertain"] is True


# ================================================================ the edge case Member 2's idempotency cannot cover
def test_the_finalized_fleet_replays_a_finished_cycle_but_an_older_one_would_create_a_second_request(unit, enabled):
    """DOCUMENTS THE CONTRACT. Migration 010 replays a finished cycle's own key (the same request, is_new false, never recreated). Before it,
    COLLECTED freed (source, source_id), so a blind second POST of the same payload made a NEW request: the lookup before every uncertain retry
    stays, because it also protects against a fleet that has not been migrated."""
    payload = triggered(unit)["payload"]
    first = enabled.request_recommendation(payload)
    assert enabled.request_recommendation(payload)["request_id"] == first["request_id"] and len(enabled.requests) == 1       # idempotent while active
    enabled.collect(first["request_id"])
    replay = enabled.request_recommendation(payload)
    assert replay["request_id"] == first["request_id"] and replay["is_new"] is False and len(enabled.requests) == 1          # replayed, not recreated
    enabled.requests[0]["reference"] = "IND-001-C0"                                            # an unkeyed or older request: the key is no longer recognised
    assert enabled.request_recommendation(payload)["request_id"] != first["request_id"] and len(enabled.requests) == 2


def test_a_lost_response_then_a_finished_collection_does_not_create_a_second_request(unit, enabled):
    triggered(unit)
    enabled.fail("POST", timeout(), after_effect=True)                                         # the fleet created DR-5001; we never heard
    run(unit, enabled)
    assert cycle(unit)["state"] == "PENDING_SEND" and cycle(unit)["send_uncertain"] is True and cycle(unit)["fleet_request_id"] is None
    assert len(enabled.requests) == 1
    enabled.collect("DR-5001")                                                                  # the truck came and collected before our retry
    summary = run(unit, enabled, advance=31)
    done = cycle(unit)
    assert len(enabled.calls_of("POST")) == 1 and len(enabled.requests) == 1, "a blind retry would have created a second cycle"
    assert ("LIST", "IND-001") in enabled.calls and summary["sent"] == 1
    assert (done["state"], done["fleet_request_id"], done["send_uncertain"]) == ("COLLECTED", "DR-5001", False)
    assert len(rows(unit)) == 1


def test_a_lost_response_with_the_request_still_active_adopts_it_without_a_second_post(unit, enabled):
    triggered(unit)
    enabled.fail("POST", timeout(), after_effect=True)
    run(unit, enabled)
    run(unit, enabled, advance=31)
    assert cycle(unit)["fleet_request_id"] == "DR-5001" and cycle(unit)["state"] == "ACTIVE" and len(enabled.calls_of("POST")) == 1


def test_a_lost_response_then_cancelled_in_the_fleet_closes_the_cycle_as_cancelled(unit, enabled):
    triggered(unit)
    enabled.fail("POST", timeout(), after_effect=True)
    run(unit, enabled)
    enabled.cancel_in_fleet("DR-5001")
    run(unit, enabled, advance=31)
    assert cycle(unit)["state"] == "CANCELLED" and len(enabled.requests) == 1 and len(enabled.calls_of("POST")) == 1


def test_an_older_requests_of_the_same_bin_is_never_mistaken_for_this_cycle(unit, enabled, auto_rearm):
    triggered(unit)
    run(unit, enabled)
    enabled.collect("DR-5001")
    run(unit, enabled, advance=61)
    assert cycle(unit)["state"] == "COLLECTED"
    push(unit, weight=1.0)                                                                       # emptied: re-armed
    push(unit, weight=9.6)
    assert [r["cycle_no"] for r in rows(unit)] == [1, 2]
    enabled.fail("POST", timeout(), after_effect=True)
    run(unit, enabled, advance=1)
    assert cycle(unit)["fleet_request_id"] is None and len(enabled.requests) == 2
    run(unit, enabled, advance=31)
    assert cycle(unit)["fleet_request_id"] == "DR-5002" and cycle(unit)["state"] == "ACTIVE" and rows(unit)[0]["fleet_request_id"] == "DR-5001"


def test_when_the_lookup_itself_fails_nothing_is_posted_blindly(unit, enabled):
    triggered(unit)
    enabled.fail("POST", timeout(), after_effect=True)
    run(unit, enabled)
    enabled.fail("LIST", unreachable(), times=1)
    run(unit, enabled, advance=31)
    assert len(enabled.calls_of("POST")) == 1 and cycle(unit)["state"] == "PENDING_SEND" and cycle(unit)["attempts"] == 2
    run(unit, enabled, advance=61)
    assert cycle(unit)["fleet_request_id"] == "DR-5001" and len(enabled.requests) == 1


def test_a_refused_connection_never_marks_the_outcome_uncertain_so_no_lookup_is_needed(unit, enabled):
    triggered(unit)
    enabled.fail("POST", unreachable(), times=1)
    run(unit, enabled)
    assert cycle(unit)["send_uncertain"] is False
    run(unit, enabled, advance=31)
    assert ("LIST", "IND-001") not in enabled.calls and cycle(unit)["state"] == "ACTIVE"


# ================================================================ several workers
def test_a_second_worker_that_runs_during_a_post_does_not_post_again(unit, enabled):
    triggered(unit)
    seen = []
    enabled.during_post = lambda: seen.append(dispatcher.run_pass(unit.db, unit.tick.now(), client=enabled))
    run(unit, enabled)
    assert seen[0]["busy"] == 1 and seen[0]["sent"] == 0
    assert len(enabled.calls_of("POST")) == 1 and cycle(unit)["state"] == "ACTIVE"


def test_two_workers_holding_the_same_snapshot_only_one_sends(unit, enabled):
    triggered(unit)
    snapshot_a, snapshot_b = dict(cycle(unit)), dict(cycle(unit))
    now = unit.tick.now()
    assert dispatcher.send_one(unit.db, enabled, snapshot_a, now) == "sent"
    assert dispatcher.send_one(unit.db, enabled, snapshot_b, now) == "busy"
    assert len(enabled.calls_of("POST")) == 1 and len(enabled.requests) == 1


def test_a_live_claim_from_another_worker_is_respected_and_a_dead_one_is_taken_over(unit, enabled):
    triggered(unit)
    row = cycle(unit)
    row |= {"claim_token": "11111111-1111-1111-1111-111111111111", "claim_until": clock.iso(unit.tick.now() + timedelta(seconds=30))}
    assert run(unit, enabled)["busy"] == 1 and enabled.calls == []
    unit.tick.advance(31)                                                                         # that worker died: its lease ran out
    assert run(unit, enabled)["sent"] == 1 and cycle(unit)["claim_token"] is None


def test_a_worker_that_crashes_mid_send_leaves_a_retryable_cycle(unit, enabled, monkeypatch):
    triggered(unit)
    monkeypatch.setattr(enabled, "request_recommendation", lambda payload: (_ for _ in ()).throw(RuntimeError("boom")))
    run(unit, enabled)
    done = cycle(unit)
    assert done["state"] == "PENDING_SEND" and done["claim_token"] is None and done["send_uncertain"] is True and done["last_error_code"] == "INTERNAL_ERROR"


# ================================================================ cancellation: only an official, only through the fleet's API
def sent(unit, enabled):
    triggered(unit)
    run(unit, enabled)
    assert cycle(unit)["state"] == "ACTIVE"


def test_an_official_cancels_through_the_fleets_cancel_api(unit, enabled):
    sent(unit, enabled)
    response = unit.api.post(f"{API}/IND-001/collection/cancel", headers=ADMIN, json={"reason": "wrong bin"})
    assert response.status_code == 200 and response.json()["state"] == "CANCELLED" and response.json()["cancel"]["state"] == "DONE"
    assert enabled.calls_of("CANCEL") == [("DR-5001", "wrong bin")] and enabled.requests[0]["status"] == "CANCELLED"
    done = cycle(unit)
    assert done["closed_at"] is not None and done["cancel_reason"] == "wrong bin"
    assert any(a["action"] == "SMART_BIN_COLLECTION_CANCELLED" for a in unit.db.rows("audit_logs"))


def test_a_truck_already_on_its_way_refuses_the_cancellation_and_nothing_changes(unit, enabled):
    sent(unit, enabled)
    enabled.assign("DR-5001")
    enabled.start("DR-5001")
    response = unit.api.post(f"{API}/IND-001/collection/cancel", headers=ADMIN, json={"reason": "changed my mind"})
    assert response.status_code == 409 and response.json()["code"] == "REQUEST_IN_PROGRESS" and "ask a fleet officer" in response.json()["detail"]
    done = cycle(unit)
    assert done["state"] == "ACTIVE" and done["cancel_state"] == "REFUSED" and done["cancel_error_code"] == "REQUEST_IN_PROGRESS"
    assert enabled.requests[0]["status"] == "IN_PROGRESS"                                          # the fleet's assignment and capacity are untouched
    assert unit.api.get(f"{API}/IND-001/collection", headers=ADMIN).json()["current"]["needs_attention"] is True


def test_an_uncertain_cancel_is_reconciled_by_polling(unit, enabled):
    sent(unit, enabled)
    enabled.fail("CANCEL", timeout(), after_effect=True)                                           # it was cancelled; the answer was lost
    response = unit.api.post(f"{API}/IND-001/collection/cancel", headers=ADMIN, json={"reason": "duplicate"})
    assert response.status_code == 504 and response.json()["code"] == "CANCEL_OUTCOME_UNKNOWN"
    assert cycle(unit)["state"] == "ACTIVE" and cycle(unit)["cancel_state"] == "UNCERTAIN"
    run(unit, enabled, advance=1)
    assert cycle(unit)["state"] == "CANCELLED" and cycle(unit)["cancel_state"] == "DONE" and cycle(unit)["closed_at"] is not None


def test_cancelling_something_already_collected_is_refused_and_the_poll_closes_it_as_collected(unit, enabled):
    sent(unit, enabled)
    enabled.collect("DR-5001")
    response = unit.api.post(f"{API}/IND-001/collection/cancel", headers=ADMIN, json={"reason": "late"})
    assert response.status_code == 409 and response.json()["code"] == "REQUEST_ALREADY_COLLECTED"
    run(unit, enabled, advance=1)
    assert cycle(unit)["state"] == "COLLECTED"


def test_a_cancel_that_cannot_reach_the_fleet_changes_nothing_and_can_be_repeated(unit, enabled):
    sent(unit, enabled)
    enabled.fail("CANCEL", unreachable(), times=1)
    response = unit.api.post(f"{API}/IND-001/collection/cancel", headers=ADMIN, json={"reason": "x"})
    assert response.status_code == 502 and cycle(unit)["state"] == "ACTIVE"
    assert unit.api.post(f"{API}/IND-001/collection/cancel", headers=ADMIN, json={"reason": "x"}).status_code == 200


def test_a_request_that_never_reached_the_fleet_is_cancelled_locally(unit, enabled):
    triggered(unit)
    response = unit.api.post(f"{API}/IND-001/collection/cancel", headers=ADMIN, json={"reason": "bin removed"})
    assert response.status_code == 200 and response.json()["state"] == "CANCELLED" and enabled.calls == []


def test_a_cycle_waiting_for_weight_can_be_cancelled(unit, enabled):
    push(unit, fill=95)
    assert cycle(unit)["state"] == "AWAITING_WEIGHT"
    assert unit.api.post(f"{API}/IND-001/collection/cancel", headers=ADMIN, json={"reason": "no load cell"}).status_code == 200
    assert cycle(unit)["state"] == "CANCELLED"


def test_a_cycle_that_is_being_sent_right_now_cannot_be_cancelled_locally(unit, enabled):
    triggered(unit)
    cycle(unit).update(claim_token="11111111-1111-1111-1111-111111111111", claim_until=clock.iso(unit.tick.now() + timedelta(seconds=30)))
    response = unit.api.post(f"{API}/IND-001/collection/cancel", headers=ADMIN, json={"reason": "x"})
    assert response.status_code == 409 and response.json()["code"] == "SEND_IN_PROGRESS" and cycle(unit)["state"] == "PENDING_SEND"


def test_cancelling_after_an_uncertain_send_finds_and_cancels_the_request_in_the_fleet(unit, enabled):
    triggered(unit)
    enabled.fail("POST", timeout(), after_effect=True)
    run(unit, enabled)
    response = unit.api.post(f"{API}/IND-001/collection/cancel", headers=ADMIN, json={"reason": "not needed"})
    assert response.status_code == 200 and enabled.requests[0]["status"] == "CANCELLED", "the request must not be orphaned in the fleet"
    assert cycle(unit)["state"] == "CANCELLED" and cycle(unit)["fleet_request_id"] == "DR-5001"


def test_a_request_that_exists_in_the_fleet_cannot_be_cancelled_while_the_integration_is_off(unit, enabled, monkeypatch):
    sent(unit, enabled)
    from app.smartbins import collection_routes
    monkeypatch.setattr(collection_routes, "get_fleet_client", lambda: None)
    response = unit.api.post(f"{API}/IND-001/collection/cancel", headers=ADMIN, json={"reason": "x"})
    assert response.status_code == 503 and response.json()["code"] == "FLEET_DISABLED" and cycle(unit)["state"] == "ACTIVE"


def test_sensor_readings_never_cancel_anything(unit, enabled):
    sent(unit, enabled)
    for weight in (0.0, 0.5, 1.0):
        push(unit, weight=weight)
    run(unit, enabled, advance=61)
    assert enabled.calls_of("CANCEL") == [] and cycle(unit)["state"] == "ACTIVE" and enabled.requests[0]["status"] == "PENDING_APPROVAL"


def test_after_a_cancellation_the_bin_must_be_seen_empty_before_another_automatic_request(unit, enabled):
    sent(unit, enabled)
    unit.api.post(f"{API}/IND-001/collection/cancel", headers=ADMIN, json={"reason": "x"})
    push(unit, weight=9.8)
    assert len(rows(unit)) == 1                                                                    # still full: no new automatic request
    push(unit, weight=1.0)
    push(unit, weight=9.5)
    assert len(rows(unit)) == 2 and cycle(unit)["cycle_key"] == "IND-001-C2"
    run(unit, enabled)
    assert cycle(unit)["fleet_request_id"] == "DR-5002" and len(enabled.requests) == 2              # 010: a cancelled request is history, never reopened; cycle 2 gets its own
    assert enabled.requests[0]["status"] == "CANCELLED" and enabled.requests[0]["reference"] == "IND-001-C1"


# ================================================================ manual requests by an official
def test_an_official_can_complete_a_waiting_request_once_a_valid_weight_exists(unit, enabled):
    push(unit, fill=95)                                                                             # a fill-only trigger: waiting for a weight
    assert cycle(unit)["state"] == "AWAITING_WEIGHT"
    refused = unit.api.post(f"{API}/IND-001/collection", headers=ADMIN)
    assert refused.status_code == 409 and refused.json()["code"] == "COLLECTION_ALREADY_OPEN" and enabled.calls == []
    push(unit, weight=7.5, fill=95)                                                                 # the weight arrives: the waiting cycle is frozen by telemetry itself
    assert cycle(unit)["state"] == "PENDING_SEND" and cycle(unit)["estimated_kg"] == 7.5 and cycle(unit)["estimate_source"] == "SENSOR_NET_WEIGHT"


def test_a_manual_request_without_any_valid_weight_is_refused_not_invented(unit, enabled):
    push(unit, fill=50)
    response = unit.api.post(f"{API}/IND-001/collection", headers=ADMIN)
    assert response.status_code == 409 and response.json()["code"] == "NO_VALID_WEIGHT" and "Enter the quantity" not in response.json()["detail"]
    assert rows(unit) == [] and enabled.calls == []


def test_a_manual_request_uses_the_sensor_weight_when_it_is_valid(unit, enabled):
    push(unit, weight=4.4)
    response = unit.api.post(f"{API}/IND-001/collection", headers=ADMIN)
    assert response.status_code == 201 and response.json()["estimated_quantity_kg"] == 4.4 and response.json()["estimate_source"] == "SENSOR_NET_WEIGHT"
    assert response.json()["trigger"]["source"] == "MANUAL"


def test_a_manual_request_while_one_is_open_is_refused(unit, enabled):
    sent(unit, enabled)
    response = unit.api.post(f"{API}/IND-001/collection", headers=ADMIN)
    assert response.status_code == 409 and response.json()["code"] == "COLLECTION_ALREADY_OPEN" and len(rows(unit)) == 1


@pytest.mark.parametrize("kg", [0.01, 3, 7.5, 2000, 0, -1, 2000.01, 5000, "7", "x", True])
def test_a_valid_sensor_weight_always_wins_over_a_typed_quantity(unit, enabled, kg):
    """The sensor's measured net weight is the quantity while one exists: a typed value is refused (an invalid one as invalid, a valid one
    as unnecessary), and nothing is created or sent."""
    push(unit, weight=4.4)
    response = unit.api.post(f"{API}/IND-001/collection", headers=ADMIN, json={"measured_quantity_kg": kg, "confirm_measured": True})
    assert response.status_code in (409, 422)
    assert response.json()["code"] == ("SENSOR_WEIGHT_AVAILABLE" if kg in (0.01, 3, 7.5, 2000) else response.json()["code"])
    assert response.json()["code"] in ("SENSOR_WEIGHT_AVAILABLE", "QUANTITY_OUT_OF_RANGE", "QUANTITY_INVALID")
    assert rows(unit) == [] and enabled.calls == []


def test_an_official_can_ask_again_after_a_cancellation_even_though_the_bin_was_not_seen_empty(unit, enabled):
    sent(unit, enabled)
    unit.api.post(f"{API}/IND-001/collection/cancel", headers=ADMIN, json={"reason": "x"})
    push(unit, weight=9.6)
    assert unit.api.post(f"{API}/IND-001/collection", headers=ADMIN).status_code == 201 and len(rows(unit)) == 2


# ================================================================ the admin surface
@pytest.mark.parametrize("method, path", [("get", "/collections"), ("post", "/collections/run"), ("get", "/IND-001/collection"), ("post", "/IND-001/collection"),
                                          ("post", "/IND-001/collection/retry"), ("post", "/IND-001/collection/cancel")])
def test_only_an_admin_can_use_the_collection_routes(unit, method, path):
    for headers, expected in (({}, 401), (CITIZEN, 403), (DRIVER, 403)):
        response = getattr(unit.api, method)(API + path, headers=headers, **({"json": {"reason": "x"}} if path.endswith("cancel") else {}))
        assert response.status_code == expected, (path, headers, response.status_code)


def test_the_listing_shows_open_requests_with_the_ones_needing_attention_first(unit, enabled):
    unit.api.post("/api/smart-bins", headers=ADMIN, json={"bin_id": "IND-002", "label": "Second", "latitude": 12.9, "longitude": 77.6, "capacity_kg": 10, "rated_kg": 20})
    key2 = unit.api.post(f"{API}/IND-002/devices", headers=ADMIN, json={}).json()["device_key"]
    push(unit, weight=9.5)
    unit.tick.advance(30)
    from tests.bins_fakes import reading, send
    send(unit.api, key2, reading("IND-002", weight=None, fill=95, distance=None))
    body = unit.api.get(f"{API}/collections", headers=ADMIN).json()
    assert body["total"] == 2 and body["integration"] == {"enabled": True, "key_configured": True, "max_attempts": 8}
    assert [i["bin_id"] for i in body["items"]] == ["IND-002", "IND-001"]                           # the waiting-for-weight one needs attention
    assert FLEET_KEY not in json.dumps(body)


def test_run_now_sends_and_polls_like_the_scheduler(unit, enabled):
    triggered(unit)
    first = unit.api.post(f"{API}/collections/run", headers=ADMIN).json()
    assert first["sent"] == 1 and cycle(unit)["state"] == "ACTIVE"


def test_the_view_never_contains_the_payload_the_claim_or_a_secret(unit, enabled):
    sent(unit, enabled)
    text = json.dumps(unit.api.get(f"{API}/IND-001/collection", headers=ADMIN).json())
    for forbidden in ("claim_token", "claim_until", "\"payload\"", FLEET_KEY, "X-Integration-Key"):
        assert forbidden not in text


def test_there_is_no_approve_route(unit):
    assert unit.api.post(f"{API}/IND-001/collection/approve", headers=ADMIN).status_code in (404, 405)
