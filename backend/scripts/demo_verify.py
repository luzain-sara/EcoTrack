"""demo_verify: opt-in hosted WRITE verification. Import is inert.

Run: venv/Scripts/python -I backend/scripts/demo_verify.py --i-understand-this-writes-fixtures
Requires matching config, disabled integration URLs and prior migration/body/privilege preflight.
Local mocked tests only are authorized during Phase 6D.1; fixture runs need separate approval.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import verification_safety as safe


def _execute(run):

    import json
    import os
    import secrets
    import sys
    import urllib.error
    import urllib.request
    from pathlib import Path

    ROOT = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(ROOT / "backend")); os.chdir(ROOT / "backend")
    from fastapi.testclient import TestClient  # noqa: E402

    from app.main import app  # noqa: E402
    from scripts.demo_fleet import read_credentials  # noqa: E402


    def env(path):
        out = {}
        for line in Path(path).read_text(encoding="utf-8-sig").splitlines():
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1); out[k.strip()] = v.strip().strip('"')
        return out


    be, fe = env(ROOT / "backend/.env"), env(ROOT / "frontend/.env")
    safe.preflight_config(be, fe)
    URL, SVC, ANON = be["SUPABASE_URL"].rstrip("/"), be["SUPABASE_SERVICE_ROLE_KEY"], fe["VITE_SUPABASE_ANON_KEY"]
    FAILED = []


    def rq(path, key, method="GET", body=None, extra=None):
        return run.transport(URL, key, path, method, body, extra)[:2]


    def login(email, password):
        return json.loads(rq("/auth/v1/token?grant_type=password", ANON, "POST", {"email": email, "password": password})[1])["access_token"]


    def check(name, value, info=""):
        run.check(name, bool(value))
        if not value:
            FAILED.append(name)


    def invariants_clean(response):
        """GET /api/fleet/invariants answers {"ok": true, "violations": []} when healthy (NOT a bare list)."""
        return response.status_code == 200 and response.json() == {"ok": True, "violations": []}


    def verify():
        client, creds, prefix = TestClient(app, follow_redirects=False), read_credentials(), "DM"
        safe.require_fleet_schema(lambda path: rq(path, SVC))
        tag = secrets.token_hex(6).upper()
        source_prefix = f"DEMOVERIFY-{tag}-"
        safe.require_empty_namespace(lambda path: rq(path, SVC), source_prefix, [])
        seed_before = safe.seed_snapshot(lambda path: rq(path, SVC))
        users = []
        # GPS goes stale after 120 s by design: refresh the DM trucks first (the same call as `demo_fleet gps`; only DM trucks)
        from app.db import get_db
        from scripts.demo_fleet import gps, plan
        gps(get_db(), plan(prefix, 3), say=lambda text: None)
        for n, cap, load in ((1, 500, 100), (2, 500, 200), (3, 300, 50)):
            token = login(creds[f"DEMO_{prefix}_DRIVER_{n}_EMAIL"], creds[f"DEMO_{prefix}_DRIVER_{n}_PASSWORD"])
            t = client.get("/api/driver/me", headers={"Authorization": "Bearer " + token}).json()["truck"]
            check(f"driver {n}: linked to {prefix}-00{n}, capacity {cap}/load {load}/free {cap - load}, GPS FRESH",
                  t["truck_id"] == f"{prefix}-00{n}" and t["max_capacity_kg"] == cap and t["current_load_kg"] == load
                  and t["available_capacity_kg"] == cap - load and t["location"]["freshness"] == "FRESH" and t["status"] == "ACTIVE", t)
        pw, em = secrets.token_urlsafe(18), f"demoverify-{tag.lower()}@example.com"
        rid = None
        try:
            uid = json.loads(rq("/auth/v1/admin/users", SVC, "POST", {"email": em, "password": pw, "email_confirm": True})[1])["id"]
            users.append(uid)
            rq(f"/rest/v1/profiles?id=eq.{uid}", SVC, "PATCH", {"role": "admin"}, {"Prefer": "return=minimal"})
            H = {"Authorization": "Bearer " + login(em, pw)}
            payload = {
                "source": "SMART_BIN", "source_id": source_prefix + "bin", "latitude": 12.9784, "longitude": 77.6408,
                "category": "OVERFLOWING_BIN", "priority": "HIGH", "estimated_quantity_kg": 150, "area": "Indiranagar"}
            run.intent("/api/dispatch/requests", "POST", payload)
            r = client.post("/api/dispatch/requests", headers=H, json=payload)
            check("fixture request created", r.status_code == 201)
            r.raise_for_status()
            body = r.json(); rid = body.get("request_id")
            ids = [c.get("truck_id") for c in (body.get("candidates") or [])]
            print("ranked:", ids)
            check("all three demo trucks are ranked; the seed trucks are not (stale GPS / no driver)",
                  set(ids) >= {f"{prefix}-001", f"{prefix}-002", f"{prefix}-003"} and not ({"TR-001", "TR-002", "TR-003"} & set(ids)), ids)
            check("rank 1 is the nearest truck with capacity (DM-001, Indiranagar)", ids[:1] == [f"{prefix}-001"], ids)
            check("invariants endpoint clean ({ok: true, violations: []})", invariants_clean(client.get("/api/fleet/invariants", headers=H)))
            trucks = [t for t in client.get("/api/fleet/trucks", headers=H).json() if t["truck_id"].startswith(prefix + "-")]
            check("recommendation reserved nothing (reserved 0 on every demo truck)", len(trucks) == 3 and all(t["reserved_kg"] == 0 for t in trucks), trucks)
        finally:
            safe.cleanup_fixtures(run, lambda path, method="GET": rq(path, SVC, method), tag=tag, source_prefix=source_prefix, users=users)
        check("seed data unchanged", safe.seed_snapshot(lambda path: rq(path, SVC)) == seed_before)
        rpc = json.loads(rq("/rest/v1/rpc/fleet_check_invariants", SVC, "POST", {})[1])
        check("database invariants (rpc) empty after cleanup", rpc == [], rpc)
        print("SUMMARY failed:", FAILED)
        return 1 if FAILED else 0


    result = verify()
    run.check("all demo checks", result == 0)


def main(argv=None):
    import os
    import secrets
    try:
        safe.require_opt_in(sys.argv[1:] if argv is None else argv)
    except safe.VerificationError as error:
        print("refused: " + str(error))
        return 2
    cwd = Path.cwd()
    run = safe.VerificationRun(Path(__file__).resolve().parents[1] / (".env.verification-" + secrets.token_hex(8) + ".local"))
    try:
        return run.finish(lambda: _execute(run))
    finally:
        os.chdir(cwd)


if __name__ == "__main__":
    sys.exit(main())
