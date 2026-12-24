"""The four integration blockers against Member 2's REAL, FINALIZED routes (her authentication, key scoping, validation, error serialisation, paging
and read model: migration 010's contract, checkpoint 58db937), driven through Member 1's real sender, poller, lookup and re-arm.

What is real: her routes and her repository code (the follow-up walk, the parent counts, the list ordering and paging), the SMART_BIN client, and
Member 1's cycle rules. What is scripted, as in her own API tests: the Postgres functions behind her routes (fleet_create_request ...) answer
exactly what migration 010's SQL answers (proven on the real SQL in supabase/tests/fleet_smart_bin_010.test.mjs and, for the 1-100 paging and
the walk, here against her repository code). Skipped where her finalized code is not present.
"""
import pytest

pytest.importorskip("app.fleet", reason="Member 2's code is not on this branch")
repository = pytest.importorskip("app.fleet.repository")
if not hasattr(repository, "follow_up_counts"):
    pytest.skip("Member 2's finalized migration-010 code (follow-up counts) is not on this branch", allow_module_level=True)

from app.services.dispatch import DispatchError  # noqa: E402
from app.smartbins import clock, cycles, dispatcher  # noqa: E402
from app.smartbins import collection as rules  # noqa: E402
from app.smartbins.errors import BinError  # noqa: E402
from tests.test_fleet_operations_api import (M1_KEY, _default_save_recommendation, client, key, put_request, sdb)  # noqa: E402,F401  (fixtures; the autouse one scripts her engine)
from tests.test_smartbins_real_fleet_routes import BIN, new_cycle, real, script_create  # noqa: E402,F401

THRESHOLDS = {"collect_weight_percent": 90, "collect_fill_percent": 90, "rearm_weight_percent": 70, "rearm_fill_percent": 70, "tare_kg": 0, "rated_kg": 20}


def stored(real):
    return real.db.rows(cycles.TABLE)


def uncertain(real, created, attempts=1):
    """The first POST's answer was lost: the cycle is stored as send_uncertain, so the next send must LOOK UP the fleet before it may POST."""
    row = next(r for r in stored(real) if r["id"] == created["id"])
    row.update(send_uncertain=True, attempts=attempts)
    return row


def reading(real, weight):
    row = real.db.rows("smart_bins")[0]
    row.update(THRESHOLDS)
    now = real.tick.now()
    row.update(last_weight_kg=weight, last_weight_at=clock.iso(now), last_received_at=clock.iso(now))
    return row


def collected(real, kg=9.2):
    """A cycle sent through her real create route and closed by the poller as COLLECTED."""
    reading(real, kg)
    created = new_cycle(real, kg)
    script_create(real.sdb, status="PENDING_APPROVAL", estimated_kg=kg)
    assert dispatcher.send_one(real.db, real.client, created, real.tick.now()) == "sent"
    parent = put_request(real.sdb, source="SMART_BIN", source_id="IND-001", status="COLLECTED", reference=created["cycle_key"])
    real.tick.advance(61)
    assert dispatcher.poll_one(real.db, real.client, stored(real)[-1], real.tick.now()) == "collected"
    return parent


def child(real, parent, status, n=None):
    n = n if n is not None else len(real.sdb.rows("fleet_collection_requests"))
    return put_request(real.sdb, source="DRIVER_ASSISTANCE", source_id=f"assist-{n}", public_id=f"DR-7{n:03d}", status=status, parent_request_id=parent["id"])


def second_cycle(real, kg=9.4):
    real.tick.advance(900)
    reading(real, 2.0)
    real.tick.advance(900)
    reading(real, kg)
    return cycles.on_reading(real.db, real.db.rows("smart_bins")[0]["id"], real.tick.now())


def create_refused(real, code, extra=None, status_text="refused"):
    real.sdb.script("fleet_create_request", {"ok": False, "code": code, "message": status_text, **({"extra": extra} if extra is not None else {})})


# ================================================================ 1. FOLLOW_UP_OPEN, by reason, through her serialisation
def test_her_open_follow_up_answer_is_a_durable_hold(real):
    created = new_cycle(real)
    frozen = dict(created["payload"])
    create_refused(real, "FOLLOW_UP_OPEN", {"reason": "OPEN_FOLLOW_UP", "open_follow_ups": 2})
    assert dispatcher.send_one(real.db, real.client, created, real.tick.now()) == "held"
    held = stored(real)[0]
    assert (held["state"], held["attempts"], held["last_error_code"], held["follow_up_checks"], held["follow_up_open_count"]) == ("PENDING_SEND", 0, "FLEET_FOLLOW_UP_OPEN", 1, 2)
    assert held["payload"] == frozen and held["cycle_key"] == "IND-001-C1" and held["fleet_request_id"] is None and held["next_attempt_at"] is not None


@pytest.mark.parametrize("reason,code", [("CHAIN_TOO_DEEP", "FLEET_FOLLOW_UP_CHAIN_TOO_DEEP"), ("CHAIN_MALFORMED", "FLEET_FOLLOW_UP_CHAIN_MALFORMED")])
def test_her_structural_answers_park_the_cycle(real, reason, code):
    created = new_cycle(real)
    create_refused(real, "FOLLOW_UP_OPEN", {"reason": reason, "open_follow_ups": 0})
    assert dispatcher.send_one(real.db, real.client, created, real.tick.now()) == "failed"
    parked = stored(real)[0]
    assert (parked["state"], parked["last_error_code"], parked["next_attempt_at"], parked["follow_up_checks"]) == ("FAILED", code, None, 0)
    assert rules.stage(parked, True) == "NEEDS_INVESTIGATION"


def test_the_real_create_route_serialises_the_reason_and_the_count_exactly_as_the_contract_example_shows(real, client):
    created = new_cycle(real)
    create_refused(real, "FOLLOW_UP_OPEN", {"reason": "OPEN_FOLLOW_UP", "open_follow_ups": 1})
    answer = client.post("/api/dispatch/requests", json=created["payload"], headers=key(M1_KEY))
    assert answer.status_code == 409 and answer.json()["code"] == "FOLLOW_UP_OPEN"
    assert answer.json()["extra"] == {"reason": "OPEN_FOLLOW_UP", "open_follow_ups": 1}


def test_her_create_route_refuses_what_member_1_must_always_send(real, client):
    payload = dict(new_cycle(real)["payload"])
    for broken in ({"reference": None}, {"reference": "IND-001"}, {"reference": "IND-001-C"}, {"reference": "IND-001-C1234567890"}, {"reference": "x" * 65},
                   {"estimated_quantity_kg": None}):
        body = {k: v for k, v in {**payload, **broken}.items() if v is not None}
        answer = client.post("/api/dispatch/requests", json=body, headers=key(M1_KEY))
        assert answer.status_code == 422 and isinstance(answer.json()["detail"], list) and "code" not in answer.json(), broken
    assert not [n for n, _ in real.sdb.calls if n == "fleet_create_request"]


def test_the_frozen_payload_always_satisfies_her_cycle_key_rule(real, client):
    from app.fleet.routers.dispatch import is_cycle_key
    for number in (1, 9, 10, 999_999_999):
        assert is_cycle_key("IND-001", rules.cycle_key("IND-001", number))
    assert rules.build_payload(BIN, rules.cycle_key("IND-001", 7), 9.5, "HIGH")["reference"] == "IND-001-C7"


# ================================================================ 1b. her READ paths fail closed on a broken chain
def chain(real, depth, loop=False):
    top = put_request(real.sdb, source="SMART_BIN", source_id="IND-001", status="COLLECTED", public_id="DR-5001", reference="IND-001-C1")
    node = top
    rows = [top]
    for n in range(depth):
        node = put_request(real.sdb, source="DRIVER_ASSISTANCE", source_id=f"a{n}", public_id=f"DR-8{n:03d}", status="COLLECTED", parent_request_id=node["id"])
        rows.append(node)
    if loop:
        top["parent_request_id"] = node["id"]
    return top


@pytest.mark.parametrize("depth,loop,reason", [(60, False, "CHAIN_TOO_DEEP"), (3, True, "CHAIN_MALFORMED")])
def test_a_broken_chain_makes_her_reads_fail_closed_and_the_sender_never_waits_for_it(real, depth, loop, reason):
    chain(real, depth, loop)
    with pytest.raises(DispatchError) as caught:
        real.client.get_status("DR-5001")
    assert (caught.value.code, caught.value.extra.get("reason"), "open_follow_ups" in caught.value.extra) == ("FOLLOW_UP_OPEN", reason, False)
    with pytest.raises(DispatchError) as listed:
        real.client.list_requests("IND-001")
    assert listed.value.extra.get("reason") == reason
    # as a lookup: the cycle is parked, not held
    created = uncertain(real, new_cycle(real), 0)
    assert dispatcher.send_one(real.db, real.client, created, real.tick.now()) == "failed"
    assert stored(real)[0]["last_error_code"] == f"FLEET_FOLLOW_UP_{reason}" and stored(real)[0]["follow_up_checks"] == 0
    assert not [n for n, _ in real.sdb.calls if n == "fleet_create_request"]


def test_a_poll_of_a_request_whose_chain_is_broken_is_flagged_and_changes_nothing(real):
    created = new_cycle(real)
    script_create(real.sdb, status="PENDING_APPROVAL")
    assert dispatcher.send_one(real.db, real.client, created, real.tick.now()) == "sent"
    chain(real, 60)
    real.tick.advance(61)
    assert dispatcher.poll_one(real.db, real.client, stored(real)[0], real.tick.now()) == "poll_failed"
    seen = stored(real)[0]
    assert (seen["state"], seen["fleet_request_id"], seen["last_error_code"]) == ("ACTIVE", "DR-5001", "FLEET_POLL_FOLLOW_UP_CHAIN_TOO_DEEP")


# ================================================================ 1c. ACTIVE_REQUEST_EXISTS and REFERENCE_AMBIGUOUS
def test_her_competing_request_answer_is_parked_untouched_with_the_other_request_named(real, client):
    created = new_cycle(real)
    create_refused(real, "ACTIVE_REQUEST_EXISTS", {"request_id": "DR-9100", "status": "ASSIGNED", "reference": "IND-001-C0"})
    assert dispatcher.send_one(real.db, real.client, created, real.tick.now()) == "failed"
    parked = stored(real)[0]
    assert (parked["state"], parked["last_error_code"], parked["fleet_request_id"], parked["attempts"]) == ("FAILED", "FLEET_ACTIVE_REQUEST_EXISTS", None, 1)
    assert "DR-9100" in parked["last_error_message"] and "ASSIGNED" in parked["last_error_message"] and "IND-001-C0" in parked["last_error_message"]
    assert rules.stage(parked, True) == "COMPETING_REQUEST" and not [n for n, _ in real.sdb.calls if "cancel" in n]


def test_her_reference_ambiguous_answer_is_parked(real):
    created = new_cycle(real)
    create_refused(real, "REFERENCE_AMBIGUOUS", {"matches": 2})
    assert dispatcher.send_one(real.db, real.client, created, real.tick.now()) == "failed"
    assert (stored(real)[0]["state"], stored(real)[0]["last_error_code"]) == ("FAILED", "FLEET_REFERENCE_AMBIGUOUS")


# ================================================================ 2. her real list route: paging, order, identity, and recovery beyond the newest 100
def history(real, count, own_reference="IND-001-C1"):
    """`count` requests of this bin: the OLDEST is this cycle's (DR-5001), the rest are other cycles', all finished."""
    put_request(real.sdb, source="SMART_BIN", source_id="IND-001", public_id="DR-5001", status="PENDING_APPROVAL", reference=own_reference,
                created_at="2026-12-01T00:00:00+00:00")
    for n in range(1, count):
        put_request(real.sdb, source="SMART_BIN", source_id="IND-001", public_id=f"DR-6{n:03d}", status="COLLECTED", reference=f"IND-001-C{100 + n}",
                    created_at=f"2026-12-02T{(n // 60) % 24:02d}:{n % 60:02d}:00+00:00")


def test_her_list_route_pages_and_the_client_reads_every_page(real, client):
    history(real, 250)
    put_request(real.sdb, source="SMART_BIN", source_id="IND-002", public_id="DR-9900")
    put_request(real.sdb, source="CITIZEN_COMPLAINT", source_id="IND-001", public_id="DR-9901")
    first = client.get("/api/dispatch/requests?source=SMART_BIN&source_id=IND-001&limit=100&offset=0", headers=key(M1_KEY))
    assert first.status_code == 200 and isinstance(first.json(), list) and len(first.json()) == 100
    assert client.get("/api/dispatch/requests?source=SMART_BIN&source_id=IND-001&limit=101", headers=key(M1_KEY)).status_code == 422
    found = real.client.list_requests("IND-001")
    assert len(found) == 250 and found[-1]["request_id"] == "DR-5001" and len({i["request_id"] for i in found}) == 250
    for item in found[:5] + found[-2:]:
        assert {"request_id", "source", "source_id", "reference", "status"} <= set(item) and item["source"] == "SMART_BIN" and item["source_id"] == "IND-001"


def test_the_cycles_own_oldest_request_is_found_beyond_the_newest_hundred_and_never_posted_again(real):
    history(real, 260)
    created = uncertain(real, new_cycle(real))                                                   # the first POST timed out; the fleet did create it
    real.sdb.calls.clear()
    assert dispatcher.send_one(real.db, real.client, created, real.tick.now()) == "sent"
    done = stored(real)[0]
    assert (done["state"], done["fleet_request_id"], done["send_uncertain"]) == ("ACTIVE", "DR-5001", False)
    assert not [n for n, _ in real.sdb.calls if n == "fleet_create_request"]


@pytest.mark.parametrize("final", ["COLLECTED", "CANCELLED"])
def test_a_finished_oldest_request_is_adopted_and_closed_never_replaced(real, final):
    history(real, 130)
    next(r for r in real.sdb.rows("fleet_collection_requests") if r["public_id"] == "DR-5001")["status"] = final
    created = uncertain(real, new_cycle(real))
    real.sdb.calls.clear()
    assert dispatcher.send_one(real.db, real.client, created, real.tick.now()) == "sent"
    real.tick.advance(1)
    assert dispatcher.poll_one(real.db, real.client, stored(real)[0], real.tick.now()) == ("collected" if final == "COLLECTED" else "cancelled")
    assert stored(real)[0]["state"] == final and stored(real)[0]["fleet_request_id"] == "DR-5001"
    assert not [n for n, _ in real.sdb.calls if n == "fleet_create_request"]


def test_two_requests_with_the_cycles_reference_in_her_list_are_ambiguous(real):
    history(real, 3)
    put_request(real.sdb, source="SMART_BIN", source_id="IND-001", public_id="DR-6900", status="COLLECTED", reference="IND-001-C1", created_at="2026-12-03T00:00:00+00:00")
    created = uncertain(real, new_cycle(real))
    assert dispatcher.send_one(real.db, real.client, created, real.tick.now()) == "failed"
    assert (stored(real)[0]["last_error_code"], stored(real)[0]["fleet_request_id"]) == ("FLEET_REFERENCE_AMBIGUOUS", None)
    assert not [n for n, _ in real.sdb.calls if n == "fleet_create_request"]


def test_a_same_reference_on_another_bin_is_not_this_bins_request(real):
    put_request(real.sdb, source="SMART_BIN", source_id="IND-002", public_id="DR-7001", status="COLLECTED", reference="IND-001-C1")
    created = uncertain(real, new_cycle(real))
    script_create(real.sdb, status="PENDING_APPROVAL", request_id="DR-5001", public_id="DR-5001")
    assert dispatcher.send_one(real.db, real.client, created, real.tick.now()) == "sent"
    assert stored(real)[0]["fleet_request_id"] == "DR-5001" and [n for n, _ in real.sdb.calls if n == "fleet_create_request"] == ["fleet_create_request"]


# ================================================================ 3. the counts her read model reports, consumed by the poller and the re-arm
@pytest.mark.parametrize("statuses,opened,cancelled", [((), 0, 0), (("OPEN",), 1, 0), (("OPEN", "CANCELLED", "COLLECTED"), 1, 1), (("CANCELLED",), 0, 1)])
def test_the_poller_stores_the_counts_her_read_model_reports(real, statuses, opened, cancelled):
    parent = collected(real)
    for status in statuses:
        child(real, parent, status)
    real.tick.advance(1)
    row = stored(real)[0]
    body = real.client.get_status("DR-5001")
    assert (body["open_follow_ups"], body["cancelled_follow_ups"]) == (opened, cancelled)
    # the counts at the moment of closing are read by the poller; read them again the way the re-arm does
    reading(real, 1.0)
    bin_row = real.db.rows("smart_bins")[0]
    if opened:
        with pytest.raises(BinError) as refused:
            cycles.confirm_rearm(real.db, bin_row, real.tick.now(), real.client)
        assert refused.value.code == "FOLLOW_UP_OPEN_REMAINS" and stored(real)[0]["fleet_open_follow_ups"] == opened
    else:
        done = cycles.confirm_rearm(real.db, bin_row, real.tick.now(), real.client)
        assert done["rearmed_at"] is not None and (done["fleet_open_follow_ups"], done["fleet_cancelled_follow_ups"]) == (0, cancelled)
    assert row["state"] == "COLLECTED"


def test_the_poll_that_closes_a_collected_request_keeps_the_counts_it_read(real):
    reading(real, 9.2)
    created = new_cycle(real, 9.2)
    script_create(real.sdb, status="PENDING_APPROVAL", estimated_kg=9.2)
    dispatcher.send_one(real.db, real.client, created, real.tick.now())
    parent = put_request(real.sdb, source="SMART_BIN", source_id="IND-001", status="COLLECTED", reference="IND-001-C1")
    child(real, parent, "OPEN")
    child(real, parent, "CANCELLED")
    real.tick.advance(61)
    assert dispatcher.poll_one(real.db, real.client, stored(real)[0], real.tick.now()) == "collected"
    done = stored(real)[0]
    assert (done["fleet_open_follow_ups"], done["fleet_cancelled_follow_ups"]) == (1, 1) and done["fleet_follow_ups_read_at"] is not None


def test_a_follow_up_that_appears_after_the_collection_still_blocks_the_rearm(real):
    parent = collected(real)
    reading(real, 1.0)
    child(real, parent, "OPEN")
    with pytest.raises(BinError) as refused:
        cycles.confirm_rearm(real.db, real.db.rows("smart_bins")[0], real.tick.now(), real.client)
    assert refused.value.code == "FOLLOW_UP_OPEN_REMAINS"
    assert stored(real)[0]["rearmed_at"] is None
