"""fleet_browser_smoke: opt-in hosted WRITE verification. Import is inert.

Run: venv/Scripts/python -I backend/scripts/fleet_browser_smoke.py --i-understand-this-writes-fixtures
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
    SCR = HERE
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
    APIB, WEB, CDP = "http://localhost:8000", "http://localhost:5173", 9333
    SHOTS = sys.argv[1] if len(sys.argv) > 1 else str(ROOT / "docs/member2/screenshots")
    EDGE = os.environ.get("EDGE_PATH", r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
    procs = []; users = []; seed_before = None

    def api(method, path, token=None, body=None, key=None):
        run.intent(path, method, body)
        h = {"Content-Type": "application/json"}
        if token: h["Authorization"] = "Bearer " + token
        if key: h["X-Integration-Key"] = key
        r = urllib.request.Request(APIB + path, data=json.dumps(body).encode() if body is not None else None, headers=h, method=method)
        try:
            with safe.open_no_redirect(r, timeout=30) as resp:
                t = resp.read().decode(); return resp.status, (json.loads(t) if t else None)
        except urllib.error.HTTPError as e:
            t = e.read().decode()
            try: return e.code, json.loads(t)
            except Exception: return e.code, t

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
    KC = BE["DISPATCH_API_KEY"]
    codes = {k: f"Z{k}-{TAG}" for k in "ABSN"}     # A fresh near, B fresh far, S stale GPS, N no GPS
    safe.require_fleet_schema(lambda path: req(path, svc)[:2])
    safe.require_empty_namespace(lambda path: req(path, svc)[:2], f"P4SMOKE-{TAG}-", list(codes.values()))
    pw = secrets.token_urlsafe(18)
    try:
        safe.require_free_ports([8000, 5173, 9333])
        for cmd, cwd, name in (
            ([str(ROOT / "venv/Scripts/python.exe"), "-m", "uvicorn", "app.main:app", "--port", "8000", "--host", "127.0.0.1"], ROOT / "backend", "api"),
            (["node", "node_modules/vite/bin/vite.js", "--port", "5173", "--strictPort", "--host", "localhost"], ROOT / "frontend", "web")):
            procs.append(subprocess.Popen(cmd, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), cwd=str(cwd), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        for probe in (APIB + "/health", WEB):
            for _ in range(60):
                try:
                    if safe.open_no_redirect(probe, timeout=2).status == 200: break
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
        st, raw, _ = req("/rest/v1/rpc/fleet_check_invariants", svc, "POST", {}); run.invariant(st, raw)

        udir = Path(os.environ.get('TEMP', '.')) / f"edge-profile-{TAG}"
        edge = subprocess.Popen([EDGE, "--headless=new", f"--remote-debugging-port={CDP}", f"--user-data-dir={udir}", "--no-first-run", "--disable-gpu",
                                 "--disable-extensions", "--window-size=1280,900", "about:blank"], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        procs.append(edge)
        for _ in range(60):
            try: safe.open_no_redirect(f"http://127.0.0.1:{CDP}/json/version", timeout=2); break
            except Exception: time.sleep(0.5)
        cfg = {"cdp": CDP, "web": WEB, "api": APIB, "email": adm_email, "password": pw, "shots": SHOTS, "trucks": codes, "req": req_ids, "driverC": f"Driver Charlie {TAG}"}
        out = subprocess.run(["node", str(SCR / "fleet_browser_smoke.mjs")], env={**os.environ, "SMOKE_CFG": json.dumps(cfg)}, capture_output=True, text=True, encoding="utf-8", timeout=420)
        run.child(out)
        st, raw, _ = req("/rest/v1/rpc/fleet_check_invariants", svc, "POST", {}); run.invariant(st, raw)
    finally:
        safe.stop_writers(procs, kill, ports=(8000, 5173, 9333))
        try:
            safe.cleanup_fixtures(run, lambda path, method="GET": req(path, svc, method)[:2], tag=TAG,
                                  source_prefix=f"P4SMOKE-{TAG}-", truck_codes=list(codes.values()), users=users)
            st, raw, _ = req("/rest/v1/rpc/fleet_check_invariants", svc, "POST", {})
            run.invariant(st, raw)
            run.check("seed data unchanged", seed_before is not None and snap_seed() == seed_before)
        finally:
            for process in procs:
                kill(process)
            # The browser profile holds the throwaway sessions.
            shutil.rmtree(Path(os.environ.get("TEMP", ".")) / f"edge-profile-{TAG}", ignore_errors=True)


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
