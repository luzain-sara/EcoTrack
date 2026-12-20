-- =====================================================================
-- SmartWaste — Member 2: quote invalidation, source-key approval guard, parked-callback recovery, truck-code format
-- (Phase 6B corrective pass: Opus review findings I1, I2 and the truck-code mismatch)
-- Migration 007. Requires 001 (Member 3), 002, 003, 004 (fleet). Independent of 005 and 006.
--
-- It ADDS a trigger, a CHECK constraint and one new function, and REPLACES exactly one earlier function: 004's
-- fleet_approve_quoted (same signature, same name, so the backend and Member 3's tests keep calling it unchanged and
-- keep working before 007 is applied). Consequence: RE-RUNNING 004 AFTER 007 WOULD RESTORE THE OLD, WEAKER
-- fleet_approve_quoted. Apply 004 once; if it is ever re-run, re-run 007 right after it (007 is re-runnable, and the
-- migration-chain test proves "004 again, then 007 again" restores the guard). Nothing else is dropped except 007's own
-- objects. Safe on a live 002-004 (and 006).
--
-- WHAT IT ADDS
--  1. fleet_requests_quote_guard (BEFORE UPDATE trigger on fleet_collection_requests)  -- I1, version advance
--       A quote can never disappear without the recommendation version advancing. Whenever a quoted truck is cleared
--       (assignment withdrawn / cancelled / declined, request re-posted with a changed estimate, request cancelled)
--       or an ASSIGNED / IN_PROGRESS request goes back to OPEN / CANCELLED, recommendation_version is increased by 1
--       (unless the same statement already changed it, as fleet_save_recommendation does). So a version a caller was
--       shown before the withdrawal is STALE afterwards, on every release path, without touching 003.
--  2. fleet_approve_quoted (replaced, same signature)  -- I1, stale source-key approvals
--       Identical to 004's version (same lock order, same version check, same delegation to fleet_approve_assignment)
--       PLUS one rule that applies ONLY when p_actor_kind = 'INTEGRATION' (a source key: Member 3, Member 1): when the
--       key caller NAMES a truck, the request has no active assignment and is still awaiting a truck, the named truck
--       must be the request's CURRENT quoted truck, otherwise STALE_RECOMMENDATION (nothing reserved). An active
--       assignment is never second-guessed (the callee answers idempotent replay / ALREADY_ASSIGNED, so swap adoption
--       still works). Staff (p_actor_kind = 'USER') are exempt: an administrator may still pick any eligible truck,
--       with or without a version.
--  3. fleet_callback_requeue  -- I2, controlled recovery of a PARKED outbound callback
--       Staff-only (the route requires an admin). Under the request row lock it checks (compare-and-set) that the
--       pending status is the one the operator saw, that the callback really is parked (attempts >= the configured
--       maximum) and that the marker is consistent with the request's authoritative state, then resets ONLY
--       callback_attempts to 0 and writes an audit row. It never changes callback_pending, request or assignment
--       status, capacity, or sends anything: delivery stays the outbox's job, with its normal backoff, attempt limit
--       and parking.
--  4. fleet_trucks_code_format  -- truck-code mismatch
--       Truck codes must start with a letter or digit (Member 3 reads codes with ^[A-Za-z0-9][A-Za-z0-9_.-]{0,31}$; a
--       code like "-AB" was legal here and unreadable there). Pre-flight check first: if any existing truck code would
--       violate the rule the migration stops BEFORE changing anything.
-- =====================================================================

-- ---------------------------------------------------------------------
-- 0. PRE-FLIGHT (before any change): refuse to proceed when an existing truck code breaks the new rule
-- ---------------------------------------------------------------------
-- do not queue behind a long-running transaction while holding up GPS / dashboard traffic: give up after 5 s and re-run
set lock_timeout = '5s';

do $$
declare v_bad text;
begin
  select string_agg(truck_code, ', ' order by truck_code) into v_bad
    from public.fleet_trucks where truck_code !~ '^[A-Z0-9][A-Z0-9-]{1,19}$';
  if v_bad is not null then
    raise exception 'Migration 007 stopped before changing anything: truck code(s) % do not start with a letter or digit. Rename them first.', v_bad;
  end if;
end $$;

drop trigger if exists fleet_requests_quote_guard on public.fleet_collection_requests;
drop function if exists public.fleet_requests_quote_guard();
drop function if exists public.fleet_callback_requeue(uuid, text, integer, text, uuid);

-- ---------------------------------------------------------------------
-- 1. Truck-code format (existing rows already verified above, so the constraint validates immediately)
-- ---------------------------------------------------------------------
alter table public.fleet_trucks drop constraint if exists fleet_trucks_code_format;
alter table public.fleet_trucks
  add constraint fleet_trucks_code_format check (truck_code ~ '^[A-Z0-9][A-Z0-9-]{1,19}$');

-- ---------------------------------------------------------------------
-- 2. A quote never disappears without the version advancing
-- ---------------------------------------------------------------------
create function public.fleet_requests_quote_guard()
returns trigger language plpgsql security invoker set search_path = public as $$
begin
  if new.recommendation_version = old.recommendation_version
     and ((old.quoted_truck_id is not null and new.quoted_truck_id is null)
          or (old.status in ('ASSIGNED', 'IN_PROGRESS') and new.status in ('OPEN', 'CANCELLED'))) then
    new.recommendation_version := old.recommendation_version + 1;
  end if;
  return new;
end $$;

create trigger fleet_requests_quote_guard
  before update on public.fleet_collection_requests
  for each row execute function public.fleet_requests_quote_guard();

-- ---------------------------------------------------------------------
-- 3. Approval (replaces 004's function; same signature) with the source-key rule
-- ---------------------------------------------------------------------
create or replace function public.fleet_approve_quoted(p_request uuid, p_truck_code text, p_expected_version integer, p_actor uuid,
                                                    p_actor_kind text, p_asserted_by text, p_stale_s integer, p_max_active integer)
returns jsonb language plpgsql security invoker set search_path = public as $$
declare r public.fleet_collection_requests; v_code text := p_truck_code; v_quoted text;
begin
  select * into r from public.fleet_collection_requests where id = p_request for update;
  if not found then return public.fleet_fail('REQUEST_NOT_FOUND', 'Request not found'); end if;

  if p_expected_version is not null and p_expected_version <> r.recommendation_version then
    return public.fleet_fail('STALE_RECOMMENDATION', 'The recommendation changed after it was shown; review it again',
                             jsonb_build_object('current_version', r.recommendation_version));
  end if;

  if v_code is null then
    select truck_code into v_code from public.fleet_trucks where id = r.quoted_truck_id;
    if v_code is null then
      return public.fleet_fail('NO_RECOMMENDATION', 'No truck has been recommended for this request yet');
    end if;
  elsif p_actor_kind = 'INTEGRATION'
        and r.status in ('OPEN', 'PENDING_APPROVAL', 'NO_TRUCK_AVAILABLE')
        and exists (select 1 from public.fleet_trucks where truck_code = v_code)              -- unknown code: the callee says TRUCK_NOT_FOUND
        and not exists (select 1 from public.fleet_assignments
                         where request_id = r.id and status in ('ASSIGNED', 'ACCEPTED', 'EN_ROUTE', 'ARRIVED')) then
    select truck_code into v_quoted from public.fleet_trucks where id = r.quoted_truck_id;
    if v_quoted is distinct from v_code then
      return public.fleet_fail('STALE_RECOMMENDATION', 'This truck is not the one currently recommended for the request; ask for a new recommendation',
                               jsonb_build_object('current_version', r.recommendation_version));
    end if;
  end if;
  return public.fleet_approve_assignment(r.id, v_code, p_actor, p_actor_kind, p_asserted_by, p_stale_s, p_max_active);
end $$;

-- ---------------------------------------------------------------------
-- 4. Recovery of a PARKED outbound callback (staff)
--    p_expected     the callback status the operator saw (IN_PROGRESS | COLLECTED); compare-and-set
--    p_max_attempts the configured maximum: attempts >= it means parked (the sender never selects such a row)
-- ---------------------------------------------------------------------
create function public.fleet_callback_requeue(p_request uuid, p_expected text, p_max_attempts integer, p_reason text, p_actor uuid)
returns jsonb language plpgsql security invoker set search_path = public as $$
declare r public.fleet_collection_requests; v_prev integer;
begin
  if p_expected is null or p_expected not in ('IN_PROGRESS', 'COLLECTED') then
    return public.fleet_fail('VALIDATION_ERROR', 'status must be IN_PROGRESS or COLLECTED');
  end if;
  if p_max_attempts is null or p_max_attempts < 1 then
    return public.fleet_fail('VALIDATION_ERROR', 'max attempts must be at least 1');
  end if;
  if p_reason is null or char_length(btrim(p_reason)) not between 1 and 200 then
    return public.fleet_fail('VALIDATION_ERROR', 'A reason (1-200 characters) is required');
  end if;

  select * into r from public.fleet_collection_requests where id = p_request for update;
  if not found then return public.fleet_fail('REQUEST_NOT_FOUND', 'Request not found'); end if;

  if r.callback_pending is null then
    return public.fleet_fail('CALLBACK_NOT_PENDING', 'No callback is waiting for this request');
  end if;
  if r.callback_pending <> p_expected then
    return public.fleet_fail('CALLBACK_CHANGED', 'The waiting callback is no longer the one you saw; reload and check again',
                             jsonb_build_object('status', r.callback_pending));
  end if;
  if r.callback_attempts < p_max_attempts then
    return public.fleet_fail('CALLBACK_NOT_PARKED', 'This callback is still being retried automatically',
                             jsonb_build_object('attempts', r.callback_attempts, 'max_attempts', p_max_attempts));
  end if;
  -- the marker must agree with the authoritative state: COLLECTED only for a collected complaint,
  -- IN_PROGRESS only while the complaint's request is under way (or already collected with the report still owed)
  if r.source_type <> 'CITIZEN_COMPLAINT'
     or not ((r.callback_pending = 'COLLECTED' and r.status = 'COLLECTED')
             or (r.callback_pending = 'IN_PROGRESS' and r.status in ('IN_PROGRESS', 'COLLECTED'))) then
    return public.fleet_fail('CALLBACK_NOT_REQUEUEABLE', 'The waiting callback does not match the request''s state',
                             jsonb_build_object('status', r.status, 'callback', r.callback_pending));
  end if;

  v_prev := r.callback_attempts;
  update public.fleet_collection_requests set callback_attempts = 0 where id = r.id;
  perform public.fleet_audit(p_actor, 'CALLBACK_REQUEUED', 'collection_request', r.id::text,
    jsonb_build_object('status', r.callback_pending, 'previous_attempts', v_prev, 'reason', btrim(p_reason)));
  return jsonb_build_object('ok', true, 'requeued', true, 'status', r.callback_pending, 'previous_attempts', v_prev);
end $$;

-- ---------------------------------------------------------------------
-- PRIVILEGES: same catalog-driven rule as 003/004/006 (backend-only).
-- ---------------------------------------------------------------------
do $$
declare f record;
begin
  for f in select p.oid::regprocedure as sig
             from pg_proc p join pg_namespace n on n.oid = p.pronamespace
            where n.nspname = 'public' and p.proname like 'fleet\_%'
  loop
    execute format('revoke all on function %s from public, anon, authenticated', f.sig);
    execute format('grant execute on function %s to service_role', f.sig);
  end loop;
end $$;

reset lock_timeout;
notify pgrst, 'reload schema';
