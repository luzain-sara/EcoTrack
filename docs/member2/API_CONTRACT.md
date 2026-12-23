# Member 2 — API Contract (v1, proposed)

Status: **Implemented locally; migration 010 verified on isolated PostgreSQL 16.16 (2026-12-23); hosted integration pending.** Base path `/api`. Historical phase notes below describe the implementation sequence; section 19 records the current verification and read contract.

## 0. Conventions
- **Versioning:** no `/v1` prefix. Member 3's code already hard-codes `/api/dispatch/requests…` **[VERIFIED]**. The contract is **additive-only**: new optional request fields, new response fields, new endpoints. Removing/renaming/changing the meaning of a field requires a new path and agreement with the consumer. Consumers must ignore unknown response fields.
- **Times:** UTC ISO-8601 with `Z` (`2026-12-19T09:30:00Z`). **Weights:** kg, number, ≤ 2 decimals. **Coordinates:** WGS-84 decimal degrees (`latitude` −90..90, `longitude` −180..180).
- **IDs:** `request_id` = `DR-<n>` (stable for the life of a request, including cancel/re-open). `truck_id` = truck code `TR-001`. Assignment/assistance ids are UUIDs. Callers never see internal truck UUIDs.
- **Error body** (compatible with Member 3's `{"detail": ...}` **[VERIFIED]**, with one additive field):
  ```json
  { "detail": "Truck TR-001 has 50 kg free but this collection needs 180 kg.", "code": "INSUFFICIENT_CAPACITY", "extra": { "available_kg": 50, "required_kg": 180 } }
  ```
  Framework (Pydantic) validation errors keep FastAPI's shape — `detail` is a list and there is **no `code`** — because a global validation handler would change the 422 shape Member 3's clients already depend on (verified in Phase 1). Business-rule rejections raised by this module (`FleetError`) always carry `code`, e.g. `SERIOUS_INCIDENT_NOT_DISPATCHABLE`, `INVALID_COORDINATES` for GPS updates, `TIMESTAMP_IN_FUTURE`. Until Phase 2 wires the create endpoint, a serious-incident category is rejected by the request model and appears in `detail[].msg`.
- **Auth schemes:** `JWT` = Supabase access token `Authorization: Bearer …` (role from `profiles`); `KEY` = header `X-Integration-Key`.
- **No-truck is not an error:** HTTP 200 with `recommended_truck: null`.

## 1. Authentication matrix
| Endpoint group | Allowed callers |
|---|---|
| `POST /dispatch/requests`, `GET /dispatch/requests*` | `KEY` (Member 3 / Member 1) **or** `JWT admin` |
| `POST /dispatch/requests/{id}/recommendation` | `KEY` or `JWT admin` |
| `POST /dispatch/requests/{id}/approve` | `KEY` (Member 3) or `JWT admin` |
| `POST /dispatch/requests/{id}/cancel` | `KEY` or `JWT admin` |
| `GET /dispatch/callbacks`, `POST /dispatch/callbacks/retry`, `POST /dispatch/callbacks/{id}/requeue` (Phase 6B, migration 007) | `JWT admin` only (a key, a citizen or a driver gets 401/403) |
| `/fleet/*` | `JWT admin` (GPS ingest also `KEY` for hardware/simulator) |
| `/driver/*` | `JWT driver` only (admins get 403) |
| `/fleet/simulator/*`, `/fleet/demo/*` | `JWT admin` **and** `DEMO_MODE=true` (else 404) |

Keys: Member 3 → me uses their existing `DISPATCH_API_KEY` (scope: `CITIZEN_COMPLAINT` requests only); me → Member 3 uses their `INTEGRATION_API_KEY`; Member 1 → me uses a separate `FLEET_MEMBER1_KEY` (scope: `SMART_BIN` only); hardware/simulator GPS uses `FLEET_GPS_KEY` (location ingest only). A key can read/list only requests of its own source type. An unset key never authenticates anything; if no key is configured the route returns `503`. Different secret per direction **[VERIFIED convention]**.

## 2. Dispatch requests (Member 1 / Member 3 / dashboard)

### POST `/api/dispatch/requests` — create (idempotent) and get a recommendation
Request (fields marked **NEW** are additive and optional; Member 3's current payload is valid as-is **[VERIFIED]**):
```json
{
  "source": "CITIZEN_COMPLAINT",
  "source_id": "5b1f7c2e-1d0a-4c1e-9d3f-0a1b2c3d4e5f",
  "reference": "BLR-CMP-1024",
  "latitude": 12.9784,
  "longitude": 77.6408,
  "category": "OVERFLOWING_BIN",
  "priority": "MEDIUM",
  "estimated_quantity_kg": 180,
  "area": "Indiranagar",
  "address": "100 Feet Road, Indiranagar"
}
```
| Field | Type | Rules |
|---|---|---|
| `source` | enum | `SMART_BIN`, `CITIZEN_COMPLAINT` (`DRIVER_ASSISTANCE` is internal; rejected `422` if sent by clients) |
| `source_id` | string 1–64 | external id; **idempotency key together with `source`** |
| `reference` | string ≤ 64, optional | human id for display |
| `latitude`, `longitude` | number | range-checked |
| `category` | enum | `OVERFLOWING_BIN, UNCOLLECTED_GARBAGE, MISSED_COLLECTION, ILLEGAL_DUMPING, ROAD_DUMPING, HAZARDOUS_WASTE, OTHER`. Serious-incident values (`SUSPICIOUS_OBJECT, POSSIBLE_HUMAN_REMAINS, BIOMEDICAL_WASTE, CHEMICAL_HAZARD`) → `422 SERIOUS_INCIDENT_NOT_DISPATCHABLE` |
| `priority` | `LOW|MEDIUM|HIGH` | default `MEDIUM` |
| `estimated_quantity_kg` **NEW** | number **0.01–2000** kg. **Required for a SMART_BIN request made with the bins key (422 if missing/null/invalid)**; optional for staff and complaints (see "SMART_BIN weight rules" below) | when optional and omitted: category default, reported in `estimated_quantity_source` |
| `area`, `address` **NEW** | string, optional | display only |

Response `201` (new) or `200` (existing request returned and recommendation refreshed):
```json
{
  "request_id": "DR-5001",
  "status": "PENDING_APPROVAL",
  "is_new": true,
  "estimated_quantity_kg": 180,
  "estimated_quantity_source": "PROVIDED",
  "recommended_truck": {
    "truck_id": "TR-002",
    "registration": "KA-01-FD-0002",
    "driver_name": "Demo Driver 2",
    "distance_km": 1.08,
    "eta_minutes": 3,
    "available_capacity_kg": 200
  },
  "candidates": [
    { "rank": 1, "truck_id": "TR-002", "registration": "KA-01-FD-0002", "driver_name": "Demo Driver 2",
      "distance_km": 1.08, "eta_minutes": 3.25, "available_capacity_kg": 200, "available_after_kg": 20, "score": 8.25,
      "reasons": [
        "Closest eligible truck: about 3 min (1.1 km, straight-line estimate)",
        "Has 200 kg free; this job needs 180 kg, leaving 20 kg",
        "Carries 1 other active task (+3 min workload penalty)",
        "Would be left with under 10% free capacity (+2 min penalty)" ] },
    { "rank": 2, "truck_id": "TR-003", "score": 11.23, "...": "same shape" } ],
  "rejected": [
    { "truck_id": "TR-001", "reasons": [ { "code": "INSUFFICIENT_CAPACITY",
        "message": "Needs 180 kg but only 50 kg free (500 max − 450 load − 0 reserved)" } ] }
  ],
  "routing_method": "STRAIGHT_LINE_ESTIMATE",
  "routing_fallback_reason": null,
  "recommended_at": "2026-12-19T09:30:00Z"
}
```
Compatibility with Member 3 **[VERIFIED in Phase 1 against `services/dispatch.py`, `routers/admin_complaints.py`, `services/complaints.py`]**: `request_id`, `status`, and `recommended_truck.{truck_id, registration, driver_name, distance_km, available_capacity_kg, eta_minutes}` are exactly the fields they read. **`recommended_truck` is deliberately limited to those six fields** (Phase 1 decision): Member 3 stores that whole object in `complaints.assigned_truck_info` and shows `registration` and `eta_minutes` to **citizens** once the complaint is assigned, so scores, reasons and capacity internals live only in the top-level `candidates` (which they ignore). `eta_minutes` is a whole number in `recommended_truck` and a decimal in `candidates`. **No truck:** `"status":"NO_TRUCK_AVAILABLE","recommended_truck":null`, `rejected` lists every truck with reasons.
**Idempotency:** same `(source, source_id)` ⇒ same `request_id`, no duplicate row. Terminal handling: `CANCELLED` ⇒ re-opened (`is_new:false`, audited); `COLLECTED` ⇒ `409 REQUEST_ALREADY_COLLECTED` for `CITIZEN_COMPLAINT`, but for `SMART_BIN` a **new** request (new `request_id`) is created because the bin can fill again; `ASSIGNED/IN_PROGRESS` ⇒ `200` with current status and **no** new recommendation (`recommended_truck` = the assigned truck). Body differences on a repeat call (e.g. changed weight) update the request only while it is `OPEN/PENDING_APPROVAL/NO_TRUCK_AVAILABLE`.

**SMART_BIN weight rules (`estimated_quantity_kg`; verified in code and by `backend/tests/test_fleet_smart_bin_quantity.py` + `supabase/tests/fleet_smart_bin.test.mjs`, 2026-12-20).** Layers, outermost first:
1. **API (`DispatchRequestCreate`)**: optional JSON number, **`0.01 <= kg <= 2000`**. Anything else is `422` before the database is touched: `0`, negatives, `0.001`–`0.0099`, `> 2000` (also `2000.01`), `NaN`/`Infinity`, non-numeric text, arrays, objects. **A weight below 1 kg is valid** (0.5 is stored as 0.5): a physical bin that holds 3.4 kg must send 3.4, never "1". The earlier wording "1–2000" was wrong (the code never had a floor of 1); the floor was `> 0` until this pass, see the defect note. Python lax mode also coerces `"3.4"` to `3.4` and `true` to `1.0`; callers should send JSON numbers.
2. **Phase 6C.2 corrective pass: for a SMART_BIN request authenticated with the bins key (`FLEET_MEMBER1_KEY`) the weight is MANDATORY**: omitted, `null` or invalid is `422` (standard validation shape, `loc: ["estimated_quantity_kg"]`, before any database call) and the category default is never substituted; such a request is always stored as `PROVIDED`. For staff (admin JWT) and for complaints, **omitted or `null`** still means "no weight": the category default is reserved and `estimated_quantity_source` is `CATEGORY_DEFAULT` (`OVERFLOWING_BIN` = **120 kg**, `UNCOLLECTED_GARBAGE` 150, `MISSED_COLLECTION` 200, `ILLEGAL_DUMPING` 250, `ROAD_DUMPING` 200, `HAZARDOUS_WASTE` 100, `OTHER` 100). For a small physical bin that default is far too large (it can make a truck look full), so Member 1 should send the measured weight whenever it has one. A sent value is reported back as `PROVIDED`.
3. **Storage**: `numeric(9,2)`; the response is the stored value (`180.126` is stored and returned as `180.13`). `fleet_create_request` itself accepts `0 < kg <= 5000` as a backstop (the API ceiling of 2000 is stricter).
4. **Capacity**: the stored weight is exactly what is reserved on the truck at approval and released at completion or cancellation (tested: a 3.4 kg bin reserves 3.4 kg and releases it once, invariants empty). Eligibility compares it with the truck's free capacity; a bin that sends no weight is judged at 120 kg.
5. **Repeat calls**: the same bin id with a different weight updates an `OPEN`/`PENDING_APPROVAL`/`NO_TRUCK_AVAILABLE` request in place (same `request_id`); once `COLLECTED` the same bin id creates a **new** request.
6. **Completion and the truck's load (Member 1 should know):** completing a collection releases the reservation but adds the driver's `actual_kg` to the truck's `current_load_kg` (`003` `fleet_complete_assignment`), so the truck's free capacity afterwards depends on the weight actually collected, not on the estimate. A bin's `COLLECTED` status carries no callback (Member 1 polls).
**Defects fixed in this pass (found while confirming the above, Opus review):** (a) the old floor was `> 0`, so a weight in `(0, 0.005)` (for example `0.004`) passed the API, rounded to `0.00` in `numeric(9,2)`, tripped the table CHECK `estimated_kg > 0` and came back as a misleading `409 CONFLICT`: the API floor is now `0.01`. (b) The same class on the driver endpoints: `actual_kg` (completion) and `estimated_extra_kg` (assistance request) now also have the `0.01` floor, and a `leftover_kg` below `0.005` is rounded to `0` (no leftover child) instead of failing the whole completion. (c) Weights are rounded to 2 decimals **before** the call: `003` compares the raw parameter with the stored (rounded) column to decide whether a repeat call changed the request, so `180.126` against a stored `180.13` used to count as a change every time and reset a pending quote to `OPEN`. The SQL layer is unchanged (migrations 001-004 untouched).

### POST `/api/dispatch/requests/{request_id}/recommendation` — refresh
No body. Recomputes ranking against live data; never reserves. Same response shape. Allowed in `OPEN, PENDING_APPROVAL, NO_TRUCK_AVAILABLE`; otherwise `409 REQUEST_NOT_APPROVABLE`.

### POST `/api/dispatch/requests/{request_id}/approve` — approve and reserve (atomic)
Member 3 calls this **with no body** **[VERIFIED]** → the **quoted truck** (the one last returned to a key caller; response field `recommendation_version` identifies it) is reserved; if it is no longer eligible the call fails `409` — **no other truck is ever substituted**. Dashboard refreshes do not change the quoted truck. Optional body (additive; Member 3 is asked to send `truck_id`, requirement M3-R2):
```json
{ "truck_id": "TR-003", "approved_by": "profile-uuid-or-email-of-officer" }
```
`truck_id` lets the dashboard approve a listed alternative; `approved_by` is recorded as *caller-asserted* when the call uses `KEY`. With `JWT admin` the identity is taken from the token and `approved_by` is ignored.
Response `200`:
```json
{ "request_id": "DR-5001", "status": "ASSIGNED", "idempotent_replay": false,
  "assignment": { "id": "uuid", "truck_id": "TR-002", "status": "ASSIGNED", "reserved_kg": 180 },
  "truck": { "truck_id": "TR-002", "current_load_kg": 200, "reserved_kg": 280, "available_capacity_kg": 20 } }
```
(Member 3 ignores the body apart from 2xx **[VERIFIED]**.) Revalidation happens inside the database transaction (PRD BR-05). Errors `409`: `INSUFFICIENT_CAPACITY`, `TRUCK_NOT_ELIGIBLE` (extra lists failing reason codes), `ALREADY_ASSIGNED`, `REQUEST_NOT_APPROVABLE`, `NO_RECOMMENDATION`. The system **never substitutes a different truck silently**.
**Idempotency:** repeating approve for the same truck returns the same assignment with `idempotent_replay:true`; a different truck → `409 ALREADY_ASSIGNED`.
**Source-key rule (Phase 6B, migration 007, Opus finding I1):** a `KEY` caller that NAMES a truck while the request has no active assignment and is still awaiting one (`OPEN` / `PENDING_APPROVAL` / `NO_TRUCK_AVAILABLE`) may name only the truck **currently quoted to it**; any other truck → `409 STALE_RECOMMENDATION` (`extra.current_version`), nothing reserved. A body-less approve still reserves the quoted truck (`409 NO_RECOMMENDATION` when none). An active assignment is never second-guessed (idempotent replay / `ALREADY_ASSIGNED`, so Member 3 adopting a truck the fleet chose still replays). `JWT admin` is exempt: staff may approve any eligible truck, with or without a version. Consequence for the examples above: a key that names an ineligible truck which was never quoted to it now gets `STALE_RECOMMENDATION`, not `TRUCK_NOT_ELIGIBLE`; the quoted truck that became ineligible or full still gets `TRUCK_NOT_ELIGIBLE` / `INSUFFICIENT_CAPACITY`. Likewise an approve carrying the version held from before a withdrawal or cancel gets `STALE_RECOMMENDATION` (the version is checked first) where it used to get `REQUEST_NOT_APPROVABLE`; Member 3's client discards the held recommendation on both codes, and an approve without a version on a cancelled request still gets `REQUEST_NOT_APPROVABLE`.
**Version semantics (Phase 6B):** `recommendation_version` advances (+1, once per statement) whenever a key caller is quoted **and whenever a quote is withdrawn**: an assignment is withdrawn / cancelled / declined, the request is cancelled, or its estimate changes. So a version shown to a caller before a withdrawal is stale afterwards on every release path.
**Who may approve:** for `CITIZEN_COMPLAINT` requests the *first* approval must come with the source key (Member 3's flow); an admin JWT may approve only a **re-approval** after an assignment was cancelled/declined, otherwise `403 APPROVAL_VIA_SOURCE_REQUIRED` (architecture R5, BR-15). `SMART_BIN` and driver-assistance requests are approved from the dashboard (JWT) or by the Member 1 key.

### POST `/api/dispatch/requests/{request_id}/cancel` — cancel (NEW endpoint, proposed to close Member 3's noted gap)
```json
{ "reason": "Complaint rejected after recommendation", "cancelled_by": "optional asserted id" }
```
Cancels the request and any active assignment; releases reserved capacity exactly once. Response `200 { "request_id", "status": "CANCELLED", "released_kg": 180 }`. Repeating returns `200` with `released_kg: 0`. `409 REQUEST_ALREADY_COLLECTED` if collected.

**Phase 6A guard (migration 006).** A **source-key caller** (Member 3, Member 1) is refused once the assignment is `EN_ROUTE` or `ARRIVED`: `409 {"detail": "Collection has already started for this request; a fleet officer must cancel it", "code": "REQUEST_IN_PROGRESS", "extra": {"status": "IN_PROGRESS", "assignment_status": "EN_ROUTE"}}`. The check runs inside the database transaction under the request's row lock (every driver transition takes the same lock first), so a cancel and an en-route that arrive together end as exactly one of *cancelled (the driver then gets `409 INVALID_TRANSITION`)* or *refused*. A refusal writes nothing. Not guarded: cancel while `ASSIGNED`/`ACCEPTED`, an idempotent repeat of a cancel (`released_kg: 0`), `REQUEST_ALREADY_COLLECTED`, and **every staff (JWT) cancel** (staff cancel an assignment at any active state with `POST /fleet/assignments/{id}/cancel`, or a `SMART_BIN` / `DRIVER_ASSISTANCE` request with this endpoint). If migration 006 is not applied the key cancel **fails closed**: `503 MIGRATION_REQUIRED` (no unguarded fallback). Cancelling a request never cancels its child requests (`DRIVER_ASSISTANCE` extra-waste / leftover linked by `parent_request_id`): they stay in the queue for staff.

### GET `/api/dispatch/requests/{request_id}` — status (Member 1 / Member 3 polling)
```json
{
  "request_id": "DR-5001", "source": "CITIZEN_COMPLAINT", "source_id": "5b1f…", "reference": "BLR-CMP-1024",
  "status": "IN_PROGRESS", "estimated_quantity_kg": 180, "actual_quantity_kg": null,
  "assignment": { "id": "uuid", "status": "EN_ROUTE", "truck_id": "TR-002", "registration": "KA-01-FD-0002",
                  "driver_name": "Demo Driver 2", "assigned_at": "…Z", "en_route_at": "…Z", "arrived_at": null, "completed_at": null },
  "history": [ { "at": "…Z", "event": "ASSIGNMENT_APPROVED", "actor_kind": "USER", "details": {} } ],
  "created_at": "…Z", "updated_at": "…Z"
}
```
**As implemented (verified):** the response is flat: `request_id, source, source_id, reference, status, category, priority, estimated_quantity_kg, estimated_quantity_source, latitude, longitude, area, address, created_at` plus, **additive since Phase 6A**, `truck_id`, `assignment_status`, `cancelled_at`:
- `truck_id` / `assignment_status`: the **current** assignment (the active one; otherwise the most recent), else both `null`. A reassignment shows as a new `truck_id`; an officer cancelling an assignment shows `assignment_status: "CANCELLED"` while `status` returns to `OPEN`/`PENDING_APPROVAL`. `assignment_status` ∈ `ASSIGNED, ACCEPTED, EN_ROUTE, ARRIVED, COMPLETED, CANCELLED, DECLINED`.
- `cancelled_at`: when the **request** was cancelled (from the audit trail), `null` unless `status` is `CANCELLED`.
- `collected_at` (**additive since Phase 6C.2**): when this request's own collection finished (`completed_at` of its COMPLETED assignment), only while `status` is `COLLECTED`, else `null`; the leftover chain is not included.
- `open_follow_ups` / `cancelled_follow_ups` (**additive since Phase 6C.2**, always present, integers ≥ 0): counts over the request's **whole follow-up chain** (every descendant on `parent_request_id`, any depth up to 50, passing through finished intermediates). `open_follow_ups` = descendants not yet `COLLECTED`/`CANCELLED` (waste still owed or on its way); `cancelled_follow_ups` = descendants an official `CANCELLED` (that waste will **not** be collected by the fleet). **Counts only**: no child id, source or detail is returned and key scoping is unchanged (a `bins` key still gets `404` for the `DRIVER_ASSISTANCE` children). Full semantics in §18.
- The list endpoint returns the same fields (batched queries). Both work before migration 006 is applied. The nested `assignment` / `history` object above remains a proposal, not implemented.

Lookup by external id: `GET /api/dispatch/requests?source=SMART_BIN&source_id=BIN-017` → `{ "items": [ …same shape, without history ], "total": n }`. Other filters: `status`, `limit` (≤100), `offset`.

## 3. Outbound callback to Member 3 (existing contract, unchanged)
After the database commit, for `CITIZEN_COMPLAINT` requests only, I call Member 3's `POST /api/integrations/collection-status` with `X-Integration-Key` **[VERIFIED endpoint]**:
```json
{ "source_id": "5b1f…", "request_id": "DR-5001", "status": "IN_PROGRESS", "notes": "" }
```
`status`: `IN_PROGRESS` when the driver sets en-route, `COLLECTED` on completion. **The payload is frozen exactly to these four fields** (their model forbids extras; `notes` ≤ 1000 chars) and `notes` is a fixed **template** (`"Collection is in progress."` / `"The waste has been collected."`) — never driver text, truck codes, driver names or dispatch details, because their service copies `notes` into the citizen's notification (`change_status` → `events.notify`). Implemented and tested in `backend/app/fleet/integration/member3.py`. `COLLECTED` is **deferred** while a leftover child request is open and sent when the chain is collected. Their handler checks `request_id` equals the complaint's stored `dispatch_request_id` ⇒ **`request_id` must never change** (guaranteed, including re-open; the DR sequence is never reset). Delivery failure never rolls back my state: `callback_pending` is set inside the transition's transaction, the sender always sends the *latest* state and clears the field with compare-and-clear, and retries happen via a background task after driver actions and `POST /api/dispatch/callbacks/retry` (admin/KEY) — never inside a GET. Target URL is configurable (`COLLECTION_STATUS_URL`, default loopback `http://127.0.0.1:$PORT`). `409` from their side (e.g. complaint not yet `ASSIGNED`) is logged and surfaced on the dashboard.
`SMART_BIN` requests: no push in P0; Member 1 polls `GET /dispatch/requests`. If Member 1 wants a push, I will send the same payload to a URL they provide (**open decision D4**).

## 4. Fleet (admin dashboard) — `JWT admin`
| Method & path | Purpose |
|---|---|
| `GET /fleet/overview` | One poll for the dashboard: `{ generated_at, summary:{trucks, by_status, total_capacity_kg, total_load_kg, total_reserved_kg, utilization_pct, stale_gps_count}, trucks:[Truck], open_requests:[RequestSummary], active_assignments:[AssignmentSummary], open_assistance:[Assistance], callbacks_failing:n }` |
| `GET /fleet/trucks` · `POST /fleet/trucks` | list · create (`truck_code, registration, max_capacity_kg, waste_types?, home_area?, driver_id?`) → `409 DUPLICATE_TRUCK` |
| `GET /fleet/drivers` | **(added Phase 4, additive)** admin only. Driver accounts a dispatcher can link to a truck: `[{ id, full_name, truck_id }]` (`truck_id` = the truck they already drive, else `null`). Exposes **no** e-mail, phone or role. Linking itself is `PATCH /fleet/trucks/{id}` `{driver_id}` (`null` unlinks). |
| `GET /fleet/trucks/{truck_id}` | one truck + active assignments |
| `PATCH /fleet/trucks/{truck_id}` | `status`, `driver_id`, `waste_types`, `max_capacity_kg` (cannot drop below load+reserved → `409`). Leaving `ACTIVE` with active assignments → `409 TRUCK_HAS_ACTIVE_ASSIGNMENTS` unless `"cancel_assignments": true` |
| `POST /fleet/trucks/{truck_id}/load-adjustment` | `{ "new_load_kg": 0, "reason": "Unloaded at depot" }` (or `delta_kg`); `409 LOAD_EXCEEDS_CAPACITY` |
| `POST /fleet/trucks/{truck_id}/location` | GPS ingest (admin/simulator/`KEY`), body below |
| `GET /fleet/trucks/{truck_id}/locations?limit=50` | recent track |
| `GET /fleet/assignments?status=&truck_id=` · `GET /fleet/assignments/{id}` | progress / history |
| `POST /fleet/assignments/{id}/cancel` | `{ "reason": "…" }` → releases; request returns to `OPEN` and a fresh recommendation is attached (`reassignment_suggestion`) — **a new approval is still required** |
| `GET /fleet/assistance-requests?status=OPEN` · `POST /fleet/assistance-requests/{id}/dismiss` | driver assistance queue |
| `GET /fleet/simulator/status` · `POST /fleet/simulator/tick` | **(built Phase 5)** `DEMO_MODE=true` only, **admin JWT only** (a GPS/integration key is refused). When `DEMO_MODE` is off both answer `404 NOT_FOUND` (auth is checked first, so an anonymous caller still gets 401). Details in section 13 |
| `POST /fleet/demo/reset` | **Deliberately NOT built** (Phase 5 decision): a reset would have to rewrite the shared seed data. Use `scripts/demo_fleet.py` (creates/removes only its own demo trucks and accounts) |

**GPS body** (also used by `POST /driver/location`):
```json
{ "latitude": 12.9805, "longitude": 77.6340, "recorded_at": "2026-12-19T09:29:58Z", "source": "SIMULATOR" }
```
`source` ∈ `SIMULATOR | DRIVER_PHONE | API`; `recorded_at` optional (defaults to server time). Responses: `200 {"accepted": true, "freshness": "FRESH"}` · `200 {"accepted": false, "reason": "OUT_OF_ORDER", "last_recorded_at": "…Z"}` (not an error, so streaming clients don't retry) · `422 INVALID_COORDINATES` · `422 TIMESTAMP_IN_FUTURE` (> now + 60 s).

**Truck object:**
```json
{ "truck_id": "TR-002", "registration": "KA-01-FD-0002", "status": "ACTIVE", "activity": "IDLE",
  "max_capacity_kg": 500, "current_load_kg": 200, "reserved_kg": 100, "available_capacity_kg": 200, "utilization_pct": 40, "committed_pct": 60,
  "waste_types": ["GENERAL"], "home_area": "Ulsoor",
  "driver": { "id": "uuid", "name": "Demo Driver 2" },
  "location": { "latitude": 12.9805, "longitude": 77.6340, "recorded_at": "…Z", "age_seconds": 12, "freshness": "FRESH", "source": "SIMULATOR" },
  "active_assignments": 1 }
```
`activity` ∈ `IDLE | EN_ROUTE | AT_SITE` (derived). `freshness` ∈ `FRESH | STALE | NO_FIX`.

## 5. Driver portal — `JWT driver`
| Method & path | Purpose |
|---|---|
| `GET /driver/me` | `{ driver:{id,name}, truck: Truck|null, tasks:[Task], history:[Task], open_assistance:[…] }` — `tasks` = active jobs on **my** truck, oldest first; `history` = my truck's last 10 finished jobs (`COMPLETED/DECLINED/CANCELLED/…`); `open_assistance` = my own OPEN help requests `{id, assignment_id, kind, estimated_extra_kg, note, created_at, follow_up_created}`; `truck:null` ⇒ "no truck assigned" empty state (all lists empty). **Phase 5 change:** the key `assignments` of the earlier build is now `tasks`; nothing outside this module consumed it |
| `GET /driver/assignments/{id}` | one task (404 if not on my truck) |
| `POST /driver/assignments/{id}/accept` · `/decline` (`{reason}`) · `/en-route` · `/arrive` | lifecycle |
| `POST /driver/assignments/{id}/complete` | `{ "actual_kg": 175, "leftover_kg": 0, "note": "" }` → `409 LOAD_EXCEEDS_CAPACITY` (`extra.max_actual_kg`) when it would not fit |
| `POST /driver/assistance` | `{ "assignment_id": "uuid", "kind": "EXTRA_WASTE", "estimated_extra_kg": 180, "note": "Garbage outside the bin" }`. `EXTRA_WASTE` / `TRUCK_FULL` (kg > 0) auto-create a linked `DRIVER_ASSISTANCE` request with a ready recommendation for staff; `BREAKDOWN` / `OTHER` only notify staff. Never changes existing assignments |
| `POST /driver/location` | GPS (own truck only) |
| `POST /driver/truck/unload` | `{ "new_load_kg": 0 }` own truck, audited |

**Task object** (flat; `request_id` is the public id such as `DR-4001`): `{ "id", "request_id", "status", "truck_id", "reserved_kg", "actual_kg", "leftover_kg", "assigned_at", "completed_at", "estimated_quantity_kg", "category", "priority", "address", "area", "latitude", "longitude", "navigation": { … } }`; earlier sketch: `{ "id", "request_id", "status", "reserved_kg", "category", "priority", "address", "area", "latitude", "longitude", "navigation": { "google_maps_url": "https://www.google.com/maps/dir/?api=1&destination=12.9784,77.6408", "geo_uri": "geo:12.9784,77.6408" }, "assigned_at", … }`. It contains no citizen data, no incident data, no other trucks.
Transitions are table-driven; illegal ones return `409 INVALID_TRANSITION`.

## 6. Error codes
| HTTP | `code` | Meaning |
|---|---|---|
| 401 | `UNAUTHENTICATED` / `INVALID_INTEGRATION_KEY` | missing/invalid token or key |
| 403 | `FORBIDDEN` · `APPROVAL_VIA_SOURCE_REQUIRED` | wrong role (e.g. admin on driver routes) · first approval of a complaint request attempted with a JWT |
| 404 | `NOT_FOUND` | unknown **or not yours** (drivers) |
| 409 | `INSUFFICIENT_CAPACITY` · `TRUCK_NOT_ELIGIBLE` · `ALREADY_ASSIGNED` · `REQUEST_NOT_APPROVABLE` · `REQUEST_ALREADY_COLLECTED` · `REQUEST_IN_PROGRESS` (source-key cancel after the truck set off; Phase 6A) · `NO_RECOMMENDATION` · `INVALID_TRANSITION` · `LOAD_EXCEEDS_CAPACITY` · `TRUCK_HAS_ACTIVE_ASSIGNMENTS` · `DUPLICATE_TRUCK` · `DRIVER_ALREADY_ASSIGNED` · `TRY_AGAIN` (deadlock/serialization retry exhausted) · `STALE_RECOMMENDATION` (also a source key naming a truck that is not the quoted one; Phase 6B) · `CALLBACK_NOT_PENDING` / `CALLBACK_CHANGED` / `CALLBACK_NOT_PARKED` / `CALLBACK_NOT_REQUEUEABLE` (callback requeue; Phase 6B) | business rule conflicts |
| 422 | `VALIDATION_ERROR` (generic Pydantic errors: list-shaped `detail`, no `code`) · `INVALID_COORDINATES` · `TIMESTAMP_IN_FUTURE` · `SERIOUS_INCIDENT_NOT_DISPATCHABLE` · `UNSUPPORTED_SOURCE` | invalid input |
| 502 | `UPSTREAM_UNAVAILABLE` | database/callback target failure (routing failure is **not** an error: it degrades) |
| 503 | `NOT_CONFIGURED` · `MIGRATION_REQUIRED` | missing server configuration · a database migration this endpoint needs (006 for source-key cancel, 007 for the callback requeue) is not applied: fails closed |

## 7. Idempotency summary
| Operation | Behaviour on repeat |
|---|---|
| Create request | same `(source, source_id)` → same `request_id`; refreshes recommendation if not assigned/terminal |
| Approve | same truck → `200 idempotent_replay:true`; other truck → `409 ALREADY_ASSIGNED` |
| Cancel / decline | second call → `200`, `released_kg: 0`, no double release |
| Driver transitions | repeating the *same* target state → `200` unchanged; moving to a state not legal from the current one → `409 INVALID_TRANSITION`. Allowed shortcut: `ASSIGNED → EN_ROUTE` (accept implied) |
| Complete | repeat after completion → `200` unchanged (no double load) — an explicit exception to "illegal move = 409", returned as a no-op replay |
| Any refresh/recompute | only while status ∈ `OPEN, PENDING_APPROVAL, NO_TRUCK_AVAILABLE` |
| GPS | older/equal timestamp → `200 accepted:false` |
| Outbound callback | Member 3's handler is idempotent **[VERIFIED]** |

## 8. Integration instructions

### Member 3 (complaints) — your payload works unchanged, but three changes are **required** for a robust flow
1. Set `DISPATCH_API_URL` to this app's base URL and `DISPATCH_API_KEY`; keep `INTEGRATION_API_KEY` for my callback. Both already exist in your `config.py`.
2. **M3-R1 (required):** approval can return `409` (e.g. `INSUFFICIENT_CAPACITY` because another job took the space). Today your client turns it into a generic 502 and, because `request_dispatch` only re-asks when `assigned_truck_info` is empty, the complaint can never be re-dispatched. Please surface `detail` and clear the stored truck (or add a "recommend again" action) on approve failure.
3. **M3-R3 (required):** call `POST …/cancel` when you reject or mark duplicate a complaint that has a recommendation or assignment; otherwise a truck can stay dispatched for a rejected complaint.
4. **M3-R2 (recommended):** send `{"truck_id": <assigned_truck_id>}` in the approve body so the truck the officer saw is the truck reserved.
5. **Optional/additive:** `estimated_quantity_kg` in the create payload; accept `ASSIGNED` in `/integrations/collection-status`; C6: decide how a cancelled in-progress dispatch is represented in your complaint states.
5. Your `MockDispatchClient` remains the fallback while `DISPATCH_API_URL` is empty.

### Member 1 (bins / municipal dashboard)
1. Create requests with `source: "SMART_BIN"`, `source_id` = bin id, bin coordinates, `category: "OVERFLOWING_BIN"`, `priority` by fill level, and `estimated_quantity_kg` if known. Send `X-Integration-Key: <FLEET_MEMBER1_KEY>` (I will add to `.env.example` as a placeholder).
2. Poll `GET /api/dispatch/requests?source=SMART_BIN&source_id=…` for status. Embedding my fleet map: mount `frontend/src/pages/fleet/FleetDashboard.jsx` (admin) — no direct DB access to `fleet_*` tables.
3. I never read your tables; I need nothing from you except the request above. Until you have an API I test with a mock caller script.

## 9. Open contract questions (decide before Phase 2)
C1 Member 3 sends `estimated_quantity_kg`? · C2 Member 3 accepts `ASSIGNED` in callback and surfaces `409`? · C3 Member 1 push-callback URL needed? · C4 Is the proposed `cancel` endpoint acceptable? · C5 Does `X-Integration-Key` stay the single header for all callers?


## 10. Phase 2 implementation notes (verified 2026-12-19)

- **(Superseded by §11 since Phase 3)** *Interim create response in Phase 2:* `POST /api/dispatch/requests` returns `status: "OPEN"`, `recommended_truck: null`, `routing_method: null`, empty `candidates`. `routing_method` is therefore nullable.
- **Approve:** optional body `{truck_id, approved_by}`. Allowed from `OPEN`, `PENDING_APPROVAL`, `NO_TRUCK_AVAILABLE` when a truck is named (or quoted). Body-less with no quoted truck → `409 NO_RECOMMENDATION`.
- **Added endpoints:** `POST /api/fleet/trucks/{code}/load-adjustment`, `GET /api/fleet/trucks/{code}/locations?limit≤200`, `GET /api/fleet/assignments[/{id}]`, `POST /api/fleet/assignments/{id}/cancel`, `GET /api/fleet/assistance-requests`, `GET /api/fleet/invariants`, `POST /api/dispatch/requests/{id}/cancel`, `GET /api/driver/me`, `POST /api/driver/{assignments/{id}/accept|decline|en-route|arrive|complete, assistance, location, truck/unload}`.
- **Added error codes:** `CAPACITY_BELOW_COMMITMENTS`, `DRIVER_ALREADY_ASSIGNED`, `NOT_A_DRIVER`, `TRUCK_HAS_ACTIVE_ASSIGNMENTS`, `REQUEST_NOT_APPROVABLE`, `DUPLICATE_TRUCK`, `SOURCE_NOT_ALLOWED` (403), `TRY_AGAIN`, `CONFLICT`, `DATABASE_ERROR`, `DATABASE_UNAVAILABLE`, `LOAD_EXCEEDS_CAPACITY` (with `extra.max_actual_kg`).
- **Limitation:** the `gps` key is not bound to particular trucks.

## 11. Phase 3 implementation notes (2026-12-20)

- **Create:** `POST /api/dispatch/requests` returns **201** for a new request and **200** for an existing one (Member 3 accepts any 2xx). Response now carries the real recommendation: `recommended_truck` (the six Member 3 fields), `candidates` (ranked, with templated `reasons`), `rejected` (with reason codes), `routing_method` (`STRAIGHT_LINE_ESTIMATE` | `ROAD_OSRM`), `routing_fallback_reason`, `recommendation_version`, `recommended_at`. **No eligible truck = HTTP 200**, `status: NO_TRUCK_AVAILABLE`, `recommended_truck: null`, `rejected` explains why. `ASSIGNED / IN_PROGRESS` requests return the assigned truck and are not recomputed.
- **Refresh:** `POST /api/dispatch/requests/{id}/recommendation` (admin or the source's key). Allowed in `OPEN, PENDING_APPROVAL, NO_TRUCK_AVAILABLE` else `409 REQUEST_NOT_APPROVABLE`. Only a **key** caller's answer becomes the quoted truck and bumps `recommendation_version`; an admin refresh never does (BR-16).
- **Approve guard (additive):** optional `recommendation_version` in the approve body; if it differs from the stored one → `409 STALE_RECOMMENDATION` (`extra.current_version`) before anything is reserved. (Before 007 the version changed only when a **key caller** was quoted; since 007 it also advances when a quote is withdrawn (§2, §16); a dashboard refresh may change the best truck shown without changing it, which is why staff approve an explicit truck that SQL then revalidates.) **Both the version check and the choice of the quoted truck are made inside one SQL transaction under the request's row lock** (`fleet_approve_quoted`, then the unchanged `fleet_approve_assignment`), so a concurrent key-caller refresh cannot change the quote between reading and reserving. Approval revalidates everything; a body-less approve reserves only the quoted truck (`409 NO_RECOMMENDATION` if none) and never substitutes another.
- **Eligibility reason codes** (same as the SQL approval): `TRUCK_NOT_ACTIVE, GPS_NOT_FRESH, NO_DRIVER, WASTE_TYPE_MISMATCH, TOO_MANY_ASSIGNMENTS, INSUFFICIENT_CAPACITY`; recommendation-only extras: `EXCEEDS_MAX_CAPACITY` (bigger than the truck can ever hold, hint to split), `ALREADY_ASSIGNED_TO_REQUEST`. Approval reports a capacity shortfall only when no other rule failed.
- **Scoring:** `eta + active_assignments x W(priority) + 2 if free-after < 10 %`, rounded to 2 dp, ties by truck code. Straight-line ETA = Haversine x `ROAD_FACTOR` (1.4) at `AVERAGE_SPEED_KMH` (20). Demo (pytest-pinned): TR-002 **8.25**, TR-003 **11.23**, TR-001 rejected (50 kg free < 180).
- **Routing:** OSRM `/table` only when `OSRM_BASE_URL` is set; one 2 s budget shared with its single retry; any failure/partial answer -> straight-line for **all** candidates with `routing_fallback_reason`.
- **Reassignment:** `POST /api/fleet/assignments/{id}/cancel` now also returns `reassignment_suggestion` (a fresh, non-quoted recommendation, or `null`). It reserves nothing; a new approval is required (BR-11). No atomic reassign endpoint exists by design (PRD FR-06).
- **Callbacks (staff):** `GET /api/dispatch/callbacks` (queued / parked, no secrets) and `POST /api/dispatch/callbacks/retry` (one delivery pass, ignores backoff). Delivery also runs in the background after a driver's en-route / complete **only when `COLLECTION_STATUS_URL` is set**. 2xx = delivered; **409, 401, 408, 429, 5xx, timeouts = not delivered, retried with backoff** up to `CALLBACK_MAX_ATTEMPTS`, then parked; 400/403/404/422 are parked at once and logged as a contract bug. Only the latest state is sent; acknowledgement is compare-and-clear.

## 12. Phase 4 implementation notes (2026-12-20)

The dashboard (`/fleet`, admin only) uses **only** these existing endpoints, all with the logged-in admin's JWT (no integration key ever reaches the browser):
- **Polled every 5 s, read-only, paused while the tab is hidden:** `GET /fleet/trucks`, `GET /dispatch/requests?limit=100`, `GET /fleet/assignments?limit=100`, `GET /fleet/assistance-requests?limit=50`. One failing list keeps its last data and shows its own error.
- **Loaded once per truck panel:** `GET /fleet/drivers` (new, see section 4).
- **Only on an officer's click:** `POST /dispatch/requests/{id}/recommendation` (a server-side *write*: it saves the snapshot, so it is never called by a poll or on selection), `POST .../approve`, `POST .../cancel`, `POST /fleet/assignments/{id}/cancel`, `PATCH /fleet/trucks/{id}`, `POST /fleet/trucks`, `POST /fleet/trucks/{id}/load-adjustment`.
- **Approve from the dashboard always names the truck** (`{ "truck_id", "recommendation_version" }`): an admin refresh never sets a quote, so a body-less approve would correctly return `409 NO_RECOMMENDATION`. `recommendation_version` is the one the officer is looking at, so a change by anyone else yields `409 STALE_RECOMMENDATION`.
- Any `409` makes the page drop the on-screen ranking and reload server state. The server message stays visible.
- The UI **does not** recompute eligibility, ranking, freshness or capacity; it prints `rank, score, eta_minutes, distance_km, available_capacity_kg, available_after_kg, reasons, rejected[].reasons, routing_method` as returned. (Component terms of the score are not exposed by the API; adding them would be an additive change to `ranking.py`.)
- Complaint-sourced requests: the approve button is **not** hard-disabled (BR-15 allows staff re-approval after a cancelled assignment, which is the reassignment workflow). The UI shows the rule; the server decides and its `403 APPROVAL_VIA_SOURCE_REQUIRED` is explained.
- **Not available yet (UI is read-only / absent by design):** driver help requests have no action endpoint (`ACTIONED`/`DISMISSED` cannot be set from the dashboard); the simulator/demo-reset panel needs the `DEMO_MODE` endpoints that do not exist.

## 13. Phase 5 implementation notes (2026-12-20): driver portal, GPS simulator, demo setup

**Driver portal (`/driver`, role `driver`).** One poll every 10 s (`GET /driver/me`, paused while the tab is hidden). Actions use the endpoints of section 5 unchanged; every one is also idempotent on the server (`idempotent_replay`), and the page ignores a second tap while a request is running. A `404`/`409` after an action (e.g. the officer cancelled the job) is shown as a **page-level notice** that survives the card disappearing. `LOAD_EXCEEDS_CAPACITY` carries `extra.max_actual_kg`; the page offers "use N kg and report the rest as leftover". `GET /driver/assignments/{id}` returns `404` for another truck's job and for a malformed id. `POST /driver/truck/unload` accepts only a **reduction** (`422` otherwise): loading happens only by completing a collection.

**Phone location.** Nothing is requested until the driver taps *Start sharing*. `watchPosition` → `POST /driver/location` (source forced to `DRIVER_PHONE`, own truck only), at most one send per 10 s, timestamp clamped to now. A phone that stands still raises no movement events, so while sharing a **keepalive** asks for a *fresh* fix (`maximumAge: 0`; a cached fix keeps its old timestamp, which the server rejects as out of order) when nothing was sent for 45 s (server freshness limit is 120 s). A failed request is ignored and retried on the next 15 s check. Browsers expose geolocation only on **https or localhost**: over a plain-http LAN address the page says so and the button is disabled.

**Simulator** (`DEMO_MODE=true`, default `false`; set in the environment of the server process, never in the repository).
- `GET /fleet/simulator/status` → `{ enabled, default_step_m, min_step_m, max_step_m, max_trucks_per_tick, gps_stale_after_seconds }`.
- `POST /fleet/simulator/tick` body `{ "truck_ids": ["DM-001"], "step_m": 250, "heartbeat_only": false }` (1–20 trucks, `step_m` 50–2000, extra fields rejected). Stateless and deterministic: each named **ACTIVE** truck is placed at its home-area depot if it has no position, else moved a fixed `step_m` in a straight line toward the site of its oldest `ASSIGNED/ACCEPTED/EN_ROUTE` assignment (snapping onto it when within one step; an `ARRIVED` truck stays). Per truck outcome: `NOT_FOUND | SKIPPED_NOT_ACTIVE | PLACED_AT_DEPOT | HEARTBEAT | AT_SITE | MOVED | REACHED_TARGET` with `latitude, longitude, remaining_m, accepted, freshness`. A truck that is not named is never touched ("frozen": its GPS simply goes stale after 120 s). Writes go only through `fleet_record_gps` with source `SIMULATOR`; the simulator cannot change status, capacity or assignments.
- Authorisation: admin JWT only (`403` for driver/citizen, `401` anonymous, GPS key refused). With `DEMO_MODE` off the routes answer `404 NOT_FOUND`; this is hiding by response, not by absence (the route still exists and the `detail`/`code` differ from an unknown path).
- No integration secret is ever sent to the browser: the dashboard uses the officer's own JWT.

**Scripts** (service-role key from `backend/.env`; run from `backend/`): `python -m scripts.demo_fleet plan|apply|gps|remove` (dedicated demo drivers/trucks; see RUNBOOK) and `python -m scripts.simulate_gps` (headless GPS feed using `FLEET_GPS_KEY`; dry run unless `--send`).

**No migration** is required for Phase 5 (`002`–`004` unchanged).

## 14. Member 3 adapter (`aa57d35`) — behaviour confirmed 2026-12-20
- **Approve with a body.** `POST /dispatch/requests/{id}/approve` `{ "truck_id": "TR-002", "recommendation_version": 2 }` (both optional). `recommendation_version` is compared **exactly** with the stored version first, replays included (`409 STALE_RECOMMENDATION`, `extra.current_version`); `truck_id` replaces the quoted truck only when given. Same truck again = `200 idempotent_replay: true`; another truck after assignment = `409 ALREADY_ASSIGNED`.
- **Versioning.** Starts at 0; +1 on every key-caller create/refresh; never changed by a dashboard refresh; `0` is returned for a request that is already assigned (nothing recomputed). No server-side expiry (eligibility, GPS and capacity are revalidated at approval).
- **Cancel** (`POST /dispatch/requests/{id}/cancel` `{reason, cancelled_by?}`, strict model): *superseded for key callers by the Phase 6A guard (§15): `EN_ROUTE`/`ARRIVED` is now `409 REQUEST_IN_PROGRESS`; staff are unchanged.* Original behaviour: any active state up to `COLLECTED` (including `EN_ROUTE` / `ARRIVED`), `200 {request_id, status:"CANCELLED", released_kg}`; repeat `200` with `released_kg: 0`; collected `409 REQUEST_ALREADY_COLLECTED`; unknown or other-source id `404 REQUEST_NOT_FOUND`. Clears any queued callback for the request. Cancels **only the named request**: open `DRIVER_ASSISTANCE` children (linked by `parent_request_id`) stay in the queue. **Open team decision:** a key caller (Member 3) can cancel at `EN_ROUTE`/`ARRIVED` today; see INTEGRATION_HANDOFF Q7 for the proposed `409 REQUEST_IN_PROGRESS` guard.
- `TRUCK_NOT_ELIGIBLE.extra.reasons` is a list of `{code, message}` objects (Member 3's client currently keeps only string entries: see INTEGRATION_HANDOFF).

## 15. Phase 6A — integration safety corrections (2026-12-20)
1. **Cancellation guard** for source keys: see §2 *cancel* (`REQUEST_IN_PROGRESS`, `MIGRATION_REQUIRED`). SQL: migration `006_member2_cancel_guard.sql`, one new function `fleet_cancel_request_guarded(p_request, p_reason, p_actor, p_actor_kind, p_block_in_progress)` that validates, locks the chain root + request in id order (same as `fleet_cancel_request`), refuses if the assignment is `EN_ROUTE`/`ARRIVED`, otherwise delegates to the unchanged `fleet_cancel_request`. Staff keep calling `fleet_cancel_request` directly.
2. **Reconciliation fields** on `GET /dispatch/requests[/{id}]`: `truck_id`, `assignment_status`, `cancelled_at` (additive, §2). No SQL change.
3. **Automatic callback retry:** a background pass every `CALLBACK_RETRY_INTERVAL_SECONDS` (default 60; values below 60 are raised to 60; `0` = off) per server process. It calls the same `deliver_pending` as the manual retry, so it honours the per-callback exponential backoff (5 s doubling, capped at 300 s), `CALLBACK_MAX_ATTEMPTS` (default 8, then the callback is **parked**), and a disabled configuration (empty `COLLECTION_STATUS_URL` = no sender = the pass does nothing and touches no database). Parked callbacks stay visible at `GET /dispatch/callbacks` (`parked: true`) and are never retried by the scheduler; staff can still force a pass with `POST /dispatch/callbacks/retry`. Passes never overlap inside a process; with several worker processes the per-callback backoff still bounds attempts, and acknowledgements are compare-and-clear.
4. Demo verification: `backend/scripts/demo_verify.py` (the invariants endpoint answers `{"ok": true, "violations": []}` when healthy, not a bare list).

## 16. Phase 6B corrective pass — migration 007 (2026-12-20)
Everything here is additive for Member 3's documented flow; their tests and code are unchanged. SQL: `supabase/migrations/007_member2_quote_guard_and_callback_recovery.sql` (apply after 006, before or after 005; see RUNBOOK).
1. **Quote invalidation + stale source-key approvals (I1):** trigger `fleet_requests_quote_guard` advances `recommendation_version` whenever a quoted truck is cleared or an `ASSIGNED`/`IN_PROGRESS` request goes back to `OPEN`/`CANCELLED` (unless the same statement already changed it); 004's `fleet_approve_quoted` is **replaced with the same signature** adding the key rule of §2 (only when `p_actor_kind = 'INTEGRATION'`). Without 007 the old behaviour remains (no 503); re-running 004 after 007 restores the old function until 007 is re-run.
2. **Parked-callback recovery (I2), staff only:** `POST /api/dispatch/callbacks/{request_id}/requeue`, body (strict) `{ "status": "IN_PROGRESS" | "COLLECTED", "reason": "<1-200 chars>" }` → `200 { request_id, status, requeued: true, previous_attempts, configured }`. It resets **only** `callback_attempts` to 0 (SQL `fleet_callback_requeue`, under the request's row lock); the pending status, the request, its assignments and all capacity are untouched, nothing is sent by the route, and an audit row `CALLBACK_REQUEUED` records the admin, the status, the previous attempts and the reason. The normal outbox pass then delivers it with the usual backoff, `CALLBACK_MAX_ATTEMPTS` and parking, so if Member 3's receiver still refuses, it parks again after 8 tries. Refusals (all `409`, `{detail, code, extra}`): `CALLBACK_NOT_PENDING` (nothing waiting), `CALLBACK_CHANGED` (the waiting status is not the one the operator saw; `extra.status`), `CALLBACK_NOT_PARKED` (still being retried; `extra.attempts`, `extra.max_attempts`), `CALLBACK_NOT_REQUEUEABLE` (marker does not match the request's state: `COLLECTED` needs a collected request, `IN_PROGRESS` needs one under way or collected, source `CITIZEN_COMPLAINT`). `404 REQUEST_NOT_FOUND`, `422` for a bad body, `503 MIGRATION_REQUIRED` while 007 is missing. **Receiver side (Member 3, merged in `23b33d4`):** their receiver reads our `GET /api/dispatch/requests/{id}` to confirm a report for a `VERIFIED` complaint (see "Receiver reconciliation" below), so a requeue after the fleet's records agree delivers once; a requeue while they still disagree burns the 8 attempts again and parks again (bounded, never a loop).
3. **Truck-code format:** `^[A-Z0-9][A-Z0-9-]{1,19}$` (must start with a letter or digit; before: `^[A-Z0-9-]{2,20}$`). Enforced by `TruckCreate` (`422`) and by the CHECK `fleet_trucks_code_format` (a direct SQL insert raises a check violation, mapped to `409 CONFLICT` if it ever reaches the API). Every existing code of the hosted project conforms (read-only probe 2026-12-20: TR-001..003, DM-001..003); 007 refuses to run, before changing anything, if any existing code does not.
4. New error codes: `CALLBACK_NOT_PENDING`, `CALLBACK_CHANGED`, `CALLBACK_NOT_PARKED`, `CALLBACK_NOT_REQUEUEABLE` (all `409`).


## 17. Receiver reconciliation: what Member 3's receiver reads from this API (Phase 6B final integration, `23b33d4`)
Their `POST /api/integrations/collection-status` (key `INTEGRATION_API_KEY`, never our dispatch key) reconciles a **`VERIFIED`** complaint by calling `GET /api/dispatch/requests/{request_id}` with their dispatch key (scope `complaints`, so only `CITIZEN_COMPLAINT` requests are visible; anything else is `404`). The fields it depends on are part of this contract and must not change meaning:
- `request_id` (`DR-n`), `source == "CITIZEN_COMPLAINT"`, `source_id == the complaint id` (any other value -> `409 REQUEST_MISMATCH` on their side, nothing adopted);
- `status`: `COLLECTED` + report `COLLECTED` -> the complaint is walked `VERIFIED -> ASSIGNED -> IN_PROGRESS -> RESOLVED`; `IN_PROGRESS` with a truck under way + report `IN_PROGRESS` -> adopted; `CANCELLED` or waiting for a truck (`OPEN` / `PENDING_APPROVAL` / `NO_TRUCK_AVAILABLE`) -> refused `409`;
- `truck_id` (the code, read by their `_TRUCK_CODE`); `assignment_status` = the **active** assignment, otherwise the **newest** by `assigned_at` then `created_at` (a tie is possible when two bookings share one transaction); `cancelled_at` only when `status = CANCELLED`.
Behaviour that follows, all tested end to end in `backend/tests/test_fleet_phase6b_receiver_e2e.py`: the receiver only reads the fleet (no capacity effect); an unreadable or unconfirming fleet answers `409` (our sender retries 8 times, then parks; staff requeue, see §16); a duplicate or stale report is acknowledged with `200` and changes nothing; `IN_PROGRESS` is always delivered before `COLLECTED` (the outbox holds only the latest state). **Known gap (Opus finding 1, needs Member 3's decision):** while a leftover child request keeps `COLLECTED` withheld, the owed `IN_PROGRESS` for a complaint that is still `VERIFIED` is acknowledged and ignored, so the complaint shows no truck until the chain is collected, and if the child is cancelled it stays `VERIFIED`. Our GET describes the root request only and does not expose the chain.


## 18. Phase 6C.2 — follow-up visibility, the Member 1 hand-off and what is still owed (2026-12-20; Member 1 `711c653` merged locally, uncommitted)
**`open_follow_ups` / `cancelled_follow_ups`** (and `collected_at`, §2) on `GET /api/dispatch/requests/{id}` and on every item of the list (same code path, one batched query per chain level for the whole page).

| Situation of the request | `status` | `open_follow_ups` | `cancelled_follow_ups` |
|---|---|---|---|
| No leftover, no assistance | any | 0 | 0 |
| Partial collection; leftover child `OPEN`…`IN_PROGRESS` | `COLLECTED` | 1 | 0 |
| Leftover child collected | `COLLECTED` | 0 | 0 |
| Leftover child cancelled by an official | `COLLECTED` | 0 | 1 |
| Leftover collected but left its own leftover (grandchild open) | `COLLECTED` | 1 | 0 |
| Cancelled child with an open grandchild | `COLLECTED` | 1 | 1 |
| `EXTRA_WASTE` / `TRUCK_FULL` assistance asked while the request is still served | `IN_PROGRESS` | 1 | 0 |

* What a consumer does with it: **Member 1** must not re-arm / open a new cycle for a bin while `open_follow_ups > 0` on its last `COLLECTED` request; `cancelled_follow_ups > 0` with `open_follow_ups == 0` means the leftover will not be collected by the fleet, so sensor evidence alone may re-arm the bin. **Member 3**: a `COLLECTED` root with `open_follow_ups > 0` is a *partial collection in progress* (the `COLLECTED` callback is deliberately withheld, §3/§17); with `open_follow_ups == 0` and `cancelled_follow_ups > 0` the complaint will never receive `COLLECTED` (honesty rule of `fleet_mark_chain_collected`) and needs an officer.
* Source scope is unchanged: counts are read through the parent the caller is allowed to see; children are never exposed to a `bins` key.
* **Migration 010 (written and tested locally, NOT applied; full semantics in `docs/member2/MIGRATION_010_PROPOSAL.md`)** makes the SMART_BIN hand-off transactional, once applied:
  * **Cycle identity** = `(SMART_BIN, source_id, reference)` where `reference` is the cycle key `<source_id>-C<n>` (≤ 64 chars; longer is `422 VALIDATION_ERROR`, never truncated). Any other reference is legacy (idempotent by bin while live; no replay protection).
  * **Replay**: POSTing a cycle key whose request already exists as `COLLECTED` or `CANCELLED` returns **that request unchanged** (`200`, `is_new:false`, status `COLLECTED`/`CANCELLED`), even while a newer cycle is live. Nothing is created, reopened or rewritten. **A cancelled SMART_BIN request is never reopened**; the next cycle gets a **new** DR id.
  * `409 ACTIVE_REQUEST_EXISTS` (`extra`: `request_id`, `status`, `reference` of the live request): the bin has a live request of another cycle. The caller never receives it as its own.
  * `409 FOLLOW_UP_OPEN` (`extra.reason`: `OPEN_FOLLOW_UP` | `CHAIN_TOO_DEEP` | `CHAIN_MALFORMED`, `extra.open_follow_ups`): a leftover of an earlier request of the bin is still open (any depth; fail-closed). `OPEN_FOLLOW_UP` is **a temporary blocked condition**: retry later / wait for `open_follow_ups == 0`. `CHAIN_TOO_DEEP` / `CHAIN_MALFORMED` do **not** clear by themselves (more than 50 levels is refused whatever the statuses; a parent loop is corrupt data): alert an operator, do not retry forever.
  * `409 REFERENCE_AMBIGUOUS` (`extra.matches`): legacy data holds two requests with one cycle key; an ops alarm.
  * Until 010 is applied the old behaviour stands (a cancelled request is reopened by any later POST for the bin; a new request is accepted while a leftover is open); the `open_follow_ups` field is the only protection.
* **Mandatory identity and weight for the bins key (Phase 6C.2 corrective pass; enforced by the backend code now, independent of migration 010):** a SMART_BIN `POST /api/dispatch/requests` with the bins key must carry (a) `reference` = the collection-cycle key `<source_id>-C<1–9 ASCII digits>` for exactly its own `source_id` (case and leading zeros significant; edge whitespace is stripped by the request model first), and (b) an explicit `estimated_quantity_kg` (0.01–2000, rounded to two decimals). A missing, null, malformed, mismatched (another bin's key, a bare bin id, wrong case), over-long (> 64 characters) or 10-digit reference, and a missing/null/invalid weight, are **`422`** (`detail` is the standard list `[{type, loc, msg}]`, both defects reported together) and nothing reaches the database. Staff (admin JWT) SMART_BIN requests and complaints/other sources are **unchanged** (free-text or absent reference, optional weight). A complaints key posting a SMART_BIN is still `403 SOURCE_NOT_ALLOWED` (checked first). Replay of COLLECTED/CANCELLED cycles and `ACTIVE_REQUEST_EXISTS` are as described above.

## 19. Finalized migration 010 examples and safe reads (2026-12-23)

[MIGRATION_010_CONTRACT_EXAMPLES.json](MIGRATION_010_CONTRACT_EXAMPLES.json) contains 15 complete request/response examples, checked byte-for-value as JSON by `backend/tests/test_fleet_010_contract_examples.py`. They exercise the real FastAPI route with scripted SQL outcomes; SQL messages are checked against migration 010 and decision paths are tested separately on PGlite / private PostgreSQL. They are not hosted HTTP results. Examples cover all three FOLLOW_UP_OPEN reasons, ACTIVE_REQUEST_EXISTS, REFERENCE_AMBIGUOUS, both terminal historical replays, missing/mismatched/overlength reference, missing/null/invalid quantity, and parent counts. Validation responses may include Pydantic `input` and `ctx` fields in addition to `type`, `loc`, `msg`; there is no top-level business `code` for normal 422 validation.

`GET /dispatch/requests` accepts exact `source`, `source_id`, `status` filters; `limit` defaults to 50 (1–100), `offset` defaults to 0. It returns a JSON array, newest `created_at` first with ascending internal `id` as the unique tie-break. No total is returned. Iterate offsets until an empty page for complete historical recovery; new concurrent inserts can shift offset pages, so reconcile uncertain creates by replaying the same frozen cycle identity. Query strings are not normalized like POST body strings. A bins key is always filtered to SMART_BIN, including when a different source filter is supplied; foreign-source detail is 404.

Successful parent counts cover every descendant through 50 levels, passing through COLLECTED/CANCELLED intermediates and paginating children in stable ID order until empty (also safe when the server row cap is smaller than a requested page). Only counts are exposed. A depth-51 descendant or parent loop causes the entire detail/list request to fail closed with HTTP 409 and `code: FOLLOW_UP_OPEN`, `extra: {reason: CHAIN_TOO_DEEP}` or `{reason: CHAIN_MALFORMED}`; no partial counts, child IDs, or `open_follow_ups` field are returned on these read errors. Their `detail` messages are respectively `The follow-up chain exceeds the supported depth` and `The follow-up chain contains a parent loop`. Do not interpret a failed read as zero descendants. Create-side FOLLOW_UP_OPEN remains the SQL message and `{reason, open_follow_ups}` shape in the examples.
