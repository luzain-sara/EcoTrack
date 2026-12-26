# Phase 6D.0 — hosted integration readiness

Audit date: 2026-12-23. **Preparation complete; deployment remains blocked.** Only this report was created, left unstaged. No application, migration, environment, credential or teammate implementation was changed. No hosted write, login/session creation, mutating RPC, fixture, migration, seed, commit, push or merge was executed.

## 1. Repository baseline and evidence boundaries

- `feature/truck-dispatch`, HEAD `58db93788edf94ba71f8b20af0606bc3ca8548ff`.
- Working tree and index were clean at entry; MERGE_HEAD absent. Recovery branches/checkpoint preserved.
- `origin/feature/truck-dispatch` and live `git ls-remote origin refs/heads/feature/truck-dispatch` both equal that HEAD. No fetch or ref changes were needed.
- Read scoped CLAUDE, RUNBOOK, API_CONTRACT, INTEGRATION_HANDOFF, IMPLEMENTATION_PLAN and CONTINUATION_REPORT. This report is the sole Phase 6D.0 progress record; their files were not edited under this task's report-only scope.
- Existing 58db937 regression/concurrency results remain the earlier verified baseline, **not rerun this phase**. No tests were necessary for this documentation-only audit. Hosted observations below were actually executed through authenticated GETs, not inferred from past reports.
- Initial sandbox network requests failed; explicitly authorized read-only requests succeeded outside that restriction. No SQL connector/direct database credential is available in the existing configuration. No connector installation or broader database access was attempted.

## 2. Hosted read-only findings

Target: configured `https://urhrlenxavrdiwkkrecv.supabase.co`, matching the supplied EcoTrack project reference and frontend Supabase URL. Auth settings GET with the frontend public key returned 200, verifying it is usable for this project's Auth endpoint. A project display name is not exposed through this access; the project reference is the verified identity.

Executed only GETs: service-role PostgREST OpenAPI; paginated `fleet_trucks`, `fleet_collection_requests`, `fleet_assignments`; smart-bin relation probes; driver `profiles` and Auth admin user reads; migration-ledger schema request; anonymous metadata/protected-table denial checks; public Auth settings. No RPC was invoked, including the read-only invariant checker (its declaration is VOLATILE, so SQL-editor SELECT is preferable here). No credentials/user tokens/passwords were printed. Redirects were disabled on credentialed requests.

| Check | Actual observation | Interpretation |
|---|---|---|
| Fleet tables | 6 trucks, 4 collection requests, 3 assignments, read to empty pages | Existing seed + dedicated DM fleet |
| Capacity | All six nonnegative and load + reserved <= maximum; reservation sums match all active assignments | No observed violations in the REST snapshot; SQL snapshot confirmation still pending |
| Active assignments | Two ASSIGNED, one COMPLETED; no request with multiple active assignments | Matches seed history |
| Truck code preflight | All six pass `^[A-Z0-9][A-Z0-9-]{1,19}$` | No observed 007 code blocker |
| SMART_BIN identities | Four rows, all legacy non-cycle references; no duplicate source/reference group | Existing rows lack protected cycle identities; do not rewrite them |
| Follow-up graph | All four parent_request_id null | Zero descendants, orphans, loops or excessive depth in the fetched graph |
| 005 marker | complaints exposes dispatch_request_id, none of the five 005 fields | 005 not visible in current API schema |
| 006/007 markers | fleet_cancel_request_guarded and fleet_callback_requeue absent | Guard/recovery RPCs not visible |
| 008/009 markers | smart_bins and smart_bin_collection_cycles GET 404, absent from metadata | Smart-bin schema not visible |
| 010 marker | Same request/assistance signatures exist before and after 010 | REST cannot determine 010 installation; catalog SQL required |
| Migration ledger | Accept-Profile supabase_migrations returned 406 | Ledger not exposed; actual ledger/application history unverified |
| Browser access | Public-key GET of fleet_trucks and REST metadata returned 401 | Observed anonymous denial; does not prove authenticated grants or trigger permissions |
| Auth confirmation | public settings reports mailer_autoconfirm=true | Demo email confirmation still disabled; retain post-demo restoration task |

**Migration conclusion:** visible objects are consistent with the previously reported 001–004 deployment and absent 005–009. This is evidence about exposed schema, not a claim that the migration ledger was checked. Confirm 010's index/function bodies, all grants and authentication trigger through section 4 before approving deployment. No hosted-data condition currently observed blocks 005–010, but catalog/preflight checks are incomplete and 011 is provisional.

Existing SMART_BIN rows:

| Request | Bin/source_id | Reference | Status | kg |
|---|---|---|---|---|
| DR-4001 | DEMO-BIN-IND-01 | DEMO-BIN-IND-01 | COLLECTED | 120 |
| DR-4002 | DEMO-BIN-ULS-01 | DEMO-BIN-ULS-01 | ASSIGNED | 100 |
| DR-4003 | DEMO-BIN-DOM-01 | DEMO-BIN-DOM-01 | ASSIGNED | 50 |
| DR-4004 | DEMO-BIN-IND-02 | DEMO-BIN-IND-02 | OPEN | 180 |

Do not use, cancel or clean these seed rows in rehearsal. Existing active legacy cycles can block a keyed request for the *same* bin after 010; use approved dedicated physical/demo bin IDs instead. Legacy data cannot acquire replay guarantees retroactively without a separately reviewed data plan.

### Hosted RPC signature audit

15 of the 17 Python wrapper signatures are present with matching argument-name sets; no mismatch. Missing: fleet_cancel_request_guarded (006) and fleet_callback_requeue (007). OpenAPI exposes parameter types, but cannot establish function bodies/lock order/grants. The complete catalog signature check is in section 4. No functions were called merely to probe their existence.

## 3. Migration readiness and deployment checklist

**No application authorization is granted by this checklist.** Intended order remains **006 → 007 → 005 → 008 → 009 → 010 → provisional 011**. Existing 001–004 and seed must not be reapplied. Freeze the exact reviewed teammate hashes/file contents before a later authorization.

All filenames below are under `supabase/migrations/`:

| Migration/file | Dependencies | Preconditions and changes | Verification / stop condition |
|---|---|---|---|
| 006_member2_cancel_guard.sql | 001–003; independent of 004/005 | Adds guarded source cancellation RPC; request-chain locks before reading assignment. Inputs/capacity behavior preserved | Q2/Q4: exact 5-arg signature, backend-only execute. Stop if absent/multiple/wrong signature, body lacks EN_ROUTE/ARRIVED refusal, or privileges exposed |
| 007_member2_quote_guard_and_callback_recovery.sql | 001–004 | All codes must pass new format (observed six pass); adds quote invalidation trigger, truck CHECK, requeue RPC, replaces quoted approval | Q2/Q4/Q7: trigger enabled, format constraint validated, requeue signature and source-key guard. Stop on incompatible codes, locks/timeouts, missing objects or grants. Reapplying 004 later would restore old approval; do not do so |
| 005_member3_dispatch_sync.sql | 001 complaints; independent of fleet | Adds five complaint dispatch/cancellation columns, five CHECKs and pending index; no new RPC/grants | Q1/Q6: fields, constraints, index; run violation query after columns exist. Stop on malformed preexisting partial schema or nonzero invalid data |
| 008_member1_smart_bins.sql | 001 profiles + set_updated_at | Four new backend-only tables: registry/devices/readings/alerts; indexes, RLS and triggers | Q1/Q4/Q7: four relations, no browser access, service_role CRUD, RLS true. Stop if any incompatible preexisting object or unexpected grant |
| 009_member1_smart_bin_dispatch.sql | 008 | Six registry threshold/timestamp fields; persistent cycle table, one-open/per-number/fleet-ID indexes and immutable cycle guard | Q1/Q4/Q8: thresholds valid, cycle indexes/trigger present, no duplicate open cycle/number/fleet ID. Stop on nonzero duplicate or inconsistent lifecycle data |
| 010_member2_smart_bin_request_identity.sql | 001–003; use reviewed full chain | Swaps live source-key index; replaces request creation + assistance locking; same signatures; privilege sweep. Preconditions P1–P12 in MIGRATION_010_PROPOSAL plus Q2–Q5 | Q2/Q4/Q5/Q7: exact new predicate, keyed replay/ambiguity/follow-up/advisory logic, assistance request→truck→assignment locks. Stop on ambiguous identities, malformed/deep graph, dirty invariants, privilege drift or lock_timeout. Own BEGIN/COMMIT must stay intact |
| 011_member1_smart_bin_follow_up_and_official_quantity.sql | 009; independent of fleet 010 | **Not present on this branch.** Prior cbdbdf9 copy adds five columns (despite stale header count), two cross-field checks and replaces cycle guard to freeze attribution. Await owner-finalized copy | Q8 before/after: preexisting OFFICIAL rows lack new timestamp and would fail. Require zero such rows or owner-reviewed attribution plan; verify updated migration and tests. **Do not approve from old report alone** |

### Operational sequence and safe stop/recovery

1. Obtain teammate checkpoints and separate approval to integrate; verify corrected four blocker areas. Run combined local regressions and 010 private concurrency again. Review any changed 011 before its use.
2. Obtain exact hosted migration authorization, maintenance window and recoverable database backup/export/snapshot arrangements; verify project reference in SQL editor and capture Q1–Q8 results. Stop API writers: backend(s), sender/retry workers, GPS simulator and physical telemetry; pause device sending. Branch isolation does not isolate this database.
3. Confirm applied history/catalog; run only genuinely pending files. For files without explicit transactions (005–009/011), later approved runner should execute each whole file atomically in its own transaction with a short lock timeout. Do not split drop/create/function/grant steps across autocommit statements. 010 supplies its own transaction: execute whole file, no extra nested BEGIN/COMMIT. A partial earlier attempt requires catalog review before retry.
4. After each file, verify that row counts/data are preserved and run its listed SELECT checks and Q4 grants. Capture file hash/checkpoint, time, outcome and actual application method; do not assume SQL Editor usage updates Supabase CLI's migration ledger. Do not manually alter that ledger without a separate migration-management decision.
5. On any error: stop the sequence and keep services/URLs disabled. Roll back only the currently failed/uncommitted transaction in that same session; inspect which objects committed. Preserve successful prior migrations and evidence. Do not restore old 003/004 bodies, drop tables/indexes, delete history, rerun seeds or blanket-reapply migrations to recover. Prepare a scoped reviewed forward fix or operator-approved restore. 010's explicit transaction rolls back index/function changes together on failure; verify this before retry.
6. After all approved files, rerun invariants and grants/catalog checks, confirm schema cache refresh (files include NOTIFY except reviewed old 011); any additional NOTIFY is a separately approved deployment action. Recheck REST metadata before backend restart. Do not enable integration URLs until the subsequent scoped fixture verification passes. Never proceed past provisional 011 without its review.

## 4. Exact manual verification SQL (read-only; NOT executed here)

Run in the SQL editor for project urhrlenxavrdiwkkrecv. These queries do not apply migrations or call mutating functions. Common queries Q1–Q5 work on the existing fleet baseline. Q6–Q8 explicitly require the named relations/columns first. Use a fresh SQL editor transaction; do not wrap a migration execution in this read-only transaction.

```sql
BEGIN READ ONLY;
SET LOCAL statement_timeout = '15s';

-- Q1: catalog state, not proof of file application history.
SELECT current_database(), current_user, current_timestamp;
SELECT table_schema, table_name FROM information_schema.tables
 WHERE table_schema IN ('public','supabase_migrations')
 ORDER BY table_schema, table_name;
SELECT to_regclass('supabase_migrations.schema_migrations') AS migration_ledger;
SELECT table_name, column_name, data_type, column_default
 FROM information_schema.columns
 WHERE table_schema='public' AND
 (table_name IN ('complaints','smart_bins','smart_bin_collection_cycles')
  OR table_name LIKE 'fleet\_%') ORDER BY table_name, ordinal_position;

-- Q2: exact overloads, argument types/order and current bodies (005–010 state).
SELECT p.oid::regprocedure AS signature, pg_get_function_arguments(p.oid) AS arguments,
       p.provolatile, p.prosecdef, p.proconfig,
       pg_get_functiondef(p.oid) AS definition
 FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
 WHERE n.nspname='public' AND p.proname IN (
 'fleet_create_request','fleet_create_assistance','fleet_approve_quoted',
 'fleet_cancel_request_guarded','fleet_callback_requeue','smart_bin_cycle_guard')
 ORDER BY p.proname, p.oid;
SELECT indexname,indexdef FROM pg_indexes WHERE schemaname='public'
 AND (tablename LIKE 'fleet\_%' OR tablename LIKE 'smart_bin%'
      OR indexname='complaints_dispatch_cancel_pending_idx') ORDER BY tablename,indexname;

-- Q3: single SQL snapshot for ALL fleet capacity/assignment invariants (empty = healthy).
SELECT * FROM public.fleet_check_invariants();
SELECT truck_code FROM public.fleet_trucks
 WHERE current_load_kg < 0 OR reserved_kg < 0
 OR current_load_kg + reserved_kg > max_capacity_kg;
SELECT truck_code FROM public.fleet_trucks
 WHERE truck_code !~ '^[A-Z0-9][A-Z0-9-]{1,19}$';
SELECT t.truck_code,t.status,t.max_capacity_kg,t.current_load_kg,t.reserved_kg,
       p.role AS driver_role,(t.driver_id IS NOT NULL) AS driver_linked,
       t.last_gps_at, current_timestamp-t.last_gps_at AS gps_age
 FROM public.fleet_trucks t LEFT JOIN public.profiles p ON p.id=t.driver_id
 ORDER BY t.truck_code;

-- Q4a: every fleet RPC must be unavailable to browser roles and executable by service_role.
-- has_function_privilege includes inherited PUBLIC grants. Expect false,false,true.
SELECT p.oid::regprocedure AS signature,
 has_function_privilege('anon',p.oid,'EXECUTE') AS anon_exec,
 has_function_privilege('authenticated',p.oid,'EXECUTE') AS authenticated_exec,
 has_function_privilege('service_role',p.oid,'EXECUTE') AS service_exec,
 p.prosecdef,p.proconfig
 FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
 WHERE n.nspname='public' AND p.proname LIKE 'fleet\_%' ORDER BY 1;

-- Q4b: trigger privilege/configuration. Browser execute on handle_new_user must be false.
-- Trigger functions cannot be safely probed by calling an RPC; inspect catalogs instead.
SELECT p.oid::regprocedure AS signature,pg_get_userbyid(p.proowner) AS owner,
 p.prosecdef,p.proconfig,
 has_function_privilege('anon',p.oid,'EXECUTE') AS anon_exec,
 has_function_privilege('authenticated',p.oid,'EXECUTE') AS authenticated_exec,
 pg_get_functiondef(p.oid) AS definition
 FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
 WHERE n.nspname='public' AND p.proname IN ('handle_new_user','smart_bin_cycle_guard');
SELECT t.tgname,t.tgenabled,pg_get_triggerdef(t.oid)
 FROM pg_trigger t WHERE t.tgrelid='auth.users'::regclass AND NOT t.tgisinternal;

-- Q4c: RLS and effective table grants. Fleet/smart-bin browser CRUD all false;
-- service_role CRUD all true. Profiles intentionally has separate authenticated SELECT.
SELECT c.relname,c.relrowsecurity,
 has_table_privilege('anon',c.oid,'SELECT,INSERT,UPDATE,DELETE') AS anon_any,
 has_table_privilege('authenticated',c.oid,'SELECT,INSERT,UPDATE,DELETE') AS authenticated_any,
 has_table_privilege('service_role',c.oid,'SELECT') AS service_select,
 has_table_privilege('service_role',c.oid,'INSERT') AS service_insert,
 has_table_privilege('service_role',c.oid,'UPDATE') AS service_update,
 has_table_privilege('service_role',c.oid,'DELETE') AS service_delete
 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
 WHERE n.nspname='public' AND c.relkind='r'
 AND (c.relname LIKE 'fleet\_%' OR c.relname LIKE 'smart_bin%') ORDER BY 1;
SELECT has_sequence_privilege('anon','public.fleet_request_seq','USAGE') AS anon_usage,
 has_sequence_privilege('authenticated','public.fleet_request_seq','USAGE') AS authenticated_usage,
 has_sequence_privilege('service_role','public.fleet_request_seq','USAGE') AS service_usage;

-- Q5: 010 data preflight. All anomaly queries below expect zero rows.
SELECT source_type,source_id,count(*) FROM public.fleet_collection_requests
 WHERE status <> 'COLLECTED' AND NOT(source_type='SMART_BIN' AND status='CANCELLED')
 GROUP BY 1,2 HAVING count(*)>1;
SELECT source_id,reference,count(*) FROM public.fleet_collection_requests
 WHERE source_type='SMART_BIN' AND reference IS NOT NULL
 AND left(reference,char_length(source_id)+2)=source_id||'-C'
 AND substr(reference,char_length(source_id)+3) ~ '^[0-9]{1,9}$'
 GROUP BY 1,2 HAVING count(*)>1;
SELECT c.public_id FROM public.fleet_collection_requests c
 WHERE c.parent_request_id IS NOT NULL AND NOT EXISTS
 (SELECT 1 FROM public.fleet_collection_requests p WHERE p.id=c.parent_request_id);
WITH RECURSIVE d(start_id,id,parent_request_id,depth,path,bad) AS (
 SELECT id,id,parent_request_id,0,ARRAY[id],false FROM public.fleet_collection_requests
 UNION ALL
 SELECT d.start_id,p.id,p.parent_request_id,d.depth+1,d.path||p.id,p.id=ANY(d.path)
 FROM d JOIN public.fleet_collection_requests p ON p.id=d.parent_request_id
 WHERE NOT d.bad AND d.depth<51
) SELECT DISTINCT start_id FROM d WHERE bad OR depth>50;
-- Informational open/cancelled descendants, finite even with corrupt cycles.
WITH RECURSIVE d(bin,id,status) AS (
 SELECT r.source_id,c.id,c.status FROM public.fleet_collection_requests r
 JOIN public.fleet_collection_requests c ON c.parent_request_id=r.id
 WHERE r.source_type='SMART_BIN'
 UNION
 SELECT d.bin,c.id,c.status FROM d JOIN public.fleet_collection_requests c ON c.parent_request_id=d.id
) SELECT bin,count(*) FILTER(WHERE status NOT IN ('COLLECTED','CANCELLED')) AS open_descendants,
 count(*) FILTER(WHERE status='CANCELLED') AS cancelled_descendants FROM d GROUP BY bin;
SELECT source_id,reference,status,public_id FROM public.fleet_collection_requests
 WHERE source_type='SMART_BIN' ORDER BY source_id,created_at,public_id;

-- Q7: constraints and actual enabled trigger wiring (run after each relevant file too).
SELECT c.relname,k.conname,k.convalidated,pg_get_constraintdef(k.oid)
 FROM pg_constraint k JOIN pg_class c ON c.oid=k.conrelid
 JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public'
 AND (c.relname IN ('complaints','smart_bins','smart_bin_collection_cycles') OR c.relname LIKE 'fleet\_%')
 ORDER BY c.relname,k.conname;
SELECT c.relname,t.tgname,t.tgenabled,pg_get_triggerdef(t.oid)
 FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid
 JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' AND NOT t.tgisinternal
 AND (c.relname LIKE 'fleet\_%' OR c.relname LIKE 'smart_bin%') ORDER BY 1,2;
COMMIT;
```

If Q1 finds a ledger, run separately in another read-only transaction (do not assume SQL-editor files appear there):

```sql
BEGIN READ ONLY;
SELECT version,name FROM supabase_migrations.schema_migrations ORDER BY version;
COMMIT;
```

The pre-010 P1–P12 queries in `MIGRATION_010_PROPOSAL.md` additionally check the expected OLD predicate/function before the swap; use them only when catalog evidence shows 010 absent. Q2 after 010 must show the CANCELLED SMART_BIN exclusion, advisory lock + FOLLOW_UP_OPEN/REFERENCE_AMBIGUOUS branches, and the request-chain locks/rereads in assistance. An unchanged function signature alone is insufficient.

```sql
-- Q6: ONLY after 005's columns exist; expected zero rows.
BEGIN READ ONLY;
SELECT id FROM public.complaints WHERE dispatch_cancel_attempts<0
 OR (dispatch_cancel_status IS NOT NULL AND dispatch_cancel_status NOT IN ('PENDING','CONFIRMED'))
 OR (dispatch_cancel_status IS NOT NULL AND dispatch_request_id IS NULL)
 OR (dispatch_cancel_status='CONFIRMED' AND dispatch_cancelled_at IS NULL)
 OR (dispatch_cancel_error IS NOT NULL AND dispatch_cancel_error !~ '^[A-Z][A-Z0-9_]{1,59}$');
COMMIT;

-- Q8: ONLY after 009 exists, before authorizing 011.
BEGIN READ ONLY;
SELECT bin_id,count(*) FROM public.smart_bin_collection_cycles
 WHERE closed_at IS NULL GROUP BY bin_id HAVING count(*)>1;
SELECT bin_id,cycle_no,count(*) FROM public.smart_bin_collection_cycles
 GROUP BY bin_id,cycle_no HAVING count(*)>1;
SELECT fleet_request_id,count(*) FROM public.smart_bin_collection_cycles
 WHERE fleet_request_id IS NOT NULL GROUP BY fleet_request_id HAVING count(*)>1;
SELECT count(*) AS preexisting_official_rows FROM public.smart_bin_collection_cycles
 WHERE estimate_source='OFFICIAL'; -- must be zero for the OLD 011 as reviewed
SELECT bin_id FROM public.smart_bins WHERE NOT
 (rearm_fill_percent<collect_fill_percent AND rearm_weight_percent<collect_weight_percent);
COMMIT;

-- ONLY after finalized 011 with these columns is applied. Expected zero rows.
BEGIN READ ONLY;
SELECT id FROM public.smart_bin_collection_cycles WHERE
 coalesce(estimate_source='OFFICIAL',false) IS DISTINCT FROM (estimate_entered_at IS NOT NULL)
 OR (estimate_entered_by IS NOT NULL AND NOT coalesce(estimate_source='OFFICIAL',false))
 OR (estimate_note IS NOT NULL AND NOT coalesce(estimate_source='OFFICIAL',false))
 OR ((follow_up_checks=0) IS DISTINCT FROM (follow_up_blocked_since IS NULL));
COMMIT;
```

011 is not installed/exposed, so OFFICIAL-row absence cannot be asserted from the current REST 404; recheck after 009 and before 011, while writers remain stopped. If an old-data condition fails, stop and ask its owner for a correction; do not fabricate attribution or silently clear rows.

## 5. Environment and process readiness matrix

Checked effective Pydantic settings plus ignored backend/frontend/demo files without printing secrets. Required final values below are a plan, **not values applied**.

| Setting | Current audit | Final requirement |
|---|---|---|
| Backend SUPABASE_URL / frontend VITE_SUPABASE_URL | Both target urhrlenxavrdiwkkrecv | Keep aligned to verified project |
| SUPABASE_SERVICE_ROLE_KEY | Present; successful authorized table/Auth reads | Backend only, never frontend/device |
| VITE_SUPABASE_ANON_KEY | Present; public Auth settings GET succeeds | Public browser key only; service key must not replace it |
| DISPATCH_API_KEY, INTEGRATION_API_KEY, FLEET_MEMBER1_KEY, FLEET_GPS_KEY, BIN_API_KEY | All five present and pairwise distinct | Retain; scoped endpoints/receivers must agree; never regenerate for this phase |
| VITE_API_URL | Unset | Local desktop falls back to http://localhost:8000; set `<public-HTTPS-main-API-base>` at deployment/build, or `http://<laptop-LAN-IP>:8000` for permitted lab UI. Rebuild after changing Vite build-time config |
| DISPATCH_API_URL | Empty: complaint adapter uses MOCK | Later `<main-API-base>` (client adds /api/dispatch/requests); verify resolved URL with owner |
| COLLECTION_STATUS_URL | Empty: callbacks disabled | Later `<main-API-base>/api/integrations/collection-status` (full endpoint) |
| BIN_FLEET_URL | Empty: Member 1 dispatch disabled | Later `<main-API-base>` (not frontend URL) |
| BIN_API_URL | Empty: bin lookup MOCK | Later `<separate-bin-service-base>` on port 8100 / approved HTTPS service; never loop back to main API's same /api/bins/{id} route |
| CALLBACK_TIMEOUT_SECONDS | Unset, effective 5 s | Planned 20 s before live callback testing, subject to reviewed Member 3 lookup timeout |
| CALLBACK_RETRY_INTERVAL_SECONDS / MAX_ATTEMPTS | 60 s / 8 | One process; 60 s pass, bounded parking and admin requeue; URL-empty means no sender/database work |
| GPS_STALE_AFTER_SECONDS / FUTURE_TOLERANCE | 120 s / 60 s default | Keep freshness visible; 5 s simulator or phone keepalive, do not relax to hide stale GPS |
| Member 1 pass / HTTP / lease | 60 s / 10 s / default 60 s | Review updated owner's config; lease must exceed real HTTP budget, one sender owner |
| DEMO_MODE | false | Explicit true only in authorized demo backend process for simulator; false outside demo |
| CORS_ORIGINS | Only http://localhost:5173 | Enumerate approved frontend origin(s), including LAN origin if used; no wildcard workaround |
| Auth email confirmation | Auto-confirm true | Demo choice remains; restore confirmation as post-demo task |
| Worker count | Not set by repository deployment command | Explicit `--workers 1`; multi-worker schedulers not verified |
| Per-device keys/calibration | Not audited or issued | Separate key per physical bin; do not put integration/service keys in firmware |

Backend process commands for the later approved startup (not executed):

```powershell
# Terminal A, backend/: one main API worker, no reload during rehearsal
..\venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1
# Terminal B, backend/: separate lookup service, one worker
..\venv\Scripts\python.exe -m uvicorn app.smartbins.service_app:app --host 127.0.0.1 --port 8100 --workers 1
# Terminal C, frontend/: desktop development
npm.cmd run dev -- --host 127.0.0.1 --port 5173
```

Launching database-backed services can run polling/maintenance work; these commands are deferred, not implicitly read-only. Both APIs register Member 1 background machinery; do not simply enable BIN_FLEET_URL in both: assign one sender/monitor owner or obtain the owner's verified multi-process plan. Main API's Member 2 callback scheduler must have one worker. For a laboratory device, bind only the selected telemetry backend to 0.0.0.0, use the laptop's actual LAN IP and narrowly scoped lab firewall/network access. Device URL is `http://<LAN-IP>:8000/api/telemetry/readings` if using main API. Configure browser API base/CORS separately. A phone browser on plain LAN HTTP cannot use geolocation; use an approved HTTPS frontend/API for real phone GPS, or visibly label the simulator. CORS does not authenticate devices or secure the network. No LAN/firewall/tunnel/service change was made here.

## 6. Demo fleet readiness

The code uses **DM-001, DM-002, DM-003** (hyphenated); DM001/DM002/DM003 are not additional truck IDs.

| Truck | State | Capacity / loaded / reserved / free kg | Driver and login configuration | GPS |
|---|---|---|---|---|
| DM-001 | ACTIVE, no active assignment | 500 / 100 / 0 / 400 | Linked role=driver; Auth user confirmed, DM marker matches, local credential email matches and password present | 2026-12-20 09:57:21 UTC; stale ~3.3 days |
| DM-002 | ACTIVE, no active assignment | 500 / 200 / 0 / 300 | Same checks pass | 2026-12-20 09:57:21 UTC; stale ~3.3 days |
| DM-003 | ACTIVE, no active assignment | 300 / 50 / 0 / 250 | Same checks pass | 2026-12-20 09:57:22 UTC; stale ~3.3 days |

Passwords were not printed or exercised: login creates a session and was deliberately not performed. Their validity remains a later verification, not proven by local presence. Stale GPS alone is expected inactivity, not a linkage failure. All are currently ineligible by freshness until an authorized refresh. Seed TR-001/002/003 retain their existing loads/reservations; do not alter them to improve recommendations.

Later authorized commands (root unless otherwise indicated):

```powershell
# backend/: GPS write to dedicated DM fleet only; NOT run in this audit
..\venv\Scripts\python.exe -m scripts.demo_fleet gps --prefix DM --count 3
# backend/: bounded dry-run route preview is local; --send makes it a hosted write
..\venv\Scripts\python.exe -m scripts.simulate_gps --route 'DM-001:12.9719,77.6412>12.9784,77.6408' --ticks 12
# Later, after explicit authorization and checking the API target:
..\venv\Scripts\python.exe -m scripts.simulate_gps --api 'http://localhost:8000' --route 'DM-001:12.9719,77.6412>12.9784,77.6408' --ticks 12 --interval 5 --send
```

`demo_fleet gps` does not need DEMO_MODE; it is a privileged tooling operation using GPS RPC. The dashboard simulator requires DEMO_MODE and officer authentication. No need to rerun apply/seed or rotate passwords. A later `demo_verify.py` validation is a WRITE TEST, not a read-only health check; see the blockers below before scheduling it.

## 7. Hosted harness review and approval-gated command sequence

These are static findings, not executed hosted test results. Implementation corrections are **proposed for approval only**.

| Tool | Verified behavior / limitations | Required action before trusted hosted use |
|---|---|---|
| demo_verify.py | Refreshes DM GPS; signs in; creates admin + request and deletes them. Staff SMART_BIN omits reference legally and supplies weight. Assumes exact DM starting loads, zero reserved, and nearest rank. Admin creation precedes try; deletion status/residual checks are incomplete | Harden cleanup/status accounting, lost-create-response reconciliation and fixture recovery; protect unrelated fleet from recommendation interference. Do not describe as read-only; use only approved starting state |
| m3_contract_check.py | Real M3 adapter → real routes → hosted DB; tests 006/007 by POSTing functions with random IDs; skips missing migrations, which cannot satisfy final deployment acceptance. Existing unkeyed SMART_BIN payloads use admin JWT, so they remain legal | Require installed 006/007/010 for final gate, no SKIPs; fix cleanup failures/residual invariants not contributing to final exit; cleanly separate work-failure/cleanup-failure status. Preserve exact tagged descendants, chunk/paginate queries and reconcile lost create responses. No unnecessary rewrite of legal staff payloads |
| m2_010_concurrency_check.py | Bins key; valid cycle identity and explicit weight; mandatory 422 cases; random ZZ-C010 namespace; explicit fixture-write opt-in; HTTPS except loopback, no redirects. Cleanup cancels and retains history/audit. Successful list/cleanup required for pass | S4 checks live count/old status but does not validate both race HTTP outcomes or require eventual next-cycle success; can miss a failed create. It does not establish transaction overlap, check capacity invariants, or test completion/leftover/assistance races. Add these or retain explicit acceptance limits. Cleanup summary says all cancelled even if cleanup fails; preserve manifest and accurate status. First-page-only listing is bounded for current small fixture count, not a generic history query |
| fleet_browser_smoke.py | Hosted users/trucks/requests; isolates prefix and compares seed. Browser subprocess return code is printed but not propagated; invariant/cleanup failures are mostly prints; only one descendant level in its request cleanup | Block final reliance on exit 0 until child return code, invariant violations, residual rows and cleanup exceptions fail the run. Recursive visited/chunked cleanup needed before follow-up rehearsal. Guard ALL integration URLs, not only complaint/callback URLs |
| fleet_driver_smoke.py | Tagged fixtures and recursive visited descendant cleanup; driver lifecycle/browser scenarios; two backend processes with demo on/off. Prints subprocess errors, failed-check list and cleanup results without reliable aggregate nonzero exit | Same fail/cleanup/child-exit hardening. Review port ownership/process handling, URL guard coverage and multi-process sender configuration. Run with integrations disabled as isolated smoke, not alongside active physical senders |
| e2e_real_supabase.py | Broad Member 3 fixture writes (complaints/incidents/storage/auth sessions), separate five-account set; returns nonzero for checks | Owner must review updated checkpoint, rate-limit state and cleanup/reset scope. It is not a fleet cleanup tool and not authorized here |
| m2_010_realpg_check.py | Private throwaway cluster only, direct SQL, prior 10 scenarios / nine waits. No hosted fixtures | Retain as local concurrency gate; it does not prove hosted PostgREST or callback behavior. Add reviewed 011 only through a separately approved implementation change; do not claim its current chain includes 011 |

All HTTP helper errors must redact credentials, never follow credentialed cross-origin redirects, enforce exact project/target, capture fixture IDs durably, and distinguish test failure from transport/cleanup failure. Existing stdlib urlopen helpers in older scripts are not uniformly no-redirect; review/harden them before approval. Never import these hosted scripts to inspect help: several execute fixtures at module top level.

Recommended future sequence (NOT RUN; commands containing writes require separate authorization **and the corrections above**):

```powershell
# 1. After approved teammate integration: local tests, then private concurrency
# backend/
..\venv\Scripts\python.exe -m pytest -q
# supabase/tests/
npm.cmd test
# frontend/
npm.cmd test
npm.cmd run lint
# root: installed binary private database only
.\venv\Scripts\python.exe -u backend/scripts/m2_010_realpg_check.py --pg-bin 'C:\Program Files\PostgreSQL\16\bin'

# 2. Approved maintenance: manual SQL preflight → only pending migrations → postchecks.
# 3. Approved fixture tests with all integration URLs still disabled:
.\venv\Scripts\python.exe -I backend/scripts/m3_contract_check.py
# After readiness-script safety fixes and approved DM GPS refresh:
.\venv\Scripts\python.exe -I backend/scripts/demo_verify.py
# A running, correctly targeted fleet API is required for the HTTP concurrency tool.
# It reads FLEET_MEMBER1_KEY from the process environment, not an argument.
# Load that existing value securely; never paste it into logs or the command line.
.\venv\Scripts\python.exe -I backend/scripts/m2_010_concurrency_check.py --base-url '<approved-HTTPS-main-API-base>' --i-understand-this-writes-fixtures
# After smoke harness corrections, one at a time on their reserved free ports:
.\venv\Scripts\python.exe -I backend/scripts/fleet_browser_smoke.py
.\venv\Scripts\python.exe -I backend/scripts/fleet_driver_smoke.py
```

Record each command's own exit code, no output-tail masking. A zero exit from the *current unfixed* smoke scripts is not acceptance evidence. After each approved run, require zero remaining ACTIVE fixtures, expected retained cancelled history only where documented, empty SQL capacity checks, unchanged seed/DM baselines except authorized GPS, and no unexpected callback traffic. If cleanup/transport fails, stop and use the exact run manifest; do not delete by a broad prefix shared with another run.

Only after those gates: separately authorize environment URLs and timeout, start one worker/sender owner, then rehearse the actual three-member HTTP flow and scheduler/requeue. The current harnesses alone do not cover hosted assistance-vs-completion or leftover races; a separately approved scoped multi-connection hosted protocol remains necessary.

## 8. Practical demonstration rehearsal

Required accounts: one verified admin/officer, three linked DM drivers, one citizen and a separate authorized incident officer if that flag differs. DM drivers are read-verified above; existence/access of admin/citizen/incident accounts was not audited. Use private credential delivery, never screenshots/logs. Required data: dedicated physical/software bins A/B with separate device keys, valid calibration, coordinates, fresh readings and clean approved cycle state; no seed mutation. Before each scenario record request/cycle/assignment IDs, load/reserved/GPS, expected result and owner.

| Scenario | Initial state and actions | Expected evidence | Reset/recovery (future authorized actions) |
|---|---|---|---|
| 1. Bin threshold → collection | Fresh below-threshold dedicated bin; then real measured weight OR fill threshold with valid measured/official quantity; wait configured confirmation/pass. Officer reviews recommendation and explicitly approves; linked driver collects | One stable cycle/reference; no fabricated 120 kg; telemetry→alert→request→reservation→actual load; parent counts checked; officer-confirmed below-threshold re-arm | Complete owed work; record weights; unload through authorized driver flow; re-arm only after valid readings/chain review. Do not delete identity history or cancel automatically |
| 2. Citizen complaint → resolution | Citizen submits ordinary waste complaint; officer verifies and requests dispatch; explicitly approves; driver lifecycle | Complaint identity preserved, IN_PROGRESS then truthful RESOLVED, history/notification; callbacks retry/ack idempotently | Close only dedicated fixture; cancel only legal waiting assignment/request through owning workflow. Preserve callback/complaint history |
| 3. Capacity-aware alternative | Known DM free capacities 400/300/250 after GPS refresh, zero reservations; approved test quantity/location makes nearest ineligible or officer selects eligible alternative | Ineligible reasons displayed; chosen truck/version preserved; no silent substitution or overcommit | Cancel approved fixture assignment to release exactly once if not collected; complete/unload if collected. Do not directly patch reserved_kg or fake sensor quantities to create scenario |
| 4. Driver lifecycle/GPS | Correct linked driver; approved job; fresh simulator or HTTPS phone location | Accept→EN_ROUTE→ARRIVED→COMPLETED; cross-driver denial; actual kg/available headroom correct; visible freshness | Stop location sharing/feed; unload only authorized amount and record state; stale label after stop is expected |
| 5. Partial collection | Record 3.4 kg example with approved capacity; actual 2 kg and leftover 1.4 kg (or explicitly measured scenario); obtain linked child | Root COLLECTED with open_follow_ups>0; next bin cycle blocked; no premature complaint resolution/re-arm; child completion clears open count. Cancelled leftover separately shows officer attention | Finish child or document authorized cancellation; never mark cancelled waste collected. Requires teammate partial-reconciliation fix before acceptance |
| 6. Serious incident | Citizen incident form, separate from ordinary complaint; incident officer reviews | Emergency guidance 112, explicitly SIMULATED escalation/referral; zero fleet request/assignment | Retain test incident history or owner-approved cleanup only. No real police/emergency message is sent |
| 7. Dual-bin independence | Two identities/keys, independent calibration and clean cycles; trigger A then B; fail one signal/key in controlled test | A/B measurements, errors, alerts and cycles stay independent; no invented measurement, invalid device key cannot act as another bin | Restore wiring/key/config through owner procedure; verify fresh genuine below-threshold readings independently |
| 8. Temporary failure/recovery | During approved lab rehearsal temporarily interrupt one integration/network path with frozen payload pending; keep existing identity | Uncertain outcome reconciles exact identity; no duplicate ID adoption; OPEN_FOLLOW_UP waits without ordinary retries, chain-repair reasons alert; callbacks back off then bounded park; admin requeue delivers once after repair | Restore same URL/key/identity (no new cycle to hide timeout); inspect queue and authoritative request/counts, requeue only reviewed parked status; retain audit trail |

Software-only measurements/GPS are explicitly labelled simulations. Physical verification additionally requires actual assembly, voltage protection, load-cell calibration, firmware flashing, independent sensor fault tests, Wi-Fi outage/retry and live telemetry from BOTH bins. None was performed in this phase. A software threshold demonstration is not evidence of physical calibration. Reset is a documented lifecycle operation on dedicated fixtures, never seed rerun, broad deletion, identity reuse or direct capacity rewrite.

## 9. Remaining blockers and next actions

**Teammate gates (await updated exact checkpoints; no independent duplication):**

1. Preserve/interpret FOLLOW_UP_OPEN reasons: only OPEN_FOLLOW_UP is a temporary hold; CHAIN_TOO_DEEP/MALFORMED require investigation, including shared client's reason preservation.
2. Fail-closed exact historical recovery (multiple matches, complete pagination and uncertain create/ACTIVE_REQUEST_EXISTS handling without cross-cycle ID adoption).
3. Complaint partial collection and cancelled-leftover reconciliation with visible officer attention, without false resolution.
4. Finalized migration 011 attribution handling for preexisting OFFICIAL rows and matching tests. Reassess updated content rather than assuming the cbdbdf9 file is final.

**Member 2 approval-needed corrections:** harden hosted scripts' exit/cleanup/redirect/fixture handling and S4 race verdict as listed in section 7. No implementation corrections were made in this report-only task.

**User/manual actions before deployment:** run catalog/ledger/grant/auth-trigger SQL and share sanitized results; review 011 condition after 009; choose main API/bin service/frontend topology and one sender owner; set final public API base and CORS/HTTPS; plan callback timeout 20 seconds and one worker. Frontend's unset API variable works only through localhost fallback for local desktop.

**Separate explicit authorization required:** merging updated checkpoints; any script implementation change outside this report; applying hosted migrations or issuing NOTIFY; hosted fixtures/login/write tests; DM GPS refresh/feed, role/account/bin/key creation, simulator actions, configuration/URL changes, LAN/firewall/tunnel setup, cleanup/reset, physical flashing/calibration execution, and eventual staging/commit/push. Existing scope authorizes none of these actions here.

Next recommended action: collect manual read-only SQL results and teammate updated checkpoint hashes while approving a narrowly scoped hosted-harness correction task. Then integrate/retest only after authorization. Do not enable URLs or start final deployment from this readiness report alone.
