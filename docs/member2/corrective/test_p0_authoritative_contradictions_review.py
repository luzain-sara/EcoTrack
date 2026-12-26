"""Additional mandatory fail-closed gate; original seven regressions remain unchanged."""
import pytest
from app.main import app
from app.services.dispatch import get_dispatch_client
from tests.test_completion_verification import Tampered, snapshot
from tests.test_dispatch_flow import assigned, callback, row
from tests.conftest import client, db

@pytest.mark.parametrize("change", [
    {"assignment_status":"COMPLETED", "assignment":{"status":"CANCELLED", "truck_id":"TR-003"}},
    {"assignment_status":"INVALID", "assignment":{"status":"COMPLETED", "truck_id":"TR-002"}},
    {"truck_id":"TR-002\n"},
    {"cancelled_at":True},
])
def test_contradictory_authority_cannot_resolve(client, db, change):
    fleet=Tampered();app.dependency_overrides[get_dispatch_client]=lambda:fleet
    cid=assigned(client);rid=row(db,cid)["dispatch_request_id"];fleet.collect(rid)
    fleet.change=change
    before=snapshot(db,cid)
    response=callback(client,db,cid,"COLLECTED")
    after=snapshot(db,cid)
    print({"change":repr(change),"http":response.status_code,"status":after["status"],"resolution_history_added":len(after["history"])-len(before["history"]),"notification_delta":len(after["notifications"])-len(before["notifications"])})
    assert response.status_code==409 and after==before, response.text
