"""Fill and weight thresholds, offline detection, alert generation and persistent resolution."""
import pytest

from tests.bins_fakes import (ADMIN, CITIZEN, alerts_of, api, bdb, bin_row, issue_key, reading, register_bin, send, tick)  # noqa: F401


@pytest.fixture
def key(api):
    register_bin(api)
    return issue_key(api)


def list_alerts(api, **params):
    response = api.get("/api/smart-bins/alerts", headers=ADMIN, params=params)
    assert response.status_code == 200, response.text
    return response.json()["items"]


# ================================================================ fill thresholds
def test_crossing_into_warning_then_critical_opens_one_alert_each_and_supersedes_the_lower(api, bdb, key, tick):
    assert send(api, key, reading(fill=60)).json()["alerts_opened"] == []
    assert send(api, key, reading(fill=76)).json()["alerts_opened"] == ["FILL_WARNING"]
    assert send(api, key, reading(fill=78)).json()["alerts_opened"] == []                 # still warning: no second alert
    critical = send(api, key, reading(fill=91)).json()
    assert critical["alerts_opened"] == ["FILL_CRITICAL"] and critical["level_state"] == "CRITICAL"
    assert [a["alert_type"] for a in alerts_of(bdb, "OPEN")] == ["FILL_CRITICAL"]
    warning = alerts_of(bdb, alert_type="FILL_WARNING")[0]
    assert warning["status"] == "RESOLVED" and warning["resolution"] == "AUTO" and warning["resolved_by"] is None


def test_the_alert_carries_the_bin_and_the_level(api, bdb, key):
    send(api, key, reading(fill=93))
    item = list_alerts(api)[0]
    assert item["bin_id"] == "IND-001" and item["alert_type"] == "FILL_CRITICAL" and item["severity"] == "CRITICAL"
    assert item["fill_level_percent"] == 93 and "93 %" in item["message"] and item["status"] == "OPEN" and item["area"] == "Indiranagar"


def test_exactly_at_the_thresholds(api, bdb, key):
    assert send(api, key, reading(fill=74)).json()["level_state"] == "NORMAL"
    assert send(api, key, reading(fill=75)).json()["level_state"] == "WARNING"
    assert send(api, key, reading(fill=89)).json()["level_state"] == "WARNING"
    assert send(api, key, reading(fill=90)).json()["level_state"] == "CRITICAL"


def test_a_bin_that_is_collected_resolves_its_alerts_automatically_and_can_alert_again(api, bdb, key):
    send(api, key, reading(fill=95))
    assert len(alerts_of(bdb, "OPEN")) == 1
    cleared = send(api, key, reading(fill=5)).json()
    assert cleared["level_state"] == "NORMAL" and cleared["alerts_resolved"] == 1 and not alerts_of(bdb, "OPEN")
    assert alerts_of(bdb)[0]["resolution"] == "AUTO" and alerts_of(bdb)[0]["resolved_at"]
    assert send(api, key, reading(fill=92)).json()["alerts_opened"] == ["FILL_CRITICAL"]       # a new episode, a new alert
    assert len(alerts_of(bdb)) == 2


def test_hysteresis_keeps_the_alert_until_the_fill_falls_below_the_clear_level(api, bdb, key):
    send(api, key, reading(fill=80))
    for fill in (72, 71, 74, 70):
        send(api, key, reading(fill=fill))
    assert len(alerts_of(bdb, "OPEN")) == 1 and bin_row(bdb)["level_state"] == "WARNING"
    send(api, key, reading(fill=69))
    assert not alerts_of(bdb, "OPEN") and bin_row(bdb)["level_state"] == "NORMAL"


def test_critical_drops_to_warning_only_below_the_warning_level(api, bdb, key):
    send(api, key, reading(fill=95))
    send(api, key, reading(fill=80))
    assert bin_row(bdb)["level_state"] == "CRITICAL"
    result = send(api, key, reading(fill=74)).json()
    assert result["level_state"] == "WARNING" and result["alerts_opened"] == ["FILL_WARNING"]
    assert [a["alert_type"] for a in alerts_of(bdb, "OPEN")] == ["FILL_WARNING"]


def test_per_bin_thresholds_are_used(api, bdb):
    register_bin(api, "IND-030", label="Strict", warning_percent=50, critical_percent=60, clear_percent=40)
    key = issue_key(api, "IND-030")
    assert send(api, key, reading("IND-030", fill=55)).json()["level_state"] == "WARNING"
    assert send(api, key, reading("IND-030", fill=60)).json()["level_state"] == "CRITICAL"


# ================================================================ persistence and resolution
def test_a_manually_resolved_alert_stays_resolved_while_the_bin_stays_full(api, bdb, key):
    send(api, key, reading(fill=95))
    alert = list_alerts(api)[0]
    response = api.post(f"/api/smart-bins/alerts/{alert['id']}/resolve", headers=ADMIN, json={"note": "Truck TR-002 is on its way"})
    assert response.status_code == 200 and response.json()["status"] == "RESOLVED" and response.json()["resolution"] == "MANUAL"
    for fill in (96, 97, 95):
        assert send(api, key, reading(fill=fill)).json()["alerts_opened"] == []                 # same episode: not raised again
    assert not alerts_of(bdb, "OPEN") and list_alerts(api) == []
    stored = alerts_of(bdb)[0]
    assert stored["resolved_by"] is not None and stored["resolution_note"] == "Truck TR-002 is on its way"
    send(api, key, reading(fill=10))                                                              # collected ...
    assert send(api, key, reading(fill=91)).json()["alerts_opened"] == ["FILL_CRITICAL"]          # ... and full again: a new alert


def test_resolution_is_persistent_and_listed_as_resolved(api, bdb, key):
    send(api, key, reading(fill=95))
    alert = list_alerts(api)[0]
    api.post(f"/api/smart-bins/alerts/{alert['id']}/resolve", headers=ADMIN, json={})
    resolved = list_alerts(api, status="RESOLVED")
    assert [a["id"] for a in resolved] == [alert["id"]] and resolved[0]["resolved_at"] and resolved[0]["resolution"] == "MANUAL"
    assert [a["id"] for a in list_alerts(api, status="ALL")] == [alert["id"]]


def test_resolving_twice_is_harmless_and_audited_once(api, bdb, key):
    send(api, key, reading(fill=95))
    alert = list_alerts(api)[0]
    first = api.post(f"/api/smart-bins/alerts/{alert['id']}/resolve", headers=ADMIN, json={"note": "a"}).json()
    second = api.post(f"/api/smart-bins/alerts/{alert['id']}/resolve", headers=ADMIN, json={"note": "b"}).json()
    assert first["already_resolved"] is False and second["already_resolved"] is True
    assert alerts_of(bdb)[0]["resolution_note"] == "a"
    assert len([a for a in bdb.rows("audit_logs") if a["action"] == "SMART_BIN_ALERT_RESOLVED"]) == 1


def test_resolving_an_unknown_alert_is_404(api, bdb, key):
    assert api.post("/api/smart-bins/alerts/00000000-0000-0000-0000-000000000000/resolve", headers=ADMIN, json={}).status_code == 404


def test_only_admins_can_see_or_resolve_alerts(api, bdb, key):
    send(api, key, reading(fill=95))
    alert_id = alerts_of(bdb)[0]["id"]
    assert api.get("/api/smart-bins/alerts").status_code == 401
    assert api.get("/api/smart-bins/alerts", headers=CITIZEN).status_code == 403
    assert api.post(f"/api/smart-bins/alerts/{alert_id}/resolve", headers=CITIZEN, json={}).status_code == 403
    assert alerts_of(bdb)[0]["status"] == "OPEN"


def test_filtering_alerts_by_bin(api, bdb, key):
    register_bin(api, "IND-002", label="Other")
    other = issue_key(api, "IND-002")
    send(api, key, reading(fill=95))
    send(api, other, reading("IND-002", fill=80))
    assert {a["bin_id"] for a in list_alerts(api)} == {"IND-001", "IND-002"}
    assert [a["bin_id"] for a in list_alerts(api, bin_id="ind-002")] == ["IND-002"]
    assert api.get("/api/smart-bins/alerts", headers=ADMIN, params={"bin_id": "NOPE-1"}).status_code == 404
    assert api.get("/api/smart-bins/alerts", headers=ADMIN, params={"status": "bogus"}).status_code == 422


# ================================================================ concurrency
def test_two_readings_racing_the_same_transition_raise_one_alert(api, bdb, key, monkeypatch):
    """The second reading is processed while the first is between its read and its write: both saw a NORMAL bin."""
    from app.smartbins import ingest
    real_fresh, state = ingest._fresh, {"raced": False}
    original_apply = ingest._apply

    def racing_apply(db, bin_row, reading_, received_at):
        stale = dict(bin_row)                                                                    # what the loser read
        if not state["raced"]:
            state["raced"] = True
            assert send(api, key, reading(fill=93)).status_code == 201                           # the rival wins completely
        return original_apply(db, stale, reading_, received_at)

    monkeypatch.setattr(ingest, "_apply", racing_apply)
    assert send(api, key, reading(fill=92)).status_code == 201
    assert len(alerts_of(bdb)) == 1 and alerts_of(bdb)[0]["alert_type"] == "FILL_CRITICAL" and len(bdb.rows("smart_bin_readings")) == 2


def test_the_database_unique_index_is_the_last_line_of_defence(api, bdb, key):
    from app.smartbins import alerts
    row = bin_row(bdb)
    assert alerts.open_alert(bdb, row, "OFFLINE", "WARNING", "x") is not None
    assert alerts.open_alert(bdb, row, "OFFLINE", "WARNING", "x") is None
    assert len(alerts_of(bdb)) == 1


# ================================================================ weight
def test_weight_near_the_load_cell_rating_is_a_fault_alert_not_a_fill_level(api, bdb, key):
    result = send(api, key, reading(fill=20, weight=4.6)).json()                                 # 92 % of the 5 kg cell
    assert result["alerts_opened"] == ["WEIGHT_NEAR_RATING"] and result["level_state"] == "NORMAL"
    alert = alerts_of(bdb, "OPEN")[0]
    assert alert["severity"] == "WARNING" and "not a fill level" in alert["message"] and "5 kg" in alert["message"]
    assert send(api, key, reading(fill=20, weight=4.7)).json()["alerts_opened"] == []
    assert send(api, key, reading(fill=20, weight=4.1)).json()["alerts_resolved"] == 0           # hysteresis: still above 80 %
    assert send(api, key, reading(fill=20, weight=3.9)).json()["alerts_resolved"] == 1 and not alerts_of(bdb, "OPEN")


def test_weight_thresholds_follow_each_bins_own_rating(api, bdb):
    register_bin(api, "IND-010", label="Ten", rated_kg=10)
    key = issue_key(api, "IND-010")
    assert send(api, key, reading("IND-010", fill=10, weight=4.6)).json()["alerts_opened"] == []
    assert send(api, key, reading("IND-010", fill=10, weight=9.0)).json()["alerts_opened"] == ["WEIGHT_NEAR_RATING"]


def test_weight_never_decides_the_fill_level(api, bdb, key):
    assert send(api, key, reading(fill=10, weight=4.0)).json()["level_state"] == "NORMAL"


# ================================================================ offline detection
def test_a_silent_sensor_goes_offline_after_its_window_and_the_alert_records_when(api, bdb, key, tick):
    send(api, key, reading(fill=30))
    heard = tick.iso()
    tick.advance(90)
    assert api.get("/api/smart-bins/IND-001", headers=ADMIN).json()["online"] is True              # exactly at the window: still online
    tick.advance(1)
    view = api.get("/api/smart-bins/IND-001", headers=ADMIN).json()
    assert view["online"] is False and view["status"] == "OFFLINE" and view["stale"] is True and view["seconds_since_last_reading"] == 91
    assert not alerts_of(bdb, alert_type="OFFLINE")                                                 # a single GET does not write
    items = list_alerts(api)                                                                        # the alert list sweeps
    offline = [a for a in items if a["alert_type"] == "OFFLINE"]
    assert len(offline) == 1 and heard[:19] in offline[0]["message"]
    opened = alerts_of(bdb, alert_type="OFFLINE")[0]["opened_at"]
    assert opened == tick.iso(-1)                                                                   # stamped when it BECAME overdue (last + 90 s), not "now"


def test_sweeping_repeatedly_never_duplicates_the_offline_alert(api, bdb, key, tick):
    send(api, key, reading())
    tick.advance(500)
    for _ in range(3):
        assert api.get("/api/smart-bins", headers=ADMIN).status_code == 200
        api.post("/api/smart-bins/sweep", headers=ADMIN)
    assert len(alerts_of(bdb, alert_type="OFFLINE")) == 1


def test_the_sensor_coming_back_resolves_the_offline_alert(api, bdb, key, tick):
    send(api, key, reading(fill=30))
    tick.advance(600)
    api.post("/api/smart-bins/sweep", headers=ADMIN)
    assert len(alerts_of(bdb, "OPEN", "OFFLINE")) == 1
    back = send(api, key, reading(fill=31)).json()
    assert back["alerts_resolved"] == 1 and not alerts_of(bdb, "OPEN", "OFFLINE")
    offline = alerts_of(bdb, alert_type="OFFLINE")[0]
    assert offline["resolution"] == "AUTO" and "reported again" in offline["resolution_note"]
    assert api.get("/api/smart-bins/IND-001", headers=ADMIN).json()["online"] is True


def test_an_official_resolving_an_offline_alert_is_not_reopened_by_the_next_dashboard_poll(api, bdb, key, tick):
    """The sweep runs on every list call. Without an episode check a still-silent bin would get its alert back seconds after an
    official resolved it (docs/SMART_BIN_BACKEND.md: a manually resolved alert is not raised again for the same episode)."""
    send(api, key, reading(fill=30))
    tick.advance(600)
    api.post("/api/smart-bins/sweep", headers=ADMIN)
    alert = alerts_of(bdb, "OPEN", "OFFLINE")[0]
    done = api.post(f"/api/smart-bins/alerts/{alert['id']}/resolve", headers=ADMIN, json={"note": "technician is on the way"})
    assert done.status_code == 200 and done.json()["resolution"] == "MANUAL"
    for _ in range(3):
        tick.advance(30)
        assert api.get("/api/smart-bins", headers=ADMIN).status_code == 200
        assert api.get("/api/smart-bins/alerts", headers=ADMIN).status_code == 200
        assert api.get("/api/smart-bins/analytics", headers=ADMIN).status_code == 200
        assert api.post("/api/smart-bins/sweep", headers=ADMIN).json()["offline_alerts_opened"] == []
    assert not alerts_of(bdb, "OPEN", "OFFLINE") and len(alerts_of(bdb, alert_type="OFFLINE")) == 1
    assert api.get("/api/smart-bins/IND-001", headers=ADMIN).json()["status"] == "OFFLINE"          # the bin is still SHOWN as offline


def test_a_second_silence_after_the_sensor_came_back_is_a_new_episode_with_a_new_alert(api, bdb, key, tick):
    send(api, key, reading(fill=30))
    tick.advance(600)
    api.post("/api/smart-bins/sweep", headers=ADMIN)
    alert = alerts_of(bdb, "OPEN", "OFFLINE")[0]
    api.post(f"/api/smart-bins/alerts/{alert['id']}/resolve", headers=ADMIN, json={})
    send(api, key, reading(fill=31))                                       # the sensor reports again ...
    tick.advance(600)                                                      # ... and goes silent again
    assert api.post("/api/smart-bins/sweep", headers=ADMIN).json()["offline_alerts_opened"] == ["IND-001"]
    assert len(alerts_of(bdb, alert_type="OFFLINE")) == 2 and len(alerts_of(bdb, "OPEN", "OFFLINE")) == 1


def test_the_sweep_reads_the_open_offline_alerts_once_instead_of_inserting_for_every_offline_bin(api, bdb, key, tick):
    """Every dashboard poll sweeps. A bin that is already marked offline must cost no failed INSERT (database error log noise)."""
    send(api, key, reading(fill=30))
    tick.advance(600)
    api.post("/api/smart-bins/sweep", headers=ADMIN)
    inserts = []
    real = bdb.table

    def spy(name):
        table = real(name)
        if name == "smart_bin_alerts":
            original = table.insert
            table.insert = lambda row, *a, **k: (inserts.append(row), original(row, *a, **k))[1]
        return table
    bdb.table = spy
    try:
        for _ in range(3):
            api.get("/api/smart-bins", headers=ADMIN)
    finally:
        bdb.table = real
    assert inserts == []


def test_a_bin_that_never_reported_is_no_data_not_offline(api, bdb, key, tick):
    tick.advance(100000)
    view = api.get("/api/smart-bins/IND-001", headers=ADMIN).json()
    assert view["status"] == "NO_DATA" and view["online"] is None and view["has_data"] is False
    api.post("/api/smart-bins/sweep", headers=ADMIN)
    assert not alerts_of(bdb)


def test_a_deactivated_bin_is_not_swept_and_its_open_alerts_are_closed(api, bdb, key, tick):
    send(api, key, reading(fill=95))
    assert api.patch("/api/smart-bins/IND-001", headers=ADMIN, json={"is_active": False}).status_code == 200
    assert not alerts_of(bdb, "OPEN") and alerts_of(bdb)[0]["resolution_note"] == "The bin was deactivated"
    tick.advance(100000)
    assert api.post("/api/smart-bins/sweep", headers=ADMIN).json()["offline_alerts_opened"] == []


def test_the_offline_window_is_per_bin(api, bdb, tick):
    register_bin(api, "IND-040", label="Slow", report_interval_seconds=300)
    key = issue_key(api, "IND-040")
    assert bin_row(bdb, "IND-040")["offline_after_seconds"] == 900                                  # default 3 x the interval
    send(api, key, reading("IND-040", fill=10))
    tick.advance(800)
    assert api.get("/api/smart-bins/IND-040", headers=ADMIN).json()["online"] is True
    tick.advance(101)
    assert api.get("/api/smart-bins/IND-040", headers=ADMIN).json()["online"] is False


def test_a_stale_fill_level_is_never_presented_as_current(api, bdb, key, tick):
    send(api, key, reading(fill=95))
    tick.advance(1000)
    view = api.get("/api/smart-bins/IND-001", headers=ADMIN).json()
    assert view["status"] == "OFFLINE" and view["stale"] is True and view["fill_level_percent"] == 95        # shown, flagged, never as 'CRITICAL now'
    assert view["last_updated"] is not None
