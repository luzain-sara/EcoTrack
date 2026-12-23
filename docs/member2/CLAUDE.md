# Member 2 module — scoped instructions for Claude Code

Scope: the Fleet / GPS / Dispatch / Driver Portal module on branch `feature/truck-dispatch`.
No root `CLAUDE.md` exists on any branch **[VERIFIED 2026-12-19]**, so this file is scoped to `docs/member2/` instead of claiming the root (a root file would be merged into teammates' branches). It does not load automatically; to enable it, either start sessions with this file referenced or ask the team to add one line `@docs/member2/CLAUDE.md` to a root `CLAUDE.md`.

**Mandatory at the start of every phase, session and subagent brief: read this file in full.** Any prompt that starts a phase must explicitly say so; if it doesn't, read it anyway.

Read next: `REVIEW_FINDINGS.md` (binding design amendments), then `PRD.md`, `ARCHITECTURE.md`, `API_CONTRACT.md`, `IMPLEMENTATION_PLAN.md` (all in this folder).

## Phase restrictions and boundaries
- Work **one phase at a time** per `IMPLEMENTATION_PLAN.md`. At the end of each phase: run that phase's tests, update the progress log (section 10 of the plan), report PASS/BLOCKED honestly, **stop, and wait for the user's explicit approval** before starting the next phase.
- Phase 0 was documents only. From Phase 1: install only from existing lockfiles, no external resources (no shared/real Supabase, no deployment), no migrations against anything but a throwaway local database, unless the user approves.
- Never commit, push, open a PR, or change git branches unless the user asks. (Phase 1 exception, granted by the user: one local docs checkpoint commit, a recovery branch and a local merge of `origin/rach-m3`. Phase 1 *work* is left uncommitted. Pushing was never authorised.)
- Never record a test result you did not run. Distinguish *verified* from *proposed* in all docs.

## Ownership
- **Mine (create/edit freely):** `backend/app/fleet/` (`settings, errors, constants, domain, schemas, deps, rpc, repository`, `routers/` [health, fleet, dispatch, driver], `integration/`), `backend/tests/test_fleet_*.py` and `backend/tests/fleet_helpers.py` (flat files, no `__init__.py`, to avoid name clashes with Member 3's tests), `backend/scripts/{demo_fleet,simulate_gps}.py` (demo drivers/trucks and headless GPS feed; `demo_fleet` writes generated passwords only to the git-ignored `backend/.env.demo.local`), `backend/scripts/demo_verify.py` (verifies the DM demo set; re-posts DM GPS), `backend/scripts/m3_contract_check.py` (Member 3's real client against our real routers + hosted DB; throwaway fixtures; refuses to run if an integration URL is set), `backend/scripts/fleet_browser_smoke.{py,mjs}` and `backend/scripts/fleet_driver_smoke.{py,mjs}` (local browser smoke tests; create/remove hosted fixtures), `backend/app/fleet/services/simulator.py` + `routers/simulator.py` (DEMO_MODE only), `docs/member2/screenshots/`, `frontend/src/{pages/fleet,pages/driver,components/fleet}`, `frontend/src/lib/fleet*.js`, `frontend/tests/fleet/`, `supabase/migrations/00[23467]_member2_*.sql` (007, Phase 6B corrective pass, REPLACES 004's `fleet_approve_quoted`: never re-run 004 after 007 without re-running 007), `supabase/seed/fleet_demo_seed.sql`, `supabase/tests/fleet*.test.mjs` (incl. `fleet_withdraw`, `fleet_recovery`), `supabase/tests/fleet_vectors.json` (eligibility vectors shared by pytest and the SQL tests), `docs/member2/` (incl. `RUNBOOK.md`).
- **Shared, additive edits only, announce first:** `backend/app/main.py`, `backend/.env.example`, `frontend/src/App.jsx`, `frontend/src/components/Layout.jsx`, `frontend/package.json` (test script only), `supabase/tests/package.json` (test script only).
- **Do not modify:** Member 3's `auth.py`, `config.py`, `schemas.py`, `services/*`, `routers/*`, migration `001_*`, their pages/tests. **Never touch** Member 1's code (`backend/app/smartbins/`, `backend/tests/{bins_*,test_smartbins_*}.py`, `hardware/`, `frontend/src/{pages/municipal,lib/smartBins.js,lib/municipal.js}`, migrations `008`/`009`, `supabase/tests/{smart_bins,smart_bin_dispatch}.test.mjs`; merged at `711c653` in Phase 6C.2): report required corrections instead. Their `lucide-react` / `recharts` dependencies are approved (6C.2). `frontend/tests/fleet/stubs/fleetPoll.js` is mine but Member 1 also edits it (name-keyed branches). Never overwrite another member's file.

## Engineering conventions
- Keep the established stack: FastAPI + Pydantic + supabase-py; React 19 + Vite + Tailwind 4 in **plain JS/JSX**; `pytest`, `node --test`. Do not add TypeScript, Vitest, Lucide, Redis, Celery, Kafka or new infra without asking.
- Capacity-changing logic lives **only** in Postgres functions called via `db.rpc()` (Phase 2); never update `reserved_kg`/`current_load_kg` from Python with separate statements. Lock order: read ids unlocked, then lock requests in id order, then trucks in id order, then assignments (see ARCHITECTURE §8).
- Every `fleet_*` SQL function: `SECURITY INVOKER`, fixed `search_path`, exact-signature `REVOKE`, validate before the first write, lock requests→trucks→assignments in id order. Python never mutates request status/snapshot/capacity with plain statements.
- Integration keys: empty/unset keys never authenticate; keys are scoped per source. Callback payload is frozen to Member 3's schema; notes are templated.
- Preserve the JS/JSX stack and `node --test`; do not add TypeScript or Vitest.
- Ranking and eligibility are pure functions with unit tests; recommendation must never mutate capacity.
- Contracts are frozen to `API_CONTRACT.md`; change them additively and update the doc plus `INTEGRATION_HANDOFF.md` in the same change.
- Errors use `{"detail", "code"}`. Timestamps are UTC. No secrets in git; env-based config only (`backend/app/fleet/settings.py`).
- Drivers are restricted to their own truck's tasks (`404` otherwise). Serious-incident data must never enter this module.
- Structured logs for approvals, transitions and callback failures; no PII.

## Test commands (confirmed working in Phase 1; see RUNBOOK.md for setup)
- Backend: `cd backend && ../venv/Scripts/python -m pytest -q` (Windows; `../venv/bin/python` elsewhere). My files: `tests/test_fleet_*.py`.
- Database: `cd supabase/tests && npm test` (runs Member 3's `migration.test.mjs` and my `fleet.test.mjs`).
- Frontend: `cd frontend && npm test && npm run lint`. **Build gotcha:** without `VITE_SUPABASE_URL`/`VITE_SUPABASE_ANON_KEY` Vite tree-shakes the whole app away (`isConfigured` is statically false), so a plain `npm run build` proves nothing. Build with placeholder public values in the environment (never in a file): `VITE_SUPABASE_URL=https://example-placeholder.supabase.co VITE_SUPABASE_ANON_KEY=placeholder npm run build`.
- Always capture each command's own exit code (`set -o pipefail`); never judge success from `| tail`.

## Subagent coordination
- Parallelize **read-only** work only; the main agent consolidates and owns every decision and every file write in shared areas.
- One writer per file. Give each subagent a disjoint file list; do not let two agents edit the same file.
- Model choice: Haiku for file discovery/summaries; Sonnet for implementation, tests, docs; Opus for transaction/concurrency design, security review, algorithm changes. Consult the Opus advisor before consequential architecture changes.
- Every subagent brief must start with: "Read docs/member2/CLAUDE.md first."
- Subagent output is advisory: re-verify claims against the repository before relying on them. Do not spawn redundant agents.

## Progress tracking
After every phase, update section 10 of `IMPLEMENTATION_PLAN.md` (status, date, evidence incl. exact commands run and results, known gaps). Keep `INTEGRATION_HANDOFF.md` in sync with what is *verified*, not hoped.
