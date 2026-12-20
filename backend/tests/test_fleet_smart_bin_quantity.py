"""Exact `estimated_quantity_kg` rules for a SMART_BIN request (Member 1's contract), pinned at the API boundary.

Layers, outermost first (the SQL layer is pinned in supabase/tests/fleet_smart_bin.test.mjs):
  1. Pydantic (`DispatchRequestCreate`): a number, 0.01 <= kg <= 2000, optional. Anything else is `422` before the database is touched.
  2. `fleet_create_request` (003): 0 < kg <= 5000 (a backstop; the API ceiling of 2000 is stricter), stored as numeric(9,2).
  3. The table CHECK `estimated_kg > 0` on the ROUNDED value: a weight below 0.005 kg would round to 0.00 and raise 23514, which `rpc.py`
     maps to `409 CONFLICT`. The 0.01 floor in layer 1 keeps that from ever being reachable through the API.
"""
import pytest
from pydantic import ValidationError

from app.fleet.constants import CATEGORY_DEFAULT_KG, MAX_ESTIMATE_KG, MIN_ESTIMATE_KG
from app.fleet.schemas import AssistanceBody, CompleteBody, DispatchRequestCreate
from tests.test_fleet_operations_api import M1_KEY, client, key, sdb  # noqa: F401  (fixtures)

BIN = {"source": "SMART_BIN", "source_id": "IND-001", "latitude": 12.9784, "longitude": 77.6408,
       "category": "OVERFLOWING_BIN", "priority": "HIGH"}


def parse(value):
    return DispatchRequestCreate.model_validate({**BIN, "estimated_quantity_kg": value})


def test_the_limits_are_exactly_0_01_and_2000():
    assert (MIN_ESTIMATE_KG, MAX_ESTIMATE_KG) == (0.01, 2000)


@pytest.mark.parametrize("kg", [0.01, 0.5, 0.99, 1, 3.4, 8, 10, 60, 180.13, 2000])
def test_a_weight_in_range_is_accepted_including_below_one_kilogram(kg):
    assert parse(kg).estimated_quantity_kg == kg         # a 3.4 kg demo bin must be sendable as measured, not rounded up to 1


@pytest.mark.parametrize("kg", [0, -1, -0.01, 0.001, 0.004, 0.0099, 1e-320, 2000.01, 2001, 5000, float("nan"), float("inf"), "abc", [], {}])
def test_a_weight_outside_the_range_or_not_a_number_is_rejected(kg):
    with pytest.raises(ValidationError):
        parse(kg)


def test_the_weight_is_optional_and_omitting_or_null_means_the_category_default():
    assert DispatchRequestCreate.model_validate(BIN).estimated_quantity_kg is None
    assert parse(None).estimated_quantity_kg is None
    assert CATEGORY_DEFAULT_KG["OVERFLOWING_BIN"] == 120          # what a bin with no weight reserves: far above a 3-8 kg demo bin


def test_json_numbers_in_string_or_boolean_form_are_coerced_by_pydantic_lax_mode_so_callers_must_send_numbers():
    """Documented, not endorsed: '3.4' -> 3.4 and true -> 1.0 are accepted today. Member 1 should send a JSON number."""
    assert parse("3.4").estimated_quantity_kg == 3.4
    assert parse(True).estimated_quantity_kg == 1.0


@pytest.mark.parametrize("kg", [0, 0.004, 2001, -5, "abc"])
def test_the_route_answers_422_for_a_bad_weight_before_any_database_call(client, sdb, kg):
    before = len(sdb.calls)
    response = client.post("/api/dispatch/requests", json={**BIN, "estimated_quantity_kg": kg}, headers=key(M1_KEY))
    assert response.status_code == 422
    assert len(sdb.calls) == before, "no fleet RPC is made (`calls` records rpc() only; validation runs first, before even the source check)"


def test_the_weight_is_rounded_to_the_stored_two_decimals_before_the_call():
    """003 compares the raw parameter with the rounded column to decide "did the request change?"; an unrounded repeat
    (180.126 vs stored 180.13) looked like a change every time and reset a pending quote."""
    assert parse(180.126).estimated_quantity_kg == 180.13
    assert parse(1999.996).estimated_quantity_kg == 2000.0 and parse(0.014).estimated_quantity_kg == 0.01
    assert parse(0.01).estimated_quantity_kg == parse(0.014).estimated_quantity_kg


def test_the_driver_weights_have_the_same_floor_because_the_same_column_type_stores_them():
    """Same defect class as the bin weight: a value that rounds to 0.00 reached the table CHECK and the whole completion rolled back with 409."""
    for bad in (0, 0.004, -1):
        with pytest.raises(ValidationError):
            CompleteBody.model_validate({"actual_kg": bad})
    assert CompleteBody.model_validate({"actual_kg": 3.456}).actual_kg == 3.46
    assert CompleteBody.model_validate({"actual_kg": 3, "leftover_kg": 0.004}).leftover_kg == 0, "sub-cent leftover is no leftover (no child request)"
    assert CompleteBody.model_validate({"actual_kg": 3, "leftover_kg": 0.126}).leftover_kg == 0.13
    for bad in (0, 0.004):
        with pytest.raises(ValidationError):
            AssistanceBody.model_validate({"assignment_id": "a", "kind": "EXTRA_WASTE", "estimated_extra_kg": bad})
    assert AssistanceBody.model_validate({"assignment_id": "a", "kind": "EXTRA_WASTE", "estimated_extra_kg": 0.126}).estimated_extra_kg == 0.13
