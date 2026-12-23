"""Citizen complaint endpoints (GET /{id} is also used by admins)."""
import uuid
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile

from app.auth import CurrentUser, get_current_user
from app.config import get_settings
from app.constants import ComplaintCategory, ComplaintStatus
from app.db import get_db
from app.schemas import ComplaintCreated, ComplaintDetail, ComplaintStats, ComplaintSummary
from app.services import events, rate_limit, storage
from app.services import complaints as service

router = APIRouter(prefix="/complaints", tags=["complaints"])


def clean_text(value: str | None, field: str, minimum: int, maximum: int) -> str:
    value = (value or "").strip()
    if not minimum <= len(value) <= maximum:
        raise HTTPException(422, f"{field} must be between {minimum} and {maximum} characters")
    return value


@router.post("", status_code=201, response_model=ComplaintCreated)
def create_complaint(
    category: ComplaintCategory = Form(...),
    description: str = Form(...),
    address: str = Form(...),
    latitude: float = Form(..., ge=-90, le=90),
    longitude: float = Form(..., ge=-180, le=180),
    area: str | None = Form(None, max_length=120),
    bin_id: str | None = Form(None, max_length=40),
    image: UploadFile | None = File(None),
    user: CurrentUser = Depends(get_current_user),
    db=Depends(get_db),
):
    description = clean_text(description, "Description", 10, 2000)
    address = clean_text(address, "Address", 3, 300)
    picture = storage.read_image(image)  # validate before writing anything

    recent = (db.table("complaints").select("id", count="exact")
              .eq("citizen_id", user.id).gte("created_at", service.one_hour_ago())
              .limit(1).execute())
    if (recent.count or 0) >= get_settings().complaints_per_hour:
        raise HTTPException(429, "Too many complaints in the last hour. Please try again later.")

    complaint_id = str(uuid.uuid4())
    image_path = None
    if picture:
        image_path = storage.upload_image(db, storage.COMPLAINT_BUCKET, f"{user.id}/{complaint_id}", picture)

    try:
        row = db.table("complaints").insert({
            "id": complaint_id,
            "citizen_id": user.id,
            "category": category,
            "description": description,
            "address": address,
            "area": (area or "").strip() or None,
            "latitude": latitude,
            "longitude": longitude,
            "bin_id": (bin_id or "").strip().upper() or None,
            "priority": "HIGH" if category == "HAZARDOUS_WASTE" else "MEDIUM",
        }).execute().data[0]
    except Exception:
        if image_path:
            storage.remove_image(db, storage.COMPLAINT_BUCKET, image_path)
        raise

    # The check above and this insert are not one step: requests that arrive together can all pass it. Re-count now that the row exists and, if the
    # limit has been passed, take this row back before anything else refers to it (app/services/rate_limit.py explains why this is sufficient).
    if (rate_limit.exceeded_after_insert(db, "complaints", "citizen_id", user.id, get_settings().complaints_per_hour)
            and rate_limit.withdraw(db, "complaints", complaint_id)):
        if image_path:
            storage.remove_image(db, storage.COMPLAINT_BUCKET, image_path)
        raise HTTPException(429, "Too many complaints in the last hour. Please try again later.")

    if image_path:
        db.table("complaint_images").insert(
            {"complaint_id": complaint_id, "storage_path": image_path, "uploaded_by": user.id}
        ).execute()
    events.add_complaint_history(db, complaint_id, new_status="SUBMITTED", changed_by=user.id)
    events.notify(db, user.id, "Complaint submitted",
                  f"Your complaint {row['tracking_id']} has been received.",
                  f"/complaints/{complaint_id}")
    return row


@router.get("/my", response_model=list[ComplaintSummary])
def my_complaints(status: ComplaintStatus | None = None,
                  user: CurrentUser = Depends(get_current_user), db=Depends(get_db)):
    query = db.table("complaints").select("*").eq("citizen_id", user.id)
    if status:
        query = query.eq("status", status)
    return query.order("created_at", desc=True).limit(200).execute().data


@router.get("/my/stats", response_model=ComplaintStats)
def my_stats(user: CurrentUser = Depends(get_current_user), db=Depends(get_db)):
    rows = db.table("complaints").select("status").eq("citizen_id", user.id).execute().data
    statuses = [row["status"] for row in rows]
    return {
        "total": len(statuses),
        "pending": statuses.count("SUBMITTED"),
        "under_review": statuses.count("UNDER_REVIEW"),
        "in_progress": sum(s in {"VERIFIED", "ASSIGNED", "IN_PROGRESS"} for s in statuses),
        "resolved": statuses.count("RESOLVED"),
        "closed_without_action": sum(s in {"REJECTED", "DUPLICATE"} for s in statuses),
    }


@router.get("/{complaint_id}", response_model=ComplaintDetail)
def read_complaint(complaint_id: UUID, user: CurrentUser = Depends(get_current_user), db=Depends(get_db)):
    complaint = service.get_or_404(db, complaint_id)
    # 404 (not 403) so that nobody can discover which complaint ids exist
    if not user.is_admin and complaint["citizen_id"] != user.id:
        raise HTTPException(404, "Complaint not found")
    return service.build_detail(db, complaint, for_admin=user.is_admin)
