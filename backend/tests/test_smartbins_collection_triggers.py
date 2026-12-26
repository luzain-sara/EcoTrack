"""Threshold detection end to end: telemetry in, collection cycles out (database only; the fleet service is never involved here).

Covers weight-only, fill-only and combined telemetry, simultaneous crossings, stale / late / invalid readings, the frozen quantity,
re-arm hysteresis and the independence of telemetry from everything that happens to a cycle afterwards."""
from types import SimpleNamespace

import pytest

from app.smartbins import clock, cycles
from tests.bins_fakes import ADMIN, alerts_of, api, auto_rearm, bdb, bin_row, issue_key, reading, register_bin, send, tick  # noqa: F401  (fixtures)

CYCLES = "smart_bin_collection_cycles"


@pytest.fixture
def unit(api, bdb, tick):
    """IND-001: a 10 kg waste capacity on a 20 kg load cell. Collection at 90 % = 9 kg."""
    register_bin(api, capacity_kg=10, rated_kg=20)
    return SimpleNamespace(key=issue_key(api), api=api, db=bdb, tick=tick)


def push(unit, weight=None, fill=None, advance=30):
    unit.tick.advance(advance)
    response = send(unit.api, unit.key, reading(weight=weight, fill=fill, distance=None))
    assert response.status_code == 201, response.text
    return response.json()


def rows(unit):
    return unit.db.rows(CYCLES)


def close(unit, state="COLLECTED", rearmed=False):
    """What the poller does when the fleet reports the end of a cycle (written directly so these tests stay about the trigger)."""
    row = rows(unit)[-1]
    now = clock.iso(unit.tick.now())
    row |= {"state": state, "closed_at": now, "fleet_request_id": row["fleet_request_id"] or "DR-5001",
            ("collected_at" if state == "COLLECTED" else "cancelled_at"): now, "rearmed_at": now if rearmed else None}
    return row


# ================================================================ the three kinds of telemetry
def test_weight_only_telemetry_opens_a_cycle_at_90_percent_of_the_waste_capacity(unit):
    assert push(unit, weight=8.9)["collection"] is None and rows(unit) == []
    answer = push(unit, weight=9.0)
    cycle = rows(unit)[0]
    assert answer["collection"] == "created"
    assert (cycle["state"], cycle["trigger_source"], cycle["cycle_no"], cycle["cycle_key"]) == ("PENDING_SEND", "WEIGHT", 1, "IND-001-C1")
    assert cycle["estimated_kg"] == 9.0 and cycle["estimate_source"] == "SENSOR_NET_WEIGHT"
    assert float(cycle["trigger_weight_percent"]) == 90.0 and cycle["trigger_fill_percent"] is None
    assert cycle["payload"]["estimated_quantity_kg"] == 9.0 and cycle["payload"]["source_id"] == "IND-001" and cycle["payload"]["reference"] == "IND-001-C1"


def test_the_quantity_is_the_net_weight_not_the_capacity_and_not_a_default(unit):
    push(unit, weight=9.37)
    cycle = rows(unit)[0]
    assert cycle["estimated_kg"] == 9.37 and cycle["payload"]["estimated_quantity_kg"] == 9.37
    assert cycle["estimated_kg"] not in (10, 120, 10.0)


def test_fill_only_telemetry_waits_for_a_weight_instead_of_inventing_one(unit):
    answer = push(unit, fill=92)
    cycle = rows(unit)[0]
    assert answer["collection"] == "created"
    assert (cycle["state"], cycle["trigger_source"], cycle["payload"], cycle["estimated_kg"]) == ("AWAITING_WEIGHT", "FILL", None, None)
    assert cycle["last_error_code"] == "NO_VALID_WEIGHT" and "weight" in cycle["last_error_message"]
    assert push(unit, fill=95)["collection"] == "open_cycle" and len(rows(unit)) == 1          # still one cycle, still no number


def test_a_waiting_cycle_is_sent_with_the_first_valid_weight_that_arrives(unit):
    push(unit, fill=92)
    push(unit, weight=7.25, fill=92)
    cycle = rows(unit)[0]
    assert cycle["state"] == "PENDING_SEND" and cycle["estimated_kg"] == 7.25 and cycle["payload"]["estimated_quantity_kg"] == 7.25
    assert cycle["trigger_source"] == "FILL" and cycle["last_error_message"] is None
    before = dict(cycle["payload"])
    push(unit, weight=8.5, fill=93)                                                              # the payload is frozen: later weights do not change it
    assert rows(unit)[0]["payload"] == before


def test_fill_trigger_with_a_load_cell_reading_zero_is_a_sensor_problem_not_a_zero_kg_request(unit):
    push(unit, weight=0.0, fill=95)
    cycle = rows(unit)[0]
    assert cycle["state"] == "AWAITING_WEIGHT" and cycle["payload"] is None
    assert "load cell" in cycle["last_error_message"]


def test_combined_telemetry_opens_exactly_one_cycle(unit):
    push(unit, weight=9.4, fill=94)
    assert len(rows(unit)) == 1 and rows(unit)[0]["trigger_source"] == "WEIGHT_AND_FILL"


def test_weight_trigger_with_a_low_fill_reading_still_triggers_and_the_disagreement_is_shown(unit):
    push(unit, weight=9.5, fill=20)
    assert len(rows(unit)) == 1
    view = unit.api.get("/api/smart-bins/IND-001", headers=ADMIN).json()
    assert view["utilization"]["signals_disagree"] is True
    assert view["utilization"]["weight_percent"] == 95.0 and view["utilization"]["fill_percent"] == 20


# ================================================================ no duplicates
def test_repeated_over_threshold_readings_never_create_a_second_cycle(unit):
    for weight in (9.0, 9.2, 9.5, 9.9, 9.1):
        push(unit, weight=weight)
    assert len(rows(unit)) == 1
    assert rows(unit)[0]["estimated_kg"] == 9.0                                                  # the first valid weight, frozen


def test_two_readings_that_both_see_no_open_cycle_still_make_one(unit, monkeypatch):
    """Both requests pass the 'is a cycle open?' check before either inserted. The database's one-open-cycle index decides."""
    push(unit, weight=9.5)
    row = rows(unit)[0]
    rows(unit).clear()
    real_open, calls = cycles.open_cycle, []

    def blind_first_time(db, bin_uuid):
        calls.append(1)
        return None if len(calls) == 1 else real_open(db, bin_uuid)
    monkeypatch.setattr(cycles, "open_cycle", blind_first_time)
    rows(unit).append(row)                                                                       # the OTHER request's cycle is already stored
    result = cycles.on_reading(unit.db, row["bin_id"], unit.tick.now())
    assert len(rows(unit)) == 1 and result["action"] in ("adopted", "open_cycle")


def test_concurrent_crossing_adopts_the_winners_cycle_and_creates_nothing(unit, monkeypatch):
    unit.tick.advance(30)
    bin_uuid = bin_row(unit.db)["id"]
    send(unit.api, unit.key, reading(weight=9.5, fill=None, distance=None))                      # creates the cycle (the 'winner')
    assert len(rows(unit)) == 1
    winner = dict(rows(unit)[0])
    real_open, real_latest, seen = cycles.open_cycle, cycles.latest_cycle, {"open": 0, "latest": 0}

    def blind_once(name, real):
        def look(db, b):
            seen[name] += 1
            return None if seen[name] == 1 else real(db, b)                                       # a slower request that saw nothing the first time
        return look
    monkeypatch.setattr(cycles, "open_cycle", blind_once("open", real_open))
    monkeypatch.setattr(cycles, "latest_cycle", blind_once("latest", real_latest))
    outcome = cycles.on_reading(unit.db, bin_uuid, unit.tick.now())
    assert len(rows(unit)) == 1 and rows(unit)[0]["id"] == winner["id"]
    assert outcome["cycle_id"] == winner["id"]


def test_the_cycle_number_collision_is_retried(unit, monkeypatch):
    push(unit, weight=9.5)
    close(unit, "CANCELLED", rearmed=True)
    real_latest, seen = cycles.latest_cycle, []

    def stale_once(db, bin_uuid):
        seen.append(1)
        return None if len(seen) == 1 else real_latest(db, bin_uuid)
    monkeypatch.setattr(cycles, "latest_cycle", stale_once)
    push(unit, weight=9.5)
    assert sorted(r["cycle_no"] for r in rows(unit)) == [1, 2]


# ================================================================ invalid, stale and late readings
@pytest.mark.parametrize("body", [{"weight_kg": 25.0}, {"weight_kg": -1}, {"weight_kg": "9.5"}, {"fill_level_percent": 101}, {"fill_level_percent": -3},
                                  {"distance_cm": 1.0}, {"distance_cm": 900.0}])
def test_invalid_readings_never_open_a_cycle(unit, body):
    unit.tick.advance(30)
    response = send(unit.api, unit.key, {"bin_id": "IND-001", **body})
    assert response.status_code == 422
    assert rows(unit) == [] and bin_row(unit.db)["last_weight_kg"] is None


def test_a_weight_above_the_load_cell_rating_is_a_sensor_fault_and_triggers_nothing(unit):
    unit.tick.advance(30)
    assert send(unit.api, unit.key, reading(weight=21, fill=None, distance=None)).status_code == 422
    assert rows(unit) == []


def test_the_load_cell_rating_is_judged_on_net_plus_tare(api, bdb, tick):
    register_bin(api, bin_id="TARE-001", capacity_kg=3, rated_kg=5, tare_kg=1.5)
    key = issue_key(api, "TARE-001")
    tick.advance(30)
    assert send(api, key, reading("TARE-001", weight=3.6, fill=None, distance=None)).status_code == 422       # 3.6 + 1.5 > 5
    tick.advance(30)
    ok = send(api, key, reading("TARE-001", weight=3.4, fill=None, distance=None))                            # 3.4 + 1.5 = 4.9 <= 5
    assert ok.status_code == 201
    assert [a["alert_type"] for a in alerts_of(bdb, "OPEN")] == ["WEIGHT_NEAR_RATING"]


def test_a_stale_weight_is_never_the_estimate_of_a_later_fill_trigger(unit):
    push(unit, weight=5.0)
    push(unit, fill=96, advance=200)                                                             # 200 s later: the old weight is outside the 90 s window
    cycle = rows(unit)[0]
    assert cycle["state"] == "AWAITING_WEIGHT" and cycle["estimated_kg"] is None


def test_a_silent_sensor_opens_nothing(unit):
    push(unit, weight=5.0)
    unit.tick.advance(1000)
    assert cycles.on_reading(unit.db, bin_row(unit.db)["id"], unit.tick.now()) is None and rows(unit) == []


def test_a_late_reading_stored_for_history_does_not_trigger_a_cycle(unit):
    push(unit, weight=5.0)
    late_stamp = clock.iso(unit.tick.now() - __import__("datetime").timedelta(seconds=60))
    unit.tick.advance(5)
    response = send(unit.api, unit.key, reading(weight=9.9, fill=None, distance=None, timestamp=late_stamp))
    assert response.status_code == 201 and response.json()["late"] is True
    assert rows(unit) == [] and float(bin_row(unit.db)["last_weight_kg"]) == 5.0


def test_a_broken_collection_evaluation_never_fails_or_loses_the_reading(unit, monkeypatch):
    monkeypatch.setattr(cycles, "on_reading", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("database hiccup")))
    unit.tick.advance(30)
    response = send(unit.api, unit.key, reading(weight=9.5, fill=None, distance=None))
    assert response.status_code == 201 and response.json()["collection"] == "error"
    assert len(unit.db.rows("smart_bin_readings")) == 1 and float(bin_row(unit.db)["last_weight_kg"]) == 9.5


# ================================================================ alerts stay separate from requests
def test_existing_alerts_are_unchanged_and_independent_of_the_cycle(unit):
    push(unit, weight=8.0, fill=80)
    assert [a["alert_type"] for a in alerts_of(unit.db, "OPEN")] == ["FILL_WARNING"]
    push(unit, weight=9.5, fill=95)
    assert [a["alert_type"] for a in alerts_of(unit.db, "OPEN")] == ["FILL_CRITICAL"] and len(rows(unit)) == 1
    alert = alerts_of(unit.db, "OPEN")[0]
    assert unit.api.post(f"/api/smart-bins/alerts/{alert['id']}/resolve", headers=ADMIN, json={"note": "seen"}).status_code == 200
    assert rows(unit)[0]["state"] == "PENDING_SEND"                                               # resolving an alert does not touch the request
    push(unit, weight=4.0, fill=40)
    assert not alerts_of(unit.db, "OPEN") and rows(unit)[0]["state"] == "PENDING_SEND"             # nor does an alert clearing on its own


# ================================================================ configuration
def test_thresholds_are_configurable_per_bin_through_the_admin_api(unit):
    patched = unit.api.patch("/api/smart-bins/IND-001", headers=ADMIN, json={"collect_weight_percent": 80, "rearm_weight_percent": 50})
    assert patched.status_code == 200 and patched.json()["collection_thresholds"]["collect_weight_percent"] == 80
    push(unit, weight=7.9)
    assert rows(unit) == []
    push(unit, weight=8.0)
    assert len(rows(unit)) == 1


def test_rearm_must_stay_below_collect(unit):
    for body in ({"rearm_weight_percent": 95}, {"collect_fill_percent": 60}, {"rearm_fill_percent": 91}):
        response = unit.api.patch("/api/smart-bins/IND-001", headers=ADMIN, json=body)
        assert response.status_code == 422 and response.json()["code"] == "INVALID_CONFIGURATION", body


def test_a_new_bin_gets_the_90_and_70_defaults(unit):
    thresholds = unit.api.get("/api/smart-bins/IND-001", headers=ADMIN).json()["collection_thresholds"]
    assert thresholds == {"collect_fill_percent": 90, "collect_weight_percent": 90, "rearm_fill_percent": 70, "rearm_weight_percent": 70}


def test_a_bin_with_no_capacity_still_collects_on_the_fill_level_and_says_why_weight_cannot(api, bdb, tick):
    registered = register_bin(api, bin_id="NOCAP-01", capacity_kg=None, rated_kg=10) if False else None
    body = {"bin_id": "NOCAP-01", "label": "No capacity", "latitude": 12.9, "longitude": 77.6, "rated_kg": 10}
    created = api.post("/api/smart-bins", headers=ADMIN, json=body).json()
    assert any("capacity" in w for w in created["warnings"])
    key = issue_key(api, "NOCAP-01")
    tick.advance(30)
    send(api, key, reading("NOCAP-01", weight=9.5, fill=None, distance=None))
    assert bdb.rows(CYCLES) == []                                                                  # 9.5 kg of what? no capacity, so no weight percentage
    tick.advance(30)
    send(api, key, reading("NOCAP-01", weight=9.5, fill=95, distance=None))
    cycle = bdb.rows(CYCLES)[0]
    assert cycle["trigger_source"] == "FILL" and cycle["estimated_kg"] == 9.5                      # the real net weight is still the quantity


# ================================================================ re-arm hysteresis and repeat cycles
def test_after_a_collection_a_new_cycle_needs_the_bin_to_be_seen_below_70_percent_first(unit, auto_rearm):
    push(unit, weight=9.5)
    close(unit, "COLLECTED")
    for weight in (9.5, 9.9, 8.0, 7.0):                                                            # full again, or between 70 % and 90 %: never re-armed
        push(unit, weight=weight)
        assert len(rows(unit)) == 1 and rows(unit)[0]["rearmed_at"] is None, weight
    push(unit, weight=6.9)
    assert rows(unit)[0]["rearmed_at"] is not None and len(rows(unit)) == 1                         # re-armed; 6.9 is not a trigger
    push(unit, weight=8.9)
    assert len(rows(unit)) == 1
    push(unit, weight=9.0)
    assert [r["cycle_no"] for r in rows(unit)] == [1, 2] and rows(unit)[1]["state"] == "PENDING_SEND"
    assert rows(unit)[1]["cycle_key"] == "IND-001-C2"


def test_a_driver_marks_it_collected_but_the_bin_still_reads_full(unit):
    push(unit, weight=9.5)
    close(unit, "COLLECTED")
    push(unit, weight=9.4, advance=60)
    assert rows(unit)[0]["still_full_at"] is None and len(rows(unit)) == 1                          # too soon: the truck may still be emptying it
    push(unit, weight=9.4, advance=600)
    assert rows(unit)[0]["still_full_at"] is not None and len(rows(unit)) == 1                      # flagged, and NO second request
    assert float(bin_row(unit.db)["last_weight_kg"]) == 9.4                                         # the physical reading is never overwritten
    view = unit.api.get("/api/smart-bins/IND-001/collection", headers=ADMIN).json()["current"]
    assert view["still_full"] is True and "still reports full" in view["message"]


def test_partial_emptying_leaves_the_bin_unarmed(unit):
    push(unit, weight=9.5)
    close(unit, "COLLECTED")
    push(unit, weight=7.5, advance=700)                                                             # half emptied: below 90 %, above 70 %
    push(unit, weight=9.2)                                                                          # fills up again
    assert len(rows(unit)) == 1 and rows(unit)[0]["rearmed_at"] is None


def test_a_cancelled_cycle_also_waits_for_the_bin_to_be_seen_empty(unit):
    push(unit, weight=9.5)
    close(unit, "CANCELLED")
    push(unit, weight=9.8)
    assert len(rows(unit)) == 1
    push(unit, weight=1.0)
    push(unit, weight=9.5)
    assert len(rows(unit)) == 2


def test_a_sensor_that_goes_silent_cannot_rearm_the_bin(unit):
    push(unit, weight=9.5)
    close(unit, "COLLECTED")
    unit.tick.advance(3600)
    assert cycles.on_reading(unit.db, bin_row(unit.db)["id"], unit.tick.now())["action"] == "not_rearmed"
    assert rows(unit)[0]["rearmed_at"] is None and len(rows(unit)) == 1


def test_a_refill_while_the_request_is_still_open_changes_nothing(unit):
    push(unit, weight=9.0)
    before = dict(rows(unit)[0])
    push(unit, weight=1.0)                                                                          # emptied by someone while the request is open
    push(unit, weight=9.9)                                                                          # refilled
    assert len(rows(unit)) == 1 and rows(unit)[0]["payload"] == before["payload"] and rows(unit)[0]["state"] == "PENDING_SEND"


def test_two_readings_that_disagree_on_being_empty_do_not_rearm(unit, auto_rearm):
    push(unit, weight=9.5, fill=95)
    close(unit, "COLLECTED")
    push(unit, weight=1.0, fill=95)                                                                 # the load cell says empty, the ultrasonic says full
    assert rows(unit)[0]["rearmed_at"] is None
    push(unit, weight=1.0, fill=30)
    assert rows(unit)[0]["rearmed_at"] is not None


def test_a_waiting_cycle_whose_bin_now_reads_empty_is_not_sent_but_not_closed_either(unit):
    push(unit, fill=95)
    push(unit, weight=1.0, fill=10)
    cycle = rows(unit)[0]
    assert cycle["state"] == "AWAITING_WEIGHT" and cycle["payload"] is None and "emptied" in cycle["last_error_message"]
