-- =====================================================================
-- SmartWaste - Member 1: SMART_BIN "follow-up open" hold and official quantity attribution
-- Migration 011.   NOT APPLIED to any shared Supabase project.
--
-- NUMBER 011, NOT 010: 010 is reserved for Luzain's (Member 2) fleet migration, which is still being written. This file does not
-- depend on it and it does not depend on this file. Rename it if the team prefers another number; nothing else refers to the number.
--
-- CHAIN ORDER: ... -> 008 -> 009 -> 011. It depends ONLY on 009 (public.smart_bin_collection_cycles, public.smart_bin_cycle_guard,
-- public.profiles through 009). It reads and writes nothing of Member 2's tables.
--
-- ADDITIVE ONLY. It edits no earlier migration file. It adds six nullable-or-defaulted columns to public.smart_bin_collection_cycles,
-- one check constraint, and replaces ONE function (public.smart_bin_cycle_guard, 009) by the same function plus two more frozen
-- columns. Re-runnable: every statement is "if not exists" / "create or replace" / guarded.
--
-- WHAT IT IS FOR
--   1. FOLLOW_UP_OPEN (provisional fleet contract, see docs/SMART_BIN_BACKEND.md 11.13): the fleet answers HTTP 409 FOLLOW_UP_OPEN to the
--      create call of a NEW collection cycle while an earlier collection of the same bin still has an open descendant request. The
--      sender holds that cycle as PENDING_SEND (never FAILED) and re-asks later. The three follow_up_* columns record WHEN the hold
--      started, HOW MANY times the fleet said so, and (derived from last_attempt_at / fleet_request_id) when it ended. They are kept after
--      the cycle is sent, as audit history. The hold itself is still the existing state PENDING_SEND with last_error_code =
--      'FLEET_FOLLOW_UP_OPEN' and next_attempt_at: it is in the database, so it survives a restart of any backend process.
--   2. An official may type a MEASURED quantity when no valid sensor weight exists. estimate_source already allows 'OFFICIAL' (009);
--      these columns record WHO entered it, WHEN, and an optional note, and the guard freezes them once the payload is frozen.
-- =====================================================================

alter table public.smart_bin_collection_cycles
  add column if not exists follow_up_blocked_since timestamptz,     -- start of the current/last FOLLOW_UP_OPEN hold
  add column if not exists follow_up_checks        integer not null default 0 check (follow_up_checks >= 0),   -- times the fleet answered FOLLOW_UP_OPEN
  add column if not exists estimate_entered_by     uuid references public.profiles (id) on delete set null,   -- the official who typed the measured quantity
  add column if not exists estimate_entered_at     timestamptz,
  add column if not exists estimate_note           text check (estimate_note is null or char_length(estimate_note) <= 200);

do $$
begin
  -- a quantity typed by an official always says when it was typed (the person may later be deleted, the moment stays)
  if not exists (select 1 from pg_constraint where conname = 'smart_bin_cycles_official_quantity_attributed'
                 and conrelid = 'public.smart_bin_collection_cycles'::regclass) then
    alter table public.smart_bin_collection_cycles add constraint smart_bin_cycles_official_quantity_attributed check (
      coalesce(estimate_source = 'OFFICIAL', false) = (estimate_entered_at is not null)
      and (estimate_entered_by is null or coalesce(estimate_source = 'OFFICIAL', false))
      and (estimate_note is null or coalesce(estimate_source = 'OFFICIAL', false)));
  end if;
  if not exists (select 1 from pg_constraint where conname = 'smart_bin_cycles_follow_up_pair'
                 and conrelid = 'public.smart_bin_collection_cycles'::regclass) then
    alter table public.smart_bin_collection_cycles add constraint smart_bin_cycles_follow_up_pair check (
      (follow_up_checks = 0) = (follow_up_blocked_since is null));
  end if;
end $$;

-- The 009 guard, unchanged, plus: once a payload is frozen, who entered the quantity, when and why are frozen with it.
-- (estimate_entered_by is NOT frozen: deleting a profile sets it to null through the foreign key, which is an UPDATE this trigger sees.)
create or replace function public.smart_bin_cycle_guard() returns trigger
language plpgsql security invoker set search_path = public as $$
begin
  if new.bin_id is distinct from old.bin_id or new.cycle_no is distinct from old.cycle_no
     or new.cycle_key is distinct from old.cycle_key or new.triggered_at is distinct from old.triggered_at then
    raise exception 'a collection cycle keeps its bin, number and key' using errcode = 'check_violation';
  end if;
  if old.payload is not null and (new.payload is distinct from old.payload
     or new.payload_frozen_at is distinct from old.payload_frozen_at or new.estimated_kg is distinct from old.estimated_kg
     or new.estimate_source is distinct from old.estimate_source or new.estimate_entered_at is distinct from old.estimate_entered_at
     or new.estimate_note is distinct from old.estimate_note) then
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

revoke all on function public.smart_bin_cycle_guard() from public, anon, authenticated;
