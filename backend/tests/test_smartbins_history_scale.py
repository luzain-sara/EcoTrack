"""History and analytics when a window holds more readings than one request may load (30 s readings: 2 880 a day, 20 160 in the default 7 days)."""
import itertools
from datetime import timedelta

import pytest

from app.smartbins import clock, monitor
from tests.bins_fakes import ADMIN, api, bdb, bin_row, issue_key, register_bin, tick  # noqa: F401


@pytest.fixture
def small_cap(monkeypatch):
    monkeypatch.setattr(monitor, "MAX_READINGS", 240)
    monkeypatch.setattr(monitor, "SAMPLE_SLICES", 24)


def fill_history(bdb, bin_uuid, start, count, step_seconds, fill=lambda i: i % 100):
    ids = itertools.count(100000)
    for i in range(count):
        at = clock.iso(start + timedelta(seconds=i * step_seconds))
        bdb.rows("smart_bin_readings").append({"id": next(ids), "bin_id": bin_uuid, "device_id": None, "measured_at": at, "received_at": at,
                                               "fill_level_percent": fill(i), "weight_kg": None, "distance_cm": None})


def test_a_window_over_the_cap_is_sampled_across_the_WHOLE_window_not_cut_off_at_the_newest_end(api, bdb, tick, small_cap):
    register_bin(api)
    uuid = bin_row(bdb)["id"]
    start = tick.moment - timedelta(hours=24)
    fill_history(bdb, uuid, start, 2880, 30, fill=lambda i: min(100, i // 28))                    # fills steadily from 0 to 100 over the day
    result = api.get("/api/smart-bins/IND-001/readings", headers=ADMIN, params={"hours": 24, "limit": 2000}).json()
    assert result["truncated"] is True and 0 < result["count"] <= 240
    fills = [p["fill_level_percent"] for p in result["readings"]]
    assert fills[0] <= 5 and fills[-1] >= 95, "the sample must reach both ends of the window (the old code returned only the OLDEST 240 rows: 0..8 %)"
    assert fills == sorted(fills)


def test_a_window_under_the_cap_is_returned_whole_and_not_marked_sampled(api, bdb, tick, small_cap):
    register_bin(api)
    uuid = bin_row(bdb)["id"]
    fill_history(bdb, uuid, tick.moment - timedelta(hours=2), 200, 30)
    result = api.get("/api/smart-bins/IND-001/readings", headers=ADMIN, params={"hours": 24}).json()
    assert result["truncated"] is False and result["count"] == 200


def test_analytics_of_a_busy_bin_reports_the_true_reading_count_and_availability(api, bdb, tick, small_cap):
    register_bin(api)
    uuid = bin_row(bdb)["id"]
    fill_history(bdb, uuid, tick.moment - timedelta(days=1), 2880, 30, fill=lambda i: 40)
    bdb.rows("smart_bins")[0]["created_at"] = clock.iso(tick.moment - timedelta(days=30))
    result = api.get("/api/smart-bins/analytics", headers=ADMIN, params={"days": 1}).json()
    one = result["bins"][0]
    assert result["sampled"] is True
    assert one["readings"] == 2880 and one["availability_percent"] == 100.0 and one["average_fill_percent"] == 40.0
    assert all(d["readings"] is None for d in result["daily"]), "a per-day count taken from a sample would be wrong: it is withheld"


def test_analytics_below_the_cap_is_exact_and_not_sampled(api, bdb, tick, small_cap):
    register_bin(api)
    uuid = bin_row(bdb)["id"]
    fill_history(bdb, uuid, tick.moment - timedelta(hours=3), 100, 60)
    result = api.get("/api/smart-bins/analytics", headers=ADMIN, params={"days": 1}).json()
    assert result["sampled"] is False and result["bins"][0]["readings"] == 100 and sum(d["readings"] for d in result["daily"]) == 100
