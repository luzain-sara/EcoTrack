# P0 resumption verification — 2026-12-25

New exact inputs: Member 1 `c3b457fc28a8432fffdaac40a5c54f51b595a0c5`, Member 3 `7b53db2d9469a866986d3a0831a875b0b4c80ddb`, Member 2 baseline `58db93788edf94ba71f8b20af0606bc3ca8548ff`. Neither incoming checkpoint contains the other. No working-branch merge occurred.

Original artifacts remain unchanged. The original `test_stale_completion_reproduction.py` was copied byte-for-byte into ignored `venv/resumption-p0-scratch/backend/tests/test_fleet_stale_completion_reproduction.py`: **7 passed, 0 failed, 0 skipped**. Restoring exact 19cd6a4 callback/reconciliation implementation only in scratch made all seven fail; new production files were restored in finally.

New artifacts:

- `combined_merge_member2_tests.p0-reviewed.patch`: supersedes the *application intent* of the older corrected test patch for this new receiver, without overwriting that artifact. Based on the three 58db937 test files; explicit lifecycle retained, truck identity added, actual scoped GET bridge retained, completed-assignment fixture added, unconditional completion assertions retained. No legacy counts-availability early return. Three files / tests only; no skips/xfails. In a later combined tree, incoming edits to these same files require reviewed three-way conflict resolution, not blind replacement.
- `test_p0_authoritative_contradictions_review.py`: four additional desired-refusal tests through the real callback route. All four currently fail, exposing malformed-authority automatic resolution. Copy into the scratch backend/tests directory; do not change the original seven or convert these red expectations into success assertions.

Focused execution, from scratch backend with root venv and blank SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY and all integration URLs:

```powershell
& 'C:\Users\Luzain Sara\EcoTrack\venv\Scripts\python.exe' -m pytest -q -rs tests/test_fleet_stale_completion_reproduction.py
# 7 passed; exit 0
& 'C:\Users\Luzain Sara\EcoTrack\venv\Scripts\python.exe' -m pytest -q -rs tests/test_completion_verification.py tests/test_integration_member2_real_routes.py tests/test_partial_collection.py
# 236 passed; exit 0
& 'C:\Users\Luzain Sara\EcoTrack\venv\Scripts\python.exe' -m pytest -q tests/test_fleet_member3_contract.py tests/test_fleet_member3_engine_bridge.py tests/test_fleet_phase6c_integration.py
# 26 passed; exit 0
& 'C:\Users\Luzain Sara\EcoTrack\venv\Scripts\python.exe' -m pytest -q tests/test_fleet_callbacks.py tests/test_fleet_phase6b_recovery.py
# 82 passed; exit 0
& 'C:\Users\Luzain Sara\EcoTrack\venv\Scripts\python.exe' -m pytest -q -s tests/test_p0_authoritative_contradictions_review.py
# 4 failed; exit 1 — unresolved mandatory fail-closed gate
```

Corrected permission harness in scratch `supabase/tests/realpg`:

```powershell
node check_011_populated.mjs
# Fresh PostgreSQL 17.12; 12 passed, exit 0; 010 and 011 present, both permission negative controls preserved.
```

From scratch `supabase/tests`:

```powershell
node --liftoff-only --test smart_bin_011_existing_data.test.mjs
# 18 passed, 0 skipped, exit 0.
```

Scratch production conflicts from overlapping input histories were resolved only after byte comparison proved exact normalized Member 1/3 contents identical for the callback/reconciliation/partial-collection files. Stronger local test-double behavior was retained instead of incoming immediate-COLLECTED behavior. Dependencies were reused from existing local node_modules through scratch junctions; no new package install or hosted access. No .env or actual credentials were copied. One scratch documentation conflict remains outside executable test sources. These are focused scratch results, not an integrated branch or full combined acceptance.

See FINAL_INTEGRATION_REPORT.md for the malformed authority cases, timeout assessment and stopped merge gate. Do not merge or apply patches until the remaining gate is addressed or explicitly resolved by the operator with the owner.
