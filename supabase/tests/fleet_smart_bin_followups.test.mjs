// Member 2 (Phase 6C.2): the SQL facts the SMART_BIN follow-up fields and the Member 1 hand-off rely on, on the REAL chain
// 001-004 -> 006 -> 007 -> 005 -> 008 -> 009 (PGlite, one connection, every test in a rolled-back transaction).
//   * the descendant chain a partial collection builds (SMART_BIN root -> DRIVER_ASSISTANCE child -> grandchild), which the Python
//     read side (open_follow_ups / cancelled_follow_ups) walks on parent_request_id;
//   * what the fleet does when a SMART_BIN key is POSTed again, now with migration 010 applied (001-004 -> 006 -> 007 -> 005 -> 008 -> 009 -> 010).
//     These tests used to pin the defects of 001-009 (a cancelled request reopened, a duplicate while a leftover was open); they now pin
//     the CORRECTED behaviour. The full 010 matrix is in fleet_smart_bin_010.test.mjs.
// It does not prove parallel behaviour: PGlite has one connection. The statements are the exact ones the backend sends.
import { PGlite } from '@electric-sql/pglite'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { after, before, describe, test } from 'node:test'

const read = (f) => readFileSync(new URL(f, import.meta.url), 'utf8')
const CHAIN = ['001_member3_citizen_portal', '002_member2_fleet_dispatch', '003_member2_fleet_operations', '004_member2_dispatch_engine',
  '006_member2_cancel_guard', '007_member2_quote_guard_and_callback_recovery', '005_member3_dispatch_sync', '008_member1_smart_bins',
  '009_member1_smart_bin_dispatch', '010_member2_smart_bin_request_identity']
const AUTO_GRANTS = `alter default privileges in schema public grant all on tables to anon, authenticated, service_role;`
const T3 = 'f1ee7000-0000-4000-8000-000000000003'

describe('SMART_BIN follow-up chain and re-request facts (real migrations 001-010)', () => {
  let db, drv, seq = 0
  const rows = async (sql, p) => (await db.query(sql, p)).rows
  const one = async (sql, p) => (await rows(sql, p))[0]
  async function tx(fn) {
    await db.exec('begin')
    try { await db.exec('set local role service_role'); return await fn() } finally { await db.exec('rollback') }
  }
  const call = async (name, ...args) => (await one(`select public.${name}(${args.map((_, i) => `$${i + 1}`).join(', ')}) as r`, args)).r
  const create = (id, kg = 3.4, ref = id + '-C1') =>
    call('fleet_create_request', 'SMART_BIN', id, ref, 12.9784, 77.6408, 'Indiranagar', null, 'OVERFLOWING_BIN', 'HIGH', kg, 'PROVIDED', 'INTEGRATION')
  const prime = () => db.query('update public.fleet_trucks set driver_id = $1, last_gps_at = now() where id = $2', [drv, T3])
  /** approve on TR-003, drive to ARRIVED, complete with a leftover; returns { assignment, done } */
  async function collect(requestUuid, actual, leftover) {
    const a = await call('fleet_approve_assignment', requestUuid, 'TR-003', null, 'USER', 'dispatcher', 120, 3)
    assert.equal(a.ok, true, JSON.stringify(a))
    for (const to of ['EN_ROUTE', 'ARRIVED']) assert.equal((await call('fleet_transition_assignment', a.assignment.id, to, null, 'USER', drv, null)).ok, true)
    const done = await call('fleet_complete_assignment', a.assignment.id, actual, leftover, null, 'USER', drv)
    assert.equal(done.ok, true, JSON.stringify(done))
    return { assignment: a.assignment, done }
  }
  const children = (parentUuid) => rows(`select id, public_id, source_type, status, parent_request_id from public.fleet_collection_requests
                                          where parent_request_id = $1 order by public_id`, [parentUuid])

  before(async () => {
    db = new PGlite()
    await db.exec(read('./supabase_stub.sql')); await db.exec(AUTO_GRANTS)
    for (const m of CHAIN) await db.exec(read(`../migrations/${m}.sql`))
    await db.exec(read('../seed/fleet_demo_seed.sql'))
    drv = (await one(`insert into auth.users (email) values ('d@x.com') returning id`)).id
    await db.query(`update public.profiles set role = 'driver' where id = $1`, [drv])
  })
  after(() => db.close())

  test('a partial collection leaves ONE DRIVER_ASSISTANCE child whose parent_request_id is the root id; the root itself is COLLECTED', () => tx(async () => {
    await prime()
    const q = await create(`B-${++seq}`)
    await collect(q.request.id, 2.4, 1.0)
    const root = await one('select status, source_type from public.fleet_collection_requests where id = $1', [q.request.id])
    assert.deepEqual(root, { status: 'COLLECTED', source_type: 'SMART_BIN' })
    const kids = await children(q.request.id)
    assert.equal(kids.length, 1)
    assert.equal(kids[0].source_type, 'DRIVER_ASSISTANCE')
    assert.equal(kids[0].status, 'OPEN')
    assert.deepEqual(await rows('select * from public.fleet_check_invariants()'), [])
  }))

  test('a leftover of the leftover builds a grandchild: the chain is walkable on parent_request_id, depth 2', () => tx(async () => {
    await prime()
    const q = await create(`B-${++seq}`, 6)
    await collect(q.request.id, 4, 2)
    const [child] = await children(q.request.id)
    await collect(child.id, 1.5, 0.5)
    const [grand] = await children(child.id)
    assert.ok(grand, 'a grandchild exists')
    assert.equal(grand.source_type, 'DRIVER_ASSISTANCE'); assert.equal(grand.status, 'OPEN')
    assert.equal((await one('select status from public.fleet_collection_requests where id = $1', [child.id])).status, 'COLLECTED')
    // the chain root of the grandchild is the SMART_BIN request (the fleet's own walk agrees with the parent links)
    assert.equal((await one('select public.fleet_chain_root($1) as r', [grand.id])).r, q.request.id)
  }))

  test('a cancelled leftover stays a CANCELLED child of a COLLECTED root (the root is never reopened)', () => tx(async () => {
    await prime()
    const q = await create(`B-${++seq}`)
    await collect(q.request.id, 2.4, 1.0)
    const [child] = await children(q.request.id)
    const c = await call('fleet_cancel_request', child.id, 'not needed any more', null, 'USER')
    assert.equal(c.ok, true, JSON.stringify(c))
    assert.deepEqual((await children(q.request.id)).map((k) => k.status), ['CANCELLED'])
    assert.equal((await one('select status from public.fleet_collection_requests where id = $1', [q.request.id])).status, 'COLLECTED')
  }))

  test('a repeat POST for the same bin while the leftover child is open is REFUSED (FOLLOW_UP_OPEN): one live request for the bin, not two', () => tx(async () => {
    await prime()
    const id = `B-${++seq}`
    const q = await create(id)
    await collect(q.request.id, 2.4, 1.0)
    const again = await create(id, 3.0, `${id}-C2`)
    assert.equal(again.ok, false); assert.equal(again.code, 'FOLLOW_UP_OPEN')
    const live = await rows(`select source_type from public.fleet_collection_requests where source_id = $1 and status not in ('COLLECTED', 'CANCELLED')
                              union all select source_type from public.fleet_collection_requests where parent_request_id = $2 and status not in ('COLLECTED', 'CANCELLED')`, [id, q.request.id])
    assert.deepEqual(live.map((r) => r.source_type), ['DRIVER_ASSISTANCE'])                 // only the leftover is live
    assert.deepEqual(await rows('select * from public.fleet_check_invariants()'), [])
  }))

  test('a repeat POST after an official CANCELLED the request creates a NEW request: the cancelled one is history and keeps its reference and quantity', () => tx(async () => {
    const id = `B-${++seq}`
    const first = await create(id, 3.4, `${id}-C1`)
    await call('fleet_cancel_request', first.request.id, 'official cancelled', null, 'USER')
    const second = await create(id, 5.0, `${id}-C2`)                                         // the next collection cycle of the same bin
    assert.equal(second.ok, true); assert.equal(second.is_new, true); assert.equal(second.reopened, false)
    assert.notEqual(second.request.request_id, first.request.request_id)
    const row = await one('select status, reference, estimated_kg::float kg from public.fleet_collection_requests where id = $1', [first.request.id])
    assert.deepEqual(row, { status: 'CANCELLED', reference: `${id}-C1`, kg: 3.4 })
  }))

  test('a late repeat of the OLD frozen payload does not undo an official cancellation: the cancelled request is returned unchanged', () => tx(async () => {
    const id = `B-${++seq}`
    const first = await create(id, 3.4, `${id}-C1`)
    await call('fleet_cancel_request', first.request.id, 'official cancelled', null, 'USER')
    const late = await create(id, 3.4, `${id}-C1`)                                           // byte-identical retry of cycle 1's POST
    assert.equal(late.reopened, false); assert.equal(late.is_new, false); assert.equal(late.request.request_id, first.request.request_id)
    assert.equal((await one('select status from public.fleet_collection_requests where id = $1', [first.request.id])).status, 'CANCELLED')
  }))

  test('the 009 unique index on fleet_request_id no longer collides: the next cycle gets a NEW request id it can store', () => tx(async () => {
    const id = `B-${++seq}`
    const bin = (await one(`insert into public.smart_bins (bin_id, label, latitude, longitude) values ($1, 'Bin', 12.97, 77.64) returning id`, [id])).id
    const first = await create(id, 3.4, `${id}-C1`)
    const payload = (n) => JSON.stringify({ source: 'SMART_BIN', source_id: id, reference: `${id}-C${n}`, category: 'OVERFLOWING_BIN', priority: 'MEDIUM', estimated_quantity_kg: 3.4 })
    const cycle = (no, state, extra) => db.query(
      `insert into public.smart_bin_collection_cycles (bin_id, cycle_no, cycle_key, state, trigger_source, estimated_kg, estimate_source, payload, payload_frozen_at, next_attempt_at, ${extra.cols})
       values ($1, $2, $3, $4, 'WEIGHT', 3.4, 'SENSOR_NET_WEIGHT', $5::jsonb, now(), now(), ${extra.vals}) returning id`, [bin, no, `${id}-C${no}`, state, payload(no)])
    await cycle(1, 'CANCELLED', { cols: 'fleet_request_id, cancelled_at, closed_at', vals: `'${first.request.request_id}', now(), now()` })
    await call('fleet_cancel_request', first.request.id, 'official cancelled', null, 'USER')
    const second = await create(id, 3.4, `${id}-C2`)
    assert.notEqual(second.request.request_id, first.request.request_id)
    await cycle(2, 'ACTIVE', { cols: 'fleet_request_id', vals: `'${second.request.request_id}'` })      // stored without a 23505
    assert.equal((await one('select count(*)::int n from public.smart_bin_collection_cycles where bin_id = $1', [bin])).n, 2)
  }))

  test('the dashboard-visible facts a reader needs exist as plain columns: parent_request_id is indexed, so a descendant walk is one query per level', () => tx(async () => {
    const idx = await rows(`select indexdef from pg_indexes where schemaname = 'public' and tablename = 'fleet_collection_requests' and indexdef ilike '%parent_request_id%'`)
    assert.ok(idx.length >= 1, 'an index on parent_request_id exists')
  }))
})
