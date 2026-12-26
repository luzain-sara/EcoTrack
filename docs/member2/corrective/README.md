# Corrective integration artifacts — 2026-12-24

These files are prepared for later controlled integration. Nothing here was applied to the working branch's tests, production code or migrations. Exact scratch inputs: Member 2 `58db93788edf94ba71f8b20af0606bc3ca8548ff`, Member 1 `f2665f216064bfdca10a8929705588b33ac14bf5`, Member 3 `19cd6a489162c96f009dfc62832f8886bca2fd06`.

- `combined_merge_member2_tests.original.patch`: exact original Git bytes, including its explanatory preamble. Preserved for comparison; do not apply it.
- `combined_merge_member2_tests.corrected.patch`: replacement patch for the same three Member 2 test files, based on 58db937. Explicit fleet lifecycle, guarded completion, identity checks, a premature-completion regression, real GET bridge and accurate scripted read-model status. Retains/strengthens the hold assertions and explicit optional-auto-rearm fixture. No skips/xfails added.
- `migration011-permission.corrected.patch`: focused patch against the incoming `supabase/tests/realpg/check_011_populated.mjs` from f2665f2. Exact 42501 permission assertions, role verification, real service_role UPDATE, protected snapshot checks, intentionally granted UPDATE and unrelated SQL-error negative controls.
- `check_011_populated.corrected.mjs`: complete reviewed output of the preceding patch, for inspection. **Do not run from this documentation folder**: module imports and fixture paths require its original location under `supabase/tests/realpg/`.
- `test_stale_completion_reproduction.py`: deliberately RED safety regressions, no skips/xfails. Copy into `backend/tests/test_fleet_stale_completion_reproduction.py` in the scratch/combined tree. Seven desired refusal assertions fail against exact 19cd6a4 production code, exposing false resolution. Do not turn them into passing compatibility assertions or include them as a green result.

Both corrected patches use UTF-8 LF bytes. `git apply --check` and normal application were verified in a fresh independent temporary directory against their exact base files, and resulting content matched the tested scratch files after line-ending normalization. Their index headers retain exact base blob IDs for later three-way application. A first transfer using Windows text-mode CRLF was rejected; corrected LF artifacts passed. The original patch is unchanged byte-for-byte.

Scratch location retained for review: `venv/integration-corrective-scratch/` (ignored by the repository). It is a file-level source composition of the three exact checkpoints, not a branch/worktree merge. Package test lists retain their union. One unresolved scratch conflict in `docs/INTEGRATION_GUIDE.md` was irrelevant to these focused tests and is not a production-source conflict. No ignored .env or demo credential file was copied. Python used the existing root venv with database credentials and all integration URLs blank in its child process. Locked Node dependencies were installed only in this scratch copy, without install scripts; cache was incomplete, so npm registry access was necessary. No Supabase access occurred.

Executed from scratch `backend/`, with the root venv and blank SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY, DISPATCH_API_URL, COLLECTION_STATUS_URL, BIN_API_URL, BIN_FLEET_URL:

```powershell
& 'C:\Users\Luzain Sara\EcoTrack\venv\Scripts\python.exe' -m pytest -q tests/test_fleet_member3_contract.py tests/test_fleet_member3_engine_bridge.py tests/test_fleet_phase6c_integration.py tests/test_partial_collection.py
# 109 passed, exit 0, final corrected files; no skips.
& 'C:\Users\Luzain Sara\EcoTrack\venv\Scripts\python.exe' -m pytest -q -s tests/test_fleet_stale_completion_reproduction.py
# 7 failed, exit 1: desired safety expectations expose Member 3 production blocker.
```

From scratch `supabase/tests/realpg/`, after applying the permission correction there:

```powershell
node check_011_populated.mjs
# Private PostgreSQL 17.12; 010 present; 12 checks passed, exit 0.
```

The Node script starts/stops its own temporary loopback cluster and applies the actual local migration files, including 010 and 011. It does not use the shared/existing PostgreSQL service or any hosted DSN. Negative grant/RLS injection is confined to a transaction in that disposable cluster and rolled back. No migration file was changed. The unnumbered reading-identity proposal is not loaded by this harness.

Separate lifecycle negative control: temporarily restored the original immediate-COLLECTED getter in the scratch test class; the new regression failed (`COLLECTED != ASSIGNED`, pytest exit 1). Restored corrected content immediately afterward. No mutation remains in either patch or tested final scratch files.

Later, **only after authorization to integrate exact checkpoints and after Member 3's blocker correction is reviewed**, inspect the index/base files and use:

```powershell
git apply --3way docs/member2/corrective/combined_merge_member2_tests.corrected.patch
git apply --3way docs/member2/corrective/migration011-permission.corrected.patch
```

Do not apply the original patch first. Re-review conflicts individually and retain all assertions. These commands were not executed on feature/truck-dispatch. Full combined regression, browser, concurrency and hosted-readiness gates still remain.
