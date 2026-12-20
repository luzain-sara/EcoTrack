"""Receiver-side reconciliation of a collection report that reaches a complaint that is back in VERIFIED.

THE PROBLEM. The fleet team can withdraw a truck after we approved it; the complaint then goes back from ASSIGNED to
VERIFIED (dispatch_flow.withdraw_assignment) while the SAME fleet request lives on. A fleet officer may then assign
another truck from the fleet dashboard (allowed after a cancelled assignment) and the driver may finish the job before
anyone here adopts the new truck. The fleet service then reports IN_PROGRESS / COLLECTED for a complaint that, by our
own rules, "has no approved truck": the callback was answered 409, retried, and finally parked, and the complaint could
not resolve (VERIFIED -> RESOLVED is not a legal move) nor get a second request (the first one is already collected).

THE FIX, in one rule: a report for a VERIFIED complaint is accepted only when the fleet service ITSELF confirms it, and
is then applied as the ordinary chain VERIFIED -> ASSIGNED -> IN_PROGRESS [-> RESOLVED] with the existing validation,
history rows and notifications. Nothing new is allowed in COMPLAINT_TRANSITIONS: VERIFIED -> RESOLVED stays illegal.

"The fleet service confirms" means ALL of these, read from GET /api/dispatch/requests/{id} (never from the callback):
  1. the answer is for the request the callback names, it is a CITIZEN_COMPLAINT request and its source_id is THIS
     complaint (a callback cannot attach someone else's collection to a complaint);
  2. the request is not CANCELLED and its current assignment is not CANCELLED / DECLINED (nothing withdrawn or superseded);
  3. the fleet state is at least as far as the report claims: IN_PROGRESS needs the truck under way (request
     IN_PROGRESS), COLLECTED needs the request COLLECTED (and the assignment COMPLETED when it says so).
A report the fleet has already moved past (IN_PROGRESS while it is COLLECTED) is acknowledged and ignored: the
COLLECTED report resolves the complaint. If the fleet cannot be read, nothing changes and the sender is told to retry
(409 FLEET_STATUS_UNAVAILABLE): an unreadable answer never resolves a complaint.

The request id and the complaint id are never changed (no second request is ever created), and the truck the fleet
actually used replaces the stale one, so the citizen and the officer see the truck that came.
"""
import logging
from dataclasses import dataclass, field

from fastapi import HTTPException

from app.services import complaints as service
from app.services import dispatch_state, events
from app.services.dispatch import DispatchError, interpret_fleet_identity, interpret_fleet_status

log = logging.getLogger("dispatch.reconcile")

CHAIN = ["VERIFIED", "ASSIGNED", "IN_PROGRESS", "RESOLVED"]
NOT_ASSIGNED = "COMPLAINT_NOT_ASSIGNED"        # the code the sender already knows: retry, then park for staff
_WITHDRAWN = {"CANCELLED", "DECLINED"}


@dataclass
class Decision:
    kind: str                                  # "adopt" | "ignore" | "refuse"
    reason: str                                # audit reason
    code: str | None = None                    # refusal code (409)
    detail: str | None = None
    target: str | None = None                  # adopt: IN_PROGRESS | RESOLVED
    info: dict = field(default_factory=dict)


def _refuse(reason, detail, info=None, code=NOT_ASSIGNED):
    return Decision("refuse", reason, code=code, detail=detail, info=info or {})


def decide(dispatcher, complaint: dict, update_status: str, request_id: str) -> Decision:
    """What to do with a report that reached a VERIFIED complaint. Pure apart from ONE read of the fleet status."""
    status = complaint["status"]
    generic = f"This complaint is {status} and has no approved truck, so a collection report cannot be applied"
    if getattr(dispatcher, "is_mock", True) or request_id.startswith("MOCK-"):
        return _refuse("not_assigned", generic)                       # the sample client knows nothing: never adopt on its word
    unavailable = ("The fleet service could not be asked to confirm this collection, so the report was not applied. "
                   "Try again later")
    if not callable(getattr(dispatcher, "get_status", None)):
        return _refuse("fleet_status_unavailable", unavailable, {"code": "NO_STATUS_READ"}, code="FLEET_STATUS_UNAVAILABLE")
    try:
        body = dispatcher.get_status(request_id)
        info = {**interpret_fleet_status(body), **interpret_fleet_identity(body)}
    except DispatchError as error:
        return _refuse("fleet_status_unavailable", unavailable,
                       {"code": error.code, "kind": error.kind, "upstream_status": error.upstream_status}, code="FLEET_STATUS_UNAVAILABLE")
    except Exception:                                                  # an odd client must never turn a retryable report into a 500
        log.exception("unexpected error while reading the fleet status")
        return _refuse("fleet_status_unavailable", unavailable, {"code": "UNEXPECTED"}, code="FLEET_STATUS_UNAVAILABLE")

    # 1. the fleet's request is the one the callback names, and it is THIS complaint's
    if info["request_id"] != request_id or info["source"] != "CITIZEN_COMPLAINT" or info["source_id"] != complaint["id"]:
        return _refuse("request_mismatch", "The fleet service does not confirm that this request belongs to this complaint", info,
                       code="REQUEST_MISMATCH")

    request_status, assignment = info["request_status"], info["assignment_status"]
    # 2. nothing withdrawn, cancelled or still waiting for a truck
    if request_status == "CANCELLED":
        return _refuse("request_cancelled", generic, info)
    if info["awaiting"] or request_status is None:
        return _refuse("not_assigned", generic, info)                 # the truck is still withdrawn: wait for a new one
    if assignment in _WITHDRAWN:
        return _refuse("assignment_superseded", generic, info)

    # 3. the fleet is at least as far as the report says
    if request_status == "COLLECTED":
        if assignment not in {None, "COMPLETED"}:
            return _refuse("inconsistent_fleet_state", generic, info)
        if update_status == "COLLECTED":
            return Decision("adopt", "fleet_confirmed_collected", target="RESOLVED", info=info)
        return Decision("ignore", "superseded", info=info)            # an IN_PROGRESS the fleet has moved past
    if request_status == "IN_PROGRESS" and info["underway"]:
        if update_status == "IN_PROGRESS":
            return Decision("adopt", "fleet_confirmed_in_progress", target="IN_PROGRESS", info=info)
        return _refuse("collection_not_confirmed", "The fleet service does not show this collection as finished yet", info,
                       code="COLLECTION_NOT_CONFIRMED")
    # ASSIGNED / ACCEPTED: a truck is booked but has not set off
    return _refuse("collection_not_confirmed", "The fleet service does not show this collection as under way yet", info,
                   code="COLLECTION_NOT_CONFIRMED")


def _truck_info(info: dict) -> dict | None:
    """What the fleet answer tells us about the truck. Registration and ETA are NOT in that answer: never invented."""
    if not info.get("truck_id"):
        return None
    return {"truck_id": info["truck_id"], "registration": None, "eta_minutes": None, "is_mock": False, "from_fleet": True}


def adopt(db, complaint: dict, target: str, info: dict, update_notes: str | None) -> dict:
    """Walk the complaint along VERIFIED -> ASSIGNED -> IN_PROGRESS [-> RESOLVED] with the normal, validated, conditional
    status changes (history row and citizen notification each). Safe to run twice at once: every step only succeeds
    if the complaint is still in the status it started from, a loser re-reads and carries on from wherever the winner left
    it, and only the call that performed VERIFIED -> ASSIGNED writes the reconciliation audit/note. Returns the final row;
    raises 409 when something else (a cancellation, an officer) blocked a step, which the sender retries."""
    goal, current = CHAIN.index(target), complaint
    for _ in range(len(CHAIN) * 2):
        status = current["status"]
        if status not in CHAIN:                                       # rejected / duplicate meanwhile: not ours to touch
            raise HTTPException(409, f"This complaint is now {status}; the collection report was not applied")
        position = CHAIN.index(status)
        if position >= goal:
            return current
        step = CHAIN[position + 1]
        extra, note = None, None
        if step == "ASSIGNED":
            truck = _truck_info(info)
            extra = {"assigned_at": service.now_iso(), "assigned_truck_id": truck["truck_id"] if truck else None,
                     "assigned_truck_info": truck}
            if service.has_dispatch_sync_columns(current):
                extra["dispatch_meta"] = dispatch_state.adopted_meta(
                    current.get("dispatch_meta"), "The fleet team assigned a truck after the first one was withdrawn; the collection report confirmed it.")
        elif step == "RESOLVED":
            extra = {"resolution_notes": update_notes} if update_notes else None
            note = update_notes
        try:
            current = service.change_status(db, current, step, actor_id=None, extra=extra, note=note)
        except HTTPException:
            fresh = service.get_or_404(db, current["id"])
            if fresh["status"] == status:
                raise                                                 # a real refusal (cancellation started): nothing moved
            current = fresh                                           # a concurrent report moved it: continue from there
            continue
        if step == "ASSIGNED":
            _record(db, complaint, target, info)      # only the call that really moved VERIFIED -> ASSIGNED gets here
    return current


def _record(db, complaint: dict, target: str, info: dict) -> None:
    """Audit + internal history of the adoption (best effort: the status change already happened)."""
    details = {"request_id": complaint["dispatch_request_id"], "reported": "COLLECTED" if target == "RESOLVED" else "IN_PROGRESS",
               "fleet_request_status": info.get("request_status"), "fleet_assignment_status": info.get("assignment_status"),
               "fleet_truck_id": info.get("truck_id"), "previous_truck_id": complaint.get("assigned_truck_id")}
    try:
        events.audit(db, None, "COLLECTION_STATUS_RECONCILED", "complaint", complaint["id"], details)
        events.add_complaint_history(
            db, complaint["id"], internal=True, event_type="NOTE",
            note=(f"The fleet service confirmed this collection on request {complaint['dispatch_request_id']}"
                  + (f" with truck {info['truck_id']}" if info.get("truck_id") else "")
                  + " after the first truck had been withdrawn and before a new truck was approved here. The complaint was moved forward to match."))
    except Exception:
        log.exception("could not record the reconciliation")


def refresh_truck(db, dispatcher, complaint: dict) -> None:
    """Best effort, for an ASSIGNED / IN_PROGRESS complaint: if the fleet's confirmed truck is not the one we stored (the
    fleet swapped it and we have not looked since), replace it so citizens and officers see the truck that is really
    coming. Any failure, mismatch or doubt changes nothing: the report itself never depends on this."""
    if getattr(dispatcher, "is_mock", True) or complaint["status"] not in {"ASSIGNED", "IN_PROGRESS"}:
        return
    request_id = complaint["dispatch_request_id"]
    try:
        body = dispatcher.get_status(request_id)
        info = {**interpret_fleet_status(body), **interpret_fleet_identity(body)}
    except Exception:
        return
    if (info["request_id"] != request_id or info["source"] != "CITIZEN_COMPLAINT" or info["source_id"] != complaint["id"]
            or info["request_status"] not in {"ASSIGNED", "IN_PROGRESS", "COLLECTED"} or info["assignment_status"] in _WITHDRAWN
            or not info["truck_id"]):
        return
    stored = complaint.get("assigned_truck_id")
    if stored and str(stored).upper() == str(info["truck_id"]).upper():
        return
    changed = (db.table("complaints").update({"assigned_truck_id": info["truck_id"], "assigned_truck_info": _truck_info(info)})
               .eq("id", complaint["id"]).eq("status", complaint["status"]).execute().data)
    if changed:
        try:
            events.audit(db, None, "DISPATCH_TRUCK_RECONCILED", "complaint", complaint["id"],
                         {"request_id": request_id, "previous_truck_id": stored, "fleet_truck_id": info["truck_id"]})
            events.add_complaint_history(db, complaint["id"], internal=True, event_type="NOTE",
                                         note=f"The fleet service shows truck {info['truck_id']} on request {request_id}; the stored truck {stored or 'unknown'} was replaced.")
        except Exception:
            log.exception("could not record the truck reconciliation")
