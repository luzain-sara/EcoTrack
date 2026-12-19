# Member 2 module — scoped instructions for Claude Code

Scope: the Fleet / GPS / Dispatch / Driver Portal module on branch `feature/truck-dispatch`.
No root `CLAUDE.md` exists on any branch **[VERIFIED 2026-12-19]**, so this file is scoped to `docs/member2/` instead of claiming the root (a root file would be merged into teammates' branches). It does not load automatically; to enable it, either start sessions with this file referenced or ask the team to add one line `@docs/member2/CLAUDE.md` to a root `CLAUDE.md`.

**Mandatory at the start of every phase, session and subagent brief: read this file in full.** Any prompt that starts a phase must explicitly say so; if it doesn't, read it anyway.

Read next: `REVIEW_FINDINGS.md` (binding design amendments), then `PRD.md`, `ARCHITECTURE.md`, `API_CONTRACT.md`, `IMPLEMENTATION_PLAN.md` (all in this folder).

## Phase restrictions and boundaries
- Work **one phase at a time** per `IMPLEMENTATION_PLAN.md`. At the end of each phase: run that phase's tests, update the progress log (section 10 of the plan), report PASS/BLOCKED honestly, **stop, and wait for the user's explicit approval** before starting the next phase.
- Phase 0 is documents only. No dependency installs, no application code, no external resources, no deployment before the user approves the relevant phase.
- Never commit, push, open a PR, or change git branches unless the user asks.
- Never record a test result you did not run. Distinguish *verified* from *proposed* in all docs.

## Ownership
- **Mine (create/edit freely):** `backend/app/fleet/`, `backend/tests/fleet/`, `backend/scripts/{seed_fleet,simulate_gps}.py`, `frontend/src/{pages/fleet,pages/driver,components/fleet}`, `frontend/src/lib/fleet*.js`, `frontend/tests/fleet/`, `supabase/migrations/002_member2_*.sql`, `supabase/tests/fleet.test.mjs`, `docs/member2/`.
- **Shared, additive edits only, announce first:** `backend/app/main.py`, `backend/.env.example`, `frontend/src/App.jsx`, `frontend/src/components/Layout.jsx`, `supabase/tests/package.json`.
- **Do not modify:** Member 3's `auth.py`, `config.py`, `schemas.py`, `services/*`, `routers/*`, migration `001_*`, their pages/tests. **Never touch** Member 1's code. Never overwrite another member's file.

## Engineering conventions
- Keep the established stack: FastAPI + Pydantic + supabase-py; React 19 + Vite + Tailwind 4 in **plain JS/JSX**; `pytest`, `node --test`. Do not add TypeScript, Vitest, Lucide, Redis, Celery, Kafka or new infra without asking.
- Capacity-changing logic lives **only** in Postgres functions called via `db.rpc()`; lock order is request → truck → assignment; never update `reserved_kg`/`current_load_kg` from Python with separate statements.
- Every `fleet_*` SQL function: `SECURITY INVOKER`, fixed `search_path`, exact-signature `REVOKE`, validate before the first write, lock requests→trucks→assignments in id order. Python never mutates request status/snapshot/capacity with plain statements.
- Integration keys: empty/unset keys never authenticate; keys are scoped per source. Callback payload is frozen to Member 3's schema; notes are templated.
- Preserve the JS/JSX stack and `node --test`; do not add TypeScript or Vitest.
- Ranking and eligibility are pure functions with unit tests; recommendation must never mutate capacity.
- Contracts are frozen to `API_CONTRACT.md`; change them additively and update the doc plus `INTEGRATION_HANDOFF.md` in the same change.
- Errors use `{"detail", "code"}`. Timestamps are UTC. No secrets in git; env-based config only (`backend/app/fleet/settings.py`).
- Drivers are restricted to their own truck's tasks (`404` otherwise). Serious-incident data must never enter this module.
- Structured logs for approvals, transitions and callback failures; no PII.

## Test commands (confirm in Phase 1; none run yet)
- Backend: `cd backend && pytest` (and `pytest tests/fleet`)
- Database functions: `cd supabase/tests && npm test`
- Frontend: `cd frontend && npm test && npm run lint && npm run build`

## Subagent coordination
- Parallelize **read-only** work only; the main agent consolidates and owns every decision and every file write in shared areas.
- One writer per file. Give each subagent a disjoint file list; do not let two agents edit the same file.
- Model choice: Haiku for file discovery/summaries; Sonnet for implementation, tests, docs; Opus for transaction/concurrency design, security review, algorithm changes. Consult the Opus advisor before consequential architecture changes.
- Subagent output is advisory: re-verify claims against the repository before relying on them. Do not spawn redundant agents.

## Progress tracking
After every phase, update section 10 of `IMPLEMENTATION_PLAN.md` (status, date, evidence incl. exact commands run and results, known gaps). Keep `INTEGRATION_HANDOFF.md` in sync with what is *verified*, not hoped.
