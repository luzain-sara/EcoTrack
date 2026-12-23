"""Accepting one validated reading: store it, update the bin's latest state, and raise / clear alerts.

Safety properties (each has a test):
  * a retried POST with the same device timestamp is a duplicate (database unique index): nothing is counted or alerted twice;
  * so is a retried POST with the same `reading_id` (the firmware keeps it unchanged across retries), which also covers a device whose clock was never set;
    this needs the reading-identity column and is applied only when BIN_READING_ID_STORAGE is on (see settings.py);
  * a late or out-of-order reading is stored in the history but never moves the bin's "latest" state backwards;
  * the level change is made with a conditional update, so two readings racing each other raise ONE alert;
  * if updating the state fails after the reading was stored, the stored reading is removed again so the device's retry
    is processed instead of being swallowed as a duplicate.
"""
import logging
from datetime import datetime

from postgrest.exceptions import APIError

from app.smartbins import alerts, clock, cycles
from app.smartbins.domain import fill_from_distance, next_level, weight_alarm
from app.smartbins.settings import get_bin_settings
from app.smartbins.validation import Reading

log = logging.getLogger("smartbins.ingest")
ATTEMPTS = 6      # decisions per reading when other readings of the same bin keep changing its state first (a device posts one at a time, so 1 is normal)


def _fresh(db, bin_uuid: str) -> dict:
    return db.table("smart_bins").select("*").eq("id", bin_uuid).limit(1).execute().data[0]


def accept(db, bin_row: dict, device_id: str | None, reading: Reading, received_at: datetime) -> dict:
    keyed = bool(reading.reading_id) and get_bin_settings().bin_reading_id_storage
    row = {"bin_id": bin_row["id"], "device_id": device_id, "received_at": clock.iso(received_at),
           "measured_at": clock.iso(reading.measured_at) if reading.measured_at else None,
           "fill_level_percent": reading.fill_level_percent, "weight_kg": reading.weight_kg, "distance_cm": reading.distance_cm}
    if keyed:
        row["device_reading_id"] = reading.reading_id          # unique per (bin, id): a repeat is refused by the database, whichever worker it reaches
    try:
        stored = db.table("smart_bin_readings").insert(row).execute().data[0]
    except APIError as error:
        if str(getattr(error, "code", "")) == "23505":
            return {"status": "duplicate", "bin_id": bin_row["bin_id"], "received_at": clock.iso(received_at)}
        raise
    try:
        outcome = _apply(db, bin_row, reading, received_at)
    except Exception:
        try:
            db.table("smart_bin_readings").delete().eq("id", stored["id"]).execute()
        except Exception:
            log.exception("could not remove the reading after a failed update")
        raise
    outcome["collection"] = _evaluate_collection(db, bin_row, outcome, received_at)
    answer = {"status": "accepted", "bin_id": bin_row["bin_id"], "received_at": clock.iso(received_at), **outcome}
    if reading.reading_id:
        answer["reading_id_dedupe"] = keyed        # tells a bench user whether the repeat protection is actually on
    return answer


def _evaluate_collection(db, bin_row: dict, outcome: dict, received_at: datetime) -> str | None:
    """Open, complete or re-arm the bin's collection cycle from the state the reading just produced. It touches only the database (never the
    fleet service) and can never fail the reading: the reading is already stored and its alerts are already raised."""
    if outcome.get("late") or outcome.get("contended"):
        return None
    try:
        result = cycles.on_reading(db, bin_row["id"], received_at)
        return result["action"] if result else None
    except Exception:
        log.exception("collection evaluation failed for %s; the reading was kept", bin_row["bin_id"])
        return "error"


def _apply(db, bin_row: dict, reading: Reading, received_at: datetime) -> dict:
    cfg = get_bin_settings()
    effective = reading.measured_at or received_at
    bin_state = bin_row
    for _ in range(ATTEMPTS):
        previous_level, previous_alarm = bin_state.get("level_state"), bool(bin_state.get("weight_alarm"))
        previous_stamp = bin_state.get("last_reading_at")
        last_effective = clock.parse(bin_state.get("last_reading_at"))
        latest = last_effective is None or effective >= last_effective
        previous_received = clock.parse(bin_state.get("last_received_at"))
        was_offline = (previous_received is not None
                      and (received_at - previous_received).total_seconds() > bin_state["offline_after_seconds"])

        fill = reading.fill_level_percent
        if fill is None:
            fill = fill_from_distance(reading.distance_cm, bin_state.get("empty_distance_cm"), bin_state.get("full_distance_cm"))
        level = next_level(previous_level, fill if latest else None, bin_state["warning_percent"], bin_state["critical_percent"],
                           bin_state["clear_percent"])
        gross = None if reading.weight_kg is None else reading.weight_kg + float(bin_state.get("tare_kg") or 0)   # what the load cell actually carries
        alarm = (weight_alarm(previous_alarm, gross, bin_state.get("rated_kg"), cfg.bin_weight_alarm_fraction,
                              cfg.bin_weight_clear_fraction) if latest else previous_alarm)

        changes = {"last_received_at": clock.iso(received_at)}
        if latest:
            changes["last_reading_at"] = clock.iso(effective)
            for column, value in (("last_fill_percent", fill), ("last_weight_kg", reading.weight_kg), ("last_distance_cm", reading.distance_cm)):
                if value is not None:
                    changes[column] = value
            if reading.weight_kg is not None:
                changes["last_weight_at"] = clock.iso(effective)           # per-signal freshness: collection decisions use only fresh values
            if fill is not None:
                changes["last_fill_at"] = clock.iso(effective)
            if level is not None:
                changes["level_state"] = level
            changes["weight_alarm"] = alarm
        query = db.table("smart_bins").update(changes).eq("id", bin_state["id"]).eq("weight_alarm", previous_alarm)
        query = query.is_("level_state", "null") if previous_level is None else query.eq("level_state", previous_level)
        # The state we decided from must still be the state in the database. Without this a slower, OLDER reading that raced a newer one
        # could overwrite last_reading_at (and the latest values) with its own, because level and alarm had not changed. The loser decides again.
        query = query.is_("last_reading_at", "null") if previous_stamp is None else query.eq("last_reading_at", previous_stamp)
        if query.execute().data:
            break
        bin_state = _fresh(db, bin_state["id"])                       # another reading changed the state first: decide again from it
    else:
        db.table("smart_bins").update({"last_received_at": clock.iso(received_at)}).eq("id", bin_state["id"]).execute()
        return {"level_state": bin_state.get("level_state"), "online": True, "alerts_opened": [], "alerts_resolved": 0, "contended": True}

    opened, resolved = [], 0
    merged = {**bin_state, **changes}
    if was_offline:
        resolved += len(alerts.resolve_open(db, bin_state["id"], ["OFFLINE"], note="The sensor reported again", at=received_at))
    if latest and level is not None and level != previous_level:
        created, closed = alerts.sync_fill(db, merged, level, fill, opened_at=received_at)
        opened += created
        resolved += closed
    if latest and alarm != previous_alarm:
        if alarm:
            created = alerts.open_alert(db, merged, "WEIGHT_NEAR_RATING", "WARNING",
                                        f"{bin_state['label']}: the load on the cell is {gross:g} kg, close to its {float(bin_state['rated_kg']):g} kg rating. "
                                        "Check the sensor and the bin; this is not a fill level",
                                        weight=reading.weight_kg, opened_at=received_at)
            opened += ["WEIGHT_NEAR_RATING"] if created else []
        else:
            resolved += len(alerts.resolve_open(db, bin_state["id"], ["WEIGHT_NEAR_RATING"], note="The load fell back below the limit"))
    return {"level_state": level or previous_level, "online": True, "alerts_opened": opened, "alerts_resolved": resolved,
            "late": not latest, "timestamp_ignored": reading.timestamp_ignored}
