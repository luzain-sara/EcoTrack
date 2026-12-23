"""Persistent collection alerts.

Rules (all enforced by the database too: one OPEN alert per bin and type, a partial unique index):
  * an alert opens on a TRANSITION (the bin entering WARNING / CRITICAL, going offline, weight near the rating), never
    because a reading "still looks bad". So an alert an official resolved by hand is NOT raised again for the same episode:
    the bin has to fall below its clear level (or come back online) first. This is also the re-arm rule a dispatch trigger needs.
  * it resolves AUTOMATICALLY when the condition clears (resolution AUTO), or MANUALLY by an official (resolution MANUAL,
    with their id and an optional note). Resolving is idempotent and conditional: it only touches an alert that is still OPEN.
"""
import logging

from postgrest.exceptions import APIError

from app.smartbins import clock
from app.smartbins.errors import BinError

log = logging.getLogger("smartbins.alerts")

FILL_TYPES = ("FILL_WARNING", "FILL_CRITICAL")


def _is_duplicate(error: APIError) -> bool:
    return str(getattr(error, "code", "")) == "23505"


def open_alert(db, bin_row: dict, alert_type: str, severity: str, message: str, *, fill=None, weight=None, opened_at=None) -> dict | None:
    """Open an alert unless one of this type is already open for the bin (returns None then)."""
    row = {"bin_id": bin_row["id"], "alert_type": alert_type, "severity": severity, "status": "OPEN", "message": message[:300],
           "fill_level_percent": fill, "weight_kg": weight, "opened_at": clock.iso(opened_at or clock.now()),
           "resolved_at": None, "resolved_by": None, "resolution": None, "resolution_note": None}
    try:
        return db.table("smart_bin_alerts").insert(row).execute().data[0]
    except APIError as error:
        if _is_duplicate(error):
            return None
        raise


def open_alerts_for(db, bin_uuid: str, types=None) -> list[dict]:
    query = db.table("smart_bin_alerts").select("*").eq("bin_id", bin_uuid).eq("status", "OPEN")
    if types:
        query = query.in_("alert_type", list(types))
    return query.execute().data or []


def resolve_open(db, bin_uuid: str, types, *, note: str, resolved_by: str | None = None, resolution: str = "AUTO", at=None) -> list[dict]:
    """Resolve the bin's OPEN alerts of the given types. Returns the alerts this call actually resolved."""
    resolved = []
    for alert in open_alerts_for(db, bin_uuid, types):
        done = db.table("smart_bin_alerts").update({
            "status": "RESOLVED", "resolved_at": clock.iso(at or clock.now()), "resolved_by": resolved_by,
            "resolution": resolution, "resolution_note": note[:500] if note else None,
        }).eq("id", alert["id"]).eq("status", "OPEN").execute().data
        resolved.extend(done)
    return resolved


def sync_fill(db, bin_row: dict, level: str, fill: int | None, *, opened_at=None) -> tuple[list[str], int]:
    """After the level changed to `level`: close the fill alert of the other severity, open the one that matches.
    Returns (alert types opened, number of alerts resolved)."""
    if level == "NORMAL":
        return [], len(resolve_open(db, bin_row["id"], FILL_TYPES, note="The fill level fell below the clear level"))
    keep, other = ("FILL_CRITICAL", "FILL_WARNING") if level == "CRITICAL" else ("FILL_WARNING", "FILL_CRITICAL")
    closed = len(resolve_open(db, bin_row["id"], [other], note=f"The level changed to {level}"))
    threshold = bin_row["critical_percent"] if level == "CRITICAL" else bin_row["warning_percent"]
    label = "critical" if level == "CRITICAL" else "warning"
    opened = open_alert(db, bin_row, keep, "CRITICAL" if level == "CRITICAL" else "WARNING",
                        f"{bin_row['label']} is {fill if fill is not None else '?'} % full (the {label} level is {threshold} %): collection needed",
                        fill=fill, opened_at=opened_at)
    return ([keep] if opened else []), closed


def resolve_by_official(db, alert_id: str, admin_id: str, note: str | None) -> dict:
    rows = db.table("smart_bin_alerts").select("*").eq("id", alert_id).limit(1).execute().data
    if not rows:
        raise BinError(404, "ALERT_NOT_FOUND", "Alert not found")
    alert = rows[0]
    if alert["status"] == "RESOLVED":
        return {**alert, "already_resolved": True}                     # idempotent: a second click changes nothing
    done = db.table("smart_bin_alerts").update({
        "status": "RESOLVED", "resolved_at": clock.iso(clock.now()), "resolved_by": admin_id,
        "resolution": "MANUAL", "resolution_note": (note or None) and note[:500],
    }).eq("id", alert_id).eq("status", "OPEN").execute().data
    if not done:                                                       # resolved by someone else a moment ago
        return {**db.table("smart_bin_alerts").select("*").eq("id", alert_id).limit(1).execute().data[0], "already_resolved": True}
    return {**done[0], "already_resolved": False}
