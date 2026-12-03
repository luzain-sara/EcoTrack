-- =====================================================================
-- SmartWaste / EcoTrack — Member 3 schema
-- Citizen portal, complaints, serious incidents, notifications, audit log
--
-- Run once in: Supabase Dashboard -> SQL Editor -> New query -> Run
--
-- Security model:
--   * The React app talks to Supabase ONLY for login/registration (anon key).
--   * All data reads/writes go through the FastAPI backend, which verifies the
--     user's JWT, checks their role, and uses the service-role key.
--   * RLS is still enabled on every table as defence-in-depth: if anyone queries
--     Supabase directly with a user token (e.g. Member 1's dashboard or Realtime),
--     they only see rows they are allowed to see. No client-side writes are allowed.
-- =====================================================================

-- ---------------------------------------------------------------------
-- 0. Shared helper: keep updated_at current
-- ---------------------------------------------------------------------
create or replace function public.set_updated_at()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
  new.updated_at = now();
  return new;
end;
$$;

-- ---------------------------------------------------------------------
-- 1. PROFILES  (the "users" table — shared by all three modules)
--    Named "profiles" to avoid confusion with Supabase's built-in auth.users.
--    Passwords are NEVER stored here; Supabase Auth handles them.
-- ---------------------------------------------------------------------
create table if not exists public.profiles (
  id                  uuid primary key references auth.users (id) on delete cascade,
  full_name           text not null default '',
  phone               text,
  ward                text,                         -- BBMP ward / area name
  role                text not null default 'citizen'
                        check (role in ('citizen', 'admin', 'driver')),
  is_incident_officer boolean not null default false, -- admin allowed to see serious incidents
  created_at          timestamptz not null default now(),
  updated_at          timestamptz not null default now()
);

create index if not exists profiles_role_idx on public.profiles (role);

create or replace trigger profiles_updated_at
  before update on public.profiles
  for each row execute function public.set_updated_at();

-- Every new sign-up automatically gets a CITIZEN profile.
-- The role is never taken from sign-up data, so nobody can register as admin.
create or replace function public.handle_new_user()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  insert into public.profiles (id, full_name, phone)
  values (
    new.id,
    coalesce(new.raw_user_meta_data ->> 'full_name', ''),
    new.raw_user_meta_data ->> 'phone'
  );
  return new;
end;
$$;

drop trigger if exists on_auth_user_created on auth.users;
create or replace trigger on_auth_user_created
  after insert on auth.users
  for each row execute function public.handle_new_user();

-- Role helpers used inside RLS policies.
-- SECURITY DEFINER avoids infinite recursion when a policy on profiles reads profiles.
create or replace function public.is_admin()
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  select exists (
    select 1 from public.profiles
    where id = (select auth.uid()) and role = 'admin'
  );
$$;

create or replace function public.is_incident_officer()
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  select exists (
    select 1 from public.profiles
    where id = (select auth.uid()) and role = 'admin' and is_incident_officer
  );
$$;

-- ---------------------------------------------------------------------
-- 2. COMPLAINTS
-- ---------------------------------------------------------------------
create sequence if not exists public.complaint_tracking_seq start 1001;

create table if not exists public.complaints (
  id                  uuid primary key default gen_random_uuid(),
  tracking_id         text not null unique
                        default ('BLR-CMP-' || nextval('public.complaint_tracking_seq')),
  citizen_id          uuid not null references public.profiles (id) on delete cascade,
  category            text not null check (category in (
                        'OVERFLOWING_BIN', 'ROAD_DUMPING', 'MISSED_COLLECTION',
                        'ILLEGAL_DUMPING', 'HAZARDOUS_WASTE', 'OTHER')),
  description         text not null check (char_length(description) between 10 and 2000),
  address             text not null,
  area                text,                                 -- ward / locality for filtering
  latitude            double precision not null check (latitude between -90 and 90),
  longitude           double precision not null check (longitude between -180 and 180),
  status              text not null default 'SUBMITTED' check (status in (
                        'SUBMITTED', 'UNDER_REVIEW', 'VERIFIED', 'ASSIGNED',
                        'IN_PROGRESS', 'RESOLVED', 'REJECTED', 'DUPLICATE')),
  priority            text not null default 'MEDIUM' check (priority in ('LOW', 'MEDIUM', 'HIGH')),
  bin_id              text,          -- optional link to Member 1's smart bin
  duplicate_of        uuid references public.complaints (id) on delete set null,
  rejection_reason    text,
  -- Dispatch integration with Member 2
  dispatch_request_id text,          -- id returned by Member 2's dispatch API
  assigned_truck_id   text,
  assigned_truck_info jsonb,         -- snapshot: registration, driver, ETA, ...
  assigned_at         timestamptz,
  -- Resolution
  resolution_notes    text,
  resolved_at         timestamptz,
  created_at          timestamptz not null default now(),
  updated_at          timestamptz not null default now()
);

create index if not exists complaints_citizen_idx   on public.complaints (citizen_id, created_at desc);
create index if not exists complaints_status_idx    on public.complaints (status);
create index if not exists complaints_category_idx  on public.complaints (category);
create index if not exists complaints_area_idx      on public.complaints (area);
create index if not exists complaints_created_idx   on public.complaints (created_at desc);

create or replace trigger complaints_updated_at
  before update on public.complaints
  for each row execute function public.set_updated_at();

-- ---------------------------------------------------------------------
-- 3. COMPLAINT IMAGES  (files live in the private "complaint-images" bucket)
-- ---------------------------------------------------------------------
create table if not exists public.complaint_images (
  id           uuid primary key default gen_random_uuid(),
  complaint_id uuid not null references public.complaints (id) on delete cascade,
  storage_path text not null,           -- path inside the bucket, NOT a public URL
  uploaded_by  uuid references public.profiles (id) on delete set null,
  created_at   timestamptz not null default now()
);

create index if not exists complaint_images_complaint_idx on public.complaint_images (complaint_id);

-- ---------------------------------------------------------------------
-- 4. COMPLAINT HISTORY  (status changes + notes; internal notes hidden from citizens)
-- ---------------------------------------------------------------------
create table if not exists public.complaint_history (
  id           bigint generated always as identity primary key,
  complaint_id uuid not null references public.complaints (id) on delete cascade,
  event_type   text not null default 'STATUS_CHANGE' check (event_type in ('STATUS_CHANGE', 'NOTE')),
  old_status   text,
  new_status   text,
  note         text,
  is_internal  boolean not null default false,   -- true = visible to BBMP staff only
  changed_by   uuid references public.profiles (id) on delete set null,
  created_at   timestamptz not null default now()
);

create index if not exists complaint_history_complaint_idx
  on public.complaint_history (complaint_id, created_at);

-- ---------------------------------------------------------------------
-- 5. SERIOUS INCIDENTS  (restricted — never shown publicly or sent to trucks)
-- ---------------------------------------------------------------------
create sequence if not exists public.incident_tracking_seq start 101;

create table if not exists public.incidents (
  id               uuid primary key default gen_random_uuid(),
  tracking_id      text not null unique
                     default ('BLR-INC-' || nextval('public.incident_tracking_seq')),
  reporter_id      uuid not null references public.profiles (id) on delete cascade,
  category         text not null check (category in (
                     'SUSPICIOUS_OBJECT', 'POSSIBLE_HUMAN_REMAINS', 'BIOMEDICAL_WASTE',
                     'CHEMICAL_HAZARD', 'OTHER')),
  description      text not null check (char_length(description) between 10 and 2000),
  address          text not null,
  area             text,
  latitude         double precision not null check (latitude between -90 and 90),
  longitude        double precision not null check (longitude between -180 and 180),
  immediate_danger boolean not null default false,
  evidence_path    text,               -- path in the private "incident-evidence" bucket
  status           text not null default 'SUBMITTED' check (status in (
                     'SUBMITTED', 'UNDER_REVIEW', 'REFERRED', 'CLOSED', 'REJECTED')),
  created_at       timestamptz not null default now(),
  updated_at       timestamptz not null default now()
);

create index if not exists incidents_reporter_idx on public.incidents (reporter_id, created_at desc);
create index if not exists incidents_status_idx   on public.incidents (status);

create or replace trigger incidents_updated_at
  before update on public.incidents
  for each row execute function public.set_updated_at();

-- Incident status history (added table: the reporter can see public entries)
create table if not exists public.incident_history (
  id          bigint generated always as identity primary key,
  incident_id uuid not null references public.incidents (id) on delete cascade,
  old_status  text,
  new_status  text,
  note        text,
  is_internal boolean not null default true,
  changed_by  uuid references public.profiles (id) on delete set null,
  created_at  timestamptz not null default now()
);

create index if not exists incident_history_incident_idx
  on public.incident_history (incident_id, created_at);

-- ---------------------------------------------------------------------
-- 6. POLICE REFERRALS  (SIMULATED — prototype only, not an official police system)
-- ---------------------------------------------------------------------
create sequence if not exists public.referral_seq start 1;

create table if not exists public.police_referrals (
  id               uuid primary key default gen_random_uuid(),
  incident_id      uuid not null unique references public.incidents (id) on delete cascade,
  reference_number text not null unique
                     default ('SIM-REF-' || to_char(now(), 'YYYY') || '-' ||
                              lpad(nextval('public.referral_seq')::text, 4, '0')),
  police_station   text not null,
  summary          text not null,
  status           text not null default 'INITIATED'
                     check (status in ('INITIATED', 'ACKNOWLEDGED', 'CLOSED')),
  is_simulated     boolean not null default true check (is_simulated = true),
  referred_by      uuid references public.profiles (id) on delete set null,
  created_at       timestamptz not null default now()
);

-- ---------------------------------------------------------------------
-- 7. NOTIFICATIONS
-- ---------------------------------------------------------------------
create table if not exists public.notifications (
  id         uuid primary key default gen_random_uuid(),
  user_id    uuid not null references public.profiles (id) on delete cascade,
  title      text not null,
  message    text not null,
  link       text,                    -- e.g. /complaints/<uuid>
  is_read    boolean not null default false,
  created_at timestamptz not null default now()
);

create index if not exists notifications_user_idx
  on public.notifications (user_id, is_read, created_at desc);

-- ---------------------------------------------------------------------
-- 8. AUDIT LOGS  (append-only record of sensitive admin actions)
-- ---------------------------------------------------------------------
create table if not exists public.audit_logs (
  id          bigint generated always as identity primary key,
  actor_id    uuid references public.profiles (id) on delete set null,
  action      text not null,          -- e.g. COMPLAINT_VERIFIED, INCIDENT_VIEWED, REFERRAL_CREATED
  entity_type text not null,          -- 'complaint' | 'incident' | 'referral' | 'profile'
  entity_id   text,
  details     jsonb not null default '{}'::jsonb,
  created_at  timestamptz not null default now()
);

create index if not exists audit_logs_entity_idx on public.audit_logs (entity_type, entity_id);
create index if not exists audit_logs_created_idx on public.audit_logs (created_at desc);

-- =====================================================================
-- ROW LEVEL SECURITY
-- Only SELECT policies are defined. With RLS on and no INSERT/UPDATE/DELETE
-- policies, browsers cannot modify data directly — all writes go through
-- FastAPI (service role bypasses RLS).
-- =====================================================================
alter table public.profiles          enable row level security;
alter table public.complaints        enable row level security;
alter table public.complaint_images  enable row level security;
alter table public.complaint_history enable row level security;
alter table public.incidents         enable row level security;
alter table public.incident_history  enable row level security;
alter table public.police_referrals  enable row level security;
alter table public.notifications     enable row level security;
alter table public.audit_logs        enable row level security;

-- profiles: own row, or any row for admins
create policy "profiles: read own or admin" on public.profiles
  for select to authenticated
  using (id = (select auth.uid()) or (select public.is_admin()));

-- complaints: citizen sees own; admins see all
create policy "complaints: read own or admin" on public.complaints
  for select to authenticated
  using (citizen_id = (select auth.uid()) or (select public.is_admin()));

create policy "complaint_images: read own or admin" on public.complaint_images
  for select to authenticated
  using (
    (select public.is_admin())
    or exists (select 1 from public.complaints c
               where c.id = complaint_id and c.citizen_id = (select auth.uid()))
  );

-- history: citizens see only non-internal entries of their own complaints
create policy "complaint_history: read own public or admin" on public.complaint_history
  for select to authenticated
  using (
    (select public.is_admin())
    or (not is_internal and exists (select 1 from public.complaints c
               where c.id = complaint_id and c.citizen_id = (select auth.uid())))
  );

-- incidents: reporter sees own; ONLY incident officers (not every admin) see all
create policy "incidents: read own or incident officer" on public.incidents
  for select to authenticated
  using (reporter_id = (select auth.uid()) or (select public.is_incident_officer()));

create policy "incident_history: read own public or officer" on public.incident_history
  for select to authenticated
  using (
    (select public.is_incident_officer())
    or (not is_internal and exists (select 1 from public.incidents i
               where i.id = incident_id and i.reporter_id = (select auth.uid())))
  );

create policy "police_referrals: officers only" on public.police_referrals
  for select to authenticated
  using ((select public.is_incident_officer()));

create policy "notifications: read own" on public.notifications
  for select to authenticated
  using (user_id = (select auth.uid()));

create policy "audit_logs: admins only" on public.audit_logs
  for select to authenticated
  using ((select public.is_admin()));

-- =====================================================================
-- STORAGE — private buckets. No storage policies are created, so only the
-- backend (service role) can upload/read. Images are shown via short-lived signed URLs.
-- =====================================================================
insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values
  ('complaint-images',  'complaint-images',  false, 5242880, array['image/jpeg', 'image/png', 'image/webp']),
  ('incident-evidence', 'incident-evidence', false, 5242880, array['image/jpeg', 'image/png', 'image/webp'])
on conflict (id) do nothing;

-- =====================================================================
-- REALTIME — lets the frontend receive new notifications / complaint updates live.
-- (RLS above still applies to Realtime subscribers.)
-- =====================================================================
alter publication supabase_realtime add table public.notifications;
alter publication supabase_realtime add table public.complaints;

-- =====================================================================
-- After running: promote your test accounts (run separately, edit the emails):
--
--   update public.profiles set role = 'admin', is_incident_officer = true
--   where id = (select id from auth.users where email = 'officer@example.com');
--
--   update public.profiles set role = 'driver'
--   where id = (select id from auth.users where email = 'driver@example.com');
-- =====================================================================
