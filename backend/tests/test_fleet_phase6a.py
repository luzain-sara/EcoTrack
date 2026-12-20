"""Phase 6A: reconciliation fields on GET /dispatch/requests, and the automatic callback retry scheduler.
(The cancellation guard's routing/response tests live in test_fleet_operations_api.py; its SQL in supabase/tests/fleet_guard.test.mjs.)"""
import asyncio
import re
import threading
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.fleet.services import callbacks
from app.fleet.services.callbacks import RETRY_MIN_INTERVAL_SECONDS, deliver_pending, retry_interval
from app.fleet.settings import FleetSettings
from app.main import app
from tests.fleet_helpers import ScriptedDatabase
from tests.test_fleet_callbacks import NOW, Recorder, acks, queued, settings
from tests.test_fleet_operations_api import M3_KEY, auth, client, key, put_request, sdb, truck_row  # noqa: F401

FIELDS = {"truck_id", "assignment_status", "cancelled_at"}


def assignment(sdb, request, truck, status, assigned_at):
    sdb.rows("fleet_assignments").append({"id": str(uuid.uuid4()), "request_id": request["id"], "truck_id": truck["id"],
                                          "status": status, "reserved_kg": 50, "assigned_at": assigned_at})


def truck(sdb, code):
    row = truck_row(code, id="id-" + code)
    sdb.rows("fleet_trucks").append(row)
    return row


def get(client, headers, public_id="DR-5001"):
    response = client.get(f"/api/dispatch/requests/{public_id}", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


# ======================================================================= GET: additive reconciliation fields
def test_an_unassigned_request_has_null_reconciliation_fields_and_keeps_every_old_field(client, sdb):
    put_request(sdb)
    body = get(client, key(M3_KEY))
    assert {k: body[k] for k in FIELDS} == {"truck_id": None, "assignment_status": None, "cancelled_at": None}
    assert {"request_id", "source", "source_id", "reference", "status", "category", "priority", "estimated_quantity_kg",
            "estimated_quantity_source", "latitude", "longitude", "area", "address", "created_at"} <= set(body)


@pytest.mark.parametrize("state", ["ASSIGNED", "ACCEPTED", "EN_ROUTE", "ARRIVED"])
def test_an_active_assignment_names_its_truck_and_status(client, sdb, state):
    request = put_request(sdb, status="ASSIGNED")
    assignment(sdb, request, truck(sdb, "TR-002"), state, "2026-12-20T09:00:00+00:00")
    body = get(client, key(M3_KEY))
    assert (body["truck_id"], body["assignment_status"], body["cancelled_at"]) == ("TR-002", state, None)


def test_reassignment_is_visible_the_new_truck_wins_over_the_cancelled_one(client, sdb):
    request = put_request(sdb, status="ASSIGNED")
    assignment(sdb, request, truck(sdb, "TR-001"), "CANCELLED", "2026-12-20T09:00:00+00:00")
    assignment(sdb, request, truck(sdb, "TR-003"), "ASSIGNED", "2026-12-20T09:30:00+00:00")
    body = get(client, key(M3_KEY))
    assert (body["truck_id"], body["assignment_status"]) == ("TR-003", "ASSIGNED")


def test_after_an_officer_cancels_the_assignment_the_request_is_open_and_the_last_assignment_shows_cancelled(client, sdb):
    request = put_request(sdb, status="OPEN")
    assignment(sdb, request, truck(sdb, "TR-001"), "CANCELLED", "2026-12-20T09:00:00+00:00")
    body = get(client, key(M3_KEY))
    assert (body["status"], body["truck_id"], body["assignment_status"], body["cancelled_at"]) == ("OPEN", "TR-001", "CANCELLED", None)


def test_a_cancelled_request_reports_when_it_was_cancelled_from_the_audit_trail(client, sdb):
    request = put_request(sdb, status="CANCELLED")
    sdb.rows("audit_logs").extend([
        {"entity_type": "collection_request", "entity_id": request["id"], "action": "REQUEST_CANCELLED", "created_at": "2026-12-20T09:05:00+00:00"},
        {"entity_type": "collection_request", "entity_id": request["id"], "action": "ASSIGNMENT_CANCELLED", "created_at": "2026-12-20T09:06:00+00:00"},
        {"entity_type": "collection_request", "entity_id": "someone-else", "action": "REQUEST_CANCELLED", "created_at": "2026-12-20T10:00:00+00:00"}])
    assert get(client, key(M3_KEY))["cancelled_at"] == "2026-12-20T09:05:00+00:00"


def test_cancelled_at_is_null_for_a_request_that_is_not_cancelled_even_if_the_audit_has_old_rows(client, sdb):
    request = put_request(sdb, status="OPEN")
    sdb.rows("audit_logs").append({"entity_type": "collection_request", "entity_id": request["id"], "action": "REQUEST_CANCELLED",
                                   "created_at": "2026-12-20T09:05:00+00:00"})
    assert get(client, key(M3_KEY))["cancelled_at"] is None


def test_the_fields_are_scoped_like_the_request(client, sdb):
    """A key still cannot read another source's request, so it cannot learn its truck either; staff see every source."""
    request = put_request(sdb, source="SMART_BIN", source_id="BIN-1", status="ASSIGNED")
    assignment(sdb, request, truck(sdb, "TR-002"), "ASSIGNED", "2026-12-20T09:00:00+00:00")
    assert client.get("/api/dispatch/requests/DR-5001", headers=key(M3_KEY)).status_code == 404
    assert get(client, auth("admin"))["truck_id"] == "TR-002"


def test_the_list_carries_the_same_fields_with_a_constant_number_of_queries(client, sdb):
    first = put_request(sdb, status="ASSIGNED")
    second = {**put_request(sdb, status="OPEN"), }
    second["public_id"] = "DR-5002"; second["id"] = str(uuid.uuid4()); sdb.rows("fleet_collection_requests")[-1].update(public_id="DR-5002", id=second["id"], source_id="y")
    assignment(sdb, first, truck(sdb, "TR-002"), "EN_ROUTE", "2026-12-20T09:00:00+00:00")
    queried = []
    original = sdb.table
    sdb.table = lambda name: (queried.append(name), original(name))[1]
    rows = client.get("/api/dispatch/requests?source=CITIZEN_COMPLAINT", headers=key(M3_KEY)).json()
    sdb.table = original
    assert queried.count("fleet_assignments") == 1 and queried.count("fleet_trucks") == 1       # batched: not one query per row
    by_id = {r["request_id"]: r for r in rows}
    assert by_id["DR-5001"]["truck_id"] == "TR-002" and by_id["DR-5001"]["assignment_status"] == "EN_ROUTE"
    assert by_id["DR-5002"]["truck_id"] is None
    assert all(set(r) >= FIELDS for r in rows)


def test_reading_never_writes(client, sdb):
    request = put_request(sdb, status="ASSIGNED")
    assignment(sdb, request, truck(sdb, "TR-002"), "ASSIGNED", "2026-12-20T09:00:00+00:00")
    get(client, key(M3_KEY))
    assert sdb.calls == []                                   # no rpc at all


# ======================================================================= retry scheduler
def test_interval_is_never_below_sixty_seconds_and_zero_turns_it_off():
    def of(value): return retry_interval(FleetSettings(_env_file=None, callback_retry_interval_seconds=value))
    assert of(60) == 60 and of(300) == 300
    assert of(1) == RETRY_MIN_INTERVAL_SECONDS == 60 and of(59) == 60
    assert of(0) is None and of(-5) is None
    assert FleetSettings(_env_file=None).callback_retry_interval_seconds == 60          # default


@pytest.fixture
def db():
    d = ScriptedDatabase()
    d.script("fleet_ack_callback", {"ok": True, "updated": True})
    d.script("fleet_callback_giveup", {"ok": True, "updated": True})
    return d


def test_a_pass_respects_the_backoff_clock(db):
    waiting = queued(db, attempts=2, age_s=5)               # backoff for 2 attempts = 20 s, only 5 s elapsed
    due = queued(db, attempts=2, age_s=30, public_id="DR-5002")
    send = Recorder(200, 200)
    result = deliver_pending(db, send, settings(), now=NOW)               # what the scheduler calls (ignore_backoff False)
    assert [p["request_id"] for p in send.payloads] == ["DR-5002"] and result["delivered"] == 1
    assert [p["p_request"] for n, p in db.calls if n == "fleet_ack_callback"] == [due["id"]]      # the waiting row got no send and no ack
    assert waiting["id"] not in [p["p_request"] for n, p in db.calls]


def test_a_pass_never_touches_a_parked_callback(db):
    queued(db, attempts=8, age_s=99999)                      # callback_max_attempts = 8: parked
    send = Recorder()
    assert deliver_pending(db, send, settings(), now=NOW)["attempted"] == 0 and send.payloads == []


def test_parked_callbacks_stay_visible_to_staff(client, sdb):
    row = {"id": "r", "public_id": "DR-5001", "callback_pending": "COLLECTED", "callback_attempts": 8, "updated_at": "2026-12-20T09:00:00+00:00"}
    sdb.rows("fleet_collection_requests").append(row)
    body = client.get("/api/dispatch/callbacks", headers=auth("admin")).json()
    assert body["items"] == [{"request_id": "DR-5001", "status": "COLLECTED", "attempts": 8, "parked": True}]


def test_no_url_means_no_database_work_and_no_send(monkeypatch):
    monkeypatch.setattr(callbacks, "sender_from_settings", lambda: None)
    monkeypatch.setattr("app.db.get_db", lambda: pytest.fail("a disabled scheduler must not touch the database"))
    assert callbacks.retry_pass() is None


def test_the_pass_never_raises_and_never_overlaps(monkeypatch):
    monkeypatch.setattr(callbacks, "sender_from_settings", lambda: (lambda payload: 200))
    monkeypatch.setattr("app.db.get_db", lambda: (_ for _ in ()).throw(RuntimeError("db down")))
    assert callbacks.retry_pass() is None                    # swallowed (logged), scheduler lives on
    assert callbacks._pass_lock.acquire(blocking=False)
    try:
        monkeypatch.setattr("app.db.get_db", lambda: pytest.fail("an overlapping pass must be skipped"))
        assert callbacks.retry_pass() is None
    finally:
        callbacks._pass_lock.release()


def test_the_loop_ticks_repeatedly_survives_a_failing_tick_and_stops_cleanly():
    ticks = []

    def tick():
        ticks.append(threading.current_thread() is not threading.main_thread())          # runs off the event loop
        if len(ticks) == 1:
            raise RuntimeError("boom")

    async def run():
        task = asyncio.get_running_loop().create_task(callbacks._retry_loop(0.01, tick))
        while len(ticks) < 3:
            await asyncio.sleep(0.01)
        await callbacks.stop_retry_scheduler(task)
        assert task.cancelled() or task.done()

    asyncio.run(asyncio.wait_for(run(), 10))
    assert len(ticks) >= 3 and all(ticks)


def test_the_app_starts_the_scheduler_only_when_enabled_and_stops_it_with_the_app(monkeypatch):
    from app.fleet.settings import get_fleet_settings
    monkeypatch.setattr(get_fleet_settings(), "callback_retry_interval_seconds", 0)
    with TestClient(app):
        assert app.state.callback_retry_task is None
    monkeypatch.setattr(get_fleet_settings(), "callback_retry_interval_seconds", 5)       # raised to 60
    with TestClient(app):
        task = app.state.callback_retry_task
        assert task is not None and not task.done() and task.get_name() == "fleet-callback-retry"
    assert task.cancelled() or task.done()


def test_the_default_configuration_keeps_integration_urls_disabled():
    cfg = FleetSettings(_env_file=None)
    assert cfg.collection_status_url == "" and callbacks.configured_sender(cfg, "k") is None


def test_env_example_documents_the_new_setting_without_a_secret():
    from pathlib import Path
    text = (Path(__file__).resolve().parents[1] / ".env.example").read_text(encoding="utf8")
    assert re.search(r"^CALLBACK_RETRY_INTERVAL_SECONDS=60$", text, re.M)
    assert re.search(r"^DISPATCH_API_URL=\s*$", text, re.M) and re.search(r"^COLLECTION_STATUS_URL=\s*$", text, re.M)
