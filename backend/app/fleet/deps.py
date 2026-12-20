"""Authorization dependencies for the fleet module. Reuses Member 3's authentication
(app.auth): no second login system, no bypass.

Roles (profiles.role): citizen | admin | driver.  admin = municipal staff / dispatcher.
Integration keys (header X-Integration-Key) are scoped; an empty or unset key NEVER matches.
"""
import hmac
from dataclasses import dataclass

from fastapi import Depends, Header
from fastapi.security import HTTPAuthorizationCredentials

from app.auth import CurrentUser, bearer, get_current_user, require_admin  # noqa: F401  (require_admin re-exported)
from app.config import get_settings
from app.db import get_db
from app.fleet.errors import FleetError
from app.fleet.settings import get_fleet_settings

# scope -> source types that key may create/read/act on
SCOPE_SOURCES: dict[str, frozenset[str]] = {
    "complaints": frozenset({"CITIZEN_COMPLAINT"}),   # Member 3 (their existing DISPATCH_API_KEY)
    "bins": frozenset({"SMART_BIN"}),                 # Member 1
    "gps": frozenset(),                               # hardware / simulator: location ingest only
}


def _configured_keys(scopes: tuple[str, ...]) -> dict[str, str]:
    keys = {
        "complaints": get_settings().dispatch_api_key,
        "bins": get_fleet_settings().fleet_member1_key,
        "gps": get_fleet_settings().fleet_gps_key,
    }
    return {scope: keys[scope] for scope in scopes if keys[scope]}   # unset keys are skipped, never compared


@dataclass(frozen=True)
class IntegrationCaller:
    scope: str

    @property
    def allowed_sources(self) -> frozenset[str]:
        return SCOPE_SOURCES[self.scope]

    def may_use_source(self, source_type: str) -> bool:
        return source_type in self.allowed_sources


@dataclass(frozen=True)
class Caller:
    """Who is calling a route that accepts either an admin or a key."""
    kind: str                                  # "USER" | "INTEGRATION"
    user: CurrentUser | None = None
    integration: IntegrationCaller | None = None


def authenticate_key(provided: str, scopes: tuple[str, ...]) -> IntegrationCaller:
    configured = _configured_keys(scopes)
    if not configured:
        raise FleetError(503, "NOT_CONFIGURED", "No integration key is configured for this endpoint")
    if len(set(configured.values())) != len(configured):      # same secret reused for two scopes
        raise FleetError(503, "NOT_CONFIGURED", "Integration keys must be different for each caller")
    matched = None
    for scope, key in configured.items():                       # compare against all: no early exit
        if provided and hmac.compare_digest(provided.encode(), key.encode()):
            matched = scope
    if matched is None:
        raise FleetError(401, "INVALID_INTEGRATION_KEY", "Missing or invalid integration key")
    return IntegrationCaller(scope=matched)


def require_integration(*scopes: str):
    """Dependency factory: only a valid key whose scope is one of `scopes`."""
    def dependency(x_integration_key: str = Header("")) -> IntegrationCaller:
        return authenticate_key(x_integration_key, scopes)
    return dependency


def admin_or_integration(*scopes: str):
    """Dependency factory: an admin's Bearer token OR a valid scoped key. A Bearer token wins."""
    def dependency(
        credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
        x_integration_key: str = Header(""),
        db=Depends(get_db),
    ) -> Caller:
        if credentials is not None:
            user = get_current_user(credentials, db)
            if not user.is_admin:
                raise FleetError(403, "FORBIDDEN", "Only BBMP officials can do this")
            return Caller(kind="USER", user=user)
        return Caller(kind="INTEGRATION", integration=authenticate_key(x_integration_key, scopes))
    return dependency


def require_driver(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    """Drivers only (an admin is not automatically a driver). The 'own truck / own tasks'
    check is applied per object in the driver endpoints (Phase 5); other drivers' objects return 404."""
    if user.role != "driver":
        raise FleetError(403, "FORBIDDEN", "Only drivers can do this")
    return user
