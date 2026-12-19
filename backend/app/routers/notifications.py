from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException

from app.auth import CurrentUser, get_current_user
from app.db import get_db
from app.schemas import NotificationOut, NotificationPage, NotificationUpdate

router = APIRouter(prefix="/notifications", tags=["notifications"])


@router.get("", response_model=NotificationPage)
def list_notifications(unread: bool = False, user: CurrentUser = Depends(get_current_user),
                       db=Depends(get_db)):
    query = db.table("notifications").select("*").eq("user_id", user.id)
    if unread:
        query = query.eq("is_read", False)
    items = query.order("created_at", desc=True).limit(50).execute().data
    count = (db.table("notifications").select("id", count="exact")
             .eq("user_id", user.id).eq("is_read", False).limit(1).execute().count)
    return {"items": items, "unread_count": count or 0}


@router.post("/read-all", status_code=204)
def mark_all_read(user: CurrentUser = Depends(get_current_user), db=Depends(get_db)):
    db.table("notifications").update({"is_read": True}).eq("user_id", user.id).eq("is_read", False).execute()


@router.patch("/{notification_id}", response_model=NotificationOut)
def update_notification(notification_id: UUID, change: NotificationUpdate,
                        user: CurrentUser = Depends(get_current_user), db=Depends(get_db)):
    rows = (db.table("notifications").update({"is_read": change.is_read})
            .eq("id", str(notification_id)).eq("user_id", user.id).execute().data)
    if not rows:
        raise HTTPException(404, "Notification not found")
    return rows[0]
