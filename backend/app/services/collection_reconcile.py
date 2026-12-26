"""Receiver-side verification and reconciliation of the fleet's collection reports.

THE COMPLETION RULE. A callback is a claim, not proof. NO report resolves a complaint, whatever status the complaint is in, unless the fleet
service's own record (GET /api/dispatch/requests/{id}) says the collection is finished: the same request, this complaint as its source, status
COLLECTED, a COMPLETED assignment with its truck, and zero open AND zero cancelled follow-ups (verify_completion). Anything else, including a
record that cannot be read or is missing a field, changes nothing about the resolution and is answered 409 so the sender retries. The one
exception is a labelled SAMPLE request (MOCK-...) while no fleet service is configured: there is no record to ask.

The rest of this note is about a complaint that is back in VERIFIED.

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

PARTIAL COLLECTION (finalized Member 2 contract, docs/member2/API_CONTRACT.md sections 18-19, checkpoint 58db937). A truck may collect part
of the waste and leave the rest as a leftover request (a DRIVER_ASSISTANCE child). The fleet answer for the parent then says COLLECTED and
carries `open_follow_ups` (leftover work still owed) and `cancelled_follow_ups` (leftover an official cancelled, which the fleet will NOT
collect). The receiver reads those two numbers from the fleet itself and applies them to EVERY report that says COLLECTED, on every path:
  * both 0                -> the whole waste was collected: the complaint resolves exactly as before;
  * open_follow_ups > 0   -> a partial collection is in progress: the complaint is moved forward to IN_PROGRESS (the collection did start),
                             never RESOLVED, and a COLLECTED report is answered 409 COLLECTION_PARTIAL so the fleet's sender retries it
                             (bounded) until the leftover is collected;
  * only cancelled > 0    -> the fleet will not collect all of it: the complaint is moved to IN_PROGRESS (so an officer has a legal way to
                             close it), never RESOLVED automatically, and a COLLECTED report is answered 409 COLLECTION_INCOMPLETE; an
                             internal note and an audit row tell the officer what to decide;
  * a count that is missing or malformed is NEVER read as 0: nothing is applied (409 FLEET_STATUS_UNAVAILABLE, retried).
No new complaint status or transition exists: the ordinary VERIFIED -> ASSIGNED -> IN_PROGRESS steps are used, and RESOLVED still needs a
real, complete COLLECTED (or an officer's own decision).
"""
import logging
from dataclasses import dataclass, field

from fastapi import HTTPException

from app.services import complaints as service
from app.services import dispatch_state, events
from app.services.dispatch import (DispatchError, fleet_record_problems, interpret_fleet_identity, interpret_fleet_status,
                                   interpret_follow_ups, read_for_verification)

log = logging.getLogger("dispatch.reconcile")

CHAIN = ["VERIFIED", "ASSIGNED", "IN_PROGRESS", "RESOLVED"]
NOT_ASSIGNED = "COMPLAINT_NOT_ASSIGNED"        # the code the sender already knows: retry, then park for staff
NOT_CONFIRMED = "COLLECTION_NOT_CONFIRMED"     # the fleet does not (yet) show the collection as finished: retried
PARTIAL = "COLLECTION_PARTIAL"                 # leftover work of this collection is still open: retried by the sender, bounded
INCOMPLETE = "COLLECTION_INCOMPLETE"           # leftover work was cancelled: an officer decides; the sender retries, then parks it
_WITHDRAWN = {"CANCELLED", "DECLINED"}


@dataclass
class Decision:
    kind: str                                  # "adopt" | "ignore" | "refuse"
    reason: str                                # audit reason
    code: str | None = None                    # refuse: the 409 code. adopt: when set (a COLLECTED report of a PARTIAL collection) the
    detail: str | None = None                  # complaint is moved to `target` and the report is then answered 409 with this code / detail
    target: str | None = None                  # adopt: IN_PROGRESS | RESOLVED
    info: dict = field(default_factory=dict)


def _refuse(reason, detail, info=None, code=NOT_ASSIGNED):
    return Decision("refuse", reason, code=code, detail=detail, info=info or {})


def decide(dispatcher, complaint: dict, update_status: str, request_id: str) -> Decision:
    """What to do with a report that reached a VERIFIED complaint. Pure apart from ONE read of the fleet status."""
    status = complaint["status"]
    generic = (f"This complaint is {status} and has no approved truck, so a collection report cannot be applied" if status == "VERIFIED"
               else "The fleet service does not show this request as collected, so the report was not applied")
    if getattr(dispatcher, "is_mock", True) or request_id.startswith("MOCK-"):
        return _refuse("not_assigned", generic)                       # the sample client knows nothing: never adopt on its word
    info, refusal = _read(dispatcher, complaint, request_id)
    if refusal:
        return refusal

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
        if assignment is None or not info["truck_id"]:                # the fleet completes an assignment in the same step: both are required
            return _refuse("assignment_unknown", "The fleet service did not say which truck completed this collection, so the report was not "
                           "applied. Try again later", info, code="FLEET_STATUS_UNAVAILABLE")
        if assignment != "COMPLETED" or info["cancelled_at"]:
            return _refuse("inconsistent_fleet_state", generic, info)
        left = info["follow_ups"]
        if not left["known"]:                                         # absent or malformed: never read as "nothing is left"
            return _refuse("follow_ups_unknown", "The fleet service did not say whether any leftover work remains for this collection, "
                           "so the report was not applied. Try again later", {"code": "FOLLOW_UPS_UNKNOWN"}, code="FLEET_STATUS_UNAVAILABLE")
        if left["open"] or left["cancelled"]:
            return _partial(update_status, info)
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


def _read(dispatcher, complaint: dict, request_id: str) -> tuple[dict | None, Decision | None]:
    """ONE read of the fleet's own answer (never the callback): (info, None), or (None, a refusal) when it cannot be read or is not about
    this complaint's request. `info` carries the status, the identity and the follow-up counts."""
    unavailable = ("The fleet service could not be asked to confirm this collection, so the report was not applied. "
                   "Try again later")
    if not callable(getattr(dispatcher, "get_status", None)):
        return None, _refuse("fleet_status_unavailable", unavailable, {"code": "NO_STATUS_READ"}, code="FLEET_STATUS_UNAVAILABLE")
    try:
        body = read_for_verification(dispatcher, request_id)
        problems = fleet_record_problems(body)
        info = {**interpret_fleet_status(body), **interpret_fleet_identity(body), "follow_ups": interpret_follow_ups(body)}
    except DispatchError as error:
        return None, _refuse("fleet_status_unavailable", unavailable,
                             {"code": error.code, "kind": error.kind, "upstream_status": error.upstream_status}, code="FLEET_STATUS_UNAVAILABLE")
    except Exception:                                                  # an odd client must never turn a retryable report into a 500
        log.exception("unexpected error while reading the fleet status")
        return None, _refuse("fleet_status_unavailable", unavailable, {"code": "UNEXPECTED"}, code="FLEET_STATUS_UNAVAILABLE")
    # a record with a malformed or self-contradicting field proves nothing, whatever its other fields say. No fleet facts are passed on
    if problems:
        log.warning("fleet status record rejected: bad %s", ", ".join(problems))
        return None, _refuse("fleet_record_invalid", "The fleet service's record of this collection is malformed or contradicts itself, so the "
                             "report was not applied. Try again later", {"code": "FLEET_RECORD_INVALID"}, code="FLEET_STATUS_UNAVAILABLE")
    # the fleet's request is the one the callback names, and it is THIS complaint's
    if info["request_id"] != request_id or info["source"] != "CITIZEN_COMPLAINT" or info["source_id"] != complaint["id"]:
        return None, _refuse("request_mismatch", "The fleet service does not confirm that this request belongs to this complaint", info,
                             code="REQUEST_MISMATCH")
    if complaint.get("dispatch_request_id") != request_id:
        return None, _refuse("request_mismatch", "This complaint is not linked to that request", info, code="REQUEST_MISMATCH")
    return info, None


def is_sample(dispatcher, request_id: str) -> bool:
    """A labelled sample request while no fleet service is configured. Nothing else may skip verification."""
    return bool(getattr(dispatcher, "is_mock", True)) and request_id.startswith("MOCK-")


def verify_completion(dispatcher, complaint: dict, request_id: str) -> Decision:
    """The authority for a COLLECTED report that reaches an ASSIGNED / IN_PROGRESS complaint: the same rules as for a VERIFIED one (decide).
    Returns "adopt" to RESOLVED only for a confirmed, complete collection (or a sample request), "adopt" to IN_PROGRESS with a 409 code for a
    partial one, and "refuse" for everything else."""
    if is_sample(dispatcher, request_id):
        return Decision("adopt", "sample_request", target="RESOLVED")
    if getattr(dispatcher, "is_mock", True):              # a real request id, but no fleet service to ask: never resolved on the callback's word
        return _refuse("fleet_status_unavailable", "The fleet service could not be asked to confirm this collection, so the report was not "
                       "applied. Try again later", {"code": "NOT_CONFIGURED"}, code="FLEET_STATUS_UNAVAILABLE")
    decision = decide(dispatcher, complaint, "COLLECTED", request_id)
    if decision.kind == "refuse" and decision.code == NOT_ASSIGNED:
        decision.code = NOT_CONFIRMED                     # this complaint does have a truck; what is missing is the fleet's confirmation
    return decision


def _partial(update_status: str, info: dict) -> Decision:
    """The fleet collected part of the waste and has leftover requests: moved forward to IN_PROGRESS, never RESOLVED. A COLLECTED report
    is then answered 409 (PARTIAL: retried until the leftover is collected; INCOMPLETE: leftover was cancelled, an officer decides)."""
    opened, cancelled = info["follow_ups"]["open"], info["follow_ups"]["cancelled"]
    if opened:
        code, why = PARTIAL, (f"The fleet service collected part of this waste and {opened} follow-up request{'s' if opened != 1 else ''} for the rest "
                              f"{'are' if opened != 1 else 'is'} still open. The complaint stays in progress until all of it is collected")
    else:
        code, why = INCOMPLETE, (f"The fleet service collected part of this waste, but {cancelled} follow-up request{'s' if cancelled != 1 else ''} for the rest "
                                 f"{'were' if cancelled != 1 else 'was'} cancelled, so the fleet will not collect all of it. An officer must decide how to close this complaint")
    return Decision("adopt", "partial_collection_open" if opened else "partial_collection_cancelled", target="IN_PROGRESS",
                    code=code if update_status == "COLLECTED" else None, detail=why, info=info)


def _truck_info(info: dict) -> dict | None:
    """What the fleet answer tells us about the truck. Registration and ETA are NOT in that answer: never invented."""
    if not info.get("truck_id"):
        return None
    return {"truck_id": info["truck_id"], "registration": None, "eta_minutes": None, "is_mock": False, "from_fleet": True}


def adopt(db, complaint: dict, target: str, info: dict, update_notes: str | None, reported: str | None = None) -> dict:
    """Walk the complaint along VERIFIED -> ASSIGNED -> IN_PROGRESS [-> RESOLVED] with the normal, validated, conditional
    status changes (history row and citizen notification each). Safe to run twice at once: every step only succeeds
    if the complaint is still in the status it started from, a loser re-reads and carries on from wherever the winner left
    it, and only the call that performed VERIFIED -> ASSIGNED writes the reconciliation audit/note. Returns the final row;
    raises 409 when something else (a cancellation, an officer) blocked a step, which the sender retries."""
    goal, current = CHAIN.index(target), complaint
    verified_request = complaint["dispatch_request_id"]       # the request the fleet was asked about; no other one may be moved
    for _ in range(len(CHAIN) * 2):
        status = current["status"]
        if current.get("dispatch_request_id") != verified_request:
            raise HTTPException(409, "This complaint is now linked to another dispatch request; the collection report was not applied")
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
            current = service.change_status(db, current, step, actor_id=None, extra=extra, note=note, expect_request_id=verified_request)
        except HTTPException:
            fresh = service.get_or_404(db, current["id"])
            if fresh["status"] == status:
                raise                                                 # a real refusal (cancellation started): nothing moved
            current = fresh                                           # a concurrent report moved it: continue from there
            continue
        if step == "ASSIGNED":
            _record(db, complaint, target, info, reported)      # only the call that really moved VERIFIED -> ASSIGNED gets here
    return current


def _record(db, complaint: dict, target: str, info: dict, reported: str | None = None) -> None:
    """Audit + internal history of the adoption (best effort: the status change already happened)."""
    details = {"request_id": complaint["dispatch_request_id"], "reported": reported or ("COLLECTED" if target == "RESOLVED" else "IN_PROGRESS"),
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


def record_partial(db, complaint: dict, decision: Decision, reported: str) -> None:
    """A partial collection was seen (see the module doc): an audit row on every report, and ONE internal note for the officer per distinct
    situation, so the fleet's retries of the same report never pile up identical notes. Best effort: nothing here can undo the status change."""
    left = decision.info["follow_ups"]
    request_id = complaint["dispatch_request_id"]
    try:
        events.audit(db, None, "COLLECTION_STATUS_PARTIAL", "complaint", complaint["id"],
                     {"request_id": request_id, "reported": reported, "reason": decision.reason, "fleet_request_status": decision.info.get("request_status"),
                      "open_follow_ups": left["open"], "cancelled_follow_ups": left["cancelled"]})
    except Exception:
        log.exception("could not audit the partial collection")
    note = f"{decision.detail}. Fleet request {request_id}: {left['open']} open and {left['cancelled']} cancelled follow-up request(s)."
    try:
        seen = (db.table("complaint_history").select("id").eq("complaint_id", complaint["id"]).eq("event_type", "NOTE")
                .eq("note", note).limit(1).execute().data)
        if not seen:
            events.add_complaint_history(db, complaint["id"], internal=True, event_type="NOTE", note=note)
    except Exception:
        log.exception("could not record the partial collection")


def refresh_truck(db, dispatcher, complaint: dict, info: dict | None = None) -> None:
    """Best effort, for an ASSIGNED / IN_PROGRESS complaint: if the fleet's confirmed truck is not the one we stored (the
    fleet swapped it and we have not looked since), replace it so citizens and officers see the truck that is really
    coming. Any failure, mismatch or doubt changes nothing: the report itself never depends on this."""
    if getattr(dispatcher, "is_mock", True) or complaint["status"] not in {"ASSIGNED", "IN_PROGRESS"}:
        return
    request_id = complaint["dispatch_request_id"]
    if info is None:                                          # else: the answer the caller has just read
        try:
            body = read_for_verification(dispatcher, request_id)
            if fleet_record_problems(body):
                return
            info = {**interpret_fleet_status(body), **interpret_fleet_identity(body)}
        except Exception:
            return
    if (info.get("request_id") != request_id or info.get("source") != "CITIZEN_COMPLAINT" or info.get("source_id") != complaint["id"]
            or info.get("request_status") not in {"ASSIGNED", "IN_PROGRESS", "COLLECTED"} or info.get("assignment_status") in _WITHDRAWN
            or not info.get("truck_id")):
        return
    stored = complaint.get("assigned_truck_id")
    if stored and str(stored).upper() == str(info["truck_id"]).upper():
        return
    changed = (db.table("complaints").update({"assigned_truck_id": info["truck_id"], "assigned_truck_info": _truck_info(info)})
               .eq("id", complaint["id"]).eq("status", complaint["status"]).eq("dispatch_request_id", request_id).execute().data)
    if changed:
        try:
            events.audit(db, None, "DISPATCH_TRUCK_RECONCILED", "complaint", complaint["id"],
                         {"request_id": request_id, "previous_truck_id": stored, "fleet_truck_id": info["truck_id"]})
            events.add_complaint_history(db, complaint["id"], internal=True, event_type="NOTE",
                                         note=f"The fleet service shows truck {info['truck_id']} on request {request_id}; the stored truck {stored or 'unknown'} was replaced.")
        except Exception:
            log.exception("could not record the truck reconciliation")
