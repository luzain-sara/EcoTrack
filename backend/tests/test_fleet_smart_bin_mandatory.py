"""Phase 6C.2 corrective pass: a SMART_BIN request made with FLEET_MEMBER1_KEY (scope `bins`) MUST carry
  * its collection-cycle key as `reference` (exactly '<source_id>-C<1-9 digits>', the contract migration 010 replays on), and
  * an explicit `estimated_quantity_kg` (0.01-2000, two decimals; the 120 kg category default is never substituted).
Both are refused with 422 in the standard validation shape BEFORE any database call. Staff (admin JWT) and every other source keep
their behaviour (a complaint reference is free text; a staff bin request may omit both). Member 1's duties: docs/member2/API_CONTRACT.md s18."""
import pytest

from app.fleet.routers.dispatch import is_cycle_key
from tests.test_fleet_operations_api import M1_KEY, M3_KEY, _default_save_recommendation, auth, client, key, member3_create_payload, request_json, sdb  # noqa: F401

BIN = {"source": "SMART_BIN", "source_id": "IND-001", "reference": "IND-001-C7", "latitude": 12.9719, "longitude": 77.6412,
       "category": "OVERFLOWING_BIN", "priority": "HIGH", "estimated_quantity_kg": 3.4}


def ok():
    return {"ok": True, "is_new": True, "request": request_json(estimated_kg=3.4, estimated_kg_source="PROVIDED")}


def post(client, payload=None, headers=None, **override):
    body = {**BIN, **override} if payload is None else payload
    return client.post("/api/dispatch/requests", json=body, headers=headers or key(M1_KEY))


def locs(response):
    return sorted(tuple(item["loc"]) for item in response.json()["detail"])


# ------------------------------------------------------------------ the cycle-key predicate (mirrors the SQL v_keyed test)
@pytest.mark.parametrize("source_id,reference,expected", [
    ("IND-001", "IND-001-C1", True), ("IND-001", "IND-001-C012", True), ("IND-001", "IND-001-C123456789", True),
    ("IND-001", "IND-001-C1234567890", False),          # 10 digits
    ("IND-001", "IND-001-C", False), ("IND-001", "IND-001-Cx", False), ("IND-001", "IND-001-C1x", False), ("IND-001", "IND-001-C-1", False),
    ("IND-001", "ind-001-c1", False), ("IND-001", "IND-001-c1", False), ("IND-001", "IND-001-C 1", False), ("IND-001", " IND-001-C1", False),
    ("IND-001", "IND-001-C1 ", False), ("IND-001", "IND-001-C1\n", False), ("IND-001", "IND-002-C1", False), ("IND-001", "IND-001", False),
    ("IND-001", "IND-0011-C1", False), ("IND-001", "XIND-001-C1", False), ("IND-001", "", False), ("IND-001", None, False),
    ("IND-001", "IND-001-C١٢", False),                   # Arabic-Indic digits are not [0-9]
    ("A", "A-C1", True), ("A-C1", "A-C1-C2", True), ("A-C1", "A-C2", False),
])
def test_the_cycle_key_predicate(source_id, reference, expected):
    assert is_cycle_key(source_id, reference) is expected


# ------------------------------------------------------------------ reference: missing, malformed, mismatched, overlength -> 422
@pytest.mark.parametrize("override", [
    {"reference": None}, {"reference": ""}, {"reference": "   "}, {"reference": "IND-001"}, {"reference": "BLR-CMP-1001"},
    {"reference": "IND-001-C"}, {"reference": "IND-001-Cx"}, {"reference": "IND-001-C1x"}, {"reference": "ind-001-c1"},
    {"reference": "IND-002-C1"},                        # another bin's key
    {"reference": "IND-001-C1234567890"},               # 10 digits
    {"reference": "IND-001-C" + "1" * 60},              # overlength (> 64): refused by the model
    {"reference": "x" * 65},
])
def test_a_missing_malformed_mismatched_or_overlength_reference_is_422_and_nothing_is_called(client, sdb, override):
    response = post(client, **override)
    assert response.status_code == 422, response.text
    assert ("reference",) in locs(response)
    assert sdb.calls == []


def test_a_request_without_any_reference_field_is_422(client, sdb):
    body = {k: v for k, v in BIN.items() if k != "reference"}
    response = post(client, payload=body)
    assert response.status_code == 422 and locs(response) == [("reference",)]
    assert sdb.calls == []


def test_the_models_edge_whitespace_strip_still_applies_so_a_padded_key_is_that_key(client, sdb):
    sdb.script("fleet_create_request", ok())
    assert post(client, reference="  IND-001-C7 \t").status_code == 201
    assert sdb.last("fleet_create_request")["p_reference"] == "IND-001-C7"


def test_the_source_id_is_stripped_before_it_is_compared_with_the_reference(client, sdb):
    sdb.script("fleet_create_request", ok())
    assert post(client, source_id=" IND-001 ").status_code == 201
    assert sdb.last("fleet_create_request")["p_source_id"] == "IND-001"


@pytest.mark.parametrize("reference", ["IND-001-C7", "IND-001-C07", "IND-001-C123456789"])
def test_a_valid_cycle_key_reaches_the_database_exactly_as_sent(client, sdb, reference):
    sdb.script("fleet_create_request", ok())
    assert post(client, reference=reference).status_code == 201
    assert sdb.last("fleet_create_request")["p_reference"] == reference


# ------------------------------------------------------------------ quantity: missing, null, invalid -> 422, never the 120 kg default
@pytest.mark.parametrize("override", [{"estimated_quantity_kg": None}, {"estimated_quantity_kg": 0}, {"estimated_quantity_kg": 0.004},
                                      {"estimated_quantity_kg": -1}, {"estimated_quantity_kg": 2000.01}, {"estimated_quantity_kg": "abc"}])
def test_a_null_or_invalid_quantity_is_422_and_nothing_is_called(client, sdb, override):
    response = post(client, **override)
    assert response.status_code == 422, response.text
    assert sdb.calls == []


def test_an_omitted_quantity_is_422_not_the_category_default(client, sdb):
    body = {k: v for k, v in BIN.items() if k != "estimated_quantity_kg"}
    response = post(client, payload=body)
    assert response.status_code == 422 and locs(response) == [("estimated_quantity_kg",)]
    assert sdb.calls == []


def test_both_defects_are_reported_together(client, sdb):
    body = {k: v for k, v in BIN.items() if k not in ("reference", "estimated_quantity_kg")}
    assert locs(post(client, payload=body)) == [("estimated_quantity_kg",), ("reference",)]


@pytest.mark.parametrize("kg,stored", [(0.01, 0.01), (3.4, 3.4), (180.126, 180.13), (2000, 2000), (1999.996, 2000.0)])
def test_the_bounds_and_two_decimal_normalisation_are_unchanged(client, sdb, kg, stored):
    sdb.script("fleet_create_request", ok())
    assert post(client, estimated_quantity_kg=kg).status_code == 201
    sent = sdb.last("fleet_create_request")
    assert (sent["p_estimated_kg"], sent["p_estimated_kg_source"]) == (stored, "PROVIDED")


# ------------------------------------------------------------------ what does NOT change
def test_replay_and_active_request_exists_still_pass_through_for_a_valid_key(client, sdb):
    sdb.script("fleet_create_request", {"ok": True, "is_new": False, "reopened": False, "request": request_json(status="COLLECTED")})
    assert post(client).status_code == 200
    sdb.script("fleet_create_request", {"ok": False, "code": "ACTIVE_REQUEST_EXISTS", "message": "x",
                                        "extra": {"request_id": "DR-5001", "status": "ASSIGNED", "reference": "IND-001-C6"}})
    response = post(client)
    assert response.status_code == 409 and response.json()["code"] == "ACTIVE_REQUEST_EXISTS"


def test_staff_may_still_create_a_bin_request_without_a_reference_or_a_quantity(client, sdb):
    sdb.script("fleet_create_request", ok())
    body = {k: v for k, v in BIN.items() if k not in ("reference", "estimated_quantity_kg")}
    assert client.post("/api/dispatch/requests", json=body, headers=auth("admin")).status_code == 201
    sent = sdb.last("fleet_create_request")
    assert sent["p_reference"] is None and sent["p_estimated_kg_source"] == "CATEGORY_DEFAULT" and sent["p_actor_kind"] == "USER"


def test_staff_bin_requests_may_use_any_reference(client, sdb):
    sdb.script("fleet_create_request", ok())
    assert client.post("/api/dispatch/requests", json={**BIN, "reference": "whatever"}, headers=auth("admin")).status_code == 201


def test_a_complaint_keeps_a_free_text_reference_and_the_category_default(client, sdb):
    sdb.script("fleet_create_request", {"ok": True, "is_new": True, "request": request_json()})
    assert client.post("/api/dispatch/requests", json=member3_create_payload(), headers=key(M3_KEY)).status_code == 201
    sent = sdb.last("fleet_create_request")
    assert sent["p_reference"] == "BLR-CMP-1001" and sent["p_estimated_kg_source"] == "CATEGORY_DEFAULT"
    nothing = {k: v for k, v in member3_create_payload().items() if k != "reference"}
    assert client.post("/api/dispatch/requests", json=nothing, headers=key(M3_KEY)).status_code == 201


def test_the_source_check_still_comes_first_so_a_complaints_key_gets_403_not_422(client, sdb):
    body = {k: v for k, v in BIN.items() if k not in ("reference", "estimated_quantity_kg")}
    assert client.post("/api/dispatch/requests", json=body, headers=key(M3_KEY)).status_code == 403
    assert sdb.calls == []
