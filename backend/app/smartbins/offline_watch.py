"""Offline detection that does not depend on dashboard activity.

`monitor.sweep_offline` opens the OFFLINE alert of a bin that went silent. It already runs whenever the dashboard lists bins or alerts; this
module also runs it from a small background task, so the persistent alert exists (and appears in analytics) even when nobody has the
dashboard open. The sweep is safe to run from every worker at once: it opens at most one alert per silent episode, and the database
refuses a second OPEN alert of the same type for a bin (a partial unique index). The task never raises and never stops on an error.
"""
import asyncio
import logging
import time

from fastapi import HTTPException

from app.smartbins import monitor
from app.smartbins.settings import get_bin_settings

log = logging.getLogger("smartbins.offline")
MIN_SWEEP_SECONDS = 15
PURGE_EVERY_SECONDS = 3600
_last_purge = {"at": None}


def sweep_interval() -> int | None:
    value = get_bin_settings().bin_offline_sweep_seconds
    return None if value <= 0 else max(value, MIN_SWEEP_SECONDS)


def background_sweep() -> list[str] | None:
    """One sweep. Returns the bin ids that just went offline, or None when it failed (logged)."""
    from app.db import get_db
    try:
        db = get_db()
        opened = monitor.sweep_offline(db)
        if opened:
            log.info("offline sweep: %s went offline", ", ".join(opened))
    except HTTPException as error:                            # e.g. the database is not configured: one line, not a traceback every minute
        log.warning("offline sweep skipped: %s", error.detail)
        return None
    except Exception:
        log.exception("offline sweep failed")
        return None
    _maybe_purge(db)
    return opened


def _maybe_purge(db) -> None:
    """Reading retention (off unless BIN_READING_RETENTION_DAYS is set), at most once an hour per process. Never affects the sweep's result."""
    if monitor.retention_days() is None:
        return
    moment = time.monotonic()
    if _last_purge["at"] is not None and moment - _last_purge["at"] < PURGE_EVERY_SECONDS:
        return
    _last_purge["at"] = moment
    try:
        deleted = monitor.purge_old_readings(db)
        if deleted:
            log.info("reading retention: deleted %d old readings", deleted)
    except Exception:
        log.exception("reading retention failed")


async def _loop(interval: float, tick) -> None:
    while True:
        await asyncio.sleep(interval)
        try:
            await asyncio.to_thread(tick)
        except Exception:                                    # a tick must never stop the watcher
            log.exception("offline sweep tick failed")


def start_watcher(tick=None) -> "asyncio.Task | None":
    interval = sweep_interval()
    if interval is None:
        return None
    return asyncio.get_running_loop().create_task(_loop(interval, tick or background_sweep), name="smartbin-offline-watch")


async def stop_watcher(task: "asyncio.Task | None") -> None:
    if task is None:
        return
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
