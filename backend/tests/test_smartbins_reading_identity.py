"""Retry de-duplication that does not need a device clock: the firmware's per-reading `reading_id`.

Two switches decide the behaviour, and both directions are tested:
  * BIN_READING_ID_STORAGE off (the DEFAULT): an id is accepted and ignored, exactly the behaviour before it existed;
  * BIN_READING_ID_STORAGE on: the id is stored and the database refuses a second reading with the same (bin, id).
The database part (the unique index of docs/proposals/smart_bin_reading_identity.proposal.sql) is emulated by bins_fakes.UNIQUE and proven in real SQL by
supabase/tests/smart_bins.test.mjs and, with real concurrent connections, by backend/tests/realpg/."""
import json

import pytest

from app.smartbins.settings import get_bin_settings
from tests.bins_fakes import ADMIN, api, bdb, bin_row, issue_key, reading, register_bin, send, tick  # noqa: F401
from tests.test_smartbins_firmware_emitted import emitted, post, two_bins  # noqa: F401


@pytest.fixture
def key(api):
    register_bin(api)
    return issue_key(api)


@pytest.fixture
def storage_on(monkeypatch):
    monkeypatch.setattr(get_bin_settings(), "bin_reading_id_storage", True)


def with_id(rid, **kwargs):
    return {**reading(**kwargs), "reading_id": rid}


# ================================================================ validation
@pytest.mark.parametrize("rid", ["9f3a51c2-1", "A", "a.b_c-9", "x" * 40, "0" * 8 + "-" + "9" * 10])
def test_a_well_formed_reading_id_is_accepted(api, bdb, key, rid):
    assert send(api, key, with_id(rid)).status_code == 201


@pytest.mark.parametrize("rid", ["", "x" * 41, "has space", "semi;colon", "quote\"", "ünï", "a/b", "../x", 12, 1.5, True, ["a"], {"a": 1}])
def test_a_malformed_reading_id_is_refused_with_a_clear_code_and_stores_nothing(api, bdb, key, rid):
    response = send(api, key, with_id(rid))
    assert response.status_code == 422, response.text
    assert any(e["code"] == "INVALID_READING_ID" and e["field"] == "reading_id" for e in response.json()["errors"])
    assert not bdb.rows("smart_bin_readings")


def test_a_null_reading_id_is_the_same_as_none_sent(api, bdb, key):
    response = send(api, key, with_id(None))
    assert response.status_code == 201 and "reading_id_dedupe" not in response.json()


# ================================================================ default (storage OFF): unchanged behaviour for everybody
def test_with_storage_off_the_id_is_ignored_and_nothing_new_is_written(api, bdb, key):
    first = send(api, key, with_id("9f3a51c2-1"))
    again = send(api, key, with_id("9f3a51c2-1"))
    assert first.status_code == 201 and again.status_code == 201                    # no clock and no storage: still the documented old behaviour
    assert first.json()["reading_id_dedupe"] is False                               # and the response says so, so a bench user is not misled
    assert all("device_reading_id" not in r for r in bdb.rows("smart_bin_readings"))
    assert len(bdb.rows("smart_bin_readings")) == 2


def test_the_default_setting_is_off():
    assert get_bin_settings().bin_reading_id_storage is False


# ================================================================ storage ON
def test_a_retry_of_a_reading_without_a_device_time_is_a_duplicate(api, bdb, key, storage_on):
    first = send(api, key, with_id("9f3a51c2-1", fill=40))
    again = send(api, key, with_id("9f3a51c2-1", fill=40))                           # the response was lost; the firmware resends identical bytes
    assert first.status_code == 201 and first.json()["reading_id_dedupe"] is True
    assert again.status_code == 200 and again.json()["status"] == "duplicate"
    assert len(bdb.rows("smart_bin_readings")) == 1
    assert bdb.rows("smart_bin_readings")[0]["device_reading_id"] == "9f3a51c2-1"


def test_a_duplicate_changes_nothing_else(api, bdb, key, storage_on):
    send(api, key, with_id("aa000001-1", fill=95, weight=1.0))                      # opens a CRITICAL alert
    alerts, state = len(bdb.rows("smart_bin_alerts")), dict(bin_row(bdb))
    assert send(api, key, with_id("aa000001-1", fill=95, weight=1.0)).json()["status"] == "duplicate"
    assert len(bdb.rows("smart_bin_alerts")) == alerts and bin_row(bdb) == state


def test_consecutive_readings_have_different_ids_and_are_all_stored(api, bdb, key, storage_on):
    for n in range(1, 6):
        assert send(api, key, with_id(f"9f3a51c2-{n}", fill=10 * n)).status_code == 201
    assert len(bdb.rows("smart_bin_readings")) == 5


def test_a_restart_gives_a_new_nonce_so_the_same_number_is_a_new_reading(api, bdb, key, storage_on):
    assert send(api, key, with_id("9f3a51c2-1")).status_code == 201
    assert send(api, key, with_id("51c0ffee-1")).status_code == 201                  # after the ESP32 restarted: sequence is 1 again, nonce is not
    assert len(bdb.rows("smart_bin_readings")) == 2


def test_the_same_id_string_on_two_bins_is_two_readings(api, bdb, key, storage_on):
    register_bin(api, "IND-002", label="Second", rated_kg=10)
    key_b = issue_key(api, "IND-002")
    assert send(api, key, with_id("9f3a51c2-1")).status_code == 201
    assert send(api, key_b, {**with_id("9f3a51c2-1"), "bin_id": "IND-002"}).status_code == 201
    assert len(bdb.rows("smart_bin_readings")) == 2


def test_a_reading_with_both_a_valid_time_and_an_id_is_deduplicated_either_way(api, bdb, key, storage_on, tick):
    stamp = tick.moment.strftime("%Y-%m-%dT%H:%M:%SZ")
    assert send(api, key, with_id("9f3a51c2-1", timestamp=stamp)).status_code == 201
    assert send(api, key, with_id("9f3a51c2-1", timestamp=stamp)).json()["status"] == "duplicate"
    # a retry whose id was lost on the way (an older firmware build re-posting the same device time) is still caught by the timestamp index
    assert send(api, key, reading(timestamp=stamp)).json()["status"] == "duplicate"
    assert len(bdb.rows("smart_bin_readings")) == 1


def test_a_client_that_sends_no_id_is_unaffected_and_still_not_deduplicated_without_a_time(api, bdb, key, storage_on):
    assert send(api, key, reading()).status_code == 201 and send(api, key, reading()).status_code == 201
    assert len(bdb.rows("smart_bin_readings")) == 2
    assert all(r.get("device_reading_id") is None for r in bdb.rows("smart_bin_readings"))


def test_a_rate_limited_reading_is_not_marked_as_seen(api, bdb, key, storage_on, monkeypatch, tick):
    """The limit is checked before storing, so a refused reading leaves no id behind and its identical retry is accepted once the window has emptied."""
    from app.smartbins import devices
    monkeypatch.setattr(get_bin_settings(), "bin_device_rate_per_minute", 1)
    assert send(api, key, with_id("9f3a51c2-1")).status_code == 201
    devices.limiter.reset()
    refused = send(api, key, with_id("9f3a51c2-2"))
    assert refused.status_code == 429 and len(bdb.rows("smart_bin_readings")) == 1
    tick.advance(61)
    devices.limiter.reset()
    assert send(api, key, with_id("9f3a51c2-2")).status_code == 201                  # the retry of the refused reading: new, not a duplicate


def test_a_failure_while_updating_removes_the_stored_id_so_the_retry_is_processed(api, bdb, key, storage_on, monkeypatch):
    from app.smartbins import ingest
    real = ingest._apply

    def boom(*args, **kwargs):
        raise RuntimeError("database outage")
    monkeypatch.setattr(ingest, "_apply", boom)
    with pytest.raises(RuntimeError):
        send(api, key, with_id("9f3a51c2-1"))
    assert not bdb.rows("smart_bin_readings")                                       # the half-processed copy was removed, so ...
    monkeypatch.setattr(ingest, "_apply", real)
    assert send(api, key, with_id("9f3a51c2-1")).status_code == 201                  # ... the retry is not mistaken for a duplicate


# ================================================================ the real firmware's bytes
def test_the_firmware_identity_payloads_deduplicate_per_bin_and_across_restarts(api, bdb, two_bins, emitted, storage_on):
    a1, a2 = emitted["id_bin_a_first"], emitted["id_bin_a_second"]
    b1, restart = emitted["id_bin_b_first"], emitted["id_bin_a_after_restart"]
    assert json.loads(a1[1])["reading_id"] == "9f3a51c2-1" and json.loads(b1[1])["reading_id"] == "9f3a51c2-1"
    assert post(api, two_bins, *a1).status_code == 201
    assert post(api, two_bins, *a1).json()["status"] == "duplicate"                  # byte-identical retry after a lost response
    assert post(api, two_bins, *a2).status_code == 201                               # the next reading is a new one
    assert post(api, two_bins, *b1).status_code == 201                               # bin B's #1 is not bin A's #1
    assert post(api, two_bins, *restart).status_code == 201                          # after a restart the number repeats but the nonce does not
    assert len(bdb.rows("smart_bin_readings")) == 4


def test_the_firmware_payload_without_identity_is_the_old_payload(emitted):
    assert "reading_id" not in emitted["both_signals_bin_a"][1]


# ================================================================ the lost-update guard on last_reading_at
def test_an_older_reading_that_raced_a_newer_one_cannot_overwrite_the_latest_state(api, bdb, key, tick, monkeypatch):
    """Level and alarm are the SAME for all three readings (NORMAL, no alarm), so the older conditions (weight_alarm, level_state) cannot tell the
    state has moved on. The older reading decides from a snapshot taken before the newer one committed; only the last_reading_at condition makes
    its update fail and be decided again, now as 'not the latest'."""
    from datetime import timedelta
    from app.smartbins import clock, ingest
    t0 = tick.moment.replace(microsecond=0) - timedelta(seconds=300)
    t1, t2 = t0 + timedelta(seconds=100), t0 + timedelta(seconds=200)
    assert send(api, key, reading(fill=30, weight=0.5, timestamp=clock.iso(t0))).status_code == 201
    snapshot = dict(bin_row(bdb))                                                    # the state the slow request read
    original_apply, raced = ingest._apply, {"done": False}

    def racing_apply(db, bin_row_, reading_, received_at):
        if not raced["done"] and reading_.measured_at == t1:
            raced["done"] = True
            monkeypatch.setattr(ingest, "_apply", original_apply)                   # the NEWER reading commits in the middle of the older one
            assert send(api, key, reading(fill=40, weight=0.9, timestamp=clock.iso(t2))).status_code == 201
            monkeypatch.setattr(ingest, "_apply", racing_apply)
            return original_apply(db, snapshot, reading_, received_at)               # ... and the older one still decides from the stale snapshot
        return original_apply(db, bin_row_, reading_, received_at)
    monkeypatch.setattr(ingest, "_apply", racing_apply)
    late = send(api, key, reading(fill=20, weight=0.3, timestamp=clock.iso(t1)))
    assert late.status_code == 201 and raced["done"]
    stored = bin_row(bdb)
    assert stored["last_fill_percent"] == 40 and stored["last_weight_kg"] == 0.9, "the older reading moved the latest state backwards"
    assert clock.parse(stored["last_reading_at"]) == t2 and len(bdb.rows("smart_bin_readings")) == 3
