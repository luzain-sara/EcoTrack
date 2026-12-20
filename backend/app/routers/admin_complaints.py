"""BBMP official endpoints: review, verify and dispatch complaints."""
from datetime import date, timedelta
from functools import wraps
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse
from postgrest.exceptions import APIError

from app.auth import CurrentUser, require_admin
from app.constants import ComplaintCategory, ComplaintStatus
from app.db import get_db
from app.schemas import ComplaintDetail, ComplaintPage, ComplaintUpdate, VerifyRequest
from app.services import complaints as service
from app.services import dispatch_flow, events
from app.services.dispatch import DispatchError, get_dispatch_client

router = APIRouter(tags=["admin: complaints"])


def current_detail(db, complaint_id) -> dict:
    return service.build_detail(db, service.get_or_404(db, complaint_id), for_admin=True)


def reports_dispatch_errors(route):
    """A failed call to Member 2 becomes {"detail", "code", "kind", "retryable", "outcome_uncertain"}
    with the right status (409 business refusal, 502 failure, 504 no answer) instead of a generic 502."""
    @wraps(route)
    def wrapper(*args, **kwargs):
        try:
            return route(*args, **kwargs)
        except DispatchError as error:
            return JSONResponse(status_code=error.http_status, content=error.body())
    return wrapper


@router.get("/admin/complaints", response_model=ComplaintPage)
def list_complaints(
    status: ComplaintStatus | None = None,
    category: ComplaintCategory | None = None,
    area: str | None = Query(None, max_length=120),
    from_date: date | None = Query(None, alias="from"),
    to_date: date | None = Query(None, alias="to"),
    limit: int = Query(25, ge=1, le=100),
    offset: int = Query(0, ge=0),
    admin: CurrentUser = Depends(require_admin),
    db=Depends(get_db),
):
    query = db.table("complaints").select("*, citizen:profiles!citizen_id(full_name, phone)", count="exact")
    if status:
        query = query.eq("status", status)
    if category:
        query = query.eq("category", category)
    if area and area.strip():
        query = query.ilike("area", f"%{area.strip()}%")
    # the dates mean Indian calendar days
    if from_date:
        query = query.gte("created_at", f"{from_date.isoformat()}T00:00:00+05:30")
    if to_date:
        query = query.lt("created_at", f"{(to_date + timedelta(days=1)).isoformat()}T00:00:00+05:30")
    try:
        result = query.order("created_at", desc=True).range(offset, offset + limit - 1).execute()
    except APIError as error:
        if error.code == "PGRST103":  # offset is past the last row
            return {"items": [], "total": 0}
        raise
    return {"items": result.data, "total": result.count or 0}


@router.patch("/complaints/{complaint_id}", response_model=ComplaintDetail)
def update_complaint(complaint_id: UUID, changes: ComplaintUpdate,
                     admin: CurrentUser = Depends(require_admin), db=Depends(get_db)):
    complaint = service.get_or_404(db, complaint_id)

    # Check the status change first so a rejected request changes nothing
    if changes.status:
        if changes.status in {"VERIFIED", "REJECTED", "DUPLICATE"}:
            raise HTTPException(422, "Use the verify endpoint to verify, reject or mark duplicate")
        if changes.status == "ASSIGNED":
            raise HTTPException(409, "A complaint is assigned only by approving a dispatch")
        service.ensure_can_move(complaint, changes.status)

    fields = {}
    if changes.priority:
        fields["priority"] = changes.priority
    if changes.bin_id is not None:
        fields["bin_id"] = changes.bin_id.upper() or None
    if changes.resolution_notes is not None:
        fields["resolution_notes"] = changes.resolution_notes
    if fields:
        db.table("complaints").update(fields).eq("id", complaint["id"]).execute()

    if changes.internal_note:
        events.add_complaint_history(db, complaint["id"], note=changes.internal_note,
                                     internal=True, changed_by=admin.id, event_type="NOTE")
    if changes.status:
        note = changes.resolution_notes if changes.status == "RESOLVED" else None
        service.change_status(db, complaint, changes.status, actor_id=admin.id, note=note)

    events.audit(db, admin.id, "COMPLAINT_UPDATED", "complaint", complaint["id"],
                 changes.model_dump(exclude_none=True, exclude={"internal_note"}))
    return current_detail(db, complaint_id)


@router.post("/complaints/{complaint_id}/verify", response_model=ComplaintDetail)
@reports_dispatch_errors
def verify_complaint(complaint_id: UUID, request: VerifyRequest,
                     admin: CurrentUser = Depends(require_admin), db=Depends(get_db),
                     dispatcher=Depends(get_dispatch_client)):
    complaint = service.get_or_404(db, complaint_id)
    extra, note = {}, request.note

    if request.decision == "REJECTED":
        extra["rejection_reason"] = request.note
    elif request.decision == "DUPLICATE":
        rows = (db.table("complaints").select("id, tracking_id")
                .eq("tracking_id", request.duplicate_of.upper()).limit(1).execute().data)
        if not rows:
            raise HTTPException(422, f"No complaint with tracking ID {request.duplicate_of}")
        if rows[0]["id"] == complaint["id"]:
            raise HTTPException(422, "A complaint cannot be a duplicate of itself")
        extra["duplicate_of"] = rows[0]["id"]
        note = request.note or f"Already reported as {rows[0]['tracking_id']}"

    if request.decision in {"REJECTED", "DUPLICATE"}:
        # Check the move first, so an impossible one (e.g. IN_PROGRESS) never reaches Member 2 ...
        service.ensure_can_move(complaint, request.decision)
        # ... then make the fleet service cancel and release the truck. Fails closed: if it is not
        # confirmed the complaint stays exactly as it is and the official is told (M3-R3).
        dispatch_flow.cancel_upstream(db, dispatcher, complaint, admin.id, request.decision)
    service.change_status(db, complaint, request.decision, actor_id=admin.id, note=note, extra=extra,
                          during_cancellation=request.decision in {"REJECTED", "DUPLICATE"})
    events.audit(db, admin.id, f"COMPLAINT_{request.decision}", "complaint", complaint["id"])
    return current_detail(db, complaint_id)


@router.post("/complaints/{complaint_id}/dispatch", response_model=ComplaintDetail)
@reports_dispatch_errors
def request_dispatch(complaint_id: UUID, admin: CurrentUser = Depends(require_admin),
                     db=Depends(get_db), dispatcher=Depends(get_dispatch_client)):
    """Ask Member 2's service which truck it recommends. Nothing is sent to a driver yet."""
    complaint = service.get_or_404(db, complaint_id)
    if complaint["status"] != "VERIFIED":
        raise HTTPException(409, "Only verified complaints can be sent for collection")

    # Ask again only if there is no truck yet (an earlier answer had none). To replace a truck that
    # is already shown, use /dispatch/refresh.
    if not complaint.get("assigned_truck_info"):
        dispatch_flow.obtain_recommendation(db, dispatcher, complaint, admin.id, refresh=False)
    return current_detail(db, complaint_id)


@router.post("/complaints/{complaint_id}/dispatch/refresh", response_model=ComplaintDetail)
@reports_dispatch_errors
def refresh_dispatch(complaint_id: UUID, admin: CurrentUser = Depends(require_admin),
                     db=Depends(get_db), dispatcher=Depends(get_dispatch_client)):
    """A fresh recommendation, e.g. after the old one expired or was refused. Member 2's create is
    idempotent per complaint, so this can never create a second collection request."""
    complaint = service.get_or_404(db, complaint_id)
    if complaint["status"] != "VERIFIED":
        raise HTTPException(409, "Only verified complaints can be sent for collection")
    dispatch_flow.obtain_recommendation(db, dispatcher, complaint, admin.id, refresh=True)
    return current_detail(db, complaint_id)


@router.post("/complaints/{complaint_id}/dispatch/approve", response_model=ComplaintDetail)
@reports_dispatch_errors
def approve_dispatch(complaint_id: UUID, admin: CurrentUser = Depends(require_admin),
                     db=Depends(get_db), dispatcher=Depends(get_dispatch_client)):
    complaint = service.get_or_404(db, complaint_id)
    dispatch_flow.approve(db, dispatcher, complaint, admin.id)
    return current_detail(db, complaint_id)


@router.post("/complaints/{complaint_id}/dispatch/reconcile", response_model=ComplaintDetail)
@reports_dispatch_errors
def reconcile_dispatch(complaint_id: UUID, admin: CurrentUser = Depends(require_admin),
                       db=Depends(get_db), dispatcher=Depends(get_dispatch_client)):
    """Compare this complaint with the fleet service's own record; settles an unconfirmed cancellation."""
    complaint = service.get_or_404(db, complaint_id)
    report = dispatch_flow.reconcile(db, dispatcher, complaint, admin.id)
    detail = current_detail(db, complaint_id)
    if detail.get("dispatch") is not None:
        detail["dispatch"]["reconciliation"] = report
    return detail
