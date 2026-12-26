# Member 2 — Local Run Book (verified in Phase 1 on Windows, Python 3.14.0, Node 26.13)

All commands from the repository root `EcoTrack/`. Nothing here touches a shared or production database.

## Coordinated integration stop (2026-12-24)

Exact inputs f2665f2 / 19cd6a4 were reviewed but NOT merged. See [FINAL_INTEGRATION_REPORT.md](FINAL_INTEGRATION_REPORT.md): supplied test patch fabricates COLLECTED after approval, and incoming realpg/check_011_populated permission assertion can accept its own failure. Do not apply that patch verbatim or rely on its 10/10 privilege verdict. Both checkpoint ancestry checks show independent branches, so sequential no-commit integration needs an operator's intermediate commit. Recovery: recovery/pre-final-integration-58db937-20261224. No hosted action is authorized by these notes. The reviewed revised 011 supports legacy OFFICIAL rows without backfill; the prior readiness report's zero-OFFICIAL condition describes the older draft.

## Migration 010 private PostgreSQL verification (verified 2026-12-23)

An installed PostgreSQL 16.16 binary set is available on this machine. The following creates its own temporary cluster bound only to 127.0.0.1 on an ephemeral port, applies the actual 001–010 chain (no seed), runs backend-role RPCs through independent psql connections, stops the cluster and removes its temporary files. It never connects to the existing PostgreSQL service or reads .env. Windows may require execution outside the process sandbox because pg_ctl creates a restricted token. It changes no system service.

```powershell
.\venv\Scripts\python.exe -u backend/scripts/m2_010_realpg_check.py --pg-bin 'C:\Program Files\PostgreSQL\16\bin'
```

Verified exit 0: 12 documented preflight queries, 10 concurrency scenarios, nine observed database lock dependencies, empty capacity invariant results. This supersedes older statements that PostgreSQL was unavailable or migration 010 concurrency was wholly untested. Leftover completion/cancellation overlap transactions and conservatively refuse until retry; the other races explicitly observe lock dependencies. Historical terminal fixtures are synthetic. These are direct SQL tests, not Python/PostgREST or hosted end-to-end verification.

Optional negative control: add `--mutate-unlocked-assistance`. It restores only 003's old assistance function inside the private cluster and is expected to exit nonzero. Executed: exit 1, PostgreSQL deadlock in the assistance/completion race; cleanup completed. Never run the HTTP/hosted fixture script without separate authorization.

Current backend/.env has DISPATCH_API_URL, COLLECTION_STATUS_URL, BIN_API_URL and BIN_FLEET_URL empty. CALLBACK_TIMEOUT_SECONDS is unset, so the code default is 5 seconds. Set 20 seconds as the planned live-integration setting only during the separately approved configuration phase; use one worker. No environment values were changed here.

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
- Migration files, in order: `001_member3_citizen_portal.sql` (Member 3), `002_member2_fleet_dispatch.sql`, `003_member2_fleet_operations.sql`, `004_member2_dispatch_engine.sql` (Member 2), `005_member3_dispatch_sync.sql` (Member 3, independent of 002-004), `006_member2_cancel_guard.sql` (Member 2, Phase 6A). All are re-runnable.
- **Applying to the shared Supabase project is manual** (SQL Editor -> paste file -> Run). **State on 2026-12-20:** 001-004 are applied on the shared project (verified in Phases 2.5-3); **005 and 006 are NOT applied**. Every file ends with `notify pgrst, 'reload schema'`; if a new function still answers 404/PGRST202, run that statement or restart the project API. Claude never applies migrations (no DDL access).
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

## Phase 5 — driver portal, GPS simulator, demo setup (2026-12-20)
- **Driver portal:** sign in as a user whose `profiles.role` is `driver`, then *Driver portal* in the nav (`/driver`; the home page also links to it). The page polls every 10 s. Mobile-first (tested at 390 px). A driver without a linked truck sees an explanation instead of an error.
- **Phone location needs https (or `localhost`).** Browsers do not offer geolocation on a plain-http page, so `http://<laptop-ip>:5173` on a phone shows "open the portal over https" and disables the button. For a phone demo use the deployed https site or an https tunnel you control. Sharing starts only when the driver taps *Start sharing my location*; denied permission is explained and nothing is sent. While sharing, a keepalive requests a fresh fix every ~45 s if nothing was sent (a parked phone raises no movement events). **Verified with a stubbed `navigator.geolocation`, not on a physical device**; indoors a real phone may fail to produce a fix in time, the error is ignored, and the truck can still go stale (the office sees the Stale GPS label).
- **GPS simulator (dashboard):** start the backend with `DEMO_MODE=true` **in that process's environment only** (PowerShell: `$env:DEMO_MODE='true'; ..\venv\Scripts\python -m uvicorn app.main:app`; do not put it in a shared `.env`). The *Live map* section then shows the simulator panel: tick the trucks to move (nothing is ticked by default; unticked trucks stay frozen and go stale after 2 min), choose a step size (50–2000 m, default 250), *Send one step*, *Heartbeat only* or *Auto-run every 5 s*. With `DEMO_MODE` off the panel says so and the API answers 404. Admin sign-in is required either way.
- **Demo drivers and trucks (`backend/scripts/demo_fleet.py`)** — run from `backend/` with the service-role key in `backend/.env`:
  - `python -m scripts.demo_fleet plan` (default) lists what would be created and changes nothing.
  - `python -m scripts.demo_fleet apply [--prefix DM] [--count 3]` creates accounts `demo-<prefix>-driver-N@example.com` (marked `user_metadata.demo_fleet`), role `driver`, trucks `<PREFIX>-00N` (Indiranagar/Ulsoor/Domlur, capacity 500/500/300, load 100/200/50), links each driver to the truck and posts a first GPS point. Generated passwords go to `backend/.env.demo.local` (git-ignored; never printed). An account or truck that already exists but was **not** created by the tool is reported and left untouched; the seed trucks `TR-001..003` can never be named.
  - `gps` refreshes the demo trucks' position (they go stale after 2 min); `remove` deletes the demo trucks/accounts that have no history (otherwise sets the trucks OFFLINE and keeps the history).
  - **Approval needed before running `apply` on the shared project with the default prefix:** it leaves permanent trucks and accounts in the team database.
- **Headless GPS feed (`backend/scripts/simulate_gps.py`):** `python -m scripts.simulate_gps --route DM-001:12.9719,77.6412>12.9784,77.6408 [--send]` — dry run unless `--send`; uses `FLEET_GPS_KEY`, never printed.
- **Browser smoke test for this phase (local tool; creates/removes throwaway fixtures on the HOSTED project):** `venv/Scripts/python -I backend/scripts/fleet_driver_smoke.py [screenshot-dir]`. It starts its own backend with `DEMO_MODE=true` (:8000), a second backend with `DEMO_MODE=false` (:8001), Vite (:5173) and headless Edge (:9333); two isolated browser profiles (officer and driver) walk the whole workflow; it also runs the authorisation checks over HTTP, deletes only its fixtures (including leftover and help-request children at any depth), compares the seed data before/after and stops only its own processes. Takes about 4 minutes (includes an 80 s parked-phone keepalive check). Phase 4's `fleet_browser_smoke.py` still covers the dashboard.
- **Migrations:** none for Phase 5.

### Demo set `DM` on the shared project (applied 2026-12-20 with the user's approval)
- **What exists:** accounts `demo-dm-driver-1..3@example.com` (marked `user_metadata.demo_fleet = "DM"`, role `driver`, generated passwords in the git-ignored `backend/.env.demo.local`) and trucks `DM-001` (Indiranagar, 500 kg, 100 loaded), `DM-002` (Ulsoor, 500 kg, 200 loaded), `DM-003` (Domlur, 300 kg, 50 loaded), each linked to its driver with a first GPS point. Seed trucks `TR-001..003` and teammates' accounts were not touched (seed hash and role counts compared before/after: only `driver` 1 -> 4).
- **Verified:** collisions checked first (no `DM*` trucks, registrations or `demo-dm-*` users existed); drivers sign in and `GET /driver/me` shows their linked truck, correct capacity and FRESH GPS; a throwaway request near Indiranagar ranked DM-001 (3.04) < DM-002 (3.25) < DM-003 (8.23) with the seed trucks rejected (`GPS_NOT_FRESH`, `NO_DRIVER`); nothing was reserved; `fleet_check_invariants` empty; `apply` is idempotent (a second run reports "already exists (left unchanged)").
- **Before every demo:** GPS is only fresh for 2 minutes: `cd backend && PYTHONPATH=. ../venv/Scripts/python -m scripts.demo_fleet gps` (or tick the trucks in the dashboard simulator, or run `simulate_gps.py`).
- **Member 3 contract check (hosted, throwaway fixtures, no integration URL):** `venv/Scripts/python -I backend/scripts/m3_contract_check.py` from the repo root; expect `SUMMARY failed: 0`, `leftover trucks/requests: (0, 0)` and `invariants: []`. It refuses to run if `DISPATCH_API_URL` / `COLLECTION_STATUS_URL` are set.
- **Cleanup (removes only what the tool made):** `cd backend && PYTHONPATH=. ../venv/Scripts/python -m scripts.demo_fleet remove`. Trucks and accounts without history are deleted; a truck that has history is set `OFFLINE` and kept. `.env.demo.local` entries for the prefix are removed. A different prefix (`--prefix XX`) is a separate set.

## Phase 6A — integration safety corrections (2026-12-20)
### Applying migration 006 (manual; NOT applied by Claude)
- **What it is:** `supabase/migrations/006_member2_cancel_guard.sql`: adds ONE function `public.fleet_cancel_request_guarded(uuid, text, uuid, text, boolean)`. No table or column is touched, no existing function is dropped or replaced, no data changes. It drops only its own signature first (re-runnable), then the same catalog loop as 003/004 revokes `fleet_%` functions from `public, anon, authenticated` and grants `service_role`.
- **Prerequisites:** 001, 002 and 003 applied (they are live). 004 is not required by 006; 005 (Member 3) is independent. Any order relative to 004/005 works (tested in both orders).
- **Steps:** 1) Supabase dashboard -> SQL Editor -> new query -> paste the whole file -> Run (the file ends with `notify pgrst, 'reload schema'`). 2) Verify, in the same editor:
  - `select proname, pg_get_function_identity_arguments(oid) from pg_proc where proname = 'fleet_cancel_request_guarded';` -> one row `p_request uuid, p_reason text, p_actor uuid, p_actor_kind text, p_block_in_progress boolean`.
  - `select has_function_privilege('anon', 'public.fleet_cancel_request_guarded(uuid,text,uuid,text,boolean)', 'execute') a, has_function_privilege('authenticated', 'public.fleet_cancel_request_guarded(uuid,text,uuid,text,boolean)', 'execute') u, has_function_privilege('service_role', 'public.fleet_cancel_request_guarded(uuid,text,uuid,text,boolean)', 'execute') s;` -> `false, false, true`.
  - `select * from public.fleet_check_invariants();` -> no rows.
  3) From the repo root: `venv/Scripts/python -I backend/scripts/m3_contract_check.py` -> first line must say `APPLIED`; expect `SUMMARY failed: 0 [] | skipped (needs migration 006): 0`, `leftover trucks/requests: (0, 0)`, `invariants: []`. The script also runs four cancel-vs-en-route races through two real database sessions each; every outcome must be "cancel-first" or "driver-first".
- **Deployment order:** apply 006 first, then deploy the backend of this branch. New backend + no 006 = source-key cancels answer `503 MIGRATION_REQUIRED` (fail closed, staff and everything else unaffected). Old backend + 006 = harmless (the function is simply unused).
- **Rollback:** `drop function if exists public.fleet_cancel_request_guarded(uuid, text, uuid, text, boolean); notify pgrst, 'reload schema';` (no data is involved). After a rollback the new backend again fails closed for key cancels.
- Re-running 003 later does NOT remove the guard (006 is a separate function; 003 drops only its own functions).

### Other Phase 6A items
- **Callback retry scheduler:** `CALLBACK_RETRY_INTERVAL_SECONDS` (default 60, minimum 60, `0` = off); inert while `COLLECTION_STATUS_URL` is empty. Visible state: `GET /api/dispatch/callbacks` (admin). Manual pass: `POST /api/dispatch/callbacks/retry`.
- **Demo verification:** `cd backend && PYTHONPATH=. PYTHONIOENCODING=utf-8 ../venv/Scripts/python -I scripts/demo_verify.py` -> expect `SUMMARY failed: []` (it re-posts fresh GPS for the DM trucks first; GPS is stale after 120 s).
- **SQL tests:** `cd supabase/tests && npm test` now includes `fleet_guard.test.mjs` (006 behaviour) and 006 in `fleet_chain.test.mjs`.

## Phase 6B — final Member 3 integration (2026-12-20)
Member 3's `origin/rach-m3` @ `718ca4b` (includes `4d3d886`) is merged locally on top of Phase 6A (`c413107`); merge is uncommitted until you commit it.

### Which migrations are applied? (read-only, GET requests only)
Checked 2026-12-20 against the shared project with the service key from `backend/.env` (nothing is written, no key is printed): the PostgREST OpenAPI document (`GET /rest/v1/`) lists the `fleet_*` functions and the `complaints` columns.

| Migration | Applied? | How it was told |
|---|---|---|
| 001 (Member 3 citizen portal) | yes | `complaints` table exists |
| 002 / 003 / 004 (Member 2) | **yes** | tables, `fleet_cancel_assignment`, `fleet_ack_callback`, `fleet_approve_quoted`, `fleet_callback_giveup` are listed |
| 005 (Member 3 dispatch sync) | **NO** | `complaints.dispatch_cancel_status`, `dispatch_cancel_attempts`, `dispatch_cancel_error`, `dispatch_meta` are absent (`select ... limit=0` -> HTTP 400, code `42703`) |
| 006 (Member 2 cancel guard) | **NO** | `fleet_cancel_request_guarded` is not listed |
| 007 (Member 2 quote guard, callback requeue, truck-code format; written in the Phase 6B corrective pass) | **NO** (new file, never applied anywhere but the throwaway test databases) | `fleet_callback_requeue` is not listed |

Re-check any time (read-only), from the SQL editor: `select proname from pg_proc where proname = 'fleet_cancel_request_guarded';` (one row = 006 applied), `select proname from pg_proc where proname = 'fleet_callback_requeue';` (one row = 007 applied), `select tgname from pg_trigger where tgname = 'fleet_requests_quote_guard';` (one row = 007's trigger exists) and `select column_name from information_schema.columns where table_name = 'complaints' and column_name in ('dispatch_cancel_status','dispatch_cancel_attempts','dispatch_cancel_error','dispatch_meta');` (four rows = 005 applied).

### Applying migration 007 (manual; NOT applied by Claude)
What it does (header of the file has the details): adds the trigger `fleet_requests_quote_guard` (a withdrawn / cleared quote always advances `recommendation_version`), the CHECK `fleet_trucks_code_format` (a truck code must start with a letter or digit), the function `fleet_callback_requeue` (staff recovery of a parked callback), and REPLACES 004's `fleet_approve_quoted` with a same-signature version that adds the source-key rule (a key naming a truck must name the one currently quoted to it). Nothing else is dropped. Before it changes anything it checks every existing truck code and stops with a clear message if one starts with `-` (the hosted project has none: TR-001..003, DM-001..003, read-only probe 2026-12-20).
1. Pre-flight (read-only, optional, same check the migration runs): `select truck_code from public.fleet_trucks where truck_code !~ '^[A-Z0-9][A-Z0-9-]{1,19}$';` -> expect zero rows.
2. Paste `supabase/migrations/007_member2_quote_guard_and_callback_recovery.sql` into the Supabase SQL editor and run it once (it is re-runnable). The brief table locks (`ADD CONSTRAINT` on the 6-row `fleet_trucks`, `CREATE TRIGGER` on `fleet_collection_requests`) are harmless at this size; run it when no one is approving.
3. Verify (read-only): the two `pg_proc` / `pg_trigger` queries above return one row each; `select conname from pg_constraint where conname = 'fleet_trucks_code_format';` returns one row.
4. **Never re-run 004 on its own after 007**: 004 drops and recreates the OLD `fleet_approve_quoted`. If 004 is ever re-run, run 007 again right after it (the chain test `fleet_chain.test.mjs` proves "004 again, then 007 again" restores the guard).
5. The backend works with or without 007 (approvals keep working before it; only `POST /api/dispatch/callbacks/{id}/requeue` answers `503 MIGRATION_REQUIRED` until it is applied), so the order of deploy and apply is not critical, but the fix (I1) is only active once 007 is applied.

### Hosted verification, in this order (nothing below has been run yet)
1. Apply **006 first, then 007, then 005** (006 and 007 are Member 2's, 005 is Member 3's). The SQL is order-independent (tested in three orders, including this one, in `fleet_chain.test.mjs`), but at RUNTIME 005 without 006 is a trap (Opus review I3): with 005 applied, Member 3's reject of a dispatched complaint reaches our key cancel, which answers `503 MIGRATION_REQUIRED`; their client reads any 5xx on a write as *uncertain*, so the complaint keeps the cancel marker `PENDING` and every collection report for it is refused `409 CANCELLATION_IN_PROGRESS` (parked after ~15 minutes) until an officer presses *Check fleet status*. Without 005 there is no such effect. 006: see "Applying migration 006" above. 007: see "Applying migration 007" above. 005: paste `supabase/migrations/005_member3_dispatch_sync.sql` into the SQL editor (Member 3's file; it only adds nullable columns to `complaints`).
2. `venv/Scripts/python -I backend/scripts/m3_contract_check.py` (refuses to run if an integration URL is set; creates and removes throwaway fixtures). Expect the first lines `migration 006 ... APPLIED` and `migration 007 ... APPLIED`, then `skipped 0`, `failed 0`, `leftover (0, 0)`, `invariants: []`. Section 5b2 is new in 6B (withdrawal and swap as Member 3 reads them, queued callback cleared, stale version refused, adoption is an idempotent replay) and the 007 checks inside it (a key naming a non-quoted truck is refused, requeue is admin-only and refuses an empty queue). **That script has been compiled and read but never run**; the first hosted run is its first run, so an error inside the edited sections may be a script defect, not a contract failure.
3. Member 3 then runs their own hosted checks against our routes (their `INTEGRATION_GUIDE.md` checklist), still with `DISPATCH_API_URL` / `COLLECTION_STATUS_URL` empty in the deployed config.
4. Only after 1-3 pass, Member 3 has shipped the receiver-side reconciliation (below) and all three members agree: set the integration URLs.

### Parked callbacks: how they happen and the staff recovery (Opus finding I2; the receiver side shipped in Member 3's `7346ce3`/`23b33d4`)
A callback is parked after 8 failed attempts (about 15-19 minutes with the 60 s scheduler); parking sets `callback_attempts = 1000` and leaves `callback_pending` set (`GET /api/dispatch/callbacks`, `parked: true`). The scheduler and `POST /api/dispatch/callbacks/retry` select only `attempts < max`, so nothing re-sends a parked row on its own. A parked `IN_PROGRESS` heals itself when `COLLECTED` is queued (the counter restarts); a parked **`COLLECTED` does not**.
Trigger (before Member 3's receiver reconciliation, and still possible whenever our fleet status cannot be read or does not confirm the report): the fleet withdrew a truck (or swapped it), Member 3's *Check fleet status* returned the complaint to `VERIFIED`, the fleet re-approved a truck from its own dashboard, and nobody adopted that truck on the complaint page; the truck then collected. Result with the OLD receiver: `COLLECTED` parked and the complaint was stuck `VERIFIED`; the merged receiver now adopts it from our GET and resolves it. A report still parks if the fleet answer is unreadable (`FLEET_STATUS_UNAVAILABLE`) or disagrees (`COLLECTION_NOT_CONFIRMED`, `COMPLAINT_NOT_ASSIGNED`, `REQUEST_MISMATCH`). While parked, the complaint stays `VERIFIED`, a re-request is refused `REQUEST_ALREADY_COLLECTED` and `VERIFIED -> RESOLVED` is not an allowed transition.
**Prevention (operators, now):** after any withdrawal or swap, adopt the truck on the complaint page (*Request a new truck*, then *Approve*) before the driver sets off; do not re-approve a truck on a `CITIZEN_COMPLAINT` request from the fleet dashboard unless the complaint will be adopted straight away.
**Recovery (staff, with 007 applied):**
1. First make the cause go away: our GET `/api/dispatch/requests/{id}` must answer for that request with the complaints key (check `GET /api/dispatch/callbacks` and the request on the dashboard), and the fleet's assignment must agree with the report. Requeueing earlier only burns 8 attempts and parks again (tested end to end with the real receiver).
2. `GET /api/dispatch/callbacks` (admin) and find the item with `parked: true`; note its `status`.
3. `POST /api/dispatch/callbacks/DR-XXXX/requeue` with `{"status": "<that status>", "reason": "<why, 1-200 chars>"}` (admin Bearer token; a key or any non-admin is refused). Success answers `previous_attempts` and `configured`.
4. If `configured` is `false` nothing is sent until `COLLECTION_STATUS_URL` is set; the callback waits, no longer parked. Otherwise the next scheduler pass (<= 60 s) delivers it, or press `POST /api/dispatch/callbacks/retry`.
5. Refusals tell you why: `CALLBACK_NOT_PARKED` (it is still being retried: wait), `CALLBACK_CHANGED` (a newer status replaced it: reload the list), `CALLBACK_NOT_PENDING` (already delivered or cleared), `CALLBACK_NOT_REQUEUEABLE` (the marker does not match the request: do not force it; ask Member 2).
The requeue changes only the attempt counter and writes an audit row (`CALLBACK_REQUEUED`: admin id, status, previous attempts, reason). It never edits the request, assignments or capacity and never sends anything itself. The old manual `update ... callback_attempts = 0` is **no longer to be used**.

**With Member 3's merged receiver (`23b33d4`), before enabling the URLs:**
- Set `CALLBACK_TIMEOUT_SECONDS=20`. Their GET to us can take up to 15 s plus one connect retry; with our default 5 s a slow answer counts as a retry although they still apply the report (harmless, the next try is an idempotent `200`, but it burns attempts).
- `INTEGRATION_API_KEY` (their inbound key for our callback) and `DISPATCH_API_KEY` (our key for their calls) must be different secrets. Our own check only compares the keys of our scopes.
- Some refusals can never succeed on retry (`REQUEST_MISMATCH`, a request that belongs to another source); they are still retried 8 times, then parked. A requeue for them only parks again (bounded). Read the dashboard / their log before requeueing.
- A fleet-read outage of more than about 15 minutes parks a legitimate `COLLECTED`; after the outage ends, requeue it (step 3 above).
- Partial collection (a leftover child request): the complaint stays `VERIFIED` and shows no truck until the whole chain is collected, and stays so if the child is cancelled. This is Member 3's open decision (INTEGRATION_HANDOFF, Opus finding 1); until it is made, staff close such a complaint on the fleet dashboard and the complaint page by hand.

## Phase 6C.2 — Member 1 smart bins merged (local, uncommitted); before enabling anything
1. Migrations stay in this order and are **not applied** by me: 006 → 007 → 005 → 008 → 009 (010 only if approved). Apply 007 again after any re-run of 004.
2. Keep `DISPATCH_API_URL`, `COLLECTION_STATUS_URL` **and `BIN_FLEET_URL`** empty until the hosted verification (`docs/HOSTED_VERIFICATION_CHECKLIST.md` writes `ZZ-TEST-001`: run it only with approval). `FLEET_MEMBER1_KEY` must be the same value on both services.
3. Reading follow-ups: `GET /api/dispatch/requests/{DR-n}` → `open_follow_ups`, `cancelled_follow_ups`, `collected_at`. A COLLECTED request with `open_follow_ups > 0` = partial collection; do not request another collection for that bin.
4. If a bin cycle shows "FLEET_REFUSED…/FAILED": check the key, then press Retry. A request an official cancelled in the fleet dashboard must not be re-POSTed: until migration 010 a later POST for the same bin **reopens it**.
5. Tests: `cd backend && ../venv/Scripts/python -m pytest -q` (1318+), `cd supabase/tests && npm test` (492), `cd frontend && npm test && npm run lint` (248). The firmware cannot be compiled here (no toolchain); hardware is unverified.

## Migration 010 hosted verification (SMART_BIN request identity) — NOT applied; for a later, authorised session
Order: 006 → 007 → 005 → 008 → 009 → **010**. Rules: re-run **007 after any re-run of 004**; re-run **010 after any re-run of 003** (003 restores the old `fleet_create_request`, which fails with 42P10 against the new index, and the old unlocked `fleet_create_assistance`).
1. **Preflight (read-only, SQL editor):** the queries in `docs/member2/MIGRATION_010_PROPOSAL.md` section 5 (index still old, no live-key duplicates, function is 003's, one overload, no chain deeper than 50 / looping / orphaned, no keyed reference used twice; informational: cancelled bin rows, bins 010 would block, unkeyed legacy rows).
2. Apply 010 in a quiet moment (one transaction; it sets `lock_timeout = '5s'` for the index swap: if it fails with a lock timeout nothing was changed, retry later), then `select * from fleet_check_invariants();` (must be empty) and the privilege check (`has_function_privilege('anon'|'authenticated', 'public.fleet_create_request(...)', 'execute')` = false).
3. **HTTP concurrency (writes `ZZ-C010-*` fixtures, needs explicit go-ahead):** `$env:FLEET_MEMBER1_KEY='<key>'; venv\Scripts\python -I backend\scripts\m2_010_concurrency_check.py --base-url https://<fleet-backend> --i-understand-this-writes-fixtures` → S1 same reference, S2 different references, S3 replay storm after cancel, S4 create vs cancel. Exit 0 = held.
4. **Two-session SQL protocol: create vs complete (the interleaving PGlite cannot show).** Needs a throwaway SMART_BIN request `ZZ-C010-x` with reference `ZZ-C010-x-C1` assigned to a truck and ARRIVED. Session 1: `begin; select public.fleet_complete_assignment('<assignment id>', 4, 2, null, 'USER', '<driver id>');` (do NOT commit). Session 2: `select public.fleet_create_request('SMART_BIN','ZZ-C010-x','ZZ-C010-x-C2', 12.97, 77.64, null, null, 'OVERFLOWING_BIN','MEDIUM', 3, 'PROVIDED','INTEGRATION');` → it must BLOCK (check `select wait_event_type, wait_event, query from pg_stat_activity where state='active'`: a `Lock` wait). Session 1: `commit;` → session 2 returns `{"ok": false, "code": "FOLLOW_UP_OPEN"}`. Then cancel the leftover child and repeat session 2: it succeeds with a NEW request.
4b. **Three-session SQL protocol: assistance vs completion vs the next cycle's create (needs real connections; PGlite cannot show it).** Setup: a throwaway request `ZZ-C010-y` (reference `ZZ-C010-y-C1`) assigned to a truck and ARRIVED; note `<assignment id>` (A) and `<driver id>` (D). Use three SQL-editor tabs / `psql` sessions, and watch with `select pid, wait_event_type, wait_event, left(query,80) from pg_stat_activity where state <> 'idle' and pid <> pg_backend_pid();`. In every run NO session may report SQLSTATE `40P01` (deadlock).
   * **Run A, assistance holds first.** S1: `begin; select public.fleet_create_assistance('A','D','EXTRA_WASTE',30,'t');` (do not commit). S2: `select public.fleet_complete_assignment('A', 4, 0, null, 'USER', 'D');` → must BLOCK (`Lock`). S3: `select public.fleet_create_request('SMART_BIN','ZZ-C010-y','ZZ-C010-y-C2',12.97,77.64,null,null,'OVERFLOWING_BIN','MEDIUM',3,'PROVIDED','INTEGRATION');` → must BLOCK. S1: `commit;`. Expected: S2 completes (the COLLECTED callback is withheld: an open child exists); S3 answers `ACTIVE_REQUEST_EXISTS` or `FOLLOW_UP_OPEN`, **never `ok: true`**.
   * **Run B, completion holds first** (new throwaway request). S1: `begin; select public.fleet_complete_assignment('A', 4, 0, null, 'USER', 'D');`. S2: `select public.fleet_create_assistance('A','D','EXTRA_WASTE',30,'t');` → BLOCKS. S3: the create of `-C2` → BLOCKS. S1: `commit;`. Expected: S2 answers `INVALID_TRANSITION` (the assignment is no longer active) and attaches NOTHING; S3 creates the next cycle (`is_new: true`).
   * **Run C, create holds first.** S1: `begin; select public.fleet_create_request(... '-C2' ...);` (a conflict answer, but it now holds the bin's advisory lock and the live row). S2: `select public.fleet_create_assistance(...)` → BLOCKS on the live row only (it never asks for the advisory lock); `rollback;` in S1 → S2 proceeds. No deadlock.
   * **Run D, the stale-assignment interleaving (what the under-lock assignment re-read exists for).** Needs two trucks (T1 with assignment A1 on request Q, T2 free). S1: `begin; select public.fleet_cancel_assignment('A1','r',null,'USER'); select public.fleet_approve_assignment('Q','T2-code',null,'USER','x',120,3);` (do not commit yet: Q is ASSIGNED again to T2 inside S1). S2: `select public.fleet_create_assistance('A1','D1','EXTRA_WASTE',30,'t');` → its unlocked peek sees A1 still active, then it BLOCKS on Q's lock. S1: `commit;`. Expected: S2 answers `INVALID_TRANSITION` with `extra.status = CANCELLED` and attaches NOTHING under Q (which now belongs to T2's job).
   * **After every run** the stray-child query under item 6 must return zero rows and `select * from fleet_check_invariants();` must be empty. Then cancel / complete the throwaway rows.
5. **How to read step 3:** the script only proves *no violation observed*; every scenario also passes if the database serialised the callers, and it cannot show that transactions overlapped. Repeat it a few times, also with `--callers 16`. It needs https (http only for localhost), does not follow redirects, always runs its cleanup, and reports FAIL (never a vacuous pass) if a listing fails. Besides the `ZZ-C010-*` request rows each create also writes a quote and audit rows (normal route side effects).
6. **Do not purge requests of a bin that has open follow-ups** (`parent_request_id` is `on delete set null`: purging a root orphans its open children, and 010's follow-up walk no longer sees them). The query below (read-only) must return **zero rows** after any of the runs above and at any time: a bin with a live request AND an open follow-up of an earlier request is exactly what the old, unlocked `fleet_create_assistance` could produce. `fleet_check_invariants()` checks truck capacity only and does not see it.
```sql
select p.source_id as bin, p.public_id as collected_request, c.public_id as open_follow_up, l.public_id as live_request
  from public.fleet_collection_requests c
  join public.fleet_collection_requests p on p.id = c.parent_request_id and p.source_type = 'SMART_BIN'
  join public.fleet_collection_requests l on l.source_type = 'SMART_BIN' and l.source_id = p.source_id and l.id <> p.id
 where c.status not in ('COLLECTED', 'CANCELLED') and l.status not in ('COLLECTED', 'CANCELLED');
```
7. Expected application behaviour afterwards: a cancelled SMART_BIN request is never reopened; `FOLLOW_UP_OPEN` / `ACTIVE_REQUEST_EXISTS` are 409 with their `extra`; Member 1's sender must treat `FOLLOW_UP_OPEN` as a wait (see INTEGRATION_HANDOFF).
