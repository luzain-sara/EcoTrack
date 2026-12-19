import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.db import get_db
from app.main import app
from tests.fake_supabase import FakeDatabase

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64
INTEGRATION_KEY = "test-integration-key"


@pytest.fixture
def db(monkeypatch):
    # Settings are fixed here so a developer's real backend/.env cannot affect tests
    settings = get_settings()
    monkeypatch.setattr(settings, "integration_api_key", INTEGRATION_KEY)
    monkeypatch.setattr(settings, "dispatch_api_url", "")
    monkeypatch.setattr(settings, "bin_api_url", "")
    monkeypatch.setattr(settings, "complaints_per_hour", 10)
    monkeypatch.setattr(settings, "incidents_per_hour", 5)

    fake = FakeDatabase()
    fake.add_user("asha", name="Asha")
    fake.add_user("bala", name="Bala")
    fake.add_user("admin", role="admin", name="Admin")
    fake.add_user("officer", role="admin", officer=True, name="Officer")
    fake.add_user("driver", role="driver", name="Driver")
    app.dependency_overrides[get_db] = lambda: fake
    yield fake
    app.dependency_overrides.clear()


@pytest.fixture
def client(db):
    return TestClient(app)


def auth(who):
    return {"Authorization": f"Bearer {who}"}


def complaint_form(**overrides):
    return {
        "category": "ROAD_DUMPING", "description": "Large pile of garbage on the footpath",
        "address": "12th Main Road", "area": "Indiranagar",
        "latitude": "12.9719", "longitude": "77.6412", **overrides,
    }


def submit_complaint(client, who="asha", files=None, **overrides):
    response = client.post("/api/complaints", headers=auth(who), data=complaint_form(**overrides), files=files)
    assert response.status_code == 201, response.text
    return response.json()


def submit_incident(client, who="asha", files=None, **overrides):
    form = {
        "category": "SUSPICIOUS_OBJECT", "description": "Unattended sealed box near the bins",
        "address": "Market Road", "latitude": "12.97", "longitude": "77.59",
        "immediate_danger": "true", **overrides,
    }
    response = client.post("/api/incidents", headers=auth(who), data=form, files=files)
    assert response.status_code == 201, response.text
    return response.json()
