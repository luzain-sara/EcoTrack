"""BROWSER-TEST BACKEND (Member 1). Started by tests/browser/run.mjs; never used for anything else.

WHAT IS REAL: the FastAPI application of this branch (routes, validation, ingestion, alerts, the offline watcher, the analytics).
WHAT IS STUBBED, deliberately:
  * the DATABASE: backend/tests/bins_fakes.BinsDatabase, an in-memory fake (no PostgreSQL, no Supabase);
  * AUTHENTICATION: a token is simply a user name known to that fake ('admin' = an official, 'asha' = a citizen, 'driver'); anything else is 401.
  * the fleet and complaints services: not configured (their sections show their honest "unavailable" state).
All data is fictional (IND-001 ... DML-001).

SAFETY: Supabase settings are removed from the environment BEFORE the app is imported, the working directory is an empty folder (so no backend/.env is
read), `get_db` is overridden with the fake, the code that would create a real Supabase client is replaced by one that raises, and the server listens on
127.0.0.1 only. The process aborts at start if any Supabase setting is nevertheless present."""
import datetime as dt
import os
import sys
import threading
import time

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

import httpx  # noqa: E402
import uvicorn  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import app.db as dbmodule  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.db import get_db  # noqa: E402
from app.main import app  # noqa: E402
from app.smartbins import clock  # noqa: E402
from tests.bins_fakes import ADMIN, BinsDatabase, issue_key, reading, register_bin, send  # noqa: E402

settings = get_settings()
assert not settings.supabase_url and not settings.supabase_service_role_key, "a Supabase setting is present: refusing to start the harness"


def _never(*_a, **_k):
    raise AssertionError("the browser harness must never create a real Supabase client")


dbmodule.create_client = _never
dbmodule._client_for_this_thread = _never
settings.dispatch_api_url = settings.bin_api_url = ""

fake = BinsDatabase()
fake.add_user("asha", name="Asha Citizen")
fake.add_user("admin", role="admin", name="Municipal Admin")
fake.add_user("driver", role="driver", name="Driver")
app.dependency_overrides[get_db] = lambda: fake
api = TestClient(app)
server = None


@app.post("/__harness__/stop")                              # harness only: lets a check simulate "the service died"
def _stop():
    threading.Thread(target=lambda: (time.sleep(0.3), setattr(server, "should_exit", True)), daemon=True).start()
    return {"stopping": True}


def seed():
    spec = [("IND-001", "100 Feet Road", "Indiranagar", 12.9719, 77.6412, dict(fill=94, weight=3.7)),
            ("IND-002", "CMH Road", "Indiranagar", 12.9784, 77.6408, dict(fill=78, weight=2.1)),
            ("ULS-001", "Halasuru Metro Road", "Ulsoor", 12.9816, 77.6194, dict(fill=40, weight=1.0)),
            ("ULS-002", "Cambridge Road", "Ulsoor", 12.9742, 77.6168, dict(fill=55, weight=1.6)),
            ("DML-001", "Domlur Flyover", "Domlur", 12.9609, 77.6387, None)]
    keys = {}
    for bin_id, label, area, lat, lng, r in spec:
        register_bin(api, bin_id, label=label, area=area, latitude=lat, longitude=lng, capacity_kg=4, rated_kg=5)
        keys[bin_id] = issue_key(api, bin_id)
        if r:
            resp = send(api, keys[bin_id], reading(bin_id, fill=r["fill"], weight=r["weight"], distance=20.0))
            assert resp.status_code == 201, resp.text
    row = next(b for b in fake.rows("smart_bins") if b["bin_id"] == "ULS-002")        # ULS-002 went silent 20 minutes ago
    old = clock.iso(clock.now() - dt.timedelta(minutes=20))
    row["last_received_at"] = old
    row["last_reading_at"] = old
    print("sweep", api.post("/api/smart-bins/sweep", headers=ADMIN).json(), flush=True)
    return keys


def feeder(keys):
    """IND-001, IND-002 and ULS-001 keep reporting every 20 s; ULS-002 stays silent, DML-001 never reports."""
    vals = {"IND-001": (94, 3.7), "IND-002": (78, 2.1), "ULS-001": (40, 1.0)}
    time.sleep(2)
    while True:
        for b, (f, w) in vals.items():
            try:
                httpx.post(f"http://127.0.0.1:{PORT}/api/telemetry/readings", headers={"X-Device-Key": keys[b]},
                           json={"bin_id": b, "fill_level_percent": f, "weight_kg": w, "distance_cm": 20.0, "timestamp": None}, timeout=5)
            except Exception:       # noqa: BLE001 - the server may be going down on purpose
                pass
        time.sleep(20)


print("STUBBED: database = in-memory fake, authentication = token table (admin / asha / driver); all data fictional; listening on 127.0.0.1 only", flush=True)
threading.Thread(target=feeder, args=(seed(),), daemon=True).start()
server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="warning"))
print("READY", flush=True)
server.run()
