"""BROWSER-TEST BACKEND (Member 3). Started by tests/browser/run.mjs; never used for anything else.

WHAT IS REAL: the FastAPI application of this branch (complaints, incidents, notifications, admin review, authorisation, validation, rate limits).
WHAT IS STUBBED, deliberately:
  * the DATABASE and FILE STORAGE: backend/tests/fake_supabase.FakeDatabase, an in-memory fake (no PostgreSQL, no Supabase);
  * AUTHENTICATION: a token is simply a user name known to that fake: asha, bala (citizens), admin (an ordinary official), officer (an incident officer),
    driver. Any other token is rejected with 401 (the browser checks use 'revoked' to prove the "session ended" handling).
  * the fleet and bin services: not configured.
All data is fictional.

SAFETY: Supabase settings are removed from the environment BEFORE the app is imported, the working directory is an empty folder (so no backend/.env is
read), `get_db` is overridden with the fake, the code that would create a real Supabase client is replaced by one that raises, and the server listens on
127.0.0.1 only. The process aborts at start if any Supabase setting is nevertheless present."""
import os
import sys

for _key in list(os.environ):
    if _key.upper().startswith(("SUPABASE", "SERVICE_ROLE", "DISPATCH_API", "BIN_API", "BIN_FLEET", "INTEGRATION_API", "FLEET_")):
        del os.environ[_key]
PORT = int(os.environ["HARNESS_PORT"])
WEB = os.environ["HARNESS_WEB_ORIGIN"]
assert WEB.startswith("http://127.0.0.1:"), WEB
os.environ["CORS_ORIGINS"] = WEB                           # read when the app is imported
sys.path.insert(0, os.environ["HARNESS_BACKEND_DIR"])

import app.config as _config  # noqa: E402  (importing it reads no settings yet)
_NO_ENV_FILE = os.path.join(os.getcwd(), "no-such.env")      # the app would otherwise read backend/.env, which on a developer's machine holds REAL Supabase keys
_config.ENV_FILE = _NO_ENV_FILE                               # the other settings modules import this name, so they see it too
_config.Settings.model_config["env_file"] = _NO_ENV_FILE
_config.get_settings.cache_clear()

import uvicorn  # noqa: E402

import app.db as dbmodule  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.db import get_db  # noqa: E402
from app.main import app  # noqa: E402
from tests.fake_supabase import FakeDatabase  # noqa: E402

settings = get_settings()
assert not settings.supabase_url and not settings.supabase_service_role_key, "a Supabase setting is present: refusing to start the harness"


def _never(*_a, **_k):
    raise AssertionError("the browser harness must never create a real Supabase client")


dbmodule.create_client = _never
dbmodule._client_for_this_thread = _never
settings.integration_api_key = "harness-only-key"
settings.dispatch_api_url = settings.bin_api_url = ""
settings.complaints_per_hour = settings.incidents_per_hour = 50          # the checks submit a handful of reports; the limit itself is tested elsewhere

fake = FakeDatabase()
for token, kw in [("asha", {}), ("bala", {}), ("admin", {"role": "admin"}), ("officer", {"role": "admin", "officer": True}), ("driver", {"role": "driver"})]:
    fake.add_user(token, name=token.capitalize(), **kw)
app.dependency_overrides[get_db] = lambda: fake
print("STUBBED: database and file storage = in-memory fake, authentication = token table (asha, bala, admin, officer, driver); all data fictional; listening on 127.0.0.1 only", flush=True)
print("READY", flush=True)
uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")
