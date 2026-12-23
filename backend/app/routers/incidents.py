"""Serious incidents. Kept completely apart from garbage complaints: they are
visible only to the reporter and authorised incident officers, and are never
sent to the truck dispatch service. Police referrals are SIMULATED records."""
import uuid
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile

from app.auth import CurrentUser, get_current_user, require_officer
from app.config import get_settings
from app.constants import (INCIDENT_TRANSITIONS, SIMULATION_DISCLAIMER, IncidentCategory,
                           IncidentStatus)
from app.db import get_db
from app.routers.complaints import clean_text
from app.schemas import (IncidentCreated, IncidentDetail, IncidentStatusUpdate, IncidentSummary,
                         ReferralRequest)
from app.services import events, rate_limit, storage
from app.services.complaints import one_hour_ago

router = APIRouter(tags=["incidents"])


def get_or_404(db, incident_id) -> dict:
    rows = db.table("incidents").select("*").eq("id", str(incident_id)).limit(1).execute().data
    if not rows:
        raise HTTPException(404, "Incident not found")
    return rows[0]


def build_detail(db, incident: dict, *, for_officer: bool) -> dict:
    query = db.table("incident_history").select("*").eq("incident_id", incident["id"])
    if not for_officer:
        query = query.eq("is_internal", False)
    detail = {**incident, "history": query.order("created_at").order("id").execute().data}

    rows = db.table("police_referrals").select("*").eq("incident_id", incident["id"]).limit(1).execute().data
    referral = rows[0] if rows else None
    detail["referral_reference"] = referral["reference_number"] if referral else None

    if for_officer:
        rows = (db.table("profiles").select("full_name, phone")
                .eq("id", incident["reporter_id"]).limit(1).execute().data)
        detail["reporter"] = rows[0] if rows else None
        detail["referral"] = {**referral, "disclaimer": SIMULATION_DISCLAIMER} if referral else None
        if incident.get("evidence_path"):
            detail["evidence_url"] = storage.signed_url(db, storage.EVIDENCE_BUCKET,
                                                        incident["evidence_path"])
    return detail


def notify_reporter(db, incident: dict, status: str) -> None:
    # Deliberately says nothing about the content of the report
    events.notify(db, incident["reporter_id"], "Incident report updated",
                  f"Your report {incident['tracking_id']} is now {status.replace('_', ' ').lower()}.",
                  f"/incidents/{incident['id']}")


def move_incident(db, incident: dict, new_status: str) -> None:
    current = incident["status"]
    if new_status not in INCIDENT_TRANSITIONS[current]:
        raise HTTPException(409, f"An incident cannot move from {current} to {new_status}")
    updated = (db.table("incidents").update({"status": new_status})
               .eq("id", incident["id"]).eq("status", current).execute().data)
    if not updated:
        raise HTTPException(409, "This incident was just changed by someone else. Reload and try again.")


@router.post("/incidents", status_code=201, response_model=IncidentCreated)
def report_incident(
    category: IncidentCategory = Form(...),
    description: str = Form(...),
    address: str = Form(...),
    latitude: float = Form(..., ge=-90, le=90),
    longitude: float = Form(..., ge=-180, le=180),
    area: str | None = Form(None, max_length=120),
    immediate_danger: bool = Form(False),
    evidence: UploadFile | None = File(None),
    user: CurrentUser = Depends(get_current_user),
    db=Depends(get_db),
):
    description = clean_text(description, "Description", 10, 2000)
    address = clean_text(address, "Address", 3, 300)
    picture = storage.read_image(evidence)

    recent = (db.table("incidents").select("id", count="exact")
              .eq("reporter_id", user.id).gte("created_at", one_hour_ago()).limit(1).execute())
    if (recent.count or 0) >= get_settings().incidents_per_hour:
        raise HTTPException(429, "Too many reports in the last hour. In an emergency call 112.")

    incident_id = str(uuid.uuid4())
    path = None
    if picture:
        path = storage.upload_image(db, storage.EVIDENCE_BUCKET, f"{user.id}/{incident_id}", picture)
    try:
        row = db.table("incidents").insert({
            "id": incident_id, "reporter_id": user.id, "category": category,
            "description": description, "address": address,
            "area": (area or "").strip() or None,
            "latitude": latitude, "longitude": longitude,
            "immediate_danger": immediate_danger, "evidence_path": path,
        }).execute().data[0]
    except Exception:
        if path:
            storage.remove_image(db, storage.EVIDENCE_BUCKET, path)
        raise

    # Same two-step limit as complaints (see app/services/rate_limit.py): requests that arrive together can all pass the count above, so count again
    # now that this report is stored and withdraw it, before any history or notification refers to it, if the limit has been passed.
    if (rate_limit.exceeded_after_insert(db, "incidents", "reporter_id", user.id, get_settings().incidents_per_hour)
            and rate_limit.withdraw(db, "incidents", incident_id)):
        if path:
            storage.remove_image(db, storage.EVIDENCE_BUCKET, path)
        raise HTTPException(429, "Too many reports in the last hour. In an emergency call 112.")

    events.add_incident_history(db, incident_id, new_status="SUBMITTED", internal=False,
                                changed_by=user.id)
    events.audit(db, user.id, "INCIDENT_SUBMITTED", "incident", incident_id)
    events.notify(db, user.id, "Incident report received",
                  f"Your report {row['tracking_id']} has been received. In immediate danger call 112.",
                  f"/incidents/{incident_id}")
    officers = (db.table("profiles").select("id")
                .eq("role", "admin").eq("is_incident_officer", True).execute().data)
    for officer in officers:
        if officer["id"] != user.id:
            events.notify(db, officer["id"], "New serious incident",
                          f"{row['tracking_id']} is waiting for review.",
                          f"/admin/incidents/{incident_id}")
    return row


@router.get("/incidents/my", response_model=list[IncidentSummary])
def my_incidents(user: CurrentUser = Depends(get_current_user), db=Depends(get_db)):
    return (db.table("incidents").select("*").eq("reporter_id", user.id)
            .order("created_at", desc=True).limit(100).execute().data)


@router.get("/admin/incidents", response_model=list[IncidentSummary])
def list_incidents(status: IncidentStatus | None = None,
                   officer: CurrentUser = Depends(require_officer), db=Depends(get_db)):
    query = db.table("incidents").select("*")
    if status:
        query = query.eq("status", status)
    rows = query.order("created_at", desc=True).limit(200).execute().data
    events.audit(db, officer.id, "INCIDENT_LIST_VIEWED", "incident", details={"count": len(rows)})
    return rows


@router.get("/incidents/{incident_id}", response_model=IncidentDetail)
def read_incident(incident_id: UUID, user: CurrentUser = Depends(get_current_user), db=Depends(get_db)):
    incident = get_or_404(db, incident_id)
    if not user.is_officer and incident["reporter_id"] != user.id:
        raise HTTPException(404, "Incident not found")
    if user.is_officer:
        events.audit(db, user.id, "INCIDENT_VIEWED", "incident", incident["id"])
    return build_detail(db, incident, for_officer=user.is_officer)


@router.patch("/incidents/{incident_id}/status", response_model=IncidentDetail)
def update_incident_status(incident_id: UUID, change: IncidentStatusUpdate,
                           officer: CurrentUser = Depends(require_officer), db=Depends(get_db)):
    incident = get_or_404(db, incident_id)
    if change.status == "REFERRED":
        raise HTTPException(409, "Create a referral to mark an incident as referred")
    move_incident(db, incident, change.status)

    events.add_incident_history(db, incident["id"], old_status=incident["status"],
                                new_status=change.status, note=change.note,
                                internal=not change.note_visible_to_reporter, changed_by=officer.id)
    # The reporter always sees that the status changed, even if the note is private
    if not change.note_visible_to_reporter:
        events.add_incident_history(db, incident["id"], old_status=incident["status"],
                                    new_status=change.status, internal=False, changed_by=officer.id)
    events.audit(db, officer.id, "INCIDENT_STATUS_CHANGED", "incident", incident["id"],
                 {"from": incident["status"], "to": change.status})
    notify_reporter(db, incident, change.status)
    return build_detail(db, get_or_404(db, incident_id), for_officer=True)


@router.post("/incidents/{incident_id}/referral", status_code=201, response_model=IncidentDetail)
def create_referral(incident_id: UUID, referral: ReferralRequest,
                    officer: CurrentUser = Depends(require_officer), db=Depends(get_db)):
    """Records a SIMULATED referral. Nothing is sent to any police system."""
    incident = get_or_404(db, incident_id)
    if incident["status"] != "UNDER_REVIEW":
        raise HTTPException(409, "Review the incident (set it to UNDER_REVIEW) before referring it")
    move_incident(db, incident, "REFERRED")
    try:
        record = db.table("police_referrals").insert({
            "incident_id": incident["id"], "police_station": referral.police_station,
            "summary": referral.summary, "referred_by": officer.id, "is_simulated": True,
        }).execute().data[0]
    except Exception:
        db.table("incidents").update({"status": "UNDER_REVIEW"}).eq("id", incident["id"]).execute()
        raise

    reference = record["reference_number"]
    events.add_incident_history(db, incident["id"], old_status="UNDER_REVIEW", new_status="REFERRED",
                                note=f"Simulated referral {reference} recorded", internal=False,
                                changed_by=officer.id)
    events.audit(db, officer.id, "REFERRAL_CREATED", "referral", record["id"],
                 {"incident_id": incident["id"], "reference": reference, "simulated": True})
    notify_reporter(db, incident, "REFERRED")
    return build_detail(db, get_or_404(db, incident_id), for_officer=True)


@router.get("/incidents/{incident_id}/summary")
def incident_summary(incident_id: UUID, officer: CurrentUser = Depends(require_officer),
                     db=Depends(get_db)):
    """Exportable summary an officer can print or hand over manually."""
    incident = get_or_404(db, incident_id)
    detail = build_detail(db, incident, for_officer=True)
    events.audit(db, officer.id, "INCIDENT_SUMMARY_EXPORTED", "incident", incident["id"])
    referral = detail["referral"]
    reporter = detail["reporter"] or {}
    lines = [
        "SMARTWASTE - SERIOUS INCIDENT SUMMARY (PROTOTYPE)",
        SIMULATION_DISCLAIMER, "",
        f"Incident ID : {incident['tracking_id']}",
        f"Category    : {incident['category']}",
        f"Status      : {incident['status']}",
        f"Reported at : {incident['created_at']}",
        f"Danger now  : {'YES' if incident['immediate_danger'] else 'No'}",
        f"Address     : {incident['address']} {incident.get('area') or ''}".rstrip(),
        f"Coordinates : {incident['latitude']}, {incident['longitude']}",
        f"Reporter    : {reporter.get('full_name') or '-'} {reporter.get('phone') or ''}".rstrip(),
        "", "Description:", incident["description"], "",
    ]
    if referral:
        lines += [f"SIMULATED referral reference : {referral['reference_number']}",
                  f"Police station (recorded)    : {referral['police_station']}",
                  "Officer summary:", referral["summary"]]
    return {"filename": f"{incident['tracking_id']}-summary.txt", "content": "\n".join(lines)}
