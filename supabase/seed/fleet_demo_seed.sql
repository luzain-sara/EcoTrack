-- =====================================================================
-- SmartWaste — Member 2 DEMO SEED  (FICTIONAL DATA — not real vehicles,
-- people, bins or surveyed locations; coordinates only approximate the
-- named Bengaluru localities.)
--
-- DEVELOPMENT / DEMO ONLY. Do not run against a shared or production
-- database without the team's agreement.  Requires migrations 001 and 002.
--
-- Repeatable: every row has a FIXED id and is inserted with
-- ON CONFLICT (id) DO NOTHING (a business-key conflict target would not
-- catch COLLECTED requests, because the partial unique index excludes them).
-- Truck GPS is refreshed to now() on every run so the demo trucks are
-- never stale; load/reserved are NOT touched on re-run.
--
-- Public ids DR-4001..DR-4004 sit below the DR sequence start (5001).
-- Drivers are NOT linked here (driver_id stays NULL): link real driver
-- accounts after sign-up (docs/member2, decision D7).
-- =====================================================================

-- ---- trucks ---------------------------------------------------------
insert into public.fleet_trucks
  (id, truck_code, registration, max_capacity_kg, current_load_kg, reserved_kg, status,
   waste_types, home_area, last_lat, last_lon, last_gps_at, last_gps_source)
values
  ('f1ee7000-0000-4000-8000-000000000001', 'TR-001', 'KA-01-FD-0001', 500, 450,   0, 'ACTIVE',
   array['GENERAL'], 'Indiranagar', 12.9719, 77.6412, now(), 'SIMULATOR'),
  ('f1ee7000-0000-4000-8000-000000000002', 'TR-002', 'KA-01-FD-0002', 500, 200, 100, 'ACTIVE',
   array['GENERAL'], 'Ulsoor',      12.9805, 77.6340, now(), 'SIMULATOR'),
  ('f1ee7000-0000-4000-8000-000000000003', 'TR-003', 'KA-01-FD-0003', 500, 100,  50, 'ACTIVE',
   array['GENERAL'], 'Domlur',      12.9609, 77.6387, now(), 'SIMULATOR')
on conflict (id) do update
  set last_lat = excluded.last_lat, last_lon = excluded.last_lon,
      last_gps_at = now(), last_gps_source = excluded.last_gps_source;

-- ---- collection requests -------------------------------------------
-- DR-4001  TR-001's earlier bin job, already COLLECTED (its weight is inside the 450 kg load)
-- DR-4002  100 kg job in Ulsoor, ASSIGNED to TR-002
-- DR-4003   50 kg job in Domlur, ASSIGNED to TR-003
-- DR-4004  the PRIMARY scenario request: 180 kg overflow in Indiranagar, still OPEN
--          (SMART_BIN so it can be approved from the dashboard — BR-15 only
--          restricts the first approval of CITIZEN_COMPLAINT requests)
insert into public.fleet_collection_requests
  (id, public_id, source_type, source_id, reference, lat, lon, area, address, category, priority,
   estimated_kg, estimated_kg_source, status)
values
  ('f1ee7000-0000-4000-8000-000000000101', 'DR-4001', 'SMART_BIN', 'DEMO-BIN-IND-01', 'DEMO-BIN-IND-01',
   12.9784, 77.6408, 'Indiranagar', 'Demo bin, Indiranagar (fictional)', 'OVERFLOWING_BIN', 'HIGH',
   120, 'PROVIDED', 'COLLECTED'),
  ('f1ee7000-0000-4000-8000-000000000102', 'DR-4002', 'SMART_BIN', 'DEMO-BIN-ULS-01', 'DEMO-BIN-ULS-01',
   12.9825, 77.6190, 'Ulsoor', 'Demo bin, Ulsoor (fictional)', 'OVERFLOWING_BIN', 'MEDIUM',
   100, 'PROVIDED', 'ASSIGNED'),
  ('f1ee7000-0000-4000-8000-000000000103', 'DR-4003', 'SMART_BIN', 'DEMO-BIN-DOM-01', 'DEMO-BIN-DOM-01',
   12.9560, 77.6420, 'Domlur', 'Demo bin, Domlur (fictional)', 'OVERFLOWING_BIN', 'MEDIUM',
    50, 'PROVIDED', 'ASSIGNED'),
  ('f1ee7000-0000-4000-8000-000000000104', 'DR-4004', 'SMART_BIN', 'DEMO-BIN-IND-02', 'DEMO-BIN-IND-02',
   12.9784, 77.6408, 'Indiranagar', 'Demo overflow, Indiranagar (fictional)', 'OVERFLOWING_BIN', 'MEDIUM',
   180, 'PROVIDED', 'OPEN')
on conflict (id) do nothing;

-- ---- assignments (reserved_kg must equal trucks.reserved_kg: checked by fleet_check_invariants) ----
insert into public.fleet_assignments
  (id, request_id, truck_id, status, reserved_kg, actual_kg, approved_by_kind,
   assigned_at, completed_at)
values
  ('f1ee7000-0000-4000-8000-000000000201', 'f1ee7000-0000-4000-8000-000000000101',
   'f1ee7000-0000-4000-8000-000000000001', 'COMPLETED', 120, 120, 'USER',
   now() - interval '3 hours', now() - interval '1 hour'),
  ('f1ee7000-0000-4000-8000-000000000202', 'f1ee7000-0000-4000-8000-000000000102',
   'f1ee7000-0000-4000-8000-000000000002', 'ASSIGNED', 100, null, 'USER', now(), null),
  ('f1ee7000-0000-4000-8000-000000000203', 'f1ee7000-0000-4000-8000-000000000103',
   'f1ee7000-0000-4000-8000-000000000003', 'ASSIGNED',  50, null, 'USER', now(), null)
on conflict (id) do nothing;
