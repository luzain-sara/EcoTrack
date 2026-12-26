"""Pure rules of the SMART_BIN collection cycle: no database, no HTTP, no clock. Unit-tested directly.

The vocabulary (docs/SMART_BIN_DISPATCH_PROPOSAL.md, approved by Luzain):

  weight utilisation   NET waste weight / the bin's operational waste capacity (capacity_kg), as a percentage. The load cell's
                       rated_kg is a hardware limit and is NOT the denominator. Without capacity_kg the weight signal cannot be
                       turned into a percentage and is never guessed.
  fill level           from the ultrasonic distance (or a percentage the device computed). Optional: a weight-only bin works.
  collection threshold a signal at or above this triggers a cycle (default 90 % for each signal).
  re-arm threshold     a signal must fall BELOW this before a new automatic cycle may start (default 70 %).
  fresh                a value is used only while it is newer than the bin's offline window; an old value never triggers anything.
"""
import hashlib
from dataclasses import dataclass
from datetime import datetime

from app.smartbins import clock

# Member 2: estimated_quantity_kg is gt 0 and le 2000 and is stored numeric(9,2) (a value below 0.005 would round to 0.00 and violate
# the column check), so the smallest quantity we can send is 0.01.
MIN_ESTIMATE_KG = 0.01
MAX_ESTIMATE_KG = 2000.0
CATEGORY = "OVERFLOWING_BIN"        # one of the fleet's waste categories (a full bin is the documented SMART_BIN case)

# The fleet's answer to the create call of a NEW cycle while an earlier collection of the bin still has an open descendant request: HTTP 409
# with the structured code FOLLOW_UP_OPEN. Its `extra.reason` (finalized contract, migration 010) says WHAT kind of hold it is, and the three
# kinds are handled differently:
#   OPEN_FOLLOW_UP    a leftover / driver-assistance request is still open: temporary, the cycle waits and asks again (FLEET_FOLLOW_UP_OPEN)
#   CHAIN_TOO_DEEP    the earlier collection's follow-up chain is deeper than the fleet will walk: a structural problem, an official must have it
#   CHAIN_MALFORMED   investigated (FLEET_FOLLOW_UP_CHAIN_*): the cycle is parked FAILED and is NOT retried automatically
#   anything else     (no reason, an unknown word): never guessed at, parked the same way (FLEET_FOLLOW_UP_UNKNOWN_REASON)
# Each code is stored on the cycle as last_error_code.
FOLLOW_UP_OPEN = "FOLLOW_UP_OPEN"
FOLLOW_UP_ERROR_CODE = "FLEET_FOLLOW_UP_OPEN"
FOLLOW_UP_TOO_DEEP_CODE = "FLEET_FOLLOW_UP_CHAIN_TOO_DEEP"
FOLLOW_UP_MALFORMED_CODE = "FLEET_FOLLOW_UP_CHAIN_MALFORMED"
FOLLOW_UP_UNKNOWN_CODE = "FLEET_FOLLOW_UP_UNKNOWN_REASON"
# The bin already holds a live request that is not this cycle's (409 ACTIVE_REQUEST_EXISTS), or more than one request carries this cycle's
# reference (409 REFERENCE_AMBIGUOUS): never adopted, never overwritten, parked for an official.
ACTIVE_REQUEST_CODE = "FLEET_ACTIVE_REQUEST_EXISTS"
REFERENCE_AMBIGUOUS_CODE = "FLEET_REFERENCE_AMBIGUOUS"
# A request was created in the fleet for a cycle that had been cancelled / replaced while its POST was in flight (lease expired).
ORPHAN_CODE = "FLEET_ORPHANED_REQUEST"
INVESTIGATION_CODES = frozenset({FOLLOW_UP_TOO_DEEP_CODE, FOLLOW_UP_MALFORMED_CODE, FOLLOW_UP_UNKNOWN_CODE, REFERENCE_AMBIGUOUS_CODE})

OPEN_STATES = ("AWAITING_WEIGHT", "PENDING_SEND", "ACTIVE", "FAILED")
CLOSED_STATES = ("COLLECTED", "CANCELLED")


@dataclass(frozen=True)
class Signals:
    """The current, usable (valid AND fresh) signals of a bin."""
    weight_kg: float | None
    weight_percent: float | None       # None when there is no capacity_kg
    weight_at: datetime | None
    fill_percent: int | None
    fill_at: datetime | None


@dataclass(frozen=True)
class Crossing:
    source: str                        # WEIGHT | FILL | WEIGHT_AND_FILL
    weight_kg: float | None
    weight_percent: float | None
    fill_percent: int | None
    signals: Signals


def is_fresh(moment, now: datetime, window_seconds: int) -> bool:
    """True when `moment` is not older than the window. A moment a little in the future (device clock within tolerance) is fresh."""
    parsed = moment if isinstance(moment, datetime) else clock.parse(moment)
    return parsed is not None and (now - parsed).total_seconds() <= window_seconds


def signals(bin_row: dict, now: datetime) -> Signals:
    window = bin_row["offline_after_seconds"]
    weight, weight_at = None, None
    raw = bin_row.get("last_weight_kg")
    if raw is not None and is_fresh(bin_row.get("last_weight_at"), now, window):
        weight, weight_at = float(raw), clock.parse(bin_row.get("last_weight_at"))
    percent = None
    capacity = bin_row.get("capacity_kg")
    if weight is not None and capacity not in (None, 0) and float(capacity) > 0:
        percent = round(weight / float(capacity) * 100, 2)
    fill, fill_at = None, None
    if bin_row.get("last_fill_percent") is not None and is_fresh(bin_row.get("last_fill_at"), now, window):
        fill, fill_at = int(bin_row["last_fill_percent"]), clock.parse(bin_row.get("last_fill_at"))
    return Signals(weight, percent, weight_at, fill, fill_at)


def crossing(bin_row: dict, now: datetime) -> Crossing | None:
    """The bin's collection threshold has been reached by a fresh valid signal (weight, fill level, or both)."""
    sig = signals(bin_row, now)
    weight_hit = sig.weight_percent is not None and sig.weight_percent >= bin_row["collect_weight_percent"]
    fill_hit = sig.fill_percent is not None and sig.fill_percent >= bin_row["collect_fill_percent"]
    if not (weight_hit or fill_hit):
        return None
    source = "WEIGHT_AND_FILL" if weight_hit and fill_hit else ("WEIGHT" if weight_hit else "FILL")
    return Crossing(source, sig.weight_kg, sig.weight_percent, sig.fill_percent, sig)


def estimate_kg(weight) -> float | None:
    """The quantity to send: the latest valid NET waste weight, rounded to the 2 decimals the fleet stores, or None when there is
    no usable weight. Never a capacity, never a default, never invented."""
    if weight is None:
        return None
    rounded = round(float(weight), 2)
    if rounded < MIN_ESTIMATE_KG or rounded > MAX_ESTIMATE_KG:
        return None
    return rounded


def estimate_problem(weight) -> str:
    """Why `estimate_kg` is None, in words an official can act on."""
    if weight is None:
        return "No valid weight reading is available. A fill-level reading alone cannot tell the fleet how many kilograms to collect."
    if round(float(weight), 2) < MIN_ESTIMATE_KG:
        return ("The load cell reads about 0 kg while another signal says the bin is full. Check the load cell, its tare and its wiring "
                "before requesting a truck.")
    return f"The reported weight is above the fleet service's limit of {MAX_ESTIMATE_KG:g} kg."


def priority_for(crossing_: Crossing | None = None) -> str:
    """HIGH, always (D11, approved by Luzain): a request exists only because a bin reached its collection threshold, so there is no lower
    class to choose. Only a hint: Member 2 decides everything else. The argument is kept so callers need not change."""
    return "HIGH"


def build_payload(bin_row: dict, cycle_key: str, kg: float, priority: str) -> dict:
    """The body of POST /api/dispatch/requests. Built once, stored, and re-sent unchanged on every retry."""
    payload = {"source": "SMART_BIN", "source_id": bin_row["bin_id"], "reference": cycle_key,
               "latitude": float(bin_row["latitude"]), "longitude": float(bin_row["longitude"]),
               "category": CATEGORY, "priority": priority, "estimated_quantity_kg": kg}
    if bin_row.get("area"):
        payload["area"] = bin_row["area"]
    if bin_row.get("address"):
        payload["address"] = bin_row["address"]
    return payload


def config_warnings(bin_row: dict) -> list[str]:
    """Settings that are accepted but mean the weight trigger cannot work. Shown to officials; they never block a registration."""
    warnings = []
    capacity, rated = bin_row.get("capacity_kg"), bin_row.get("rated_kg")
    if not capacity:
        warnings.append("No waste capacity (capacity_kg) is set, so the weight signal cannot be turned into a percentage and cannot trigger a collection. "
                        "Collection can still be triggered by the fill level.")
    elif rated is not None:
        tare = float(bin_row.get("tare_kg") or 0)
        reachable = float(capacity) * bin_row.get("collect_weight_percent", 90) / 100
        if reachable + tare > float(rated):
            warnings.append(f"At {bin_row.get('collect_weight_percent', 90)} % of the {float(capacity):g} kg waste capacity the load cell would carry "
                            f"{reachable + tare:g} kg including the {tare:g} kg tare, above its {float(rated):g} kg rating. Such a reading is rejected as a sensor "
                            "fault, so the weight trigger can never fire. Lower capacity_kg or use a higher-rated load cell.")
    return warnings


def cycle_key(bin_id: str, number: int) -> str:
    return f"{bin_id}-C{number}"


def rearmed(bin_row: dict, now: datetime, trigger_source: str | None = None) -> bool:
    """Fresh valid readings confirm the bin dropped below its re-arm thresholds.

    * Every signal that CAN be judged (fresh, valid, with a capacity for the weight) must be below its re-arm level.
    * The signal(s) that triggered the cycle (`trigger_source` WEIGHT, FILL or WEIGHT_AND_FILL) MUST be judgeable: the sensor that said
      "full" is the one that has to say "empty". A dead, stale or unconfigured triggering sensor can never re-arm a bin, even when the
      other sensor reads low (a fill sensor looking at an empty-looking surface says nothing about a load cell that went silent).
    * For a MANUAL cycle (or an unknown trigger) at least one signal must be judgeable."""
    sig = signals(bin_row, now)
    weight_ok = None if sig.weight_percent is None else sig.weight_percent < bin_row["rearm_weight_percent"]
    fill_ok = None if sig.fill_percent is None else sig.fill_percent < bin_row["rearm_fill_percent"]
    judged = [ok for ok in (weight_ok, fill_ok) if ok is not None]
    if not judged or not all(judged):
        return False
    needed = {"WEIGHT": (weight_ok,), "FILL": (fill_ok,), "WEIGHT_AND_FILL": (weight_ok, fill_ok)}.get(trigger_source or "", ())
    return all(ok is not None for ok in needed)


def still_full(bin_row: dict, now: datetime, collected_at: datetime, grace_seconds: int) -> bool:
    """After the cycle closed as COLLECTED and the grace period passed, a fresh valid reading is again at/over the threshold."""
    hit = crossing(bin_row, now)
    if hit is None:
        return False
    newest = max((m for m in (hit.signals.weight_at, hit.signals.fill_at) if m is not None), default=None)
    return newest is not None and (newest - collected_at).total_seconds() >= grace_seconds


def disagreement(bin_row: dict, now: datetime, points: int) -> bool:
    """Weight and fill level are both fresh and further apart than `points` percentage points. Informational: it never blocks a trigger."""
    sig = signals(bin_row, now)
    return sig.weight_percent is not None and sig.fill_percent is not None and abs(sig.weight_percent - sig.fill_percent) > points


def backoff_seconds(attempts_made: int, base: int, cap: int) -> int:
    """Delay before the next send after `attempts_made` attempts: base, 2*base, 4*base ... capped. No random jitter, so it is testable."""
    return int(min(cap, base * (2 ** max(0, attempts_made - 1))))


def poll_backoff_seconds(failures: int, interval: int, cap: int) -> int:
    return int(min(cap, interval * (2 ** max(0, failures))))


def utilisation(bin_row: dict, now: datetime) -> dict:
    """What the dashboard shows for the two signals, with their freshness."""
    sig = signals(bin_row, now)
    return {"weight_percent": sig.weight_percent, "fill_percent": sig.fill_percent,
            "weight_fresh": sig.weight_kg is not None, "fill_fresh": sig.fill_percent is not None,
            "weight_capacity_known": bool(bin_row.get("capacity_kg"))}


def digest(payload: dict) -> str:
    """Short fingerprint of a frozen payload (tests and logs compare payloads without printing them)."""
    import json
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:12]


# ---------------------------------------------------------------- words for officials
STAGE_LABELS = {
    "AWAITING_WEIGHT": "Waiting for a weight reading",
    "WAITING_TO_SEND": "Waiting to be sent to the fleet",
    "BLOCKED_BY_FOLLOW_UP": "Waiting for earlier follow-up work to close",
    "NEEDS_INVESTIGATION": "Fleet service needs an official investigation",
    "COMPETING_REQUEST": "Another open request exists for this bin",
    "REQUEST_LEFT_IN_FLEET": "Cancelled here, but a request exists in the fleet",
    "RETRYING": "Sending to the fleet is being retried",
    "SEND_FAILED": "Could not be sent to the fleet",
    "INTEGRATION_OFF": "Dispatch integration is switched off",
    "RECOMMENDING": "Fleet is preparing a recommendation",
    "NO_TRUCK": "No truck available",
    "PENDING_APPROVAL": "Waiting for a fleet officer to approve a truck",
    "ASSIGNED": "Truck assigned",
    "EN_ROUTE": "Truck on its way",
    "COLLECTED": "Collected",
    "CANCELLED": "Cancelled",
}


def stage(cycle: dict, enabled: bool) -> str:
    state = cycle["state"]
    if state == "AWAITING_WEIGHT":
        return "AWAITING_WEIGHT"
    if state == "FAILED":
        code = cycle.get("last_error_code")
        if code in INVESTIGATION_CODES:
            return "NEEDS_INVESTIGATION"
        return "COMPETING_REQUEST" if code == ACTIVE_REQUEST_CODE else "SEND_FAILED"
    if state == "PENDING_SEND":
        if not enabled:
            return "INTEGRATION_OFF"
        if cycle.get("last_error_code") == FOLLOW_UP_ERROR_CODE:
            return "BLOCKED_BY_FOLLOW_UP"
        return "RETRYING" if cycle.get("attempts") else "WAITING_TO_SEND"
    if state == "CANCELLED" and cycle.get("last_error_code") == ORPHAN_CODE:
        return "REQUEST_LEFT_IN_FLEET"
    if state in CLOSED_STATES:
        return state
    status, assignment = cycle.get("fleet_status"), cycle.get("fleet_assignment_status")
    if status == "IN_PROGRESS" or assignment in ("EN_ROUTE", "ARRIVED"):
        return "EN_ROUTE"
    if status == "NO_TRUCK_AVAILABLE":
        return "NO_TRUCK"
    if status == "PENDING_APPROVAL":
        return "PENDING_APPROVAL"
    if status == "ASSIGNED":
        return "ASSIGNED"
    return "RECOMMENDING"


def message(cycle: dict, stage_: str, bin_row: dict | None = None, rearm_held: bool = False) -> str:
    """One plain sentence that tells an official what is happening and, when it needs them, what to do."""
    error = cycle.get("last_error_message")
    if stage_ == "AWAITING_WEIGHT":
        return ((error or "The bin reached its collection threshold on the fill level, but no valid weight is available, so no request has been "
                          "sent. It will be sent as soon as a valid weight arrives.")
                + " The quantity is the bin's measured net waste weight. If this bin has no working load cell, an official who has measured the "
                  "waste can enter that measured quantity (0.01 to 2000 kg); nothing is ever filled in automatically.")
    if stage_ == "WAITING_TO_SEND":
        return "The request is saved and will be sent to the fleet service in a moment."
    if stage_ == "BLOCKED_BY_FOLLOW_UP":
        return ("An earlier collection of this bin still has follow-up work open in the fleet service, so the fleet service will not take a new "
                "request for this bin yet. This request is saved under its original reference and is sent automatically once that work is closed; "
                "nothing needs to be entered again. Cancel it only if the collection is no longer needed.")
    if stage_ == "NEEDS_INVESTIGATION":
        return ((error or "The fleet service reported a problem with this bin's earlier collections.")
                + " The request is saved exactly as it is and is NOT retried automatically. Ask the fleet team to look into it; then press Retry.")
    if stage_ == "COMPETING_REQUEST":
        return ((error or "The fleet service already has another open request for this bin.")
                + " Nothing was sent and that request was not touched. Once it is closed or cancelled in the fleet dashboard, press Retry: the same "
                  "request is sent again.")
    if stage_ == "REQUEST_LEFT_IN_FLEET":
        return ((error or "A request was created in the fleet service while this collection was being cancelled.")
                + " It must be closed in the fleet dashboard; this page keeps showing it until the fleet service reports it closed.")
    if stage_ == "INTEGRATION_OFF":
        return "The fleet dispatch integration is switched off on this server. The request is saved and will be sent when it is switched on."
    if stage_ == "RETRYING":
        return (error or "The fleet service did not answer.") + " The same request will be retried automatically."
    if stage_ == "SEND_FAILED":
        return (error or "The request could not be sent.") + " Fix the cause, then press Retry."
    if stage_ == "RECOMMENDING":
        return "The fleet service has the request and is preparing a truck recommendation."
    if stage_ == "NO_TRUCK":
        return "The fleet service has no truck that can take this collection right now. A fleet officer has been shown the request; no truck is reserved."
    if stage_ == "PENDING_APPROVAL":
        return "A truck is recommended. A fleet officer must approve it in the fleet dashboard; nothing is assigned automatically."
    if stage_ == "ASSIGNED":
        return "A truck is assigned and has not started yet." + (" The assignment changed %d time(s)." % cycle["truck_changes"] if cycle.get("truck_changes") else "")
    if stage_ == "EN_ROUTE":
        return "The truck is on its way to the bin or is at the bin."
    if stage_ == "COLLECTED":
        if cycle.get("still_full_at"):
            return ("The fleet reports the waste collected, but the bin still reports full. Check whether the truck left waste behind "
                    "or the sensor needs attention; no new request is created automatically until an official confirms that no related work "
                    "remains and the bin has been seen below its re-arm level.")
        if rearm_held:
            opened, cancelled = cycle.get("fleet_open_follow_ups"), cycle.get("fleet_cancelled_follow_ups")
            if opened:
                return (f"The fleet reports this collection as done, but {opened} follow-up request(s) from it are still open in the fleet service. "
                        "The bin will not be re-armed until they are closed; the fleet service refuses the confirmation while any is open.")
            if cancelled:
                return (f"The fleet reports this collection as done. No follow-up request is open, but {cancelled} cancelled one(s) mean some waste may "
                        "not have been collected. Check the bin; an official may then confirm and re-arm it.")
            return ("The fleet reports this collection as done. The bin will not raise another automatic request until an official confirms that "
                    "no related (leftover or driver-assistance) work remains; the fleet service is asked for its follow-up counts when they confirm.")
        return "The fleet reports this collection as done."
    if stage_ == "CANCELLED":
        return "This request was cancelled. No new request is created automatically until the bin has been seen below its re-arm level."
    return ""
