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
