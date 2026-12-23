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
    # Offline detection without anyone looking at the dashboard: a background pass opens the OFFLINE alert of a bin that went silent.
    # The dashboard shows a silent bin as OFFLINE on every read regardless (computed from its last reading); this pass only makes the
    # persistent alert exist (and carry the right time) when nobody is polling. 0 switches it off; values 1..14 are raised to 15.
    bin_offline_sweep_seconds: int = 60
    # Raw reading retention. 0 = keep every reading forever (the DEFAULT: nothing is ever deleted unless an operator opts in). A bin reporting every
    # 30 s adds 2 880 rows a day. When set, readings older than this many days are deleted in small batches by the background watcher; the bin's
    # latest state, its alerts and its collection cycles are separate rows and are never touched. Values 1..29 are raised to 30. Analytics and
    # history can never look back further than this.
    bin_reading_retention_days: int = 0
    bin_retention_batch: int = 2000                # rows deleted per hourly pass (a backlog is worked off over several passes)
    # Retry de-duplication that does not need a clock. The firmware gives every reading a `reading_id` ("<boot nonce>-<number>") that stays the same on every
    # retry. It is STORED, and used to refuse a repeat, only when this is true, and it may only be switched on AFTER the additive reading-identity migration
    # (docs/proposals/smart_bin_reading_identity.proposal.sql) has been applied; otherwise the column does not exist and every reading that carries an id would
    # fail. False (the DEFAULT) = a reading_id is accepted and ignored, which is exactly the behaviour before it existed. Clients that never send one are
    # unaffected either way.
    bin_reading_id_storage: bool = False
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
    bin_dispatch_claim_seconds: int = 120            # lease on a cycle being sent (lookup + POST); raised automatically above 2 x the worst-case call time
    bin_dispatch_pass_seconds: int = 60              # background pass interval (never below 15; 0 switches the scheduler off)
    bin_dispatch_poll_seconds: int = 60              # how often an ACTIVE cycle's fleet request is read
    bin_dispatch_poll_max_backoff_seconds: int = 900
    bin_dispatch_batch: int = 25                     # cycles handled per pass
    # Collection triggering (per-bin thresholds live in smart_bins; these are the cross-bin rules).
    bin_still_full_grace_seconds: int = 600          # after a collection, a bin still reading full this long later is flagged
    bin_signal_disagree_points: int = 40             # weight % and fill % further apart than this are shown as a disagreement
    bin_max_estimate_kg: float = 2000.0              # Member 2's limit for estimated_quantity_kg
    # After the fleet reports a request COLLECTED, may the bin raise its next AUTOMATIC request by itself once the sensors read below the
    # re-arm level? OFF by default: a leftover collection creates a child DRIVER_ASSISTANCE request that the Member 1 key cannot see, so an
    # official confirms (POST /api/smart-bins/{bin_id}/collection/rearm) that no related work remains. Switch on only after Member 2 confirms
    # that COLLECTED is never reported while child work is open, or that the Member 1 key can see it.
    bin_auto_rearm_after_collected: bool = False

    def worst_call_seconds(self) -> float:
        """The longest one HTTP call to the fleet can take: connect (capped at 5 s) + write + read + pool, each bounded by the timeout."""
        return 3 * self.bin_dispatch_timeout_seconds + min(self.bin_dispatch_timeout_seconds, 5.0)

    def claim_seconds(self) -> int:
        """The lease length actually used: never shorter than a lookup plus a POST at their worst, with a margin."""
        return int(max(self.bin_dispatch_claim_seconds, 2 * self.worst_call_seconds() + 15))


@lru_cache
def get_bin_settings() -> BinSettings:
    return BinSettings()
