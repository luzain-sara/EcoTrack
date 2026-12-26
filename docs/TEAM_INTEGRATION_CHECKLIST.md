# Three-member integration checklist (Members 1, 2 and 3)

Prepared 2026-12-20 by Member 3 (Rachana). Companion documents: [SMART_BIN_BACKEND.md](SMART_BIN_BACKEND.md) (the Member 1 design
and API), [HOSTED_VERIFICATION_CHECKLIST.md](HOSTED_VERIFICATION_CHECKLIST.md), [LOCAL_STARTUP_AND_TOOLS.md](LOCAL_STARTUP_AND_TOOLS.md).

## 0. How to read the evidence

| Label | Means | Today |
|---|---|---|
| **LOCAL** | automated tests on a developer machine with fake Supabase clients, mocked HTTP and an in-memory Postgres (PGlite) | done, numbers below |
| **HOSTED** | run against the shared Supabase project and deployed services | **NOT DONE** for anything in this document; Luzain coordinates it |
| **HARDWARE** | run on a real ESP32 with real sensors | **NOT DONE**; the firmware compiles (2026-12-20) but has never been uploaded or run |

A green LOCAL result proves the code against our own simulation of the other side. It does not prove the real services agree.

## 1. Branches (verified on GitHub 2026-12-20)

| Branch | Commit | Owner | Notes |
|---|---|---|---|
| `rach-m3` | `42e0457` | Member 3 | includes the receiver reconciliation fix (`7346ce3`, `23b33d4`) and the hardware prep commit |
| `feature/truck-dispatch` | `89995ea` | Member 2 | Phase 6B, migration 007; Luzain is integrating `23b33d4` |
| `feature/municipal-dashboard` | `7d78353` | Member 1 | Vaishnavi's original frontend-only dashboard, unmodified |
| `integration/municipal-dashboard` | `16e8e62` | Member 3 | `rach-m3` + Luzain `c413107` + dashboard at `/municipal`; bins still demo |
| **`feature/member1-backend`** | pushed tip: `git ls-remote origin feature/member1-backend` (base `308ddeb`; this doc was written in the last of four commits on top of it) | Member 3 on Member 1's behalf | the integration branch + `rach-m3` + Luzain `89995ea` + the Member 1 backend, dashboard wiring, migration 008 and, on top of `308ddeb`: (1) SMART_BIN collection cycles, dispatch and migration 009, (2) the dashboard collection panel, (3) the dual-bin firmware, (4) docs |
| `main` | `c5139ae` | all | untouched by any of this |

`feature/member1-backend` contains `23b33d4`, `42e0457` and `89995ea` (checked with `git merge-base --is-ancestor`). It does not contain
Vaishnavi's original commit `7d78353`: her dashboard reached it through Member 3's re-integration. **Nothing is merged to `main`.**
Nothing from this work should be merged until each owner has reviewed their part.

## 2. Local test evidence (branch `feature/member1-backend`, after the collection, dashboard and dual-bin commits)

| Suite | Result |
|---|---|
| Backend `pytest` | **1238 passed, 8 skipped** (was 1006; 182 new for collection and dispatch, 50 for the dual-bin firmware contract) |
| Database (PGlite) `supabase/tests` | **476 passed** (was 429; 47 are migration 009, 43 are migration 008) |
| Frontend `npm test` | **248 passed** (was 230; 18 new for the collection panel and API) |
| Firmware compile (`arduino-cli`, both sketches) | **PENDING: no Arduino tooling available; never compiled** |
| `hardware/tests/test_dual_core.cpp` (host g++ test) | **PENDING: no compiler available; never run** |
| Frontend lint and build | clean |
| Python lint | not run (`ruff` not installed here; compile check only) |

Member 3's receiver fix passes in the same run (`test_collection_reconcile.py`).

## 3. Migrations 005 to 011: coordinate with Luzain

**Current order (2026-12-24): 001-004, 006, 007, 005, 008, 009, 010 (Member 2, request identity), 011 (Member 1, follow-up and official quantity; depends only on 009).** None is applied by us. The reading-identity file in `docs/proposals/` has no number and is not part of the chain. Branch tips and test counts further down are from 2026-12-20; current ones are in [MEMBER1_TRACEABILITY.md](MEMBER1_TRACEABILITY.md).

Nothing below has been applied to the shared Supabase project (`urhrlenxavrdiwkkrecv`) by Member 3. **Luzain applies and verifies them.**

| # | File | Owner | Requires | Adds / changes |
|---|---|---|---|---|
| 001-004 | citizen portal, fleet | M3, M2 | | already hosted (per Luzain) |
| 005 | `005_member3_dispatch_sync.sql` | M3 | 001 | complaint columns for dispatch cancellation |
| 006 | `006_member2_cancel_guard.sql` | M2 | 001-004 | `fleet_cancel_request_guarded` |
| 007 | `007_member2_quote_guard_and_callback_recovery.sql` | M2 | 001-004 | quote guard trigger, replaces `fleet_approve_quoted`, `fleet_callback_requeue` |
| **008** | `008_member1_smart_bins.sql` | M1 (built by M3) | **001 only** | four new `smart_bin*` tables; changes nothing existing |
| **009** | `009_member1_smart_bin_dispatch.sql` | M1 (built by M3) | **001 and 008** | six threshold and timestamp columns on `smart_bins`, the table `smart_bin_collection_cycles` with its guard trigger; touches no `fleet_*` object. **Apply 008 and 009 together**: the backend now writes the new columns |

* Luzain's order: **006, then 007, then 005**. 008 is independent: it was tested (LOCAL, PGlite) in six orders, including 006, 007, 005,
  008; 008 between 006 and 007; 008 before 005/006/007; right after 001; and without 007. Each includes a second full run. Suggested:
  apply 008 last, on its own, so it can be rolled back or dropped separately (four tables, nothing else depends on them).
* **Re-running 004 after 007 restores the old, weaker `fleet_approve_quoted`** (Luzain's own warning in 007): after any re-run of 004,
  run 007 again.
* 006 fails on its own without 001-003; that is expected, not a bug.
* **Open question for Luzain:** please confirm the number 008 and that nothing else is planned under it. If she prefers another number, only
  the file name and two documentation lines change.
* Decide who applies 008 and when, and whether the bin tables go in the same maintenance step as 005-007.

## 4. Consolidated checklist

Tick when done. `[L]` local, `[H]` hosted, `[HW]` hardware.

### Member 3 (Rachana)
- [x] [L] Receiver reconciliation of collection reports pushed (`7346ce3`, `23b33d4`), 72 tests
- [x] [L] Hardware preparation (`42e0457`); both sketches compile, not flashed
- [x] [L] Municipal dashboard integrated admin-only at `/municipal` (`16e8e62`)
- [x] [L] Member 1 backend built on a separate branch for review (`5d93667`)
- [ ] [H] Complaint bin card reads the real bin service: set `BIN_API_URL` and `BIN_API_KEY` **only after** the bin service is deployed and verified
- [ ] [H] Receiver callback endpoint verified against Luzain's real sender (after she integrates `23b33d4`)
- [ ] Review Luzain's integration of `23b33d4` when she pushes it

### Member 2 (Luzain)
- [x] Phase 6B pushed (`89995ea`)
- [ ] Confirm 008 as the number for Member 1's migration (section 3)
- [ ] [H] Apply 006, 007, 005 in her order; apply or schedule 008; record the result
- [ ] Finish integrating `23b33d4` and push
- [x] Approved the SMART_BIN dispatch architecture, migration 009 and the dual-bin firmware (relayed by Rachana; implemented on `feature/member1-backend`)
- [ ] Answer the five contract questions (lost response then `COLLECTED`, leftover visibility for the Member 1 key, 0.01 kg lower bound, free-form `reference`, priority mapping): SMART_BIN_BACKEND.md 11.12
- [ ] [H] Confirm 009 as the number, apply 008 then 009, issue `FLEET_MEMBER1_KEY`, run the hosted dispatch checks D1 to D16
- [ ] [H] Re-run her contract check (`backend/scripts/m3_contract_check.py`) against the hosted receiver

### Member 1 (Vaishnavi)
- [ ] Review `docs/SMART_BIN_BACKEND.md` and answer the decisions in section 5
- [ ] Review the dashboard wiring in `MunicipalDashboard.jsx` (her layout and CSS classes are kept; data is now passed in) and the new Collection requests panel on Smart Bins
- [ ] Review SMART_BIN_BACKEND.md section 11 (thresholds 90/70 per bin, weight utilisation = net weight / `capacity_kg`, quantity, no auto-approve, no auto-cancel)
- [ ] Decide if the demo fallback (shown when the bin service is unreachable) should stay
- [ ] [HW] Buy the 5 kg or 10 kg load cell; choose and record which
- [ ] [HW] Build, compile, calibrate and bench-test the firmware (section 6 of `LOCAL_STARTUP_AND_TOOLS.md`); for two bins: `hardware/esp32_dual_bin/`, HARDWARE_SETUP.md section 12, 2 HC-SR04, 2 HX711, 2 load cells, 2 + 2 resistors
- [ ] [HW] Decide the second bin's id and coordinates (placeholder `IND-002`) and each load cell's rating (5 or 10 kg, per bin)

### Cross-member
- [ ] [H] Run `HOSTED_VERIFICATION_CHECKLIST.md` end to end after the migrations are applied
- [ ] Agree who deploys the separate bin service and where (see section 6)
- [ ] Agree the retention policy for `smart_bin_readings`
- [ ] Review everything above, then decide how and when to merge to `main` (not done, not requested)

## 5. Decisions needing Vaishnavi's approval

Each default below is **implemented but unconfirmed**. If she changes one, the change is local to the file shown.

| # | Decision | Implemented default | Where |
|---|---|---|---|
| 1 | Telemetry endpoint and header | `POST /api/telemetry/readings`, header `X-Device-Key` | `routers.py`, firmware `config.h` |
| 2 | Payload | `bin_id`, `weight_kg`, `fill_level_percent`, `distance_cm`, `timestamp`; at least one measurement; unknown fields rejected | `validation.py` |
| 3 | Device keys | one key per bin, shown once, hashed (SHA-256), revocable; one shared key is not supported | `devices.py` |
| 4 | Thresholds | warning 75, critical 90, clear 70 (hysteresis), configurable per bin | migration 008, `domain.py` |
| 5 | Offline rule | no reading for 3 x the report interval (90 s at 30 s); never-reported bins are "No data", not offline | `monitor.py` |
| 6 | Weight | limited by the bin's own load cell rating (`rated_kg`, 5 or 10); a reading above is rejected as a sensor fault; 90% of the rating raises an alert; weight never decides the fill level | `validation.py`, `ingest.py` |
| 7 | Capacity | `capacity_kg` is informational (the demo bin is a few kg, not 60) | schema |
| 8 | Alert model | opened on transitions, auto-resolved when cleared, manually resolvable and persistent; one open alert per bin and type | `alerts.py` |
| 9 | Offline detection timing | lazy: runs when an official lists bins, alerts or analytics, or calls `POST /sweep`; no scheduler | `monitor.py` |
| 10 | Lookup service | `GET /api/bins/{bin_id}` only in a separate process (port 8100), because the main API already has an admin route with that path | `service_app.py` |
| 11 | Analytics definitions | availability = readings received / expected at the interval; "collections detected" = a fall of at least 40 points between readings (a heuristic, not a truck record) | `monitor.py` |
| 12 | Demo fallback | when the bin service is unreachable the dashboard shows the labelled demo bins and the error; real and demo are never mixed | `MunicipalDashboard.jsx` |
| 13 | Data retention | none implemented (about 2,880 rows per bin per day at 30 s) | open |
| 14 | Who may issue or revoke device keys | any admin | `routers.py` |

## 6. Remaining dependencies

**Approved by Luzain and implemented locally (2026-12-20), not applied and not hosted-verified:** [SMART_BIN_DISPATCH_PROPOSAL.md](SMART_BIN_DISPATCH_PROPOSAL.md) (what was approved and how it changed; the build is in
[SMART_BIN_BACKEND.md](SMART_BIN_BACKEND.md) section 11, migration 009) and [DUAL_BIN_FIRMWARE_DESIGN.md](DUAL_BIN_FIRMWARE_DESIGN.md) (section 13; the single-bin firmware is unchanged; never compiled).
Earlier statements in this repository that development had stopped are superseded by this approval.


1. Luzain: confirm and apply 005-009 (section 3); answer the SMART_BIN contract questions (11.12); issue `FLEET_MEMBER1_KEY`.
2. Vaishnavi: approve or change section 5; supply the hardware and bench-test it.
3. Deploy the separate bin service; then set `BIN_API_URL` and `BIN_API_KEY` on Member 3's side (both are empty today, so Member 3's mock bins stay in use).
4. Run the hosted verification; none of it has been run.
5. Compile and upload the firmware; the HTTPS root CA for the API host must be placed in `secrets.h`.
6. Retention policy; a scheduler for the offline sweep if alerts must fire with nobody looking at the dashboard; a shared rate limit if the API runs more than one worker.
7. Python lint (`ruff`) was not available and has not been run.
8. Compile both firmware sketches (`arduino-cli`) and run `hardware/tests/test_dual_core.cpp`; nothing has been compiled.
9. Multi-connection concurrency of the cycle table and a real two-service run (hosted checklist D-rows).
