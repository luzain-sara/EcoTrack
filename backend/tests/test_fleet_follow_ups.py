"""Phase 6C.2: `open_follow_ups`, `cancelled_follow_ups` and `collected_at` on GET /api/dispatch/requests[/{id}].

Semantics pinned here (documented in docs/member2/API_CONTRACT.md):
  * a follow-up is ANY descendant on parent_request_id (leftover, leftover of the leftover, assistance asked while the parent is
    still being served), walked to a depth of 50, passing through finished intermediate requests;
  * open_follow_ups      = descendants not COLLECTED and not CANCELLED;  cancelled_follow_ups = descendants CANCELLED;
  * COUNTS ONLY: no child id, source or detail is returned, and the source scope of a key is unchanged (a SMART_BIN-only key
    cannot read or list the DRIVER_ASSISTANCE children).
The chain shape itself (what partial collection writes) is proven on the real migrations in supabase/tests/fleet_smart_bin_followups.test.mjs."""
import uuid

import pytest

from tests.conftest import auth
from tests.test_fleet_operations_api import M1_KEY, M3_KEY, client, key, put_request, sdb  # noqa: F401

ZERO = {"open_follow_ups": 0, "cancelled_follow_ups": 0}


def child(sdb, parent, status="OPEN", public_id=None, source="DRIVER_ASSISTANCE", source_id=None):
    row = {"id": str(uuid.uuid4()), "public_id": public_id or f"DR-{6000 + len(sdb.rows('fleet_collection_requests'))}",
           "source_type": source, "source_id": source_id or f"assist-{uuid.uuid4().hex[:8]}", "reference": None, "status": status,
           "category": "OVERFLOWING_BIN", "priority": "HIGH", "estimated_kg": 1.0, "estimated_kg_source": "DRIVER",
           "lat": 1.0, "lon": 1.0, "quoted_truck_id": None, "created_at": "2026-12-20T09:30:00+00:00",
           "parent_request_id": parent["id"]}
    sdb.rows("fleet_collection_requests").append(row)
    return row


def bin_root(sdb, status="COLLECTED", public_id="DR-5001"):
    return put_request(sdb, source="SMART_BIN", status=status, source_id="IND-001", public_id=public_id)


def counts(body):
    return {k: body[k] for k in ZERO}


def get(client, headers, public_id="DR-5001"):
    response = client.get(f"/api/dispatch/requests/{public_id}", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def test_a_request_without_follow_ups_reports_zero_zero(client, sdb):
    bin_root(sdb, status="OPEN")
    assert counts(get(client, key(M1_KEY))) == ZERO


def test_a_partial_collection_shows_one_open_follow_up_on_the_collected_root(client, sdb):
    root = bin_root(sdb)
    child(sdb, root, "OPEN")
    body = get(client, key(M1_KEY))
    assert body["status"] == "COLLECTED" and counts(body) == {"open_follow_ups": 1, "cancelled_follow_ups": 0}


@pytest.mark.parametrize("status", ["OPEN", "PENDING_APPROVAL", "NO_TRUCK_AVAILABLE", "ASSIGNED", "IN_PROGRESS"])
def test_every_unfinished_follow_up_status_counts_as_open(client, sdb, status):
    child(sdb, bin_root(sdb), status)
    assert counts(get(client, key(M1_KEY))) == {"open_follow_ups": 1, "cancelled_follow_ups": 0}


def test_collected_follow_ups_count_in_neither_field(client, sdb):
    child(sdb, bin_root(sdb), "COLLECTED")
    assert counts(get(client, key(M1_KEY))) == ZERO


def test_a_cancelled_leftover_counts_as_cancelled_and_not_open(client, sdb):
    child(sdb, bin_root(sdb), "CANCELLED")
    assert counts(get(client, key(M1_KEY))) == {"open_follow_ups": 0, "cancelled_follow_ups": 1}


def test_the_whole_chain_counts_a_leftover_of_the_leftover(client, sdb):
    root = bin_root(sdb)
    first = child(sdb, root, "COLLECTED")                 # the leftover was collected, but left a leftover of its own
    child(sdb, first, "OPEN")
    assert counts(get(client, key(M1_KEY))) == {"open_follow_ups": 1, "cancelled_follow_ups": 0}


def test_the_walk_passes_through_a_cancelled_intermediate_request(client, sdb):
    root = bin_root(sdb)
    middle = child(sdb, root, "CANCELLED")
    child(sdb, middle, "OPEN")
    assert counts(get(client, key(M1_KEY))) == {"open_follow_ups": 1, "cancelled_follow_ups": 1}


def test_assistance_asked_while_the_root_is_still_being_served_counts_too(client, sdb):
    root = bin_root(sdb, status="IN_PROGRESS")
    child(sdb, root, "OPEN")                               # EXTRA_WASTE / TRUCK_FULL assistance
    body = get(client, key(M1_KEY))
    assert body["status"] == "IN_PROGRESS" and counts(body) == {"open_follow_ups": 1, "cancelled_follow_ups": 0}


def test_siblings_and_mixed_statuses_are_summed(client, sdb):
    root = bin_root(sdb)
    for status in ("OPEN", "ASSIGNED", "CANCELLED", "CANCELLED", "COLLECTED"):
        child(sdb, root, status)
    assert counts(get(client, key(M1_KEY))) == {"open_follow_ups": 2, "cancelled_follow_ups": 2}


def test_another_requests_children_are_never_counted(client, sdb):
    mine, other = bin_root(sdb, public_id="DR-5001"), bin_root(sdb, public_id="DR-5002")
    child(sdb, other, "OPEN")
    assert counts(get(client, key(M1_KEY), "DR-5001")) == ZERO
    assert counts(get(client, key(M1_KEY), "DR-5002")) == {"open_follow_ups": 1, "cancelled_follow_ups": 0}
    assert mine["id"] != other["id"]


# ------------------------------------------------------------------- source-key isolation: counts only
def test_the_children_stay_invisible_to_a_smart_bin_key_and_only_their_count_is_shown(client, sdb):
    root = bin_root(sdb)
    kid = child(sdb, root, "OPEN", public_id="DR-6001")
    assert client.get("/api/dispatch/requests/DR-6001", headers=key(M1_KEY)).status_code == 404       # never readable by this key
    listing = client.get("/api/dispatch/requests", headers=key(M1_KEY)).json()
    assert [r["request_id"] for r in listing] == ["DR-5001"]
    assert listing[0]["open_follow_ups"] == 1
    flat = str(get(client, key(M1_KEY)))
    assert kid["id"] not in flat and "DR-6001" not in flat and "DRIVER_ASSISTANCE" not in flat       # no child detail leaks
    assert client.get("/api/dispatch/requests?source=DRIVER_ASSISTANCE", headers=key(M1_KEY)).json() == []


def test_a_smart_bin_key_still_cannot_read_a_complaint_root_so_it_learns_no_counts_for_it(client, sdb):
    root = put_request(sdb, source="CITIZEN_COMPLAINT", status="COLLECTED", public_id="DR-5003")
    child(sdb, root, "OPEN")
    assert client.get("/api/dispatch/requests/DR-5003", headers=key(M1_KEY)).status_code == 404
    assert counts(get(client, key(M3_KEY), "DR-5003")) == {"open_follow_ups": 1, "cancelled_follow_ups": 0}      # Member 3 reads its own root


def test_the_complaint_key_sees_the_assistance_chain_of_its_own_complaint(client, sdb):
    root = put_request(sdb, source="CITIZEN_COMPLAINT", status="COLLECTED")
    first = child(sdb, root, "CANCELLED")
    child(sdb, first, "ASSIGNED")
    assert counts(get(client, key(M3_KEY))) == {"open_follow_ups": 1, "cancelled_follow_ups": 1}


def test_staff_read_the_same_counts(client, sdb):
    child(sdb, bin_root(sdb), "OPEN")
    assert counts(get(client, auth("admin"))) == {"open_follow_ups": 1, "cancelled_follow_ups": 0}


# ------------------------------------------------------------------- lists, batching, limits
def test_a_list_answers_every_row_in_one_walk_and_a_listed_child_keeps_its_own_counts(client, sdb):
    calls = []
    original = sdb.table
    sdb.table = lambda name: (calls.append(name), original(name))[1]
    a, b = bin_root(sdb, public_id="DR-5001"), bin_root(sdb, public_id="DR-5002")
    c = bin_root(sdb, status="OPEN", public_id="DR-5003")
    middle = child(sdb, a, "COLLECTED", source="SMART_BIN", public_id="DR-5004")        # a child that is ALSO listed (staff list)
    child(sdb, middle, "OPEN")
    child(sdb, b, "CANCELLED")
    calls.clear()
    rows = {r["request_id"]: counts(r) for r in client.get("/api/dispatch/requests?limit=100", headers=auth("admin")).json()}
    assert rows["DR-5001"] == {"open_follow_ups": 1, "cancelled_follow_ups": 0}         # through the listed child
    assert rows["DR-5004"] == {"open_follow_ups": 1, "cancelled_follow_ups": 0}         # and the listed child on its own
    assert rows["DR-5002"] == {"open_follow_ups": 0, "cancelled_follow_ups": 1}
    assert rows["DR-5003"] == ZERO and c["id"]
    assert calls.count("fleet_collection_requests") <= 1 + 2 * 3  # each level/page plus its empty terminator, never per listed row


def test_a_page_never_changes_a_requests_counts(client, sdb):
    a = bin_root(sdb, public_id="DR-5001")
    child(sdb, a, "OPEN")
    alone = counts(get(client, key(M1_KEY)))
    for i in range(5):
        bin_root(sdb, public_id=f"DR-51{i:02d}")
    in_page = {r["request_id"]: counts(r) for r in client.get("/api/dispatch/requests", headers=key(M1_KEY)).json()}
    assert in_page["DR-5001"] == alone == {"open_follow_ups": 1, "cancelled_follow_ups": 0}


def test_a_chain_is_counted_completely_at_fifty_levels(client, sdb):
    node = bin_root(sdb)
    for _ in range(50):
        node = child(sdb, node, "OPEN")
    assert get(client, key(M1_KEY))["open_follow_ups"] == 50


def test_an_open_descendant_beyond_the_depth_cap_never_looks_like_zero(client, sdb):
    node = bin_root(sdb)
    for _ in range(50):
        node = child(sdb, node, "COLLECTED")
    child(sdb, node, "OPEN")
    for path in ("/api/dispatch/requests/DR-5001", "/api/dispatch/requests"):
        response = client.get(path, headers=key(M1_KEY))
        assert response.status_code == 409
        assert response.json()["extra"] == {"reason": "CHAIN_TOO_DEEP"}


def test_children_are_paginated_before_counts_are_returned(client, sdb, monkeypatch):
    from app.fleet import repository
    monkeypatch.setattr(repository, "_FOLLOW_UP_PAGE", 2)
    root = bin_root(sdb)
    for status in ("COLLECTED", "CANCELLED", "OPEN", "ASSIGNED", "CANCELLED"):
        child(sdb, root, status)
    assert counts(get(client, key(M1_KEY))) == {"open_follow_ups": 2, "cancelled_follow_ups": 2}


def test_a_server_row_cap_smaller_than_the_requested_page_does_not_truncate_counts(client, sdb):
    original = sdb.table
    def capped_table(name):
        query = original(name)
        execute = query.execute
        def capped_execute():
            result = execute()
            if query.columns == "id, parent_request_id, status":
                result.data = result.data[:2]
            return result
        query.execute = capped_execute
        return query
    sdb.table = capped_table
    root = bin_root(sdb)
    for _ in range(5):
        child(sdb, root, "OPEN")
    assert get(client, key(M1_KEY))["open_follow_ups"] == 5


def test_list_pagination_breaks_equal_created_at_ties_by_id(client, sdb):
    roots = [bin_root(sdb, public_id=f"DR-{5001 + i}") for i in range(3)]
    for i, root in enumerate(roots):
        root["created_at"] = "2026-12-20T09:30:00+00:00"
        root["id"] = f"00000000-0000-4000-8000-{3-i:012d}"
    pages = [client.get(f"/api/dispatch/requests?limit=1&offset={i}", headers=key(M1_KEY)).json() for i in range(3)]
    assert [page[0]["request_id"] for page in pages] == ["DR-5003", "DR-5002", "DR-5001"]


def test_a_corrupt_parent_cycle_cannot_hang_the_read(client, sdb):
    root = bin_root(sdb)
    kid = child(sdb, root, "OPEN")
    root["parent_request_id"] = kid["id"]                  # impossible in the database (fleet_chain_root refuses it), never loops here
    response = client.get("/api/dispatch/requests/DR-5001", headers=key(M1_KEY))
    assert response.status_code == 409
    assert response.json()["extra"] == {"reason": "CHAIN_MALFORMED"}


def test_the_new_fields_are_additive_and_every_old_field_is_unchanged(client, sdb):
    bin_root(sdb, status="OPEN")
    body = get(client, key(M1_KEY))
    assert {"request_id", "source", "source_id", "reference", "status", "category", "priority", "estimated_quantity_kg",
            "estimated_quantity_source", "latitude", "longitude", "area", "address", "created_at", "truck_id", "assignment_status",
            "cancelled_at", "collected_at", "open_follow_ups", "cancelled_follow_ups"} == set(body)


# ------------------------------------------------------------------- collected_at (the real collection time, not the poll time)
def test_collected_at_is_the_completion_time_of_the_completed_assignment_only_while_collected(client, sdb):
    root = bin_root(sdb)
    truck = {"id": "t-1", "truck_code": "TR-001"}
    sdb.rows("fleet_trucks").append(truck)
    for status, assigned, completed in (("CANCELLED", "2026-12-20T08:00:00+00:00", None), ("COMPLETED", "2026-12-20T09:00:00+00:00", "2026-12-20T09:41:00+00:00")):
        sdb.rows("fleet_assignments").append({"id": str(uuid.uuid4()), "request_id": root["id"], "truck_id": "t-1", "status": status, "reserved_kg": 5,
                                              "assigned_at": assigned, "completed_at": completed})
    assert get(client, key(M1_KEY))["collected_at"] == "2026-12-20T09:41:00+00:00"
    root["status"] = "OPEN"                                   # reopened/other states never show a collection time
    assert get(client, key(M1_KEY))["collected_at"] is None


def test_a_collected_request_without_a_completed_assignment_has_a_null_collected_at(client, sdb):
    bin_root(sdb)
    assert get(client, key(M1_KEY))["collected_at"] is None
