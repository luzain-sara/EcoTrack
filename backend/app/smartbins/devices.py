"""Per-device credentials for telemetry ingestion.

* A key looks like `bdk_<43 url-safe characters>` (256 bits of randomness). It is generated here, shown to the official ONCE,
  and only its SHA-256 is stored (smart_bin_devices.key_hash). A database leak therefore leaks no usable key.
* The device sends it in the `X-Device-Key` header. It is valid for ONE bin and ONE endpoint (telemetry ingestion): it
  cannot read anything, cannot write to another bin, and is unrelated to every other secret in the project (the Supabase
  service-role key, BIN_API_KEY, INTEGRATION_API_KEY, DISPATCH_API_KEY, FLEET_*_KEY). Revoking it takes effect on the next request.
* Unknown, malformed and revoked keys all get the same 401, so the response does not say which keys exist.
"""
import hashlib
import re
import secrets
import threading
import time
from collections import defaultdict, deque
from datetime import timedelta

from fastapi import Depends, Header

from app.db import get_db
from app.smartbins import clock
from app.smartbins.errors import BinError
from app.smartbins.settings import get_bin_settings

KEY_PREFIX = "bdk_"
_SHAPE = re.compile(r"^bdk_[A-Za-z0-9_-]{20,80}$")
_TOUCH_EVERY_SECONDS = 60          # last_used_at is refreshed at most this often per device (not one extra write per reading)


def new_key() -> tuple[str, str, str]:
    """(plaintext key, display prefix, SHA-256 hex). The plaintext must be shown once and then forgotten."""
    plain = KEY_PREFIX + secrets.token_urlsafe(32)
    return plain, plain[:8], hash_key(plain)


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


class RateLimiter:
    """Sliding one-minute window per device. In-process: with several workers the effective limit is per worker, so `require_device` ALSO
    applies `shared_wait`, a limit on the readings actually stored, counted in the database that every worker shares."""

    def __init__(self):
        self._hits: dict[str, deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def reset(self):
        with self._lock:
            self._hits.clear()

    def allow(self, device_id: str, limit: int, now: float | None = None) -> float | None:
        """None when allowed, else the number of seconds to wait."""
        now = time.monotonic() if now is None else now
        with self._lock:
            hits = self._hits[device_id]
            while hits and now - hits[0] >= 60:
                hits.popleft()
            if len(hits) >= limit:
                return max(1.0, 60 - (now - hits[0]))
            hits.append(now)
            return None


limiter = RateLimiter()


def shared_wait(db, bin_uuid: str, limit: int) -> int | None:
    """Cross-worker limit: seconds to wait when the bin already has `limit` or more STORED readings in the last minute, else None. One count query
    (no rows transferred). It bounds what a leaked or runaway key can write however many workers serve the API; duplicates (retries) are not
    stored and so never count against a device. Concurrent requests can overshoot by at most the number in flight."""
    since = clock.iso(clock.now() - timedelta(seconds=60))
    stored = db.table("smart_bin_readings").select("id", count="exact").eq("bin_id", bin_uuid).gte("received_at", since).range(0, 0).execute().count or 0
    return 30 if stored >= limit else None


class DeviceContext:
    def __init__(self, device: dict, bin_row: dict):
        self.device, self.bin = device, bin_row


def _unauthorised() -> BinError:
    return BinError(401, "INVALID_DEVICE_KEY", "The device key is missing, invalid or revoked", headers={"WWW-Authenticate": "DeviceKey"})


def authenticate(db, key: str) -> DeviceContext:
    if not isinstance(key, str) or not _SHAPE.match(key):
        raise _unauthorised()
    devices = db.table("smart_bin_devices").select("*").eq("key_hash", hash_key(key)).limit(1).execute().data
    if not devices or devices[0]["status"] != "ACTIVE":
        raise _unauthorised()
    device = devices[0]
    bins = db.table("smart_bins").select("*").eq("id", device["bin_id"]).limit(1).execute().data
    if not bins:
        raise _unauthorised()
    return DeviceContext(device, bins[0])


def require_device(x_device_key: str = Header(""), db=Depends(get_db)) -> DeviceContext:
    context = authenticate(db, x_device_key)
    wait = limiter.allow(context.device["id"], get_bin_settings().bin_device_rate_per_minute)
    if wait is not None:
        raise BinError(429, "RATE_LIMITED", "Too many readings from this device; slow down",
                       headers={"Retry-After": str(int(wait) + 1)})
    limit = get_bin_settings().bin_device_rate_per_minute
    shared = shared_wait(db, context.bin["id"], limit)
    if shared is not None:
        raise BinError(429, "RATE_LIMITED", "Too many readings stored for this bin in the last minute; slow down",
                       headers={"Retry-After": str(shared)})
    last_used = clock.parse(context.device.get("last_used_at"))
    now = clock.now()
    if last_used is None or (now - last_used).total_seconds() >= _TOUCH_EVERY_SECONDS:
        try:
            db.table("smart_bin_devices").update({"last_used_at": clock.iso(now)}).eq("id", context.device["id"]).execute()
        except Exception:                      # bookkeeping only: never lose a reading because of it
            pass
    return context
