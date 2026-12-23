"""Reading the registry: the bin view the dashboard and Member 3's lookup return, offline detection, history and analytics."""
from collections import defaultdict
from datetime import datetime, timedelta

from app.smartbins import alerts, clock
from app.smartbins import collection as rules
from app.smartbins.domain import display_status, is_online
from app.smartbins.errors import BinError
from app.smartbins.domain import normalise_bin_id
from app.smartbins.settings import get_bin_settings

PAGE = 1000                    # PostgREST returns at most this many rows per request


def find_bin(db, bin_id: str) -> dict:
    """The registry row for a bin id (case-insensitive), or 404."""
    wanted = normalise_bin_id(bin_id)
    rows = db.table("smart_bins").select("*").eq("bin_id", wanted).limit(1).execute().data if wanted else []
    if not rows:
        raise BinError(404, "BIN_NOT_FOUND", "Bin not found")
    return rows[0]


def all_bins(db) -> list[dict]:
    rows, start = [], 0
    while True:
        page = db.table("smart_bins").select("*").order("bin_id").range(start, start + PAGE - 1).execute().data or []
        rows += page
        if len(page) < PAGE:
            return rows
        start += PAGE


def view(bin_row: dict, now: datetime, open_alerts: int | None = None) -> dict:
    received = clock.parse(bin_row.get("last_received_at"))
    online = is_online(received, now, bin_row["offline_after_seconds"])
    effective = bin_row.get("last_reading_at") or bin_row.get("last_received_at")
    out = {
        "bin_id": bin_row["bin_id"], "label": bin_row["label"], "area": bin_row.get("area"), "address": bin_row.get("address"),
        "latitude": bin_row["latitude"], "longitude": bin_row["longitude"],
        "capacity_kg": _num(bin_row.get("capacity_kg")), "rated_kg": _num(bin_row.get("rated_kg")), "tare_kg": _num(bin_row.get("tare_kg")),
        # the newest values the sensor sent. `stale` says they are NOT current (offline or never reported).
        "fill_level_percent": bin_row.get("last_fill_percent"), "weight_kg": _num(bin_row.get("last_weight_kg")),
        "distance_cm": _num(bin_row.get("last_distance_cm")), "last_updated": effective,
        "last_received_at": bin_row.get("last_received_at"),
        "seconds_since_last_reading": int((now - received).total_seconds()) if received else None,
        "level_state": bin_row.get("level_state"), "online": online, "stale": online is not True,
        "status": display_status(bin_row.get("level_state"), online),
        "weight_alarm": bool(bin_row.get("weight_alarm")),
        "thresholds": {"warning_percent": bin_row["warning_percent"], "critical_percent": bin_row["critical_percent"],
                       "clear_percent": bin_row["clear_percent"]},
        "report_interval_seconds": bin_row["report_interval_seconds"], "offline_after_seconds": bin_row["offline_after_seconds"],
        "is_active": bin_row["is_active"], "has_data": received is not None,
        # collection (dispatch) configuration and the two signals as percentages, each usable only while fresh
        "collection_thresholds": {"collect_fill_percent": bin_row.get("collect_fill_percent", 90), "collect_weight_percent": bin_row.get("collect_weight_percent", 90),
                                  "rearm_fill_percent": bin_row.get("rearm_fill_percent", 70), "rearm_weight_percent": bin_row.get("rearm_weight_percent", 70)},
        "warnings": rules.config_warnings(bin_row),
        "utilization": rules.utilisation(bin_row, now) | {"signals_disagree": rules.disagreement(bin_row, now, get_bin_settings().bin_signal_disagree_points)},
    }
    if open_alerts is not None:
        out["open_alerts"] = open_alerts
    return out


def _num(value):
    return None if value is None else float(value)


def open_alert_counts(db) -> dict[str, int]:
    counts: dict[str, int] = defaultdict(int)
    for alert in db.table("smart_bin_alerts").select("bin_id").eq("status", "OPEN").execute().data or []:
        counts[alert["bin_id"]] += 1
    return counts


# ---------------------------------------------------------------- offline detection
def sweep_offline(db, now: datetime | None = None, bins: list[dict] | None = None) -> list[str]:
    """Open an OFFLINE alert for every active bin whose sensor has been silent longer than its offline window, and
    return the bin ids that got one. The alert is stamped with the moment the bin BECAME overdue (last reading + window),
    not with when someone looked. Ingestion resolves it when the sensor reports again. Bins that never reported are 'no data',
    not offline (a newly registered bin has no device yet). Safe to run any number of times, from any number of callers."""
    now = now or clock.now()
    newly = []
    for row in bins if bins is not None else all_bins(db):
        received = clock.parse(row.get("last_received_at"))
        if not row["is_active"] or received is None:
            continue
        window = row["offline_after_seconds"]
        if (now - received).total_seconds() <= window:
            continue
        opened = alerts.open_alert(
            db, row, "OFFLINE", "WARNING",
            f"{row['label']} has not reported since {clock.iso(received)} (expected every {row['report_interval_seconds']} s)",
            fill=row.get("last_fill_percent"), opened_at=received + timedelta(seconds=window))
        if opened:
            newly.append(row["bin_id"])
    return newly


# ---------------------------------------------------------------- history
def fetch_readings(db, bin_uuid: str, since: datetime, *, max_rows: int = 20000) -> tuple[list[dict], bool]:
    """Readings from `since`, oldest first, paged. Returns (rows, truncated)."""
    rows, start = [], 0
    while len(rows) < max_rows:
        page = (db.table("smart_bin_readings").select("*").eq("bin_id", bin_uuid).gte("received_at", clock.iso(since))
                .order("received_at").range(start, start + PAGE - 1).execute().data or [])
        rows += page
        if len(page) < PAGE:
            return rows, False
        start += PAGE
    return rows[:max_rows], True


def history(db, bin_row: dict, *, hours: int, limit: int, bucket_minutes: int, now: datetime | None = None) -> dict:
    now = now or clock.now()
    rows, truncated = fetch_readings(db, bin_row["id"], now - timedelta(hours=hours))
    if bucket_minutes:
        grouped: dict[str, list[dict]] = defaultdict(list)
        step = bucket_minutes * 60
        for r in rows:
            moment = clock.parse(r["received_at"])
            grouped[clock.iso(datetime.fromtimestamp((moment.timestamp() // step) * step, tz=moment.tzinfo))].append(r)
        points = [{"at": key, "readings": len(items), "fill_level_percent": _avg([i["fill_level_percent"] for i in items]),
                   "weight_kg": _avg([i["weight_kg"] for i in items], 3), "distance_cm": _avg([i["distance_cm"] for i in items], 1)}
                  for key, items in sorted(grouped.items())]
    else:
        points = [{"at": r["received_at"], "measured_at": r.get("measured_at"), "fill_level_percent": r["fill_level_percent"],
                   "weight_kg": _num(r["weight_kg"]), "distance_cm": _num(r["distance_cm"])} for r in rows]
    points = points[-limit:]
    return {"bin_id": bin_row["bin_id"], "hours": hours, "bucket_minutes": bucket_minutes or None, "count": len(points),
            "truncated": truncated, "readings": points}


def _avg(values, digits=1):
    values = [float(v) for v in values if v is not None]
    return round(sum(values) / len(values), digits) if values else None


# ---------------------------------------------------------------- analytics
def analytics(db, *, days: int, now: datetime | None = None) -> dict:
    now = now or clock.now()
    since = now - timedelta(days=days)
    drop = get_bin_settings().bin_collection_drop_points
    bins = all_bins(db)
    counts = open_alert_counts(db)
    per_bin, daily = [], defaultdict(lambda: {"fill": [], "max": 0, "readings": 0})
    sampled = False
    for row in bins:
        readings, truncated = fetch_readings(db, row["id"], since)
        sampled = sampled or truncated
        fills = [r["fill_level_percent"] for r in readings if r["fill_level_percent"] is not None]
        weights = [float(r["weight_kg"]) for r in readings if r["weight_kg"] is not None]
        collections, previous = 0, None
        for value in fills:
            if previous is not None and previous - value >= drop:
                collections += 1
            previous = value
        for r in readings:
            if r["fill_level_percent"] is None:
                continue
            day = clock.parse(r["received_at"]).date().isoformat()
            entry = daily[day]
            entry["fill"].append(r["fill_level_percent"])
            entry["max"] = max(entry["max"], r["fill_level_percent"])
        for r in readings:
            daily[clock.parse(r["received_at"]).date().isoformat()]["readings"] += 1
        start = max(since, clock.parse(row["created_at"]) or since)
        expected = max(1.0, (now - start).total_seconds() / row["report_interval_seconds"])
        opened = db.table("smart_bin_alerts").select("id").eq("bin_id", row["id"]).gte("opened_at", clock.iso(since)).execute().data or []
        per_bin.append({
            "bin_id": row["bin_id"], "label": row["label"], "area": row.get("area"), "readings": len(readings),
            "average_fill_percent": _avg(fills), "max_fill_percent": max(fills) if fills else None,
            "average_weight_kg": _avg(weights, 3), "max_weight_kg": round(max(weights), 3) if weights else None,
            "availability_percent": min(100.0, round(100 * len(readings) / expected, 1)) if readings else 0.0,
            "collections_detected": collections, "alerts_opened": len(opened)})
    views = [view(b, now, counts.get(b["id"], 0)) for b in bins if b["is_active"]]
    levels = [v["fill_level_percent"] for v in views if v["online"] and v["fill_level_percent"] is not None]
    return {
        "window_days": days, "generated_at": clock.iso(now), "sampled": sampled,
        "summary": {
            "bins_total": len(views), "bins_online": sum(1 for v in views if v["online"] is True),
            "bins_offline": sum(1 for v in views if v["online"] is False), "bins_no_data": sum(1 for v in views if v["online"] is None),
            "critical": sum(1 for v in views if v["status"] == "CRITICAL"), "warning": sum(1 for v in views if v["status"] == "WARNING"),
            "normal": sum(1 for v in views if v["status"] == "NORMAL"),
            "open_alerts": sum(counts.values()), "average_fill_percent": _avg(levels),
            "collections_detected": sum(b["collections_detected"] for b in per_bin)},
        "bins": per_bin,
        "daily": [{"date": day, "readings": d["readings"], "average_fill_percent": _avg(d["fill"]), "max_fill_percent": d["max"] if d["fill"] else None}
                  for day, d in sorted(daily.items())],
    }
