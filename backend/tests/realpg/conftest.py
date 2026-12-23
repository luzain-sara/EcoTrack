"""Fixtures for the real-PostgreSQL concurrency tests. EVERYTHING here is skipped unless REALPG_DSN is set (by supabase/tests/realpg/run.mjs) and psycopg
is installed, so the normal `pytest` run is unaffected and nothing here can ever reach a hosted project (the adapter refuses non-loopback hosts)."""
import os
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

DSN = os.environ.get("REALPG_DSN")
TABLES = ("smart_bin_alerts", "smart_bin_collection_cycles", "smart_bin_readings", "smart_bin_devices", "smart_bins")


@pytest.fixture(scope="session")
def pg_dsn():
    if not DSN:
        pytest.skip("REALPG_DSN is not set: run `node run.mjs` in supabase/tests/realpg (it starts a throwaway local PostgreSQL)")
    pytest.importorskip("psycopg", reason='pip install "psycopg[binary]" to run the real-PostgreSQL tests')
    from tests.realpg.pg_adapter import assert_loopback
    assert_loopback(DSN)
    return DSN


@pytest.fixture
def pgdb(pg_dsn, monkeypatch):
    from app.db import get_db
    from app.main import app
    from app.smartbins import devices
    from app.smartbins.settings import get_bin_settings
    from tests.realpg.pg_adapter import PgDatabase

    db = PgDatabase(pg_dsn)
    db.execute(f"truncate {', '.join('public.' + t for t in TABLES)} restart identity cascade")
    cfg = get_bin_settings()
    monkeypatch.setattr(cfg, "bin_device_rate_per_minute", 100000)            # the rate limit is tested on purpose elsewhere, not by accident here
    devices.limiter.reset()
    app.dependency_overrides[get_db] = lambda: db
    yield db
    app.dependency_overrides.clear()
    db.close()


def make_bin(db, bin_id="IND-001", **overrides):
    row = {"bin_id": bin_id, "label": "Test bin", "latitude": 12.9719, "longitude": 77.6412, "capacity_kg": 10, "rated_kg": 20, **overrides}
    return db.table("smart_bins").insert(row).execute().data[0]


def make_key(db, bin_row):
    from app.smartbins import devices
    plain, prefix, digest = devices.new_key()
    db.table("smart_bin_devices").insert({"bin_id": bin_row["id"], "key_prefix": prefix, "key_hash": digest, "label": "realpg", "status": "ACTIVE"}).execute()
    return plain


def burst(bodies, key, threads=None):
    """POST every body at (as nearly as possible) the SAME moment, each from its own thread with its own client and therefore its own database
    connection. Returns a list of (status_code, json) in the order of `bodies`."""
    from app.main import app
    n = threads or len(bodies)
    gate = threading.Barrier(n)

    def one(body):
        client = TestClient(app, raise_server_exceptions=False)
        gate.wait(timeout=30)
        response = client.post("/api/telemetry/readings", headers={"X-Device-Key": key}, json=body)
        try:
            return response.status_code, response.json()
        except ValueError:
            return response.status_code, {"raw": response.text}
    with ThreadPoolExecutor(max_workers=n) as pool:
        return list(pool.map(one, bodies))
