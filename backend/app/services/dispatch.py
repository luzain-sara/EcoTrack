"""Adapter for Member 2's truck dispatch service.

Member 3 does NOT choose trucks. We send the verified complaint to Member 2 and show what comes
back. Until DISPATCH_API_URL is set, the MOCK client below returns a fixed sample truck,
clearly flagged is_mock=True.

Contract (Member 2's docs/member2/API_CONTRACT.md; summary in docs/API.md):
  POST {url}/api/dispatch/requests                       create / refresh (idempotent per source_id)
  POST {url}/api/dispatch/requests/{id}/approve          {truck_id?, recommendation_version?}
  POST {url}/api/dispatch/requests/{id}/cancel           {reason}
  GET  {url}/api/dispatch/requests/{id}                  status (used to reconcile)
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
"""
import logging
import re
from urllib.parse import quote

import httpx

from app.config import get_settings

log = logging.getLogger("dispatch")

BUSINESS, NETWORK, TIMEOUT, UPSTREAM, AUTH, CONTRACT = (
    "BUSINESS", "NETWORK", "TIMEOUT", "UPSTREAM", "AUTH", "CONTRACT")

_CODE = re.compile(r"^[A-Z][A-Z0-9_]{2,59}$")
_SAFE_EXTRA_KEYS = {"available_kg", "required_kg", "current_version", "status", "max_actual_kg"}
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


def _safe_extra(extra) -> dict:
    if not isinstance(extra, dict):
        return {}
    out = {}
    for key, value in extra.items():
        if key in _SAFE_EXTRA_KEYS and isinstance(value, (int, float, str)) and not isinstance(value, bool):
            out[key] = value if not isinstance(value, str) else clean_text(value, 40)
        elif key == "reasons" and isinstance(value, list):     # TRUCK_NOT_ELIGIBLE: failing rule codes
            out["reasons"] = [v for v in value if isinstance(v, str) and _CODE.match(v)][:10]
    return out


def _business_message(code: str, detail, extra: dict) -> str:
    template = BUSINESS_MESSAGES.get(code)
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

    def _call(self, method: str, path: str, json: dict | None = None, *, write: bool = True) -> dict:
        if not self.headers:
            # never send an unauthenticated call; Member 2 would answer 401 anyway
            raise DispatchError(AUTH, "DISPATCH_AUTH_ERROR", _FAILURE_MESSAGES[AUTH][1], retryable=False)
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


def _log_path(path: str) -> str:
    return re.sub(r"/requests/[^/]+", "/requests/{id}", path)    # request ids stay out of the logs' paths


def get_dispatch_client():
    settings = get_settings()
    if settings.dispatch_api_url:
        return HttpDispatchClient(settings.dispatch_api_url, settings.dispatch_api_key,
                                  timeout=settings.dispatch_timeout_seconds)
    return MockDispatchClient()
