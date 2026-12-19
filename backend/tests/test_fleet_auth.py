"""Authorization foundations: scoped integration keys, admin-or-key, driver-only. Uses a
throwaway app so the shared app has no fake endpoints."""
import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.config import get_settings
from app.db import get_db
from app.fleet.deps import admin_or_integration, require_driver, require_integration
from app.fleet.errors import FleetError, fleet_error_handler
from app.fleet.settings import get_fleet_settings
from tests.conftest import auth

M3_KEY, M1_KEY, GPS_KEY = "m3-key-for-tests", "m1-key-for-tests", "gps-key-for-tests"


@pytest.fixture
def mini(db):
    app = FastAPI()
    app.add_exception_handler(FleetError, fleet_error_handler)

    @app.get("/complaints-only")
    def complaints_only(caller=Depends(require_integration("complaints"))):
        return {"scope": caller.scope, "sources": sorted(caller.allowed_sources)}

    @app.get("/either")
    def either(caller=Depends(admin_or_integration("complaints", "bins"))):
        return {"kind": caller.kind, "scope": caller.integration.scope if caller.integration else None}

    @app.get("/driver")
    def driver(user=Depends(require_driver)):
        return {"role": user.role}

    @app.get("/gps")
    def gps(caller=Depends(require_integration("gps"))):
        return {"scope": caller.scope}

    app.dependency_overrides[get_db] = lambda: db
    return TestClient(app)


@pytest.fixture
def keys(monkeypatch):
    monkeypatch.setattr(get_settings(), "dispatch_api_key", M3_KEY)
    monkeypatch.setattr(get_fleet_settings(), "fleet_member1_key", M1_KEY)
    monkeypatch.setattr(get_fleet_settings(), "fleet_gps_key", GPS_KEY)


def key(value):
    return {"X-Integration-Key": value}


# ---------------------------------------------------------------- an empty key never authenticates
def test_no_configured_key_means_503_even_for_an_empty_header(mini, monkeypatch):
    monkeypatch.setattr(get_settings(), "dispatch_api_key", "")
    monkeypatch.setattr(get_fleet_settings(), "fleet_member1_key", "")
    monkeypatch.setattr(get_fleet_settings(), "fleet_gps_key", "")
    for headers in ({}, key(""), key("anything")):
        response = mini.get("/complaints-only", headers=headers)
        assert response.status_code == 503 and response.json()["code"] == "NOT_CONFIGURED"


def test_missing_empty_or_wrong_key_is_401(mini, keys):
    for headers in ({}, key(""), key("wrong"), key(M3_KEY + "x")):
        response = mini.get("/complaints-only", headers=headers)
        assert response.status_code == 401 and response.json()["code"] == "INVALID_INTEGRATION_KEY"


def test_unconfigured_scope_is_skipped_not_matched(mini, monkeypatch):
    monkeypatch.setattr(get_settings(), "dispatch_api_key", M3_KEY)
    monkeypatch.setattr(get_fleet_settings(), "fleet_member1_key", "")      # unset
    assert mini.get("/either", headers=key("")).status_code == 401           # empty must not match the unset Member 1 key
    assert mini.get("/either", headers=key(M3_KEY)).json() == {"kind": "INTEGRATION", "scope": "complaints"}


# ---------------------------------------------------------------- keys are scoped
def test_keys_are_scoped_to_their_source(mini, keys):
    assert mini.get("/complaints-only", headers=key(M3_KEY)).json() == {"scope": "complaints", "sources": ["CITIZEN_COMPLAINT"]}
    assert mini.get("/complaints-only", headers=key(M1_KEY)).status_code == 401    # bin key cannot act as complaints
    assert mini.get("/complaints-only", headers=key(GPS_KEY)).status_code == 401
    assert mini.get("/either", headers=key(M1_KEY)).json()["scope"] == "bins"
    assert mini.get("/either", headers=key(GPS_KEY)).status_code == 401            # GPS key cannot approve
    assert mini.get("/gps", headers=key(GPS_KEY)).json() == {"scope": "gps"}
    assert mini.get("/gps", headers=key(M3_KEY)).status_code == 401


def test_the_same_secret_for_two_scopes_is_a_misconfiguration(mini, monkeypatch):
    monkeypatch.setattr(get_settings(), "dispatch_api_key", "shared-secret")
    monkeypatch.setattr(get_fleet_settings(), "fleet_member1_key", "shared-secret")
    response = mini.get("/either", headers=key("shared-secret"))
    assert response.status_code == 503 and response.json()["code"] == "NOT_CONFIGURED"


def test_integration_caller_source_rules(keys):
    from app.fleet.deps import authenticate_key
    m3 = authenticate_key(M3_KEY, ("complaints", "bins"))
    assert m3.may_use_source("CITIZEN_COMPLAINT") and not m3.may_use_source("SMART_BIN")
    m1 = authenticate_key(M1_KEY, ("complaints", "bins"))
    assert m1.may_use_source("SMART_BIN") and not m1.may_use_source("CITIZEN_COMPLAINT")
    assert not authenticate_key(GPS_KEY, ("gps",)).may_use_source("SMART_BIN")


# ---------------------------------------------------------------- admin JWT or key
def test_admin_token_is_accepted_and_other_roles_are_refused(mini, keys):
    assert mini.get("/either", headers=auth("admin")).json() == {"kind": "USER", "scope": None}
    for who in ("asha", "driver"):                                            # citizen and driver
        response = mini.get("/either", headers=auth(who))
        assert response.status_code == 403 and response.json()["code"] == "FORBIDDEN"


def test_bad_token_is_401_and_a_valid_key_cannot_rescue_a_bad_token(mini, keys):
    assert mini.get("/either", headers=auth("forged")).status_code == 401
    assert mini.get("/either", headers=auth("forged") | key(M3_KEY)).status_code == 401
    assert mini.get("/either").status_code == 401


# ---------------------------------------------------------------- drivers
def test_driver_routes_are_for_drivers_only(mini):
    assert mini.get("/driver", headers=auth("driver")).json() == {"role": "driver"}
    for who in ("admin", "officer", "asha"):
        response = mini.get("/driver", headers=auth(who))
        assert response.status_code == 403 and response.json()["code"] == "FORBIDDEN"
    assert mini.get("/driver").status_code == 401
    assert mini.get("/driver", headers=auth("forged")).status_code == 401
