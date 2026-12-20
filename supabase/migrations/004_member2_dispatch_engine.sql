-- =====================================================================
-- SmartWaste — Member 2: dispatch engine persistence (Phase 3)
-- Migration 004. Requires 001 (Member 3), 002 and 003 (fleet schema + operations).
--
-- ADDS three backend-only functions. It does NOT redefine any 003 function and does not
-- touch any table, so it can be applied on top of a live 003 without affecting it.
--   * fleet_save_recommendation  stores a ranking snapshot on a request. NEVER touches trucks,
--                                assignments or capacity (BR-02). Status-guarded.
--   * fleet_callback_giveup      marks an outbound callback as permanently failed (bounded retries).
--   * fleet_approve_quoted       approval that decides WHICH truck and checks the recommendation version
--                                UNDER the request's row lock, then delegates to 003's fleet_approve_assignment
--                                in the same transaction (closes the read-then-approve race on the quote).
-- Re-runnable: each function is dropped by its exact signature first.
-- Safe to run on top of a live 003: it drops ONLY its own three functions (exact signatures) and its privilege
-- loop only touches functions named fleet_%. Re-running 003 later does not remove anything from 004.
-- =====================================================================

drop function if exists public.fleet_save_recommendation(uuid, jsonb, text, boolean);
drop function if exists public.fleet_callback_giveup(uuid, text, text);
drop function if exists public.fleet_approve_quoted(uuid, text, integer, uuid, text, text, integer, integer);

-- Persist the ranking for a request.
--   p_truck_code  best candidate, or NULL = no eligible truck (status NO_TRUCK_AVAILABLE).
--   p_quote       true only when the answer goes to a key caller (Member 3): that is the truck a
--                 body-less approve will reserve (BR-16). Dashboard refreshes (false) never change
--                 the quote or the version.
-- Only OPEN / PENDING_APPROVAL / NO_TRUCK_AVAILABLE requests are updated; anything else (already
-- assigned, collected, cancelled) is returned untouched with saved=false: a recommendation computed
-- from older data can never overwrite a newer state.
create function public.fleet_save_recommendation(p_request uuid, p_snapshot jsonb, p_truck_code text, p_quote boolean)
returns jsonb language plpgsql security invoker set search_path = public as $$
declare r public.fleet_collection_requests; v_tid uuid;
begin
  if p_snapshot is null or jsonb_typeof(p_snapshot) <> 'object' then
    return public.fleet_fail('VALIDATION_ERROR', 'snapshot must be a JSON object');
  end if;
  if p_truck_code is not null then
    select id into v_tid from public.fleet_trucks where truck_code = p_truck_code;
    if v_tid is null then return public.fleet_fail('TRUCK_NOT_FOUND', 'Truck not found'); end if;
  end if;

  select * into r from public.fleet_collection_requests where id = p_request for update;
  if not found then return public.fleet_fail('REQUEST_NOT_FOUND', 'Request not found'); end if;

  if r.status not in ('OPEN', 'PENDING_APPROVAL', 'NO_TRUCK_AVAILABLE') then
    return jsonb_build_object('ok', true, 'saved', false, 'request', public.fleet_request_json(r),
                              'recommendation_version', r.recommendation_version, 'quoted_truck_id', r.quoted_truck_id);
  end if;

  update public.fleet_collection_requests
     set status = case when v_tid is null then 'NO_TRUCK_AVAILABLE' else 'PENDING_APPROVAL' end,
         recommendation = p_snapshot, recommended_truck_id = v_tid, recommended_at = now(),
         quoted_truck_id = case when coalesce(p_quote, false) then v_tid else quoted_truck_id end,
         recommendation_version = case when coalesce(p_quote, false) then recommendation_version + 1
                                       else recommendation_version end
   where id = r.id returning * into r;
  return jsonb_build_object('ok', true, 'saved', true, 'request', public.fleet_request_json(r),
                            'recommendation_version', r.recommendation_version, 'quoted_truck_id', r.quoted_truck_id);
end $$;

-- A callback that can never succeed (Member 3 answered 404/422...) or ran out of attempts: park it.
-- callback_pending stays set (visible to staff); callback_attempts = 1000 keeps the sender from retrying.
-- Compare-and-set on the status that was sent, so a newer state is never parked by mistake.
create function public.fleet_callback_giveup(p_request uuid, p_sent text, p_code text)
returns jsonb language plpgsql security invoker set search_path = public as $$
declare v_rows int;
begin
  if p_sent is null or p_sent not in ('IN_PROGRESS', 'COLLECTED') then
    return public.fleet_fail('VALIDATION_ERROR', 'Unsupported callback status');
  end if;
  update public.fleet_collection_requests set callback_attempts = 1000
   where id = p_request and callback_pending = p_sent;
  get diagnostics v_rows = row_count;
  if v_rows > 0 then
    perform public.fleet_audit(null, 'CALLBACK_FAILED', 'collection_request', p_request::text,
      jsonb_build_object('status', p_sent, 'code', left(coalesce(p_code, 'UNKNOWN'), 40)));
  end if;
  return jsonb_build_object('ok', true, 'updated', v_rows > 0);
end $$;

-- Approval with the quote resolved atomically.
--   p_truck_code NULL  => reserve exactly the request's CURRENT quoted truck (BR-16), read under the lock;
--                         none quoted => NO_RECOMMENDATION. No other truck is ever substituted.
--   p_expected_version => if given and different from the stored recommendation_version => STALE_RECOMMENDATION
--                         (nothing reserved). Both checks happen while this transaction holds the request row
--                         lock, so a concurrent key-caller refresh cannot change the quote in between.
-- Everything else (eligibility, capacity, replay, BR-15) is fleet_approve_assignment, called in the same
-- transaction. Lock order stays request -> truck -> assignment (we lock the request first; the callee re-locks it
-- harmlessly, then locks the truck).
create function public.fleet_approve_quoted(p_request uuid, p_truck_code text, p_expected_version integer, p_actor uuid,
                                            p_actor_kind text, p_asserted_by text, p_stale_s integer, p_max_active integer)
returns jsonb language plpgsql security invoker set search_path = public as $$
declare r public.fleet_collection_requests; v_code text := p_truck_code;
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
  end if;
  return public.fleet_approve_assignment(r.id, v_code, p_actor, p_actor_kind, p_asserted_by, p_stale_s, p_max_active);
end $$;

-- ---------------------------------------------------------------------
-- PRIVILEGES: same catalog-driven rule as 003 (backend-only), so nothing new can be forgotten.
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

notify pgrst, 'reload schema';
