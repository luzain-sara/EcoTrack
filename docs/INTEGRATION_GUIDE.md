# Connecting Member 1 and Member 2 to the Member 3 module

Status on 2026-12-20: Member 2 (Luzain) has pushed her dispatch implementation to
`feature/truck-dispatch` (`8f4dc7d`, documented in `docs/member2/API_CONTRACT.md`). Member 3's adapter was
updated to match it (M3-R1, M3-R3 below). It has **not** been run against the shared Supabase with both
services live; until then everything here is verified against a stateful mock of her documented contract and
against her real routers in-process (`backend/tests/test_integration_member2_real_routes.py`, runs after the
branches are merged). Member 1 has not pushed. The exact shapes are also in [API.md](API.md).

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
2. `POST {DISPATCH_API_URL}/api/dispatch/requests/{request_id}/approve`, same header, body
   `{"truck_id": "...", "recommendation_version": n}` (M3-R2/R1: the truck the official saw, and the version only
   when we hold a trusted one; version 0 / already-assigned replies yield no version). Return any 200 JSON. After it
   succeeds we set the complaint to `ASSIGNED` and notify the citizen.
3. `POST {DISPATCH_API_URL}/api/dispatch/requests/{request_id}/cancel` (M3-R3), same header, body
   `{"reason": "<fixed sentence>"}`; 200 `{request_id, status: "CANCELLED", released_kg}`; repeat = 200 with
   `released_kg: 0`; collected = 409 `REQUEST_ALREADY_COLLECTED`; unknown id = 404. We send no `cancelled_by`.
   Optional `GET {DISPATCH_API_URL}/api/dispatch/requests/{request_id}` → `{status, ...}` is used by "Check fleet status".
4. Errors are no longer one generic message (M3-R1). A JSON refusal with a `code` (`NO_TRUCK_AVAILABLE`,
   `INSUFFICIENT_CAPACITY`, `TRUCK_NOT_ELIGIBLE`, `STALE_RECOMMENDATION`, `NO_RECOMMENDATION`, `ALREADY_ASSIGNED`,
   `REQUEST_NOT_APPROVABLE`, `REQUEST_ALREADY_COLLECTED`, `TRY_AGAIN`, …) becomes a 409 with our own plain wording
   and the whitelisted `extra` numbers; the upstream text is never shown or logged. 408/429/5xx/timeouts/network
   errors are separate kinds, are not business errors, and writes that may have taken effect are flagged
   `outcome_uncertain`. We time out after `DISPATCH_TIMEOUT_SECONDS` (15 s) and retry **only** connection
   failures once (nothing was sent); a read timeout is never auto-retried. Safety against duplicates comes from
   your idempotent create on `(source, source_id)`, same-truck approve replay and cancel replay, not from an
   extra header. Keys are never logged or returned.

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
- A complaint rejected or marked duplicate after a recommendation or an approval makes us call your `/cancel`
  first and change the complaint only after a 2xx (fail-closed). Your callbacks for such a complaint get
  200 `{"status":"CANCELLED","ignored":true}` (cancel confirmed), 409 `COMPLAINT_CANCELLED` (not confirmed) or
  409 `CANCELLATION_IN_PROGRESS`; none of them can move it back to an active state. Collections that are
  `IN_PROGRESS` on our side or `COLLECTED` cannot be cancelled from our page (no agreed business rule).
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

## M3-R1 / M3-R3 change log (2026-12-20)
**Needs action from Member 2**
- Your stub tests define `approve(self, request_id)`; our adapter now calls `approve(request_id, truck_id=…,
  recommendation_version=…)`. Three one-line signature changes make your suite pass against our code:
  `def approve(self, request_id, truck_id=None, recommendation_version=None)` in
  `test_fleet_member3_contract.py` (line ~84) and `test_fleet_member3_engine_bridge.py` (lines ~42 and ~83). With
  only that change the merged suites (yours + ours) pass in a scratch merge of `feature/truck-dispatch`.
- Migration `supabase/migrations/005_member3_dispatch_sync.sql` (ours, additive, five columns on `complaints`)
  is numbered after your 002-004. It is **not applied** to the shared project; apply it only when you agree,
  after 001. Until then rejecting an already-dispatched complaint answers 503 and everything else works.

**Backward-compatible additions:** error body gained `code`/`kind`/`retryable`/`outcome_uncertain`/`extra` (`detail`
is still a string); new admin endpoints `/dispatch/refresh` and `/dispatch/reconcile`; new callback replies above.
**Behaviour changes:** `ASSIGNED → REJECTED/DUPLICATE` is now allowed (only via `verify`, with cancel sync);
`POST …/dispatch` no longer re-requests when a recommendation is already held (use `/dispatch/refresh`);
recommendations older than `DISPATCH_RECOMMENDATION_MAX_AGE_SECONDS` (our own policy, 900 s) cannot be approved.

**Questions for Member 2 (not agreed until she confirms):**
1. `/cancel` also cancels EN_ROUTE/ARRIVED assignments in your SQL: intended, and should it return a distinct code?
2. We treat 404 `REQUEST_NOT_FOUND` on cancel as a failure (except for a leftover `MOCK-` id) and repeat as `released_kg: 0`: correct?
3. Is a 200 "ignored" reply to a late callback for a cancelled complaint acceptable for your sender, or do you
   prefer a 409 so it parks the callback?
4. Is a fixed `reason` with no `cancelled_by` fine?
5. `recommendation_version: 0` on already-assigned replies means "no version"; correct?
6. Is 15 s with connect-only retry acceptable on your side?
7. C6: what is the business rule for cancelling a request whose truck is already en route / collection in progress?
8. Should `GET /requests/{id}` expose cancel/assignment detail for our reconcile button?

## Final integration corrections (2026-12-20, after Luzain's review of `aa57d35`)

Luzain's review: 923 local tests and 34/34 hosted contract checks pass on the merged suites; migration 005 is compatible
with her migrations. She asked for the three corrections below. **What is integrated and what is only mock-tested**
(checked against `origin/feature/truck-dispatch` @ `8f4dc7d`, the newest commit pushed when this was written):

| Behaviour | Our side | Her side today (pushed code) | Status |
|---|---|---|---|
| Pre-check `GET /requests/{id}` before a cancel; refuse while under way | done | `GET` returns the request `status`; her SQL sets it to `IN_PROGRESS` when the driver goes en route (and it stays so while ARRIVED) | **works today** against her real route (`test_the_cancel_precheck_reads_their_real_status_route…`) |
| `409 REQUEST_IN_PROGRESS` on a source-key cancel while EN_ROUTE/ARRIVED | handled (claim released, complaint unchanged, audited `REFUSED`) | **not pushed**: `fleet_cancel_request` cancels EN_ROUTE/ARRIVED assignments without a guard | **mock-tested only**. Until her guard lands, our pre-check is the only protection and a driver who sets off between our read and our cancel is not stopped |
| Additive status fields `truck_id`, `assignment_status`, `cancelled_at` | read when present; falls back to nested `assignment`, then to request `status` | **not pushed** (`request_view` has no assignment data) | **mock-tested only**; both shapes are tested |
| Fleet admin cancels an assignment: request returns to `OPEN`, new approval needed | detected by reconcile, complaint returns to `VERIFIED` | in her contract §4/§11 and SQL (`fleet_cancel_assignment`) | **works today** against her real route (`test_a_request_their_dashboard_returned_to_open…`) |
| `TRUCK_NOT_ELIGIBLE.extra.reasons` as `[{code, message}]` | parsed | her API tests already produce this shape (`test_fleet_dispatch_engine_api.py`) | integrated in-process |

**Her eight answers.** The pushed `docs/member2/INTEGRATION_HANDOFF.md` still says "PROPOSAL" and asks four different
questions; it does not contain answers to our eight (listed in the previous change log below). What we were told she
decided, and what we did with it:

| # | Our question | Answer we have | What the code does |
|---|---|---|---|
| 1 | `/cancel` also cancels EN_ROUTE/ARRIVED: intended? | **No.** A source-key cancel gets `409 REQUEST_IN_PROGRESS` in a transaction; fleet administrators keep their own cancel authority | pre-check + authoritative 409 handling; no way around it |
| 2 | 404 `REQUEST_NOT_FOUND` on cancel is a failure; repeat = `released_kg: 0` | *no answer in the material available* | unchanged (failure; leftover `MOCK-` ids tolerated) |
| 3 | 200 "ignored" for a late callback of a cancelled complaint, or 409? | *no answer available* | unchanged (200 ignored when the cancel was confirmed; 409 when it was not) |
| 4 | fixed `reason`, no `cancelled_by` | *no answer available* | unchanged |
| 5 | `recommendation_version: 0` on already-assigned replies = no version | *no answer available* | unchanged |
| 6 | 15 s timeout, connect-only retry | *no answer available* | unchanged |
| 7 | rule for cancelling an under-way collection (C6) | source key refused (`REQUEST_IN_PROGRESS`), fleet admin may cancel | complaints in `IN_PROGRESS` stay uncancellable from the portal; a withdrawn truck after `IN_PROGRESS` is reported, never reverted |
| 8 | `GET` should expose cancel/assignment detail | additive `truck_id`, `assignment_status`, `cancelled_at` | read when present |

Please paste her actual text for 2-6 (or point to the commit); until then those five keep the behaviour of `aa57d35`.

**Behaviour changes (backward compatible)**
- Reject/duplicate on a dispatched complaint now does one extra `GET` first. New 409 code `REQUEST_IN_PROGRESS`; new audit actions
  `DISPATCH_CANCEL_PRECHECK` (read failed), `DISPATCH_CANCEL_REFUSED` (pre-check refusal), `DISPATCH_CANCEL_ATTEMPT` outcome `REFUSED`.
- `extra.reasons` of an error is now a list of `{code, message}` objects with **our** wording (was: list of code strings).
- **Reassignment (new internal transition `ASSIGNED → VERIFIED`)** when the fleet request is `OPEN`/`PENDING_APPROVAL`/`NO_TRUCK_AVAILABLE`.
  Reasoning: the agreed contract says the request returns to `OPEN` and "a new approval is still required"; on our side
  "needs a recommendation and an approval" is exactly `VERIFIED` (the only status from which `ASSIGNED` is reachable).
  Not an agreed status of hers, so **please confirm it** (it is also why the `PATCH`/`verify` table still refuses the move). Not done for `IN_PROGRESS` (C6).
- Callback for a complaint that is not `ASSIGNED`/`IN_PROGRESS` (never approved, or truck withdrawn): `409 COMPLAINT_NOT_ASSIGNED`
  (was a bare 409 without a code). Your sender already retries 409. Her SQL clears a queued `IN_PROGRESS` callback when an assignment
  is released (`fleet_release_assignment`), so an old report should not be sent after a withdrawal; callbacks carry no assignment id,
  so we cannot tell an old one from a new one if one is already in flight.
- Officer page: **Check fleet status** button for open complaints with a request, a quiet check when an `ASSIGNED` complaint is opened
  (best-effort; nothing is shown unless it found something), **Request a new truck** after a withdrawal.

**Needs action from Luzain**
1. Push the `REQUEST_IN_PROGRESS` guard and the three additive fields, then we run the combined contract tests against them (see below).
2. Confirm `ASSIGNED → VERIFIED` for a withdrawn truck (or name the status you prefer).
3. Her three test stubs still define `approve(self, request_id)`; our adapter calls `approve(request_id, truck_id=…, recommendation_version=…)`
   (unchanged since the previous change log). In the scratch merge this is the only source of failures (4 tests).
4. `supabase/tests/package.json` conflicts on the merge (both branches changed the `test` script). Resolution used:
   `node --liftoff-only --test migration.test.mjs dispatch_sync.test.mjs fleet.test.mjs fleet_ops.test.mjs fleet_engine.test.mjs`.

**Migration 005: no change needed.** The reassignment marker lives in the existing `complaints.dispatch_meta` jsonb; the revert writes
only existing columns (`status`, `assigned_truck_id`, `assigned_truck_info`, `assigned_at`, `dispatch_meta`), none of which has a
constraint that forbids it (`supabase/tests/dispatch_sync.test.mjs` proves the update). Still **not applied** to the shared project.

**Scratch merge** (throwaway worktree of our commit + `origin/feature/truck-dispatch` @ `8f4dc7d`, her files not edited; the three stub
signatures above and the `package.json` conflict patched in the scratch copy only): backend 595 passed, database 258 passed,
frontend 125 passed, lint clean, production build compiles with placeholder public values. Hosted contract checks were **not** re-run
(no hosted deployment of the new code exists; nothing was applied to or run against the shared Supabase project).

## Joint checklist before the final demo
- [ ] `git fetch --all`; compare table names in the Supabase schema with the migration (query in
      [SUPABASE_SETUP.md](SUPABASE_SETUP.md) step 2).
- [ ] The three keys are set and different; none is committed (`git grep` for a key prefix).
- [ ] Member 2: smoke test above returns `IN_PROGRESS`, then `COLLECTED` marks the complaint Resolved.
- [ ] Member 1: a complaint with `bin_id` shows the real bin card without the MOCK DATA badge.
- [ ] Run `python backend/scripts/e2e_real_supabase.py` after merging: it should still print 162 PASS (its dispatch steps need migration 005 applied).
- [ ] Run `cd supabase/tests && npm test` after any new migration (50 tests here incl. migration 005; 258 merged with Member 2's).
- [ ] Apply migration 005 (agreed with Member 2), then a real two-service run: recommend, approve, reject -> `/cancel` -> callback ignored.
- [ ] Real run of the final corrections once her guard and fields are pushed: driver EN_ROUTE -> reject answers 409 `REQUEST_IN_PROGRESS` and the truck keeps going; fleet admin cancels an assignment -> *Check fleet status* returns the complaint to Verified -> *Request a new truck* -> approve -> callbacks resume.
- [ ] Merging into `main` happens only after all three members agree.
