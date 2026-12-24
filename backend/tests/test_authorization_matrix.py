"""Who may call what, generated from the application's own route list.

The hand-written tests in test_api.py check chosen endpoints. This file walks EVERY operation the application
exposes (from its OpenAPI schema), so a route added later without an authorisation check fails here instead of
being found in production. Each operation is called with: no token, a forged token, a citizen, a driver, an
ordinary admin (not an incident officer) and an incident officer.

Rules checked:
* nothing except the health routes answers without a valid token (the integration-key routes answer 401/503);
* only the routes in CITIZEN_OK may be used by a citizen or a driver; every other route refuses them with 403;
* the officer-only routes refuse an ordinary admin as well (403), the incident record itself looks like 404.
"""
import re

import pytest

from app.main import app
from tests.conftest import auth

PUBLIC = {("GET", "/"), ("GET", "/health")}
KEY_PROTECTED_PREFIX = ("/api/integrations/",)          # header key, never a user token
FLEET_PREFIXES = ("/api/fleet", "/api/dispatch")         # Member 2's module (separate branch): its own auth, not judged here
DRIVER_PREFIX = ("/api/driver",)                          # Member 2's driver-role routes: a driver is meant to call them (their own checks)
DEVICE_KEY_ROUTES = {("POST", "/api/telemetry/readings")}  # Member 1's ESP32 route: X-Device-Key, never a user token

# Any signed-in user may call these; the handler then limits the data to the caller's own rows.
CITIZEN_OK = {
    ("GET", "/api/users/me"), ("PATCH", "/api/users/me"),
    ("POST", "/api/complaints"), ("GET", "/api/complaints/my"), ("GET", "/api/complaints/my/stats"),
    ("GET", "/api/complaints/{complaint_id}"),
    ("POST", "/api/incidents"), ("GET", "/api/incidents/my"), ("GET", "/api/incidents/{incident_id}"),
    ("GET", "/api/notifications"), ("POST", "/api/notifications/read-all"), ("PATCH", "/api/notifications/{notification_id}"),
}
# Officer-only: an ordinary admin must be refused too.
OFFICER_ONLY = {
    ("GET", "/api/admin/incidents"), ("PATCH", "/api/incidents/{incident_id}/status"),
    ("POST", "/api/incidents/{incident_id}/referral"), ("GET", "/api/incidents/{incident_id}/summary"),
}
UUID = "00000000-0000-0000-0000-000000000000"


def operations():
    for path, ops in app.openapi()["paths"].items():
        for method in ops:
            if method.upper() in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
                yield method.upper(), path


OPERATIONS = sorted(operations())


def call(client, method, path, who=None, token=None):
    url = re.sub(r"\{[^}]+\}", UUID, path)
    headers = auth(who) if who else ({"Authorization": f"Bearer {token}"} if token else {})
    body = {"json": {}} if method in {"POST", "PUT", "PATCH"} else {}
    return client.request(method, url, headers=headers, **body)


def test_the_route_list_is_not_empty_and_includes_the_known_surface():
    assert len(OPERATIONS) >= 25
    assert ("GET", "/api/admin/complaints") in OPERATIONS and ("POST", "/api/incidents") in OPERATIONS


@pytest.mark.parametrize("method, path", OPERATIONS)
def test_nothing_answers_without_a_valid_token(client, method, path):
    if (method, path) in PUBLIC or path.startswith(FLEET_PREFIXES):
        return
    if path.startswith(KEY_PROTECTED_PREFIX):
        assert call(client, method, path).status_code in {401, 503}
        return
    assert call(client, method, path).status_code == 401, "answers without a login"
    assert call(client, method, path, token="forged-token").status_code == 401, "accepts a forged token"


@pytest.mark.parametrize("who", ["asha", "driver"])
@pytest.mark.parametrize("method, path", OPERATIONS)
def test_citizens_and_drivers_reach_only_the_citizen_routes(client, method, path, who):
    if (method, path) in PUBLIC or (method, path) in CITIZEN_OK or path.startswith(FLEET_PREFIXES + KEY_PROTECTED_PREFIX):
        return
    if (method, path) in DEVICE_KEY_ROUTES:
        assert call(client, method, path, who=who).status_code == 401, "a user token must not open a device route"
        return
    if who == "driver" and path.startswith(DRIVER_PREFIX):
        return                                            # drivers are the audience of these routes; a citizen is still refused below
    status = call(client, method, path, who=who).status_code
    assert status == 403, f"{who} got {status} on {method} {path}: add an authorisation check or list it in CITIZEN_OK"


@pytest.mark.parametrize("method, path", sorted(OFFICER_ONLY))
def test_officer_routes_refuse_an_ordinary_admin_and_accept_an_officer(client, method, path):
    assert call(client, method, path, who="admin").status_code == 403
    assert call(client, method, path, who="officer").status_code != 403


def test_every_officer_only_route_still_exists():
    assert OFFICER_ONLY <= set(OPERATIONS), "an officer-only route was renamed: update OFFICER_ONLY"


def test_the_citizen_allowlist_has_no_stale_entries():
    assert CITIZEN_OK <= set(OPERATIONS), f"not routes any more: {sorted(CITIZEN_OK - set(OPERATIONS))}"
