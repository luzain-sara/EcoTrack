# Phase 6D.1 verification harness hardening — 2026-12-25

This is a separate record of the new, **unstaged** harness work. The seven previously staged documentation/corrective paths and all earlier corrective artifacts are preserved. `FINAL_INTEGRATION_REPORT.md`, `corrective/README-P0.md` and `PHASE_6D_READINESS.md` were read, not rewritten. This pass does not supersede their unresolved integration gates.

Baseline: `feature/truck-dispatch`, HEAD `58db93788edf94ba71f8b20af0606bc3ca8548ff`. Recovery branch `recovery/pre-final-integration-58db937-20261224` remains at that same checkpoint. No merge is in progress. No teammate branch, application business logic, migration, environment configuration or integration URL was changed. No commit, push, hosted request or actual fixture/browser workflow was executed.

## Changes in this pass

| Files | Correction |
|---|---|
| `backend/scripts/verification_safety.py` (new) | Shared inert-import safety, explicit write opt-in, configuration/target guards, no-redirect transport, failure aggregation, atomic fixture journals, paginated inventory, recursive cleanup, ownership checks and seed business snapshots. |
| `backend/scripts/demo_verify.py` | Moves execution behind `main` and opt-in; propagates failed checks; journals fixture identities before writes; checks exact scoped cleanup, seed snapshot and post-cleanup invariants. The existing intentional DM GPS refresh remains a write operation. |
| `backend/scripts/m3_contract_check.py` | Moves execution behind opt-in; preserves real adapter/routes; fails missing required guards/skipped deployment checks; records API-create intents; captures worker failures and refuses cleanup while workers remain active; checks recursive cleanup, seed snapshot and invariants. |
| `backend/scripts/fleet_browser_smoke.py`, `backend/scripts/fleet_driver_smoke.py` | Moves execution behind opt-in; propagates browser return codes, assertions, invariants and cleanup errors; checks reserved ports; stops owned writers before cleanup and checks ports again to detect a surviving listener; replaces ad hoc cleanup with exact recursive inventory/deletion and absence checks. |
| `backend/scripts/fleet_browser_smoke.mjs`, `backend/scripts/fleet_driver_smoke.mjs` | Only the final exit expression changes: any recorded failed check yields exit 1. Existing browser scenarios/selectors remain intact. |
| `backend/scripts/m2_010_concurrency_check.py` | Paginates history to an empty page, rejects malformed inventory/unsafe base URLs, checks namespace before any writes, journals all intended bins, validates both S4 race responses and eventual next-cycle identity, checks cleanup responses and reports residual/unreadable fixtures accurately. Retains cancelled history. |
| `backend/tests/test_fleet_verification_safety.py` (new) | Local negative controls and stateful transport models; 71 cases, no skips/xfails. |
| `docs/member2/PHASE_6D_1_HARNESS_REPORT.md` (new) | This separate record; no modification to the existing staged reports or artifacts. |

Five Python tools and two JavaScript runners changed, plus the new shared helper, test file and this report: ten paths total. All remain unstaged.

## Safety behavior and negative controls

The four formerly eager Python tools now import without reading credentials/configuration, launching processes or making requests. Missing `--i-understand-this-writes-fixtures` returns 2 before configuration access. Optimized Python is refused before access, preserving the meaning of existing assertions. Test/transport/cleanup failures return 1; exit 0 requires verified cleanup and no recorded failures.

Preflight rejects any enabled `DISPATCH_API_URL`, `COLLECTION_STATUS_URL`, `BIN_API_URL` or `BIN_FLEET_URL` in backend configuration/process overrides. It requires the expected Supabase project, matching frontend/backend project configuration, configured distinct scoped keys and consistent credential overrides. The browser frontend must target the owned local API. Direct HTTP helpers refuse redirects and remote cleartext/credential-bearing base URLs. Raw exception bodies and child stdout/stderr are suppressed; C010 emits check labels instead of arbitrary upstream response fragments.

Fixture journals use ignored `backend/.env.verification-*.local` files. They contain business identities and cleanup status, not passwords, bearer tokens or keys. These files are journals, not environment configuration loaded by the application. Writes are flushed/fsynced to a sibling temporary file and atomically replaced before proceeding. A replacement-failure control confirms the previous valid journal remains readable. Namespace collisions abort before ownership is claimed. An uncertain auth create is reconciled by the exact pre-recorded email; an existing account cannot be claimed. Failed/uncertain creates are not blindly retried.

Cleanup inventories every page, even when server page size is below the requested limit, follows visited descendant chains, and chunks IDs. It removes only the tagged requests/descendants, exact fixture trucks and verified intended accounts. It refuses deletion if a fixture request reserves a foreign truck or a foreign request occupies a fixture truck. Explicit account IDs are checked against journaled email ownership before account deletion. After deletion it verifies absence, seed business snapshots and capacity invariants. Seed comparison excludes volatile `updated_at`/truck `last_gps_at` fields. Inventory, deletion, residual-row, auth-ownership or invariant failures cannot produce exit 0.

| Local negative control | Required observed verdict |
|---|---|
| Failed browser child, raised cleanup error, dirty invariant, raised body error, or unverified cleanup through each actual Python `main` | Exit 1; injected secret text absent from output. |
| Failed recorded browser check through each actual JS final expression | Node exit 1; clean control exit 0. No browser launched. |
| Enabled integration URL, wrong project, duplicate key, frontend override/foreign API, unsafe base URL or redirect | Refusal before continuing; redirect never forwarded. |
| Lost create response after simulated commit | Intent already recorded; exact own account recovered/deleted, foreign account preserved. |
| Existing auth email or fixture namespace | No ownership claimed; no create or cancellation. |
| Three-level descendants with one-row server pages | Every own descendant removed; seed rows retained. |
| Foreign reservation in either direction, rejected delete, residual descendant or foreign auth ID | Failure; unsafe foreign deletion refused. |
| Active process/thread, occupied port, or exited launcher with surviving listener | Cleanup refused. |
| Missing RPC schema or incomplete/changed seed business data | Refusal or failed comparison. |
| C010 S4 create 500 or cancel 500 despite otherwise acceptable final state | Actual C010 `main` exit 1 in both simulated orderings. Clean cancellation-first and creation-first/409 controls exit 0. |

The C010 model executes deterministic serial orderings; it does not prove overlapping PostgreSQL transactions. These tests exercise harness verdicts/cleanup with stubs, not live dispatch or callback acceptance.

## Actual local verification

From `backend`:

```powershell
..\venv\Scripts\python.exe -m pytest -q tests/test_fleet_verification_safety.py tests/test_fleet_smart_bin_identity.py
# Final source: 85 passed, 0 skipped; exit 0 (71 new + 14 existing).
```

From repository root:

```powershell
node --check backend/scripts/fleet_browser_smoke.mjs
node --check backend/scripts/fleet_driver_smoke.mjs
# Each exit 0.
venv\Scripts\python.exe -m compileall -q backend/scripts/verification_safety.py backend/scripts/demo_verify.py backend/scripts/m3_contract_check.py backend/scripts/fleet_browser_smoke.py backend/scripts/fleet_driver_smoke.py backend/scripts/m2_010_concurrency_check.py backend/tests/test_fleet_verification_safety.py
# Exit 0.
git diff --check
# Unstaged tracked changes: exit 0. Existing staged patch whitespace findings are separate history.
```

Final broader backend result on the completed harness source: **1,489 passed, 8 skipped in 83.81 seconds; exit 0**. The eight unchanged skips are the pushed-shape/additive assignment-status or truck-identity variants in `test_collection_reconcile.py` (five) and `test_dispatch_cancel_reassign.py` (three). No skip/xfail was added by this pass.

The command used `pytest.main(['-q', '-rs'])` through an inline Python wrapper replacing `socket.socket.connect` and `connect_ex`: loopback addresses were allowed; other destination addresses raised `AssertionError` before connection. The wrapper changed only that test process. No environment file/configuration changes were involved. An initial overbroad guard also blocked Windows asyncio's loopback socketpair and caused `test_health` to fail (diagnostic exit 1; the broad attempt was stopped). Allowing loopback corrected the verification wrapper. An earlier focused attempt encountered the preexisting pytest temporary-directory ACL issue; a workspace-local temporary fixture resolved it before the passing runs. These diagnostic failures are not application regressions or successful negative controls.

## Preserved artifacts and remaining gates

The staged seven remain `FINAL_INTEGRATION_REPORT.md`, `IMPLEMENTATION_PLAN.md`, `INTEGRATION_HANDOFF.md`, `RUNBOOK.md`, `corrective/README-P0.md`, `corrective/combined_merge_member2_tests.p0-reviewed.patch` and `corrective/test_p0_authoritative_contradictions_review.py`. No unstaged edits were made to them. Original seven stale-completion regressions, four additional refusal regressions, both stronger compatibility patches, original teammate patch, corrected migration 011 permission harness/patch and earlier corrective README remain unchanged. `PHASE_6D_READINESS.md` remains preserved and untracked. The permission harness and P0 artifacts were not rerun or applied during this pass.

This work validates harness controls on the current 58db937 tree. It does not establish combined Member 1/3 acceptance or resolve Member 3's four parsing defects/callback timeout plan. Obtain the owner's corrected exact checkpoint, then rerun the unchanged original seven and four fail-closed regressions in the separately authorized integration environment. Preserve the stronger compatibility fixture and 42501-only permission harness with its negative controls.

Actual hosted fixture runs remain separately approval-gated. The new opt-in flag is an additional technical guard, not approval. Before such use, require a reviewed quiescent fixture window, manual migration/body/grant/auth-trigger verification and expected seed baseline. REST RPC presence/probes cannot prove migration 010 bodies/indexes/privileges or the migration ledger. No migrations were changed to satisfy harness checks.

A transport/delete failure can leave fixtures: the run fails and retains the journal for scoped manual recovery; it does not promise automatic rollback. If a worker/process remains active, cleanup is deliberately refused. A stuck non-daemon race thread may keep Python alive; this is not a total-deadline guarantee. C010 retains cancelled request/quote/audit history, does not approve trucks/check capacity, and still does not test completion/leftover/assistance races or prove transaction overlap. Those need the existing separately controlled PostgreSQL protocols. Actual browser runs, hosted smoke tests, migrations, live callbacks and integration URLs remain unexecuted/disabled by this pass.

Stop here. Review these unstaged harness changes separately from the existing seven staged paths before any later controlled integration. No commit, push or merge was performed.


## Checkpoint review supplement - 2026-12-26

The later stabilization adds four controls (75 safety cases total): full auth pagination/lost-account reconciliation and IPv6/wildcard listener detection. Together with the identity suite, the current focused run passed89 tests (exit0). The identity mock journals in its owned temporary directory. A local about:blank Edge/process probe exercised both actual smoke-script kill/removal expressions: writers stopped, profiles absent and ports free (2/2). No hosted smoke script or real session was run; profile filesystem removal remains best effort. All9 older ignored C010 journals match the prior mocked-listing-failure signature; retained without displaying contents or deleting them. Original pre-edit backups remain under stabilization/review/. See FINAL_INTEGRATION_REPORT.md for the accepted2364/29/0 scratch evidence and 28-path manual checkpoint review. Local .env remains unchanged with timeout20 and four URLs disabled.
