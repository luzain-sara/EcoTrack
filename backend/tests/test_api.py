import httpx
import pytest

from app.config import get_settings
from tests.conftest import (INTEGRATION_KEY, PNG, auth, complaint_form, submit_complaint,
                            submit_incident)


def verify(client, complaint_id, who="admin", **body):
    body = {"decision": "VERIFIED", **body}
    return client.post(f"/api/complaints/{complaint_id}/verify", headers=auth(who), json=body)


# ---------------------------------------------------------------- health & auth
def test_health(client):
    assert client.get("/health").json() == {"status": "healthy"}


@pytest.mark.parametrize("path", ["/api/users/me", "/api/complaints/my", "/api/notifications",
                                  "/api/admin/complaints", "/api/admin/incidents"])
def test_login_required(client, path):
    assert client.get(path).status_code == 401
    assert client.get(path, headers=auth("forged-token")).status_code == 401


def test_profile_read_and_update(client):
    assert client.get("/api/users/me", headers=auth("asha")).json()["role"] == "citizen"
    response = client.patch("/api/users/me", headers=auth("asha"),
                            json={"full_name": "Asha K", "ward": "Jayanagar"})
    assert response.status_code == 200
    assert response.json()["ward"] == "Jayanagar"


@pytest.mark.parametrize("field, value", [("role", "admin"), ("is_incident_officer", True), ("id", "x")])
def test_user_cannot_change_own_role(client, db, field, value):
    response = client.patch("/api/users/me", headers=auth("asha"), json={field: value})
    assert response.status_code == 422
    assert db.rows("profiles")[0]["role"] == "citizen"


@pytest.mark.parametrize("who", ["asha", "driver"])
def test_non_admins_blocked_from_admin_endpoints(client, who):
    complaint = submit_complaint(client)
    cid = complaint["id"]
    assert client.get("/api/admin/complaints", headers=auth(who)).status_code == 403
    assert client.patch(f"/api/complaints/{cid}", headers=auth(who), json={"priority": "LOW"}).status_code == 403
    assert verify(client, cid, who=who).status_code == 403
    assert client.post(f"/api/complaints/{cid}/dispatch", headers=auth(who)).status_code == 403
    assert client.post(f"/api/complaints/{cid}/dispatch/approve", headers=auth(who)).status_code == 403
    assert client.get("/api/bins/BIN-001", headers=auth(who)).status_code == 403


# ---------------------------------------------------------------- submission
def test_submit_complaint_with_image(client, db):
    created = submit_complaint(client, files={"image": ("photo.png", PNG, "image/png")}, bin_id="bin-001")
    assert created["tracking_id"].startswith("BLR-CMP-")
    assert created["status"] == "SUBMITTED"
    assert len(db.files) == 1

    detail = client.get(f"/api/complaints/{created['id']}", headers=auth("asha")).json()
    assert detail["images"][0]["url"].startswith("https://")
    assert detail["history"][0]["new_status"] == "SUBMITTED"
    assert detail["priority"] is None and detail["bin_info"] is None  # admin-only fields

    admin_view = client.get(f"/api/complaints/{created['id']}", headers=auth("admin")).json()
    assert admin_view["bin_info"]["is_mock"] is True
    assert admin_view["citizen"]["full_name"] == "Asha"


def test_uncollected_garbage_category_accepted(client):
    submit_complaint(client, category="UNCOLLECTED_GARBAGE")


@pytest.mark.parametrize("overrides", [
    {"category": "ALIENS"}, {"description": "short"}, {"description": "          "},
    {"address": ""}, {"latitude": "200"}, {"longitude": "abc"},
])
def test_submit_validation(client, db, overrides):
    response = client.post("/api/complaints", headers=auth("asha"), data=complaint_form(**overrides))
    assert response.status_code == 422
    assert not db.rows("complaints")


def test_reject_fake_image(client, db):
    response = client.post("/api/complaints", headers=auth("asha"), data=complaint_form(),
                           files={"image": ("evil.png", b"<script>alert(1)</script>", "image/png")})
    assert response.status_code == 422
    assert not db.files and not db.rows("complaints")


def test_reject_oversized_image(client):
    big = PNG + b"0" * (5 * 1024 * 1024)
    response = client.post("/api/complaints", headers=auth("asha"), data=complaint_form(),
                           files={"image": ("big.png", big, "image/png")})
    assert response.status_code == 413


def test_submission_rate_limit(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "complaints_per_hour", 2)
    submit_complaint(client)
    submit_complaint(client)
    assert client.post("/api/complaints", headers=auth("asha"), data=complaint_form()).status_code == 429


# ---------------------------------------------------------------- privacy
def test_citizen_cannot_see_others_complaint(client):
    created = submit_complaint(client, "asha")
    assert client.get(f"/api/complaints/{created['id']}", headers=auth("bala")).status_code == 404
    assert client.get("/api/complaints/my", headers=auth("bala")).json() == []
    assert client.get("/api/complaints/my/stats", headers=auth("bala")).json()["total"] == 0
    assert len(client.get("/api/complaints/my", headers=auth("asha")).json()) == 1


def test_internal_notes_hidden_from_citizen(client):
    cid = submit_complaint(client)["id"]
    client.patch(f"/api/complaints/{cid}", headers=auth("admin"), json={"internal_note": "Repeat offender area"})
    assert "Repeat offender" not in client.get(f"/api/complaints/{cid}", headers=auth("asha")).text
    assert "Repeat offender" in client.get(f"/api/complaints/{cid}", headers=auth("admin")).text


# ---------------------------------------------------------------- review & dispatch
def test_full_lifecycle(client):
    cid = submit_complaint(client)["id"]
    admin = auth("admin")

    assert client.patch(f"/api/complaints/{cid}", headers=admin, json={"status": "UNDER_REVIEW"}).status_code == 200
    assert verify(client, cid).json()["status"] == "VERIFIED"

    recommendation = client.post(f"/api/complaints/{cid}/dispatch", headers=admin).json()
    assert recommendation["status"] == "VERIFIED"
    assert recommendation["dispatch"]["truck"]["is_mock"] is True
    # The citizen sees no truck until an official approves it
    assert client.get(f"/api/complaints/{cid}", headers=auth("asha")).json()["collection"] is None

    approved = client.post(f"/api/complaints/{cid}/dispatch/approve", headers=admin).json()
    assert approved["status"] == "ASSIGNED"
    mine = client.get(f"/api/complaints/{cid}", headers=auth("asha")).json()
    assert mine["collection"]["registration"] == "KA-01-MOCK-0001"
    assert mine["dispatch"] is None

    client.patch(f"/api/complaints/{cid}", headers=admin, json={"status": "IN_PROGRESS"})
    done = client.patch(f"/api/complaints/{cid}", headers=admin,
                        json={"status": "RESOLVED", "resolution_notes": "Cleared by evening"}).json()
    assert done["status"] == "RESOLVED" and done["resolved_at"]

    titles = [n["title"] for n in client.get("/api/notifications", headers=auth("asha")).json()["items"]]
    for expected in ["Complaint submitted", "Complaint verified", "Complaint assigned",
                     "Complaint in progress", "Complaint resolved"]:
        assert expected in titles
    assert client.get("/api/complaints/my/stats", headers=auth("asha")).json()["resolved"] == 1


@pytest.mark.parametrize("status, code", [("RESOLVED", 409), ("IN_PROGRESS", 409),
                                          ("ASSIGNED", 409), ("VERIFIED", 422)])
def test_illegal_status_jumps(client, status, code):
    cid = submit_complaint(client)["id"]
    response = client.patch(f"/api/complaints/{cid}", headers=auth("admin"), json={"status": status})
    assert response.status_code == code


def test_dispatch_requires_verification(client):
    cid = submit_complaint(client)["id"]
    assert client.post(f"/api/complaints/{cid}/dispatch", headers=auth("admin")).status_code == 409
    assert client.post(f"/api/complaints/{cid}/dispatch/approve", headers=auth("admin")).status_code == 409


def test_reject_needs_reason_and_notifies(client):
    cid = submit_complaint(client)["id"]
    assert verify(client, cid, decision="REJECTED").status_code == 422
    rejected = verify(client, cid, decision="REJECTED", note="Photo does not show garbage").json()
    assert rejected["rejection_reason"] == "Photo does not show garbage"
    note = client.get("/api/notifications", headers=auth("asha")).json()["items"][0]
    assert note["title"] == "Complaint rejected" and "Photo does not show" in note["message"]
    assert verify(client, cid).status_code == 409  # rejected is final


def test_mark_duplicate(client):
    original = submit_complaint(client)
    copy = submit_complaint(client, "bala")
    assert verify(client, copy["id"], decision="DUPLICATE", duplicate_of="BLR-CMP-9").status_code == 422
    assert verify(client, copy["id"], decision="DUPLICATE", duplicate_of=copy["tracking_id"]).status_code == 422
    result = verify(client, copy["id"], decision="DUPLICATE", duplicate_of=original["tracking_id"]).json()
    assert result["duplicate_of_tracking_id"] == original["tracking_id"]


def test_admin_filters(client):
    submit_complaint(client, area="Indiranagar")
    submit_complaint(client, area="Jayanagar", category="HAZARDOUS_WASTE")

    def count(query):
        return client.get(f"/api/admin/complaints?{query}", headers=auth("admin")).json()["total"]

    assert count("") == 2
    assert count("area=indira") == 1
    assert count("category=HAZARDOUS_WASTE") == 1
    assert count("status=RESOLVED") == 0
    assert count("from=2000-01-01&to=2000-01-02") == 0


# ---------------------------------------------------------------- Member 2 callback
def test_collection_callback(client):
    cid = submit_complaint(client)["id"]
    verify(client, cid)
    client.post(f"/api/complaints/{cid}/dispatch", headers=auth("admin"))
    approved = client.post(f"/api/complaints/{cid}/dispatch/approve", headers=auth("admin")).json()
    body = {"source_id": cid, "request_id": approved["dispatch"]["request_id"], "status": "COLLECTED"}
    url = "/api/integrations/collection-status"

    assert client.post(url, json=body).status_code == 401
    assert client.post(url, json=body, headers={"X-Integration-Key": "wrong"}).status_code == 401
    good = {"X-Integration-Key": INTEGRATION_KEY}
    assert client.post(url, json={**body, "request_id": "other"}, headers=good).status_code == 409
    assert client.post(url, json=body, headers=good).json() == {"status": "RESOLVED"}
    assert client.post(url, json=body, headers=good).status_code == 200  # safe to repeat


def test_collection_callback_is_strict(client):
    """Documented in docs/INTEGRATION_GUIDE.md: Member 2 must send exactly these fields, after approval."""
    cid = submit_complaint(client)["id"]
    verify(client, cid)
    requested = client.post(f"/api/complaints/{cid}/dispatch", headers=auth("admin")).json()
    request_id = requested["dispatch"]["request_id"]
    url, good = "/api/integrations/collection-status", {"X-Integration-Key": INTEGRATION_KEY}
    body = {"source_id": cid, "request_id": request_id, "status": "IN_PROGRESS"}

    # recommended but not yet approved by an official: the complaint is still VERIFIED
    assert client.post(url, json=body, headers=good).status_code == 409
    client.post(f"/api/complaints/{cid}/dispatch/approve", headers=auth("admin"))

    assert client.post(url, json={**body, "extra": 1}, headers=good).status_code == 422
    assert client.post(url, json={**body, "status": "DONE"}, headers=good).status_code == 422
    assert client.post(url, json={**body, "notes": "x" * 1001}, headers=good).status_code == 422
    assert client.post(url, json={**body, "source_id": "not-a-uuid"}, headers=good).status_code == 404
    assert client.post(url, json=body, headers=good).json() == {"status": "IN_PROGRESS"}


def test_outgoing_calls_never_carry_the_incoming_key(monkeypatch, db):
    from app.services import bins, dispatch

    settings = get_settings()
    monkeypatch.setattr(settings, "bin_api_url", "https://bins.invalid")
    monkeypatch.setattr(settings, "bin_api_key", "bin-key")
    monkeypatch.setattr(settings, "dispatch_api_url", "https://trucks.invalid")
    monkeypatch.setattr(settings, "dispatch_api_key", "truck-key")
    sent = []

    def fake_get(url, headers, timeout):
        sent.append(headers)
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(bins.httpx, "get", fake_get)
    assert bins.get_bin("BIN-001") is None
    assert sent == [{"X-Integration-Key": "bin-key"}]
    assert dispatch.get_dispatch_client().headers == {"X-Integration-Key": "truck-key"}


# ---------------------------------------------------------------- incidents
def test_incident_access_restrictions(client):
    created = submit_incident(client, files={"evidence": ("e.png", PNG, "image/png")})
    url = f"/api/incidents/{created['id']}"

    # another citizen, a driver and an ordinary admin see nothing
    for who in ["bala", "driver", "admin"]:
        assert client.get(url, headers=auth(who)).status_code == 404
    for who in ["asha", "driver", "admin"]:
        assert client.get("/api/admin/incidents", headers=auth(who)).status_code == 403
        assert client.patch(f"{url}/status", headers=auth(who),
                            json={"status": "CLOSED", "note": "close it"}).status_code == 403
        assert client.post(f"{url}/referral", headers=auth(who),
                           json={"police_station": "Sample", "summary": "x" * 20}).status_code == 403
        assert client.get(f"{url}/summary", headers=auth(who)).status_code == 403

    reporter_view = client.get(url, headers=auth("asha")).json()
    assert reporter_view["evidence_url"] is None and reporter_view["reporter"] is None
    officer_view = client.get(url, headers=auth("officer")).json()
    assert officer_view["evidence_url"] and officer_view["reporter"]["full_name"] == "Asha"


def test_incident_referral_flow(client, db):
    created = submit_incident(client)
    url = f"/api/incidents/{created['id']}"
    officer = auth("officer")
    referral = {"police_station": "Sample Police Station", "summary": "Object found beside public bins."}

    assert client.post(f"{url}/referral", headers=officer, json=referral).status_code == 409  # review first
    client.patch(f"{url}/status", headers=officer,
                 json={"status": "UNDER_REVIEW", "note": "Private officer remark"})
    assert client.patch(f"{url}/status", headers=officer,
                        json={"status": "REFERRED", "note": "no shortcut"}).status_code == 409

    referred = client.post(f"{url}/referral", headers=officer, json=referral)
    assert referred.status_code == 201
    assert referred.json()["referral"]["is_simulated"] is True
    assert "SIMULATED" in referred.json()["referral"]["disclaimer"]
    assert client.post(f"{url}/referral", headers=officer, json=referral).status_code == 409

    reporter = client.get(url, headers=auth("asha"))
    assert reporter.json()["status"] == "REFERRED"
    assert reporter.json()["referral_reference"].startswith("SIM-REF-")
    assert "Private officer remark" not in reporter.text
    assert "Sample Police Station" not in reporter.text

    assert client.get(url, headers=officer).status_code == 200
    summary = client.get(f"{url}/summary", headers=officer).json()["content"]
    assert "No FIR has been filed" in summary

    actions = {row["action"] for row in db.rows("audit_logs")}
    assert {"INCIDENT_SUBMITTED", "INCIDENT_VIEWED", "INCIDENT_STATUS_CHANGED",
            "REFERRAL_CREATED", "INCIDENT_SUMMARY_EXPORTED"} <= actions
    assert not db.rows("complaints")  # an incident never becomes a collection request


def test_incident_notifications_are_private(client):
    submit_incident(client)
    officer_notes = client.get("/api/notifications", headers=auth("officer")).json()["items"]
    assert officer_notes[0]["title"] == "New serious incident"
    assert "sealed box" not in str(officer_notes)
    for who in ["bala", "admin", "driver"]:
        assert client.get("/api/notifications", headers=auth(who)).json()["items"] == []


# ---------------------------------------------------------------- notifications
def test_mark_notifications_read(client):
    submit_complaint(client)
    page = client.get("/api/notifications", headers=auth("asha")).json()
    note_id = page["items"][0]["id"]
    assert page["unread_count"] == 1
    assert client.patch(f"/api/notifications/{note_id}", headers=auth("bala"),
                        json={"is_read": True}).status_code == 404
    assert client.patch(f"/api/notifications/{note_id}", headers=auth("asha"),
                        json={"is_read": True}).json()["is_read"] is True
    assert client.get("/api/notifications", headers=auth("asha")).json()["unread_count"] == 0
    submit_complaint(client)
    assert client.post("/api/notifications/read-all", headers=auth("asha")).status_code == 204
    assert client.get("/api/notifications?unread=true", headers=auth("asha")).json()["items"] == []
