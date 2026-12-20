# Integration Handoff — Member 2 (Fleet, GPS, Dispatch, Driver Portal)

**Status: PROPOSAL for Member 1 and Member 3. Nothing below is implemented yet.** Full detail: `API_CONTRACT.md`. Please reply with objections before Phase 2 (approx. +5 h from approval).

## TL;DR
- I keep **Member 3's contract exactly as already written in their code** (`POST /api/dispatch/requests`, `POST …/{request_id}/approve` with no body, callback `POST /api/integrations/collection-status`). No `/v1`; changes are additive only.
- My code lives in the **same FastAPI app** under `backend/app/fleet/` and the same React app under `pages/fleet`, `pages/driver`. New DB tables are prefixed `fleet_` in `supabase/migrations/002_member2_fleet_dispatch.sql` (needs your migration 001 first).
- I identify your records only by an external string id (`source_id`). I never read your tables; you never read mine.

## Member 3 (complaints / auth / incidents)
**You can start without changes** — set `DISPATCH_API_URL` to the app's own base URL and `DISPATCH_API_KEY` (your existing setting); your payload is accepted unchanged. **But three changes are required for a robust flow** (found in QA review against your code): **M3-R1** surface my approve `409 detail` and clear/re-ask the stored truck on failure (today `request_dispatch` never re-asks once `assigned_truck_info` is set, so a failed approve strands the complaint); **M3-R3** call `…/cancel` when rejecting/duplicating a dispatched complaint; **M3-R2 (recommended)** send `{"truck_id": assigned_truck_id}` when approving so the truck shown is the truck reserved. Also: the callback schema is frozen exactly to your `CollectionStatusUpdate` and `notes` will be a fixed template ("Collection is in progress." / "The waste has been collected."), never driver text or dispatch details. **Verified in Phase 1:** `recommended_truck` is limited to exactly the six fields you read, because you store the whole object and show `registration` + `eta_minutes` to citizens; everything else stays in the response's top-level `candidates` (which you ignore).

What I send you (existing contract): `POST /api/integrations/collection-status` `{source_id, request_id, status: IN_PROGRESS|COLLECTED, notes}` with `X-Integration-Key = INTEGRATION_API_KEY`. `request_id` (`DR-…`) never changes for a given complaint, so your `dispatch_request_id` check keeps working.

Requests (all optional, in priority order):
1. **(Required, M3-R1) Show my 409 detail and allow re-dispatch.** Approval can return `409` with `{"detail": "...", "code": "INSUFFICIENT_CAPACITY"}` (capacity was taken between recommendation and approval). Your `HttpDispatchClient` turns every non-2xx into a 502 and your complaint keeps the stale truck.
2. **(Optional) Accept `status: "ASSIGNED"`** in `/integrations/collection-status`. Until then my first approval of a complaint request must come from your flow (a dashboard JWT approval is refused with `APPROVAL_VIA_SOURCE_REQUIRED`); re-approval after a cancelled/declined assignment is allowed from my dashboard.
3. **Send `estimated_quantity_kg`** (number, optional). Without it I use category defaults (e.g. OVERFLOWING_BIN 120 kg, ROAD_DUMPING 200 kg).
4. **(Required, M3-R3) Call `POST /api/dispatch/requests/{id}/cancel`** `{reason}` when you reject/duplicate a complaint after a recommendation or approval (new endpoint; releases any reserved capacity). Also **(M3-R2, recommended)** send `{"truck_id": assigned_truck_id}` when approving.
5. Serious-incident categories are **rejected with 422** if they ever reach me (`SUSPICIOUS_OBJECT, POSSIBLE_HUMAN_REMAINS, BIOMEDICAL_WASTE, CHEMICAL_HAZARD`). `HAZARDOUS_WASTE` is accepted as normal waste but only goes to trucks flagged hazardous-capable.
6. Auth/roles: I reuse your `get_current_user`, `profiles.role` (`admin` for dashboard, `driver` for driver portal), and `audit_logs`. I will edit **only**: `main.py` (one include line), `.env.example` (append block), `App.jsx` and `Layout.jsx` (add routes/nav, replace the driver placeholder). Tell me if you're mid-edit on those.

Behavioural notes: recommendations **never reserve capacity**; approval reserves it atomically. If no truck fits you get `200` with `recommended_truck: null` (as you specified) and can ask again.

## Member 1 (smart bins / municipal dashboard)
Create a collection requirement when a bin is full:
```
POST /api/dispatch/requests        X-Integration-Key: <FLEET_MEMBER1_KEY>   (I will generate a placeholder in .env.example)
{ "source": "SMART_BIN", "source_id": "BIN-017", "reference": "BIN-017",
  "latitude": 12.9784, "longitude": 77.6408, "category": "OVERFLOWING_BIN",
  "priority": "HIGH", "estimated_quantity_kg": 120, "area": "Indiranagar" }
```
- Repeating the call for the same `source_id` is safe while the request is open (same `request_id`, no duplicate). After it is `COLLECTED`, a new POST for the same bin creates a **new** request (bins refill). Your key is scoped to `SMART_BIN` requests.
- Read status: `GET /api/dispatch/requests?source=SMART_BIN&source_id=BIN-017` → `status` (`OPEN, PENDING_APPROVAL, NO_TRUCK_AVAILABLE, ASSIGNED, IN_PROGRESS, COLLECTED, CANCELLED`), assigned truck/driver, timestamps.
- Dashboard embed: you can mount `frontend/src/pages/fleet/FleetDashboard.jsx` for admins, or call `GET /api/fleet/overview` (admin JWT). Please don't query `fleet_*` tables directly (RLS blocks the browser anyway).
- Question: do you want a **push** instead of polling? If so give me a URL + key; I'd send the same payload as the Member 3 callback.
- You do not exist on the remote yet, so I test with a mock caller; nothing in my code imports your code.

## Heads-up for Member 3 (found while verifying the baseline)
`npm run build` succeeds **without** `VITE_SUPABASE_URL` / `VITE_SUPABASE_ANON_KEY`, but the output is an empty app: `isConfigured` is statically false, so Vite removes the whole application. Make sure the Vercel project defines both variables at build time, and don't treat a green build without them as proof the app compiles. (Our tests build with placeholder public values; see RUNBOOK.md.)

## Shared conventions
- Errors: `{"detail": "...", "code": "SOME_CODE"}` (your existing `detail` handling keeps working).
- Times UTC ISO-8601 `Z`; weights in kg; coordinates WGS-84.
- Keys: separate secret per direction, header `X-Integration-Key`.
- Environment keys I add (placeholders only, no secrets): `FLEET_MEMBER1_KEY`, `GPS_STALE_AFTER_SECONDS` (120), `MAX_ACTIVE_ASSIGNMENTS` (3), `ROUTING_TIMEOUT_SECONDS` (2), `OSRM_BASE_URL` (empty = straight-line only), `DEMO_MODE` (false).

## Questions I need answered
1. M3: OK with requests 1–4? 2. M1: polling OK? Which fields do you want in the status? 3. Who creates the shared Supabase project and runs migration 001 (needed before I can test on real Supabase)? 4. Is `rach-m3` the branch I should build on, or is a PR to `main` coming first?

## Phase 2 status — what is operational and what is not (verified 2026-12-19)

| Endpoint | State | Notes |
|---|---|---|
| `POST /api/dispatch/requests` | **Operational — real recommendations since Phase 3 (see the Phase 3 note below; the 'interim' wording in this row is historical)** | Creates/updates idempotently per `(source, source_id)`. Returns `status: OPEN`, `recommended_truck: null`, `routing_method: null` = "not evaluated yet" (different from `NO_TRUCK_AVAILABLE`). No recommendation engine until Phase 3. Serious-incident categories → `422 SERIOUS_INCIDENT_NOT_DISPATCHABLE`. A key may create only its own source; an admin JWT only `SMART_BIN`. A collected complaint → `409 REQUEST_ALREADY_COLLECTED`; a collected bin may be requested again. |
| `POST /api/dispatch/requests/{id}/approve` | **Operational — quote-based since Phase 3 (the 'gap' described here is closed)** | Capacity is reserved atomically. Member 3's body-less call returns `409 NO_RECOMMENDATION` until Phase 3 provides a quoted truck. An explicit `{"truck_id": "TR-002"}` works (staff/tests). |
| `POST /api/dispatch/requests/{id}/cancel` | **Operational, not yet called by anyone** | Needs M3-R3. |
| `GET /api/dispatch/requests[/{id}]` | Operational | Scoped to the caller's source. |
| `POST /api/integrations/collection-status` (Member 3's, we call it) | **Not built** | SQL sets `callback_pending` (IN_PROGRESS on en-route; COLLECTED once the whole chain is collected); the sender is Phase 3. |
| Fleet, GPS, driver endpoints | Operational | See API_CONTRACT. |

**Keep `DISPATCH_API_URL` empty on Member 3's side until the teams coordinate the integration (Phase 6).** With it set, their "request dispatch" safely stores `recommended_truck: null` (verified by a test driving their real route through ours; no 500), but their approve then refuses with their own 409 ("has not recommended a truck"), so nothing can be approved until Phase 3.

### Required teammate changes (documented only; I did not edit their code)
| ID | Current behaviour (file) | Required change | Impact if not done | Blocks |
|---|---|---|---|---|
| **M3-R1** | `app/routers/admin_complaints.py` `request_dispatch` / `approve_dispatch` and `app/services/dispatch.py` `HttpDispatchClient._post` turn **every** non-2xx from us into a generic `502`, and once `assigned_truck_info` is set they never ask again. | Show our `detail`/`code` (409 `INSUFFICIENT_CAPACITY`, `TRUCK_NOT_ELIGIBLE`, `NO_RECOMMENDATION`) to the officer, and allow clearing `assigned_truck_info` to re-request a recommendation. | Officer sees "dispatch unavailable" for a stale quote and cannot retry. | Phase 6 / final integration only |
| **M3-R3** | `verify_complaint` with REJECTED/DUPLICATE never tells us. | Call `POST /api/dispatch/requests/{request_id}/cancel` with `{"reason": "..."}` (their key). | A rejected complaint keeps its reservation until an admin cancels the assignment. | Phase 6 only |
| M3-R2 (optional) | Approve is sent with no body. | Send `{"truck_id": <quoted registration's truck_id>}`. | None (we use the quoted truck). | — |

Compatibility approach: our endpoints accept their current payload unchanged; nothing in their code needs to change before Phase 6.

**Completion callback (Phase 2.5, verified in DB tests):** `COLLECTED` is sent only when the complaint and every leftover/extra-waste child are collected. If a leftover is cancelled the complaint is never reported collected; Member 3's officer closes it manually.

**Member 3 update `613b569` (merged 2026-12-19, docs + one test only; no `backend/app` or migration change) — requirements for the Phase 3 callback sender:**
- Send exactly `source_id`, `request_id`, `status`, `notes` (≤ 1000 chars); any extra field → 422, status other than `IN_PROGRESS`/`COLLECTED` → 422. Already how the frozen payload is defined.
- Their callback returns **409 while the complaint is still `VERIFIED`** (recommended but not yet approved). Our sender must only fire after our approve succeeded, and must treat 409 as retry-later, not as delivered; 401/503 = key problem, 404 = unknown complaint (do not retry forever).
- Send `INTEGRATION_API_KEY` on the callback; their outgoing `DISPATCH_API_KEY` is what we check (verified mapping, `app/fleet/deps.py`).
- `UNCOLLECTED_GARBAGE` and the other six categories are accepted by migration 002 and `WASTE_CATEGORIES` (a test keeps this in sync with their enum). No change needed.
- Their doc line 3 of `docs/INTEGRATION_GUIDE.md` ("neither teammate has pushed code") is now stale; not ours to edit.
- They ask for a hosted check of `has_function_privilege('authenticated','public.handle_new_user()','execute')` (expect false): same query is in our SQL Editor steps.

**Phase 3 (2026-12-20) — what changes for Member 3 once `DISPATCH_API_URL` is pointed at us (still empty today):**
- `POST /api/dispatch/requests` now returns a **real** recommendation: `recommended_truck` has exactly the six fields they read; **201** for a new request, 200 for an existing one. `NO_TRUCK_AVAILABLE` is a normal 200 with `recommended_truck: null`: their `approve` already refuses that case on their side.
- Their body-less approve reserves **only the truck we quoted to them** (BR-16) and answers `409` (`INSUFFICIENT_CAPACITY`, `TRUCK_NOT_ELIGIBLE`, `STALE_RECOMMENDATION`...) if it changed: **M3-R1 is therefore now required** (their client turns every non-2xx into a 502 and never re-asks), and **M3-R3** (call `/cancel` on reject/duplicate) still releases reservations. Both remain Phase 6 integration items.
- The callback sender is built and tested against **their real route**: `409` (complaint still VERIFIED) is retried, never treated as delivered. It stays **disabled** (`COLLECTION_STATUS_URL` empty) until both teams coordinate.

**Phase 4 (2026-12-20) — what the dashboard means for the other members:**
- *Member 3:* nothing changes in your code or contracts. The officer dashboard never approves a complaint-sourced request for the first time (the server returns `403 APPROVAL_VIA_SOURCE_REQUIRED`); it can only re-approve after an assignment was cancelled, and shows your rule in plain words. Your `DISPATCH_API_URL` can stay empty until you are ready (the callback sender is still disabled on our side).
- *Member 1:* no change. Smart-bin requests appear in the dispatch queue; staff may cancel them from the dashboard (`SMART_BIN` and `DRIVER_ASSISTANCE` only).
- *New endpoint (admin only):* `GET /api/fleet/drivers` -> `[{id, full_name, truck_id}]` for the driver picker.
- *Note:* a recommendation refresh from the dashboard never changes the truck quoted to Member 3 (BR-16); it only saves the latest ranking snapshot.

**Phase 5 (2026-12-20) — what the driver portal means for the other members:**
- *Member 3:* one shared-file edit, announced: in `frontend/src/App.jsx` the driver **Home** message now reads `You are signed in as a driver. <Open the driver portal>` (a link to `/driver`). The substring "signed in as a driver" your `tests/render.test.mjs` asserts is unchanged and that test still passes. `Layout.jsx` and `backend/app/main.py` were **not** touched in this phase; the nav entry *Driver portal* already existed. Callbacks are still **disabled** (`COLLECTION_STATUS_URL` empty): a driver's en-route / complete queues the status but nothing is sent until both teams agree.
- *Member 1:* no change. Waste a driver could not fit (`leftover`) or reports as extra (`EXTRA_WASTE`/`TRUCK_FULL`) becomes a new `DRIVER_ASSISTANCE` request linked by `parent_request_id`; it appears in the same dispatch queue and never reuses the original request's source id.
- *Contract change inside my module:* `GET /api/driver/me` now returns `tasks` (was `assignments`), `history` and `open_assistance`, and tasks are flat (no citizen/incident data, no complaint reference). New `GET /api/driver/assignments/{id}`; new admin-only, `DEMO_MODE`-only `GET /api/fleet/simulator/status` and `POST /api/fleet/simulator/tick`. No other consumer of `assignments` exists.
- *Environment:* `DEMO_MODE` (default `false`) is read from the **server process environment**; do not enable it in a shared or production `.env`. Phone location needs https (or localhost).
- *Data:* no migration. `scripts/demo_fleet.py` was exercised on the shared project **once, with the throwaway prefix `ZD`** (`apply`, a second idempotent `apply`, `gps`, `remove`): the demo driver signed in and saw a Fresh truck, afterwards no ZD truck, no `demo-*` user and no `.env.demo.local` remained, and the seed-data hash and role counts were identical before and after. The default `DM` set was applied later the same day with explicit approval: demo drivers `demo-dm-driver-1..3@example.com` and trucks DM-001..003 now exist on the shared project (credentials only in the git-ignored `backend/.env.demo.local`; cleanup: `python -m scripts.demo_fleet remove`, see RUNBOOK). Seed trucks/accounts untouched.

## Answers to Member 3's eight questions (`docs/INTEGRATION_GUIDE.md`, `aa57d35`) — Member 2, 2026-12-20

**Verified against** our real Python routers and real SQL on the hosted database, called through **your real `HttpDispatchClient`** (in-process, throwaway fixtures, no integration URL enabled): 34 checks, 0 failed, 0 fixtures left (`backend/scripts/m3_contract_check.py`, re-runnable; refuses to run if an integration URL is set). Your `test_integration_member2_real_routes.py` also passes in the merged tree (it still scripts the SQL functions; ours are covered by `supabase/tests/fleet_*.test.mjs`). **Still not verified:** two real services over HTTP with your migration 005 applied, and real two-session concurrency.

| # | Your question | Answer |
|---|---|---|
| 1 | `/cancel` also cancels EN_ROUTE/ARRIVED assignments: intended? distinct code? | **Changed in Phase 6A (needs migration 006): your key can no longer cancel once the truck has set off.** `ASSIGNED` and `ACCEPTED` still cancel (`200 {request_id, status:"CANCELLED", released_kg}`, reservation released, driver's job disappears with an explanation). From `EN_ROUTE`/`ARRIVED` your key gets **`409` code `REQUEST_IN_PROGRESS`** (`extra: {status:"IN_PROGRESS", assignment_status}`), decided inside the database transaction (no race with the driver's tap) and writing nothing. Fleet officers can still cancel at any active state on our dashboard. Idempotent repeats (`released_kg: 0`) and `REQUEST_ALREADY_COLLECTED` are unchanged. If 006 is not applied yet your cancel answers `503 MIGRATION_REQUIRED`; your client reports that as an uncertain upstream failure (`502 DISPATCH_UPSTREAM_ERROR`, retryable, `outcome_uncertain`), the complaint stays `ASSIGNED` with `dispatch_cancel_status = PENDING`, and repeating the reject after 006 is applied succeeds (driven through your real reject route in `test_fleet_phase6a_member3_flow.py`; the hosted 503 body was checked raw). Cancelling a request does **not** cancel its extra-waste child requests (see "Cancel scope"). |
| 2 | 404 `REQUEST_NOT_FOUND` on cancel is a failure; repeat = `released_kg: 0`? | **Yes to both.** Unknown id and *another source's id* both answer `404 REQUEST_NOT_FOUND` (by design, we never reveal other sources' ids). Repeat cancel: `200`, `released_kg: 0`. Collected: `409 REQUEST_ALREADY_COLLECTED`, nothing changes. A `MOCK-…` id is always 404 here, so your leftover special case is right. |
| 3 | Is a `200 {"ignored": true}` reply to a late callback OK, or prefer 409? | **200 is fine.** Our sender treats any 2xx as delivered and clears `callback_pending` (compare-and-clear). Keep `409 COMPLAINT_CANCELLED` / `409 CANCELLATION_IN_PROGRESS` as you have them: our sender keeps the callback pending and retries with backoff (`CALLBACK_MAX_ATTEMPTS` = 8), then parks it where staff see it (`GET /api/dispatch/callbacks`). **Retries have no timer yet**: they run on the next driver en-route/complete or `POST /api/dispatch/callbacks/retry` (Phase 6). Our `/cancel` also clears `callback_pending`, so a late callback only happens for one already in flight. |
| 4 | Fixed `reason`, no `cancelled_by`? | **Fine.** `reason` must be 1–500 characters; the model is strict (an unknown field is `422`). The audit row records actor kind `INTEGRATION` and the reason (the asserted caller name is recorded on approve, not on cancel). |
| 5 | `recommendation_version: 0` = "no version"? | **Correct.** For a request that is already `ASSIGNED`/`IN_PROGRESS`, create answers the assigned truck with `recommendation_version: 0` and recomputes nothing. See the versioning rules below. |
| 6 | 15 s with connect-only retry? | **Acceptable.** Create = one DB write + ranking (OSRM capped at 2 s, otherwise straight-line), measured on the hosted project, five creates from a developer machine: median 3.0 s, max 4.4 s (includes network round trips; well inside 15 s). A read timeout is not retried by you: that is right, because a repeat create is idempotent but **bumps the version again** (below), so keep the newest version you received; a stale one only yields `409 STALE_RECOMMENDATION` and a re-request. |
| 7 | C6: business rule for cancelling a request already en route / collection in progress? | **Decided and implemented on our side (option A of the Phase 5 proposal), pending your agreement and migration 006:** a source key may cancel only while the assignment is `ASSIGNED`/`ACCEPTED`; once `EN_ROUTE`/`ARRIVED` the answer is `409 REQUEST_IN_PROGRESS`. Your page cannot rely on the complaint status for this (it lags ours: callbacks are disabled and `ACCEPTED` never calls back), so this server-side guard is the source of truth. **Your side:** `interpret_error(409, {code:"REQUEST_IN_PROGRESS"})` already classifies it BUSINESS, not retryable, not uncertain and does not discard the held truck (re-checked against your real function and in `m3_contract_check.py`), so your reject route answers `409 REQUEST_IN_PROGRESS` (`kind BUSINESS`, `outcome_uncertain false`), the complaint stays `ASSIGNED` with `dispatch_cancel_status` unset, and the same reject succeeds (`REJECTED`, `CONFIRMED`) once the fleet officer has cancelled the assignment (driven through your real routes in `test_fleet_phase6a_member3_flow.py`). We suggest a friendlier officer message ("the truck is already on its way: ask the fleet officer to cancel it") keyed on that code; optionally call `GET /requests/{id}` first (now has `assignment_status`). No change to your tests beyond what is listed under *Phase 6A* below. |
| 8 | Should `GET /requests/{id}` expose cancel/assignment detail? | **Done in Phase 6A (additive, works without migration 006):** `truck_id`, `assignment_status`, `cancelled_at` (see below). Existing fields unchanged: `request_id, source, source_id, reference, status, category, priority, estimated_quantity_kg, estimated_quantity_source, latitude, longitude, area, address, created_at`; `status` ∈ `OPEN, PENDING_APPROVAL, NO_TRUCK_AVAILABLE, ASSIGNED, IN_PROGRESS, COLLECTED, CANCELLED`. |

**Exact error format.** Every business refusal is `{"detail": "<text>", "code": "UPPER_SNAKE", "extra": {...}}` (`extra` only when there is data). Request-validation failures are `422 {"detail": [ ... ]}` with **no** `code` (your client maps that to CONTRACT). **Exercised against the hosted database through your real client:** `409 STALE_RECOMMENDATION {current_version}`, `409 TRUCK_NOT_ELIGIBLE {reasons}`, `409 INSUFFICIENT_CAPACITY {available_kg, required_kg}`, `409 NO_RECOMMENDATION`, `409 ALREADY_ASSIGNED`, `409 REQUEST_NOT_APPROVABLE {status}`, `409 REQUEST_ALREADY_COLLECTED`, `404 REQUEST_NOT_FOUND`, `404 TRUCK_NOT_FOUND`, `401/403` wrong key, `403 SOURCE_NOT_ALLOWED`, `422 SERIOUS_INCIDENT_NOT_DISPATCHABLE` (category `CHEMICAL_HAZARD`), `422` unknown cancel field. **Covered only by the code-to-status map (`rpc.CODE_STATUS`) and unit/SQL tests, not driven end to end:** `409 TRY_AGAIN` (lock contention), `503 NOT_CONFIGURED` (no key set on the server).

**Cancel scope.** `/cancel` cancels **only the named request**. Verified: after cancelling an assigned parent, its open extra-waste child (`DRIVER_ASSISTANCE`, linked by `parent_request_id`) stays `OPEN` in the queue for staff. You never see those children (they are not complaint-sourced); staff handle them on the dashboard.

**Eligibility** (re-checked under locks at approval, never trusted from the recommendation): truck `ACTIVE`, GPS ≤ 120 s old, a linked driver with role `driver`, waste type carried, fewer than 3 active assignments, free capacity ≥ the estimate. Failing rules come back as `TRUCK_NOT_ELIGIBLE` / `INSUFFICIENT_CAPACITY`.

**Versioning and expiry.**
- `recommendation_version` starts at 0 and goes up by 1 on every **key-caller** create/refresh (your create is a re-quote); a dashboard refresh never changes it or the quoted truck.
- Approve compares `recommendation_version` exactly with the stored one **before anything else, replays included**: a different value is `409 STALE_RECOMMENDATION` with `extra.current_version` and nothing is reserved. Approve of the same truck is an idempotent replay (`idempotent_replay: true`, one reservation); naming another truck after assignment is `409 ALREADY_ASSIGNED`.
- There is **no server-side expiry**: capacity, GPS and eligibility are revalidated at approval, so your 900 s policy is your own and harmless.

**Idempotency.** Create is idempotent on `(source, source_id)` (unique index): same `request_id` every time, `201` the first time and `200` after. Approve (same truck) and cancel replay safely. Nothing needs an extra header.

**Open issues found while verifying (none blocks the merge):**
1. **`TRUCK_NOT_ELIGIBLE.extra.reasons` shape.** We send objects `[{code, message}]` (documented in `API_CONTRACT`); your `_safe_extra` keeps only **strings**, so the officer sees no rule codes (message still correct, nothing breaks). One-line fix on your side: accept `{code}` objects. We would rather not change our documented shape; we can add a parallel `reason_codes: [str]` if you prefer that.
2. **Reassignment visibility — data now available (Phase 6A).** `GET /requests/{id}` returns `truck_id` + `assignment_status`; a reassignment shows as a different `truck_id`, an officer-cancelled assignment as `assignment_status: "CANCELLED"` with `status` back at `OPEN`/`PENDING_APPROVAL` (verified on the hosted DB). Your `reconcile` still needs a branch that uses it (complaint ASSIGNED vs fleet request not ASSIGNED, or a different truck): **Member 3 work, not done**. No callback is sent for reassignments.
3. Callback retries have no timer (Phase 6). Both services' two-process behaviour with migration 005 applied is untested.
4. **Q7 cancellation safety — fixed on our side in Phase 6A** (`REQUEST_IN_PROGRESS`, migration 006 **not yet applied**; until then key cancels fail closed with 503). **Orphaned children** on cancel remain by design (staff cancel them on the dashboard; documented in API_CONTRACT).

**Migration chain test (Member 2, new):** `supabase/tests/fleet_chain.test.mjs` applies 001–005 on PGlite in both orders (001,002,003,004,005 and 001,005,002,003,004), with and without automatic grants, re-runs 004 and 005, and checks invariants, function privileges and that a complaint with a pending cancel marker coexists with fleet data. SQL suite is now 272 tests. Migration 005 itself is **not applied** to the hosted project.

## Phase 6A (2026-12-20) — integration safety corrections: what changed for Member 3 / Member 1
**Required action for the team:** apply migration **006** (instructions in RUNBOOK, "Applying migration 006") before enabling `DISPATCH_API_URL`; until it is applied every key-caller cancel answers `503 MIGRATION_REQUIRED` (Member 3's client treats a 503 as an uncertain upstream failure, so a rejection stays pending and nothing is cancelled).

| Change | Member 3 impact |
|---|---|
| Source-key cancel refused from `EN_ROUTE`/`ARRIVED` with `409 REQUEST_IN_PROGRESS` (006) | Already classified BUSINESS / not retryable by `interpret_error`. Nice-to-have: show a dedicated officer message. Staff cancel on our dashboard unchanged. |
| `GET /requests/{id}` adds `truck_id`, `assignment_status`, `cancelled_at` | Additive; extra keys are ignored by a tolerant reader (their `get_status` reads by key). Needed for the reassignment branch in `reconcile` (not implemented). |
| Callback retries now run automatically (every >= 60 s, backoff + 8-attempt cap, parked stay visible) | None while `COLLECTION_STATUS_URL` is empty (still empty). When enabled, your `/collection-status` sees retries of undelivered callbacks (409 while the complaint is still VERIFIED is retried, 200 `ignored` is delivered): your idempotent handler is already compatible. |
| Test-stub edit in **your** file `backend/tests/test_integration_member2_real_routes.py` (merged branch only, needs your OK) | Seven lines (six string literals + the module docstring) renamed `"fleet_cancel_request"` -> `"fleet_cancel_request_guarded"` (the SQL function our key route now calls): the `cancelled_ok` stub, two `refuse(...)` stubs and three `sdb.last(...)` / call-list assertions. No assertion was weakened or removed. Please apply the same rename on `rach-m3`, otherwise those five tests fail after the merge. |

**Verification run (2026-12-20):** backend pytest, frontend, SQL suite (now includes `fleet_guard.test.mjs`), `backend/scripts/m3_contract_check.py` (hosted DB, throwaway fixtures): see IMPLEMENTATION_PLAN row 6A for counts. **Not verifiable until 006 is applied:** the live behaviour of the guard on the hosted database, including the key cancel-vs-en-route race (the script prints 5 `SKIP`s and instead proves the fail-closed 503; the guard itself is covered only by `fleet_guard.test.mjs` on a single-connection PGlite plus the lock-order argument in the migration header). Consequence: until 006 is applied, Member 3 cannot reject ANY complaint that has a dispatch (even an `ASSIGNED` one) once `DISPATCH_API_URL` is on; harmless while it stays empty. Re-run the script after applying 006: it must report `APPLIED`, `skipped 0`, `failed 0`.
