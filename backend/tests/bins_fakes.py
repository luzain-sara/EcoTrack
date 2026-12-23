"""Test support for Member 1's smart bin module (Member 3's tests/fake_supabase.py is left untouched).

BinsDatabase adds what the module needs from the database and the shared fake does not have: DELETE, `neq`/`gt`/`lte`,
and the UNIQUE indexes of migration 008 (raising the same 23505 error PostgREST would). It still does NOT test SQL:
supabase/tests/smart_bins.test.mjs does that against a real Postgres (PGlite)."""
import itertools
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from postgrest.exceptions import APIError

from app.config import get_settings
from app.db import get_db
from app.main import app
from app.smartbins import clock, devices
from tests.fake_supabase import FakeDatabase, _Query

UNIQUE = {
    "smart_bins": [(("bin_id",), None)],
    "smart_bin_devices": [(("key_hash",), None)],
    "smart_bin_readings": [(("bin_id", "measured_at"), lambda r: r.get("measured_at") is not None),
                           # docs/proposals/smart_bin_reading_identity.proposal.sql (not a migration; only rows that carry an id are constrained)
                           (("bin_id", "device_reading_id"), lambda r: r.get("device_reading_id") is not None)],
    "smart_bin_alerts": [(("bin_id", "alert_type"), lambda r: r["status"] == "OPEN")],
    # migration 009: one OPEN cycle per bin, a unique number and key, one cycle per fleet request
    "smart_bin_collection_cycles": [(("bin_id",), lambda r: r.get("closed_at") is None), (("bin_id", "cycle_no"), None), (("cycle_key",), None),
                                    (("fleet_request_id",), lambda r: r.get("fleet_request_id") is not None)],
}

# the lifecycle edges the guard trigger of migration 009 allows
CYCLE_EDGES = {"AWAITING_WEIGHT": {"PENDING_SEND", "CANCELLED"}, "PENDING_SEND": {"ACTIVE", "FAILED", "CANCELLED"},
               "FAILED": {"PENDING_SEND", "CANCELLED"}, "ACTIVE": {"COLLECTED", "CANCELLED"}, "COLLECTED": set(), "CANCELLED": set()}


def _check_violation(message):
    return APIError({"message": message, "code": "23514", "details": "", "hint": ""})


def cycle_guard(old: dict, new: dict):
    """Python mirror of public.smart_bin_cycle_guard() (migration 009, as replaced by 011; the real trigger is proven in
    supabase/tests/smart_bin_dispatch.test.mjs and smart_bin_follow_up.test.mjs)."""
    for column in ("bin_id", "cycle_no", "cycle_key", "triggered_at"):
        if new.get(column) != old.get(column):
            raise _check_violation("a collection cycle keeps its bin, number and key")
    if old.get("payload") is not None and any(new.get(c) != old.get(c) for c in ("payload", "payload_frozen_at", "estimated_kg", "estimate_source",
                                                                                    "estimate_entered_at", "estimate_note")):
        raise _check_violation("the request payload of a cycle is frozen once set")
    if old.get("fleet_request_id") is not None and new.get("fleet_request_id") != old.get("fleet_request_id"):
        raise _check_violation("a cycle keeps its fleet request id")
    if new["state"] != old["state"] and new["state"] not in CYCLE_EDGES[old["state"]]:
        raise _check_violation(f"a collection cycle cannot go from {old['state']} to {new['state']}")
    if old.get("closed_at") is not None and any(new.get(c) != old.get(c) for c in ("closed_at", "collected_at", "cancelled_at")):
        raise _check_violation("a closed collection cycle cannot be changed")


class _BinsQuery(_Query):
    def neq(self, column, value):
        return self._filter(lambda row: row.get(column) != value)

    def gt(self, column, value):
        return self._filter(lambda row: row.get(column) > value)

    def lte(self, column, value):
        return self._filter(lambda row: row.get(column) <= value)

    def delete(self):
        self.action = "delete"
        return self

    def execute(self):
        rows = self.db.rows(self.table_name)
        if self.action == "insert":
            row = {**self.db.defaults(self.table_name), **self.payload}
            for columns, applies in UNIQUE.get(self.table_name, []):
                if applies is not None and not applies(row):
                    continue
                if any(all(other.get(c) == row.get(c) for c in columns) and (applies is None or applies(other)) for other in rows):
                    raise APIError({"message": f"duplicate key value violates unique constraint ({', '.join(columns)})",
                                    "code": "23505", "details": "", "hint": ""})
            if self.table_name == "smart_bin_readings":
                row["id"] = next(self.db.reading_ids)
            rows.append(row)
            return SimpleNamespace(data=[dict(row)], count=None)
        if self.action == "delete":
            matched = [row for row in rows if all(test(row) for test in self.filters)]
            for row in matched:
                rows.remove(row)
            return SimpleNamespace(data=matched, count=None)
        if self.action == "update" and self.table_name == "smart_bin_collection_cycles":
            matched = [row for row in rows if all(test(row) for test in self.filters)]
            staged = [(row, {**row, **self.payload}) for row in matched]
            for row, new in staged:
                cycle_guard(row, new)
                if new.get("fleet_request_id") is not None and any(o is not row and o.get("fleet_request_id") == new["fleet_request_id"] for o in rows):
                    raise APIError({"message": "duplicate key value violates unique constraint (fleet_request_id)", "code": "23505", "details": "", "hint": ""})
            return super().execute()
        return super().execute()


class BinsDatabase(FakeDatabase):
    def __init__(self):
        super().__init__()
        self.reading_ids = itertools.count(1)
        self.fail_next: dict[str, int] = {}          # table -> number of upcoming inserts/updates to fail (outage simulation)

    def table(self, name):
        return _BinsQuery(self, name)


class Clock:
    """Controllable time for app.smartbins.clock.now."""

    def __init__(self):
        self.moment = datetime.now(timezone.utc).replace(microsecond=0)

    def now(self):
        return self.moment

    def advance(self, seconds):
        self.moment += timedelta(seconds=seconds)
        return self.moment

    def iso(self, offset=0):
        return clock.iso(self.moment + timedelta(seconds=offset))


@pytest.fixture
def auto_rearm(monkeypatch):
    """Switch ON the optional automatic re-arm after a COLLECTED request (BIN_AUTO_REARM_AFTER_COLLECTED). The default is OFF: see
    tests/test_smartbins_contract_safety.py."""
    from app.smartbins.settings import get_bin_settings
    monkeypatch.setattr(get_bin_settings(), "bin_auto_rearm_after_collected", True)


@pytest.fixture
def tick(monkeypatch):
    controlled = Clock()
    monkeypatch.setattr(clock, "now", controlled.now)
    return controlled


@pytest.fixture
def bdb(monkeypatch, tick):
    settings = get_settings()
    monkeypatch.setattr(settings, "bin_api_key", "test-bin-key")
    monkeypatch.setattr(settings, "integration_api_key", "test-integration-key")
    fake = BinsDatabase()
    fake.add_user("asha", name="Asha")
    fake.add_user("admin", role="admin", name="Admin")
    fake.add_user("driver", role="driver", name="Driver")
    app.dependency_overrides[get_db] = lambda: fake
    devices.limiter.reset()
    yield fake
    app.dependency_overrides.clear()


@pytest.fixture
def api(bdb):
    return TestClient(app)


ADMIN = {"Authorization": "Bearer admin"}
CITIZEN = {"Authorization": "Bearer asha"}
DRIVER = {"Authorization": "Bearer driver"}


def register_bin(api, bin_id="IND-001", **overrides):
    body = {"bin_id": bin_id, "label": "100 Feet Road", "area": "Indiranagar", "latitude": 12.9719, "longitude": 77.6412,
            "capacity_kg": 4, "rated_kg": 5, **overrides}
    response = api.post("/api/smart-bins", headers=ADMIN, json=body)
    assert response.status_code == 201, response.text
    return response.json()


def issue_key(api, bin_id="IND-001"):
    response = api.post(f"/api/smart-bins/{bin_id}/devices", headers=ADMIN, json={"label": "bench ESP32"})
    assert response.status_code == 201, response.text
    return response.json()["device_key"]


def reading(bin_id="IND-001", fill=40, weight=1.2, distance=30.0, timestamp=None):
    return {"bin_id": bin_id, "weight_kg": weight, "fill_level_percent": fill, "distance_cm": distance, "timestamp": timestamp}


def send(api, key, body, **kwargs):
    headers = {"X-Device-Key": key} if key is not None else {}
    return api.post("/api/telemetry/readings", headers=headers, json=body, **kwargs)


def bin_row(bdb, bin_id="IND-001"):
    return next(r for r in bdb.rows("smart_bins") if r["bin_id"] == bin_id)


def alerts_of(bdb, status=None, alert_type=None):
    return [a for a in bdb.rows("smart_bin_alerts") if (status is None or a["status"] == status) and (alert_type is None or a["alert_type"] == alert_type)]
