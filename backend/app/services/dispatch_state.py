"""Pure helpers (no database, no network) for what we know about a complaint's dispatch.

`complaints.dispatch_meta` (migration 005) is what we remember about the recommendation we hold:
  {"outcome": "RECOMMENDED" | "NO_TRUCK_AVAILABLE" | "UNAVAILABLE" | "INVALIDATED" | "EXPIRED" | "REASSIGNED",
   "recommendation_version": int | None, "recommended_at": iso, "message": str | None,
   "rejected": [{"truck_id", "reasons": [{"code", "message"}]}], "upstream_status": str | None}
"""
from datetime import datetime, timedelta, timezone

from app.config import get_settings


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def parse_time(value) -> datetime | None:
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def max_age() -> timedelta:
    return timedelta(seconds=max(get_settings().dispatch_recommendation_max_age_seconds, 1))


def expires_at(meta: dict | None) -> datetime | None:
    made = parse_time((meta or {}).get("recommended_at"))
    return made + max_age() if made else None


def is_expired(meta: dict | None, now: datetime | None = None) -> bool:
    """A recommendation of unknown age (stored before migration 005) is NOT called expired: Member 2
    revalidates everything at approval anyway. One we can date is expired after the configured age."""
    deadline = expires_at(meta)
    return bool(deadline and (now or utc_now()) >= deadline)


def new_meta(interpreted: dict, now: datetime | None = None) -> dict:
    return {
        "outcome": interpreted["outcome"],
        "recommendation_version": interpreted["version"],
        "recommended_at": (now or utc_now()).isoformat(),
        "message": interpreted["message"],
        "rejected": interpreted["rejected"],
        "upstream_status": interpreted["upstream_status"],
    }


def invalidated_meta(previous: dict | None, outcome: str, message: str, now: datetime | None = None) -> dict:
    """The recommendation we held is no longer usable. Keep WHY, drop the version so it cannot be sent."""
    return {**(previous or {}), "outcome": outcome, "recommendation_version": None, "message": message,
            "invalidated_at": (now or utc_now()).isoformat()}


def reassigned_meta(previous: dict | None, message: str, previous_truck_id: str | None, now: datetime | None = None) -> dict:
    """The fleet team withdrew the truck we had approved. Nothing of the old recommendation stays usable:
    no version (so it can never be sent again), no recommended_at (so it cannot look fresh)."""
    kept = {k: v for k, v in (previous or {}).items() if k not in {"recommended_at", "invalidated_at"}}
    return {**kept, "outcome": "REASSIGNED", "recommendation_version": None, "message": message,
            "rejected": [], "previous_truck_id": previous_truck_id, "reassigned_at": (now or utc_now()).isoformat()}


def cancellation_view(complaint: dict) -> dict | None:
    status = complaint.get("dispatch_cancel_status")
    if not status:
        return None
    return {"status": status, "attempts": complaint.get("dispatch_cancel_attempts") or 0,
            "error": complaint.get("dispatch_cancel_error"), "cancelled_at": complaint.get("dispatch_cancelled_at")}


def dispatch_view(complaint: dict, now: datetime | None = None) -> dict:
    """What an official sees about dispatch (admin-only; never sent to citizens)."""
    truck = complaint.get("assigned_truck_info")
    meta = complaint.get("dispatch_meta") or {}
    view = {
        "request_id": complaint["dispatch_request_id"],
        "approved": bool(complaint.get("assigned_at")),
        "truck": truck,
    }
    if "dispatch_meta" in complaint:                       # migration 005 applied
        view["outcome"] = meta.get("outcome") or ("RECOMMENDED" if truck else None)
        view["message"] = meta.get("message")
        view["rejected"] = meta.get("rejected") or []
        view["recommended_at"] = meta.get("recommended_at")
        view["expires_at"] = (expires_at(meta).isoformat() if expires_at(meta) else None)
        view["expired"] = bool(truck) and not view["approved"] and is_expired(meta, now)
        view["reassigned_at"] = meta.get("reassigned_at") if meta.get("outcome") == "REASSIGNED" else None
        view["cancellation"] = cancellation_view(complaint)
    return view


def adopted_meta(previous: dict | None, message: str, now: datetime | None = None) -> dict:
    """The fleet team's own assignment was taken over after the fact (see collection_reconcile): the stored recommendation
    is no longer relevant, and no version stays that could be sent."""
    kept = {k: v for k, v in (previous or {}).items() if k not in {"recommended_at", "invalidated_at"}}
    return {**kept, "outcome": "RECONCILED", "recommendation_version": None, "message": message,
            "rejected": [], "reconciled_at": (now or utc_now()).isoformat()}
