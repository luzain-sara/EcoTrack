"""Browser + API smoke test for the driver portal and the GPS simulator (Phase 5). LOCAL TOOL, NOT PART OF pytest/npm test.

Runs against the HOSTED Supabase project named in backend/.env and frontend/.env, with throwaway fixtures only:
  * 1 officer (admin), 2 drivers, 1 citizen; trucks ZPA-<tag> (driver A) and ZPB-<tag> (driver B); smart-bin requests P5SMOKE-<tag>-n;
  * starts the backend on :8000 WITH DEMO_MODE=true (set for that process only, never written to any file), a second backend on
    :8001 with DEMO_MODE off, the Vite dev server (:5173) and headless Edge (DevTools :9333);
  * fleet_driver_smoke.mjs drives two separate browser profiles (officer and driver) through the whole officer->driver workflow;
  * afterwards this script runs the authorisation checks over HTTP and compares the seed demo data before/after.
Cleanup removes only its own fixtures (incl. leftover and help-request children, any depth) and stops only the processes it started.
It never prints secrets, and refuses to run if integration callback URLs are configured.
Run:  venv/Scripts/python -I backend/scripts/fleet_driver_smoke.py [screenshot-dir]
Needs: Microsoft Edge (EDGE_PATH overrides the default location) and Node on PATH.
"""
import json, secrets, subprocess, sys, time, urllib.request, urllib.error, os, shutil
from pathlib import Path
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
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
    for attempt in range(4):                       # a flaky connection must never leave fixtures behind
        r = urllib.request.Request(url + path, data=data, headers=h, method=method)
        try:
            with urllib.request.urlopen(r, timeout=30) as resp: return resp.status, resp.read(), dict(resp.headers)
        except urllib.error.HTTPError as e: return e.code, e.read(), dict(e.headers)
        except Exception as e: last = str(type(e).__name__).encode(); time.sleep(2 * (attempt + 1))
    return -1, last, {}
TAG = secrets.token_hex(3).upper()
APIB, API_OFF, WEB, CDP = "http://localhost:8000", "http://localhost:8001", "http://localhost:5173", 9333
SHOTS = sys.argv[1] if len(sys.argv) > 1 else str(ROOT / "docs/member2/screenshots")
EDGE = os.environ.get("EDGE_PATH", r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
procs = []; users = []; seed_before = None; failures = []

def api(method, path, token=None, body=None, key=None, base=APIB, gps_key=None):
    h = {"Content-Type": "application/json"}
    if token: h["Authorization"] = "Bearer " + token
    if key: h["X-Integration-Key"] = key
    if gps_key: h["X-Integration-Key"] = gps_key
    r = urllib.request.Request(base + path, data=json.dumps(body).encode() if body is not None else None, headers=h, method=method)
    try:
        with urllib.request.urlopen(r, timeout=30) as resp:
            t = resp.read().decode(); return resp.status, (json.loads(t) if t else None)
    except urllib.error.HTTPError as e:
        t = e.read().decode()
        try: return e.code, json.loads(t)
        except Exception: return e.code, t
    except Exception as e:
        return -1, str(type(e).__name__)

def check(name, ok, info=""):
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"  [{info}]"))
    if not ok: failures.append(name)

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
KC = BE["DISPATCH_API_KEY"]; GPS_KEY = BE.get("FLEET_GPS_KEY", "")
codes = {"A": f"ZPA-{TAG}", "B": f"ZPB-{TAG}"}
pw = secrets.token_urlsafe(18)
try:
    demo_env = {**os.environ, "DEMO_MODE": "true"}        # the simulator exists only for this process
    plain_env = {k: v for k, v in os.environ.items() if k != "DEMO_MODE"}; plain_env["DEMO_MODE"] = "false"
    py = str(ROOT / "venv/Scripts/python.exe")
    for cmd, cwd, e in (
        ([py, "-m", "uvicorn", "app.main:app", "--port", "8000", "--host", "127.0.0.1"], ROOT / "backend", demo_env),
        ([py, "-m", "uvicorn", "app.main:app", "--port", "8001", "--host", "127.0.0.1"], ROOT / "backend", plain_env),
        (["node", "node_modules/vite/bin/vite.js", "--port", "5173", "--strictPort", "--host", "localhost"], ROOT / "frontend", os.environ.copy())):
        procs.append(subprocess.Popen(cmd, cwd=str(cwd), env=e, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
    for probe in (APIB + "/health", API_OFF + "/health", WEB):
        for _ in range(60):
            try:
                if urllib.request.urlopen(probe, timeout=2).status == 200: break
            except Exception: time.sleep(0.5)
        else: raise SystemExit("server did not start: " + probe)

    def make_user(kind, name):
        email = f"p5smoke-{kind}-{secrets.token_hex(2)}-{TAG.lower()}@example.com"
        st, raw, _ = req("/auth/v1/admin/users", svc, "POST", {"email": email, "password": pw, "email_confirm": True, "user_metadata": {"full_name": name}})
        assert st in (200, 201), ("create user", st, raw[:200])
        uid = json.loads(raw)["id"]; users.append(uid)
        if kind != "citizen": req(f"/rest/v1/profiles?id=eq.{uid}", svc, "PATCH", {"role": kind}, {"Prefer": "return=minimal"})
        st, raw, _ = req("/auth/v1/token?grant_type=password", anon, "POST", {"email": email, "password": pw})
        return uid, email, json.loads(raw)["access_token"]
    seed_before = snap_seed()
    adm_id, adm_email, adm = make_user("admin", "P5 Smoke Officer")
    da, da_email, tok_a = make_user("driver", f"Driver Alpha {TAG}")
    dbb, db_email, tok_b = make_user("driver", f"Driver Bravo {TAG}")
    _, cit_email, tok_c = make_user("citizen", f"Citizen {TAG}")
    near = (12.9786, 77.6410)
    for k, cap, drv in (("A", 600, da), ("B", 300, dbb)):
        st, b = api("POST", "/api/fleet/trucks", adm, {"truck_id": codes[k], "registration": f"ZP{k}{TAG}1", "max_capacity_kg": cap, "home_area": "Indiranagar"}); assert st == 201, (st, b)
        assert api("PATCH", f"/api/fleet/trucks/{codes[k]}", adm, {"driver_id": drv})[0] == 200
        assert api("POST", f"/api/fleet/trucks/{codes[k]}/location", adm, {"latitude": near[0] + (0.02 if k == "A" else 0.03), "longitude": near[1]})[1]["accepted"]
    assert api("POST", f"/api/fleet/trucks/{codes['A']}/load-adjustment", adm, {"new_load_kg": 100, "reason": "smoke fixture"})[0] == 200
    def mk(n, kg, prio="MEDIUM"):
        st, b = api("POST", "/api/dispatch/requests", adm, {"source": "SMART_BIN", "source_id": f"P5SMOKE-{TAG}-{n}", "latitude": 12.9784, "longitude": 77.6408,
                    "category": "OVERFLOWING_BIN", "priority": prio, "estimated_quantity_kg": kg, "area": "Indiranagar"})
        assert st in (200, 201), (st, b); return b["request_id"]
    R = {"n1": mk(1, 180, "HIGH"), "n2": mk(2, 100), "n3": mk(3, 90), "n4": mk(4, 60, "LOW")}
    def approve(rid, truck):
        st, b = api("POST", f"/api/dispatch/requests/{rid}/approve", adm, {"truck_id": truck}); assert st == 200, ("approve", rid, st, b); return b
    approve(R["n3"], codes["B"]); approve(R["n2"], codes["A"]); approve(R["n4"], codes["A"])    # n1 is approved by the officer in the browser
    st, raw, _ = req("/rest/v1/rpc/fleet_check_invariants", svc, "POST", {}); print("invariants before:", "clean" if json.loads(raw) == [] else raw[:200])

    udir = Path(os.environ.get('TEMP', '.')) / f"edge-profile-p5-{TAG}"
    edge = subprocess.Popen([EDGE, "--headless=new", f"--remote-debugging-port={CDP}", f"--user-data-dir={udir}", "--no-first-run", "--disable-gpu",
                             "--disable-extensions", "--window-size=1280,900", "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    procs.append(edge)
    for _ in range(60):
        try: urllib.request.urlopen(f"http://127.0.0.1:{CDP}/json/version", timeout=2); break
        except Exception: time.sleep(0.5)
    cfg = {"cdp": CDP, "web": WEB, "api": APIB, "password": pw, "shots": SHOTS, "trucks": codes, "req": R,
           "admin": adm_email, "driverA": da_email, "citizen": cit_email}
    out = subprocess.run(["node", str(HERE / "fleet_driver_smoke.mjs")], env={**os.environ, "SMOKE_CFG": json.dumps(cfg)}, capture_output=True, text=True, encoding="utf-8", timeout=900)
    print(out.stdout); print(out.stderr[-600:] if out.returncode else "")
    failures += [l[5:].split("  [")[0] for l in out.stdout.splitlines() if l.startswith("FAIL ")]

    # ---- authorisation over plain HTTP (the browser cannot prove these)
    print("-- authorisation checks")
    st, mine = api("GET", "/api/driver/me", tok_a)
    check("driver A can read /driver/me (own truck)", st == 200 and mine["truck"]["truck_id"] == codes["A"], st)
    st, theirs = api("GET", "/api/driver/me", tok_b)
    jobs_b = theirs["tasks"] + theirs["history"]
    check("driver B's list holds only driver B's truck jobs", st == 200 and theirs["truck"]["truck_id"] == codes["B"] and all(t["truck_id"] == codes["B"] for t in jobs_b) and len(jobs_b) >= 1, st)
    some_a = (mine["tasks"] + mine["history"])[0]["id"]
    check("driver B asking for driver A's assignment gets 404", api("GET", f"/api/driver/assignments/{some_a}", tok_b)[0] == 404)
    check("driver B cannot act on driver A's assignment (404)", api("POST", f"/api/driver/assignments/{some_a}/accept", tok_b)[0] == 404)
    check("an unknown id is 404, not 500", api("GET", "/api/driver/assignments/not-a-uuid", tok_a)[0] == 404)
    check("simulator tick with a DRIVER token is refused (403)", api("POST", "/api/fleet/simulator/tick", tok_a, {"truck_ids": [codes["A"]]})[0] == 403)
    check("simulator status with a DRIVER token is refused (403)", api("GET", "/api/fleet/simulator/status", tok_a)[0] == 403)
    check("simulator tick with a CITIZEN token is refused (403)", api("POST", "/api/fleet/simulator/tick", tok_c, {"truck_ids": [codes["A"]]})[0] == 403)
    check("simulator without a token is refused (401)", api("POST", "/api/fleet/simulator/tick", None, {"truck_ids": [codes["A"]]})[0] == 401)
    st, _ = api("POST", "/api/fleet/simulator/tick", None, {"truck_ids": [codes["A"]]}, gps_key=GPS_KEY or "x")
    check("simulator refuses the GPS integration key (only a signed-in officer)", st in (401, 403), st)
    check("the officer's token cannot use the driver API (403)", api("GET", "/api/driver/me", adm)[0] == 403)
    check("a citizen cannot use the driver API (403)", api("GET", "/api/driver/me", tok_c)[0] == 403)
    check("with DEMO_MODE on, the officer can read the simulator status", api("GET", "/api/fleet/simulator/status", adm)[1].get("enabled") is True)
    check("with DEMO_MODE OFF the officer gets 404 for status", api("GET", "/api/fleet/simulator/status", adm, base=API_OFF)[0] == 404)
    check("with DEMO_MODE OFF the officer gets 404 for tick (nothing moves)", api("POST", "/api/fleet/simulator/tick", adm, {"truck_ids": [codes["A"]]}, base=API_OFF)[0] == 404)
    check("with DEMO_MODE OFF an unauthenticated caller still gets 401 (auth first)", api("GET", "/api/fleet/simulator/status", None, base=API_OFF)[0] == 401)
    st, raw, _ = req("/rest/v1/rpc/fleet_check_invariants", svc, "POST", {}); inv = json.loads(raw)
    check("capacity invariants are clean after the run", inv == [], str(inv)[:200])
    st, a_after = api("GET", f"/api/fleet/trucks/{codes['A']}", adm)
    print("final truck A: load", a_after["current_load_kg"], "reserved", a_after["reserved_kg"])
finally:
    for p in procs: kill(p)
    time.sleep(1)
    def d(path):
        s_, r_, _ = req(path, svc, "DELETE", None, {"Prefer": "return=minimal"}); return s_
    try:
        st, raw, _ = req(f"/rest/v1/fleet_collection_requests?source_id=like.P5SMOKE-{TAG}-*&select=id", svc); rids = [r["id"] for r in json.loads(raw)]
        st, raw, _ = req(f"/rest/v1/fleet_trucks?truck_code=like.ZP*-{TAG}&select=id,truck_code", svc); trucks = json.loads(raw); tids = [t["id"] for t in trucks]
        if tids:                       # requests created by assignments on our trucks (e.g. a decline or a help request)
            st, raw, _ = req(f"/rest/v1/fleet_assignments?truck_id=in.({','.join(tids)})&select=request_id", svc); rids += [a["request_id"] for a in json.loads(raw)]
        rids = list(dict.fromkeys(rids))
        frontier = list(rids)
        while frontier:                # leftover + help-request children carry parent_request_id, at any depth
            st, raw, _ = req(f"/rest/v1/fleet_collection_requests?parent_request_id=in.({','.join(frontier)})&select=id", svc)
            frontier = [r["id"] for r in json.loads(raw) if r["id"] not in rids]; rids += frontier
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
        print("cleanup:", c, f"({len(rids)} requests incl. children)")
        st, raw, _ = req(f"/rest/v1/fleet_trucks?truck_code=like.ZP*-{TAG}&select=id", svc); lt = len(json.loads(raw))
        lr = len(json.loads(req(f"/rest/v1/fleet_collection_requests?id=in.({','.join(rids)})&select=id", svc)[1])) if rids else 0
        lp = len(json.loads(req(f"/rest/v1/profiles?id=in.({','.join(users)})&select=id", svc)[1])) if users else 0
        print(f"leftover fixtures: trucks={lt} requests={lr} profiles={lp}")
        st, raw, _ = req("/rest/v1/rpc/fleet_check_invariants", svc, "POST", {}); print("invariants after cleanup:", "clean" if json.loads(raw) == [] else raw[:300])
        print("seed demo data unchanged:", snap_seed() == seed_before)
        st, raw, _ = req("/rest/v1/profiles?select=role", svc)
        from collections import Counter; print("profile roles after:", dict(Counter(r["role"] for r in json.loads(raw))))
    except Exception as e:
        print("CLEANUP PROBLEM:", type(e).__name__, str(e)[:200])
    shutil.rmtree(Path(os.environ.get("TEMP", ".")) / f"edge-profile-p5-{TAG}", ignore_errors=True)
    left = subprocess.run(["netstat", "-ano"], capture_output=True, text=True).stdout
    print("ports still listening:", [p for p in ("8000", "8001", "5173", "9333") if f":{p} " in left and "LISTENING" in "".join(l for l in left.splitlines() if f":{p} " in l)])
    print(f"SUMMARY failed checks: {len(failures)}", failures)
