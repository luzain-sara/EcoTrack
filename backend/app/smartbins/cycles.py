"""Collection cycles: the durable record of one "this bin needs emptying" episode (migration 009).

Everything here is database work with no HTTP. Telemetry ingestion calls `on_reading` after it has stored a reading; it opens,
completes or re-arms cycles but NEVER talks to the fleet service, so a fleet outage cannot slow or fail telemetry. The sender and
the poller (dispatcher.py) take over from the rows written here.

Rules this module guarantees (each has a test):
  * one open cycle per bin: concurrent threshold crossings race on a database unique index, the loser adopts the winner's cycle;
  * a cycle is created only from a FRESH valid reading, and only when the bin is armed (no previous cycle, or the previous one closed
    and the bin was seen below its re-arm thresholds since);
  * the quantity is the latest valid NET waste weight; a fill-only trigger waits (AWAITING_WEIGHT) instead of inventing a number. Only
    while NO valid sensor weight exists may an official type a quantity they have MEASURED (0.01 to 2000 kg, confirmed as measured, stored
    with who and when and source OFFICIAL); a valid sensor weight always wins, and nothing is ever filled in by default;
  * after a COLLECTED request the bin is NOT re-armed automatically (BIN_AUTO_REARM_AFTER_COLLECTED, off): a leftover creates a child
    request this system cannot see, so an official confirms that no related work remains (`confirm_rearm`);
  * a bin is re-armed only when the sensor(s) that triggered the cycle can themselves be read and are below their re-arm level;
  * the payload is built once and frozen (the database refuses to change it);
  * nothing here cancels, approves or reserves anything.
"""
import logging
import math
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal

from postgrest.exceptions import APIError

from app.services.dispatch import DispatchError, interpret_fleet_identity, interpret_follow_ups
from app.smartbins import clock
from app.smartbins import collection as rules
from app.smartbins.errors import BinError
from app.smartbins.settings import get_bin_settings

log = logging.getLogger("smartbins.cycles")

TABLE = "smart_bin_collection_cycles"


# ---------------------------------------------------------------- small database helpers
def _bin(db, bin_uuid: str) -> dict | None:
    rows = db.table("smart_bins").select("*").eq("id", bin_uuid).limit(1).execute().data
    return rows[0] if rows else None


def get(db, cycle_id: str) -> dict | None:
    rows = db.table(TABLE).select("*").eq("id", cycle_id).limit(1).execute().data
    return rows[0] if rows else None


def latest_cycle(db, bin_uuid: str) -> dict | None:
    rows = db.table(TABLE).select("*").eq("bin_id", bin_uuid).order("cycle_no", desc=True).limit(1).execute().data
    return rows[0] if rows else None


def open_cycle(db, bin_uuid: str) -> dict | None:
    rows = db.table(TABLE).select("*").eq("bin_id", bin_uuid).is_("closed_at", "null").limit(1).execute().data
    return rows[0] if rows else None


def history(db, bin_uuid: str, limit: int = 10) -> list[dict]:
    return db.table(TABLE).select("*").eq("bin_id", bin_uuid).order("cycle_no", desc=True).limit(limit).execute().data or []


def update(db, cycle_id: str, changes: dict, where: dict | None = None) -> dict | None:
    """One conditional UPDATE. `where` values are matched with `=` (None means IS NULL). Returns the new row, or None when the
    condition no longer held (somebody else changed the row first). Atomic in the database: this is the only way cycles are written."""
    query = db.table(TABLE).update(changes).eq("id", cycle_id)
    for column, value in (where or {}).items():
        query = query.is_(column, "null") if value is None else query.eq(column, value)
    rows = query.execute().data
    return rows[0] if rows else None


def _is_unique_violation(error: APIError) -> bool:
    return str(getattr(error, "code", "")) == "23505"


# ---------------------------------------------------------------- creating cycles
def _new_row(bin_row: dict, number: int, now: datetime, *, source: str, hit: rules.Crossing | None, kg: float | None,
             estimate_source: str | None, priority: str, problem: str | None, entry: dict | None = None) -> dict:
    key = rules.cycle_key(bin_row["bin_id"], number)
    row = {
        "bin_id": bin_row["id"], "cycle_no": number, "cycle_key": key, "trigger_source": source, "triggered_at": clock.iso(now),
        "trigger_weight_kg": hit.weight_kg if hit else None, "trigger_weight_percent": hit.weight_percent if hit else None,
        "trigger_fill_percent": hit.fill_percent if hit else None,
        "estimated_kg": None, "estimate_source": None, "payload": None, "payload_frozen_at": None,
        "attempts": 0, "next_attempt_at": None, "last_attempt_at": None, "send_uncertain": False, "claim_token": None, "claim_until": None,
        "follow_up_blocked_since": None, "follow_up_checks": 0, "follow_up_open_count": None, "fleet_open_follow_ups": None,
        "fleet_cancelled_follow_ups": None, "fleet_follow_ups_read_at": None, "estimate_entered_by": None, "estimate_entered_at": None, "estimate_note": None,
        "last_error_code": None, "last_error_message": None, "last_http_status": None,
        "fleet_request_id": None, "fleet_status": None, "fleet_truck_id": None, "fleet_assignment_status": None, "truck_changes": 0,
        "last_polled_at": None, "next_poll_at": None, "poll_failures": 0,
        "cancel_state": "NONE", "cancel_reason": None, "cancel_requested_by": None, "cancel_requested_at": None, "cancel_error_code": None,
        "collected_at": None, "cancelled_at": None, "closed_at": None, "rearmed_at": None, "still_full_at": None,
        "updated_at": clock.iso(now),
    }
    if kg is None:
        row |= {"state": "AWAITING_WEIGHT", "last_error_code": "NO_VALID_WEIGHT", "last_error_message": problem}
    else:
        row |= {"state": "PENDING_SEND", "estimated_kg": kg, "estimate_source": estimate_source,
                "payload": rules.build_payload(bin_row, key, kg, priority), "payload_frozen_at": clock.iso(now),
                "next_attempt_at": clock.iso(now), **(entry or {})}
    return row


def _create(db, bin_row: dict, now: datetime, *, source: str, hit: rules.Crossing | None, kg: float | None, estimate_source: str | None,
            priority: str, problem: str | None, entry: dict | None = None) -> tuple[dict, bool]:
    """Insert the next cycle. Returns (cycle, created). If another request opened one first, that cycle is returned with created=False."""
    for _ in range(4):
        existing = open_cycle(db, bin_row["id"])
        if existing:
            return existing, False
        latest = latest_cycle(db, bin_row["id"])
        number = (latest["cycle_no"] + 1) if latest else 1
        row = _new_row(bin_row, number, now, source=source, hit=hit, kg=kg, estimate_source=estimate_source, priority=priority, problem=problem,
                       entry=entry)
        try:
            return db.table(TABLE).insert(row).execute().data[0], True
        except APIError as error:
            if not _is_unique_violation(error):
                raise
            # either another request opened a cycle (adopted on the next loop) or took this number (retried with the next)
    existing = open_cycle(db, bin_row["id"])
    if existing:
        return existing, False
    raise BinError(503, "CYCLE_CONTENTION", "Could not open a collection cycle because of repeated concurrent updates; try again")


def on_reading(db, bin_uuid: str, now: datetime) -> dict | None:
    """Called by ingestion after a reading moved the bin's latest state. Returns a small summary (used by tests and logs)."""
    bin_row = _bin(db, bin_uuid)
    if bin_row is None or not bin_row["is_active"]:
        return None
    latest = latest_cycle(db, bin_row["id"])
    if latest is not None and latest["closed_at"] is None:
        if latest["state"] == "AWAITING_WEIGHT":
            latest = _try_freeze(db, bin_row, latest, now) or latest
        return {"action": "open_cycle", "cycle_id": latest["id"], "state": latest["state"]}
    if latest is not None:
        latest = _close_out(db, bin_row, latest, now)
        if latest["rearmed_at"] is None:
            return {"action": "not_rearmed", "cycle_id": latest["id"]}
    hit = rules.crossing(bin_row, now)
    if hit is None:
        return None
    kg = rules.estimate_kg(hit.weight_kg)
    cycle, created = _create(db, bin_row, now, source=hit.source, hit=hit, kg=kg, estimate_source="SENSOR_NET_WEIGHT" if kg is not None else None,
                             priority=rules.priority_for(hit), problem=None if kg is not None else rules.estimate_problem(hit.weight_kg))
    return {"action": "created" if created else "adopted", "cycle_id": cycle["id"], "state": cycle["state"]}


def _close_out(db, bin_row: dict, closed: dict, now: datetime) -> dict:
    """Bookkeeping on the newest closed cycle: re-arm it once the bin is seen empty, flag a collection after which the bin reads full."""
    cfg = get_bin_settings()
    if closed["rearmed_at"] is None and not rearm_held(closed) and rules.rearmed(bin_row, now, closed["trigger_source"]):
        done = update(db, closed["id"], {"rearmed_at": clock.iso(now)}, {"rearmed_at": None})
        return done or get(db, closed["id"]) or closed
    if closed["state"] == "COLLECTED" and closed["still_full_at"] is None and closed["rearmed_at"] is None:
        collected_at = clock.parse(closed["collected_at"])
        if collected_at and rules.still_full(bin_row, now, collected_at, cfg.bin_still_full_grace_seconds):
            done = update(db, closed["id"], {"still_full_at": clock.iso(now)}, {"still_full_at": None})
            return done or get(db, closed["id"]) or closed
    return closed


def rearm_held(cycle: dict) -> bool:
    """A COLLECTED cycle whose bin is waiting for an official to confirm that no related (leftover) work remains."""
    return cycle["state"] == "COLLECTED" and cycle.get("rearmed_at") is None and not get_bin_settings().bin_auto_rearm_after_collected


def _follow_up_counts(db, client, latest: dict, now: datetime) -> dict | None:
    """Ask the fleet how many follow-up (leftover / driver-assistance) requests the collected request has, and store what it says on the cycle.
    Returns {"open", "cancelled"} or raises a BinError that stops the confirmation; None only when there is no fleet to ask (integration off).

    The counts are the fleet's own, read now: a missing or malformed number is NEVER read as 0 (refused, retryable), a fleet answer about another
    request is refused, and a follow-up chain the fleet cannot walk (CHAIN_TOO_DEEP / CHAIN_MALFORMED) is refused for an official to investigate."""
    if client is None or not latest.get("fleet_request_id"):
        return None
    rid = latest["fleet_request_id"]
    try:
        body = client.get_status(rid)
    except DispatchError as error:
        if error.kind == "BUSINESS" and error.code == "FOLLOW_UP_OPEN":
            raise BinError(409, "FOLLOW_UP_CHAIN_UNREADABLE", "The fleet service cannot follow this collection's follow-up requests (the chain is too deep or "
                           "inconsistent), so it cannot say whether work remains. The bin was not re-armed. Ask the fleet team to look into it.")
        raise BinError(502, "FLEET_FOLLOW_UPS_UNREADABLE", "The fleet service could not be asked whether follow-up work remains, so the bin was not re-armed. "
                       "Try again in a moment.")
    if interpret_fleet_identity(body)["request_id"] not in (None, rid):
        raise BinError(502, "FLEET_FOLLOW_UPS_UNREADABLE", "The fleet service answered about a different request, so the bin was not re-armed. Try again.")
    counts = interpret_follow_ups(body)
    if not counts["known"]:
        raise BinError(502, "FLEET_FOLLOW_UPS_UNKNOWN", "The fleet service did not report how many follow-up requests this collection has, so the bin was "
                       "not re-armed. Ask the fleet team whether it runs the current version.")
    update(db, latest["id"], {"fleet_open_follow_ups": counts["open"], "fleet_cancelled_follow_ups": counts["cancelled"],
                              "fleet_follow_ups_read_at": clock.iso(now), "updated_at": clock.iso(now)}, {"rearmed_at": None})
    return counts


def confirm_rearm(db, bin_row: dict, now: datetime, client=None) -> dict:
    """An official confirms that the fleet's collection (and any leftover work it created) is finished, so the bin may raise its next
    automatic request. The sensors must also show the bin below its re-arm level: the confirmation never overrides what the bin reports.

    The fleet is asked for the collected request's follow-up counts (`client`; None while the integration is off, which keeps the official's
    confirmation as the only check). An OPEN follow-up request refuses the confirmation: the work is not finished. Only CANCELLED follow-ups
    (no open work, but waste may have been left) do not stop it; the counts are stored and shown so the official decides knowingly. This never
    approves a truck and never creates a request: re-arming only lets the NEXT automatic cycle start, as before."""
    latest = latest_cycle(db, bin_row["id"])
    if latest is None or latest["closed_at"] is None:
        raise BinError(409, "COLLECTION_OPEN" if latest else "NOTHING_TO_REARM",
                       "This bin has an open collection request; it is re-armed after that request closes." if latest else "This bin has no collection to confirm")
    if latest["rearmed_at"] is not None:
        raise BinError(409, "ALREADY_REARMED", "This bin is already re-armed")
    if latest["state"] != "COLLECTED":
        raise BinError(409, "NOT_WAITING_FOR_CONFIRMATION", "Only a bin whose collection was completed waits for this confirmation")
    if not rules.rearmed(bin_row, now, latest["trigger_source"]):
        raise BinError(409, "BIN_NOT_BELOW_REARM_LEVEL", "The bin's sensors do not yet show it below its re-arm level (or the sensor that reported it full has no "
                       "fresh reading). Wait for fresh readings and try again.", {"cycle_id": latest["id"]})
    counts = _follow_up_counts(db, client, latest, now)
    if counts is not None and counts["open"] > 0:
        raise BinError(409, "FOLLOW_UP_OPEN_REMAINS", f"The fleet service still has {counts['open']} open follow-up request(s) from this collection "
                       f"({counts['cancelled']} cancelled), so the bin was not re-armed. Close them in the fleet dashboard first.",
                       {"cycle_id": latest["id"], "open_follow_ups": counts["open"], "cancelled_follow_ups": counts["cancelled"]})
    done = update(db, latest["id"], {"rearmed_at": clock.iso(now), "updated_at": clock.iso(now)}, {"rearmed_at": None})
    if done is None:
        raise BinError(409, "ALREADY_REARMED", "This bin is already re-armed")
    return done


def evaluate_closed(db, cycle: dict, now: datetime) -> dict:
    """Run the re-arm / still-full bookkeeping for a cycle that just closed (the poller calls this)."""
    bin_row = _bin(db, cycle["bin_id"])
    return _close_out(db, bin_row, cycle, now) if bin_row else cycle


def _try_freeze(db, bin_row: dict, cycle: dict, now: datetime) -> dict | None:
    """A cycle that triggered on the fill level waits for a weight. When a valid fresh weight is available, build and freeze the payload
    (exactly once: the update is conditional on the cycle still waiting)."""
    sig = rules.signals(bin_row, now)
    kg = rules.estimate_kg(sig.weight_kg)
    if kg is None:
        problem = rules.estimate_problem(sig.weight_kg)
        if cycle.get("last_error_message") != problem:
            return update(db, cycle["id"], {"last_error_message": problem, "updated_at": clock.iso(now)}, {"state": "AWAITING_WEIGHT"})
        return None
    if rules.rearmed(bin_row, now, cycle["trigger_source"]):
        text = ("A valid weight arrived, but the bin now reads below its re-arm level, so it looks emptied. No request was sent. "
                "Cancel this collection if it is no longer needed.")
        if cycle.get("last_error_message") != text:
            return update(db, cycle["id"], {"last_error_message": text, "updated_at": clock.iso(now)}, {"state": "AWAITING_WEIGHT"})
        return None
    return _freeze(db, bin_row, cycle, kg, "SENSOR_NET_WEIGHT", rules.priority_for(), now)


def _freeze(db, bin_row: dict, cycle: dict, kg: float, estimate_source: str, priority: str, now: datetime, entry: dict | None = None) -> dict | None:
    return update(db, cycle["id"], {
        "state": "PENDING_SEND", "estimated_kg": kg, "estimate_source": estimate_source,
        "payload": rules.build_payload(bin_row, cycle["cycle_key"], kg, priority), "payload_frozen_at": clock.iso(now),
        "next_attempt_at": clock.iso(now), "last_error_code": None, "last_error_message": None, "updated_at": clock.iso(now), **(entry or {})},
        {"state": "AWAITING_WEIGHT"})


# ---------------------------------------------------------------- official actions
def check_measured_quantity(value) -> float:
    """The quantity an official typed, validated like the fleet validates it: a number (not text, not a boolean), at least 0.01 and at most
    2000 kg BEFORE rounding, then rounded half-up to the 2 decimals the fleet stores. Raises 422, never repairs."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise BinError(422, "QUANTITY_INVALID", "The measured quantity must be a number of kilograms")
    raw = Decimal(str(value))
    if raw < Decimal(str(rules.MIN_ESTIMATE_KG)) or raw > Decimal(str(rules.MAX_ESTIMATE_KG)):
        raise BinError(422, "QUANTITY_OUT_OF_RANGE", f"The measured quantity must be between {rules.MIN_ESTIMATE_KG:g} and {rules.MAX_ESTIMATE_KG:g} kg")
    return float(raw.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def manual_request(db, bin_row: dict, now: datetime, quantity_kg=None, admin_id: str | None = None, note: str | None = None) -> tuple[dict, str]:
    """An official asks for a collection now (or supplies the quantity of a cycle that is waiting for one). Returns (cycle, outcome).

    The quantity is the bin's latest fresh, valid NET waste weight. Only when there is NONE may the official pass `quantity_kg`, a quantity
    they have measured: it is validated (0.01 to 2000 kg), stored with the official's id, the time and an optional note, and marked
    estimate_source OFFICIAL. While a valid sensor weight exists a typed quantity is refused (the sensor wins). With neither, nothing is
    created or sent: there is no default quantity."""
    sig = rules.signals(bin_row, now)
    sensor_kg = rules.estimate_kg(sig.weight_kg)
    typed = quantity_kg is not None
    entry = None
    if typed:
        kg = check_measured_quantity(quantity_kg)
        if sensor_kg is not None:
            raise BinError(409, "SENSOR_WEIGHT_AVAILABLE", "This bin has a valid measured weight, so that is used. Request the collection without a quantity.")
        source = "OFFICIAL"
        entry = {"estimate_entered_by": admin_id, "estimate_entered_at": clock.iso(now), "estimate_note": (note.strip()[:200] or None) if note else None}
    else:
        kg, source = sensor_kg, "SENSOR_NET_WEIGHT"
    existing = open_cycle(db, bin_row["id"])
    if existing:
        if existing["state"] == "AWAITING_WEIGHT" and kg is not None:
            done = _freeze(db, bin_row, existing, kg, source, rules.priority_for(), now, entry)
            if done:
                return done, "payload_set"
            existing = get(db, existing["id"]) or existing
        raise BinError(409, "COLLECTION_ALREADY_OPEN", "This bin already has an open collection request", {"cycle_id": existing["id"], "state": existing["state"]})
    if kg is None:
        raise BinError(409, "NO_VALID_WEIGHT", rules.estimate_problem(sig.weight_kg) + " An official who has measured the waste can enter that quantity.")
    hit = rules.crossing(bin_row, now)
    cycle, created = _create(db, bin_row, now, source="MANUAL", hit=hit, kg=kg, estimate_source=source, priority=rules.priority_for(), problem=None, entry=entry)
    if not created:
        raise BinError(409, "COLLECTION_ALREADY_OPEN", "This bin already has an open collection request", {"cycle_id": cycle["id"], "state": cycle["state"]})
    return cycle, "created"


def retry_now(db, cycle: dict, now: datetime) -> dict:
    """An official presses Retry: a FAILED send (or one waiting for its next attempt) is sent again from attempt 0, with the SAME frozen payload."""
    if cycle["state"] not in ("FAILED", "PENDING_SEND"):
        raise BinError(409, "NOT_RETRYABLE", f"A request in state {cycle['state']} cannot be retried")
    done = update(db, cycle["id"], {"state": "PENDING_SEND", "attempts": 0, "next_attempt_at": clock.iso(now), "updated_at": clock.iso(now)},
                  {"state": cycle["state"]})
    if done is None:
        raise BinError(409, "CHANGED_MEANWHILE", "The request changed while you were looking at it; reload it")
    return done


def claim_is_live(cycle: dict, now: datetime) -> bool:
    until = clock.parse(cycle.get("claim_until"))
    return bool(cycle.get("claim_token")) and until is not None and until > now


def cancel_locally(db, cycle: dict, admin_id: str, reason: str, now: datetime) -> dict:
    """Cancel a cycle that has NO fleet request (waiting for weight, waiting to send, failed). Refused while a sender holds it, so a
    POST in flight cannot create a request for a cycle we just closed."""
    if cycle.get("fleet_request_id"):
        raise BinError(409, "HAS_FLEET_REQUEST", "This request already exists in the fleet service and is cancelled there")
    if claim_is_live(cycle, now):
        raise BinError(409, "SEND_IN_PROGRESS", "The request is being sent to the fleet right now. Try again in a minute.")
    done = update(db, cycle["id"], {
        "state": "CANCELLED", "cancelled_at": clock.iso(now), "closed_at": clock.iso(now), "cancel_reason": reason[:200],
        "cancel_requested_by": admin_id, "cancel_requested_at": clock.iso(now), "next_attempt_at": None, "claim_token": None, "claim_until": None,
        "updated_at": clock.iso(now)},
        {"state": cycle["state"], "claim_token": cycle.get("claim_token"), "fleet_request_id": None})
    if done is None:
        raise BinError(409, "CHANGED_MEANWHILE", "The request changed while you were looking at it; reload it")
    return done


# ---------------------------------------------------------------- reading
def open_cycles_by_bin(db) -> dict[str, dict]:
    """bin uuid -> the cycle the dashboard shows: the open one, else the bin's newest collected cycle that is still not re-armed (the bin
    may still be full, or an official has yet to confirm that no related work remains)."""
    out: dict[str, dict] = {}
    for row in db.table(TABLE).select("*").is_("closed_at", "null").execute().data or []:
        out[row["bin_id"]] = row
    newest: dict[str, dict] = {}
    for row in db.table(TABLE).select("*").eq("state", "COLLECTED").is_("rearmed_at", "null").order("cycle_no", desc=True).execute().data or []:
        newest.setdefault(row["bin_id"], row)
    for bin_uuid, row in newest.items():
        if bin_uuid not in out and (row.get("still_full_at") or rearm_held(row)):
            out[bin_uuid] = row
    for row in db.table(TABLE).select("*").eq("last_error_code", rules.ORPHAN_CODE).order("cycle_no", desc=True).execute().data or []:
        if row["bin_id"] not in out and row.get("closed_at"):             # a request left in the fleet for a cancelled cycle: shown until the fleet closes it
            out[row["bin_id"]] = row
    return out


def integration_status() -> dict:
    cfg = get_bin_settings()
    return {"enabled": bool(cfg.bin_fleet_url.strip()), "key_configured": bool(cfg.fleet_member1_key.strip()),
            "max_attempts": cfg.bin_dispatch_max_attempts}


def view(cycle: dict, bin_row: dict | None, now: datetime) -> dict:
    """The cycle as officials see it. The payload, the claim token and every secret stay out; the quantity and the fleet reference are in."""
    cfg = get_bin_settings()
    status = integration_status()
    enabled = status["enabled"] and status["key_configured"]
    stage = rules.stage(cycle, enabled)
    held = rearm_held(cycle)
    blocked = cycle["state"] == "PENDING_SEND" and cycle.get("last_error_code") == rules.FOLLOW_UP_ERROR_CODE
    needs_attention = (stage in ("SEND_FAILED", "AWAITING_WEIGHT", "NEEDS_INVESTIGATION", "COMPETING_REQUEST", "REQUEST_LEFT_IN_FLEET")
                       or bool(cycle.get("still_full_at")) or held or cycle.get("cancel_state") in ("REFUSED", "UNCERTAIN")
                       or str(cycle.get("last_error_code") or "").startswith("FLEET_POLL_FOLLOW_UP"))
    out = {
        "cycle_id": cycle["id"], "cycle_key": cycle["cycle_key"], "cycle_no": cycle["cycle_no"],
        "bin_id": bin_row["bin_id"] if bin_row else None, "state": cycle["state"], "stage": stage, "stage_label": rules.STAGE_LABELS[stage],
        "message": rules.message(cycle, stage, bin_row, held), "needs_attention": needs_attention,
        "trigger": {"source": cycle["trigger_source"], "at": cycle["triggered_at"], "weight_kg": _num(cycle.get("trigger_weight_kg")),
                    "weight_percent": _num(cycle.get("trigger_weight_percent")), "fill_percent": cycle.get("trigger_fill_percent")},
        "estimated_quantity_kg": _num(cycle.get("estimated_kg")), "estimate_source": cycle.get("estimate_source"),
        "estimate_entry": ({"entered_by": cycle.get("estimate_entered_by"), "entered_at": cycle.get("estimate_entered_at"), "note": cycle.get("estimate_note")}
                           if cycle.get("estimate_source") == "OFFICIAL" else None),
        "follow_up": {"blocked": blocked, "since": cycle.get("follow_up_blocked_since"), "checks": cycle.get("follow_up_checks", 0),
                      "open_follow_ups": cycle.get("follow_up_open_count"),
                      "next_check_at": cycle.get("next_attempt_at") if blocked else None,
                      "last_checked_at": cycle.get("last_attempt_at") if cycle.get("follow_up_checks") else None},
        "fleet": {"request_id": cycle.get("fleet_request_id"), "status": cycle.get("fleet_status"), "truck_id": cycle.get("fleet_truck_id"),
                  "assignment_status": cycle.get("fleet_assignment_status"), "reassignments": cycle.get("truck_changes", 0),
                  "last_polled_at": cycle.get("last_polled_at")},
        "send": {"attempts": cycle["attempts"], "max_attempts": cfg.bin_dispatch_max_attempts, "next_attempt_at": cycle.get("next_attempt_at"),
                 "last_attempt_at": cycle.get("last_attempt_at"), "outcome_uncertain": bool(cycle.get("send_uncertain"))},
        "error": ({"code": cycle["last_error_code"], "message": cycle.get("last_error_message")} if cycle.get("last_error_code") else None),
        "cancel": {"state": cycle.get("cancel_state", "NONE"), "reason": cycle.get("cancel_reason"), "error_code": cycle.get("cancel_error_code")},
        "collected_at": cycle.get("collected_at"), "cancelled_at": cycle.get("cancelled_at"), "closed_at": cycle.get("closed_at"),
        "rearmed_at": cycle.get("rearmed_at"), "still_full": bool(cycle.get("still_full_at")), "still_full_at": cycle.get("still_full_at"),
        "waiting_for_truck": stage in ("RECOMMENDING", "NO_TRUCK", "PENDING_APPROVAL"),
        "leftover_status": ("NOT_VISIBLE_TO_THIS_KEY" if cycle.get("fleet_open_follow_ups") is None else
                            ("OPEN" if cycle["fleet_open_follow_ups"] else ("CANCELLED_ONLY" if cycle.get("fleet_cancelled_follow_ups") else "NONE"))
                            ) if cycle["state"] == "COLLECTED" else None,
        "leftovers": ({"open": cycle["fleet_open_follow_ups"], "cancelled": cycle.get("fleet_cancelled_follow_ups"), "read_at": cycle.get("fleet_follow_ups_read_at")}
                      if cycle["state"] == "COLLECTED" and cycle.get("fleet_open_follow_ups") is not None else None),
        "rearm": {"held": held, "automatic": bool(cfg.bin_auto_rearm_after_collected), "rearmed_at": cycle.get("rearmed_at"),
                  "can_confirm": held and bool(bin_row is not None and rules.rearmed(bin_row, now, cycle["trigger_source"]))},
        "can_retry": cycle["state"] in ("FAILED", "PENDING_SEND"), "can_cancel": cycle["closed_at"] is None,
        "can_enter_quantity": cycle["state"] == "AWAITING_WEIGHT" and cycle["closed_at"] is None,
    }
    if bin_row is not None and cycle["closed_at"] is None:
        out["current"] = {"weight_kg": _num(bin_row.get("last_weight_kg")), **rules.utilisation(bin_row, now),
                          "signals_disagree": rules.disagreement(bin_row, now, cfg.bin_signal_disagree_points)}
    return out


def _num(value):
    return None if value is None else float(value)
