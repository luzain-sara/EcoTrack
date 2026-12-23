"""The dispatch workflow of one complaint: recommend -> approve, and cancel when it is withdrawn.

Rules this module enforces (each has a test in tests/test_dispatch_flow.py):

RECOMMEND / APPROVE (M3-R1)
  * One collection request per complaint, ever. Member 2's create is idempotent on
    (source, source_id=complaint id), so asking again can never make a second request. We also refuse
    to overwrite a stored request id with a different real one (that would mean a duplicate exists).
  * A recommendation is held with its version and time. Approve sends the truck the officer saw and
    that version; a recommendation that is expired, stale or refused is DISCARDED so it cannot be
    approved by accident. The request id is kept, so asking again reuses the same request.
  * Approve is safe to repeat: Member 2 replays the same truck, and a second click on a complaint that
    is already ASSIGNED is a no-op here.

CANCEL (M3-R3). A complaint with a dispatch request cannot be rejected / marked duplicate until
Member 2 has confirmed the cancel:  claim (PENDING) -> call cancel -> CONFIRMED -> change status.
  * Fail closed: any failure leaves the complaint exactly as it was and tells the officer.
  * PENDING is the durable "we asked and do not know yet" marker. While it (or an unfinished CONFIRMED)
    is set, no other status change is allowed, and collection callbacks are answered 409 (Member 2
    retries them) - so a callback cannot revive a complaint that is being cancelled.
  * Retrying is the same action again; Member 2's cancel is idempotent. `reconcile` reads their
    status to resolve a PENDING marker without guessing.
  * A collection that is already under way cannot be cancelled from here. The complaint's own status can
    lag behind the fleet's (the callback may be late), so before asking for the cancel we READ the fleet
    status (pre-check): EN_ROUTE / ARRIVED -> refuse, call nothing, change nothing. The pre-check is only
    advice for the officer; the truck can move between the read and the cancel, so Member 2's own answer
    (409 REQUEST_IN_PROGRESS, enforced in their transaction) stays authoritative and is handled the same
    way. Fleet administrators cancel an assignment from the fleet dashboard; we never bypass that.

REASSIGNMENT. The fleet team can withdraw a truck after we approved it (assignment cancelled -> the request
returns to OPEN, see API_CONTRACT: "a new approval is still required"). Nothing is pushed to us when that
happens, so `reconcile` detects it by reading the status. An ASSIGNED complaint whose request is awaiting a
truck again (OPEN / PENDING_APPROVAL / NO_TRUCK_AVAILABLE) goes back to VERIFIED with the stale truck and
recommendation cleared; the officer then asks for a fresh recommendation (same request id, so no duplicate)
and approves it. Only ASSIGNED is reverted: once a collection is IN_PROGRESS the agreed contract has no
way back (open question C6), so a mismatch there is reported, never "fixed".
"""
import logging

from fastapi import HTTPException

from app.services import complaints as service
from app.services import dispatch_state, events
from app.services.dispatch import (BUSINESS, BUSINESS_MESSAGES, CONTRACT, DispatchError, interpret_fleet_status,
                                   interpret_follow_ups, interpret_recommendation)

log = logging.getLogger("dispatch.flow")

CANCEL_REASONS = {
    # fixed wording on purpose: the officer's free text is shown to the citizen and is not shared with Member 2
    "REJECTED": "Complaint rejected by the municipal officer",
    "DUPLICATE": "Complaint marked as a duplicate of another complaint",
}


# ------------------------------------------------------------------ small best-effort helpers
def _audit(db, actor_id, action, complaint, details):
    """The audit row of a step that already happened must not undo it."""
    try:
        events.audit(db, actor_id, action, "complaint", complaint["id"], details)
    except Exception:
        log.exception("could not write audit entry %s", action)


def _note(db, complaint, actor_id, text):
    try:
        events.add_complaint_history(db, complaint["id"], internal=True, changed_by=actor_id, event_type="NOTE", note=text)
    except Exception:
        log.exception("could not write history note")


def _problem(code: str, message: str, kind: str = BUSINESS, **kw) -> DispatchError:
    return DispatchError(kind, code, message, **kw)


# ------------------------------------------------------------------ recommend
def obtain_recommendation(db, dispatcher, complaint: dict, actor_id: str, *, refresh: bool) -> None:
    """Ask Member 2 for a recommendation (idempotent) and store the answer. Raises DispatchError."""
    if complaint.get("dispatch_cancel_status"):
        raise HTTPException(409, "A cancellation with the dispatch service is unfinished for this complaint. Finish or check it first.")
    result = dispatcher.request_recommendation({
        "source": "CITIZEN_COMPLAINT",
        "source_id": complaint["id"],
        "reference": complaint["tracking_id"],
        "latitude": complaint["latitude"],
        "longitude": complaint["longitude"],
        "category": complaint["category"],
        "priority": complaint["priority"],
    })
    interpreted = interpret_recommendation(result)
    request_id, stored = interpreted["request_id"], complaint.get("dispatch_request_id")
    if stored and stored != request_id and not stored.startswith("MOCK-"):
        # Member 2 promises a stable id per complaint. A different one means a SECOND request exists.
        _audit(db, actor_id, "DISPATCH_REQUEST_ID_CHANGED", complaint, {"stored": stored, "returned": request_id})
        raise _problem("DISPATCH_REQUEST_ID_CHANGED", "The dispatch service answered with a different request number than before for this "
                       "complaint, so a second collection request may exist. Nothing was changed. Contact the fleet team.", CONTRACT)

    truck = interpreted["truck"]
    if truck:
        truck = {**truck, "is_mock": dispatcher.is_mock}
    values = {"dispatch_request_id": request_id,
              "assigned_truck_id": str(truck["truck_id"]) if truck else None,
              "assigned_truck_info": truck}
    guarded = service.has_dispatch_sync_columns(complaint)
    if guarded:
        values["dispatch_meta"] = dispatch_state.new_meta(interpreted)
    query = db.table("complaints").update(values).eq("id", complaint["id"]).eq("status", "VERIFIED")
    if guarded:
        query = query.is_("dispatch_cancel_status", "null")
    if not query.execute().data:
        raise HTTPException(409, "This complaint changed while the dispatch service was being asked. Reload and try again.")

    outcome = interpreted["outcome"]
    note = (f"Dispatch requested ({request_id})" if outcome == "RECOMMENDED"
            else f"Dispatch requested ({request_id}): {interpreted['message']}")
    if refresh:
        note = note.replace("Dispatch requested", "Fresh dispatch recommendation requested", 1)
    events.add_complaint_history(db, complaint["id"], internal=True, changed_by=actor_id, event_type="NOTE", note=note)
    events.audit(db, actor_id, "DISPATCH_REQUESTED", "complaint", complaint["id"],
                 {"request_id": request_id, "mock": dispatcher.is_mock, "outcome": outcome, "refresh": refresh,
                  "version": interpreted["version"]})


# ------------------------------------------------------------------ approve
def _discard_recommendation(db, complaint: dict, actor_id: str, outcome: str, message: str) -> None:
    """Forget the truck we hold so it cannot be approved. Keeps the request id (asking again reuses it)."""
    values = {"assigned_truck_id": None, "assigned_truck_info": None}
    guarded = service.has_dispatch_sync_columns(complaint)
    if guarded:
        values["dispatch_meta"] = dispatch_state.invalidated_meta(complaint.get("dispatch_meta"), outcome, message)
    db.table("complaints").update(values).eq("id", complaint["id"]).eq("status", "VERIFIED").execute()
    _note(db, complaint, actor_id, f"Truck recommendation discarded: {message}")


def approve(db, dispatcher, complaint: dict, actor_id: str) -> None:
    """Approve the stored recommendation. Raises DispatchError / HTTPException; changes nothing on failure."""
    if not complaint.get("dispatch_request_id"):
        raise HTTPException(409, "Request a truck recommendation first")
    if complaint["status"] == "ASSIGNED":
        return                                              # repeated click / retry: already done
    service.ensure_can_move(complaint, "ASSIGNED")
    if complaint.get("dispatch_cancel_status"):
        raise HTTPException(409, "A cancellation with the dispatch service is unfinished for this complaint, so it cannot be approved.")
    if not complaint.get("assigned_truck_info"):
        raise HTTPException(409, "The dispatch service has not recommended a truck for this request")

    meta = complaint.get("dispatch_meta")
    if dispatch_state.is_expired(meta):
        age = int((dispatch_state.utc_now() - dispatch_state.parse_time(meta["recommended_at"])).total_seconds() // 60)
        message = f"This truck recommendation is {age} minutes old and has expired. Request a new recommendation before approving."
        _discard_recommendation(db, complaint, actor_id, "EXPIRED", message)
        raise _problem("RECOMMENDATION_EXPIRED", message)

    request_id = complaint["dispatch_request_id"]
    try:
        dispatcher.approve(request_id, truck_id=complaint.get("assigned_truck_id"),
                           recommendation_version=(meta or {}).get("recommendation_version"))
    except DispatchError as error:
        _audit(db, actor_id, "DISPATCH_APPROVE_FAILED", complaint,
               {"request_id": request_id, "code": error.code, "kind": error.kind,
                "upstream_status": error.upstream_status, "outcome_uncertain": error.uncertain})
        if error.invalidates_recommendation:
            _discard_recommendation(db, complaint, actor_id, "INVALIDATED", error.message)
        raise

    try:
        service.change_status(db, complaint, "ASSIGNED", actor_id=actor_id, extra={"assigned_at": service.now_iso()})
    except HTTPException:
        if service.get_or_404(db, complaint["id"])["status"] == "ASSIGNED":
            return                                          # a concurrent click finished it: same result
        raise
    events.audit(db, actor_id, "DISPATCH_APPROVED", "complaint", complaint["id"], {"request_id": request_id})


# ------------------------------------------------------------------ cancel
def _in_progress_error(info: dict | None = None) -> DispatchError:
    status = (info or {}).get("assignment_status") or (info or {}).get("request_status")
    return DispatchError(BUSINESS, "REQUEST_IN_PROGRESS", BUSINESS_MESSAGES["REQUEST_IN_PROGRESS"], upstream_status=409,
                         extra={"status": status} if status else {})


def precheck_cancellation(db, dispatcher, complaint: dict, actor_id: str, decision: str) -> dict | None:
    """Read the fleet's status BEFORE asking for a cancel. Refuses (nothing changed, nothing called) while the
    truck is EN_ROUTE / ARRIVED. A failed read fails closed like a failed cancel. Advice only: see the module doc."""
    request_id = complaint["dispatch_request_id"]
    try:
        info = interpret_fleet_status(dispatcher.get_status(request_id))
    except DispatchError as error:
        if error.code == "REQUEST_NOT_FOUND" and request_id.startswith("MOCK-"):
            return None                                     # a sample request from before Member 2 was connected
        _audit(db, actor_id, "DISPATCH_CANCEL_PRECHECK", complaint,
               {"request_id": request_id, "decision": decision, "outcome": "FAILED", "code": error.code,
                "kind": error.kind, "upstream_status": error.upstream_status})
        _note(db, complaint, actor_id, f"Cancelling dispatch request {request_id} was not attempted: the fleet status could not be "
                                       f"read ({error.code}). The complaint is unchanged.")
        raise
    if info["underway"]:
        if complaint.get("dispatch_cancel_status") == "PENDING":
            # an earlier attempt was left unconfirmed; a truck that is under way proves it did NOT take effect.
            # Leaving the marker would block the collection reports this complaint is about to receive.
            db.table("complaints").update({"dispatch_cancel_status": None, "dispatch_cancel_error": None}
                                          ).eq("id", complaint["id"]).eq("status", complaint["status"]).execute()
        _audit(db, actor_id, "DISPATCH_CANCEL_REFUSED", complaint,
               {"request_id": request_id, "decision": decision, "source": "precheck", "request_status": info["request_status"],
                "assignment_status": info["assignment_status"]})
        _note(db, complaint, actor_id, f"Cancelling dispatch request {request_id} was refused before it was sent: the fleet shows the "
                                       "collection under way. The complaint is unchanged.")
        raise _in_progress_error(info)
    return info


# ------------------------------------------------------------------ cancel
def cancel_upstream(db, dispatcher, complaint: dict, actor_id: str, decision: str) -> None:
    """Have Member 2 cancel this complaint's request. Returns only when it is confirmed (or there is
    nothing to cancel). Raises DispatchError otherwise, leaving the complaint's status untouched."""
    request_id = complaint.get("dispatch_request_id")
    if not request_id:
        return
    if not service.has_dispatch_sync_columns(complaint):
        raise HTTPException(503, "Rejecting a complaint that was sent for collection needs database migration "
                                 "005_member3_dispatch_sync.sql, which has not been applied yet. Nothing was changed.")
    if complaint.get("dispatch_cancel_status") == "CONFIRMED":
        return                                              # confirmed earlier; only the status change is left

    precheck_cancellation(db, dispatcher, complaint, actor_id, decision)

    attempt = (complaint.get("dispatch_cancel_attempts") or 0) + 1
    claimed = (db.table("complaints").update({"dispatch_cancel_status": "PENDING", "dispatch_cancel_attempts": attempt,
                             "dispatch_cancel_error": None})
               .eq("id", complaint["id"]).eq("status", complaint["status"]).execute().data)
    if not claimed:
        raise HTTPException(409, "This complaint was just changed by someone else. Reload and try again.")

    try:
        result = dispatcher.cancel(request_id, CANCEL_REASONS[decision])
    except DispatchError as error:
        if error.code == "REQUEST_NOT_FOUND" and request_id.startswith("MOCK-"):
            result = {"released_kg": 0, "mock_leftover": True}      # a sample request from before Member 2 was connected
        else:
            # Uncertain (it may have been applied) keeps the PENDING marker. A definite refusal releases it.
            db.table("complaints").update(
                {"dispatch_cancel_status": "PENDING", "dispatch_cancel_error": error.code} if error.uncertain
                else {"dispatch_cancel_status": None, "dispatch_cancel_error": None}
            ).eq("id", complaint["id"]).execute()
            refused = error.kind == BUSINESS and error.code == "REQUEST_IN_PROGRESS"
            _audit(db, actor_id, "DISPATCH_CANCEL_ATTEMPT", complaint,
                   {"request_id": request_id, "attempt": attempt, "decision": decision,
                    "outcome": "UNCERTAIN" if error.uncertain else ("REFUSED" if refused else "FAILED"), "code": error.code,
                    "kind": error.kind, "upstream_status": error.upstream_status})
            _note(db, complaint, actor_id, (
                f"Cancelling dispatch request {request_id} was refused by the fleet service: the collection is already under way. "
                "The complaint is unchanged." if refused else
                f"Cancelling dispatch request {request_id} was not confirmed ({error.code}); the complaint is unchanged."
                + (" The fleet service may have cancelled it: use Check fleet status." if error.uncertain else "")))
            raise

    released = result.get("released_kg") if isinstance(result.get("released_kg"), (int, float)) else None
    confirmed = (db.table("complaints").update({"dispatch_cancel_status": "CONFIRMED", "dispatch_cancel_error": None,
                               "dispatch_cancelled_at": service.now_iso()})
                 .eq("id", complaint["id"]).eq("status", complaint["status"]).execute().data)
    if not confirmed:
        raise HTTPException(409, "This complaint was just changed by someone else. Reload and try again.")
    _audit(db, actor_id, "DISPATCH_CANCEL_ATTEMPT", complaint,
           {"request_id": request_id, "attempt": attempt, "decision": decision, "outcome": "CONFIRMED",
            "released_kg": released})
    _note(db, complaint, actor_id, f"Dispatch request {request_id} cancelled with the fleet service"
          + (f" (released {released:g} kg)" if released else ""))


# ------------------------------------------------------------------ reconcile
REASSIGNED_CITIZEN_NOTE = "The truck first arranged for this collection has been replaced. A new truck is being arranged."
REPLACED_OFFICER_MESSAGE = ("The fleet team replaced the truck that was assigned to this request with another one. "
                            "The complaint is back to Verified and the old truck was cleared. "
                            "Request a recommendation (it shows the truck the fleet assigned), then approve it; repeating it is safe.")
REASSIGNED_OFFICER_MESSAGE = ("The fleet team withdrew the truck that was assigned to this request, so it is waiting for a new truck. "
                              "The complaint is back to Verified and the old truck and recommendation were cleared. "
                              "Request a new truck recommendation, then approve it.")


def withdraw_assignment(db, complaint: dict, actor_id: str, info: dict, replaced: bool = False) -> bool:
    """ASSIGNED -> VERIFIED after the fleet took the truck back. All-or-nothing conditional update: if the complaint
    changed meanwhile (a callback moved it on, someone started a cancellation) nothing is touched and False is
    returned. The request id is KEPT, so asking again reuses the same fleet request (no duplicate).
    `replaced`: the request is still ASSIGNED upstream but to another truck (the officer swapped it between our checks).
    Not reachable through the public status table on purpose: officers cannot move an assigned complaint back."""
    request_id, previous_truck = complaint["dispatch_request_id"], complaint.get("assigned_truck_id")
    values = {"status": "VERIFIED", "assigned_truck_id": None, "assigned_truck_info": None, "assigned_at": None,
              "dispatch_meta": dispatch_state.reassigned_meta(complaint.get("dispatch_meta"),
                                                              REPLACED_OFFICER_MESSAGE if replaced else REASSIGNED_OFFICER_MESSAGE, previous_truck)}
    changed = (db.table("complaints").update(values).eq("id", complaint["id"]).eq("status", "ASSIGNED")
               .eq("dispatch_request_id", request_id).is_("dispatch_cancel_status", "null").execute().data)
    if not changed:
        return False
    for step in (
        lambda: events.add_complaint_history(db, complaint["id"], old_status="ASSIGNED", new_status="VERIFIED",
                                             note=REASSIGNED_CITIZEN_NOTE, changed_by=actor_id),
        lambda: events.notify(db, complaint["citizen_id"], "Truck being reassigned",
                              f"Complaint {complaint['tracking_id']}: {REASSIGNED_CITIZEN_NOTE}", f"/complaints/{complaint['id']}"),
        lambda: _note(db, complaint, actor_id,
                      (f"The fleet service now has truck {info['truck_id']} on request {request_id}; truck {previous_truck or 'unknown'} is no longer assigned." if replaced else
                       f"The fleet service returned request {request_id} to {info['request_status']}; truck {previous_truck or 'unknown'} is no longer assigned.")),
    ):
        try:
            step()
        except Exception:
            log.exception("could not write a record of the reassignment")      # the update above already happened
    _audit(db, actor_id, "DISPATCH_ASSIGNMENT_WITHDRAWN", complaint,
           {"request_id": request_id, "upstream_status": info["request_status"], "assignment_status": info["assignment_status"],
            "previous_truck_id": previous_truck, "fleet_truck_id": info["truck_id"], "cancelled_at": info["cancelled_at"]})
    return True


def _collected_report(status: str, left: dict) -> dict:
    """What "Check fleet status" tells an officer when the fleet says COLLECTED but the complaint is not resolved. The leftover counts decide
    whether that is a partial collection (see services/collection_reconcile.py) or a report that simply has not arrived. A count that is
    missing is never read as "nothing left"."""
    stuck = " The complaint is still Verified because no collection report has been applied yet; the fleet team's collection report moves it to In progress." if status == "VERIFIED" else ""
    if not left["known"]:
        return {"consistent": False, "message": "The fleet service says the waste was collected, but it did not say whether any leftover work remains, "
                "so the complaint cannot be resolved from here. Ask the fleet team to resend the collection report."}
    if left["open"]:
        n = left["open"]
        return {"consistent": status != "VERIFIED", "message": f"The fleet service collected part of the waste and {n} follow-up request{'s' if n != 1 else ''} for the rest "
                f"{'are' if n != 1 else 'is'} still open. The complaint resolves automatically when all of it is collected.{stuck}"}
    if left["cancelled"]:
        n = left["cancelled"]
        return {"consistent": False, "message": f"The fleet service collected part of the waste, but {n} follow-up request{'s' if n != 1 else ''} for the rest "
                f"{'were' if n != 1 else 'was'} cancelled, so it will not collect all of it. The complaint will not resolve by itself: decide whether to resolve it "
                f"or ask the fleet team.{stuck}"}
    return {"consistent": False, "message": "The fleet service says the waste was collected, but the complaint is not resolved. "
            "Ask the fleet team to resend the collection report."}


def reconcile(db, dispatcher, complaint: dict, actor_id: str) -> dict:
    """Compare with Member 2's own record: settle a PENDING cancellation and detect a withdrawn truck.
    Returns a small report. Changes a complaint only in the two ways described in the module doc."""
    request_id = complaint.get("dispatch_request_id")
    if not request_id:
        raise HTTPException(409, "This complaint was never sent to the dispatch service")
    if not service.has_dispatch_sync_columns(complaint):
        raise HTTPException(503, "Checking the fleet status needs database migration 005_member3_dispatch_sync.sql.")
    body = dispatcher.get_status(request_id)
    info, left = interpret_fleet_status(body), interpret_follow_ups(body)
    upstream = info["request_status"]
    marker, status = complaint.get("dispatch_cancel_status"), complaint["status"]
    report = {"upstream_status": upstream, "assignment_status": info["assignment_status"], "consistent": True,
              "reassigned": False, "message": "The fleet service and this complaint agree."}

    if upstream == "CANCELLED":
        if marker == "PENDING":
            db.table("complaints").update({"dispatch_cancel_status": "CONFIRMED", "dispatch_cancel_error": None,
                          "dispatch_cancelled_at": service.now_iso()}).eq("id", complaint["id"]).eq("status", status).execute()
            report["message"] = "The fleet service confirms the request is cancelled. Press Reject (or Mark duplicate) again to finish."
        elif marker is None and status in {"VERIFIED", "ASSIGNED", "IN_PROGRESS"}:
            report |= {"consistent": False, "message": f"The fleet service shows this request as cancelled but the complaint is still {status.replace('_', ' ').title()}. "
                       "Ask the fleet team why, then reject or resolve the complaint."}
    else:
        if marker == "PENDING":
            db.table("complaints").update({"dispatch_cancel_status": None, "dispatch_cancel_error": None}).eq("id", complaint["id"]).eq("status", status).execute()
            marker = None
            report["message"] = (f"The fleet service shows the request as {upstream or 'unknown'}, so the cancellation did not take effect. "
                                 "You can try to reject or mark duplicate again.")
        if upstream == "COLLECTED" and status in {"VERIFIED", "ASSIGNED", "IN_PROGRESS"}:
            report |= _collected_report(status, left)
        elif info["awaiting"] and status == "ASSIGNED" and marker is None and not dispatcher.is_mock:
            # (the built-in sample client is stateless: it must never be read as "the fleet took the truck back")
            if withdraw_assignment(db, complaint, actor_id, info):
                report |= {"consistent": True, "reassigned": True, "message": REASSIGNED_OFFICER_MESSAGE}
            else:
                report |= {"consistent": False, "message": "The complaint was changed by someone else while it was being checked. Reload and check again."}
        elif (upstream == "ASSIGNED" and status == "ASSIGNED" and marker is None and not dispatcher.is_mock
              and info["truck_id"] and complaint.get("assigned_truck_id")
              and str(info["truck_id"]).upper() != str(complaint["assigned_truck_id"]).upper()):
            # the officer swapped the truck between two checks: the request never looked "waiting" to us
            if withdraw_assignment(db, complaint, actor_id, info, replaced=True):
                report |= {"consistent": True, "reassigned": True, "message": REPLACED_OFFICER_MESSAGE}
            else:
                report |= {"consistent": False, "message": "The complaint was changed by someone else while it was being checked. Reload and check again."}
        elif info["awaiting"] and status == "IN_PROGRESS" and not dispatcher.is_mock:
            report |= {"consistent": False, "message": "The complaint is marked in progress, but the fleet service shows the request as waiting for a truck "
                       f"({upstream.replace('_', ' ').lower()}). Ask the fleet team what happened; this page does not change a collection that was started."}
        elif upstream in {"ASSIGNED", "IN_PROGRESS"} and status == "VERIFIED":
            report |= {"consistent": False, "message": f"The fleet service shows this request as {upstream.replace('_', ' ').lower()}, but you have not approved it here. "
                       "Press the request button for a recommendation (it shows the truck the fleet assigned), then Approve dispatch to confirm; repeating it is safe."}
    _audit(db, actor_id, "DISPATCH_RECONCILED", complaint,
           {"request_id": request_id, "upstream_status": upstream, "assignment_status": info["assignment_status"],
            "cancel_marker": complaint.get("dispatch_cancel_status"), "consistent": report["consistent"], "reassigned": report["reassigned"]})
    return report
