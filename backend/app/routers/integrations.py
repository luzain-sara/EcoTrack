"""Endpoints used by the other two modules."""
import hmac
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.responses import JSONResponse

from app.auth import CurrentUser, require_admin
from app.config import get_settings
from app.db import get_db
from app.schemas import CollectionStatusUpdate
from app.services import bins, collection_reconcile, events
from app.services import complaints as service
from app.services.dispatch import get_dispatch_client

router = APIRouter(tags=["integrations"])


def require_integration_key(x_integration_key: str = Header("")) -> None:
    expected = get_settings().integration_api_key
    if not expected:
        raise HTTPException(503, "INTEGRATION_API_KEY is not configured")
    if not hmac.compare_digest(x_integration_key.encode(), expected.encode()):
        raise HTTPException(401, "Invalid integration key")


@router.post("/integrations/collection-status", dependencies=[Depends(require_integration_key)])
def collection_status(update: CollectionStatusUpdate, db=Depends(get_db), dispatcher=Depends(get_dispatch_client)):
    """Member 2 calls this when a driver starts or finishes a collection."""
    try:
        complaint_id = UUID(update.source_id)
    except ValueError:
        raise HTTPException(404, "Complaint not found")
    complaint = service.get_or_404(db, complaint_id)
    if complaint.get("dispatch_request_id") != update.request_id:
        raise HTTPException(409, "request_id does not match this complaint")

    # --- cancellation (M3-R3). Answer so Member 2's sender does the right thing: it retries a 409 with
    # backoff, treats any 2xx as delivered, and parks 400/403/404/422 as "contract bug".
    marker, details = complaint.get("dispatch_cancel_status"), {"status": update.status, "request_id": update.request_id}
    if complaint["status"] in {"REJECTED", "DUPLICATE"}:
        if marker == "CONFIRMED":
            # The fleet service confirmed the cancel; this report was already in flight. Ignore it, say so,
            # and never let it touch the complaint.
            events.audit(db, None, "COLLECTION_STATUS_IGNORED", "complaint", complaint["id"],
                         {**details, "reason": "cancelled", "complaint_status": complaint["status"]})
            return {"status": "CANCELLED", "ignored": True}
        # Closed without the fleet service ever confirming the cancel: the request may still be live.
        # Refuse (they will retry, then park it where their staff see it) rather than hide the mismatch.
        events.audit(db, None, "COLLECTION_STATUS_REFUSED", "complaint", complaint["id"],
                     {**details, "reason": "cancelled_unconfirmed", "complaint_status": complaint["status"]})
        return JSONResponse(status_code=409, content={
            "detail": "This complaint was closed and its dispatch request was never confirmed as cancelled", "code": "COMPLAINT_CANCELLED"})
    if marker:
        events.audit(db, None, "COLLECTION_STATUS_DEFERRED", "complaint", complaint["id"],
                     {**details, "reason": "cancellation_" + marker.lower(), "complaint_status": complaint["status"]})
        return JSONResponse(status_code=409, content={
            "detail": "A cancellation of this dispatch request is unfinished; try again later", "code": "CANCELLATION_IN_PROGRESS"})

    if complaint["status"] == "VERIFIED":
        # Back in VERIFIED: the fleet may have withdrawn the truck we approved. A report from the OLD assignment must never
        # put the complaint back on a truck nobody approved, but a report for a truck the fleet itself assigned afterwards is
        # real. Only the fleet's own answer can tell the two apart (services/collection_reconcile.py).
        decision = collection_reconcile.decide(dispatcher, complaint, update.status, update.request_id)
        extra = {**details, "complaint_status": complaint["status"], "reason": decision.reason}
        if decision.kind == "ignore":
            events.audit(db, None, "COLLECTION_STATUS_IGNORED", "complaint", complaint["id"], extra)
            return {"status": "RESOLVED" if decision.info.get("request_status") == "COLLECTED" else "IN_PROGRESS", "ignored": True}
        if decision.kind == "refuse":
            events.audit(db, None, "COLLECTION_STATUS_REFUSED", "complaint", complaint["id"],
                         {**extra, **{k: v for k, v in decision.info.items() if k in {"code", "kind", "upstream_status"}}})
            return JSONResponse(status_code=409, content={"detail": decision.detail, "code": decision.code})
        collection_reconcile.adopt(db, complaint, decision.target, decision.info,
                                   update.notes if decision.target == "RESOLVED" else None, reported=update.status)
        events.audit(db, None, "COLLECTION_STATUS_RECEIVED", "complaint", complaint["id"],
                     {"status": update.status, "request_id": update.request_id, "reconciled": True})
        if decision.reason.startswith("partial_collection"):
            # part of the waste was collected and the rest is open or was cancelled: the complaint is IN_PROGRESS, never RESOLVED
            collection_reconcile.record_partial(db, complaint, decision, update.status)
            if decision.code:
                return JSONResponse(status_code=409, content={"detail": decision.detail, "code": decision.code})
        return {"status": decision.target}
    if complaint["status"] in {"SUBMITTED", "UNDER_REVIEW"}:
        events.audit(db, None, "COLLECTION_STATUS_REFUSED", "complaint", complaint["id"],
                     {**details, "reason": "not_assigned", "complaint_status": complaint["status"]})
        return JSONResponse(status_code=409, content={
            "detail": f"This complaint is {complaint['status']} and has no approved truck, so a collection report cannot be applied",
            "code": "COMPLAINT_NOT_ASSIGNED"})
    if update.status == "COLLECTED" and complaint["status"] != "RESOLVED":
        return _completion(db, dispatcher, complaint, update, details)    # the only way a report can resolve an assigned complaint

    # From here on a report can only ever move a complaint to IN_PROGRESS (or be a repeat). The fleet may have swapped the truck since
    # we stored it; show the truck that is really coming.
    collection_reconcile.refresh_truck(db, dispatcher, complaint)
    if complaint["status"] == "RESOLVED":
        if update.status == "IN_PROGRESS":
            # An older report arriving after COLLECTED (out of order / a retry that crossed the final one). The complaint is
            # already past it, so acknowledge: a 409 would be retried by the sender and finally parked as a failure.
            events.audit(db, None, "COLLECTION_STATUS_IGNORED", "complaint", complaint["id"],
                         {**details, "reason": "superseded", "complaint_status": complaint["status"]})
            return {"status": "RESOLVED", "ignored": True}
        return {"status": "RESOLVED"}  # repeated call: nothing to do
    if complaint["status"] == "IN_PROGRESS":
        return {"status": "IN_PROGRESS"}  # repeated call: nothing to do
    service.change_status(db, complaint, "IN_PROGRESS", actor_id=None)
    events.audit(db, None, "COLLECTION_STATUS_RECEIVED", "complaint", complaint["id"],
                 {"status": update.status, "request_id": update.request_id})
    return {"status": "IN_PROGRESS"}


def _completion(db, dispatcher, complaint: dict, update: CollectionStatusUpdate, details: dict):
    """A COLLECTED report for an ASSIGNED / IN_PROGRESS complaint: applied only as far as the fleet's own record confirms it."""
    decision = collection_reconcile.verify_completion(dispatcher, complaint, update.request_id)
    collection_reconcile.refresh_truck(db, dispatcher, complaint, decision.info)
    if decision.kind != "adopt":
        # refuse (or anything unexpected): no status change, no resolution history, no notification; the sender retries
        events.audit(db, None, "COLLECTION_STATUS_REFUSED", "complaint", complaint["id"],
                     {**details, "complaint_status": complaint["status"], "reason": decision.reason,
                      **{k: v for k, v in decision.info.items() if k in {"code", "kind", "upstream_status"}}})
        return JSONResponse(status_code=409, content={"detail": decision.detail, "code": decision.code})
    collection_reconcile.adopt(db, complaint, decision.target, decision.info,
                               update.notes if decision.target == "RESOLVED" else None, reported=update.status)
    partial = decision.reason.startswith("partial_collection")
    events.audit(db, None, "COLLECTION_STATUS_RECEIVED", "complaint", complaint["id"],
                 {"status": update.status, "request_id": update.request_id, **({"partial": True} if partial else {})})
    if partial:
        collection_reconcile.record_partial(db, complaint, decision, update.status)
        return JSONResponse(status_code=409, content={"detail": decision.detail, "code": decision.code})
    return {"status": decision.target}


@router.get("/bins/{bin_id}")
def read_bin(bin_id: str, admin: CurrentUser = Depends(require_admin)):
    info = bins.get_bin(bin_id)
    if info is None:
        raise HTTPException(404, "Bin not found")
    return info
