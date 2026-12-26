-- =====================================================================
-- SmartWaste - Member 1: SMART_BIN "follow-up open" hold and official quantity attribution
-- Migration 011.   NOT APPLIED to any shared Supabase project.
--
-- NUMBER 011: 010 is Luzain's (Member 2) finalized fleet migration (smart-bin request identity). This file does not depend on it and it
-- does not depend on this file; they touch different tables and functions. CHAIN ORDER: 001-004 -> 006 -> 007 -> 005 -> 008 -> 009 -> 010 -> 011.
-- Rename it if the team prefers another number; nothing else refers to the number.
--
-- DEPENDS ONLY on 009 (public.smart_bin_collection_cycles, public.smart_bin_cycle_guard, public.profiles through 009). It reads and writes
-- nothing of Member 2's tables.
--
-- ADDITIVE ONLY. It edits no earlier migration file. It adds nullable-or-defaulted columns to public.smart_bin_collection_cycles, a few
-- check constraints that every EXISTING 009-era row already satisfies, one insert trigger, and replaces ONE function
-- (public.smart_bin_cycle_guard, 009) by the same function plus the frozen attribution columns. It never updates, deletes or rewrites a row.
-- Re-runnable: every statement is "if not exists" / "create or replace" / guarded.
--
-- COMPATIBILITY WITH DATA WRITTEN BEFORE THIS MIGRATION (the reason this file was corrected before it was ever applied):
--   The 009-era backend could store estimate_source = 'OFFICIAL' (a quantity typed by an official) WITHOUT recording who or when, because
--   those columns did not exist. The first draft of this file added "OFFICIAL <=> estimate_entered_at is not null" as a table constraint.
--   Adding a CHECK constraint validates every existing row, so on a database that already held such a row the whole migration would have
--   failed, and a NOT VALID constraint would not have helped (it is still enforced on every later UPDATE of that row: the poller's next
--   write would have been refused). The rule is therefore split:
--     * a table constraint that holds for ALL rows, old and new: attribution columns are only ever set on an OFFICIAL row;
--     * "a NEW official quantity must be attributed" is enforced for NEW data only, by an insert trigger and by the guard function when a
--       row GAINS the OFFICIAL source. A legacy OFFICIAL row stays exactly as it is (no backfill, no invented author) and is simply
--       shown without an author; the guard keeps its attribution frozen once its payload is set.
--   Read-only preflight (run it before applying; nothing here changes it):
--     select count(*) from public.smart_bin_collection_cycles where estimate_source = 'OFFICIAL';
--
-- WHAT IT IS FOR
--   1. FOLLOW_UP_OPEN (finalized fleet contract, migration 010): the fleet answers HTTP 409 FOLLOW_UP_OPEN to the create call of a NEW
--      collection cycle. Its extra.reason OPEN_FOLLOW_UP means an earlier collection of the bin still has an open descendant request: the
--      sender holds that cycle as PENDING_SEND (never FAILED) and re-asks later. (CHAIN_TOO_DEEP / CHAIN_MALFORMED park the cycle FAILED,
--      which needs no column.) follow_up_blocked_since / follow_up_checks / follow_up_open_count record WHEN the hold started, HOW MANY times
--      the fleet said so and how many open follow-ups it named. They are kept after the cycle is sent, as audit history. The hold itself is
--      the existing state PENDING_SEND with last_error_code = 'FLEET_FOLLOW_UP_OPEN' and next_attempt_at: it is in the database, so it
--      survives a restart of any backend process.
--   3. fleet_open_follow_ups / fleet_cancelled_follow_ups / fleet_follow_ups_read_at keep the parent counts the fleet reported when the
--      request was collected (and every time an official asks to re-arm), so the dashboard shows the leftover work accurately and says when.
--   2. An official may type a MEASURED quantity when no valid sensor weight exists. estimate_source already allows 'OFFICIAL' (009);
--      these columns record WHO entered it, WHEN, and an optional note, and the guard freezes them once the payload is frozen.
-- =====================================================================

alter table public.smart_bin_collection_cycles
  add column if not exists follow_up_blocked_since timestamptz,     -- start of the current/last FOLLOW_UP_OPEN hold
  add column if not exists follow_up_checks        integer not null default 0 check (follow_up_checks >= 0),   -- times the fleet answered FOLLOW_UP_OPEN
  add column if not exists estimate_entered_by     uuid references public.profiles (id) on delete set null,   -- the official who typed the measured quantity
  add column if not exists estimate_entered_at     timestamptz,
  add column if not exists estimate_note           text check (estimate_note is null or char_length(estimate_note) <= 200),
  -- how many OPEN follow-up requests the fleet named in its latest FOLLOW_UP_OPEN / OPEN_FOLLOW_UP answer (null = it did not say)
  add column if not exists follow_up_open_count    integer check (follow_up_open_count is null or follow_up_open_count >= 0),
  -- the follow-up counts the fleet reported for the COLLECTED request (both or neither; a missing number is unknown, never 0)
  add column if not exists fleet_open_follow_ups      integer check (fleet_open_follow_ups is null or fleet_open_follow_ups >= 0),
  add column if not exists fleet_cancelled_follow_ups integer check (fleet_cancelled_follow_ups is null or fleet_cancelled_follow_ups >= 0),
  add column if not exists fleet_follow_ups_read_at   timestamptz;

do $$
begin
  -- attribution (who, when, why) exists only on a quantity an official typed. Holds for every 009-era row (all three are null there).
  if not exists (select 1 from pg_constraint where conname = 'smart_bin_cycles_attribution_only_official'
                 and conrelid = 'public.smart_bin_collection_cycles'::regclass) then
    alter table public.smart_bin_collection_cycles add constraint smart_bin_cycles_attribution_only_official check (
      (estimate_entered_at is null or coalesce(estimate_source = 'OFFICIAL', false))
      and (estimate_entered_by is null or coalesce(estimate_source = 'OFFICIAL', false))
      and (estimate_note is null or coalesce(estimate_source = 'OFFICIAL', false)));
  end if;
  if not exists (select 1 from pg_constraint where conname = 'smart_bin_cycles_follow_up_pair'
                 and conrelid = 'public.smart_bin_collection_cycles'::regclass) then
    alter table public.smart_bin_collection_cycles add constraint smart_bin_cycles_follow_up_pair check (
      (follow_up_checks = 0) = (follow_up_blocked_since is null));
  end if;
  if not exists (select 1 from pg_constraint where conname = 'smart_bin_cycles_follow_up_counts_pair'
                 and conrelid = 'public.smart_bin_collection_cycles'::regclass) then
    alter table public.smart_bin_collection_cycles add constraint smart_bin_cycles_follow_up_counts_pair check (
      (fleet_open_follow_ups is null) = (fleet_cancelled_follow_ups is null)
      and (fleet_open_follow_ups is null) = (fleet_follow_ups_read_at is null));
  end if;
end $$;

-- A NEW quantity typed by an official must say when it was typed (the person may later be deleted, the moment stays). Checked for new rows
-- only: legacy rows are never re-judged.
create or replace function public.smart_bin_cycle_official_insert_guard() returns trigger
language plpgsql security invoker set search_path = public as $$
begin
  if new.estimate_source = 'OFFICIAL' and new.estimate_entered_at is null then
    raise exception 'an official quantity records when it was entered' using errcode = 'check_violation';
  end if;
  return new;
end $$;

revoke all on function public.smart_bin_cycle_official_insert_guard() from public, anon, authenticated;
drop trigger if exists smart_bin_cycles_official_insert_guard on public.smart_bin_collection_cycles;
create trigger smart_bin_cycles_official_insert_guard before insert on public.smart_bin_collection_cycles
  for each row execute function public.smart_bin_cycle_official_insert_guard();

-- The 009 guard, unchanged, plus: once a payload is frozen, who entered the quantity, when and why are frozen with it, and a row that gains
-- the OFFICIAL source must be attributed.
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
  -- a row that GAINS the OFFICIAL source (the quantity is typed while the cycle waits for a weight) must be attributed; a row that already
  -- was OFFICIAL before this migration is left alone (its attribution is frozen along with its payload, above)
  if new.estimate_source = 'OFFICIAL' and new.estimate_entered_at is null and old.estimate_source is distinct from 'OFFICIAL' then
    raise exception 'an official quantity records when it was entered' using errcode = 'check_violation';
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
