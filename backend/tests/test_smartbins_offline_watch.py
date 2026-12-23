"""Offline detection without a dashboard: the background watcher opens the persistent OFFLINE alert by itself."""
import asyncio

import pytest

from app import db as app_db
from app.smartbins import offline_watch
from app.smartbins.settings import get_bin_settings
from tests.bins_fakes import ADMIN, alerts_of, api, bdb, issue_key, reading, register_bin, send, tick  # noqa: F401


@pytest.fixture
def key(api):
    register_bin(api)
    return issue_key(api)


@pytest.fixture
def watcher_db(monkeypatch, bdb):
    monkeypatch.setattr(app_db, "get_db", lambda: bdb)
    return bdb


def test_a_silent_bin_gets_its_offline_alert_with_nobody_looking_at_the_dashboard(api, watcher_db, key, tick):
    send(api, key, reading(fill=30))
    heard = tick.iso()
    tick.advance(91)
    assert not alerts_of(watcher_db, alert_type="OFFLINE")                  # nothing has opened it yet: no dashboard call was made
    assert offline_watch.background_sweep() == ["IND-001"]
    alert = alerts_of(watcher_db, "OPEN", "OFFLINE")[0]
    assert alert["opened_at"] == tick.iso(-1) and heard[:19] in alert["message"]       # stamped when it became overdue, not when the sweep ran
    assert offline_watch.background_sweep() == []                           # idempotent: a second run, or a second worker, adds nothing


def test_a_bin_inside_its_window_or_that_never_reported_gets_no_alert(api, watcher_db, key, tick):
    assert offline_watch.background_sweep() == []                           # registered, never reported: no data, not offline
    send(api, key, reading(fill=30))
    tick.advance(90)
    assert offline_watch.background_sweep() == [] and not alerts_of(watcher_db, alert_type="OFFLINE")


def test_the_watcher_respects_a_manual_resolution_and_the_dashboard_sweep_respects_the_watcher(api, watcher_db, key, tick):
    send(api, key, reading(fill=30))
    tick.advance(600)
    assert offline_watch.background_sweep() == ["IND-001"]
    alert = alerts_of(watcher_db, "OPEN", "OFFLINE")[0]
    assert api.post(f"/api/smart-bins/alerts/{alert['id']}/resolve", headers=ADMIN, json={}).status_code == 200
    assert offline_watch.background_sweep() == [] and not alerts_of(watcher_db, "OPEN", "OFFLINE")
    api.get("/api/smart-bins", headers=ADMIN)
    assert len(alerts_of(watcher_db, alert_type="OFFLINE")) == 1


def test_a_failing_sweep_is_logged_and_never_raises(monkeypatch, watcher_db, caplog):
    def broken(*_a, **_k):
        raise RuntimeError("database unreachable")
    monkeypatch.setattr(offline_watch.monitor, "sweep_offline", broken)
    assert offline_watch.background_sweep() is None
    assert "offline sweep failed" in caplog.text


def test_the_interval_is_raised_to_the_minimum_and_zero_switches_the_watcher_off(monkeypatch):
    settings = get_bin_settings()
    monkeypatch.setattr(settings, "bin_offline_sweep_seconds", 60)
    assert offline_watch.sweep_interval() == 60
    monkeypatch.setattr(settings, "bin_offline_sweep_seconds", 3)
    assert offline_watch.sweep_interval() == offline_watch.MIN_SWEEP_SECONDS
    monkeypatch.setattr(settings, "bin_offline_sweep_seconds", 0)
    assert offline_watch.sweep_interval() is None

    async def go():
        return offline_watch.start_watcher()
    assert asyncio.run(go()) is None


def test_the_task_keeps_running_after_a_failed_tick_and_stops_cleanly(monkeypatch):
    monkeypatch.setattr(offline_watch, "sweep_interval", lambda: 0.01)
    ticks = []

    def flaky():
        ticks.append(1)
        if len(ticks) == 1:
            raise RuntimeError("first tick fails")

    async def go():
        task = offline_watch.start_watcher(flaky)
        for _ in range(200):
            if len(ticks) >= 3:
                break
            await asyncio.sleep(0.01)
        await offline_watch.stop_watcher(task)
        return task
    task = asyncio.run(go())
    assert len(ticks) >= 3 and task.done()


def test_the_app_starts_and_stops_both_background_tasks_with_its_lifespan(monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app
    monkeypatch.setattr(offline_watch, "sweep_interval", lambda: 3600)
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        task = app.state.smartbin_offline_task
        assert task is not None and not task.done()
    assert task.done()


def test_an_unconfigured_database_is_one_warning_line_not_a_traceback_every_minute(monkeypatch, caplog):
    from fastapi import HTTPException

    def unconfigured():
        raise HTTPException(503, "Backend is not configured")
    monkeypatch.setattr(app_db, "get_db", unconfigured)
    assert offline_watch.background_sweep() is None
    assert "offline sweep skipped: Backend is not configured" in caplog.text and "Traceback" not in caplog.text
