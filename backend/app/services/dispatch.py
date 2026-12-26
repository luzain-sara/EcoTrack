"""Adapter for Member 2's truck dispatch service.

Member 3 does NOT choose trucks. We send the verified complaint to Member 2 and show what comes
back. Until DISPATCH_API_URL is set, the MOCK client below returns a fixed sample truck,
clearly flagged is_mock=True.

Contract (Member 2's docs/member2/API_CONTRACT.md; summary in docs/API.md):
  POST {url}/api/dispatch/requests                       create / refresh (idempotent per source_id)
  POST {url}/api/dispatch/requests/{id}/approve          {truck_id?, recommendation_version?}
  POST {url}/api/dispatch/requests/{id}/cancel           {reason}
  GET  {url}/api/dispatch/requests/{id}                  status (cancel pre-check, reconcile)
Auth: header X-Integration-Key = DISPATCH_API_KEY (never INTEGRATION_API_KEY, which is the key
Member 2 uses when calling US).

Errors. Member 2 answers business refusals as {"detail": "...", "code": "SOME_CODE", "extra": {}}.
Every failure becomes ONE DispatchError that says WHAT kind of failure it was, because the
officer must act differently on each:
  BUSINESS  Member 2 understood and said no (capacity, truck not eligible, stale recommendation...)
  NETWORK   could not reach Member 2 / connection dropped
  TIMEOUT   no answer in time: for a write the outcome is UNCERTAIN
  UPSTREAM  Member 2 failed (5xx, garbage reply): for a write the outcome is UNCERTAIN
  AUTH      our key was refused or is missing (a setup problem, not the officer's)
  CONTRACT  Member 2 rejected our request as invalid (a bug to report, not retryable)
Only SAFE information crosses to the officer: a code that looks like a code, our own wording for
every known code, a cleaned-up and truncated `detail` only for unknown 4xx business codes, and a
few whitelisted numbers. Raw upstream text of a 5xx, headers, URLs and keys never do.

Every call we make is safe to repeat: create is idempotent on (source, source_id), approve of the
same truck replays, cancel replays. That is why a connection failure is retried once
automatically, and why "uncertain" outcomes are resolved by simply doing the action again.

One exception: the status read that verifies a collection callback (get_status_for_verification).
Member 2 is waiting on that callback and retries it herself, so the read is ONE attempt with a
hard overall deadline and no retry here.
"""
import asyncio
import logging
import re
import time
from datetime import datetime
from urllib.parse import quote

import httpx

from app.config import get_settings

log = logging.getLogger("dispatch")

BUSINESS, NETWORK, TIMEOUT, UPSTREAM, AUTH, CONTRACT = (
    "BUSINESS", "NETWORK", "TIMEOUT", "UPSTREAM", "AUTH", "CONTRACT")

_CODE = re.compile(r"^[A-Z][A-Z0-9_]{2,59}$")
_SAFE_EXTRA_KEYS = {"available_kg", "required_kg", "current_version", "status", "max_actual_kg"}
# Member 2's finalized SMART_BIN answers (migration 010 contract, docs/member2/MIGRATION_010_CONTRACT_EXAMPLES.json) carry these in `extra`:
#   FOLLOW_UP_OPEN         {reason: OPEN_FOLLOW_UP | CHAIN_TOO_DEEP | CHAIN_MALFORMED, open_follow_ups?}
#   ACTIVE_REQUEST_EXISTS  {request_id, status, reference}
#   REFERENCE_AMBIGUOUS    {matches}
# Each is kept only in its strict shape (a code-shaped word, a non-negative integer, a DR-<n> id, a short cleaned string); anything else is dropped,
# so an unexpected value can neither crash the caller nor reach an official. Member 1's sender reads `reason` to tell a temporary hold from a
# condition that needs an investigation.
_SAFE_COUNT_KEYS = {"open_follow_ups", "matches"}
_REQUEST_ID = re.compile(r"^DR-[0-9]{1,12}$")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]+")

# Codes whose meaning is "the recommendation we hold can no longer be used".
INVALIDATING_CODES = frozenset({
    "INSUFFICIENT_CAPACITY", "TRUCK_NOT_ELIGIBLE", "STALE_RECOMMENDATION", "NO_RECOMMENDATION",
    "REQUEST_NOT_APPROVABLE", "TRUCK_NOT_FOUND",
})
# Business refusals that are momentary: asking again unchanged can succeed.
RETRYABLE_BUSINESS = frozenset({"TRY_AGAIN", "CONFLICT"})

# Our wording for the codes Member 2 documents. {needs} is filled from `extra` when present.
BUSINESS_MESSAGES = {
    "INSUFFICIENT_CAPACITY": "The recommended truck no longer has enough free capacity for this collection{needs}. Request a new recommendation.",
    "TRUCK_NOT_ELIGIBLE": "The recommended truck can no longer take this job (it may be off duty, have no recent GPS position, or already have the maximum number of jobs). Request a new recommendation.",
    "STALE_RECOMMENDATION": "The recommendation changed after you opened this page. Request a new recommendation and review it before approving.",
    "NO_RECOMMENDATION": "The dispatch service has no recommended truck for this request. Request a new recommendation.",
    "REQUEST_NOT_APPROVABLE": "The dispatch service cannot approve this request in its current state. Request a new recommendation, or ask the fleet team.",
    "TRUCK_NOT_FOUND": "The recommended truck is not known to the dispatch service any more. Request a new recommendation.",
    "ALREADY_ASSIGNED": "The dispatch service has already assigned this request to a different truck. Ask the fleet team before doing anything else; do not request another truck.",
    "REQUEST_ALREADY_COLLECTED": "The fleet team has already collected this waste, so it cannot be cancelled. The complaint will be resolved when the collection is reported.",
    "REQUEST_IN_PROGRESS": "The truck is already on its way to this collection (or at the site), so it cannot be cancelled from the complaint portal. "
                           "The complaint has not been changed. If the collection really must stop, ask a fleet officer to cancel the assignment.",
    "REQUEST_NOT_FOUND": "The dispatch service does not know this request.",
    "TRY_AGAIN": "The dispatch service was busy. Please try again.",
    "CONFLICT": "The dispatch service was busy. Please try again.",
    "SERIOUS_INCIDENT_NOT_DISPATCHABLE": "This kind of report is never sent for garbage collection.",
    "INVALID_COORDINATES": "The dispatch service rejected the location of this complaint.",
}
_FAILURE_MESSAGES = {
    NETWORK: ("DISPATCH_UNREACHABLE", "The truck dispatch service cannot be reached right now. Check the connection and try again.", True),
    TIMEOUT: ("DISPATCH_TIMEOUT", "The truck dispatch service did not answer in time.", True),
    UPSTREAM: ("DISPATCH_UPSTREAM_ERROR", "The truck dispatch service had a problem and could not complete the request.", True),
    AUTH: ("DISPATCH_AUTH_ERROR", "This server is not set up correctly to talk to the dispatch service (its key was refused or is missing). Contact the system administrator.", False),
    CONTRACT: ("DISPATCH_CONTRACT_ERROR", "The dispatch service rejected our request as invalid. This is a setup problem: report it to the system administrator.", False),
}
_UNCERTAIN_SUFFIX = " The action may or may not have gone through. Repeating it is safe."


class DispatchError(Exception):
    """One failed call to Member 2, already classified and safe to show to an official."""

    def __init__(self, kind: str, code: str, message: str, *, upstream_status: int | None = None,
                 retryable: bool = False, uncertain: bool = False, extra: dict | None = None):
        super().__init__(message)
        self.kind = kind
        self.code = code
        self.message = message
        self.upstream_status = upstream_status
        self.retryable = retryable
        self.uncertain = uncertain          # a WRITE may have taken effect on their side
        self.extra = extra or {}

    @property
    def http_status(self) -> int:
        """Status of OUR answer to the officer."""
        return {BUSINESS: 409, TIMEOUT: 504}.get(self.kind, 502)

    @property
    def invalidates_recommendation(self) -> bool:
        return self.kind == BUSINESS and self.code in INVALIDATING_CODES

    def body(self) -> dict:
        """JSON for the officer's browser. `detail` stays a plain string (all clients read it)."""
        out = {"detail": self.message, "code": self.code, "kind": self.kind,
               "retryable": self.retryable, "outcome_uncertain": self.uncertain}
        if self.extra:
            out["extra"] = self.extra
        return out


def clean_text(value, limit: int = 200) -> str:
    text = _CONTROL.sub(" ", str(value)).strip()
    text = re.sub(r"\s{2,}", " ", text)
    return text[:limit]


# Our wording for the documented eligibility codes (TRUCK_NOT_ELIGIBLE, and the rejected[] reasons of a
# recommendation). Upstream free text is NEVER copied into these: only the code decides the sentence.
ELIGIBILITY_PHRASES = {
    "TRUCK_NOT_ACTIVE": "the truck is not on duty",
    "GPS_NOT_FRESH": "the truck has no recent GPS position",
    "NO_DRIVER": "the truck has no driver linked",
    "WASTE_TYPE_MISMATCH": "the truck is not suited to this type of waste",
    "TOO_MANY_ASSIGNMENTS": "the truck already has the maximum number of jobs",
    "INSUFFICIENT_CAPACITY": "the truck has too little free capacity",
    "EXCEEDS_MAX_CAPACITY": "the job is bigger than the truck can ever carry",
    "ALREADY_ASSIGNED_TO_REQUEST": "the truck is already assigned to this request",
}


def clean_reasons(value) -> list[dict]:
    """TRUCK_NOT_ELIGIBLE `extra.reasons` -> [{"code", "message"}], at most 10, no duplicates.

    Accepts the agreed shape (a list of {code, message} objects) and the older list of bare code strings.
    Anything else (not a list, an item that is neither, a code that is not code-shaped) is skipped, so a
    malformed answer degrades to "no detail" and never raises or prints [object Object]. The `message` is
    ALWAYS ours: for a known code our sentence, for an unknown code a neutral one naming only the code.
    """
    if not isinstance(value, list):
        return []
    out, seen = [], set()
    for item in value:
        code = item.get("code") if isinstance(item, dict) else item
        if not (isinstance(code, str) and _CODE.match(code)) or code in seen:
            continue
        seen.add(code)
        phrase = ELIGIBILITY_PHRASES.get(code)
        message = (phrase[0].upper() + phrase[1:] + ".") if phrase else f"Not eligible ({code})."
        out.append({"code": code, "message": message})
        if len(out) == 10:
            break
    return out


def _safe_extra(extra) -> dict:
    if not isinstance(extra, dict):
        return {}
    out = {}
    for key, value in extra.items():
        if key in _SAFE_EXTRA_KEYS and isinstance(value, (int, float, str)) and not isinstance(value, bool):
            out[key] = value if not isinstance(value, str) else clean_text(value, 40)
        elif key == "reasons":                                     # TRUCK_NOT_ELIGIBLE: why the truck is out
            reasons = clean_reasons(value)
            if reasons:
                out["reasons"] = reasons
        elif key == "reason" and isinstance(value, str) and _CODE.match(value):            # FOLLOW_UP_OPEN: which kind of hold
            out["reason"] = value
        elif key in _SAFE_COUNT_KEYS and isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 1_000_000:
            out[key] = value
        elif key == "request_id" and isinstance(value, str) and _REQUEST_ID.match(value):   # ACTIVE_REQUEST_EXISTS: the other cycle's request
            out["request_id"] = value
        elif key == "reference" and isinstance(value, str) and value.strip():
            out["reference"] = clean_text(value, 64)
    return out


def _business_message(code: str, detail, extra: dict) -> str:
    template = BUSINESS_MESSAGES.get(code)
    if code == "TRUCK_NOT_ELIGIBLE" and extra.get("reasons"):
        why = "; ".join(r["message"].rstrip(".")[:1].lower() + r["message"].rstrip(".")[1:] for r in extra["reasons"])
        return f"The recommended truck can no longer take this job: {why}. Request a new recommendation."
    if template:
        needs = ""
        if "required_kg" in extra and "available_kg" in extra:
            needs = f" (needs {extra['required_kg']} kg, {extra['available_kg']} kg free)"
        return template.replace("{needs}", needs)
    # unknown code: their own sentence is the best we have, cleaned
    return clean_text(detail) if isinstance(detail, str) and detail.strip() else f"The dispatch service refused the request ({code})."


def _failure(kind: str, *, write: bool, upstream_status: int | None = None, retryable: bool | None = None,
             code: str | None = None, sent: bool | None = None) -> DispatchError:
    """`sent`: did the request possibly reach them? Default: yes for a timeout or a 5xx, no for a refused connection."""
    default_code, message, default_retry = _FAILURE_MESSAGES[kind]
    reached = (kind in {TIMEOUT, UPSTREAM}) if sent is None else sent
    uncertain = write and reached
    return DispatchError(kind, code or default_code, message + (_UNCERTAIN_SUFFIX if uncertain else ""),
                         upstream_status=upstream_status, retryable=default_retry if retryable is None else retryable,
                         uncertain=uncertain)


def interpret_error(status: int, body, *, write: bool) -> DispatchError:
    """Turn a non-2xx answer into a DispatchError. `body` is the parsed JSON or None."""
    code = body.get("code") if isinstance(body, dict) else None
    code = code if isinstance(code, str) and _CODE.match(code) else None
    detail = body.get("detail") if isinstance(body, dict) else None
    extra = _safe_extra(body.get("extra")) if isinstance(body, dict) else {}

    if status == 401 or (status == 503 and code == "NOT_CONFIGURED") or (status == 403 and code in {"FORBIDDEN", "INVALID_INTEGRATION_KEY"}):
        return _failure(AUTH, write=write, upstream_status=status)
    if status >= 500:
        return _failure(UPSTREAM, write=write, upstream_status=status)
    if status == 429:
        return _failure(UPSTREAM, write=False, upstream_status=status, retryable=True)
    if code and status in {404, 409, 422}:
        # a documented business code: pass it through, in our words
        if status == 422 and code not in {"SERIOUS_INCIDENT_NOT_DISPATCHABLE", "INVALID_COORDINATES"}:
            return _failure(CONTRACT, write=write, upstream_status=status)
        return DispatchError(BUSINESS, code, _business_message(code, detail, extra), upstream_status=status,
                             retryable=code in RETRYABLE_BUSINESS, extra=extra)
    if status == 403 and code:                      # e.g. SOURCE_NOT_ALLOWED: our key may not do this
        return _failure(AUTH, write=write, upstream_status=status)
    return _failure(CONTRACT, write=write, upstream_status=status)    # 400 / 422 list / 404 with no code ...


# ---------------------------------------------------------------- reading a recommendation
_RULE_PHRASES = {          # read as: "<n> truck(s) <phrase>"
    "INSUFFICIENT_CAPACITY": "with too little free capacity",
    "EXCEEDS_MAX_CAPACITY": "that can never carry this much (the job would have to be split)",
    "TRUCK_NOT_ACTIVE": "not on duty",
    "GPS_NOT_FRESH": "with no recent GPS position",
    "NO_DRIVER": "with no driver linked",
    "WASTE_TYPE_MISMATCH": "not suited to this type of waste",
    "TOO_MANY_ASSIGNMENTS": "already at the maximum number of jobs",
    "ALREADY_ASSIGNED_TO_REQUEST": "already assigned to this request",
}


def summarize_rejections(rejected) -> tuple[list[dict], str]:
    """(safe list of {truck_id, reasons:[{code, message}]}, one plain sentence for the officer)."""
    safe: list[dict] = []
    if isinstance(rejected, list):
        for item in rejected[:20]:
            if not isinstance(item, dict) or not isinstance(item.get("truck_id"), str):
                continue
            reasons = []
            for reason in (item.get("reasons") or [])[:5]:
                if isinstance(reason, dict) and isinstance(reason.get("code"), str) and _CODE.match(reason["code"]):
                    reasons.append({"code": reason["code"], "message": clean_text(reason.get("message", ""), 160)})
            safe.append({"truck_id": clean_text(item["truck_id"], 20), "reasons": reasons})
    if not safe:
        return safe, "No truck can take this collection right now: the dispatch service reports no trucks to consider."
    counts: dict[str, int] = {}
    for item in safe:
        for code in {r["code"] for r in item["reasons"]}:
            counts[code] = counts.get(code, 0) + 1
    parts = [f"{n} truck{'s' if n != 1 else ''} {_RULE_PHRASES.get(code, 'not eligible (' + code + ')')}"
             for code, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))]
    return safe, "No truck can take this collection right now. Considered: " + "; ".join(parts) + ". Try again when the fleet changes."


def interpret_recommendation(result: dict) -> dict:
    """Reduce Member 2's create/refresh answer to what Member 3 stores.

    outcome: RECOMMENDED | NO_TRUCK_AVAILABLE | UNAVAILABLE.
    recommendation_version is kept ONLY when it can be trusted: Member 2 reports 0 for a request that
    is already assigned (nothing was recomputed), and sending that on approve would be refused as stale.
    """
    status = result.get("status")
    truck = result.get("recommended_truck")
    already_assigned = status in {"ASSIGNED", "IN_PROGRESS"}
    version = result.get("recommendation_version")
    version = version if isinstance(version, int) and not isinstance(version, bool) and version > 0 and not already_assigned else None
    out = {"request_id": str(result["request_id"]), "upstream_status": status if isinstance(status, str) else None,
           "version": version, "truck": None, "rejected": [], "message": None}
    if isinstance(truck, dict) and truck.get("truck_id"):
        out["outcome"] = "RECOMMENDED"
        out["truck"] = truck
        out["message"] = ("The dispatch service already shows this request as assigned to this truck. Approving confirms it here."
                          if already_assigned else None)
    elif status == "NO_TRUCK_AVAILABLE":
        out["outcome"] = "NO_TRUCK_AVAILABLE"
        out["rejected"], out["message"] = summarize_rejections(result.get("rejected"))
    else:
        out["outcome"] = "UNAVAILABLE"
        out["message"] = "The dispatch service has not produced a truck recommendation yet. Try again in a moment."
    return out


# ---------------------------------------------------------------- reading the fleet's own status
REQUEST_STATUSES = frozenset({"OPEN", "PENDING_APPROVAL", "NO_TRUCK_AVAILABLE", "ASSIGNED", "IN_PROGRESS", "COLLECTED", "CANCELLED"})
ASSIGNMENT_STATUSES = frozenset({"ASSIGNED", "ACCEPTED", "EN_ROUTE", "ARRIVED", "COMPLETED", "CANCELLED", "DECLINED"})
# The truck is on its way or at the site: Member 2 refuses a source-key cancel (409 REQUEST_IN_PROGRESS).
UNDERWAY_ASSIGNMENT_STATUSES = frozenset({"EN_ROUTE", "ARRIVED"})
# The request has no active truck and is waiting for a (new) recommendation / approval.
AWAITING_REQUEST_STATUSES = frozenset({"OPEN", "PENDING_APPROVAL", "NO_TRUCK_AVAILABLE"})
# Used with fullmatch only: `$` would also accept a trailing newline. Never trimmed or case-folded: a code that needs repair is not a code.
_TRUCK_CODE = re.compile(r"[A-Z0-9][A-Z0-9-]{1,19}")                                     # their fleet_trucks.truck_code check
_TIMESTAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]{1,9})?(Z|[+-][0-9]{2}(:?[0-9]{2})?)")


def _enum(value, allowed) -> str | None:
    return value if isinstance(value, str) and value in allowed else None


def _is_assignment_status(value) -> bool:
    return isinstance(value, str) and value in ASSIGNMENT_STATUSES


def _is_truck_code(value) -> bool:
    return isinstance(value, str) and _TRUCK_CODE.fullmatch(value) is not None


def _is_timestamp(value) -> bool:
    """An ISO 8601 date-time with an offset (their `cancelled_at` is a timestamptz)."""
    if not isinstance(value, str) or not _TIMESTAMP.fullmatch(value):
        return False
    try:
        datetime.fromisoformat(value)
    except ValueError:                      # well shaped but not a real moment (month 13 ...)
        return False
    return True


def _read_fleet_fields(body: dict) -> tuple[dict, list[str]]:
    """(assignment_status / truck_id / cancelled_at, names of the fields that are malformed or contradict each other).

    The assignment can be told twice: flat (`assignment_status`, `truck_id`: what Member 2 sends) and nested (`assignment.status`,
    `assignment.truck_id`: the older documented shape). A field is read from whichever is PRESENT. A present value must be valid or null
    (null = never assigned), and when both are present they must be identical. An invalid or contradicted field is None: a flat value is never
    repaired by the nested one, nor the reverse. An absent field is simply unknown.
    """
    bad: list[str] = []
    nested = body.get("assignment")
    if nested is not None and not isinstance(nested, dict):
        bad.append("assignment")
    out = {}
    for field, nested_field, valid in (("assignment_status", "status", _is_assignment_status), ("truck_id", "truck_id", _is_truck_code)):
        told = [body[field]] if field in body else []
        if isinstance(nested, dict) and nested_field in nested:
            told.append(nested[nested_field])
        elif "assignment" in body and nested is None and told and told[0] is not None:
            told.append(None)                               # "there is no assignment" beside a flat value
        sound = all(value is None or valid(value) for value in told) and all(value == told[0] for value in told)
        if not sound:
            bad.append(field)
        out[field] = told[0] if told and sound else None
    cancelled_at = body.get("cancelled_at")
    if cancelled_at is not None and not _is_timestamp(cancelled_at):
        bad.append("cancelled_at")
        cancelled_at = None
    out["cancelled_at"] = cancelled_at
    return out, bad


def fleet_record_problems(body) -> list[str]:
    """What is wrong with a status answer that would be used as PROOF. Empty = every field present is well formed and consistent (absent
    fields are not a problem here; the completion rule requires the ones it needs). Never raises."""
    return _read_fleet_fields(body)[1] if isinstance(body, dict) else ["body"]


def interpret_fleet_status(body) -> dict:
    """Reduce Member 2's GET /requests/{id} answer to the few facts we act on. Never raises.

    Reads the additive fields (`assignment_status`, `truck_id`, `cancelled_at`, top level), or the nested `assignment` object where the flat
    ones are absent, and otherwise the request `status` alone (Member 2's code before Phase 6A; their SQL sets the request to IN_PROGRESS
    when the driver goes en route). Malformed or contradictory values are dropped (see _read_fleet_fields), so a surprise from upstream can
    neither crash us nor reach an official. A caller that treats the answer as proof must ALSO check fleet_record_problems: a dropped
    value looks the same as an absent one here.
    """
    body = body if isinstance(body, dict) else {}
    fields = _read_fleet_fields(body)[0]
    request_status = _enum(body.get("status"), REQUEST_STATUSES)
    assignment_status = fields["assignment_status"]
    return {
        "request_status": request_status,
        "assignment_status": assignment_status,
        "truck_id": fields["truck_id"],
        "cancelled_at": fields["cancelled_at"],
        "underway": assignment_status in UNDERWAY_ASSIGNMENT_STATUSES or request_status == "IN_PROGRESS",
        "awaiting": request_status in AWAITING_REQUEST_STATUSES,
    }


def _count(value) -> int | None:
    """A non-negative whole number, or None. A bool, a string, a float, a negative or an absurd number is NOT a count."""
    return value if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 1_000_000 else None


def interpret_follow_ups(body) -> dict:
    """The finalized follow-up counts of Member 2's GET /requests/{id} (docs/member2/API_CONTRACT.md section 18-19): how many descendants
    of this request (leftover / driver-assistance requests, any depth) are still open and how many an official cancelled.

      open       descendants not yet COLLECTED / CANCELLED: waste is still owed or on its way
      cancelled  descendants an official CANCELLED: that waste will not be collected by the fleet
      known      True only when BOTH numbers are present and valid. A missing or malformed number is never read as 0: a caller that needs
                 to know "nothing is left" must refuse to act when `known` is False.

    Counts only: no child id or detail is ever exposed by the fleet service, and none is read here. Never raises."""
    body = body if isinstance(body, dict) else {}
    opened, cancelled = _count(body.get("open_follow_ups")), _count(body.get("cancelled_follow_ups"))
    return {"open": opened, "cancelled": cancelled, "known": opened is not None and cancelled is not None}


def interpret_fleet_identity(body) -> dict:
    """Whose request the status answer is about (Member 2's flat answer carries `request_id`, `source`, `source_id`).
    Kept apart from interpret_fleet_status so that function's result is unchanged. Never raises; a missing or odd
    value is None, which a caller must treat as "cannot verify"."""
    body = body if isinstance(body, dict) else {}
    pick = lambda key, limit: body[key][:limit] if isinstance(body.get(key), str) and body[key].strip() else None   # noqa: E731
    return {"request_id": pick("request_id", 30), "source": pick("source", 30), "source_id": pick("source_id", 64)}


# ---------------------------------------------------------------- clients
class MockDispatchClient:
    """Stand-in used while DISPATCH_API_URL is empty. Always succeeds."""
    is_mock = True

    def request_recommendation(self, payload: dict) -> dict:
        return {
            "request_id": f"MOCK-{payload['reference']}",
            "status": "PENDING_APPROVAL",
            "recommendation_version": 1,
            "recommended_truck": {
                "truck_id": "MOCK-TRK-01",
                "registration": "KA-01-MOCK-0001",
                "driver_name": "Sample Driver",
                "distance_km": 2.0,
                "available_capacity_kg": 800,
                "eta_minutes": 15,
            },
        }

    def approve(self, request_id: str, truck_id: str | None = None, recommendation_version: int | None = None) -> dict:
        return {"request_id": request_id, "status": "APPROVED"}

    def cancel(self, request_id: str, reason: str) -> dict:
        return {"request_id": request_id, "status": "CANCELLED", "released_kg": 0}

    def get_status(self, request_id: str) -> dict:
        return {"request_id": request_id, "status": "PENDING_APPROVAL"}


class HttpDispatchClient:
    is_mock = False
    # Callback verification only (get_status_for_verification). Connect applies to the TCP connect and again to a TLS handshake; the
    # deadline covers everything from name lookup to the last byte of the body.
    verification_connect_timeout = 3.0
    verification_deadline = 10.0

    def __init__(self, base_url: str, api_key: str, *, timeout: float = 15, http: httpx.Client | None = None):
        self.base_url = base_url.rstrip("/")
        self.headers = {"X-Integration-Key": api_key} if api_key else {}
        self.timeout = httpx.Timeout(timeout, connect=min(timeout, 5.0))
        self._http = http          # tests inject a client (MockTransport, or a TestClient for Member 2's app)

    def _request(self, method: str, url: str, json: dict | None) -> httpx.Response:
        if self._http is not None:       # an injected client owns its own timeouts
            return self._http.request(method, url, json=json, headers=self.headers)
        with httpx.Client() as client:
            return client.request(method, url, json=json, headers=self.headers, timeout=self.timeout)

    def _require_key(self) -> None:
        if not self.headers:
            # never send an unauthenticated call; Member 2 would answer 401 anyway
            raise DispatchError(AUTH, "DISPATCH_AUTH_ERROR", _FAILURE_MESSAGES[AUTH][1], retryable=False)

    def _call(self, method: str, path: str, json: dict | None = None, *, write: bool = True) -> dict:
        self._require_key()
        url = f"{self.base_url}{path}"
        response = None
        for attempt in (1, 2):
            try:
                response = self._request(method, url, json)
                break
            except (httpx.ConnectError, httpx.ConnectTimeout) as error:
                # the request never reached them, and every call we make is repeatable: one quiet retry
                log.warning("dispatch %s %s: could not connect (%s), attempt %s", method, _log_path(path), type(error).__name__, attempt)
                if attempt == 2:
                    raise _failure(NETWORK, write=write) from None
            except (httpx.ReadTimeout, httpx.WriteTimeout, httpx.PoolTimeout) as error:
                log.warning("dispatch %s %s: timed out (%s)", method, _log_path(path), type(error).__name__)
                raise _failure(TIMEOUT, write=write) from None
            except httpx.HTTPError as error:        # dropped mid-flight, protocol errors ...
                log.warning("dispatch %s %s: transport failure (%s)", method, _log_path(path), type(error).__name__)
                raise _failure(NETWORK, write=write, sent=True) from None
        return self._answer(method, path, response, write=write)

    def _answer(self, method: str, path: str, response: httpx.Response, *, write: bool) -> dict:
        body = None
        try:
            body = response.json()
        except ValueError:
            pass
        if 200 <= response.status_code < 300:
            if not isinstance(body, dict):
                log.error("dispatch %s %s answered %s with a body that is not a JSON object", method, _log_path(path), response.status_code)
                raise _failure(UPSTREAM, write=write, upstream_status=response.status_code)
            return body
        error = interpret_error(response.status_code, body, write=write)
        log.warning("dispatch %s %s -> %s %s (%s)", method, _log_path(path), response.status_code, error.code, error.kind)
        raise error

    # -- the four calls ---------------------------------------------------
    def request_recommendation(self, payload: dict) -> dict:
        result = self._call("POST", "/api/dispatch/requests", payload)
        if not result.get("request_id"):
            raise _failure(UPSTREAM, write=True, code="DISPATCH_NO_REQUEST_ID")
        return result

    def approve(self, request_id: str, truck_id: str | None = None, recommendation_version: int | None = None) -> dict:
        body = {}
        if truck_id:
            body["truck_id"] = truck_id               # M3-R2: the truck the officer saw is the truck reserved
        if recommendation_version is not None:
            body["recommendation_version"] = recommendation_version
        return self._call("POST", f"/api/dispatch/requests/{quote(request_id, safe='')}/approve", body or None)

    def cancel(self, request_id: str, reason: str) -> dict:
        return self._call("POST", f"/api/dispatch/requests/{quote(request_id, safe='')}/cancel", {"reason": reason})

    def get_status(self, request_id: str) -> dict:
        return self._call("GET", f"/api/dispatch/requests/{quote(request_id, safe='')}", write=False)

    # -- the read that verifies a collection callback ---------------------
    async def _get_within_deadline(self, url: str) -> httpx.Response:
        async def get():
            timeout = httpx.Timeout(self.verification_deadline, connect=self.verification_connect_timeout)
            async with httpx.AsyncClient(timeout=timeout) as client:
                return await client.get(url, headers=self.headers)
        return await asyncio.wait_for(get(), self.verification_deadline)     # cancels the request, whatever stage it is in

    def get_status_for_verification(self, request_id: str) -> dict:
        """get_status for a callback delivery: ONE attempt, no retry, and a real overall deadline (httpx's own timeouts restart on every
        chunk received, so a slow answer could outlast them). Any failure is a DispatchError, so nothing is applied. Sync callers only."""
        self._require_key()
        path = f"/api/dispatch/requests/{quote(request_id, safe='')}"
        url = f"{self.base_url}{path}"
        loop = None
        started = time.monotonic()
        try:
            if self._http is not None:       # an injected client (tests) owns its own timeouts
                response = self._http.request("GET", url, headers=self.headers)
            else:
                # our own loop, not asyncio.run: closing it does not wait for a name lookup that is still blocked in a thread
                loop = asyncio.new_event_loop()
                response = loop.run_until_complete(self._get_within_deadline(url))
                if time.monotonic() - started > self.verification_deadline:
                    raise TimeoutError
        except (TimeoutError, asyncio.TimeoutError, httpx.TimeoutException) as error:
            log.warning("dispatch verification read %s: timed out (%s)", _log_path(path), type(error).__name__)
            raise _failure(TIMEOUT, write=False) from None
        except httpx.HTTPError as error:
            log.warning("dispatch verification read %s: transport failure (%s)", _log_path(path), type(error).__name__)
            raise _failure(NETWORK, write=False) from None
        finally:
            if loop is not None:
                loop.close()
        return self._answer("GET", path, response, write=False)


def read_for_verification(dispatcher, request_id: str) -> dict:
    """The status read of a callback delivery: the bounded one where the client has it (a test double or the sample client has only get_status)."""
    read = getattr(dispatcher, "get_status_for_verification", None) or dispatcher.get_status
    return read(request_id)


def _log_path(path: str) -> str:
    return re.sub(r"/requests/[^/]+", "/requests/{id}", path)    # request ids stay out of the logs' paths


def get_dispatch_client():
    settings = get_settings()
    if settings.dispatch_api_url:
        return HttpDispatchClient(settings.dispatch_api_url, settings.dispatch_api_key,
                                  timeout=settings.dispatch_timeout_seconds)
    return MockDispatchClient()
