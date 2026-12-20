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


@lru_cache
def get_bin_settings() -> BinSettings:
    return BinSettings()
