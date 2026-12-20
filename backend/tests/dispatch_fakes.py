"""MOCK of Member 2's fleet service, for tests only. NOT Member 2's code.

It models the behaviour Member 2 DOCUMENTED in docs/member2/API_CONTRACT.md (read from
origin/feature/truck-dispatch@8f4dc7d): create is idempotent on source_id, approve is version-checked
and replays for the same truck, cancel releases reserved capacity exactly once and replays, a
collected request cannot be cancelled. Errors are built with the REAL error-interpretation code in
app.services.dispatch from the same JSON bodies Member 2 documents, so the mapping is exercised.

Also modelled, from what Member 2 has AGREED BUT NOT YET PUSHED (so everything below is mock-tested only):
  * a source-key cancel of a request whose truck is EN_ROUTE / ARRIVED -> 409 REQUEST_IN_PROGRESS  (guard_in_progress)
  * additive status fields `truck_id`, `assignment_status`, `cancelled_at`                          (additive_fields)
  * a fleet ADMIN cancelling an assignment: the request returns to OPEN, the capacity is released and a new
    approval is needed (this part IS in their pushed contract, section 4).
With additive_fields=False the status answer is exactly what their pushed code returns today (request status only).

What it cannot show: that Member 2's real service behaves like this. That is covered separately by
tests/integration_member2/ (run against their actual routes) and still needs a real deployment.
"""
from app.services import dispatch
from app.services.dispatch import DispatchError, interpret_error


def refusal(status: int, code: str, detail: str = "refused", extra: dict | None = None) -> DispatchError:
    body = {"detail": detail, "code": code}
    if extra:
        body["extra"] = extra
    return interpret_error(status, body, write=True)


def timeout() -> DispatchError:
    return dispatch._failure(dispatch.TIMEOUT, write=True)


def read_timeout() -> DispatchError:
    """A timeout on a READ (GET status): the real client reports it as not uncertain, because nothing could have changed."""
    return dispatch._failure(dispatch.TIMEOUT, write=False)


def unreachable() -> DispatchError:
    return dispatch._failure(dispatch.NETWORK, write=True)


def upstream_failure() -> DispatchError:
    return dispatch._failure(dispatch.UPSTREAM, write=True, upstream_status=500)


NEEDS_KG = 180


class FakeFleet:
    is_mock = False

    def __init__(self, trucks: dict[str, int] | None = None, *, guard_in_progress: bool = True, additive_fields: bool = True):
        self.guard_in_progress = guard_in_progress
        self.additive_fields = additive_fields
        self.free = dict(trucks or {"TR-001": 50, "TR-002": 200, "TR-003": 300})    # free capacity per truck, kg
        self.requests: dict[str, dict] = {}
        self.calls: list[tuple[str, dict]] = []
        self._failures: dict[str, list[tuple[DispatchError, bool]]] = {}
        self._seq = 5000
        self.version = 0

    # ---------------------------------------------------------- test controls
    def fail(self, op: str, error: DispatchError, *, applied: bool = False):
        """Make the next `op` call fail. applied=True: the effect HAPPENS first (a timeout after commit)."""
        self._failures.setdefault(op, []).append((error, applied))

    def count(self, op: str) -> int:
        return sum(1 for name, _ in self.calls if name == op)

    def reserved(self) -> int:
        return sum(r["reserved"] for r in self.requests.values() if r["status"] in {"ASSIGNED", "IN_PROGRESS"})

    def by_source(self, source_id: str) -> dict | None:
        return next((r for r in self.requests.values() if r["source_id"] == source_id), None)

    def start(self, request_id):          # a driver sets en-route
        self.requests[request_id]["status"] = "IN_PROGRESS"
        self.requests[request_id]["assignment_status"] = "EN_ROUTE"

    def arrive(self, request_id):         # ... and arrives at the site
        self.requests[request_id]["assignment_status"] = "ARRIVED"

    def admin_cancel_assignment(self, request_id, *, then="OPEN"):
        """A fleet administrator cancels the assignment from THEIR dashboard: capacity is released, the request
        returns to OPEN (or `then`) and needs a new approval. The complaint side hears nothing."""
        req = self.requests[request_id]
        assert req["status"] in {"ASSIGNED", "IN_PROGRESS"}, req["status"]
        self.free[req["truck"]] += req["reserved"]
        req.update(status=then, truck=None, reserved=0, assignment_status="CANCELLED", cancelled_at="2026-12-20T10:00:00Z")

    def admin_approve(self, request_id, truck):
        """Their dashboard re-approves (allowed after a cancelled assignment). The complaint side hears nothing."""
        req = self.requests[request_id]
        self.free[truck] -= NEEDS_KG
        req.update(status="ASSIGNED", truck=truck, reserved=NEEDS_KG, assignment_status="ASSIGNED", cancelled_at=None)

    def collect(self, request_id):        # a driver completes: capacity stays used (it is now load)
        self.requests[request_id]["status"] = "COLLECTED"
        self.requests[request_id]["assignment_status"] = "COMPLETED"      # the contract: the most recent assignment is reported

    # ---------------------------------------------------------- the four calls
    def _enter(self, op: str, **args):
        self.calls.append((op, args))
        queue = self._failures.get(op)
        return queue.pop(0) if queue else None

    def _finish(self, failure, effect):
        if failure is None:
            return effect()
        error, applied = failure
        if applied:
            effect()
        raise error

    def request_recommendation(self, payload: dict) -> dict:
        failure = self._enter("create", payload=payload)
        return self._finish(failure, lambda: self._create(payload))

    def approve(self, request_id: str, truck_id: str | None = None, recommendation_version: int | None = None) -> dict:
        failure = self._enter("approve", request_id=request_id, truck_id=truck_id, version=recommendation_version)
        return self._finish(failure, lambda: self._approve(request_id, truck_id, recommendation_version))

    def cancel(self, request_id: str, reason: str) -> dict:
        failure = self._enter("cancel", request_id=request_id, reason=reason)
        return self._finish(failure, lambda: self._cancel(request_id))

    def get_status(self, request_id: str) -> dict:
        failure = self._enter("status", request_id=request_id)
        return self._finish(failure, lambda: self._status(request_id))

    # ---------------------------------------------------------- behaviour (per the documented contract)
    def _get(self, request_id):
        if request_id not in self.requests:
            raise refusal(404, "REQUEST_NOT_FOUND", "Request not found")
        return self.requests[request_id]

    def _create(self, payload):
        existing = self.by_source(payload["source_id"])
        if existing and existing["status"] == "COLLECTED":
            raise refusal(409, "REQUEST_ALREADY_COLLECTED", "already collected")
        if existing is None:
            self._seq += 1
            existing = {"request_id": f"DR-{self._seq}", "source_id": payload["source_id"], "status": "OPEN",
                        "truck": None, "reserved": 0, "version": 0,
                        "assignment_status": None, "cancelled_at": None}
            self.requests[existing["request_id"]] = existing
        elif existing["status"] == "CANCELLED":
            existing["status"] = "OPEN"                       # re-opened with the SAME id
        if existing["status"] in {"ASSIGNED", "IN_PROGRESS"}:
            return {"request_id": existing["request_id"], "status": existing["status"], "recommendation_version": 0,
                    "recommended_truck": self._truck_view(existing["truck"])}
        candidates = [code for code, free in sorted(self.free.items()) if free >= NEEDS_KG]
        if not candidates:
            existing["status"] = "NO_TRUCK_AVAILABLE"
            self.version += 1
            existing["version"] = self.version
            return {"request_id": existing["request_id"], "status": "NO_TRUCK_AVAILABLE", "recommended_truck": None,
                    "recommendation_version": existing["version"],
                    "rejected": [{"truck_id": code, "reasons": [{"code": "INSUFFICIENT_CAPACITY",
                                  "message": f"Needs {NEEDS_KG} kg but only {free} kg free"}]} for code, free in sorted(self.free.items())]}
        existing["status"], existing["truck"] = "PENDING_APPROVAL", candidates[0]
        self.version += 1
        existing["version"] = self.version
        return {"request_id": existing["request_id"], "status": "PENDING_APPROVAL", "recommendation_version": existing["version"],
                "recommended_truck": self._truck_view(candidates[0])}

    def _truck_view(self, code):
        return {"truck_id": code, "registration": f"KA-01-{code}", "driver_name": "Driver", "distance_km": 1.5,
                "available_capacity_kg": self.free[code], "eta_minutes": 5}

    def _approve(self, request_id, truck_id, version):
        req = self._get(request_id)
        if version is not None and version != req["version"]:
            raise refusal(409, "STALE_RECOMMENDATION", "changed", {"current_version": req["version"]})
        code = truck_id or req["truck"]
        if code is None:
            raise refusal(409, "NO_RECOMMENDATION")
        if req["status"] in {"ASSIGNED", "IN_PROGRESS"}:
            if req["truck"] == code:
                return {"request_id": request_id, "status": req["status"], "idempotent_replay": True}
            raise refusal(409, "ALREADY_ASSIGNED")
        if req["status"] == "COLLECTED":
            raise refusal(409, "REQUEST_ALREADY_COLLECTED")
        if req["status"] not in {"OPEN", "PENDING_APPROVAL", "NO_TRUCK_AVAILABLE"}:
            raise refusal(409, "REQUEST_NOT_APPROVABLE", extra={"status": req["status"]})
        if self.free.get(code, 0) < NEEDS_KG:
            raise refusal(409, "INSUFFICIENT_CAPACITY", "no room", {"available_kg": self.free.get(code, 0), "required_kg": NEEDS_KG})
        self.free[code] -= NEEDS_KG
        req.update(status="ASSIGNED", truck=code, reserved=NEEDS_KG, assignment_status="ASSIGNED", cancelled_at=None)
        return {"request_id": request_id, "status": "ASSIGNED", "idempotent_replay": False}

    def _cancel(self, request_id):
        req = self._get(request_id)
        if req["status"] == "COLLECTED":
            raise refusal(409, "REQUEST_ALREADY_COLLECTED")
        if req["status"] == "CANCELLED":
            return {"request_id": request_id, "status": "CANCELLED", "released_kg": 0}
        if self.guard_in_progress and req["status"] == "IN_PROGRESS":
            raise refusal(409, "REQUEST_IN_PROGRESS", "The driver is already en route", {"status": req["assignment_status"]})
        released = 0
        if req["status"] in {"ASSIGNED", "IN_PROGRESS"}:
            self.free[req["truck"]] += req["reserved"]
            released, req["reserved"] = req["reserved"], 0
        req["status"] = "CANCELLED"
        return {"request_id": request_id, "status": "CANCELLED", "released_kg": released}

    def _status(self, request_id):
        req = self._get(request_id)
        out = {"request_id": request_id, "source": "CITIZEN_COMPLAINT", "status": req["status"], "source_id": req["source_id"]}
        if self.additive_fields:
            out |= {"truck_id": req["truck"], "assignment_status": req["assignment_status"], "cancelled_at": req["cancelled_at"]}
        return out
