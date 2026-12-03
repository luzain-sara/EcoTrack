# Member 3 — Citizen Portal, Complaints, Incidents & Security

Branch: `rach-m3` · Owner: Member 3

This file is the source of truth for Member 3's module: folder layout, database, API
contracts (including the ones Member 1 and Member 2 integrate with) and progress.

---

## 1. Folder structure

```
EcoTrack/
├── backend/                     FastAPI (deploy to Render)
│   ├── app/
│   │   ├── main.py              app, CORS, router registration
│   │   ├── config.py            env settings
│   │   ├── auth.py              JWT verification, get_current_user, require_role()
│   │   ├── db.py                Supabase service-role client
│   │   ├── schemas/             Pydantic request/response models
│   │   ├── routers/             users.py, complaints.py, admin_complaints.py,
│   │   │                        incidents.py, notifications.py, integrations.py
│   │   └── services/            storage.py, notifications.py, audit.py,
│   │                            dispatch_client.py (real) + dispatch_mock.py (MOCK)
│   ├── tests/
│   ├── requirements.txt
│   └── .env.example
├── frontend/                    React + Vite + Tailwind (deploy to Vercel)
│   └── src/
│       ├── lib/                 supabase.js, api.js (axios + auth header)
│       ├── context/             AuthContext.jsx
│       ├── components/          ProtectedRoute, Navbar, StatusBadge, MapPicker, ...
│       ├── pages/citizen/       Dashboard, NewComplaint, MyComplaints, ComplaintDetail,
│       │                        ReportIncident, Profile, Notifications
│       └── pages/admin/         ComplaintReview, ComplaintReviewDetail, IncidentReview
│                                (exported as components Member 1 can mount in their dashboard)
├── supabase/migrations/         SQL schema + RLS
└── docs/
```

## 2. Architecture & security decisions

- **Login/registration** use Supabase Auth directly from the browser (anon key). Passwords are
  never handled by our code.
- **All data access** goes through FastAPI. The browser sends `Authorization: Bearer <supabase JWT>`.
  The backend verifies the token, loads the user's `role` from `profiles`, enforces access, and
  talks to the DB with the **service-role key (backend only)**.
- **RLS** is enabled on every table with read-only policies, as a second line of defence and so
  Realtime/Member 1 can read directly with a user token. No client-side writes are permitted.
- New sign-ups are **always** `citizen`. Admin/driver roles are granted by SQL only.
- Serious incidents are visible only to admins with `is_incident_officer = true`.
- Images live in **private** buckets; the API returns short-lived signed URLs.
- Police referral is a **simulated record** (`SIM-REF-YYYY-NNNN`, `is_simulated = true`). The
  system does not file FIRs or contact the police.

## 3. Database (see `supabase/migrations/001_member3_citizen_portal.sql`)

| Table | Purpose | Key relations |
|---|---|---|
| `profiles` | the "users" table: name, phone, ward, role, is_incident_officer | `id` → `auth.users.id` |
| `complaints` | citizen complaints, `tracking_id` = `BLR-CMP-1001…` | `citizen_id` → profiles |
| `complaint_images` | storage paths of uploaded photos | → complaints |
| `complaint_history` | status changes + notes (`is_internal` hides staff notes) | → complaints |
| `incidents` | serious incidents, `tracking_id` = `BLR-INC-101…` | `reporter_id` → profiles |
| `incident_history` | incident status history *(added table)* | → incidents |
| `police_referrals` | simulated referral record | → incidents (1:1) |
| `notifications` | in-app notifications | → profiles |
| `audit_logs` | append-only log of sensitive actions | `actor_id` → profiles |

Changes from the original list: `users` is named `profiles` (Supabase convention, avoids clash
with `auth.users`); `incident_history` added so incident status history isn't mixed into the audit log.

**Complaint status flow**

```
SUBMITTED → UNDER_REVIEW → VERIFIED → ASSIGNED → IN_PROGRESS → RESOLVED
     └──────────┴──→ REJECTED / DUPLICATE
```

## 4. API contracts (FastAPI, base `/api`)

All endpoints need `Authorization: Bearer <token>` unless stated. Errors use
`{"detail": "message"}` with 400/401/403/404/409/422/502.

### Users
| Method | Path | Role | Notes |
|---|---|---|---|
| GET | `/users/me` | any | profile + role |
| PATCH | `/users/me` | any | update `full_name`, `phone`, `ward` only *(added)* |

### Complaints — citizen
| Method | Path | Notes |
|---|---|---|
| POST | `/complaints` | `multipart/form-data`: category, description, address, area, latitude, longitude, image? → 201 `{id, tracking_id, status, created_at}` |
| GET | `/complaints/my` | own complaints, newest first; `?status=` |
| GET | `/complaints/my/stats` | `{total, pending, under_review, resolved}` *(added, for dashboard)* |
| GET | `/complaints/{id}` | citizen: own only (404 otherwise); admin: any. Includes images (signed URLs) and history (internal entries admin-only) |

### Complaints — BBMP admin
| Method | Path | Notes |
|---|---|---|
| GET | `/admin/complaints` | filters `status, category, area, from, to`, paging `limit, offset` |
| PATCH | `/complaints/{id}` | `{status?, priority?, internal_note?, resolution_notes?}` — validates allowed transitions |
| POST | `/complaints/{id}/verify` | `{decision: VERIFIED\|REJECTED\|DUPLICATE, note?, duplicate_of?}` |
| POST | `/complaints/{id}/dispatch` | asks Member 2 for a truck recommendation (complaint must be VERIFIED) |
| POST | `/complaints/{id}/dispatch/approve` | approves the recommendation → status ASSIGNED *(added: BBMP approval step)* |

### Incidents
| Method | Path | Role | Notes |
|---|---|---|---|
| POST | `/incidents` | citizen | multipart: category, description, address, area, lat, lng, immediate_danger, evidence? |
| GET | `/incidents/my` | citizen | own incidents (status only) *(added)* |
| GET | `/incidents/{id}` | reporter / officer | reporter sees limited view; every officer view is audit-logged |
| GET | `/admin/incidents` | officer | list + filters |
| POST | `/incidents/{id}/referral` | officer | `{police_station, summary}` → simulated referral, status REFERRED |
| PATCH | `/incidents/{id}/status` | officer | `{status, note}` |
| GET | `/incidents/{id}/summary` | officer | exportable incident summary *(added)* |

### Notifications
| Method | Path | Notes |
|---|---|---|
| GET | `/notifications` | own, `?unread=true` |
| PATCH | `/notifications/{id}` | `{is_read: true}` |

## 5. Integration contracts

### Member 1 (Municipal Dashboard)
- Complaints are in the shared `complaints` table; Member 1 can either call
  `GET /api/admin/complaints` or read the table with an admin user token (RLS allows admins).
- Member 3 exports `ComplaintReview` / `ComplaintReviewDetail` React pages that Member 1 can mount
  under their dashboard routes instead of building a duplicate.
- Shared `profiles` table holds roles for all modules — **only one copy of this table should exist**
  in the shared Supabase project.
- Optional: `complaints.bin_id` stores Member 1's bin ID when a complaint is about a specific bin.

### Member 2 (Truck Dispatch) — proposed, until their API exists we use `dispatch_mock.py`
1. **Request recommendation** — Member 3 calls Member 2:
   `POST {DISPATCH_API_URL}/api/dispatch/requests`
   ```json
   { "source": "CITIZEN_COMPLAINT", "source_id": "<complaint uuid>", "reference": "BLR-CMP-1024",
     "latitude": 12.97, "longitude": 77.59, "category": "ROAD_DUMPING", "priority": "HIGH" }
   ```
   → `201`
   ```json
   { "request_id": "DR-5001", "status": "PENDING_APPROVAL",
     "recommended_truck": { "truck_id": "TRK-12", "registration": "KA-01-AB-1234",
       "driver_name": "Ravi", "distance_km": 2.4, "available_capacity_kg": 850, "eta_minutes": 12 } }
   ```
2. **Approve dispatch** — `POST {DISPATCH_API_URL}/api/dispatch/requests/{request_id}/approve` → driver gets the task.
3. **Collection completed** — Member 2 calls Member 3:
   `POST /api/integrations/collection-status` with header `X-Integration-Key: <shared secret>`
   ```json
   { "source_id": "<complaint uuid>", "request_id": "DR-5001", "status": "IN_PROGRESS" | "COLLECTED", "notes": "..." }
   ```
   `IN_PROGRESS` → complaint IN_PROGRESS; `COLLECTED` → complaint RESOLVED + citizen notified.

## 6. Task tracker

### Stage 1 — Setup, auth, dashboard, schema
- [x] Inspect repo (only README on `main`; `feature/truck-dispatch` has no code yet)
- [x] Create `rach-m3` branch, `.gitignore`, backend/frontend skeletons
- [x] Fix `requirements.txt` (was UTF-16, breaks pip on Linux/Render)
- [x] Database schema + RLS migration
- [ ] Create Supabase project, run migration, fill `.env` files
- [ ] Backend: `auth.py`, `db.py`, `GET/PATCH /api/users/me`
- [ ] Frontend: AuthContext, Register, Login, Logout, Profile, ProtectedRoute, role guard
- [ ] Citizen dashboard (stats + recent complaints)

### Stage 2 — Complaints
- [ ] `POST /complaints` with image upload to Storage
- [ ] MapPicker (Leaflet + browser GPS) and complaint form with validation
- [ ] My complaints list, complaint detail with status timeline

### Stage 3 — Municipal review & dispatch
- [ ] Admin list with filters, detail with images and internal notes
- [ ] Verify / reject / duplicate / status update with transition rules
- [ ] Dispatch mock service + request/approve flow; integration callback endpoint

### Stage 4 — Incidents, notifications, security
- [ ] Incident form with safety warning; restricted officer review page
- [ ] Simulated police referral + exportable summary + audit logging
- [ ] Notifications (API + bell + Realtime)
- [ ] Security pass (RLS tests, role tests, rate limits on submissions)

### Stage 5 — Testing, integration, deployment, docs
- [ ] Backend pytest suite
- [ ] Integrate with Member 1 & 2 branches
- [ ] Deploy backend (Render) + frontend (Vercel)
- [ ] Final docs / viva notes
