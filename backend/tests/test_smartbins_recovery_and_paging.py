"""Recovering a request the fleet may already hold, across the bin's WHOLE history, with the REAL client (its paging, its error reading).

A stand-in HTTP server sits in front of the contract fake (tests/bins_fleet_fake.py) and speaks the finalized wire format: GET /api/dispatch/requests
answers a JSON array, newest first, `limit` 1-100, `offset`, no total; errors are {detail, code, extra}. The sender talks to it through
app.smartbins.fleet_client.FleetClient, so what is tested is the code that runs in production, not a hand-written list.

  * the lookup reads EVERY page (the cycle's request is the OLDEST, so it is far beyond the newest 100) and matches on the bin identity AND the
    exact cycle key; a different bin or a different cycle is never adopted; two matches are ambiguous and nothing is posted;
  * an uncertain POST, an expired lease and a restart all end with the same frozen payload and the same cycle key, never a new identity;
  * a request created for a cycle that was cancelled meanwhile is cancelled through the fleet's API and stays visible until the fleet closes it;
  * an older fleet that does not replay history (negative control) would have created a duplicate if only the newest page had been read.
"""
import json
from datetime import timedelta

import httpx
import pytest

from app.services.dispatch import BUSINESS, NETWORK, TIMEOUT, UPSTREAM, DispatchError
from app.smartbins import clock, collection_routes, dispatcher, fleet_client
from app.smartbins.fleet_client import FleetClient
from app.smartbins.settings import get_bin_settings
from tests.bins_fakes import ADMIN, auto_rearm, bdb, api, issue_key, reading, register_bin, send, tick  # noqa: F401
from tests.bins_fleet_fake import FLEET_KEY, FakeFleet, cycle, enabled, fleet, push, refusal, rows, run, timeout, unit  # noqa: F401

API = "/api/smart-bins"


class Wire:
    """The finalized wire format in front of a FakeFleet."""

    def __init__(self, fake):
        self.fake, self.pages, self.log = fake, [], []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.log.append((request.method, request.url.path))
        if request.headers.get("X-Integration-Key") != FLEET_KEY:
            return httpx.Response(401, json={"detail": "bad key"})
        path, fake = request.url.path, self.fake
        try:
            if request.method == "GET" and path == "/api/dispatch/requests":
                query = request.url.params
                assert query["source"] == "SMART_BIN"
                self.pages.append(int(query["offset"]))
                return httpx.Response(200, json=fake.list_page(query["source_id"], int(query["limit"]), int(query["offset"])))
            if request.method == "POST" and path == "/api/dispatch/requests":
                body = fake.request_recommendation(json.loads(request.content))
                return httpx.Response(201 if body.get("is_new") else 200, json=body)
            if request.method == "GET" and path.startswith("/api/dispatch/requests/"):
                return httpx.Response(200, json=fake.get_status(path.rsplit("/", 1)[1]))
            if request.method == "POST" and path.endswith("/cancel"):
                return httpx.Response(200, json=fake.cancel(path.split("/")[-2], json.loads(request.content)["reason"]))
        except DispatchError as error:
            if error.kind == TIMEOUT:
                raise httpx.ReadTimeout("slow") from None
            if error.kind == NETWORK:
                raise httpx.RemoteProtocolError("dropped") from None
            if error.kind == UPSTREAM or not error.upstream_status:
                return httpx.Response(error.upstream_status or 502, json={"detail": "upstream"})
            return httpx.Response(error.upstream_status, json={"detail": error.message, "code": error.code, "extra": error.extra})
        return httpx.Response(404, json={"detail": "no such route"})


@pytest.fixture
def wired(unit, enabled, monkeypatch):
    """The sender (and the official routes) talk to the contract fake through the real FleetClient."""
    wire = Wire(enabled)
    client = FleetClient("http://fleet.test", FLEET_KEY, http=httpx.Client(transport=httpx.MockTransport(wire.handler)))
    for module in (dispatcher, collection_routes):
        monkeypatch.setattr(module, "get_fleet_client", lambda: client)
    unit.client, unit.wire, unit.fake = client, wire, enabled
    return unit


def lost_create(unit):
    """A cycle whose POST reached the fleet (DR-5001) but whose answer was lost."""
    push(unit, weight=9.5)
    unit.fake.fail("POST", timeout(), after_effect=True)
    run(unit, unit.client)
    row = cycle(unit)
    assert row["state"] == "PENDING_SEND" and row["send_uncertain"] is True and row["fleet_request_id"] is None and len(unit.fake.requests) == 1
    return row


# ================================================================ the client: paging
def items(n, bin_id="IND-001"):
    return [{"request_id": f"DR-{i}", "source": "SMART_BIN", "source_id": bin_id, "reference": f"{bin_id}-C{i}", "status": "COLLECTED"} for i in range(1, n + 1)]


def client_for(handler):
    return FleetClient("http://fleet.test", FLEET_KEY, http=httpx.Client(transport=httpx.MockTransport(handler)))


def test_the_client_reads_every_page_until_an_empty_one(unit, enabled):
    enabled.add_history("IND-001", 250)
    wire = Wire(enabled)
    found = client_for(wire.handler).list_requests("IND-001")
    assert len(found) == 250 and wire.pages == [0, 100, 200, 250]
    assert [i["request_id"] for i in found][:2] == [enabled.requests[-1]["request_id"], enabled.requests[-2]["request_id"]], "newest first"


def test_a_request_listed_on_two_pages_because_the_list_moved_is_returned_once():
    data = items(5)
    pages = {0: data[:3], 3: data[2:], 6: []}                                                  # DR-3 shows up on both pages

    def handler(request):
        return httpx.Response(200, json=pages.get(int(request.url.params["offset"]), []) if int(request.url.params["offset"]) in pages else [])

    found = client_for(handler).list_requests("IND-001")
    assert [i["request_id"] for i in found] == ["DR-1", "DR-2", "DR-3", "DR-4", "DR-5"]


def test_a_history_longer_than_can_be_read_fails_retryably_instead_of_returning_a_part(monkeypatch):
    monkeypatch.setattr(fleet_client, "MAX_PAGES", 3)
    counter = {"n": 0}

    def handler(request):
        counter["n"] += 1
        return httpx.Response(200, json=[{"request_id": f"DR-{counter['n']}", "source": "SMART_BIN", "source_id": "IND-001", "reference": None, "status": "OPEN"}])

    with pytest.raises(DispatchError) as caught:
        client_for(handler).list_requests("IND-001")
    assert caught.value.code == "DISPATCH_LOOKUP_UNDECIDABLE" and caught.value.retryable is True and counter["n"] == 3


@pytest.mark.parametrize("body", [{"items": [], "total": 0}, "text", None, 7])
def test_an_answer_that_is_not_the_finalized_array_is_an_upstream_failure(body):
    with pytest.raises(DispatchError) as caught:
        client_for(lambda request: httpx.Response(200, json=body)).list_requests("IND-001")
    assert caught.value.kind == UPSTREAM and caught.value.retryable is True


def test_items_that_are_not_objects_are_dropped_and_objects_are_kept_for_the_caller_to_judge():
    page = [1, "x", None, {"request_id": "DR-1"}, ["a"], {"request_id": "DR-2", "source": "SMART_BIN"}]
    found = client_for(lambda request: httpx.Response(200, json=page if request.url.params["offset"] == "0" else [])).list_requests("IND-001")
    assert [i["request_id"] for i in found] == ["DR-1", "DR-2"]


def test_the_listing_asks_for_this_bin_only_with_the_maximum_page_size():
    seen = []

    def handler(request):
        seen.append(dict(request.url.params))
        return httpx.Response(200, json=[])

    client_for(handler).list_requests("IND-001")
    assert seen == [{"source": "SMART_BIN", "source_id": "IND-001", "limit": "100", "offset": "0"}]


def test_a_fail_closed_read_keeps_its_reason_through_the_real_client(unit, enabled):
    enabled.add_history("IND-001", 150)
    enabled.chain_problem["IND-001"] = "CHAIN_TOO_DEEP"
    with pytest.raises(DispatchError) as caught:
        client_for(Wire(enabled).handler).list_requests("IND-001")
    assert (caught.value.kind, caught.value.code, caught.value.extra) == (BUSINESS, "FOLLOW_UP_OPEN", {"reason": "CHAIN_TOO_DEEP"})


# ================================================================ recovering across the whole history
def test_a_lost_response_is_recovered_when_the_request_is_beyond_the_newest_hundred(wired):
    row = lost_create(wired)
    frozen, key = dict(row["payload"]), row["cycle_key"]
    wired.fake.add_history("IND-001", 250, start=10)                                           # 250 NEWER requests of other cycles: DR-5001 is the oldest
    run(wired, wired.client, advance=31)
    done = cycle(wired)
    assert done["state"] == "ACTIVE" and done["fleet_request_id"] == "DR-5001" and done["payload"] == frozen and done["cycle_key"] == key
    assert len(wired.fake.calls_of("POST")) == 1, "found, not posted again"
    assert wired.wire.pages == [0, 100, 200, 251], "every page was read, until the empty one"


def test_reading_only_the_newest_hundred_would_have_made_a_duplicate_on_a_fleet_that_does_not_replay(wired, monkeypatch):
    """NEGATIVE CONTROL. A pre-010 fleet frees the key once a request is COLLECTED and does not replay it, so a lookup that stops at the newest
    100 followed by a POST creates a SECOND request for the same cycle. The paged lookup finds the original instead."""
    wired.fake.no_replay = True
    lost_create(wired)
    wired.fake.collect("DR-5001")
    wired.fake.add_history("IND-001", 250, start=10)
    first_page_only = lambda self, source_id: [i for i in self._list_page(source_id, 0) if isinstance(i, dict)]   # noqa: E731  (what the old client did)
    with monkeypatch.context() as old:
        old.setattr(FleetClient, "list_requests", first_page_only)
        probe = dispatcher._matching_request(wired.client, cycle(wired), "IND-001", set())
    assert probe is None, "the shallow lookup does not see the cycle's own, oldest request"
    run(wired, wired.client, advance=31)                                                        # the real, paged lookup
    assert cycle(wired)["fleet_request_id"] == "DR-5001" and len(wired.fake.calls_of("POST")) == 1
    assert len([r for r in wired.fake.requests if r["reference"] == "IND-001-C1"]) == 1


def test_a_lost_response_then_the_request_was_collected_is_adopted_and_closed_never_replaced(wired):
    lost_create(wired)
    wired.fake.collect("DR-5001")
    wired.fake.add_history("IND-001", 130, start=10)
    run(wired, wired.client, advance=31)                                                        # adopted, and (it is already finished) polled and closed in the same pass
    done = cycle(wired)
    assert done["state"] == "COLLECTED" and done["fleet_request_id"] == "DR-5001" and done["collected_at"] is not None
    assert len(wired.fake.calls_of("POST")) == 1 and len([r for r in wired.fake.requests if r["reference"] == "IND-001-C1"]) == 1


def test_a_lost_response_then_the_request_was_cancelled_is_adopted_and_closed_never_reopened(wired):
    lost_create(wired)
    wired.fake.cancel_in_fleet("DR-5001")
    wired.fake.add_history("IND-001", 130, start=10)
    run(wired, wired.client, advance=31)
    run(wired, wired.client, advance=61)
    done = cycle(wired)
    assert done["state"] == "CANCELLED" and done["fleet_request_id"] == "DR-5001" and done["cancelled_at"] is not None
    assert len(wired.fake.calls_of("POST")) == 1 and wired.fake.requests[0]["status"] == "CANCELLED"


def test_a_restart_between_the_lost_response_and_the_retry_changes_nothing(wired, monkeypatch):
    row = lost_create(wired)
    frozen = dict(row["payload"])
    again = FleetClient("http://fleet.test", FLEET_KEY, http=httpx.Client(transport=httpx.MockTransport(Wire(wired.fake).handler)))   # a new process
    run(wired, again, advance=31)
    done = cycle(wired)
    assert done["fleet_request_id"] == "DR-5001" and done["payload"] == frozen and len(wired.fake.calls_of("POST")) == 1


def test_the_fleets_own_replay_of_a_finished_cycle_is_adopted_unchanged(wired):
    """The sender did not know the POST could have landed (no uncertainty recorded): the finalized fleet replays the finished request instead of
    creating one, and the cycle is closed as collected with the ORIGINAL request id."""
    push(wired, weight=9.5)
    payload = dict(cycle(wired)["payload"])
    wired.fake.request_recommendation(payload)
    wired.fake.collect("DR-5001")
    run(wired, wired.client)
    assert cycle(wired)["fleet_request_id"] == "DR-5001" and len(wired.fake.requests) == 1
    run(wired, wired.client, advance=61)
    assert cycle(wired)["state"] == "COLLECTED" and len(wired.fake.requests) == 1


# ================================================================ an expired lease means "uncertain"
def expired_lease(unit, landed: bool):
    """A worker claimed the cycle (and, if `landed`, its POST reached the fleet) and then vanished: the lease runs out unreleased."""
    push(unit, weight=9.5)
    claimed = dispatcher._claim(unit.db, cycle(unit), unit.tick.now())
    assert claimed is not None
    if landed:
        unit.fake.request_recommendation(dict(cycle(unit)["payload"]))
    unit.tick.advance(get_bin_settings().claim_seconds() + 5)
    assert cycle(unit)["claim_token"] is not None and cycle(unit)["send_uncertain"] is False
    return cycle(unit)


def test_a_lease_that_expired_in_flight_is_looked_up_before_anything_is_posted(wired):
    frozen = dict(expired_lease(wired, landed=True)["payload"])
    run(wired, wired.client)
    done = cycle(wired)
    assert done["state"] == "ACTIVE" and done["fleet_request_id"] == "DR-5001" and done["payload"] == frozen and done["claim_token"] is None
    assert len(wired.fake.calls_of("POST")) == 1 and len(wired.fake.requests) == 1, "the sender found the request instead of creating a second"
    assert any(call == ("GET", "/api/dispatch/requests") for call in wired.wire.log)


def test_a_lease_that_expired_before_the_post_landed_posts_exactly_once_after_the_lookup(wired):
    frozen = dict(expired_lease(wired, landed=False)["payload"])
    run(wired, wired.client)
    assert cycle(wired)["fleet_request_id"] == "DR-5001" and cycle(wired)["payload"] == frozen
    assert [c[0] for c in wired.wire.log[:2]] == ["GET", "POST"], "lookup first, then the one POST"
    assert len(wired.fake.calls_of("POST")) == 1


def test_an_official_who_cancels_after_a_lease_expired_in_flight_cancels_the_request_that_exists(wired):
    expired_lease(wired, landed=True)
    answer = wired.api.post(f"{API}/IND-001/collection/cancel", headers=ADMIN, json={"reason": "bin removed"})
    assert answer.status_code == 200 and answer.json()["state"] == "CANCELLED"
    assert cycle(wired)["fleet_request_id"] == "DR-5001" and wired.fake.requests[0]["status"] == "CANCELLED" and cycle(wired)["cancel_state"] == "DONE"


def test_a_lease_that_is_still_live_is_never_taken_over_or_cancelled_under_the_sender(wired):
    push(wired, weight=9.5)
    assert dispatcher._claim(wired.db, cycle(wired), wired.tick.now()) is not None
    assert dispatcher.send_one(wired.db, wired.client, dict(cycle(wired)), wired.tick.now()) == "busy"
    answer = wired.api.post(f"{API}/IND-001/collection/cancel", headers=ADMIN, json={"reason": "x"})
    assert answer.status_code == 409 and answer.json()["code"] == "SEND_IN_PROGRESS" and not wired.fake.calls_of("POST")


# ---------------------------------------------------------------- a request created for a cycle that was cancelled meanwhile
def cancelled_in_flight(unit):
    push(unit, weight=9.5)
    stale = dict(cycle(unit))
    unit.fake.during_post = lambda: cycle(unit).update(state="CANCELLED", closed_at=clock.iso(unit.tick.now()), cancelled_at=clock.iso(unit.tick.now()),
                                                       claim_token=None, claim_until=None)
    return stale


def test_the_request_created_for_a_cycle_cancelled_meanwhile_is_cancelled_and_recorded(wired):
    stale = cancelled_in_flight(wired)
    assert dispatcher.send_one(wired.db, wired.client, stale, wired.tick.now()) == "orphaned"
    row = cycle(wired)
    assert row["state"] == "CANCELLED" and row["fleet_request_id"] == "DR-5001" and row["cancel_state"] == "DONE" and row["last_error_code"] is None
    assert wired.fake.requests[0]["status"] == "CANCELLED" and len(wired.fake.calls_of("CANCEL")) == 1


def test_an_orphan_the_fleet_will_not_cancel_stays_visible_until_the_fleet_closes_it(wired):
    wired.fake.fail("CANCEL", refusal(409, "REQUEST_IN_PROGRESS"))
    stale = cancelled_in_flight(wired)
    assert dispatcher.send_one(wired.db, wired.client, stale, wired.tick.now()) == "orphaned"
    row = cycle(wired)
    assert row["fleet_request_id"] == "DR-5001" and row["last_error_code"] == "FLEET_ORPHANED_REQUEST" and row["cancel_state"] == "REFUSED"
    listed = wired.api.get(f"{API}/collections", headers=ADMIN).json()["items"]
    assert [(i["bin_id"], i["stage"], i["needs_attention"]) for i in listed] == [("IND-001", "REQUEST_LEFT_IN_FLEET", True)]
    assert "DR-5001" in listed[0]["message"] and wired.api.get(f"{API}/IND-001/collection", headers=ADMIN).json()["current"]["stage"] == "REQUEST_LEFT_IN_FLEET"
    summary = run(wired, wired.client, advance=61)
    assert summary["orphans_checked"] == 1 and cycle(wired)["last_error_code"] == "FLEET_ORPHANED_REQUEST"
    wired.fake.cancel_in_fleet("DR-5001")
    run(wired, wired.client, advance=61)
    assert cycle(wired)["last_error_code"] is None and cycle(wired)["fleet_status"] == "CANCELLED" and wired.api.get(f"{API}/collections", headers=ADMIN).json()["items"] == []


def test_a_late_post_for_a_cycle_that_is_still_open_without_an_id_makes_the_next_send_look_first(wired):
    push(wired, weight=9.5)
    stale = dict(cycle(wired))
    wired.fake.during_post = lambda: cycle(wired).update(claim_token="someone-else", claim_until=clock.iso(wired.tick.now() + timedelta(seconds=500)))
    assert dispatcher.send_one(wired.db, wired.client, stale, wired.tick.now()) == "lost_claim"
    assert cycle(wired)["state"] == "PENDING_SEND" and cycle(wired)["send_uncertain"] is True and cycle(wired)["fleet_request_id"] is None


# ================================================================ ambiguity and identity
def test_two_requests_with_this_cycles_reference_are_ambiguous_nothing_is_adopted_or_posted(wired):
    lost_create(wired)
    wired.fake.clone_reference("DR-5001")
    run(wired, wired.client, advance=31)
    parked = cycle(wired)
    assert parked["state"] == "FAILED" and parked["last_error_code"] == "FLEET_REFERENCE_AMBIGUOUS" and parked["fleet_request_id"] is None
    assert len(wired.fake.calls_of("POST")) == 1 and len(wired.fake.requests) == 2 and not wired.fake.calls_of("CANCEL")
    run(wired, wired.client, advance=7200)
    assert [c for c in wired.wire.log if c == ("GET", "/api/dispatch/requests")] == [("GET", "/api/dispatch/requests")] * 2, "one lookup (two pages), not retried automatically"
    view = wired.api.get(f"{API}/IND-001/collection", headers=ADMIN).json()["current"]
    assert view["stage"] == "NEEDS_INVESTIGATION" and view["needs_attention"] is True


def test_an_official_cancel_with_two_matching_requests_cancels_neither(wired):
    expired_lease(wired, landed=True)
    wired.fake.clone_reference("DR-5001")
    answer = wired.api.post(f"{API}/IND-001/collection/cancel", headers=ADMIN, json={"reason": "x"})
    assert answer.status_code == 409 and answer.json()["code"] == "FLEET_REFERENCE_AMBIGUOUS" and not wired.fake.calls_of("CANCEL")
    assert cycle(wired)["state"] == "PENDING_SEND"


def test_the_fleet_answering_reference_ambiguous_to_the_post_parks_the_cycle(wired):
    push(wired, weight=9.5)
    wired.fake.fail("POST", refusal(409, "REFERENCE_AMBIGUOUS", "x", {"matches": 2}))
    run(wired, wired.client)
    assert cycle(wired)["state"] == "FAILED" and cycle(wired)["last_error_code"] == "FLEET_REFERENCE_AMBIGUOUS"
    run(wired, wired.client, advance=7200)
    assert len(wired.fake.calls_of("POST")) == 1


def test_a_request_of_another_bin_with_this_cycles_reference_is_never_adopted(wired):
    push(wired, weight=9.5)
    wired.fake.fail("POST", timeout())
    run(wired, wired.client)
    real_page = wired.fake.list_page
    stranger = {"request_id": "DR-9300", "source": "SMART_BIN", "source_id": "OTHER-9", "reference": "IND-001-C1", "status": "OPEN", "estimated_quantity_kg": 4}
    wired.fake.list_page = lambda source_id, limit=50, offset=0: real_page(source_id, limit, offset) + ([stranger] if offset == 0 else [])
    run(wired, wired.client, advance=31)
    done = cycle(wired)
    assert done["fleet_request_id"] == "DR-5001" and len(wired.fake.calls_of("POST")) == 2, "the stranger was ignored; the cycle got its own request"


@pytest.mark.parametrize("variant", [" IND-001-C1", "IND-001-C1 ", "ind-001-c1", "IND-001-C01", "IND-001-C10", "IND-001-C1\n", "IND-001-C"])
def test_only_the_exact_cycle_key_matches_no_trimming_no_case_folding(wired, variant):
    push(wired, weight=9.5)
    wired.fake.fail("POST", timeout())
    run(wired, wired.client)
    wired.fake.requests.append({"request_id": "DR-9400", "source": "SMART_BIN", "source_id": "IND-001", "reference": variant, "status": "COLLECTED",
                                "estimated_quantity_kg": 4, "created_at": clock.iso(wired.tick.now()), "truck_id": None, "assignment_status": None, "cancelled_at": None})
    run(wired, wired.client, advance=31)
    assert cycle(wired)["fleet_request_id"] != "DR-9400" and cycle(wired)["fleet_request_id"] is not None


def test_a_finished_request_of_another_cycle_is_history_not_an_obstacle_and_not_adopted(wired, auto_rearm):
    push(wired, weight=9.5)
    run(wired, wired.client)
    wired.fake.collect("DR-5001")
    run(wired, wired.client, advance=61)
    push(wired, weight=1.0)
    push(wired, weight=9.6)
    wired.fake.fail("POST", timeout())
    run(wired, wired.client, advance=1)
    run(wired, wired.client, advance=31)
    assert [c["fleet_request_id"] for c in rows(wired)] == ["DR-5001", "DR-5002"] and rows(wired)[1]["payload"]["reference"] == "IND-001-C2"


def test_a_match_without_a_readable_status_is_not_adopted_on_a_guess(wired):
    lost_create(wired)
    wired.fake.requests[0]["status"] = "SOMETHING_NEW"
    run(wired, wired.client, advance=31)
    assert cycle(wired)["state"] == "PENDING_SEND" and cycle(wired)["last_error_code"] == "FLEET_LOOKUP_UNDECIDABLE" and len(wired.fake.calls_of("POST")) == 1


def test_two_workers_with_the_same_stale_row_recover_one_request_between_them(wired):
    row = lost_create(wired)
    stale_a, stale_b = dict(row), dict(row)
    run_time = wired.tick.now() + timedelta(seconds=31)
    assert dispatcher.send_one(wired.db, wired.client, stale_a, run_time) == "sent"
    assert dispatcher.send_one(wired.db, wired.client, stale_b, run_time) == "busy"
    assert cycle(wired)["fleet_request_id"] == "DR-5001" and len(wired.fake.calls_of("POST")) == 1 and len(wired.fake.requests) == 1


def test_every_retry_carries_the_same_frozen_payload_and_key(wired):
    row = lost_create(wired)
    frozen = dict(row["payload"])
    wired.fake.fail("LIST", timeout(), times=2)
    run(wired, wired.client, advance=901)
    run(wired, wired.client, advance=901)
    run(wired, wired.client, advance=901)
    assert cycle(wired)["payload"] == frozen and cycle(wired)["cycle_key"] == "IND-001-C1"
    assert all(p == frozen for p in wired.fake.calls_of("POST")) and len(wired.fake.calls_of("POST")) == 1
