"""Member 2 foundation: module wiring, errors, settings, constants, schemas, time helpers."""
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import get_args

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.constants import ComplaintCategory, IncidentCategory
from app.fleet import constants as c
from app.fleet import domain
from app.fleet.errors import FleetError, fleet_error_handler
from app.fleet.schemas import (DispatchRequestCreate, DispatchRequestResponse, GpsUpdate, TruckOut)
from app.fleet.settings import FleetSettings
from app.main import app
from tests.conftest import auth

MIGRATION = (Path(__file__).resolve().parents[2] / "supabase" / "migrations" / "002_member2_fleet_dispatch.sql").read_text(encoding="utf-8")
NOW = datetime(2026, 12, 19, 9, 30, tzinfo=timezone.utc)


# ---------------------------------------------------------------- wiring
def test_health_is_public_and_reveals_nothing(client):
    response = client.get("/api/fleet/health")
    assert response.status_code == 200
    assert response.json() == {"module": "fleet", "status": "ok", "stage": "operations"}


def test_phase2_routes_exist_and_unbuilt_routes_do_not(client):
    paths = set(client.get("/openapi.json").json()["paths"])
    assert {"/api/fleet/health", "/api/fleet/trucks", "/api/dispatch/requests", "/api/driver/me"} <= paths
    assert "/api/dispatch/requests/{request_id}/recommendation" in paths          # Phase 3
    # Phase 5: the simulator exists but is gated by DEMO_MODE (tests in test_fleet_simulator.py)
    assert {"/api/fleet/simulator/status", "/api/fleet/simulator/tick", "/api/driver/assignments/{assignment_id}"} <= paths
    assert not {p for p in paths if "demo/reset" in p}          # no destructive reset exists
    assert client.post("/api/dispatch/requests/DR-1/recommend").status_code in (404, 405)


def test_member3_routes_and_error_shape_are_untouched(client):
    assert client.get("/health").json() == {"status": "healthy"}
    assert client.get("/api/users/me").status_code == 401
    bad = client.patch("/api/users/me", headers=auth("asha"), json={"role": "admin"})
    assert bad.status_code == 422 and isinstance(bad.json()["detail"], list) and "code" not in bad.json()


def test_fleet_error_body():
    mini = FastAPI()
    mini.add_exception_handler(FleetError, fleet_error_handler)

    @mini.get("/boom")
    def boom():
        raise FleetError(409, "INSUFFICIENT_CAPACITY", "Truck has 50 kg free", {"available_kg": 50, "required_kg": 180})

    @mini.get("/auth")
    def unauthorised():
        raise FleetError(401, "INVALID_INTEGRATION_KEY", "bad key")

    client = TestClient(mini)
    response = client.get("/boom")
    assert response.status_code == 409
    assert response.json() == {"detail": "Truck has 50 kg free", "code": "INSUFFICIENT_CAPACITY",
                               "extra": {"available_kg": 50, "required_kg": 180}}
    assert client.get("/auth").headers["www-authenticate"] == "Bearer"


# ---------------------------------------------------------------- settings
def test_settings_defaults_are_safe(monkeypatch):
    for name in ("FLEET_MEMBER1_KEY", "FLEET_GPS_KEY", "DEMO_MODE", "GPS_STALE_AFTER_SECONDS"):
        monkeypatch.delenv(name, raising=False)
    s = FleetSettings(_env_file=None)
    assert s.fleet_member1_key == "" and s.fleet_gps_key == ""      # no default secrets
    assert s.demo_mode is False
    assert (s.gps_stale_after_seconds, s.max_active_assignments) == (120, 3)
    assert s.osrm_base_url == ""


def test_settings_read_env_and_ignore_other_members_keys(monkeypatch):
    monkeypatch.setenv("GPS_STALE_AFTER_SECONDS", "90")
    monkeypatch.setenv("INTEGRATION_API_KEY", "member3-secret")      # belongs to Member 3: must be ignored
    s = FleetSettings(_env_file=None)
    assert s.gps_stale_after_seconds == 90


# ---------------------------------------------------------------- constants stay in sync
def test_categories_match_member3_and_serious_incidents_are_excluded():
    assert c.WASTE_CATEGORIES == set(get_args(ComplaintCategory))
    assert c.SERIOUS_INCIDENT_CATEGORIES == set(get_args(IncidentCategory)) - {"OTHER"}
    assert not (c.WASTE_CATEGORIES & c.SERIOUS_INCIDENT_CATEGORIES)
    assert set(c.CATEGORY_DEFAULT_KG) == c.WASTE_CATEGORIES


def sql_values(pattern: str) -> set[str]:
    match = re.search(pattern, MIGRATION, re.S)
    assert match, f"pattern not found in migration: {pattern}"
    return set(re.findall(r"'([A-Z_]+)'", match.group(1)))


@pytest.mark.parametrize("pattern, literal", [
    (r"status\s+text not null default 'ACTIVE'\s+check \(status in \(([^)]*)\)", c.TruckStatus),
    (r"source_type\s+text not null\s+check \(source_type in \(([^)]*)\)", c.RequestSource),
    (r"status\s+text not null default 'OPEN' check \(status in \(([^)]*)\)", c.RequestStatus),
    (r"status\s+text not null default 'ASSIGNED' check \(status in \(([^)]*)\)", c.AssignmentStatus),
    (r"priority\s+text not null default 'MEDIUM' check \(priority in \(([^)]*)\)", c.Priority),
    (r"kind\s+text not null check \(kind in \(([^)]*)\)", c.AssistanceKind),
    (r"last_gps_source\s+text check \(last_gps_source in \(([^)]*)\)", c.GpsSource),
])
def test_python_enums_match_the_sql_check_constraints(pattern, literal):
    assert sql_values(pattern) == set(get_args(literal))


def test_sql_category_list_matches_python():
    assert sql_values(r"category\s+text not null check \(category in \(([^)]*)\)") == c.WASTE_CATEGORIES


# ---------------------------------------------------------------- request schema
def member3_payload(**overrides):
    # exactly what Member 3 sends today (services/dispatch.py via routers/admin_complaints.py)
    return {"source": "CITIZEN_COMPLAINT", "source_id": "5b1f7c2e-1d0a-4c1e-9d3f-0a1b2c3d4e5f",
            "reference": "BLR-CMP-1024", "latitude": 12.9784, "longitude": 77.6408,
            "category": "OVERFLOWING_BIN", "priority": "HIGH", **overrides}


def test_member3_payload_is_accepted_unchanged():
    req = DispatchRequestCreate(**member3_payload())
    assert req.idempotency_key == ("CITIZEN_COMPLAINT", "5b1f7c2e-1d0a-4c1e-9d3f-0a1b2c3d4e5f")
    assert req.estimated_quantity_kg is None and req.priority == "HIGH"


def test_defaults_and_unknown_fields():
    req = DispatchRequestCreate(**member3_payload(priority=None) | {"priority": "MEDIUM", "future_field": 1})
    assert req.priority == "MEDIUM"          # unknown fields from callers are ignored (additive contract)
    assert DispatchRequestCreate(**{k: v for k, v in member3_payload().items() if k != "priority"}).priority == "MEDIUM"


@pytest.mark.parametrize("bad", [
    {"latitude": 91}, {"latitude": -91}, {"longitude": 181}, {"longitude": -181},
    {"source_id": ""}, {"source_id": "x" * 65}, {"source": "DRIVER_ASSISTANCE"}, {"source": "FAX"},
    {"priority": "URGENT"}, {"estimated_quantity_kg": 0}, {"estimated_quantity_kg": -5},
    {"estimated_quantity_kg": 2001}, {"category": "NOT_A_CATEGORY"},
])
def test_invalid_requests_are_rejected(bad):
    with pytest.raises(ValidationError):
        DispatchRequestCreate(**member3_payload(**bad))


@pytest.mark.parametrize("category", sorted(c.SERIOUS_INCIDENT_CATEGORIES))
def test_serious_incidents_are_never_dispatchable(category):
    with pytest.raises(ValidationError, match="SERIOUS_INCIDENT_NOT_DISPATCHABLE"):
        DispatchRequestCreate(**member3_payload(category=category))


def test_hazardous_waste_is_a_normal_category():
    assert DispatchRequestCreate(**member3_payload(category="HAZARDOUS_WASTE")).category == "HAZARDOUS_WASTE"


# ---------------------------------------------------------------- capacity invariants
def truck(**overrides):
    base = dict(truck_id="TR-002", registration="KA-01-FD-0002", status="ACTIVE",
                max_capacity_kg=500, current_load_kg=200, reserved_kg=100)
    return TruckOut(**(base | overrides))


def test_capacity_formula_and_percentages():
    t = truck()
    assert t.available_capacity_kg == 200
    assert (t.utilization_pct, t.committed_pct) == (40.0, 60.0)
    assert truck(truck_id="TR-001", current_load_kg=450, reserved_kg=0).available_capacity_kg == 50
    assert truck(truck_id="TR-003", current_load_kg=100, reserved_kg=50).available_capacity_kg == 350


@pytest.mark.parametrize("bad", [
    {"current_load_kg": 450, "reserved_kg": 100}, {"current_load_kg": -1}, {"reserved_kg": -1},
    {"max_capacity_kg": 0}, {"max_capacity_kg": -5}, {"status": "BROKEN"},
])
def test_capacity_invariant_is_enforced_by_the_schema(bad):
    with pytest.raises(ValidationError):
        truck(**bad)


def test_exactly_full_is_allowed_and_overflow_is_not():
    assert truck(current_load_kg=400, reserved_kg=100).available_capacity_kg == 0
    assert domain.capacity_violations(500, 400.01, 100)


# ---------------------------------------------------------------- serialization
def response_fixture(**overrides):
    return {"request_id": "DR-5001", "status": "PENDING_APPROVAL", "is_new": True,
            "recommended_truck": {"truck_id": "TR-002", "registration": "KA-01-FD-0002",
                                  "driver_name": "Demo Driver 2", "distance_km": 1.08,
                                  "available_capacity_kg": 200, "eta_minutes": 3},
            "estimated_quantity_kg": 180, "estimated_quantity_source": "PROVIDED",
            "routing_method": "STRAIGHT_LINE_ESTIMATE", **overrides}


def test_response_serialises_numbers_as_numbers_and_utc_with_z():
    ist = timezone(timedelta(hours=5, minutes=30))
    model = DispatchRequestResponse(**response_fixture(recommended_at=datetime(2026, 12, 19, 15, 0, tzinfo=ist),
                                                       estimated_quantity_kg=180.126))
    data = model.model_dump(mode="json")
    assert data["recommended_at"] == "2026-12-19T09:30:00Z"
    assert data["estimated_quantity_kg"] == 180.13 and isinstance(data["estimated_quantity_kg"], float)
    assert isinstance(data["recommended_truck"]["available_capacity_kg"], float)
    assert '"180.13"' not in model.model_dump_json()               # never a JSON string


def test_no_truck_outcome_is_representable():
    model = DispatchRequestResponse(**response_fixture(status="NO_TRUCK_AVAILABLE", recommended_truck=None,
                                                       rejected=[{"truck_id": "TR-001", "reasons": [
                                                           {"code": "INSUFFICIENT_CAPACITY", "message": "x"}]}]))
    assert model.recommended_truck is None and model.rejected[0].truck_id == "TR-001"


def test_naive_timestamps_are_rejected():
    with pytest.raises(ValidationError):
        GpsUpdate(latitude=12.9, longitude=77.6, recorded_at=datetime(2026, 12, 19, 9, 30))
    with pytest.raises(ValidationError):
        DispatchRequestResponse(**response_fixture(recommended_at="2026-12-19T09:30:00"))


# ---------------------------------------------------------------- GPS validation & time
def test_gps_update_validation():
    ok = GpsUpdate(latitude=12.9805, longitude=77.634, recorded_at="2026-12-19T15:00:00+05:30", source="SIMULATOR")
    assert ok.recorded_at == NOW
    for bad in ({"latitude": 91}, {"longitude": -181}, {"source": "PIGEON"}, {"bogus": 1}):
        with pytest.raises(ValidationError):
            GpsUpdate(**({"latitude": 12.9, "longitude": 77.6} | bad))


def test_future_gps_timestamps_are_rejected_with_a_clock_that_is_injected():
    assert domain.validate_gps_timestamp(NOW + timedelta(seconds=60), NOW) == NOW + timedelta(seconds=60)
    with pytest.raises(FleetError) as error:
        domain.validate_gps_timestamp(NOW + timedelta(seconds=61), NOW)
    assert (error.value.status_code, error.value.code) == (422, "TIMESTAMP_IN_FUTURE")
    with pytest.raises(ValueError):
        domain.validate_gps_timestamp(datetime(2026, 12, 19, 9, 30), NOW)


@pytest.mark.parametrize("age, expected", [(0, "FRESH"), (120, "FRESH"), (121, "STALE"), (3600, "STALE")])
def test_gps_freshness_threshold_is_inclusive(age, expected):
    assert domain.gps_freshness(NOW - timedelta(seconds=age), NOW - timedelta(seconds=age), NOW) == expected


def test_gps_freshness_cannot_be_gamed_by_device_clocks():
    assert domain.gps_freshness(None, None, NOW) == "NO_FIX"
    # device clock ahead: measured from when the server received it
    assert domain.gps_freshness(NOW + timedelta(seconds=50), NOW - timedelta(seconds=300), NOW) == "STALE"
    # device clock behind: the (older) device time wins, so it is not treated as fresher than it is
    assert domain.gps_freshness(NOW - timedelta(seconds=500), NOW, NOW) == "STALE"


def test_estimate_defaults_come_from_one_table():
    assert domain.default_estimate_kg("OVERFLOWING_BIN") == 120
    assert domain.available_capacity_kg(500, 450, 0) == 50
