// Member 2 (fleet / dispatch) database tests, run on a throwaway Postgres (PGlite).
// Applies the stub, Member 3's migration 001, then 002 and the demo seed.
// Run:  cd supabase/tests && npm test
//
// LIMITS (be honest): PGlite is a single connection, so this proves constraints,
// privileges and the seed - NOT true parallel races or Supabase's real schema cache.
import { PGlite } from '@electric-sql/pglite'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { after, before, describe, test } from 'node:test'

const read = (file) => readFileSync(new URL(file, import.meta.url), 'utf8')
const stub = read('./supabase_stub.sql')
const m001 = read('../migrations/001_member3_citizen_portal.sql')
const m002 = read('../migrations/002_member2_fleet_dispatch.sql')
const m003 = read('../migrations/003_member2_fleet_operations.sql')
const m010 = read('../migrations/010_member2_smart_bin_request_identity.sql')
const seed = read('../seed/fleet_demo_seed.sql')

// Older Supabase projects auto-grant everything on new objects (and newer ones nothing).
// Functions are also emulated here: Postgres grants EXECUTE to PUBLIC by default.
const AUTO_GRANTS = `
  alter default privileges in schema public grant all on tables to anon, authenticated, service_role;
  alter default privileges in schema public grant execute on functions to anon, authenticated;`

const T1 = 'f1ee7000-0000-4000-8000-000000000001'
const T2 = 'f1ee7000-0000-4000-8000-000000000002'

for (const [label, setup] of [['with automatic grants', AUTO_GRANTS], ['without automatic grants', '']]) {
  describe(`fleet schema ${label}`, () => {
    let db
    const rows = async (sql, params) => (await db.query(sql, params)).rows
    const one = async (sql, params) => (await rows(sql, params))[0]
    const count = async (table) => Number((await one(`select count(*)::int as n from public.${table}`)).n)

    // Run something inside a transaction that is always rolled back (tests stay independent)
    async function rolledBack(fn) {
      await db.exec('begin')
      try { return await fn() } finally { await db.exec('rollback') }
    }
    const rejects = (sql, params, pattern) => rolledBack(() => assert.rejects(db.query(sql, params), pattern))

    // Run a query as a browser role would (service_role included)
    async function as(role, sql) {
      await db.exec('begin')
      try {
        await db.exec(`set local role ${role}`)
        return (await db.query(sql)).rows
      } finally {
        await db.exec('rollback')
      }
    }

    const invariants = () => rows('select * from public.fleet_check_invariants()')

    const newRequest = (sourceId, extra = {}) => {
      const r = { source_type: 'SMART_BIN', status: 'OPEN', category: 'OVERFLOWING_BIN', lat: 12.97, lon: 77.6, kg: 50, ...extra }
      return db.query(
        `insert into public.fleet_collection_requests (source_type, source_id, lat, lon, category, estimated_kg, status)
         values ($1, $2, $3, $4, $5, $6, $7) returning id, public_id`,
        [r.source_type, sourceId, r.lat, r.lon, r.category, r.kg, r.status])
    }

    before(async () => {
      db = new PGlite()
      await db.exec(stub)
      await db.exec(setup)
      await db.exec(m001)
      await db.exec(m002)
      await db.exec(m003)
      await db.exec(seed)
    })
    after(() => db.close())

    test('migration 002 and the seed can be run a second time', async () => {
      await db.exec(m002)
      await db.exec(m003)
      const before = [await count('fleet_trucks'), await count('fleet_collection_requests'), await count('fleet_assignments')]
      await db.exec(seed)
      await db.exec(seed)
      const after = [await count('fleet_trucks'), await count('fleet_collection_requests'), await count('fleet_assignments')]
      assert.deepEqual(before, [3, 4, 3])
      assert.deepEqual(after, before)
      assert.deepEqual(await invariants(), [])
    })

    test('seed matches the approved demo dataset', async () => {
      const trucks = await rows(
        `select truck_code, home_area, max_capacity_kg::float as max, current_load_kg::float as load,
                reserved_kg::float as reserved, status, last_lat, last_lon
         from public.fleet_trucks order by truck_code`)
      assert.deepEqual(trucks.map((t) => [t.truck_code, t.home_area, t.max, t.load, t.reserved, t.status]), [
        ['TR-001', 'Indiranagar', 500, 450, 0, 'ACTIVE'],
        ['TR-002', 'Ulsoor', 500, 200, 100, 'ACTIVE'],
        ['TR-003', 'Domlur', 500, 100, 50, 'ACTIVE'],
      ])
      assert.deepEqual([trucks[1].last_lat, trucks[1].last_lon], [12.9805, 77.634])
      const primary = await one(`select estimated_kg::float as kg, status, area from public.fleet_collection_requests where public_id = 'DR-4004'`)
      assert.deepEqual(primary, { kg: 180, status: 'OPEN', area: 'Indiranagar' })
      assert.deepEqual(await invariants(), [])
    })

    test('seed GPS is fresh on every run (never stale for the demo)', async () => {
      await db.exec(seed)
      const ages = await rows(`select extract(epoch from (now() - last_gps_at))::float as age from public.fleet_trucks`)
      assert.ok(ages.every((a) => a.age < 30), JSON.stringify(ages))
    })

    test('re-seeding does not reset load or reserved capacity', async () => {
      await db.exec(`update public.fleet_trucks set current_load_kg = 460 where truck_code = 'TR-001'`)
      await db.exec(seed)
      assert.equal((await one(`select current_load_kg::float as l from public.fleet_trucks where truck_code = 'TR-001'`)).l, 460)
      await db.exec(`update public.fleet_trucks set current_load_kg = 450 where truck_code = 'TR-001'`)
    })

    // ------------------------------------------------ capacity invariants
    test('load + reserved may not exceed max capacity', () =>
      rejects(`update public.fleet_trucks set reserved_kg = 100 where truck_code = 'TR-001'`, [], /fleet_trucks_capacity_invariant/))

    test('load and reserved may not be negative, capacity must be positive', async () => {
      await rejects(`update public.fleet_trucks set current_load_kg = -1 where truck_code = 'TR-001'`, [], /check constraint/)
      await rejects(`update public.fleet_trucks set reserved_kg = -1 where truck_code = 'TR-001'`, [], /check constraint/)
      await rejects(`update public.fleet_trucks set max_capacity_kg = 0 where truck_code = 'TR-001'`, [], /check constraint/)
    })

    test('weights keep two decimals', async () => {
      await rolledBack(async () => {
        await db.exec(`update public.fleet_trucks set current_load_kg = 100.126 where truck_code = 'TR-003'`)
        assert.equal((await one(`select current_load_kg::text as l from public.fleet_trucks where truck_code = 'TR-003'`)).l, '100.13')
      })
    })

    test('truck code, waste types and status are validated', async () => {
      const ins = (code, extra = '') => `insert into public.fleet_trucks (truck_code, registration, max_capacity_kg ${extra ? ',' + extra.split('=')[0] : ''})
        values ('${code}', 'KA-REG-${code}', 100 ${extra ? ',' + extra.split('=')[1] : ''})`
      await rejects(ins('bad code'), [], /check constraint/)
      await rejects(ins('TR-9', `waste_types=array['LIQUID']`), [], /check constraint/)
      await rejects(ins('TR-9', `status='BROKEN'`), [], /check constraint/)
      await rejects(`insert into public.fleet_trucks (truck_code, registration, max_capacity_kg) values ('TR-001', 'KA-X-1', 100)`, [], /unique/)
    })

    // ------------------------------------------------ coordinates, timestamps
    test('coordinates are range-checked on trucks, history and requests', async () => {
      await rejects(`update public.fleet_trucks set last_lat = 91 where truck_code = 'TR-001'`, [], /check constraint/)
      await rejects(`update public.fleet_trucks set last_lon = 181 where truck_code = 'TR-001'`, [], /check constraint/)
      await rejects(`insert into public.fleet_truck_locations (truck_id, lat, lon, recorded_at, source) values ($1, -91, 77, now() - interval '1 second', 'API')`, [T1], /check constraint/)
      await rejects(`insert into public.fleet_collection_requests (source_type, source_id, lat, lon, category, estimated_kg) values ('SMART_BIN', 'BADLAT', 12, 181, 'OTHER', 10)`, [], /check constraint/)
    })

    test('a GPS position is all-or-nothing and history cannot be future-dated', async () => {
      await rejects(`update public.fleet_trucks set last_lat = null where truck_code = 'TR-001'`, [], /fleet_trucks_gps_complete/)
      await rejects(`insert into public.fleet_truck_locations (truck_id, lat, lon, recorded_at, received_at, source)
        values ($1, 12.9, 77.6, now() + interval '1 hour', now(), 'SIMULATOR')`, [T1], /fleet_truck_locations_not_future/)
      await rolledBack(async () => {
        await db.query(`insert into public.fleet_truck_locations (truck_id, lat, lon, recorded_at, source) values ($1, 12.9, 77.6, now() - interval '1 second', 'SIMULATOR')`, [T1])
        assert.equal(await count('fleet_truck_locations'), 1)
      })
    })

    test('timestamps are timestamptz (UTC instants)', async () => {
      const cols = await rows(`select table_name, column_name, data_type from information_schema.columns
        where table_schema = 'public' and table_name like 'fleet\\_%' and column_name like '%\\_at'`)
      assert.ok(cols.length >= 15)
      assert.ok(cols.every((c) => c.data_type === 'timestamp with time zone'), JSON.stringify(cols.filter((c) => c.data_type !== 'timestamp with time zone')))
    })

    // ------------------------------------------------ idempotency and relationships
    test('request source ids are unique while live, reusable after COLLECTED', async () => {
      await rolledBack(async () => {
        await newRequest('BIN-X')
        await db.exec('savepoint s1')
        await assert.rejects(newRequest('BIN-X'), /fleet_requests_source_uidx/)
        await db.exec('rollback to savepoint s1')
        // same id from another source type is a different request
        await newRequest('BIN-X', { source_type: 'CITIZEN_COMPLAINT' })
        // once collected, the bin can be requested again
        await db.exec(`update public.fleet_collection_requests set status = 'COLLECTED' where source_id = 'BIN-X' and source_type = 'SMART_BIN'`)
        await newRequest('BIN-X')
        // idempotent upsert must repeat the index predicate (THIS database is 001-003 only; with migration 010 the predicate is the
        // SMART_BIN-aware one: see the last test of this block and fleet_smart_bin_010.test.mjs)
        await db.query(`insert into public.fleet_collection_requests (source_type, source_id, lat, lon, category, estimated_kg)
          values ('SMART_BIN', 'BIN-X', 12, 77, 'OTHER', 10)
          on conflict (source_type, source_id) where status <> 'COLLECTED' do nothing`)
        assert.equal((await one(`select count(*)::int as n from public.fleet_collection_requests where source_id = 'BIN-X' and source_type = 'SMART_BIN'`)).n, 2)
      })
    })

    test('public ids come from the sequence starting at 5001, above seed ids', async () => {
      await rolledBack(async () => {
        const { public_id } = (await newRequest('SEQ-1')).rows[0]
        assert.match(public_id, /^DR-\d+$/)
        assert.ok(Number(public_id.slice(3)) >= 5001)
      })
    })

    test('serious-incident categories can never become collection requests', async () => {
      for (const category of ['SUSPICIOUS_OBJECT', 'POSSIBLE_HUMAN_REMAINS', 'BIOMEDICAL_WASTE', 'CHEMICAL_HAZARD']) {
        await rejects(`insert into public.fleet_collection_requests (source_type, source_id, lat, lon, category, estimated_kg)
          values ('CITIZEN_COMPLAINT', 'INC-1', 12, 77, '${category}', 10)`, [], /check constraint/)
      }
      await rolledBack(() => newRequest('HAZ-1', { category: 'HAZARDOUS_WASTE' }))
    })

    test('request estimates must be positive and sources valid', async () => {
      await rejects(`insert into public.fleet_collection_requests (source_type, source_id, lat, lon, category, estimated_kg) values ('SMART_BIN', 'Z', 12, 77, 'OTHER', 0)`, [], /check constraint/)
      await rejects(`insert into public.fleet_collection_requests (source_type, source_id, lat, lon, category, estimated_kg) values ('FAX', 'Z', 12, 77, 'OTHER', 5)`, [], /check constraint/)
    })

    test('only one active assignment per request', async () => {
      await rolledBack(async () => {
        await assert.rejects(
          db.query(`insert into public.fleet_assignments (request_id, truck_id, reserved_kg, approved_by_kind)
            values ('f1ee7000-0000-4000-8000-000000000102', $1, 10, 'USER')`, [T1]),
          /fleet_assignments_one_active_uidx/)
      })
      await rolledBack(async () => {
        await db.exec(`update public.fleet_assignments set status = 'CANCELLED' where id = 'f1ee7000-0000-4000-8000-000000000202'`)
        await db.query(`insert into public.fleet_assignments (request_id, truck_id, reserved_kg, approved_by_kind)
          values ('f1ee7000-0000-4000-8000-000000000102', $1, 10, 'USER')`, [T1])
      })
    })

    test('assignment rules: positive reservation, completion needs actual weight', async () => {
      await rejects(`insert into public.fleet_assignments (request_id, truck_id, reserved_kg, approved_by_kind, status)
        values ('f1ee7000-0000-4000-8000-000000000104', $1, 0, 'USER', 'CANCELLED')`, [T1], /check constraint/)
      await rejects(`update public.fleet_assignments set status = 'COMPLETED' where id = 'f1ee7000-0000-4000-8000-000000000202'`, [], /fleet_assignments_completed_has_actual/)
    })

    test('a driver can drive only one truck', async () => {
      await rolledBack(async () => {
        const p = (await one(`insert into auth.users (email) values ('drv@x.com') returning id`)).id
        await db.query(`update public.profiles set role = 'driver' where id = $1`, [p])
        await db.query(`update public.fleet_trucks set driver_id = $1 where id = $2`, [p, T1])
        await assert.rejects(db.query(`update public.fleet_trucks set driver_id = $1 where id = $2`, [p, T2]), /fleet_trucks_driver_uidx/)
      })
    })

    test('an assistance request for extra waste must say how much', async () => {
      await rejects(`insert into public.fleet_assistance_requests (assignment_id, kind) values ('f1ee7000-0000-4000-8000-000000000202', 'EXTRA_WASTE')`, [], /fleet_assistance_extra_needs_kg/)
      await rolledBack(() => db.query(`insert into public.fleet_assistance_requests (assignment_id, kind, note) values ('f1ee7000-0000-4000-8000-000000000202', 'BREAKDOWN', 'flat tyre')`))
    })

    // ------------------------------------------------ invariant checker
    test('fleet_check_invariants detects reserved-capacity drift', async () => {
      await rolledBack(async () => {
        await db.exec(`update public.fleet_trucks set reserved_kg = 150 where truck_code = 'TR-002'`) // valid per CHECK, but no assignment backs it
        const found = await invariants()
        assert.equal(found.length, 1)
        assert.equal(found[0].truck_code, 'TR-002')
        assert.equal(found[0].problem, 'RESERVED_KG_MISMATCH')
        assert.deepEqual([Number(found[0].expected_kg), Number(found[0].actual_kg)], [100, 150])
      })
      assert.deepEqual(await invariants(), [])
    })

    // ------------------------------------------------ browser cannot reach fleet data
    test('anon and authenticated can read and write nothing in fleet_* tables', async () => {
      const tables = ['fleet_trucks', 'fleet_truck_locations', 'fleet_collection_requests', 'fleet_assignments', 'fleet_assistance_requests']
      for (const role of ['anon', 'authenticated']) {
        for (const t of tables) {
          await assert.rejects(as(role, `select * from public.${t}`), /permission denied/, `${role} read ${t}`)
          await assert.rejects(as(role, `delete from public.${t}`), /permission denied/, `${role} delete ${t}`)
        }
        await assert.rejects(as(role, `select nextval('public.fleet_request_seq')`), /permission denied/)
      }
    })

    test('RLS is enabled on every fleet table', async () => {
      const r = await rows(`select relname, relrowsecurity from pg_class where relname like 'fleet\\_%' and relkind = 'r'`)
      assert.equal(r.length, 5)
      assert.ok(r.every((x) => x.relrowsecurity))
      assert.equal((await rows(`select 1 from pg_policies where tablename like 'fleet\\_%'`)).length, 0)
    })

    test('the backend role can write GPS history (identity column) in both grant modes', async () => {
      await db.exec('begin')
      try {
        await db.exec('set local role service_role')
        await db.query(`insert into public.fleet_truck_locations (truck_id, lat, lon, recorded_at, source)
          values ($1, 12.9, 77.6, now() - interval '1 second', 'SIMULATOR')`, [T1])
      } finally { await db.exec('rollback') }
    })

    test('re-running migration 001 afterwards does not re-expose or clobber fleet objects', async () => {
      await db.exec(m001)
      await db.exec(seed)
      const r = await rows(`select relname, relrowsecurity from pg_class where relname like 'fleet\\_%' and relkind = 'r'`)
      assert.equal(r.length, 5)
      assert.ok(r.every((x) => x.relrowsecurity))
      assert.equal((await rows(`select 1 from pg_policies where tablename like 'fleet\\_%'`)).length, 0)
      for (const role of ['anon', 'authenticated']) {
        await assert.rejects(as(role, 'select * from public.fleet_trucks'), /permission denied/)
        assert.equal((await one(`select has_function_privilege('${role}', 'public.fleet_check_invariants()', 'execute') as ok`)).ok, false)
      }
      assert.deepEqual(await invariants(), [])
    })

    test('the backend role can read and write', async () => {
      assert.equal((await as('service_role', 'select * from public.fleet_trucks')).length, 3)
      await db.exec('begin')
      try {
        await db.exec('set local role service_role')
        await db.query(`insert into public.fleet_collection_requests (source_type, source_id, lat, lon, category, estimated_kg) values ('SMART_BIN', 'SVC-1', 12, 77, 'OTHER', 5)`)
      } finally { await db.exec('rollback') }
    })

    test('fleet functions are not executable by browser roles', async () => {
      const fns = await rows(`select p.oid::regprocedure::text as sig from pg_proc p join pg_namespace n on n.oid = p.pronamespace
        where n.nspname = 'public' and p.proname like 'fleet\\_%'`)
      assert.ok(fns.length >= 1)
      for (const { sig } of fns) {
        for (const role of ['anon', 'authenticated']) {
          assert.equal((await one(`select has_function_privilege('${role}', '${sig}', 'execute') as ok`)).ok, false, `${role} must not execute ${sig}`)
        }
        assert.equal((await one(`select has_function_privilege('service_role', '${sig}', 'execute') as ok`)).ok, true)
      }
      await assert.rejects(as('authenticated', 'select * from public.fleet_check_invariants()'), /permission denied/)
    })

    test('with migration 010 on top of 001-003 the idempotent upsert must repeat the NEW predicate (the old one is no longer inferred)', async () => {
      const fresh = new PGlite()
      try {
        await fresh.exec(stub); await fresh.exec(setup)
        for (const m of [m001, m002, m003, m010]) await fresh.exec(m)
        const upsert = (predicate, id) => fresh.query(`insert into public.fleet_collection_requests (source_type, source_id, lat, lon, category, estimated_kg)
          values ('SMART_BIN', $1, 12, 77, 'OTHER', 10) on conflict (source_type, source_id) where ${predicate} do nothing`, [id])
        await assert.rejects(upsert(`status <> 'COLLECTED'`, 'BIN-X'), (e) => e.code === '42P10')
        await upsert(`status <> 'COLLECTED' and not (source_type = 'SMART_BIN' and status = 'CANCELLED')`, 'BIN-X')
        await upsert(`status <> 'COLLECTED' and not (source_type = 'SMART_BIN' and status = 'CANCELLED')`, 'BIN-X')      // idempotent: still one row
        assert.equal((await fresh.query(`select count(*)::int n from public.fleet_collection_requests where source_id = 'BIN-X'`)).rows[0].n, 1)
        await fresh.exec(`update public.fleet_collection_requests set status = 'CANCELLED' where source_id = 'BIN-X'`)
        await upsert(`status <> 'COLLECTED' and not (source_type = 'SMART_BIN' and status = 'CANCELLED')`, 'BIN-X')      // a cancelled bin row no longer holds the key
        assert.equal((await fresh.query(`select count(*)::int n from public.fleet_collection_requests where source_id = 'BIN-X'`)).rows[0].n, 2)
      } finally { await fresh.close() }
    })
  })
}
