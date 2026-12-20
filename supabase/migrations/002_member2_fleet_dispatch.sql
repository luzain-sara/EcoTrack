-- =====================================================================
-- SmartWaste — Member 2: Fleet, GPS tracking, capacity-aware dispatch
-- Migration 002.  REQUIRES migration 001 (Member 3) to be applied first:
-- it uses public.profiles and public.set_updated_at().
--
-- Phase 1 scope: tables, constraints, indexes, RLS, grants and the
-- invariant checker. The mutating functions (approve / transition / cancel /
-- complete ...) arrive in Phase 2 and will be added to THIS file or to 003.
--
-- Design notes (docs/member2/ARCHITECTURE.md §6, REVIEW_FINDINGS.md):
--  * All weights are numeric(9,2) kilograms.
--  * All timestamps are timestamptz (stored as UTC instants).
--  * No foreign keys to Member 3's complaints or Member 1's bins: they are
--    identified only by the external text id (source_id).
--  * The browser never touches fleet_* tables: RLS is on with NO policies,
--    and all privileges are revoked from anon/authenticated. Only the
--    backend (service_role) reads and writes.
--  * Re-runnable: every statement is guarded (IF NOT EXISTS / DROP IF EXISTS).
-- =====================================================================

-- ---------------------------------------------------------------------
-- 0. Public id sequence for requests (DR-5001 ...). NEVER reset: Member 3
--    stores these ids on their complaints.  Seed data uses ids below 5001.
-- ---------------------------------------------------------------------
create sequence if not exists public.fleet_request_seq start 5001;

-- ---------------------------------------------------------------------
-- 1. TRUCKS
-- ---------------------------------------------------------------------
create table if not exists public.fleet_trucks (
  id               uuid primary key default gen_random_uuid(),
  truck_code       text not null unique check (truck_code ~ '^[A-Z0-9-]{2,20}$'),   -- external id, e.g. TR-001
  registration     text not null unique check (char_length(registration) between 3 and 20),
  max_capacity_kg  numeric(9,2) not null check (max_capacity_kg > 0),
  current_load_kg  numeric(9,2) not null default 0 check (current_load_kg >= 0),
  reserved_kg      numeric(9,2) not null default 0 check (reserved_kg >= 0),
  status           text not null default 'ACTIVE'
                     check (status in ('ACTIVE', 'UNAVAILABLE', 'OFFLINE', 'MAINTENANCE')),
  waste_types      text[] not null default array['GENERAL']
                     check (cardinality(waste_types) > 0 and waste_types <@ array['GENERAL', 'HAZARDOUS']),
  home_area        text,
  driver_id        uuid references public.profiles (id) on delete set null,
  last_lat         double precision check (last_lat between -90 and 90),
  last_lon         double precision check (last_lon between -180 and 180),
  last_gps_at      timestamptz,
  last_gps_source  text check (last_gps_source in ('SIMULATOR', 'DRIVER_PHONE', 'API')),
  created_at       timestamptz not null default now(),
  updated_at       timestamptz not null default now(),

  -- THE capacity invariant: nothing, in any code path, may break this.
  constraint fleet_trucks_capacity_invariant
    check (current_load_kg + reserved_kg <= max_capacity_kg),
  -- a position is either fully present or fully absent
  constraint fleet_trucks_gps_complete
    check ((last_lat is null) = (last_lon is null) and (last_lat is null) = (last_gps_at is null))
);

-- one driver drives at most one truck (BR-19)
create unique index if not exists fleet_trucks_driver_uidx
  on public.fleet_trucks (driver_id) where driver_id is not null;
create index if not exists fleet_trucks_status_idx on public.fleet_trucks (status);

create or replace trigger fleet_trucks_updated_at
  before update on public.fleet_trucks
  for each row execute function public.set_updated_at();

-- ---------------------------------------------------------------------
-- 2. GPS HISTORY
--    recorded_at is clamped to received_at by the writer (BR-18); the CHECK
--    makes a future-dated row impossible.
-- ---------------------------------------------------------------------
create table if not exists public.fleet_truck_locations (
  id           bigint generated always as identity primary key,
  truck_id     uuid not null references public.fleet_trucks (id) on delete cascade,
  lat          double precision not null check (lat between -90 and 90),
  lon          double precision not null check (lon between -180 and 180),
  recorded_at  timestamptz not null,
  received_at  timestamptz not null default now(),
  source       text not null check (source in ('SIMULATOR', 'DRIVER_PHONE', 'API')),
  constraint fleet_truck_locations_not_future check (recorded_at <= received_at)
);
create index if not exists fleet_truck_locations_track_idx
  on public.fleet_truck_locations (truck_id, recorded_at desc);

-- ---------------------------------------------------------------------
-- 3. COLLECTION REQUESTS
--    Serious-incident categories are NOT allowed here (enforced by CHECK).
-- ---------------------------------------------------------------------
create table if not exists public.fleet_collection_requests (
  id                    uuid primary key default gen_random_uuid(),
  public_id             text not null unique
                          default ('DR-' || nextval('public.fleet_request_seq')),   -- id shared with other modules
  source_type           text not null
                          check (source_type in ('SMART_BIN', 'CITIZEN_COMPLAINT', 'DRIVER_ASSISTANCE')),
  source_id             text not null check (char_length(source_id) between 1 and 64),
  reference             text check (char_length(reference) <= 64),
  lat                   double precision not null check (lat between -90 and 90),
  lon                   double precision not null check (lon between -180 and 180),
  area                  text,
  address               text,
  category              text not null check (category in (
                          'OVERFLOWING_BIN', 'UNCOLLECTED_GARBAGE', 'MISSED_COLLECTION',
                          'ILLEGAL_DUMPING', 'ROAD_DUMPING', 'HAZARDOUS_WASTE', 'OTHER')),
  priority              text not null default 'MEDIUM' check (priority in ('LOW', 'MEDIUM', 'HIGH')),
  estimated_kg          numeric(9,2) not null check (estimated_kg > 0),
  estimated_kg_source   text not null default 'PROVIDED'
                          check (estimated_kg_source in ('PROVIDED', 'CATEGORY_DEFAULT', 'DRIVER')),
  status                text not null default 'OPEN' check (status in (
                          'OPEN', 'PENDING_APPROVAL', 'NO_TRUCK_AVAILABLE', 'ASSIGNED',
                          'IN_PROGRESS', 'COLLECTED', 'CANCELLED')),
  parent_request_id     uuid references public.fleet_collection_requests (id) on delete set null,
  recommended_truck_id  uuid references public.fleet_trucks (id) on delete set null,
  quoted_truck_id       uuid references public.fleet_trucks (id) on delete set null,   -- truck last returned to a key caller (BR-16)
  recommendation_version integer not null default 0 check (recommendation_version >= 0),
  recommendation        jsonb,                 -- ranked + rejected snapshot
  recommended_at        timestamptz,
  callback_pending      text check (callback_pending in ('IN_PROGRESS', 'COLLECTED')),
  callback_attempts     integer not null default 0 check (callback_attempts >= 0),
  created_at            timestamptz not null default now(),
  updated_at            timestamptz not null default now(),
  constraint fleet_requests_not_own_parent check (parent_request_id is null or parent_request_id <> id)
);

-- Idempotency (BR-07): one live request per external source id. A COLLECTED
-- request frees the id, so a smart bin can fill and be collected again.
-- Any ON CONFLICT must repeat this predicate:
--   ON CONFLICT (source_type, source_id) WHERE status <> 'COLLECTED'
create unique index if not exists fleet_requests_source_uidx
  on public.fleet_collection_requests (source_type, source_id)
  where status <> 'COLLECTED';
create index if not exists fleet_requests_status_idx on public.fleet_collection_requests (status, created_at desc);
create index if not exists fleet_requests_parent_idx on public.fleet_collection_requests (parent_request_id);
create index if not exists fleet_requests_callback_idx
  on public.fleet_collection_requests (callback_pending) where callback_pending is not null;

create or replace trigger fleet_requests_updated_at
  before update on public.fleet_collection_requests
  for each row execute function public.set_updated_at();

-- ---------------------------------------------------------------------
-- 4. ASSIGNMENTS (a reservation of truck capacity for one request)
-- ---------------------------------------------------------------------
create table if not exists public.fleet_assignments (
  id                        uuid primary key default gen_random_uuid(),
  request_id                uuid not null references public.fleet_collection_requests (id) on delete restrict,
  truck_id                  uuid not null references public.fleet_trucks (id) on delete restrict,
  status                    text not null default 'ASSIGNED' check (status in (
                              'ASSIGNED', 'ACCEPTED', 'EN_ROUTE', 'ARRIVED',
                              'COMPLETED', 'CANCELLED', 'DECLINED')),
  reserved_kg               numeric(9,2) not null check (reserved_kg > 0),   -- frozen at approval
  actual_kg                 numeric(9,2) check (actual_kg >= 0),
  leftover_kg               numeric(9,2) check (leftover_kg >= 0),
  approved_by_kind          text not null check (approved_by_kind in ('USER', 'INTEGRATION')),
  approved_by               uuid references public.profiles (id) on delete set null,
  asserted_by               text,              -- caller-asserted identity when approved via an integration key
  supersedes_assignment_id  uuid references public.fleet_assignments (id) on delete set null,
  assigned_at               timestamptz not null default now(),
  accepted_at               timestamptz,
  en_route_at               timestamptz,
  arrived_at                timestamptz,
  completed_at              timestamptz,
  cancelled_at              timestamptz,
  cancel_reason             text,
  created_at                timestamptz not null default now(),
  updated_at                timestamptz not null default now(),
  constraint fleet_assignments_completed_has_actual
    check (status <> 'COMPLETED' or (actual_kg is not null and completed_at is not null))
);

-- at most ONE active assignment per request (backstop for concurrent approvals)
create unique index if not exists fleet_assignments_one_active_uidx
  on public.fleet_assignments (request_id)
  where status in ('ASSIGNED', 'ACCEPTED', 'EN_ROUTE', 'ARRIVED');
create index if not exists fleet_assignments_truck_idx on public.fleet_assignments (truck_id, status);

create or replace trigger fleet_assignments_updated_at
  before update on public.fleet_assignments
  for each row execute function public.set_updated_at();

-- ---------------------------------------------------------------------
-- 5. DRIVER ASSISTANCE REQUESTS
--    driver_id is nullable (set null if the profile is removed); the API
--    always fills it from the authenticated driver.
-- ---------------------------------------------------------------------
create table if not exists public.fleet_assistance_requests (
  id                    uuid primary key default gen_random_uuid(),
  assignment_id         uuid not null references public.fleet_assignments (id) on delete cascade,
  driver_id             uuid references public.profiles (id) on delete set null,
  kind                  text not null check (kind in ('EXTRA_WASTE', 'TRUCK_FULL', 'BREAKDOWN', 'OTHER')),
  estimated_extra_kg    numeric(9,2) check (estimated_extra_kg > 0),
  note                  text check (char_length(note) <= 500),
  status                text not null default 'OPEN' check (status in ('OPEN', 'ACTIONED', 'DISMISSED')),
  spawned_request_id    uuid references public.fleet_collection_requests (id) on delete set null,
  created_at            timestamptz not null default now(),
  constraint fleet_assistance_extra_needs_kg
    check (kind not in ('EXTRA_WASTE', 'TRUCK_FULL') or estimated_extra_kg is not null)
);
create index if not exists fleet_assistance_status_idx on public.fleet_assistance_requests (status, created_at desc);

-- ---------------------------------------------------------------------
-- 6. INVARIANT CHECKER (REVIEW_FINDINGS #25)
--    Returns one row per violation; an empty result means consistent.
--    Tests call it after every operation; an admin may call it via the API.
-- ---------------------------------------------------------------------
drop function if exists public.fleet_check_invariants();
create function public.fleet_check_invariants()
returns table (truck_code text, problem text, expected_kg numeric, actual_kg numeric)
language sql
security invoker
set search_path = public
as $$
  with active as (
    select truck_id, sum(reserved_kg) as kg
    from public.fleet_assignments
    where status in ('ASSIGNED', 'ACCEPTED', 'EN_ROUTE', 'ARRIVED')
    group by truck_id
  )
  select t.truck_code, 'RESERVED_KG_MISMATCH'::text, coalesce(a.kg, 0)::numeric, t.reserved_kg::numeric
  from public.fleet_trucks t left join active a on a.truck_id = t.id
  where t.reserved_kg <> coalesce(a.kg, 0)
  union all
  select t.truck_code, 'LOAD_PLUS_RESERVED_EXCEEDS_MAX'::text, t.max_capacity_kg::numeric,
         (t.current_load_kg + t.reserved_kg)::numeric
  from public.fleet_trucks t
  where t.current_load_kg + t.reserved_kg > t.max_capacity_kg
  union all
  select r.public_id, 'MULTIPLE_ACTIVE_ASSIGNMENTS'::text, 1::numeric, count(*)::numeric
  from public.fleet_assignments s join public.fleet_collection_requests r on r.id = s.request_id
  where s.status in ('ASSIGNED', 'ACCEPTED', 'EN_ROUTE', 'ARRIVED')
  group by r.public_id having count(*) > 1;
$$;

-- ---------------------------------------------------------------------
-- 7. SECURITY: RLS on, NO policies, all browser privileges revoked.
--    Postgres grants EXECUTE on new functions to PUBLIC by default, so the
--    function is revoked explicitly (exact signature) and granted to the
--    backend only. Explicit grants are needed because 001's grants do not
--    cover objects created later.
-- ---------------------------------------------------------------------
alter table public.fleet_trucks              enable row level security;
alter table public.fleet_truck_locations     enable row level security;
alter table public.fleet_collection_requests enable row level security;
alter table public.fleet_assignments         enable row level security;
alter table public.fleet_assistance_requests enable row level security;

revoke all on table
  public.fleet_trucks, public.fleet_truck_locations, public.fleet_collection_requests,
  public.fleet_assignments, public.fleet_assistance_requests
  from public, anon, authenticated;
revoke all on sequence public.fleet_request_seq from public, anon, authenticated;

grant select, insert, update, delete on table
  public.fleet_trucks, public.fleet_truck_locations, public.fleet_collection_requests,
  public.fleet_assignments, public.fleet_assistance_requests
  to service_role;
grant usage, select on all sequences in schema public to service_role;

revoke all on function public.fleet_check_invariants() from public, anon, authenticated;
grant execute on function public.fleet_check_invariants() to service_role;

-- PostgREST caches the schema: after applying this by hand in the Supabase
-- SQL Editor, reload it or new tables/functions answer 404 / PGRST202.
notify pgrst, 'reload schema';
