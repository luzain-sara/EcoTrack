"""Sending, polling and cancelling SMART_BIN collection requests through Member 2's fleet API.

Design (docs/SMART_BIN_DISPATCH_PROPOSAL.md, approved by Luzain):
  * Telemetry never calls this module. A cycle row is written and this module sends it later, so a fleet outage cannot affect ingestion.
  * One identity per cycle: source SMART_BIN, source_id = the bin id, reference = the cycle key. The payload was frozen when the
    cycle was created and is re-sent byte for byte on every retry.
  * Sending is claimed with a compare-and-set lease on the cycle row, so any number of workers or processes can run this pass: at most
    one sends a given cycle at a time, and every write of a claimed cycle is conditional on the claim.
  * A POST whose outcome is unknown (timeout, 5xx, a dropped connection) marks the cycle `send_uncertain`. Before the NEXT POST of such a
    cycle the fleet is asked what it already has for this bin; the request whose `reference` IS this cycle's key is adopted instead of
    posting again, whatever its status (a COLLECTED one is adopted and closed as collected, never replaced). This closes the case Member 2's
    own idempotency cannot: the first POST succeeded, the answer was lost, the collection finished (which frees the (source, source_id)
    key), and a blind retry would have created a second request. A request of ANOTHER cycle is never adopted. When the lookup fails, or
    some request cannot be attributed to a cycle, nothing is posted: the send is retried later (and parked for an official if that persists).
  * The lease covers the lookup AND the POST, so it is longer than twice the worst-case HTTP call, and a send that has used too much of it
    does not start its POST. Every claim is conditional on the row as it was read (state, token and attempt count), so a stale batch row
    can neither skip a backoff nor send twice.
  * FOLLOW_UP_OPEN (provisional fleet contract, docs/SMART_BIN_BACKEND.md 11.13): HTTP 409 with that structured code means "a new
    collection cycle may not start while an earlier collection of this bin has an open descendant request". It is NOT a failure and NOT
    a refusal of this cycle: the cycle stays PENDING_SEND under its original key and frozen payload (it keeps the row, the reference and
    the idempotency identity), its hold is stored in the row (last_error_code, follow_up_*, next_attempt_at, so it survives a restart of any
    process), the retry delay grows on the existing backoff schedule up to its existing cap, and the attempt counter is NOT consumed (a hold
    never exhausts the retries). Before EVERY later POST of a cycle that was ever held the fleet is asked what it already holds, so a cycle
    whose request exists (even COLLECTED or CANCELLED) is adopted and closed, never created a second time and never reopened. Any other 409
    keeps its own meaning. Only the code is read from the answer: no other field of it is interpreted.
  * Polling reads GET /api/dispatch/requests/{request_id}. A failed poll never closes a cycle.
  * Cancelling is only ever an official's action and only through the fleet's cancel API (its transactional guard decides).
  * Nothing here approves a truck, reserves capacity or ranks trucks. That stays entirely in Member 2's service.
"""
import asyncio
import logging
import re
import threading
import time
import uuid
from datetime import datetime, timedelta

from app.services.dispatch import (AUTH, BUSINESS, CONTRACT, UPSTREAM, DispatchError, interpret_fleet_identity, interpret_fleet_status)
from app.smartbins import clock, cycles
from app.smartbins import collection as rules
from app.smartbins.errors import BinError
from app.smartbins.fleet_client import get_fleet_client
from app.smartbins.settings import get_bin_settings

log = logging.getLogger("smartbins.dispatch")

KNOWN_REFUSALS = frozenset({"REQUEST_NOT_FOUND", "REQUEST_ALREADY_COLLECTED", "REQUEST_IN_PROGRESS"})
_REQUEST_ID = re.compile(r"^DR-[0-9]+$")
_TERMINAL = ("COLLECTED", "CANCELLED")
_CLOCK_SKEW = timedelta(seconds=120)     # allowance between our clock and the fleet's when matching a request to a cycle


def is_follow_up_open(error: DispatchError) -> bool:
    """The fleet's structured "an earlier collection still has open follow-up work" conflict: a business answer with status 409 AND exactly
    this code. A 409 with another code, a 409 without a code, or this code on another status is something else and keeps its own handling."""
    return error.kind == BUSINESS and error.code == rules.FOLLOW_UP_OPEN and error.upstream_status == 409


# ---------------------------------------------------------------- words for officials (never raw upstream text)
def failure_text(error: DispatchError) -> tuple[str, str]:
    """(code, one safe sentence). The fleet's own wording and URLs are never copied; only codes of the documented shape and our sentences."""
    code = error.code
    if is_follow_up_open(error):                                         # before the generic business refusals below, which would swallow it
        return rules.FOLLOW_UP_ERROR_CODE, ("An earlier collection of this bin still has follow-up work open in the fleet service, so the fleet service will "
                                            "not take a new request for this bin yet. This request is kept as it is and will be sent automatically once that "
                                            "work is closed.")
    if error.kind == AUTH:
        return "FLEET_AUTH_REJECTED", ("The fleet service did not accept this server's integration key, or the key is not set up on one of the two "
                                       "sides. Ask the system administrator to check FLEET_MEMBER1_KEY on both services.")
    if error.kind == CONTRACT:
        return "FLEET_REJECTED_REQUEST", ("The fleet service rejected the request as invalid. This is a setup or software problem, not something "
                                          "an official can fix: report it to the system administrator.")
    if error.kind == BUSINESS:
        if error.retryable:
            return "FLEET_BUSY", "The fleet service was busy."
        if code == "INVALID_COORDINATES":
            return "FLEET_REFUSED_INVALID_COORDINATES", "The fleet service rejected this bin's location. Check the bin's latitude and longitude."
        if code in KNOWN_REFUSALS:
            return f"FLEET_REFUSED_{code}"[:60], error.message
        # an unknown code: only the code (which has a safe shape) is shown, never the fleet's own free text
        return f"FLEET_REFUSED_{code}"[:60], f"The fleet service refused the request ({code}). Ask the fleet team."
    if code == "DISPATCH_LOOKUP_UNDECIDABLE":
        return "FLEET_LOOKUP_UNDECIDABLE", ("The fleet service holds a request for this bin that cannot be matched to a collection cycle, so this "
                                            "request was not sent again. It will be retried; if it keeps happening ask the fleet team.")
    if code == "DISPATCH_OTHER_OPEN_REQUEST":
        return "FLEET_OTHER_OPEN_REQUEST", ("The fleet service already has an open request for this bin that belongs to another collection, so "
                                            "this one was not adopted. It will be retried after that request closes.")
    if code == "DISPATCH_SLOW":
        return "FLEET_SLOW", "The fleet service was too slow to answer the pre-send check, so the request was not sent yet. It will be retried."
    if code == "DISPATCH_TIMEOUT":
        return "FLEET_TIMEOUT", "The fleet service did not answer in time."
    if code == "DISPATCH_UNREACHABLE":
        return "FLEET_UNREACHABLE", "The fleet service could not be reached."
    return "FLEET_UPSTREAM_ERROR", "The fleet service reported a problem."


# ---------------------------------------------------------------- sending
def _claim(db, cycle: dict, now: datetime) -> tuple[dict, str] | None:
    cfg = get_bin_settings()
    if cycles.claim_is_live(cycle, now):
        return None
    token = str(uuid.uuid4())
    # Conditional on the row as it was READ: still waiting to send, the same lease holder (or none), no attempt finished since, and the
    # same scheduled time. The last two stop a worker holding a stale batch row from sending again right after another worker's attempt
    # ignored its backoff: a failed attempt moves the attempt count, and a held one (FOLLOW_UP_OPEN, which consumes no attempt) moves the
    # scheduled time.
    claimed = cycles.update(db, cycle["id"], {"claim_token": token, "claim_until": clock.iso(now + timedelta(seconds=cfg.claim_seconds())),
                                              "last_attempt_at": clock.iso(now)},
                            {"state": "PENDING_SEND", "claim_token": cycle.get("claim_token"), "attempts": cycle.get("attempts"),
                             "next_attempt_at": cycle.get("next_attempt_at")})
    return (claimed, token) if claimed else None


def _release(db, cycle: dict, token: str, changes: dict) -> dict | None:
    """The one write that ends a send attempt: only the holder of the claim can make it."""
    return cycles.update(db, cycle["id"], {**changes, "claim_token": None, "claim_until": None},
                         {"claim_token": token})


def _matching_request(client, cycle: dict, bin_id: str, history_ids: set[str]) -> dict | None:
    """The request the fleet already holds for THIS cycle (looked for after an uncertain send), or None when it holds none.

    A request is this cycle's only when its `reference` is this cycle's key: the key is unique per cycle, so a request of an earlier cycle
    (still open, or finished) can never be adopted, whatever its status or age. A request that carries no usable reference and could have
    been created after this cycle was frozen cannot be attributed either way, so the answer is "cannot decide" (a retryable error, no POST)
    rather than a guess. Requests older than the frozen payload cannot be this cycle's create and are never adopted.

    Because the fleet's create is idempotent per bin, a POST while the bin holds ANOTHER cycle's request that is still open would not create
    anything: it would update that request (its quantity, its quote) with this cycle's frozen payload. So when no request matches this cycle
    but another one is still open, the answer is again "cannot post yet" (a retryable error), never a POST. A finished (COLLECTED or
    CANCELLED) request of another cycle is history: it is neither adopted nor an obstacle."""
    key = cycle["cycle_key"]
    frozen = clock.parse(cycle.get("payload_frozen_at"))
    unattributed = other_open = False
    for item in client.list_requests(bin_id):
        rid = item.get("request_id")
        if (item.get("source") not in (None, "SMART_BIN") or item.get("source_id") not in (None, bin_id)
                or not isinstance(rid, str) or not _REQUEST_ID.match(rid)):
            continue
        still_open = item.get("status") not in _TERMINAL
        if rid in history_ids:                                          # an earlier cycle's own request: never adopted
            other_open = other_open or still_open
            continue
        reference = item.get("reference")
        if reference == key:
            return item
        if isinstance(reference, str) and reference.strip():
            other_open = other_open or still_open                       # another cycle's request
            continue
        created = clock.parse(item.get("created_at"))
        if created is not None and frozen is not None and created < frozen - _CLOCK_SKEW:
            other_open = other_open or still_open                       # predates this cycle's payload, so it cannot be its create
            continue
        unattributed = True                                             # keep looking: this cycle's own request may still be in the list
    if unattributed:
        raise DispatchError(UPSTREAM, "DISPATCH_LOOKUP_UNDECIDABLE", "a request for this bin cannot be attributed to a cycle",
                            retryable=True, uncertain=True)
    if other_open:
        raise DispatchError(UPSTREAM, "DISPATCH_OTHER_OPEN_REQUEST", "the fleet holds another open request for this bin", retryable=True)
    return None


def _adopted_changes(item: dict, now: datetime, attempts: int) -> dict:
    cfg = get_bin_settings()
    state = interpret_fleet_status(item)
    rid = item["request_id"]
    finished = state["request_status"] in _TERMINAL
    return {"state": "ACTIVE", "fleet_request_id": rid, "fleet_status": state["request_status"],
            "fleet_truck_id": state["truck_id"], "fleet_assignment_status": state["assignment_status"],
            "attempts": attempts, "send_uncertain": False, "next_attempt_at": None, "poll_failures": 0,
            "last_polled_at": clock.iso(now), "next_poll_at": clock.iso(now if finished else now + timedelta(seconds=cfg.bin_dispatch_poll_seconds)),
            "last_error_code": None, "last_error_message": None, "last_http_status": None, "updated_at": clock.iso(now)}


def send_one(db, client, cycle: dict, now: datetime) -> str:
    """One attempt for one PENDING_SEND cycle. Returns what happened (a short word, used by tests and logs)."""
    cfg = get_bin_settings()
    claimed = _claim(db, cycle, now)
    if claimed is None:
        return "busy"
    cycle, token = claimed
    attempts = cycle["attempts"] + 1
    payload = cycle["payload"]
    bin_id = payload["source_id"]

    if not cfg.fleet_member1_key.strip():                                # configured URL but no key: wait, do not burn attempts
        _release(db, cycle, token, {"next_attempt_at": clock.iso(now + timedelta(seconds=cfg.bin_dispatch_backoff_max_seconds)),
                                    "last_error_code": "FLEET_KEY_MISSING", "updated_at": clock.iso(now),
                                    "last_error_message": "The fleet integration key (FLEET_MEMBER1_KEY) is not set on this server. The request is saved and will be sent once it is."})
        return "waiting_for_key"

    started = time.monotonic()
    try:
        item = None
        if cycle["send_uncertain"] or cycle.get("follow_up_checks"):     # a POST may already have landed, or the cycle was held: look before posting
            history_ids = {c["fleet_request_id"] for c in cycles.history(db, cycle["bin_id"], 50) if c.get("fleet_request_id")}
            item = _matching_request(client, cycle, bin_id, history_ids)
        if item is None:
            if cfg.claim_seconds() - (time.monotonic() - started) < cfg.worst_call_seconds() + 5:
                # the lookup used up the lease: a POST now could outlive it and land for a cycle another worker (or an official) already moved
                raise DispatchError(UPSTREAM, "DISPATCH_SLOW", "the pre-send check used up the lease", retryable=True)
            if not _still_ours(db, cycle, token):
                # the cycle was cancelled, replaced or taken over while the lookup ran: its frozen payload must not reach the fleet, where an
                # idempotent create would overwrite whatever request that bin holds now
                return "superseded"
            item = client.request_recommendation(payload)
        reference = item.get("reference")
        if isinstance(reference, str) and reference.strip() and reference != cycle["cycle_key"]:
            # The fleet's idempotency answered with an open request of ANOTHER cycle of this bin. Never track it as ours.
            raise DispatchError(UPSTREAM, "DISPATCH_OTHER_OPEN_REQUEST", "the fleet returned another cycle's request", retryable=True)
        rid = item.get("request_id")
        identity = interpret_fleet_identity(item)
        if not (isinstance(rid, str) and _REQUEST_ID.match(rid)):
            raise DispatchError(UPSTREAM, "DISPATCH_NO_REQUEST_ID", "no request id", retryable=True, uncertain=True)
        if identity["source_id"] not in (None, bin_id) or identity["source"] not in (None, "SMART_BIN"):
            raise DispatchError(CONTRACT, "DISPATCH_CONTRACT_ERROR", "answer is about another request")
    except DispatchError as error:
        return _record_failure(db, cycle, token, error, attempts, now)
    except Exception:                                                    # a bug must not strand the lease
        log.exception("sending cycle %s failed unexpectedly", cycle["cycle_key"])
        _release(db, cycle, token, {"attempts": attempts, "send_uncertain": True, "last_error_code": "INTERNAL_ERROR",
                                    "last_error_message": "An unexpected error stopped the send. It will be retried.",
                                    "next_attempt_at": clock.iso(now + timedelta(seconds=rules.backoff_seconds(attempts, cfg.bin_dispatch_backoff_base_seconds, cfg.bin_dispatch_backoff_max_seconds))),
                                    "updated_at": clock.iso(now)})
        return "error"

    done = _release(db, cycle, token, _adopted_changes({**item, "request_id": rid}, now, attempts))
    if done is None:
        log.warning("cycle %s changed while it was being sent; the fleet request %s was created for it", cycle["cycle_key"], rid)
        return "lost_claim"
    return "sent"


def _still_ours(db, cycle: dict, token: str) -> bool:
    """Re-read the row right before a POST: it must still be this cycle, still waiting to be sent, still held by this worker's lease, and
    still the bin's one open cycle."""
    current = cycles.get(db, cycle["id"])
    if current is None or current["state"] != "PENDING_SEND" or current.get("claim_token") != token or current.get("closed_at") is not None:
        return False
    open_one = cycles.open_cycle(db, cycle["bin_id"])
    return open_one is not None and open_one["id"] == cycle["id"]


def _record_held(db, cycle: dict, token: str, error: DispatchError, now: datetime) -> str:
    """The fleet said FOLLOW_UP_OPEN: keep the cycle exactly as it is and ask again later. Nothing about the request is changed (key, payload,
    reference, attempt count, send_uncertain), so nothing can be duplicated or reopened; only the hold and its schedule are recorded."""
    cfg = get_bin_settings()
    code, text = failure_text(error)
    checks = int(cycle.get("follow_up_checks") or 0) + 1
    ongoing = cycle.get("last_error_code") == rules.FOLLOW_UP_ERROR_CODE and cycle.get("follow_up_blocked_since")
    delay = rules.backoff_seconds(checks, cfg.bin_dispatch_backoff_base_seconds, cfg.bin_dispatch_backoff_max_seconds)
    _release(db, cycle, token, {"follow_up_checks": checks, "follow_up_blocked_since": cycle["follow_up_blocked_since"] if ongoing else clock.iso(now),
                                "last_error_code": code, "last_error_message": text[:300], "last_http_status": 409,
                                "next_attempt_at": clock.iso(now + timedelta(seconds=delay)), "updated_at": clock.iso(now)})
    return "held"


def _record_failure(db, cycle: dict, token: str, error: DispatchError, attempts: int, now: datetime) -> str:
    if is_follow_up_open(error):
        return _record_held(db, cycle, token, error, now)
    cfg = get_bin_settings()
    code, text = failure_text(error)
    changes = {"attempts": attempts, "send_uncertain": bool(cycle["send_uncertain"] or error.uncertain), "last_error_code": code,
               "last_error_message": text[:300], "last_http_status": error.upstream_status, "updated_at": clock.iso(now)}
    if not error.retryable:
        _release(db, cycle, token, {**changes, "state": "FAILED", "next_attempt_at": None})
        return "failed"
    if attempts >= cfg.bin_dispatch_max_attempts:
        _release(db, cycle, token, {**changes, "state": "FAILED", "next_attempt_at": None, "last_error_code": "FLEET_RETRIES_EXHAUSTED",
                                    "last_error_message": f"{text} It was tried {attempts} times without success."[:300]})
        return "failed"
    delay = rules.backoff_seconds(attempts, cfg.bin_dispatch_backoff_base_seconds, cfg.bin_dispatch_backoff_max_seconds)
    _release(db, cycle, token, {**changes, "next_attempt_at": clock.iso(now + timedelta(seconds=delay))})
    return "retry"


# ---------------------------------------------------------------- polling
def poll_one(db, client, cycle: dict, now: datetime) -> str:
    cfg = get_bin_settings()
    request_id = cycle["fleet_request_id"]
    try:
        body = client.get_status(request_id)
        if interpret_fleet_identity(body)["request_id"] not in (None, request_id):
            raise DispatchError(CONTRACT, "DISPATCH_CONTRACT_ERROR", "answer is about another request")
        state = interpret_fleet_status(body)
        if state["request_status"] is None:
            raise DispatchError(UPSTREAM, "DISPATCH_UPSTREAM_ERROR", "unreadable status", retryable=True)
    except DispatchError as error:
        return _poll_failed(db, cycle, error, now)

    changes = {"fleet_status": state["request_status"], "fleet_assignment_status": state["assignment_status"], "poll_failures": 0,
               "last_polled_at": clock.iso(now), "next_poll_at": clock.iso(now + timedelta(seconds=cfg.bin_dispatch_poll_seconds)),
               "updated_at": clock.iso(now)}
    if cycle.get("last_error_code") and cycle["last_error_code"].startswith("FLEET_POLL"):
        changes |= {"last_error_code": None, "last_error_message": None}
    truck = state["truck_id"]
    if truck:
        changes["fleet_truck_id"] = truck
        if cycle.get("fleet_truck_id") and truck != cycle["fleet_truck_id"]:
            changes["truck_changes"] = cycle["truck_changes"] + 1
    closed = None
    if state["request_status"] == "COLLECTED":
        changes |= {"state": "COLLECTED", "collected_at": clock.iso(now), "closed_at": clock.iso(now), "next_poll_at": None}
        closed = "collected"
    elif state["request_status"] == "CANCELLED":
        cancelled_at = clock.parse(state["cancelled_at"]) or now
        changes |= {"state": "CANCELLED", "cancelled_at": clock.iso(cancelled_at), "closed_at": clock.iso(now), "next_poll_at": None,
                    "cancel_state": "DONE" if cycle.get("cancel_state") in ("UNCERTAIN", "DONE") else cycle.get("cancel_state", "NONE")}
        closed = "cancelled"
    done = cycles.update(db, cycle["id"], changes, {"state": "ACTIVE", "last_polled_at": cycle.get("last_polled_at")})
    if done is None:
        return "lost"                                                    # another worker polled the same cycle first
    if closed:
        cycles.evaluate_closed(db, done, now)
    return closed or "polled"


def _poll_failed(db, cycle: dict, error: DispatchError, now: datetime) -> str:
    cfg = get_bin_settings()
    failures = cycle["poll_failures"] + 1
    if error.kind == BUSINESS and error.code == "REQUEST_NOT_FOUND":
        code, text = "FLEET_POLL_NOT_FOUND", "The fleet service does not know this request. Ask the fleet team; the request has not been changed here."
    else:
        code, text = failure_text(error)
        code = code.replace("FLEET_", "FLEET_POLL_", 1)
        text = text + " The status will be checked again; the request has not been changed here."
    delay = rules.poll_backoff_seconds(failures, cfg.bin_dispatch_poll_seconds, cfg.bin_dispatch_poll_max_backoff_seconds)
    cycles.update(db, cycle["id"], {"poll_failures": failures, "next_poll_at": clock.iso(now + timedelta(seconds=delay)), "last_error_code": code[:60],
                                    "last_error_message": text[:300], "last_http_status": error.upstream_status, "updated_at": clock.iso(now)},
                  {"state": "ACTIVE", "poll_failures": cycle["poll_failures"]})
    return "poll_failed"


# ---------------------------------------------------------------- cancelling (an official's decision)
def cancel_cycle(db, client, cycle: dict, admin_id: str, reason: str, now: datetime) -> dict:
    """Cancel a cycle for an official. A request that exists in the fleet is cancelled ONLY through the fleet's own cancel API, whose
    transactional guard decides (it refuses once the truck is on its way). Returns the updated cycle."""
    if cycle["closed_at"] is not None:
        raise BinError(409, "ALREADY_CLOSED", "This request is already closed")
    if not cycle.get("fleet_request_id"):
        if cycle["send_uncertain"] and client is not None:               # a POST may have created a request we never saw
            cycle = _adopt_before_cancel(db, client, cycle, now)
        if not cycle.get("fleet_request_id"):
            return cycles.cancel_locally(db, cycle, admin_id, reason, now)
    if client is None:
        raise BinError(503, "FLEET_DISABLED", "The fleet dispatch integration is switched off, so a request that exists there cannot be cancelled from here")
    record = {"cancel_reason": reason[:200], "cancel_requested_by": admin_id, "cancel_requested_at": clock.iso(now), "updated_at": clock.iso(now)}
    try:
        client.cancel(cycle["fleet_request_id"], reason[:200])
    except DispatchError as error:
        return _cancel_failed(db, cycle, error, record, now)
    done = cycles.update(db, cycle["id"], {**record, "state": "CANCELLED", "cancel_state": "DONE", "cancel_error_code": None, "cancelled_at": clock.iso(now),
                                           "closed_at": clock.iso(now), "next_poll_at": None}, {"state": "ACTIVE"})
    if done is None:                                                     # the poller closed it first (collected or cancelled): reconcile from the row
        done = cycles.get(db, cycle["id"])
    cycles.evaluate_closed(db, done, now)
    return done


def _cancel_failed(db, cycle: dict, error: DispatchError, record: dict, now: datetime) -> dict:
    if error.kind == BUSINESS and error.code == "REQUEST_IN_PROGRESS":
        cycles.update(db, cycle["id"], {**record, "cancel_state": "REFUSED", "cancel_error_code": "REQUEST_IN_PROGRESS"}, {"state": "ACTIVE"})
        raise BinError(409, "REQUEST_IN_PROGRESS", "The truck is already on its way to this bin or is at the bin, so the fleet service will not cancel the "
                       "request. The request has not been changed. If the collection really must stop, ask a fleet officer to cancel the assignment.")
    if error.kind == BUSINESS and error.code == "REQUEST_ALREADY_COLLECTED":
        cycles.update(db, cycle["id"], {**record, "cancel_state": "REFUSED", "cancel_error_code": "REQUEST_ALREADY_COLLECTED", "next_poll_at": clock.iso(now)}, {"state": "ACTIVE"})
        raise BinError(409, "REQUEST_ALREADY_COLLECTED", "The fleet service reports this waste as already collected, so it cannot be cancelled. The status will update shortly.")
    if error.uncertain:
        cycles.update(db, cycle["id"], {**record, "cancel_state": "UNCERTAIN", "cancel_error_code": "FLEET_OUTCOME_UNKNOWN", "next_poll_at": clock.iso(now)}, {"state": "ACTIVE"})
        raise BinError(504, "CANCEL_OUTCOME_UNKNOWN", "The fleet service did not confirm the cancellation. It may or may not have gone through; the status is being "
                       "re-read and will show the result. Do not cancel again until it has updated.")
    code, text = failure_text(error)
    cycles.update(db, cycle["id"], {"cancel_error_code": code[:60], "updated_at": clock.iso(now)}, {"state": "ACTIVE"})
    raise BinError(409 if error.kind == BUSINESS else 502, code, text)


def _adopt_before_cancel(db, client, cycle: dict, now: datetime) -> dict:
    """An official cancels a cycle whose last POST was uncertain: if the fleet did create the request, find it first, so it is cancelled
    there and not orphaned."""
    if cycle["state"] == "FAILED":                                       # FAILED -> PENDING_SEND is an allowed edge; sending needs that state
        cycle = cycles.update(db, cycle["id"], {"state": "PENDING_SEND", "next_attempt_at": clock.iso(now), "updated_at": clock.iso(now)},
                              {"state": "FAILED"}) or cycles.get(db, cycle["id"]) or cycle
    claimed = _claim(db, cycle, now) if cycle["state"] == "PENDING_SEND" else None
    if claimed is None:
        return cycle
    held, token = claimed
    try:
        history_ids = {c["fleet_request_id"] for c in cycles.history(db, held["bin_id"], 50) if c.get("fleet_request_id")}
        item = _matching_request(client, held, held["payload"]["source_id"], history_ids)
    except DispatchError:
        _release(db, held, token, {})
        raise BinError(502, "FLEET_LOOKUP_FAILED", "The fleet service could not be asked whether it already holds this request, so it was not cancelled. Try again.")
    if item is None:
        _release(db, held, token, {})
        return cycles.get(db, cycle["id"]) or cycle
    done = _release(db, held, token, _adopted_changes(item, now, held["attempts"]))
    return done or cycles.get(db, cycle["id"]) or cycle


# ---------------------------------------------------------------- the pass and its scheduler
_pass_lock = threading.Lock()
MIN_PASS_SECONDS = 15


def run_pass(db, now: datetime | None = None, client=None) -> dict:
    """One pass: send what is due, then poll what is due. Safe to call from any number of workers. A no-op while the integration is off."""
    cfg = get_bin_settings()
    fixed = now                                                          # tests pass a clock; in service every cycle reads the real time
    current = (lambda: fixed) if fixed is not None else clock.now        # a pass of slow cycles must not stamp leases with its start time
    now = current()
    client = client or get_fleet_client()
    if client is None:
        return {"enabled": False}
    summary = {"enabled": True, "sent": 0, "retry": 0, "failed": 0, "busy": 0, "held": 0, "polled": 0, "collected": 0, "cancelled": 0, "poll_failed": 0, "other": 0}
    due = (db.table(cycles.TABLE).select("*").eq("state", "PENDING_SEND").lte("next_attempt_at", clock.iso(now))
           .order("next_attempt_at").limit(cfg.bin_dispatch_batch).execute().data or [])
    for cycle in due:
        _count(summary, _safely(send_one, db, client, cycle, current()))
    now = current()
    due = (db.table(cycles.TABLE).select("*").eq("state", "ACTIVE").lte("next_poll_at", clock.iso(now))
           .order("next_poll_at").limit(cfg.bin_dispatch_batch).execute().data or [])
    for cycle in due:
        _count(summary, _safely(poll_one, db, client, cycle, current()))
    return summary


def _safely(function, db, client, cycle, now) -> str:
    try:
        return function(db, client, cycle, now)
    except Exception:
        log.exception("handling cycle %s failed", cycle.get("cycle_key"))
        return "other"


def _count(summary: dict, outcome: str) -> None:
    key = {"sent": "sent", "retry": "retry", "failed": "failed", "busy": "busy", "polled": "polled", "collected": "collected", "cancelled": "cancelled",
           "poll_failed": "poll_failed", "held": "held"}.get(outcome, "other")
    summary[key] += 1


def pass_interval() -> int | None:
    value = get_bin_settings().bin_dispatch_pass_seconds
    return None if value <= 0 else max(value, MIN_PASS_SECONDS)


def background_pass() -> dict | None:
    """The scheduler's tick. Never raises. Does nothing at all (no database work) while BIN_FLEET_URL is empty."""
    from app.db import get_db
    if get_fleet_client() is None:
        return None
    if not _pass_lock.acquire(blocking=False):
        return None
    try:
        summary = run_pass(get_db())
        if any(summary.get(k) for k in ("sent", "retry", "failed", "held", "polled", "collected", "cancelled", "poll_failed")):
            log.info("smart bin dispatch pass: %s", summary)
        return summary
    except Exception:
        log.exception("smart bin dispatch pass failed")
        return None
    finally:
        _pass_lock.release()


async def _loop(interval: float, tick) -> None:
    while True:
        await asyncio.sleep(interval)
        try:
            await asyncio.to_thread(tick)
        except Exception:                                                # a tick must never stop the scheduler
            log.exception("smart bin dispatch tick failed")


def start_scheduler(tick=None) -> "asyncio.Task | None":
    interval = pass_interval()
    if interval is None:
        return None
    return asyncio.get_running_loop().create_task(_loop(interval, tick or background_pass), name="smartbin-dispatch")


async def stop_scheduler(task: "asyncio.Task | None") -> None:
    if task is None:
        return
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
