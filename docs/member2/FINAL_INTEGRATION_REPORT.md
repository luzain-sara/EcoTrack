# Final coordinated integration — BLOCKED at pre-merge review

**Latest, 2026-12-26:** see "Final acceptance stabilization" at the end of this file. The local acceptance matrix passes there, nothing is merged, and the title and status lines below are history.

**Current status, 2026-12-25:** original seven P0 regressions now pass unchanged against exact new inputs 7b53db2/c3b457f. The broader mandatory malformed/contradictory-authority gate still fails in four demonstrated cases. No merge was started. See the resumption results at the end; earlier stopped/corrective results remain historical evidence.

Date: 2026-12-24. **No incoming checkpoint has been merged.** The user explicitly required stopping on an unsafe or ambiguous compatibility-patch hunk. Review found a lifecycle-masking test double and a false-positive permission assertion in the incoming local verification harness. No patch or implementation correction was applied automatically.

**Corrective-pass update (2026-12-24): F1 and F2 now have focused corrected local patch artifacts, validated in an isolated scratch tree. F3 is reproduced and classified as a final integration blocker.** The working branch still has no incoming merge or implementation change. Original staged report/documentation remain preserved in the index; this report update and new corrective artifacts are unstaged. The sections below retain the original stop review as dated history; the corrective results at the end supersede its “not reproduced/not applied in scratch” limits, not its no-working-branch-merge status.

## Repository and exact checkpoints

| Item | Verified value |
|---|---|
| Active branch | feature/truck-dispatch |
| HEAD / preserved Member 2 baseline | 58db93788edf94ba71f8b20af0606bc3ca8548ff |
| Exact authorized Member 1 input | f2665f216064bfdca10a8929705588b33ac14bf5 |
| Exact authorized Member 3 input | 19cd6a489162c96f009dfc62832f8886bca2fd06 |
| Recovery branch created | recovery/pre-final-integration-58db937-20261224, at 58db937 |
| MERGE_HEAD | Absent; no merge started |
| Existing work on entry | Untracked docs/member2/PHASE_6D_READINESS.md, preserved unchanged and left unstaged |
| Harness hardening on entry | No staged/unstaged tracked changes; no completed uncommitted harness corrections to checkpoint |
| Integrated incoming commits | None |

Fetched only the two authorized branches for review; resolved and inspected the exact hashes above, without substituting their tips. Both `git merge-base --is-ancestor 19cd6a4 f2665f2` and the reverse exited 1: neither checkpoint contains the other. Their shared `backend/app/services/dispatch.py` changes are byte-identical. Two controlled sequential no-commit merges would require the operator to commit the first before starting the second. No octopus/conflict workaround or automatic intermediate commit was attempted.

No hosted Supabase access occurred in this task. Existing integration URL settings were checked locally for disabled state only; all four remain empty. No credential values were printed, transmitted or regenerated. No firmware flashing, hardware verification, seed operation, hosted fixture, environment edit, commit or push occurred.

## Stop findings

### F1 — supplied patch fabricates a completed collection from approval

Source: exact `f2665f2:docs/proposals/combined_merge_member2_tests.patch`, first hunk, adding `RecordingDispatcher.get_status()` in `backend/tests/test_fleet_member3_contract.py`.

The proposed method answers:

```python
"status": "COLLECTED" if self.approve_calls else "PENDING_APPROVAL"
```

Approval is not completion. In `test_full_member3_flow_against_our_contract`, the first IN_PROGRESS callback therefore reads a fabricated terminal fleet status, with both descendant counts hardcoded zero, even though the fake has never modeled collection. This can make the new authoritative completion gate pass for the wrong reason. It conflicts with the user's explicit requirement that compatibility changes not hardcode success responses that hide integration defects.

**Reproduced locally:** extracted the exact proposed method from Git bytes, attached it to the existing class AST in memory, recorded a recommendation and called approve. The method returned COLLECTED and zero counts before any driver/collection transition. This pure in-memory check exited 0 and wrote no repository file or database data. An independent reviewer confirmed the finding.

Proposed correction, **not applied**: maintain explicit per-request fake state; recommendation initializes PENDING_APPROVAL, approve changes only to ASSIGNED, and the test explicitly advances to IN_PROGRESS/COLLECTED immediately before each corresponding simulated callback. Assert request identity on reads. Add a negative assertion that approval alone cannot satisfy authoritative collection. Keep the other test's callback-before-assignment refusal intact. This is a focused test correction, not a production behavior change.

### F2 — migration 011 real-PostgreSQL permission check can pass a successful forbidden UPDATE

Source: exact `f2665f2:supabase/tests/realpg/check_011_populated.mjs`, check named `restricted permissions: anon and authenticated are really refused (SET ROLE), service_role works`.

```javascript
try {
  await c.query('update public.smart_bin_collection_cycles set follow_up_checks = 9');
  assert.fail(`${role} could update`);
} catch (e) {
  assert.match(e.message, /permission denied|violates|update/i);
}
```

If UPDATE unexpectedly succeeds, assert.fail throws a message containing `update`; the catch accepts that message and reports success. A constraint violation would also be accepted without proving a permission denial. The claimed UPDATE-authorization part of this compatibility check is unreliable. This is a verification defect, **not evidence that hosted or local grants are actually wrong**.

**Reproduced locally:** a standalone Node assertion control-flow check modeled a successful UPDATE and showed the catch accepting its own assert.fail. Exit 0, no database/server/network involved. Independent reviewer identified and reviewed the exact source.

Proposed correction, **not applied**: use assert.rejects with a narrowly checked PostgreSQL permission-denied SQLSTATE (42501), placing the failure for unexpected success outside any catch that accepts it. Keep savepoint recovery separate. Add a negative control where UPDATE is permitted and ensure the permission test fails. Do not rely on the currently reported 10/10 real-PostgreSQL result as complete privilege evidence.

### F3 — additional preexisting authoritative lifecycle limitation

Exact `19cd6a4:backend/app/services/collection_reconcile.py`, `check_collected()` returns None when the authoritative fleet request status is not COLLECTED. On the ordinary ASSIGNED/IN_PROGRESS complaint callback path, None allows the existing COLLECTED report to resolve the complaint. Thus a stale report may still resolve despite the fleet now reporting OPEN/IN_PROGRESS. The new descendant protections apply when the authoritative root is COLLECTED; they do not establish freshness on every completion path.

This is a source-reviewed, preexisting broader limitation, distinct from the four requested corrections. It was not reproduced through a combined runtime here. Report to Member 3 for a focused regression and a decision on refusal when authoritative collection is not confirmed. It does not justify changing teammate production logic without coordination.

## Four-blocker review of the exact incoming trees

Two separate reviewer agents performed read-only reviews; the main agent checked key source paths and the stop reproductions. No Opus review is claimed. The original four corrections appear implemented from static review; their combined runtime verification remains unexecuted.

| Area | Review finding |
|---|---|
| FOLLOW_UP_OPEN | Shared client preserves structured reason. Only OPEN_FOLLOW_UP holds PENDING_SEND without consuming ordinary attempts, with capped backoff and durable hold history. CHAIN_TOO_DEEP/MALFORMED and missing/unknown reasons park FAILED and require attention; no automatic endless retry. Frozen payload/key retained |
| Historical recovery | FleetClient reads pages until empty, deduplicates IDs, and fails safely at 30-page bound rather than returning incomplete history. Matching requires exact SMART_BIN source, bin and cycle reference; multiple distinct matching IDs fail REFERENCE_AMBIGUOUS. Competing ACTIVE_REQUEST_EXISTS never supplies an adopted identity. Terminal replay and expired-lease uncertainty preserve original frozen identity |
| Partial complaints | For authoritative COLLECTED, counts are consumed; unknown counts fail closed. Open/cancelled descendants advance VERIFIED along existing transitions to IN_PROGRESS, never automatic RESOLVED. Cancelled work produces officer notes/audit attention; genuinely complete counts permit final resolution. Existing identity/history/notification behavior is retained by the adoption path. F3 is a separate limitation |
| Finalized 011 | Legacy OFFICIAL rows with unknown attribution remain unchanged and valid; no fabricated author/timestamp or backfill. New insert or transition gaining OFFICIAL requires attribution. Existing cycle/payload/lifecycle guards preserved; time/note frozen. estimate_entered_by remains mutable to support FK deletion; that also permits service-role reassignment and is a documented limitation. Backend-only function revokes present |

Reviewed all ten reported real-PostgreSQL 011 compatibility scenarios: populated-row preservation, legacy quantities, ordinary poller updates, freezing/new attribution/count constraints, lifecycle, permissions, reruns, 010 compatibility and draft negative controls. F2 invalidates part of the permissions verdict. The separate PGlite suite contains additional preservation/privilege assertions; neither suite was executed in this stopped task.

## Compatibility patch: hunk-by-hunk disposition

Read the exact patch through `git show f2665f2:docs/proposals/combined_merge_member2_tests.patch`; no Windows text-pipeline transfer or git apply was performed. The patch changes only three test files, no production code/migration. None of its changes was already present in the baseline. No new skip/xfail or removed safety assertion was found, but F1 is an explicit masking concern.

| Hunk | Disposition |
|---|---|
| RecordingDispatcher.get_status | **Unsafe/ambiguous as supplied; stop.** Needs explicit fake lifecycle described in F1 |
| Engine bridge get_status | Appropriate: invokes the real scoped GET route and asserts HTTP 200, rather than manufacturing a result |
| Phase 6C auto_rearm import and fixture arguments | Explicit opt-in for tests exercising the optional auto-rearm configuration; retain independent shipped manual-rearm-default coverage |
| Old FAILED expectation → held/PENDING_SEND, attempts=0, follow_up_checks=1 | Stronger corrected-contract assertions, appropriate after integration. Its old defect-description docstring also needs updating |

Safe hunks were not partially applied after the unsafe-hunk stop gate. Proposed fixes require operator direction before continuation.

## Merge conflicts and migrations

No merge conflicts occurred because no merge was started. Anticipated integration areas are both package test-script lists; retain the union of existing Member 2 and incoming Member 1/3 entries. No blanket ours/theirs resolution is appropriate. Preserve current migration 010 and its tests/harness; the Member 1 input does not contain 010.

Intended isolated-local verification chain:

`001 → 002 → 003 → 004 → 006 → 007 → 005 → 008 → 009 → 010 → 011`

Source comparison: 001–009 are byte-identical between Member 2 baseline and exact Member 1 input. Therefore previously applied 001–004 and reviewed 005–009 were not rewritten by that input. Existing 010 remains unchanged at HEAD. Incoming 011 depends on 009 only and touches smart-bin cycles/guards rather than fleet functions or capacity; from code review it does not overwrite 010 protections. RLS/grants/triggers/constraints still need actual complete-chain checks after integration. No local database chain was executed and no private harness chain was extended during this stop.

The optional unnumbered reading-identity proposal remains unnumbered and unapplied. Future local harness invocations must explicitly disable proposal loading where the runner defaults to including it; final acceptance must not silently depend on that proposal.

## Verification results, exits and omissions

| Check | Actual execution/result |
|---|---|
| Fetch authorized refs | Executed, exit 0 |
| Resolve exact commits | Executed with quoted commit peel syntax, exit 0 |
| Both ancestry checks | Executed, exit 1 each = independent checkpoints, not a test failure |
| Recovery branch creation | Executed, exit 0; points to 58db937 |
| F1 in-memory exact-method reproduction | Executed, exit 0, demonstrated terminal answer after approval alone |
| F2 local Node control-flow reproduction | Executed, exit 0, demonstrated false-positive assertion handler |
| Local integration URLs disabled check | Executed, true; no secret output or HTTP request |
| Backend complete pytest | **NOT RUN: pre-merge safety stop**; no combined tree |
| SQL complete regressions / 011 10 checks | **NOT RUN: same stop**, F2 additionally requires correction |
| Frontend tests / lint / configured build | **NOT RUN: same stop** |
| Local browser 56 workflows | **NOT RUN: same stop** |
| Member 1/3 PostgreSQL 13 races | **NOT RUN: same stop** |
| Member 2 private PostgreSQL / negative control | **NOT RUN this task: same stop**; earlier results remain historical evidence only |
| Harness safety regressions | Only the two pure local reproductions above; full suite **NOT RUN** |

The teammate-reported baseline (2,121 backend passed/21 skipped; 645 SQL; 291 frontend; 56 browser; 13 PostgreSQL; 10 migration 011) was not reproduced. There are no new pass counts to compare, no forced count matching, no suppressed failures and no newly added skips/xfails. Counts must be measured after both exact checkpoints, the safe compatibility adjustments and any approved harness corrections are combined. Existing test skips/reasons cannot be restated as current execution evidence.

## Hosted and hardware boundaries

This task performed no hosted queries, even read-only ones. `PHASE_6D_READINESS.md` remains the historical 2026-12-23 readiness audit, not a fresh hosted-state claim. Before later hosted authorization, rerun the catalog/ledger/RPC/grant/auth-trigger/capacity/identity/descendant preflights documented there. Its old-011 condition that OFFICIAL count must be zero is superseded **for the reviewed new 011**: legacy unattributed rows are intentionally supported unchanged. Inspect their count/state, but do not fabricate attribution or treat nonzero count alone as an application blocker. Review actual target data and exact migration again before application.

Local frontend/backend with existing Supabase remains the intended topology; public hosting is not required. Keep all integration URLs disabled and existing five scoped credentials unchanged. Hardware flashing/assembly/calibration and physical GPS/dual-bin verification were not performed. Compilation, mocks or source review cannot establish them.

## Required next actions and manual checkpoints

1. Obtain direction to replace the unsafe fake lifecycle hunk and correct the incoming 011 permission test (or ask its owner for a corrected exact checkpoint). Add a negative control proving permission-check unexpected success fails. Coordinate F3's stale-completion case with Member 3.
2. Re-review resulting exact inputs and stop findings before the first merge. Preserve readiness report and recovery branch. No separate harness-hardening commit is currently needed: there was no such uncommitted implementation on entry.
3. After clearance, perform first controlled merge of exact Member 1 checkpoint (or separately authorized replacement), resolve package lists by union, and run appropriate first-merge checks. **Stop with MERGE_HEAD present for the operator's manual intermediate commit.** Only then can the second independent exact Member 3 merge begin.
4. Apply only reviewed necessary compatibility hunks through a byte-preserving temporary patch and safe three-way application; replace F1 rather than copying it. Re-review index/worktree, preserve all module behavior and run full combined matrix including 011 in the private chain, with optional reading identity disabled.
5. Produce an updated actual integration report, stage only verified intended changes, then stop for final operator approval. Hosted preflight/migrations/fixtures/configuration remain separate authorization gates.

**No integration commit is ready now.** The following are future manual checkpoint templates, NOT commands to run on the current documentation-only state:

```powershell
# After first reviewed merge and checks, with its resolved index and MERGE_HEAD present:
git status
git diff --cached --stat
git diff --cached --check
git commit -m "Merge exact Member 1 checkpoint and preserve Member 2 safety"
# Do not start second merge until that manual commit succeeds.
# After the second exact merge, corrected compatibility changes and full combined checks:
git status
git diff --cached --stat
git diff --cached --check
git commit -m "Complete coordinated Member 3 integration and verify combined workflows"
git push origin feature/truck-dispatch
```

Neither commit nor push was executed. The recovery branch is a safety anchor, not an instruction to reset. Review stop findings before authorizing continuation.

## Corrective pass: completed test/harness work and actual verification

The exact three inputs were composed by file-level three-way source reconciliation in an ignored scratch directory, `venv/integration-corrective-scratch/`. No git merge, checkout, worktree branch change or commit was performed. Source line endings were normalized only in scratch; both package test lists were retained. The scratch `docs/INTEGRATION_GUIDE.md` has an unresolved documentation conflict, outside the modules used by these focused tests. All actual test/production modules used by the focused suites were conflict-free. No production business logic was corrected, including Member 3's stale-completion path.

### F1 correction

Prepared [corrected compatibility patch](corrective/combined_merge_member2_tests.corrected.patch) and preserved the [original patch](corrective/combined_merge_member2_tests.original.patch) byte-for-byte. The replacement retains all reviewed safe hunks and fixes the lifecycle instead of manufacturing completion:

- Recommendation starts PENDING_APPROVAL; approval records ASSIGNED, never COLLECTED.
- Explicit assignment transitions permit ASSIGNED → ACCEPTED or EN_ROUTE, ACCEPTED → EN_ROUTE, then ARRIVED. Skipping straight to ARRIVED is refused.
- complete() requires ARRIVED and separately establishes COMPLETED/COLLECTED. It retains explicitly supplied open-follow-up counts.
- Unknown request identity is rejected; counts are initialized state, not a forced terminal-success answer.
- The happy-path test advances the simulated driver before each callback and retains its original identity, approval, citizen-privacy, idempotency and resolution assertions.
- The engine bridge uses the actual scoped GET route, and its scripted approval/start/completion actions now also update the authoritative read-model status. This avoids depending on F3 to make an OPEN row appear complete.
- Existing partial-collection tests exercise the actual Member 3 callback route and unknown/open/cancelled count behavior. No skips, xfails or reduced expectations were introduced; the old hold-test docstring was corrected.

The added negative regression rejects completion before ARRIVED and rejects skipped transitions. A separate mutation restored the old immediate-COLLECTED getter **only in scratch**; the regression then failed on the first post-approval status assertion. The mutation was restored in finally. This is meaningful negative-control evidence, not a green test that simply asserts the old defect exists.

### F2 correction

Prepared [permission harness patch](corrective/migration011-permission.corrected.patch) against exact f2665f2, plus its complete [corrected script for inspection](corrective/check_011_populated.corrected.mjs). The script must execute at its original `supabase/tests/realpg/check_011_populated.mjs` location, not from the documentation directory, because imports/fixtures are relative.

The corrected helper uses assert.rejects with exact SQLSTATE 42501. A successful UPDATE generates an uncaught test assertion rather than being caught as a database denial. Unrelated errors fail their SQLSTATE comparison. The test verifies current_user for anon/authenticated, uses savepoints to recover after expected SQL errors, checks all protected-row snapshots unchanged after each transaction, and checks trigger-function privileges. service_role performs both SELECT and an actual one-row UPDATE RETURNING the intended ID; rollback restores the snapshot.

Two new controls execute on the real isolated PostgreSQL server:

1. Temporarily grant SELECT/UPDATE to anon and disable RLS **inside a disposable transaction** so an UPDATE reaches the real target row. The denial helper fails with “Missing expected rejection”; the control verifies that failure and the actual 2099 timestamp written, then rolls back the injected privilege/RLS/data changes and verifies the original snapshot.
2. Execute SELECT 1/0 under authenticated. Its actual 22012 error must make the helper fail rather than pass as 42501. Rollback and snapshot checks follow.

No migration, table grant or row in the repository's real/shared database was changed. The existing 011 migration is unchanged; these controls never weaken it to obtain a pass.

### Actual results and exit codes

| Execution | Actual result | Exit |
|---|---|---|
| Final focused scratch Python suite: corrected three compatibility files + test_partial_collection.py | 109 passed, no skips | 0 |
| Lifecycle negative control restoring immediate-COLLECTED getter | New post-approval status assertion failed, one selected test | 1 expected |
| Corrected complete populated-data 011 harness, actual 010 → 011 files included | PostgreSQL 17.12; 12 checks passed, including the two new controls and prior draft controls | 0 |
| Desired stale-completion safety regressions through real callback routes | Seven failures, all HTTP 200 / RESOLVED despite authoritative non-completion | 1, **unresolved production defect** |
| Corrected patches checked/applied to fresh temporary base files | Both apply cleanly; resulting normalized content equals tested scratch files | 0 |
| Original teammate patch comparison | Exact Git bytes unchanged | 0 |

An initial patch-file transfer used Windows CRLF and failed application to LF base files; final corrected patches were rewritten as UTF-8 LF and passed check/application. A first offline dependency attempt was blocked by incomplete npm cache; exact incoming locked packages were then installed into scratch only, without install scripts. No credentials or .env were copied, and child Python settings were explicitly blanked. npm registry package access was the only dependency network access; no hosted Supabase data was accessed. The original staged documentation/index and readiness report were not changed by these operations.

Independent read-only reviewer inspected both corrections and controls after testing and found no blocking correction defect. It did not execute the tests itself. The real PostgreSQL populated-data harness exercises the incoming automatic-grant setup; both anon/authenticated roles are checked, but a separate no-automatic-grants run was not performed. The complete combined project/browser/concurrency matrix was not run in this focused task.

## F3: confirmed stale-completion production blocker

**Classification: final integration blocker (high severity lifecycle/data-integrity defect), not a nonblocking note.** Read-only investigation now includes executable API reproductions. No Member 3 production code was edited.

Affected exact input: `19cd6a489162c96f009dfc62832f8886bca2fd06`:

- `backend/app/routers/integrations.py`, `collection_status()`: ordinary ASSIGNED/IN_PROGRESS completion path.
- `backend/app/services/collection_reconcile.py`, `check_collected()`: returns None whenever authoritative request_status != COLLECTED, allowing the ordinary resolution path to continue.
- `refresh_truck()` may observe withdrawal/current truck but is best effort and does not refuse completion. `dispatch_flow.reconcile()` is a separate officer action; its existence does not make this callback safe.

### Preconditions and reproducible sequence

Use the exact scratch tree and [seven desired-safety regressions](corrective/test_stale_completion_reproduction.py). They use real complaint/dispatch/callback routes with the established local FakeDatabase and stateful fleet service double; this is **not** a hosted or SQL-concurrency reproduction.

1. Citizen submits an ordinary complaint, officer verifies, requests dispatch and approves. Preserve complaint ID and fleet request ID.
2. Keep fleet authoritative state ASSIGNED, or withdraw its assignment (OPEN), or start the driver (IN_PROGRESS).
3. Optionally first deliver legitimate IN_PROGRESS so the complaint is already IN_PROGRESS, then withdraw/reassign the same request to a new truck. Another case includes an open leftover while the authoritative parent is IN_PROGRESS.
4. Deliver a valid-key COLLECTED callback naming the same complaint/request but without a current authoritative completed collection.

**Expected:** HTTP 409/refusal, no RESOLVED transition, no resolution history/notification, and preservation of current authoritative assignment/complaint identity.

**Observed in all seven cases:** HTTP 200, `{"status":"RESOLVED"}`, complaint falsely RESOLVED. The test keeps the desired 409/no-resolution assertion and therefore fails; it is not skipped or marked xfail.

The seven cases cover initial complaint ASSIGNED with fleet ASSIGNED/OPEN/IN_PROGRESS; initial complaint IN_PROGRESS with fleet OPEN/IN_PROGRESS; an obsolete report after reassignment to another truck; and authoritative IN_PROGRESS with an open follow-up. The callback identifies the request, not the assignment generation; reuse of the same request across reassignment lets an obsolete completion pass identity checks unless current lifecycle is confirmed. No request ID or capacity mutation is needed for the false resolution; complaint lifecycle/history/notifications can incorrectly advance. This is not an authorization-key bypass: it requires an otherwise authorized, matching delayed/obsolete report.

The new partial-collection protections work when the authoritative parent is COLLECTED: open/cancelled counts prevent resolution, missing counts fail closed, and legitimate final collection resolves. The existing test_partial_collection suite covers these cases and duplicate/out-of-order reports after proper collection. It does not protect the seven non-COLLECTED authoritative states; check_collected returns before enforcing those conditions. A later IN_PROGRESS callback cannot repair false RESOLVED because stale callbacks are intentionally ignored after resolution.

### Minimal proposed owner correction and required regressions

Member 3 should make ordinary COLLECTED handling fail closed unless the current authoritative record confirms collection. For non-COLLECTED/awaiting/withdrawn/inconsistent assignment state, return an appropriate refusal such as COLLECTION_NOT_CONFIRMED and do not resolve. Continue requiring exact source/complaint/request identity and both valid descendant counts; reject missing/malformed counts and withdrawn or incompatible assignment state. Reuse the existing VERIFIED reconciliation validation rather than adding a second divergent lifecycle policy. Do not relax status transitions or accept callback text as authoritative evidence.

Required owner tests: the seven supplied regressions; wrong/old request identities; CANCELLED/DECLINED or newly reassigned assignment; unreadable/unknown fleet state; malformed counts; partial open/cancelled descendants; legitimate COMPLETED/COLLECTED with zero counts; duplicate complete callbacks; stale IN_PROGRESS after actual resolution; unchanged history/notifications on each refused report. Re-run exact real-route integration and callback retry/requeue behavior after the owner's fix. No owner correction is included in this pass.

## Corrective artifacts, preservation and continuation

Exact new files prepared under `docs/member2/corrective/`:

1. README.md (execution/application instructions and limits).
2. combined_merge_member2_tests.original.patch (preserved exact original).
3. combined_merge_member2_tests.corrected.patch (three test-file changes only).
4. migration011-permission.corrected.patch (one verification-harness file only).
5. check_011_populated.corrected.mjs (complete corrected harness inspection copy).
6. test_stale_completion_reproduction.py (intentionally failing desired-safety regressions).

Only FINAL_INTEGRATION_REPORT.md was updated outside those new artifacts. The three previously staged documentation updates, original staged report snapshot, recovery branch and untracked PHASE_6D_READINESS.md are preserved. Corrections are left unstaged for review. No production/migration/environment files in feature/truck-dispatch were edited; HEAD remains 58db937 and MERGE_HEAD is absent.

Next: send the confirmed F3 reproduction to the Member 3 owner through the operator's normal coordination (no message was sent by this agent). Obtain a corrected authorized checkpoint, review its minimal production fix, and run the supplied red tests to green before clearing final readiness. F1/F2 artifacts are prepared for later controlled application; do not reapply the unsafe original. Then obtain explicit authorization for controlled branch integration, preserving the manual intermediate commit boundary between independent checkpoints. Full combined tests, browser/concurrency, hosted preflight and subsequent hosted-write/configuration phases remain separate gates. No integration commit or push is ready from this corrective pass alone.

## Resumption and mandatory P0 verification — 2026-12-25

### Exact inputs, ancestry and preservation

Fetched authorized refs and reviewed exact commits:

- Member 3: `7b53db2d9469a866986d3a0831a875b0b4c80ddb` (12 changed files since 19cd6a4).
- Member 1: `c3b457fc28a8432fffdaac40a5c54f51b595a0c5` (15 changed files since f2665f2).
- Both ancestry checks exit 1: neither contains the other. Sequential no-commit merges would require a manual intermediate commit.

All changes since the old inputs were reviewed, including complaint conditional-write semantics, router/reconciliation logic, FakeFleet and regression changes, real-route tests, documentation, and Member 1's committed compatibility doubles. No supabase migration/harness changes occurred in the new Member 1 delta. Existing Phase 6D.1 hosted verification harness hardening is still outstanding; no uncommitted or incoming work establishes its completion.

HEAD and recovery/pre-final-integration-58db937-20261224 remain at 58db937. MERGE_HEAD remains absent. Preserved original staged documentation, all prior report content/corrective artifacts and the unstaged readiness report. Production and migration files in the working branch were not changed. The latest scratch tree is `venv/resumption-p0-scratch`, isolated from hosted configuration and ignored by Git.

### Original seven: exact required gate passed

Copied the original seven regressions byte-for-byte from `docs/member2/corrective/test_stale_completion_reproduction.py`; verified equality before and after testing. No replacement with teammate tests, assertion edits, xfails or skips.

**Result: 7 passed, 0 failed, 0 skipped; pytest exit 0.** Restoring the exact 19cd6a4 production router/reconciliation files only in scratch made all seven fail (exit 1), including obsolete reassignment/open-follow-up cases. New exact production content was restored in finally. This is a meaningful negative control of the P0 correction, not an assertion rewritten around its new behavior.

The flat-record P0 correction now requires matching complaint/request/source identity, COLLECTED, COMPLETED assignment, truck identity and valid zero descendant counts. It uses one authoritative read per completion callback. Status changes additionally compare previous complaint state, cancellation-null state and expected dispatch request before writing history/notifications. Owner tests cover reassignment, cancellation, duplicate/stale reports, partial work, unavailable/malformed flat fields, and simulated concurrent interleavings. These are route/fake-database checks, not genuine concurrent PostgreSQL proof.

### Remaining mandatory gate failure: contradictory evidence is normalized away

**High-severity final integration blocker under the user's explicit malformed/contradictory-state requirement.** The original stale non-completion bug is corrected; this is an additional, narrower parsing gap. Independent source review and main-agent real-route tests agree.

Exact affected functions: `backend/app/services/dispatch.py:interpret_fleet_status()` and `_TRUCK_CODE`, consumed by `backend/app/services/collection_reconcile.py:_read()/decide()/verify_completion()` and `backend/app/routers/integrations.py:collection_status()` in 7b53db2.

Starting with an approved complaint and otherwise complete, matching fleet record with zero follow-ups, each of these authoritative responses was delivered through the real callback route:

1. Top-level assignment_status=COMPLETED, but nested assignment.status=CANCELLED and another truck ID. Nested contradiction is ignored.
2. Invalid top-level assignment_status=INVALID, but nested assignment.status=COMPLETED. Invalid evidence is replaced by the fallback.
3. truck_id containing a terminal newline (`TR-002\n`). Regex match with `$` accepts it; the invalid value remains available to completion validation.
4. cancelled_at=true. Non-string cancellation metadata is normalized to None rather than refused as malformed.

**Actual:** all four returned HTTP 200 / RESOLVED and each added two lifecycle-history rows and two notifications from the initially ASSIGNED state. **Expected:** retryable refusal, no state/history/notification change. The desired refusal assertions remain intact: **4 failed, pytest exit 1**. Reproduction artifact: [test_p0_authoritative_contradictions_review.py](corrective/test_p0_authoritative_contradictions_review.py). It supplements rather than modifies the original seven.

The current finalized Member 2 GET emits flat canonical fields, so conflicting nested fields are defensive validation scenarios rather than evidence that normal GET produces corrupt data. Nevertheless missing/malformed/contradictory authority is explicitly a mandatory gate in this task; the malformed truck/cancellation cases demonstrate that accepted “valid” identity/evidence is not strict. Do not silently waive this requirement.

Proposed owner correction, not applied: distinguish absent legacy fallback from explicit invalid/contradictory top-level evidence; reject inconsistent duplicated assignment/truck representations. Validate truck code with full-string matching against the agreed contract and validate cancellation field shape before normalization. Preserve the existing fail-closed identity/count checks and compare-and-set complaint writes. Add these four regressions plus malformed nested types/foreign truck contradictions and verify valid canonical records/approved legacy shapes still work. No teammate business logic was changed here.

### Callback budget, retry and nested-call review

- Member 3 lookup defaults to 15-second read/write/pool timeouts and connect=min(timeout,5)=5 seconds. Only connection errors/timeouts retry once; read/write/pool errors do not synchronously retry.
- Exactly one fleet GET occurs per COLLECTED callback; completion passes its known info into refresh_truck, avoiding a second lookup. That GET path does not deliver callbacks, so no synchronous recursive callback loop was found.
- Failed first connect (up to 5 s), then successful connect (up to 5 s) and slow read (15 s) can nominally take about **25 seconds before database/audit work**, with other per-phase timing also relevant. There is no overall receiver deadline. Proposed outer CALLBACK_TIMEOUT_SECONDS=20 is **not a proven total receiver budget**.
- Current default 5 seconds is also insufficient for a slow authoritative lookup. Keep actual configuration unchanged/URLs disabled. Before later live approval, either enforce a total receiver/lookup+retry budget comfortably below 20 with bounded DB work, or explicitly review a larger outer timeout with its database margin. Merely choosing 20 (or another number) does not create a total deadline; no precise safe wall-clock bound was demonstrated.
- Member 2 maps HTTP 409 and transport/timeout errors to retry, preserving pending state. Eight attempts/backoff up to 300 seconds and parked visibility/admin requeue remain. SQL acknowledgements compare the sent status before clear, so an old IN_PROGRESS delivery cannot clear newer COLLECTED. Identical-status concurrent deliveries are idempotent; this is compare-and-clear by status, not an independent generation token.
- Callback/recovery focused suite: **82 passed, exit 0**. Source/SQL review and fake RPC/API tests support the above, not a new live scheduler or hosted concurrency demonstration. Duplicate completion/refusal-history behavior is additionally covered by the 236 Member 3 tests below.

### Updated patch and permission harness review

Incoming c3b457f compatibility patch now contains only the Phase 6C auto-rearm/hold adjustments; these remain appropriate but its old defect-description docstring is stale. The omitted RecordingDispatcher/bridge changes were committed upstream, not upgraded to the stronger corrective state machine. The incoming getter still reports COLLECTED/COMPLETED immediately after approval; do not accept it as replacing our negative-tested lifecycle fixture.

Prepared a separate [P0-reviewed compatibility patch](corrective/combined_merge_member2_tests.p0-reviewed.patch) without modifying prior artifacts. It retains explicit assignment transitions, ARRIVED-gated completion, identity validation and the premature-completion regression; adds a stable truck identity required by the new receiver; uses the real scoped GET bridge, accurate scripted status changes and an actual COMPLETED-assignment fixture. Its completion assertion is unconditional, with no legacy count-unavailable early return. Three files/tests only, no skip/xfail or production/migration edits. **26 passed, exit 0.** Restoring immediate-COLLECTED only in scratch made the negative regression fail (exit 1); corrected contents restored afterward. This is a prepared artifact, not an applied working-branch change. Future incoming conflicts need individual three-way review.

Incoming permission harness is unchanged from the unsafe f2665f2 version. Preserved and reran our corrected 42501-only harness with both real permission negative controls, protected snapshots and actual service_role UPDATE. **PostgreSQL 17.12: 12 checks passed, exit 0; actual local 010/011 present.** The original draft and NOT VALID draft negative controls also passed. The harness starts/stops a fresh local cluster; no hosted DSN/data or existing service used. The unnumbered reading-identity proposal was not loaded. Existing-data PGlite suite independently passed **18 tests, 0 skipped, exit 0**, including the real full chain and reruns. Migration 011 remains additive, legacy OFFICIAL quantities unchanged/no invented attribution; no migration file was edited.

### Actual verification matrix and blocked full acceptance

| Check | Actual result / exit |
|---|---|
| Original seven, unchanged | 7 passed, 0 failed/skipped; 0 |
| Old implementation negative control against those seven | 7 failed as expected; 1 |
| Owner completion regressions + real-route contradictions + partial collection | 236 passed, 0 skipped; 0 |
| Additional malformed/contradictory authority gate | 4 failed, real false resolution/history/notifications; 1 |
| P0-adapted stronger compatibility tests | 26 passed; 0 |
| Premature-completion getter mutation | One selected regression failed as expected; 1 |
| Callback/recovery focused tests | 82 passed; 0 |
| Corrected real PostgreSQL 011 populated/strict-permission harness | 12 passed; 0 |
| SQL 011 populated-data compatibility suite | 18 passed, 0 skipped; 0 |

Full backend/SQL/frontend suites, lint/build, local browser workflows, Member 1/3 PostgreSQL concurrency, Member 2 concurrency/negative-control rerun and broad hosted-harness safety regressions were **NOT RUN this resumption** because sections 2–5 did not pass completely and no working-branch integration was authorized by that failed condition. No skipped check is represented as a pass. The 2,221 passed/21 skipped teammate combined backend count is reported context only; no full-run count comparison is available. This focused matrix cannot establish complete three-module demo readiness.

### Merge disposition, exact work state and operator instructions

No merge or working-branch patch application was performed. The strict additional P0 gate remains blocked; independent checkpoint ancestry and staged/unstaged work would also require a deliberate checkpoint plan. No merge conflicts were created. Scratch overlap conflicts were resolved only where normalized incoming production content was proven identical; all executed modules were conflict-free. The old readiness report remains dated history, not a new hosted preflight. Phase 6D.1 smoke/verification harness hardening is still outstanding; local 011 permission correction is not that whole phase.

Intended staging for this resumption is only the updated FINAL_INTEGRATION_REPORT.md and three new artifacts: corrective/README-P0.md, corrective/combined_merge_member2_tests.p0-reviewed.patch, corrective/test_p0_authoritative_contradictions_review.py. Existing IMPLEMENTATION_PLAN, INTEGRATION_HANDOFF and RUNBOOK staged updates remain intact; previous corrective artifacts and PHASE_6D_READINESS remain unstaged/untracked as received. No application, migration or environment edit is staged. HEAD/recovery remain 58db937, MERGE_HEAD absent.

Final check: seven staged paths (the four documentation paths plus three new artifacts), no unstaged tracked changes. Original readiness/corrective files remain untracked. The new patch passed clean-base `git apply --check` and is UTF-8 LF. `git diff --cached --check` exits 2 solely on the patch artifact's required single-space blank context lines and final blank context, treating the patch itself as ordinary text; do not strip these lines and invalidate the unified diff. The report and executable reproduction have no such whitespace finding.

Next: ask the owner to resolve the four parsing cases and clarify/approve a bounded callback timeout plan, then rerun both the unchanged original seven and these new refusal assertions. Preserve the stronger fixtures and corrected permissions. Only after all mandatory gates pass, plan safe controlled merges with both package test lists and the manual intermediate commit boundary. Any future combined verification must use 001–004 → 006 → 007 → 005 → 008 → 009 → 010 → 011, excluding the optional reading-identity proposal.

**No integration commit is ready.** For a separate operator documentation/artifact checkpoint, after reviewing the staged diff and any deliberately unstaged files:

```powershell
git status
git diff --cached --stat
git diff --cached --check
# Optional manual docs-only checkpoint; this does NOT integrate either incoming commit:
git commit -m "Record P0 resumption verification and remaining fail-closed gate"
# Optional operator push of that reviewed checkpoint only:
git push origin feature/truck-dispatch
```

These commands are supplied for the operator, not executed. Do not issue a merge over MERGE_HEAD or mistake this documentation checkpoint for final integration. No hosted access, migration/seed/fixture write, URL/configuration change, credential regeneration or firmware flashing occurred.


## Exact-checkpoint verification — 2026-12-26

**Disposition: the four reported parsing corrections are verified, but coordinated merge acceptance is BLOCKED.** No working-branch merge, commit or push was performed. The full backend run, Member 3 browser run and real-PostgreSQL acceptance set did not all pass. There is also a manual checkpoint boundary: neither incoming commit contains the other, and existing staged/unstaged work must be preserved before any controlled merge.

### Inputs, preservation and isolated composition

Fetched `origin/rach-m3` and `origin/feature/member1-backend` successfully:

- Member 3: `637a455810aea74bfc34463c22d5b0b0c6e71e93`, descendant of reviewed `7b53db2`.
- Member 1: `b83fc55e6623372a4f547b1aad03cc7b856ab7da`, descendant of reviewed `c3b457f`.
- Both incoming ancestry tests exit 1: neither contains the other. The common incoming ancestor is `42e0457408e5c97d9cd94e283e4316d8ca0f9c3a`. Member 2/Member 1 merge base is `711c653de0f89e5043436cf0c1ee1ac757fe90ae`; Member 2/Member 3 base is `42e0457`.
- HEAD and `recovery/pre-final-integration-58db937-20261224` remain `58db93788edf94ba71f8b20af0606bc3ca8548ff`; MERGE_HEAD is absent.

Before work, copied all 24 existing staged/unstaged/untracked artifact paths, both binary diffs and the index snapshot into ignored `venv/final-637a455-b83fc55-20261226/preserved/`. A SHA-256 check confirmed all 24 were unchanged before appending this report/progress/handoff update. Existing corrective files, original regression assertions, readiness report and Phase 6D.1 harness contents were not overwritten. No silent stash/reset/branch switch occurred.

Built a new file-level scratch composition in `venv/final-637a455-b83fc55-20261226/tree`: exact 58db937, then Member 1 against its actual base, then Member 3 against its actual base. No scratch commits were created. The earlier scratch environments remain intact. Actual conflicts were `supabase/tests/package.json`, `frontend/package.json` and `docs/INTEGRATION_GUIDE.md`. Resolved packages by retaining every test entry from both sides, unchanged compatible dependency versions and the browser command; retained both distinct integration-guide sections. No blanket ours/theirs resolution. Critical incoming production files are identical between the new branches and match the restored tested scratch files.

Copied the existing hardened verification scripts/helper/tests into scratch without any .env, real credential or demo credential file. Used existing local Node dependencies through junctions; no Node dependency install. The user separately approved scratch-only installation of the missing optional PostgreSQL Python dependency: `psycopg==3.3.11`, `psycopg-binary==3.3.11`, `tzdata==2026.6` live only under ignored scratch `pylibs/`. Project requirements, lockfiles and root virtualenv were not changed.

### P0, lifecycle and permission gates

Reviewed all seven changed paths in each latest delta, including both production files, three test additions and both documentation changes. `dispatch._read_fleet_fields()/fleet_record_problems()` now reject malformed/contradictory duplicated assignment/truck representations before completion reconciliation; an explicitly invalid flat field is not repaired by fallback. Truck identity uses full-string matching against the agreed uppercase fleet code. Cancellation metadata must be null or a valid offset timestamp. `collection_reconcile._read()` refuses invalid evidence before passing it to lifecycle logic. Matching complaint/request/source identity, COLLECTED, COMPLETED assignment, truck identity, valid zero open/cancelled counts, cancellation guards and conditional lifecycle writes remain required.

Both supplied regression files are committed unchanged in content on both checkpoints (Git CRLF/LF normalization is the only byte difference from the local documentation copies). Ran the exact local originals, byte-for-byte, in scratch: **7 + 4 = 11 passed, no skips, exit 0**. The later focused final rerun also passed them. No replacement with teammate equivalents or assertion relaxation.

Negative controls, scratch only, restored in finally and checked byte-for-byte:

- Exact 7b53db2 dispatch/reconciliation implementation: **all four contradiction regressions failed; pytest exit 1**.
- Exact 19cd6a4 routing/reconciliation implementation: **all seven original regressions failed; pytest exit 1**.
- Immediate-COLLECTED/COMPLETED getter mutation: **the premature-completion regression failed; pytest exit 1**.

The incoming compatibility patch still does not supersede the stronger lifecycle fixture. Prepared a separate [final-checkpoint compatibility patch](corrective/final-637a455-b83fc55-compatibility.patch), against the uncorrected composed test files: two incoming Member 1 files plus the retained Member 2 Phase 6C file. It preserves incoming functionality and all stronger explicit ASSIGNED → ACCEPTED/EN_ROUTE → ARRIVED → COMPLETED behavior, partial follow-ups, identity checks and the real scoped GET bridge. No new skips/xfails or weakened completion assertion. `git apply --check` and application in an independent .env-free directory exit 0; outputs match the three tested files byte-for-byte. The older original/corrected/P0-reviewed patches remain unchanged.

The incoming 011 populated harness is still the unsafe old version: its blob equals exact f2665f2 (`dc097a2ddb042eb6ec3bfd612a16e42d658355ab`). Used our preserved correction in scratch. **PostgreSQL 17.12: 12 checks passed, exit 0**, including SET ROLE/current-role verification, exact 42501-only denial, unchanged protected snapshots, actual service_role UPDATE, deliberately granted forbidden UPDATE detection and unrelated SQLSTATE 22012 rejection. Original-draft and NOT VALID-draft controls also passed. Migration 011 itself was unchanged; legacy OFFICIAL quantities/payloads remained, without invented attribution.

### Callback budget and explicitly authorized local configuration

`HttpDispatchClient.get_status_for_verification()` uses one logical GET attempt, 3-second connect timeout and `asyncio.wait_for` around headers/full-body retrieval with a 10-second deadline. It does not synchronously retry; ordinary get/create/approve/cancel preserve their old transport retry policy. Completion reuses its one authoritative result for refresh; the fleet GET route does not send callbacks, so no recursive callback loop was found. Sender 409/transport timeout behavior remains retryable; pending state, eight-attempt parking, admin requeue and compare-and-clear acknowledgement are retained.

This is not a demonstrated 10-second total receiver or 20-second total callback guarantee. Synchronous AsyncClient/SSL construction, scheduling/JSON processing and database/auth/history/notification work are not preempted by the async timer. A blocked DNS OS call can outlive cancellation in its worker thread. Injected test clients own their own timeouts. Hosted DB latency remains unmeasured.

Per the latest explicit user request, changed **only `CALLBACK_TIMEOUT_SECONDS=20` in ignored `backend/.env`**. Checked every non-target line remained unchanged and validated a fresh `FleetSettings()` reads 20. All four integration URLs remain disabled. No normal service was restarted; an already-running process with cached settings needs its later controlled restart. Credentials, retry interval, max attempts, other settings and frontend environment were unchanged. No environment file is staged. Earlier “no environment changes” restrictions remain in effect for every other setting.

### Actual execution matrix

| Check | Result / exit |
|---|---|
| Exact original seven + four contradiction files | 11 passed, no skips; 0 |
| Final focused original 11 + stronger compatibility 26 + harness/identity 85 + callback/recovery 82 | **204 passed**, no skips; 0 |
| New parsing/lookup module, isolated unchanged rerun | 62 passed; 0 |
| Initial larger focused set | 334 passed, 1 shortened healthy-retry timing failure; 1 |
| Complete composed backend suite | **2,354 passed, 29 skipped, 4 failed** in 281.42 s; 1 |
| Numbered-migration SQL scope, all union entries except unnumbered proposal suite | **617 passed**, no skips/failures; 0 |
| Frontend tests, SSR mode under this Node 26 runtime | **291 passed**; 0 |
| Frontend lint, explicit source/test files with --no-ignore because scratch is under ignored venv | 0 |
| Configured frontend production build, placeholder public config only | 0; existing >500 kB chunk warning remains |
| Member 1 isolated local browser workflow | **19/19 passed**; 0 |
| Member 3 isolated local browser workflow | **36/37 passed**, one readiness failure; 1 |
| Member 2 private PostgreSQL 16.16 migration 010 | **10 scenarios, 9 observed lock waits**, all capacity checks empty; 0 |
| 010 old unlocked-assistance mutation | Expected deadlock in the assistance/completion race; 1; private cluster stopped |
| Corrected 011 PostgreSQL 17.12 harness | **12 checks passed**; 0 |
| Member 1/3 PostgreSQL 17.12, approved scratch psycopg, REALPG_PROPOSALS=0 | **10 passed, 3 failed**; 1 |
| Additional metadata-preservation diagnostic (separate from supplied four) | 1 failed, expected stricter metadata preservation not met; 1 |

Commands/reproducers are retained in ignored `venv/final-637a455-b83fc55-20261226/`: `run_tests.py` clears integration/database credentials from the child and installs a loopback-only socket-connect guard; `run_node.py <sql|frontend|lint|build|permission|realpg|member1|member3>` records commands/results/logs. `negative_controls.py` contains the restored-mutation protocol. These are a scratch verification environment, not merged branch acceptance. PostgreSQL/browser commands required process permissions outside the sandbox after Windows restricted-token/account-lookup/CDP launch failures; all servers/profiles were private and temporary. No approval review rejected an action.

No test failure was turned into a skip, xfail or success. The 28 SQL proposal-only tests were intentionally not run because they apply the forbidden unnumbered reading-identity proposal; both package test lists were nevertheless preserved. The former reported SQL count 645 minus these 28 is the actual authorized 617. No proposal was applied even to the real-PostgreSQL runner (`REALPG_PROPOSALS=0`).

### Why acceptance remains blocked

1. **Backend timing gate is not clean.** Full-run failures in `test_verification_lookup.py`: hung-DNS elapsed bound (2.564 s versus <1.5 s), healthy local answer, and healthy redelivery for ASSIGNED and IN_PROGRESS. These tests shorten deadlines to 0.5/1 s. Standalone synchronous AsyncClient construction measured about 0.76–1.59 s on this host; this supports an initialization/scheduling explanation, but does not make the failures pass. Isolated module rerun was green; whole-suite reliability remains unresolved. Production 3/10 values and assertions were not changed. Owner should distinguish/preinitialize client/SSL setup from the timed network operation while preserving the promised overall behavior and provide reliable real-socket controls, not simply loosen assertions.
2. **Real-PG set is not fully accepted.** Two Member 1 tests explicitly enable reading-ID storage and fail with HTTP 502 / missing `device_reading_id` (42703) because their prerequisite is the unnumbered proposal, outside authorized scope. These are not evidence that 010/011 failed. The Member 3 old-rate-limit negative control stored only 3 each round, equal to the limit, so it did not demonstrate its intended race; it is inconclusive, not a passed negative control. The ten supported tests passed, including actual complaint/incident limits and cross-citizen isolation. Separate proposal-dependent acceptance from numbered-migration acceptance and make the negative-control interleaving deterministic before claiming all thirteen.
3. **Member 3 browser acceptance is incomplete.** The reporter/private-note check observed “Loading…” instead of the expected loaded incident status. It did not reveal a private-note leak, but the unchanged assertion failed. Investigate/readiness-wait on loaded incident content without weakening the privacy assertion. Member 1's 19 checks passed. No hosted browser or actual hosted fixture script was run.
4. **Eight firmware-output checks unavailable locally.** Full-suite skips: 13 opt-in real-PG cases (subsequently run separately as above), eight existing pushed-shape/additive-identity variants, and eight C++-emitted payload cases without a local compiler. No compiler was installed or firmware flashed. Relative to the prior reported 2,221 passed/21 skipped, the exact collected-count change is +73 newly committed cases +71 local harness cases +1 stronger premature-completion case = +145. Eight additional compiler skips and four failures yield the measured 2,354/29/4. Group totals reported by teammates overlap and are not independent acceptance runs.

### Additional read-only metadata finding

Separate [reproduction](corrective/test_cross_state_metadata_refusal_review.py): start ASSIGNED on TR-002, deliver COLLECTED, and have the matching authoritative response say request COLLECTED, assignment ARRIVED, truck TR-003, zero descendants. `_completion()` calls `refresh_truck()` with the refused decision's info. Actual: HTTP 409 `COLLECTION_NOT_CONFIRMED`, status remains ASSIGNED and the resolution snapshot/history/notifications remain unchanged, but assigned_truck_id becomes TR-003 and one internal NOTE is added. No fleet capacity or authoritative fleet row is changed; no complaint falsely resolves.

Affected functions: `backend/app/routers/integrations.py:_completion()` and `backend/app/services/collection_reconcile.py:refresh_truck()/decide()`. Preconditions require a semantically inconsistent fleet response; the canonical transactional producer should not emit this pair. This is a narrower preexisting **metadata correctness limitation**, not a recurrence of the four parsing false-resolution defects. Treat it as nonblocking for the narrowly verified completion-safety correction, but do not claim every refused contradictory record leaves every complaint field unchanged. Owner follow-up: refuse metadata refresh on inconsistent/untrusted decisions, retaining legitimate reassignment/partial refresh; test both ASSIGNED/IN_PROGRESS, cross-state contradictions, complete row/internal-note preservation and valid reassignment. No Member 3 production code was edited here.

### Exact working-tree state and continuation

Only three existing documentation paths were appended: this report, `IMPLEMENTATION_PLAN.md` and `INTEGRATION_HANDOFF.md`. Two new corrective artifacts are the final-checkpoint compatibility patch and the separate metadata diagnostic. Intended staging is these five paths; the existing seven staged paths remain present, producing nine staged documentation/artifact paths in total. The old four staged paths not updated here remain identical. All seven tracked harness edits and the existing untracked helper/test/report/readiness/corrective paths remain as received. Actual ignored `.env` change is only the specifically requested timeout. No application/migration/package/hardware file was changed in the working branch.

**Do not run an integration merge yet.** Address/explicitly resolve the failed acceptance gates first. Independently, manual checkpointing is required by the continuing “do not commit yourself” instruction; staged docs and unstaged harness work cannot be discarded or silently included in an integration commit.

Operator-only continuation, after reviewing the exact staged and unstaged paths:

```powershell
git status
git diff --cached --stat
git diff --cached --check
git diff --stat
# After review, explicitly preserve the existing harness and older artifacts in the checkpoint:
git add -- backend/scripts/demo_verify.py backend/scripts/m3_contract_check.py backend/scripts/fleet_browser_smoke.py backend/scripts/fleet_browser_smoke.mjs backend/scripts/fleet_driver_smoke.py backend/scripts/fleet_driver_smoke.mjs backend/scripts/m2_010_concurrency_check.py backend/scripts/verification_safety.py backend/tests/test_fleet_verification_safety.py docs/member2/PHASE_6D_1_HARNESS_REPORT.md
git add -- docs/member2/PHASE_6D_READINESS.md docs/member2/corrective/README.md docs/member2/corrective/check_011_populated.corrected.mjs docs/member2/corrective/combined_merge_member2_tests.corrected.patch docs/member2/corrective/combined_merge_member2_tests.original.patch docs/member2/corrective/migration011-permission.corrected.patch docs/member2/corrective/test_stale_completion_reproduction.py
git diff --cached --stat
# Make a manual documentation/harness checkpoint; no integration is implied by that commit.
git commit -m "Record exact checkpoint verification and preserve harness hardening"
```

`git diff --cached --check` may report the existing/new unified-patch artifacts' required blank context lines; do not strip patch syntax to silence that. Review source/doc whitespace separately. Do not accidentally include `.env` or unrelated files. A tracked worktree/index checkpoint must be clean before a controlled merge.

Once acceptance gates are resolved and that manual checkpoint exists, use the tested order: Member 1 exact b83fc55 first via `git merge --no-commit --no-ff`, review the SQL package union and apply the reviewed compatibility/permission corrections; run checks and stop for the operator's manual intermediate merge commit. Only then start Member 3 exact 637a455 via `--no-commit --no-ff`, retain both integration-guide sections and the complete frontend test-list union, and rerun final acceptance. Do not bypass the manual boundary with an octopus merge or synthesize a commit. Recheck the prepared compatibility patch against the actual receiver before application; preserved permission patch targets the unchanged incoming harness. The existing corrected artifacts must remain available throughout.

Nothing is pushed or ready for hosted migrations/live URLs. Preserve the numbered local migration order 001–004 → 006 → 007 → 005 → 008 → 009 → 010 → 011; exclude the proposal. Hosted DB timing/catalog/grants, actual fixture smokes and live scheduler/callback rehearsal remain separate gates. Stop after this report.

## Final acceptance stabilization — 2026-12-26

**Disposition: the local acceptance matrix for the exact composition passes. Stopped for operator review. No merge, commit, push or hosted access.** This supersedes the "BLOCKED" verdict of the previous section for the local gates only. Nothing here verifies the hosted database, live callbacks or hardware.

Inputs unchanged: Member 2 `58db937`, Member 1 `b83fc55`, Member 3 `637a455`, composed at file level in `venv/final-637a455-b83fc55-20261226/tree`. The four critical production files (`dispatch.py`, `collection_reconcile.py`, `integrations.py`, `rate_limit.py`) still equal `637a455`. No production code or migration changed.

The work was done in two passes on the same day. The first built the corrections; the second reviewed them, fixed the gaps listed below and reran the matrix. All counts below are from the second pass.

### Corrections and changed files

Test-only corrections for later controlled integration, in [final-acceptance-stabilization.patch](corrective/final-acceptance-stabilization.patch) (`git apply --check` and application on a clean copy of the composed base files succeed; results equal the tested files):

| File (in the composed tree) | Correction |
|---|---|
| `backend/tests/test_verification_lookup.py` | TLS context prepared outside the sub-second network tests; hung DNS driven by events instead of `sleep(3)`; two new unscaled production-policy tests (3 s connect / 10 s deadline, real sockets). Original elapsed-time bounds unchanged. |
| `backend/tests/realpg/test_rate_limit_concurrency.py` | Barrier-coordinated count/insert interleaving for the negative control and the complaints test; the complaints test runs the original natural burst first, then the coordinated one; connections released between rounds. Limit and isolation assertions retained. |
| `frontend/tests/browser/member3/e2e.mjs` | Waits for the loaded incident before the original privacy predicate; captures page text, console and screenshot on failure. |
| `frontend/tests/browser/run.mjs` | Keeps failure evidence under `.browser-test-failures/` (not currently in `.gitignore`). |

Working-branch changes (Member 2 harness, unstaged):

| File | Change in the second pass |
|---|---|
| `backend/scripts/verification_safety.py` | Auth inventory reads until an empty page; port check also connects on `127.0.0.1` and `::1`. |
| `backend/scripts/fleet_browser_smoke.py`, `fleet_driver_smoke.py` | Restored removal of the temporary Edge profile. |
| `backend/tests/test_fleet_verification_safety.py` | Four negative controls for the above (71 to 75 cases); three fakes now honour the page number. |
| `backend/tests/test_fleet_smart_bin_identity.py` | One simulated C010 run now journals into a temporary directory instead of `backend/`. |

### Timing root cause and measurements

Creating a real `httpx.AsyncClient` builds a TLS context synchronously, loading the `certifi` CA bundle (httpx 0.28.1): **about 1.0 s** unprepared against **0.0015–0.0023 s** with a prepared context (`stabilization/timing-diagnostics.json`). Tests with 0.5–1 s deadlines were spending that budget before any network I/O. This explains the failures; the original failing run itself was not instrumented.

| Measurement over 5 module runs | Range |
|---|---|
| Unscaled production lookup, healthy local server (includes client setup) | 1.05–1.47 s |
| Unscaled production deadline on a trickling body | 10.01–10.03 s |
| One-off TLS context preparation in the test fixture | 0.95–1.40 s |

One authoritative GET per completion callback, the 3 s connect timeout, the 10 s deadline and retryable failures are unchanged.

**Still true in production:** the setup cost is paid from the deadline on every lookup, and cannot be interrupted while it runs. Proposed Member 3 correction, not applied: build the SSL context once (`httpx.create_ssl_context()`) and pass it as `verify=` in `_get_within_deadline`.

`CALLBACK_TIMEOUT_SECONDS=20` is set in ignored `backend/.env`. The 10 s figure bounds the lookup only, **not** total receiver time. Client setup runs inside `asyncio.wait_for` and consumes part of that budget; being synchronous it cannot be interrupted, so it overruns only if it alone passes the deadline. JSON handling and database, history and notification work come on top, and a blocked DNS thread can outlive cancellation. Hosted database timing is unverified. `DISPATCH_API_URL` is blank; `COLLECTION_STATUS_URL`, `BIN_API_URL` and `BIN_FLEET_URL` are not set in that file or the shell.

### Browser readiness

The reporter/private-note check read the page after a fixed 1.2 s sleep, while it still showed "Loading…". It now waits for the incident ID, "Under review", the description and no "Loading…"; it never waits for the private note to be absent. Four stubbed controls of evidence capture and retention pass (`browser_evidence_controls.mjs`). No browser failure occurred in this pass, so capture was not exercised live. Member 3: **37/37**.

### Rate-limit negative control, and a new owner finding

Previously the old implementation stored exactly 3 per round, equal to the limit: natural scheduling did not produce the unsafe overlap. With every admission count finishing before any insert, over 12 distinct PostgreSQL sessions:

- **Old behaviour: 12 stored against a limit of 3, in all 8 rounds of each run.**
- **Current code, natural burst: 3 stored in every round.**
- **Current code, coordinated burst: 0 stored in every round.** The limit holds, but every citizen request is refused.
- Injected transport, SQL (22012) and setup faults each make the test fail as a coordination error (exit 1), so none can count as defect detection.

**Owner follow-up (Member 3):** `exceeded_after_insert` counts all concurrent rows, so under exact simultaneity every request withdraws itself. `created <= limit` passes at 0; do not read it as correct admission. Suggested direction: decide by the row's rank (`created_at`, `id`) or admit atomically in the database. The earlier pass saw `[0, 2, 1, 0, 2, 0, 0, 0]` for the same interleaving. The incidents test is not coordinated by this adapter and stored 3 per round.

### Optional proposal scope

The unnumbered reading-identity proposal was not applied. Both tests below are deselected by the scratch runner only, unchanged in the source tree, and are **OUT OF SCOPE — optional proposal not applied** (not passed). They need the column `device_reading_id`:

- `tests/realpg/test_ingest_concurrency.py::test_identical_retries_with_a_reading_id_are_stored_exactly_once`
- `tests/realpg/test_ingest_concurrency.py::test_two_bins_with_the_same_id_string_never_collide_under_load`

The SQL run likewise omits `smart_bin_reading_identity.test.mjs` (28 tests). Chain used: 001–004, 006, 007, 005, 008, 009, 010, 011.

### Phase 6D.1 harness assessment

Reviewed the helper, the seven script diffs and the safety tests. **Complete for local verification after the fixes below; no hosted script has been run.**

| Requirement | Where / covering test | Verdict |
|---|---|---|
| Exact fixture ownership and cleanup | `cleanup_fixtures`; foreign-assignment, foreign-auth-ID, namespace tests | Met for database and auth fixtures. **Gap fixed, not exercised live:** both browser smoke scripts no longer removed their temporary Edge profile |
| Lost-response reconciliation | intent journal + namespace and e-mail inventory; lost-auth-create test | Met; requests and trucks are covered by namespace inventory, not by a lost-response test |
| Recursive descendant discovery | `descendants`; three-level test with one-row pages | Met |
| Pagination and residual detection | `list_rows`, new `auth_users` | **Gap fixed:** auth inventory stopped at a page under 100 rows, so a lost-response account could remain while cleanup reported complete |
| Cleanup/invariant failure exits nonzero | `VerificationRun.finish`; per-entrypoint fault matrix | Met |
| Child process failures propagate | `run.child`, JS final expressions, C010 S4 checks | Met |
| Hosted write opt-in and target safety | `require_opt_in`, `preflight_config`, pinned project | Met for the four hosted tools; C010 has its own opt-in and URL checks but no project pin |
| Credential redaction and redirect protection | label-only output, `NoRedirect` / `_NoRedirect` | Met |
| Integration URL guards | `preflight_config` | Met for the four tools; C010 cannot see a remote server's callback settings |
| Process and port ownership | `require_free_ports`, `stop_writers` | **Gap fixed:** an IPv4-only bind missed listeners on `::1` or `0.0.0.0` |
| Negative controls | 75 cases | Met as stubs and serial models; no live browser run or overlapping C010 transactions |

The four new controls failed against the previous helper before the fix. `verification_safety.py` and its test file are untracked, so Git cannot restore their earlier versions; pre-edit copies are in `venv/final-637a455-b83fc55-20261226/stabilization/review/`. A test run also left a fake C010 journal in `backend/`; fixed. Nine older gitignored `backend/.env.verification-c010-*.local` files remain untouched.

### Results

Scratch composition, loopback-only, integration and database credentials cleared. Runners and logs: `venv/final-637a455-b83fc55-20261226/stabilization/review/` and `../runs/`.

| Check | Result | Exit |
|---|---|---|
| Lookup module, 5 consecutive runs | 64 passed each | 0 |
| Complete backend suite | **2,364 passed, 29 skipped, 0 failed** | 0 |
| Focused: original 7 + 4, compatibility, harness/identity, callback/recovery | 208 passed | 0 |
| Numbered-migration SQL | 617 passed, 0 skipped | 0 |
| Frontend tests / lint / configured build | 291 passed / clean / built (existing >500 kB chunk warning) | 0 / 0 / 0 |
| Member 1 browser | 19/19 | 0 |
| Member 3 browser | 37/37 | 0 |
| Corrected 011 permission harness (PostgreSQL 17.12) | 12 checks, including both permission negative controls | 0 |
| Member 1/3 real PostgreSQL, 3 independent clusters | **11/11 each**, 2 deselected (above) | 0 |
| Rate-limit fault controls (transport, SQL, setup) | each rejected | 1 each, expected |
| Migration 010 concurrency (PostgreSQL 16.16) | 10 scenarios, 9 lock waits, capacity checks empty | 0 |
| 010 unlocked-assistance mutation | deadlock detected | 1, expected |
| Original 4 contradiction regressions on `7b53db2` code | 4 failed | 1, expected |
| Original 7 stale-completion regressions on `19cd6a4` code | 7 failed | 1, expected |
| Premature-completion fixture mutation | detected | 1, expected |
| Cross-state metadata diagnostic | **1 failed, unresolved** | 1 |

After restoring the Edge-profile removal, the backend and focused suites were run again with the same results (2,364 passed, 29 skipped; 208 passed).

29 skips: 13 opt-in real-PostgreSQL cases (run separately above; the 2 proposal cases among them stay out of scope), 8 additive-identity variants, 8 firmware-output cases with no C++ compiler. No firmware claim is made.

Failures during the second pass, all from its own edits and fixed before the counts above: a missing `Path` import in the redirected identity test (1 backend and 1 focused failure), and three real-PostgreSQL runs at 10/11 after the natural burst was restored. The cause is inferred, not logged: 96 retained worker connections, the main one and the 3 threads that reached the barrier make 100, the default `max_connections`; releasing connections between rounds gave 11/11 three times. The first pass's transport-fault run `…3566067571900` was a harness startup crash and is not counted as evidence.

### Remaining limitations

- **Metadata (nonblocking for a controlled local merge; Member 3 follow-up before live approval):** a refused contradictory callback still changed `assigned_truck_id` from TR-002 to TR-003 and added one internal note. Do not claim refused callbacks preserve every complaint field.
- Rate-limit over-refusal and synchronous TLS setup (above), both Member 3.
- Hosted schema, grants, timing, smoke scripts, live scheduler/callbacks and all hardware remain unverified.

### Repository state and manual checkpoint

HEAD and `recovery/pre-final-integration-58db937-20261224` are `58db937`; no `MERGE_HEAD`. The nine staged blobs are unchanged and nothing was staged. Unstaged: the seven harness scripts, `test_fleet_smart_bin_identity.py`, and this section's three documents. Untracked: `verification_safety.py`, `test_fleet_verification_safety.py`, two reports and seven corrective artifacts.

Operator commands, after review (not executed):

```powershell
git status
git add -- backend/scripts/demo_verify.py backend/scripts/m3_contract_check.py backend/scripts/fleet_browser_smoke.py backend/scripts/fleet_browser_smoke.mjs backend/scripts/fleet_driver_smoke.py backend/scripts/fleet_driver_smoke.mjs backend/scripts/m2_010_concurrency_check.py backend/scripts/verification_safety.py backend/tests/test_fleet_verification_safety.py backend/tests/test_fleet_smart_bin_identity.py
git add -- docs/member2/FINAL_INTEGRATION_REPORT.md docs/member2/IMPLEMENTATION_PLAN.md docs/member2/INTEGRATION_HANDOFF.md docs/member2/PHASE_6D_1_HARNESS_REPORT.md docs/member2/PHASE_6D_READINESS.md
git add -- docs/member2/corrective/README.md docs/member2/corrective/check_011_populated.corrected.mjs docs/member2/corrective/combined_merge_member2_tests.corrected.patch docs/member2/corrective/combined_merge_member2_tests.original.patch docs/member2/corrective/final-acceptance-stabilization.patch docs/member2/corrective/migration011-permission.corrected.patch docs/member2/corrective/test_stale_completion_reproduction.py
git diff --cached --stat
git diff --cached --check   # patch artifacts need their blank context lines; do not strip them
git commit -m "Record final acceptance stabilization and harden verification harness"
```

Later integration keeps the order in the previous section (Member 1 first, manual commit, then Member 3, with the compatibility and permission corrections). Apply `final-acceptance-stabilization.patch` after the Member 3 merge, then rerun this matrix on the real merged tree.


## Documentation/harness checkpoint review — 2026-12-26

**READY for the operator's manual checkpoint; no integration merge has started.** This pass inspected the accepted stabilization handoff and performed focused checks only. The accepted full scratch matrix was not repeated because the coding agent changed. It remains evidence for the fixed composition, not acceptance of a merged working branch.

Exact inputs remain Member 2 `58db93788edf94ba71f8b20af0606bc3ca8548ff`, Member 1 `b83fc55e6623372a4f547b1aad03cc7b856ab7da`, Member 3 `637a455810aea74bfc34463c22d5b0b0c6e71e93`. Both incoming ancestry checks return 1: they are independent. HEAD/recovery remain at 58db937; MERGE_HEAD is absent. No newer tips were fetched or substituted.

### Handoff and safety review

- Inspected the current stabilization report, XML/log evidence and corrected source files. The accepted XML contains 2,393 collected cases: **2,364 passed, 29 skipped, zero failures/errors**. Recheck log confirms that result after profile cleanup restoration. The four new safety cases explain the difference from the earlier 2,360-pass run. Accepted 617 numbered SQL, 291 frontend/lint/build, 19/19 and 37/37 browser, 11/11 PostgreSQL on three independent clusters, 010 and strict 011 results remain documented above.
- Reviewed every hunk of `final-acceptance-stabilization.patch`. Only four test/infrastructure files change. Trusted TLS preparation retains certificate and hostname verification; original scaled deadline assertions remain, with uncached unscaled 3/10-second checks. DNS worker release is synchronized. Rate-limit barriers use real independent sessions/counts/inserts; both natural and forced schedules remain, and worker connections are released between rounds. Transport/SQL/setup errors cannot count as an unsafe-race success. Browser readiness waits for the specific loaded incident, never for private text to disappear; the original privacy predicate remains. Failure evidence survives cleanup/copy failure. No production/migration change or new skip is hidden in the patch.
- Applied the patch to independent exact pre-correction files: `git apply --check` and application exit 0; resulting files match the accepted scratch sources after line-ending normalization. The original seven and four regression artifacts match the accepted test copies. Both proposal-dependent node IDs remain explicitly OUT OF SCOPE — optional proposal not applied; their assertions/source remain available.
- Reviewed additional Phase 6D.1 changes against preserved pre-edit copies: auth inventory now reads to an empty page, IPv6/wildcard listener detection is covered, profile removal is restored, and the simulated identity test journals in its owned temporary directory. The helper/test files remain preserved along with all pre-edit backups. No hosted verification script was run.

### Focused checks performed for this checkpoint

| Check | Actual result / exit |
|---|---|
| Root `test_fleet_verification_safety.py` + `test_fleet_smart_bin_identity.py` | **89 passed**, no skips; 0 |
| Scratch original seven + four + shipped lookup-policy check | **12 passed**, no skips; 0 |
| Independent stabilization patch check/application | 0 / 0; output matches accepted sources |
| Actual smoke-script kill/profile-removal expressions on two fresh isolated local Edge profiles | **2/2**, writers stopped, profiles absent, ports free; 0 |

The profile check used about:blank, fresh workspace-owned profiles and blocked external hosts. It did not invoke either hosted `_execute` routine, load a real session or touch an existing browser profile. The filesystem removal remains best effort (`ignore_errors=True`); successful local deletion is not a universal filesystem or hosted-session guarantee.

Reviewed all **nine** older ignored `.env.verification-c010-*.local` files without displaying their contents: all have the exact owned namespace shape and the earlier mocked-listing-failure signature. Classified as stale local verification artifacts consistent with that test history. All nine are retained unchanged and excluded from staging. These journals do not establish any hosted fixture/cleanup status. No automatic deletion or hosted lookup was performed.

The full local environment file is unchanged in this pass. `CALLBACK_TIMEOUT_SECONDS=20` is retained and all four integration URLs remain disabled. No credentials, other settings or normal services were changed.

### Exact staged paths (28)

```text
backend/scripts/demo_verify.py
backend/scripts/fleet_browser_smoke.mjs
backend/scripts/fleet_browser_smoke.py
backend/scripts/fleet_driver_smoke.mjs
backend/scripts/fleet_driver_smoke.py
backend/scripts/m2_010_concurrency_check.py
backend/scripts/m3_contract_check.py
backend/scripts/verification_safety.py
backend/tests/test_fleet_smart_bin_identity.py
backend/tests/test_fleet_verification_safety.py
docs/member2/FINAL_INTEGRATION_REPORT.md
docs/member2/IMPLEMENTATION_PLAN.md
docs/member2/INTEGRATION_HANDOFF.md
docs/member2/RUNBOOK.md
docs/member2/PHASE_6D_1_HARNESS_REPORT.md
docs/member2/PHASE_6D_READINESS.md
docs/member2/corrective/README.md
docs/member2/corrective/README-P0.md
docs/member2/corrective/check_011_populated.corrected.mjs
docs/member2/corrective/combined_merge_member2_tests.corrected.patch
docs/member2/corrective/combined_merge_member2_tests.original.patch
docs/member2/corrective/combined_merge_member2_tests.p0-reviewed.patch
docs/member2/corrective/final-637a455-b83fc55-compatibility.patch
docs/member2/corrective/final-acceptance-stabilization.patch
docs/member2/corrective/migration011-permission.corrected.patch
docs/member2/corrective/test_cross_state_metadata_refusal_review.py
docs/member2/corrective/test_p0_authoritative_contradictions_review.py
docs/member2/corrective/test_stale_completion_reproduction.py
```

These paths contain the nine prior staged paths plus the reviewed harness/source/report/artifact work; original contents and prior report sections are retained. Only checkpoint notes were appended during this review. No app business logic, migration, dependency lock, environment file or unrelated file is staged. Post-staging verification confirmed exactly these 28 staged paths and no remaining unstaged or untracked nonignored paths; ignored virtualenvs, scratch evidence, the nine journals and actual .env remain outside Git. Pre-review copies are retained under ignored `checkpoint-review-codex/` without replacing `stabilization/review/` backups.

Accepted limitations remain: metadata diagnostic unresolved/nonblocking for a controlled local merge but a Member 3 follow-up before live approval; exactly synchronized rate-limit submissions can all be refused; synchronous TLS setup is distinct from the asynchronous deadline and hosted total processing time; two proposal tests are not passed; firmware compiler skips/physical hardware and hosted schema/data/timing/fixtures/live callbacks remain unverified. None authorizes hosted activity or integration URLs.

Operator-only next step, after reviewing the staged diff:

```powershell
git status --short
git diff --cached --stat
git diff --cached --check
git commit -m "Record final acceptance stabilization and harden verification harness"
```

Actual checks: git diff --cached --check exits 2 solely for required unified-patch context whitespace; the nonpatch source/document check exits 0. Unified-patch artifacts require their single-space blank context lines; retain valid patch syntax. Review any whitespace findings by file rather than stripping required context. The agent has not executed the commit. **STOP here for the operator to create and confirm this checkpoint.** Only afterward may the exact Member 1 no-commit merge begin; a separate manual intermediate commit must precede the exact Member 3 merge. Final combined-branch acceptance still must be rerun. No merge, commit, push, hosted access or firmware action occurred in this checkpoint review.


## Phase 6D.2A - controlled Member 1 integration - 2026-12-26

**PASS WITH ACCEPTED LIMITATIONS; first merge prepared, staged and UNCOMMITTED. STOP for the operator's manual intermediate merge commit.** This section supersedes the preceding checkpoint's next-step instructions only. Earlier findings, evidence, corrective artifacts and limitations remain preserved. Member 3 has NOT been merged. This is local acceptance of the intermediate Member 1 tree, not hosted or final three-member acceptance.

### Exact merge and recovery state

- Branch: `feature/truck-dispatch`.
- HEAD remains `d31cbb7306d4a572ea6f14e7a3b777723a6ce584` (operator-created documentation/harness checkpoint).
- MERGE_HEAD: `b83fc55e6623372a4f547b1aad03cc7b856ab7da`, exact authorized Member 1; no newer branch tip was substituted.
- New pre-merge recovery: `recovery/pre-member1-b83fc55-d31cbb7-20261226` at `d31cbb7306d4a572ea6f14e7a3b777723a6ce584`.
- Original recovery remains `recovery/pre-final-integration-58db937-20261224` at `58db93788edf94ba71f8b20af0606bc3ca8548ff`.
- Deferred Member 3: `637a455810aea74bfc34463c22d5b0b0c6e71e93`. The exact incoming checkpoints are independent; no second merge was attempted.

Preflight confirmed the correct branch, exact d31cbb7 HEAD, clean tracked tree and absent MERGE_HEAD before creating the additional recovery and running `git merge --no-commit --no-ff b83fc55e6623372a4f547b1aad03cc7b856ab7da`. Merge exit 1 represented one content conflict, not a test failure. The only conflict was `supabase/tests/package.json`: resolved individually to the duplicate-free union of both sides' 17 SQL test entries. All other package metadata/dependencies match both inputs. The optional proposal entry is preserved but explicitly excluded from numbered-migration execution. The frontend package auto-merge preserves all prior test entries and adds the incoming browser command. No blanket ours/theirs resolution was used.

### Corrective hunk ledger

The committed original artifacts remain unchanged. Only appropriate test/infrastructure hunks were applied to the actual intermediate tree; no new production correction was made.

| Disposition | Artifact and exact target | Result |
|---|---|---|
| Applied | `final-637a455-b83fc55-compatibility.patch`: `backend/tests/test_fleet_member3_contract.py` | Stateful approval/assignment and explicit lifecycle through arrival/completion; premature-completion control retained. |
| Applied | Same patch: `backend/tests/test_fleet_member3_engine_bridge.py` | Actual scoped production GET, explicit fleet transitions, completed-assignment row, unconditional completion assertion; no permissive legacy fallback. |
| Applied | Same patch: `backend/tests/test_fleet_phase6c_integration.py` | Explicit rearm fixture and meaningful durable hold checks: PENDING_SEND, zero attempts, no adoption, follow_up_checks incremented. |
| Applied | `migration011-permission.corrected.patch`: `supabase/tests/realpg/check_011_populated.mjs` | Restricted-role identity checked; exact SQLSTATE 42501 required; own assertion/unrelated error cannot pass; rows unchanged; service_role SELECT/UPDATE work; both negative controls retained. Matches committed corrected inspection copy. |
| Applied, present files only | `final-acceptance-stabilization.patch`: `backend/tests/test_verification_lookup.py`, `frontend/tests/browser/run.mjs` | Verified TLS fixture and event-synchronized DNS retain original deadlines/assertions plus unscaled 3/10 policy; browser failure evidence survives copy/cleanup failure. |
| Already present | d31cbb7 verification scripts, helper, safety and redirected identity tests | Preserved, not reapplied or overwritten. |
| Already present in b83fc55 | Original seven stale-completion and four contradiction regressions; shared authoritative parsing and bounded lookup production changes | The two regression sources match the committed corrective artifacts unchanged. Shared production changes arrived through exact Member 1; this does not constitute merging Member 3. |
| Deferred until second merge | Stabilization hunks for `backend/tests/realpg/test_rate_limit_concurrency.py` and `frontend/tests/browser/member3/e2e.mjs` | Both targets absent in this intermediate tree. No files were fabricated, no expectations weakened and no skip/xfail introduced. Reinspect/apply after the separately controlled Member 3 merge. |
| Manual adaptation | SQL package union; Phase 6C patch line endings | Original compatibility patch's Phase 6C CRLF context did not match the retained LF file. Only an ignored patch copy was normalized to LF; check/application then passed with identical semantic hunks. First two compatibility targets used the original patch. |

The six corrected target files match accepted scratch sources after line-ending normalization. Existing migrations 001-010 and all Member 2 `backend/app/fleet/` Python files remain identical in content to d31cbb7. Incoming migration 011 is exact b83fc55. All staged changes to other application/frontend production and hardware files are exact incoming b83fc55 content; there are no additional locally invented business-logic changes. Original artifacts, including the teammate patch, stronger compatibility patch and permission correction, remain preserved in the checkpoint.

### Actual intermediate verification

Tests used a credential-free mirror of all 369 tracked working-tree files, copied after conflict resolution and corrections, under ignored `venv/member1-d31cbb7-b83fc55-20261226/tree/`. A retained SHA-256 manifest checks those executable sources against the real working tree; only the three appended Member 2 documents subsequently differ. Dependencies were reused through local junctions and the previously approved isolated psycopg installation; nothing new was installed. Python test sockets reject non-loopback destinations. Browser uses real local FastAPI/frontend with in-memory database, stubbed auth/Supabase and loopback-only headless Edge. No hosted verification script was executed.

| Check actually run | Result | Process exit |
|---|---|---|
| Complete available backend, `run_tests.py -q -rs` (retained XML/log rerun) | **2,099 passed, 24 skipped**, zero failures/errors; same counts in both complete runs | 0 |
| Focused original 7+4, lifecycle/real-route bridge, Phase 6C, harness/identity, callbacks and recovery set | **208 passed**, no skips | 0 |
| Premature immediate-COLLECTED fixture mutation, mirror only | Target regression **failed as required** (COLLECTED vs ASSIGNED); original bytes restored and manifest rechecked | 1 expected; control wrapper 0 |
| Numbered-migration SQL, exact union minus optional proposal suite, `node --test-concurrency=1 --liftoff-only --test ...` | **617 passed**, zero failures/skips | 0 |
| Frontend `npm run test` | **272 passed**, zero failures/skips; Node webstorage disabled for SSR test compatibility | 0 |
| Frontend lint, all JS/JSX/MJS enumerated with `--no-ignore` | Clean | 0 |
| Configured frontend `npm run build` | Built with placeholder public configuration; existing >500 kB chunk warning | 0 |
| Member 1 `node tests/browser/run.mjs member1` | **19/19**; shutdown/stale-data and persistent alert checks included | 0 |
| Corrected `node check_011_populated.mjs`, private PostgreSQL 17.12 | **12 checks passed**, including successful-forbidden-UPDATE and unrelated-22012 negative controls; populated rows/lifecycle and service_role checks passed | 0 |
| Member 1 `node run.mjs -- --deselect=...` real PostgreSQL 17.12 | **6 passed, 2 deselected**, zero failures; proposal disabled | 0 |
| Migration 010 identity/concurrency on private PostgreSQL 16.16, full chain through 011 | **10 scenarios, 9 observed lock waits**, all capacity checks empty; private cluster stopped | 0 |
| 010 `--mutate-unlocked-assistance` negative control on a fresh private cluster | Actual PostgreSQL deadlock detected; private cluster stopped | 1 expected; control wrapper 0 |
| Staged source whitespace check excluding patch artifacts | Clean | 0 |
| Full staged `git diff --cached --check` | Only required blank context lines in unchanged incoming `docs/proposals/combined_merge_member2_tests.patch`; preserved rather than corrupting patch | 1, reviewed non-source artifact warning |

The 24 backend skips are inherited: eight opt-in real-PostgreSQL tests (six executed separately; two optional-proposal cases remain out of scope), eight legacy/additive assignment-status/truck-identity variants, and eight compiler-dependent firmware-output cases. No new skip or relaxed assertion was added. The two deliberately excluded real-PostgreSQL node IDs are `tests/realpg/test_ingest_concurrency.py::test_identical_retries_with_a_reading_id_are_stored_exactly_once` and `tests/realpg/test_ingest_concurrency.py::test_two_bins_with_the_same_id_string_never_collide_under_load`. The optional unnumbered reading-identity proposal was not applied. The SQL proposal suite's 28 tests were not counted. Missing Member 3 browser, rate-limit PostgreSQL and frontend session cases are deferred, not passed or skipped as acceptance substitutes. Intermediate counts need not equal the accepted final composition's 2,364 backend / 291 frontend / 11 PostgreSQL counts.

Local reproducibility: from the repository root, run `venv/Scripts/python.exe venv/member1-d31cbb7-b83fc55-20261226/run_tests.py -q -rs`; the focused command supplies `tests/test_stale_completion_reproduction.py tests/test_p0_authoritative_contradictions_review.py tests/test_fleet_member3_contract.py tests/test_fleet_member3_engine_bridge.py tests/test_fleet_phase6c_integration.py tests/test_fleet_verification_safety.py tests/test_fleet_smart_bin_identity.py tests/test_fleet_callbacks.py tests/test_fleet_phase6b_recovery.py`. `run_node.py` accepts `frontend`, `lint`, `build`, `sql`, `member1`, `permission`, `realpg` and records exact child commands/exits. `m2_checks.py` runs the positive and unlocked-assistance negative, extending only the in-memory harness chain to 011. `compatibility_negative.py` restores its test-only mutation in finally. Evidence is local/ignored, not a tracked fixture or credential: `backend-confirmed.log`, `backend-confirmed.xml`, `backend-confirmed-exit.json`, mode execution logs, `stabilization/runs/*/{result.json,output.log}`, `m2-positive.log`, `m2-negative.log`, `compatibility-negative.log`, `tested-manifest.json`, `correction-ledger.json`, `final-audit.json` in that run directory.

### Remaining limitations and exact stopping point

No unexpected intermediate functionality failure or new material security/data-integrity/lifecycle defect was found. Previously accepted limitations remain: refused-callback metadata diagnostic unresolved (not rerun or represented as passing here; Member 3 follow-up before live approval), exactly synchronized rate-limit over-refusal, synchronous TLS preparation outside the asynchronous deadline, unverified hosted database/callback timing, optional proposal exclusion, firmware compiler skips and pending physical hardware validation. Local green checks do not authorize hosted migrations, fixtures, scheduler/callback activity or integration URL enablement.

The full local environment file remains byte-for-byte unchanged: CALLBACK_TIMEOUT_SECONDS=20 and all four integration URLs disabled. All nine earlier ignored verification journals remain unchanged and outside staging. No credentials were printed, regenerated, copied into the mirror or staged. No dependency lock, numbered migration, existing corrective artifact, remote branch, normal service or unrelated file was changed beyond the authorized incoming merge. No commit, push, hosted access, firmware flashing or second merge occurred.

Final staging comprises **106 intended paths**: 103 incoming/resolution/corrective paths plus appended `docs/member2/FINAL_INTEGRATION_REPORT.md`, `docs/member2/IMPLEMENTATION_PLAN.md` and `docs/member2/INTEGRATION_HANDOFF.md`. Unresolved conflicts: zero. Unstaged tracked changes: zero. Untracked nonignored paths: zero. Existing ignored environments, scratch evidence and preserved journals remain outside Git. The 28 d31cbb7 checkpoint paths are retained unchanged except these three documents, whose earlier bytes remain intact. Staged-secret scan against actual configured key/token/password values found no matches; the complete staged path/diff review found only intended merge content, the six reviewed test/harness targets, the one SQL package resolution and the three report appends.

Operator-only next step after reviewing the staged merge (not executed):

```powershell
git status
git diff --cached --stat
git commit -m "Merge Member 1 b83fc55 with reviewed integration safety tests"
```

**STOPPED with MERGE_HEAD b83fc55 and HEAD d31cbb7.** Wait for the operator's manual intermediate commit. Do not start the separately controlled Member 3 merge in this task. After that checkpoint and explicit continuation, merge only exact 637a455, reinspect the deferred stabilization hunks and overlaps, then repeat the full final-tree matrix and preserve all documented live-enablement gates.


## Phase 6D.2B - final controlled Member 3 integration - 2026-12-26

**LOCAL INTEGRATION READY WITH ACCEPTED LIMITATIONS. Final merge staged and UNCOMMITTED; STOP for operator review and manual commit.** All mandatory corrective entries are resolved, and the full acceptance matrix was executed on the actual combined working tree. The separate failing metadata diagnostic remains an owner follow-up. This is not hosted deployment or live-enablement approval. Earlier report sections and all original corrective artifacts remain preserved; this section supersedes their historical next-step merge instructions.

### Exact checkpoint, ancestry and recovery

- Branch: `feature/truck-dispatch`; HEAD remains `6463b400cdd9041d4cf5e7638cb7ba3bb567cf84`, the operator's Member 1 merge.
- Its exact parents remain `d31cbb7306d4a572ea6f14e7a3b777723a6ce584` and `b83fc55e6623372a4f547b1aad03cc7b856ab7da`, in that order.
- MERGE_HEAD: exact authorized Member 3 `637a455810aea74bfc34463c22d5b0b0c6e71e93`; no newer tips fetched or substituted.
- New recovery `recovery/pre-member3-637a455-6463b40-20261226` points to `6463b400cdd9041d4cf5e7638cb7ba3bb567cf84`.
- Preserved recovery `recovery/pre-member1-b83fc55-d31cbb7-20261226` points to `d31cbb7306d4a572ea6f14e7a3b777723a6ce584`.
- Preserved recovery `recovery/pre-final-integration-58db937-20261224` points to `58db93788edf94ba71f8b20af0606bc3ca8548ff`.

Preflight verified exact HEAD/parents, clean tracked tree, no MERGE_HEAD, exact incoming commit and non-ancestor result, both previous recoveries, timeout20 and all four URLs disabled. After creating the new recovery, ran `git merge --no-commit --no-ff 637a455810aea74bfc34463c22d5b0b0c6e71e93`. Exit1 was the expected conflict stop; no commit was made.

### Four individually resolved conflicts

1. `frontend/package.json`: complete duplicate-free union of eight frontend test files (the existing seven plus Member 3 session tests). Existing approved Member 1 lucide-react/recharts dependencies and every dependency version remain unchanged; incoming dependencies are a matching subset. No lockfile change or dependency installation.
2. `docs/INTEGRATION_GUIDE.md`: retained both the Member 1 SMART_BIN integration section and Member 3 finalized fleet-contract alignment section, including their existing warnings and timeout advice.
3. `backend/tests/test_verification_lookup.py`: incoming content is exactly the uncorrected b83fc55 version after line-ending normalization. Reviewed the difference and preserved the already-tested TLS preparation, event-synchronized DNS and unscaled policy tests from the Member 1 merge; no incoming correction was discarded.
4. `frontend/tests/browser/run.mjs`: incoming content likewise matches the original pre-correction version. Preserved the previously reviewed failure-evidence retention and copy-failure handling. These last two resolutions have no net staged diff from HEAD because their correct contents were already committed there.

No blanket ours/theirs resolution was used. SQL package auto-merge preserves the complete 17-entry list from the first merge. Migrations 001-011 are unchanged from HEAD, as are Member 2 fleet code, smart-bin code, hardware/firmware, verification scripts and all committed corrective artifacts. Every staged application/frontend production change is exact authorized Member 3 content; no additional production fix was introduced.

### Complete final corrective ledger

| Status | Artifact / exact target | Preserved behavior |
|---|---|---|
| Already present, verified unchanged | `final-637a455-b83fc55-compatibility.patch` -> `backend/tests/test_fleet_member3_contract.py` | Approval ASSIGNED, real lifecycle transitions, ARRIVED-gated completion, stable request/truck identity and premature-completion regression. |
| Already present, verified unchanged | Same patch -> `backend/tests/test_fleet_member3_engine_bridge.py` | Real scoped production GET bridge, explicit driver transitions, completed-assignment row, unconditional completion assertion. |
| Already present, verified unchanged | Same patch -> `backend/tests/test_fleet_phase6c_integration.py` | Explicit rearm fixture, durable open-follow-up hold with zero attempts/no adoption and meaningful check count. |
| Already present, verified unchanged | `migration011-permission.corrected.patch` -> `supabase/tests/realpg/check_011_populated.mjs` | Intended restricted role, exact 42501 only, forbidden UPDATE success fails, unrelated error fails, protected rows unchanged, authorized service_role works. Equals corrected inspection copy. |
| Already present; conflicts resolved by preserving reviewed contents | `final-acceptance-stabilization.patch` -> `backend/tests/test_verification_lookup.py`, `frontend/tests/browser/run.mjs` | Trusted TLS/client preparation without changing original scaled deadline assertions, real unscaled 3/10 policy; browser failure evidence retained. |
| Applied this phase; check/application exit0 | Same stabilization patch -> `backend/tests/realpg/test_rate_limit_concurrency.py` | Distinct real PostgreSQL sessions, count/insert/recount barriers, old unsafe 12-vs-3 control, corrected natural and coordinated coverage, worker connections released between rounds, infrastructure errors never counted as defect evidence. |
| Applied this phase; check/application exit0 | Same stabilization patch -> `frontend/tests/browser/member3/e2e.mjs` | Wait for the specific loaded incident; unchanged private-note exclusion predicate; loaded-state/failure evidence retained. |
| Already present, unchanged | d31cbb7 harness hardening, safety helper/tests and redirected identity journal fixture | 75 safety + 14 identity cases retained in the focused208; no hosted script executed. |
| Already present, unchanged | Original seven stale-completion and four authoritative contradiction regressions | Both actual test files still match committed corrective artifacts; no new skips, xfails or weakened assertions. |

All eight corrected targets match accepted final scratch contents after newline normalization. **Mandatory deferred entries: none.** No new semantic adaptation was necessary for the two final hunks. The four conflict resolutions above and package-union handling are the only merge adaptations. Six previously applied corrections were not blindly duplicated.

### Actual combined-tree verification and differences from the reference

All mandatory positive tests ran against the actual repository source, not the earlier composed scratch tree. Retained a SHA-256 manifest of all 379 tracked working files before execution; after verification, executable source identity is unchanged. Only the three report appends differ afterward. Backend pytest reports the actual `EcoTrack/backend` root; Node commands use actual frontend/SQL paths. Process-only guards redirect Pydantic dotenv loading to an absent owned file and reject non-loopback Python sockets; actual environment configuration is untouched. Frontend SSR tests override public variables with empty values and disable Node experimental webstorage. The configured build imports the actual Vite config with an empty test envDir and placeholder public values. Browser harnesses use the actual API/frontend with explicit in-memory database/auth/Supabase stubs, fresh profiles and loopback-only networking. No new dependencies were installed: existing approved Node dependencies and isolated psycopg were reused through ignored junctions.

| Check actually executed | Actual result | Process exit |
|---|---|---|
| Complete actual backend pytest | **2,364 passed, 29 skipped**, zero failures/errors | 0 |
| Focused original 7+4, compatibility/lifecycle, callback/recovery, harness/identity set | **208 passed**, no skips | 0 |
| Focused lookup deadlines, healthy redelivery and real unscaled policy | **64 passed**, no skips | 0 |
| Complete numbered-migration SQL scope, including existing-data/rerun/RLS/service-role regressions | **617 passed**, zero failures/skips | 0 |
| Complete frontend tests | **291 passed**, zero failures/skips | 0 |
| Lint including enumerated JS/JSX/MJS with `--no-ignore` | Clean | 0 |
| Configured production build | Built; existing >500 kB chunk warning retained | 0 |
| Member 1 browser workflow | **19/19** | 0 |
| Member 3 browser workflow | **37/37**, loaded incident privacy predicate retained | 0 |
| Corrected migration 011 populated-data/permissions, private PostgreSQL17.12 | **12 checks**; restricted roles/unchanged rows/service_role work; both permission negative controls passed | 0 |
| Member 1/3 numbered real-PostgreSQL acceptance, three fresh independent PostgreSQL17.12 clusters | **11 passed, 2 deselected in EACH of three runs** | 0 each |
| Migration 010 concurrency, full reviewed numbered chain through011 on private PostgreSQL16.16 | **10 scenarios, 9 observed lock waits**, all capacity checks empty; cluster stopped | 0 |
| Final staged source/document whitespace check | Clean, including full staged diff | 0 |

There is **no test-count difference** from the accepted final scratch reference: backend2364/29, SQL617, frontend291, browsers19/37 and PostgreSQL11x3 all match from actual execution. Independent comparison of every corresponding tracked backend/frontend-source/frontend-test/hardware/SQL file with that reference found no normalized content difference. Local performance/scheduling differs; counts were not forced and assertions were not changed. The dedicated unscaled timing run measured about1.792s for a healthy answer including SSL preparation and10.007s for the slow-body deadline. These are local host measurements, not a hosted end-to-end latency claim.

The 29 inherited backend skips are13 opt-in PostgreSQL tests,8 legacy/additive assignment/truck-shape variants and8 missing-C++-compiler firmware-output cases. The separately run PostgreSQL suite executes11 of those13; the other two remain explicitly OUT OF SCOPE because the optional unnumbered reading-identity proposal is not applied: `tests/realpg/test_ingest_concurrency.py::test_identical_retries_with_a_reading_id_are_stored_exactly_once` and `tests/realpg/test_ingest_concurrency.py::test_two_bins_with_the_same_id_string_never_collide_under_load`. The proposal-only SQL file `smart_bin_reading_identity.test.mjs` (28 cases) remains in the package list for preservation but was excluded from this numbered-migration acceptance. Neither the two cases nor the28 proposal tests are claimed as passed. No proposal was applied; no skip was added.

Every real-PostgreSQL run used local stand-ins for Supabase built-ins and this exact migration order: **001-004 -> 006 -> 007 -> 005 -> 008 -> 009 -> 010 -> 011**. No hosted database/schema/data/grant or fixture was inspected or modified.

### Negative controls and the preserved failing diagnostic

| Control actually executed | Observed evidence | Exit / interpretation |
|---|---|---|
| Exact old `19cd6a4` callback/reconciliation implementation in disposable copy | Original seven regressions **7 failed** | 1 expected; mutation wrapper0 |
| Exact old `7b53db2` authoritative parser/reconciliation implementation in disposable copy | Original four contradiction regressions **4 failed** | 1 expected; mutation wrapper0 |
| Immediate-COLLECTED/completed fixture mutation in disposable copy | Premature-completion lifecycle regression **1 failed**, COLLECTED vs ASSIGNED | 1 expected; mutation wrapper0 |
| Permission harness intentionally grants anon UPDATE and temporarily disables RLS inside owned local transaction | Forbidden UPDATE really changes target to2099; permission-check assertion is detected; rollback restores protected rows | Embedded control passed; harness0 |
| Permission harness unrelated division-by-zero | SQLSTATE22012 rejected as different from42501; rollback preserves rows | Embedded control passed; harness0 |
| Controlled old rate-limit behavior on real PostgreSQL, each of three runs | Eight rounds each with12 distinct sessions counting zero before all12 inserts commit; **12 stored every round, limit3** | Test passed because unsafe behavior was actually reproduced; suite0 |
| Corrected rate limit, same controlled interleaving plus natural scheduling | Stored counts never above3; acknowledgements/history/photos consistent; synchronized batches may store0 | All three suites0; availability limitation preserved |
| Transport, division-by-zero SQL and setup faults in rate-limit control | Each rejected with explicit race-coordination errors and its expected fault marker, not mistaken for unsafe-race success | **1 each**, expected; fault verifier0 |
| Old unlocked assistance function, fresh private PostgreSQL16 cluster | Actual PostgreSQL deadlock detected; owned cluster stopped | **1 expected**; control wrapper0 |
| Unchanged metadata-refusal diagnostic in restored disposable copy | HTTP409 COLLECTION_NOT_CONFIRMED, complaint ASSIGNED/resolution snapshot unchanged, TR-002 becomesTR-003, internal note +1 | **1 failed / exit1, known unresolved limitation**; explicitly not a passing acceptance test |

All production mutations were restricted to fresh ignored disposable copies; actual merged production files were never mutated for negative controls. Every mutated file was restored byte-for-byte in finally and compared with the tested-source manifest. The original7+4 test files were not altered. Rate-limit substitution/fault injection is scoped to its test process and private database. The metadata diagnostic source remains unchanged under corrective/ and outside the mandatory collected suite; its failure is preserved, not hidden by a changed expectation.

### Commands and retained local evidence

From the repository root, `venv/Scripts/python.exe venv/final-merge-6463b40-637a455-20261226/backend_checks.py` runs actual-tree `run_tests.py -q -rs -o junit_family=xunit1 --junitxml=<owned-output>` for full backend, focused208 and timing64. Focused nodes are the original seven/four, `test_fleet_member3_contract.py`, `test_fleet_member3_engine_bridge.py`, `test_fleet_phase6c_integration.py`, `test_fleet_verification_safety.py`, `test_fleet_smart_bin_identity.py`, `test_fleet_callbacks.py` and `test_fleet_phase6b_recovery.py`; timing selects `test_verification_lookup.py`.

With the same Python prefix and run directory, `node_checks.py` invokes `run_node.py` modes frontend/lint/build/sql/member1/member3/permission. Children are actual `npm run test`, `npm run lint -- --no-ignore <enumerated files>`, `npm run build -- --config <owned config importing real Vite config>`, `node --test-concurrency=1 --liftoff-only --test <all16 numbered files>`, `node tests/browser/run.mjs member1|member3`, and `node check_011_populated.mjs`. `pg_checks.py` runs `node run.mjs -- --deselect=<two exact proposal nodes above>` three times, then three fault modes. `m2_checks.py` runs `m2_010_realpg_check.py` with PostgreSQL16 binaries and an in-memory chain extension to011, then `--mutate-unlocked-assistance`. `negative_controls.py` runs the exact old revisions and fixture mutation only under negative-tree/. The known metadata diagnostic ran separately through `run_tests.py -q -s tests/test_cross_state_metadata_refusal_review.py` with only its disposable backend selected. Exact child command arrays, cwd, exit and private PostgreSQL port are recorded in result.json, not inferred from tail output.

Evidence, retained ignored under `venv/final-merge-6463b40-637a455-20261226/`: preflight.json, tested-manifest.json, backend/focused/timing.xml and logs/exit.json, timing-properties.json, mode execution logs, stabilization/runs/*/result.json and output.log, realpg-run-1/2/3.log, old-seven.log, old-four.log, premature-completion.log, m2-positive.log, m2-negative.log, metadata-diagnostic.log/exit.json, final-correction-ledger.json, baseline-source-differences.json, staged-paths.txt and final-audit.json. Raw actual credentials and environment files were not copied into test trees or recorded in these reports.

### Readiness, limitations, final staging and manual boundary

No new material security, data-integrity or lifecycle defect was discovered. Ready for the operator's **manual final local integration commit**, with the explicitly accepted limitations still open: Member3 refused-callback metadata/internal-note side effects (owner correction before live approval), exactly synchronized rate-limit over-refusal, production TLS preparation overhead and total hosted receiver latency unverified, optional reading-identity proposal excluded, compiler-dependent firmware skips and physical hardware outstanding. Callback timeout20 supplies configured headroom but proves no hosted timing guarantee. Hosted schema/grants/fixtures, deployed routing, live schedulers/callbacks and actual hardware remain outside this acceptance.

The environment file remains byte-for-byte unchanged; CALLBACK_TIMEOUT_SECONDS=20 and DISPATCH_API_URL, BIN_API_URL, BIN_FLEET_URL and COLLECTION_STATUS_URL remain disabled. All9 preserved ignored verification journals are unchanged. Staged configured-secret scan found no matches; no credentials were displayed, regenerated or staged. All numbered migrations, capacity/reservation/request-identity/assistance-locking safeguards, fleet auth/recovery code, Member1 cycles/rearm and hardware remain protected. No automatic commit, push, main/remote branch change, silent stash, destructive reset/cleanup, hosted access, new dependency install, proposal application or firmware flashing occurred.

Final state: **22 intended staged paths**, no unresolved conflicts, no unstaged tracked edits and no untracked nonignored paths; ignored test outputs, dependency junctions, environments and preserved journals stay outside Git. Relative to the committed Member1 merge, the exact staged paths are:

```text
backend/app/routers/complaints.py
backend/app/routers/incidents.py
backend/app/services/rate_limit.py
backend/tests/fake_supabase.py
backend/tests/realpg/test_rate_limit_concurrency.py
backend/tests/test_authorization_matrix.py
backend/tests/test_rate_limit_race.py
docs/DEMO_SCRIPT.md
docs/INTEGRATION_GUIDE.md
docs/MEMBER3_TRACEABILITY.md
docs/VIVA_QA.md
docs/member2/FINAL_INTEGRATION_REPORT.md
docs/member2/IMPLEMENTATION_PLAN.md
docs/member2/INTEGRATION_HANDOFF.md
frontend/package.json
frontend/src/lib/api.js
frontend/src/lib/session.js
frontend/src/pages/auth/Login.jsx
frontend/tests/browser/member3/e2e.mjs
frontend/tests/browser/member3/server.py
frontend/tests/browser/member3/supabase_stub.js
frontend/tests/session.test.mjs
```

The six first-merge test/harness corrections remain in HEAD; this phase adds the two remaining reviewed targets and three Member2 report appends alongside exact incoming Member3 content and the guide/package resolutions. No corrective artifact was overwritten. Both full and nonpatch staged whitespace checks exit0 in this phase; the earlier Member1 patch-context warnings are not newly introduced changes here.

Operator-only review and manual merge commit (not executed):

```powershell
git status
git diff --cached --stat
git commit -m "Merge Member 3 637a455 and complete local integration acceptance"
```

**STOPPED uncommitted with HEAD6463b40 and MERGE_HEAD637a455.** The operator will review and manually commit. Keep integration URLs disabled. Any hosted readiness/live rehearsal remains a separately authorized phase with the existing owner and deployment gates; no live action follows automatically from this local result.
