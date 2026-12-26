# SMART_BIN dispatch: approved architecture (IMPLEMENTED on `feature/member1-backend`; not applied, not hosted-verified)

**Status: APPROVED by Luzain and IMPLEMENTED locally.** Luzain (Member 2) approved this architecture, migration 009 and the dual-bin firmware (as relayed by Rachana, 2026-12-20). The implementation is on
`feature/member1-backend`; its description is [SMART_BIN_BACKEND.md](SMART_BIN_BACKEND.md) section 11. **Where this document and that section disagree, the section is what was built and approved.** Migration `009_member1_smart_bin_dispatch.sql`
is in `supabase/migrations/` and tested locally in PGlite, and it has **not been applied to any Supabase project**. All integration URLs stay empty (disabled). **No hosted verification and no two-service run has been done.**

**Later change (2026-12-21):** the quantity rule below ("never typed") now has one exception, requested afterwards: while a bin has no valid sensor weight an authorised official may enter a quantity they **measured** (0.01 to 2000 kg, confirmed as measured, attributed, audited; a valid sensor weight always wins; no default). The fleet's `FOLLOW_UP_OPEN` conflict is handled as a temporary hold. Both are in [SMART_BIN_BACKEND.md](SMART_BIN_BACKEND.md) 11.3 and 11.13 and migration `011`; the fleet side (Luzain's migration 010) is provisional.

The text below is the original proposal, kept as the record of the reasoning. Sections 8 and 9 are superseded by the table that follows.

## 0. What was approved and what changed from the proposal

| Topic | Proposal below | Built (approved) |
|---|---|---|
| Trigger | a critical alert (90 %), no debounce | a fresh valid signal at its **collection threshold**: weight utilisation (net weight / `capacity_kg`) or fill level, **90 % by default, configurable per bin**; the weight signal is the primary one, the ultrasonic is optional (D5) |
| Re-arm | below the clear level (70) | **below 70 %** (`rearm_*`, per bin) with fresh valid readings; a silent sensor never re-arms (D6) |
| Quantity | measured weight; omit if none (D1) | the **latest valid net weight**, 0.01 to 2000 kg, never fabricated; with no weight the cycle waits in `AWAITING_WEIGHT`; **no quantity can be entered by an official** (measured net weight only) |
| Table | `smart_bin_dispatches` | **`smart_bin_collection_cycles`** (one row per collection cycle, with the frozen payload, lease, retry, poll and cancel state); file `009_member1_smart_bin_dispatch.sql`, depends on 001 and 008 |
| Setting names (D10) | `FLEET_DISPATCH_URL` | **`BIN_FLEET_URL`** (empty = off) and `FLEET_MEMBER1_KEY` |
| Priority (D11) | always HIGH | **always `HIGH`** (an earlier build sent `MEDIUM` below 100 %, which was my own mapping and not what was approved; corrected) |
| Approval (D2) | her dispatcher | unchanged: **manual approval by the fleet**; this code never approves, assigns or reserves, and has no allocation logic |
| Delivery (D3, D9) | polling, 30 s to 15 min back-off, 8 attempts, 10 s | unchanged: polling every 60 s, 30 s doubling to 15 min, 8 attempts, 10 s timeout; durable, restart-safe |
| Auto-cancel (D7) | no | unchanged: **no automatic cancellation from sensors**; only an official, through the fleet's cancel API |
| Official actions (D8) | manual request, retry | yes, admin only, plus cancel with a reason; a dashboard panel |
| `NO_TRUCK_AVAILABLE` (D12) | not retried, no recommendation refresh | unchanged: an outcome shown to the official; the sender does not call the recommendation endpoint |
| "Still full" (D6) | 10 minute grace | unchanged (`BIN_STILL_FULL_GRACE_SECONDS` 600) |

**Contract questions still open for Luzain** are listed in [SMART_BIN_BACKEND.md](SMART_BIN_BACKEND.md) section 11.12 (lost response then `COLLECTED`, visibility of leftover/assistance children, the free-form `reference`, what an idempotent POST does to another cycle's request; the 0.01 kg lower bound and the priority are resolved). After a collection the bin is re-armed only by an official while the leftover question is open.

Prepared 2026-12-20 by Member 3 for Luzain's Phase 6C review. Based on Luzain's code at `89995ea`
(`backend/app/fleet/routers/dispatch.py`, `deps.py`, `schemas.py`, migrations 003 and 007) and her docs
(`docs/member2/API_CONTRACT.md`, `INTEGRATION_HANDOFF.md`). Where a statement is her contract it says so; everything else is a proposal.

## 1. What already exists (her contract, read from her code)

| Fact | Source |
|---|---|
| `POST /api/dispatch/requests`, header `X-Integration-Key`; key scope `bins` (`FLEET_MEMBER1_KEY`) may create and read only `SMART_BIN` requests | `deps.py` (`SCOPE_SOURCES`), `dispatch.py` (`caller_dep`) |
| An unset key never authenticates (503 `NOT_CONFIGURED`); a wrong key is 401 `INVALID_INTEGRATION_KEY`; two scopes sharing one secret are refused | `deps.py` |
| Body: `source`, `source_id` (1-64), `reference`, `latitude`, `longitude`, `category`, `priority` (LOW/MEDIUM/HIGH), optional `estimated_quantity_kg`, `area`, `address`; unknown fields ignored | `schemas.py` |
| Category must be a waste category; `OVERFLOWING_BIN` default estimate is 120 kg | `constants.py` |
| 201 for a new request, 200 for an existing one; no truck is **HTTP 200** with `status: NO_TRUCK_AVAILABLE`, not an error | `dispatch.py`, contract |
| Idempotency key `(source, source_id)`; the database enforces **one request per bin while its status is not `COLLECTED`** (partial unique index, migration 002/003). After `COLLECTED`, a new POST creates a **new** request (a bin can refill). A `CANCELLED` request is re-opened by a repeat POST | `fleet_create_request`, contract |
| A repeat POST while `OPEN` / `PENDING_APPROVAL` / `NO_TRUCK_AVAILABLE` with a **different** estimate, position, category or priority **updates the request and clears its truck quote** (and advances `recommendation_version`). While `ASSIGNED` / `IN_PROGRESS` it returns the request unchanged | `fleet_create_request`, migration 007 |
| `GET /api/dispatch/requests/{id}` and `GET /api/dispatch/requests?source=SMART_BIN&source_id=...`: status plus `truck_id`, `assignment_status`, `cancelled_at`; a key sees only its own source | `dispatch.py`, 6A additions |
| Statuses: `OPEN, PENDING_APPROVAL, NO_TRUCK_AVAILABLE, ASSIGNED, IN_PROGRESS, COLLECTED, CANCELLED` | contract |
| No push for `SMART_BIN`: Member 1 polls. A push is her open decision D4 | contract section 3 |
| `POST .../cancel`: a key caller is refused with 409 `REQUEST_IN_PROGRESS` once the assignment is `EN_ROUTE` / `ARRIVED` (migration 006) | `dispatch.py` |
| `SMART_BIN` requests are approved from the dashboard (admin JWT) or by the Member 1 key; a body-less approve reserves the truck quoted to the key | contract, `approve_request` |
| Her own callbacks (retry pass every >= 60 s, 8 attempts, 5 s timeout, then parked and visible to staff) are the house pattern for retries | `settings.py`, `callbacks.py` |

## 2. Principles of the proposal

1. **One bin, one active collection request.** Enforced twice: by our own link table (section 8) and by her unique index, which is the final guarantee.
2. **A reading never calls the fleet.** The telemetry handler stores the reading, opens the alert and (at most) writes a link row. The HTTP call to the
   fleet happens afterwards, outside the device's request (the ESP32 waits only 5 s), in a background pass.
3. **Alert and request are different things.** The alert is a sensor condition; the request is a work order. Neither closes the other.
4. **Idempotent by construction.** Every send can be repeated: her API answers the same `request_id`.
5. **Conservative by default.** One automatic request per episode, no auto-approval, no auto-cancel, no repeated dispatch of a bin that is still full.
6. **Disabled until configured.** Empty fleet URL or empty key = nothing is sent, links are not created, exactly like her `COLLECTION_STATUS_URL`.

## 3. Trigger

* **Event:** the bin enters CRITICAL: the moment the `FILL_CRITICAL` alert is **opened** by the existing transition logic (fill >= `critical_percent`, 90 by
  default, with hysteresis back down). Not every reading; not WARNING (75): a warning is a dashboard hint only.
* **Optional debounce (decision D5):** require 2 consecutive critical readings, or the critical state to last N seconds, before creating the link. The
  firmware already takes the median of 5 pings per reading, so a single spike is unlikely.
* **Conditions to create a link:** the bin is active, has registered coordinates (they are required), the feature is configured, no link is open for the bin,
  and the re-arm rule (section 7) allows it.
* **Priority:** `HIGH` for a critical bin. (Her contract suggests "priority by fill level"; since only critical dispatches, it is always `HIGH`.)

## 4. Request

`POST {FLEET_DISPATCH_URL}/api/dispatch/requests`, header `X-Integration-Key: <FLEET_MEMBER1_KEY>` (server-side only; never in the browser, the firmware, logs or the payload), `Content-Type: application/json`:

```json
{
  "source": "SMART_BIN",
  "source_id": "IND-001",
  "reference": "IND-001",
  "latitude": 12.9784,
  "longitude": 77.6408,
  "category": "OVERFLOWING_BIN",
  "priority": "HIGH",
  "estimated_quantity_kg": 3.4,
  "area": "Indiranagar",
  "address": "100 Feet Road, Indiranagar"
}
```

* `source_id` and `reference` are the bin id (3-40 characters, within her 64).
* `estimated_quantity_kg` is the measured weight when the bin has a valid weight (a bin with only a distance sensor omits it and takes her category default of 120 kg,
  which is wrong for a 5-10 kg demo bin: decision D1 asks her lower bound and whether she wants a different default). Her docs say 1-2000; her schema accepts any value above 0.
* The **payload is frozen** in the link row when it is created and every retry sends exactly that body (section 5.3).
* Configuration (all new, none exists yet): `FLEET_DISPATCH_URL` (empty = disabled), `FLEET_MEMBER1_KEY` (the same variable name her code reads), a request timeout (proposed 10 s: her routing may take up to its own 2 s).

## 5. Lifecycle

### 5.1 States of a link (`smart_bin_dispatches.state`)

```
critical transition ──► PENDING_SEND ──(2xx)──► ACTIVE ──(fleet COLLECTED)──► COLLECTED   (closed)
                           │  ▲                    │
                  (retry,  │  │                    ├──(fleet CANCELLED)────► CANCELLED   (closed)
                   backoff)│  │                    │
                           ▼  │                    └──(request vanished / 404)► FAILED   (closed)
                        PENDING_SEND ──(non-retryable error, or attempts exhausted)──► FAILED (closed)
```

`ACTIVE` carries the fleet's own status (`OPEN`, `PENDING_APPROVAL`, `NO_TRUCK_AVAILABLE`, `ASSIGNED`, `IN_PROGRESS`) in `fleet_status` for display only. A link is **open** while `closed_at` is null.

### 5.2 Steps

1. **Create:** inside the telemetry handler, right after the `FILL_CRITICAL` alert opens, insert the link row (`PENDING_SEND`, payload frozen, `alert_id`). A unique-violation means a link is already open: do nothing.
2. **Send:** a background pass (section 5.4) picks rows with `state = PENDING_SEND` and `next_attempt_at <= now()`, sends the stored payload, and on 2xx stores `fleet_request_id` (`DR-...`), `fleet_status` and `state = ACTIVE`.
3. **Adopt:** if her API answers 200 with `is_new: false` (a request already existed, for example one an official created from the dashboard), we adopt it; nothing is created twice.
4. **Sync:** for `ACTIVE` rows the pass calls `GET /api/dispatch/requests/{fleet_request_id}` (by the stored id, **not** by `source_id`, which also returns earlier cycles) and stores `fleet_status`, `truck_id`, `assignment_status`.
5. **Close:** `COLLECTED` closes as `COLLECTED` (`collected_at` set). `CANCELLED` closes as `CANCELLED`. The link is never re-opened; a new episode makes a new link (and, on her side, a new request after `COLLECTED`, or a re-opened one after `CANCELLED`).

### 5.3 Idempotency across retries and restarts

* The link row is **written before** the request is sent, so a restart finds it and continues. There is no in-memory queue to lose.
* If the process dies after her API accepted the POST but before we stored the answer, the row is still `PENDING_SEND`. The next pass re-POSTs the **same** frozen payload; her unique index and `fleet_create_request` return the same `request_id` with 200. Nothing is created twice and nothing is changed (identical body, so no quote reset).
* **Never** resend with a fresh weight or priority while the request is open: her function treats a different estimate, position, category or priority as a change and clears the quote. The frozen payload prevents it.
* Two workers racing: the open-link unique index lets only one create the row; a second send of the same payload is harmless for the reason above.

### 5.4 Retry and failure handling

A background pass, installed the way her callback scheduler is (a lifespan hook that does nothing while the URL is empty), runs at most once per minute per process and handles due rows. Proposed parameters (decision D9; they deliberately mirror her callbacks: 60 s pass, 8 attempts): backoff 30 s, 1, 2, 5, 10, 15 min (capped); 8 attempts, then `FAILED`.

| Outcome | Meaning | Action |
|---|---|---|
| 201 or 200 | accepted (including `NO_TRUCK_AVAILABLE`) | `ACTIVE` |
| timeout, connection error, 5xx, unreadable body | **outcome uncertain** (it may have been created) | retry the **same** payload with backoff; safe, see 5.3 |
| 409 `TRY_AGAIN` / `CONFLICT`, 503 `DATABASE_ERROR`, `DATABASE_UNAVAILABLE`, `MIGRATION_REQUIRED` | fleet busy or not ready | retry with backoff |
| 401 `INVALID_INTEGRATION_KEY`, 503 `NOT_CONFIGURED`, 403 `SOURCE_NOT_ALLOWED` | configuration error | **no retry**: `FAILED`, `last_error_code` set, shown to officials ("collection request not sent: key or setup") |
| 422 (validation, coordinates, category) | our payload is wrong: a bug | **no retry**: `FAILED`, shown to officials |
| poll: 404 `REQUEST_NOT_FOUND` | request is gone | `FAILED`, shown to officials |
| poll: timeout or 5xx | unknown | keep `ACTIVE`, try next pass; show "status unknown, last checked ..." |

A `FAILED` link closes, so the unique open-link index is free: an official can trigger a manual request (decision D8) or the next critical episode creates a new link. An alert stays open and visible in every case: dispatch trouble never hides a critical bin.

### 5.5 Unavailable trucks and insufficient capacity

* **No eligible truck:** her API answers 200 with `status: NO_TRUCK_AVAILABLE` and the reasons. The link is `ACTIVE`, `fleet_status = NO_TRUCK_AVAILABLE`. We do **not** re-POST. The request stays in her queue; her dispatcher sees it; her `POST .../recommendation` refresh is hers to use. The dashboard says "Waiting for a truck".
* **Insufficient capacity:** this is decided at approval (409 `INSUFFICIENT_CAPACITY`, `TRUCK_NOT_ELIGIBLE`), which is not part of creating. In this proposal the Member 1 side **only creates** the request; approval stays with her dispatcher (decision D2). If the team later wants automatic approval with the key, a body-less approve reserves the quoted truck and its 409 answers must be handled; that is a separate decision and is not proposed here.
* Leftover waste a driver cannot fit becomes her own `DRIVER_ASSISTANCE` request; we do not create or track it.

### 5.6 Collection completion synchronisation

Her API does not push `SMART_BIN` status (D4). We poll the stored request id, only for `ACTIVE` links, at most once per pass. When the fleet reports `COLLECTED` the link closes and the dashboard shows "Collected". The sensor's own fall in fill level is **not** treated as proof of collection (it can also mean someone emptied the bin, or a sensor fault); the existing "collections detected" analytic stays a heuristic and is not linked to any request.

## 6. Interaction between alerts and fleet requests

| Event | Alert | Fleet request / link |
|---|---|---|
| Bin reaches 90% | `FILL_CRITICAL` opens | link created, request sent |
| Official resolves the alert manually | resolved (`MANUAL`); not re-raised for the same episode | **unchanged**: the request is not cancelled |
| Fill falls below the clear level (70) | resolves automatically | **unchanged**: the truck may still be on its way; the link closes only on the fleet's `COLLECTED` or `CANCELLED` |
| Truck collects | the fall in fill resolves the alert | fleet `COLLECTED` closes the link |
| Request cancelled in her dashboard | unchanged (the bin may still be full) | link `CANCELLED`; **no automatic re-request** in this episode |
| Bin deactivated | open alerts auto-resolve | an open link is left to her staff; we do not cancel |
| Bin goes offline | `OFFLINE` alert (separate) | unchanged: an offline bin never creates or cancels a request |

The alert card shows the linked request ("Collection requested DR-5001: waiting for approval / truck assigned / on the way / collected / not sent"). Driver and truck personal details are not shown: the key sees none and we store only `truck_id`.

## 7. Repeat cycles and "still full"

* **Episode:** one episode = one transition into CRITICAL that created a link. The next episode needs a new transition.
* **New cycle after emptying:** after `COLLECTED`, her side already allows a new request. Ours creates a new link at the next critical transition, **provided the bin was seen below `clear_percent` (70) at least once since `collected_at`** (a reading in `smart_bin_readings` with fill < clear after that time).
* **Still full after collection (the dangerous case):** a bin that reads critical before and after the truck came has no new transition, so no alert opens and no request is made. Without a guard this would hide a failed collection or a stuck sensor. Proposal: when a link closes `COLLECTED` and the bin is still `CRITICAL` with a reading received more than a grace period after `collected_at` (proposed 10 minutes, D6), set `still_full_at` once and show "collected but still reports full" to officials. **No automatic second request.** An official decides (manual request, D8; or check the sensor).
* **While a request is open:** no new POST, whatever the fill does.
* **After `CANCELLED`:** no automatic re-request for the same episode; an official can request manually. If the bin falls below 70 and later rises again, a new episode starts normally.
* **Bin emptied before the truck arrives:** the request stays open; the official sees the bin is now normal and cancels from her dashboard (or the team may choose auto-cancel, D7; if so, only while the assignment has not started: the key's cancel is refused with 409 `REQUEST_IN_PROGRESS` from `EN_ROUTE`, and that refusal must be treated as final, not retried).

## 8. Proposed migration 009 (original DRAFT, superseded: the real file is `supabase/migrations/009_member1_smart_bin_dispatch.sql`, not applied)

* **Number:** 009, after 008. Order: `001-004, 006, 007, 005, 008, 009`. To be agreed with Luzain (D4b).
* **Depends on:** 008 (`smart_bins`, `smart_bin_alerts`) and 001 (`set_updated_at`). Touches **no** `fleet_*` table and no existing table; nothing reads the fleet's tables (her rule: HTTP only).
* **Backend only:** RLS on, no policies, no grants to `anon` / `authenticated`, `service_role` only (same as 008). Additive and re-runnable.
* **Rollback:** `drop table public.smart_bin_dispatches` (nothing depends on it).
* **Planned tests** (PGlite, like 008): every constraint, the one-open-link index, the closed-state check, privileges with and without automatic grants, a full re-run, the chain order above, and 009 failing cleanly without 008.

```sql
-- DRAFT ONLY. Do not apply. Not part of the migration folder.
create table if not exists public.smart_bin_dispatches (
  id                    uuid primary key default gen_random_uuid(),
  bin_id                uuid not null references public.smart_bins (id) on delete cascade,
  alert_id              uuid references public.smart_bin_alerts (id) on delete set null,
  state                 text not null default 'PENDING_SEND'
                        check (state in ('PENDING_SEND', 'ACTIVE', 'COLLECTED', 'CANCELLED', 'FAILED')),
  payload               jsonb not null,                                   -- frozen request body: every retry sends exactly this
  fleet_request_id      text check (fleet_request_id is null or fleet_request_id ~ '^DR-[0-9]+$'),
  fleet_status          text check (fleet_status is null or fleet_status in
                          ('OPEN', 'PENDING_APPROVAL', 'NO_TRUCK_AVAILABLE', 'ASSIGNED', 'IN_PROGRESS', 'COLLECTED', 'CANCELLED')),
  fleet_truck_id        text,                                             -- e.g. TR-002 (no driver data)
  fleet_assignment_status text,
  attempts              integer not null default 0 check (attempts >= 0),
  next_attempt_at       timestamptz not null default now(),
  last_error_code       text check (last_error_code is null or char_length(last_error_code) <= 60),
  last_http_status      integer,
  last_polled_at        timestamptz,
  collected_at          timestamptz,
  still_full_at         timestamptz,                                      -- "collected but still reports full", set once
  created_at            timestamptz not null default now(),
  updated_at            timestamptz not null default now(),
  closed_at             timestamptz,
  constraint smart_bin_dispatches_closed check ((state in ('COLLECTED', 'CANCELLED', 'FAILED')) = (closed_at is not null)),
  constraint smart_bin_dispatches_active_has_request check (state <> 'ACTIVE' or fleet_request_id is not null),
  constraint smart_bin_dispatches_collected check ((state = 'COLLECTED') = (collected_at is not null))
);
-- one OPEN link per bin: concurrent critical transitions cannot create two
create unique index if not exists smart_bin_dispatches_one_open on public.smart_bin_dispatches (bin_id) where closed_at is null;
-- a fleet request belongs to at most one link
create unique index if not exists smart_bin_dispatches_request_uidx on public.smart_bin_dispatches (fleet_request_id) where fleet_request_id is not null;
create index if not exists smart_bin_dispatches_due_idx on public.smart_bin_dispatches (next_attempt_at) where closed_at is null;
create index if not exists smart_bin_dispatches_bin_idx on public.smart_bin_dispatches (bin_id, created_at desc);
-- trigger set_updated_at, RLS on, revoke from public/anon/authenticated, grant to service_role: as in 008
```

Admin API additions that go with it (also proposals): the alert and bin views gain a `dispatch` object (`state`, `fleet_request_id`, `fleet_status`, `still_full`, `last_error_code`); optional `POST /api/smart-bins/{bin_id}/dispatch` (admin; manual request, D8); optional `POST .../dispatches/{id}/retry` for a `FAILED` link.

## 9. Decisions needed (original list; the answers are in section 0)

| # | Decision | Owner | Default assumed |
|---|---|---|---|
| D1 | Lower bound of `estimated_quantity_kg` (docs: 1-2000; code: > 0), and the default for a bin without a weight | Luzain | send measured weight; omit if none |
| D2 | Who approves a `SMART_BIN` request: her dispatcher, or the Member 1 key automatically | Luzain, Vaishnavi | dispatcher; we only create |
| D3 | Polling (now) or a push (her D4: she would need a URL and key from us) | Luzain | polling |
| D4b | Migration 009 and its number; and that 009 may follow 008 | Luzain | 009 |
| D5 | Trigger: critical (90) only; debounce of 2 readings | Luzain, Vaishnavi | critical only, no debounce |
| D6 | Re-arm rule (must fall below the clear level before the next automatic request) and the 10 minute grace for "still full" | all | as written in section 7 |
| D7 | Automatic cancel when a bin is emptied before the truck starts | Luzain | no |
| D8 | Manual "request collection" and "retry" actions for officials | Vaishnavi, Luzain | yes, admin only |
| D9 | Retry numbers (30 s to 15 min backoff, 8 attempts, 10 s timeout) | Luzain | as written in 5.4 |
| D10 | Where the sender runs (the main API next to the fleet, with an HTTP call to its own base URL as her contract states, versus an in-process call), and the new setting names | Luzain | HTTP, `FLEET_DISPATCH_URL` + `FLEET_MEMBER1_KEY`, empty = off |
| D11 | Priority mapping (only critical dispatches, so always HIGH) | Luzain | HIGH |
| D12 | Whether the sender may call `POST .../recommendation` to refresh a `NO_TRUCK_AVAILABLE` request | Luzain | no |

## 10. Tests to write after the contract is confirmed (none exist)

Create-once per episode; two concurrent critical transitions give one link; restart between send and store; identical payload on retry; each outcome row of 5.4; `NO_TRUCK_AVAILABLE` is not retried; adoption of an existing request; `COLLECTED` closes, then a new episode after falling below the clear level opens a new link; still-full flag and no second request; `CANCELLED` is not re-requested; alert resolution leaves the link alone; feature disabled when URL or key is empty; the key never appears in logs, responses or the dashboard; contract test against `app.fleet` routes in-process (as `test_integration_member2_real_routes.py` does for Member 3); PGlite tests for migration 009. **Hosted verification** afterwards, with Luzain, on a test bin and a test truck, never on real data.
