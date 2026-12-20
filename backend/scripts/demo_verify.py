"""Verify the persistent DM demo set (demo_fleet apply) on the project named in backend/.env. LOCAL TOOL (not pytest).

Read-mostly (it re-posts a fresh GPS fix for the three DM trucks, like `demo_fleet gps`, because GPS goes stale after 120 s): signs in as the three demo drivers (credentials from the git-ignored backend/.env.demo.local; never printed),
checks truck linkage / capacity / GPS freshness, then creates ONE throwaway admin user and ONE throwaway request to see the
ranking, and deletes both. Existing seed data and teammates' rows are never modified.
Run from backend/:  PYTHONPATH=. PYTHONIOENCODING=utf-8 ../venv/Scripts/python -I scripts/demo_verify.py     (exit 0 = all PASS)
"""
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
URL, SVC, ANON = be["SUPABASE_URL"].rstrip("/"), be["SUPABASE_SERVICE_ROLE_KEY"], fe["VITE_SUPABASE_ANON_KEY"]
FAILED = []


def rq(path, key, method="GET", body=None, extra=None):
    h = {"apikey": key, "Authorization": "Bearer " + key, "Content-Type": "application/json", **(extra or {})}
    try:
        with urllib.request.urlopen(urllib.request.Request(URL + path, data=json.dumps(body).encode() if body is not None else None,
                                                           headers=h, method=method), timeout=30) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def login(email, password):
    return json.loads(rq("/auth/v1/token?grant_type=password", ANON, "POST", {"email": email, "password": password})[1])["access_token"]


def check(name, value, info=""):
    print(("PASS " if value else "FAIL ") + name + ("" if value else "  [" + str(info)[:200] + "]"))
    if not value:
        FAILED.append(name)


def invariants_clean(response):
    """GET /api/fleet/invariants answers {"ok": true, "violations": []} when healthy (NOT a bare list)."""
    return response.status_code == 200 and response.json() == {"ok": True, "violations": []}


def main():
    client, creds, prefix = TestClient(app), read_credentials(), "DM"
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
    pw, em = secrets.token_urlsafe(18), f"demoverify-{secrets.token_hex(3)}@example.com"
    uid = json.loads(rq("/auth/v1/admin/users", SVC, "POST", {"email": em, "password": pw, "email_confirm": True})[1])["id"]
    rid = None
    try:
        rq(f"/rest/v1/profiles?id=eq.{uid}", SVC, "PATCH", {"role": "admin"}, {"Prefer": "return=minimal"})
        H = {"Authorization": "Bearer " + login(em, pw)}
        r = client.post("/api/dispatch/requests", headers=H, json={
            "source": "SMART_BIN", "source_id": f"DEMOVERIFY-{secrets.token_hex(3)}", "latitude": 12.9784, "longitude": 77.6408,
            "category": "OVERFLOWING_BIN", "priority": "HIGH", "estimated_quantity_kg": 150, "area": "Indiranagar"})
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
        if rid:
            for x in json.loads(rq(f"/rest/v1/fleet_collection_requests?public_id=eq.{rid}&select=id", SVC)[1]):
                rq(f"/rest/v1/audit_logs?entity_type=eq.collection_request&entity_id=eq.{x['id']}", SVC, "DELETE", None, {"Prefer": "return=minimal"})
                rq(f"/rest/v1/fleet_collection_requests?id=eq.{x['id']}", SVC, "DELETE", None, {"Prefer": "return=minimal"})
        rq(f"/rest/v1/audit_logs?actor_id=eq.{uid}", SVC, "DELETE", None, {"Prefer": "return=minimal"})
        rq(f"/auth/v1/admin/users/{uid}", SVC, "DELETE")
    rpc = json.loads(rq("/rest/v1/rpc/fleet_check_invariants", SVC, "POST", {})[1])
    check("database invariants (rpc) empty after cleanup", rpc == [], rpc)
    print("SUMMARY failed:", FAILED)
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
