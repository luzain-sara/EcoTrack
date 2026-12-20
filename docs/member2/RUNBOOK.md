# Member 2 — Local Run Book (verified in Phase 1 on Windows, Python 3.14.0, Node 26.13)

All commands from the repository root `EcoTrack/`. Nothing here touches a shared or production database.

## One-time setup
```bash
python -m venv venv                                   # venv/ is git-ignored
./venv/Scripts/python -m pip install -r backend/requirements-dev.txt     # Windows (use venv/bin on macOS/Linux)
(cd frontend && npm ci)
(cd supabase/tests && npm ci)
```
No new dependencies were added by Member 2 (all lockfiles unchanged).

## Environment variables
Copy `backend/.env.example` to `backend/.env` (never commit it). Member 3's keys are described in their docs; Member 2 added (all optional, placeholders only):
`FLEET_MEMBER1_KEY`, `FLEET_GPS_KEY`, `GPS_STALE_AFTER_SECONDS` (120), `MAX_ACTIVE_ASSIGNMENTS` (3), `ROUTING_TIMEOUT_SECONDS` (2), `OSRM_BASE_URL`, `COLLECTION_STATUS_URL`, `DEMO_MODE` (false). Member 3 → fleet calls use their existing `DISPATCH_API_KEY`; the fleet module's callbacks to Member 3 use their `INTEGRATION_API_KEY`. Frontend: `frontend/.env` with `VITE_SUPABASE_URL`, `VITE_SUPABASE_ANON_KEY`, `VITE_API_URL` (public values only).

## Tests
```bash
cd backend && ../venv/Scripts/python -m pytest -q           # Member 3 + Member 2 tests, no database needed
cd supabase/tests && npm test                               # PGlite: migration 001 + 002 + seed
cd frontend && npm test && npm run lint                     # node --test render/pure-logic tests
cd frontend && VITE_SUPABASE_URL=https://example-placeholder.supabase.co VITE_SUPABASE_ANON_KEY=placeholder npm run build
```

## Start the app
```bash
cd backend && ../venv/Scripts/python -m uvicorn app.main:app --reload --port 8000    # needs backend/.env for database-backed routes
cd frontend && npm run dev                                                           # http://localhost:5173
```
Without `backend/.env` the app still starts: `/health` and `/api/fleet/health` return 200 and database-backed routes return 503 (by design).
Readiness check: `curl localhost:8000/api/fleet/health` → `{"module":"fleet","status":"ok","stage":"foundation"}`.

## Database
- Migration files: `supabase/migrations/001_member3_citizen_portal.sql` (Member 3, must run first) then `002_member2_fleet_dispatch.sql` (Member 2). Both are re-runnable.
- **Applying to a real Supabase project is manual** (SQL Editor → paste file → Run) and has **not been done**: no shared project exists yet. After running 002, PostgREST must reload its schema (the file ends with `notify pgrst, 'reload schema'`; if tables still 404, run that statement or restart the project API).
- Demo seed: `supabase/seed/fleet_demo_seed.sql` (fictional data, repeatable, dev/demo only; never run against a shared or production database without the team's agreement). Drivers are not linked by the seed; link a `driver` profile with `update public.fleet_trucks set driver_id = '<profile uuid>' where truck_code = 'TR-001'`.
- The seed refreshes truck GPS to `now()` every run, because GPS older than 120 s counts as stale.

## Contract tests against Member 3's real code
`backend/tests/test_fleet_member3_contract.py` drives Member 3's own endpoints (submit → verify → dispatch → approve → callbacks) with a recording dispatcher that returns this module's response models. Verifies: request payload accepted by `DispatchRequestCreate`; response stored by their code; citizen view contains no dispatch internals; callbacks accepted by their strict `CollectionStatusUpdate`; notifications contain no truck/driver details.

## Phase 2: transactional operations (migration 003)

**Apply order (hand-applied in the Supabase SQL editor, like 001/002):** `001` → `002` → `003` → (demo only) `seed/fleet_demo_seed.sql`. 003 is re-runnable. Never run against a shared project without agreement.

**RPC signatures** (all return `jsonb`; `ok:false` means nothing changed; callable only by `service_role`; `SECURITY INVOKER`, `search_path=public`):

| Function | Parameters |
|---|---|
| `fleet_create_truck` | `p_truck_code, p_registration, p_max_capacity_kg, p_waste_types, p_home_area, p_actor` |
| `fleet_update_truck` | `p_truck_code, p_changes jsonb, p_cancel_assignments, p_actor` (allow-list: status, max_capacity_kg, waste_types, home_area, registration, driver_id) |
| `fleet_record_gps` | `p_truck_code, p_lat, p_lon, p_recorded_at, p_source, p_future_tolerance_s` |
| `fleet_adjust_load` | `p_truck_code, p_new_load_kg, p_reason, p_actor, p_actor_kind, p_driver_id` |
| `fleet_create_request` | `p_source, p_source_id, p_reference, p_lat, p_lon, p_area, p_address, p_category, p_priority, p_estimated_kg, p_estimated_kg_source, p_actor_kind` |
| `fleet_approve_assignment` | `p_request, p_truck_code, p_actor, p_actor_kind, p_asserted_by, p_stale_s, p_max_active` |
| `fleet_transition_assignment` | `p_assignment, p_to, p_actor, p_actor_kind, p_driver_id, p_reason` |
| `fleet_cancel_assignment` / `fleet_cancel_request` | `(p_assignment\|p_request, p_reason, p_actor, p_actor_kind)` |
| `fleet_complete_assignment` | `p_assignment, p_actual_kg, p_leftover_kg, p_actor, p_actor_kind, p_driver_id` |
| `fleet_create_assistance` | `p_assignment, p_driver_id, p_kind, p_extra_kg, p_note` |
| `fleet_ack_callback` | `p_request, p_sent, p_delivered` |

**Lock order:** request → truck(s) ascending id → assignment. Replays (same state / terminal) return before locking. `40P01/40001` are retried once by `app/fleet/rpc.py`, then `409 TRY_AGAIN`.

**Capacity semantics:** approval reserves the estimate (conditional UPDATE + CHECK); cancel/decline releases exactly once; completion releases that assignment's reservation and adds the **actual** weight; if actual + load + *other* reservations > max → `409 LOAD_EXCEEDS_CAPACITY` with `max_actual_kg`, nothing changes (no clamping); `leftover_kg` creates a linked follow-up request. Check consistency any time: `GET /api/fleet/invariants` (admin) or `select * from fleet_check_invariants();` — empty means healthy.
**Completion callback honesty (Phase 2.5):** `COLLECTED` is queued for a complaint only when every request in its chain (leftover / extra-waste children, recursively) is `COLLECTED`. An open child defers it; a **cancelled** child means that waste was never collected, so `COLLECTED` is **never** queued for that complaint — it stays in progress on Member 3's side until an officer closes it. Completion and request-cancel lock the chain root and the request in id order before the truck.

**Assignment transitions:** ASSIGNED→ACCEPTED|EN_ROUTE|DECLINED; ACCEPTED→EN_ROUTE|DECLINED; EN_ROUTE→ARRIVED; ARRIVED→COMPLETED; staff cancel from any active state. Repeats of the same state are no-ops; terminal states reject changes.

**Error mapping:** business codes → HTTP in `app/fleet/rpc.py::CODE_STATUS` (404 not found, 422 validation, 403 `APPROVAL_VIA_SOURCE_REQUIRED`, 409 conflicts incl. `INSUFFICIENT_CAPACITY`, `TRUCK_NOT_ELIGIBLE`, `LOAD_EXCEEDS_CAPACITY`, `CAPACITY_BELOW_COMMITMENTS`, `DRIVER_ALREADY_ASSIGNED`, `TRY_AGAIN`); database failures → 503 `DATABASE_UNAVAILABLE`/`DATABASE_ERROR` with no SQL text.

**Linking a demo driver to a truck (no fabricated identities):**
1. Register the driver in the app like any user (Member 3's sign-up).
2. `cd backend && python -m scripts.set_role <email> driver` (Member 3's script).
3. As an admin: `PATCH /api/fleet/trucks/TR-001` with `{"driver_id": "<profiles.id>"}`.
The demo seed deliberately leaves `driver_id` empty, so until you do this no truck is eligible for approval (rule E6). GPS must also be fresh (≤120 s): `POST /api/fleet/trucks/TR-001/location` with the GPS key.

**Phase 2 test commands:** `cd supabase/tests && npm test` (150); `cd backend && ../venv/Scripts/python -m pytest -q` (208). Python rpc tests use scripted results checked against the SQL signatures in 003; SQL behaviour is tested in `fleet_ops.test.mjs`. **Still unverified:** real Supabase/PostgREST and parallel sessions (Phase 3 gate).

## Phase 3 — dispatch engine (2026-12-20)
**Migration 004 (`supabase/migrations/004_member2_dispatch_engine.sql`)** adds three backend-only functions and nothing else: `fleet_save_recommendation(p_request, p_snapshot, p_truck_code, p_quote)`, `fleet_callback_giveup(p_request, p_sent, p_code)` and `fleet_approve_quoted(p_request, p_truck_code, p_expected_version, p_actor, p_actor_kind, p_asserted_by, p_stale_s, p_max_active)` (resolves the quoted truck and checks the version under the request lock, then calls 003's `fleet_approve_assignment`; the API's approve route now always goes through it). It drops only those three (exact signatures) and its privilege loop only touches `fleet_%` functions. **Deployment order:** apply 004 *before* running this version of the backend against a project: without it, creating a request inserts the request and then answers 503 (`fleet_save_recommendation` is missing) **and every approval answers 503** (`fleet_approve_quoted` is missing), including Member 3's body-less approve and staff approvals. The old backend keeps working after 004 is applied (004 only adds functions). After applying, PostgREST reloads its schema (`notify pgrst, 'reload schema'` is in the file).
**Settings (all optional, defaults in `fleet/settings.py`):** `ROAD_FACTOR=1.4`, `AVERAGE_SPEED_KMH=20`, `OSRM_BASE_URL` (empty), `ROUTING_TIMEOUT_SECONDS=2`, `COLLECTION_STATUS_URL` (**empty now means DISABLED**, reversing the earlier "loopback" idea), `CALLBACK_TIMEOUT_SECONDS=5`, `CALLBACK_MAX_ATTEMPTS=8`.
**Callbacks:** the state lives in `fleet_collection_requests.callback_pending/callback_attempts`, set inside the transition SQL. A pass sends only the latest state with exactly Member 3's four fields and `INTEGRATION_API_KEY`; backoff 5·2^n s (cap 300 s). There is **no timer**: retries happen on the next driver en-route/complete on any request, or `POST /api/dispatch/callbacks/retry`. Nothing is lost while disabled.
**Tests:** `cd backend && ../venv/Scripts/python -m pytest -q` (engine, callbacks, API, Member 3 bridge); `cd supabase/tests && npm test` (adds `fleet_engine.test.mjs`: 004 + shared eligibility vectors `fleet_vectors.json`, run against the real SQL function and the Python rule).
**Not testable here:** real two-session concurrency (PGlite is one connection) stays a **Phase 6** gate.

## Phase 4 — fleet dashboard (2026-12-20)
- **Open it:** sign in as an admin, then *Fleet* in the nav (`/fleet`). Polls every 5 s (pauses in a hidden tab). *Refresh now* forces a reload.
- **Normal officer flow:** pick a request in *Dispatch queue* -> *Get recommendation* (this is a server-side write; polls never do it) -> *Approve <truck>…* -> *Confirm approval*. A 409 clears the ranking and explains why. Complaint-sourced requests are normally approved from Member 3's review page; staff can approve here only after an earlier assignment was cancelled.
- **Map tiles** come from `tile.openstreetmap.org` (needs internet); markers and lists work without it.
- **Linking a driver** needs driver accounts to exist (`profiles.role = 'driver'`); the picker is `GET /api/fleet/drivers`. A driver can be linked to one truck only and not while the truck has active jobs.
- **Tests:** `cd frontend && npm test && npm run lint` (94 tests: format/dashboard helpers, API integration against a fake network adapter, render tests per state with stubbed polling and map, role guards). Build: `VITE_SUPABASE_URL=https://example-placeholder.supabase.co VITE_SUPABASE_ANON_KEY=placeholder npm run build`.
- **Browser smoke test (local tool, creates and deletes throwaway fixtures on the HOSTED Supabase project):** `venv/Scripts/python -I backend/scripts/fleet_browser_smoke.py [screenshot-dir]`. Needs Edge (`EDGE_PATH` to override), Node, free ports 8000 / 5173 / 9333, `backend/.env` + `frontend/.env`, and empty `DISPATCH_API_URL` / `COLLECTION_STATUS_URL` (it refuses otherwise). It starts and stops its own backend, Vite and Edge, never clicks the seed requests, and compares the seed data before and after. It is **not** part of `npm test`/pytest.
