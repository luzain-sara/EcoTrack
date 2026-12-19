"""Member 2 settings. Separate from Member 3's app/config.py so that file is not edited.

Loaded from the same backend/.env (unknown keys, such as Member 3's, are ignored).
Nothing here is a secret default: keys are empty unless configured.
"""
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict

from app.config import ENV_FILE


class FleetSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ENV_FILE, extra="ignore")

    # Incoming server-to-server keys (header X-Integration-Key). Empty = not configured.
    # Member 3's key for calling us is their existing DISPATCH_API_KEY (app.config).
    fleet_member1_key: str = ""   # Member 1 (smart bins): SMART_BIN requests only
    fleet_gps_key: str = ""       # hardware / simulator: GPS ingest only

    gps_stale_after_seconds: int = 120     # BR-04
    gps_future_tolerance_seconds: int = 60
    max_active_assignments: int = 3        # BR-05 E4

    routing_timeout_seconds: float = 2.0
    osrm_base_url: str = ""                # empty = straight-line estimates only

    # Outbound callback to Member 3. Empty = loopback to this same app.
    collection_status_url: str = ""
    demo_mode: bool = False                # enables simulator / reset endpoints in later phases


@lru_cache
def get_fleet_settings() -> FleetSettings:
    return FleetSettings()
