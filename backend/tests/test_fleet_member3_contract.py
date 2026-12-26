"""Contract tests against Member 3's REAL code (not copied field lists):
their CollectionStatusUpdate model, their dispatch client shape, and their complete
complaint -> verify -> dispatch -> approve -> callback flow driven through their endpoints."""
import pytest
from pydantic import ValidationError

from app.fleet.constants import CALLBACK_STATUSES
from app.fleet.integration import member3
from app.fleet.schemas import CollectionStatusPayload, DispatchRequestCreate, DispatchRequestResponse, RecommendedTruck
from app.main import app
from app.schemas import CollectionStatusUpdate
from app.services.dispatch import MockDispatchClient, get_dispatch_client
from tests.conftest import INTEGRATION_KEY, auth, submit_complaint

MEMBER3_TRUCK_FIELDS = {"truck_id", "registration", "driver_name", "distance_km", "available_capacity_kg", "eta_minutes"}


# ---------------------------------------------------------------- outgoing callback
@pytest.mark.parametrize("status", sorted(CALLBACK_STATUSES))
def test_callback_payload_is_accepted_by_member3s_strict_model(status):
    payload = member3.build_collection_status("5b1f-complaint-uuid", "DR-5001", status)
    assert set(payload) == {"source_id", "request_id", "status", "notes"}          # exactly four keys
    parsed = CollectionStatusUpdate(**payload)                                      # extra="forbid" would reject more
    assert parsed.status == status and parsed.request_id == "DR-5001"


def test_callback_notes_are_citizen_safe_templates():
    for status in CALLBACK_STATUSES:
        notes = member3.build_collection_status("id", "DR-5001", status)["notes"]
        assert len(notes) <= 1000
        for secret in ("TR-", "KA-01", "driver", "Driver", "kg", "DR-", "reserved", "capacity"):
            assert secret not in notes, (status, secret)


def test_callback_rejects_statuses_member3_does_not_accept():
    for status in ("ASSIGNED", "EN_ROUTE", "CANCELLED", "RESOLVED", ""):
        with pytest.raises(ValueError):
            member3.build_collection_status("id", "DR-5001", status)
    with pytest.raises(ValidationError):                                           # no undocumented fields, ever
        CollectionStatusPayload(source_id="a", request_id="b", status="COLLECTED", notes="x", truck_id="TR-1")
    with pytest.raises(ValidationError):
        CollectionStatusPayload(source_id="a", request_id="b", status="COLLECTED", notes="x" * 1001)


# ---------------------------------------------------------------- recommend response shape
def internal_candidate(**kw):
    return {"truck_id": "TR-002", "registration": "KA-01-FD-0002", "driver_name": "Demo Driver 2",
            "distance_km": 1.0823, "eta_minutes": 3.25, "available_capacity_kg": 200,
            "score": 8.25, "reasons": ["secret internal reasoning"], "available_after_kg": 20, **kw}


def test_member3_truck_is_slim_and_contains_no_internals():
    truck = member3.to_member3_truck(internal_candidate())
    assert set(truck) == MEMBER3_TRUCK_FIELDS
    assert truck["eta_minutes"] == 3 and isinstance(truck["eta_minutes"], int)
    assert truck["distance_km"] == 1.08
    assert "score" not in truck and "reasons" not in truck


def test_member3s_own_mock_response_fits_our_models():
    mock = MockDispatchClient().request_recommendation({"reference": "BLR-CMP-1024"})
    assert RecommendedTruck(**mock["recommended_truck"])                           # the shape they already expect
    assert set(RecommendedTruck.model_fields) == MEMBER3_TRUCK_FIELDS
    assert set(mock["recommended_truck"]) == MEMBER3_TRUCK_FIELDS


# ---------------------------------------------------------------- the real flow
class RecordingDispatcher:
    """Stands in for the HTTP client Member 3 uses; returns what OUR module would return."""
    is_mock = False

    def __init__(self):
        self.recommend_calls, self.approve_calls, self.approve_args = [], [], []
        self.request_status, self.assignment_status = "PENDING_APPROVAL", None
        self.open_follow_ups = 0

    def request_recommendation(self, payload):
        self.recommend_calls.append(payload)
        response = DispatchRequestResponse(
            request_id="DR-5001", status="PENDING_APPROVAL", is_new=True,
            recommended_truck=member3.to_member3_truck(internal_candidate()),
            estimated_quantity_kg=180, estimated_quantity_source="PROVIDED",
            routing_method="STRAIGHT_LINE_ESTIMATE", recommendation_version=1)       # our real create always returns it
        return response.model_dump(mode="json")

    def approve(self, request_id, truck_id=None, recommendation_version=None):     # Member 3's client signature since aa57d35 (M3-R2/R1)
        assert request_id == "DR-5001"
        self.request_status, self.assignment_status = "ASSIGNED", "ASSIGNED"
        self.approve_calls.append(request_id)
        self.approve_args.append({"truck_id": truck_id, "recommendation_version": recommendation_version})
        return {"request_id": request_id, "status": "ASSIGNED"}

    def get_status(self, request_id):
        assert request_id == "DR-5001", "unknown request identity"
        sent = self.recommend_calls[-1]
        return {"request_id": request_id, "status": self.request_status,
                "assignment_status": self.assignment_status, "truck_id": "TR-002" if self.assignment_status else None, "source": sent["source"], "source_id": sent["source_id"],
                "reference": sent.get("reference"), "open_follow_ups": self.open_follow_ups, "cancelled_follow_ups": 0}

    def transition(self, status):
        allowed = {"ASSIGNED": {"ACCEPTED", "EN_ROUTE"}, "ACCEPTED": {"EN_ROUTE"}, "EN_ROUTE": {"ARRIVED"}}
        if status not in allowed.get(self.assignment_status, set()):
            raise ValueError("invalid assignment transition")
        self.assignment_status = status
        if status in {"EN_ROUTE", "ARRIVED"}:
            self.request_status = "IN_PROGRESS"

    def complete(self, *, open_follow_ups=0):
        if self.assignment_status != "ARRIVED":
            raise ValueError("completion requires ARRIVED")
        self.assignment_status, self.request_status = "COMPLETED", "COLLECTED"
        self.open_follow_ups = open_follow_ups


@pytest.fixture
def dispatcher(client):
    recorder = RecordingDispatcher()
    app.dependency_overrides[get_dispatch_client] = lambda: recorder
    return recorder


def test_full_member3_flow_against_our_contract(client, db, dispatcher):
    admin = auth("admin")
    cid = submit_complaint(client)["id"]
    assert client.post(f"/api/complaints/{cid}/verify", headers=admin, json={"decision": "VERIFIED"}).status_code == 200

    # 1. their request payload is valid for our create model, and carries the idempotency key
    shown = client.post(f"/api/complaints/{cid}/dispatch", headers=admin)
    assert shown.status_code == 200, shown.text
    sent = DispatchRequestCreate(**dispatcher.recommend_calls[0])
    assert sent.idempotency_key == ("CITIZEN_COMPLAINT", cid) and sent.reference.startswith("BLR-CMP-")

    # 2. they store and display exactly what we return
    admin_view = shown.json()["dispatch"]
    assert admin_view["request_id"] == "DR-5001"
    assert admin_view["truck"]["truck_id"] == "TR-002" and admin_view["truck"]["registration"] == "KA-01-FD-0002"
    assert set(db.rows("complaints")[0]["assigned_truck_info"]) == MEMBER3_TRUCK_FIELDS | {"is_mock"}

    # 3. approve is called with the request id we issued, the truck they were shown and the version they hold
    approved = client.post(f"/api/complaints/{cid}/dispatch/approve", headers=admin)
    assert approved.status_code == 200 and dispatcher.approve_calls == ["DR-5001"]
    assert dispatcher.approve_args[0]["truck_id"] == "TR-002"                       # the truck the official saw is the truck reserved
    assert dispatcher.approve_args[0]["recommendation_version"] == 1                 # the version we quoted them is the one they send back
    assert approved.json()["status"] == "ASSIGNED"

    # 4. the citizen sees only registration / eta - nothing about driver, capacity or distance
    citizen = client.get(f"/api/complaints/{cid}", headers=auth("asha")).json()
    assert set(citizen["collection"]) == {"registration", "eta_minutes", "assigned_at", "is_mock"}
    assert "Demo Driver" not in str(citizen) and "available_capacity" not in str(citizen)

    # 5. our callback payloads are accepted by their real endpoint, in order, and are repeatable
    callback = lambda status: client.post(  # noqa: E731
        "/api/integrations/collection-status", headers={"X-Integration-Key": INTEGRATION_KEY},
        json=member3.build_collection_status(cid, "DR-5001", status))
    assert dispatcher.get_status("DR-5001")["status"] == "ASSIGNED"
    dispatcher.transition("ACCEPTED")
    dispatcher.transition("EN_ROUTE")
    assert callback("IN_PROGRESS").json() == {"status": "IN_PROGRESS"}
    dispatcher.transition("ARRIVED")
    dispatcher.complete()
    assert callback("COLLECTED").json() == {"status": "RESOLVED"}
    assert callback("COLLECTED").status_code == 200                                  # idempotent on their side
    final = client.get(f"/api/complaints/{cid}", headers=auth("asha")).json()
    assert final["status"] == "RESOLVED"

    # 6. citizen-visible notification text contains no dispatch internals
    messages = " ".join(n["message"] for n in client.get("/api/notifications", headers=auth("asha")).json()["items"])
    for leak in ("TR-002", "KA-01-FD", "Demo Driver", "DR-5001", "180"):
        assert leak not in messages, leak


def test_callback_before_assignment_is_refused_by_member3(client, db, dispatcher):
    """Documents the ordering rule: IN_PROGRESS is only legal once THEY have set ASSIGNED (approval via their flow)."""
    cid = submit_complaint(client)["id"]
    client.post(f"/api/complaints/{cid}/verify", headers=auth("admin"), json={"decision": "VERIFIED"})
    client.post(f"/api/complaints/{cid}/dispatch", headers=auth("admin"))      # recommended, not yet approved
    response = client.post("/api/integrations/collection-status", headers={"X-Integration-Key": INTEGRATION_KEY},
                           json=member3.build_collection_status(cid, "DR-5001", "IN_PROGRESS"))
    assert response.status_code == 409                                         # VERIFIED -> IN_PROGRESS is illegal for them


def test_recording_fleet_rejects_premature_completion_and_skipped_transitions():
    fleet = RecordingDispatcher()
    fleet.recommend_calls.append({"source": "CITIZEN_COMPLAINT", "source_id": "complaint-1"})
    fleet.approve("DR-5001")
    assert fleet.get_status("DR-5001")["status"] == "ASSIGNED"
    with pytest.raises(ValueError, match="requires ARRIVED"):
        fleet.complete()
    with pytest.raises(ValueError, match="invalid assignment"):
        fleet.transition("ARRIVED")
    for state in ["ACCEPTED", "EN_ROUTE", "ARRIVED"]:
        fleet.transition(state)
    fleet.complete(open_follow_ups=1)
    result = fleet.get_status("DR-5001")
    assert result["status"] == "COLLECTED" and result["open_follow_ups"] == 1
    with pytest.raises(AssertionError, match="unknown request"):
        fleet.get_status("DR-9999")
