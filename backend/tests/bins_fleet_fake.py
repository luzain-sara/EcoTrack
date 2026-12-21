"""A MOCK of Member 2's fleet service as it behaves for SMART_BIN requests. NOT Member 2's code.

Every rule below was read from her code on origin/feature/truck-dispatch (89995ea) and is the behaviour this module depends on:
  * create is idempotent on (source, source_id) while the request is not COLLECTED: a repeat POST while OPEN / PENDING_APPROVAL /
    NO_TRUCK_AVAILABLE refreshes the estimate, while ASSIGNED / IN_PROGRESS it returns the request unchanged, a CANCELLED request is re-opened;
  * a COLLECTED request frees the key, so a later POST for the same bin creates a NEW request (SMART_BIN has no REQUEST_ALREADY_COLLECTED);
  * estimated_quantity_kg must be > 0 and <= 2000 (anything else is a 422 validation error);
  * the status read is flat and carries truck_id, assignment_status and cancelled_at, and NOTHING about a leftover or child request;
  * a key caller cannot cancel once the truck is EN_ROUTE / ARRIVED (409 REQUEST_IN_PROGRESS) or after collection (409 REQUEST_ALREADY_COLLECTED).
Errors are built with the REAL error-interpretation code (tests/dispatch_fakes.py -> app.services.dispatch), so the mapping is exercised.
It cannot prove that Member 2's real service behaves like this: tests/test_smartbins_real_fleet_routes.py drives her real routes, and a hosted
run is still required (docs/HOSTED_VERIFICATION_CHECKLIST.md).
"""
import pytest

from app.smartbins import collection_routes, dispatcher
from app.smartbins.settings import get_bin_settings
from tests.bins_fakes import tick  # noqa: F401  (fixture)
from tests.dispatch_fakes import refusal, timeout, unreachable, upstream_failure  # noqa: F401

FLEET_KEY = "test-fleet-key-do-not-leak"


class FakeFleet:
    def __init__(self, clock):
        self.clock = clock
        self.requests: list[dict] = []
        self.calls: list[tuple[str, object]] = []
        self.seq = 5000
        self.no_truck = False
        self.follow_up_open: set[str] = set()   # bins whose earlier collection has an open descendant: a NEW request for them is a 409 FOLLOW_UP_OPEN
        self.script: dict[str, list[tuple[str, Exception]]] = {}
        self.during_post = None            # a callable run once while a POST is "in flight" (another worker acting at that moment)

    # -------------------------------------------------------------- failure injection
    def fail(self, method: str, error: Exception, *, times: int = 1, after_effect: bool = False):
        """The next `times` calls of `method` raise `error`. With after_effect the call is carried out FIRST (a lost response)."""
        self.script.setdefault(method, []).extend([("lose" if after_effect else "raise", error)] * times)

    def _step(self, method: str):
        queue = self.script.get(method)
        return queue.pop(0) if queue else None

    def calls_of(self, method: str) -> list:
        return [payload for name, payload in self.calls if name == method]

    # -------------------------------------------------------------- the API the SMART_BIN client uses
    def request_recommendation(self, payload: dict) -> dict:
        self.calls.append(("POST", dict(payload)))
        step = self._step("POST")
        if self.during_post is not None:
            hook, self.during_post = self.during_post, None
            hook()
        if step and step[0] == "raise":
            raise step[1]
        result = self._create(payload)
        if step and step[0] == "lose":
            raise step[1]
        return result

    def get_status(self, request_id: str) -> dict:
        self.calls.append(("GET", request_id))
        step = self._step("GET")
        if step:
            raise step[1]
        return self._view(self._find(request_id))

    def list_requests(self, source_id: str) -> list[dict]:
        self.calls.append(("LIST", source_id))
        step = self._step("LIST")
        if step:
            raise step[1]
        return [self._view(r) for r in reversed(self.requests) if r["source_id"] == source_id and r["source"] == "SMART_BIN"]

    def cancel(self, request_id: str, reason: str) -> dict:
        self.calls.append(("CANCEL", (request_id, reason)))
        step = self._step("CANCEL")
        if step and step[0] == "raise":
            raise step[1]
        record = self._find(request_id)
        if record["status"] == "COLLECTED":
            raise refusal(409, "REQUEST_ALREADY_COLLECTED")
        if record["assignment_status"] in ("EN_ROUTE", "ARRIVED"):
            raise refusal(409, "REQUEST_IN_PROGRESS")
        if record["status"] != "CANCELLED":
            record.update(status="CANCELLED", cancelled_at=self.clock.iso(), assignment_status="CANCELLED" if record["truck_id"] else None)
        if step and step[0] == "lose":
            raise step[1]
        return {"request_id": request_id, "status": "CANCELLED", "released_kg": 0}

    # NO approve(): this integration never approves, and a test that calls it fails with AttributeError.

    # -------------------------------------------------------------- the fleet's own state changes (what staff and drivers do)
    def assign(self, request_id: str, truck: str = "TR-001"):
        record = self._find(request_id)
        record.update(status="ASSIGNED", truck_id=truck, assignment_status="ASSIGNED")

    def start(self, request_id: str):
        self._find(request_id).update(status="IN_PROGRESS", assignment_status="EN_ROUTE")

    def reassign(self, request_id: str, truck: str):
        self._find(request_id).update(status="ASSIGNED", truck_id=truck, assignment_status="ASSIGNED")

    def cancel_assignment(self, request_id: str):
        """A fleet officer cancels the assignment: the request goes back to waiting for a recommendation."""
        self._find(request_id).update(status="OPEN", assignment_status="CANCELLED")

    def approve_by_officer(self, request_id: str):
        self._find(request_id).update(status="PENDING_APPROVAL")

    def collect(self, request_id: str):
        record = self._find(request_id)
        record.update(status="COLLECTED", assignment_status="COMPLETED" if record["truck_id"] else None)

    def cancel_in_fleet(self, request_id: str):
        self._find(request_id).update(status="CANCELLED", cancelled_at=self.clock.iso())

    # -------------------------------------------------------------- internals
    def _find(self, request_id: str) -> dict:
        for record in self.requests:
            if record["request_id"] == request_id:
                return record
        raise refusal(404, "REQUEST_NOT_FOUND")

    def _view(self, record: dict) -> dict:
        return {k: record[k] for k in ("request_id", "source", "source_id", "reference", "status", "estimated_quantity_kg", "created_at",
                                        "truck_id", "assignment_status", "cancelled_at")}

    def _create(self, payload: dict) -> dict:
        kg = payload.get("estimated_quantity_kg")
        if payload.get("source") != "SMART_BIN" or not payload.get("source_id") or not (isinstance(kg, (int, float)) and 0 < kg <= 2000) \
                or payload.get("category") != "OVERFLOWING_BIN":
            raise refusal(422, "VALIDATION_ERROR", "invalid")
        live = next((r for r in self.requests if r["source"] == "SMART_BIN" and r["source_id"] == payload["source_id"] and r["status"] != "COLLECTED"), None)
        if live is not None:
            if live["status"] in ("OPEN", "PENDING_APPROVAL", "NO_TRUCK_AVAILABLE"):
                live["estimated_quantity_kg"] = kg
            if live["status"] == "CANCELLED":
                live.update(status="OPEN", cancelled_at=None)
            return {**self._view(live), "is_new": False, "recommended_truck": None}
        if payload["source_id"] in self.follow_up_open:        # provisional migration-010 contract: only the 409 and its code are modelled
            raise refusal(409, "FOLLOW_UP_OPEN")
        self.seq += 1
        record = {"request_id": f"DR-{self.seq}", "source": "SMART_BIN", "source_id": payload["source_id"], "reference": payload.get("reference"),
                  "status": "NO_TRUCK_AVAILABLE" if self.no_truck else "PENDING_APPROVAL", "estimated_quantity_kg": kg,
                  "created_at": self.clock.iso(), "truck_id": None, "assignment_status": None, "cancelled_at": None}
        self.requests.append(record)
        return {**self._view(record), "is_new": True, "recommended_truck": None if self.no_truck else {"truck_id": "TR-001"}}


@pytest.fixture
def fleet(tick):
    return FakeFleet(tick)


@pytest.fixture
def enabled(fleet, monkeypatch):
    """The integration switched ON against the fake fleet: URL and key set, the client factory returns the fake."""
    cfg = get_bin_settings()
    monkeypatch.setattr(cfg, "bin_fleet_url", "http://fleet.test")
    monkeypatch.setattr(cfg, "fleet_member1_key", FLEET_KEY)
    for module in (dispatcher, collection_routes):
        monkeypatch.setattr(module, "get_fleet_client", lambda: fleet)
    return fleet


# ---------------------------------------------------------------- a registered bin and a few helpers shared by the dispatch tests
from types import SimpleNamespace  # noqa: E402

from app.smartbins import clock, cycles, dispatcher  # noqa: E402,F811
from tests.bins_fakes import bdb, api, issue_key, reading, register_bin, send  # noqa: E402,F401  (fixtures)

CYCLES = "smart_bin_collection_cycles"


@pytest.fixture
def unit(api, bdb, tick):
    """IND-001: 10 kg waste capacity on a 20 kg load cell; collection at 9 kg. The integration is OFF unless a test also asks for `enabled`."""
    register_bin(api, capacity_kg=10, rated_kg=20)
    return SimpleNamespace(key=issue_key(api), api=api, db=bdb, tick=tick)


def push(unit, weight=None, fill=None, advance=30):
    unit.tick.advance(advance)
    response = send(unit.api, unit.key, reading(weight=weight, fill=fill, distance=None))
    assert response.status_code == 201, response.text
    return response.json()


def rows(unit):
    return unit.db.rows(CYCLES)


def cycle(unit):
    return rows(unit)[-1]


def run(unit, fleet, advance=0):
    """One scheduler pass (what the background task does), after moving the clock."""
    unit.tick.advance(advance)
    return dispatcher.run_pass(unit.db, unit.tick.now(), client=fleet)
