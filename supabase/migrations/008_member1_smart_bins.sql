-- =====================================================================
-- SmartWaste - Member 1: smart bin registry, sensor telemetry, alerts
-- Migration 008.   NOT APPLIED to any shared Supabase project.
--
-- NUMBERING (coordinate with Luzain before anything is applied): 005 = Member 3 dispatch sync, 006 = Member 2 cancel guard,
-- 007 = Member 2's Phase 6B (007_member2_quote_guard_and_callback_recovery.sql, pushed on feature/truck-dispatch). 008 is the next free
-- number. This file depends ONLY on 001 (public.profiles and public.set_updated_at), so it can be applied before or after 002-007
-- in any order.
--
-- ADDITIVE ONLY: four new tables, their indexes, grants and one trigger. It edits no earlier migration, no existing table
-- and no existing function. Re-runnable (everything is "if not exists" / guarded). All four tables are backend-only: the
-- browser and the device never reach them (no grants to anon / authenticated, RLS on with no policies as a second lock).
--
--   smart_bins            the registry: identity, position, capacity, calibration hints, thresholds, reporting interval,
--                         and the LATEST reading and level state (so lists and the bin lookup need one row, not a scan)
--   smart_bin_devices     per-device credentials. Only a SHA-256 hash of the key is stored, never the key. Revocable.
--   smart_bin_readings    history, one row per accepted reading. De-duplicated on (bin, device time) so a retried POST
--                         cannot count twice.
--   smart_bin_alerts      persistent alerts. At most ONE open alert per bin and type (a partial unique index), resolved
--                         automatically when the condition clears or manually by an official, and never re-opened for the
--                         same episode.
-- =====================================================================

create table if not exists public.smart_bins (
  id                      uuid primary key default gen_random_uuid(),
  bin_id                  text not null unique
                          check (bin_id ~ '^[A-Z0-9][A-Z0-9-]{1,38}[A-Z0-9]$'),      -- 3-40 chars; fits complaints.bin_id (40) and fleet source_id (64)
  label                   text not null check (char_length(label) between 1 and 120),
  area                    text check (area is null or char_length(area) <= 120),
  address                 text check (address is null or char_length(address) <= 300),
  latitude                double precision not null check (latitude between -90 and 90),
  longitude               double precision not null check (longitude between -180 and 180),
  -- capacity
  capacity_kg             numeric(8, 2) check (capacity_kg is null or capacity_kg > 0),    -- usable WASTE capacity of this bin
  rated_kg                numeric(8, 2) check (rated_kg is null or (rated_kg > 0 and rated_kg <= 1000)),  -- load cell rating (5 or 10 for IND-001); the upper bound for a valid weight
  tare_kg                 numeric(8, 2) not null default 0 check (tare_kg >= 0),           -- platform + bin, informational
  -- ultrasonic calibration the SERVER may use when a reading carries only a distance
  empty_distance_cm       numeric(6, 1) check (empty_distance_cm is null or empty_distance_cm between 2 and 400),
  full_distance_cm        numeric(6, 1) check (full_distance_cm is null or full_distance_cm between 2 and 400),
  -- thresholds (hysteresis: a bin returns to NORMAL only below clear_percent)
  warning_percent         smallint not null default 75,
  critical_percent        smallint not null default 90,
  clear_percent           smallint not null default 70,
  -- reporting and offline detection
  report_interval_seconds integer not null default 30 check (report_interval_seconds between 5 and 3600),
  offline_after_seconds   integer not null default 90 check (offline_after_seconds between 15 and 86400),
  is_active               boolean not null default true,
  -- latest state (written by the ingestion path only)
  level_state             text check (level_state is null or level_state in ('NORMAL', 'WARNING', 'CRITICAL')),
  weight_alarm            boolean not null default false,       -- weight at/above 90 % of rated_kg (cleared below 80 %)
  last_reading_at         timestamptz,                          -- effective time of the newest reading (device time when valid, else receipt)
  last_received_at        timestamptz,                          -- when the server last heard from the sensor (drives online/offline)
  last_fill_percent       smallint check (last_fill_percent is null or last_fill_percent between 0 and 100),
  last_weight_kg          numeric(8, 3) check (last_weight_kg is null or last_weight_kg >= 0),
  last_distance_cm        numeric(6, 1),
  created_by              uuid references public.profiles (id) on delete set null,
  created_at              timestamptz not null default now(),
  updated_at              timestamptz not null default now(),
  constraint smart_bins_thresholds check (clear_percent >= 1 and clear_percent < warning_percent
                                          and warning_percent < critical_percent and critical_percent <= 100),
  constraint smart_bins_distances check (empty_distance_cm is null or full_distance_cm is null or empty_distance_cm > full_distance_cm),
  constraint smart_bins_offline_window check (offline_after_seconds >= report_interval_seconds)
);

create table if not exists public.smart_bin_devices (
  id           uuid primary key default gen_random_uuid(),
  bin_id       uuid not null references public.smart_bins (id) on delete cascade,
  key_prefix   text not null check (char_length(key_prefix) between 4 and 16),   -- first characters of the key, so an official can tell keys apart
  key_hash     text not null unique check (key_hash ~ '^[0-9a-f]{64}$'),         -- SHA-256 of the key. The key itself is shown once and never stored
  label        text check (label is null or char_length(label) <= 80),
  status       text not null default 'ACTIVE' check (status in ('ACTIVE', 'REVOKED')),
  created_by   uuid references public.profiles (id) on delete set null,
  created_at   timestamptz not null default now(),
  last_used_at timestamptz,
  revoked_at   timestamptz,
  revoked_by   uuid references public.profiles (id) on delete set null,
  constraint smart_bin_devices_revoked check ((status = 'REVOKED') = (revoked_at is not null))
);

create table if not exists public.smart_bin_readings (
  id                 bigint generated always as identity primary key,
  bin_id             uuid not null references public.smart_bins (id) on delete cascade,
  device_id          uuid references public.smart_bin_devices (id) on delete set null,
  measured_at        timestamptz,                                  -- the device's clock, only when it was valid (null otherwise)
  received_at        timestamptz not null default now(),
  fill_level_percent smallint check (fill_level_percent is null or fill_level_percent between 0 and 100),
  weight_kg          numeric(8, 3) check (weight_kg is null or weight_kg >= 0),
  distance_cm        numeric(6, 1) check (distance_cm is null or distance_cm between 2 and 400),
  constraint smart_bin_readings_has_data check (fill_level_percent is not null or weight_kg is not null or distance_cm is not null)
);

create table if not exists public.smart_bin_alerts (
  id                 uuid primary key default gen_random_uuid(),
  bin_id             uuid not null references public.smart_bins (id) on delete cascade,
  alert_type         text not null check (alert_type in ('FILL_WARNING', 'FILL_CRITICAL', 'OFFLINE', 'WEIGHT_NEAR_RATING')),
  severity           text not null check (severity in ('INFO', 'WARNING', 'CRITICAL')),
  status             text not null default 'OPEN' check (status in ('OPEN', 'RESOLVED')),
  message            text not null check (char_length(message) <= 300),
  fill_level_percent smallint check (fill_level_percent is null or fill_level_percent between 0 and 100),
  weight_kg          numeric(8, 3),
  opened_at          timestamptz not null default now(),
  resolved_at        timestamptz,
  resolved_by        uuid references public.profiles (id) on delete set null,   -- null for an automatic resolution
  resolution         text check (resolution is null or resolution in ('AUTO', 'MANUAL')),
  resolution_note    text check (resolution_note is null or char_length(resolution_note) <= 500),
  constraint smart_bin_alerts_resolution check (
    (status = 'OPEN' and resolved_at is null and resolution is null)
    or (status = 'RESOLVED' and resolved_at is not null and resolution is not null))
);

-- At most one OPEN alert per bin and type: concurrent readings cannot create duplicates.
create unique index if not exists smart_bin_alerts_one_open on public.smart_bin_alerts (bin_id, alert_type) where status = 'OPEN';
create index if not exists smart_bin_alerts_status_idx on public.smart_bin_alerts (status, opened_at desc);
create index if not exists smart_bin_alerts_bin_idx on public.smart_bin_alerts (bin_id, opened_at desc);
-- A retried POST (same device timestamp) is the same reading.
create unique index if not exists smart_bin_readings_dedupe on public.smart_bin_readings (bin_id, measured_at) where measured_at is not null;
create index if not exists smart_bin_readings_history_idx on public.smart_bin_readings (bin_id, received_at desc);
create index if not exists smart_bin_devices_bin_idx on public.smart_bin_devices (bin_id);

drop trigger if exists smart_bins_set_updated_at on public.smart_bins;
create trigger smart_bins_set_updated_at before update on public.smart_bins
  for each row execute function public.set_updated_at();

-- ---------------------------------------------------------------------
-- Privileges: backend only (service role). Row Level Security is on with NO policies as a second lock.
-- Explicit grants because the project may or may not hand out default privileges (see 001).
-- ---------------------------------------------------------------------
do $$
declare t text;
begin
  foreach t in array array['smart_bins', 'smart_bin_devices', 'smart_bin_readings', 'smart_bin_alerts']
  loop
    execute format('alter table public.%I enable row level security', t);
    execute format('revoke all on table public.%I from public, anon, authenticated', t);
    execute format('grant select, insert, update, delete on table public.%I to service_role', t);
  end loop;
end $$;

revoke all on sequence public.smart_bin_readings_id_seq from public, anon, authenticated;
grant usage, select on sequence public.smart_bin_readings_id_seq to service_role;
