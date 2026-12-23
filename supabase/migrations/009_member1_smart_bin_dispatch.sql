-- =====================================================================
-- SmartWaste - Member 1: SMART_BIN collection cycles and dispatch hand-off to Member 2's fleet service
-- Migration 009.   NOT APPLIED to any shared Supabase project.
--
-- CHAIN ORDER (agreed with Luzain): 001-004 -> 006 -> 007 -> 005 -> 008 -> 009.
-- This file depends ONLY on 001 (public.profiles, public.set_updated_at) and 008 (public.smart_bins). It reads and writes nothing
-- of Member 2's tables: the fleet request lives in Member 2's service and is reached only through its API.
--
-- ADDITIVE ONLY. It does not edit migrations 001-008. It adds six columns to public.smart_bins (all with defaults, so no existing
-- row or query changes), one new table, its indexes, one guard trigger and the same backend-only privileges as 008.
-- Re-runnable: every statement is "if not exists" / guarded.
--
-- WHY A TABLE AND NOT MORE COLUMNS ON smart_bins: one bin has MANY collection cycles over its life. Each cycle is one hand-off
-- to the fleet service, with its own frozen payload, retry state and fleet identity. smart_bins keeps only the LATEST sensor
-- state (008); a cycle is the durable record that outlives a restart and is shared by every backend worker.
--
-- CONCURRENCY (reviewed, no plpgsql "claim" function is needed):
--   * ONE open cycle per bin is enforced by the unique index smart_bin_cycles_one_open (bin_id) WHERE closed_at IS NULL. Two
--     telemetry requests that both decide "threshold reached" race on that index; exactly one INSERT succeeds, the other gets
--     23505 and adopts the winner's cycle. No in-process lock is involved.
--   * Cycle numbers are unique per bin (smart_bin_cycles_no_uidx); a collision is retried by the application.
--   * Work is claimed with a single-statement compare-and-set UPDATE (claim_token / claim_until). In PostgreSQL READ COMMITTED the
--     WHERE clause is re-evaluated after the row lock is granted, so of N workers that read the same token exactly one UPDATE
--     matches. Every later write of a claimed cycle is conditional on the claim token as well.
--   * The guard trigger makes the lifecycle the DATABASE's rule, not just the application's: a frozen payload cannot change, a
--     fleet request id cannot be replaced, and a closed cycle cannot be re-opened, whichever process writes.
-- =====================================================================

-- ---------------------------------------------------------------------
-- 1. Per-bin collection thresholds and per-signal freshness (latest-state columns, written by ingestion only)
-- ---------------------------------------------------------------------
alter table public.smart_bins
  add column if not exists collect_fill_percent   smallint not null default 90,
  add column if not exists collect_weight_percent smallint not null default 90,
  add column if not exists rearm_fill_percent     smallint not null default 70,
  add column if not exists rearm_weight_percent   smallint not null default 70,
  add column if not exists last_weight_at         timestamptz,      -- effective time of the newest reading that CARRIED a weight
  add column if not exists last_fill_at           timestamptz;      -- ... that carried a fill level (reported or from a distance)

do $$
begin
  if not exists (select 1 from pg_constraint where conname = 'smart_bins_collection_thresholds'
                 and conrelid = 'public.smart_bins'::regclass) then
    alter table public.smart_bins add constraint smart_bins_collection_thresholds check (
      collect_fill_percent between 2 and 100 and collect_weight_percent between 2 and 100
      and rearm_fill_percent between 1 and 99 and rearm_weight_percent between 1 and 99
      and rearm_fill_percent < collect_fill_percent and rearm_weight_percent < collect_weight_percent);
  end if;
end $$;

-- ---------------------------------------------------------------------
-- 2. Collection cycles
-- ---------------------------------------------------------------------
create table if not exists public.smart_bin_collection_cycles (
  id                  uuid primary key default gen_random_uuid(),
  bin_id              uuid not null references public.smart_bins (id) on delete restrict,   -- history is kept; a bin with cycles cannot be deleted
  cycle_no            integer not null check (cycle_no > 0),
  cycle_key           text not null unique check (char_length(cycle_key) between 3 and 64),  -- '<BIN_ID>-C<cycle_no>': sent as the fleet "reference"
  state               text not null check (state in ('AWAITING_WEIGHT', 'PENDING_SEND', 'ACTIVE', 'COLLECTED', 'CANCELLED', 'FAILED')),
  trigger_source      text not null check (trigger_source in ('WEIGHT', 'FILL', 'WEIGHT_AND_FILL', 'MANUAL')),
  triggered_at        timestamptz not null default now(),
  trigger_weight_kg      numeric(8, 3) check (trigger_weight_kg is null or trigger_weight_kg >= 0),
  trigger_weight_percent numeric(7, 2),
  trigger_fill_percent   smallint check (trigger_fill_percent is null or trigger_fill_percent between 0 and 100),

  -- the quantity and the frozen request. NET waste weight only; never a capacity, a default or a guess.
  estimated_kg        numeric(9, 2) check (estimated_kg is null or (estimated_kg >= 0.01 and estimated_kg <= 2000)),   -- fleet: gt 0, le 2000, stored numeric(9,2)
  estimate_source     text check (estimate_source is null or estimate_source in ('SENSOR_NET_WEIGHT', 'OFFICIAL')),
  payload             jsonb check (payload is null or jsonb_typeof(payload) = 'object'),
  payload_frozen_at   timestamptz,

  -- sending (durable retry)
  attempts            integer not null default 0 check (attempts >= 0),
  next_attempt_at     timestamptz,
  last_attempt_at     timestamptz,
  send_uncertain      boolean not null default false,     -- a POST may have reached the fleet without its answer reaching us
  claim_token         uuid,
  claim_until         timestamptz,
  last_error_code     text check (last_error_code is null or char_length(last_error_code) <= 60),
  last_error_message  text check (last_error_message is null or char_length(last_error_message) <= 300),
  last_http_status    smallint,

  -- the fleet's side (read by polling Member 2's GET endpoints)
  fleet_request_id    text check (fleet_request_id is null or fleet_request_id ~ '^DR-[0-9]+$'),
  fleet_status        text check (fleet_status is null or fleet_status in
                        ('OPEN', 'PENDING_APPROVAL', 'NO_TRUCK_AVAILABLE', 'ASSIGNED', 'IN_PROGRESS', 'COLLECTED', 'CANCELLED')),
  fleet_truck_id      text check (fleet_truck_id is null or char_length(fleet_truck_id) <= 32),
  fleet_assignment_status text check (fleet_assignment_status is null or fleet_assignment_status in
                        ('ASSIGNED', 'ACCEPTED', 'EN_ROUTE', 'ARRIVED', 'COMPLETED', 'CANCELLED', 'DECLINED')),
  truck_changes       integer not null default 0 check (truck_changes >= 0),   -- reassignments seen
  last_polled_at      timestamptz,
  next_poll_at        timestamptz,
  poll_failures       integer not null default 0 check (poll_failures >= 0),

  -- an official's cancellation, through Member 2's cancel API only
  cancel_state        text not null default 'NONE' check (cancel_state in ('NONE', 'REFUSED', 'UNCERTAIN', 'DONE')),
  cancel_reason       text check (cancel_reason is null or char_length(cancel_reason) <= 200),
  cancel_requested_by uuid references public.profiles (id) on delete set null,
  cancel_requested_at timestamptz,
  cancel_error_code   text check (cancel_error_code is null or char_length(cancel_error_code) <= 60),

  -- closing and re-arming
  collected_at        timestamptz,
  cancelled_at        timestamptz,
  closed_at           timestamptz,
  rearmed_at          timestamptz,                         -- the bin was seen below its re-arm thresholds after this cycle closed
  still_full_at       timestamptz,                         -- collected, yet a fresh valid reading is again at/over the threshold
  created_at          timestamptz not null default now(),
  updated_at          timestamptz not null default now(),

  constraint smart_bin_cycles_closed_matches_state check (
    (closed_at is null) = (state in ('AWAITING_WEIGHT', 'PENDING_SEND', 'ACTIVE', 'FAILED'))),
  constraint smart_bin_cycles_payload_frozen check ((payload is null) = (payload_frozen_at is null)),
  constraint smart_bin_cycles_payload_needed check (payload is not null or state in ('AWAITING_WEIGHT', 'CANCELLED')),
  constraint smart_bin_cycles_estimate_matches_payload check ((estimated_kg is null) = (payload is null)),
  constraint smart_bin_cycles_fleet_id_needed check (fleet_request_id is not null or state not in ('ACTIVE', 'COLLECTED')),
  constraint smart_bin_cycles_send_due check (state <> 'PENDING_SEND' or next_attempt_at is not null),
  constraint smart_bin_cycles_claim_pair check ((claim_token is null) = (claim_until is null)),
  constraint smart_bin_cycles_collected check ((state = 'COLLECTED') = (collected_at is not null)),
  constraint smart_bin_cycles_cancelled check ((state = 'CANCELLED') = (cancelled_at is not null)),
  constraint smart_bin_cycles_rearm_after_close check (rearmed_at is null or closed_at is not null),
  constraint smart_bin_cycles_still_full_after_collect check (still_full_at is null or state = 'COLLECTED')
);

-- ONE open cycle per bin (the concurrency guarantee), and a unique number per bin.
create unique index if not exists smart_bin_cycles_one_open on public.smart_bin_collection_cycles (bin_id) where closed_at is null;
create unique index if not exists smart_bin_cycles_no_uidx on public.smart_bin_collection_cycles (bin_id, cycle_no);
-- A fleet request belongs to exactly one cycle.
create unique index if not exists smart_bin_cycles_fleet_uidx on public.smart_bin_collection_cycles (fleet_request_id) where fleet_request_id is not null;
-- Work queues: what is due to be sent, what is due to be polled.
create index if not exists smart_bin_cycles_send_idx on public.smart_bin_collection_cycles (next_attempt_at) where state = 'PENDING_SEND';
create index if not exists smart_bin_cycles_poll_idx on public.smart_bin_collection_cycles (next_poll_at) where state = 'ACTIVE';
create index if not exists smart_bin_cycles_state_idx on public.smart_bin_collection_cycles (state, triggered_at desc);
create index if not exists smart_bin_cycles_bin_hist_idx on public.smart_bin_collection_cycles (bin_id, cycle_no desc);

-- ---------------------------------------------------------------------
-- 3. Guard trigger: the lifecycle as the database's rule
--    AWAITING_WEIGHT -> PENDING_SEND | CANCELLED
--    PENDING_SEND    -> PENDING_SEND | ACTIVE | FAILED | CANCELLED
--    FAILED          -> PENDING_SEND (an official retries) | CANCELLED
--    ACTIVE          -> ACTIVE | COLLECTED | CANCELLED
--    COLLECTED / CANCELLED are final (only rearmed_at, still_full_at and bookkeeping columns may still be written).
-- ---------------------------------------------------------------------
create or replace function public.smart_bin_cycle_guard() returns trigger
language plpgsql security invoker set search_path = public as $$
begin
  if new.bin_id is distinct from old.bin_id or new.cycle_no is distinct from old.cycle_no
     or new.cycle_key is distinct from old.cycle_key or new.triggered_at is distinct from old.triggered_at then
    raise exception 'a collection cycle keeps its bin, number and key' using errcode = 'check_violation';
  end if;
  if old.payload is not null and (new.payload is distinct from old.payload
     or new.payload_frozen_at is distinct from old.payload_frozen_at or new.estimated_kg is distinct from old.estimated_kg) then
    raise exception 'the request payload of a cycle is frozen once set' using errcode = 'check_violation';
  end if;
  if old.fleet_request_id is not null and new.fleet_request_id is distinct from old.fleet_request_id then
    raise exception 'a cycle keeps its fleet request id' using errcode = 'check_violation';
  end if;
  if new.state is distinct from old.state and not (
       (old.state = 'AWAITING_WEIGHT' and new.state in ('PENDING_SEND', 'CANCELLED'))
    or (old.state = 'PENDING_SEND'    and new.state in ('ACTIVE', 'FAILED', 'CANCELLED'))
    or (old.state = 'FAILED'          and new.state in ('PENDING_SEND', 'CANCELLED'))
    or (old.state = 'ACTIVE'          and new.state in ('COLLECTED', 'CANCELLED'))) then
    raise exception 'a collection cycle cannot go from % to %', old.state, new.state using errcode = 'check_violation';
  end if;
  if old.closed_at is not null and (new.closed_at is distinct from old.closed_at or new.collected_at is distinct from old.collected_at
     or new.cancelled_at is distinct from old.cancelled_at) then
    raise exception 'a closed collection cycle cannot be changed' using errcode = 'check_violation';
  end if;
  return new;
end $$;

drop trigger if exists smart_bin_cycles_guard on public.smart_bin_collection_cycles;
create trigger smart_bin_cycles_guard before update on public.smart_bin_collection_cycles
  for each row execute function public.smart_bin_cycle_guard();

drop trigger if exists smart_bin_cycles_set_updated_at on public.smart_bin_collection_cycles;
create trigger smart_bin_cycles_set_updated_at before update on public.smart_bin_collection_cycles
  for each row execute function public.set_updated_at();

-- ---------------------------------------------------------------------
-- 4. Privileges: backend only (service role), RLS on with no policies as a second lock, like 008.
--    The fleet key, the payload and the retry state never reach a browser or a device.
-- ---------------------------------------------------------------------
alter table public.smart_bin_collection_cycles enable row level security;
revoke all on table public.smart_bin_collection_cycles from public, anon, authenticated;
grant select, insert, update, delete on table public.smart_bin_collection_cycles to service_role;
revoke all on function public.smart_bin_cycle_guard() from public, anon, authenticated;
