# Member 2 — Implementation Plan

Status: **Phase 0 complete (pending your approval)**. Phases 1–7 are **not started**. Progress is recorded in section 10; update it at the end of every phase.

> **Standing rule for every phase (mandatory first step):** read `docs/member2/CLAUDE.md` in full, then the sections of `PRD.md`, `ARCHITECTURE.md`, `API_CONTRACT.md` and `REVIEW_FINDINGS.md` the phase touches, **before any other action**. Every phase prompt, subagent brief and session restart must say so explicitly. Subagents must be told to read it too. Each phase ends by updating section 10, reporting PASS/BLOCKED, and stopping for approval.

Budget: ≈ 18 h focused engineering of a 36 h window. Estimates below sum to **18.0 h** and include writing tests. P1 stretch work is *outside* this sum and runs only if the preceding exit gate is green; cut order if time slips: analytics → phone GPS → OSRM → polish.

Test commands (to be confirmed in Phase 1; **none have been run yet**): `cd backend && pytest` · `cd supabase/tests && npm test` · `cd frontend && npm test && npm run lint && npm run build`.

## Phase 0 — PRD and architecture (done, ≈1 h, not in the 18 h)
Deliverables: `docs/member2/{PRD, ARCHITECTURE, API_CONTRACT, IMPLEMENTATION_PLAN, INTEGRATION_HANDOFF, CLAUDE}.md`. **Exit gate:** your explicit approval and answers to the open decisions below.

## Phase 1 — Foundation and contracts (2.0 h)
**Step 0 (mandatory): read `docs/member2/CLAUDE.md` first.** Phase 1 also needs the user to confirm decision D1 (merge `origin/rach-m3`) because that is the first state-changing git operation.
- **Objectives:** a runnable skeleton on top of Member 3's code; contracts as code; pinned baseline.
- **Files:** *new* `backend/app/fleet/{__init__,settings,errors,deps,schemas}.py`, empty routers, `backend/tests/fleet/conftest.py`, `supabase/tests/fleet.test.mjs` (skeleton), `frontend/src/lib/fleetApi.js`; *modified (additive)* `backend/app/main.py`, `backend/.env.example`, `supabase/tests/package.json`.
- **Dependencies:** decision D1 (merge `origin/rach-m3` into `feature/truck-dispatch`).
- **Tasks:** merge baseline and record its commit hash; verify Member 3's tests and installs run on this machine (Python 3.14, Node 26) *before* changing anything; add `fleet` package + error handler (`{"detail","code"}`); Pydantic models for every contract in API_CONTRACT; `require_driver`, `require_admin_or_integration`; settings; stub routers returning 501; mock-caller script skeleton; share INTEGRATION_HANDOFF with teammates.
- **Tests:** app boots; `/docs` lists the new paths; auth dependency unit tests (401/403/key); Member 3's existing suite still green.
- **Acceptance:** baseline suites pass (or failures recorded as pre-existing); OpenAPI shows the contract; no edits outside the shared-file list.
- **Effort:** 2.0 h. **Risks:** Member 3 branch moves; dependency install problems on Python 3.14; D1 unresolved.
- **Exit gate:** green baseline + contract models reviewed by Member 3 (async OK) → proceed.

> **Scope change recorded in Phase 1 (user brief):** the database schema (all five `fleet_*` tables, constraints, indexes, RLS, grants, `fleet_check_invariants()`), the demo seed and their PGlite tests were done in **Phase 1**. Phase 2 therefore keeps only the *mutating* SQL functions (`fleet_create_request`, `fleet_save_recommendation`, `fleet_approve_assignment`, `fleet_transition_assignment`, `fleet_cancel`, `fleet_complete`, `fleet_create_assistance`, `fleet_adjust_load`, `fleet_set_truck_status`, `fleet_record_gps`), the fleet/GPS/request endpoints and their tests (Phase 2's estimate is therefore reduced from 3.5 h to **2.5 h** because the schema, seed and their tests are gone from it; no other phase estimate changed. Measured Phase 1 wall-clock: started 08:03Z, all suites green 08:20Z, review fixes complete before the report — well inside the 60–90 min target). Business routes were **not** registered as 501 stubs in Phase 1: only `/api/fleet/health` exists, so unfinished endpoints are 404 rather than fake successes.

## Phase 2 — Fleet backend (2.5 h; was 3.5 h before the schema moved to Phase 1)
**Step 0 (mandatory): read `docs/member2/CLAUDE.md` first.** **Phase 1 review carry-overs (must do):** (a) raise `SERIOUS_INCIDENT_NOT_DISPATCHABLE` as a `FleetError` inside the create endpoint (Phase 1 only rejects it in the Pydantic model, so today it appears as `detail[].msg` with no `code`); (b) clamp GPS `recorded_at` **in SQL** with `least(p_recorded_at, now())` — `validate_gps_timestamp` returns the unclamped value (up to +60 s tolerated) and inserting that would trip `fleet_truck_locations_not_future` under app/DB clock skew; (c) `CITIZEN_COMPLAINT` repeat after `COLLECTED` → `409` is app-level only (the partial index allows a new row) and needs an explicit test; (d) the create endpoint must check `caller.may_use_source(body.source)`; (e) the demo seed cannot run the primary scenario by itself (drivers unlinked ⇒ E6 excludes every truck; GPS older than 120 s ⇒ E2) — Phase 3's AC-01 tests must build their own fixtures with drivers and an injected clock. Additional required work from QA review (REVIEW_FINDINGS #4–#6, #12, #15–#20, #25): rpc-only mutations with status guards; `fleet_create_request` upsert; lock-order rule and `40P01` retry; `SECURITY INVOKER` + exact-signature revokes + `has_function_privilege` test; explicit grants and default-privilege emulation; unique `driver_id` and role check; GPS time clamp; validation-before-write with "nothing changed" assertions on every `ok:false` path; `fleet_check_invariants()` after every operation; static rpc-contract test + fake `rpc`; re-runnable migration (guarded `DO` blocks); demo reset never resets the DR sequence; scoped/empty-key auth tests.
- **Objectives:** schema, atomic functions, fleet and GPS APIs, seed.
- **Files:** *new* `supabase/migrations/002_member2_fleet_dispatch.sql`, `backend/app/fleet/services/{gps,transitions,requests}.py`, `backend/app/fleet/routers/{fleet,dispatch}.py` (create/get/cancel without ranking), `backend/scripts/seed_fleet.py`, tests in `supabase/tests/fleet.test.mjs`, `backend/tests/fleet/`.
- **Dependencies:** Phase 1; Member 3 migration 001 objects (`profiles`, `audit_logs`).
- **Tasks:** tables, CHECKs, partial unique index, RLS-on/no-policy, grants; functions `fleet_record_gps`, `fleet_approve_assignment`, `fleet_transition_assignment`, `fleet_cancel`, `fleet_complete`, `fleet_adjust_load`, `fleet_set_truck_status`; truck CRUD/overview; GPS endpoint; idempotent request creation incl. incident rejection and weight defaults; seed (3 trucks, 2 background assignments, drivers linked by email arg); heartbeat support.
- **Tests (PGlite):** invariant CHECK rejects bad UPDATE; approve happy path (AC-02); replay (AC-03); second approval after capacity gone (AC-04, sequential); cancel releases once (AC-05); complete with actual<estimate / >estimate / over-capacity / leftover (AC-06); GPS out-of-order; set-status with active assignments. pytest: request idempotency (AC-08), incident rejection (AC-09), GPS validation (AC-12).
- **Acceptance:** all above pass; migration applies twice (idempotent `if not exists`) on PGlite.
- **Effort:** 3.5 h. **Risks:** PGlite lacks some Supabase features (use Member 3's stub); plpgsql bugs; hand-applied migration on real Supabase unverified.
- **Exit gate:** AC-02…AC-06, AC-08, AC-09, AC-12 green; no failing existing tests.

## Phase 3 — Dispatch intelligence (3.0 h)
**Step 0 (mandatory): read `docs/member2/CLAUDE.md` first.** Additional required work (REVIEW_FINDINGS #3, #9, #11, #13, #14): `quoted_truck_id` semantics and "no substitution" test; callback outbox with compare-and-clear, latest-state-only and deferred `COLLECTED` while a leftover child is open; templated notes against a fake Member 3 endpoint using `extra="forbid"`; server-side `APPROVAL_VIA_SOURCE_REQUIRED` rule with re-approval carve-out.
- **Objectives:** eligibility, ranking, routing abstraction, recommendation endpoints, additional collection.
- **Files:** *new* `services/{eligibility,ranking,routing,recommendation,callbacks}.py`, router endpoints (create-with-recommendation, refresh, approve, cancel), `backend/tests/fleet/test_{eligibility,ranking,routing,dispatch_api}.py`, `scripts/mock_callers.py`.
- **Dependencies:** Phase 2.
- **Tasks:** implement E1–E7 with reason codes/messages; scoring per BR-06; Haversine; routing with bounded timeout and all-or-nothing fallback (OSRM client stubbed behind interface, real OSRM = P1); recommendation snapshot; approve/cancel API wiring incl. dual auth; outbound callback with retry state; driver-assistance → linked request path; no-truck outcome; shared SQL/Python test vectors for the five hard rules.
- **Tests:** pinned demo numbers (TR-002 8.25, TR-003 11.23, TR-001 rejected) (AC-01); all-full, stale, maintenance, offline, no-driver, hazardous (AC-07); determinism/tie-break; routing failure/timeout (AC-11); callback mapping against a fake Member 3 endpoint; Member 3 payload accepted unchanged; approve revalidation failure → 409 with codes.
- **Acceptance:** AC-01, AC-07, AC-11 green; recommendation never mutates capacity (asserted).
- **Effort:** 3.0 h. **Risks:** rule drift SQL↔Python (shared vectors); scope creep in scoring (frozen by PRD).
- **Exit gate:** green + demo scenario reproducible via pytest. *Stretch (P1, ≤1 h, only if green):* OSRM `/table` client.

## Phase 6 carry-over requirements (recorded 2026-12-20)
- **Automatic callback retry scheduling.** Phase 3 delivers callbacks only after a driver's en-route/complete, or via `POST /api/dispatch/callbacks/retry`; there is no timer, so a failed `COLLECTED` waits for the next driver action. Phase 6 must add a scheduled retry (e.g. a periodic task or external cron calling the retry endpoint every ≤ 60 s, honouring the backoff and the attempts cap), plus an alert/list for parked callbacks, and prove it against Member 3's live endpoint when `COLLECTION_STATUS_URL` is finally set.
- **Real two-session concurrency tests** (approval vs refresh vs cancel; completion of chained requests) against a real Postgres.
- **M3-R1 / M3-R3** in Member 3's code.

## Phase 4 — Fleet dashboard and map (3.0 h)
**Step 0 (mandatory): read `docs/member2/CLAUDE.md` first.** (Dashboard approve button for complaint-sourced requests is shown only for re-approval; the server enforces it — the UI merely reflects it. Show an alert with "cancel assignment" on callback `409`.)
- **Objectives:** dispatcher UI.
- **Files:** *new* `frontend/src/pages/fleet/*`, `frontend/src/components/fleet/*`, `frontend/src/lib/fleetFormat.js`, `frontend/tests/fleet/*`; *modified* `App.jsx`, `Layout.jsx` (admin routes/nav).
- **Dependencies:** Phase 3 endpoints (or recorded fixtures).
- **Tasks:** polling hook (5 s, pause on hidden tab); fleet summary, truck list with capacity bars + freshness badges; Leaflet map (trucks, request markers, selected-route line); request queue and detail with ranked candidates, rejection reasons, routing-method badge; approve/cancel with confirmation, 409 messages shown; assignment progress and history; assistance queue; loading/empty/error states; simulator panel (DEMO_MODE); disable approve for complaint-sourced requests per R5.
- **Tests:** pure helpers (`fleetFormat`) via `node --test`; render tests per state (loading, empty, error, data) with Member 3's stub approach (map stubbed); a11y checks: labels, button roles, non-colour-only status.
- **Acceptance:** AC-14 (dashboard half); manual click-through of the primary scenario against seeded backend recorded in section 10 as *manual*.
- **Effort:** 3.0 h. **Risks:** Leaflet in test harness (stub); `App.jsx` merge conflict. *Stretch:* analytics tiles.
- **Exit gate:** build + lint + tests green; scenario demonstrable in the browser.

## Phase 5 — Driver portal and GPS (2.5 h)
**Step 0 (mandatory): read `docs/member2/CLAUDE.md` first.**
- **Objectives:** mobile driver flow, GPS sources.
- **Files:** *new* `frontend/src/pages/driver/*`, `backend/app/fleet/routers/{driver,simulator}.py`, `backend/scripts/simulate_gps.py`, tests; *modified* `App.jsx` (replace driver placeholder), `Layout.jsx`.
- **Dependencies:** Phases 2–3.
- **Tasks:** `/driver/*` endpoints with ownership checks; task list/detail, large-tap action buttons for accept→en route→arrive→complete (weight form with validation of 409), assistance form, navigation link, unload action; simulator tick + CLI (heartbeat, moves toward a target); freeze-GPS switch.
- **Tests:** AC-10 (cross-driver 404, admin 403, non-driver 403); lifecycle sequence; assistance → linked request; complete 409 path; render tests at mobile width classes; pure helpers.
- **Acceptance:** AC-10, AC-14 (driver half); a driver cannot see another driver's or any incident data.
- **Effort:** 2.5 h. **Risks:** geolocation permission UX (phone GPS is P1: *stretch ≤0.5 h*: `navigator.geolocation` toggle posting to `/driver/location`).
- **Exit gate:** full lifecycle works by API test and manually in a mobile viewport.

## Phase 6 — End-to-end integration (2.0 h)
**Step 0 (mandatory): read `docs/member2/CLAUDE.md` first.** Also verify the real Python→PostgREST→plpgsql path (the one not covered earlier) and report it as pass/fail/not-run.
- **Objectives:** prove the whole scenario and the Member 3 contract.
- **Files:** `backend/tests/fleet/test_e2e_scenario.py`, `docs/member2/INTEGRATION_HANDOFF.md` (update with verified facts), small fixes.
- **Dependencies:** all prior; **shared Supabase project and migrations 001+002 applied** (blocker for the real-DB part only); Member 3's current branch re-merged.
- **Tasks:** scripted scenario S1–S12; run Member 3's real `HttpDispatchClient` against the module (recommend → approve → callbacks); run against real Supabase if available and record; mock Member 1 caller; failure-injection (OSRM down, callback 409/timeout).
- **Tests:** AC-13; all scenario tests; honest log of what was run on what.
- **Acceptance:** scenario passes locally; real-Supabase result recorded as pass/fail/*not run*.
- **Effort:** 2.0 h. **Risks:** teammates' contract changes; Supabase unavailable (then explicitly reported as unverified).
- **Exit gate:** AC-13 green locally; integration issues triaged with owners.

## Phase 7 — QA and handoff (2.0 h)
**Step 0 (mandatory): read `docs/member2/CLAUDE.md` first.**
- **Objectives:** harden, document, hand over.
- **Files:** docs updates, `README` section for the module, `docs/member2/QA_REPORT.md`.
- **Tasks:** manual parallel-approval check (two concurrent clients) against real Postgres if available; security pass (authz matrix test, no secrets, RLS/grants check, error messages leak nothing); accessibility pass; fix list; seed/reset rehearsal; demo script; PR description; final state of section 10.
- **Tests:** full suites; lint; build; matrix of role × endpoint.
- **Acceptance:** every AC marked pass/fail with evidence; known gaps listed.
- **Effort:** 2.0 h. **Risks:** late defects; cutting P1 items.
- **Exit gate:** you sign off; PR opened **only when you ask**.

## 9. Open decisions needing your answer (blockers flagged)
| ID | Decision | My recommendation | Blocks |
|---|---|---|---|
| D1 | Base branch: merge `origin/rach-m3` into `feature/truck-dispatch` now, or wait for it to land in `main`? | Merge now (Phase 1 task 1), re-merge before Phase 6 | **Phase 1** |
| D2 | Shared Supabase project: who creates it and applies migration 001? | Member 3/team lead; I only write 002. Not needed until Phase 6 | Phase 6 real-DB check |
| D3 | `CLAUDE.md` location | Scoped file `docs/member2/CLAUDE.md` (done); root file left to the team | none |
| D4 | Member 1 push callback needed? | No for P0 (polling) | none |
| D5 | Add Vitest? | No; keep `node --test` | none |
| D6 | Accept my assumption A3 (cap 3 active, waste-type rule) and the BR-08 defaults? | Yes | Phase 3 |
| D7 | Driver↔truck linking for demo: seed script links by email args | Yes | Phase 2 |

## 10. Progress log (update at each phase end)
| Phase | Status | Date | Evidence / notes |
|---|---|---|---|
| 0 | Documents written, QA review consolidated (`REVIEW_FINDINGS.md`), **awaiting approval** | 2026-12-19 | No application code changed. No tests exist yet to run. |
| 1 | **Implemented; PASS pending your approval** | 2026-12-19 | Merge checkpoint `4984f7b` (docs) → incoming `44de6b2` (`origin/rach-m3`) → merge commit `0679be3`; recovery branch `recovery/pre-rach-m3-merge`. Baseline before changes: pytest 40 pass, frontend 26 pass + lint + build, DB 20 pass. After: pytest **111** pass (+71), frontend **51** pass (+25), DB **72** pass (+52), lint exit 0, build with placeholder public env exit 0, uvicorn started without `.env` (`/health` 200, `/api/fleet/health` 200, DB routes 503 by design). Mutation checks: breaking the CHECK/function revoke/empty-key rule makes the relevant tests fail. **Not verified:** migration 002 on real Supabase / PostgREST (no shared project); true parallel races; Python→`db.rpc()`→plpgsql path (no rpc code yet). Phase 1 work is uncommitted. See RUNBOOK.md. |
| 2 | **Implemented; PASS WITH LIMITATIONS pending your approval** (left uncommitted) | 2026-12-19 | Migration `003_member2_fleet_operations.sql` (12 RPCs + helpers, backend-only privileges); `app/fleet/{rpc,repository}.py` and routers `fleet`, `dispatch`, `driver`. Tests after: pytest **208** pass (+97), DB **150** pass (+78: `fleet_ops.test.mjs`, 39 behaviours × 2 grant modes), frontend **51** pass, lint exit 0, build with placeholder public env exit 0 (bundle contains the app), uvicorn started without `.env` (`/health` 200, `/api/fleet/health` 200, DB routes 503 by design). Mutation checks: removing the overload check or the privilege revoke makes tests fail. **Not verified (limitations):** (1) migration 003 on real Supabase/PostgREST (no shared project; `db.rpc()` argument/JSON mapping is only checked against the parsed SQL signatures); (2) true parallel races — PGlite is one connection, so only sequential competing reservations are tested; no local Postgres/psql exists and Docker was not used (needs approval to pull an image). **A real two-session race test is a Phase 6 gate** (moved from Phase 3 by the user on 2026-12-19). (3) Python rpc tests use scripted results, not SQL. Recommendation engine, callback delivery worker, simulator, frontend screens are NOT built (Phases 3–5). RPC name mapping vs ARCHITECTURE §8: `fleet_cancel`→`fleet_cancel_assignment`/`fleet_cancel_request`, `fleet_complete`→`fleet_complete_assignment`, `fleet_set_truck_status`→`fleet_update_truck`. |
| 2.5 | **Git integration + hosted audit + correctness review (pending your approval, uncommitted fixes)** | 2026-12-19 | Phase 2 checkpoint `458c2e3`; recovery branch `recovery/pre-m3-update-2026-12-19`; merged `origin/rach-m3` (`92fd312`) cleanly as `1262398` (no backend/app change; migration 001 gained one REVOKE). Hosted project has **only migration 001** (9 Member 3 tables, 5 profiles, no fleet tables); 002 then 003 still to apply (needs approval). **Defect fixed:** cancelling a leftover/extra-waste child used to queue a false `COLLECTED` callback; now any non-`COLLECTED` descendant blocks it. Lock order request(s: root+self, id order)→truck→assignment in complete/cancel. Real concurrency still **outstanding**. |
| 2.5b | **Hosted verification PASS (pending approval)** | 2026-12-19 | Migrations 002, 003 and the demo seed applied by the user in the SQL Editor; hosted schema has 5 fleet tables + 12 RPCs, `fleet_check_invariants()` returns no rows, seed trucks TR-001..003 unchanged. Real PostgREST/Supabase-Auth run through the live backend with throwaway admin/driver/citizen accounts and a throwaway truck (67 checks, 0 failed): 401/403 role gates, anon and authenticated denied on fleet tables and RPCs, service role allowed, truck CRUD + driver link, GPS (fresh / out-of-order / invalid / future), request create + replay, approve reserve + replay, overload refused with nothing reserved, driver accept/en-route/arrive/complete + duplicate completion (load not doubled), driver cannot raise load, cancel releases once, leftover child + cancel never queues COLLECTED. Integration keys verified on the positive path: complaints key = CITIZEN_COMPLAINT only, bins key = SMART_BIN only, gps key creates nothing. **Defect found by this run and fixed:** the truck response omitted `available_capacity_kg`, `utilization_pct`, `committed_pct` (plain properties are not serialized); now `computed_field` + regression test (pytest 210). All fixtures and their audit rows removed; teammate data untouched. **Not verified:** `handle_new_user` privilege (not visible through PostgREST; needs the SQL Editor query), GPS-key positive path (would move a seed truck), real concurrency (Phase 6 gate), Member 3 M3-R1/M3-R3 (Phase 6). |
| 3 | **Implemented locally; PASS WITH LIMITATIONS pending your approval** (uncommitted; migration 004 NOT yet applied to the hosted project; final-verification pass 2026-12-20 closed the quote/version approval race via `fleet_approve_quoted`) | 2026-12-20 | `app/fleet/services/{routing,eligibility,ranking,recommendation,callbacks}.py`; migration `004_member2_dispatch_engine.sql` (`fleet_save_recommendation`, `fleet_callback_giveup`); endpoints: create-with-recommendation (201/200), `POST …/recommendation`, approve `recommendation_version` guard, cancel-assignment `reassignment_suggestion`, `GET/POST /api/dispatch/callbacks[/retry]`. Demo pinned in pytest: TR-002 **8.25**, TR-003 **11.23**, TR-001 rejected. Tests: backend **331** pass (engine 58, callbacks 33, API 24, Member 3 bridge 6 incl. their REAL request/approve/callback code), SQL **230** pass (`fleet_engine.test.mjs`: 004 + 20 shared SQL/Python eligibility vectors). Mutation checks: Python E4 rule, SQL E4 rule (temporary edit of 003, restored, `git diff` empty), 004 quote logic: each made tests fail. **Not verified:** hosted run of 004 / hosted recommendations (needs the user to apply 004); real two-session concurrency (Phase 6 gate); OSRM against a real server (mock transport only). |
| 3b | **Hosted verification of Phase 3 (pending your approval; uncommitted)** | 2026-12-20 | Migration 004 applied by the user. Live backend + Supabase Auth + PostgREST with throwaway admin/driver accounts and two throwaway trucks, **47 of 48 checks passed**; the one "failure" was a wrong expectation in my script (`fleet_callback_giveup` on an unknown request correctly returns `ok:true, updated:false`; nothing written). Verified on hosted: recommendation ranking (near truck first, tight-fit penalty, seed trucks rejected NO_DRIVER), exact six-field `recommended_truck`, 201 on create / 200 on repeat, key-quoted version bump vs admin refresh unchanged, `STALE_RECOMMENDATION`, capacity revalidation with no substitution (alternative truck untouched), quoted approval + idempotent replay + `ALREADY_ASSIGNED`, dynamic dispatch with a busy truck, `NO_RECOMMENDATION` for unquoted body-less approve, cancel -> advisory `reassignment_suggestion` -> staff re-approval, driver flow, callback queue (IN_PROGRESS replaced by COLLECTED, attempts 0, nothing sent, retry endpoint a no-op while `COLLECTION_STATUS_URL` is empty), privileges of the three 004 functions (anon/authenticated denied, service role allowed), invariants clean before/after, seed trucks + DR-4001..4004 + their assignments byte-identical. Fixtures and their audit rows removed; profile roles unchanged. **Still unverified:** `handle_new_user` privilege (user's SQL query), real concurrency (Phase 6), outbound callback delivery (disabled by design), OSRM on a real server. |


### Phase 2 → Phase 3 prerequisites
1. User approval of Phase 2; decide whether to commit it.
2. Real two-session concurrency test (local Postgres or a throwaway Supabase project) for `fleet_approve_assignment` / `fleet_complete_assignment`; unless done, Phase 3 stays PASS WITH LIMITATIONS.
3. Phase 3 adds: eligibility+scoring (pure functions), `recommend` step that writes `recommended_truck_id`/`quoted_truck_id`/`recommendation` (never capacity), callback delivery worker using `callback_pending` + `fleet_ack_callback`, the real `POST /api/dispatch/requests` response (`recommended_truck`, `routing_method`).
4. Until then Member 3 must keep `DISPATCH_API_URL` empty (their mock stays in charge).

| 3–7 | Not started | | |
