-- =====================================================================
-- SmartWaste — Member 2: SMART_BIN request identity, no reopening of history, no duplicate while a leftover is open
-- (Phase 6C.2 Migration 010. Requires 001 and 002-004 (fleet). Independent of 005, 006, 007, 008 and 009; planned order
--  001-004 -> 006 -> 007 -> 005 -> 008 -> 009 -> 010. NOT APPLIED to any hosted project.)
--
-- DEFECTS IT CLOSES (both reproduced on the real migrations in supabase/tests/fleet_smart_bin_followups.test.mjs history)
--  A. A CANCELLED SMART_BIN request kept holding the bin's key, so ANY later POST for the bin (the next collection cycle, or a
--     late retry of the cancelled cycle's own payload) REOPENED the same DR id and overwrote its reference and quantity; and a
--     delayed retry of a COLLECTED cycle created a second request for waste that was already collected.
--  B. A partial collection leaves a DRIVER_ASSISTANCE child, yet a new SMART_BIN request for the same bin was accepted: two live
--     requests for one bin.
--  C. fleet_create_assistance (003) attached its EXTRA_WASTE child without locking the request: it could land under a request that a
--     concurrent completion had just COLLECTED, after the bin's next cycle was created (same symptom as B).
--
-- WHAT IT CHANGES (everything else is untouched; same signature, same return shape, same grants)
--  1. The live-key index fleet_requests_source_uidx now ALSO excludes CANCELLED SMART_BIN rows. A cancelled bin request is history.
--     CITIZEN_COMPLAINT and DRIVER_ASSISTANCE keep today's predicate semantics (Member 3 relies on reopening a withdrawn
--     complaint request). Plus a plain (source_type, source_id) index for the follow-up walk.
--  2. fleet_create_request is REPLACED (create or replace) with 003's body plus a SMART_BIN-only block. For SMART_BIN:
--     * IDENTITY. A collection cycle's identity is (SMART_BIN, source_id, reference) where reference is a CYCLE KEY: exactly
--       '<source_id>-C<digits>' (what Member 1 sends: rules.cycle_key). Matching is exact (no trimming, no case folding), is
--       scoped to the bin (a reference alone is never an identity), and a reference longer than 64 characters is REFUSED
--       (VALIDATION_ERROR) instead of being silently truncated into a different identity. Any other non-null reference, or a
--       null one, is NOT a cycle key: such calls keep the old idempotent-by-bin behaviour (no replay protection is possible).
--     * REPLAY. A keyed POST whose (bin, reference) already exists as COLLECTED or CANCELLED returns THAT request unchanged
--       (is_new false, reopened false), whether or not a newer request of the bin is live. It never reopens, overwrites or
--       creates anything. A live match is the normal idempotent answer. More than one row with the same keyed reference
--       (only possible in legacy data) fails closed: REFERENCE_AMBIGUOUS (409).
--     * COMPETING CYCLE. A keyed POST with no match while the bin has a live request of ANOTHER reference (or none) is refused:
--       ACTIVE_REQUEST_EXISTS (409, extra: the live request's id, status, reference). The caller never receives the other
--       cycle's request as its own. The same comparison is repeated after ON CONFLICT (concurrent creates).
--     * NO DUPLICATE WHILE A LEFTOVER IS OPEN. With no live request, a new request is refused while ANY descendant (any depth) of
--       ANY earlier request of the bin is not COLLECTED/CANCELLED: FOLLOW_UP_OPEN (409). The walk FAILS CLOSED: a chain deeper
--       than 50 levels, or a malformed one (a parent loop), also answers FOLLOW_UP_OPEN (extra.reason says which).
--       FOLLOW_UP_OPEN with reason OPEN_FOLLOW_UP is a TEMPORARY blocked condition: it clears when the leftover is collected or
--       cancelled. With reason CHAIN_TOO_DEEP / CHAIN_MALFORMED it does NOT clear by itself (a chain of more than 50 levels is refused
--       whatever the statuses, because the walk cannot see past it): that needs an operator to repair the data; senders must not
--       retry it forever.
--     * A live request is updated by a repeat POST only when the reference is the same (a stale or foreign caller can never
--       change another cycle's quantity or priority).
--  3. fleet_create_assistance (003) is REPLACED too (same signature, codes and return shape): it now takes the request locks FIRST
--     (chain root + request in id order, then request, truck, assignment: the order of fleet_complete_assignment) and re-checks the
--     assignment, the request and the driver's ownership under them, so an EXTRA_WASTE child can never be attached to a request that
--     was just COLLECTED / CANCELLED by a concurrent completion or cancel (it answers INVALID_TRANSITION instead).
--  4. The catalog-driven privilege block (fleet_* backend-only) is re-applied; the PostgREST schema cache is reloaded.
--
-- LOCKING (lock order unchanged: request -> trucks -> assignment; the new first steps are taken BEFORE any request lock)
--   a. pg_advisory_xact_lock per bin: every SMART_BIN create for one bin runs one at a time (no create/create race on identity).
--      Only creates take it; complete / cancel / approve never do, so it cannot take part in a deadlock cycle.
--   b. SELECT ... FOR UPDATE on the bin's LIVE request row: a concurrent fleet_complete_assignment (root -> COLLECTED and the
--      leftover child, one transaction) or a cancel finishes first, and the statements after it (a fresh READ COMMITTED
--      snapshot each) read its committed result. fleet_complete_assignment and fleet_cancel_request do not change.
--   c. The unique live-key index remains the final backstop.
--
-- KNOWN LIMITS (documented, not changed here)
--   * Staff (admin JWT) SMART_BIN creates have no cycle key: they keep the by-bin idempotent path, but a keyed POST against a live
--     staff request is ACTIVE_REQUEST_EXISTS, a staff create can get FOLLOW_UP_OPEN, and a cancelled staff request is no longer reopened.
--
-- TRANSACTION: this file carries its own begin/commit (the index swap and the function must land together). Run it as ONE script (SQL editor);
-- a runner that already wraps each file in a transaction must drop the first and last statements.
--
-- RE-RUN / ORDER RULE: 010 is re-runnable. Re-running 003 AFTER 010 restores 003's fleet_create_request, whose
-- ON CONFLICT predicate does not match the new index (every create then fails with 42P10), AND 003's unlocked fleet_create_assistance:
-- re-run 010 right after it.
-- Preflight (read-only) queries: docs/member2/MIGRATION_010_PROPOSAL.md section 6.
-- =====================================================================
begin;
set local lock_timeout = '5s';        -- the index swap needs ACCESS EXCLUSIVE: fail fast (and roll back whole) instead of queueing every fleet query behind an open transaction; re-run in a quiet moment

drop index if exists public.fleet_requests_source_uidx;
create unique index fleet_requests_source_uidx on public.fleet_collection_requests (source_type, source_id)
  where status <> 'COLLECTED' and not (source_type = 'SMART_BIN' and status = 'CANCELLED');
create index if not exists fleet_requests_source_any_idx on public.fleet_collection_requests (source_type, source_id);

create or replace function public.fleet_create_request(p_source text, p_source_id text, p_reference text,
    p_lat double precision, p_lon double precision, p_area text, p_address text, p_category text,
    p_priority text, p_estimated_kg numeric, p_estimated_kg_source text, p_actor_kind text)
returns jsonb language plpgsql security invoker set search_path = public as $$
declare r public.fleet_collection_requests; v_live public.fleet_collection_requests; v_changed boolean;
        v_keyed boolean := false; v_n integer; v_open integer; v_bad integer; v_deep integer;
begin
  if p_source is null or p_source not in ('SMART_BIN', 'CITIZEN_COMPLAINT', 'DRIVER_ASSISTANCE') then
    return public.fleet_fail('VALIDATION_ERROR', 'Unknown request source');
  end if;
  if p_source_id is null or char_length(p_source_id) not between 1 and 64 then
    return public.fleet_fail('VALIDATION_ERROR', 'source_id must be 1-64 characters');
  end if;
  if p_lat is null or p_lon is null or p_lat not between -90 and 90 or p_lon not between -180 and 180 then
    return public.fleet_fail('INVALID_COORDINATES', 'Latitude must be -90..90 and longitude -180..180');
  end if;
  if p_estimated_kg is null or p_estimated_kg <= 0 or p_estimated_kg > 5000 then
    return public.fleet_fail('VALIDATION_ERROR', 'estimated weight must be between 0 and 5000 kg');
  end if;
  if p_category is null or p_category not in ('OVERFLOWING_BIN', 'UNCOLLECTED_GARBAGE', 'MISSED_COLLECTION',
        'ILLEGAL_DUMPING', 'ROAD_DUMPING', 'HAZARDOUS_WASTE', 'OTHER') then
    return public.fleet_fail('VALIDATION_ERROR', 'Unknown waste category');
  end if;
  if p_priority is null or p_priority not in ('LOW', 'MEDIUM', 'HIGH') then
    return public.fleet_fail('VALIDATION_ERROR', 'priority must be LOW, MEDIUM or HIGH');
  end if;
  if p_estimated_kg_source is null or p_estimated_kg_source not in ('PROVIDED', 'CATEGORY_DEFAULT', 'DRIVER') then
    return public.fleet_fail('VALIDATION_ERROR', 'Unknown estimate source');
  end if;

  -- A collected complaint is never dispatched again (a bin legitimately can be)
  if p_source = 'CITIZEN_COMPLAINT'
     and not exists (select 1 from public.fleet_collection_requests
                      where source_type = p_source and source_id = p_source_id and status <> 'COLLECTED')
     and exists (select 1 from public.fleet_collection_requests
                  where source_type = p_source and source_id = p_source_id and status = 'COLLECTED') then
    return public.fleet_fail('REQUEST_ALREADY_COLLECTED', 'This complaint has already been collected');
  end if;

  -- (010) SMART_BIN: cycle identity, replay of history, one live cycle, nothing while a leftover is open. See the header.
  if p_source = 'SMART_BIN' then
    if p_reference is not null and char_length(p_reference) > 64 then
      return public.fleet_fail('VALIDATION_ERROR', 'reference must be at most 64 characters for a SMART_BIN request');
    end if;
    v_keyed := p_reference is not null
           and left(p_reference, char_length(p_source_id) + 2) = p_source_id || '-C'
           and substr(p_reference, char_length(p_source_id) + 3) ~ '^[0-9]{1,9}$';

    perform pg_advisory_xact_lock(hashtextextended('fleet.smart_bin.create:' || p_source_id, 0));      -- (a) creates of one bin, one at a time
    perform 1 from public.fleet_collection_requests                                                    -- (b) wait for a concurrent complete / cancel
     where source_type = 'SMART_BIN' and source_id = p_source_id and status not in ('COLLECTED', 'CANCELLED') for update;

    if v_keyed then
      select count(*) into v_n from public.fleet_collection_requests
       where source_type = 'SMART_BIN' and source_id = p_source_id and reference = p_reference;
      if v_n > 1 then
        return public.fleet_fail('REFERENCE_AMBIGUOUS', 'More than one request of this bin carries this collection reference',
                                 jsonb_build_object('matches', v_n));
      end if;
      if v_n = 1 then
        select * into r from public.fleet_collection_requests
         where source_type = 'SMART_BIN' and source_id = p_source_id and reference = p_reference;
        if r.status in ('COLLECTED', 'CANCELLED') then          -- history: answer it, never reopen, overwrite or create
          return jsonb_build_object('ok', true, 'is_new', false, 'reopened', false, 'request', public.fleet_request_json(r));
        end if;
      end if;
    end if;

    select * into v_live from public.fleet_collection_requests
     where source_type = 'SMART_BIN' and source_id = p_source_id and status not in ('COLLECTED', 'CANCELLED');
    if found then
      if v_keyed and v_live.reference is distinct from p_reference then
        return public.fleet_fail('ACTIVE_REQUEST_EXISTS', 'This bin already has an active collection request for a different collection cycle',
                                 jsonb_build_object('request_id', v_live.public_id, 'status', v_live.status, 'reference', v_live.reference));
      end if;
    else
      with recursive d(id, status, depth, path, bad) as (
        select c.id, c.status, 1, array[c.id], false
          from public.fleet_collection_requests c
         where c.parent_request_id in (select id from public.fleet_collection_requests
                                        where source_type = 'SMART_BIN' and source_id = p_source_id)
        union all
        select c.id, c.status, d.depth + 1, d.path || c.id, c.id = any (d.path)
          from public.fleet_collection_requests c join d on c.parent_request_id = d.id
         where not d.bad and d.depth <= 50)
      select count(*) filter (where status not in ('COLLECTED', 'CANCELLED')), count(*) filter (where bad), count(*) filter (where depth > 50)
        into v_open, v_bad, v_deep from d;
      if v_open > 0 or v_bad > 0 or v_deep > 0 then
        return public.fleet_fail('FOLLOW_UP_OPEN', 'An earlier collection of this bin still has an open follow-up request',
                                 jsonb_build_object('reason', case when v_bad > 0 then 'CHAIN_MALFORMED' when v_deep > 0 then 'CHAIN_TOO_DEEP' else 'OPEN_FOLLOW_UP' end,
                                                    'open_follow_ups', v_open));
      end if;
    end if;
  end if;

  insert into public.fleet_collection_requests
    (source_type, source_id, reference, lat, lon, area, address, category, priority, estimated_kg, estimated_kg_source)
  values (p_source, p_source_id, left(p_reference, 64), p_lat, p_lon, left(p_area, 120), left(p_address, 300),
          p_category, p_priority, p_estimated_kg, p_estimated_kg_source)
  on conflict (source_type, source_id) where status <> 'COLLECTED' and not (source_type = 'SMART_BIN' and status = 'CANCELLED') do nothing
  returning * into r;

  if found then
    perform public.fleet_audit(null, 'REQUEST_CREATED', 'collection_request', r.id::text,
      jsonb_build_object('source', p_source, 'source_id', p_source_id, 'estimated_kg', p_estimated_kg, 'actor_kind', p_actor_kind));
    return jsonb_build_object('ok', true, 'is_new', true, 'reopened', false, 'request', public.fleet_request_json(r));
  end if;

  select * into r from public.fleet_collection_requests
   where source_type = p_source and source_id = p_source_id
     and status <> 'COLLECTED' and not (source_type = 'SMART_BIN' and status = 'CANCELLED') for update;
  if not found then return public.fleet_fail('TRY_AGAIN', 'The request changed while being created; please retry'); end if;

  if v_keyed and r.reference is distinct from p_reference then        -- a concurrent create of ANOTHER cycle won: never adopt its request
    return public.fleet_fail('ACTIVE_REQUEST_EXISTS', 'This bin already has an active collection request for a different collection cycle',
                             jsonb_build_object('request_id', r.public_id, 'status', r.status, 'reference', r.reference));
  end if;

  if r.status = 'CANCELLED' then                                       -- complaints / assistance only: a SMART_BIN cancelled row is never selected above
    update public.fleet_collection_requests
       set status = 'OPEN', reference = coalesce(left(p_reference, 64), reference), lat = p_lat, lon = p_lon,
           area = coalesce(left(p_area, 120), area), address = coalesce(left(p_address, 300), address),
           category = p_category, priority = p_priority, estimated_kg = p_estimated_kg, estimated_kg_source = p_estimated_kg_source,
           recommendation = null, recommended_truck_id = null, quoted_truck_id = null, recommended_at = null
     where id = r.id returning * into r;
    perform public.fleet_audit(null, 'REQUEST_REOPENED', 'collection_request', r.id::text, jsonb_build_object('actor_kind', p_actor_kind));
    return jsonb_build_object('ok', true, 'is_new', false, 'reopened', true, 'request', public.fleet_request_json(r));
  end if;

  if r.status in ('OPEN', 'PENDING_APPROVAL', 'NO_TRUCK_AVAILABLE') then
    v_changed := r.estimated_kg <> p_estimated_kg or r.lat <> p_lat or r.lon <> p_lon or r.category <> p_category or r.priority <> p_priority;
    -- a SMART_BIN request is changed only by a repeat of ITS OWN reference (a foreign / stale caller never rewrites another cycle)
    if v_changed and (p_source <> 'SMART_BIN' or r.reference is not distinct from left(p_reference, 64)) then
      update public.fleet_collection_requests
         set status = 'OPEN', lat = p_lat, lon = p_lon, category = p_category, priority = p_priority,
             estimated_kg = p_estimated_kg, estimated_kg_source = p_estimated_kg_source,
             recommendation = null, recommended_truck_id = null, quoted_truck_id = null, recommended_at = null
       where id = r.id returning * into r;
    end if;
  end if;    -- ASSIGNED / IN_PROGRESS: returned unchanged (the reservation was made for the original estimate)
  return jsonb_build_object('ok', true, 'is_new', false, 'reopened', false, 'request', public.fleet_request_json(r));
end $$;

-- ---------------------------------------------------------------------
-- fleet_create_assistance: lock the request chain FIRST, then re-read and revalidate (003 read the assignment unlocked).
-- DEFECT: 003 peeked at the assignment without any lock and inserted the EXTRA_WASTE child under the request afterwards. If
-- fleet_complete_assignment committed in between (request COLLECTED, no leftover) and a create for the bin's NEXT cycle then found no live
-- request and no open follow-up, the child was attached to an already COLLECTED request while the next cycle was live.
-- FIX: the same lock order as fleet_complete_assignment / fleet_transition_assignment: chain root + request (id order) -> request ->
-- truck -> assignment, then the assignment, the request and the driver's ownership are checked AGAIN under the locks. Not a new order:
-- it is the established one, and this function never takes the per-bin advisory lock (only creates do), so it cannot close a cycle with them.
-- Everything else (validation messages, codes, ownership answer, the child's columns, the audit row, the return shape) is 003's.
-- ---------------------------------------------------------------------
create or replace function public.fleet_create_assistance(p_assignment uuid, p_driver_id uuid, p_kind text, p_extra_kg numeric, p_note text)
returns jsonb language plpgsql security invoker set search_path = public as $$
declare a public.fleet_assignments; t public.fleet_trucks; r public.fleet_collection_requests; c public.fleet_collection_requests;
        v_id uuid := gen_random_uuid(); v_child jsonb := null;
begin
  if p_kind is null or p_kind not in ('EXTRA_WASTE', 'TRUCK_FULL', 'BREAKDOWN', 'OTHER') then
    return public.fleet_fail('VALIDATION_ERROR', 'Unknown assistance kind');
  end if;
  if p_kind in ('EXTRA_WASTE', 'TRUCK_FULL') and (p_extra_kg is null or p_extra_kg <= 0 or p_extra_kg > 5000) then
    return public.fleet_fail('VALIDATION_ERROR', 'estimated_extra_kg must be between 0 and 5000 for this kind of request');
  end if;
  if p_note is not null and char_length(p_note) > 500 then
    return public.fleet_fail('VALIDATION_ERROR', 'note is limited to 500 characters');
  end if;
  select * into a from public.fleet_assignments where id = p_assignment;                       -- unlocked peek: only to learn WHICH rows to lock
  if not found or p_driver_id is null
     or not exists (select 1 from public.fleet_trucks where id = a.truck_id and driver_id = p_driver_id) then
    return public.fleet_fail('ASSIGNMENT_NOT_FOUND', 'Assignment not found');                  -- a non-owner never waits on, or learns about, a lock
  end if;
  if a.status not in ('ASSIGNED', 'ACCEPTED', 'EN_ROUTE', 'ARRIVED') then
    return public.fleet_fail('INVALID_TRANSITION', 'The assignment is no longer active', jsonb_build_object('status', a.status));
  end if;

  perform 1 from public.fleet_collection_requests                                              -- 1. request(s): chain root + this request, in id order
   where id in (public.fleet_chain_root(a.request_id), a.request_id) order by id for update;   --    (exactly what fleet_complete_assignment takes)
  select * into r from public.fleet_collection_requests where id = a.request_id for update;
  select * into t from public.fleet_trucks where id = a.truck_id for update;                   -- 2. truck
  select * into a from public.fleet_assignments where id = p_assignment for update;            -- 3. assignment (re-read: authoritative now)

  if not found or t.driver_id is distinct from p_driver_id then                                -- ownership, again, under the lock
    return public.fleet_fail('ASSIGNMENT_NOT_FOUND', 'Assignment not found');
  end if;
  if a.status not in ('ASSIGNED', 'ACCEPTED', 'EN_ROUTE', 'ARRIVED') then                     -- completed / cancelled while we waited
    return public.fleet_fail('INVALID_TRANSITION', 'The assignment is no longer active', jsonb_build_object('status', a.status));
  end if;
  if r.status not in ('ASSIGNED', 'IN_PROGRESS') then                                          -- an active assignment implies one of these; fail closed if not
    return public.fleet_fail('INVALID_TRANSITION', 'The request is no longer active', jsonb_build_object('status', r.status));
  end if;

  insert into public.fleet_assistance_requests (id, assignment_id, driver_id, kind, estimated_extra_kg, note)
  values (v_id, a.id, p_driver_id, p_kind, p_extra_kg, left(p_note, 500));
  if p_kind in ('EXTRA_WASTE', 'TRUCK_FULL') then
    insert into public.fleet_collection_requests
      (source_type, source_id, reference, lat, lon, area, address, category, priority, estimated_kg, estimated_kg_source, parent_request_id)
    values ('DRIVER_ASSISTANCE', v_id::text, r.reference, r.lat, r.lon, r.area, r.address, r.category, r.priority,
            p_extra_kg, 'DRIVER', r.id)
    returning * into c;
    update public.fleet_assistance_requests set spawned_request_id = c.id, status = 'ACTIONED' where id = v_id;
    v_child := public.fleet_request_json(c);
  end if;
  perform public.fleet_audit(p_driver_id, 'ASSISTANCE_REQUESTED', 'collection_request', r.id::text,
    jsonb_build_object('assistance_id', v_id, 'kind', p_kind, 'extra_kg', p_extra_kg));
  return jsonb_build_object('ok', true, 'assistance_id', v_id, 'request', v_child);
end $$;

-- ---------------------------------------------------------------------
-- PRIVILEGES: same catalog-driven rule as 003/004/006/007 (backend-only).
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
commit;
