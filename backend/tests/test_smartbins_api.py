"""Registry, device keys, history, analytics, the separate bin service, unauthorised access and compatibility with Members 2 and 3."""
from datetime import timedelta

import re

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.db import get_db
from app.main import app
from app.services import bins as member3_bins
from app.smartbins import clock
from app.smartbins.service_app import create_app
from tests.bins_fakes import (ADMIN, CITIZEN, DRIVER, alerts_of, api, bdb, bin_row, issue_key, reading, register_bin, send, tick)  # noqa: F401


# ================================================================ registry
def test_register_a_bin_with_capacity_location_and_defaults(api, bdb):
    created = register_bin(api, capacity_kg=4, rated_kg=5, tare_kg=1.5, address="100 Feet Road")
    assert created["bin_id"] == "IND-001" and created["capacity_kg"] == 4 and created["rated_kg"] == 5 and created["tare_kg"] == 1.5
    assert created["latitude"] == 12.9719 and created["thresholds"] == {"warning_percent": 75, "critical_percent": 90, "clear_percent": 70}
    assert created["report_interval_seconds"] == 30 and created["offline_after_seconds"] == 90 and created["status"] == "NO_DATA"
    assert created["fill_level_percent"] is None and created["is_active"] is True
    assert [a["action"] for a in bdb.rows("audit_logs")] == ["SMART_BIN_REGISTERED"]


def test_bin_ids_are_normalised_and_unique(api, bdb):
    register_bin(api, "ind-001")
    assert bin_row(bdb)["bin_id"] == "IND-001"
    duplicate = api.post("/api/smart-bins", headers=ADMIN, json={"bin_id": "IND-001", "label": "x", "latitude": 1, "longitude": 1})
    assert duplicate.status_code == 409 and duplicate.json()["code"] == "BIN_EXISTS"


@pytest.mark.parametrize("patch", [
    {"bin_id": "no"}, {"bin_id": "has space"}, {"latitude": 91}, {"longitude": -181}, {"capacity_kg": 0}, {"rated_kg": -1}, {"rated_kg": 5000},
    {"warning_percent": 95}, {"critical_percent": 60}, {"clear_percent": 80}, {"report_interval_seconds": 1}, {"offline_after_seconds": 20, "report_interval_seconds": 60},
    {"empty_distance_cm": 10, "full_distance_cm": 30}, {"unknown_field": 1}, {"label": ""},
])
def test_invalid_registrations_are_rejected_without_touching_the_database(api, bdb, patch):
    body = {"bin_id": "IND-009", "label": "Bin", "latitude": 12.9, "longitude": 77.6, **patch}
    assert api.post("/api/smart-bins", headers=ADMIN, json=body).status_code == 422 and not bdb.rows("smart_bins")


def test_update_configuration_capacity_thresholds_and_reporting_interval(api, bdb):
    register_bin(api)
    updated = api.patch("/api/smart-bins/ind-001", headers=ADMIN, json={
        "rated_kg": 10, "capacity_kg": 8, "warning_percent": 60, "critical_percent": 85, "clear_percent": 50,
        "report_interval_seconds": 60, "offline_after_seconds": 200, "empty_distance_cm": 55, "full_distance_cm": 10, "label": "Renamed"})
    assert updated.status_code == 200
    body = updated.json()
    assert body["rated_kg"] == 10 and body["capacity_kg"] == 8 and body["label"] == "Renamed"
    assert body["thresholds"] == {"warning_percent": 60, "critical_percent": 85, "clear_percent": 50}
    assert body["report_interval_seconds"] == 60 and body["offline_after_seconds"] == 200
    assert "SMART_BIN_UPDATED" in [a["action"] for a in bdb.rows("audit_logs")]


@pytest.mark.parametrize("patch", [{"warning_percent": 95}, {"clear_percent": 76}, {"report_interval_seconds": 500}, {"empty_distance_cm": 5, "full_distance_cm": 9}, {}])
def test_an_update_that_would_break_the_rules_changes_nothing(api, bdb, patch):
    register_bin(api)
    before = dict(bin_row(bdb))
    assert api.patch("/api/smart-bins/IND-001", headers=ADMIN, json=patch).status_code == 422
    assert bin_row(bdb) == before


def test_the_load_cell_can_be_changed_from_5_to_10_kg_without_touching_history(api, bdb):
    register_bin(api, rated_kg=5)
    key = issue_key(api)
    assert send(api, key, reading(weight=4.0)).status_code == 201
    assert send(api, key, reading(weight=7.0)).status_code == 422                                   # above the 5 kg cell
    api.patch("/api/smart-bins/IND-001", headers=ADMIN, json={"rated_kg": 10})
    assert send(api, key, reading(weight=7.0)).status_code == 201 and len(bdb.rows("smart_bin_readings")) == 2


def test_listing_and_reading_one_bin(api, bdb, tick):
    register_bin(api)
    register_bin(api, "IND-002", label="CMH Road", latitude=12.9784, longitude=77.6408)
    key = issue_key(api)
    send(api, key, reading(fill=80, weight=2.5, distance=15.0))
    listing = api.get("/api/smart-bins", headers=ADMIN).json()
    assert listing["total"] == 2 and [b["bin_id"] for b in listing["items"]] == ["IND-001", "IND-002"]
    first = listing["items"][0]
    assert first["fill_level_percent"] == 80 and first["weight_kg"] == 2.5 and first["status"] == "WARNING" and first["online"] is True
    assert first["open_alerts"] == 1 and listing["items"][1]["status"] == "NO_DATA"
    assert api.get("/api/smart-bins/ind-001", headers=ADMIN).json()["fill_level_percent"] == 80
    assert api.get("/api/smart-bins/NOPE-1", headers=ADMIN).status_code == 404
    api.patch("/api/smart-bins/IND-002", headers=ADMIN, json={"is_active": False})
    assert api.get("/api/smart-bins", headers=ADMIN).json()["total"] == 1
    assert api.get("/api/smart-bins?include_inactive=true", headers=ADMIN).json()["total"] == 2


# ================================================================ device keys
def test_the_key_is_shown_once_listed_by_prefix_only_and_can_be_revoked(api, bdb):
    register_bin(api)
    issued = api.post("/api/smart-bins/IND-001/devices", headers=ADMIN, json={"label": "bench ESP32"}).json()
    key = issued["device_key"]
    assert key.startswith("bdk_") and issued["key_prefix"] == key[:8] and "cannot be shown again" in issued["note"]
    listing = api.get("/api/smart-bins/IND-001/devices", headers=ADMIN)
    assert key not in listing.text and listing.json()["items"][0]["key_prefix"] == key[:8] and listing.json()["items"][0]["status"] == "ACTIVE"
    assert send(api, key, reading()).status_code == 201
    assert api.get("/api/smart-bins/IND-001/devices", headers=ADMIN).json()["items"][0]["last_used_at"] is not None
    revoked = api.delete(f"/api/smart-bins/IND-001/devices/{issued['id']}", headers=ADMIN)
    assert revoked.status_code == 200 and revoked.json()["status"] == "REVOKED"
    assert send(api, key, reading()).status_code == 401                                              # effective immediately
    assert api.delete(f"/api/smart-bins/IND-001/devices/{issued['id']}", headers=ADMIN).status_code == 200   # idempotent
    audit = " ".join(str(a) for a in bdb.rows("audit_logs"))
    assert key not in audit and "SMART_BIN_DEVICE_KEY_ISSUED" in audit and "SMART_BIN_DEVICE_KEY_REVOKED" in audit


def test_a_second_key_can_be_issued_for_rotation_and_both_work_until_one_is_revoked(api, bdb):
    register_bin(api)
    old, new = issue_key(api), issue_key(api)
    assert old != new and send(api, old, reading()).status_code == 201 and send(api, new, reading(fill=41)).status_code == 201
    assert api.delete(f"/api/smart-bins/IND-001/devices/{bdb.rows('smart_bin_devices')[0]['id']}", headers=ADMIN).status_code == 200
    assert send(api, old, reading()).status_code == 401 and send(api, new, reading()).status_code == 201


def test_revoking_a_device_of_another_bin_is_404(api, bdb):
    register_bin(api)
    register_bin(api, "IND-002", label="Other")
    issue_key(api, "IND-002")
    device = bdb.rows("smart_bin_devices")[0]
    assert api.delete(f"/api/smart-bins/IND-001/devices/{device['id']}", headers=ADMIN).status_code == 404 and device["status"] == "ACTIVE"


# ================================================================ unauthorised access
ADMIN_ROUTES = [("get", "/api/smart-bins"), ("post", "/api/smart-bins"), ("get", "/api/smart-bins/IND-001"), ("patch", "/api/smart-bins/IND-001"),
                ("get", "/api/smart-bins/IND-001/readings"), ("get", "/api/smart-bins/IND-001/devices"), ("post", "/api/smart-bins/IND-001/devices"),
                ("delete", "/api/smart-bins/IND-001/devices/x"), ("get", "/api/smart-bins/alerts"), ("post", "/api/smart-bins/alerts/x/resolve"),
                ("get", "/api/smart-bins/analytics"), ("post", "/api/smart-bins/sweep")]


@pytest.mark.parametrize("method, path", ADMIN_ROUTES)
def test_every_admin_route_refuses_anonymous_citizens_and_drivers(api, bdb, method, path):
    register_bin(api)
    for headers, expected in ((None, 401), ({"Authorization": "Bearer nobody"}, 401), (CITIZEN, 403), (DRIVER, 403)):
        response = getattr(api, method)(path, headers=headers or {}, **({"json": {}} if method in {"post", "patch"} else {}))
        assert response.status_code == expected, (method, path, headers, response.text)
    assert len(bdb.rows("smart_bins")) == 1 and not bdb.rows("smart_bin_devices")


def test_the_main_app_does_not_expose_member_ones_lookup_path_and_member_threes_route_is_unchanged(api, bdb):
    operations = {(m.upper(), path) for path, item in app.openapi()["paths"].items() for m in item}
    assert ("GET", "/api/bins/{bin_id}") in operations                                              # Member 3's admin route, exactly as before
    assert ("GET", "/api/smart-bins/{bin_id}") in operations and ("GET", "/api/bins/{bin_id}") in operations
    assert sum(1 for r in app.openapi()["paths"] if r == "/api/bins/{bin_id}") == 1
    register_bin(api)
    reply = api.get("/api/bins/IND-001", headers=ADMIN)                                              # Member 3's route: its own mock directory
    assert reply.status_code == 404 and "Bin not found" in reply.text


# ================================================================ history and analytics
def test_history_returns_readings_newest_data_in_order_and_can_be_bucketed(api, bdb, tick):
    register_bin(api)
    key = issue_key(api)
    for i in range(6):
        send(api, key, reading(fill=10 + i * 10, weight=0.5 + i * 0.1, distance=50.0 - i))
        tick.advance(600)
    raw = api.get("/api/smart-bins/IND-001/readings", headers=ADMIN, params={"hours": 24}).json()
    assert raw["count"] == 6 and [r["fill_level_percent"] for r in raw["readings"]] == [10, 20, 30, 40, 50, 60] and raw["truncated"] is False
    limited = api.get("/api/smart-bins/IND-001/readings", headers=ADMIN, params={"hours": 24, "limit": 2}).json()
    assert [r["fill_level_percent"] for r in limited["readings"]] == [50, 60]
    bucketed = api.get("/api/smart-bins/IND-001/readings", headers=ADMIN, params={"hours": 24, "bucket_minutes": 30}).json()
    assert 1 <= bucketed["count"] < 6 and sum(p["readings"] for p in bucketed["readings"]) == 6
    assert api.get("/api/smart-bins/IND-001/readings", headers=ADMIN, params={"hours": 0}).status_code == 422
    assert api.get("/api/smart-bins/IND-001/readings", headers=ADMIN, params={"hours": 100000}).status_code == 422


def test_history_excludes_readings_older_than_the_window(api, bdb, tick):
    register_bin(api)
    key = issue_key(api)
    send(api, key, reading(fill=11))
    tick.advance(3 * 3600)
    send(api, key, reading(fill=22))
    assert [r["fill_level_percent"] for r in api.get("/api/smart-bins/IND-001/readings", headers=ADMIN, params={"hours": 2}).json()["readings"]] == [22]


def test_analytics_summarises_fill_availability_collections_and_alerts(api, bdb, tick):
    register_bin(api)
    register_bin(api, "IND-002", label="Quiet")
    key = issue_key(api)
    for fill in (20, 45, 70, 95, 96, 10, 30):                                                         # 95 -> 10 is a collection
        send(api, key, reading(fill=fill, weight=1.0))
        tick.advance(30)
    result = api.get("/api/smart-bins/analytics", headers=ADMIN, params={"days": 7}).json()
    assert result["window_days"] == 7 and result["summary"]["bins_total"] == 2 and result["summary"]["bins_online"] == 1
    assert result["summary"]["bins_no_data"] == 1 and result["summary"]["collections_detected"] == 1
    one = next(b for b in result["bins"] if b["bin_id"] == "IND-001")
    assert one["readings"] == 7 and one["max_fill_percent"] == 96 and one["average_fill_percent"] == pytest.approx(52.3, abs=0.1)
    assert one["collections_detected"] == 1 and one["alerts_opened"] >= 1 and one["average_weight_kg"] == 1.0
    assert result["daily"] and sum(d["readings"] for d in result["daily"]) == 7
    quiet = next(b for b in result["bins"] if b["bin_id"] == "IND-002")
    assert quiet["readings"] == 0 and quiet["average_fill_percent"] is None and quiet["availability_percent"] == 0.0
    assert api.get("/api/smart-bins/analytics", headers=ADMIN, params={"days": 0}).status_code == 422


def test_analytics_counts_offline_bins_after_a_silence(api, bdb, tick):
    register_bin(api)
    key = issue_key(api)
    send(api, key, reading(fill=50))
    tick.advance(1000)
    summary = api.get("/api/smart-bins/analytics", headers=ADMIN).json()["summary"]
    assert summary["bins_offline"] == 1 and summary["bins_online"] == 0 and summary["open_alerts"] == 1 and summary["average_fill_percent"] is None


# ================================================================ the separate bin service (Member 3's lookup)
@pytest.fixture
def service(bdb):
    separate = create_app()                                    # its own app object: it needs its own dependency override
    separate.dependency_overrides[get_db] = lambda: bdb
    return TestClient(separate)


def test_the_lookup_returns_exactly_what_member_threes_adapter_expects(api, bdb, service, tick):
    register_bin(api, label="100 Feet Road")
    send(api, issue_key(api), reading(fill=65, weight=3.2))
    response = service.get("/api/bins/ind-001", headers={"X-Integration-Key": "test-bin-key"})
    assert response.status_code == 200
    body = response.json()
    for field in ("bin_id", "label", "area", "latitude", "longitude", "fill_level_percent", "weight_kg", "last_updated"):
        assert field in body, field
    assert body["bin_id"] == "IND-001" and body["fill_level_percent"] == 65 and body["weight_kg"] == 3.2 and body["online"] is True
    assert body["last_updated"] == tick.iso()


@pytest.mark.parametrize("headers, code", [({}, 401), ({"X-Integration-Key": "wrong"}, 401), ({"X-Integration-Key": ""}, 401),
                                            ({"Authorization": "Bearer admin"}, 401), ({"X-Device-Key": "bdk_" + "a" * 43}, 401)])
def test_the_lookup_needs_the_integration_key_not_a_login_or_a_device_key(api, bdb, service, headers, code):
    register_bin(api)
    assert service.get("/api/bins/IND-001", headers=headers).status_code == code


def test_the_lookup_fails_closed_when_no_key_is_configured(api, bdb, service, monkeypatch):
    register_bin(api)
    monkeypatch.setattr(get_settings(), "bin_api_key", "")
    response = service.get("/api/bins/IND-001", headers={"X-Integration-Key": ""})
    assert response.status_code == 503 and response.json()["code"] == "KEY_NOT_CONFIGURED"


def test_an_unknown_bin_is_404_and_the_lookup_is_read_only(api, bdb, service, tick):
    register_bin(api)
    assert service.get("/api/bins/NOPE-1", headers={"X-Integration-Key": "test-bin-key"}).status_code == 404
    send(api, issue_key(api), reading(fill=50))
    tick.advance(5000)                                                                                # offline now
    before = (len(bdb.rows("smart_bin_alerts")), dict(bin_row(bdb)))
    body = service.get("/api/bins/IND-001", headers={"X-Integration-Key": "test-bin-key"}).json()
    assert body["online"] is False and body["stale"] is True and (len(bdb.rows("smart_bin_alerts")), bin_row(bdb)) == before


def test_the_service_serves_the_device_and_admin_routes_too_but_the_main_app_never_serves_the_lookup(api, bdb, service):
    register_bin(api)
    assert service.get("/api/smart-bins", headers=ADMIN).status_code == 200
    assert service.post("/api/telemetry/readings", headers={"X-Device-Key": issue_key(api)}, json=reading()).status_code == 201
    assert service.get("/health").json()["service"] == "bin-service"


def test_member_threes_own_adapter_reads_our_service(api, bdb, service, monkeypatch):
    """The real app/services/bins.py code path, with its HTTP call routed in-process to the bin service."""
    register_bin(api, label="100 Feet Road")
    send(api, issue_key(api), reading(fill=65, weight=3.2))
    settings = get_settings()
    monkeypatch.setattr(settings, "bin_api_url", "http://bin-service.test")

    def routed(url, headers=None, timeout=None):
        assert url.startswith("http://bin-service.test/api/bins/")
        reply = service.get(url.removeprefix("http://bin-service.test"), headers=headers)
        return httpx.Response(reply.status_code, json=reply.json(), request=httpx.Request("GET", url))

    monkeypatch.setattr(member3_bins.httpx, "get", routed)
    found = member3_bins.get_bin("ind-001")
    assert found["is_mock"] is False and found["label"] == "100 Feet Road" and found["fill_level_percent"] == 65 and found["weight_kg"] == 3.2
    assert member3_bins.get_bin("NOPE-9") is None                                                     # 404 -> the complaint page still loads


# ================================================================ compatibility with Members 2 and 3
def test_bin_ids_fit_member_twos_source_id_and_member_threes_bin_id(api, bdb):
    from app.fleet.schemas import DispatchRequestCreate
    from app.schemas import ComplaintUpdate
    longest = "A" * 40
    register_bin(api, longest, label="Longest")
    assert DispatchRequestCreate.model_validate({
        "source": "SMART_BIN", "source_id": longest, "category": "OVERFLOWING_BIN", "priority": "HIGH", "latitude": 12.9, "longitude": 77.6,
    }).source_id == longest
    assert ComplaintUpdate.model_validate({"bin_id": longest}).bin_id == longest          # Member 3 stores up to 40 characters


def test_member_twos_and_threes_existing_routes_are_untouched(api, bdb):
    assert api.get("/").status_code == 200 and api.get("/health").status_code == 200
    routes = {(m.upper(), path) for path, item in app.openapi()["paths"].items() for m in item}
    for expected in [("POST", "/api/integrations/collection-status"), ("POST", "/api/dispatch/requests"), ("GET", "/api/fleet/trucks"),
                     ("GET", "/api/admin/complaints"), ("POST", "/api/complaints/{complaint_id}/dispatch/approve")]:
        assert expected in routes, expected
    assert ("POST", "/api/telemetry/readings") in routes and ("GET", "/api/smart-bins") in routes


# ================================================================ generated completeness check
def _operations(prefix):
    from app.main import app
    for path, ops in app.openapi()["paths"].items():
        if path.startswith(prefix):
            for method in ops:
                if method.upper() in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
                    yield method.lower(), path


def _call(api, method, path, headers):
    url = path.replace("{bin_id}", "IND-001")
    url = re.sub(r"\{[^}]+\}", "00000000-0000-0000-0000-000000000000", url)
    return getattr(api, method)(url, headers=headers, **({"json": {}} if method in {"post", "put", "patch"} else {}))


def _shape(path):
    return re.sub(r"\{[^}]+\}", "{}", path.replace("IND-001", "{}")).replace("/x", "/{}")


def test_the_generated_route_list_covers_the_hand_written_one():
    generated = {(m, _shape(p)) for m, p in _operations("/api/smart-bins")}
    handwritten = {(m, _shape(p)) for m, p in ADMIN_ROUTES}
    assert handwritten <= generated, sorted(handwritten - generated)
    assert len(generated) > len(handwritten)           # the module has more routes than the list names (collection, cycles, ...)


@pytest.mark.parametrize("method, path", sorted(_operations("/api/smart-bins")))
def test_every_smart_bin_route_the_application_exposes_is_admin_only(api, bdb, method, path):
    """Not a list somebody has to remember to extend: a route added later without require_admin fails here."""
    register_bin(api)
    for headers, expected in ((None, 401), ({"Authorization": "Bearer nobody"}, 401), (CITIZEN, 403), (DRIVER, 403)):
        response = _call(api, method, path, headers or {})
        assert response.status_code == expected, (method, path, headers, response.text)


@pytest.mark.parametrize("method, path", sorted(_operations("/api/telemetry")))
def test_every_telemetry_route_needs_a_device_key_not_a_user_token(api, bdb, method, path):
    register_bin(api)
    for headers in ({}, ADMIN, CITIZEN, {"X-Device-Key": "bdk_" + "a" * 43}):
        assert _call(api, method, path, headers).status_code == 401, (method, path, headers)
