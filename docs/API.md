# SmartWaste API — Member 3 endpoints

Base URL: `http://localhost:8000/api` · Interactive docs: `http://localhost:8000/docs`

Send `Authorization: Bearer <Supabase access token>` on every request unless stated.

**Errors** are `{"detail": "..."}` (validation errors: `detail` is a list).
`401` not logged in · `403` wrong role · `404` not found *or not yours* · `409` not allowed in the
current status · `413` file too large · `422` invalid input · `429` too many submissions ·
`502` database/dispatch failure · `503` not configured.

## Roles
| Role | Can use |
|---|---|
| citizen | own profile, complaints, incidents, notifications |
| driver | own profile and notifications (driver screens belong to Member 2) |
| admin | everything for complaints |
| admin + `is_incident_officer` | also serious incidents |

The API accepts complaint and incident submissions from any logged-in account; the web app only
shows those forms to citizens.

## Users
| Method & path | Notes |
|---|---|
| `GET /users/me` | `{id, email, full_name, phone, ward, role, is_incident_officer, created_at}` |
| `PATCH /users/me` | `{full_name?, phone?, ward?}`. Sending `role` or any other field → 422 |

## Complaints
Categories: `OVERFLOWING_BIN`, `UNCOLLECTED_GARBAGE`, `MISSED_COLLECTION`, `ILLEGAL_DUMPING`,
`ROAD_DUMPING`, `HAZARDOUS_WASTE`, `OTHER`.

Status flow (no skipping):

```
SUBMITTED → UNDER_REVIEW → VERIFIED → ASSIGNED → IN_PROGRESS → RESOLVED
SUBMITTED / UNDER_REVIEW / VERIFIED / ASSIGNED → REJECTED or DUPLICATE     (SUBMITTED may go straight to VERIFIED)
```

`ASSIGNED → REJECTED / DUPLICATE` is new (M3-R3): it is only possible through `POST …/verify`, which
first reads the fleet status (refusing while the truck is under way), then cancels the truck request at
Member 2, and refuses to change the complaint if that cancel is not confirmed. `IN_PROGRESS` and `RESOLVED`
complaints **cannot** be rejected or cancelled (no agreed business rule, open item C6); a cancelled
(`REJECTED`/`DUPLICATE`) complaint never returns to an active state.

**One internal move is not in the public table:** when the fleet team withdraws a truck, an `ASSIGNED` complaint
goes back to `VERIFIED` (see "Reassignment" below). It happens only inside `POST …/dispatch/reconcile`, as a
conditional update that touches nothing if the complaint changed meanwhile. `PATCH` and `verify` still answer 409
to `ASSIGNED → VERIFIED`, so officers cannot do it by hand.

| Method & path | Role | Notes |
|---|---|---|
| `POST /complaints` | logged in | multipart: `category, description (10–2000), address, latitude, longitude, area?, bin_id?, image?` (JPEG/PNG/WEBP ≤ 5 MB) → 201 `{id, tracking_id, status, created_at}`. 10 per hour |
| `GET /complaints/my` | logged in | own, newest first; `?status=` |
| `GET /complaints/my/stats` | logged in | `{total, pending, under_review, in_progress, resolved, closed_without_action}` |
| `GET /complaints/{id}` | owner or admin | images are signed URLs valid for 1 hour. Admins also get `priority, citizen, dispatch, bin_info` and staff notes |
| `GET /admin/complaints` | admin | `status, category, area, from, to (YYYY-MM-DD), limit (≤100), offset` → `{items, total}` |
| `PATCH /complaints/{id}` | admin | `{status? (UNDER_REVIEW, IN_PROGRESS, RESOLVED), priority?, bin_id?, internal_note?, resolution_notes?}` |
| `POST /complaints/{id}/verify` | admin | `{decision: VERIFIED\|REJECTED\|DUPLICATE, note?, duplicate_of?}`. `note` required to reject; `duplicate_of` is a tracking ID. For a complaint that already has a truck request, REJECTED/DUPLICATE first cancels it at Member 2 (see "Dispatch errors and cancellation") |
| `POST /complaints/{id}/dispatch` | admin | VERIFIED only. Gets a truck recommendation from Member 2 (or the mock). If one is already held it is returned as is; nothing new is requested |
| `POST /complaints/{id}/dispatch/refresh` | admin | VERIFIED only. Asks Member 2 for a **fresh** recommendation (use after an expired, refused or "no truck" result) |
| `POST /complaints/{id}/dispatch/approve` | admin | approves the recommendation we hold → `ASSIGNED`. Refused if it is expired or was invalidated |
| `POST /complaints/{id}/dispatch/reconcile` | admin | reads the request's state at Member 2 (never writes there). Settles an unconfirmed cancellation, **and** returns an `ASSIGNED` complaint to `VERIFIED` when the fleet took the truck back. Adds `dispatch.reconciliation` `{upstream_status, assignment_status, consistent, reassigned, message}` to the returned detail |

### Dispatch errors and cancellation (M3-R1 / M3-R3)
Dispatch failures no longer collapse into one generic 502. Any dispatch endpoint, and `verify` for a
dispatched complaint, answers with:

```json
{ "detail": "plain sentence for the official", "code": "INSUFFICIENT_CAPACITY", "kind": "BUSINESS",
  "retryable": false, "outcome_uncertain": false, "extra": { "available_kg": 100, "required_kg": 180 } }
```
`detail` stays a plain string (existing clients keep working); `code`, `kind`, `retryable`,
`outcome_uncertain` are new, `extra` appears only for whitelisted fields.

| `kind` | HTTP | Meaning |
|---|---|---|
| `BUSINESS` | 409 | Member 2 refused for a rule (no truck, capacity, stale/expired recommendation, already collected …) |
| `TIMEOUT` | 504 | no answer in time. `outcome_uncertain: true` for writes |
| `NETWORK`, `UPSTREAM`, `AUTH`, `CONTRACT` | 502 | unreachable, 5xx/invalid reply, our key rejected, or a reply we cannot interpret |

A recommendation the service refused (`INSUFFICIENT_CAPACITY`, `TRUCK_NOT_ELIGIBLE`,
`STALE_RECOMMENDATION`, `NO_RECOMMENDATION`, `REQUEST_NOT_APPROVABLE`, `TRUCK_NOT_FOUND`) is discarded
on our side, so it cannot be approved again; the official asks for a fresh one.
A recommendation older than `DISPATCH_RECOMMENDATION_MAX_AGE_SECONDS` (default 900, **our own policy**,
Member 2 defines none) is shown as expired and approve is refused with `RECOMMENDATION_EXPIRED`.

Admin `GET /complaints/{id}` → `dispatch` gained: `outcome` (`RECOMMENDED`, `NO_TRUCK_AVAILABLE`,
`UNAVAILABLE`, `INVALIDATED`, `EXPIRED`, `REASSIGNED`), `message`, `rejected` (per-truck reasons), `recommended_at`,
`expires_at`, `expired`, `reassigned_at`, and `cancellation` `{status: PENDING|CONFIRMED, attempts, error, cancelled_at}`
(needs migration 005). Citizens never receive any of it.

#### Truck eligibility errors (`TRUCK_NOT_ELIGIBLE`)
Member 2 sends `extra.reasons` as a list of `{code, message}` objects (a list of bare code strings is still
accepted). We answer with **our own** wording, per code, and never copy their `message` text:

```json
{ "detail": "The recommended truck can no longer take this job: the truck has no recent GPS position; the truck has no driver linked. Request a new recommendation.",
  "code": "TRUCK_NOT_ELIGIBLE", "kind": "BUSINESS", "retryable": false, "outcome_uncertain": false,
  "extra": { "reasons": [ { "code": "GPS_NOT_FRESH", "message": "The truck has no recent GPS position." },
                          { "code": "NO_DRIVER", "message": "The truck has no driver linked." } ] } }
```
Known codes: `TRUCK_NOT_ACTIVE, GPS_NOT_FRESH, NO_DRIVER, WASTE_TYPE_MISMATCH, TOO_MANY_ASSIGNMENTS,
INSUFFICIENT_CAPACITY, EXCEEDS_MAX_CAPACITY, ALREADY_ASSIGNED_TO_REQUEST`. An unknown but code-shaped code becomes
`Not eligible (CODE).`. Anything else (not a list, non-objects, missing/odd codes, more than 10, duplicates) is
skipped; with nothing usable the general TRUCK_NOT_ELIGIBLE sentence is shown. The recommendation is discarded as before.

#### Cancellation safety: a collection that is already under way
The complaint's status can lag behind the fleet (the `IN_PROGRESS` callback may be late), so before cancelling we
**read** `GET {DISPATCH_API_URL}/api/dispatch/requests/{id}` (pre-check):

| Fleet says | We do |
|---|---|
| `assignment_status` `EN_ROUTE`/`ARRIVED`, or request `status` `IN_PROGRESS` | refuse **409 `REQUEST_IN_PROGRESS`**; `cancel` is **not** called; the complaint, its marker, history and citizen notifications are untouched; audit `DISPATCH_CANCEL_REFUSED` (`source: precheck`). A leftover `PENDING` marker from an unconfirmed attempt is cleared (a truck under way proves that cancel never applied) |
| anything else (incl. `CANCELLED`, `COLLECTED`) | go on and cancel; the cancel answer decides |
| the read fails (timeout, 5xx, unreachable, unknown request) | fail closed with the usual error; nothing marked, `cancel` not called, audit `DISPATCH_CANCEL_PRECHECK` |

The pre-check is advice only: the truck can set off between the read and the cancel. **Member 2's answer to the cancel is
authoritative**: `409 REQUEST_IN_PROGRESS` (their transaction) is handled exactly like the pre-check refusal, the claim is
released (not uncertain), audit `DISPATCH_CANCEL_ATTEMPT` `outcome: REFUSED`, and the complaint keeps its status. Fleet
administrators keep their own cancel authority on the fleet dashboard; nothing here bypasses it. The two sources of the
refusal return the same body:

```json
{ "detail": "The truck is already on its way to this collection (or at the site), so it cannot be cancelled from the complaint portal. The complaint has not been changed. If the collection really must stop, ask a fleet officer to cancel the assignment.",
  "code": "REQUEST_IN_PROGRESS", "kind": "BUSINESS", "retryable": false, "outcome_uncertain": false, "extra": { "status": "EN_ROUTE" } }
```
The status is read from the additive fields `assignment_status`, `truck_id`, `cancelled_at` when present, else from the
nested `assignment` object, else from the request `status` alone (what Member 2's pushed code returns today). Values
outside the documented sets are dropped.

#### Reassignment: the fleet takes a truck back
Nothing is pushed to us when the fleet team cancels an assignment (their request returns to `OPEN`, a new approval is
required: their `API_CONTRACT` §4/§11). We notice it in `POST …/dispatch/reconcile`, which the officer page also runs
once, quietly, when an `ASSIGNED` complaint is opened:

| Complaint | Fleet request | Result |
|---|---|---|
| `ASSIGNED` | `OPEN`, `PENDING_APPROVAL` or `NO_TRUCK_AVAILABLE` | → **`VERIFIED`**. `assigned_truck_id`, `assigned_truck_info`, `assigned_at` cleared; `dispatch_meta` = `{outcome: REASSIGNED, recommendation_version: null, previous_truck_id, reassigned_at, message}` (no `recommended_at`, so nothing looks fresh or approvable). `dispatch_request_id` is **kept**. History row `ASSIGNED → VERIFIED` (citizen-visible, neutral wording), internal note, audit `DISPATCH_ASSIGNMENT_WITHDRAWN`, one citizen notification |
| `ASSIGNED` | `ASSIGNED` to a **different** truck (the officer cancelled and re-approved another one between two checks; her `truck_id` differs from our `assigned_truck_id`) | → **`VERIFIED`**, same conditional update and citizen note; the officer's next recommendation returns the truck the fleet chose and *Approve* confirms it (replay, no second reservation). Nothing is changed when the same truck was re-approved, when the truck has already set off, when a cancellation marker is unconfirmed, or with the built-in sample client |
| `IN_PROGRESS` | waiting for a truck | **reported, never reverted** (`consistent: false`): the agreed contract has no way back from a started collection (C6) |
| `VERIFIED` | `ASSIGNED` / `IN_PROGRESS` (their dashboard re-approved) | reported; the officer requests a recommendation, which returns the truck the fleet assigned, and approves to confirm (replay) |
| any | built-in sample client | never touched (the sample is stateless and always says `PENDING_APPROVAL`) |

The revert is one conditional update (`status = ASSIGNED`, same `dispatch_request_id`, no cancellation marker); if a
callback or another officer moved the complaint meanwhile it matches nothing and the report says so. The officer then uses
the normal buttons: `POST …/dispatch` (**Request a new truck**) asks Member 2 again: idempotent on `source_id`, so the same
request id comes back and **no second collection request is ever made**. A stale tab's *Approve* gets 409 (no truck held,
no call made); the new recommendation carries its own version and its own 900 s lifetime.

#### The cancel itself (fail-closed)
Cancellation on reject/duplicate is **fail-closed**: after the pre-check we claim the cancel (`PENDING`), call
`POST {DISPATCH_API_URL}/api/dispatch/requests/{id}/cancel`, mark `CONFIRMED`, and only then change the
complaint. If the cancel fails, the complaint keeps its status and the official gets an error. An
uncertain outcome (timeout, 5xx) keeps `PENDING`, blocks other status changes and callbacks (409
`CANCELLATION_IN_PROGRESS`), and is settled by retrying the reject (a repeat cancel is harmless) or by
`…/dispatch/reconcile`. Without migration 005 rejecting a dispatched complaint answers 503.

## Serious incidents
Categories: `SUSPICIOUS_OBJECT`, `POSSIBLE_HUMAN_REMAINS`, `BIOMEDICAL_WASTE`, `CHEMICAL_HAZARD`,
`OTHER`. Status: `SUBMITTED → UNDER_REVIEW → REFERRED → CLOSED` (or `CLOSED`/`REJECTED` from review).

**Referrals are simulated.** Nothing is sent to the police and no FIR is filed.

| Method & path | Role | Notes |
|---|---|---|
| `POST /incidents` | logged in | multipart: `category, description, address, latitude, longitude, area?, immediate_danger, evidence?`. 5 per hour |
| `GET /incidents/my` | logged in | own reports |
| `GET /incidents/{id}` | reporter or officer | reporter gets no staff notes, evidence link or referral details; officer views are audit-logged |
| `GET /admin/incidents` | officer | `?status=` |
| `PATCH /incidents/{id}/status` | officer | `{status, note, note_visible_to_reporter?}` |
| `POST /incidents/{id}/referral` | officer | `{police_station, summary}`; incident must be `UNDER_REVIEW` → `SIM-REF-YYYY-NNNN` |
| `GET /incidents/{id}/summary` | officer | `{filename, content}` plain-text export |

## Notifications
| Method & path | Notes |
|---|---|
| `GET /notifications` | `?unread=true` → `{items, unread_count}` (latest 50) |
| `PATCH /notifications/{id}` | `{is_read}` |
| `POST /notifications/read-all` | 204 |

Sent on: complaint submitted, under review, verified, rejected, duplicate, assigned, in progress,
resolved; incident received and every status change (no report details in the text); new incident
(to officers).

---

# Integration with the other modules

Server-to-server calls use the header `X-Integration-Key`. Use a **different** secret for each
direction (see `backend/.env.example`).

## Member 2 — truck dispatch (proposed contract)
While `DISPATCH_API_URL` is empty, a **mock** returns a fixed sample truck (labelled `MOCK DATA`
in the app). Member 3 never chooses a truck.

**1. We ask for a recommendation** (our key: `DISPATCH_API_KEY`)
`POST {DISPATCH_API_URL}/api/dispatch/requests`
```json
{ "source": "CITIZEN_COMPLAINT", "source_id": "<complaint uuid>", "reference": "BLR-CMP-1024",
  "latitude": 12.97, "longitude": 77.59, "category": "ROAD_DUMPING", "priority": "HIGH" }
```
Response:
```json
{ "request_id": "DR-5001", "status": "PENDING_APPROVAL",
  "recommended_truck": { "truck_id": "TRK-12", "registration": "KA-01-AB-1234", "driver_name": "Ravi",
    "distance_km": 2.4, "available_capacity_kg": 850, "eta_minutes": 12 } }
```
If no truck is free, Member 2's implementation answers 200 with `"status": "NO_TRUCK_AVAILABLE"`, `"recommended_truck": null`
and `rejected: [{truck_id, reasons: [{code, message}]}]`; we show the reasons and the official can ask again.
Creating is idempotent on `(source, source_id)` on Member 2's side, so a retry or a double click never makes a
second collection request.

**2. Official approves** → `POST {DISPATCH_API_URL}/api/dispatch/requests/{request_id}/approve`
with `{"truck_id": "<the truck the official saw>", "recommendation_version": <int, only when we hold a trusted one>}`.
Pinning the truck and version means a stale recommendation is refused (`STALE_RECOMMENDATION`) instead of
silently approving a different truck. A replay for the same truck returns 200.

**2b. Rejected / duplicate complaint** → `POST {DISPATCH_API_URL}/api/dispatch/requests/{request_id}/cancel`
with `{"reason": "Complaint rejected by the municipal officer"}` (a fixed sentence; officer free text is never sent).
200 `{request_id, status: "CANCELLED", released_kg}`; a repeat is 200 with `released_kg: 0`; a collected request is
409 `REQUEST_ALREADY_COLLECTED`. Documented in Member 2's `API_CONTRACT.md`; still to be confirmed end to end (see INTEGRATION_GUIDE).

**3. Member 2 reports progress** (their key: `INTEGRATION_API_KEY`)
`POST /api/integrations/collection-status`
```json
{ "source_id": "<complaint uuid>", "request_id": "DR-5001", "status": "IN_PROGRESS", "notes": "" }
```
`IN_PROGRESS` → complaint In progress. `COLLECTED` → Resolved and the citizen notified, **only when our own read of
`GET /api/dispatch/requests/{request_id}` confirms it**: same request, `source = CITIZEN_COMPLAINT`, `source_id` = the complaint,
`status = COLLECTED`, `assignment_status = COMPLETED` with a `truck_id`, `open_follow_ups = 0` and `cancelled_follow_ups = 0`.
Otherwise the complaint is not resolved and the reply is 409 (retried by the sender): `COLLECTION_NOT_CONFIRMED` (not finished,
withdrawn, reassigned, cancelled), `COLLECTION_PARTIAL` / `COLLECTION_INCOMPLETE` (leftover open / cancelled; the complaint moves to
In progress for an officer), `FLEET_STATUS_UNAVAILABLE` (unreadable, a field missing, or no fleet service configured for a real
request) or `REQUEST_MISMATCH`. Only labelled sample requests (`MOCK-...`) are completed without a fleet service.

A record with any malformed or self-contradicting field is also `FLEET_STATUS_UNAVAILABLE`. `truck_id` must match
`[A-Z0-9][A-Z0-9-]{1,19}` exactly; `cancelled_at` is null or an ISO 8601 date-time with an offset. The assignment is read from
the flat fields, or from the older nested `assignment` object where a flat field is absent; if both are sent they must be identical.

The status read made while a callback waits is **one attempt, 3 s to connect, 10 s overall** (no retry here: the sender retries).
Other calls to the fleet service keep `DISPATCH_TIMEOUT_SECONDS` and their one reconnect. Database writes come after the read and
have no deadline of their own.
Repeating a call is harmless. Callback replies once a complaint is being or has been cancelled:

| Situation | Reply |
|---|---|
| complaint `REJECTED`/`DUPLICATE` and the fleet confirmed the cancel | 200 `{"status":"CANCELLED","ignored":true}`, nothing changes |
| complaint `REJECTED`/`DUPLICATE`, cancel never confirmed | 409 `COMPLAINT_CANCELLED` (Member 2 should keep retrying only until its cancel is applied) |
| a cancellation is `PENDING` or unfinished | 409 `CANCELLATION_IN_PROGRESS` (retried by Member 2's sender) |
| `IN_PROGRESS` report arrives after the complaint is already `RESOLVED` (out of order / crossed a retry) | 200 `{"status":"RESOLVED","ignored":true}`, audit `COLLECTION_STATUS_IGNORED` (`reason: superseded`). A 409 would be retried by Member 2's sender and finally parked as a failure |
| complaint `SUBMITTED`/`UNDER_REVIEW` (never approved) | 409 `COMPLAINT_NOT_ASSIGNED`, audit `COLLECTION_STATUS_REFUSED`; never applied. Retried by their sender |
| complaint `VERIFIED` (the truck was withdrawn) and the fleet's own `GET /dispatch/requests/{id}` confirms the report for this request and complaint | 200 `{"status":"IN_PROGRESS"}` or `{"status":"RESOLVED"}`: applied as `VERIFIED → ASSIGNED → IN_PROGRESS [→ RESOLVED]` with history and notifications, the fleet's truck stored, audit `COLLECTION_STATUS_RECONCILED`. No second request is created |
| `VERIFIED`, `IN_PROGRESS` report but the request is already `COLLECTED` | 200 `{"ignored":true}` (audit `COLLECTION_STATUS_IGNORED`, `superseded`); the `COLLECTED` report resolves it |
| `VERIFIED`, fleet not that far yet / cancelled / assignment withdrawn / other request or complaint / unreadable | 409 `COLLECTION_NOT_CONFIRMED` / `COMPLAINT_NOT_ASSIGNED` / `REQUEST_MISMATCH` / `FLEET_STATUS_UNAVAILABLE`; nothing changes; accepted on a later retry once the fleet confirms |

A cancelled complaint never returns to `ASSIGNED`/`IN_PROGRESS`/`RESOLVED` through a callback.

## Member 1 — municipal dashboard and bins
- **Complaints:** call `GET /api/admin/complaints` with the logged-in official's token, or mount our
  pages `frontend/src/pages/admin/ComplaintReview.jsx` and `ComplaintReviewDetail.jsx`.
  Direct browser queries of the `complaints` table are intentionally not allowed.
- **Bins (proposed):** `GET {BIN_API_URL}/api/bins/{bin_id}` (our key: `BIN_API_KEY`) →
  `{bin_id, label, area, latitude, longitude, fill_level_percent, weight_kg, last_updated}`.
  While `BIN_API_URL` is empty, sample bins `BIN-001`–`BIN-003` are used, labelled `MOCK DATA`.
- **Provider side (proposal, branch `feature/member1-backend`):** device telemetry `POST /api/telemetry/readings`, admin
  `/api/smart-bins/...`, and the separate bin service that serves `GET /api/bins/{bin_id}`: see [SMART_BIN_BACKEND.md](SMART_BIN_BACKEND.md).
- **Collection requests to Member 2 (branch `feature/member1-backend`, switched off by default):** the bin backend creates `SMART_BIN` requests with
  `POST {BIN_FLEET_URL}/api/dispatch/requests` and `X-Integration-Key: <FLEET_MEMBER1_KEY>` (the key scope `bins`), reads them with `GET .../requests/{id}` and cancels them with `POST .../requests/{id}/cancel`.
  Body: `source "SMART_BIN"`, `source_id` (bin id), `reference` (cycle key `<BIN_ID>-C<n>`), `latitude`, `longitude`, `category "OVERFLOWING_BIN"`, `priority`, `estimated_quantity_kg` (the latest valid net weight, 0.01 to 2000), `area`, `address`.
  It never approves a truck. Details, retries and open questions: [SMART_BIN_BACKEND.md](SMART_BIN_BACKEND.md) section 11.
- **Admin endpoints added by the collection feature (admin JWT):** `GET /api/smart-bins/collections`, `GET|POST /api/smart-bins/{bin_id}/collection`, `POST .../collection/retry`, `POST .../collection/cancel` `{reason}`, `POST /api/smart-bins/collections/run`. There is no approve endpoint.
- **Telemetry change:** `weight_kg` is the net waste weight and the rating check compares net + `tare_kg` with `rated_kg`; a payload with only `weight_kg`, or only the fill level, is valid. Negative weights are refused (422).
