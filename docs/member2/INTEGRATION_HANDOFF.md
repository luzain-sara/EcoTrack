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
