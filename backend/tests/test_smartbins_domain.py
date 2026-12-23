"""Pure rules of Member 1's module (no database)."""
from datetime import datetime, timedelta, timezone

import pytest

from app.smartbins import devices
from app.smartbins.domain import (display_status, fill_from_distance, is_online, next_level, normalise_bin_id, weight_alarm)

W, C, CLR = 75, 90, 70


@pytest.mark.parametrize("previous, fill, expected", [
    (None, 10, "NORMAL"), (None, 74, "NORMAL"), (None, 75, "WARNING"), (None, 89, "WARNING"), (None, 90, "CRITICAL"), (None, 100, "CRITICAL"),
    ("NORMAL", 75, "WARNING"), ("NORMAL", 95, "CRITICAL"),
    ("WARNING", 72, "WARNING"), ("WARNING", 70, "WARNING"), ("WARNING", 69, "NORMAL"), ("WARNING", 90, "CRITICAL"),   # hysteresis: only BELOW clear returns to normal
    ("CRITICAL", 95, "CRITICAL"), ("CRITICAL", 80, "CRITICAL"), ("CRITICAL", 75, "CRITICAL"), ("CRITICAL", 74, "WARNING"),
    ("CRITICAL", 70, "WARNING"), ("CRITICAL", 69, "NORMAL"), ("CRITICAL", 5, "NORMAL"),
])
def test_level_state_machine_with_hysteresis(previous, fill, expected):
    assert next_level(previous, fill, W, C, CLR) == expected


def test_a_reading_without_a_fill_level_keeps_the_state():
    assert next_level("CRITICAL", None, W, C, CLR) == "CRITICAL" and next_level(None, None, W, C, CLR) is None


def test_a_bin_hovering_around_a_threshold_does_not_flap():
    state, changes = "WARNING", 0
    for fill in [74, 76, 73, 77, 71, 72, 76]:           # jitter around 75, always at or above 70
        new = next_level(state, fill, W, C, CLR)
        changes += new != state
        state = new
    assert state == "WARNING" and changes == 0


@pytest.mark.parametrize("distance, expected", [(60, 0), (8, 100), (34, 50), (70, 0), (3, 100), (21, 75)])
def test_fill_from_distance(distance, expected):
    assert fill_from_distance(distance, 60, 8) == expected


@pytest.mark.parametrize("args", [(None, 60, 8), (30, None, 8), (30, 60, None), (30, 8, 60), (30, 10, 10)])
def test_fill_from_distance_refuses_to_guess(args):
    assert fill_from_distance(*args) is None


def test_weight_alarm_is_a_fault_with_hysteresis_and_needs_a_rating():
    assert weight_alarm(False, 4.5, 5, 0.9, 0.8) is True and weight_alarm(False, 4.49, 5, 0.9, 0.8) is False
    assert weight_alarm(True, 4.2, 5, 0.9, 0.8) is True and weight_alarm(True, 3.9, 5, 0.9, 0.8) is False
    assert weight_alarm(False, 9, None, 0.9, 0.8) is False and weight_alarm(True, None, 5, 0.9, 0.8) is True


def test_online_and_status_words():
    now = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
    assert is_online(None, now, 90) is None
    assert is_online(now - timedelta(seconds=90), now, 90) is True and is_online(now - timedelta(seconds=91), now, 90) is False
    assert display_status("CRITICAL", None) == "NO_DATA" and display_status("CRITICAL", False) == "OFFLINE"
    assert display_status("WARNING", True) == "WARNING" and display_status(None, True) == "NORMAL"


@pytest.mark.parametrize("value, expected", [("ind-001", "IND-001"), (" IND-001 ", "IND-001"), ("A1B", "A1B"), ("A" * 40, "A" * 40)])
def test_valid_bin_ids(value, expected):
    assert normalise_bin_id(value) == expected


@pytest.mark.parametrize("value", [None, 5, "", "AB", "A" * 41, "-IND-001", "IND-001-", "IND 001", "IND_001", "IND/001", "É-001"])
def test_invalid_bin_ids(value):
    assert normalise_bin_id(value) is None


def test_device_keys_are_random_hashed_and_never_look_like_a_jwt():
    first, second = devices.new_key(), devices.new_key()
    assert first[0] != second[0] and first[0].startswith("bdk_") and not first[0].startswith("eyJ")
    assert first[2] == devices.hash_key(first[0]) and len(first[2]) == 64 and first[0] not in first[2]
    assert first[1] == first[0][:8] and len(first[0]) >= 40


def test_rate_limiter_is_a_sliding_window_per_device():
    limiter = devices.RateLimiter()
    assert all(limiter.allow("a", 3, now=t) is None for t in (0, 1, 2))
    assert limiter.allow("a", 3, now=3) > 0 and limiter.allow("b", 3, now=3) is None
    assert limiter.allow("a", 3, now=61) is None
