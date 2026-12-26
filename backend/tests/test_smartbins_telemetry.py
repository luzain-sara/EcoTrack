"""Sensor telemetry: device authentication, validation, ingestion, duplicates and ordering, through the real API."""
import json

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.smartbins import clock, devices
from tests.bins_fakes import (ADMIN, CITIZEN, api, bdb, bin_row, issue_key, reading, register_bin, send, tick)  # noqa: F401


@pytest.fixture
def key(api):
    register_bin(api)
    return issue_key(api)


# ================================================================ device authentication
def test_a_valid_key_is_accepted_and_the_bin_state_is_updated(api, bdb, key, tick):
    response = send(api, key, reading(fill=40, weight=1.2, distance=30.0))
    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "accepted" and body["bin_id"] == "IND-001" and body["level_state"] == "NORMAL" and body["alerts_opened"] == []
    stored = bin_row(bdb)
    assert stored["last_fill_percent"] == 40 and stored["last_weight_kg"] == 1.2 and stored["last_distance_cm"] == 30.0
    assert stored["last_received_at"] == tick.iso() and len(bdb.rows("smart_bin_readings")) == 1


@pytest.mark.parametrize("header", [None, "", "wrong", "bdk_short", "bdk_" + "x" * 43, "Bearer " + "a" * 40, "eyJhbGciOi" + "a" * 60])
def test_a_missing_or_wrong_key_is_401_and_stores_nothing(api, bdb, key, header):
    response = send(api, header, reading())
    assert response.status_code == 401 and response.json()["code"] == "INVALID_DEVICE_KEY"
    assert not bdb.rows("smart_bin_readings") and bin_row(bdb)["last_received_at"] is None


def test_the_401_does_not_say_whether_the_key_exists_or_was_revoked(api, bdb, key):
    unknown = send(api, "bdk_" + "z" * 43, reading())
    device = bdb.rows("smart_bin_devices")[0]
    assert api.delete(f"/api/smart-bins/IND-001/devices/{device['id']}", headers=ADMIN).status_code == 200
    revoked = send(api, key, reading())
    assert unknown.status_code == revoked.status_code == 401 and unknown.json() == revoked.json()
    assert not bdb.rows("smart_bin_readings")


def test_a_key_works_only_for_its_own_bin(api, bdb, key):
    register_bin(api, "IND-002", label="CMH Road")
    other_key = issue_key(api, "IND-002")
    wrong = send(api, key, reading(bin_id="IND-002"))
    assert wrong.status_code == 403 and wrong.json()["code"] == "BIN_MISMATCH"
    assert send(api, other_key, reading(bin_id="IND-001")).status_code == 403
    assert not bdb.rows("smart_bin_readings") and bin_row(bdb, "IND-002")["last_received_at"] is None
    assert send(api, other_key, reading(bin_id="ind-002")).status_code == 201          # the id is case-insensitive


def test_the_database_holds_only_a_hash_of_the_key(api, bdb, key):
    stored = bdb.rows("smart_bin_devices")[0]
    assert stored["key_hash"] == devices.hash_key(key) and key not in json.dumps(bdb.tables, default=str)
    assert stored["key_prefix"] == key[:8]


def test_a_deactivated_bin_refuses_readings(api, bdb, key):
    assert api.patch("/api/smart-bins/IND-001", headers=ADMIN, json={"is_active": False}).status_code == 200
    response = send(api, key, reading())
    assert response.status_code == 403 and response.json()["code"] == "BIN_INACTIVE" and not bdb.rows("smart_bin_readings")


def test_a_device_cannot_use_its_key_on_any_other_route(api, bdb, key):
    for method, path in [("get", "/api/smart-bins"), ("get", "/api/smart-bins/IND-001"), ("get", "/api/smart-bins/alerts"),
                         ("post", "/api/smart-bins/IND-001/devices"), ("get", "/api/smart-bins/analytics")]:
        response = getattr(api, method)(path, headers={"X-Device-Key": key, "Authorization": f"Bearer {key}"})
        assert response.status_code in {401, 403}, path


def test_rate_limit_per_device(api, bdb, key, monkeypatch):
    from app.smartbins.settings import get_bin_settings
    monkeypatch.setattr(get_bin_settings(), "bin_device_rate_per_minute", 3)
    codes = [send(api, key, reading(fill=40 + i)).status_code for i in range(5)]
    assert codes == [201, 201, 201, 429, 429]
    response = send(api, key, reading())
    assert response.json()["code"] == "RATE_LIMITED" and int(response.headers["Retry-After"]) >= 1


def test_the_rate_limit_also_holds_across_workers_because_it_counts_stored_readings(api, bdb, key, monkeypatch, tick):
    """Another worker (another process) stored the readings: this process's in-memory limiter has seen none of them."""
    import itertools
    from datetime import timedelta
    from app.smartbins.settings import get_bin_settings
    monkeypatch.setattr(get_bin_settings(), "bin_device_rate_per_minute", 5)
    uuid = bin_row(bdb)["id"]
    ids = itertools.count(900000)
    for i in range(5):
        at = clock.iso(tick.moment - timedelta(seconds=10 + i))
        bdb.rows("smart_bin_readings").append({"id": next(ids), "bin_id": uuid, "device_id": None, "measured_at": at, "received_at": at,
                                               "fill_level_percent": 40, "weight_kg": None, "distance_cm": None})
    devices.limiter.reset()
    refused = send(api, key, reading(fill=41))
    assert refused.status_code == 429 and refused.json()["code"] == "RATE_LIMITED" and int(refused.headers["Retry-After"]) >= 1
    assert len(bdb.rows("smart_bin_readings")) == 5, "a refused reading is not stored"
    tick.advance(61)                                                     # a minute later the window has emptied
    devices.limiter.reset()
    assert send(api, key, reading(fill=42)).status_code == 201


def test_a_retried_duplicate_does_not_count_against_the_limit(api, bdb, key, monkeypatch, tick):
    from app.smartbins.settings import get_bin_settings
    monkeypatch.setattr(get_bin_settings(), "bin_device_rate_per_minute", 3)
    body = reading(fill=50, timestamp=tick.iso())
    assert send(api, key, body).status_code == 201
    assert [send(api, key, body).status_code for _ in range(2)] == [200, 200]       # stored once, answered as a duplicate
    assert len(bdb.rows("smart_bin_readings")) == 1


def test_key_rotation_without_losing_a_reading_and_a_revoked_key_is_dead_at_once(api, bdb, key):
    """Issue the new key, flash it, only then revoke the old one: both work during the overlap, the old one stops the moment it is revoked."""
    old_id = api.get("/api/smart-bins/IND-001/devices", headers=ADMIN).json()["items"][0]["id"]
    new = api.post("/api/smart-bins/IND-001/devices", headers=ADMIN, json={"label": "after the re-flash"})
    assert new.status_code == 201
    new_key = new.json()["device_key"]
    assert new_key != key
    assert send(api, key, reading(fill=40)).status_code == 201 and send(api, new_key, reading(fill=41)).status_code == 201     # the overlap
    revoked = api.delete(f"/api/smart-bins/IND-001/devices/{old_id}", headers=ADMIN)
    assert revoked.status_code == 200 and revoked.json()["status"] == "REVOKED"
    assert send(api, key, reading(fill=42)).status_code == 401                                   # takes effect on the very next request
    assert send(api, new_key, reading(fill=43)).status_code == 201
    listed = api.get("/api/smart-bins/IND-001/devices", headers=ADMIN)
    assert sorted(d["status"] for d in listed.json()["items"]) == ["ACTIVE", "REVOKED"]
    for forbidden in (key, new_key):
        assert forbidden not in listed.text and "key_hash" not in listed.text, "a key is shown once, at issue, and never again; its hash is never returned"
    assert api.delete(f"/api/smart-bins/IND-001/devices/{old_id}", headers=ADMIN).status_code == 200          # revoking twice is harmless


def test_a_key_cannot_be_revoked_through_another_bins_path_and_revoking_one_bin_leaves_the_other(api, bdb, key):
    register_bin(api, "IND-002", label="Second bin")
    key_b = issue_key(api, "IND-002")
    device_a = api.get("/api/smart-bins/IND-001/devices", headers=ADMIN).json()["items"][0]["id"]
    assert api.delete(f"/api/smart-bins/IND-002/devices/{device_a}", headers=ADMIN).status_code == 404
    assert send(api, key, reading(fill=40)).status_code == 201
    api.delete(f"/api/smart-bins/IND-001/devices/{device_a}", headers=ADMIN)
    assert send(api, key, reading(fill=40)).status_code == 401
    assert send(api, key_b, reading("IND-002", fill=40)).status_code == 201, "bin B keeps reporting while bin A's key is revoked"
    assert send(api, key_b, reading("IND-001", fill=40)).status_code == 403, "bin B's key cannot write bin A"


# ================================================================ validation
@pytest.mark.parametrize("patch, code", [
    ({"fill_level_percent": 101}, "OUT_OF_RANGE"), ({"fill_level_percent": -1}, "OUT_OF_RANGE"), ({"fill_level_percent": 55.5}, "NOT_AN_INTEGER"),
    ({"fill_level_percent": "55"}, "NOT_A_NUMBER"), ({"fill_level_percent": True}, "NOT_A_NUMBER"),
    ({"weight_kg": -0.5}, "OUT_OF_RANGE"), ({"weight_kg": "heavy"}, "NOT_A_NUMBER"), ({"weight_kg": 5.01}, "WEIGHT_ABOVE_RATING"),
    ({"distance_cm": 1.9}, "OUT_OF_RANGE"), ({"distance_cm": 400.1}, "OUT_OF_RANGE"), ({"distance_cm": [1]}, "NOT_A_NUMBER"),
    ({"bin_id": None}, "INVALID_BIN_ID"), ({"bin_id": "no spaces allowed"}, "INVALID_BIN_ID"), ({"bin_id": 7}, "INVALID_BIN_ID"),
    ({"extra": 1}, "UNKNOWN_FIELD"), ({"status": "HX711_TIMEOUT"}, "UNKNOWN_FIELD"),
])
def test_invalid_readings_are_422_with_a_machine_readable_code(api, bdb, key, patch, code):
    response = send(api, key, {**reading(), **patch})
    assert response.status_code == 422 and response.json()["code"] == "VALIDATION_ERROR"
    assert code in [e["code"] for e in response.json()["errors"]] and isinstance(response.json()["detail"], str)
    assert not bdb.rows("smart_bin_readings") and bin_row(bdb)["last_received_at"] is None


def test_the_weight_limit_is_the_bins_own_rating_not_a_global_one(api, bdb):
    register_bin(api, "IND-010", label="Ten kilo", rated_kg=10)
    register_bin(api, "IND-011", label="No rating", rated_kg=None)
    ten, none = issue_key(api, "IND-010"), issue_key(api, "IND-011")
    assert send(api, ten, reading("IND-010", weight=9.9)).status_code == 201 and send(api, ten, reading("IND-010", weight=10.1)).status_code == 422
    assert send(api, none, reading("IND-011", weight=500)).status_code == 201


def test_every_problem_is_listed_not_just_the_first(api, bdb, key):
    response = send(api, key, {"bin_id": "x", "weight_kg": -1, "fill_level_percent": 200, "distance_cm": 0})
    assert {e["field"] for e in response.json()["errors"]} == {"bin_id", "weight_kg", "fill_level_percent", "distance_cm"}


def test_a_reading_needs_at_least_one_measurement(api, bdb, key):
    response = send(api, key, {"bin_id": "IND-001", "weight_kg": None, "fill_level_percent": None, "distance_cm": None, "timestamp": None})
    assert response.status_code == 422 and response.json()["errors"][0]["code"] == "NO_MEASUREMENT"


@pytest.mark.parametrize("fields", [{"weight_kg": 1.0}, {"fill_level_percent": 50}, {"distance_cm": 20.0}, {"weight_kg": None, "fill_level_percent": 50}])
def test_a_sensor_that_only_has_some_values_is_accepted(api, bdb, key, fields):
    assert send(api, key, {"bin_id": "IND-001", **fields}).status_code == 201


def test_the_exact_payload_the_firmware_prints_is_accepted(api, bdb, key, tick):
    payload = '{"bin_id":"IND-001","weight_kg":3.21,"fill_level_percent":65,"distance_cm":14.0,"timestamp":null}'
    response = api.post("/api/telemetry/readings", headers={"X-Device-Key": key, "Content-Type": "application/json"}, content=payload)
    assert response.status_code == 201
    stamped = payload.replace("null", f'"{tick.moment.strftime("%Y-%m-%dT%H:%M:%SZ")}"')
    assert api.post("/api/telemetry/readings", headers={"X-Device-Key": key, "Content-Type": "application/json"}, content=stamped).status_code == 201


@pytest.mark.parametrize("content", [b"not json", b"[1,2]", b'"text"', b"", b"\xff\xfe", b'{"weight_kg": NaN, "bin_id": "IND-001"}', b'{"weight_kg": Infinity, "bin_id": "IND-001"}'])
def test_garbage_bodies_are_422_not_500(api, bdb, key, content):
    response = api.post("/api/telemetry/readings", headers={"X-Device-Key": key, "Content-Type": "application/json"}, content=content)
    assert response.status_code == 422 and response.json()["code"] in {"INVALID_JSON", "VALIDATION_ERROR"}


def test_an_oversized_body_is_413(api, bdb, key):
    big = json.dumps({**reading(), "bin_id": "IND-001", "padding": "x" * 3000})
    response = api.post("/api/telemetry/readings", headers={"X-Device-Key": key, "Content-Type": "application/json"}, content=big)
    assert response.status_code == 413 and response.json()["code"] == "PAYLOAD_TOO_LARGE" and not bdb.rows("smart_bin_readings")


# ================================================================ timestamps, duplicates and ordering
def test_a_valid_device_timestamp_is_kept_and_deduplicated(api, bdb, key, tick):
    stamp = tick.moment.strftime("%Y-%m-%dT%H:%M:%SZ")
    first = send(api, key, reading(timestamp=stamp))
    again = send(api, key, reading(timestamp=stamp))                              # a retry of the same reading after a lost answer
    assert first.status_code == 201 and again.status_code == 200 and again.json()["status"] == "duplicate"
    assert len(bdb.rows("smart_bin_readings")) == 1 and bdb.rows("smart_bin_readings")[0]["measured_at"].startswith(stamp[:19])


@pytest.mark.parametrize("stamp, why", [("2020-01-01T00:00:00Z", "too_far_from_server_time"), ("2099-01-01T00:00:00Z", "too_far_from_server_time"),
                                         ("yesterday", "unparseable"), ("2026-13-45T99:00:00Z", "unparseable")])
def test_an_implausible_device_time_is_ignored_and_the_receipt_time_is_used(api, bdb, key, stamp, why):
    response = send(api, key, reading(timestamp=stamp))
    assert response.status_code == 201 and response.json()["timestamp_ignored"] == why
    assert bdb.rows("smart_bin_readings")[0]["measured_at"] is None


def test_readings_without_a_device_time_are_never_deduplicated(api, bdb, key, tick):
    assert send(api, key, reading(timestamp=None)).status_code == 201 and send(api, key, reading(timestamp=None)).status_code == 201
    assert len(bdb.rows("smart_bin_readings")) == 2


def test_a_late_reading_is_kept_in_history_but_never_moves_the_latest_state_backwards(api, bdb, key, tick):
    newer = tick.moment.strftime("%Y-%m-%dT%H:%M:%SZ")
    older = (tick.moment.replace(microsecond=0) - __import__("datetime").timedelta(seconds=60)).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert send(api, key, reading(fill=80, weight=2.0, timestamp=newer)).status_code == 201
    late = send(api, key, reading(fill=20, weight=0.5, timestamp=older))            # arrives second, was measured first
    assert late.status_code == 201 and late.json()["late"] is True
    stored = bin_row(bdb)
    assert stored["last_fill_percent"] == 80 and stored["last_weight_kg"] == 2.0 and stored["level_state"] == "WARNING"
    assert len(bdb.rows("smart_bin_readings")) == 2


def test_a_reading_without_a_fill_uses_the_registry_calibration(api, bdb, tick):
    register_bin(api, "IND-020", label="Calibrated", empty_distance_cm=60, full_distance_cm=8)
    key = issue_key(api, "IND-020")
    response = send(api, key, {"bin_id": "IND-020", "distance_cm": 8.0, "weight_kg": 1.0})
    assert response.status_code == 201 and bin_row(bdb, "IND-020")["last_fill_percent"] == 100 and response.json()["level_state"] == "CRITICAL"


def test_a_failure_while_updating_the_bin_removes_the_stored_reading_so_the_retry_is_processed(api, bdb, key, monkeypatch):
    from app.smartbins import ingest
    real = ingest._apply
    calls = {"n": 0}

    def flaky(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("database went away")
        return real(*args, **kwargs)

    monkeypatch.setattr(ingest, "_apply", flaky)
    stamp = clock.iso(clock.now())
    api = TestClient(app, raise_server_exceptions=False)
    first = send(api, key, reading(timestamp=stamp))
    assert first.status_code == 500 and not bdb.rows("smart_bin_readings")
    retry = send(api, key, reading(timestamp=stamp))
    assert retry.status_code == 201 and len(bdb.rows("smart_bin_readings")) == 1
