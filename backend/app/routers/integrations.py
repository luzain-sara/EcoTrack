"""Endpoints used by the other two modules."""
import hmac
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException

from app.auth import CurrentUser, require_admin
from app.config import get_settings
from app.db import get_db
from app.schemas import CollectionStatusUpdate
from app.services import bins, events
from app.services import complaints as service

router = APIRouter(tags=["integrations"])


def require_integration_key(x_integration_key: str = Header("")) -> None:
    expected = get_settings().integration_api_key
    if not expected:
        raise HTTPException(503, "INTEGRATION_API_KEY is not configured")
    if not hmac.compare_digest(x_integration_key.encode(), expected.encode()):
        raise HTTPException(401, "Invalid integration key")


@router.post("/integrations/collection-status", dependencies=[Depends(require_integration_key)])
def collection_status(update: CollectionStatusUpdate, db=Depends(get_db)):
    """Member 2 calls this when a driver starts or finishes a collection."""
    try:
        complaint_id = UUID(update.source_id)
    except ValueError:
        raise HTTPException(404, "Complaint not found")
    complaint = service.get_or_404(db, complaint_id)
    if complaint.get("dispatch_request_id") != update.request_id:
        raise HTTPException(409, "request_id does not match this complaint")

    target = "IN_PROGRESS" if update.status == "IN_PROGRESS" else "RESOLVED"
    if complaint["status"] == target:
        return {"status": target}  # repeated call: nothing to do
    # A driver may report COLLECTED without reporting IN_PROGRESS first
    if target == "RESOLVED" and complaint["status"] == "ASSIGNED":
        complaint = service.change_status(db, complaint, "IN_PROGRESS", actor_id=None)

    extra = {"resolution_notes": update.notes} if target == "RESOLVED" and update.notes else None
    service.change_status(db, complaint, target, actor_id=None, extra=extra,
                          note=update.notes if target == "RESOLVED" else None)
    events.audit(db, None, "COLLECTION_STATUS_RECEIVED", "complaint", complaint["id"],
                 {"status": update.status, "request_id": update.request_id})
    return {"status": target}


@router.get("/bins/{bin_id}")
def read_bin(bin_id: str, admin: CurrentUser = Depends(require_admin)):
    info = bins.get_bin(bin_id)
    if info is None:
        raise HTTPException(404, "Bin not found")
    return info
