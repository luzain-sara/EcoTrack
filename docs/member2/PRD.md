# Member 2 — Fleet, GPS & Dispatch: Product Requirements (PRD)

Status: **Phase 0 draft, awaiting approval** · Branch: `feature/truck-dispatch` · Date: 2026-12-19
Legend used across these documents: **[VERIFIED]** = read directly from the repository; **[PROPOSED]** = a design decision made here, not yet built or agreed with teammates.

> EcoTrack / SmartWaste is an academic mini-project prototype. It is not affiliated with BBMP or any
> municipal body, and nothing here claims real fleet or municipal integration.

## 1. Product overview
Member 2's module lets municipal staff see the garbage-truck fleet on a map, choose a truck for a
collection job that **actually has room for the waste**, approve that choice, and follow the job until
a driver reports it collected. Drivers get a phone-friendly portal for their tasks. Other modules reach
the module only through documented HTTP contracts, so it works with simulated data until their
modules (and hardware) are ready.

## 2. Problem statement
Bins fill, citizens report overflow, and drivers find more waste than expected. Without capacity
awareness, a nearby truck may be sent that cannot carry the load; staff then re-plan by phone with no
record. The module must make the *remaining* capacity (not just distance) the first filter, explain its
choices in plain language, and keep an auditable trail.

## 3. Objectives and success criteria
| # | Objective | Measurable success criterion |
|---|---|---|
| O1 | Never over-commit a truck | No code path (including two simultaneous approvals) leaves `load + reserved > max`; enforced by a database CHECK; sequential/constraint tests automated; true parallel race verified manually and reported as such |
| O2 | Explainable recommendation | Every candidate and every rejected truck carries human-readable reasons; no-truck outcome is explicit |
| O3 | End-to-end scenario works | The primary scenario (section 11) passes as an automated test and by manual demo, with seeded data |
| O4 | Integrable | Member 3's existing dispatch contract works unchanged against the real module; Member 1 can create/read requests with mocks |
| O5 | Safe by role | A driver cannot read or act on another driver's task; serious incidents never enter dispatch |
| O6 | Demonstrable in the 36 h window | P0 complete and tested by hour ~18 of focused work; P1 only if P0 gate is green |

## 4. Personas
- **Municipal dispatcher / ward officer** (`admin` role) — monitors fleet, approves dispatch, handles exceptions. Desktop.
- **Truck driver** (`driver` role) — works from a phone in a cab; wants three taps per task step, clear navigation link, a way to say "too much waste here".
- **Member 1's dashboard / smart-bin service** — machine client creating requests (`source: SMART_BIN`) and reading status.
- **Member 3's complaint service** — machine client; already written and expects a specific contract **[VERIFIED]** (see API_CONTRACT.md).
- **Evaluator / demo audience** — needs a reproducible seeded scenario and a visible audit trail.

## 5. User stories
- US-01 As a dispatcher I can see all trucks on a map with load bars and GPS freshness so I know who is usable.
- US-02 As a dispatcher I can view a pending collection request with ranked trucks and reasons, and see why trucks were rejected.
- US-03 As a dispatcher I can approve a recommendation (or pick another listed candidate) and the truck's capacity is reserved immediately.
- US-04 As a dispatcher I can cancel an assignment and the reserved capacity is released and the request can be re-dispatched.
- US-05 As a driver I see my truck, my tasks, and each task's weight estimate and location.
- US-06 As a driver I can accept/decline, mark en-route, arrived, and complete with the actual weight.
- US-07 As a driver I can report "extra waste here / truck full / breakdown" and staff get a pre-ranked additional-collection suggestion.
- US-08 As a driver I can open turn-by-turn navigation in my phone's map app.
- US-09 As a dispatcher I can mark a truck maintenance/offline and be told which active tasks are affected.
- US-10 As Member 1 / Member 3 I can create a collection request idempotently and poll its status using stable external ids.
- US-11 As an evaluator I can reset to the demo dataset and replay the scenario.

## 6. Functional requirements (traceable to the brief)
FR-01…FR-10 are as defined in the project brief; the module-specific refinements are:

| FR | Refinement in this design |
|---|---|
| FR-01 Fleet | Stored `status`: `ACTIVE, UNAVAILABLE, OFFLINE, MAINTENANCE`. Collection-related state (`IDLE, EN_ROUTE, AT_SITE`) is **derived** from assignments, never stored, so it cannot drift. |
| FR-02 GPS | Last-known position on the truck row + history table. Freshness `FRESH / STALE / NO_FIX` computed from device timestamp. Out-of-order updates are ignored safely (`accepted:false`), not errors. |
| FR-03 Requests | Sources `SMART_BIN`, `CITIZEN_COMPLAINT`, `DRIVER_ASSISTANCE`. Unique `(source_type, source_id)`. Serious-incident categories rejected with `422`. |
| FR-04 Recommendation | Hard filters first (section 8, BR-05), then deterministic ranking (BR-06). A refresh recomputes but never reserves. |
| FR-05 Reservation | Done inside Postgres functions (one transaction per call), see ARCHITECTURE.md §8. |
| FR-06 Reassignment | "Additional collection" = a **new** linked request; existing assignments are untouched. Cancel-and-redispatch (e.g. breakdown) is explicit, approved and audited. |
| FR-07 Driver portal | Mobile-first React pages; polling; navigation via map-app deep link in P0 (route polyline = P1). |
| FR-08 Dashboard | Single polled `overview` call powers map, fleet list, request queue, assignment progress and history. |
| FR-09 Routing | `RoutingService` with Haversine ×road-factor default; OSRM optional (P1); all-or-nothing method per ranking. |
| FR-10 Integration | Contracts frozen to Member 3's existing code; additive changes only. |

## 7. Non-functional requirements
Modular package with explicit ownership; typed (Pydantic) request/response models; consistent error body
`{"detail": "...", "code": "..."}`; environment-based config, no secrets in git; role-based authorization;
all capacity changes transactional; deterministic ranking (same inputs → same output, ties broken by
truck code); all timestamps stored and returned as UTC ISO-8601 with `Z`; structured (key=value) logs for
approvals, transitions, callback failures; reproducible migration + seed; unit + critical integration tests;
responsive, keyboard-accessible UI with loading/empty/error states; graceful degradation when routing fails.

## 8. Business rules
- **BR-01 Capacity.** `available = max − current_load − reserved`. Invariant `0 ≤ load, 0 ≤ reserved, load + reserved ≤ max` is a DB CHECK.
- **BR-02** A recommendation never changes capacity.
- **BR-03** Only an approval reserves capacity, atomically. At most one *active* assignment per request.
- **BR-04 GPS freshness.** `FRESH` if device timestamp age ≤ `GPS_STALE_AFTER_SECONDS` (default 120 s) **[PROPOSED]**; else `STALE`; never reported → `NO_FIX`. Updates with timestamp older than the stored one are ignored; timestamps more than 60 s in the future are rejected (`422`).
- **BR-05 Eligibility (hard filters, all must pass):**
  E1 truck `status = ACTIVE` · E2 GPS `FRESH` · E3 `available ≥ required_kg` · E4 active assignments `< MAX_ACTIVE_ASSIGNMENTS` (default 3) · E5 waste-type compatible (`HAZARDOUS_WASTE` category needs a truck flagged `HAZARDOUS`; others need `GENERAL`) · E6 truck has an assigned driver whose profile role is `driver` · E7 truck has no active assignment for this same request. *(E4, E5 are my reading of the brief's "incompatible assignments" — **flagged assumption A3**.)*
- **BR-06 Ranking** (lower score is better): `score = eta_minutes + workload_penalty + tight_fit_penalty`; `workload_penalty = active_assignments × W(priority)` with `W = 1.5 (HIGH) / 3 (MEDIUM) / 6 (LOW)`; `tight_fit_penalty = 2` if `available_after < 10 % of max`; ties → lower `truck_code`. Scores rounded to 2 dp before comparison. Travel time dominates by design (a truck 5 min closer beats one with 150 kg more headroom). Worked example in ARCHITECTURE.md §10.
- **BR-07 Requests.** `(source_type, source_id)` is unique among requests that are not `COLLECTED`; a repeat POST returns the existing request (same `request_id`) and recomputes the recommendation only while status is `OPEN / PENDING_APPROVAL / NO_TRUCK_AVAILABLE` (in `ASSIGNED / IN_PROGRESS` it just returns current state). A `CANCELLED` request is re-opened by a repeat POST. After `COLLECTED`: `CITIZEN_COMPLAINT` → `409`; `SMART_BIN` → a **new** request (a bin can fill again). Serious-incident categories (`SUSPICIOUS_OBJECT, POSSIBLE_HUMAN_REMAINS, BIOMEDICAL_WASTE, CHEMICAL_HAZARD`) are never accepted. `HAZARDOUS_WASTE` is a normal category (restricted by E5).
- **BR-08 Weight estimate.** Caller-supplied `estimated_quantity_kg` if present, else a per-category default (OVERFLOWING_BIN 120, UNCOLLECTED_GARBAGE 150, MISSED_COLLECTION 200, ILLEGAL_DUMPING 250, ROAD_DUMPING 200, HAZARDOUS_WASTE 100, OTHER 100 kg) **[PROPOSED]**; the source of the number is stored and shown.
- **BR-09 Completion.** On completion the full reservation is released and `actual_kg` is added to `current_load`, provided the invariant still holds (accounting for the truck's other reservations). Otherwise `409 LOAD_EXCEEDS_CAPACITY`: the driver enters what physically fits plus `leftover_kg`; leftover > 0 automatically opens an additional-collection request (a driver cannot "overfill" the system).
- **BR-10 Cancellation/decline** releases the reservation exactly once; terminal states (`COMPLETED, CANCELLED, DECLINED`) are immutable.
- **BR-11 Additional collection** never modifies or cancels existing assignments and always needs staff approval.
- **BR-12 Driver scope.** A driver sees only assignments of the truck whose `driver_id` is their profile id; others return `404`. Drivers never receive citizen personal data or incident data.
- **BR-13 Unload.** Authorized staff/driver (own truck) can record unloading at a depot (`load → lower value`), audited; load can never be set so the invariant breaks.
- **BR-15 First approval of a complaint-sourced request** must arrive through the source's key (Member 3's flow) so their complaint becomes `ASSIGNED`; admin-JWT approval of a `CITIZEN_COMPLAINT` request is allowed only for **re-approval** after an earlier assignment was cancelled/declined (`403 APPROVAL_VIA_SOURCE_REQUIRED` otherwise). Enforced server-side.
- **BR-16 Quoted truck.** A recommendation returned to a key caller is recorded as `quoted_truck_id` + `recommendation_version`; a body-less approve reserves exactly that truck or fails `409`. Dashboard refreshes never change it. The system never substitutes a truck silently.
- **BR-17 Completion notification.** The `COLLECTED` callback for a request is deferred while any leftover child request (BR-09) is open; sent when the chain is collected. Callback `notes` are templated, never raw driver text.
  - *Phase 2.5 amendment:* a **cancelled** leftover/extra-waste child counts as uncollected. It permanently blocks the `COLLECTED` callback for its complaint (no false resolution); staff close such a complaint manually on Member 3's side.
- **BR-18 GPS time.** Freshness uses `least(recorded_at, received_at)`; stored `recorded_at` is clamped to `received_at`.
- **BR-19 Driver↔truck** is one-to-one (unique), the profile must have role `driver`, and it cannot change while the truck has active assignments.
- **BR-14** Taking a truck out of `ACTIVE` while it has active assignments requires explicit `cancel_assignments=true`; those assignments are cancelled, reservations released, requests re-opened, all audited.

## 9. Scope
**P0 (must ship):** fleet CRUD/read, simulated GPS + heartbeat, capacity tracking, collection requests, capacity-aware recommendation with reasons, approval with atomic reservation, cancel/decline/complete, additional collection from driver assistance, driver task lifecycle, fleet map + dashboard, integration APIs, automated critical tests, seed/reset.
**P1 (only after P0 gate is green):** OSRM road routing, smartphone GPS (permission-based), basic fleet analytics, visual polish.
**P2 / not planned:** see section 14.

## 10. Acceptance criteria
| ID | Criterion | Verified by |
|---|---|---|
| AC-01 | Seeded request (Indiranagar, 180 kg): TR-001 rejected (`INSUFFICIENT_CAPACITY`, 50 < 180); ranking = TR-002, TR-003; recommended TR-002; capacity unchanged after recommendation | pytest + PGlite |
| AC-02 | Approval reserves 180 kg on TR-002 (reserved 100 → 280, available 200 → 20) and creates exactly one `ASSIGNED` assignment, in one transaction | PGlite test |
| AC-03 | Second approval of the same request returns the same assignment (replay) or `409 ALREADY_ASSIGNED`; reserved never doubles | PGlite test |
| AC-04 | Two requests competing for the last capacity: exactly one approval succeeds; the other gets `409 INSUFFICIENT_CAPACITY`; CHECK constraint never violated | sequential test + constraint test; real parallel check in manual QA |
| AC-05 | Cancel releases reservation; repeating cancel does not release twice | PGlite test |
| AC-06 | Completion converts reservation to load; actual ≠ estimate handled per BR-09 | PGlite test |
| AC-07 | Stale-GPS, MAINTENANCE, OFFLINE, no-driver trucks are excluded with specific reasons; all-excluded → `recommended_truck: null`, HTTP 200 | pytest |
| AC-08 | Duplicate POST returns the same `request_id`, creates one row | pytest |
| AC-09 | Serious-incident category → `422`; `HAZARDOUS_WASTE` accepted | pytest |
| AC-10 | Driver B requesting driver A's assignment gets `404`; non-driver on driver routes gets `403` | pytest |
| AC-11 | Routing timeout/failure → Haversine used for **all** candidates, response flags `routing_method: STRAIGHT_LINE_ESTIMATE` and a fallback reason | pytest |
| AC-12 | Out-of-order GPS ignored; invalid coordinates `422`; future timestamp `422` | pytest |
| AC-13 | Member 3's `HttpDispatchClient` flow (recommend → approve → collection-status callback) works against the real module with Member 3's unchanged code | integration test in Phase 6 |
| AC-14 | Dashboard and driver pages render loading / empty / error / data states | frontend tests |

## 11. Primary scenario and demo dataset (fictional)
Coordinates are approximate fictional positions near the named Bengaluru localities; they are not surveyed locations.

| Truck | Area | lat, lon | Max | Load | Reserved | Available | Seed assignment |
|---|---|---|---|---|---|---|---|
| TR-001 | Indiranagar | 12.9719, 77.6412 | 500 | 450 | 0 | 50 | none (its bin job is already collected; the 450 kg includes it) |
| TR-002 | Ulsoor | 12.9805, 77.6340 | 500 | 200 | 100 | 200 | 1 `ASSIGNED` job of 100 kg elsewhere in Ulsoor |
| TR-003 | Domlur | 12.9609, 77.6387 | 500 | 100 | 50 | 350 | 1 `ASSIGNED` job of 50 kg elsewhere in Domlur |

Request: 12.9784, 77.6408 (Indiranagar), 180 kg, priority MEDIUM. Expected: TR-001 rejected; TR-002 rank 1; TR-003 alternative.
*Modelling note:* the brief fixes TR-001's reserved capacity at 0, so its original bin job is modelled as already collected rather than as an open reservation.
*GPS note:* because freshness expires after 120 s, the seed/reset tool and the simulator send a heartbeat for every truck; a "freeze GPS" switch exists to demonstrate the stale scenario.

Additional scenarios (each is an automated test): S2 all trucks full → no-truck outcome; S3 stale GPS; S4 maintenance truck; S5 duplicate request; S6 concurrent approvals; S7 cancellation + release; S8 completion (estimate ≠ actual); S9 routing service down; S10 unauthorized driver access; S11 serious incident submitted as waste; S12 driver assistance → additional collection approved on another truck.

## 12. Assumptions
- A1 Member 3's branch `origin/rach-m3` is the integration baseline; its dispatch contract is the one to honour **[VERIFIED in code]**.
- A2 One FastAPI application and one Supabase project are shared by all members (Member 3's `main.py` says "Each member adds their routers here") **[VERIFIED]**; the shared Supabase project does not exist yet **[VERIFIED: MEMBER3_PLAN.md]**.
- A3 "Incompatible assignments" is interpreted as the active-assignment cap and waste-type compatibility.
- A4 One driver per truck at a time; shifts are out of scope.
- A5 Per-category weight defaults (BR-08) are acceptable until Member 1/3 send real estimates.
- A6 Polling (5 s dashboard, 10 s driver) is sufficient; no realtime infrastructure.
- A7 Supabase Auth, `profiles.role` (`admin`/`driver`) and `audit_logs` from Member 3's migration 001 are reused, not duplicated.

## 12a. Required changes from teammates (found in QA review; see REVIEW_FINDINGS.md)
M3-R1 on approve failure, clear the stored truck / allow re-recommend and show my `detail` (otherwise a complaint can get stuck) · M3-R2 send `{"truck_id": assigned_truck_id}` on approve (recommended) · M3-R3 call `…/cancel` when rejecting/duplicating a dispatched complaint · C6 decide how Member 3 represents a cancelled in-progress dispatch.

## 13. Risks (summary; detail in ARCHITECTURE.md §13)
Transaction support via supabase-py (mitigated by SQL functions); contract drift with Member 3 (frozen, additive-only); status-sync conflict for approvals made outside Member 3's UI; Member 1 not started; no shared Supabase project yet; GPS-freshness expiry breaking live demos; rule duplication between SQL and Python eligibility checks; 36 h schedule.

## 14. Explicitly out of scope
Machine learning; multi-vehicle route optimisation; real municipal fleet/BBMP integration; physical hardware; police integration; any independent authentication system; native mobile apps; Redis/Celery/Kafka/microservices/Kubernetes; shift scheduling; payroll/fuel/maintenance management; photo evidence upload (Member 3 owns media); deployment automation beyond reusing Member 3's Render/Vercel plan.
