# Member 2 — Architecture

Status: **Phase 0 draft, awaiting approval** · Legend: **[VERIFIED]** read from the repository · **[PROPOSED]** design decision, not yet built or agreed.

## 1. Repository findings

Inspected 2026-12-19 with read-only git commands. Nothing was installed, run, or modified.

| Finding | Evidence |
|---|---|
| **[VERIFIED]** `main` and `feature/truck-dispatch` (this branch) contain only `README.md` (commit `c5139ae`). No code, no `CLAUDE.md`, no config. | `git ls-files`; branch listing |
| **[VERIFIED]** `origin/rach-m3` (Member 3, 7 commits ahead of `main`) holds the only real code: FastAPI backend, React frontend, Supabase migration, tests, docs. It is **not** merged into this branch. The README names the branch `feature/citizen-portal`; the actual remote branch is `rach-m3`. | `git ls-tree origin/rach-m3` |
| **[VERIFIED]** No Member 1 branch exists on the remote. | `git branch -a` |
| **[VERIFIED]** Backend: Python, FastAPI 0.163, Pydantic 2.14, `supabase-py` 2.34 (PostgREST client, **service-role key, no SQLAlchemy/psycopg**), httpx, pytest; one client per thread (`db.py`). | `backend/requirements.txt`, `app/db.py` |
| **[VERIFIED]** Frontend: **plain JavaScript/JSX** (not TypeScript), React 19, Vite 8, Tailwind 4, react-router 7, react-leaflet 5, axios, supabase-js; lint = oxlint; tests = `node --test` page-rendering harness (no Vitest). | `frontend/package.json`, `frontend/tests/` |
| **[VERIFIED]** One FastAPI app: `main.py` includes all routers under `/api` ("Each member adds their routers here"). | `backend/app/main.py` |
| **[VERIFIED]** Auth: Supabase JWT in `Authorization: Bearer`, verified server-side; role read from `profiles.role` ∈ `citizen, admin, driver`. Driver screens are explicitly left to Member 2. Server-to-server calls use `X-Integration-Key` with a different secret per direction. | `app/auth.py`, `docs/API.md`, migration 001 |
| **[VERIFIED]** Member 3 already wrote a **proposed Member 2 contract** and a mock adapter: `POST /api/dispatch/requests`, `POST /api/dispatch/requests/{id}/approve` (no body), and a callback `POST /api/integrations/collection-status` (`IN_PROGRESS`/`COLLECTED`). Every non-2xx from Member 2 becomes a generic **502** in their UI. | `services/dispatch.py`, `routers/integrations.py`, `docs/API.md` |
| **[VERIFIED]** Member 3 sends **no weight estimate**, and has no cancel endpoint (they note the gap themselves). | `routers/admin_complaints.py` |
| **[VERIFIED]** DB: raw SQL migrations applied by hand in the Supabase SQL Editor (`supabase/migrations/001_…`); tested in PGlite (`supabase/tests`, single connection, stubbed `auth` schema). Shared tables relevant to me: `profiles`, `audit_logs` (`entity_type`, `entity_id text`, `details jsonb`), `notifications`, `complaints` (has `dispatch_request_id`, `assigned_truck_*`). | migration 001, `SUPABASE_SETUP.md` |
| **[VERIFIED]** The Supabase migration has **not** been run on real Supabase; no shared EcoTrack project exists yet. | `MEMBER3_PLAN.md` "Not yet tested" |
| **[VERIFIED]** Member 3's in-memory `fake_supabase.py` has no `.rpc()` support. | `grep rpc` on the file |
| **[VERIFIED]** Local tools present: Python 3.14.0, Node 26.13. (Whether Member 3's pinned packages install on these was **not** tested.) | `python --version`, `node --version` |

### Deviations from the brief's default stack (brief: "preserve an established stack")
| Brief default | Decision | Reason |
|---|---|---|
| TypeScript | **Stay on JS/JSX** | Established; mixing languages in one Vite app adds config and review cost with no deadline benefit. Contracts are typed via Pydantic + documented JSON; JSDoc `@typedef` for shared shapes. |
| Vitest | **Reuse `node --test` harness**; pure-logic modules tested with `node --test` | Established; adding Vitest is optional (decision D5). |
| Lucide React | **Not added** (inline SVG / existing `ui.jsx`) | New dependency not needed to satisfy a P0. |
| SQLAlchemy / Alembic-style migrations | **Not used**; numbered SQL file `supabase/migrations/002_member2_fleet_dispatch.sql` | Matches the team's convention. |
| Polling for live updates | **Adopted** | As recommended. |

## 2. Architecture summary [PROPOSED]
The module is a **package inside the existing FastAPI app and React app**, not a separate service. Business-critical state changes (approve / cancel / complete) are **PostgreSQL functions** called through `db.rpc()`, because `supabase-py` talks to PostgREST and cannot hold a multi-statement transaction. Ranking logic is pure Python (unit-testable without a DB). The database enforces the capacity invariant with a CHECK constraint as the last line of defence.

```mermaid
flowchart LR
  subgraph Browser
    FD[Fleet dashboard + map<br/>admin]
    DP[Driver portal<br/>driver]
    M3UI[Member 3 complaint review UI]
  end
  subgraph FastAPI["FastAPI app (shared)"]
    subgraph M2["app/fleet  (Member 2)"]
      R1[routers: fleet, dispatch, driver, simulator]
      S1[services: ranking, eligibility, routing, requests, callbacks]
      SQLF[(rpc wrappers)]
    end
    M3R[Member 3 routers<br/>complaints, integrations]
    AUTH[app/auth.py<br/>Member 3, reused]
  end
  subgraph Supabase
    PG[(Postgres<br/>fleet_* tables + plpgsql functions<br/>profiles, audit_logs, complaints)]
    SA[Supabase Auth]
  end
  OSRM[(OSRM - optional, P1)]
  M1[Member 1 services<br/>bin alerts - not built yet]

  FD -->|JWT admin| R1
  DP -->|JWT driver| R1
  M3UI --> M3R
  M3R -->|X-Integration-Key<br/>POST /api/dispatch/requests ...| R1
  R1 -->|collection-status callback<br/>X-Integration-Key| M3R
  M1 -.->|X-Integration-Key<br/>source=SMART_BIN| R1
  R1 --> AUTH --> SA
  R1 --> S1 --> SQLF --> PG
  S1 -.->|bounded timeout, fallback Haversine| OSRM
```

## 3. Module boundaries and file ownership [PROPOSED]

**Member 2 owns (new files only):** everything under `backend/app/fleet/`, `backend/tests/fleet/`, `frontend/src/pages/fleet/`, `frontend/src/pages/driver/`, `frontend/src/components/fleet/`, `frontend/src/lib/fleet*.js`, `frontend/tests/fleet/`, `supabase/migrations/002_member2_fleet_dispatch.sql`, `supabase/tests/fleet.test.mjs`, `docs/member2/`, `backend/scripts/seed_fleet.py`, `backend/scripts/simulate_gps.py`.

**Shared files — small additive edits only, announced to the owner before merge:**
| File | Owner | My edit | Conflict risk |
|---|---|---|---|
| `backend/app/main.py` | shared | one `include_router` loop line for fleet routers | low |
| `backend/.env.example` | Member 3 | append a `# Member 2` block (new keys only) | low |
| `backend/requirements*.txt` | Member 3 | none expected (httpx already present) | none |
| `frontend/src/App.jsx` | Member 3 | add `/fleet/*` (`admin`) and `/driver/*` (`driver`) routes; replace the driver placeholder in `Home` | **medium** |
| `frontend/src/components/Layout.jsx` | Member 3 | nav links for admin/driver | medium |
| `frontend/package.json` | Member 3 | `test` script extended to include `tests/fleet/*.test.mjs` (Phase 1; no dependency changes) | low |
| `supabase/tests/package.json` | Member 3 | add second test file to `test` script | low |

**Not touched by me:** `app/auth.py`, `app/config.py` (I use my own `app/fleet/settings.py` so no shared-config edits), `services/dispatch.py` (Member 3's client for my API), `schemas.py`, migration 001, their pages.

**Dependencies on others (read-only):** `app.auth.get_current_user/require_admin`, `app.db.get_db`, `profiles`, `audit_logs`, `app.services.events.audit` (Python-side audit when not inside SQL).

## 4. Proposed directory structure [PROPOSED]
```
backend/app/fleet/
  __init__.py            # exports `routers` list for main.py
  settings.py            # own BaseSettings (GPS_STALE_AFTER_SECONDS, ROUTING_*, MAX_ACTIVE_ASSIGNMENTS, DEMO_MODE...)
  errors.py              # FleetError(code, status, detail) + handler -> {"detail","code"}
  deps.py                # require_driver, require_admin_or_integration
  schemas.py             # Pydantic models (requests/responses), enums
  routers/
    fleet.py             # trucks, overview, GPS, load adjustments, assistance admin
    dispatch.py          # /dispatch/requests* (Member 1/3 + dashboard)
    driver.py            # /driver/*
    simulator.py         # tick / reset (gated by DEMO_MODE)
  services/
    eligibility.py       # pure: hard filters -> reasons
    ranking.py           # pure: score + order
    routing.py           # RoutingService, Haversine, OSRM (P1)
    recommendation.py    # gather facts -> eligibility -> routing -> ranking -> snapshot
    requests.py          # idempotent create/reopen, defaults, incident rejection
    transitions.py       # rpc wrappers for approve/transition/cancel/complete
    callbacks.py         # outbound collection-status publisher (retry state)
    gps.py               # validation + rpc record_gps + freshness
backend/scripts/ seed_fleet.py, simulate_gps.py
backend/tests/test_fleet_*.py   # flat files (foundation, auth, member3_contract exist; eligibility/ranking/routing/api to come)
backend/app/fleet/constants.py, domain.py   # enums + pure capacity/GPS helpers (Phase 1)
backend/app/fleet/integration/member3.py     # boundary adapter for Member 3's contract (Phase 1)
supabase/seed/fleet_demo_seed.sql            # fictional repeatable demo data (Phase 1)
supabase/migrations/002_member2_fleet_dispatch.sql
supabase/tests/fleet.test.mjs
frontend/src/pages/fleet/    FleetDashboard.jsx, RequestDetail.jsx, TruckDetail.jsx
frontend/src/pages/driver/   DriverHome.jsx, TaskDetail.jsx
frontend/src/components/fleet/ FleetMap.jsx, TruckCard.jsx, CapacityBar.jsx, CandidateList.jsx, StatusBadge.jsx
frontend/src/lib/            fleetApi.js, fleetFormat.js (pure helpers), navLinks.js
frontend/tests/fleet/        render + pure-helper tests
```
The name `app/fleet/` (not `routers/dispatch.py`) is deliberate: `services/dispatch.py` already exists as Member 3's *client* for my API, and a separate package keeps merge conflicts to the shared-file list above.

## 5. Data ownership
| Data | Owner | Module-2 access |
|---|---|---|
| `profiles`, Supabase Auth users | Member 3 | read (role, name); never write |
| `complaints`, incidents | Member 3 | **none** — identified only by `source_id` string; status pushed to them via callback |
| Smart bins, sensor data | Member 1 | **none** — `SMART_BIN` requests carry `source_id` (bin id) and coordinates |
| `audit_logs` | Member 3 (shared table) | insert-only, `entity_type` ∈ `collection_request`, `assignment`, `truck` |
| `fleet_*` tables, functions | **Member 2** | full |
| Citizen PII | Member 3 | never received, never stored |

## 6. Database design [PROPOSED]
Table prefix `fleet_` avoids clashes with the other members' tables. Weights are `numeric(9,2)` **including `max_capacity_kg`** (the diagram below says `int`; Phase 1 chose one precision everywhere); times `timestamptz` (UTC). **Implemented in Phase 1** in `supabase/migrations/002_member2_fleet_dispatch.sql` (the diagram is the design; the SQL file is authoritative). Deviations made while implementing: `fleet_assistance_requests.driver_id` is nullable (`on delete set null`, API always fills it); no foreign keys to Member 3's `complaints` or Member 1's bins (external text ids only) — the only FKs outside `fleet_*` are `driver_id`/`approved_by` → `profiles(id) on delete set null`.

```mermaid
erDiagram
  profiles ||--o| fleet_trucks : "driver_id"
  fleet_trucks ||--o{ fleet_truck_locations : "GPS history"
  fleet_trucks ||--o{ fleet_assignments : ""
  fleet_collection_requests ||--o{ fleet_assignments : "0..1 active"
  fleet_collection_requests ||--o{ fleet_collection_requests : "parent_request_id"
  fleet_assignments ||--o{ fleet_assistance_requests : ""
  fleet_collection_requests ||--o| fleet_assistance_requests : "spawned_request_id"
  fleet_collection_requests ||..o{ audit_logs : "entity_id"
  fleet_assignments ||..o{ audit_logs : "details.assignment_id"

  fleet_trucks {
    uuid id PK
    text truck_code UK "TR-001 (external id)"
    text registration UK
    int  max_capacity_kg "CHECK > 0"
    numeric current_load_kg
    numeric reserved_kg
    text status "ACTIVE|UNAVAILABLE|OFFLINE|MAINTENANCE"
    text[] waste_types "GENERAL, HAZARDOUS"
    uuid driver_id FK
    float8 last_lat
    float8 last_lon
    timestamptz last_gps_at
    text last_gps_source "SIMULATOR|DRIVER_PHONE|API"
    text home_area
  }
  fleet_truck_locations {
    bigint id PK
    uuid truck_id FK
    float8 lat
    float8 lon
    timestamptz recorded_at
    timestamptz received_at
    text source
  }
  fleet_collection_requests {
    uuid id PK
    text public_id UK "DR-5001"
    text source_type "SMART_BIN|CITIZEN_COMPLAINT|DRIVER_ASSISTANCE"
    text source_id "external id"
    text reference "human id e.g. BLR-CMP-1024"
    float8 lat
    float8 lon
    text area
    text category
    text priority "LOW|MEDIUM|HIGH"
    numeric estimated_kg
    text estimated_kg_source "PROVIDED|CATEGORY_DEFAULT|DRIVER"
    text status
    uuid parent_request_id FK
    uuid recommended_truck_id FK
    jsonb recommendation "ranked + rejected snapshot"
    timestamptz recommended_at
    text callback_pending "last status not yet delivered"
    int  callback_attempts
  }
  fleet_assignments {
    uuid id PK
    uuid request_id FK
    uuid truck_id FK
    text status
    numeric reserved_kg "CHECK > 0, frozen at approval"
    numeric actual_kg
    numeric leftover_kg
    text approved_by_kind "USER|INTEGRATION"
    uuid approved_by FK "nullable"
    text asserted_by "caller-asserted id when via integration key"
    uuid supersedes_assignment_id FK
    timestamptz assigned_at
    timestamptz accepted_at
    timestamptz en_route_at
    timestamptz arrived_at
    timestamptz completed_at
    timestamptz cancelled_at
    text cancel_reason
  }
  fleet_assistance_requests {
    uuid id PK
    uuid assignment_id FK
    uuid driver_id FK
    text kind "EXTRA_WASTE|TRUCK_FULL|BREAKDOWN|OTHER"
    numeric estimated_extra_kg
    text note
    text status "OPEN|ACTIONED|DISMISSED"
    uuid spawned_request_id FK
  }
```
Additional columns/indexes from the QA review: `fleet_collection_requests.quoted_truck_id`, `recommendation_version int`, `callback_pending text`, `callback_attempts int`; **partial unique index** `fleet_collection_requests(source_type, source_id) WHERE status <> 'COLLECTED'` (replaces a plain UNIQUE so a bin can be collected repeatedly); **partial unique index** `fleet_trucks(driver_id) WHERE driver_id IS NOT NULL`; leftover/assistance child requests use their own row UUID as `source_id` and copy category, waste type and coordinates from the parent. `fleet_truck_locations.recorded_at` is clamped to `received_at`; freshness is computed from `least(recorded_at, received_at)`. `utilization_pct = load/max`; `committed_pct = (load+reserved)/max`. Migration 002 grants explicitly (`GRANT … TO service_role` on every `fleet_*` table and sequence, because 001's grants don't cover later objects) and is re-runnable using guarded `DO` blocks / `DROP … IF EXISTS` for policies, constraints and functions. **Invariant helper:** `fleet_check_invariants()` verifies `reserved_kg = Σ active assignment reserved_kg` per truck and the CHECK bounds; tests call it after every operation.

Key constraints: `CHECK (current_load_kg >= 0 AND reserved_kg >= 0 AND current_load_kg + reserved_kg <= max_capacity_kg)`; the partial unique index `(source_type, source_id) WHERE status <> 'COLLECTED'` on requests (the plain UNIQUE in the first draft was superseded by review #7); **partial unique index** `fleet_assignments(request_id) WHERE status IN ('ASSIGNED','ACCEPTED','EN_ROUTE','ARRIVED')`; CHECKs on every status/enum column; coordinate range CHECKs; indexes on `(truck_id, status)`, `(status)`, and `fleet_truck_locations(truck_id, recorded_at desc)`. RLS: enabled on all `fleet_*` tables with **no** policies for `anon/authenticated` (service role only), mirroring Member 3's "browser reads nothing directly" stance **[VERIFIED pattern in 001]**. SQL functions are `revoke … from public, anon, authenticated; grant execute … to service_role`.

**Audit/history:** no new audit table. State changes are written to the existing `audit_logs` *inside the same SQL function/transaction* (`entity_type='collection_request'`, `entity_id=<request uuid>`, `details` carries `assignment_id`, `from`, `to`, `actor_kind`, `truck_code`, `kg`). One query yields the full per-request timeline including reassignments (`supersedes_assignment_id` links the chain).

## 7. State machines [PROPOSED]

**Collection request**
```mermaid
stateDiagram-v2
  [*] --> OPEN: created
  OPEN --> PENDING_APPROVAL: recommendation found
  OPEN --> NO_TRUCK_AVAILABLE: no eligible truck
  NO_TRUCK_AVAILABLE --> PENDING_APPROVAL: refresh finds a truck
  PENDING_APPROVAL --> NO_TRUCK_AVAILABLE: refresh finds none
  PENDING_APPROVAL --> ASSIGNED: approve (reserves capacity)
  ASSIGNED --> IN_PROGRESS: assignment EN_ROUTE
  ASSIGNED --> OPEN: assignment cancelled / declined
  IN_PROGRESS --> OPEN: assignment cancelled
  IN_PROGRESS --> COLLECTED: assignment COMPLETED
  ASSIGNED --> CANCELLED: source cancels via key (active assignment cancelled, reservation released)
  IN_PROGRESS --> CANCELLED: source cancels via key
  COLLECTED --> OPEN: never (SMART_BIN repeat creates a NEW request)
  OPEN --> CANCELLED: source cancel
  PENDING_APPROVAL --> CANCELLED: staff / source cancel
  NO_TRUCK_AVAILABLE --> CANCELLED
  CANCELLED --> OPEN: repeat POST by same source (re-open)
  COLLECTED --> [*]
```
**Assignment**
```mermaid
stateDiagram-v2
  [*] --> ASSIGNED: approve (reservation made)
  ASSIGNED --> ACCEPTED: driver accepts
  ASSIGNED --> DECLINED: driver declines (reservation released)
  ACCEPTED --> EN_ROUTE: driver starts
  ASSIGNED --> EN_ROUTE: driver starts (accept implied)
  EN_ROUTE --> ARRIVED
  ARRIVED --> COMPLETED: reservation -> load
  ASSIGNED --> CANCELLED: staff (reservation released)
  ACCEPTED --> CANCELLED
  EN_ROUTE --> CANCELLED
  ARRIVED --> CANCELLED
  COMPLETED --> [*]
  CANCELLED --> [*]
  DECLINED --> [*]
```
All transitions are validated in a single SQL table-driven check; illegal moves return `409 INVALID_TRANSITION`. Terminal states are immutable. Callback to Member 3: `IN_PROGRESS` when request enters `IN_PROGRESS`, `COLLECTED` on completion (idempotent on their side **[VERIFIED]**).

## 8. Capacity reservation — transaction design [PROPOSED]

**Why SQL functions:** `supabase-py` issues one HTTP call per statement; there is no client-side transaction. A PostgREST `rpc()` call executes the function in **one transaction**. So approve, transition, cancel, complete, GPS-record and load-adjust are `plpgsql` functions returning `jsonb {ok, code, ...}` (business failures are returned, not raised, so the API maps them to precise `409` codes).

**Function rules (from QA review):** (a) every function is `SECURITY INVOKER` with a fixed `search_path`; EXECUTE is revoked from `public, anon, authenticated` using the exact signature and a test asserts `has_function_privilege('authenticated', …)` is false for every `fleet_%` function; signature changes use `DROP FUNCTION IF EXISTS <old signature>` first (no stray overloads); no function is marked STABLE. (b) **All validation happens before the first write**; every `ok:false` path therefore changes nothing, and tests assert that. (c) Python never updates request status, snapshot, `reserved_kg` or `current_load_kg` with plain statements — only through rpc (`fleet_create_request`, `fleet_save_recommendation` with a status guard, `fleet_approve_assignment`, `fleet_transition_assignment`, `fleet_cancel`, `fleet_complete`, `fleet_create_assistance`, `fleet_adjust_load`, `fleet_set_truck_status`, `fleet_record_gps`). (d) `fleet_create_request` is `INSERT … ON CONFLICT … DO NOTHING RETURNING` + re-read, with a conditional re-open of `CANCELLED`.

**Lock ordering (prevents deadlock):** every function first reads the ids it needs *without* locking, then locks **requests in ascending id order, then trucks in ascending id order, then assignments**, then re-verifies the set it read (retry if it changed). Entry points: approve (request, truck) · driver transition / cancel by assignment id (resolve request+truck ids, then lock in order) · `fleet_set_truck_status(cancel_assignments)` (resolve all affected requests, lock sorted, then the truck) · simulator tick / demo reset (trucks in id order). A `40P01` or `40001` is retried once, then returned as `409 TRY_AGAIN`.

Approve (illustrative):
```sql
create function fleet_approve_assignment(p_request uuid, p_truck uuid, p_actor uuid,
    p_actor_kind text, p_asserted_by text, p_gps_stale_s int, p_max_active int) returns jsonb ...
-- 1  SELECT ... FROM fleet_collection_requests WHERE id = p_request FOR UPDATE      (serialises per request)
-- 2  existing active assignment? same truck -> return {ok:true, replay:true}; other truck -> ALREADY_ASSIGNED
-- 3  request.status must be PENDING_APPROVAL else REQUEST_NOT_APPROVABLE
-- 4  SELECT ... FROM fleet_trucks WHERE id = p_truck FOR UPDATE                     (serialises per truck)
-- 5  re-validate hard rules E1,E2,E4,E5,E6 against the locked row (status, GPS age, count, waste type, driver)
-- 6  UPDATE fleet_trucks SET reserved_kg = reserved_kg + r.estimated_kg
--      WHERE id = p_truck AND max_capacity_kg - current_load_kg - reserved_kg >= r.estimated_kg;
--    NOT FOUND -> {ok:false, code:'INSUFFICIENT_CAPACITY', available_kg:...}
-- 7  INSERT fleet_assignments (... reserved_kg = r.estimated_kg ...)   -- partial unique index = 2nd backstop
-- 8  UPDATE request SET status='ASSIGNED'; INSERT audit_logs; RETURN {ok:true, assignment:{...}}
```
Layers of protection against over-reservation: (1) row locks serialise competing approvals; (2) the conditional `UPDATE … WHERE available ≥ kg` re-checks arithmetic atomically; (3) the table CHECK constraint makes a violation impossible even if a function is later edited wrongly; (4) the partial unique index prevents two active assignments for one request.

- **Transition** (`fleet_transition_assignment`): locks request → truck → assignment; table-driven legal moves; `ACCEPT/EN_ROUTE/ARRIVE` just stamp status and mirror onto the request; driver ownership is checked against `trucks.driver_id` in the function (not only in Python).
- **Cancel / decline:** `reserved_kg = reserved_kg − a.reserved_kg` guarded by `a.status` being active (so a second call is a no-op returning the current state) → no double release. Request returns to `OPEN`; a new recommendation is computed by the API afterwards.
- **Complete(actual_kg, leftover_kg):** `new_reserved = reserved − a.reserved_kg`; `new_load = load + actual_kg`; if `new_load + new_reserved > max` → `{ok:false, code:'LOAD_EXCEEDS_CAPACITY', max_actual_kg:…}` and **nothing changes**. Otherwise update truck, mark assignment `COMPLETED`, request `COLLECTED`; if `leftover_kg > 0` insert a linked `DRIVER_ASSISTANCE` request (`parent_request_id`) in the same transaction. Actual < estimate simply loads less; actual > estimate is allowed up to the free headroom, never beyond.
- **Adjust load / unload** (`fleet_adjust_load`): sets new load subject to `0 ≤ load` and `load + reserved ≤ max`; audited with reason.
- **Record GPS** (`fleet_record_gps`): `UPDATE … WHERE last_gps_at IS NULL OR last_gps_at < p_ts` → returns `accepted:false, reason:'OUT_OF_ORDER'` when ignored; history row inserted only when accepted.
- **Set truck status:** refuses to leave `ACTIVE` with active assignments unless told to cancel them (BR-14); cancellations happen in the same transaction.

**Concurrency and testing honesty:** Member 3's PGlite harness is single-connection, so it **cannot** prove true parallel races. Plan: (a) test every function sequentially including the "second caller sees the first caller's effect" cases; (b) test that the CHECK constraint rejects a direct bad `UPDATE`; (c) test idempotent replay; (d) in Phase 7, run a real parallel check (two `psql`/`httpx` clients) against a throwaway local Postgres or the shared Supabase if available — reported as manual verification, not automated, unless a Postgres container is available. Correctness of the parallel case rests on standard row-lock semantics plus the constraint. **Also not covered by PGlite or `fake_supabase`:** the Python → `db.rpc()` → PostgREST → plpgsql path (argument names, jsonb→HTTP mapping, `PGRST202` until `notify pgrst, 'reload schema'` after a hand-applied migration), Supabase's default EXECUTE privileges on functions, and callback self-HTTP on Render (`$PORT`). Phase 2 adds a static test comparing rpc names/argument names in the SQL with the Python wrappers plus a fake `rpc` for API tests; the real path stays *unverified* until Phase 6/7 and will be reported as such. The fleet PGlite test emulates default function privileges (`alter default privileges … grant execute … to anon, authenticated`) and asserts the `fleet_%` revokes still hold.

## 9. Recommendation pipeline [PROPOSED]
1. Load request + all trucks with derived facts (active assignment count, GPS age) in one query; no capacity change.
2. **Eligibility** (pure function, per truck → list of failing reasons, each `{code, message}`): E1–E7 from PRD BR-05. Rejected trucks are returned with *all* failing reasons, e.g. `INSUFFICIENT_CAPACITY: needs 180 kg, only 50 kg free (500 − 450 load − 0 reserved)`.
3. **Routing**: one batched ETA computation for all eligible trucks (see §11); all-or-nothing method.
4. **Ranking** (pure): `score = eta_min + active_assignments × W(priority) + (2 if available_after < 10 % max)`; sort by `(round(score,2), truck_code)`.
5. Persist the snapshot **through `fleet_save_recommendation`** (status-guarded; 0 rows updated ⇒ the request moved on, return current state, never overwrite). It sets `recommendation` jsonb, `recommended_truck_id`, `recommended_at`; `quoted_truck_id`/`recommendation_version` change only when the response goes to a key caller. Status becomes `PENDING_APPROVAL` / `NO_TRUCK_AVAILABLE`. Response includes `routing_method` and generation time; approval always revalidates against live data, so a stale snapshot cannot cause an over-reservation, only a `409`.
6. Reasons are generated from structured codes (templated sentences), never from free-form model output.

## 10. Worked example (demo dataset) — computed, not asserted
Haversine from request (12.9784, 77.6408), road factor 1.4, 20 km/h average urban speed (all **[PROPOSED]** constants):

| Truck | Straight km | ×1.4 road km | ETA min | Available | Eligible? |
|---|---|---|---|---|---|
| TR-001 | 0.724 | 1.014 | 3.04 | 50 kg | **No** — 50 < 180 (INSUFFICIENT_CAPACITY). Closest truck, still excluded. |
| TR-002 | 0.773 | 1.082 | 3.25 | 200 kg | Yes |
| TR-003 | 1.959 | 2.743 | 8.23 | 350 kg | Yes |

Priority MEDIUM → W = 3 min per active assignment; each of TR-002/TR-003 has 1 active assignment.
- TR-002: 3.25 + 3.00 + tight-fit penalty (available_after = 20 kg = 4 % of 500 → +2.00) = **8.25**
- TR-003: 8.23 + 3.00 + 0 (available_after = 170 kg = 34 %) = **11.23**

→ ranking: **TR-002 (8.25), TR-003 (11.23)**; TR-001 excluded. TR-002 wins on travel time; had capacity headroom been the dominant term TR-003 would have won — which is why travel time dominates by design. Numbers were produced with a throwaway calculation during Phase 0; the Phase 3 unit test will pin them. After approval TR-002 reserved = 280, available = 20.

Edge cases handled: all trucks ineligible → `recommended_truck: null` (HTTP 200); request larger than any truck's *maximum* → reason `EXCEEDS_MAX_CAPACITY` and a hint to split (staff create two requests — P0 manual); missing/zero estimate → category default; exactly equal scores → truck code; GPS exactly at threshold → fresh (`≤`).

## 11. Routing fallback strategy [PROPOSED]
```
RoutingService.estimate_many(origins, destination) -> {method, per_truck:{distance_km, duration_min}, fallback_reason?}
```
- **Default (P0):** Haversine × 1.4 at 20 km/h, `method = STRAIGHT_LINE_ESTIMATE`. Always available, deterministic.
- **P1:** if `OSRM_BASE_URL` set, one `/table` request for all candidates with a hard total timeout (default 2 s, 1 retry max). `method = ROAD_OSRM`.
- **All-or-nothing:** if OSRM fails, times out, returns partial data, or any candidate lacks a route, **every** candidate uses Haversine so scores stay comparable; response carries `routing_method` and `routing_fallback_reason`. UI shows "straight-line estimate" vs "road estimate" badges.
- Short in-memory cache (60 s, keyed by rounded coordinates). The public OSRM demo server is for light demo use only; a self-hosted URL is configurable. No API key stored in git.

## 12. Authentication & authorization [PROPOSED]
- **Humans:** reuse `app.auth.get_current_user` (Supabase JWT → `profiles.role`). Dashboard: `admin`. Driver portal: `driver` via `require_driver` in `app/fleet/deps.py`. An `admin` is not automatically a driver.
- **Machines:** `X-Integration-Key` compared with `hmac.compare_digest`. **Empty/unset keys are skipped; if no key is configured the route returns `503`** (an empty header must never match an empty setting; tested). Keys are **scoped**: Member 3's existing `DISPATCH_API_KEY` → source `CITIZEN_COMPLAINT` only (create/read/approve/cancel of those requests); `FLEET_MEMBER1_KEY` → `SMART_BIN` only; `FLEET_GPS_KEY` → location ingest only, bound to the trucks it is configured for. Lists/reads via a key are filtered to its source. Outgoing callback uses their `INTEGRATION_API_KEY`.
- **Approve** accepts *either* an admin JWT (my dashboard) or the source key (Member 3's proxied approval). **First approval of a `CITIZEN_COMPLAINT` request must use the key; JWT approval is allowed only as re-approval after a cancelled/declined assignment** (server-side check, `403 APPROVAL_VIA_SOURCE_REQUIRED`). With the key, identity is only *caller-asserted* (`approved_by`), recorded as `approved_by_kind=INTEGRATION`. A body-less approve reserves `quoted_truck_id` (the truck last returned to a key caller) and fails `409` if that truck is no longer eligible — it never substitutes another.
- **Object-level rules:** driver endpoints resolve assignments through `trucks.driver_id = current_user.id`; mismatch → `404` (same "not found or not yours" convention as Member 3). Driver GPS posts are accepted only for the driver's own truck.
- Responses to drivers use dedicated models that exclude request internals (callbacks, recommendations of other trucks, other trucks' data).
- Service-role key stays server-side; no new secrets in git; `.env.example` gets placeholders only.

## 13. Risks and mitigations
| # | Risk | Mitigation |
|---|---|---|
| R1 | No client-side transactions in supabase-py | plpgsql functions via `rpc` + CHECK + unique index (§8) |
| R2 | Concurrency not provable in PGlite | Sequential + constraint tests; documented manual parallel check; do not claim automated race coverage |
| R3 | Eligibility rules duplicated in SQL and Python | Only the five hard rules are duplicated; shared test vectors run against both; Python ranks, SQL only revalidates |
| R4 | Member 3's client maps any non-2xx to 502 and never re-asks once `assigned_truck_info` is set **[VERIFIED]**, so an approve `409` strands the complaint | **Required M3-R1** (clear stored truck / re-recommend action, show `detail`). Never silently swap trucks |
| R5 | **Status-sync:** their complaint must be `ASSIGNED` (set by *their* approve flow) before my `IN_PROGRESS` callback is legal; their `ASSIGNED→ASSIGNED` is illegal so they cannot re-approve **[VERIFIED]** | First approval via source key only; admin-JWT re-approval allowed after a cancelled/declined assignment; enforced server-side (BR-15); ask Member 3 to also accept `ASSIGNED` in the callback (additive). Callback failures never roll back my state |
| R6 | Reject/duplicate of a dispatched complaint (or an approve whose response Member 3 loses) leaves a truck dispatched while their complaint is VERIFIED/REJECTED | **Required M3-R3** (call `/cancel`); my dashboard alerts on callback `409` and offers "cancel assignment" |
| R15 | Callback outbox races (lost COLLECTED, stale IN_PROGRESS, retry inside GET) | `callback_pending` set inside the transition's SQL; compare-and-clear; send latest state only; retry via explicit endpoint / background task, never inside GET |
| R16 | Callback schema is `extra="forbid"`, `notes ≤ 1000`, note text reaches citizens | Frozen schema; templated notes; no raw driver text |
| R17 | Function/EXECUTE privilege leaks via PostgREST rpc; default privileges | INVOKER + revoke exact signatures + privilege test (§8) |
| R18 | Python→rpc→plpgsql is unverified by any automated test until a real PostgREST exists | Static rpc-contract test + fake rpc in Phase 2; real path verified in Phase 6/7 and reported as such |
| R19 | Demo reset reusing DR ids | Reset never touches the sequence |
| R20 | Deadlocks / retries | Lock-order rule + retry-once (§8) |
| R7 | Member 1 module/contract does not exist | Same endpoint with `source: SMART_BIN`; mock caller script; no code dependency |
| R8 | No shared Supabase project / migration 001 never run on real Supabase | Phase 1–5 work against PGlite and a local test double; real-DB verification is a Phase 6 gate and a blocker for it only |
| R9 | Demo breaks as GPS goes stale after 120 s | Simulator heartbeat + "freeze GPS" toggle; reset endpoint (DEMO_MODE only) |
| R10 | Render free-tier sleeps; background simulator unreliable | Simulation driven by an admin-initiated tick endpoint / CLI script, not an in-process scheduler |
| R11 | Merge conflicts in `App.jsx`/`Layout.jsx` | Edit late, minimal, announced; keep my routes in a single exported fragment |
| R12 | Member 3's branch may change under me | Merge `origin/rach-m3` once at Phase 1 start, pin the commit in `IMPLEMENTATION_PLAN`, re-sync before Phase 6 |
| R13 | Data-leak: incidents/PII reaching drivers | I never receive them (no field for it); incident categories rejected; driver response models are allow-lists |
| R14 | Scope vs. 18 h | P1 items only after each phase gate; cut order: analytics → phone GPS → OSRM → polish |

## 14. Architectural decisions and trade-offs
| ADR | Decision | Alternatives rejected | Trade-off |
|---|---|---|---|
| 1 | In-app module under `app/fleet/` | Separate FastAPI service | Fewer deployables and shared auth; coupling accepted, bounded by directory ownership |
| 2 | Transactions via plpgsql + `rpc` | Optimistic version columns with retries from Python; add psycopg/SQLAlchemy | Rules partly live in SQL (harder to unit-test, mitigated by PGlite tests) but atomic with zero new dependencies |
| 3 | Freeze Member 3's contract, additive-only | New `/v1` namespace | Their paths are hard-coded; "versioning" = additive fields + new endpoints |
| 4 | Recommendation stored as a snapshot, never reserves | Reserve on recommend with timeout | Simpler; staleness handled by revalidation at approval |
| 5 | Additional collection = new linked request | Mutate/steal from existing assignment | Preserves commitments and audit; slightly more rows |
| 6 | Derived activity state, stored operational status | Store everything | No drift |
| 7 | Travel-time-dominant score | Weighted multi-factor with tunable weights | Predictable, explainable, easy to test; less "optimal" |
| 8 | Polling (5 s / 10 s) | WebSockets, Supabase Realtime | Simplest, robust on free hosting; ≤10 s latency accepted |
| 9 | Reuse `audit_logs` | New history table | One timeline, no duplicate pattern; free-form `details` need disciplined shape |
| 10 | Stay JS/JSX, `node --test` | TS + Vitest | Consistency with the codebase; fewer compile-time guarantees (offset by Pydantic and JSDoc) |
| 11 | Haversine default, OSRM optional | OSRM required | Always works offline; ETA is approximate, clearly labelled |
| 12 | Browser never reads `fleet_*` directly (RLS on, no policies) | Supabase Realtime from browser | Matches Member 3's security model; costs polling |

## Phase 2 amendments (2026-12-19)
- RPC names as built: `fleet_cancel` → `fleet_cancel_assignment` + `fleet_cancel_request`; `fleet_complete` → `fleet_complete_assignment`; `fleet_set_truck_status` → `fleet_update_truck` (allow-listed changes). Signatures: RUNBOOK.md.
- §7/§8 step 3: `fleet_approve_assignment` accepts requests in `OPEN`, `PENDING_APPROVAL` or `NO_TRUCK_AVAILABLE` when a truck is named explicitly, because the recommendation engine arrives in Phase 3. It always revalidates eligibility and capacity under locks and never trusts a recommendation.
- `fleet_create_request` interim behaviour: new requests are `OPEN` with no recommendation.
