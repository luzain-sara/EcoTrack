"""Member 1 settings. Separate from Member 3's app/config.py and Member 2's app/fleet/settings.py so neither is edited.
Read from the same backend/.env (unknown keys are ignored). No secret has a default value."""
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict

from app.config import ENV_FILE


class BinSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ENV_FILE, extra="ignore")

    # Telemetry ingestion limits (the device sends one small JSON object every report_interval_seconds, 30 by default).
    bin_max_body_bytes: int = 2048                 # the contract says < 1 KB; 2 KB leaves room for whitespace
    bin_device_rate_per_minute: int = 60           # per device key; the normal rate is 2 a minute
    bin_timestamp_tolerance_seconds: int = 300     # a device time further from the server's is ignored (kept as receipt time)
    # Weight vs the load cell rating (fractions of the bin's rated_kg).
    bin_weight_alarm_fraction: float = 0.90
    bin_weight_clear_fraction: float = 0.80
    # Collection detection in analytics: a fall of at least this many percentage points between readings.
    bin_collection_drop_points: int = 40

    # ---- SMART_BIN dispatch hand-off to Member 2's fleet service (migration 009). DISABLED unless BIN_FLEET_URL is set. ----
    # The integration key is Member 2's own FLEET_MEMBER1_KEY (the same variable name, so one value serves both sides). It is
    # read here, used only by the backend, and never returned by any route or written to a log, a cycle row or the firmware.
    bin_fleet_url: str = ""                          # base URL of the fleet service, e.g. https://fleet.example.com. EMPTY = DISABLED
    fleet_member1_key: str = ""                      # sent as X-Integration-Key; Member 2 scopes it to SMART_BIN requests only
    bin_dispatch_timeout_seconds: float = 10.0       # one HTTP call to the fleet (connect and read)
    bin_dispatch_max_attempts: int = 8               # sends per cycle, then it is parked as FAILED for an official
    bin_dispatch_backoff_base_seconds: int = 30      # retry delay after attempt n: base * 2**(n-1), capped
    bin_dispatch_backoff_max_seconds: int = 900
    bin_dispatch_claim_seconds: int = 60             # lease on a cycle being sent; always longer than the HTTP timeout
    bin_dispatch_pass_seconds: int = 60              # background pass interval (never below 15; 0 switches the scheduler off)
    bin_dispatch_poll_seconds: int = 60              # how often an ACTIVE cycle's fleet request is read
    bin_dispatch_poll_max_backoff_seconds: int = 900
    bin_dispatch_batch: int = 25                     # cycles handled per pass
    # Collection triggering (per-bin thresholds live in smart_bins; these are the cross-bin rules).
    bin_still_full_grace_seconds: int = 600          # after a collection, a bin still reading full this long later is flagged
    bin_signal_disagree_points: int = 40             # weight % and fill % further apart than this are shown as a disagreement
    bin_max_estimate_kg: float = 2000.0              # Member 2's limit for estimated_quantity_kg


@lru_cache
def get_bin_settings() -> BinSettings:
    return BinSettings()
