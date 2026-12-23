"""Telemetry validation. The body is checked by hand (not by a FastAPI model) so every failure carries a machine-readable
code, the size limit is enforced before parsing, and unknown fields are named in the answer.

Contract (docs/SMART_BIN_BACKEND.md, section 3), matching what the ESP32 sketch sends:
  {"bin_id": "IND-001", "weight_kg": 12.5, "fill_level_percent": 65, "distance_cm": 14.0, "timestamp": "2026-12-20T10:15:30Z"}
"""
import json
import math
import re
from dataclasses import dataclass
from datetime import datetime

from app.smartbins import clock
from app.smartbins.domain import normalise_bin_id
from app.smartbins.errors import BinError

FIELDS = {"bin_id", "weight_kg", "fill_level_percent", "distance_cm", "timestamp", "reading_id"}   # reading_id is optional (older firmware never sends it)
READING_ID = re.compile(r"[A-Za-z0-9._-]{1,40}")       # what the firmware makes: "<8 hex>-<number>"; kept loose so another client can use its own scheme
MIN_DISTANCE_CM, MAX_DISTANCE_CM = 2.0, 400.0     # HC-SR04 range (the same limits the firmware applies)


@dataclass
class Reading:
    bin_id: str
    weight_kg: float | None
    fill_level_percent: int | None
    distance_cm: float | None
    measured_at: datetime | None          # the device time, only when it was valid and plausible
    timestamp_ignored: str | None = None  # why a supplied timestamp was not used
    reading_id: str | None = None         # the device's identity of this reading, unchanged on every retry (optional)


def _number(value, field, errors, *, low, high, integer=False):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        errors.append({"field": field, "code": "NOT_A_NUMBER", "message": f"{field} must be a number or null"})
        return None
    if not math.isfinite(value):
        errors.append({"field": field, "code": "NOT_FINITE", "message": f"{field} must be a finite number"})
        return None
    if integer and float(value) != int(value):
        errors.append({"field": field, "code": "NOT_AN_INTEGER", "message": f"{field} must be a whole number"})
        return None
    if value < low or value > high:
        errors.append({"field": field, "code": "OUT_OF_RANGE", "message": f"{field} must be between {low} and {high}"})
        return None
    return int(value) if integer else float(value)


def parse_body(raw: bytes, max_bytes: int):
    if len(raw) > max_bytes:
        raise BinError(413, "PAYLOAD_TOO_LARGE", f"The body must be at most {max_bytes} bytes")
    try:
        body = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise BinError(422, "INVALID_JSON", "The body is not valid JSON")
    if not isinstance(body, dict):
        raise BinError(422, "INVALID_JSON", "The body must be a JSON object")
    return body


def validate(body: dict, bin_row: dict, *, now: datetime, tolerance_seconds: int) -> Reading:
    """Raises BinError(422, VALIDATION_ERROR, errors=[...]) listing EVERY problem found. `bin_row` supplies the per-bin
    weight limit (the load cell rating), not a global one."""
    errors: list[dict] = []
    unknown = sorted(set(body) - FIELDS)
    if unknown:
        errors.append({"field": ",".join(unknown), "code": "UNKNOWN_FIELD", "message": "Fields not in the contract: " + ", ".join(unknown[:5])})
    bin_id = normalise_bin_id(body.get("bin_id"))
    if bin_id is None:
        errors.append({"field": "bin_id", "code": "INVALID_BIN_ID", "message": "bin_id must be 3-40 characters: letters, digits and hyphens"})

    rated = float(bin_row["rated_kg"]) if bin_row.get("rated_kg") is not None else None
    weight = _number(body.get("weight_kg"), "weight_kg", errors, low=0, high=1000)
    # weight_kg is the NET waste weight (the empty bin and platform are tared out). The load cell itself carries net + tare, and THAT is
    # what its rating limits, so a reading is a sensor fault when the gross load would exceed the rating.
    tare = float(bin_row.get("tare_kg") or 0)
    if weight is not None and rated is not None and weight + tare > rated:
        errors.append({"field": "weight_kg", "code": "WEIGHT_ABOVE_RATING",
                       "message": f"weight_kg {weight:g} plus the {tare:g} kg tare is above this bin's load cell rating of {rated:g} kg (a sensor fault, not a heavy bin)"})
    fill = _number(body.get("fill_level_percent"), "fill_level_percent", errors, low=0, high=100, integer=True)
    distance = _number(body.get("distance_cm"), "distance_cm", errors, low=MIN_DISTANCE_CM, high=MAX_DISTANCE_CM)
    reading_id = body.get("reading_id")
    if reading_id is not None and not (isinstance(reading_id, str) and READING_ID.fullmatch(reading_id)):
        errors.append({"field": "reading_id", "code": "INVALID_READING_ID",
                       "message": "reading_id must be 1-40 characters: letters, digits, dot, underscore or hyphen (or null)"})
    if all(body.get(f) is None for f in ("weight_kg", "fill_level_percent", "distance_cm")) and not errors:
        errors.append({"field": "weight_kg,fill_level_percent,distance_cm", "code": "NO_MEASUREMENT",
                       "message": "At least one of weight_kg, fill_level_percent or distance_cm is required"})
    if errors:
        raise BinError(422, "VALIDATION_ERROR", "The reading is not valid: " + errors[0]["message"], {"errors": errors})

    measured_at, ignored = None, None
    stamp = body.get("timestamp")
    if stamp is not None:
        parsed = clock.parse(stamp) if isinstance(stamp, str) and len(stamp) <= 40 else None
        if parsed is None:
            ignored = "unparseable"
        elif abs((parsed - now).total_seconds()) > tolerance_seconds:
            ignored = "too_far_from_server_time"        # an unsynchronised device clock: the receipt time is used instead
        else:
            measured_at = parsed
    return Reading(bin_id, weight, fill, distance, measured_at, ignored, reading_id)
