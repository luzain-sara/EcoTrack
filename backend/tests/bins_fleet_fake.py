"""A MOCK of Member 2's fleet service as it behaves for SMART_BIN requests. NOT Member 2's code.

Every rule below was read from her finalized code (origin/feature/truck-dispatch 58db937, migration 010, API_CONTRACT.md) and is the
behaviour this module depends on:
  * a SMART_BIN create made with Member 1's key carries a cycle key (`<source_id>-C<1-9 digits>`) as `reference` and an explicit quantity;
  * a keyed create whose (bin, reference) already exists REPLAYS it: COLLECTED / CANCELLED history is returned unchanged (is_new false, never
    reopened or recreated), a live match is the normal idempotent answer, several matches are 409 REFERENCE_AMBIGUOUS {matches};
  * a keyed create with no match while the bin holds a live request of ANOTHER reference is 409 ACTIVE_REQUEST_EXISTS {request_id, status,
    reference}: the other request is never returned as the caller's own and never changed;
  * with no live request, a create is refused while any descendant (leftover / driver assistance, any depth) of an earlier request of the bin is
    open: 409 FOLLOW_UP_OPEN with extra.reason OPEN_FOLLOW_UP (temporary, extra.open_follow_ups) or CHAIN_TOO_DEEP / CHAIN_MALFORMED (not
    temporary: an operator must repair it);
  * every request answer carries open_follow_ups and cancelled_follow_ups (counts of its direct and deeper descendants);
  * GET /requests is a JSON array, newest first, `limit` 1-100 and `offset`, no total (`list_page` models one page; `list_requests` pages like the
    real client does);
  * estimated_quantity_kg must be > 0 and <= 2000 (anything else is a 422 validation error);
  * a key caller cannot cancel once the truck is EN_ROUTE / ARRIVED (409 REQUEST_IN_PROGRESS) or after collection (409 REQUEST_ALREADY_COLLECTED).
Errors are built with the REAL error-interpretation code (tests/dispatch_fakes.py -> app.services.dispatch), so the mapping is exercised.
It cannot prove that Member 2's real service behaves like this: tests/test_smartbins_real_fleet_routes.py drives her real routes, and a hosted
run is still required (docs/HOSTED_VERIFICATION_CHECKLIST.md).
"""
import re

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
        self.chain_problem: dict[str, str] = {}  # bin -> "CHAIN_TOO_DEEP" | "CHAIN_MALFORMED": a follow-up chain the fleet cannot walk (creates AND reads fail closed)
        self.children: list[dict] = []          # leftover / driver-assistance requests: {request_id, parent, status}
        self.omit_counts = False                # an older fleet whose answers carry no follow-up counts
        self.no_replay = False                  # the PRE-010 contract: a finished cycle's key is not replayed (COLLECTED frees the bin, a repeat POST creates a new request)
        self.legacy_idempotency = False         # the PRE-010 contract: a create answers with the bin's live request whatever its reference (tests of the defence)
        self.page_log: list[int] = []           # offsets of the pages read, in order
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
        record = self._find(request_id)
        self._fail_closed(record["source_id"])
        return self._view(record)

    def list_page(self, source_id: str, limit: int = 50, offset: int = 0) -> list[dict]:
        """ONE page of GET /requests?source=SMART_BIN&source_id=...: newest first, limit 1-100."""
        assert 1 <= limit <= 100
        self._fail_closed(source_id)
        ordered = [r for r in reversed(self.requests) if r["source_id"] == source_id and r["source"] == "SMART_BIN"]
        return [self._view(r) for r in ordered[offset:offset + limit]]

    def list_requests(self, source_id: str) -> list[dict]:
        """What the real client returns: every page, read until an empty one."""
        self.calls.append(("LIST", source_id))
        step = self._step("LIST")
        if step:
            raise step[1]
        found, offset = [], 0
        while True:
            self.page_log.append(offset)
            page = self.list_page(source_id, 100, offset)
            if not page:
                return found
            found.extend(page)
            offset += len(page)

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

    def leave_leftover(self, request_id: str, status: str = "OPEN") -> str:
        """The truck left waste behind: the fleet opens a child request (EXTRA_WASTE / DRIVER_ASSISTANCE) under `request_id`."""
        child = {"request_id": f"DR-{self.seq + 500 + len(self.children)}", "parent": request_id, "status": status}
        self.children.append(child)
        return child["request_id"]

    def settle_leftover(self, child_id: str, status: str = "COLLECTED"):
        next(c for c in self.children if c["request_id"] == child_id)["status"] = status

    def clone_reference(self, request_id: str) -> str:
        """Legacy data: a second request of the same bin carrying the same reference (REFERENCE_AMBIGUOUS)."""
        record = self._find(request_id)
        self.seq += 1
        twin = {**record, "request_id": f"DR-{self.seq}"}
        self.requests.append(twin)
        return twin["request_id"]

    def add_history(self, source_id: str, count: int, *, start: int = 1) -> None:
        """`count` finished requests of OTHER cycles of this bin (oldest first), so the bin's history is longer than one page."""
        for n in range(start, start + count):
            self.seq += 1
            self.requests.append({"request_id": f"DR-{self.seq}", "source": "SMART_BIN", "source_id": source_id, "reference": f"{source_id}-C{9000 + n}",
                                  "status": "COLLECTED", "estimated_quantity_kg": 5, "created_at": self.clock.iso(), "truck_id": "TR-001",
                                  "assignment_status": "COMPLETED", "cancelled_at": None})

    # -------------------------------------------------------------- internals
    def _find(self, request_id: str) -> dict:
        for record in self.requests:
            if record["request_id"] == request_id:
                return record
        raise refusal(404, "REQUEST_NOT_FOUND")

    def _fail_closed(self, source_id: str):
        reason = self.chain_problem.get(source_id)
        if reason:                       # the READ paths fail closed on a broken chain: 409 FOLLOW_UP_OPEN with a reason and no open_follow_ups
            raise refusal(409, "FOLLOW_UP_OPEN", "follow-up chain", {"reason": reason})

    def _descendants(self, request_id: str) -> list[dict]:
        out, frontier = [], [request_id]
        while frontier:
            kids = [c for c in self.children if c["parent"] in frontier]
            out.extend(kids)
            frontier = [k["request_id"] for k in kids]
        return out

    def _view(self, record: dict) -> dict:
        view = {k: record[k] for k in ("request_id", "source", "source_id", "reference", "status", "estimated_quantity_kg", "created_at",
                                        "truck_id", "assignment_status", "cancelled_at")}
        if not self.omit_counts:
            kids = self._descendants(record["request_id"])
            view["open_follow_ups"] = sum(1 for c in kids if c["status"] not in ("COLLECTED", "CANCELLED"))
            view["cancelled_follow_ups"] = sum(1 for c in kids if c["status"] == "CANCELLED")
        return view

    def _bin_open_descendants(self, source_id: str) -> int:
        mine = {r["request_id"] for r in self.requests if r["source"] == "SMART_BIN" and r["source_id"] == source_id}
        return sum(1 for c in self.children if c["status"] not in ("COLLECTED", "CANCELLED") and c["parent"] in mine
                   or (c["status"] not in ("COLLECTED", "CANCELLED") and any(d["request_id"] == c["request_id"] for m in mine for d in self._descendants(m))))

    def _create(self, payload: dict) -> dict:
        kg = payload.get("estimated_quantity_kg")
        if payload.get("source") != "SMART_BIN" or not payload.get("source_id") or not (isinstance(kg, (int, float)) and 0 < kg <= 2000) \
                or payload.get("category") != "OVERFLOWING_BIN":
            raise refusal(422, "VALIDATION_ERROR", "invalid")
        source_id, reference = payload["source_id"], payload.get("reference")
        keyed = isinstance(reference, str) and re.fullmatch(re.escape(source_id) + r"-C[0-9]{1,9}", reference) is not None
        if not keyed or payload.get("estimated_quantity_kg") is None:      # Member 1's key must carry its cycle key and an explicit quantity
            raise refusal(422, "VALIDATION_ERROR", "invalid")
        mine = [r for r in self.requests if r["source"] == "SMART_BIN" and r["source_id"] == source_id]
        if self.legacy_idempotency:
            old = next((r for r in mine if r["status"] not in ("COLLECTED", "CANCELLED")), None)
            if old is not None:
                return {**self._view(old), "is_new": False, "recommended_truck": None}
        same = [] if self.no_replay else [r for r in mine if r["reference"] == reference]
        if len(same) > 1:
            raise refusal(409, "REFERENCE_AMBIGUOUS", "ambiguous", {"matches": len(same)})
        if same and same[0]["status"] in ("COLLECTED", "CANCELLED"):       # history: replayed, never reopened or recreated
            return {**self._view(same[0]), "is_new": False, "recommended_truck": None}
        live = next((r for r in mine if r["status"] not in ("COLLECTED", "CANCELLED")), None)
        if live is not None:
            if live["reference"] != reference:
                raise refusal(409, "ACTIVE_REQUEST_EXISTS", "active", {"request_id": live["request_id"], "status": live["status"], "reference": live["reference"]})
            if live["status"] in ("OPEN", "PENDING_APPROVAL", "NO_TRUCK_AVAILABLE"):
                live["estimated_quantity_kg"] = kg
            return {**self._view(live), "is_new": False, "recommended_truck": None}
        if source_id in self.chain_problem:
            raise refusal(409, "FOLLOW_UP_OPEN", "follow-up chain", {"reason": self.chain_problem[source_id], "open_follow_ups": 0})
        open_children = self._bin_open_descendants(source_id)
        if source_id in self.follow_up_open or open_children:
            raise refusal(409, "FOLLOW_UP_OPEN", "follow-up open", {"reason": "OPEN_FOLLOW_UP", "open_follow_ups": max(1, open_children)})
        self.seq += 1
        record = {"request_id": f"DR-{self.seq}", "source": "SMART_BIN", "source_id": source_id, "reference": reference,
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
