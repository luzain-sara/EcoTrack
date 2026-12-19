"""Pure domain helpers (no I/O). Capacity rule BR-01; GPS rules BR-04 / BR-18."""
from datetime import datetime, timedelta, timezone

from app.fleet.constants import CATEGORY_DEFAULT_KG, Freshness
from app.fleet.errors import FleetError

EPSILON = 1e-6  # float tolerance for kg comparisons (database uses numeric(9,2))


def available_capacity_kg(max_capacity_kg: float, current_load_kg: float, reserved_kg: float) -> float:
    """BR-01: available = max - load - reserved."""
    return round(max_capacity_kg - current_load_kg - reserved_kg, 2)


def capacity_violations(max_capacity_kg: float, current_load_kg: float, reserved_kg: float) -> list[str]:
    """Reasons the numbers break the capacity invariant (empty list = valid). Mirrors the DB CHECKs."""
    problems = []
    if max_capacity_kg <= 0:
        problems.append("max_capacity_kg must be positive")
    if current_load_kg < 0:
        problems.append("current_load_kg must not be negative")
    if reserved_kg < 0:
        problems.append("reserved_kg must not be negative")
    if current_load_kg + reserved_kg > max_capacity_kg + EPSILON:
        problems.append("current_load_kg + reserved_kg must not exceed max_capacity_kg")
    return problems


def default_estimate_kg(category: str) -> float:
    return CATEGORY_DEFAULT_KG[category]


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def to_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise ValueError("timestamp must include a timezone (use UTC, e.g. 2026-12-19T09:30:00Z)")
    return value.astimezone(timezone.utc)


def validate_gps_timestamp(recorded_at: datetime, now: datetime, tolerance_seconds: int = 60) -> datetime:
    """Reject timestamps from the future (BR-04). Returns the timestamp in UTC.

    `now` is injected so tests never depend on the wall clock."""
    recorded = to_utc(recorded_at)
    if recorded > to_utc(now) + timedelta(seconds=tolerance_seconds):
        raise FleetError(422, "TIMESTAMP_IN_FUTURE", "GPS timestamp is in the future")
    return recorded


def gps_freshness(recorded_at: datetime | None, received_at: datetime | None, now: datetime,
                  stale_after_seconds: int = 120) -> Freshness:
    """BR-04 / BR-18: age is measured from least(recorded_at, received_at); exactly at the threshold is fresh."""
    if recorded_at is None:
        return "NO_FIX"
    base = to_utc(recorded_at)
    if received_at is not None:
        base = min(base, to_utc(received_at))
    age = (to_utc(now) - base).total_seconds()
    return "FRESH" if age <= stale_after_seconds else "STALE"
