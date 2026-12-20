"""Durable callback delivery to Member 3 (outbox pattern). The state lives in the database
(fleet_collection_requests.callback_pending / callback_attempts), set INSIDE the transition's SQL.

Rules:
  * Only the LATEST state is sent (read at send time). Two states are never queued for one request.
  * Exactly Member 3's four fields; `notes` is a fixed template (integration/member3.py).
  * Acknowledge with compare-and-clear (fleet_ack_callback): delivering IN_PROGRESS can never clear a
    COLLECTED that was queued while the request was in flight.
  * 2xx = delivered. 409 (their complaint is not ASSIGNED yet), 401/503 (key/config), 5xx, timeouts and
    network errors = NOT delivered, retried with exponential backoff up to `callback_max_attempts`.
    404/422/400/403 can never succeed: parked at once (fleet_callback_giveup) and logged as a bug.
  * An empty COLLECTION_STATUS_URL disables sending entirely (nothing is lost; it stays queued).
  * Never sends from a GET. The API key is never logged.
  * Phase 6A: a background pass (`start_retry_scheduler`) retries what is due, at most once every 60 s per process.
    It uses the same `deliver_pending`, so backoff, the attempt limit, the disabled configuration and parking are
    unchanged; parked callbacks stay visible at GET /api/dispatch/callbacks and are never retried silently.
"""
import asyncio
import logging
import threading
from datetime import datetime, timedelta
from typing import Callable

import httpx

from app.fleet import rpc
from app.fleet.domain import utc_now
from app.fleet.integration.member3 import build_collection_status
from app.fleet.settings import FleetSettings

log = logging.getLogger("fleet.callbacks")

Sender = Callable[[dict], int]       # payload -> HTTP status; raises on network errors

PERMANENT = {400, 403, 404, 422}


def classify(status: int) -> str:
    if 200 <= status < 300:
        return "DELIVERED"
    if status in PERMANENT:
        return "PERMANENT"
    return "RETRY"                    # 409, 401, 408, 429, 5xx ...


def backoff_seconds(attempts: int) -> float:
    return min(5 * (2 ** max(attempts, 0)), 300)


def http_sender(url: str, key: str, timeout: float) -> Sender:
    def send(payload: dict) -> int:
        headers = {"X-Integration-Key": key} if key else {}
        return httpx.post(url, json=payload, headers=headers, timeout=timeout).status_code
    return send


def configured_sender(settings: FleetSettings, integration_key: str) -> Sender | None:
    if not settings.collection_status_url:
        return None
    return http_sender(settings.collection_status_url, integration_key, settings.callback_timeout_seconds)


def _due(row: dict, now: datetime) -> bool:
    if not row.get("updated_at"):
        return True
    updated = datetime.fromisoformat(str(row["updated_at"]).replace("Z", "+00:00"))
    return updated + timedelta(seconds=backoff_seconds(row["callback_attempts"])) <= now if row["callback_attempts"] else True


def deliver_pending(db, sender: Sender | None, settings: FleetSettings, *, now: datetime | None = None,
                    limit: int = 20, ignore_backoff: bool = False) -> dict:
    """One delivery pass. Safe to call repeatedly and concurrently (acks are compare-and-clear)."""
    if sender is None:
        return {"configured": False, "attempted": 0, "delivered": 0, "retry": 0, "parked": 0}
    now = now or utc_now()
    rows = (db.table("fleet_collection_requests").select("*").in_("callback_pending", ["IN_PROGRESS", "COLLECTED"])
            .lt("callback_attempts", settings.callback_max_attempts).order("updated_at").limit(limit * 5).execute().data or [])
    # rows still waiting out their backoff must not starve ready rows behind them: filter first, then cap
    summary = {"configured": True, "attempted": 0, "delivered": 0, "retry": 0, "parked": 0}
    due = [r for r in rows if ignore_backoff or _due(r, now)][:limit]
    for row in due:
        sent = row["callback_pending"]
        payload = build_collection_status(row["source_id"], row["public_id"], sent)
        summary["attempted"] += 1
        try:
            outcome = classify(sender(payload))
            code = "HTTP"
        except Exception as error:                    # timeout / connection refused: type only, never the URL or key
            outcome, code = "RETRY", type(error).__name__
        if outcome == "DELIVERED":
            rpc.call(db, "fleet_ack_callback", request=row["id"], sent=sent, delivered=True)
            summary["delivered"] += 1
        elif outcome == "PERMANENT":
            log.error("callback for %s was rejected permanently by Member 3; parked (this is a contract bug)", row["public_id"])
            rpc.call(db, "fleet_callback_giveup", request=row["id"], sent=sent, code="REJECTED")
            summary["parked"] += 1
        else:
            summary["retry"] += 1
            if row["callback_attempts"] + 1 >= settings.callback_max_attempts:
                # the LAST attempt failed: park in ONE call (compare-and-set on the status sent). Counting it first and parking
                # second left a window in which a staff requeue was silently undone (Opus review of 007, M-1).
                log.error("callback for %s ran out of attempts (%s); parked", row["public_id"], code)
                rpc.call(db, "fleet_callback_giveup", request=row["id"], sent=sent, code="MAX_ATTEMPTS")
                summary["parked"] += 1
            else:
                rpc.call(db, "fleet_ack_callback", request=row["id"], sent=sent, delivered=False)
    return summary


def sender_from_settings() -> Sender | None:
    from app.config import get_settings
    from app.fleet.settings import get_fleet_settings
    return configured_sender(get_fleet_settings(), get_settings().integration_api_key)


def deliver_in_background() -> None:
    """Fired after a driver action (en-route / complete). A no-op unless COLLECTION_STATUS_URL is set.
    Never raises: the driver's action has already succeeded."""
    from app.db import get_db
    from app.fleet.settings import get_fleet_settings
    sender = sender_from_settings()
    if sender is None:
        return
    try:
        deliver_pending(get_db(), sender, get_fleet_settings())
    except Exception:
        log.exception("background callback delivery failed")


# --------------------------------------------------------------------------- automatic retry (Phase 6A)
RETRY_MIN_INTERVAL_SECONDS = 60
_pass_lock = threading.Lock()


def retry_interval(settings: FleetSettings) -> int | None:
    """Seconds between automatic passes: the setting, never below 60. None (0 or negative) = scheduler off."""
    value = settings.callback_retry_interval_seconds
    return None if value <= 0 else max(value, RETRY_MIN_INTERVAL_SECONDS)


def retry_pass() -> dict | None:
    """One automatic pass. Never raises. Honours backoff (ignore_backoff=False), the attempt limit and the disabled
    configuration (no sender = no database work at all). Passes never overlap inside a process."""
    from app.db import get_db
    from app.fleet.settings import get_fleet_settings
    sender = sender_from_settings()
    if sender is None:
        return None
    if not _pass_lock.acquire(blocking=False):
        return None
    try:
        summary = deliver_pending(get_db(), sender, get_fleet_settings())
        if summary["attempted"]:
            log.info("callback retry pass: %s", summary)
        return summary
    except Exception:
        log.exception("callback retry pass failed")
        return None
    finally:
        _pass_lock.release()


async def _retry_loop(interval: float, tick: Callable[[], object]) -> None:
    while True:
        await asyncio.sleep(interval)
        try:
            await asyncio.to_thread(tick)
        except Exception:                      # a tick must never stop the scheduler
            log.exception("callback retry tick failed")


def start_retry_scheduler(settings: FleetSettings | None = None, tick: Callable[[], object] | None = None) -> "asyncio.Task | None":
    """Start the background loop on the running event loop. None when switched off (interval 0)."""
    from app.fleet.settings import get_fleet_settings
    interval = retry_interval(settings or get_fleet_settings())
    if interval is None:
        return None
    return asyncio.get_running_loop().create_task(_retry_loop(interval, tick or retry_pass), name="fleet-callback-retry")


async def stop_retry_scheduler(task: "asyncio.Task | None") -> None:
    if task is None:
        return
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
