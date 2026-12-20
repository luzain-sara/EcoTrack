-- =====================================================================
-- SmartWaste — Member 2: source-key cancellation guard (Phase 6A)
-- Migration 006. Requires 001 (Member 3), 002, 003 (fleet schema + operations). Independent of 004 and 005.
--
-- WHY: a source (Member 3's complaint review, Member 1's bins) cancels a request through its integration key.
-- Its own status lags ours (a complaint stays ASSIGNED while the truck is already driving), so a key caller must
-- not be able to recall a truck that has started: once the assignment is EN_ROUTE or ARRIVED the cancel is refused
-- with REQUEST_IN_PROGRESS. Staff cancellation is unchanged (it keeps calling fleet_cancel_request).
--
-- ADDS ONE backend-only function. It does NOT redefine or drop any earlier function and touches no table, so it is
-- safe on top of a live 003/004, and re-running 003 later cannot silently remove the guard (a redefinition of
-- fleet_cancel_request would be undone by 003's own "drop function if exists").
--   fleet_cancel_request_guarded(p_request, p_reason, p_actor, p_actor_kind, p_block_in_progress)
--     * validates the reason (same rule as 003) before anything else
--     * locks the chain root + the request in id order (the SAME order fleet_cancel_request uses), then reads the
--       active assignment UNDER that lock. Every assignment transition (accept / en-route / arrive / complete)
--       takes the request's row lock first, so the status read here cannot change before this transaction ends:
--       a cancel and an en-route race end as exactly one of "cancelled, the driver then gets INVALID_TRANSITION"
--       or "refused with REQUEST_IN_PROGRESS" — never both succeeding.
--     * p_block_in_progress = false behaves exactly like fleet_cancel_request (delegates to it).
--     * a repeat cancel of an already CANCELLED request stays an idempotent success (released_kg 0), and a
--       COLLECTED request still answers REQUEST_ALREADY_COLLECTED, because those are decided before the guard.
--     * refusal returns {ok:false, code:'REQUEST_IN_PROGRESS', extra:{status, assignment_status}} with no writes,
--       so capacity (reserved_kg, current_load_kg) is untouched.
-- Re-runnable: dropped by its exact signature first (only this function).
-- =====================================================================

drop function if exists public.fleet_cancel_request_guarded(uuid, text, uuid, text, boolean);

create function public.fleet_cancel_request_guarded(p_request uuid, p_reason text, p_actor uuid, p_actor_kind text,
                                                    p_block_in_progress boolean)
returns jsonb language plpgsql security invoker set search_path = public as $$
declare r public.fleet_collection_requests; a public.fleet_assignments;
begin
  if p_reason is null or char_length(btrim(p_reason)) not between 1 and 500 then
    return public.fleet_fail('VALIDATION_ERROR', 'A reason (1-500 characters) is required');
  end if;
  if coalesce(p_block_in_progress, false) then
    perform 1 from public.fleet_collection_requests
     where id in (public.fleet_chain_root(p_request), p_request) order by id for update;      -- same order as 003
    select * into r from public.fleet_collection_requests where id = p_request;
    if found and r.status not in ('CANCELLED', 'COLLECTED') then
      select * into a from public.fleet_assignments
       where request_id = r.id and status in ('EN_ROUTE', 'ARRIVED');
      if found then
        return public.fleet_fail('REQUEST_IN_PROGRESS',
          'Collection has already started for this request; a fleet officer must cancel it',
          jsonb_build_object('status', r.status, 'assignment_status', a.status));
      end if;
    end if;
  end if;
  return public.fleet_cancel_request(p_request, p_reason, p_actor, p_actor_kind);
end $$;

-- ---------------------------------------------------------------------
-- PRIVILEGES: same catalog-driven rule as 003/004 (backend-only).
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
