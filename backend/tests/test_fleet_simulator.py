"""Phase 5: the DEMO_MODE GPS simulator (movement maths, gating, authorisation, safe defaults) and the
driver portal's read model. Database = ScriptedDatabase (same approach as test_fleet_operations_api.py)."""
import tempfile
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.db import get_db
from app.fleet.services import simulator as sim
from app.fleet.settings import get_fleet_settings
from app.main import app
from tests.conftest import auth
from tests.fleet_helpers import ScriptedDatabase

GPS_KEY = "gps-key-for-tests"


@pytest.fixture
def sdb(monkeypatch):
    monkeypatch.setattr(get_fleet_settings(), "fleet_gps_key", GPS_KEY)
    monkeypatch.setattr(get_settings(), "dispatch_api_key", "m3-key-for-tests")
    fake = ScriptedDatabase()
    fake.add_user("admin", role="admin", name="Admin")
    fake.add_user("asha", name="Asha")
    fake.add_user("driver", role="driver", name="Driver One")
    fake.script("fleet_record_gps", {"ok": True, "accepted": True, "recorded_at": "2026-12-20T10:00:00+00:00"})
    app.dependency_overrides[get_db] = lambda: fake
    yield fake
    app.dependency_overrides.clear()


@pytest.fixture
def client(sdb):
    return TestClient(app)


@pytest.fixture
def demo(monkeypatch):
    monkeypatch.setattr(get_fleet_settings(), "demo_mode", True)


def truck(code, **kw):
    return {"id": "id-" + code, "truck_code": code, "registration": "KA-01-" + code, "status": "ACTIVE", "max_capacity_kg": 500,
            "current_load_kg": 0, "reserved_kg": 0, "waste_types": ["GENERAL"], "home_area": "Indiranagar", **kw}


def tick(client, ids, **extra):
    return client.post("/api/fleet/simulator/tick", headers=auth("admin"), json={"truck_ids": ids, **extra})


# ----------------------------------------------------------------------------- pure movement
def test_step_towards_is_deterministic_and_never_overshoots():
    start, target = (12.9719, 77.6412), (12.9784, 77.6408)
    first = sim.step_towards(start, target, 250)
    assert first == sim.step_towards(start, target, 250)                      # same inputs, same output
    assert not first.arrived and first.moved_m == 250
    assert abs(first.remaining_m - (sim.distance_m(start, target) - 250)) < 1.0
    assert sim.distance_m((first.latitude, first.longitude), target) < sim.distance_m(start, target)


def test_a_truck_reaches_its_target_in_a_predictable_number_of_ticks():
    position, target, ticks = (12.9609, 77.6387), (12.9784, 77.6408), 0
    while True:
        move = sim.step_towards(position, target, 250)
        ticks += 1
        position = (move.latitude, move.longitude)
        if move.arrived:
            break
    assert position == target and ticks == 8                                  # about 1.95 km at 250 m a tick


def test_depots_are_bengaluru_and_unknown_areas_fall_back_to_the_centre():
    assert sim.depot_for("Indiranagar") == (12.9719, 77.6412) and sim.depot_for(" ULSOOR ") == (12.9805, 77.6340)
    assert sim.depot_for(None) == sim.depot_for("Nowhere") == sim.DEFAULT_DEPOT


# ----------------------------------------------------------------------------- gating
def test_simulator_is_absent_unless_demo_mode(client, sdb):
    assert client.get("/api/fleet/simulator/status", headers=auth("admin")).status_code == 404
    assert tick(client, ["TR-001"]).status_code == 404
    assert sdb.calls == []


def test_demo_mode_defaults_to_off():
    assert get_fleet_settings().demo_mode is False


@pytest.mark.parametrize("method,path", [("get", "/api/fleet/simulator/status"), ("post", "/api/fleet/simulator/tick")])
def test_only_an_admin_may_use_it_even_in_demo_mode(client, sdb, demo, method, path):
    body = {"json": {"truck_ids": ["TR-001"]}} if method == "post" else {}
    assert getattr(client, method)(path, **body).status_code == 401
    for who in ("asha", "driver"):
        assert getattr(client, method)(path, headers=auth(who), **body).status_code == 403
    # the GPS integration key is for GPS ingest only, never for simulator control
    assert getattr(client, method)(path, headers={"X-Integration-Key": GPS_KEY}, **body).status_code == 401
    assert sdb.calls == []


def test_status_reports_limits_for_the_dashboard(client, demo):
    body = client.get("/api/fleet/simulator/status", headers=auth("admin")).json()
    assert body["enabled"] is True and body["default_step_m"] == 250 and body["max_trucks_per_tick"] == 20


# ----------------------------------------------------------------------------- tick behaviour
def test_tick_requires_named_trucks_and_a_sane_step(client, sdb, demo):
    for bad in ({"truck_ids": []}, {}, {"truck_ids": ["TR-001"], "step_m": 5}, {"truck_ids": ["TR-001"], "step_m": 99999},
                {"truck_ids": [f"T{i}" for i in range(21)]}, {"truck_ids": ["TR-001"], "all": True}):
        assert client.post("/api/fleet/simulator/tick", headers=auth("admin"), json=bad).status_code == 422, bad
    assert sdb.calls == []


def test_a_truck_with_no_fix_is_placed_at_its_depot(client, sdb, demo):
    sdb.rows("fleet_trucks").append(truck("ZA-1"))
    body = tick(client, ["ZA-1"]).json()["results"][0]
    assert body["outcome"] == "PLACED_AT_DEPOT" and (body["latitude"], body["longitude"]) == (12.9719, 77.6412)
    sent = sdb.last("fleet_record_gps")
    assert (sent["p_truck_code"], sent["p_source"], sent["p_recorded_at"]) == ("ZA-1", "SIMULATOR", None)   # server time


def test_a_truck_with_a_job_moves_toward_the_request_and_an_idle_one_only_sends_a_heartbeat(client, sdb, demo):
    sdb.rows("fleet_trucks").extend([truck("ZA-1", last_lat=12.9609, last_lon=77.6387), truck("ZB-1", last_lat=12.97, last_lon=77.64)])
    sdb.rows("fleet_collection_requests").append({"id": "r1", "lat": 12.9784, "lon": 77.6408})
    sdb.rows("fleet_assignments").append({"id": "a1", "request_id": "r1", "truck_id": "id-ZA-1", "status": "EN_ROUTE",
                                           "created_at": "2026-12-20T09:00:00+00:00"})
    moved, idle = tick(client, ["ZA-1", "ZB-1"], step_m=500).json()["results"]
    assert moved["outcome"] == "MOVED" and moved["latitude"] > 12.9609 and 1000 < moved["remaining_m"] < 1600
    assert idle["outcome"] == "HEARTBEAT" and (idle["latitude"], idle["longitude"]) == (12.97, 77.64)


def test_an_arrived_truck_stays_put_and_heartbeat_only_never_moves(client, sdb, demo):
    sdb.rows("fleet_trucks").extend([truck("ZA-1", last_lat=12.9784, last_lon=77.6408), truck("ZB-1", last_lat=12.9609, last_lon=77.6387)])
    sdb.rows("fleet_collection_requests").append({"id": "r1", "lat": 12.9784, "lon": 77.6408})
    sdb.rows("fleet_assignments").extend([
        {"id": "a1", "request_id": "r1", "truck_id": "id-ZA-1", "status": "ARRIVED", "created_at": "2026-12-20T09:00:00+00:00"},
        {"id": "a2", "request_id": "r1", "truck_id": "id-ZB-1", "status": "ASSIGNED", "created_at": "2026-12-20T09:00:00+00:00"}])
    at_site, held = tick(client, ["ZA-1", "ZB-1"], heartbeat_only=True).json()["results"]
    assert at_site["outcome"] == "AT_SITE"
    assert (held["latitude"], held["longitude"]) == (12.9609, 77.6387)
    assert tick(client, ["ZA-1"]).json()["results"][0]["outcome"] == "AT_SITE"


def test_the_target_is_reached_and_snapped(client, sdb, demo):
    sdb.rows("fleet_trucks").append(truck("ZA-1", last_lat=12.9783, last_lon=77.6408))
    sdb.rows("fleet_collection_requests").append({"id": "r1", "lat": 12.9784, "lon": 77.6408})
    sdb.rows("fleet_assignments").append({"id": "a1", "request_id": "r1", "truck_id": "id-ZA-1", "status": "ASSIGNED",
                                           "created_at": "2026-12-20T09:00:00+00:00"})
    result = tick(client, ["ZA-1"]).json()["results"][0]
    assert result["outcome"] == "REACHED_TARGET" and (result["latitude"], result["longitude"]) == (12.9784, 77.6408)


def test_only_named_active_existing_trucks_are_touched_and_duplicates_collapse(client, sdb, demo):
    sdb.rows("fleet_trucks").extend([truck("ZA-1"), truck("ZM-1", status="MAINTENANCE"), truck("TR-001")])
    results = tick(client, ["ZA-1", "ZA-1", "ZM-1", "NOPE-1"]).json()["results"]
    assert [(r["truck_id"], r["outcome"]) for r in results] == [
        ("ZA-1", "PLACED_AT_DEPOT"), ("ZM-1", "SKIPPED_NOT_ACTIVE"), ("NOPE-1", "NOT_FOUND")]
    assert [p["p_truck_code"] for n, p in sdb.calls if n == "fleet_record_gps"] == ["ZA-1"]     # TR-001 never named, never moved


def test_a_rejected_gps_point_is_reported_not_hidden(client, sdb, demo):
    sdb.rows("fleet_trucks").append(truck("ZA-1"))
    sdb.script("fleet_record_gps", {"ok": True, "accepted": False, "reason": "OUT_OF_ORDER", "last_recorded_at": "2026-12-20T10:05:00+00:00"})
    assert tick(client, ["ZA-1"]).json()["results"][0]["accepted"] is False


def test_the_simulator_never_touches_assignments_requests_or_capacity(client, sdb, demo):
    sdb.rows("fleet_trucks").append(truck("ZA-1", last_lat=12.96, last_lon=77.63))
    tick(client, ["ZA-1"])
    assert {name for name, _ in sdb.calls} == {"fleet_record_gps"}


def test_there_is_no_demo_reset_or_all_trucks_route(client, demo):
    assert client.post("/api/fleet/demo/reset", headers=auth("admin")).status_code == 404


# ----------------------------------------------------------------------------- driver read model
def link(sdb, token="driver"):
    uid = next(u for u, name in ((p["id"], p["full_name"]) for p in sdb.rows("profiles")) if name == "Driver One")
    sdb.rows("fleet_trucks").append(truck("TR-009", id="t-TR-009", driver_id=uid, last_lat=12.97, last_lon=77.64,
                                          last_gps_at="2026-12-20T09:59:50+00:00", last_gps_source="DRIVER_PHONE"))
    sdb.rows("fleet_collection_requests").append({
        "id": "r1", "public_id": "DR-5001", "source_type": "CITIZEN_COMPLAINT", "source_id": "11111111-secret-complaint-id",
        "reference": "BLR-CMP-1001", "status": "ASSIGNED", "category": "OVERFLOWING_BIN", "priority": "HIGH", "estimated_kg": 120,
        "estimated_kg_source": "PROVIDED", "lat": 12.9784, "lon": 77.6408, "area": "Indiranagar", "address": "100 Feet Rd"})
    return uid


def test_the_drivers_tasks_are_small_flat_and_carry_navigation_but_no_source_ids(client, sdb):
    link(sdb)
    sdb.rows("fleet_assignments").extend([
        {"id": "a1", "request_id": "r1", "truck_id": "t-TR-009", "status": "ASSIGNED", "reserved_kg": 120, "created_at": "2026-12-20T09:00:00+00:00"},
        {"id": "a0", "request_id": "r1", "truck_id": "t-TR-009", "status": "COMPLETED", "reserved_kg": 80, "actual_kg": 75, "leftover_kg": 5,
         "created_at": "2026-12-19T09:00:00+00:00"},
        {"id": "ax", "request_id": "r1", "truck_id": "other-truck", "status": "COMPLETED", "reserved_kg": 1, "created_at": "2026-12-19T09:00:00+00:00"}])
    body = client.get("/api/driver/me", headers=auth("driver")).json()
    task = body["tasks"][0]
    assert task["request_id"] == "DR-5001" and task["priority"] == "HIGH" and task["address"] == "100 Feet Rd"
    assert task["navigation"]["google_maps_url"].endswith("destination=12.9784,77.6408") and task["navigation"]["geo_uri"] == "geo:12.9784,77.6408"
    assert [h["id"] for h in body["history"]] == ["a0"] and body["history"][0]["actual_kg"] == 75       # own truck only, newest first
    assert "secret-complaint-id" not in str(body) and "BLR-CMP-1001" not in str(body)                     # no complaint ids or references
    assert not {"request", "source_id", "reference", "source"} & set(task)


def test_open_assistance_lists_only_the_drivers_own_open_requests(client, sdb):
    uid = link(sdb)
    sdb.rows("fleet_assistance_requests").extend([
        {"id": "h1", "assignment_id": "a1", "driver_id": uid, "kind": "EXTRA_WASTE", "estimated_extra_kg": 60, "note": "pile", "status": "OPEN",
         "spawned_request_id": "r9", "created_at": "2026-12-20T09:30:00+00:00"},
        {"id": "h2", "assignment_id": "a1", "driver_id": uid, "kind": "OTHER", "status": "DISMISSED", "created_at": "2026-12-20T09:31:00+00:00"},
        {"id": "h3", "assignment_id": "a9", "driver_id": "someone-else", "kind": "BREAKDOWN", "status": "OPEN", "created_at": "2026-12-20T09:32:00+00:00"}])
    items = client.get("/api/driver/me", headers=auth("driver")).json()["open_assistance"]
    assert [i["id"] for i in items] == ["h1"] and items[0]["follow_up_created"] is True


def test_a_drivers_truck_reports_its_gps_freshness(client, sdb):
    link(sdb)
    location = client.get("/api/driver/me", headers=auth("driver")).json()["truck"]["location"]
    assert location["freshness"] in ("FRESH", "STALE") and location["source"] == "DRIVER_PHONE"


def test_single_task_is_visible_only_to_the_truck_that_owns_it(client, sdb):
    link(sdb)
    mine, theirs = str(uuid.uuid4()), str(uuid.uuid4())
    sdb.rows("fleet_assignments").extend([
        {"id": mine, "request_id": "r1", "truck_id": "t-TR-009", "status": "ASSIGNED", "reserved_kg": 10, "created_at": "2026-12-20T09:00:00+00:00"},
        {"id": theirs, "request_id": "r1", "truck_id": "other-truck", "status": "ASSIGNED", "reserved_kg": 10, "created_at": "2026-12-20T09:00:00+00:00"}])
    assert client.get(f"/api/driver/assignments/{mine}", headers=auth("driver")).json()["id"] == mine
    assert client.get(f"/api/driver/assignments/{theirs}", headers=auth("driver")).status_code == 404
    assert client.get("/api/driver/assignments/not-a-uuid", headers=auth("driver")).status_code == 404
    assert client.get(f"/api/driver/assignments/{mine}", headers=auth("admin")).status_code == 403
    assert client.get(f"/api/driver/assignments/{mine}").status_code == 401


# ----------------------------------------------------------------------------- command-line tools
def load_script(name):
    import importlib
    return importlib.import_module(f"scripts.{name}")


def test_cli_route_is_parsed_strictly():
    cli = load_script("simulate_gps")
    assert cli.parse_route("DM-001:12.9719,77.6412>12.9784,77.6408") == {"truck": "DM-001", "start": (12.9719, 77.6412), "end": (12.9784, 77.6408)}
    for bad in ("dm-001:1,1>2,2", "DM-001:1,1", "DM-001:91,1>2,2", "DM-001;1,1>2,2", "../x:1,1>2,2"):
        with pytest.raises(ValueError):
            cli.parse_route(bad)


def test_cli_dry_run_sends_nothing_and_is_repeatable():
    cli = load_script("simulate_gps")
    sent, lines, lines2 = [], [], []
    args = ["--route", "DM-001:12.9609,77.6387>12.9784,77.6408", "--step-m", "500"]
    assert cli.main(args, sender=lambda *a: sent.append(a), say=lines.append) == 0
    cli.main(args, sender=lambda *a: sent.append(a), say=lines2.append)
    assert sent == [] and lines == lines2 and len(lines) >= 4 and "dry run" in lines[0]


def test_cli_send_uses_the_gps_key_header_only_and_never_prints_it(monkeypatch):
    cli = load_script("simulate_gps")
    seen, lines = [], []
    monkeypatch.setattr(get_fleet_settings(), "fleet_gps_key", "super-secret-gps-key")
    cli.main(["--route", "DM-001:12.9780,77.6408>12.9784,77.6408", "--send", "--interval", "0"],
             sender=lambda api, key, code, pos: seen.append((api, key, code)) or "accepted", sleep=lambda s: None, say=lines.append)
    assert seen and all(key == "super-secret-gps-key" and code == "DM-001" for _, key, code in seen)
    assert not any("super-secret" in line for line in lines)


def test_cli_refuses_to_send_without_a_key(monkeypatch):
    cli = load_script("simulate_gps")
    monkeypatch.setattr(get_fleet_settings(), "fleet_gps_key", "")
    lines = []
    assert cli.main(["--route", "DM-001:1,1>2,2", "--send"], say=lines.append) == 1 and "nothing was sent" in lines[0]


def test_demo_plan_is_new_things_only_and_never_includes_seed_trucks():
    demo = load_script("demo_fleet")
    items = demo.plan("DM", 3)
    assert [i["truck"] for i in items] == ["DM-001", "DM-002", "DM-003"]
    assert all(i["email"].startswith("demo-dm-driver-") and i["email"].endswith("@example.com") for i in items)
    assert demo.plan("ZD", 1)[0]["email"] == "demo-zd-driver-1@example.com"      # prefix-specific, so a throwaway prefix cannot collide
    assert not {i["truck"] for i in items} & demo.SEED_CODES
    for bad_prefix in ("TR", "tr", "T", "DM1", "../", "TOOLONGX"):          # TR = the seed trucks' prefix
        with pytest.raises(ValueError):
            demo.plan(bad_prefix, 1)
    with pytest.raises(ValueError):
        demo.plan("DM", 0)


def test_demo_plan_command_changes_nothing(capsys):
    demo = load_script("demo_fleet")
    assert demo.main(["plan"]) == 0
    out = capsys.readouterr().out
    assert "Nothing was changed" in out and "DM-001" in out and "password" not in out.lower()


class _User:
    def __init__(self, uid, email, meta=None):
        self.id, self.email, self.user_metadata = uid, email, meta or {}


class _Admin:
    def __init__(self, users):
        self.users, self.calls = users, []

    def list_users(self, page=1, per_page=100):
        return self.users if page == 1 else []

    def create_user(self, attrs):
        self.calls.append(("create", attrs))
        raise AssertionError("must not create")

    def update_user_by_id(self, uid, attrs):
        self.calls.append(("update", uid))

    def delete_user(self, uid):
        self.calls.append(("delete", uid))


class _Table:
    def __init__(self, db, name):
        self.db, self.name = db, name

    def __getattr__(self, method):
        def chain(*a, **k):
            if method in ("update", "delete", "insert"):
                self.db.writes.append((self.name, method))
            return self
        return chain

    def execute(self):
        class R:
            data = []
        return R()


class _Db:
    def __init__(self, users):
        self.auth = type("A", (), {"admin": _Admin(users)})()
        self.writes = []

    def table(self, name):
        return _Table(self, name)


def test_demo_apply_and_remove_never_touch_an_account_this_tool_did_not_create(monkeypatch):
    demo = load_script("demo_fleet")
    monkeypatch.setattr(demo, "CREDENTIALS", Path(tempfile.mkdtemp()) / ".env.demo.local")
    items = demo.plan("ZD", 1)
    stranger = _User("u-1", items[0]["email"], {"full_name": "Someone Else"})          # same email, no marker
    db, lines = _Db([stranger]), []
    monkeypatch.setattr(demo.rpc, "call", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no truck call expected")))
    demo.apply(db, items, rotate=True, say=lines.append)                               # even with --rotate-passwords
    demo.remove(db, items, say=lines.append)
    assert db.auth.admin.calls == [] and db.writes == []
    assert any("SKIPPED" in line for line in lines)
    ours = _User("u-2", items[0]["email"], {"demo_fleet": "ZD"})
    assert demo.is_ours(ours, items[0]) and not demo.is_ours(stranger, items[0])
    assert not demo.is_ours(_User("u-3", items[0]["email"], {"demo_fleet": "DM"}), items[0])
