"""BBMP official endpoints: review, verify and dispatch complaints."""
from datetime import date, timedelta
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from postgrest.exceptions import APIError

from app.auth import CurrentUser, require_admin
from app.constants import ComplaintCategory, ComplaintStatus
from app.db import get_db
from app.schemas import ComplaintDetail, ComplaintPage, ComplaintUpdate, VerifyRequest
from app.services import complaints as service
from app.services import events
from app.services.dispatch import get_dispatch_client

router = APIRouter(tags=["admin: complaints"])


def current_detail(db, complaint_id) -> dict:
    return service.build_detail(db, service.get_or_404(db, complaint_id), for_admin=True)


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
def verify_complaint(complaint_id: UUID, request: VerifyRequest,
                     admin: CurrentUser = Depends(require_admin), db=Depends(get_db)):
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

    service.change_status(db, complaint, request.decision, actor_id=admin.id, note=note, extra=extra)
    events.audit(db, admin.id, f"COMPLAINT_{request.decision}", "complaint", complaint["id"])
    return current_detail(db, complaint_id)


@router.post("/complaints/{complaint_id}/dispatch", response_model=ComplaintDetail)
def request_dispatch(complaint_id: UUID, admin: CurrentUser = Depends(require_admin),
                     db=Depends(get_db), dispatcher=Depends(get_dispatch_client)):
    """Ask Member 2's service which truck it recommends. Nothing is sent to a driver yet."""
    complaint = service.get_or_404(db, complaint_id)
    if complaint["status"] != "VERIFIED":
        raise HTTPException(409, "Only verified complaints can be sent for collection")

    # Ask again if an earlier request came back without a truck
    if not complaint.get("assigned_truck_info"):
        result = dispatcher.request_recommendation({
            "source": "CITIZEN_COMPLAINT",
            "source_id": complaint["id"],
            "reference": complaint["tracking_id"],
            "latitude": complaint["latitude"],
            "longitude": complaint["longitude"],
            "category": complaint["category"],
            "priority": complaint["priority"],
        })
        truck = result.get("recommended_truck")
        if truck:
            truck = {**truck, "is_mock": dispatcher.is_mock}
        db.table("complaints").update({
            "dispatch_request_id": str(result["request_id"]),
            "assigned_truck_id": str(truck.get("truck_id")) if truck else None,
            "assigned_truck_info": truck,
        }).eq("id", complaint["id"]).execute()
        events.add_complaint_history(db, complaint["id"], internal=True, changed_by=admin.id,
                                     event_type="NOTE", note=f"Dispatch requested ({result['request_id']})")
        events.audit(db, admin.id, "DISPATCH_REQUESTED", "complaint", complaint["id"],
                     {"request_id": str(result["request_id"]), "mock": dispatcher.is_mock})
    return current_detail(db, complaint_id)


@router.post("/complaints/{complaint_id}/dispatch/approve", response_model=ComplaintDetail)
def approve_dispatch(complaint_id: UUID, admin: CurrentUser = Depends(require_admin),
                     db=Depends(get_db), dispatcher=Depends(get_dispatch_client)):
    complaint = service.get_or_404(db, complaint_id)
    if not complaint.get("dispatch_request_id"):
        raise HTTPException(409, "Request a truck recommendation first")
    service.ensure_can_move(complaint, "ASSIGNED")
    if not complaint.get("assigned_truck_info"):
        raise HTTPException(409, "The dispatch service has not recommended a truck for this request")

    dispatcher.approve(complaint["dispatch_request_id"])
    service.change_status(db, complaint, "ASSIGNED", actor_id=admin.id,
                          extra={"assigned_at": service.now_iso()})
    events.audit(db, admin.id, "DISPATCH_APPROVED", "complaint", complaint["id"],
                 {"request_id": complaint["dispatch_request_id"]})
    return current_detail(db, complaint_id)
