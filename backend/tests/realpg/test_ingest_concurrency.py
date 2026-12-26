"""Smart-bin ingestion under REAL concurrency: many threads, each with its own database connection, hit the real routes at the same moment.

Opt-in (see conftest.py). What the single-connection fakes and PGlite cannot show, this does: that the database's own unique indexes and conditional
updates are what keep the data right when several requests (or backend workers) overlap."""
import statistics
from datetime import datetime, timedelta, timezone

import pytest

from app.smartbins import clock, devices
from app.smartbins.settings import get_bin_settings
from fastapi.testclient import TestClient

from tests.realpg.support import simultaneously

TABLES = ("smart_bin_alerts", "smart_bin_collection_cycles", "smart_bin_readings", "smart_bin_devices", "smart_bins")


@pytest.fixture
def pgdb(pg_dsn, monkeypatch):
    from app.db import get_db
    from app.main import app
    from tests.realpg.pg_adapter import PgDatabase

    db = PgDatabase(pg_dsn)
    db.execute(f"truncate {', '.join('public.' + t for t in TABLES)} restart identity cascade")
    monkeypatch.setattr(get_bin_settings(), "bin_device_rate_per_minute", 100000)     # the rate limit is tested on purpose in one test, not by accident
    devices.limiter.reset()
    app.dependency_overrides[get_db] = lambda: db
    yield db
    app.dependency_overrides.clear()
    db.close()


def make_bin(db, bin_id="IND-001", **overrides):
    row = {"bin_id": bin_id, "label": "Test bin", "latitude": 12.9719, "longitude": 77.6412, "capacity_kg": 10, "rated_kg": 20, **overrides}
    return db.table("smart_bins").insert(row).execute().data[0]


def make_key(db, bin_row):
    plain, prefix, digest = devices.new_key()
    db.table("smart_bin_devices").insert({"bin_id": bin_row["id"], "key_prefix": prefix, "key_hash": digest, "label": "realpg", "status": "ACTIVE"}).execute()
    return plain


def burst(bodies, key):
    """POST every body at (as nearly as possible) the SAME moment, each from its own thread with its own client and therefore its own database
    connection. Returns a list of (status_code, json) in the order of `bodies`."""
    from app.main import app

    def one(body):
        def call():
            response = TestClient(app, raise_server_exceptions=False).post("/api/telemetry/readings", headers={"X-Device-Key": key}, json=body)
            try:
                return response.status_code, response.json()
            except ValueError:
                return response.status_code, {"raw": response.text}
        return call
    return simultaneously([one(b) for b in bodies])

THREADS = 12
ROUNDS = 8


def stamp(offset_seconds):
    return clock.iso(datetime.now(timezone.utc).replace(microsecond=0) + timedelta(seconds=offset_seconds))


def body(bin_id="IND-001", **kw):
    return {"bin_id": bin_id, "weight_kg": kw.pop("weight_kg", 1.0), "fill_level_percent": kw.pop("fill", 30), "distance_cm": None, "timestamp": kw.pop("timestamp", None), **kw}


@pytest.fixture
def unit(pgdb):
    row = make_bin(pgdb)
    return pgdb, row, make_key(pgdb, row)


def no_server_errors(results):
    bad = [(code, j) for code, j in results if code >= 500]
    assert not bad, f"{len(bad)} server errors under concurrency: {bad[:2]}"


# ================================================================ 1. a lost-response retry, many copies at once
def test_identical_retries_with_a_reading_id_are_stored_exactly_once(unit, monkeypatch):
    pgdb, row, key = unit
    monkeypatch.setattr(get_bin_settings(), "bin_reading_id_storage", True)
    for n in range(ROUNDS):
        rid = f"9f3a51c2-{n + 1}"
        results = burst([body(reading_id=rid)] * THREADS, key)
        no_server_errors(results)
        stored = pgdb.rows("smart_bin_readings", "device_reading_id = %s", (rid,))
        assert len(stored) == 1, f"round {n}: {len(stored)} copies of one reading were stored"
        codes = sorted(code for code, _ in results)
        assert codes == [200] * (THREADS - 1) + [201], codes
    assert pgdb.scalar("select count(*) as n from public.smart_bin_readings") == ROUNDS


def test_without_the_id_a_clockless_retry_IS_stored_many_times__the_defect_this_fixes(unit, monkeypatch):
    """The control: same burst, protection off (the default) and no device time. Documents the behaviour that exists today and that
    BIN_READING_ID_STORAGE removes; if this ever stops being true the control no longer proves anything."""
    pgdb, row, key = unit
    results = burst([body(reading_id="9f3a51c2-1")] * THREADS, key)
    no_server_errors(results)
    assert pgdb.scalar("select count(*) as n from public.smart_bin_readings") == THREADS


def test_identical_retries_with_a_device_time_are_stored_once_even_without_the_id(unit):
    pgdb, row, key = unit
    results = burst([body(timestamp=stamp(-30))] * THREADS, key)
    no_server_errors(results)
    assert pgdb.scalar("select count(*) as n from public.smart_bin_readings") == 1 and sorted(c for c, _ in results) == [200] * (THREADS - 1) + [201]


def test_two_bins_with_the_same_id_string_never_collide_under_load(pgdb, monkeypatch):
    monkeypatch.setattr(get_bin_settings(), "bin_reading_id_storage", True)
    a, b = make_bin(pgdb, "IND-001"), make_bin(pgdb, "IND-002", rated_kg=10)
    ka, kb = make_key(pgdb, a), make_key(pgdb, b)
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=2) as pool:
        fa = pool.submit(burst, [body("IND-001", reading_id="9f3a51c2-1")] * 6, ka)
        fb = pool.submit(burst, [body("IND-002", reading_id="9f3a51c2-1")] * 6, kb)
        ra, rb = fa.result(), fb.result()
    no_server_errors(ra + rb)
    assert pgdb.scalar("select count(*) as n from public.smart_bin_readings where bin_id = %s", (a["id"],)) == 1
    assert pgdb.scalar("select count(*) as n from public.smart_bin_readings where bin_id = %s", (b["id"],)) == 1


# ================================================================ 2. the latest state never goes backwards
def test_the_latest_state_is_never_overwritten_by_an_older_reading(unit):
    """Distinct readings, shuffled device times, all at once. Every reading answered without `late` / `contended` was applied as the latest at the moment it
    was decided; with the last_reading_at condition the stored 'latest' time can only ever rise, so it ends at the newest of those. Without it, an older
    reading that decided from a stale snapshot overwrites it (mutation-checked: remove the condition from ingest._apply and this fails)."""
    import random
    pgdb, row, key = unit
    rnd = random.Random(7)
    for n in range(ROUNDS):
        pgdb.execute("delete from public.smart_bin_readings")
        pgdb.execute("update public.smart_bins set last_reading_at = null, last_received_at = null, last_fill_percent = null, last_fill_at = null, "
                     "last_weight_kg = null, last_weight_at = null, level_state = null, weight_alarm = false")
        offsets = rnd.sample(range(-200, -20), THREADS)
        bodies = [body(timestamp=stamp(o), fill=10 + (o % 20)) for o in offsets]            # NORMAL for every one: level and alarm never change
        results = burst(bodies, key)
        no_server_errors(results)
        assert all(code == 201 for code, _ in results), results
        applied = [clock.parse(b["timestamp"]) for b, (_, j) in zip(bodies, results) if not j.get("late") and not j.get("contended")]
        state = pgdb.rows("smart_bins")[0]
        assert applied, "every reading was answered late/contended: nothing was applied as the latest"
        assert clock.parse(state["last_reading_at"]) == max(applied), f"round {n}: the latest state went backwards"
        assert pgdb.scalar("select count(*) as n from public.smart_bin_readings") == THREADS


# ================================================================ 3. one collection cycle per bin
def test_simultaneous_threshold_crossings_open_exactly_one_collection_cycle(pgdb):
    for n in range(ROUNDS):
        row = make_bin(pgdb, f"IND-{100 + n}")
        key = make_key(pgdb, row)
        bodies = [body(row["bin_id"], weight_kg=9.0 + i / 100, fill=None, timestamp=stamp(-40 + i)) for i in range(THREADS)]      # 90 % of a 10 kg capacity and up; times inside the bin's 90 s freshness window
        results = burst(bodies, key)
        no_server_errors(results)
        actions = [j.get("collection") for _, j in results]
        assert "error" not in actions, f"a collection evaluation failed under load: {actions}"
        cycles = pgdb.rows("smart_bin_collection_cycles", "bin_id = %s", (row["id"],))
        assert len(cycles) == 1 and cycles[0]["cycle_no"] == 1 and cycles[0]["closed_at"] is None, f"round {n}: {len(cycles)} cycles"
        assert actions.count("created") == 1, f"exactly one request should report that it created the cycle: {actions}"


# ================================================================ 4. one open alert per (bin, type)
def test_simultaneous_level_crossings_raise_exactly_one_alert(pgdb):
    for n in range(ROUNDS):
        row = make_bin(pgdb, f"IND-{200 + n}")
        key = make_key(pgdb, row)
        bodies = [body(row["bin_id"], weight_kg=None, fill=80 + (i % 5), timestamp=stamp(-100 + i)) for i in range(THREADS)]        # NORMAL -> WARNING (75 %)
        results = burst(bodies, key)
        no_server_errors(results)
        open_alerts = pgdb.rows("smart_bin_alerts", "bin_id = %s and status = 'OPEN'", (row["id"],))
        by_type = {}
        for alert in open_alerts:
            by_type[alert["alert_type"]] = by_type.get(alert["alert_type"], 0) + 1
        assert by_type and all(v == 1 for v in by_type.values()), f"round {n}: {by_type}"
        reported = sum(len(j.get("alerts_opened") or []) for _, j in results)
        assert reported == len(open_alerts), f"round {n}: {reported} alerts reported opened but {len(open_alerts)} exist"


# ================================================================ 5. the cross-worker device limit: measured, not assumed
def test_the_shared_device_rate_limit_overshoots_by_at_most_the_requests_in_flight(unit, monkeypatch, capsys):
    """`devices.shared_wait` counts STORED readings, then the reading is stored (check, then insert): requests that pass the check together can
    exceed the limit. Several workers are simulated by switching the in-process limiter off. The overshoot is bounded by the number in flight, which is
    what the docstring promises; it is measured and printed so the figure in the documentation is a measurement, not a guess."""
    pgdb, row, key = unit
    monkeypatch.setattr(devices.limiter, "allow", lambda *a, **k: None)
    limit, overshoots = 5, []
    monkeypatch.setattr(get_bin_settings(), "bin_device_rate_per_minute", limit)
    for n in range(ROUNDS):
        pgdb.execute("delete from public.smart_bin_readings")
        results = burst([body(fill=10 + i, timestamp=stamp(-100 + i)) for i in range(THREADS)], key)
        no_server_errors(results)
        stored = pgdb.scalar("select count(*) as n from public.smart_bin_readings")
        refused = sum(1 for code, _ in results if code == 429)
        assert stored + refused == THREADS
        overshoots.append(max(0, stored - limit))
        assert limit <= stored <= THREADS, f"stored {stored}"
        assert stored - limit <= THREADS - limit
    with capsys.disabled():
        print(f"\n[measured] limit={limit}/min, {THREADS} simultaneous readings, {ROUNDS} rounds: overshoot per round = {overshoots} (mean {statistics.mean(overshoots):.1f}, max {max(overshoots)})")
