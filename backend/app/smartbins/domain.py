"""Pure rules of the smart bin module: no database, no clock. Everything here is unit-tested directly."""
import re

BIN_ID_PATTERN = re.compile(r"^[A-Z0-9][A-Z0-9-]{1,38}[A-Z0-9]$")      # same rule as the database check; 3-40 characters

LEVELS = ("NORMAL", "WARNING", "CRITICAL")
FILL_ALERT_TYPES = {"WARNING": "FILL_WARNING", "CRITICAL": "FILL_CRITICAL"}


def normalise_bin_id(value) -> str | None:
    """Upper-cased, stripped id when it is valid, else None."""
    if not isinstance(value, str):
        return None
    candidate = value.strip().upper()
    return candidate if BIN_ID_PATTERN.match(candidate) else None


def next_level(previous: str | None, fill: float | None, warning: int, critical: int, clear: int) -> str | None:
    """Level state machine with hysteresis (documented in docs/SMART_BIN_BACKEND.md).

      NORMAL/none   -> WARNING at >= warning, CRITICAL at >= critical
      WARNING       -> CRITICAL at >= critical, NORMAL only BELOW clear
      CRITICAL      -> stays until the fill falls BELOW warning (then WARNING), or below clear (NORMAL)
    A reading with no fill level leaves the state as it was.
    """
    if fill is None:
        return previous
    if previous == "CRITICAL":
        if fill < clear:
            return "NORMAL"
        return "WARNING" if fill < warning else "CRITICAL"
    if fill >= critical:
        return "CRITICAL"
    if previous == "WARNING":
        return "NORMAL" if fill < clear else "WARNING"
    return "WARNING" if fill >= warning else "NORMAL"


def fill_from_distance(distance_cm, empty_cm, full_cm) -> int | None:
    """Fill percentage from an ultrasonic distance and the bin's calibration (nearer = fuller). None when it cannot be told."""
    if distance_cm is None or empty_cm is None or full_cm is None:
        return None
    empty_cm, full_cm = float(empty_cm), float(full_cm)
    if empty_cm <= full_cm:
        return None
    share = (empty_cm - float(distance_cm)) / (empty_cm - full_cm)
    return max(0, min(100, int(round(share * 100))))


def weight_alarm(previous: bool, weight, rated, alarm_fraction: float, clear_fraction: float) -> bool:
    """Weight at/above `alarm_fraction` of the load cell rating is a sensor FAULT, never 'nearly full' (hysteresis on the way down)."""
    if weight is None or not rated:
        return previous
    share = float(weight) / float(rated)
    if share >= alarm_fraction:
        return True
    if share < clear_fraction:
        return False
    return previous


def is_online(last_received, now, offline_after_seconds) -> bool | None:
    """True/False once the bin has reported; None while it never has."""
    if last_received is None:
        return None
    return (now - last_received).total_seconds() <= offline_after_seconds


def display_status(level_state, online) -> str:
    """The one word the dashboard shows: NO_DATA, OFFLINE, or the fill level."""
    if online is None:
        return "NO_DATA"
    if online is False:
        return "OFFLINE"
    return level_state or "NORMAL"
