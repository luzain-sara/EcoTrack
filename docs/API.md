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
first cancels the truck request at Member 2 and refuses to change the complaint if that cancel is not
confirmed. `IN_PROGRESS` and `RESOLVED` complaints **cannot** be rejected or cancelled (no agreed business
rule); a cancelled (`REJECTED`/`DUPLICATE`) complaint never returns to an active state.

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
| `POST /complaints/{id}/dispatch/reconcile` | admin | reads the request's state at Member 2 and finishes or reports an unconfirmed cancellation. Read-only for Member 2. Adds `dispatch.reconciliation` to the returned detail |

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
`UNAVAILABLE`, `INVALIDATED`, `EXPIRED`), `message`, `rejected` (per-truck reasons), `recommended_at`, `expires_at`,
`expired`, and `cancellation` `{status: PENDING|CONFIRMED, attempts, error, cancelled_at}` (needs migration 005).
Citizens never receive any of it.

Cancellation on reject/duplicate is **fail-closed**: we claim the cancel (`PENDING`), call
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
`IN_PROGRESS` → complaint In progress; `COLLECTED` → Resolved and the citizen is notified.
Repeating a call is harmless. Callback replies once a complaint is being or has been cancelled:

| Situation | Reply |
|---|---|
| complaint `REJECTED`/`DUPLICATE` and the fleet confirmed the cancel | 200 `{"status":"CANCELLED","ignored":true}`, nothing changes |
| complaint `REJECTED`/`DUPLICATE`, cancel never confirmed | 409 `COMPLAINT_CANCELLED` (Member 2 should keep retrying only until its cancel is applied) |
| a cancellation is `PENDING` or unfinished | 409 `CANCELLATION_IN_PROGRESS` (retried by Member 2's sender) |

A cancelled complaint never returns to `ASSIGNED`/`IN_PROGRESS`/`RESOLVED` through a callback.

## Member 1 — municipal dashboard and bins
- **Complaints:** call `GET /api/admin/complaints` with the logged-in official's token, or mount our
  pages `frontend/src/pages/admin/ComplaintReview.jsx` and `ComplaintReviewDetail.jsx`.
  Direct browser queries of the `complaints` table are intentionally not allowed.
- **Bins (proposed):** `GET {BIN_API_URL}/api/bins/{bin_id}` (our key: `BIN_API_KEY`) →
  `{bin_id, label, area, latitude, longitude, fill_level_percent, weight_kg, last_updated}`.
  While `BIN_API_URL` is empty, sample bins `BIN-001`–`BIN-003` are used, labelled `MOCK DATA`.
