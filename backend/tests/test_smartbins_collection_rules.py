"""Pure rules of the SMART_BIN collection cycle (app/smartbins/collection.py): thresholds, freshness, the quantity, re-arm, backoff and the
words officials read. No database, no HTTP."""
from datetime import datetime, timedelta, timezone

import pytest

from app.smartbins import clock
from app.smartbins import collection as rules

NOW = datetime(2026, 12, 20, 10, 0, 0, tzinfo=timezone.utc)


def bin_row(**overrides):
    row = {"bin_id": "IND-001", "label": "Bin", "area": "Indiranagar", "address": None, "latitude": 12.97, "longitude": 77.64,
           "capacity_kg": 10, "rated_kg": 20, "tare_kg": 0, "offline_after_seconds": 90,
           "collect_fill_percent": 90, "collect_weight_percent": 90, "rearm_fill_percent": 70, "rearm_weight_percent": 70,
           "last_weight_kg": None, "last_weight_at": None, "last_fill_percent": None, "last_fill_at": None}
    return {**row, **overrides}


def fresh(weight=None, fill=None, age=5, **overrides):
    stamp = clock.iso(NOW - timedelta(seconds=age))
    values = {}
    if weight is not None:
        values |= {"last_weight_kg": weight, "last_weight_at": stamp}
    if fill is not None:
        values |= {"last_fill_percent": fill, "last_fill_at": stamp}
    return bin_row(**values, **overrides)


# ---------------------------------------------------------------- the three kinds of telemetry
def test_weight_only_telemetry_triggers_at_90_percent_of_the_operational_capacity():
    hit = rules.crossing(fresh(weight=9.0), NOW)
    assert hit.source == "WEIGHT" and hit.weight_percent == 90.0 and hit.fill_percent is None
    assert rules.crossing(fresh(weight=8.99), NOW) is None


def test_fill_only_telemetry_triggers_at_90_percent_with_no_weight_at_all():
    hit = rules.crossing(fresh(fill=90), NOW)
    assert hit.source == "FILL" and hit.weight_kg is None and hit.fill_percent == 90
    assert rules.crossing(fresh(fill=89), NOW) is None


def test_combined_telemetry_reports_both_signals():
    assert rules.crossing(fresh(weight=9.5, fill=95), NOW).source == "WEIGHT_AND_FILL"
    assert rules.crossing(fresh(weight=9.5, fill=20), NOW).source == "WEIGHT"       # the signals may disagree: either one is enough
    assert rules.crossing(fresh(weight=1.0, fill=95), NOW).source == "FILL"


def test_the_weight_denominator_is_the_waste_capacity_never_the_load_cell_rating():
    row = fresh(weight=9.0, rated_kg=500)                       # a huge load cell does not change the percentage
    assert rules.signals(row, NOW).weight_percent == 90.0
    assert rules.crossing(fresh(weight=9.0, rated_kg=9.5, capacity_kg=20), NOW) is None   # 45 % of a 20 kg capacity, however close to the rating


def test_without_a_capacity_the_weight_cannot_trigger_and_nothing_is_guessed():
    row = fresh(weight=19.0, capacity_kg=None)
    assert rules.signals(row, NOW).weight_percent is None
    assert rules.crossing(row, NOW) is None
    assert rules.crossing(fresh(weight=19.0, fill=95, capacity_kg=None), NOW).source == "FILL"
    assert any("capacity" in w for w in rules.config_warnings(row))


def test_thresholds_are_configurable_per_bin():
    row = fresh(weight=8.0, collect_weight_percent=80)
    assert rules.crossing(row, NOW).source == "WEIGHT"
    assert rules.crossing(fresh(weight=8.0, collect_weight_percent=85), NOW) is None
    assert rules.crossing(fresh(fill=60, collect_fill_percent=60), NOW).source == "FILL"
    assert rules.crossing(fresh(weight=9.5, fill=10, collect_weight_percent=100), NOW) is None


# ---------------------------------------------------------------- freshness: only current values may trigger anything
def test_a_stale_signal_is_never_used():
    old = fresh(weight=9.5, fill=95, age=91)
    assert rules.crossing(old, NOW) is None
    assert rules.signals(old, NOW).weight_kg is None
    assert rules.crossing(fresh(weight=9.5, age=90), NOW) is not None           # exactly at the window is still current


def test_freshness_is_judged_per_signal():
    row = bin_row(last_weight_kg=9.5, last_weight_at=clock.iso(NOW - timedelta(seconds=600)), last_fill_percent=95, last_fill_at=clock.iso(NOW - timedelta(seconds=5)))
    hit = rules.crossing(row, NOW)
    assert hit.source == "FILL" and hit.weight_kg is None                        # the old weight does not become the estimate


def test_a_signal_without_a_timestamp_is_not_current():
    assert rules.crossing(bin_row(last_weight_kg=9.5, last_fill_percent=95), NOW) is None


# ---------------------------------------------------------------- the quantity
@pytest.mark.parametrize("weight, expected", [(12.5, 12.5), (7.256, 7.26), (0.01, 0.01), (0.014, 0.01), (2000, 2000.0)])
def test_the_estimate_is_the_net_weight_rounded_to_two_decimals(weight, expected):
    assert rules.estimate_kg(weight) == expected


@pytest.mark.parametrize("weight", [None, 0, 0.004, 0.0049, 2000.01, 5000])
def test_no_estimate_when_the_fleet_would_refuse_it(weight):
    assert rules.estimate_kg(weight) is None


def test_the_estimate_is_never_the_capacity_or_a_default():
    hit = rules.crossing(fresh(fill=99, capacity_kg=50), NOW)
    assert rules.estimate_kg(hit.weight_kg) is None                              # fill-only: no number, not 50, not 120
    for text in (rules.estimate_problem(None), rules.estimate_problem(0.0), rules.estimate_problem(3000)):
        assert "120" not in text


def test_the_problem_text_tells_an_official_what_to_check():
    assert "fill-level" in rules.estimate_problem(None)
    assert "load cell" in rules.estimate_problem(0.0)


def test_payload_is_built_from_the_bin_and_carries_the_bin_and_cycle_identity():
    row = fresh(weight=9.0, address="100 Feet Road")
    payload = rules.build_payload(row, "IND-001-C3", 9.0, "MEDIUM")
    assert payload == {"source": "SMART_BIN", "source_id": "IND-001", "reference": "IND-001-C3", "latitude": 12.97, "longitude": 77.64,
                       "category": "OVERFLOWING_BIN", "priority": "MEDIUM", "estimated_quantity_kg": 9.0, "area": "Indiranagar", "address": "100 Feet Road"}
    assert "address" not in rules.build_payload(bin_row(address=None), "X-C1", 1.0, "MEDIUM")


def test_priority_is_high_at_the_collection_threshold_and_above_it():
    """D11, approved by Luzain: a request exists only because the bin reached its threshold, so it is always HIGH (never MEDIUM below 100 %)."""
    for kwargs in ({"weight": 9.0}, {"weight": 9.9}, {"weight": 10.0}, {"fill": 90}, {"fill": 99}, {"fill": 100}, {"weight": 9.0, "fill": 90}):
        assert rules.priority_for(rules.crossing(fresh(**kwargs), NOW)) == "HIGH", kwargs
    assert rules.priority_for() == "HIGH"


# ---------------------------------------------------------------- re-arm
def test_a_bin_is_rearmed_only_by_fresh_valid_readings_below_every_judgeable_threshold():
    assert rules.rearmed(fresh(weight=6.9, fill=69), NOW)
    assert not rules.rearmed(fresh(weight=7.0, fill=10), NOW)                    # 70 % is not below 70 %
    assert not rules.rearmed(fresh(weight=1.0, fill=70), NOW)                    # one signal still high: not re-armed
    assert rules.rearmed(fresh(weight=1.0), NOW) and rules.rearmed(fresh(fill=10), NOW)


def test_silence_or_staleness_never_rearms():
    assert not rules.rearmed(bin_row(), NOW)
    assert not rules.rearmed(fresh(weight=0.5, fill=5, age=300), NOW)
    assert not rules.rearmed(fresh(weight=0.5, capacity_kg=None), NOW)           # a weight that cannot be judged is not evidence


def test_rearm_thresholds_are_configurable():
    assert rules.rearmed(fresh(weight=5.9, rearm_weight_percent=60), NOW)
    assert not rules.rearmed(fresh(weight=6.0, rearm_weight_percent=60), NOW)


def test_still_full_needs_a_fresh_full_reading_taken_after_the_grace_period():
    collected = NOW - timedelta(seconds=700)
    assert rules.still_full(fresh(weight=9.5, age=0), NOW, collected, 600)
    assert not rules.still_full(fresh(weight=9.5, age=0), NOW, NOW - timedelta(seconds=100), 600)      # too soon: the truck may still be emptying it
    assert not rules.still_full(fresh(weight=2.0, age=0), NOW, collected, 600)
    assert not rules.still_full(fresh(weight=9.5, age=95), NOW, collected, 600)                         # stale


def test_signals_that_disagree_are_flagged_but_never_block():
    row = fresh(weight=9.5, fill=20)
    assert rules.disagreement(row, NOW, 40)
    assert not rules.disagreement(fresh(weight=9.5, fill=60), NOW, 40)
    assert rules.crossing(row, NOW) is not None


# ---------------------------------------------------------------- retry timing
def test_backoff_doubles_and_is_capped():
    assert [rules.backoff_seconds(n, 30, 900) for n in (1, 2, 3, 4, 5, 6, 7, 8)] == [30, 60, 120, 240, 480, 900, 900, 900]
    assert rules.poll_backoff_seconds(0, 60, 900) == 60 and rules.poll_backoff_seconds(10, 60, 900) == 900


# ---------------------------------------------------------------- configuration warnings and words
def test_a_capacity_that_overloads_the_cell_is_warned_about_not_rejected():
    warnings = rules.config_warnings(bin_row(capacity_kg=4, rated_kg=5, tare_kg=1.5))
    assert warnings and "can never fire" in warnings[0]
    assert rules.config_warnings(bin_row(capacity_kg=3, rated_kg=5, tare_kg=1.5)) == []


@pytest.mark.parametrize("cycle, enabled, expected", [
    ({"state": "AWAITING_WEIGHT"}, True, "AWAITING_WEIGHT"),
    ({"state": "PENDING_SEND", "attempts": 0}, True, "WAITING_TO_SEND"),
    ({"state": "PENDING_SEND", "attempts": 2}, True, "RETRYING"),
    ({"state": "PENDING_SEND", "attempts": 0}, False, "INTEGRATION_OFF"),
    ({"state": "FAILED"}, True, "SEND_FAILED"),
    ({"state": "ACTIVE", "fleet_status": "OPEN"}, True, "RECOMMENDING"),
    ({"state": "ACTIVE", "fleet_status": "NO_TRUCK_AVAILABLE"}, True, "NO_TRUCK"),
    ({"state": "ACTIVE", "fleet_status": "PENDING_APPROVAL"}, True, "PENDING_APPROVAL"),
    ({"state": "ACTIVE", "fleet_status": "ASSIGNED", "fleet_assignment_status": "ASSIGNED"}, True, "ASSIGNED"),
    ({"state": "ACTIVE", "fleet_status": "IN_PROGRESS", "fleet_assignment_status": "EN_ROUTE"}, True, "EN_ROUTE"),
    ({"state": "ACTIVE", "fleet_status": "ASSIGNED", "fleet_assignment_status": "ARRIVED"}, True, "EN_ROUTE"),
    ({"state": "COLLECTED"}, True, "COLLECTED"), ({"state": "CANCELLED"}, True, "CANCELLED"),
])
def test_the_stage_an_official_sees(cycle, enabled, expected):
    assert rules.stage(cycle, enabled) == expected
    assert rules.STAGE_LABELS[expected]
    assert rules.message({"truck_changes": 0, **cycle}, expected)


def test_a_collected_bin_that_still_reads_full_says_so_and_says_what_happens_next():
    text = rules.message({"state": "COLLECTED", "still_full_at": "x"}, "COLLECTED")
    assert "still reports full" in text and "no new request is created automatically" in text
