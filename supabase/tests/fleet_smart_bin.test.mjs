// Member 2: the SMART_BIN quantity rules at the SQL layer (Member 1 sends `estimated_quantity_kg` for a physical bin that holds
// a few kilograms). The API layer is pinned in backend/tests/test_fleet_smart_bin_quantity.py. Real 001-004 + 006 + 007 in a
// throwaway Postgres (PGlite), every test in a rolled-back transaction, one connection.
import { PGlite } from '@electric-sql/pglite'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { after, before, describe, test } from 'node:test'

const read = (f) => readFileSync(new URL(f, import.meta.url), 'utf8')
const [stub, m001, m002, m003, m004, m006, m007, seed] = [
  './supabase_stub.sql', '../migrations/001_member3_citizen_portal.sql', '../migrations/002_member2_fleet_dispatch.sql',
  '../migrations/003_member2_fleet_operations.sql', '../migrations/004_member2_dispatch_engine.sql',
  '../migrations/006_member2_cancel_guard.sql', '../migrations/007_member2_quote_guard_and_callback_recovery.sql', '../seed/fleet_demo_seed.sql'].map(read)
const AUTO_GRANTS = `
  alter default privileges in schema public grant all on tables to anon, authenticated, service_role;
  alter default privileges in schema public grant execute on functions to anon, authenticated;`
const T3 = 'f1ee7000-0000-4000-8000-000000000003'

describe('SMART_BIN estimated weight at the SQL layer', () => {
  let db, drv
  const rows = async (sql, p) => (await db.query(sql, p)).rows
  const one = async (sql, p) => (await rows(sql, p))[0]
  async function tx(fn) {
    await db.exec('begin')
    try { await db.exec('set local role service_role'); return await fn() } finally { await db.exec('rollback') }
  }
  const call = async (name, ...args) => (await one(`select public.${name}(${args.map((_, i) => `$${i + 1}`).join(', ')}) as r`, args)).r
  const create = (id, kg, source = 'PROVIDED') =>
    call('fleet_create_request', 'SMART_BIN', id, 'REF', 12.9784, 77.6408, 'Indiranagar', null, 'OVERFLOWING_BIN', 'HIGH', kg, source, 'INTEGRATION')
  const reserved = async () => Number((await one('select reserved_kg::float r from public.fleet_trucks where id = $1', [T3])).r)

  before(async () => {
    db = new PGlite()
    await db.exec(stub); await db.exec(AUTO_GRANTS)
    for (const m of [m001, m002, m003, m004, m006, m007, seed]) await db.exec(m)
    drv = (await one(`insert into auth.users (email) values ('d@x.com') returning id`)).id
    await db.query(`update public.profiles set role = 'driver' where id = $1`, [drv])
  })
  after(() => db.close())

  test('the stored value has two decimals; sub-kilogram, a few-kilogram and large weights are stored as sent (rounded to 0.01)', () => tx(async () => {
    const stored = {}
    for (const [i, kg] of [0.01, 0.5, 0.99, 1, 3.4, 8, 180.126, 2000, 5000].entries()) {
      const r = await create('Q-' + i, kg)
      assert.equal(r.ok, true, `${kg}: ${JSON.stringify(r)}`)
      stored[kg] = Number(r.request.estimated_kg)
    }
    assert.deepEqual(stored, { 0.01: 0.01, 0.5: 0.5, 0.99: 0.99, 1: 1, 3.4: 3.4, 8: 8, 180.126: 180.13, 2000: 2000, 5000: 5000 })
  }))

  test('the function itself refuses zero, negative and above 5000 (the API ceiling of 2000 sits in front of this backstop)', () => tx(async () => {
    for (const kg of [0, -1, 5000.01, null]) {
      const r = await create('Q-bad', kg)
      assert.equal(r.ok, false, String(kg)); assert.equal(r.code, 'VALIDATION_ERROR')
    }
  }))

  test('a weight that rounds to 0.00 passes the function check and is stopped by the table CHECK, so the API must never send one (floor 0.01)', async () => {
    for (const kg of [0.004, 0.001]) {
      await db.exec('begin')
      try {
        await db.exec('set local role service_role')
        await assert.rejects(() => create('Q-tiny', kg), (e) => e.code === '23514')      // rpc.py maps 23514 to 409 CONFLICT, which is why 422 comes first
      } finally { await db.exec('rollback') }
    }
  })

  test('a 3.4 kg bin reserves exactly 3.4 kg on the truck, is collected, and the load is released once; invariants hold', () => tx(async () => {
    await db.query('update public.fleet_trucks set driver_id = $1, last_gps_at = now() where id = $2', [drv, T3])
    const before = await reserved()
    const q = await create('IND-001', 3.4)
    const a = await call('fleet_approve_assignment', q.request.id, 'TR-003', null, 'USER', 'dispatcher', 120, 3)
    assert.equal(a.ok, true, JSON.stringify(a))
    assert.equal(Math.round((await reserved() - before) * 100) / 100, 3.4)
    for (const to of ['EN_ROUTE', 'ARRIVED']) assert.equal((await call('fleet_transition_assignment', a.assignment.id, to, null, 'USER', drv, null)).ok, true)
    const done = await call('fleet_complete_assignment', a.assignment.id, 3.4, 0, null, 'USER', drv)
    assert.equal(done.ok, true, JSON.stringify(done))
    assert.equal(await reserved(), before, 'the reservation is released exactly once')
    const r = await one('select status, callback_pending from public.fleet_collection_requests where id = $1', [q.request.id])
    assert.deepEqual([r.status, r.callback_pending], ['COLLECTED', null], 'a SMART_BIN request has no callback to Member 3')
    assert.deepEqual(await rows('select * from public.fleet_check_invariants()'), [])
  }))

  test('a changed weight updates an open request; once collected, the same bin id creates a NEW request (a bin can fill again)', () => tx(async () => {
    const first = await create('IND-002', 3.4)
    const changed = await create('IND-002', 5.0)
    assert.equal(changed.is_new, false); assert.equal(changed.request.request_id, first.request.request_id)
    assert.equal(Number(changed.request.estimated_kg), 5)
    await db.query(`update public.fleet_collection_requests set status = 'COLLECTED' where id = $1`, [first.request.id])
    const again = await create('IND-002', 2.5)
    assert.equal(again.ok, true); assert.equal(again.is_new, true); assert.notEqual(again.request.request_id, first.request.request_id)
  }))

  test('why the API rounds first: an UNROUNDED repeat (180.126 vs stored 180.13) counts as a change and resets a pending quote; a rounded repeat does not', () => tx(async () => {
    const q = await create('IND-003', 180.13)
    await call('fleet_save_recommendation', q.request.id, '{}', 'TR-003', true)
    assert.equal((await one('select status from public.fleet_collection_requests where id = $1', [q.request.id])).status, 'PENDING_APPROVAL')
    await create('IND-003', 180.13)                                          // what the API now sends (rounded)
    assert.equal((await one('select status, quoted_truck_id is not null as quoted from public.fleet_collection_requests where id = $1', [q.request.id])).status, 'PENDING_APPROVAL')
    await create('IND-003', 180.126)                                         // the raw value the API used to pass through: a false "change"
    const r = await one('select status, quoted_truck_id is not null as quoted from public.fleet_collection_requests where id = $1', [q.request.id])
    assert.deepEqual([r.status, r.quoted], ['OPEN', false], 'pinned so nobody removes the Python rounding without seeing this')
  }))
})
