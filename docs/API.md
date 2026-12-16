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
SUBMITTED / UNDER_REVIEW / VERIFIED → REJECTED or DUPLICATE     (SUBMITTED may go straight to VERIFIED)
```

| Method & path | Role | Notes |
|---|---|---|
| `POST /complaints` | logged in | multipart: `category, description (10–2000), address, latitude, longitude, area?, bin_id?, image?` (JPEG/PNG/WEBP ≤ 5 MB) → 201 `{id, tracking_id, status, created_at}`. 10 per hour |
| `GET /complaints/my` | logged in | own, newest first; `?status=` |
| `GET /complaints/my/stats` | logged in | `{total, pending, under_review, in_progress, resolved, closed_without_action}` |
| `GET /complaints/{id}` | owner or admin | images are signed URLs valid for 1 hour. Admins also get `priority, citizen, dispatch, bin_info` and staff notes |
| `GET /admin/complaints` | admin | `status, category, area, from, to (YYYY-MM-DD), limit (≤100), offset` → `{items, total}` |
| `PATCH /complaints/{id}` | admin | `{status? (UNDER_REVIEW, IN_PROGRESS, RESOLVED), priority?, bin_id?, internal_note?, resolution_notes?}` |
| `POST /complaints/{id}/verify` | admin | `{decision: VERIFIED\|REJECTED\|DUPLICATE, note?, duplicate_of?}`. `note` required to reject; `duplicate_of` is a tracking ID |
| `POST /complaints/{id}/dispatch` | admin | VERIFIED only. Gets a truck recommendation from Member 2 (or the mock) |
| `POST /complaints/{id}/dispatch/approve` | admin | approves it → `ASSIGNED` |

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
If no truck is free, return `"recommended_truck": null`; the official can ask again later.

**2. Official approves** → `POST {DISPATCH_API_URL}/api/dispatch/requests/{request_id}/approve`

**3. Member 2 reports progress** (their key: `INTEGRATION_API_KEY`)
`POST /api/integrations/collection-status`
```json
{ "source_id": "<complaint uuid>", "request_id": "DR-5001", "status": "IN_PROGRESS", "notes": "" }
```
`IN_PROGRESS` → complaint In progress; `COLLECTED` → Resolved and the citizen is notified.
Repeating a call is harmless.

> A complaint rejected or marked duplicate *after* a recommendation but before approval does not
> currently tell Member 2 to cancel the pending request. Agree on a cancel endpoint if theirs needs one.

## Member 1 — municipal dashboard and bins
- **Complaints:** call `GET /api/admin/complaints` with the logged-in official's token, or mount our
  pages `frontend/src/pages/admin/ComplaintReview.jsx` and `ComplaintReviewDetail.jsx`.
  Direct browser queries of the `complaints` table are intentionally not allowed.
- **Bins (proposed):** `GET {BIN_API_URL}/api/bins/{bin_id}` (our key: `BIN_API_KEY`) →
  `{bin_id, label, area, latitude, longitude, fill_level_percent, weight_kg, last_updated}`.
  While `BIN_API_URL` is empty, sample bins `BIN-001`–`BIN-003` are used, labelled `MOCK DATA`.
