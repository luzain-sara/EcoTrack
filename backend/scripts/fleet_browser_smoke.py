"""Browser smoke test for the fleet dashboard (Phase 4). LOCAL TOOL, NOT PART OF `npm test`/pytest.

What it does (against the HOSTED Supabase project named in backend/.env and frontend/.env):
  1. creates throwaway fixtures: 1 admin + 3 driver accounts, 4 trucks (ZA/ZB/ZS/ZN-<tag>), 5 requests (P4SMOKE-<tag>-n);
  2. starts the backend (:8000) and the Vite dev server (:5173) itself, and headless Edge (DevTools port 9333);
  3. runs fleet_browser_smoke.mjs, which clicks through the real dashboard;
  4. stops ONLY the processes it started and deletes ONLY its own fixtures; compares the seed demo data
     (TR-001..003, DR-4001..4004, their assignments) before and after.
It never prints secrets, and refuses to run if integration callback URLs are configured.
Run:  venv/Scripts/python -I backend/scripts/fleet_browser_smoke.py [screenshot-dir]
Needs: Microsoft Edge (EDGE_PATH overrides the default location) and Node on PATH.
"""
import json, secrets, subprocess, sys, time, urllib.request, urllib.error, os, shutil
from pathlib import Path
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SCR = HERE
def env(p):
    out = {}
    for line in p.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1); out[k.strip()] = v.strip().strip('"').strip("'")
    return out
_be, _fe = env(ROOT / "backend/.env"), env(ROOT / "frontend/.env")
url = _be["SUPABASE_URL"].rstrip("/"); svc = _be["SUPABASE_SERVICE_ROLE_KEY"]; anon = _fe["VITE_SUPABASE_ANON_KEY"]
def req(path, key, method="GET", body=None, headers=None):
    h = {"apikey": key, "Authorization": "Bearer " + key}; h.update(headers or {}); data = None
    if body is not None: data = json.dumps(body).encode(); h["Content-Type"] = "application/json"
    r = urllib.request.Request(url + path, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(r, timeout=20) as resp: return resp.status, resp.read(), dict(resp.headers)
    except urllib.error.HTTPError as e: return e.code, e.read(), dict(e.headers)
    except Exception as e: return -1, str(type(e).__name__).encode(), {}
TAG = secrets.token_hex(3).upper()
APIB, WEB, CDP = "http://localhost:8000", "http://localhost:5173", 9333
SHOTS = sys.argv[1] if len(sys.argv) > 1 else str(ROOT / "docs/member2/screenshots")
EDGE = os.environ.get("EDGE_PATH", r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
procs = []; users = []; seed_before = None

def api(method, path, token=None, body=None, key=None):
    h = {"Content-Type": "application/json"}
    if token: h["Authorization"] = "Bearer " + token
    if key: h["X-Integration-Key"] = key
    r = urllib.request.Request(APIB + path, data=json.dumps(body).encode() if body is not None else None, headers=h, method=method)
    try:
        with urllib.request.urlopen(r, timeout=30) as resp:
            t = resp.read().decode(); return resp.status, (json.loads(t) if t else None)
    except urllib.error.HTTPError as e:
        t = e.read().decode()
        try: return e.code, json.loads(t)
        except Exception: return e.code, t

def kill(p):
    subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)


def snap_seed():
    out = []
    for p in ("fleet_trucks?truck_code=in.(TR-001,TR-002,TR-003)&order=truck_code",
              "fleet_collection_requests?public_id=in.(DR-4001,DR-4002,DR-4003,DR-4004)&order=public_id",
              "fleet_assignments?id=in.(f1ee7000-0000-4000-8000-000000000201,f1ee7000-0000-4000-8000-000000000202,f1ee7000-0000-4000-8000-000000000203)&order=id"):
        st, raw, _ = req("/rest/v1/" + p + "&select=*", svc); out.append(json.loads(raw))
    for t in out[0]: t.pop("last_gps_at", None); t.pop("updated_at", None)
    for r in out[1] + out[2]: r.pop("updated_at", None)
    return out

BE = _be
assert not BE.get("DISPATCH_API_URL") and not BE.get("COLLECTION_STATUS_URL"), "callbacks must stay disabled"
KC = BE["DISPATCH_API_KEY"]
codes = {k: f"Z{k}-{TAG}" for k in "ABSN"}     # A fresh near, B fresh far, S stale GPS, N no GPS
pw = secrets.token_urlsafe(18)
try:
    for cmd, cwd, name in (
        ([str(ROOT / "venv/Scripts/python.exe"), "-m", "uvicorn", "app.main:app", "--port", "8000", "--host", "127.0.0.1"], ROOT / "backend", "api"),
        (["node", "node_modules/vite/bin/vite.js", "--port", "5173", "--strictPort", "--host", "localhost"], ROOT / "frontend", "web")):
        procs.append(subprocess.Popen(cmd, cwd=str(cwd), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
    for probe in (APIB + "/health", WEB):
        for _ in range(60):
            try:
                if urllib.request.urlopen(probe, timeout=2).status == 200: break
            except Exception: time.sleep(0.5)
        else: raise SystemExit("server did not start: " + probe)

    def make_user(kind, name):
        email = f"p4smoke-{kind}-{secrets.token_hex(2)}-{TAG.lower()}@example.com"
        st, raw, _ = req("/auth/v1/admin/users", svc, "POST", {"email": email, "password": pw, "email_confirm": True, "user_metadata": {"full_name": name}})
        assert st in (200, 201), ("create user", st, raw[:200])
        uid = json.loads(raw)["id"]; users.append(uid)
        if kind != "citizen": req(f"/rest/v1/profiles?id=eq.{uid}", svc, "PATCH", {"role": kind}, {"Prefer": "return=minimal"})
        st, raw, _ = req("/auth/v1/token?grant_type=password", anon, "POST", {"email": email, "password": pw})
        return uid, email, json.loads(raw)["access_token"]
    seed_before = snap_seed()
    adm_id, adm_email, adm = make_user("admin", "P4 Smoke Admin")
    da, _, _ = make_user("driver", f"Driver Alpha {TAG}"); db, _, _ = make_user("driver", f"Driver Bravo {TAG}"); dc, _, _ = make_user("driver", f"Driver Charlie {TAG}")
    near, far = (12.9786, 77.6410), (12.9609, 77.6387)
    for k, cap, drv, pos in (("A", 300, da, near), ("B", 500, db, far), ("S", 400, None, None), ("N", 400, None, None)):
        st, b = api("POST", "/api/fleet/trucks", adm, {"truck_id": codes[k], "registration": f"Z{k}{TAG}1", "max_capacity_kg": cap, "home_area": "Indiranagar"}); assert st == 201, (st, b)
        if drv: assert api("PATCH", f"/api/fleet/trucks/{codes[k]}", adm, {"driver_id": drv})[0] == 200
        if pos: api("POST", f"/api/fleet/trucks/{codes[k]}/location", adm, {"latitude": pos[0], "longitude": pos[1]})
        if k in "AB": api("POST", f"/api/fleet/trucks/{codes[k]}/load-adjustment", adm, {"new_load_kg": 100, "reason": "smoke fixture"})
    old = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(time.time() - 900))
    api("POST", f"/api/fleet/trucks/{codes['S']}/location", adm, {"latitude": 12.99, "longitude": 77.62, "recorded_at": old})
    def mk(n, kg, prio="MEDIUM", source="SMART_BIN"):
        body = {"source": source, "source_id": f"P4SMOKE-{TAG}-{n}", "latitude": 12.9784, "longitude": 77.6408, "category": "OVERFLOWING_BIN",
                "priority": prio, "estimated_quantity_kg": kg, "area": "Indiranagar"}
        if source == "CITIZEN_COMPLAINT": body["reference"] = f"SMOKE-{TAG}"; st, b = api("POST", "/api/dispatch/requests", None, body, KC)
        else: st, b = api("POST", "/api/dispatch/requests", adm, body)
        assert st in (200, 201), (st, b); return b["request_id"]
    req_ids = {"n1": mk(1, 180, "HIGH"), "n2": mk(2, 1900), "n3": mk(3, 50, "LOW"), "n4": mk(4, 120, "MEDIUM", "CITIZEN_COMPLAINT"), "n5": mk(5, 60)}
    st, raw, _ = req("/rest/v1/rpc/fleet_check_invariants", svc, "POST", {}); print("invariants before:", "clean" if json.loads(raw) == [] else raw[:200])

    udir = Path(os.environ.get('TEMP', '.')) / f"edge-profile-{TAG}"
    edge = subprocess.Popen([EDGE, "--headless=new", f"--remote-debugging-port={CDP}", f"--user-data-dir={udir}", "--no-first-run", "--disable-gpu",
                             "--disable-extensions", "--window-size=1280,900", "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    procs.append(edge)
    for _ in range(60):
        try: urllib.request.urlopen(f"http://127.0.0.1:{CDP}/json/version", timeout=2); break
        except Exception: time.sleep(0.5)
    cfg = {"cdp": CDP, "web": WEB, "api": APIB, "email": adm_email, "password": pw, "shots": SHOTS, "trucks": codes, "req": req_ids, "driverC": f"Driver Charlie {TAG}"}
    out = subprocess.run(["node", str(SCR / "fleet_browser_smoke.mjs")], env={**os.environ, "SMOKE_CFG": json.dumps(cfg)}, capture_output=True, text=True, encoding="utf-8", timeout=420)
    print(out.stdout); print(out.stderr[-600:] if out.returncode else "")
    st, raw, _ = req("/rest/v1/rpc/fleet_check_invariants", svc, "POST", {}); print("invariants after run:", "clean" if json.loads(raw) == [] else raw[:300])
finally:
    for p in procs: kill(p)
    time.sleep(1)
    def d(path):
        s_, r_, _ = req(path, svc, "DELETE", None, {"Prefer": "return=minimal"}); return s_
    try:
        st, raw, _ = req(f"/rest/v1/fleet_collection_requests?source_id=like.P4SMOKE-{TAG}-*&select=id", svc); rids = [r["id"] for r in json.loads(raw)]
        if rids:
            st, raw, _ = req(f"/rest/v1/fleet_collection_requests?parent_request_id=in.({','.join(rids)})&select=id", svc); rids += [r["id"] for r in json.loads(raw)]
        st, raw, _ = req(f"/rest/v1/fleet_trucks?truck_code=like.Z*-{TAG}&select=id,truck_code", svc); trucks = json.loads(raw); tids = [t["id"] for t in trucks]
        c = {}
        if rids:
            ids = ",".join(rids)
            st, raw, _ = req(f"/rest/v1/fleet_assignments?request_id=in.({ids})&select=id", svc); aids = [a["id"] for a in json.loads(raw)]
            if aids: c["assist"] = d(f"/rest/v1/fleet_assistance_requests?assignment_id=in.({','.join(aids)})")
            c["assign_r"] = d(f"/rest/v1/fleet_assignments?request_id=in.({ids})")
            c["audit_r"] = d(f"/rest/v1/audit_logs?entity_type=eq.collection_request&entity_id=in.({ids})")
            c["requests"] = d(f"/rest/v1/fleet_collection_requests?id=in.({ids})")
        if tids:
            t = ",".join(tids)
            c["assign_t"] = d(f"/rest/v1/fleet_assignments?truck_id=in.({t})"); c["locs"] = d(f"/rest/v1/fleet_truck_locations?truck_id=in.({t})")
            for tr in trucks: d(f"/rest/v1/audit_logs?entity_type=eq.truck&entity_id=eq.{tr['truck_code']}")
            c["trucks"] = d(f"/rest/v1/fleet_trucks?id=in.({t})")
        for uid in users:
            req(f"/rest/v1/audit_logs?actor_id=eq.{uid}", svc, "DELETE", None, {"Prefer": "return=minimal"})
            s_, _, _ = req(f"/auth/v1/admin/users/{uid}", svc, "DELETE"); c[f"u{uid[:4]}"] = s_
        print("cleanup:", c)
        st, raw, _ = req(f"/rest/v1/fleet_trucks?truck_code=like.Z*-{TAG}&select=id", svc); lt = len(json.loads(raw))
        st, raw, _ = req(f"/rest/v1/fleet_collection_requests?source_id=like.P4SMOKE-{TAG}-*&select=id", svc); lr = len(json.loads(raw))
        lp = 0
        if users:
            st, raw, _ = req(f"/rest/v1/profiles?id=in.({','.join(users)})&select=id", svc); lp = len(json.loads(raw))
        print(f"leftover fixtures: trucks={lt} requests={lr} profiles={lp}")
        st, raw, _ = req("/rest/v1/rpc/fleet_check_invariants", svc, "POST", {}); print("invariants after cleanup:", "clean" if json.loads(raw) == [] else raw[:300])
        print("seed demo data unchanged:", snap_seed() == seed_before)
        st, raw, _ = req("/rest/v1/profiles?select=role", svc)
        from collections import Counter; print("profile roles after:", dict(Counter(r["role"] for r in json.loads(raw))))
    except Exception as e:
        print("CLEANUP PROBLEM:", type(e).__name__, str(e)[:200])
    shutil.rmtree(Path(os.environ.get("TEMP", ".")) / f"edge-profile-{TAG}", ignore_errors=True)
    left = subprocess.run(["netstat", "-ano"], capture_output=True, text=True).stdout
    print("ports still listening:", [p for p in ("8000", "5173", "9333") if f":{p} " in left and "LISTENING" in "".join(l for l in left.splitlines() if f":{p} " in l)])
