"""m3_contract_check: opt-in hosted WRITE verification. Import is inert.

Run: venv/Scripts/python -I backend/scripts/m3_contract_check.py --i-understand-this-writes-fixtures
Requires matching config, disabled integration URLs and prior migration/body/privilege preflight.
Local mocked tests only are authorized during Phase 6D.1; fixture runs need separate approval.
"""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import verification_safety as safe


def safe_client(app, run):
    from fastapi.testclient import TestClient
    class Client(TestClient):
        def request(self, method, url, *args, **kwargs):
            run.intent(str(url), method.upper(), kwargs.get("json"))
            return super().request(method, url, *args, **kwargs)
    return Client(app, follow_redirects=False)


def _execute(run):
    import json, os, secrets, statistics, sys, time, urllib.request, urllib.error, uuid
    from pathlib import Path
    ROOT = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(ROOT / "backend")); os.chdir(ROOT / "backend")
    from fastapi.testclient import TestClient
    from app.main import app
    from app.services.dispatch import HttpDispatchClient, DispatchError, interpret_error, interpret_fleet_status
    from app.config import get_settings
    def env(p):
        o = {}
        for l in Path(p).read_text(encoding="utf-8-sig").splitlines():
            l = l.strip()
            if l and not l.startswith("#") and "=" in l: k, v = l.split("=", 1); o[k.strip()] = v.strip().strip('"')
        return o
    be = env(str(ROOT / "backend/.env")); fe = env(str(ROOT / "frontend/.env"))
    assert not be.get("DISPATCH_API_URL") and not be.get("COLLECTION_STATUS_URL")
    safe.preflight_config(be, fe)
    url = be["SUPABASE_URL"].rstrip("/"); svc = be["SUPABASE_SERVICE_ROLE_KEY"]; anon = fe["VITE_SUPABASE_ANON_KEY"]
    def rq(path, key, method="GET", body=None, extra=None):
        return run.transport(url, key, path, method, body, extra)[:2]
    TAG = secrets.token_hex(3).upper(); pw = secrets.token_urlsafe(18); users = []; fails = []
    def check(n, v, i=""):
        run.check(n, bool(v))
        if not v: fails.append(n)
    def mk_user(kind):
        em = f"p5m3-{kind}-{secrets.token_hex(2)}-{TAG.lower()}@example.com"
        st, raw = rq("/auth/v1/admin/users", svc, "POST", {"email": em, "password": pw, "email_confirm": True, "user_metadata": {"full_name": f"M3 check {kind} {TAG}"}})
        uid = json.loads(raw)["id"]; users.append(uid)
        rq(f"/rest/v1/profiles?id=eq.{uid}", svc, "PATCH", {"role": kind}, {"Prefer": "return=minimal"})
        tok = json.loads(rq("/auth/v1/token?grant_type=password", anon, "POST", {"email": em, "password": pw})[1])["access_token"]
        return uid, tok
    safe.require_empty_namespace(lambda path: rq(path, svc), f"P5M3-{TAG}-", [f"ZMA-{TAG}", f"ZMB-{TAG}", f"ZMN-{TAG}"])
    client = safe_client(app, run); safe.require_fleet_schema(lambda path: rq(path, svc)); M3 = HttpDispatchClient("http://testserver", be["DISPATCH_API_KEY"], http=client)
    def err(fn):
        try: return fn(), None
        except DispatchError as e: return None, e
    GUARD = rq("/rest/v1/rpc/fleet_cancel_request_guarded", svc, "POST", {"p_request": str(uuid.uuid4()), "p_reason": "probe", "p_actor": None, "p_actor_kind": "USER", "p_block_in_progress": False})[0] == 200
    print("migration 006 (cancel guard) on this project:", "APPLIED" if GUARD else "NOT APPLIED (guard checks are skipped, fail-closed is checked instead)")
    V7 = rq("/rest/v1/rpc/fleet_callback_requeue", svc, "POST", {"p_request": str(uuid.uuid4()), "p_expected": "COLLECTED", "p_max_attempts": 8, "p_reason": "probe", "p_actor": None})[0] == 200     # unknown request: answers REQUEST_NOT_FOUND, writes nothing
    print("migration 007 (quote guard, callback requeue, truck-code format) on this project:", "APPLIED" if V7 else "NOT APPLIED (007 checks are skipped; the old behaviour is checked instead)")
    assert GUARD and V7, "required migration guards missing"
    skipped = []
    def skip(n): skipped.append(n); print("SKIP " + n + "  (needs migration 006)")
    seed_before = safe.seed_snapshot(lambda path: rq(path, svc))
    tr_ids = []; rids = []; workers = []
    try:
        _, adm = mk_user("admin"); H = {"Authorization": "Bearer " + adm}
        d1, t1 = mk_user("driver"); d2, t2 = mk_user("driver")
        near = (12.9786, 77.6410)
        def mk_truck(code, cap, drv, dlat):
            r = client.post("/api/fleet/trucks", headers=H, json={"truck_id": code, "registration": f"ZM{code[2]}{TAG}1", "max_capacity_kg": cap, "home_area": "Indiranagar"}); assert r.status_code == 201, r.text
            assert client.patch(f"/api/fleet/trucks/{code}", headers=H, json={"driver_id": drv}).status_code == 200
            assert client.post(f"/api/fleet/trucks/{code}/location", headers=H, json={"latitude": near[0] + dlat, "longitude": near[1]}).json()["accepted"]
            tr_ids.append(code)
        def fresh():
            for code, dlat in ((A, 0.003), (B, 0.02)): client.post(f"/api/fleet/trucks/{code}/location", headers=H, json={"latitude": near[0] + dlat, "longitude": near[1]})
        A, B, N = f"ZMA-{TAG}", f"ZMB-{TAG}", f"ZMN-{TAG}"
        mk_truck(A, 400, d1, 0.003); mk_truck(B, 400, d2, 0.02)
        r = client.post("/api/fleet/trucks", headers=H, json={"truck_id": N, "registration": f"ZMN{TAG}9", "max_capacity_kg": 400, "home_area": "Indiranagar"}); tr_ids.append(N)   # no driver, no GPS
        def payload(n=None):
            sid = str(uuid.uuid4()); return sid, {"source": "CITIZEN_COMPLAINT", "source_id": sid, "reference": f"P5M3-{TAG}-{n or secrets.token_hex(2)}", "latitude": 12.9784, "longitude": 77.6408, "category": "OVERFLOWING_BIN", "priority": "HIGH"}
        def cancel_assignment(assignment_id, reason="staff check"):
            c_ = client.post(f"/api/fleet/assignments/{assignment_id}/cancel", headers=H, json={"reason": reason}); assert c_.status_code == 200, c_.text; return c_.json()
        # ---- 1. create / idempotency / versioning
        sid, p = payload("1"); raw = client.post("/api/dispatch/requests", headers={"X-Integration-Key": be["DISPATCH_API_KEY"]}, json=p)
        check("create answers 201 for a new request", raw.status_code == 201, raw.status_code)
        c1 = raw.json(); rid = c1["request_id"]; rids.append(rid)
        check("M3 fields: recommended_truck has exactly the six fields, status PENDING_APPROVAL, version 1", set(c1["recommended_truck"]) == {"truck_id","registration","driver_name","distance_km","available_capacity_kg","eta_minutes"} and c1["status"] == "PENDING_APPROVAL" and c1["recommendation_version"] == 1, c1)
        check("nearest eligible truck is recommended; the no-driver/no-GPS truck is rejected with reasons", c1["recommended_truck"]["truck_id"] == A and any(x["truck_id"] == N for x in c1["rejected"]), c1["rejected"])
        lat = []
        for i in range(5):
            _s, _p = payload(f"t{i}"); t0 = time.perf_counter(); rr = M3.request_recommendation(_p); lat.append(time.perf_counter() - t0); rids.append(rr["request_id"])
        print("   create latency over 5 new requests: median %.2fs, max %.2fs" % (statistics.median(lat), max(lat)))
        c2 = M3.request_recommendation(p)
        check("re-create (same source_id) is idempotent: same request_id, is_new False, version bumped to 2", c2["request_id"] == rid and c2["is_new"] is False and c2["recommendation_version"] == 2, (c2["request_id"], c2["is_new"], c2["recommendation_version"]))
        # ---- 2. stale version / not eligible / insufficient capacity error formats
        _, e = err(lambda: M3.approve(rid, truck_id=A, recommendation_version=1))
        check("stale version -> 409 STALE_RECOMMENDATION (BUSINESS, invalidates the held recommendation) with extra.current_version", e and e.kind == "BUSINESS" and e.code == "STALE_RECOMMENDATION" and e.invalidates_recommendation and e.extra.get("current_version") == 2 and e.http_status == 409, e and (e.code, e.extra))
        KEYH = {"X-Integration-Key": be["DISPATCH_API_KEY"]}
        raw = client.post(f"/api/dispatch/requests/{rid}/approve", headers=KEYH, json={"truck_id": N})
        if V7:
            check("007: a KEY naming a truck that is not the one quoted to it -> 409 STALE_RECOMMENDATION (raw body {detail, code, extra}), nothing reserved", raw.status_code == 409 and raw.json()["code"] == "STALE_RECOMMENDATION" and set(raw.json()) == {"detail", "code", "extra"} and raw.json()["extra"].get("current_version") == 2, raw.text)
            sbid = str(uuid.uuid4()); sbp = {"source": "SMART_BIN", "source_id": sbid, "reference": f"P5M3-{TAG}-bin", "latitude": 12.9784, "longitude": 77.6408, "category": "OVERFLOWING_BIN", "priority": "HIGH"}
            sb = client.post("/api/dispatch/requests", headers=H, json=sbp); assert sb.status_code == 201, sb.text; rids.append(sb.json()["request_id"])
            raw = client.post(f"/api/dispatch/requests/{sb.json()['request_id']}/approve", headers=H, json={"truck_id": N})
            check("staff naming the same ineligible truck on a bin request -> 409 TRUCK_NOT_ELIGIBLE with extra.reasons[] codes (staff are exempt from the quote rule)", raw.status_code == 409 and raw.json()["code"] == "TRUCK_NOT_ELIGIBLE" and {x["code"] for x in raw.json()["extra"]["reasons"]} >= {"GPS_NOT_FRESH", "NO_DRIVER"} and set(raw.json()) == {"detail", "code", "extra"}, raw.text)
        else:
            check("approve of an ineligible truck -> 409 TRUCK_NOT_ELIGIBLE with extra.reasons[] codes (raw body {detail, code, extra})", raw.status_code == 409 and raw.json()["code"] == "TRUCK_NOT_ELIGIBLE" and {x["code"] for x in raw.json()["extra"]["reasons"]} >= {"GPS_NOT_FRESH", "NO_DRIVER"} and set(raw.json()) == {"detail", "code", "extra"}, raw.text)
        _, e = err(lambda: M3.approve(rid, truck_id=N, recommendation_version=2))
        want_n = "STALE_RECOMMENDATION" if V7 else "TRUCK_NOT_ELIGIBLE"
        check(f"... which their client classifies BUSINESS / {want_n} and invalidates", e and e.kind == "BUSINESS" and e.code == want_n and e.invalidates_recommendation, e and (e.kind, e.code))
        sid_big, pbig = payload("big"); pbig["category"] = "OVERFLOWING_BIN"
        # ---- 3. approve (truck + version), replay, different truck
        ok = M3.approve(rid, truck_id=A, recommendation_version=2)
        check("approve {truck_id, recommendation_version} -> 200 ASSIGNED, reserved_kg, idempotent_replay False", ok["status"] == "ASSIGNED" and ok["truck_id"] == A and ok["reserved_kg"] > 0 and ok["idempotent_replay"] is False, ok)
        ok2 = M3.approve(rid, truck_id=A, recommendation_version=2)
        check("approve replay (same truck, same version) -> 200, idempotent_replay True, no second reservation", ok2["idempotent_replay"] is True and ok2["assignment_id"] == ok["assignment_id"], ok2)
        tA = client.get(f"/api/fleet/trucks/{A}", headers=H).json()
        check("reserved exactly once on the truck", tA["reserved_kg"] == ok["reserved_kg"], tA["reserved_kg"])
        _, e = err(lambda: M3.approve(rid, truck_id=B, recommendation_version=2))
        check("approve naming a DIFFERENT truck after assignment -> 409 ALREADY_ASSIGNED (no second reservation)", e and e.code == "ALREADY_ASSIGNED" and e.kind == "BUSINESS", e and e.code)
        _, e = err(lambda: M3.approve(rid, truck_id=A, recommendation_version=1))
        check("replay with an OLD version is refused (STALE) even though the request is assigned", e and e.code == "STALE_RECOMMENDATION", e and e.code)
        st = M3.get_status(rid)
        check("GET /requests/{id} -> status ASSIGNED (what reconcile reads); fields:", st["status"] == "ASSIGNED", sorted(st))
        print("   status fields:", sorted(st))
        check("create again for an ASSIGNED request returns the assigned truck, version not recomputed", (lambda r: r["status"] == "ASSIGNED" and r["recommended_truck"]["truck_id"] == A and r.get("recommendation_version") in (None, 0, 2))(M3.request_recommendation(p)), "")
        # ---- 4. cancel ASSIGNED by the source key, replay (needs the guarded function: migration 006)
        stv = M3.get_status(rid)
        check("GET fields (Phase 6A) on an assigned request: truck_id, assignment_status, cancelled_at", stv.get("truck_id") == A and stv.get("assignment_status") == "ASSIGNED" and stv.get("cancelled_at") is None, {k: stv.get(k) for k in ("truck_id", "assignment_status", "cancelled_at")})
        if GUARD:
            cx = M3.cancel(rid, "Complaint rejected by the municipal officer")
            check("cancel ASSIGNED -> 200 {request_id, status CANCELLED, released_kg>0}", cx["status"] == "CANCELLED" and cx["released_kg"] > 0 and set(cx) == {"request_id", "status", "released_kg"}, cx)
            cx2 = M3.cancel(rid, "Complaint rejected by the municipal officer")
            check("cancel replay -> 200 released_kg 0", cx2["status"] == "CANCELLED" and cx2["released_kg"] == 0, cx2)
            tA = client.get(f"/api/fleet/trucks/{A}", headers=H).json()
            check("capacity released: reserved 0 after cancel", tA["reserved_kg"] == 0 and tA["active_assignments"] == 0, (tA["reserved_kg"], tA["active_assignments"]))
            stv = M3.get_status(rid)
            check("GET fields after the cancel: status CANCELLED, cancelled_at set, assignment_status CANCELLED", stv["status"] == "CANCELLED" and stv["cancelled_at"] and stv["assignment_status"] == "CANCELLED", stv)
            _, e = err(lambda: M3.approve(rid, truck_id=A, recommendation_version=None if V7 else 2))     # 007: the cancel advanced the version (2 -> 3), so the OLD version would be STALE first
            check("approve of a CANCELLED request -> 409 REQUEST_NOT_APPROVABLE with extra.status", e and e.code == "REQUEST_NOT_APPROVABLE" and e.extra.get("status") == "CANCELLED", e and (e.code, e.extra))
        else:
            _, e = err(lambda: M3.cancel(rid, "Complaint rejected by the municipal officer"))
            check("without migration 006 a key cancel FAILS CLOSED: 503 MIGRATION_REQUIRED, nothing cancelled", e is not None and e.upstream_status == 503 and e.kind == "UPSTREAM" and e.uncertain, e and (e.kind, e.code, e.upstream_status, e.uncertain))
            raw_ = client.post(f"/api/dispatch/requests/{rid}/cancel", headers={"X-Integration-Key": be["DISPATCH_API_KEY"]}, json={"reason": "Complaint rejected by the municipal officer"})
            check("... raw body proves hosted PostgREST reports a MISSING function (not some other database error): 503 {code: MIGRATION_REQUIRED}", raw_.status_code == 503 and raw_.json().get("code") == "MIGRATION_REQUIRED", raw_.text)
            check("... and the request is still ASSIGNED with its reservation", M3.get_status(rid)["status"] == "ASSIGNED" and client.get(f"/api/fleet/trucks/{A}", headers=H).json()["reserved_kg"] > 0)
            for n in ("cancel ASSIGNED -> 200", "cancel replay -> 200 released_kg 0", "approve of a CANCELLED request -> REQUEST_NOT_APPROVABLE"): skip(n)
            cancel_assignment(ok["assignment_id"])          # staff path: keeps the later steps identical in both modes
        fresh(); s9, p9 = payload("tnf"); c9 = M3.request_recommendation(p9); rids.append(c9["request_id"])
        _, e = err(lambda: M3.approve(c9["request_id"], truck_id="NOPE-1", recommendation_version=c9["recommendation_version"]))
        check("approve naming an unknown truck on a fresh request -> 404 TRUCK_NOT_FOUND (BUSINESS, invalidates)", e is not None and e.code == "TRUCK_NOT_FOUND" and e.kind == "BUSINESS", e and (e.code, e.kind))
        # insufficient capacity: the QUOTED truck fills up after the quote (400 kg trucks: 350 loaded leaves 50), the request needs 100
        fresh(); s8, p8 = payload("cap"); p8["estimated_quantity_kg"] = 100; c8 = M3.request_recommendation(p8); rids.append(c8["request_id"]); Q = c8["recommended_truck"]["truck_id"]
        la = client.post(f"/api/fleet/trucks/{Q}/load-adjustment", headers=H, json={"new_load_kg": 350, "reason": "m3 check"}); assert la.status_code == 200, la.text
        _, e = err(lambda: M3.approve(c8["request_id"], truck_id=Q, recommendation_version=c8["recommendation_version"]))
        check("approve onto the quoted truck that no longer has room -> 409 INSUFFICIENT_CAPACITY with extra.available_kg / required_kg", e and e.code == "INSUFFICIENT_CAPACITY" and e.extra.get("available_kg") == 50 and e.extra.get("required_kg") == 100, e and (e.code, e.extra))
        client.post(f"/api/fleet/trucks/{Q}/load-adjustment", headers=H, json={"new_load_kg": 0, "reason": "m3 check"})
        # ---- 5. a source key must NOT recall a truck that has started (Phase 6A); staff still can
        def assigned_request(n, truck):
            s, pp = payload(n); r_ = M3.request_recommendation(pp); rids.append(r_["request_id"])
            assert r_["recommended_truck"] and r_["recommended_truck"]["truck_id"] == truck, f"fixture: {truck} is not the quoted truck ({r_.get('recommended_truck')}); 007 would refuse to approve it"
            a = M3.approve(r_["request_id"], truck_id=truck, recommendation_version=r_["recommendation_version"]); return r_["request_id"], a
        DH = {"Authorization": "Bearer " + t1}
        def key_refused_in_progress(rid_, assignment_id, state_name):
            before = (M3.get_status(rid_)["status"], client.get(f"/api/fleet/trucks/{A}", headers=H).json()["reserved_kg"])
            _, e_ = err(lambda: M3.cancel(rid_, "Complaint rejected by the municipal officer"))
            after = (M3.get_status(rid_)["status"], client.get(f"/api/fleet/trucks/{A}", headers=H).json()["reserved_kg"])
            if GUARD:
                check(f"key cancel at {state_name} -> 409 REQUEST_IN_PROGRESS (BUSINESS, not retryable, held truck kept), nothing changes", e_ and e_.kind == "BUSINESS" and e_.code == "REQUEST_IN_PROGRESS" and e_.http_status == 409 and not e_.retryable and not e_.invalidates_recommendation and before == after and before[0] == "IN_PROGRESS" and e_.extra.get("assignment_status") == state_name, e_ and (e_.code, e_.extra, before, after))
            else:
                check(f"key cancel at {state_name} without migration 006: refused 503, nothing changes (fail closed)", e_ is not None and e_.upstream_status == 503 and e_.kind == "UPSTREAM" and before == after, e_ and (e_.kind, e_.code, e_.upstream_status))
        r3, a3 = assigned_request("3", A)
        assert client.post(f"/api/driver/assignments/{a3['assignment_id']}/en-route", headers=DH).status_code == 200
        key_refused_in_progress(r3, a3["assignment_id"], "EN_ROUTE")
        stv = M3.get_status(r3)
        check("GET fields while driving: IN_PROGRESS, truck_id, assignment_status EN_ROUTE", stv["status"] == "IN_PROGRESS" and stv["truck_id"] == A and stv["assignment_status"] == "EN_ROUTE", stv)
        check("the driver still holds the job after the refused cancel", any(t["id"] == a3["assignment_id"] for t in client.get("/api/driver/me", headers=DH).json()["tasks"]))
        cx = cancel_assignment(a3["assignment_id"])
        check("STAFF can still cancel the assignment at EN_ROUTE: 200, capacity released, request back to OPEN/PENDING for re-dispatch", client.get(f"/api/fleet/trucks/{A}", headers=H).json()["reserved_kg"] == 0 and M3.get_status(r3)["assignment_status"] == "CANCELLED" and M3.get_status(r3)["status"] in ("OPEN", "PENDING_APPROVAL", "NO_TRUCK_AVAILABLE"), M3.get_status(r3))
        me = client.get("/api/driver/me", headers=DH).json()
        check("driver's list no longer holds the cancelled job; it is in history as CANCELLED", all(t["id"] != a3["assignment_id"] for t in me["tasks"]) and any(h["id"] == a3["assignment_id"] and h["status"] == "CANCELLED" for h in me["history"]), me["history"][:1])
        fresh(); r4, a4 = assigned_request("4", A); aid = a4["assignment_id"]
        for step in ("en-route", "arrive"): assert client.post(f"/api/driver/assignments/{aid}/{step}", headers=DH).status_code == 200
        key_refused_in_progress(r4, aid, "ARRIVED")
        cancel_assignment(aid)
        r5, a5 = assigned_request("5", A); aid = a5["assignment_id"]
        for step in ("en-route", "arrive"): assert client.post(f"/api/driver/assignments/{aid}/{step}", headers=DH).status_code == 200
        comp = client.post(f"/api/driver/assignments/{aid}/complete", headers=DH, json={"actual_kg": 60, "leftover_kg": 0}); assert comp.status_code == 200, comp.text
        if GUARD:
            _, e = err(lambda: M3.cancel(r5, "Complaint rejected by the municipal officer"))
            check("cancel of a COLLECTED request -> 409 REQUEST_ALREADY_COLLECTED (BUSINESS, not retryable); nothing changes", e and e.kind == "BUSINESS" and e.code == "REQUEST_ALREADY_COLLECTED" and not e.retryable and M3.get_status(r5)["status"] == "COLLECTED", e and e.code)
        else: skip("cancel of a COLLECTED request -> 409 REQUEST_ALREADY_COLLECTED")
        # ---- 5b. STAFF request-level cancel (a SMART_BIN request) works at EN_ROUTE and is not guarded; children are not cascaded
        fresh()
        def bin_request(n):
            sm_ = client.post("/api/dispatch/requests", headers=H, json={"source": "SMART_BIN", "source_id": f"P5M3-{TAG}-bin{n}", "latitude": 12.9784, "longitude": 77.6408, "category": "OVERFLOWING_BIN", "priority": "HIGH", "estimated_quantity_kg": 30, "area": "Indiranagar"}); assert sm_.status_code == 201, sm_.text
            q = sm_.json(); rids.append(q["request_id"])
            ap = client.post(f"/api/dispatch/requests/{q['request_id']}/approve", headers=H, json={"truck_id": A}); assert ap.status_code == 200, ap.text
            return q["request_id"], ap.json()["assignment_id"]
        rb, ab = bin_request("a")
        assert client.post(f"/api/driver/assignments/{ab}/en-route", headers=DH).status_code == 200
        asst = client.post("/api/driver/assistance", headers=DH, json={"assignment_id": ab, "kind": "EXTRA_WASTE", "estimated_extra_kg": 40}); assert asst.status_code == 201, asst.text
        child = asst.json()["request_id"]; rids.append(child)
        sc = client.post(f"/api/dispatch/requests/{rb}/cancel", headers=H, json={"reason": "bin emptied by the city"})
        check("STAFF request-level cancel at EN_ROUTE is not guarded: 200 CANCELLED, capacity released", sc.status_code == 200 and sc.json()["status"] == "CANCELLED" and sc.json()["released_kg"] > 0 and client.get(f"/api/fleet/trucks/{A}", headers=H).json()["reserved_kg"] == 0, sc.text)
        cs = client.get(f"/api/dispatch/requests/{child}", headers=H).json()
        check("cancelling the parent does NOT cascade: the extra-waste child stays in the queue (status %s)" % cs["status"], cs["status"] in ("OPEN", "PENDING_APPROVAL", "NO_TRUCK_AVAILABLE"), cs["status"])
        gb = client.get(f"/api/dispatch/requests/{rb}", headers=H).json()
        check("GET cancelled_at is set on the cancelled request (from the audit trail) and the last assignment shows CANCELLED", gb["status"] == "CANCELLED" and gb["cancelled_at"] and gb["assignment_status"] == "CANCELLED", gb)
        # reassignment visible: cancel the assignment, approve another truck, the GET shows the new truck
        fresh(); rr_, aa_ = assigned_request("re", A); cancel_assignment(aa_["assignment_id"]); fresh()
        g1 = M3.get_status(rr_); ap2 = client.post(f"/api/dispatch/requests/{rr_}/approve", headers=H, json={"truck_id": B}); assert ap2.status_code == 200, ap2.text; g2 = M3.get_status(rr_)
        check("reassignment is visible to Member 3: truck_id %s/%s -> %s/%s" % (g1["truck_id"], g1["assignment_status"], g2["truck_id"], g2["assignment_status"]), (g1["truck_id"], g1["assignment_status"]) == (A, "CANCELLED") and (g2["truck_id"], g2["assignment_status"]) == (B, "ASSIGNED"), (g1, g2))
        cancel_assignment(ap2.json()["assignment_id"])
        # ---- 5b2. Phase 6B: a WITHDRAWN truck and a SWAPPED truck, read the way Member 3's reconcile reads them (their real interpret_fleet_status)
        cbs = lambda: {i["request_id"]: i for i in client.get("/api/dispatch/callbacks", headers=H).json()["items"]}     # queued, never sent: COLLECTION_STATUS_URL is empty
        fresh(); sidw, pw = payload("wd"); cw = M3.request_recommendation(pw); rids.append(cw["request_id"]); rw = cw["request_id"]
        aw = M3.approve(rw, truck_id=cw["recommended_truck"]["truck_id"], recommendation_version=cw["recommendation_version"]); truck_w = aw["truck_id"]
        drv_h = DH if truck_w == A else {"Authorization": "Bearer " + t2}
        assert client.post(f"/api/driver/assignments/{aw['assignment_id']}/en-route", headers=drv_h).status_code == 200
        check("EN_ROUTE queues an IN_PROGRESS callback for the complaint request", cbs().get(rw, {}).get("status") == "IN_PROGRESS", cbs().get(rw))
        info = interpret_fleet_status(M3.get_status(rw))
        check("their reading while under way: underway, not awaiting, the truck named", info["underway"] and not info["awaiting"] and info["truck_id"] == truck_w and info["assignment_status"] == "EN_ROUTE", info)
        cancel_assignment(aw["assignment_id"])
        check("withdrawing the assignment clears the queued IN_PROGRESS callback (it can never reach the complaint)", rw not in cbs(), cbs().get(rw))
        info = interpret_fleet_status(M3.get_status(rw))
        check("their reading after the withdrawal: awaiting, not underway, assignment CANCELLED, same truck_id (so not a swap)", info["awaiting"] and not info["underway"] and info["assignment_status"] == "CANCELLED" and info["truck_id"] == truck_w and info["cancelled_at"] is None, info)
        fresh(); cw2 = M3.request_recommendation(pw)
        check("asking again reuses the SAME request (no duplicate) with a newer version", cw2["request_id"] == rw and cw2["is_new"] is False and cw2["recommendation_version"] == cw["recommendation_version"] + (2 if V7 else 1), (cw2["request_id"], cw2["is_new"], cw2["recommendation_version"]))      # 007: the withdrawal itself advances the version
        _, e = err(lambda: M3.approve(rw, truck_id=cw2["recommended_truck"]["truck_id"], recommendation_version=cw["recommendation_version"]))
        check("an approval carrying the version from BEFORE the withdrawal is refused as stale", e and e.code == "STALE_RECOMMENDATION", e and e.code)
        if V7:
            quoted_now = cw2["recommended_truck"]["truck_id"]; other = B if quoted_now == A else A       # any truck that is NOT the one quoted now (the withdrawn truck is one of them when it was not re-quoted)
            _, e = err(lambda: M3.approve(rw, truck_id=other, recommendation_version=cw2["recommendation_version"]))
            check("007: the CURRENT version naming a truck other than the quoted one is refused as stale; nothing reserved", e and e.code == "STALE_RECOMMENDATION", e and e.code)
            raw = client.post(f"/api/dispatch/callbacks/{rw}/requeue", headers=KEYH, json={"status": "COLLECTED", "reason": "check"})
            check("007: the callback requeue route is not available to an integration key (401)", raw.status_code == 401, raw.status_code)
            raw = client.post(f"/api/dispatch/callbacks/{rw}/requeue", headers=H, json={"status": "COLLECTED", "reason": "contract check"})
            check("007: requeue of a request with no waiting callback -> 409 CALLBACK_NOT_PENDING (nothing changes)", raw.status_code == 409 and raw.json()["code"] == "CALLBACK_NOT_PENDING", raw.text)
        else:
            for n in ("007: the CURRENT version naming a truck other than the quoted one is refused", "007: requeue route is admin only", "007: requeue with nothing waiting is refused"): skipped.append(n); print("SKIP " + n + "  (needs migration 007)")
        aw2 = M3.approve(rw, truck_id=cw2["recommended_truck"]["truck_id"], recommendation_version=cw2["recommendation_version"])
        check("the new approval is a NEW assignment on the same request, reserved once", aw2["assignment_id"] != aw["assignment_id"] and aw2["idempotent_replay"] is False, aw2)
        cancel_assignment(aw2["assignment_id"])
        # swap: the fleet withdraws truck A's assignment and approves B on its dashboard before Member 3 looks
        fresh(); sids, ps = payload("sw"); cs_ = M3.request_recommendation(ps); rids.append(cs_["request_id"]); rs = cs_["request_id"]
        assert cs_["recommended_truck"]["truck_id"] == A, f"fixture: {A} is not the quoted truck"
        a_first = M3.approve(rs, truck_id=A, recommendation_version=cs_["recommendation_version"]); cancel_assignment(a_first["assignment_id"]); fresh()
        staff = client.post(f"/api/dispatch/requests/{rs}/approve", headers=H, json={"truck_id": B}); assert staff.status_code == 200, staff.text
        info = interpret_fleet_status(M3.get_status(rs))
        check("their reading after a swap: request ASSIGNED to ANOTHER truck than the one they hold (%s -> %s)" % (A, info["truck_id"]), info["request_status"] == "ASSIGNED" and info["truck_id"] == B and info["truck_id"] != A and not info["awaiting"], info)
        again = M3.request_recommendation(ps)
        check("asking for a recommendation of an ASSIGNED request answers with the fleet's truck and never recomputes", again["request_id"] == rs and again["status"] == "ASSIGNED" and again["recommended_truck"]["truck_id"] == B, again.get("status"))
        b_res = client.get(f"/api/fleet/trucks/{B}", headers=H).json()["reserved_kg"]
        adopt = M3.approve(rs, truck_id=B, recommendation_version=None)          # what their interpret_recommendation sends for an ASSIGNED answer: no version
        check("Member 3 adopting that truck is an idempotent replay: same assignment, NO second reservation", adopt["idempotent_replay"] is True and adopt["assignment_id"] == staff.json()["assignment_id"] and client.get(f"/api/fleet/trucks/{B}", headers=H).json()["reserved_kg"] == b_res, adopt)
        cancel_assignment(staff.json()["assignment_id"])
        # ---- 5c. race: a cancel and a driver "en-route" at the same instant (two real database sessions through PostgREST)
        import threading
        def race(kind, n):
            fresh()
            if kind == "KEY":
                rid_, a_ = assigned_request(f"race{n}", A); aid_ = a_["assignment_id"]
                cancel_fn = lambda c_: c_.post(f"/api/dispatch/requests/{rid_}/cancel", headers={"X-Integration-Key": be["DISPATCH_API_KEY"]}, json={"reason": "Complaint rejected by the municipal officer"})
            else:
                rid_, aid_ = bin_request(f"race{n}")
                cancel_fn = lambda c_: c_.post(f"/api/dispatch/requests/{rid_}/cancel", headers=H, json={"reason": "bin emptied by the city"})
            out = {}; gate = threading.Barrier(2)
            def worker(name, fn):
                try:
                    c_ = TestClient(app)
                    gate.wait(timeout=10)
                    out[name] = fn(c_)
                except Exception as error:
                    out[name] = error
            th = [threading.Thread(target=worker, args=("cancel", cancel_fn)), threading.Thread(target=worker, args=("drive", lambda c_: c_.post(f"/api/driver/assignments/{aid_}/en-route", headers=DH)))]
            workers.extend(th)
            [t.start() for t in th]
            [t.join(60) for t in th]
            safe.require_stopped_workers(th)
            if any(isinstance(out.get(name), Exception) or name not in out for name in ("cancel", "drive")):
                raise safe.VerificationError("race worker failed")
            cs_, ds_ = out["cancel"].status_code, out["drive"].status_code
            state = M3.get_status(rid_) if kind == "KEY" else client.get(f"/api/dispatch/requests/{rid_}", headers=H).json()
            res = client.get(f"/api/fleet/trucks/{A}", headers=H).json()["reserved_kg"]
            if kind == "KEY":
                cancel_won = cs_ == 200 and ds_ == 409 and state["status"] == "CANCELLED" and res == 0
                driver_won = cs_ == 409 and out["cancel"].json()["code"] == "REQUEST_IN_PROGRESS" and ds_ == 200 and state["status"] == "IN_PROGRESS" and state["assignment_status"] == "EN_ROUTE"
                if not GUARD: driver_won = cs_ == 503 and ds_ == 200 and state["status"] == "IN_PROGRESS"
            else:
                cancel_won = cs_ == 200 and ds_ == 409 and state["status"] == "CANCELLED" and res == 0
                driver_won = cs_ == 200 and ds_ == 200 and state["status"] == "CANCELLED" and res == 0           # staff cancel after the driver: still allowed
            inv = json.loads(rq("/rest/v1/rpc/fleet_check_invariants", svc, "POST", {})[1])
            if state["status"] == "IN_PROGRESS": cancel_assignment(aid_)
            return (cs_, ds_, state["status"], "cancel-first" if cancel_won else "driver-first" if driver_won else "INCONSISTENT"), inv
        outcomes = []
        for kind in ("KEY", "STAFF"):
            if kind == "KEY" and not GUARD:
                skip("race KEY cancel vs driver en-route x4 (the guard's concurrency is UNVERIFIED until 006 is applied)"); continue
            got = [race(kind, i) for i in range(4)]; outcomes.append((kind, got))
            check(f"race {kind} cancel vs driver en-route x4: every outcome is one of the two legal serial orders, invariants clean ({[g[0] for g in got]})", all(g[0][3] != "INCONSISTENT" and g[1] == [] for g in got), got)
        # ---- 6. unknown id / scoping / source rules
        _, e = err(lambda: M3.cancel("DR-999999", "x"))
        check("cancel unknown id -> 404 REQUEST_NOT_FOUND (BUSINESS)", e and e.code == "REQUEST_NOT_FOUND" and e.kind == "BUSINESS" and e.upstream_status == 404, e and (e.code, e.kind))
        sm = client.post("/api/dispatch/requests", headers=H, json={"source": "SMART_BIN", "source_id": f"P5M3-{TAG}-bin", "latitude": 12.97, "longitude": 77.64, "category": "OVERFLOWING_BIN", "priority": "LOW", "estimated_quantity_kg": 20, "area": "Indiranagar"}); smid = sm.json()["request_id"]; rids.append(smid)
        _, e = err(lambda: M3.cancel(smid, "x")); check("M3's key cannot see or cancel a SMART_BIN request (404, same as unknown)", e and e.code == "REQUEST_NOT_FOUND", e and e.code)
        raw = client.post("/api/dispatch/requests", headers={"X-Integration-Key": be["DISPATCH_API_KEY"]}, json={**payload("sm")[1], "source": "SMART_BIN"})
        check("M3's key cannot create SMART_BIN requests (403 SOURCE_NOT_ALLOWED)", raw.status_code == 403 and raw.json()["code"] == "SOURCE_NOT_ALLOWED", raw.text)
        raw = client.post("/api/dispatch/requests", headers={"X-Integration-Key": "wrong"}, json=payload("k")[1]); check("wrong key -> 401/403 and no request created", raw.status_code in (401, 403), raw.status_code)
        raw = client.post("/api/dispatch/requests", headers={"X-Integration-Key": be["DISPATCH_API_KEY"]}, json={**payload("v")[1], "category": "CHEMICAL_HAZARD"})
        check("a serious-incident category is never dispatched: 422 SERIOUS_INCIDENT_NOT_DISPATCHABLE (and their client calls it BUSINESS)", raw.status_code == 422 and raw.json()["code"] == "SERIOUS_INCIDENT_NOT_DISPATCHABLE" and interpret_error(422, raw.json(), write=True).kind == "BUSINESS", raw.text)
        raw = client.post("/api/dispatch/requests/%s/cancel" % "DR-999999", headers={"X-Integration-Key": be["DISPATCH_API_KEY"]}, json={"reason": "x", "extra": 1}); check("cancel body with an unknown field -> 422 (strict model); client must send only reason (+cancelled_by)", raw.status_code == 422, raw.status_code)
        # ---- 7. no recommendation / no truck available
        for k in (A, B): client.patch(f"/api/fleet/trucks/{k}", headers=H, json={"status": "UNAVAILABLE", "cancel_assignments": True})
        s7, p7 = payload("7"); c7 = M3.request_recommendation(p7); rids.append(c7["request_id"])
        check("no eligible truck -> HTTP 200 NO_TRUCK_AVAILABLE, recommended_truck null, rejected[] with reasons (not an error)", c7["status"] == "NO_TRUCK_AVAILABLE" and c7["recommended_truck"] is None and len(c7["rejected"]) >= 2, (c7["status"], len(c7.get("rejected", []))))
        _, e = err(lambda: M3.approve(c7["request_id"]))
        check("body-less approve with nothing quoted -> 409 NO_RECOMMENDATION", e and e.code == "NO_RECOMMENDATION" and e.kind == "BUSINESS", e and e.code)
        run.invariant(*rq("/rest/v1/rpc/fleet_check_invariants", svc, "POST", {}))
    finally:
        safe.require_stopped_workers(workers)
        safe.cleanup_fixtures(run, lambda path, method="GET": rq(path, svc, method), tag=TAG,
                              source_prefix=f"P5M3-{TAG}-", truck_codes=[f"ZMA-{TAG}", f"ZMB-{TAG}", f"ZMN-{TAG}"], users=users)
        run.invariant(*rq("/rest/v1/rpc/fleet_check_invariants", svc, "POST", {}))
        run.check("seed data unchanged", safe.seed_snapshot(lambda path: rq(path, svc)) == seed_before)
        run.check("no skipped deployment checks", not skipped)
        run.check("all contract checks", not fails)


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
