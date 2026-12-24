"""Admin routes for SMART_BIN collection requests. Admin JWT only (Member 3's require_admin), like the rest of /api/smart-bins.

  GET  /api/smart-bins/collections                      every open request (and collected ones whose bin still reads full)
  POST /api/smart-bins/collections/run                  one send-and-poll pass now (the background scheduler does this every minute)
  GET  /api/smart-bins/{bin_id}/collection              the current request of one bin, its recent history, and the integration status
  POST /api/smart-bins/{bin_id}/collection              an official requests a collection now (the quantity is the bin's measured net weight; only when
                                                        there is none may the official enter a quantity they MEASURED, 0.01-2000 kg, attributed and audited)
  POST /api/smart-bins/{bin_id}/collection/rearm        an official confirms no related (leftover) work remains after a COLLECTED request, so the bin may re-arm
  POST /api/smart-bins/{bin_id}/collection/retry        send a failed or waiting request again (same frozen payload)
  POST /api/smart-bins/{bin_id}/collection/cancel       cancel it (through the fleet's cancel API when it exists there)

There is deliberately NO approve route: approving a truck is a decision a fleet officer makes in Member 2's dashboard.
This router is registered BEFORE the registry router so that the literal /collections path is never read as a bin id.
"""
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field

from app.auth import CurrentUser, require_admin
from app.db import get_db
from app.services import events
from app.smartbins import clock, cycles, dispatcher, monitor
from app.smartbins import collection as rules
from app.smartbins.errors import BinError
from app.smartbins.fleet_client import get_fleet_client

router = APIRouter(prefix="/smart-bins", tags=["smart bin collection"])


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ManualCollection(_Strict):
    # The fleet approved the bin's MEASURED net waste weight as the quantity. When the bin has no valid weight, an official who has measured
    # the waste may enter that quantity (validated by cycles.check_measured_quantity, which refuses text, booleans and anything outside
    # 0.01-2000 kg); `confirm_measured` is the official's statement that it is a measurement, not a guess. A valid sensor weight always wins.
    measured_quantity_kg: Any = None
    confirm_measured: bool = False
    note: str | None = Field(None, max_length=200)


class ConfirmRearm(_Strict):
    confirm_no_related_work: bool = False


class CancelCollection(_Strict):
    reason: str = Field(..., min_length=1, max_length=200)


def _audit(db, admin: CurrentUser, action: str, bin_row: dict, details: dict) -> None:
    try:
        events.audit(db, admin.id, action, "smart_bin", bin_row["bin_id"], details)
    except Exception:                                                  # the change already happened; the audit is best effort
        pass


def _current(db, bin_row: dict) -> dict | None:
    latest = cycles.latest_cycle(db, bin_row["id"])
    if latest is None:
        return None
    if latest["closed_at"] is None or (latest["state"] == "COLLECTED" and latest.get("rearmed_at") is None
                                       and (latest.get("still_full_at") or cycles.rearm_held(latest))) or latest.get("last_error_code") == rules.ORPHAN_CODE:
        return latest
    return None


def _open_for(db, bin_row: dict) -> dict:
    cycle = cycles.open_cycle(db, bin_row["id"])
    if cycle is None:
        raise BinError(404, "NO_OPEN_COLLECTION", "This bin has no open collection request")
    return cycle


def _send_now(db, cycle: dict, now) -> dict:
    """Try the first send straight away so the official sees the real outcome. Failure is not an error here: the scheduler retries."""
    client = get_fleet_client()
    if client is not None and cycle["state"] == "PENDING_SEND":
        try:
            dispatcher.send_one(db, client, cycle, now)
        except Exception:
            pass
        return cycles.get(db, cycle["id"]) or cycle
    return cycle


@router.get("/collections")
def list_collections(admin: CurrentUser = Depends(require_admin), db=Depends(get_db)):
    now = clock.now()
    bins = {b["id"]: b for b in monitor.all_bins(db)}
    items = [cycles.view(c, bins.get(c["bin_id"]), now) for c in cycles.open_cycles_by_bin(db).values()]
    items.sort(key=lambda v: (not v["needs_attention"], v["trigger"]["at"]))
    return {"items": items, "total": len(items), "integration": cycles.integration_status(), "generated_at": clock.iso(now)}


@router.post("/collections/run")
def run_now(admin: CurrentUser = Depends(require_admin), db=Depends(get_db)):
    """One pass of the sender and the poller, on demand. The same code the scheduler runs; safe alongside it."""
    return dispatcher.run_pass(db)


@router.get("/{bin_id}/collection")
def get_collection(bin_id: str, history: int = Query(10, ge=0, le=50), admin: CurrentUser = Depends(require_admin), db=Depends(get_db)):
    bin_row, now = monitor.find_bin(db, bin_id), clock.now()
    current = _current(db, bin_row)
    past = [c for c in cycles.history(db, bin_row["id"], history + 1) if current is None or c["id"] != current["id"]][:history]
    return {"bin_id": bin_row["bin_id"], "integration": cycles.integration_status(),
            "current": cycles.view(current, bin_row, now) if current else None,
            "history": [cycles.view(c, bin_row, now) for c in past]}


@router.post("/{bin_id}/collection", status_code=201)
def request_collection(bin_id: str, body: ManualCollection | None = None, admin: CurrentUser = Depends(require_admin), db=Depends(get_db)):
    bin_row, now = monitor.find_bin(db, bin_id), clock.now()
    if not bin_row["is_active"]:
        raise BinError(409, "BIN_INACTIVE", "This bin is deactivated")
    typed = body.measured_quantity_kg if body is not None else None
    if typed is not None and not body.confirm_measured:
        raise BinError(422, "MEASUREMENT_CONFIRMATION_REQUIRED", "Confirm that this quantity was measured, not estimated, before it is sent to the fleet")
    cycle, outcome = cycles.manual_request(db, bin_row, now, typed, admin.id, body.note if body is not None else None)
    cycle = _send_now(db, cycle, now)
    details = {"cycle": cycle["cycle_key"], "outcome": outcome}
    if typed is not None:
        kg = cycle.get("estimated_kg")
        details |= {"quantity_kg": None if kg is None else float(kg), "estimate_source": cycle.get("estimate_source"), "note": cycle.get("estimate_note")}
    _audit(db, admin, "SMART_BIN_COLLECTION_REQUESTED", bin_row, details)
    return cycles.view(cycle, bin_row, now)


@router.post("/{bin_id}/collection/rearm")
def rearm_collection(bin_id: str, body: ConfirmRearm, admin: CurrentUser = Depends(require_admin), db=Depends(get_db)):
    """After a COLLECTED request: the official confirms that the truck left nothing behind and that no driver-assistance work remains in the
    fleet dashboard (this system cannot see it). Only then, and only with the sensors below the re-arm level, may the bin raise its next
    automatic request."""
    bin_row, now = monitor.find_bin(db, bin_id), clock.now()
    if not body.confirm_no_related_work:
        raise BinError(422, "CONFIRMATION_REQUIRED", "Confirm that no leftover or driver-assistance work remains for this bin before re-arming it")
    done = cycles.confirm_rearm(db, bin_row, now, get_fleet_client())
    _audit(db, admin, "SMART_BIN_COLLECTION_REARMED", bin_row, {"cycle": done["cycle_key"], "open_follow_ups": done.get("fleet_open_follow_ups"),
                                                                "cancelled_follow_ups": done.get("fleet_cancelled_follow_ups")})
    return cycles.view(done, bin_row, now)


@router.post("/{bin_id}/collection/retry")
def retry_collection(bin_id: str, admin: CurrentUser = Depends(require_admin), db=Depends(get_db)):
    bin_row, now = monitor.find_bin(db, bin_id), clock.now()
    cycle = cycles.retry_now(db, _open_for(db, bin_row), now)
    cycle = _send_now(db, cycle, now)
    _audit(db, admin, "SMART_BIN_COLLECTION_RETRIED", bin_row, {"cycle": cycle["cycle_key"]})
    return cycles.view(cycle, bin_row, now)


@router.post("/{bin_id}/collection/cancel")
def cancel_collection(bin_id: str, body: CancelCollection, admin: CurrentUser = Depends(require_admin), db=Depends(get_db)):
    bin_row, now = monitor.find_bin(db, bin_id), clock.now()
    cycle = _open_for(db, bin_row)
    done = dispatcher.cancel_cycle(db, get_fleet_client(), cycle, admin.id, body.reason.strip(), now)
    _audit(db, admin, "SMART_BIN_COLLECTION_CANCELLED", bin_row, {"cycle": cycle["cycle_key"], "fleet_request": cycle.get("fleet_request_id")})
    return cycles.view(done, bin_row, now)
