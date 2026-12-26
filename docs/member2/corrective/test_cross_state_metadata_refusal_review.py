from app.main import app
from app.services.dispatch import get_dispatch_client
from tests.conftest import client, db
from tests.test_completion_verification import Tampered, snapshot
from tests.test_dispatch_flow import assigned, callback, row

def test_cross_state_contradiction_refuses_all_metadata_changes(client, db):
    fleet=Tampered()
    app.dependency_overrides[get_dispatch_client]=lambda:fleet
    cid=assigned(client)
    rid=row(db,cid)['dispatch_request_id']
    fleet.collect(rid)
    fleet.change={'assignment_status':'ARRIVED','truck_id':'TR-003'}
    before=snapshot(db,cid)
    truck_before=row(db,cid)['assigned_truck_id']
    notes_before=len([h for h in db.rows('complaint_history') if h['complaint_id']==cid and h.get('event_type')=='NOTE'])
    response=callback(client,db,cid,'COLLECTED')
    notes_after=len([h for h in db.rows('complaint_history') if h['complaint_id']==cid and h.get('event_type')=='NOTE'])
    print({'http':response.status_code,'code':response.json().get('code'),'status':row(db,cid)['status'],
           'truck_before':truck_before,'truck_after':row(db,cid)['assigned_truck_id'],'internal_note_delta':notes_after-notes_before,
           'resolution_snapshot_unchanged':snapshot(db,cid)==before})
    assert response.status_code==409 and snapshot(db,cid)==before
    assert row(db,cid)['assigned_truck_id']==truck_before
