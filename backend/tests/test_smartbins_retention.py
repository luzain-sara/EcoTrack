"""Reading retention: opt-in, batched, and it never touches anything but old raw readings."""
import itertools
from datetime import timedelta

import pytest

from app import db as app_db
from app.smartbins import clock, monitor, offline_watch
from app.smartbins.settings import get_bin_settings
from tests.bins_fakes import ADMIN, alerts_of, api, bdb, bin_row, issue_key, reading, register_bin, send, tick  # noqa: F401

_ids = itertools.count(500000)


def add_readings(bdb, bin_uuid, now, ages_days):
    for age in ages_days:
        at = clock.iso(now - timedelta(days=age))
        bdb.rows("smart_bin_readings").append({"id": next(_ids), "bin_id": bin_uuid, "device_id": None, "measured_at": at, "received_at": at,
                                               "fill_level_percent": 50, "weight_kg": None, "distance_cm": None})


@pytest.fixture
def bin_uuid(api, bdb):
    register_bin(api)
    return bin_row(bdb)["id"]


def test_nothing_is_deleted_by_default(bdb, bin_uuid, tick):
    assert get_bin_settings().bin_reading_retention_days == 0 and monitor.retention_days() is None
    add_readings(bdb, bin_uuid, tick.moment, [1, 400, 4000])
    assert monitor.purge_old_readings(bdb) == 0 and len(bdb.rows("smart_bin_readings")) == 3


def test_readings_older_than_the_period_are_deleted_and_newer_ones_kept(monkeypatch, bdb, bin_uuid, tick):
    monkeypatch.setattr(get_bin_settings(), "bin_reading_retention_days", 90)
    add_readings(bdb, bin_uuid, tick.moment, [1, 30, 89, 91, 200, 365])
    assert monitor.purge_old_readings(bdb) == 3
    remaining = sorted((tick.moment - monitor.clock.parse(r["received_at"])).days for r in bdb.rows("smart_bin_readings"))
    assert remaining == [1, 30, 89]


def test_a_short_setting_is_raised_to_the_minimum_so_analytics_keep_a_month(monkeypatch, bdb, bin_uuid, tick):
    monkeypatch.setattr(get_bin_settings(), "bin_reading_retention_days", 2)
    assert monitor.retention_days() == monitor.MIN_RETENTION_DAYS == 30
    add_readings(bdb, bin_uuid, tick.moment, [5, 29, 31])
    assert monitor.purge_old_readings(bdb) == 1


def test_a_backlog_is_worked_off_in_batches_oldest_first(monkeypatch, bdb, bin_uuid, tick):
    monkeypatch.setattr(get_bin_settings(), "bin_reading_retention_days", 30)
    add_readings(bdb, bin_uuid, tick.moment, [100 + i for i in range(25)] + [1, 2])
    assert [monitor.purge_old_readings(bdb, batch=10) for _ in range(4)] == [10, 10, 5, 0]
    assert len(bdb.rows("smart_bin_readings")) == 2


def test_the_bins_state_alerts_and_history_of_recent_readings_survive_a_purge(monkeypatch, api, bdb, tick):
    register_bin(api)
    key = issue_key(api)
    send(api, key, reading(fill=95, weight=1.5))
    before = bin_row(bdb)
    tick.advance(200 * 86400)
    monkeypatch.setattr(get_bin_settings(), "bin_reading_retention_days", 30)
    assert monitor.purge_old_readings(bdb) == 1
    after = bin_row(bdb)
    assert after["last_fill_percent"] == before["last_fill_percent"] == 95 and after["level_state"] == "CRITICAL"
    assert alerts_of(bdb, "OPEN", "FILL_CRITICAL"), "the open alert is not a reading and stays"


def test_the_watcher_purges_at_most_once_an_hour_and_a_purge_failure_never_breaks_the_sweep(monkeypatch, bdb, bin_uuid, tick):
    monkeypatch.setattr(app_db, "get_db", lambda: bdb)
    monkeypatch.setattr(get_bin_settings(), "bin_reading_retention_days", 30)
    monkeypatch.setitem(offline_watch._last_purge, "at", None)
    add_readings(bdb, bin_uuid, tick.moment, [100, 120])
    assert offline_watch.background_sweep() == [] and len(bdb.rows("smart_bin_readings")) == 0
    add_readings(bdb, bin_uuid, tick.moment, [150])
    offline_watch.background_sweep()
    assert len(bdb.rows("smart_bin_readings")) == 1, "the second pass inside the hour does not purge"
    monkeypatch.setitem(offline_watch._last_purge, "at", None)

    def broken(*_a, **_k):
        raise RuntimeError("delete refused")
    monkeypatch.setattr(monitor, "purge_old_readings", broken)
    assert offline_watch.background_sweep() == []                                   # the sweep result is unaffected
