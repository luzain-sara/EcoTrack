"""Complaint rules shared by the citizen, admin and integration routes."""
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException

from app.constants import COMPLAINT_TRANSITIONS
from app.services import bins, dispatch_state, events, storage

COLLECTION_VISIBLE = {"ASSIGNED", "IN_PROGRESS", "RESOLVED"}

MESSAGES = {
    "UNDER_REVIEW": "is being reviewed by a BBMP official.",
    "VERIFIED": "has been verified.",
    "ASSIGNED": "has been approved for collection and a truck is assigned.",
    "IN_PROGRESS": "collection is in progress.",
    "RESOLVED": "has been resolved. Thank you for helping keep the city clean.",
    "REJECTED": "was not accepted.",
    "DUPLICATE": "duplicates an earlier complaint.",
}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def one_hour_ago() -> str:
    return (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()


def get_or_404(db, complaint_id) -> dict:
    rows = db.table("complaints").select("*").eq("id", str(complaint_id)).limit(1).execute().data
    if not rows:
        raise HTTPException(404, "Complaint not found")
    return rows[0]


def ensure_can_move(complaint: dict, new_status: str) -> None:
    current = complaint["status"]
    if new_status not in COMPLAINT_TRANSITIONS[current]:
        raise HTTPException(409, f"A complaint cannot move from {current} to {new_status}")


def has_dispatch_sync_columns(complaint: dict) -> bool:
    """True once migration 005 is applied (the column then comes back from select *, even when null).
    Lets the code be deployed before the migration without breaking ordinary status changes."""
    return "dispatch_cancel_status" in complaint


def change_status(db, complaint: dict, new_status: str, *, actor_id: str | None,
                  note: str | None = None, extra: dict | None = None,
                  during_cancellation: bool = False, expect_request_id: str | None = None) -> dict:
    """Validates the transition, updates the row, writes history and notifies the citizen.
    `note` is visible to the citizen.

    While a dispatch cancellation is PENDING or CONFIRMED-but-unfinished, NO other status change may
    happen (a collection callback or an officer's click must not revive a complaint the fleet service
    is cancelling). Only the cancellation's own final step passes during_cancellation=True.
    `expect_request_id` makes the write also require that the complaint is still linked to that dispatch request.
    """
    ensure_can_move(complaint, new_status)
    guarded = has_dispatch_sync_columns(complaint) and not during_cancellation
    if guarded and complaint.get("dispatch_cancel_status"):
        raise HTTPException(409, "A cancellation with the dispatch service is unfinished for this complaint. "
                                 "Finish or check it first.")
    old_status = complaint["status"]
    values = {"status": new_status, **(extra or {})}
    if new_status == "RESOLVED":
        values["resolved_at"] = now_iso()

    # Only update if nobody else changed the status (or started a cancellation) in the meantime
    query = db.table("complaints").update(values).eq("id", complaint["id"]).eq("status", old_status)
    if guarded:
        query = query.is_("dispatch_cancel_status", "null")
    if expect_request_id is not None:
        query = query.eq("dispatch_request_id", expect_request_id)
    updated = query.execute().data
    if not updated:
        raise HTTPException(409, "This complaint was just changed by someone else. Reload and try again.")

    events.add_complaint_history(db, complaint["id"], old_status=old_status,
                                 new_status=new_status, note=note, changed_by=actor_id)
    message = f"Complaint {complaint['tracking_id']} {MESSAGES[new_status]}"
    if note and new_status in {"REJECTED", "DUPLICATE", "RESOLVED"}:
        message += f" Note: {note}"
    events.notify(db, complaint["citizen_id"], f"Complaint {new_status.replace('_', ' ').lower()}",
                  message, f"/complaints/{complaint['id']}")
    return updated[0]


def build_detail(db, complaint: dict, *, for_admin: bool) -> dict:
    """Full complaint view. Admin-only fields are added only when for_admin is True."""
    images = (db.table("complaint_images").select("id, storage_path")
              .eq("complaint_id", complaint["id"]).order("created_at").execute().data)
    history_query = db.table("complaint_history").select("*").eq("complaint_id", complaint["id"])
    if not for_admin:
        history_query = history_query.eq("is_internal", False)

    detail = {k: v for k, v in complaint.items() if k != "priority"}
    detail["history"] = history_query.order("created_at").order("id").execute().data
    detail["images"] = [
        {"id": image["id"],
         "url": storage.signed_url(db, storage.COMPLAINT_BUCKET, image["storage_path"])}
        for image in images
    ]

    if complaint.get("duplicate_of"):
        rows = (db.table("complaints").select("tracking_id")
                .eq("id", complaint["duplicate_of"]).limit(1).execute().data)
        detail["duplicate_of_tracking_id"] = rows[0]["tracking_id"] if rows else None

    truck = complaint.get("assigned_truck_info")
    if truck and complaint["status"] in COLLECTION_VISIBLE:
        detail["collection"] = {
            "registration": truck.get("registration"),
            "eta_minutes": truck.get("eta_minutes"),
            "assigned_at": complaint.get("assigned_at"),
            "is_mock": truck.get("is_mock", False),
        }

    if for_admin:
        detail["priority"] = complaint["priority"]
        rows = (db.table("profiles").select("full_name, phone")
                .eq("id", complaint["citizen_id"]).limit(1).execute().data)
        detail["citizen"] = rows[0] if rows else None
        if complaint.get("dispatch_request_id"):
            detail["dispatch"] = dispatch_state.dispatch_view(complaint)
        if complaint.get("bin_id"):
            detail["bin_info"] = bins.get_bin(complaint["bin_id"])
    return detail
