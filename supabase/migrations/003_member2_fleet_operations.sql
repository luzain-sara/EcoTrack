-- =====================================================================
-- SmartWaste — Member 2: transactional fleet operations (Phase 2)
-- Migration 003. Requires 001 (Member 3) and 002 (fleet schema).
--
-- Every function:
--   * runs in ONE transaction (a PostgREST rpc call = one transaction),
--   * is SECURITY INVOKER with a fixed search_path (no privilege escalation),
--   * validates BEFORE its first write, so every {"ok": false} result changed nothing,
--   * returns jsonb {"ok": true, ...} or {"ok": false, "code": ..., "message": ..., "extra": {...}},
--   * is callable only by the backend (service_role): see the privilege block at the end.
--
-- LOCK ORDER (deadlock avoidance, docs/member2/ARCHITECTURE.md §8):
--   read ids WITHOUT locking, then lock the REQUEST, then TRUCKS (one at a time, ascending id),
--   then ASSIGNMENTS. Replays of terminal states return before taking any lock.
--
-- Implementation notes for reviewers:
--   * fleet_trucks.reserved_kg always equals the sum of active assignments' reserved_kg
--     (checked by fleet_check_invariants()); a reservation is released exactly once because the
--     release UPDATE only matches assignments that are still active.
--   * Active assignment statuses: ASSIGNED, ACCEPTED, EN_ROUTE, ARRIVED.
--   * Re-runnable: each function is dropped by its exact signature first.
-- =====================================================================

-- ---------------------------------------------------------------------
-- 0. Drop previous versions (exact signatures; no stray overloads)
-- ---------------------------------------------------------------------
drop function if exists public.fleet_ack_callback(uuid, text, boolean);
drop function if exists public.fleet_create_assistance(uuid, uuid, text, numeric, text);
drop function if exists public.fleet_complete_assignment(uuid, numeric, numeric, uuid, text, uuid);
drop function if exists public.fleet_cancel_request(uuid, text, uuid, text);
drop function if exists public.fleet_cancel_assignment(uuid, text, uuid, text);
drop function if exists public.fleet_transition_assignment(uuid, text, uuid, text, uuid, text);
drop function if exists public.fleet_approve_assignment(uuid, text, uuid, text, text, integer, integer);
drop function if exists public.fleet_create_request(text, text, text, double precision, double precision, text, text, text, text, numeric, text, text);
drop function if exists public.fleet_adjust_load(text, numeric, text, uuid, text, uuid);
drop function if exists public.fleet_record_gps(text, double precision, double precision, timestamptz, text, integer);
drop function if exists public.fleet_update_truck(text, jsonb, boolean, uuid);
drop function if exists public.fleet_create_truck(text, text, numeric, text[], text, uuid);
drop function if exists public.fleet_release_assignment(uuid, text, text, uuid, text, text);
drop function if exists public.fleet_mark_chain_collected(uuid);
drop function if exists public.fleet_chain_root(uuid);
drop function if exists public.fleet_assignment_json(public.fleet_assignments);
drop function if exists public.fleet_request_json(public.fleet_collection_requests);
drop function if exists public.fleet_truck_json(public.fleet_trucks);
drop function if exists public.fleet_audit(uuid, text, text, text, jsonb);
drop function if exists public.fleet_fail(text, text, jsonb);

-- ---------------------------------------------------------------------
-- 1. Small helpers
-- ---------------------------------------------------------------------
create function public.fleet_fail(p_code text, p_message text, p_extra jsonb default '{}'::jsonb)
returns jsonb language sql security invoker set search_path = public as $$
  select jsonb_build_object('ok', false, 'code', p_code, 'message', p_message, 'extra', coalesce(p_extra, '{}'::jsonb));
$$;

create function public.fleet_audit(p_actor uuid, p_action text, p_entity_type text, p_entity_id text, p_details jsonb)
returns void language sql security invoker set search_path = public as $$
  insert into public.audit_logs (actor_id, action, entity_type, entity_id, details)
  values (p_actor, p_action, p_entity_type, p_entity_id, coalesce(p_details, '{}'::jsonb));
$$;

create function public.fleet_truck_json(t public.fleet_trucks)
returns jsonb language sql security invoker set search_path = public as $$
  select jsonb_build_object(
    'truck_id', t.truck_code, 'registration', t.registration, 'status', t.status,
    'max_capacity_kg', t.max_capacity_kg, 'current_load_kg', t.current_load_kg, 'reserved_kg', t.reserved_kg,
    'available_capacity_kg', t.max_capacity_kg - t.current_load_kg - t.reserved_kg,
    'waste_types', to_jsonb(t.waste_types), 'home_area', t.home_area, 'driver_id', t.driver_id,
    'last_lat', t.last_lat, 'last_lon', t.last_lon, 'last_gps_at', t.last_gps_at, 'last_gps_source', t.last_gps_source);
$$;

create function public.fleet_request_json(r public.fleet_collection_requests)
returns jsonb language sql security invoker set search_path = public as $$
  select jsonb_build_object(
    'id', r.id, 'request_id', r.public_id, 'source_type', r.source_type, 'source_id', r.source_id,
    'reference', r.reference, 'status', r.status, 'category', r.category, 'priority', r.priority,
    'estimated_kg', r.estimated_kg, 'estimated_kg_source', r.estimated_kg_source,
    'lat', r.lat, 'lon', r.lon, 'area', r.area, 'address', r.address,
    'parent_request_id', r.parent_request_id, 'callback_pending', r.callback_pending);
$$;

create function public.fleet_assignment_json(a public.fleet_assignments)
returns jsonb language sql security invoker set search_path = public as $$
  select jsonb_build_object(
    'id', a.id, 'request_uuid', a.request_id, 'truck_uuid', a.truck_id, 'status', a.status,
    'reserved_kg', a.reserved_kg, 'actual_kg', a.actual_kg, 'leftover_kg', a.leftover_kg,
    'assigned_at', a.assigned_at, 'en_route_at', a.en_route_at, 'arrived_at', a.arrived_at, 'completed_at', a.completed_at);
$$;

-- Release ONE active assignment's reservation exactly once (caller already holds the locks).
-- Returns the kg released (0 if the assignment was no longer active: a replay).
create function public.fleet_release_assignment(p_assignment uuid, p_new_status text, p_reason text,
                                                p_actor uuid, p_actor_kind text, p_request_status text)
returns numeric language plpgsql security invoker set search_path = public as $$
declare a public.fleet_assignments;
begin
  update public.fleet_assignments
     set status = p_new_status, cancelled_at = now(), cancel_reason = left(p_reason, 500)
   where id = p_assignment and status in ('ASSIGNED', 'ACCEPTED', 'EN_ROUTE', 'ARRIVED')
  returning * into a;
  if not found then return 0; end if;

  update public.fleet_trucks set reserved_kg = reserved_kg - a.reserved_kg where id = a.truck_id;

  update public.fleet_collection_requests
     set status = p_request_status,
         recommendation = null, recommended_truck_id = null, quoted_truck_id = null, recommended_at = null,
         callback_pending = case when callback_pending = 'IN_PROGRESS' then null else callback_pending end
   where id = a.request_id;

  perform public.fleet_audit(p_actor, 'ASSIGNMENT_' || p_new_status, 'collection_request', a.request_id::text,
    jsonb_build_object('assignment_id', a.id, 'truck_uuid', a.truck_id, 'released_kg', a.reserved_kg,
                       'reason', p_reason, 'actor_kind', p_actor_kind));
  return a.reserved_kg;
end $$;

-- Root of a request's parent chain (read without locks; parent links never change after insert).
create function public.fleet_chain_root(p_request uuid)
returns uuid language plpgsql stable security invoker set search_path = public as $$
declare v_root uuid := p_request; v_parent uuid; v_n integer := 0;
begin
  loop
    select parent_request_id into v_parent from public.fleet_collection_requests where id = v_root;
    exit when v_parent is null or v_n > 50;
    v_root := v_parent; v_n := v_n + 1;
  end loop;
  return v_root;
end $$;

-- When a request is collected, tell Member 3 ONCE that the whole chain (request + every leftover /
-- extra-waste child) is collected. Only CITIZEN_COMPLAINT roots are reported.
-- HONESTY RULE: only COLLECTED counts as done. An open child defers the callback; a CANCELLED child
-- means that waste was never picked up, so COLLECTED is NEVER sent (the complaint stays in progress
-- on Member 3's side for an officer to close manually). The caller already holds the root's row lock.
create function public.fleet_mark_chain_collected(p_request uuid)
returns void language plpgsql security invoker set search_path = public as $$
declare v_root uuid := public.fleet_chain_root(p_request); v_unfinished boolean;
begin
  with recursive d(id, status) as (
    select id, status from public.fleet_collection_requests where parent_request_id = v_root
    union all
    select c.id, c.status from public.fleet_collection_requests c join d on c.parent_request_id = d.id)
  select exists (select 1 from d where status <> 'COLLECTED') into v_unfinished;

  if not v_unfinished then
    update public.fleet_collection_requests
       set callback_pending = 'COLLECTED', callback_attempts = 0
     where id = v_root and source_type = 'CITIZEN_COMPLAINT' and status = 'COLLECTED';
  end if;
end $$;

-- ---------------------------------------------------------------------
-- 2. TRUCKS
-- ---------------------------------------------------------------------
create function public.fleet_create_truck(p_truck_code text, p_registration text, p_max_capacity_kg numeric,
                                          p_waste_types text[], p_home_area text, p_actor uuid)
returns jsonb language plpgsql security invoker set search_path = public as $$
declare t public.fleet_trucks; v_types text[] := coalesce(p_waste_types, array['GENERAL']);
begin
  if p_truck_code is null or p_truck_code !~ '^[A-Z0-9-]{2,20}$' then
    return public.fleet_fail('VALIDATION_ERROR', 'truck_code must be 2-20 characters: A-Z, 0-9 or -');
  end if;
  if p_registration is null or char_length(p_registration) not between 3 and 20 then
    return public.fleet_fail('VALIDATION_ERROR', 'registration must be 3-20 characters');
  end if;
  if p_max_capacity_kg is null or p_max_capacity_kg <= 0 or p_max_capacity_kg > 100000 then
    return public.fleet_fail('VALIDATION_ERROR', 'max_capacity_kg must be between 0 and 100000');
  end if;
  if cardinality(v_types) = 0 or not (v_types <@ array['GENERAL', 'HAZARDOUS']) then
    return public.fleet_fail('VALIDATION_ERROR', 'waste_types must be a non-empty subset of GENERAL, HAZARDOUS');
  end if;
  if exists (select 1 from public.fleet_trucks where truck_code = p_truck_code or registration = p_registration) then
    return public.fleet_fail('DUPLICATE_TRUCK', 'A truck with this code or registration already exists');
  end if;
  begin
    insert into public.fleet_trucks (truck_code, registration, max_capacity_kg, waste_types, home_area)
    values (p_truck_code, p_registration, p_max_capacity_kg, v_types, nullif(p_home_area, ''))
    returning * into t;
  exception when unique_violation then
    return public.fleet_fail('DUPLICATE_TRUCK', 'A truck with this code or registration already exists');
  end;
  perform public.fleet_audit(p_actor, 'TRUCK_CREATED', 'truck', t.truck_code,
    jsonb_build_object('max_capacity_kg', t.max_capacity_kg, 'registration', t.registration));
  return jsonb_build_object('ok', true, 'truck', public.fleet_truck_json(t));
end $$;

-- Permitted changes (explicit allow-list, no dynamic SQL): status, max_capacity_kg, waste_types,
-- home_area, registration, driver_id. Capacity / load / GPS columns can never be set here.
create function public.fleet_update_truck(p_truck_code text, p_changes jsonb, p_cancel_assignments boolean, p_actor uuid)
returns jsonb language plpgsql security invoker set search_path = public as $$
declare
  t public.fleet_trucks; v_tid uuid; k text; r record;
  v_status text; v_max numeric; v_types text[]; v_area text; v_reg text; v_driver uuid;
  v_active int; v_cancelled numeric := 0; v_req uuid; v_locked uuid[] := '{}';
  v_leaving boolean := false; v_changes_driver boolean;
begin
  if p_changes is null or jsonb_typeof(p_changes) <> 'object' or p_changes = '{}'::jsonb then
    return public.fleet_fail('VALIDATION_ERROR', 'Nothing to change');
  end if;
  for k in select jsonb_object_keys(p_changes) loop
    if k not in ('status', 'max_capacity_kg', 'waste_types', 'home_area', 'registration', 'driver_id') then
      return public.fleet_fail('VALIDATION_ERROR', 'This field cannot be changed: ' || k);
    end if;
  end loop;

  select id into v_tid from public.fleet_trucks where truck_code = p_truck_code;
  if v_tid is null then return public.fleet_fail('TRUCK_NOT_FOUND', 'Truck not found'); end if;

  -- parse and validate the inputs first (no locks, no writes yet)
  begin
    v_status := case when p_changes ? 'status' then p_changes ->> 'status' end;
    v_max    := case when p_changes ? 'max_capacity_kg' then (p_changes ->> 'max_capacity_kg')::numeric end;
    v_driver := case when p_changes ? 'driver_id' then nullif(p_changes ->> 'driver_id', '')::uuid end;
    v_area   := case when p_changes ? 'home_area' then nullif(p_changes ->> 'home_area', '') end;
    v_reg    := case when p_changes ? 'registration' then p_changes ->> 'registration' end;
    v_types  := case when p_changes ? 'waste_types' then array(select jsonb_array_elements_text(p_changes -> 'waste_types')) end;
  exception when others then
    return public.fleet_fail('VALIDATION_ERROR', 'A value has the wrong type or format');
  end;
  if p_changes ? 'status' and (v_status is null or v_status not in ('ACTIVE', 'UNAVAILABLE', 'OFFLINE', 'MAINTENANCE')) then
    return public.fleet_fail('VALIDATION_ERROR', 'status must be ACTIVE, UNAVAILABLE, OFFLINE or MAINTENANCE');
  end if;
  if p_changes ? 'max_capacity_kg' and (v_max is null or v_max <= 0 or v_max > 100000) then
    return public.fleet_fail('VALIDATION_ERROR', 'max_capacity_kg must be between 0 and 100000');
  end if;
  if p_changes ? 'registration' and (v_reg is null or char_length(v_reg) not between 3 and 20) then
    return public.fleet_fail('VALIDATION_ERROR', 'registration must be 3-20 characters');
  end if;
  if p_changes ? 'waste_types' and (cardinality(v_types) = 0 or not (v_types <@ array['GENERAL', 'HAZARDOUS'])) then
    return public.fleet_fail('VALIDATION_ERROR', 'waste_types must be a non-empty subset of GENERAL, HAZARDOUS');
  end if;
  if v_driver is not null and not exists (select 1 from public.profiles where id = v_driver and role = 'driver') then
    return public.fleet_fail('NOT_A_DRIVER', 'That profile does not exist or does not have the driver role');
  end if;

  -- locks: requests of this truck's active assignments (ascending), then the truck
  if coalesce(p_cancel_assignments, false) then
    for v_req in select distinct request_id from public.fleet_assignments
                  where truck_id = v_tid and status in ('ASSIGNED', 'ACCEPTED', 'EN_ROUTE', 'ARRIVED')
                  order by request_id loop
      perform 1 from public.fleet_collection_requests where id = v_req for update;
      v_locked := v_locked || v_req;
    end loop;
  end if;
  select * into t from public.fleet_trucks where id = v_tid for update;

  select count(*) into v_active from public.fleet_assignments
   where truck_id = t.id and status in ('ASSIGNED', 'ACCEPTED', 'EN_ROUTE', 'ARRIVED');
  -- an assignment appeared after we chose our locks: do not touch rows we did not lock
  if coalesce(p_cancel_assignments, false) and exists (
       select 1 from public.fleet_assignments
        where truck_id = t.id and status in ('ASSIGNED', 'ACCEPTED', 'EN_ROUTE', 'ARRIVED')
          and request_id <> all (v_locked)) then
    return public.fleet_fail('TRY_AGAIN', 'The truck changed while updating; please retry');
  end if;

  v_leaving := p_changes ? 'status' and v_status <> 'ACTIVE' and t.status = 'ACTIVE';
  v_changes_driver := p_changes ? 'driver_id' and v_driver is distinct from t.driver_id;

  if v_leaving and v_active > 0 and not coalesce(p_cancel_assignments, false) then
    return public.fleet_fail('TRUCK_HAS_ACTIVE_ASSIGNMENTS', 'This truck has active assignments; cancel them or set cancel_assignments',
                             jsonb_build_object('active_assignments', v_active));
  end if;
  if v_changes_driver and v_active > 0 then
    return public.fleet_fail('TRUCK_HAS_ACTIVE_ASSIGNMENTS', 'The driver cannot be changed while the truck has active assignments',
                             jsonb_build_object('active_assignments', v_active));
  end if;
  if v_changes_driver and v_driver is not null and exists (
       select 1 from public.fleet_trucks where driver_id = v_driver and id <> t.id) then
    return public.fleet_fail('DRIVER_ALREADY_ASSIGNED', 'That driver is already linked to another truck');
  end if;
  if v_max is not null and v_max < t.current_load_kg + (case when v_leaving and coalesce(p_cancel_assignments, false) then 0 else t.reserved_kg end) then
    return public.fleet_fail('CAPACITY_BELOW_COMMITMENTS', 'max_capacity_kg cannot be below the current load plus reserved capacity',
                             jsonb_build_object('current_load_kg', t.current_load_kg, 'reserved_kg', t.reserved_kg));
  end if;
  if v_reg is not null and v_reg <> t.registration and exists (select 1 from public.fleet_trucks where registration = v_reg) then
    return public.fleet_fail('DUPLICATE_TRUCK', 'A truck with this registration already exists');
  end if;

  -- writes
  if v_leaving and v_active > 0 then
    for r in select id from public.fleet_assignments
              where truck_id = t.id and status in ('ASSIGNED', 'ACCEPTED', 'EN_ROUTE', 'ARRIVED') order by id loop
      v_cancelled := v_cancelled + public.fleet_release_assignment(r.id, 'CANCELLED', 'Truck taken out of service', p_actor, 'USER', 'OPEN');
    end loop;
    select * into t from public.fleet_trucks where id = v_tid;
  end if;

  update public.fleet_trucks set
    status = coalesce(v_status, status),
    max_capacity_kg = coalesce(v_max, max_capacity_kg),
    waste_types = coalesce(v_types, waste_types),
    home_area = case when p_changes ? 'home_area' then v_area else home_area end,
    registration = coalesce(v_reg, registration),
    driver_id = case when p_changes ? 'driver_id' then v_driver else driver_id end
   where id = t.id returning * into t;

  perform public.fleet_audit(p_actor, 'TRUCK_UPDATED', 'truck', t.truck_code,
    jsonb_build_object('changes', p_changes, 'released_kg', v_cancelled));
  return jsonb_build_object('ok', true, 'truck', public.fleet_truck_json(t), 'released_kg', v_cancelled);
exception when check_violation or unique_violation then
  return public.fleet_fail('CONFLICT', 'The change conflicts with existing data');
end $$;

-- ---------------------------------------------------------------------
-- 3. GPS  (BR-04 / BR-18): clamp to now(), reject the future, ignore anything not strictly newer
-- ---------------------------------------------------------------------
create function public.fleet_record_gps(p_truck_code text, p_lat double precision, p_lon double precision,
                                        p_recorded_at timestamptz, p_source text, p_future_tolerance_s integer)
returns jsonb language plpgsql security invoker set search_path = public as $$
declare t public.fleet_trucks; v_now timestamptz := now(); v_rec timestamptz;
begin
  if p_lat is null or p_lon is null or p_lat not between -90 and 90 or p_lon not between -180 and 180 then
    return public.fleet_fail('INVALID_COORDINATES', 'Latitude must be -90..90 and longitude -180..180');
  end if;
  if p_source is null or p_source not in ('SIMULATOR', 'DRIVER_PHONE', 'API') then
    return public.fleet_fail('VALIDATION_ERROR', 'source must be SIMULATOR, DRIVER_PHONE or API');
  end if;
  if p_recorded_at is not null and p_recorded_at > v_now + make_interval(secs => greatest(coalesce(p_future_tolerance_s, 60), 0)) then
    return public.fleet_fail('TIMESTAMP_IN_FUTURE', 'GPS timestamp is in the future');
  end if;
  v_rec := least(coalesce(p_recorded_at, v_now), v_now);          -- never later than the server's own clock

  select * into t from public.fleet_trucks where truck_code = p_truck_code for update;
  if not found then return public.fleet_fail('TRUCK_NOT_FOUND', 'Truck not found'); end if;

  if t.last_gps_at is not null and v_rec <= t.last_gps_at then
    return jsonb_build_object('ok', true, 'accepted', false, 'reason', 'OUT_OF_ORDER', 'last_recorded_at', t.last_gps_at);
  end if;

  update public.fleet_trucks
     set last_lat = p_lat, last_lon = p_lon, last_gps_at = v_rec, last_gps_source = p_source
   where id = t.id;
  insert into public.fleet_truck_locations (truck_id, lat, lon, recorded_at, received_at, source)
  values (t.id, p_lat, p_lon, v_rec, v_now, p_source);
  return jsonb_build_object('ok', true, 'accepted', true, 'recorded_at', v_rec);
end $$;

-- Load update (e.g. unloading at the depot). new_load + reserved must stay within capacity.
create function public.fleet_adjust_load(p_truck_code text, p_new_load_kg numeric, p_reason text,
                                         p_actor uuid, p_actor_kind text, p_driver_id uuid)
returns jsonb language plpgsql security invoker set search_path = public as $$
declare t public.fleet_trucks; v_old numeric;
begin
  if p_new_load_kg is null or p_new_load_kg < 0 then
    return public.fleet_fail('VALIDATION_ERROR', 'new_load_kg must not be negative');
  end if;
  if p_reason is null or char_length(btrim(p_reason)) not between 1 and 200 then
    return public.fleet_fail('VALIDATION_ERROR', 'A reason (1-200 characters) is required');
  end if;
  select * into t from public.fleet_trucks where truck_code = p_truck_code for update;
  if not found or (p_driver_id is not null and t.driver_id is distinct from p_driver_id) then
    return public.fleet_fail('TRUCK_NOT_FOUND', 'Truck not found');                   -- not yours = not found
  end if;
  if p_new_load_kg + t.reserved_kg > t.max_capacity_kg then
    return public.fleet_fail('LOAD_EXCEEDS_CAPACITY', 'That load does not fit alongside the reserved capacity',
      jsonb_build_object('max_load_kg', t.max_capacity_kg - t.reserved_kg, 'reserved_kg', t.reserved_kg));
  end if;
  v_old := t.current_load_kg;
  update public.fleet_trucks set current_load_kg = p_new_load_kg where id = t.id returning * into t;
  perform public.fleet_audit(p_actor, 'TRUCK_LOAD_ADJUSTED', 'truck', t.truck_code,
    jsonb_build_object('from_kg', v_old, 'to_kg', p_new_load_kg, 'reason', p_reason, 'actor_kind', p_actor_kind));
  return jsonb_build_object('ok', true, 'truck', public.fleet_truck_json(t));
end $$;

-- ---------------------------------------------------------------------
-- 4. COLLECTION REQUESTS  (idempotent create; BR-07)
-- ---------------------------------------------------------------------
create function public.fleet_create_request(p_source text, p_source_id text, p_reference text,
    p_lat double precision, p_lon double precision, p_area text, p_address text, p_category text,
    p_priority text, p_estimated_kg numeric, p_estimated_kg_source text, p_actor_kind text)
returns jsonb language plpgsql security invoker set search_path = public as $$
declare r public.fleet_collection_requests; v_changed boolean;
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

  insert into public.fleet_collection_requests
    (source_type, source_id, reference, lat, lon, area, address, category, priority, estimated_kg, estimated_kg_source)
  values (p_source, p_source_id, left(p_reference, 64), p_lat, p_lon, left(p_area, 120), left(p_address, 300),
          p_category, p_priority, p_estimated_kg, p_estimated_kg_source)
  on conflict (source_type, source_id) where status <> 'COLLECTED' do nothing
  returning * into r;

  if found then
    perform public.fleet_audit(null, 'REQUEST_CREATED', 'collection_request', r.id::text,
      jsonb_build_object('source', p_source, 'source_id', p_source_id, 'estimated_kg', p_estimated_kg, 'actor_kind', p_actor_kind));
    return jsonb_build_object('ok', true, 'is_new', true, 'reopened', false, 'request', public.fleet_request_json(r));
  end if;

  select * into r from public.fleet_collection_requests
   where source_type = p_source and source_id = p_source_id and status <> 'COLLECTED' for update;
  if not found then return public.fleet_fail('TRY_AGAIN', 'The request changed while being created; please retry'); end if;

  if r.status = 'CANCELLED' then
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
    if v_changed then
      update public.fleet_collection_requests
         set status = 'OPEN', lat = p_lat, lon = p_lon, category = p_category, priority = p_priority,
             estimated_kg = p_estimated_kg, estimated_kg_source = p_estimated_kg_source,
             recommendation = null, recommended_truck_id = null, quoted_truck_id = null, recommended_at = null
       where id = r.id returning * into r;
    end if;
  end if;    -- ASSIGNED / IN_PROGRESS: returned unchanged (the reservation was made for the original estimate)
  return jsonb_build_object('ok', true, 'is_new', false, 'reopened', false, 'request', public.fleet_request_json(r));
end $$;

-- Source-side cancel (Member 3 rejected the complaint, a bin was emptied...): releases any reservation once.
create function public.fleet_cancel_request(p_request uuid, p_reason text, p_actor uuid, p_actor_kind text)
returns jsonb language plpgsql security invoker set search_path = public as $$
declare r public.fleet_collection_requests; a public.fleet_assignments; v_released numeric := 0;
begin
  if p_reason is null or char_length(btrim(p_reason)) not between 1 and 500 then
    return public.fleet_fail('VALIDATION_ERROR', 'A reason (1-500 characters) is required');
  end if;
  perform 1 from public.fleet_collection_requests
   where id in (public.fleet_chain_root(p_request), p_request) order by id for update;    -- chain root + this request, id order
  select * into r from public.fleet_collection_requests where id = p_request for update;
  if not found then return public.fleet_fail('REQUEST_NOT_FOUND', 'Request not found'); end if;
  if r.status = 'COLLECTED' then return public.fleet_fail('REQUEST_ALREADY_COLLECTED', 'This request has already been collected'); end if;
  if r.status = 'CANCELLED' then
    return jsonb_build_object('ok', true, 'released_kg', 0, 'request', public.fleet_request_json(r));
  end if;

  select * into a from public.fleet_assignments
   where request_id = r.id and status in ('ASSIGNED', 'ACCEPTED', 'EN_ROUTE', 'ARRIVED');
  if found then
    perform 1 from public.fleet_trucks where id = a.truck_id for update;
    perform 1 from public.fleet_assignments where id = a.id for update;
    v_released := public.fleet_release_assignment(a.id, 'CANCELLED', p_reason, p_actor, p_actor_kind, 'CANCELLED');
  end if;
  update public.fleet_collection_requests
     set status = 'CANCELLED', callback_pending = null, recommendation = null, recommended_truck_id = null,
         quoted_truck_id = null, recommended_at = null
   where id = r.id returning * into r;
  -- a cancelled leftover/extra-waste child means that waste was NOT collected: it never lets the chain report COLLECTED
  perform public.fleet_audit(p_actor, 'REQUEST_CANCELLED', 'collection_request', r.id::text,
    jsonb_build_object('reason', p_reason, 'released_kg', v_released, 'actor_kind', p_actor_kind));
  return jsonb_build_object('ok', true, 'released_kg', v_released, 'request', public.fleet_request_json(r));
end $$;

-- ---------------------------------------------------------------------
-- 5. APPROVAL = the only place capacity is reserved.  Revalidates EVERYTHING under locks.
--    A recommendation is never trusted. (Phase 2: any OPEN/PENDING/NO_TRUCK request may be approved
--    for an explicitly chosen truck; the recommendation engine arrives in Phase 3.)
-- ---------------------------------------------------------------------
create function public.fleet_approve_assignment(p_request uuid, p_truck_code text, p_actor uuid, p_actor_kind text,
                                                p_asserted_by text, p_stale_s integer, p_max_active integer)
returns jsonb language plpgsql security invoker set search_path = public as $$
declare
  r public.fleet_collection_requests; t public.fleet_trucks; a public.fleet_assignments;
  v_tid uuid; v_reasons jsonb := '[]'::jsonb; v_active int; v_prev uuid;
begin
  if p_actor_kind is null or p_actor_kind not in ('USER', 'INTEGRATION') then
    return public.fleet_fail('VALIDATION_ERROR', 'actor_kind must be USER or INTEGRATION');
  end if;
  select id into v_tid from public.fleet_trucks where truck_code = p_truck_code;
  if v_tid is null then return public.fleet_fail('TRUCK_NOT_FOUND', 'Truck not found'); end if;

  select * into r from public.fleet_collection_requests where id = p_request for update;      -- 1. request
  if not found then return public.fleet_fail('REQUEST_NOT_FOUND', 'Request not found'); end if;

  select * into a from public.fleet_assignments
   where request_id = r.id and status in ('ASSIGNED', 'ACCEPTED', 'EN_ROUTE', 'ARRIVED');
  if found then
    if a.truck_id = v_tid then
      return jsonb_build_object('ok', true, 'idempotent_replay', true, 'assignment', public.fleet_assignment_json(a),
        'request', public.fleet_request_json(r), 'truck', (select public.fleet_truck_json(x) from public.fleet_trucks x where x.id = v_tid));
    end if;
    return public.fleet_fail('ALREADY_ASSIGNED', 'This request is already assigned to a truck');
  end if;
  if r.status = 'COLLECTED' then return public.fleet_fail('REQUEST_ALREADY_COLLECTED', 'This request has already been collected'); end if;
  if r.status not in ('OPEN', 'PENDING_APPROVAL', 'NO_TRUCK_AVAILABLE') then
    return public.fleet_fail('REQUEST_NOT_APPROVABLE', 'This request cannot be approved in status ' || r.status,
                             jsonb_build_object('status', r.status));
  end if;
  -- BR-15: the FIRST approval of a complaint must arrive through its source (Member 3's flow)
  if r.source_type = 'CITIZEN_COMPLAINT' and p_actor_kind = 'USER'
     and not exists (select 1 from public.fleet_assignments where request_id = r.id) then
    return public.fleet_fail('APPROVAL_VIA_SOURCE_REQUIRED', 'Approve citizen complaints from the complaint review page');
  end if;

  select * into t from public.fleet_trucks where id = v_tid for update;                       -- 2. truck

  if t.status <> 'ACTIVE' then
    v_reasons := v_reasons || jsonb_build_object('code', 'TRUCK_NOT_ACTIVE', 'message', 'Truck status is ' || t.status);
  end if;
  if t.last_gps_at is null or t.last_gps_at < now() - make_interval(secs => coalesce(p_stale_s, 120)) then
    v_reasons := v_reasons || jsonb_build_object('code', 'GPS_NOT_FRESH', 'message', 'No recent GPS position');
  end if;
  if t.driver_id is null or not exists (select 1 from public.profiles where id = t.driver_id and role = 'driver') then
    v_reasons := v_reasons || jsonb_build_object('code', 'NO_DRIVER', 'message', 'No driver is linked to this truck');
  end if;
  if not ((case when r.category = 'HAZARDOUS_WASTE' then 'HAZARDOUS' else 'GENERAL' end) = any (t.waste_types)) then
    v_reasons := v_reasons || jsonb_build_object('code', 'WASTE_TYPE_MISMATCH', 'message', 'Truck cannot carry this waste type');
  end if;
  select count(*) into v_active from public.fleet_assignments
   where truck_id = t.id and status in ('ASSIGNED', 'ACCEPTED', 'EN_ROUTE', 'ARRIVED');
  if v_active >= coalesce(p_max_active, 3) then
    v_reasons := v_reasons || jsonb_build_object('code', 'TOO_MANY_ASSIGNMENTS', 'message', 'Truck already has the maximum number of active tasks');
  end if;
  if jsonb_array_length(v_reasons) > 0 then
    return public.fleet_fail('TRUCK_NOT_ELIGIBLE', 'This truck is not eligible for the request', jsonb_build_object('reasons', v_reasons));
  end if;
  if t.max_capacity_kg - t.current_load_kg - t.reserved_kg < r.estimated_kg then
    return public.fleet_fail('INSUFFICIENT_CAPACITY', 'The truck does not have enough free capacity',
      jsonb_build_object('available_kg', t.max_capacity_kg - t.current_load_kg - t.reserved_kg, 'required_kg', r.estimated_kg));
  end if;

  -- writes: atomic conditional reservation (the CHECK constraint is the last line of defence)
  update public.fleet_trucks set reserved_kg = reserved_kg + r.estimated_kg
   where id = t.id and max_capacity_kg - current_load_kg - reserved_kg >= r.estimated_kg
  returning * into t;
  if not found then return public.fleet_fail('INSUFFICIENT_CAPACITY', 'The truck does not have enough free capacity'); end if;

  select id into v_prev from public.fleet_assignments where request_id = r.id order by created_at desc, id desc limit 1;
  insert into public.fleet_assignments (request_id, truck_id, status, reserved_kg, approved_by_kind, approved_by, asserted_by, supersedes_assignment_id)
  values (r.id, t.id, 'ASSIGNED', r.estimated_kg, p_actor_kind, case when p_actor_kind = 'USER' then p_actor end,
          left(p_asserted_by, 120), v_prev)
  returning * into a;
  update public.fleet_collection_requests set status = 'ASSIGNED' where id = r.id returning * into r;
  perform public.fleet_audit(p_actor, 'ASSIGNMENT_APPROVED', 'collection_request', r.id::text,
    jsonb_build_object('assignment_id', a.id, 'truck_id', t.truck_code, 'reserved_kg', a.reserved_kg,
                       'actor_kind', p_actor_kind, 'asserted_by', left(p_asserted_by, 120)));
  return jsonb_build_object('ok', true, 'idempotent_replay', false, 'assignment', public.fleet_assignment_json(a),
                            'request', public.fleet_request_json(r), 'truck', public.fleet_truck_json(t));
end $$;

-- ---------------------------------------------------------------------
-- 6. ASSIGNMENT LIFECYCLE
-- ---------------------------------------------------------------------
-- p_driver_id (when not null) is the authenticated driver: the assignment must belong to THEIR truck,
-- otherwise it is reported as not found. Legal moves: ASSIGNED->ACCEPTED|EN_ROUTE|DECLINED,
-- ACCEPTED->EN_ROUTE|DECLINED, EN_ROUTE->ARRIVED.  Same-state repeat = no-op.
create function public.fleet_transition_assignment(p_assignment uuid, p_to text, p_actor uuid, p_actor_kind text,
                                                   p_driver_id uuid, p_reason text)
returns jsonb language plpgsql security invoker set search_path = public as $$
declare a public.fleet_assignments; t public.fleet_trucks; r public.fleet_collection_requests; v_ok boolean;
begin
  if p_to is null or p_to not in ('ACCEPTED', 'EN_ROUTE', 'ARRIVED', 'DECLINED') then
    return public.fleet_fail('VALIDATION_ERROR', 'Unsupported target status');
  end if;
  select * into a from public.fleet_assignments where id = p_assignment;
  if not found then return public.fleet_fail('ASSIGNMENT_NOT_FOUND', 'Assignment not found'); end if;
  if p_driver_id is not null and not exists (select 1 from public.fleet_trucks where id = a.truck_id and driver_id = p_driver_id) then
    return public.fleet_fail('ASSIGNMENT_NOT_FOUND', 'Assignment not found');                    -- not yours = not found
  end if;
  -- replay or terminal: answer from what we read, no locks
  if a.status = p_to then
    return jsonb_build_object('ok', true, 'idempotent_replay', true, 'assignment', public.fleet_assignment_json(a));
  end if;
  if a.status in ('COMPLETED', 'CANCELLED', 'DECLINED') then
    return public.fleet_fail('INVALID_TRANSITION', 'The assignment is already ' || a.status, jsonb_build_object('status', a.status));
  end if;

  select * into r from public.fleet_collection_requests where id = a.request_id for update;      -- 1. request
  select * into t from public.fleet_trucks where id = a.truck_id for update;                     -- 2. truck
  select * into a from public.fleet_assignments where id = p_assignment for update;              -- 3. assignment (re-read)

  if a.status = p_to then
    return jsonb_build_object('ok', true, 'idempotent_replay', true, 'assignment', public.fleet_assignment_json(a));
  end if;
  v_ok := (p_to = 'ACCEPTED' and a.status = 'ASSIGNED')
       or (p_to = 'EN_ROUTE' and a.status in ('ASSIGNED', 'ACCEPTED'))
       or (p_to = 'ARRIVED'  and a.status = 'EN_ROUTE')
       or (p_to = 'DECLINED' and a.status in ('ASSIGNED', 'ACCEPTED'));
  if not v_ok then
    return public.fleet_fail('INVALID_TRANSITION', 'Cannot move from ' || a.status || ' to ' || p_to, jsonb_build_object('status', a.status));
  end if;

  if p_to = 'DECLINED' then
    perform public.fleet_release_assignment(a.id, 'DECLINED', coalesce(nullif(p_reason, ''), 'Declined by driver'), p_actor, p_actor_kind, 'OPEN');
    select * into a from public.fleet_assignments where id = a.id;
    return jsonb_build_object('ok', true, 'idempotent_replay', false, 'assignment', public.fleet_assignment_json(a));
  end if;

  update public.fleet_assignments set
    status = p_to,
    accepted_at = case when p_to = 'ACCEPTED' then now() else accepted_at end,
    en_route_at = case when p_to = 'EN_ROUTE' then now() else en_route_at end,
    arrived_at  = case when p_to = 'ARRIVED' then now() else arrived_at end
   where id = a.id returning * into a;

  if p_to = 'EN_ROUTE' and r.status = 'ASSIGNED' then
    update public.fleet_collection_requests
       set status = 'IN_PROGRESS',
           callback_pending = case when source_type = 'CITIZEN_COMPLAINT' then 'IN_PROGRESS' else callback_pending end,
           callback_attempts = case when source_type = 'CITIZEN_COMPLAINT' then 0 else callback_attempts end
     where id = r.id;
  end if;
  perform public.fleet_audit(p_actor, 'ASSIGNMENT_' || p_to, 'collection_request', r.id::text,
    jsonb_build_object('assignment_id', a.id, 'actor_kind', p_actor_kind));
  return jsonb_build_object('ok', true, 'idempotent_replay', false, 'assignment', public.fleet_assignment_json(a));
end $$;

-- Staff cancel of one assignment: releases the reservation once; the request returns to OPEN.
create function public.fleet_cancel_assignment(p_assignment uuid, p_reason text, p_actor uuid, p_actor_kind text)
returns jsonb language plpgsql security invoker set search_path = public as $$
declare a public.fleet_assignments; v_released numeric;
begin
  if p_reason is null or char_length(btrim(p_reason)) not between 1 and 500 then
    return public.fleet_fail('VALIDATION_ERROR', 'A reason (1-500 characters) is required');
  end if;
  select * into a from public.fleet_assignments where id = p_assignment;
  if not found then return public.fleet_fail('ASSIGNMENT_NOT_FOUND', 'Assignment not found'); end if;
  if a.status = 'CANCELLED' then
    return jsonb_build_object('ok', true, 'idempotent_replay', true, 'released_kg', 0, 'assignment', public.fleet_assignment_json(a));
  end if;
  if a.status in ('COMPLETED', 'DECLINED') then
    return public.fleet_fail('INVALID_TRANSITION', 'The assignment is already ' || a.status, jsonb_build_object('status', a.status));
  end if;

  perform 1 from public.fleet_collection_requests where id = a.request_id for update;           -- 1. request
  perform 1 from public.fleet_trucks where id = a.truck_id for update;                           -- 2. truck
  perform 1 from public.fleet_assignments where id = a.id for update;                            -- 3. assignment
  v_released := public.fleet_release_assignment(a.id, 'CANCELLED', p_reason, p_actor, p_actor_kind, 'OPEN');
  select * into a from public.fleet_assignments where id = p_assignment;
  if v_released = 0 and a.status <> 'CANCELLED' then
    return public.fleet_fail('INVALID_TRANSITION', 'The assignment is already ' || a.status, jsonb_build_object('status', a.status));
  end if;
  return jsonb_build_object('ok', true, 'idempotent_replay', v_released = 0, 'released_kg', v_released,
                            'assignment', public.fleet_assignment_json(a));
end $$;

-- Completion: release this assignment's reservation, add the ACTUAL weight to the load.
-- If it would not fit next to the truck's OTHER reservations nothing changes (no clamping): the driver
-- reports what fits plus leftover_kg, which opens a linked follow-up request in the same transaction.
create function public.fleet_complete_assignment(p_assignment uuid, p_actual_kg numeric, p_leftover_kg numeric,
                                                 p_actor uuid, p_actor_kind text, p_driver_id uuid)
returns jsonb language plpgsql security invoker set search_path = public as $$
declare
  a public.fleet_assignments; t public.fleet_trucks; r public.fleet_collection_requests; c public.fleet_collection_requests;
  v_new_reserved numeric; v_child jsonb := null;
begin
  if p_actual_kg is null or p_actual_kg <= 0 or p_actual_kg > 100000 then
    return public.fleet_fail('VALIDATION_ERROR', 'actual_kg must be greater than 0');
  end if;
  if p_leftover_kg is null or p_leftover_kg < 0 or p_leftover_kg > 5000 then
    return public.fleet_fail('VALIDATION_ERROR', 'leftover_kg must be between 0 and 5000');
  end if;
  select * into a from public.fleet_assignments where id = p_assignment;
  if not found then return public.fleet_fail('ASSIGNMENT_NOT_FOUND', 'Assignment not found'); end if;
  if p_driver_id is not null and not exists (select 1 from public.fleet_trucks where id = a.truck_id and driver_id = p_driver_id) then
    return public.fleet_fail('ASSIGNMENT_NOT_FOUND', 'Assignment not found');
  end if;
  if a.status = 'COMPLETED' then      -- replay: nothing changes (no double load)
    return jsonb_build_object('ok', true, 'idempotent_replay', true, 'assignment', public.fleet_assignment_json(a));
  end if;
  if a.status <> 'ARRIVED' then
    return public.fleet_fail('INVALID_TRANSITION', 'Only an arrived assignment can be completed (status is ' || a.status || ')',
                             jsonb_build_object('status', a.status));
  end if;

  perform 1 from public.fleet_collection_requests                                                -- 1. request(s): chain root + this one,
   where id in (public.fleet_chain_root(a.request_id), a.request_id) order by id for update;    --    in id order (no lost COLLECTED callback)
  select * into r from public.fleet_collection_requests where id = a.request_id for update;
  select * into t from public.fleet_trucks where id = a.truck_id for update;                     -- 2. truck
  select * into a from public.fleet_assignments where id = p_assignment for update;              -- 3. assignment (re-read)
  if a.status = 'COMPLETED' then
    return jsonb_build_object('ok', true, 'idempotent_replay', true, 'assignment', public.fleet_assignment_json(a));
  end if;
  if a.status <> 'ARRIVED' then
    return public.fleet_fail('INVALID_TRANSITION', 'Only an arrived assignment can be completed (status is ' || a.status || ')',
                             jsonb_build_object('status', a.status));
  end if;

  v_new_reserved := t.reserved_kg - a.reserved_kg;
  if t.current_load_kg + p_actual_kg + v_new_reserved > t.max_capacity_kg then
    return public.fleet_fail('LOAD_EXCEEDS_CAPACITY', 'That weight does not fit in the truck; enter what fits and report the leftover',
      jsonb_build_object('max_actual_kg', greatest(t.max_capacity_kg - t.current_load_kg - v_new_reserved, 0),
                         'current_load_kg', t.current_load_kg, 'other_reserved_kg', v_new_reserved));
  end if;

  update public.fleet_trucks set reserved_kg = v_new_reserved, current_load_kg = current_load_kg + p_actual_kg
   where id = t.id returning * into t;
  update public.fleet_assignments set status = 'COMPLETED', actual_kg = p_actual_kg, leftover_kg = nullif(p_leftover_kg, 0),
         completed_at = now() where id = a.id returning * into a;
  update public.fleet_collection_requests set status = 'COLLECTED' where id = r.id returning * into r;

  if p_leftover_kg > 0 then
    insert into public.fleet_collection_requests
      (source_type, source_id, reference, lat, lon, area, address, category, priority, estimated_kg, estimated_kg_source,
       parent_request_id)
    values ('DRIVER_ASSISTANCE', gen_random_uuid()::text, r.reference, r.lat, r.lon, r.area, r.address, r.category,
            r.priority, p_leftover_kg, 'DRIVER', r.id)
    returning * into c;
    v_child := public.fleet_request_json(c);
  end if;
  perform public.fleet_mark_chain_collected(r.id);                 -- Member 3 hears COLLECTED only once nothing is left
  perform public.fleet_audit(p_actor, 'ASSIGNMENT_COMPLETED', 'collection_request', r.id::text,
    jsonb_build_object('assignment_id', a.id, 'estimated_kg', a.reserved_kg, 'actual_kg', p_actual_kg,
                       'leftover_kg', p_leftover_kg, 'actor_kind', p_actor_kind));
  select * into r from public.fleet_collection_requests where id = r.id;
  return jsonb_build_object('ok', true, 'idempotent_replay', false, 'assignment', public.fleet_assignment_json(a),
                            'request', public.fleet_request_json(r), 'truck', public.fleet_truck_json(t), 'leftover_request', v_child);
end $$;

-- ---------------------------------------------------------------------
-- 7. DRIVER ASSISTANCE  (never touches the original assignment or its reservation)
-- ---------------------------------------------------------------------
create function public.fleet_create_assistance(p_assignment uuid, p_driver_id uuid, p_kind text, p_extra_kg numeric, p_note text)
returns jsonb language plpgsql security invoker set search_path = public as $$
declare a public.fleet_assignments; r public.fleet_collection_requests; c public.fleet_collection_requests;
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
  select * into a from public.fleet_assignments where id = p_assignment;
  if not found or p_driver_id is null
     or not exists (select 1 from public.fleet_trucks where id = a.truck_id and driver_id = p_driver_id) then
    return public.fleet_fail('ASSIGNMENT_NOT_FOUND', 'Assignment not found');
  end if;
  if a.status not in ('ASSIGNED', 'ACCEPTED', 'EN_ROUTE', 'ARRIVED') then
    return public.fleet_fail('INVALID_TRANSITION', 'The assignment is no longer active', jsonb_build_object('status', a.status));
  end if;
  select * into r from public.fleet_collection_requests where id = a.request_id;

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
-- 8. CALLBACK OUTBOX ACK (compare-and-clear): only clears the status that was actually delivered
-- ---------------------------------------------------------------------
create function public.fleet_ack_callback(p_request uuid, p_sent text, p_delivered boolean)
returns jsonb language plpgsql security invoker set search_path = public as $$
declare v_rows int;
begin
  if p_sent is null or p_sent not in ('IN_PROGRESS', 'COLLECTED') then
    return public.fleet_fail('VALIDATION_ERROR', 'Unsupported callback status');
  end if;
  if coalesce(p_delivered, false) then
    update public.fleet_collection_requests set callback_pending = null
     where id = p_request and callback_pending = p_sent;
  else
    update public.fleet_collection_requests set callback_attempts = callback_attempts + 1
     where id = p_request and callback_pending = p_sent;
  end if;
  get diagnostics v_rows = row_count;
  return jsonb_build_object('ok', true, 'updated', v_rows > 0);
end $$;

-- ---------------------------------------------------------------------
-- 9. PRIVILEGES: every fleet_% function (helpers included) is backend-only.
--    Derived from the catalog so a function added later cannot be forgotten.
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
