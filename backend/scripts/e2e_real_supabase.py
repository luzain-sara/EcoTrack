"""End-to-end checks against the REAL Supabase project and a RUNNING backend.

Not part of `pytest` (that suite uses a fake database). Run it manually:

    cd backend
    # backend must be running on :8000; test accounts must exist (see docs/SUPABASE_SETUP.md)
    $env:E2E_PASSWORD = "<password shared by the test accounts>"
    python -m scripts.e2e_real_supabase

It creates fictional data (complaints/incidents tagged "E2E TEST") using five test accounts:
m3test.{citizen1,citizen2,admin,officer,driver}@example.com. It prints PASS/FAIL per check and
exits non-zero on any failure. Secrets are read from backend/.env and are never printed.
"""
import io
import json
import os
import struct
import sys
import time
import zlib

import httpx

from app.config import get_settings

API = os.environ.get("E2E_API", "http://localhost:8000/api")
PASSWORD = os.environ.get("E2E_PASSWORD", "")
DOMAIN = os.environ.get("E2E_DOMAIN", "example.com")
S = get_settings()
# the public (browser) key from frontend/.env, exactly what the web app uses
PUBLIC_KEY = os.environ.get("E2E_PUBLIC_KEY", "")
if not PUBLIC_KEY:
    env = os.path.join(os.path.dirname(__file__), "..", "..", "frontend", ".env")
    for line in open(env, encoding="utf-8"):
        if line.startswith("VITE_SUPABASE_ANON_KEY="):
            PUBLIC_KEY = line.split("=", 1)[1].strip()

results: list[tuple[str, bool, str]] = []
http = httpx.Client(timeout=30)


def check(name: str, ok: bool, detail: str = "") -> bool:
    results.append((name, bool(ok), detail))
    print(("PASS " if ok else "FAIL ") + name + (f"   [{detail}]" if detail and not ok else ""))
    return bool(ok)


def png(width=8, height=8) -> bytes:
    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    raw = b"".join(b"\x00" + b"\x2e\x7d\x32" * width for _ in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def login(who: str) -> str:
    r = http.post(f"{S.supabase_url}/auth/v1/token?grant_type=password",
                  headers={"apikey": PUBLIC_KEY},
                  json={"email": f"m3test.{who}@{DOMAIN}", "password": PASSWORD})
    r.raise_for_status()
    return r.json()["access_token"]


def call(method, path, token=None, **kw):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    headers.update(kw.pop("headers", {}))
    return http.request(method, API + path, headers=headers, **kw)


def rest(method, path, token=None, **kw):
    """Direct PostgREST call exactly as a browser holding only the public key could make it."""
    headers = {"apikey": PUBLIC_KEY}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    headers.update(kw.pop("headers", {}))
    return http.request(method, f"{S.supabase_url}/rest/v1{path}", headers=headers, **kw)


def complaint_form(category="OVERFLOWING_BIN", **over):
    f = {"category": category, "description": "E2E TEST - fictional complaint for demo checks",
         "address": "12 Test Street, Indiranagar, Bengaluru", "latitude": "12.9716",
         "longitude": "77.5946", "area": "Indiranagar"}
    f.update(over)
    return f


def run():
    if not PASSWORD:
        sys.exit("Set E2E_PASSWORD first.")
    t = {w: login(w) for w in ("citizen1", "citizen2", "admin", "officer", "driver")}

    # ---------------------------------------------------------------- health
    r = http.get(API.replace("/api", "") + "/health")
    check("health endpoint", r.status_code == 200 and r.json().get("status") == "healthy")

    # ------------------------------------------------------- authentication
    r = http.post(f"{S.supabase_url}/auth/v1/token?grant_type=password", headers={"apikey": PUBLIC_KEY},
                  json={"email": f"m3test.citizen1@{DOMAIN}", "password": "wrong-password-123"})
    check("login with wrong password is rejected", r.status_code == 400, r.text[:80])
    check("no token -> 401", call("GET", "/users/me").status_code == 401)
    check("garbage token -> 401", call("GET", "/users/me", "not.a.jwt").status_code == 401)
    for who, role, officer in (("citizen1", "citizen", False), ("admin", "admin", False),
                               ("officer", "admin", True), ("driver", "driver", False)):
        me = call("GET", "/users/me", t[who]).json()
        check(f"/users/me {who}: role={role} officer={officer}",
              me.get("role") == role and me.get("is_incident_officer") == officer, str(me))
    r = call("PATCH", "/users/me", t["citizen1"], json={"full_name": "M3 Test Citizen One", "ward": "Indiranagar",
                                                       "phone": "+91 98765 43210"})
    check("profile update (name, ward, phone)", r.status_code == 200 and r.json()["ward"] == "Indiranagar", r.text[:100])
    check("profile update cannot set role", call("PATCH", "/users/me", t["citizen1"], json={"role": "admin"}).status_code == 422)
    check("profile update cannot set is_incident_officer",
          call("PATCH", "/users/me", t["citizen1"], json={"is_incident_officer": True}).status_code == 422)
    check("role unchanged after attempts", call("GET", "/users/me", t["citizen1"]).json()["role"] == "citizen")

    # privilege escalation straight against the database with the browser key + user token
    r = rest("PATCH", f"/profiles?id=eq.{call('GET', '/users/me', t['citizen1']).json()['id']}", t["citizen1"],
             json={"role": "admin"}, headers={"Prefer": "return=representation"})
    check("citizen cannot self-promote through PostgREST", r.status_code in (401, 403) or r.json() == [], f"{r.status_code} {r.text[:100]}")
    check("role still citizen after PostgREST attempt", call("GET", "/users/me", t["citizen1"]).json()["role"] == "citizen")

    # --------------------------------------------------- complaint submission
    cats = ["OVERFLOWING_BIN", "UNCOLLECTED_GARBAGE", "MISSED_COLLECTION", "ILLEGAL_DUMPING",
            "ROAD_DUMPING", "HAZARDOUS_WASTE", "OTHER"]
    made = {}
    for i, c in enumerate(cats):
        files = {"image": ("evidence.png", png(), "image/png")} if i == 0 else None
        r = call("POST", "/complaints", t["citizen1"], data=complaint_form(c), files=files)
        ok = r.status_code == 201 and r.json().get("status") == "SUBMITTED"
        check(f"submit complaint, category {c}" + (" + photo" if files else ""), ok, f"{r.status_code} {r.text[:120]}")
        if ok:
            made[c] = r.json()
    main = made["OVERFLOWING_BIN"]
    reject_c, dup_c = made["UNCOLLECTED_GARBAGE"], made["MISSED_COLLECTION"]
    check("tracking IDs look like BLR-CMP-n", all(v["tracking_id"].startswith("BLR-CMP-") for v in made.values()))

    bad = [("description too short", complaint_form(description="short")),
           ("latitude out of range", complaint_form(latitude="95")),
           ("longitude out of range", complaint_form(longitude="190")),
           ("unknown category", complaint_form("NOT_A_CATEGORY")),
           ("serious-incident category not accepted as a complaint", complaint_form("POSSIBLE_HUMAN_REMAINS"))]
    for label, form in bad:
        check(f"validation: {label} -> 422", call("POST", "/complaints", t["citizen1"], data=form).status_code == 422)
    r = call("POST", "/complaints", t["citizen1"], data=complaint_form(),
             files={"image": ("x.png", b"this is not an image", "image/png")})
    check("fake image (text labelled image/png) -> 422", r.status_code == 422, str(r.status_code))
    r = call("POST", "/complaints", t["citizen1"], data=complaint_form(),
             files={"image": ("big.png", png() + b"0" * (5 * 1024 * 1024 + 10), "image/png")})
    check("image over 5 MB -> 413", r.status_code == 413, str(r.status_code))
    check("submit without login -> 401", call("POST", "/complaints", data=complaint_form()).status_code == 401)

    # ------------------------------------------- citizen reads (own + image)
    mine = call("GET", "/complaints/my", t["citizen1"]).json()
    check("my complaints lists all 7", len(mine) == 7, str(len(mine)))
    stats = call("GET", "/complaints/my/stats", t["citizen1"]).json()
    check("stats total=7 pending=7", stats.get("total") == 7 and stats.get("pending") == 7, str(stats))
    check("status filter works", len(call("GET", "/complaints/my?status=RESOLVED", t["citizen1"]).json()) == 0)
    d = call("GET", f"/complaints/{main['id']}", t["citizen1"]).json()
    check("citizen detail has 1 image with signed URL", len(d.get("images", [])) == 1 and d["images"][0].get("url"))
    check("citizen detail hides staff fields", d.get("priority") is None and d.get("dispatch") is None and d.get("citizen") is None, str({k: d.get(k) for k in ("priority", "dispatch", "citizen")}))
    if d.get("images"):
        url = d["images"][0]["url"]
        url = url if url.startswith("http") else S.supabase_url + "/storage/v1" + url
        img = http.get(url)
        check("signed image URL downloads and is the uploaded PNG", img.status_code == 200 and img.content == png(), f"{img.status_code} {len(img.content)}")
        path = url.split("/object/sign/complaint-images/")[1].split("?")[0] if "/object/sign/complaint-images/" in url else ""
        pub = http.get(f"{S.supabase_url}/storage/v1/object/public/complaint-images/{path}")
        check("bucket is private: public URL refused", pub.status_code in (400, 401, 403, 404), str(pub.status_code))
        au = http.get(f"{S.supabase_url}/storage/v1/object/authenticated/complaint-images/{path}",
                      headers={"apikey": PUBLIC_KEY, "Authorization": f"Bearer {t['citizen1']}"})
        check("owner's own token cannot read storage directly (backend only)", au.status_code in (400, 401, 403, 404), str(au.status_code))
        au2 = http.get(f"{S.supabase_url}/storage/v1/object/authenticated/complaint-images/{path}",
                       headers={"apikey": PUBLIC_KEY, "Authorization": f"Bearer {t['citizen2']}"})
        check("another citizen's token cannot read the photo", au2.status_code in (400, 401, 403, 404), str(au2.status_code))
        up = http.post(f"{S.supabase_url}/storage/v1/object/complaint-images/hack.png",
                       headers={"apikey": PUBLIC_KEY, "Authorization": f"Bearer {t['citizen1']}", "Content-Type": "image/png"},
                       content=png())
        check("citizen cannot upload straight to storage", up.status_code in (400, 401, 403), str(up.status_code))
        lst = http.post(f"{S.supabase_url}/storage/v1/object/list/complaint-images",
                        headers={"apikey": PUBLIC_KEY, "Authorization": f"Bearer {t['citizen1']}"},
                        json={"prefix": "", "limit": 10})
        check("citizen cannot list the storage bucket", lst.status_code in (400, 401, 403) or lst.json() == [], f"{lst.status_code} {lst.text[:60]}")

    # ------------------------------------------------ authorisation / isolation
    check("citizen2 cannot open citizen1's complaint (404)", call("GET", f"/complaints/{main['id']}", t["citizen2"]).status_code == 404)
    check("citizen2 list is empty", call("GET", "/complaints/my", t["citizen2"]).json() == [])
    for who in ("citizen1", "driver"):
        check(f"{who} -> /admin/complaints 403", call("GET", "/admin/complaints", t[who]).status_code == 403)
        check(f"{who} cannot PATCH a complaint (403)", call("PATCH", f"/complaints/{main['id']}", t[who], json={"status": "UNDER_REVIEW"}).status_code == 403)
        check(f"{who} cannot verify (403)", call("POST", f"/complaints/{main['id']}/verify", t[who], json={"decision": "VERIFIED"}).status_code == 403)
        check(f"{who} cannot dispatch (403)", call("POST", f"/complaints/{main['id']}/dispatch", t[who]).status_code == 403)
    check("no token -> /admin/complaints 401", call("GET", "/admin/complaints").status_code == 401)

    # ------------------------------------------------------ admin review
    page = call("GET", "/admin/complaints?limit=100", t["admin"]).json()
    check("admin sees all 7 complaints with citizen + priority", page["total"] >= 7 and all("priority" in i and i.get("citizen") for i in page["items"][:7]))
    check("admin filter by category", call("GET", "/admin/complaints?category=ROAD_DUMPING", t["admin"]).json()["total"] == 1)
    check("admin filter by status", call("GET", "/admin/complaints?status=SUBMITTED", t["admin"]).json()["total"] >= 7)
    check("admin filter by area", call("GET", "/admin/complaints?area=indira", t["admin"]).json()["total"] >= 7)
    today = time.strftime("%Y-%m-%d")
    check("admin filter by date range", call("GET", f"/admin/complaints?from={today}&to={today}", t["admin"]).json()["total"] >= 7)
    check("admin: offset beyond end returns empty", call("GET", "/admin/complaints?offset=500", t["admin"]).json()["items"] == [])

    # --------------------------------------------------- lifecycle (main)
    A = t["admin"]
    cid = main["id"]
    r = call("PATCH", f"/complaints/{cid}", A, json={"status": "UNDER_REVIEW", "priority": "HIGH", "internal_note": "E2E staff-only note: checking CCTV"})
    check("admin: SUBMITTED -> UNDER_REVIEW + priority HIGH + internal note", r.status_code == 200 and r.json()["status"] == "UNDER_REVIEW" and r.json()["priority"] == "HIGH", r.text[:150])
    check("admin: cannot jump to ASSIGNED via PATCH", call("PATCH", f"/complaints/{cid}", A, json={"status": "ASSIGNED"}).status_code == 409)
    check("admin: cannot RESOLVE straight from UNDER_REVIEW", call("PATCH", f"/complaints/{cid}", A, json={"status": "RESOLVED"}).status_code == 409)
    check("admin: dispatch before VERIFIED -> 409", call("POST", f"/complaints/{cid}/dispatch", A).status_code == 409)
    check("admin: approve before dispatch -> 409", call("POST", f"/complaints/{cid}/dispatch/approve", A).status_code == 409)
    r = call("POST", f"/complaints/{cid}/verify", A, json={"decision": "VERIFIED", "note": "Confirmed on site"})
    check("admin: verify", r.status_code == 200 and r.json()["status"] == "VERIFIED", r.text[:150])
    cit = call("GET", f"/complaints/{cid}", t["citizen1"]).json()
    check("citizen never sees the internal staff note", "E2E staff-only note" not in json.dumps(cit))
    adm = call("GET", f"/complaints/{cid}", A).json()
    check("admin sees the internal staff note", "E2E staff-only note" in json.dumps(adm))
    r = call("POST", f"/complaints/{cid}/dispatch", A)
    disp = r.json() if r.status_code == 200 else {}
    truck = (disp.get("dispatch") or {}).get("recommended_truck") or disp.get("dispatch") or {}
    check("dispatch recommendation returned and flagged MOCK", r.status_code == 200 and "is_mock" in json.dumps(disp) and "true" in json.dumps(disp).lower(), r.text[:200])
    check("dispatch not yet visible to the citizen", call("GET", f"/complaints/{cid}", t["citizen1"]).json().get("collection") is None)
    r = call("POST", f"/complaints/{cid}/dispatch/approve", A)
    check("admin: approve dispatch -> ASSIGNED", r.status_code == 200 and r.json()["status"] == "ASSIGNED", r.text[:150])
    cit = call("GET", f"/complaints/{cid}", t["citizen1"]).json()
    check("citizen now sees truck details (collection)", bool(cit.get("collection")))
    adm = call("GET", f"/complaints/{cid}", A).json()
    req_id = (adm.get("dispatch") or {}).get("request_id")
    check("admin detail exposes dispatch request id", bool(req_id), str(adm.get("dispatch")))

    body = {"source_id": cid, "request_id": req_id, "status": "IN_PROGRESS"}
    check("integration callback without key -> 401", call("POST", "/integrations/collection-status", json=body).status_code in (401, 422))
    check("integration callback with a user JWT instead of key -> 401", call("POST", "/integrations/collection-status", t["admin"], json=body).status_code in (401, 422))
    check("integration callback with the OUTGOING dispatch key -> 401 (keys are separate)",
          call("POST", "/integrations/collection-status", headers={"X-Integration-Key": S.dispatch_api_key}, json=body).status_code == 401)
    check("integration callback with the OUTGOING bin key -> 401",
          call("POST", "/integrations/collection-status", headers={"X-Integration-Key": S.bin_api_key}, json=body).status_code == 401)
    key = {"X-Integration-Key": S.integration_api_key}
    check("callback with wrong request_id -> 409", call("POST", "/integrations/collection-status", headers=key, json={**body, "request_id": "WRONG"}).status_code == 409)
    check("callback IN_PROGRESS", call("POST", "/integrations/collection-status", headers=key, json=body).json().get("status") == "IN_PROGRESS")
    check("callback repeated is harmless", call("POST", "/integrations/collection-status", headers=key, json=body).status_code == 200)
    r = call("POST", "/integrations/collection-status", headers=key, json={**body, "status": "COLLECTED", "notes": "E2E: bin emptied"})
    check("callback COLLECTED -> RESOLVED", r.status_code == 200 and r.json().get("status") == "RESOLVED", r.text[:100])
    fin = call("GET", f"/complaints/{cid}", t["citizen1"]).json()
    check("citizen sees RESOLVED with resolution notes", fin["status"] == "RESOLVED" and "bin emptied" in (fin.get("resolution_notes") or ""), str({k: fin.get(k) for k in ("status", "resolution_notes")}))
    check("history lists the whole journey", {"UNDER_REVIEW", "VERIFIED", "ASSIGNED", "IN_PROGRESS", "RESOLVED"} <= {h.get("new_status") for h in fin["history"]}, str([h.get("new_status") for h in fin["history"]]))
    check("RESOLVED complaint cannot be rejected afterwards", call("POST", f"/complaints/{cid}/verify", A, json={"decision": "REJECTED", "note": "late"}).status_code in (409, 422))

    # -------------------------------------------------- reject / duplicate
    rid = reject_c["id"]
    check("reject requires a note -> 422", call("POST", f"/complaints/{rid}/verify", A, json={"decision": "REJECTED"}).status_code == 422)
    r = call("POST", f"/complaints/{rid}/verify", A, json={"decision": "REJECTED", "note": "E2E: not a BBMP responsibility"})
    check("reject with reason", r.status_code == 200 and r.json()["status"] == "REJECTED" and r.json()["rejection_reason"], r.text[:120])
    check("citizen sees rejection reason", call("GET", f"/complaints/{rid}", t["citizen1"]).json().get("rejection_reason"))
    check("rejected complaint cannot be dispatched", call("POST", f"/complaints/{rid}/dispatch", A).status_code == 409)
    did = dup_c["id"]
    check("duplicate needs an existing tracking id -> 422", call("POST", f"/complaints/{did}/verify", A, json={"decision": "DUPLICATE", "duplicate_of": "BLR-CMP-999999"}).status_code == 422)
    check("duplicate of itself -> 422", call("POST", f"/complaints/{did}/verify", A, json={"decision": "DUPLICATE", "duplicate_of": dup_c["tracking_id"]}).status_code == 422)
    r = call("POST", f"/complaints/{did}/verify", A, json={"decision": "DUPLICATE", "duplicate_of": main["tracking_id"]})
    check("mark duplicate of another complaint", r.status_code == 200 and r.json()["status"] == "DUPLICATE" and r.json().get("duplicate_of_tracking_id") == main["tracking_id"], r.text[:150])
    stats = call("GET", "/complaints/my/stats", t["citizen1"]).json()
    check("stats reflect resolved=1, closed_without_action=2, pending=4", stats.get("resolved") == 1 and stats.get("closed_without_action") == 2 and stats.get("pending") == 4, str(stats))

    # ------------------------------------------------------- notifications
    n = call("GET", "/notifications", t["citizen1"]).json()
    titles = [i["title"] for i in n["items"]]
    check("citizen has notifications for the journey", n["unread_count"] >= 10, f"{n['unread_count']} {titles[:12]}")
    check("notifications carry a link to the complaint", any((i.get("link") or "").startswith("/complaints/") for i in n["items"]))
    first = n["items"][0]
    check("citizen2 cannot mark citizen1's notification read", call("PATCH", f"/notifications/{first['id']}", t["citizen2"], json={"is_read": True}).status_code in (403, 404))
    check("citizen marks one notification read", call("PATCH", f"/notifications/{first['id']}", t["citizen1"], json={"is_read": True}).status_code == 200)
    check("unread count decremented", call("GET", "/notifications", t["citizen1"]).json()["unread_count"] == n["unread_count"] - 1)
    check("read-all -> 204", call("POST", "/notifications/read-all", t["citizen1"]).status_code == 204)
    check("unread is 0 afterwards", call("GET", "/notifications?unread=true", t["citizen1"]).json()["unread_count"] == 0)

    # ------------------------------------------------------ serious incidents
    form = {"category": "POSSIBLE_HUMAN_REMAINS", "description": "E2E TEST - fictional serious incident report",
            "address": "Behind Test Market, Shivajinagar, Bengaluru", "latitude": "12.9857", "longitude": "77.6057",
            "area": "Shivajinagar", "immediate_danger": "true"}
    r = call("POST", "/incidents", t["citizen1"], data=form, files={"evidence": ("ev.png", png(), "image/png")})
    check("citizen submits serious incident with evidence photo", r.status_code == 201 and r.json()["tracking_id"].startswith("BLR-INC-"), r.text[:150])
    inc = r.json()
    iid = inc["id"]
    check("incident rejects a complaint-only category -> 422", call("POST", "/incidents", t["citizen1"], data={**form, "category": "ROAD_DUMPING"}).status_code == 422)
    check("citizen lists own incidents", len(call("GET", "/incidents/my", t["citizen1"]).json()) == 1)
    rep = call("GET", f"/incidents/{iid}", t["citizen1"]).json()
    check("reporter view has no referral / evidence link / reporter block / internal notes",
          not rep.get("referral") and not rep.get("evidence_url") and not rep.get("reporter"), str(sorted(k for k, v in rep.items() if v)))
    check("citizen2 cannot open the incident (404)", call("GET", f"/incidents/{iid}", t["citizen2"]).status_code == 404)
    for who in ("admin", "driver", "citizen1", "citizen2"):
        check(f"{who} (not an incident officer) -> /admin/incidents 403", call("GET", "/admin/incidents", t[who]).status_code == 403)
    check("ordinary admin cannot open the incident (404)", call("GET", f"/incidents/{iid}", t["admin"]).status_code == 404)
    check("ordinary admin cannot export summary (403)", call("GET", f"/incidents/{iid}/summary", t["admin"]).status_code == 403)
    check("ordinary admin cannot set incident status (403)", call("PATCH", f"/incidents/{iid}/status", t["admin"], json={"status": "UNDER_REVIEW", "note": "nope"}).status_code == 403)
    check("no token -> /admin/incidents 401", call("GET", "/admin/incidents").status_code == 401)

    O = t["officer"]
    lst = call("GET", "/admin/incidents", O)
    check("officer lists incidents", lst.status_code == 200 and any(i["id"] == iid for i in lst.json()))
    od = call("GET", f"/incidents/{iid}", O).json()
    check("officer sees reporter, description and evidence link", od.get("reporter") and od.get("evidence_url") and od.get("description"))
    if od.get("evidence_url"):
        eu = od["evidence_url"]
        eu = eu if eu.startswith("http") else S.supabase_url + "/storage/v1" + eu
        check("officer can download evidence through signed URL", http.get(eu).status_code == 200)
    check("referral before review -> 409", call("POST", f"/incidents/{iid}/referral", O, json={"police_station": "Test Police Station", "summary": "E2E too early referral"}).status_code == 409)
    check("cannot mark REFERRED by status update", call("PATCH", f"/incidents/{iid}/status", O, json={"status": "REFERRED", "note": "sneaky"}).status_code == 409)
    r = call("PATCH", f"/incidents/{iid}/status", O, json={"status": "UNDER_REVIEW", "note": "E2E private officer note"})
    check("officer: UNDER_REVIEW with private note", r.status_code == 200 and r.json()["status"] == "UNDER_REVIEW", r.text[:120])
    rep = call("GET", f"/incidents/{iid}", t["citizen1"]).json()
    check("reporter sees status change but not the private note", "private officer note" not in json.dumps(rep) and any(h.get("new_status") == "UNDER_REVIEW" for h in rep["history"]))
    r = call("POST", f"/incidents/{iid}/referral", O, json={"police_station": "Test Police Station (simulated)", "summary": "E2E TEST simulated referral summary"})
    ref = (r.json().get("referral") or {}) if r.status_code == 201 else {}
    check("simulated police referral SIM-REF-YYYY-NNNN, is_simulated, disclaimer", r.status_code == 201 and ref.get("reference_number", "").startswith("SIM-REF-") and ref.get("is_simulated") is True and ref.get("disclaimer"), r.text[:200])
    check("second referral for same incident is refused", call("POST", f"/incidents/{iid}/referral", O, json={"police_station": "Another Station", "summary": "E2E duplicate referral"}).status_code == 409)
    rep = call("GET", f"/incidents/{iid}", t["citizen1"]).json()
    check("reporter sees REFERRED but no referral details", rep["status"] == "REFERRED" and not rep.get("referral"), str(rep.get("referral")))
    ex = call("GET", f"/incidents/{iid}/summary", O).json()
    check("incident export (plain text, simulated disclaimer, reference)", ex["filename"].endswith("-summary.txt") and "SIM-REF-" in ex["content"] and "SIMULATED" in ex["content"].upper(), ex["content"][:120])
    check("officer closes the incident", call("PATCH", f"/incidents/{iid}/status", O, json={"status": "CLOSED", "note": "E2E closed", "note_visible_to_reporter": True}).json().get("status") == "CLOSED")
    notes = call("GET", "/notifications", t["citizen1"]).json()["items"]
    inc_notes = [x for x in notes if "BLR-INC" in x["message"] or "incident" in x["title"].lower()]
    check("incident notifications exist and reveal no report details", len(inc_notes) >= 3 and not any(w in json.dumps(inc_notes).lower() for w in ("human", "remains", "shivajinagar", "behind test market", "fictional")), str([x["message"] for x in inc_notes]))
    on = call("GET", "/notifications", O).json()["items"]
    check("officer was notified of the new incident", any("waiting for review" in x["message"] for x in on))

    # incidents are never dispatchable / visible as garbage complaints
    check("incident id is unknown to complaint dispatch (404)", call("POST", f"/complaints/{iid}/dispatch", A).status_code == 404)
    check("incident id is unknown to complaint endpoints (404)", call("GET", f"/complaints/{iid}", A).status_code == 404)
    allc = call("GET", "/admin/complaints?limit=100", A).json()["items"]
    check("no incident appears in the complaints queue", not any(i["id"] == iid or "BLR-INC" in i["tracking_id"] for i in allc))

    # ------------------------------------------------------------- audit trail
    logs = httpx.get(f"{S.supabase_url}/rest/v1/audit_logs?select=action,entity_type&order=id.asc&limit=500",
                     headers={"apikey": S.supabase_service_role_key, "Authorization": f"Bearer {S.supabase_service_role_key}"}).json()
    actions = {x["action"] for x in logs}
    need = {"COMPLAINT_UPDATED", "COMPLAINT_VERIFIED", "COMPLAINT_REJECTED", "COMPLAINT_DUPLICATE", "DISPATCH_REQUESTED",
            "DISPATCH_APPROVED", "COLLECTION_STATUS_RECEIVED", "INCIDENT_SUBMITTED", "INCIDENT_VIEWED", "INCIDENT_STATUS_CHANGED",
            "REFERRAL_CREATED", "INCIDENT_SUMMARY_EXPORTED", "INCIDENT_LIST_VIEWED"}
    check("audit log records every sensitive action", need <= actions, f"missing {need - actions}")

    # --------------------------------------------- direct database access / RLS
    for tbl in ("complaints", "incidents", "complaint_history", "incident_history", "police_referrals", "audit_logs", "complaint_images"):
        r = rest("GET", f"/{tbl}?select=*", t["citizen1"])
        check(f"RLS/grants: citizen token cannot read {tbl}", r.status_code in (401, 403) or r.json() == [], f"{r.status_code} {r.text[:80]}")
        r = rest("GET", f"/{tbl}?select=*", t["admin"])
        check(f"RLS/grants: even an admin token cannot read {tbl} directly", r.status_code in (401, 403) or r.json() == [], f"{r.status_code} {r.text[:80]}")
        r = rest("GET", f"/{tbl}?select=*")
        check(f"RLS/grants: anonymous cannot read {tbl}", r.status_code in (401, 403), f"{r.status_code}")
    r = rest("GET", "/profiles?select=id,role", t["citizen1"])
    check("citizen sees only their own profile row", r.status_code == 200 and len(r.json()) == 1, f"{r.status_code} {len(r.json()) if r.status_code == 200 else r.text[:80]}")
    r = rest("GET", "/profiles?select=id,role", t["admin"])
    check("admin can read all profiles (policy)", r.status_code == 200 and len(r.json()) >= 5, f"{r.status_code}")
    r = rest("GET", "/notifications?select=*", t["citizen2"])
    check("citizen2 sees none of citizen1's notifications", r.status_code == 200 and r.json() == [], r.text[:80])
    r = rest("GET", "/notifications?select=id", t["citizen1"])
    check("citizen1 can read own notifications directly (Realtime need)", r.status_code == 200 and len(r.json()) >= 10, f"{r.status_code}")
    for method, path, body in (("POST", "/notifications", {"user_id": "00000000-0000-0000-0000-000000000000", "title": "x", "message": "x"}),
                               ("PATCH", "/notifications?is_read=eq.false", {"is_read": True}),
                               ("DELETE", "/notifications?is_read=eq.true", None),
                               ("POST", "/complaints", {"category": "OTHER"}),
                               ("POST", "/audit_logs", {"action": "x", "entity_type": "x"})):
        r = rest(method, path, t["citizen1"], json=body) if body is not None else rest(method, path, t["citizen1"])
        check(f"direct {method} {path.split('?')[0]} as citizen is refused", r.status_code in (401, 403, 404), f"{r.status_code} {r.text[:80]}")
    r = rest("POST", "/rpc/is_admin", t["citizen1"], json={})
    check("is_admin() callable by a logged-in user and false for citizen", r.status_code == 200 and r.json() is False, f"{r.status_code} {r.text[:60]}")
    r = rest("POST", "/rpc/is_admin", None, json={})
    check("is_admin() not callable anonymously", r.status_code in (401, 403, 404), f"{r.status_code}")
    r = rest("POST", "/rpc/handle_new_user", t["citizen1"], json={})
    check("handle_new_user() trigger function not exposed as RPC", r.status_code in (401, 403, 404), f"{r.status_code} {r.text[:60]}")

    # ------------------------------------------------------------- rate limit
    code = None
    for i in range(12):
        r = call("POST", "/incidents", t["driver"], data={**form, "category": "OTHER", "description": f"E2E TEST rate limit probe {i:02d}", "immediate_danger": "false"})
        if r.status_code == 429:
            code = i
            break
    check("incident spam limit (5/hour) returns 429", code == 5, f"429 at attempt {code}")

    fails = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(fails)}/{len(results)} checks passed")
    for name, _, detail in fails:
        print("  FAILED:", name, "|", detail)
    json.dump([{"check": n, "pass": ok, "detail": d if not ok else ""} for n, ok, d in results],
              open(os.environ.get("E2E_OUT", "e2e_results.json"), "w"), indent=1)
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    run()
