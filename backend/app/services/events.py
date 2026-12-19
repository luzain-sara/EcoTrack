"""Status history, notifications and the audit log."""
import logging

logger = logging.getLogger(__name__)


def add_complaint_history(db, complaint_id, *, old_status=None, new_status=None,
                          note=None, internal=False, changed_by=None, event_type="STATUS_CHANGE"):
    db.table("complaint_history").insert({
        "complaint_id": complaint_id, "event_type": event_type,
        "old_status": old_status, "new_status": new_status,
        "note": note, "is_internal": internal, "changed_by": changed_by,
    }).execute()


def add_incident_history(db, incident_id, *, old_status=None, new_status=None,
                         note=None, internal=True, changed_by=None):
    db.table("incident_history").insert({
        "incident_id": incident_id, "old_status": old_status, "new_status": new_status,
        "note": note, "is_internal": internal, "changed_by": changed_by,
    }).execute()


def notify(db, user_id, title, message, link=None):
    """A failed notification must not undo the action that caused it."""
    try:
        db.table("notifications").insert(
            {"user_id": user_id, "title": title, "message": message, "link": link}
        ).execute()
    except Exception:
        logger.exception("Could not create notification for user %s", user_id)


def audit(db, actor_id, action, entity_type, entity_id=None, details=None):
    db.table("audit_logs").insert({
        "actor_id": actor_id, "action": action, "entity_type": entity_type,
        "entity_id": entity_id, "details": details or {},
    }).execute()
