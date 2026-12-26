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
  complaint that was never approved (`SUBMITTED` / `UNDER_REVIEW`) is refused with 409. `COLLECTED` on an
  `ASSIGNED` complaint is accepted and steps through `IN_PROGRESS` itself.
- **A complaint that is `VERIFIED` again** (you withdrew its truck, we moved it back, and your officer then assigned
  another truck on the SAME request): we do not trust the callback, we read `GET /api/dispatch/requests/{id}` and apply it only
  when that answer shows the same request for THIS complaint (`request_id`, `source: CITIZEN_COMPLAINT`, `source_id`), not
  `CANCELLED`, the assignment not `CANCELLED`/`DECLINED`, and the state at least as far as the report (`IN_PROGRESS` needs the
  request `IN_PROGRESS`, `COLLECTED` needs `COLLECTED` and an assignment that is `COMPLETED` or absent). It is then applied
  as the normal chain `VERIFIED → ASSIGNED → IN_PROGRESS [→ RESOLVED]` (history rows and citizen notifications for each
  step), with the truck your answer names. The complaint id and request id never change and no second request is created.
  Replies: 200 `{"status": ...}` when applied; 200 `{"ignored": true}` for an `IN_PROGRESS` report the request has already
  moved past (the `COLLECTED` one still resolves it); 409 `COLLECTION_NOT_CONFIRMED` (your state is not that far yet),
  409 `COMPLAINT_NOT_ASSIGNED` (still awaiting a truck / cancelled / superseded), 409 `REQUEST_MISMATCH` (your answer is for
  another request or complaint), 409 `FLEET_STATUS_UNAVAILABLE` (we could not read your status; nothing changed). Every 409 is
  retryable: send the same body again later (your retry, or a requeue of a parked callback) and it is accepted once your state
  confirms it. `VERIFIED → RESOLVED` is still not a legal complaint move; a report we cannot confirm resolves nothing.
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
- A proposal for the provider side (a separate service, because our admin `GET /api/bins/{bin_id}` has the same path) is on branch
  `feature/member1-backend`: see [SMART_BIN_BACKEND.md](SMART_BIN_BACKEND.md). It is not merged and not confirmed by Member 1.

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

## Three-way integration trial (2026-12-20, after both teammates reported "pushed")

> **Superseded in part** by "Re-trial after Luzain's Phase 5 / 6A push" below: her Phase 6A *is* on the remote now (`c413107`). Kept as the record of the first trial.

**What is actually on the remote** (`git fetch --all`, nothing assumed):

| Member | Branch | Commit | Contents |
|---|---|---|---|
| 3 (Rachana) | `rach-m3` | this branch | citizen portal, complaints, incidents, dispatch client, migrations 001 + 005 |
| 2 (Luzain) | `feature/truck-dispatch` | `8f4dc7d` (unchanged since the previous round) | fleet, dispatch engine, dashboard, migrations 002-004 |
| 1 (Vaishnavi) | `feature/municipal-dashboard` | `7d78353` (one commit on `main`) | **frontend only**: 16 files, one 186-line `App.jsx` dashboard with hard-coded sample data |

**Luzain's Phase 6A is not on the remote.** `fleet_cancel_request_guarded`, `REQUEST_IN_PROGRESS`, `assignment_status`, the retry scheduler and the
"973 tests" cannot be found on `origin/feature/truck-dispatch` (grep of the whole tree). Everything below about her code is therefore against `8f4dc7d`;
her guard, the additive fields, the scheduler and migration 006 are still **mock-tested only** on our side. Her notes say she changed six RPC references and a docstring in
`backend/tests/test_integration_member2_real_routes.py`; that file lives on **our** branch, so expect a merge conflict there when she pushes: keep her six
renames. Our two tests added in that file now count `fleet_cancel_request*` by prefix, so they pass with either RPC name and need no change.

**Vaishnavi's branch** is not an integration with us yet. There is no backend, no bin API (`GET /api/bins/{id}`), no `BIN_API_URL`/`BIN_API_KEY` use, no
login, no call to `GET /api/admin/complaints`, no Supabase client. Her "Citizen Complaints" page is local React state over four invented complaints (`CMP-1024`...,
statuses Open/In Progress/Resolved), which does not match our eight statuses and would bypass the official workflow if used as it is. Her bin ids (`IND-001`, `ULS-002`) are compatible
with our free-text `complaints.bin_id` (upper-cased, up to 40 characters); the sample bin directory behind `BIN_API_URL` still has to exist for the complaint page to show a real bin.
Needed from her: either a small API (`GET /api/bins/{bin_id}` -> `{bin_id, label, area, latitude, longitude, fill_level_percent, weight_kg, last_updated}`, header `X-Integration-Key`)
or agreement that the bin card stays on our mock; and a decision that her dashboard becomes a page inside the shared app (below), not a second app.

**Merge conflicts found** (scratch worktree = our commit + Luzain `8f4dc7d` + Vaishnavi `7d78353`; nothing pushed, no branch of theirs touched):

| Files | Cause | Proposed resolution (used in the scratch copy) |
|---|---|---|
| `supabase/tests/package.json` (Luzain) | both changed the `test` script | one script listing all five test files: `migration dispatch_sync fleet fleet_ops fleet_engine` |
| `frontend/package.json`, `package-lock.json`, `index.html`, `src/App.jsx`, `src/index.css`, `vite.config.js`, `README.md` (Vaishnavi) | add/add: both created the same frontend app | keep the shared shell (ours + Luzain's); her dashboard moves to `frontend/src/pages/municipal/MunicipalDashboard.jsx` with her CSS beside it, mounted at an admin-only `/municipal` route and a nav link; add her `lucide-react` and `recharts` dependencies |
| Luzain's `approve(self, request_id)` test stubs (3 places) | our adapter passes `truck_id`, `recommendation_version` | she adds `truck_id=None, recommendation_version=None` (still needed) |

**Cross-module problems the trial found**
1. Her dashboard imports Leaflet at module load, which crashes server-side rendering: 90 of 125 frontend tests failed. Loading it with `React.lazy` + `Suspense` fixes that (125/125) and keeps its 508 kB out of the main bundle (main 795 kB instead of 1.3 MB).
2. Her stylesheet is global and contains bare `table/thead/th/td` rules. No other page in our app or Luzain's has a table today, so nothing is restyled yet; scope them under her wrapper class before anyone adds one.
3. Her `oxlint` reports unused imports (`Filter`, `Download`, `Phone`, `CalendarCheck`, `RefreshCw`): warnings only, exit 0.
4. Her dashboard has no role check of its own; inside the shared app it sits behind `ProtectedRoute roles={['admin']}`. Verified: admin gets the route and nav link, citizen and driver are blocked, visitors are sent to login.

**Backend startup and routes (merged app):** imports cleanly, 58 API operations, **no duplicate (method, path)**, disjoint prefixes
(ours: `users complaints admin incidents notifications integrations bins`; Luzain's: `dispatch fleet driver`). `.env.example` merges without duplicate keys;
the three secrets stay separate (`DISPATCH_API_KEY` ours to hers, `INTEGRATION_API_KEY` hers to ours, `FLEET_MEMBER1_KEY` for Member 1 to hers).
Luzain's code has no scheduler in `8f4dc7d`: callbacks are retried by background tasks after driver actions and by `POST /api/dispatch/callbacks/retry`.

**Migration order (verified on a throwaway PGlite Postgres, never on the shared project):** `001 -> 002 -> 003 -> 004 -> 005`, and also `001 -> 005 -> 002 -> 003 -> 004`; re-running
005 afterwards is harmless. 005 only needs `complaints` (001). There is no 006 in any branch, so the order for Luzain's 006 cannot be checked; it must come after 003/004.
Whether 005 or 006 are applied to `urhrlenxavrdiwkkrecv` could **not** be checked: the Supabase connector answers "no permission" for that project (same as before), so no hosted verification and no hosted workflow test was run.

**Callback hardening found in this trial (our fix):** an `IN_PROGRESS` report that arrives after `COLLECTED` used to get a code-less 409, which her sender retries until it parks the callback as failing.
It is now acknowledged (200 `ignored`, audited `superseded`). Repeated reports and `COLLECTED` without a prior `IN_PROGRESS` were already harmless (tests added).

**Combined local results (scratch trial, Luzain `8f4dc7d` + Vaishnavi `7d78353` + ours):** backend 599 passed, database 258 passed, frontend 125 passed
(+4 scratch-only route/role checks), lint exit 0, production build compiles (placeholder public values). **These are local, in-process and mock-database tests; none of them is a hosted integration test.**
Phase 6 (the 16-step workflow on the shared project) was **not run**: it needs migrations 005/006 confirmed on the shared project, Luzain's guard on the remote, and Member 1's API.

## Re-trial after Luzain's Phase 5 / 6A push (2026-12-20, `origin/feature/truck-dispatch` @ `c413107`)

This **supersedes** the previous two trial sections where they say her Phase 6A is not pushed: it is now on the remote.
Her merge `c413107` is built on our `aa57d35`; it does **not** contain our later commits (`629d0c2`, `60cebd8`, `4d3d886` and this round's),
so she should merge `rach-m3` again (see "Merge" below: conflict-free).

| Member | Branch | Commit | Status |
|---|---|---|---|
| 3 (Rachana) | `rach-m3` | this branch | complete; this round adds a wording fix, a truck-swap branch and real-route tests |
| 2 (Luzain) | `feature/truck-dispatch` | `c413107` | Phase 5 + 6A pushed: migration 006, `fleet_cancel_request_guarded`, additive status fields, retry scheduler, driver portal, GPS simulator |
| 1 (Vaishnavi) | `feature/municipal-dashboard` | `7d78353` (unchanged) | frontend-only; backend and Supabase integration still under development; **agreed**: `GET /api/bins/{bin_id}`, `GET /api/admin/complaints` with admin auth, admin-only `/municipal` |

**Her answers to our eight questions** (`docs/member2/INTEGRATION_HANDOFF.md` @ `c413107`, which replaces "still PROPOSAL / no answers"):

| # | Her answer | What our code does |
|---|---|---|
| 1 | source-key cancel of `EN_ROUTE`/`ARRIVED` is refused: `409 REQUEST_IN_PROGRESS` `extra:{status, assignment_status}` in the DB transaction; officers keep their own cancel authority | pre-check + authoritative 409 handled; complaint stays `ASSIGNED`, no marker left |
| 2 | 404 `REQUEST_NOT_FOUND` is a failure; repeat cancel = 200 `released_kg: 0`; a `MOCK-` id is always 404 | unchanged; our `MOCK-` special case is right |
| 3 | a `200 {"ignored": true}` reply is fine; her sender treats 2xx as delivered, retries 409/401/5xx (backoff, 8 attempts, then parks), parks 400/403/404/422 at once | unchanged; **verified** our route never answers 400/403/422 to a valid callback (see below) |
| 4 | fixed `reason` (1-500 characters), strict model, no `cancelled_by` | unchanged |
| 5 | `recommendation_version: 0` on an already-assigned request = "no version" | unchanged |
| 6 | 15 s with connect-only retry is acceptable; a repeated create **bumps the version** | unchanged; we keep the newest version we received |
| 7 | option A decided and implemented on her side, pending our agreement and migration 006 | **implemented on our side for it**; the team still has to say "agreed" |
| 8 | additive `truck_id`, `assignment_status`, `cancelled_at` on `GET /requests/{id}` | read at the top level (falls back to nested / request status); tested against her real route |

Her open issues: (1) `reasons` objects `[{code,message}]` - we accept them (turn 1). (2) Reassignment branch in reconcile - done, **now including a swapped truck** (below).
(3) Callback retries now run on a timer (>= 60 s, backoff, 8 attempts) - compatible. (4) Q7 - above. Until 006 is applied her cancel answers `503 MIGRATION_REQUIRED`, which our client
treats as an uncertain upstream failure: the complaint stays `ASSIGNED` with the marker `PENDING` and the same reject succeeds after 006 (her `test_fleet_phase6a_member3_flow.py` drives this through our real routes; it passes).

**Genuine Member 3 integration bugs found and fixed this round**
1. **Officer wording regression.** Her real-flow test `test_request_in_progress_keeps_the_complaint_assigned_and_a_later_reject_succeeds` expects the officer to read "fleet officer" for `REQUEST_IN_PROGRESS`. Our message said "the fleet team", so that one test failed in the first combined run (the only failure). Now: "...ask a fleet officer to cancel the assignment." (a permanent assertion was added to our own suite).
2. **Truck swapped between two checks.** Her handoff says a reassignment can appear as a different `truck_id` while the request is `ASSIGNED` again (an officer cancelled and re-approved another truck). Our reconcile only reverted when the request was waiting, so the citizen would have kept seeing the old truck. Now an `ASSIGNED` complaint whose request is `ASSIGNED` upstream to a **different** truck goes back to `VERIFIED` through the same conditional update; the next recommendation returns the truck the fleet chose (replay, no second reservation). A truck that has already set off (`IN_PROGRESS`), an unconfirmed cancellation marker, the built-in sample client, and the same truck re-approved are all left alone. Note her `truck_id` keeps naming the most recent truck even after the assignment was `CANCELLED`; we use `assignment_status` and the request status first, so that is not mistaken for a live truck (tested against her real route).
3. **Her renames mirrored on `rach-m3`.** The seven `fleet_cancel_request` -> `fleet_cancel_request_guarded` lines in `backend/tests/test_integration_member2_real_routes.py` are applied identically, so merging her branch is conflict-free and her renames are retained. Our own tests in that file now also count either RPC name.

**Verified against her real code (in-process, scripted SQL functions)**
- Her real `GET /requests/{id}` returns `truck_id`, `assignment_status`, `cancelled_at`; our parser reads them (4 new real-route tests: fields present; pre-check names `ARRIVED`; swapped truck detected; cancelled assignment still naming its truck read as withdrawn).
- Cancellation protection: pre-check refuses an under-way truck without calling cancel; her guarded RPC's `REQUEST_IN_PROGRESS` and a missing-006 `503` are both handled (her own flow test + ours).
- Callbacks: her sender -> our route: 2xx delivered; `409 COMPLAINT_NOT_ASSIGNED` / `COMPLAINT_CANCELLED` retried by her sender; our only 404 is "complaint not found" (a genuine contract bug, parking is right); a late `IN_PROGRESS` after `COLLECTED` is acknowledged (200 ignored). Her scheduler starts and stops cleanly in the app lifespan and does nothing while `COLLECTION_STATUS_URL` is empty.
- Driver portal and GPS simulator: they live in her routers (`/api/driver`, `/api/fleet/simulator/*`) and `frontend/src/pages/driver`, `components/fleet`; no overlap with our routes or pages. In the merged app: driver is blocked from `/fleet`, `/admin/*`; citizen and admin are blocked from `/driver`. `scripts.simulate_gps` runs (dry by default). The simulator endpoints are her demo-mode feature; nothing of ours calls them.

**Merge** (scratch only; no branch of anyone was changed or pushed): `rach-m3` + `c413107` merges **without conflicts** (the test-file renames are identical on both sides); Vaishnavi's `7d78353` still conflicts exactly as before
(7 frontend files, add/add) and is resolved the same way: shared shell kept, her dashboard at `frontend/src/pages/municipal/MunicipalDashboard.jsx` + `municipal.css`, lazy-loaded, admin-only `/municipal`, nav link "Municipal dashboard", dependencies `lucide-react ^1.92.0` and `recharts ^3.11.3`.
Luzain's `supabase/tests/package.json` conflict and the three `approve(self, request_id)` stubs are **gone** (her merge of `aa57d35` fixed both).

**Migrations** (throwaway PGlite, never the shared project): `001 -> 002 -> 003 -> 004 -> 005 -> 006` works, and so do `001,005,002,003,004,006`, `001,002,003,006,004,005`, `001,002,003,006,005,004` and the numeric order with 005 and 006 re-run twice. 006 only adds the function `fleet_cancel_request_guarded` (needs 003); 005 only adds `complaints` columns. **Hosted status is unknown**: nothing was applied, re-run or inspected on `urhrlenxavrdiwkkrecv`. Per Luzain, 006 is **not yet applied**.

**`/api/bins/{bin_id}` collision to avoid.** Our admin route `GET /api/bins/{bin_id}` (it calls our bin adapter) has the same path Vaishnavi agreed to expose. Her bin API must be a **separate service** at `BIN_API_URL` (our adapter calls it with `X-Integration-Key`). If it were ever mounted inside this app the two routes would collide and our adapter would call itself. The mock bin adapter is retained until her API exists.

**Combined local results** (scratch merge of the three branches; **all local, in-process, mock-database tests, no hosted integration test**):

| Suite | Result |
|---|---|
| Backend | **666 passed**, 3 skipped (the pushed-shape variants of the swap tests, which cannot show a swap) |
| Database (PGlite, 001-006) | **296 passed** |
| Frontend | **158 passed** (+2 scratch-only `/municipal`, driver and fleet role checks) |
| Lint | exit 0 (warnings only: unused imports in her dashboard) |
| Production build | compiles (placeholder public values); main chunk 822 kB, dashboard chunk 508 kB |
| Our branch alone | backend 273 passed, 4 skipped (3 above + the real-routes module that runs after merging); frontend 61; database 50 |

**Not run:** Luzain's `m3_contract_check.py` (hosted DB), any call to the shared Supabase project, the 16-step hosted workflow. **Ready for hosted Member 2 integration once she applies 005 and 006** (see the checklist); not ready for the full three-member system, because Member 1 has no backend yet.

## Member 1 backend to Member 2: SMART_BIN collection requests (2026-12-20, branch `feature/member1-backend`)

Approved by Luzain as an architecture; **built and tested locally only** (fakes, her real routes driven in-process, PGlite). Nothing was applied to the shared project and no integration URL is set anywhere.

| Setting (in `backend/.env` of the process that runs the bin backend) | Default | Meaning |
|---|---|---|
| `BIN_FLEET_URL` | empty = off | base URL of Member 2's service. Cycles are still recorded and wait, nothing is sent |
| `FLEET_MEMBER1_KEY` | empty | Member 2's Member 1 key (scope `bins`). Backend only; never in the browser, the database, a log or the firmware. Different from `INTEGRATION_API_KEY`, `DISPATCH_API_KEY` and `BIN_API_KEY` |

What Member 1's code does with her API (verified by reading her code at `89995ea`): `POST /api/dispatch/requests` (`201` new, `200` known or `NO_TRUCK_AVAILABLE`), `GET /api/dispatch/requests/{id}` and `?source=SMART_BIN&source_id=`, `POST .../cancel` `{reason}`.
It reuses Member 3's `HttpDispatchClient` and error mapping unchanged. It **never** calls approve, assignment, recommendation or quote endpoints. Migrations needed on the bin side: 008 and 009 (009 depends on 001 and 008 only; it touches no `fleet_*` object).
The request identity is `(source "SMART_BIN", source_id <bin id>)`; the payload is frozen at the first send and re-sent unchanged, so a retry is idempotent. For Luzain: the five open contract questions (lost response then `COLLECTED`, leftover visibility,
the 0.01 kg lower bound, free-form `reference`, priority mapping) are in [SMART_BIN_BACKEND.md](SMART_BIN_BACKEND.md) section 11.12.

The callback's status read takes at most 10 s (one attempt, 3 s to connect); database writes follow it. Keep Member 2's
`CALLBACK_TIMEOUT_SECONDS` above that (20 recommended; her default of 5 is too short).

## Alignment with the finalized fleet contract (2026-12-24)

Source: `feature/truck-dispatch` `58db937` (`docs/member2/API_CONTRACT.md`, `MIGRATION_010_CONTRACT_EXAMPLES.json`).

* **Every** `COLLECTED` callback that could resolve a complaint is checked against our own `GET /api/dispatch/requests/{id}` first (rules in [API.md](API.md)). So each completion now needs that read to succeed: keep Member 2's `CALLBACK_TIMEOUT_SECONDS` above our read time (at most 10 s) plus our database writes: 20 recommended. Her default of 5 is too short.
* The dispatch client keeps `extra.reason`, `open_follow_ups`, `request_id`, `status`, `reference` and `matches` from a 409, each only in its documented shape.
* A complaint resolves only when the request is collected **and** both `open_follow_ups` and `cancelled_follow_ups` are 0. Otherwise it stays `IN_PROGRESS`, the callback answers 409 `COLLECTION_PARTIAL` / `COLLECTION_INCOMPLETE`, and one internal note is left. Missing counts answer `FLEET_STATUS_UNAVAILABLE`.
* Migration order for the shared project: 001-004, 006, 007, 005, 008, 009, 010, 011. Integration URLs stay empty until a hosted run is agreed.

## Joint checklist before the final demo
- [ ] `git fetch --all`; compare table names in the Supabase schema with the migration (query in
      [SUPABASE_SETUP.md](SUPABASE_SETUP.md) step 2).
- [ ] The three keys are set and different; none is committed (`git grep` for a key prefix).
- [ ] Member 2: smoke test above returns `IN_PROGRESS`, then `COLLECTED` marks the complaint Resolved.
- [ ] Member 1: a complaint with `bin_id` shows the real bin card without the MOCK DATA badge.
- [ ] Run `python backend/scripts/e2e_real_supabase.py` after merging: it should still print 162 PASS (its dispatch steps need migration 005 applied).
- [ ] Run `cd supabase/tests && npm test` after any new migration (50 tests here incl. migration 005; 258 merged with Member 2's).
- [ ] Apply migration 005 (agreed with Member 2), then a real two-service run: recommend, approve, reject -> `/cancel` -> callback ignored.
- [ ] Vaishnavi: bin API (or confirm the mock stays) and her dashboard mounted as `/municipal` inside the shared app (lazy-loaded); scope her global `table` CSS.
- [x] Luzain: Phase 6A pushed (`c413107`); her `fleet_cancel_request_guarded` renames are mirrored on `rach-m3`. She still needs to merge our newer commits.
- [ ] Luzain: apply migrations 005 and 006 to the shared project (either order after 001; 006 needs 003), tell us, then run `python -m scripts.m3_contract_check` (expect `APPLIED`, `skipped 0`, `failed 0`).
- [ ] Only then: set `DISPATCH_API_URL` / `DISPATCH_API_KEY` / `INTEGRATION_API_KEY` / `COLLECTION_STATUS_URL` on the integration deployment and run the hosted workflow with clearly labelled fictional data.
- [ ] Vaishnavi: her bin API must be a separate service at `BIN_API_URL` (path clash with our admin `GET /api/bins/{bin_id}` otherwise).
- [ ] Real run of the final corrections once her guard and fields are pushed: driver EN_ROUTE -> reject answers 409 `REQUEST_IN_PROGRESS` and the truck keeps going; fleet admin cancels an assignment -> *Check fleet status* returns the complaint to Verified -> *Request a new truck* -> approve -> callbacks resume.
- [ ] Merging into `main` happens only after all three members agree.
- [ ] Luzain: confirm the SMART_BIN contract questions (SMART_BIN_BACKEND.md 11.12), then apply 008 and 009, issue `FLEET_MEMBER1_KEY`, and run the hosted checks D1 to D16 ([HOSTED_VERIFICATION_CHECKLIST.md](HOSTED_VERIFICATION_CHECKLIST.md)) with `BIN_FLEET_URL` pointing at a **non-production** instance first.
