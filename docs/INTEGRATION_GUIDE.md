# Connecting Member 1 and Member 2 to the Member 3 module

Status on 2026-12-19: neither teammate has pushed code. `main` and `feature/truck-dispatch` are
still the initial commit, so every connection below is a **mock** until you build your side.
The exact request and response shapes are also in [API.md](API.md).

## The rules that keep us from breaking each other
1. **One Supabase project, one schema.** The Member 3 migration
   (`supabase/migrations/001_member3_citizen_portal.sql`) is already applied. It owns `profiles`,
   `complaints`, `complaint_*`, `incidents`, `incident_history`, `police_referrals`, `notifications`
   and `audit_logs`. Do not create tables with those names. Add your own tables in a new migration
   file (`002_…sql`) and tell Rachana before applying it.
2. **Use `profiles` for who a user is.** Roles are `citizen`, `admin`, `driver`. Do not add a second
   users table. Drivers are `role = 'driver'` rows in `profiles`; only the server key can change a role
   (`python -m scripts.set_role`).
3. **The service-role key stays on a server.** Never put it in frontend code, `VITE_*` variables,
   chat, or git. The browser gets only the public key.
4. **Do not read or write the Member 3 tables from the browser.** RLS blocks it on purpose. Call the
   API below instead.
5. **Do not edit the Member 3 migration.** Ask for a change; the tests in `supabase/tests` must
   keep passing.
6. **Each direction has its own secret** in the `X-Integration-Key` header (see the table below).

## Environment variables (in `backend/.env`, never committed)
| Variable | Who sends it to whom | Purpose |
|---|---|---|
| `DISPATCH_API_URL` | — | Base URL of Member 2's service. **Empty = mock.** |
| `DISPATCH_API_KEY` | Member 3 → Member 2 | Member 2 must check it on their endpoints |
| `INTEGRATION_API_KEY` | Member 2 → Member 3 | Member 2 sends it to our callback |
| `BIN_API_URL` | — | Base URL of Member 1's bin API. **Empty = mock.** |
| `BIN_API_KEY` | Member 3 → Member 1 | Member 1 must check it |

Generate each with `python -c "import secrets; print(secrets.token_urlsafe(32))"` and share it
privately. Use three different values.

---

## Member 2 — truck dispatch
**What Member 3 does:** a verified complaint gets a recommendation request; an official approves it.
We never choose the truck.

### What Member 2 must provide
1. `POST {DISPATCH_API_URL}/api/dispatch/requests`, with header `X-Integration-Key: <DISPATCH_API_KEY>`

   Request body (what we send):
   ```json
   { "source": "CITIZEN_COMPLAINT", "source_id": "3f0c…uuid", "reference": "BLR-CMP-1024",
     "latitude": 12.97, "longitude": 77.59, "category": "ROAD_DUMPING", "priority": "HIGH" }
   ```
   Response (HTTP 200, JSON). `request_id` is required, otherwise we show "returned no request_id":
   ```json
   { "request_id": "DR-5001", "status": "PENDING_APPROVAL",
     "recommended_truck": { "truck_id": "TRK-12", "registration": "KA-01-AB-1234",
       "driver_name": "Ravi", "distance_km": 2.4, "available_capacity_kg": 850, "eta_minutes": 12 } }
   ```
   If no truck is free return `"recommended_truck": null`. No truck card is shown, **Approve** is
   refused with "The dispatch service has not recommended a truck for this request", and the official
   can press **Request truck recommendation** again. That sends a *new* request and stores the new
   `request_id`, so treat the earlier one as abandoned.
2. `POST {DISPATCH_API_URL}/api/dispatch/requests/{request_id}/approve`, same header, empty body.
   Return any 200 JSON. After it succeeds we set the complaint to `ASSIGNED` and notify the citizen.
3. Any non-2xx response, timeout (15 s) or invalid JSON shows the official "The truck dispatch
   service did not respond correctly" (HTTP 502). Nothing changes in the complaint.

### What Member 2 must call
`POST {our backend}/api/integrations/collection-status`, header `X-Integration-Key: <INTEGRATION_API_KEY>`
```json
{ "source_id": "<complaint uuid you were given>", "request_id": "DR-5001",
  "status": "IN_PROGRESS", "notes": "" }
```
- `status` is `IN_PROGRESS` (driver left or started) or `COLLECTED` (finished).
- `COLLECTED` marks the complaint `RESOLVED`; `notes` become the resolution text the citizen reads.
  If the complaint is still `ASSIGNED` we step through `IN_PROGRESS` automatically.
- Repeating a call is harmless. Wrong key → 401. Key not configured on our side → 503.
  `request_id` that does not belong to that complaint → 409. Unknown complaint → 404.
- The body is strict: any field other than `source_id`, `request_id`, `status`, `notes` → 422;
  `status` other than `IN_PROGRESS` / `COLLECTED` → 422; `notes` ≤ 1000 characters.
- The complaint must already be `ASSIGNED` (an official approved your recommendation). A callback for a
  complaint that is still `VERIFIED` is refused with 409. `COLLECTED` on an `ASSIGNED` complaint is
  accepted and steps through `IN_PROGRESS` itself.
- `category` in the request we send you is one of `OVERFLOWING_BIN`, `UNCOLLECTED_GARBAGE`,
  `MISSED_COLLECTION`, `ILLEGAL_DUMPING`, `ROAD_DUMPING`, `HAZARDOUS_WASTE`, `OTHER`; `priority` is
  `LOW`, `MEDIUM` or `HIGH`. Do not reject values you do not recognise.

### Things Member 2 should know
- Send **only** the `source_id` we gave you; do not look up complaints in our tables.
- Serious incidents are never dispatched. You will never receive one.
- If a complaint is rejected after your recommendation, we do not cancel your request yet. If you
  need that, define a cancel endpoint and tell us.
- Driver screens and the truck table are yours. Driver accounts are `profiles` rows with
  `role = 'driver'`; you may read `profiles` through your own backend.

### Switching from mock to real
1. Put `DISPATCH_API_URL`, `DISPATCH_API_KEY`, `INTEGRATION_API_KEY` in `backend/.env`; restart FastAPI.
2. The `MOCK DATA` badge disappears from the truck card when the response came from a real service.
3. Smoke test (replace the placeholders; never paste real keys into chat):
   ```
   curl -X POST http://localhost:8000/api/integrations/collection-status \
     -H "X-Integration-Key: $INTEGRATION_API_KEY" -H "Content-Type: application/json" \
     -d '{"source_id":"<uuid>","request_id":"<id>","status":"IN_PROGRESS","notes":""}'
   ```
   Expected: `{"status":"IN_PROGRESS"}`. Then log in as the citizen and check the new notification.

---

## Member 1 — dashboard and smart bins
**What Member 3 does:** shows one bin's details beside a complaint, and exposes complaints for the
municipal dashboard.

### Bins (Member 1 provides)
`GET {BIN_API_URL}/api/bins/{bin_id}` with header `X-Integration-Key: <BIN_API_KEY>`
```json
{ "bin_id": "BIN-001", "label": "MG Road Metro", "area": "Shivaji Nagar", "latitude": 12.9755,
  "longitude": 77.6068, "fill_level_percent": 92, "weight_kg": 41, "last_updated": "2026-12-19T10:00:00Z" }
```
- Bin IDs are uppercased before we call you. A citizen may type a bin ID when reporting; an official
  can also set it.
- Any error or timeout simply hides the bin card. The complaint page still loads.
- Until `BIN_API_URL` is set, sample bins `BIN-001` to `BIN-003` appear labelled `MOCK DATA`.

### Complaints (Member 1 consumes)
- **Easiest:** mount our pages `frontend/src/pages/admin/ComplaintReview.jsx` and
  `ComplaintReviewDetail.jsx` in your dashboard routes, inside `<ProtectedRoute roles={["admin"]} />`.
- **Or call the API** with the official's Supabase token (`Authorization: Bearer …`):
  `GET /api/admin/complaints?status=&category=&area=&from=&to=&limit=&offset=` → `{items, total}`.
  Use it for counts and maps.
- Do not query the `complaints` table from the browser; RLS returns nothing by design.
- Do not touch serious incidents. Those need `is_incident_officer` and are audit-logged.

### Sharing the frontend shell
`frontend/src/context/AuthProvider.jsx` holds the session and role, `lib/api.js` adds the token to
every request, and `components/ProtectedRoute.jsx` guards routes. Reuse them rather than writing
another login.

---

## What changed since the first written contract
Baseline: `docs/MEMBER3_PLAN.md` §4–5 at commit `d3ec436` (2026-12-03), the first place the contracts
were written down. Every Member 1 / Member 2 item there was labelled *proposed*; neither teammate has
pushed code, so no one has built against a version yet. Checked against `docs/API.md`, this guide, and
the code at `92fd312`.

**Breaking (a consumer written to the baseline text must change)**
| Change | Commit | Who must act |
|---|---|---|
| The single shared `INTEGRATION_API_KEY` is split in three. Baseline had one secret for the callback; the first backend commit (`f41694c`) also used it for our outgoing calls. Now `INTEGRATION_API_KEY` is **only** Member 2 → us, `DISPATCH_API_KEY` is us → Member 2, `BIN_API_KEY` is us → Member 1. A key we send out is rejected on our callback. | `c8f09e9` | Member 2: check `DISPATCH_API_KEY` on your two endpoints, send `INTEGRATION_API_KEY` on the callback. Member 1: check `BIN_API_KEY`. |
| Browsers and user tokens can no longer read `complaints`, `complaint_*`, `incidents`, `incident_history`, `police_referrals`, `audit_logs` directly. Baseline said Member 1 could read `complaints` with an admin token. Live check on 2026-12-19: 403. | `c8f09e9` | Member 1: use `GET /api/admin/complaints` or mount our pages. |

**Backward-compatible additions and clarifications**
- `POST …/dispatch/requests`: baseline said `201`; we accept any 2xx. `request_id` is required (else
  502 to the official). `recommended_truck: null` is supported. Timeout 15 s. A second request for the same
  complaint replaces the stored `request_id`.
- `POST …/approve`: the `request_id` is URL-encoded; any 2xx JSON body is accepted.
- Callback: error codes 401 / 503 / 404 / 409 / 422 and the strict body are now documented (above).
- New `category` value `UNCOLLECTED_GARBAGE` (the migration originally allowed six categories). A consumer
  with a fixed list of categories must handle it.
- Bins API (`GET {BIN_API_URL}/api/bins/{bin_id}`) and `complaints.bin_id`: the baseline only mentioned
  the optional column; the request/response shape is new and still *proposed*.
- Our own API: `/complaints/my/stats` gained `in_progress` and `closed_without_action` (the baseline keys
  remain); `POST /complaints` accepts `bin_id`; `POST /notifications/read-all`, rate limits (429) and
  413 for large files were added.
- Sign-up hardening: new accounts are always `citizen`; `handle_new_user()` truncates name/phone and
  can no longer be executed by browsers. No role can be set from the sign-up form or from `PATCH /users/me`.

**Unchanged:** all paths, the dispatch request payload, the recommendation response fields, the
callback payload and status values, the `X-Integration-Key` header name, the status flow, role values
(`citizen`, `admin`, `driver`), and the single shared `profiles` table.

## Joint checklist before the final demo
- [ ] `git fetch --all`; compare table names in the Supabase schema with the migration (query in
      [SUPABASE_SETUP.md](SUPABASE_SETUP.md) step 2).
- [ ] The three keys are set and different; none is committed (`git grep` for a key prefix).
- [ ] Member 2: smoke test above returns `IN_PROGRESS`, then `COLLECTED` marks the complaint Resolved.
- [ ] Member 1: a complaint with `bin_id` shows the real bin card without the MOCK DATA badge.
- [ ] Run `python backend/scripts/e2e_real_supabase.py` after merging: it should still print 162 PASS.
- [ ] Run `cd supabase/tests && npm test` after any new migration (22 tests).
- [ ] Merging into `main` happens only after all three members agree.
