"""Read-only investigation: desired safety expectation, currently RED against exact M3 production code."""
import pytest
from app.main import app
from app.services.dispatch import get_dispatch_client
from tests.dispatch_fakes import FakeFleet
from tests.test_dispatch_flow import assigned, callback, row, status_of, history
from tests.conftest import client, db

@pytest.fixture
def fleet():
    value = FakeFleet(additive_fields=True)
    app.dependency_overrides[get_dispatch_client] = lambda: value
    return value

@pytest.mark.parametrize("upstream,started,leftovers", [
    ("ASSIGNED", False, 0), ("OPEN", False, 0), ("IN_PROGRESS", False, 0),
    ("OPEN", True, 0), ("IN_PROGRESS", True, 0), ("REASSIGNED", True, 0),
    ("IN_PROGRESS", False, 1),
])
def test_stale_collected_must_not_resolve_without_authoritative_completion(client, db, fleet, upstream, started, leftovers):
    cid = assigned(client)
    rid = row(db, cid)["dispatch_request_id"]
    if started:
        fleet.start(rid)
        assert callback(client, db, cid, "IN_PROGRESS").status_code == 200
        assert status_of(db, cid) == "IN_PROGRESS"
    if upstream == "REASSIGNED":
        fleet.admin_cancel_assignment(rid)
        fleet.admin_approve(rid, "TR-003")
        fleet.start(rid)
    elif upstream == "OPEN":
        fleet.admin_cancel_assignment(rid)
    elif upstream == "IN_PROGRESS":
        fleet.start(rid)
    if leftovers:
        fleet.leave_leftover(rid, leftovers)
    response = callback(client, db, cid, "COLLECTED")
    observed = status_of(db, cid)
    print({"authoritative": upstream, "http": response.status_code, "complaint": observed})
    assert response.status_code == 409 and observed != "RESOLVED", response.text
