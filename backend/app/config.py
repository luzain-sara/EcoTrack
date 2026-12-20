"""Application settings, loaded from environment variables (or backend/.env)."""
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ENV_FILE = Path(__file__).resolve().parents[1] / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ENV_FILE, extra="ignore")

    supabase_url: str = ""
    supabase_service_role_key: str = ""  # BACKEND ONLY - never expose to the browser
    cors_origins: str = "http://localhost:5173"

    # Member 2 (truck dispatch). Empty -> built-in MOCK dispatch adapter.
    dispatch_api_url: str = ""
    # Member 1 (smart bins). Empty -> built-in MOCK bin directory.
    bin_api_url: str = ""
    # Server-to-server secrets. Use a DIFFERENT value for each: a service that
    # receives one of our outgoing keys must not be able to call us with it.
    integration_api_key: str = ""  # incoming: Member 2 -> our collection-status callback
    dispatch_api_key: str = ""     # outgoing: us -> Member 2
    bin_api_key: str = ""          # outgoing: us -> Member 1

    # Dispatch call limits. A recommendation older than this is treated as expired and must be
    # requested again before it can be approved (our own policy: Member 2 does not expire them).
    dispatch_timeout_seconds: float = 15
    dispatch_recommendation_max_age_seconds: int = 900

    # Anti-spam limits (per user, per hour)
    complaints_per_hour: int = 10
    incidents_per_hour: int = 5

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip().rstrip("/") for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
