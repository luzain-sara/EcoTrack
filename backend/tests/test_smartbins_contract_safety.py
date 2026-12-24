"""Contract and safety review of the SMART_BIN hand-off (verification of 711c653). Every test here pins a decision that must hold until
Luzain (Member 2) confirms the open fleet contract questions; nothing here invents an answer to one of them.

  1. a lost create response followed by a finished collection: lookup-before-retry matches ONLY this cycle's reference;
  2. leftover / DRIVER_ASSISTANCE child requests (invisible to this key): no automatic re-arm after COLLECTED without an official's confirmation;
  3. the quantity is the measured net waste weight; only when none exists may an official enter a quantity they measured (see
     tests/test_smartbins_follow_up.py), and nothing is ever defaulted;
  4. priority HIGH at the collection threshold;
  5. concurrent workers and sender leases;
  6. independent sensor failures and safe re-arm.
"""
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.smartbins import clock, cycles, dispatcher
from app.smartbins import collection as rules
from app.smartbins.settings import BinSettings, get_bin_settings
from tests.bins_fakes import ADMIN, CITIZEN, DRIVER, api, auto_rearm, bdb, bin_row, issue_key, reading, register_bin, send, tick  # noqa: F401
from tests.bins_fleet_fake import cycle, enabled, fleet, push, refusal, rows, run, timeout, unit, unreachable, upstream_failure  # noqa: F401

API = "/api/smart-bins"
NOW = clock.parse("2026-03-01T12:00:00+00:00")


def foreign_request(enabled, tick, request_id="DR-9001", reference=None, status="OPEN", source_id="IND-001", ahead=10):
    """A request that appears in the fleet for this bin without this cycle having made it (another cycle, staff, or an older contract)."""
    enabled.requests.append({"request_id": request_id, "source": "SMART_BIN", "source_id": source_id, "reference": reference, "status": status,
                             "estimated_quantity_kg": 3.0, "created_at": clock.iso(tick.now() + timedelta(seconds=ahead)), "truck_id": None,
                             "assignment_status": None, "cancelled_at": None})


def first_cycle_collected(unit, enabled):
    push(unit, weight=9.5)
    run(unit, enabled)
    enabled.collect("DR-5001")
    run(unit, enabled, advance=61)
    assert cycle(unit)["state"] == "COLLECTED"


# ================================================================ 1. a lost create response, then a finished collection, then a retry
def test_the_retry_adopts_this_cycles_own_collected_request_and_never_an_earlier_cycles(unit, enabled, auto_rearm):
    first_cycle_collected(unit, enabled)                                                        # cycle 1 -> DR-5001, COLLECTED (frees the fleet's key)
    push(unit, weight=1.0)
    push(unit, weight=9.6)                                                                      # cycle 2
    enabled.fail("POST", timeout(), after_effect=True)                                          # the fleet creates DR-5002; the answer is lost
    run(unit, enabled, advance=1)
    assert [r["cycle_no"] for r in rows(unit)] == [1, 2] and rows(unit)[1]["fleet_request_id"] is None and rows(unit)[1]["send_uncertain"] is True
    enabled.collect("DR-5002")                                                                  # the truck came before our retry
    run(unit, enabled, advance=31)
    one, two = rows(unit)
    assert (one["fleet_request_id"], two["fleet_request_id"], two["state"]) == ("DR-5001", "DR-5002", "COLLECTED")
    assert len(enabled.calls_of("POST")) == 2 and len(enabled.requests) == 2, "no third request, no duplicate for cycle 2"


def test_an_earlier_cycles_request_is_never_adopted_even_when_it_is_the_only_one_listed(unit, enabled, auto_rearm):
    first_cycle_collected(unit, enabled)
    push(unit, weight=1.0)
    push(unit, weight=9.6)
    enabled.fail("POST", timeout())                                                             # this time the POST did NOT land
    run(unit, enabled, advance=1)
    assert cycle(unit)["send_uncertain"] is True and len(enabled.requests) == 1
    run(unit, enabled, advance=31)                                                              # the lookup lists only DR-5001 (cycle 1, COLLECTED, newer than nothing)
    two = cycle(unit)
    assert two["fleet_request_id"] == "DR-5002" != rows(unit)[0]["fleet_request_id"] and two["state"] == "ACTIVE"
    assert [p["reference"] for p in enabled.calls_of("POST")] == ["IND-001-C1", "IND-001-C2", "IND-001-C2"]


def test_a_request_with_another_cycles_reference_that_an_older_fleet_returns_is_not_tracked_as_ours(unit, enabled, auto_rearm):
    """BEFORE migration 010 Member 2's create was idempotent per (source, source_id) while a request is open, so a POST could answer with a request
    of ANOTHER cycle. The finalized fleet answers ACTIVE_REQUEST_EXISTS instead (next test); this keeps the defence against the old answer."""
    enabled.legacy_idempotency = True
    push(unit, weight=9.5)
    run(unit, enabled)
    assert cycle(unit)["fleet_request_id"] == "DR-5001"
    one = rows(unit)[0]
    one.update(state="COLLECTED", closed_at=clock.iso(unit.tick.now()), collected_at=clock.iso(unit.tick.now()), rearmed_at=clock.iso(unit.tick.now()))
    push(unit, weight=9.6)                                                                      # cycle 2, while the fleet still holds DR-5001 open
    run(unit, enabled)
    two = rows(unit)[1]
    assert two["fleet_request_id"] is None and two["state"] == "PENDING_SEND" and two["last_error_code"] == "FLEET_OTHER_OPEN_REQUEST"
    assert one["fleet_request_id"] == "DR-5001" and "another collection" in two["last_error_message"]
    enabled.collect("DR-5001")                                                                  # once that request is finished the next attempt creates cycle 2's own
    run(unit, enabled, advance=31)
    assert rows(unit)[1]["fleet_request_id"] == "DR-5002" and rows(unit)[1]["state"] == "ACTIVE"


def test_the_finalized_fleet_refuses_a_second_live_request_and_it_is_parked_untouched_until_an_official_retries(unit, enabled, auto_rearm):
    """ACTIVE_REQUEST_EXISTS: cycle 2's create while the fleet still holds cycle 1's request open. Nothing is adopted, overwritten or cancelled, the
    cycle is parked FAILED with a dedicated code (no automatic retry), the message names the other request, and an official's Retry later sends the
    very same frozen payload."""
    push(unit, weight=9.5)
    run(unit, enabled)
    one = rows(unit)[0]
    one.update(state="COLLECTED", closed_at=clock.iso(unit.tick.now()), collected_at=clock.iso(unit.tick.now()), rearmed_at=clock.iso(unit.tick.now()))
    push(unit, weight=9.6)
    frozen = dict(rows(unit)[1]["payload"])
    run(unit, enabled)
    two = rows(unit)[1]
    assert two["state"] == "FAILED" and two["last_error_code"] == "FLEET_ACTIVE_REQUEST_EXISTS" and two["fleet_request_id"] is None
    assert "DR-5001" in two["last_error_message"] and "earlier collection" in two["last_error_message"] and two["attempts"] == 1
    assert len(enabled.requests) == 1 and enabled.requests[0]["reference"] == "IND-001-C1" and enabled.requests[0]["status"] == "PENDING_APPROVAL"
    assert not enabled.calls_of("CANCEL")
    posts = len(enabled.calls_of("POST"))
    run(unit, enabled, advance=3600)
    assert len(enabled.calls_of("POST")) == posts, "a parked cycle is never retried automatically"
    enabled.collect("DR-5001")
    assert unit.api.post(f"{API}/IND-001/collection/retry", headers=ADMIN).status_code == 200
    two = rows(unit)[1]
    assert two["fleet_request_id"] == "DR-5002" and two["state"] == "ACTIVE" and two["payload"] == frozen


def test_an_open_request_carrying_another_cycles_reference_is_neither_adopted_nor_overwritten_by_this_cycles_post(unit, enabled):
    """Not in this bin's history (so only the reference can tell): the lookup does not adopt it, and because the fleet's create is idempotent per
    bin (a POST would UPDATE that open request with this cycle's payload) no POST is made at all. Nothing is tracked, duplicated or overwritten."""
    push(unit, weight=9.5)
    enabled.fail("POST", timeout())
    run(unit, enabled)
    foreign_request(enabled, unit.tick, request_id="DR-9100", reference="IND-001-C7", status="OPEN", ahead=-5)
    run(unit, enabled, advance=31)
    assert cycle(unit)["fleet_request_id"] is None and cycle(unit)["state"] == "PENDING_SEND"
    assert cycle(unit)["last_error_code"] == "FLEET_OTHER_OPEN_REQUEST" and len(enabled.calls_of("POST")) == 1 and len(enabled.requests) == 1
    assert enabled.requests[0]["estimated_quantity_kg"] == 3.0                                  # the other cycle's request was not updated by our payload


def test_a_failed_lookup_never_leads_to_a_blind_second_post(unit, enabled):
    push(unit, weight=9.5)
    enabled.fail("POST", timeout(), after_effect=True)
    run(unit, enabled)
    for failure in (unreachable(), timeout(), upstream_failure()):
        enabled.fail("LIST", failure)
        run(unit, enabled, advance=901)
        assert len(enabled.calls_of("POST")) == 1 and cycle(unit)["state"] == "PENDING_SEND" and cycle(unit)["send_uncertain"] is True
    run(unit, enabled, advance=901)
    assert cycle(unit)["fleet_request_id"] == "DR-5001" and len(enabled.requests) == 1 and len(enabled.calls_of("POST")) == 1


def test_an_open_request_with_no_reference_is_another_collection_and_blocks_the_post(unit, enabled):
    """Under the finalized contract this key's create ALWAYS carries the cycle key, so an unreferenced open request is somebody else's (staff,
    an older contract): it is never adopted, and no create is sent into a bin that holds it."""
    push(unit, weight=9.5)
    enabled.fail("POST", timeout())                                                             # nothing was created
    run(unit, enabled)
    foreign_request(enabled, unit.tick, reference=None)
    run(unit, enabled, advance=31)
    assert len(enabled.calls_of("POST")) == 1 and cycle(unit)["state"] == "PENDING_SEND"
    assert cycle(unit)["last_error_code"] == "FLEET_OTHER_OPEN_REQUEST" and cycle(unit)["fleet_request_id"] is None


def test_a_listed_request_that_cannot_even_be_placed_blocks_the_retry_instead_of_being_guessed(unit, enabled):
    push(unit, weight=9.5)
    enabled.fail("POST", timeout())
    run(unit, enabled)
    enabled.requests.append({"request_id": "DR-9400", "source": "SMART_BIN", "source_id": None, "reference": None, "status": "OPEN",
                             "estimated_quantity_kg": 3.0, "created_at": clock.iso(unit.tick.now()), "truck_id": None, "assignment_status": None, "cancelled_at": None})
    enabled.requests[-1]["source_id"] = "IND-001"
    real = enabled.list_page
    enabled.list_page = lambda source_id, limit=50, offset=0: [{**r, "source_id": None} if r["request_id"] == "DR-9400" else r for r in real(source_id, limit, offset)]
    run(unit, enabled, advance=31)
    assert len(enabled.calls_of("POST")) == 1 and cycle(unit)["state"] == "PENDING_SEND"
    assert cycle(unit)["last_error_code"] == "FLEET_LOOKUP_UNDECIDABLE" and cycle(unit)["fleet_request_id"] is None


def test_an_undecidable_lookup_still_finds_this_cycles_own_request_listed_further_down(unit, enabled):
    push(unit, weight=9.5)
    enabled.fail("POST", timeout(), after_effect=True)
    run(unit, enabled)
    foreign_request(enabled, unit.tick, reference=None)
    run(unit, enabled, advance=31)
    assert cycle(unit)["fleet_request_id"] == "DR-5001" and len(enabled.calls_of("POST")) == 1


def test_a_request_older_than_the_cycles_payload_cannot_be_its_create_and_is_ignored(unit, enabled):
    foreign_request(enabled, unit.tick, request_id="DR-8000", reference=None, status="COLLECTED", ahead=-3600)     # an hour before the cycle existed
    push(unit, weight=9.5)
    enabled.fail("POST", timeout())
    run(unit, enabled)
    run(unit, enabled, advance=31)
    assert cycle(unit)["state"] == "ACTIVE" and cycle(unit)["fleet_request_id"] != "DR-8000" and len(enabled.calls_of("POST")) == 2


def test_cancelling_after_an_uncertain_send_looks_for_this_cycles_request_by_reference_too(unit, enabled, auto_rearm):
    first_cycle_collected(unit, enabled)
    push(unit, weight=1.0)
    push(unit, weight=9.6)
    enabled.fail("POST", timeout(), after_effect=True)
    run(unit, enabled, advance=1)
    response = unit.api.post(f"{API}/IND-001/collection/cancel", headers=ADMIN, json={"reason": "wrong bin"})
    assert response.status_code == 200 and response.json()["state"] == "CANCELLED"
    assert ("CANCEL", ("DR-5002", "wrong bin")) in enabled.calls
    assert enabled.requests[0]["status"] == "COLLECTED" and enabled.requests[1]["status"] == "CANCELLED"


# ================================================================ 2. leftover / DRIVER_ASSISTANCE children: no automatic re-arm after COLLECTED
def test_by_default_a_collected_bin_is_not_rearmed_even_when_it_reads_empty(unit, enabled):
    assert get_bin_settings().bin_auto_rearm_after_collected is False
    first_cycle_collected(unit, enabled)
    for weight in (1.0, 0.5, 9.5, 9.9, 1.0):
        push(unit, weight=weight)
    assert len(rows(unit)) == 1 and rows(unit)[0]["rearmed_at"] is None and len(enabled.requests) == 1
    shown = unit.api.get(f"{API}/IND-001/collection", headers=ADMIN).json()["current"]
    assert shown["stage"] == "COLLECTED" and shown["rearm"]["held"] is True and shown["needs_attention"] is True
    assert shown["leftover_status"] == "NONE" and "driver-assistance" in shown["message"]


def test_the_listing_shows_a_collected_bin_that_waits_for_confirmation(unit, enabled):
    first_cycle_collected(unit, enabled)
    body = unit.api.get(f"{API}/collections", headers=ADMIN).json()
    assert [(i["bin_id"], i["stage"], i["rearm"]["held"]) for i in body["items"]] == [("IND-001", "COLLECTED", True)]


def test_an_official_confirmation_rearms_the_bin_only_with_the_sensors_below_the_rearm_level(unit, enabled):
    first_cycle_collected(unit, enabled)
    url = f"{API}/IND-001/collection/rearm"
    assert unit.api.post(url, headers=ADMIN, json={}).status_code == 422                        # no confirmation given
    unconfirmed = unit.api.post(url, headers=ADMIN, json={"confirm_no_related_work": False})
    assert unconfirmed.status_code == 422 and unconfirmed.json()["code"] == "CONFIRMATION_REQUIRED"
    push(unit, weight=9.6)                                                                      # the bin still reads full: confirming does not override the sensors
    blocked = unit.api.post(url, headers=ADMIN, json={"confirm_no_related_work": True})
    assert blocked.status_code == 409 and blocked.json()["code"] == "BIN_NOT_BELOW_REARM_LEVEL" and rows(unit)[0]["rearmed_at"] is None
    push(unit, weight=1.0)
    assert rows(unit)[0]["rearmed_at"] is None, "reading empty is not enough on its own"
    done = unit.api.post(url, headers=ADMIN, json={"confirm_no_related_work": True})
    assert done.status_code == 200 and done.json()["rearm"]["held"] is False and rows(unit)[0]["rearmed_at"] is not None
    assert unit.api.post(url, headers=ADMIN, json={"confirm_no_related_work": True}).json()["code"] == "ALREADY_REARMED"
    push(unit, weight=8.9)
    assert len(rows(unit)) == 1
    push(unit, weight=9.0)
    assert [r["cycle_no"] for r in rows(unit)] == [1, 2] and rows(unit)[1]["state"] == "PENDING_SEND"


def test_the_confirmation_needs_a_collected_cycle_and_no_open_one(unit, enabled):
    url = f"{API}/IND-001/collection/rearm"
    assert unit.api.post(url, headers=ADMIN, json={"confirm_no_related_work": True}).json()["code"] == "NOTHING_TO_REARM"
    push(unit, weight=9.5)
    assert unit.api.post(url, headers=ADMIN, json={"confirm_no_related_work": True}).json()["code"] == "COLLECTION_OPEN"
    run(unit, enabled)
    unit.api.post(f"{API}/IND-001/collection/cancel", headers=ADMIN, json={"reason": "wrong bin"})
    assert unit.api.post(url, headers=ADMIN, json={"confirm_no_related_work": True}).json()["code"] == "NOT_WAITING_FOR_CONFIRMATION"


def test_a_cancelled_request_has_no_leftover_so_it_still_rearms_by_itself(unit, enabled):
    push(unit, weight=9.5)
    run(unit, enabled)
    unit.api.post(f"{API}/IND-001/collection/cancel", headers=ADMIN, json={"reason": "wrong bin"})
    assert rows(unit)[0]["state"] == "CANCELLED" and rows(unit)[0]["rearmed_at"] is None
    push(unit, weight=1.0)
    assert rows(unit)[0]["rearmed_at"] is not None


def test_the_automatic_rearm_can_be_switched_on_once_the_fleet_confirms_what_collected_means(unit, enabled, auto_rearm):
    first_cycle_collected(unit, enabled)
    push(unit, weight=1.0)
    assert rows(unit)[0]["rearmed_at"] is not None
    assert unit.api.get(f"{API}/IND-001/collection", headers=ADMIN).json()["current"] is None
    assert BinSettings(_env_file=None).bin_auto_rearm_after_collected is False                 # and it is off in the shipped defaults


def test_a_manual_request_is_still_possible_while_the_automatic_rearm_is_held(unit, enabled):
    first_cycle_collected(unit, enabled)
    push(unit, weight=4.0)
    response = unit.api.post(f"{API}/IND-001/collection", headers=ADMIN)
    assert response.status_code == 201 and response.json()["cycle_no"] == 2 and response.json()["trigger"]["source"] == "MANUAL"


def test_nothing_creates_the_leftover_or_assistance_requests_or_looks_for_them(unit, enabled):
    first_cycle_collected(unit, enabled)
    source = "\n".join(p.read_text(encoding="utf-8") for p in Path(dispatcher.__file__).parent.glob("*.py"))
    import re
    assert not re.search(r"\.approve\(|/approve[\"'/]|/assist|\.assist", source, re.I)                 # no approval, no assistance call, anywhere
    assert {name for name, _ in enabled.calls} <= {"POST", "GET", "LIST"}                       # never a cancel, never an approval, never an assistance call


def test_only_an_admin_can_confirm_a_rearm(unit):
    for headers, expected in (({}, 401), (CITIZEN, 403), (DRIVER, 403)):
        assert unit.api.post(f"{API}/IND-001/collection/rearm", headers=headers, json={"confirm_no_related_work": True}).status_code == expected


# ================================================================ 3. the quantity is the measured net weight
def test_the_official_source_is_written_by_exactly_one_attributed_code_path_and_no_default_quantity_exists():
    root = Path(dispatcher.__file__).parent
    files = {p.name: p.read_text(encoding="utf-8") for p in root.glob("*.py")}
    assert [name for name, text in files.items() if '"OFFICIAL"' in text and name != "collection_routes.py"] == ["cycles.py"]
    source = "\n".join(files.values())
    for forbidden in ("DEFAULT_QUANTITY", "default_kg", "default_quantity", "fallback_kg"):
        assert forbidden not in source, forbidden
    import re
    assert not re.search(r"(?i)(quantity|kg|estimate)[^\n]{0,40}\b120\b|\b120\b[^\n]{0,40}(quantity|\bkg\b|estimate)", source)   # the fleet's old 120 kg default
    assert rules.estimate_kg(0.004) is None and rules.estimate_kg(0.005) == 0.01 and rules.estimate_kg(2000.0) == 2000.0 and rules.estimate_kg(2000.01) is None


def test_every_automatic_and_manual_cycle_carries_the_sensors_net_weight_as_its_source(unit, enabled, auto_rearm):
    push(unit, fill=95)                                                                         # fill-only: waits
    assert cycle(unit)["estimate_source"] is None and cycle(unit)["estimated_kg"] is None
    push(unit, weight=7.25, fill=95)
    assert (cycle(unit)["estimate_source"], cycle(unit)["estimated_kg"]) == ("SENSOR_NET_WEIGHT", 7.25)
    unit.api.post(f"{API}/IND-001/collection/cancel", headers=ADMIN, json={"reason": "x"})
    push(unit, weight=4.4)
    manual = unit.api.post(f"{API}/IND-001/collection", headers=ADMIN)
    assert manual.status_code == 201 and (manual.json()["estimate_source"], manual.json()["estimated_quantity_kg"]) == ("SENSOR_NET_WEIGHT", 4.4)


def test_a_stale_weight_is_not_a_quantity_for_a_manual_request(unit, enabled):
    push(unit, weight=4.4)
    window = bin_row(unit.db)["offline_after_seconds"]
    push(unit, fill=50, advance=window + 60)                                                    # the weight reading is now older than the offline window
    response = unit.api.post(f"{API}/IND-001/collection", headers=ADMIN)
    assert response.status_code == 409 and response.json()["code"] == "NO_VALID_WEIGHT" and rows(unit) == []


# ================================================================ 4. priority
def test_every_request_is_sent_with_priority_high_at_the_collection_threshold_not_medium(unit, enabled, auto_rearm):
    push(unit, weight=9.0)                                                                      # exactly 90 %: the threshold
    run(unit, enabled)
    assert enabled.calls_of("POST")[0]["priority"] == "HIGH"
    unit.api.post(f"{API}/IND-001/collection/cancel", headers=ADMIN, json={"reason": "x"})
    push(unit, weight=1.0)
    window = bin_row(unit.db)["offline_after_seconds"]
    push(unit, fill=91, advance=window + 30)                                                    # fill-only trigger (the weight is stale): frozen later, when a weight arrives
    assert cycle(unit)["state"] == "AWAITING_WEIGHT"
    push(unit, weight=5.0, fill=91)
    run(unit, enabled)
    assert enabled.calls_of("POST")[-1]["priority"] == "HIGH" and {p["priority"] for p in enabled.calls_of("POST")} == {"HIGH"}


def test_a_manual_request_is_also_sent_as_high(unit, enabled):
    push(unit, weight=3.0)
    unit.api.post(f"{API}/IND-001/collection", headers=ADMIN)
    assert enabled.calls_of("POST")[0]["priority"] == "HIGH"


def test_no_medium_priority_remains_in_the_dispatch_code():
    root = Path(dispatcher.__file__).parent
    assert "MEDIUM" not in "\n".join(p.read_text(encoding="utf-8") for p in root.glob("*.py"))


# ================================================================ 5. concurrent workers and sender leases
def test_a_worker_holding_a_stale_batch_row_cannot_send_again_after_another_workers_failed_attempt(unit, enabled):
    push(unit, weight=9.5)
    stale = dict(cycle(unit))                                                                   # both workers selected this row in their batch
    enabled.fail("POST", unreachable())
    assert dispatcher.send_one(unit.db, enabled, dict(stale), unit.tick.now()) == "retry"       # worker A: failed, backoff scheduled
    assert cycle(unit)["attempts"] == 1 and len(enabled.calls_of("POST")) == 1
    assert dispatcher.send_one(unit.db, enabled, dict(stale), unit.tick.now()) == "busy"        # worker B, stale row: refused, backoff respected
    assert len(enabled.calls_of("POST")) == 1 and cycle(unit)["attempts"] == 1


def test_two_workers_cannot_both_send_one_cycle(unit, enabled):
    push(unit, weight=9.5)
    row = dict(cycle(unit))
    results = []

    def other_worker():
        results.append(dispatcher.send_one(unit.db, enabled, dict(row), unit.tick.now()))

    enabled.during_post = other_worker                                                          # worker B arrives while worker A's POST is in flight
    assert dispatcher.send_one(unit.db, enabled, dict(row), unit.tick.now()) == "sent"
    assert results == ["busy"] and len(enabled.calls_of("POST")) == 1 and cycle(unit)["state"] == "ACTIVE"


def test_an_expired_lease_is_taken_over_and_the_old_holder_cannot_overwrite(unit, enabled):
    push(unit, weight=9.5)
    dead, third = "11111111-1111-1111-1111-111111111111", "33333333-3333-3333-3333-333333333333"
    cycle(unit).update(claim_token=dead, claim_until=clock.iso(unit.tick.now() - timedelta(seconds=1)))     # a crashed worker's lease, expired
    enabled.during_post = lambda: cycle(unit).update(claim_token=third, claim_until=clock.iso(unit.tick.now() + timedelta(seconds=120)))
    outcome = dispatcher.send_one(unit.db, enabled, dict(cycle(unit)), unit.tick.now())                      # takes the dead lease over, then loses it mid-POST
    assert outcome == "lost_claim"
    assert cycle(unit)["state"] == "PENDING_SEND" and cycle(unit)["fleet_request_id"] is None and cycle(unit)["claim_token"] == third, \
        "the holder that lost its claim wrote nothing"


def test_the_lease_is_longer_than_a_lookup_plus_a_post_at_their_worst():
    cfg = BinSettings(_env_file=None)
    assert cfg.worst_call_seconds() == 35 and cfg.claim_seconds() >= 2 * cfg.worst_call_seconds() + 15
    short = BinSettings(_env_file=None, bin_dispatch_claim_seconds=5)
    assert short.claim_seconds() == 85 and BinSettings(_env_file=None, bin_dispatch_claim_seconds=600).claim_seconds() == 600
    slow = BinSettings(_env_file=None, bin_dispatch_timeout_seconds=30)
    assert slow.claim_seconds() >= 2 * slow.worst_call_seconds() + 15


def test_a_send_that_used_up_its_lease_in_the_lookup_does_not_post(unit, enabled, monkeypatch):
    push(unit, weight=9.5)
    enabled.fail("POST", timeout())
    run(unit, enabled)                                                                          # uncertain: the next send does a lookup first
    readings = iter([0.0, 500.0, 500.0, 500.0])
    monkeypatch.setattr(dispatcher, "time", SimpleNamespace(monotonic=lambda: next(readings)))
    run(unit, enabled, advance=31)
    assert len(enabled.calls_of("POST")) == 1 and cycle(unit)["state"] == "PENDING_SEND" and cycle(unit)["last_error_code"] == "FLEET_SLOW"


def test_a_pass_stamps_every_lease_with_the_real_time_not_the_time_the_pass_began(unit, enabled, monkeypatch):
    unit.api.post("/api/smart-bins", headers=ADMIN, json={"bin_id": "IND-002", "label": "Second", "latitude": 12.9, "longitude": 77.6, "capacity_kg": 10, "rated_kg": 20})
    key2 = unit.api.post(f"{API}/IND-002/devices", headers=ADMIN, json={}).json()["device_key"]
    push(unit, weight=9.5)
    unit.tick.advance(30)
    assert send(unit.api, key2, reading("IND-002", weight=9.5, fill=None, distance=None)).status_code == 201
    real = {"t": unit.tick.now() + timedelta(seconds=60)}

    def slow_clock():
        real["t"] += timedelta(seconds=100)                                                     # every look at the clock is 100 s later
        return real["t"]

    monkeypatch.setattr(clock, "now", slow_clock)
    dispatcher.run_pass(unit.db, None, client=enabled)
    attempts = [clock.parse(r["last_attempt_at"]) for r in rows(unit)]
    assert len(attempts) == 2 and attempts[1] - attempts[0] >= timedelta(seconds=100), attempts


def test_a_worker_that_lost_the_poll_race_writes_nothing(unit, enabled):
    push(unit, weight=9.5)
    run(unit, enabled)
    stale = dict(cycle(unit))
    enabled.assign("DR-5001")
    assert dispatcher.poll_one(unit.db, enabled, dict(stale), unit.tick.now() + timedelta(seconds=61)) == "polled"
    enabled.collect("DR-5001")
    assert dispatcher.poll_one(unit.db, enabled, dict(stale), unit.tick.now() + timedelta(seconds=122)) == "lost"
    assert cycle(unit)["state"] == "ACTIVE" and cycle(unit)["fleet_status"] == "ASSIGNED"


def test_a_cycle_cancelled_locally_cannot_be_overwritten_by_a_late_sender(unit, enabled):
    push(unit, weight=9.5)
    row = dict(cycle(unit))
    enabled.during_post = lambda: cycle(unit).update(state="CANCELLED", closed_at=clock.iso(unit.tick.now()), cancelled_at=clock.iso(unit.tick.now()),
                                                     claim_token=None, claim_until=None)
    assert dispatcher.send_one(unit.db, enabled, dict(row), unit.tick.now()) == "orphaned"
    # `cancel_locally` refuses while a lease is live, so this needs an expired lease. The request the late POST created is NOT left behind: it is
    # recorded on the cancelled cycle and cancelled through the fleet's own (guarded) cancel API; the cycle itself stays CANCELLED and unchanged.
    assert cycle(unit)["state"] == "CANCELLED" and len(enabled.requests) == 1
    assert cycle(unit)["fleet_request_id"] == "DR-5001" and enabled.requests[0]["status"] == "CANCELLED" and len(enabled.calls_of("CANCEL")) == 1
    assert cycle(unit)["cancel_state"] == "DONE" and cycle(unit)["last_error_code"] is None


# ================================================================ 6. independent sensor failures and safe re-arm
def fresh(weight=None, fill=None, *, weight_age=0, fill_age=0, capacity=10.0):
    return {"bin_id": "X", "offline_after_seconds": 120, "capacity_kg": capacity, "collect_weight_percent": 90, "collect_fill_percent": 90,
            "rearm_weight_percent": 70, "rearm_fill_percent": 70,
            "last_weight_kg": weight, "last_weight_at": clock.iso(NOW - timedelta(seconds=weight_age)) if weight is not None else None,
            "last_fill_percent": fill, "last_fill_at": clock.iso(NOW - timedelta(seconds=fill_age)) if fill is not None else None}


@pytest.mark.parametrize("trigger, row, expected", [
    ("WEIGHT", fresh(weight=1.0, fill=10), True),
    ("WEIGHT", fresh(fill=10), False),                                                          # the load cell that said full is silent: the fill sensor cannot stand in
    ("WEIGHT", fresh(weight=1.0, fill=10, weight_age=500), False),                              # ... or stale
    ("WEIGHT", fresh(weight=1.0), True),
    ("FILL", fresh(weight=1.0), False),                                                         # the ultrasonic sensor that said full is silent: the load cell cannot stand in
    ("FILL", fresh(weight=1.0, fill=10, fill_age=500), False),
    ("FILL", fresh(fill=10), True),
    ("WEIGHT_AND_FILL", fresh(weight=1.0), False),
    ("WEIGHT_AND_FILL", fresh(fill=10), False),
    ("WEIGHT_AND_FILL", fresh(weight=1.0, fill=10), True),
    ("WEIGHT_AND_FILL", fresh(weight=1.0, fill=75), False),                                     # a judgeable signal still above its level always blocks
    ("WEIGHT", fresh(weight=1.0, fill=95), False),
    ("FILL", fresh(weight=9.0, fill=10), False),
    ("MANUAL", fresh(weight=1.0), True), ("MANUAL", fresh(fill=10), True), ("MANUAL", fresh(), False), ("MANUAL", fresh(weight=1.0, fill=95), False),
    (None, fresh(weight=1.0), True), (None, fresh(), False),
    ("WEIGHT", fresh(weight=1.0, capacity=None), False),                                        # no capacity_kg: the weight cannot be judged, so it cannot re-arm
])
def test_rearm_needs_the_sensors_that_triggered_the_cycle_to_read_low(trigger, row, expected):
    assert rules.rearmed(row, NOW, trigger) is expected


def test_a_dead_load_cell_cannot_rearm_a_weight_triggered_bin_through_the_fill_sensor(unit, enabled, auto_rearm):
    push(unit, weight=9.5)
    run(unit, enabled)
    enabled.collect("DR-5001")
    run(unit, enabled, advance=61)
    window = bin_row(unit.db)["offline_after_seconds"]
    push(unit, fill=10, advance=window + 30)                                                    # only the ultrasonic sensor reports, and it says empty
    push(unit, fill=10)
    assert rows(unit)[0]["rearmed_at"] is None and len(rows(unit)) == 1
    push(unit, weight=1.0, fill=10)                                                             # the load cell returns and agrees
    assert rows(unit)[0]["rearmed_at"] is not None


def test_a_weight_sensor_failure_does_not_stop_the_fill_sensor_from_triggering(unit, enabled):
    push(unit, weight=2.0)
    window = bin_row(unit.db)["offline_after_seconds"]
    push(unit, fill=95, advance=window + 30)                                                    # the weight is stale; only the fill level arrives
    assert cycle(unit)["state"] == "AWAITING_WEIGHT" and cycle(unit)["trigger_source"] == "FILL" and cycle(unit)["estimated_kg"] is None
    run(unit, enabled)
    assert enabled.calls == [], "the stale 2 kg is never used as the quantity"
    push(unit, weight=7.0, fill=95)
    assert cycle(unit)["state"] == "PENDING_SEND" and cycle(unit)["estimated_kg"] == 7.0


def test_a_fill_sensor_failure_does_not_stop_the_weight_sensor_from_triggering(unit, enabled):
    push(unit, weight=1.0, fill=10)
    window = bin_row(unit.db)["offline_after_seconds"]
    push(unit, weight=9.4, advance=window + 30)
    assert cycle(unit)["state"] == "PENDING_SEND" and cycle(unit)["trigger_source"] == "WEIGHT" and cycle(unit)["estimated_kg"] == 9.4


def test_one_bins_failing_send_does_not_delay_another_bins_request(unit, enabled):
    unit.api.post("/api/smart-bins", headers=ADMIN, json={"bin_id": "IND-002", "label": "Second", "latitude": 12.9, "longitude": 77.6, "capacity_kg": 10, "rated_kg": 20})
    key2 = unit.api.post(f"{API}/IND-002/devices", headers=ADMIN, json={}).json()["device_key"]
    push(unit, weight=9.5)
    unit.tick.advance(30)
    send(unit.api, key2, reading("IND-002", weight=9.5, fill=None, distance=None))
    enabled.fail("POST", upstream_failure())                                                    # the first POST (IND-001's) fails
    summary = run(unit, enabled)
    states = {r["cycle_key"]: (r["state"], r["attempts"]) for r in rows(unit)}
    assert summary["sent"] == 1 and summary["retry"] == 1
    assert states == {"IND-001-C1": ("PENDING_SEND", 1), "IND-002-C1": ("ACTIVE", 1)}
