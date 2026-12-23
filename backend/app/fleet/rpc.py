"""The ONLY way this module changes capacity, reservations, assignments or GPS state.

Every mutation is one `db.rpc()` call to a function in migration 003 (one Postgres transaction).
This wrapper pins each function's parameter names (a test compares them with the SQL signatures),
maps the function's business error codes to HTTP statuses, and turns database failures into
safe errors that never expose SQL text.
"""
import logging
from typing import Any

from postgrest.exceptions import APIError

from app.fleet.errors import FleetError

log = logging.getLogger("fleet.rpc")

# function -> parameter names in declaration order (tests compare with supabase/migrations/003_*.sql)
PARAMS: dict[str, tuple[str, ...]] = {
    "fleet_create_truck": ("p_truck_code", "p_registration", "p_max_capacity_kg", "p_waste_types", "p_home_area", "p_actor"),
    "fleet_update_truck": ("p_truck_code", "p_changes", "p_cancel_assignments", "p_actor"),
    "fleet_record_gps": ("p_truck_code", "p_lat", "p_lon", "p_recorded_at", "p_source", "p_future_tolerance_s"),
    "fleet_adjust_load": ("p_truck_code", "p_new_load_kg", "p_reason", "p_actor", "p_actor_kind", "p_driver_id"),
    "fleet_create_request": ("p_source", "p_source_id", "p_reference", "p_lat", "p_lon", "p_area", "p_address",
                             "p_category", "p_priority", "p_estimated_kg", "p_estimated_kg_source", "p_actor_kind"),
    "fleet_approve_assignment": ("p_request", "p_truck_code", "p_actor", "p_actor_kind", "p_asserted_by",
                                 "p_stale_s", "p_max_active"),
    "fleet_transition_assignment": ("p_assignment", "p_to", "p_actor", "p_actor_kind", "p_driver_id", "p_reason"),
    "fleet_cancel_assignment": ("p_assignment", "p_reason", "p_actor", "p_actor_kind"),
    "fleet_cancel_request": ("p_request", "p_reason", "p_actor", "p_actor_kind"),
    "fleet_cancel_request_guarded": ("p_request", "p_reason", "p_actor", "p_actor_kind", "p_block_in_progress"),   # migration 006
    "fleet_complete_assignment": ("p_assignment", "p_actual_kg", "p_leftover_kg", "p_actor", "p_actor_kind", "p_driver_id"),
    "fleet_create_assistance": ("p_assignment", "p_driver_id", "p_kind", "p_extra_kg", "p_note"),
    "fleet_ack_callback": ("p_request", "p_sent", "p_delivered"),
    "fleet_save_recommendation": ("p_request", "p_snapshot", "p_truck_code", "p_quote"),
    "fleet_callback_giveup": ("p_request", "p_sent", "p_code"),
    "fleet_approve_quoted": ("p_request", "p_truck_code", "p_expected_version", "p_actor", "p_actor_kind", "p_asserted_by",
                             "p_stale_s", "p_max_active"),
    # migration 007 (fleet_approve_quoted above is REPLACED by 007 with the same signature): staff recovery of a parked callback
    "fleet_callback_requeue": ("p_request", "p_expected", "p_max_attempts", "p_reason", "p_actor"),
}

# business code (from the SQL functions) -> HTTP status. Anything unlisted is a 500 (and a test fails).
CODE_STATUS: dict[str, int] = {
    "TRUCK_NOT_FOUND": 404, "REQUEST_NOT_FOUND": 404, "ASSIGNMENT_NOT_FOUND": 404,
    "VALIDATION_ERROR": 422, "INVALID_COORDINATES": 422, "TIMESTAMP_IN_FUTURE": 422, "NOT_A_DRIVER": 422,
    "APPROVAL_VIA_SOURCE_REQUIRED": 403,
    "DUPLICATE_TRUCK": 409, "ALREADY_ASSIGNED": 409, "REQUEST_NOT_APPROVABLE": 409, "TRUCK_NOT_ELIGIBLE": 409,
    "INSUFFICIENT_CAPACITY": 409, "NO_RECOMMENDATION": 409, "STALE_RECOMMENDATION": 409, "INVALID_TRANSITION": 409, "LOAD_EXCEEDS_CAPACITY": 409,
    "CAPACITY_BELOW_COMMITMENTS": 409, "DRIVER_ALREADY_ASSIGNED": 409, "TRUCK_HAS_ACTIVE_ASSIGNMENTS": 409,
    "REQUEST_ALREADY_COLLECTED": 409, "REQUEST_IN_PROGRESS": 409, "TRY_AGAIN": 409, "CONFLICT": 409,
    "CALLBACK_NOT_PENDING": 409, "CALLBACK_CHANGED": 409, "CALLBACK_NOT_PARKED": 409, "CALLBACK_NOT_REQUEUEABLE": 409,   # migration 007
    # migration 010 (SMART_BIN request identity). FOLLOW_UP_OPEN with extra.reason OPEN_FOLLOW_UP is a TEMPORARY blocked condition (it clears when the
    # leftover is collected or cancelled): a sender must wait and ask again. CHAIN_TOO_DEEP / CHAIN_MALFORMED never clear by themselves (data repair).
    "FOLLOW_UP_OPEN": 409, "ACTIVE_REQUEST_EXISTS": 409, "REFERENCE_AMBIGUOUS": 409,
}

_RETRYABLE = {"40P01", "40001"}      # deadlock detected, serialization failure
_MISSING_FUNCTION = {"PGRST202", "42883"}     # function not found in the schema cache / in Postgres
_CONSTRAINT = {"23514", "23505", "23503", "23502"}


def _invoke(db, name: str, params: dict[str, Any]) -> Any:
    return db.rpc(name, params).execute().data


def call(db, name: str, **kwargs: Any) -> dict[str, Any]:
    """Run one fleet function. Returns its `ok: true` payload; raises FleetError otherwise."""
    expected = PARAMS[name]
    got = tuple(kwargs)
    if set(got) != {p.removeprefix("p_") for p in expected}:
        raise TypeError(f"{name}: expected {[p.removeprefix('p_') for p in expected]}, got {list(got)}")
    params = {f"p_{k}": v for k, v in kwargs.items()}

    for attempt in (1, 2):
        try:
            result = _invoke(db, name, params)
            break
        except APIError as error:
            code = str(getattr(error, "code", "") or "")
            if code in _RETRYABLE and attempt == 1:
                log.warning("fleet rpc %s hit %s; retrying once", name, code)
                continue
            if code in _RETRYABLE:
                raise FleetError(409, "TRY_AGAIN", "The system was busy; please try again") from None
            if code in _CONSTRAINT:
                log.error("fleet rpc %s rejected by a database constraint (%s)", name, code)
                raise FleetError(409, "CONFLICT", "The change conflicts with existing data") from None
            if code in _MISSING_FUNCTION:       # the migration that adds this function is not applied yet: fail closed
                log.error("fleet rpc %s is not installed (apply the migration that adds it)", name)
                raise FleetError(503, "MIGRATION_REQUIRED", "A required database migration has not been applied yet") from None
            log.error("fleet rpc %s failed (sqlstate %s)", name, code or "?")
            raise FleetError(503, "DATABASE_ERROR", "The fleet database could not complete the request") from None
        except Exception:   # network failure, timeout, ... (never echo details to the client)
            log.exception("fleet rpc %s could not reach the database", name)
            raise FleetError(503, "DATABASE_UNAVAILABLE", "The fleet database is unavailable") from None

    if isinstance(result, list) and len(result) == 1:      # some client versions wrap scalars
        result = result[0]
    if not isinstance(result, dict) or "ok" not in result:
        log.error("fleet rpc %s returned an unexpected payload", name)
        raise FleetError(502, "DATABASE_ERROR", "The fleet database returned an unexpected response")
    if result["ok"]:
        return result
    code = str(result.get("code", ""))
    status = CODE_STATUS.get(code)
    if status is None:
        log.error("fleet rpc %s returned unmapped code %s", name, code)
        raise FleetError(500, "INTERNAL_ERROR", "The request could not be completed")
    raise FleetError(status, code, str(result.get("message", code)), result.get("extra") or None)
