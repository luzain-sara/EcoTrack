"""Member 1 routes.

  device    POST /api/telemetry/readings              X-Device-Key (per-device)            the ESP32
  admin     /api/smart-bins/...                       admin JWT (Member 3's require_admin)  the municipal dashboard
  lookup    GET  /api/bins/{bin_id}                   X-Integration-Key (BIN_API_KEY)       Member 3's complaint page, via BIN_API_URL

The lookup router is mounted ONLY by the separate bin service (service_app.py). Member 3's main app already has an admin
route with the same path (GET /api/bins/{bin_id}); the two must never share a process, or the complaint adapter would call itself.
"""
import hmac

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import JSONResponse

from app.auth import CurrentUser, require_admin
from app.config import get_settings
from app.db import get_db
from app.services import events
from app.smartbins import alerts, clock, devices, ingest, monitor, validation
from app.smartbins.errors import BinError
from app.smartbins.schemas import AlertResolve, BinCreate, BinUpdate, DeviceCreate, check_consistent
from app.smartbins.settings import get_bin_settings

device_router = APIRouter(tags=["smart-bin telemetry"])
admin_router = APIRouter(prefix="/smart-bins", tags=["smart bins"])
lookup_router = APIRouter(tags=["bin lookup"])


# ================================================================ device: telemetry ingestion
async def _body(request: Request) -> bytes:
    limit = get_bin_settings().bin_max_body_bytes
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limit:
        raise BinError(413, "PAYLOAD_TOO_LARGE", f"The body must be at most {limit} bytes")
    return await request.body()


@device_router.post("/telemetry/readings", status_code=201)
def post_reading(raw: bytes = Depends(_body), context: devices.DeviceContext = Depends(devices.require_device), db=Depends(get_db)):
    """One reading from a bin's sensor. 201 accepted, 200 duplicate (a retry of a reading we already have)."""
    cfg = get_bin_settings()
    now = clock.now()
    body = validation.parse_body(raw, cfg.bin_max_body_bytes)
    reading = validation.validate(body, context.bin, now=now, tolerance_seconds=cfg.bin_timestamp_tolerance_seconds)
    if reading.bin_id != context.bin["bin_id"]:                        # a device may only write its own bin
        raise BinError(403, "BIN_MISMATCH", "This device key belongs to a different bin")
    if not context.bin["is_active"]:
        raise BinError(403, "BIN_INACTIVE", "This bin is deactivated and does not accept readings")
    result = ingest.accept(db, context.bin, context.device["id"], reading, now)
    return JSONResponse(status_code=200 if result["status"] == "duplicate" else 201, content=result)


# ================================================================ admin: registry
def _admin_audit(db, admin: CurrentUser, action: str, bin_row: dict, details: dict | None = None):
    try:
        events.audit(db, admin.id, action, "smart_bin", bin_row["bin_id"], details)
    except Exception:                                                  # the change already happened; the audit is best effort
        pass


@admin_router.get("")
def list_bins(include_inactive: bool = False, admin: CurrentUser = Depends(require_admin), db=Depends(get_db)):
    now = clock.now()
    bins = monitor.all_bins(db)
    monitor.sweep_offline(db, now, bins)
    counts = monitor.open_alert_counts(db)
    items = [monitor.view(b, now, counts.get(b["id"], 0)) for b in bins if include_inactive or b["is_active"]]
    return {"items": items, "total": len(items), "generated_at": clock.iso(now)}


@admin_router.post("", status_code=201)
def register_bin(body: BinCreate, admin: CurrentUser = Depends(require_admin), db=Depends(get_db)):
    if db.table("smart_bins").select("id").eq("bin_id", body.bin_id).limit(1).execute().data:
        raise BinError(409, "BIN_EXISTS", f"A bin with id {body.bin_id} is already registered")
    values = {k: v for k, v in body.model_dump().items() if v is not None}
    row = {"warning_percent": 75, "critical_percent": 90, "clear_percent": 70, "report_interval_seconds": 30, "tare_kg": 0,
           "collect_fill_percent": 90, "collect_weight_percent": 90, "rearm_fill_percent": 70, "rearm_weight_percent": 70, **values}
    row.setdefault("offline_after_seconds", max(90, 3 * row["report_interval_seconds"]))
    problem = check_consistent({"empty_distance_cm": None, "full_distance_cm": None, **row})
    if problem:
        raise BinError(422, "INVALID_CONFIGURATION", problem)
    row |= {"is_active": True, "level_state": None, "weight_alarm": False, "created_by": admin.id, "last_reading_at": None,
            "last_received_at": None, "last_fill_percent": None, "last_weight_kg": None, "last_distance_cm": None,
            "last_weight_at": None, "last_fill_at": None}
    created = db.table("smart_bins").insert(row).execute().data[0]
    _admin_audit(db, admin, "SMART_BIN_REGISTERED", created, {"label": created["label"]})
    return monitor.view(created, clock.now(), 0)


# NOTE: literal paths (/alerts, /analytics, /sweep) are declared BEFORE /{bin_id} so they are never read as a bin id.
@admin_router.get("/alerts")
def list_alerts(status: str = Query("OPEN", pattern="^(OPEN|RESOLVED|ALL)$"), bin_id: str | None = None,
                limit: int = Query(100, ge=1, le=500), admin: CurrentUser = Depends(require_admin), db=Depends(get_db)):
    now = clock.now()
    bins = monitor.all_bins(db)
    monitor.sweep_offline(db, now, bins)
    by_uuid = {b["id"]: b for b in bins}
    query = db.table("smart_bin_alerts").select("*")
    if status != "ALL":
        query = query.eq("status", status)
    if bin_id:
        wanted = monitor.find_bin(db, bin_id)
        query = query.eq("bin_id", wanted["id"])
    rows = query.order("opened_at", desc=True).limit(limit).execute().data or []
    return {"items": [_alert_view(a, by_uuid.get(a["bin_id"])) for a in rows], "total": len(rows)}


def _alert_view(alert: dict, bin_row: dict | None) -> dict:
    return {"id": alert["id"], "bin_id": bin_row["bin_id"] if bin_row else None, "bin_label": bin_row["label"] if bin_row else None,
            "area": bin_row.get("area") if bin_row else None, "alert_type": alert["alert_type"], "severity": alert["severity"],
            "status": alert["status"], "message": alert["message"], "fill_level_percent": alert.get("fill_level_percent"),
            "weight_kg": None if alert.get("weight_kg") is None else float(alert["weight_kg"]), "opened_at": alert["opened_at"],
            "resolved_at": alert.get("resolved_at"), "resolution": alert.get("resolution"), "resolved_by": alert.get("resolved_by"),
            "resolution_note": alert.get("resolution_note")}


@admin_router.post("/alerts/{alert_id}/resolve")
def resolve_alert(alert_id: str, body: AlertResolve | None = None, admin: CurrentUser = Depends(require_admin), db=Depends(get_db)):
    result = alerts.resolve_by_official(db, alert_id, admin.id, body.note if body else None)
    bin_row = db.table("smart_bins").select("*").eq("id", result["bin_id"]).limit(1).execute().data
    if not result["already_resolved"]:
        _admin_audit(db, admin, "SMART_BIN_ALERT_RESOLVED", bin_row[0] if bin_row else {"bin_id": result["bin_id"]}, {"alert_id": alert_id, "type": result["alert_type"]})
    return _alert_view(result, bin_row[0] if bin_row else None) | {"already_resolved": result["already_resolved"]}


@admin_router.get("/analytics")
def get_analytics(days: int = Query(7, ge=1, le=90), admin: CurrentUser = Depends(require_admin), db=Depends(get_db)):
    monitor.sweep_offline(db)
    return monitor.analytics(db, days=days)


@admin_router.post("/sweep")
def run_sweep(admin: CurrentUser = Depends(require_admin), db=Depends(get_db)):
    """Open OFFLINE alerts now (the list, alerts and analytics endpoints do this on every call; a scheduler may call this too)."""
    return {"offline_alerts_opened": monitor.sweep_offline(db)}


@admin_router.get("/{bin_id}")
def get_bin(bin_id: str, admin: CurrentUser = Depends(require_admin), db=Depends(get_db)):
    row = monitor.find_bin(db, bin_id)
    return monitor.view(row, clock.now(), len(alerts.open_alerts_for(db, row["id"])))


@admin_router.patch("/{bin_id}")
def update_bin(bin_id: str, body: BinUpdate, admin: CurrentUser = Depends(require_admin), db=Depends(get_db)):
    row = monitor.find_bin(db, bin_id)
    changes = {k: v for k, v in body.model_dump(exclude_unset=True).items() if v is not None or k in {"area", "address"}}
    if not changes:
        raise BinError(422, "NOTHING_TO_CHANGE", "Nothing to change")
    problem = check_consistent({**row, **changes})
    if problem:
        raise BinError(422, "INVALID_CONFIGURATION", problem)
    updated = db.table("smart_bins").update(changes).eq("id", row["id"]).execute().data[0]
    if changes.get("is_active") is False:                              # a retired bin must not keep raising alerts
        alerts.resolve_open(db, row["id"], None, note="The bin was deactivated", resolved_by=admin.id, resolution="MANUAL")
    _admin_audit(db, admin, "SMART_BIN_UPDATED", updated, {"fields": sorted(changes)})
    return monitor.view(updated, clock.now(), len(alerts.open_alerts_for(db, row["id"])))


@admin_router.get("/{bin_id}/readings")
def get_readings(bin_id: str, hours: int = Query(24, ge=1, le=720), limit: int = Query(500, ge=1, le=2000),
                 bucket_minutes: int = Query(0, ge=0, le=1440), admin: CurrentUser = Depends(require_admin), db=Depends(get_db)):
    return monitor.history(db, monitor.find_bin(db, bin_id), hours=hours, limit=limit, bucket_minutes=bucket_minutes)


# ---------------------------------------------------------------- devices (credentials)
def _device_view(d: dict) -> dict:
    return {"id": d["id"], "key_prefix": d["key_prefix"], "label": d.get("label"), "status": d["status"], "created_at": d["created_at"],
            "last_used_at": d.get("last_used_at"), "revoked_at": d.get("revoked_at")}


@admin_router.get("/{bin_id}/devices")
def list_devices(bin_id: str, admin: CurrentUser = Depends(require_admin), db=Depends(get_db)):
    row = monitor.find_bin(db, bin_id)
    rows = db.table("smart_bin_devices").select("*").eq("bin_id", row["id"]).order("created_at", desc=True).execute().data or []
    return {"items": [_device_view(d) for d in rows]}


@admin_router.post("/{bin_id}/devices", status_code=201)
def issue_device_key(bin_id: str, body: DeviceCreate | None = None, admin: CurrentUser = Depends(require_admin), db=Depends(get_db)):
    """Issue a device key. The key is in THIS response only; the server keeps a hash and can never show it again."""
    row = monitor.find_bin(db, bin_id)
    plain, prefix, digest = devices.new_key()
    created = db.table("smart_bin_devices").insert({
        "bin_id": row["id"], "key_prefix": prefix, "key_hash": digest, "label": body.label if body else None,
        "status": "ACTIVE", "created_by": admin.id}).execute().data[0]
    _admin_audit(db, admin, "SMART_BIN_DEVICE_KEY_ISSUED", row, {"device_id": created["id"], "key_prefix": prefix})   # never the key
    return {**_device_view(created), "device_key": plain,
            "note": "Copy this key into the device's secrets.h now. It cannot be shown again; issue a new one if it is lost."}


@admin_router.delete("/{bin_id}/devices/{device_id}")
def revoke_device_key(bin_id: str, device_id: str, admin: CurrentUser = Depends(require_admin), db=Depends(get_db)):
    row = monitor.find_bin(db, bin_id)
    found = db.table("smart_bin_devices").select("*").eq("id", device_id).eq("bin_id", row["id"]).limit(1).execute().data
    if not found:
        raise BinError(404, "DEVICE_NOT_FOUND", "Device not found")
    if found[0]["status"] == "REVOKED":
        return _device_view(found[0])
    done = db.table("smart_bin_devices").update({"status": "REVOKED", "revoked_at": clock.iso(clock.now()), "revoked_by": admin.id}) \
        .eq("id", device_id).eq("status", "ACTIVE").execute().data
    _admin_audit(db, admin, "SMART_BIN_DEVICE_KEY_REVOKED", row, {"device_id": device_id})
    return _device_view(done[0] if done else found[0])


# ================================================================ lookup for Member 3 (separate service only)
def require_integration_key(x_integration_key: str = Header("")) -> None:
    expected = get_settings().bin_api_key
    if not expected:
        raise BinError(503, "KEY_NOT_CONFIGURED", "BIN_API_KEY is not configured on the bin service")
    if not hmac.compare_digest(x_integration_key.encode(), expected.encode()):
        raise BinError(401, "INVALID_INTEGRATION_KEY", "Invalid integration key")


@lookup_router.get("/bins/{bin_id}", dependencies=[Depends(require_integration_key)])
def lookup_bin(bin_id: str, db=Depends(get_db)):
    """Member 3's complaint page: {bin_id, label, area, latitude, longitude, fill_level_percent, weight_kg, last_updated} (+ extras).
    Read-only. The values are the newest the sensor sent; `online` / `stale` say whether they are current."""
    return monitor.view(monitor.find_bin(db, bin_id), clock.now())
