"""fleet_driver_smoke: opt-in hosted WRITE verification. Import is inert.

Run: venv/Scripts/python -I backend/scripts/fleet_driver_smoke.py --i-understand-this-writes-fixtures
Requires matching config, disabled integration URLs and prior migration/body/privilege preflight.
Local mocked tests only are authorized during Phase 6D.1; fixture runs need separate approval.
"""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import verification_safety as safe


def _execute(run):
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
    safe.preflight_config(_be, _fe)
    url = _be["SUPABASE_URL"].rstrip("/"); svc = _be["SUPABASE_SERVICE_ROLE_KEY"]; anon = _fe["VITE_SUPABASE_ANON_KEY"]
    def req(path, key, method="GET", body=None, headers=None):
        return run.transport(url, key, path, method, body, headers)
    TAG = secrets.token_hex(3).upper()
    APIB, API_OFF, WEB, CDP = "http://localhost:8000", "http://localhost:8001", "http://localhost:5173", 9333
    SHOTS = sys.argv[1] if len(sys.argv) > 1 else str(ROOT / "docs/member2/screenshots")
    EDGE = os.environ.get("EDGE_PATH", r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
    procs = []; users = []; seed_before = None; failures = []

    def api(method, path, token=None, body=None, key=None, base=APIB, gps_key=None):
        run.intent(path, method, body)
        h = {"Content-Type": "application/json"}
        if token: h["Authorization"] = "Bearer " + token
        if key: h["X-Integration-Key"] = key
        if gps_key: h["X-Integration-Key"] = gps_key
        r = urllib.request.Request(base + path, data=json.dumps(body).encode() if body is not None else None, headers=h, method=method)
        try:
            with safe.open_no_redirect(r, timeout=30) as resp:
                t = resp.read().decode(); return resp.status, (json.loads(t) if t else None)
        except urllib.error.HTTPError as e:
            t = e.read().decode()
            try: return e.code, json.loads(t)
            except Exception: return e.code, t
        except Exception as e:
            return -1, str(type(e).__name__)

    def check(name, ok, info=""):
        run.check(name, bool(ok))
        if not ok: failures.append(name)

    def kill(p):
        if p.poll() is not None:
            return
        result = subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
        if result.returncode != 0:
            raise safe.VerificationError("owned process tree could not be stopped")
        p.wait(timeout=10)

    def snap_seed():
        return safe.seed_snapshot(lambda path: req(path, svc)[:2])

    BE = _be
    assert not BE.get("DISPATCH_API_URL") and not BE.get("COLLECTION_STATUS_URL"), "callbacks must stay disabled"
    KC = BE["DISPATCH_API_KEY"]; GPS_KEY = BE.get("FLEET_GPS_KEY", "")
    codes = {"A": f"ZPA-{TAG}", "B": f"ZPB-{TAG}"}
    safe.require_fleet_schema(lambda path: req(path, svc)[:2])
    safe.require_empty_namespace(lambda path: req(path, svc)[:2], f"P5SMOKE-{TAG}-", list(codes.values()))
    pw = secrets.token_urlsafe(18)
    try:
        demo_env = {**os.environ, "DEMO_MODE": "true"}        # the simulator exists only for this process
        plain_env = {k: v for k, v in os.environ.items() if k != "DEMO_MODE"}; plain_env["DEMO_MODE"] = "false"
        py = str(ROOT / "venv/Scripts/python.exe")
        safe.require_free_ports([8000, 8001, 5173, 9333])
        for cmd, cwd, e in (
            ([py, "-m", "uvicorn", "app.main:app", "--port", "8000", "--host", "127.0.0.1"], ROOT / "backend", demo_env),
            ([py, "-m", "uvicorn", "app.main:app", "--port", "8001", "--host", "127.0.0.1"], ROOT / "backend", plain_env),
            (["node", "node_modules/vite/bin/vite.js", "--port", "5173", "--strictPort", "--host", "localhost"], ROOT / "frontend", os.environ.copy())):
            procs.append(subprocess.Popen(cmd, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), cwd=str(cwd), env=e, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        for probe in (APIB + "/health", API_OFF + "/health", WEB):
            for _ in range(60):
                try:
                    if safe.open_no_redirect(probe, timeout=2).status == 200: break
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
        st, raw, _ = req("/rest/v1/rpc/fleet_check_invariants", svc, "POST", {}); run.invariant(st, raw)

        udir = Path(os.environ.get('TEMP', '.')) / f"edge-profile-p5-{TAG}"
        edge = subprocess.Popen([EDGE, "--headless=new", f"--remote-debugging-port={CDP}", f"--user-data-dir={udir}", "--no-first-run", "--disable-gpu",
                                 "--disable-extensions", "--window-size=1280,900", "about:blank"], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        procs.append(edge)
        for _ in range(60):
            try: safe.open_no_redirect(f"http://127.0.0.1:{CDP}/json/version", timeout=2); break
            except Exception: time.sleep(0.5)
        cfg = {"cdp": CDP, "web": WEB, "api": APIB, "password": pw, "shots": SHOTS, "trucks": codes, "req": R,
               "admin": adm_email, "driverA": da_email, "citizen": cit_email}
        out = subprocess.run(["node", str(HERE / "fleet_driver_smoke.mjs")], env={**os.environ, "SMOKE_CFG": json.dumps(cfg)}, capture_output=True, text=True, encoding="utf-8", timeout=900)
        run.child(out)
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
        safe.stop_writers(procs, kill, ports=(8000, 8001, 5173, 9333))
        try:
            safe.cleanup_fixtures(run, lambda path, method="GET": req(path, svc, method)[:2], tag=TAG,
                                  source_prefix=f"P5SMOKE-{TAG}-", truck_codes=list(codes.values()), users=users)
            st, raw, _ = req("/rest/v1/rpc/fleet_check_invariants", svc, "POST", {})
            run.invariant(st, raw)
            run.check("seed data unchanged", seed_before is not None and snap_seed() == seed_before)
            run.check("all driver/API checks", not failures)
        finally:
            for process in procs:
                kill(process)
            # The browser profile holds the throwaway sessions.
            shutil.rmtree(Path(os.environ.get("TEMP", ".")) / f"edge-profile-p5-{TAG}", ignore_errors=True)


def main(argv=None):
    import os
    import secrets
    original_cwd, original_argv = Path.cwd(), sys.argv[:]
    try:
        arguments = safe.require_opt_in(sys.argv[1:] if argv is None else argv)
    except safe.VerificationError as error:
        print("refused: " + str(error))
        return 2
    sys.argv = [sys.argv[0], *arguments]
    manifest = Path(__file__).resolve().parents[1] / (".env.verification-" + secrets.token_hex(8) + ".local")
    run = safe.VerificationRun(manifest)
    try:
        return run.finish(lambda: _execute(run))
    finally:
        os.chdir(original_cwd)
        sys.argv = original_argv


if __name__ == "__main__":
    sys.exit(main())
