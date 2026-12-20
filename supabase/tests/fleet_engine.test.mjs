// Member 2 Phase 3: migration 004 (recommendation persistence + callback parking) and the shared
// eligibility vectors (fleet_vectors.json), which the Python tests also run. Throwaway Postgres (PGlite),
// every test inside a rolled-back transaction. One connection only: no parallel-race claims are made here.
import { PGlite } from '@electric-sql/pglite'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { after, before, describe, test } from 'node:test'

const read = (f) => readFileSync(new URL(f, import.meta.url), 'utf8')
const [stub, m001, m002, m003, m004, m007, seed] = [
  './supabase_stub.sql', '../migrations/001_member3_citizen_portal.sql', '../migrations/002_member2_fleet_dispatch.sql',
  '../migrations/003_member2_fleet_operations.sql', '../migrations/004_member2_dispatch_engine.sql', '../migrations/007_member2_quote_guard_and_callback_recovery.sql', '../seed/fleet_demo_seed.sql'].map(read)
const vectors = JSON.parse(read('./fleet_vectors.json'))

const AUTO_GRANTS = `
  alter default privileges in schema public grant all on tables to anon, authenticated, service_role;
  alter default privileges in schema public grant execute on functions to anon, authenticated;`
const T2 = 'f1ee7000-0000-4000-8000-000000000002'
const T3 = 'f1ee7000-0000-4000-8000-000000000003'
const REQ_PRIMARY = 'f1ee7000-0000-4000-8000-000000000104'

for (const [label, setup] of [['with automatic grants', AUTO_GRANTS], ['without automatic grants', '']]) {
  describe(`dispatch engine ${label}`, () => {
    let db, drv, drv2, citizen
    const rows = async (sql, p) => (await db.query(sql, p)).rows
    const one = async (sql, p) => (await rows(sql, p))[0]
    async function tx(fn) {
      await db.exec('begin')
      try { await db.exec('set local role service_role'); return await fn() } finally { await db.exec('rollback') }
    }
    const call = async (name, ...args) =>
      (await one(`select public.${name}(${args.map((_, i) => `$${i + 1}`).join(', ')}) as r`, args)).r
    const invariants = () => rows('select * from public.fleet_check_invariants()')
    const fleetState = async () => JSON.stringify([
      await rows('select id, current_load_kg, reserved_kg, status from public.fleet_trucks order by id'),
      await rows('select id, status, reserved_kg from public.fleet_assignments order by id')])
    const request = (id) => one('select * from public.fleet_collection_requests where id = $1', [id])

    before(async () => {
      db = new PGlite()
      await db.exec(stub); await db.exec(setup); await db.exec(m001); await db.exec(m002); await db.exec(m003); await db.exec(m004); await db.exec(m007); await db.exec(seed)
      const mk = async (email, role) => {
        const id = (await one(`insert into auth.users (email) values ($1) returning id`, [email])).id
        await db.query('update public.profiles set role = $2 where id = $1', [id, role]); return id
      }
      drv = await mk('d@x.com', 'driver'); drv2 = await mk('d2@x.com', 'driver'); citizen = await mk('c@x.com', 'citizen')
    })
    after(() => db.close())

    test('migration 004 can be applied twice and leaves the privilege rule intact', async () => {
      await db.exec(m004); await db.exec(m004)
      for (const fn of ['fleet_save_recommendation', 'fleet_callback_giveup', 'fleet_approve_quoted'])
        assert.equal((await rows(`select 1 from pg_proc where proname = $1`, [fn])).length, 1, `${fn} must exist exactly once`)
    })

    test('the new functions are backend-only', () => tx(async () => {
      for (const role of ['anon', 'authenticated']) {
        await db.exec(`set local role ${role}`)
        for (const sql of [`select public.fleet_save_recommendation('${REQ_PRIMARY}'::uuid, '{}'::jsonb, null, false)`,
                           `select public.fleet_callback_giveup('${REQ_PRIMARY}'::uuid, 'COLLECTED', 'x')`,
                           `select public.fleet_approve_quoted('${REQ_PRIMARY}'::uuid, null, null, null, 'USER', 'x', 120, 3)`])
        {
          await db.exec('savepoint s')
          await assert.rejects(() => db.query(sql), /permission denied/i, `${role}: ${sql}`)
          await db.exec('rollback to savepoint s')
        }
        await db.exec('reset role'); await db.exec('set local role service_role')
      }
    }))

    // ------------------------------------------------------------ fleet_save_recommendation
    test('saving a recommendation sets status, truck, snapshot, time and never touches capacity (BR-02)', () => tx(async () => {
      const before = await fleetState()
      const r = await call('fleet_save_recommendation', REQ_PRIMARY, JSON.stringify({ candidates: [{ truck_id: 'TR-002' }] }), 'TR-002', false)
      assert.equal(r.ok, true, JSON.stringify(r)); assert.equal(r.saved, true)
      const row = await request(REQ_PRIMARY)
      assert.equal(row.status, 'PENDING_APPROVAL'); assert.equal(row.recommended_truck_id, T2)
      assert.equal(row.recommendation.candidates[0].truck_id, 'TR-002'); assert.ok(row.recommended_at)
      assert.equal(await fleetState(), before, 'trucks and assignments must be untouched')
      assert.deepEqual(await invariants(), [])
    }))

    test('a dashboard refresh (quote=false) never changes the quoted truck or version; a key caller does', () => tx(async () => {
      const q = await call('fleet_save_recommendation', REQ_PRIMARY, '{}', 'TR-002', true)
      assert.equal(q.recommendation_version, 1); assert.equal((await request(REQ_PRIMARY)).quoted_truck_id, T2)
      const refresh = await call('fleet_save_recommendation', REQ_PRIMARY, '{}', 'TR-003', false)
      assert.equal(refresh.recommendation_version, 1)
      const row = await request(REQ_PRIMARY)
      assert.equal(row.quoted_truck_id, T2, 'quote untouched by a refresh'); assert.notEqual(row.recommended_truck_id, T2)
      const again = await call('fleet_save_recommendation', REQ_PRIMARY, '{}', 'TR-003', true)
      assert.equal(again.recommendation_version, 2)
    }))

    test('no truck: NO_TRUCK_AVAILABLE, recommended and quoted cleared', () => tx(async () => {
      await call('fleet_save_recommendation', REQ_PRIMARY, '{}', 'TR-002', true)
      const r = await call('fleet_save_recommendation', REQ_PRIMARY, '{"candidates":[]}', null, true)
      const row = await request(REQ_PRIMARY)
      assert.equal(r.ok, true); assert.equal(row.status, 'NO_TRUCK_AVAILABLE')
      assert.equal(row.recommended_truck_id, null); assert.equal(row.quoted_truck_id, null)
    }))

    test('an assigned request is never overwritten by a recommendation computed from older data', () => tx(async () => {
      await db.query('update public.fleet_trucks set driver_id = $1, last_gps_at = now() where id = $2', [drv, T2])
      await db.query(`update public.fleet_trucks set max_capacity_kg = 800 where id = $1`, [T2])
      const a = await call('fleet_approve_assignment', REQ_PRIMARY, 'TR-002', null, 'USER', 'admin', 120, 3)
      assert.equal(a.ok, true, JSON.stringify(a))
      const before = await request(REQ_PRIMARY)
      const r = await call('fleet_save_recommendation', REQ_PRIMARY, '{"x":1}', 'TR-003', true)
      assert.equal(r.ok, true); assert.equal(r.saved, false)
      const after = await request(REQ_PRIMARY)
      assert.equal(after.status, 'ASSIGNED'); assert.equal(after.recommendation_version, before.recommendation_version)
      assert.deepEqual(after.recommendation, before.recommendation)
      assert.deepEqual(await invariants(), [])
    }))

    test('bad input changes nothing', () => tx(async () => {
      const before = JSON.stringify(await request(REQ_PRIMARY))
      assert.equal((await call('fleet_save_recommendation', REQ_PRIMARY, '[1]', 'TR-002', false)).code, 'VALIDATION_ERROR')
      assert.equal((await call('fleet_save_recommendation', REQ_PRIMARY, '{}', 'NOPE', false)).code, 'TRUCK_NOT_FOUND')
      assert.equal((await call('fleet_save_recommendation', '00000000-0000-4000-8000-000000000000', '{}', null, false)).code, 'REQUEST_NOT_FOUND')
      assert.equal(JSON.stringify(await request(REQ_PRIMARY)), before)
    }))

    test('a quote does not survive a capacity change: approval revalidates and never substitutes', () => tx(async () => {
      await db.query('update public.fleet_trucks set driver_id = $1, last_gps_at = now() where id = $2', [drv, T2])
      await call('fleet_save_recommendation', REQ_PRIMARY, '{}', 'TR-002', true)               // quote: TR-002 has 200 free
      await db.query('update public.fleet_trucks set current_load_kg = 400 where id = $1', [T2]) // capacity taken meanwhile (400 + 100 reserved = full)
      const before = await fleetState()
      const r = await call('fleet_approve_assignment', REQ_PRIMARY, 'TR-002', null, 'INTEGRATION', 'complaints', 120, 3)
      assert.equal(r.ok, false); assert.equal(r.code, 'INSUFFICIENT_CAPACITY')
      assert.equal(await fleetState(), before)
      assert.equal((await request(REQ_PRIMARY)).status, 'PENDING_APPROVAL', 'nothing was reserved on any other truck')
    }))

    // ------------------------------------------------------------ fleet_callback_giveup
    const complaint = async (id) => {
      const r = await call('fleet_create_request', 'CITIZEN_COMPLAINT', id, 'REF', 12.97, 77.6, 'Indiranagar', null, 'OTHER', 'MEDIUM', 50, 'PROVIDED', 'INTEGRATION')
      assert.equal(r.ok, true, JSON.stringify(r)); return r.request.id
    }

    test('giving up parks only the status that was sent, audits it, and keeps it visible', () => tx(async () => {
      const id = await complaint('cg-1')
      await db.query(`update public.fleet_collection_requests set callback_pending = 'IN_PROGRESS' where id = $1`, [id])
      const wrong = await call('fleet_callback_giveup', id, 'COLLECTED', 'REJECTED')               // a newer state was queued meanwhile
      assert.equal(wrong.updated, false); assert.equal((await request(id)).callback_attempts, 0)
      const r = await call('fleet_callback_giveup', id, 'IN_PROGRESS', 'REJECTED')
      assert.equal(r.updated, true)
      const row = await request(id)
      assert.equal(row.callback_pending, 'IN_PROGRESS'); assert.equal(row.callback_attempts, 1000)
      assert.equal((await rows(`select 1 from public.audit_logs where action = 'CALLBACK_FAILED' and entity_id = $1`, [id])).length, 1)
    }))

    test('queueing a new state after parking resets the attempts (a fresh state is retried)', () => tx(async () => {
      const id = await complaint('cg-2')
      await db.query(`update public.fleet_collection_requests set callback_pending = 'IN_PROGRESS', callback_attempts = 1000 where id = $1`, [id])
      await db.query(`update public.fleet_collection_requests set callback_pending = 'COLLECTED', callback_attempts = 0 where id = $1`, [id])
      assert.equal((await request(id)).callback_attempts, 0)
      assert.equal((await call('fleet_callback_giveup', id, 'BOGUS', 'x')).code, 'VALIDATION_ERROR')
    }))

    // ------------------------------------------------------------ fleet_approve_quoted: the quote is resolved UNDER the lock
    const readyTrucks = async () => {
      await db.query('update public.fleet_trucks set driver_id = $1, last_gps_at = now() where id = $2', [drv, T2])
      await db.query('update public.fleet_trucks set driver_id = $1, last_gps_at = now() where id = $2', [drv2, T3])
    }
    const approveQuoted = (req, code, version, kind = 'USER') => call('fleet_approve_quoted', req, code, version, null, kind, 'test', 120, 3)

    test('a body-less approval reserves the CURRENT quote, never an older one (the read-then-approve race)', () => tx(async () => {
      await readyTrucks()
      await call('fleet_save_recommendation', REQ_PRIMARY, '{}', 'TR-002', true)       // version 1: TR-002
      await call('fleet_save_recommendation', REQ_PRIMARY, '{}', 'TR-003', true)       // another key caller re-quotes: version 2
      const r = await approveQuoted(REQ_PRIMARY, null, null)
      assert.equal(r.ok, true, JSON.stringify(r))
      assert.equal(r.truck.truck_id, 'TR-003', 'the truck quoted when the approval ran, not the stale one')
      assert.equal((await one('select reserved_kg::float r from public.fleet_trucks where id = $1', [T2])).r, 100, 'TR-002 untouched')
      assert.deepEqual(await invariants(), [])
    }))

    test('an approval carrying an older recommendation_version is refused and reserves nothing', () => tx(async () => {
      await readyTrucks()
      await call('fleet_save_recommendation', REQ_PRIMARY, '{}', 'TR-002', true)
      await call('fleet_save_recommendation', REQ_PRIMARY, '{}', 'TR-003', true)
      const before = await fleetState()
      const r = await approveQuoted(REQ_PRIMARY, 'TR-002', 1)
      assert.equal(r.ok, false); assert.equal(r.code, 'STALE_RECOMMENDATION'); assert.equal(r.extra.current_version, 2)
      assert.equal(await fleetState(), before)
      const ok = await approveQuoted(REQ_PRIMARY, 'TR-003', 2)
      assert.equal(ok.ok, true, JSON.stringify(ok))
    }))

    test('no quote: NO_RECOMMENDATION, nothing changes, and no other truck is tried', () => tx(async () => {
      await readyTrucks()
      const before = await fleetState()
      const r = await approveQuoted(REQ_PRIMARY, null, null)
      assert.equal(r.ok, false); assert.equal(r.code, 'NO_RECOMMENDATION')
      assert.equal(await fleetState(), before)
    }))

    test('the quoted truck lost its capacity: 409 INSUFFICIENT_CAPACITY, still no substitution', () => tx(async () => {
      await readyTrucks()
      await call('fleet_save_recommendation', REQ_PRIMARY, '{}', 'TR-002', true)
      await db.query('update public.fleet_trucks set current_load_kg = 400 where id = $1', [T2])
      const before = await fleetState()
      const r = await approveQuoted(REQ_PRIMARY, null, null)
      assert.equal(r.ok, false); assert.equal(r.code, 'INSUFFICIENT_CAPACITY')
      assert.equal(await fleetState(), before)
    }))

    test('replaying the same approval is idempotent; an explicit different truck is ALREADY_ASSIGNED', () => tx(async () => {
      await readyTrucks()
      await call('fleet_save_recommendation', REQ_PRIMARY, '{}', 'TR-002', true)
      const a = await approveQuoted(REQ_PRIMARY, null, 1)
      const b = await approveQuoted(REQ_PRIMARY, null, 1)
      assert.equal(a.ok && b.ok, true); assert.equal(b.idempotent_replay, true); assert.equal(b.assignment.id, a.assignment.id)
      assert.equal((await approveQuoted(REQ_PRIMARY, 'TR-003', null)).code, 'ALREADY_ASSIGNED')
      assert.equal((await one('select reserved_kg::float r from public.fleet_trucks where id = $1', [T2])).r, 280)
    }))

    test('the first approval of a complaint still has to come through its source key (BR-15)', () => tx(async () => {
      await readyTrucks()
      const id = await complaint('aq-1')
      await call('fleet_save_recommendation', id, '{}', 'TR-003', true)
      assert.equal((await approveQuoted(id, null, null, 'USER')).code, 'APPROVAL_VIA_SOURCE_REQUIRED')
      assert.equal((await approveQuoted(id, null, null, 'INTEGRATION')).ok, true)
    }))

    test('unknown request: REQUEST_NOT_FOUND', () => tx(async () => {
      assert.equal((await approveQuoted('00000000-0000-4000-8000-000000000000', null, null)).code, 'REQUEST_NOT_FOUND')
    }))

    // ------------------------------------------------------------ shared eligibility vectors vs fleet_approve_assignment
    for (const c of vectors.cases) {
      test(`vector: ${c.name}`, () => tx(async () => {
        const t = { ...vectors.truck_defaults, ...(c.truck || {}) }
        const r = { ...vectors.request_defaults, ...(c.request || {}) }
        const driverId = t.driver === 'driver' ? drv : t.driver === 'citizen' ? citizen : null
        const age = t.gps_age_s
        const ins = await one(
          `insert into public.fleet_trucks (truck_code, registration, max_capacity_kg, current_load_kg, reserved_kg, status, waste_types, driver_id,
                                            last_lat, last_lon, last_gps_at, last_gps_source)
           values ('ZV-1', 'ZVREG1', $1, $2, $3, $4, $5, $6, $7, $8, $9, 'API') returning id`,
          [t.max, t.load, t.reserved, t.status, t.waste, driverId, age === null ? null : 12.97, age === null ? null : 77.6,
           age === null ? null : new Date(Date.now() - age * 1000).toISOString()])
        for (let i = 0; i < t.active; i++) {
          const q = await complaint(`vec-fill-${i}`)
          await db.query(`insert into public.fleet_assignments (request_id, truck_id, status, reserved_kg, approved_by_kind) values ($1, $2, 'ASSIGNED', 0.01, 'INTEGRATION')`, [q, ins.id])
        }
        const made = await call('fleet_create_request', 'SMART_BIN', 'vec-bin', 'REF', 12.97, 77.6, null, null, r.category, 'MEDIUM', r.kg, 'PROVIDED', 'INTEGRATION')
        assert.equal(made.ok, true, JSON.stringify(made))
        const res = await call('fleet_approve_assignment', made.request.id, 'ZV-1', null, 'INTEGRATION', 'bins', 120, 3)
        const outcome = res.ok ? [] : res.code === 'TRUCK_NOT_ELIGIBLE' ? res.extra.reasons.map((x) => x.code).sort() : [res.code]
        assert.deepEqual(outcome, c.expect, JSON.stringify(res))
      }))
    }
  })
}
