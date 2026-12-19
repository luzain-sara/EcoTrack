// Member 2 Phase 2: behaviour tests for the transactional fleet functions (migration 003).
// Throwaway Postgres (PGlite). Every test runs inside a transaction that is rolled back.
//
// LIMIT (be honest): PGlite is ONE connection. These tests prove the logic, the "nothing changes on
// failure" rule, replay safety and privileges. They do NOT prove behaviour under truly parallel
// sessions; a real two-session race test is a recorded Phase 3/6 gate (see RUNBOOK).
import { PGlite } from '@electric-sql/pglite'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { after, before, describe, test } from 'node:test'

const read = (f) => readFileSync(new URL(f, import.meta.url), 'utf8')
const stub = read('./supabase_stub.sql')
const m001 = read('../migrations/001_member3_citizen_portal.sql')
const m002 = read('../migrations/002_member2_fleet_dispatch.sql')
const m003 = read('../migrations/003_member2_fleet_operations.sql')
const seed = read('../seed/fleet_demo_seed.sql')

const AUTO_GRANTS = `
  alter default privileges in schema public grant all on tables to anon, authenticated, service_role;
  alter default privileges in schema public grant execute on functions to anon, authenticated;`

const T1 = 'f1ee7000-0000-4000-8000-000000000001'
const T2 = 'f1ee7000-0000-4000-8000-000000000002'
const T3 = 'f1ee7000-0000-4000-8000-000000000003'
const REQ_PRIMARY = 'f1ee7000-0000-4000-8000-000000000104' // DR-4004, 180 kg, OPEN

for (const [label, setup] of [['with automatic grants', AUTO_GRANTS], ['without automatic grants', '']]) {
  describe(`fleet operations ${label}`, () => {
    let db
    let drv1, drv2, other // profile ids
    const rows = async (sql, params) => (await db.query(sql, params)).rows
    const one = async (sql, params) => (await rows(sql, params))[0]

    // Run `fn` in a rolled-back transaction, acting as the backend role
    async function tx(fn) {
      await db.exec('begin')
      try {
        await db.exec('set local role service_role')
        return await fn()
      } finally {
        await db.exec('rollback')
      }
    }
    // Call a function, returning its jsonb
    const call = async (name, ...args) => {
      const ph = args.map((_, i) => `$${i + 1}`).join(', ')
      return (await one(`select public.${name}(${ph}) as r`, args)).r
    }
    const invariants = () => rows('select * from public.fleet_check_invariants()')
    const truck = (code) =>
      one(`select current_load_kg::float as load, reserved_kg::float as reserved, status, driver_id, last_gps_at
           from public.fleet_trucks where truck_code = $1`, [code])
    const snapshot = async () => JSON.stringify([
      await rows('select * from public.fleet_trucks order by id'),
      await rows('select * from public.fleet_collection_requests order by id'),
      await rows('select * from public.fleet_assignments order by id'),
    ])

    // Put the seed trucks into a state where approval is possible: drivers linked, GPS fresh
    async function ready() {
      await db.query('update public.fleet_trucks set driver_id = $1 where id = $2', [drv1, T1])
      await db.query('update public.fleet_trucks set driver_id = $1 where id = $2', [drv2, T2])
      await db.query('update public.fleet_trucks set last_gps_at = now()')
    }
    const approve = (req, code, kind = 'USER', by = 'admin') =>
      call('fleet_approve_assignment', req, code, null, kind, by, 120, 3)
    const newReq = (id, kg = 50, source = 'SMART_BIN', category = 'OVERFLOWING_BIN') =>
      call('fleet_create_request', source, id, 'REF-' + id, 12.97, 77.6, 'Indiranagar', null, category, 'MEDIUM', kg, 'PROVIDED', 'INTEGRATION')

    // Assert a failing call changed nothing at all
    async function failsWithoutChange(code, fn) {
      const before = await snapshot()
      const r = await fn()
      assert.equal(r.ok, false, JSON.stringify(r))
      assert.equal(r.code, code, JSON.stringify(r))
      assert.equal(await snapshot(), before, 'a failed call must not change any row')
      assert.deepEqual(await invariants(), [])
      return r
    }

    before(async () => {
      db = new PGlite()
      await db.exec(stub); await db.exec(setup); await db.exec(m001); await db.exec(m002); await db.exec(m003); await db.exec(seed)
      const mk = async (email, role) => {
        const id = (await one(`insert into auth.users (email) values ($1) returning id`, [email])).id
        await db.query('update public.profiles set role = $2 where id = $1', [id, role])
        return id
      }
      drv1 = await mk('d1@x.com', 'driver'); drv2 = await mk('d2@x.com', 'driver'); other = await mk('c@x.com', 'citizen')
    })
    after(() => db.close())

    // ---------------------------------------------------------------- approval / reservation
    test('approval reserves capacity on a truck that has room', () => tx(async () => {
      await db.query('update public.fleet_trucks set driver_id = $1 where id = $2', [drv1, T3])
      await db.query('update public.fleet_trucks set last_gps_at = now()')
      const r = await approve(REQ_PRIMARY, 'TR-003')
      assert.equal(r.ok, true, JSON.stringify(r))
      assert.equal(r.assignment.reserved_kg, 180)
      assert.equal((await truck('TR-003')).reserved, 230)
      assert.equal((await one(`select status from public.fleet_collection_requests where id = $1`, [REQ_PRIMARY])).status, 'ASSIGNED')
      assert.deepEqual(await invariants(), [])
    }))

    test('insufficient capacity is refused and changes nothing', () => tx(async () => {
      await ready()
      const r = await failsWithoutChange('INSUFFICIENT_CAPACITY', () => approve(REQ_PRIMARY, 'TR-001'))
      assert.equal(r.extra.available_kg, 50)
    }))

    test('approving twice for the same truck is an idempotent replay (reserved once)', () => tx(async () => {
      await db.query('update public.fleet_trucks set driver_id = $1 where id = $2', [drv1, T3])
      await db.query('update public.fleet_trucks set last_gps_at = now()')
      const first = await approve(REQ_PRIMARY, 'TR-003')
      const second = await approve(REQ_PRIMARY, 'TR-003')
      assert.equal(second.ok, true)
      assert.equal(second.idempotent_replay, true)
      assert.equal(second.assignment.id, first.assignment.id)
      assert.equal((await truck('TR-003')).reserved, 230)
      assert.equal(Number((await one(`select count(*)::int n from public.fleet_assignments where request_id = $1`, [REQ_PRIMARY])).n), 1)
      assert.deepEqual(await invariants(), [])
    }))

    test('a request already assigned to one truck cannot be assigned to another', () => tx(async () => {
      await db.query('update public.fleet_trucks set driver_id = $1 where id = $2', [drv1, T3])
      await db.query('update public.fleet_trucks set driver_id = $1 where id = $2', [drv2, T2])
      await db.query('update public.fleet_trucks set last_gps_at = now()')
      await approve(REQ_PRIMARY, 'TR-003')
      await failsWithoutChange('ALREADY_ASSIGNED', () => approve(REQ_PRIMARY, 'TR-002'))
    }))

    test('two requests competing for the last capacity: the second is refused', () => tx(async () => {
      await db.query('update public.fleet_trucks set driver_id = $1 where id = $2', [drv1, T3])
      await db.query('update public.fleet_trucks set last_gps_at = now()')
      const a = await newReq('RACE-A', 300); const b = await newReq('RACE-B', 100)
      assert.equal((await approve(a.request.id, 'TR-003')).ok, true)   // free 350 -> 50
      await failsWithoutChange('INSUFFICIENT_CAPACITY', () => approve(b.request.id, 'TR-003'))
      assert.equal((await truck('TR-003')).reserved, 350)
    }))

    test('a stale GPS position, no driver, wrong waste type are all rejected with reasons', () => tx(async () => {
      const r = await failsWithoutChange('TRUCK_NOT_ELIGIBLE', () => approve(REQ_PRIMARY, 'TR-003'))
      const codes = r.extra.reasons.map((x) => x.code).sort()
      assert.deepEqual(codes, ['NO_DRIVER'])        // seed GPS is fresh, driver unlinked
      await db.query(`update public.fleet_trucks set last_gps_at = now() - interval '5 minutes'`)
      const r2 = await approve(REQ_PRIMARY, 'TR-003')
      assert.ok(r2.extra.reasons.some((x) => x.code === 'GPS_NOT_FRESH'))
      const h = await newReq('HAZ-1', 20, 'SMART_BIN', 'HAZARDOUS_WASTE')
      const r3 = await approve(h.request.id, 'TR-003')
      assert.ok(r3.extra.reasons.some((x) => x.code === 'WASTE_TYPE_MISMATCH'))
    }))

    test('a truck at three active assignments is not eligible', () => tx(async () => {
      await db.query('update public.fleet_trucks set driver_id = $1 where id = $2', [drv1, T3])
      await db.query('update public.fleet_trucks set last_gps_at = now(), max_capacity_kg = 5000')
      for (const id of ['M1', 'M2']) assert.equal((await approve((await newReq(id, 10)).request.id, 'TR-003')).ok, true)
      // TR-003 already carried one seeded active assignment -> now 3 active
      const r = await approve((await newReq('M3', 10)).request.id, 'TR-003')
      assert.equal(r.ok, false)
      assert.ok(r.extra.reasons.some((x) => x.code === 'TOO_MANY_ASSIGNMENTS'))
    }))

    test('complaints must first be approved through their source (BR-15), integrations may', () => tx(async () => {
      await db.query('update public.fleet_trucks set driver_id = $1 where id = $2', [drv1, T3])
      await db.query('update public.fleet_trucks set last_gps_at = now()')
      const c = await newReq('C-1', 40, 'CITIZEN_COMPLAINT')
      await failsWithoutChange('APPROVAL_VIA_SOURCE_REQUIRED', () => approve(c.request.id, 'TR-003', 'USER'))
      assert.equal((await approve(c.request.id, 'TR-003', 'INTEGRATION', 'complaints')).ok, true)
    }))

    test('unknown truck and unknown request', () => tx(async () => {
      await failsWithoutChange('TRUCK_NOT_FOUND', () => approve(REQ_PRIMARY, 'NOPE'))
      await failsWithoutChange('REQUEST_NOT_FOUND', () => approve('00000000-0000-4000-8000-000000000000', 'TR-003'))
    }))

    // ---------------------------------------------------------------- cancel / release
    test('cancelling releases the reservation once; a repeat releases nothing', () => tx(async () => {
      await db.query('update public.fleet_trucks set driver_id = $1 where id = $2', [drv1, T3])
      await db.query('update public.fleet_trucks set last_gps_at = now()')
      const a = (await approve(REQ_PRIMARY, 'TR-003')).assignment
      const c1 = await call('fleet_cancel_assignment', a.id, 'wrong truck', null, 'USER')
      assert.equal(c1.ok, true); assert.equal(c1.released_kg, 180)
      assert.equal((await truck('TR-003')).reserved, 50)
      const c2 = await call('fleet_cancel_assignment', a.id, 'again', null, 'USER')
      assert.equal(c2.ok, true); assert.equal(c2.released_kg, 0); assert.equal(c2.idempotent_replay, true)
      assert.equal((await truck('TR-003')).reserved, 50)
      assert.equal((await one(`select status from public.fleet_collection_requests where id = $1`, [REQ_PRIMARY])).status, 'OPEN')
      assert.deepEqual(await invariants(), [])
    }))

    test('cancelling a request from its source releases the reservation and cancels it', () => tx(async () => {
      await db.query('update public.fleet_trucks set driver_id = $1 where id = $2', [drv1, T3])
      await db.query('update public.fleet_trucks set last_gps_at = now()')
      await approve(REQ_PRIMARY, 'TR-003')
      const r = await call('fleet_cancel_request', REQ_PRIMARY, 'rejected', null, 'INTEGRATION')
      assert.equal(r.ok, true); assert.equal(r.released_kg, 180)
      assert.equal(r.request.status, 'CANCELLED')
      assert.equal((await truck('TR-003')).reserved, 50)
      const again = await call('fleet_cancel_request', REQ_PRIMARY, 'rejected', null, 'INTEGRATION')
      assert.equal(again.ok, true); assert.equal(again.released_kg, 0)
      assert.deepEqual(await invariants(), [])
    }))

    test('a collected request cannot be cancelled', () => tx(async () => {
      await failsWithoutChange('REQUEST_ALREADY_COLLECTED', () =>
        call('fleet_cancel_request', 'f1ee7000-0000-4000-8000-000000000101', 'late', null, 'USER'))
    }))

    test('a cancelled assignment/request cannot be completed', () => tx(async () => {
      await db.query('update public.fleet_trucks set driver_id = $1 where id = $2', [drv1, T3])
      await db.query('update public.fleet_trucks set last_gps_at = now()')
      const a = (await approve(REQ_PRIMARY, 'TR-003')).assignment
      await call('fleet_cancel_assignment', a.id, 'x', null, 'USER')
      await failsWithoutChange('INVALID_TRANSITION', () => call('fleet_complete_assignment', a.id, 100, 0, null, 'USER', null))
    }))

    // ---------------------------------------------------------------- lifecycle + completion
    async function toArrived(code, driver, req = REQ_PRIMARY) {
      const a = (await approve(req, code)).assignment
      for (const to of ['ACCEPTED', 'EN_ROUTE', 'ARRIVED']) {
        const r = await call('fleet_transition_assignment', a.id, to, driver, 'USER', driver, null)
        assert.equal(r.ok, true, JSON.stringify(r))
      }
      return a
    }
    const setupTr3 = async () => {
      await db.query('update public.fleet_trucks set driver_id = $1 where id = $2', [drv1, T3])
      await db.query('update public.fleet_trucks set last_gps_at = now()')
    }

    test('completion with actual != estimate: releases the reservation, adds ACTUAL, keeps others', () => tx(async () => {
      await setupTr3()
      const a = await toArrived('TR-003', drv1)
      const r = await call('fleet_complete_assignment', a.id, 150, 0, drv1, 'USER', drv1)
      assert.equal(r.ok, true, JSON.stringify(r))
      const t = await truck('TR-003')
      assert.equal(t.load, 250)        // 100 + 150 actual (not the 180 estimate)
      assert.equal(t.reserved, 50)     // the seeded 50 kg reservation is preserved
      assert.equal(r.request.status, 'COLLECTED')
      assert.equal(r.leftover_request, null)
      assert.deepEqual(await invariants(), [])
    }))

    test('completing twice does not add the load twice', () => tx(async () => {
      await setupTr3()
      const a = await toArrived('TR-003', drv1)
      await call('fleet_complete_assignment', a.id, 150, 0, drv1, 'USER', drv1)
      const again = await call('fleet_complete_assignment', a.id, 150, 0, drv1, 'USER', drv1)
      assert.equal(again.ok, true); assert.equal(again.idempotent_replay, true)
      assert.equal((await truck('TR-003')).load, 250)
      assert.deepEqual(await invariants(), [])
    }))

    test('a weight that would overload the truck is rejected, never clamped', () => tx(async () => {
      await setupTr3()
      const a = await toArrived('TR-003', drv1)
      // load 100, other reservation 50 -> at most 350 fits
      const r = await failsWithoutChange('LOAD_EXCEEDS_CAPACITY', () => call('fleet_complete_assignment', a.id, 351, 0, drv1, 'USER', drv1))
      assert.equal(r.extra.max_actual_kg, 350)
      const ok = await call('fleet_complete_assignment', a.id, 350, 0, drv1, 'USER', drv1)
      assert.equal(ok.ok, true)
      assert.equal((await truck('TR-003')).load, 450)
      assert.deepEqual(await invariants(), [])
    }))

    test('leftover opens a linked follow-up request and the complaint callback waits for it', () => tx(async () => {
      await setupTr3()
      const c = await newReq('C-LEFT', 120, 'CITIZEN_COMPLAINT')
      const a = (await approve(c.request.id, 'TR-003', 'INTEGRATION', 'complaints')).assignment
      for (const to of ['EN_ROUTE', 'ARRIVED']) await call('fleet_transition_assignment', a.id, to, drv1, 'USER', drv1, null)
      assert.equal((await one(`select callback_pending from public.fleet_collection_requests where id = $1`, [c.request.id])).callback_pending, 'IN_PROGRESS')
      const r = await call('fleet_complete_assignment', a.id, 80, 40, drv1, 'USER', drv1)
      assert.equal(r.ok, true, JSON.stringify(r))
      assert.equal(r.leftover_request.estimated_kg, 40)
      assert.equal(r.leftover_request.status, 'OPEN')
      assert.equal(r.leftover_request.source_type, 'DRIVER_ASSISTANCE')
      // COLLECTED must NOT be reported while the remainder is outstanding
      assert.notEqual((await one(`select callback_pending from public.fleet_collection_requests where id = $1`, [c.request.id])).callback_pending, 'COLLECTED')
      assert.deepEqual(await invariants(), [])
    }))

    test('cancelling the leftover child NEVER reports COLLECTED (that waste was not collected)', () => tx(async () => {
      await setupTr3()
      const c = await newReq('C-CANCEL-CHILD', 120, 'CITIZEN_COMPLAINT')
      const a = (await approve(c.request.id, 'TR-003', 'INTEGRATION', 'complaints')).assignment
      for (const to of ['EN_ROUTE', 'ARRIVED']) await call('fleet_transition_assignment', a.id, to, drv1, 'USER', drv1, null)
      const done = await call('fleet_complete_assignment', a.id, 80, 40, drv1, 'USER', drv1)
      const pending = () => one(`select callback_pending from public.fleet_collection_requests where id = $1`, [c.request.id])
      assert.notEqual((await pending()).callback_pending, 'COLLECTED')
      const r = await call('fleet_cancel_request', done.leftover_request.id, 'spurious', null, 'USER')
      assert.equal(r.ok, true, JSON.stringify(r))
      assert.notEqual((await pending()).callback_pending, 'COLLECTED')
      assert.deepEqual(await invariants(), [])
    }))

    test('a cancelled sibling blocks COLLECTED even when the other leftover is later collected', () => tx(async () => {
      await setupTr3()
      const c = await newReq('C-SIBLINGS', 120, 'CITIZEN_COMPLAINT')
      const a = (await approve(c.request.id, 'TR-003', 'INTEGRATION', 'complaints')).assignment
      for (const to of ['EN_ROUTE', 'ARRIVED']) await call('fleet_transition_assignment', a.id, to, drv1, 'USER', drv1, null)
      // two extra-waste children while the assignment is active, then the root completes in full
      const e1 = await call('fleet_create_assistance', a.id, drv1, 'EXTRA_WASTE', 10, null)
      const e2 = await call('fleet_create_assistance', a.id, drv1, 'EXTRA_WASTE', 15, null)
      assert.equal(e1.ok && e2.ok, true, JSON.stringify([e1, e2]))
      await call('fleet_complete_assignment', a.id, 120, 0, drv1, 'USER', drv1)
      const pending = () => one(`select callback_pending from public.fleet_collection_requests where id = $1`, [c.request.id])
      assert.notEqual((await pending()).callback_pending, 'COLLECTED')        // two children still open
      await call('fleet_cancel_request', e1.request.id, 'not real', null, 'USER')
      const a2 = (await approve(e2.request.id, 'TR-003', 'USER', 'dispatcher')).assignment
      for (const to of ['EN_ROUTE', 'ARRIVED']) await call('fleet_transition_assignment', a2.id, to, drv1, 'USER', drv1, null)
      const done = await call('fleet_complete_assignment', a2.id, 15, 0, drv1, 'USER', drv1)
      assert.equal(done.ok, true, JSON.stringify(done))
      assert.notEqual((await pending()).callback_pending, 'COLLECTED')        // e1 was cancelled = uncollected
      assert.deepEqual(await invariants(), [])
    }))

    test('every piece collected (children included) queues COLLECTED exactly for the root', () => tx(async () => {
      await setupTr3()
      const c = await newReq('C-ALL-DONE', 120, 'CITIZEN_COMPLAINT')
      const a = (await approve(c.request.id, 'TR-003', 'INTEGRATION', 'complaints')).assignment
      for (const to of ['EN_ROUTE', 'ARRIVED']) await call('fleet_transition_assignment', a.id, to, drv1, 'USER', drv1, null)
      const done = await call('fleet_complete_assignment', a.id, 80, 40, drv1, 'USER', drv1)
      const pending = () => one(`select callback_pending from public.fleet_collection_requests where id = $1`, [c.request.id])
      assert.notEqual((await pending()).callback_pending, 'COLLECTED')
      const a2 = (await approve(done.leftover_request.id, 'TR-003', 'USER', 'dispatcher')).assignment
      for (const to of ['EN_ROUTE', 'ARRIVED']) await call('fleet_transition_assignment', a2.id, to, drv1, 'USER', drv1, null)
      await call('fleet_complete_assignment', a2.id, 40, 0, drv1, 'USER', drv1)
      assert.equal((await pending()).callback_pending, 'COLLECTED')
      assert.deepEqual(await invariants(), [])
    }))

    test('a fully collected complaint queues the COLLECTED callback', () => tx(async () => {
      await setupTr3()
      const c = await newReq('C-FULL', 60, 'CITIZEN_COMPLAINT')
      const a = (await approve(c.request.id, 'TR-003', 'INTEGRATION', 'complaints')).assignment
      for (const to of ['EN_ROUTE', 'ARRIVED']) await call('fleet_transition_assignment', a.id, to, drv1, 'USER', drv1, null)
      await call('fleet_complete_assignment', a.id, 60, 0, drv1, 'USER', drv1)
      assert.equal((await one(`select callback_pending from public.fleet_collection_requests where id = $1`, [c.request.id])).callback_pending, 'COLLECTED')
      const ack = await call('fleet_ack_callback', c.request.id, 'IN_PROGRESS', true)   // stale ack must not clear COLLECTED
      assert.equal(ack.updated, false)
      assert.equal((await call('fleet_ack_callback', c.request.id, 'COLLECTED', true)).updated, true)
    }))

    test('invalid transitions are refused; same-state repeats are no-ops', () => tx(async () => {
      await setupTr3()
      const a = (await approve(REQ_PRIMARY, 'TR-003')).assignment
      await failsWithoutChange('INVALID_TRANSITION', () => call('fleet_transition_assignment', a.id, 'ARRIVED', drv1, 'USER', drv1, null))
      await failsWithoutChange('INVALID_TRANSITION', () => call('fleet_complete_assignment', a.id, 10, 0, drv1, 'USER', drv1))
      assert.equal((await call('fleet_transition_assignment', a.id, 'EN_ROUTE', drv1, 'USER', drv1, null)).ok, true)
      const rep = await call('fleet_transition_assignment', a.id, 'EN_ROUTE', drv1, 'USER', drv1, null)
      assert.equal(rep.idempotent_replay, true)
      await failsWithoutChange('INVALID_TRANSITION', () => call('fleet_transition_assignment', a.id, 'DECLINED', drv1, 'USER', drv1, null))
    }))

    test('declining releases the reservation and reopens the request', () => tx(async () => {
      await setupTr3()
      const a = (await approve(REQ_PRIMARY, 'TR-003')).assignment
      const r = await call('fleet_transition_assignment', a.id, 'DECLINED', drv1, 'USER', drv1, 'too far')
      assert.equal(r.ok, true)
      assert.equal((await truck('TR-003')).reserved, 50)
      assert.equal((await one(`select status from public.fleet_collection_requests where id = $1`, [REQ_PRIMARY])).status, 'OPEN')
      assert.deepEqual(await invariants(), [])
    }))

    test("a driver cannot act on another driver's assignment (reported as not found)", () => tx(async () => {
      await setupTr3()
      const a = (await approve(REQ_PRIMARY, 'TR-003')).assignment
      await failsWithoutChange('ASSIGNMENT_NOT_FOUND', () => call('fleet_transition_assignment', a.id, 'ACCEPTED', drv2, 'USER', drv2, null))
      await failsWithoutChange('ASSIGNMENT_NOT_FOUND', () => call('fleet_complete_assignment', a.id, 10, 0, drv2, 'USER', drv2))
      await failsWithoutChange('ASSIGNMENT_NOT_FOUND', () => call('fleet_create_assistance', a.id, drv2, 'BREAKDOWN', null, null))
    }))

    // ---------------------------------------------------------------- assistance
    test('extra-waste assistance creates a linked request and leaves the reservation alone', () => tx(async () => {
      await setupTr3()
      const a = (await approve(REQ_PRIMARY, 'TR-003')).assignment
      const r = await call('fleet_create_assistance', a.id, drv1, 'EXTRA_WASTE', 30, 'more bags')
      assert.equal(r.ok, true, JSON.stringify(r))
      assert.equal(r.request.estimated_kg, 30)
      assert.equal((await truck('TR-003')).reserved, 230)
      assert.deepEqual(await invariants(), [])
      await failsWithoutChange('VALIDATION_ERROR', () => call('fleet_create_assistance', a.id, drv1, 'EXTRA_WASTE', null, null))
      const b = await call('fleet_create_assistance', a.id, drv1, 'BREAKDOWN', null, 'flat tyre')
      assert.equal(b.ok, true); assert.equal(b.request, null)
    }))

    // ---------------------------------------------------------------- request creation
    test('creating the same request twice returns the existing one', () => tx(async () => {
      const a = await newReq('IDEM-1'); const b = await newReq('IDEM-1')
      assert.equal(a.is_new, true); assert.equal(b.is_new, false)
      assert.equal(a.request.id, b.request.id)
    }))

    test('a changed estimate on an open request updates it; an assigned one is left alone', () => tx(async () => {
      await setupTr3()
      const a = await newReq('IDEM-2', 50)
      const b = await newReq('IDEM-2', 90)
      assert.equal(b.request.estimated_kg, 90)
      assert.equal((await approve(a.request.id, 'TR-003')).assignment.reserved_kg, 90)
      const c = await newReq('IDEM-2', 200)
      assert.equal(c.request.estimated_kg, 90)           // reservation was made for 90
      assert.deepEqual(await invariants(), [])
    }))

    test('a collected complaint cannot be dispatched again; a bin can be collected again', () => tx(async () => {
      await db.query(`insert into public.fleet_collection_requests (source_type, source_id, lat, lon, category, estimated_kg, status)
                      values ('CITIZEN_COMPLAINT', 'C-DONE', 12.9, 77.6, 'OTHER', 10, 'COLLECTED'),
                             ('SMART_BIN', 'BIN-9', 12.9, 77.6, 'OVERFLOWING_BIN', 10, 'COLLECTED')`)
      await failsWithoutChange('REQUEST_ALREADY_COLLECTED', () => newReq('C-DONE', 10, 'CITIZEN_COMPLAINT', 'OTHER'))
      const again = await newReq('BIN-9', 10)
      assert.equal(again.ok, true); assert.equal(again.is_new, true)
    }))

    test('a cancelled request is reopened by a new create', () => tx(async () => {
      const a = await newReq('REOPEN-1')
      await call('fleet_cancel_request', a.request.id, 'x', null, 'INTEGRATION')
      const b = await newReq('REOPEN-1')
      assert.equal(b.reopened, true); assert.equal(b.request.status, 'OPEN')
    }))

    test('invalid request input is rejected without writing', () => tx(async () => {
      const bad = [
        ['VALIDATION_ERROR', () => call('fleet_create_request', 'NOPE', 'x', null, 12.9, 77.6, null, null, 'OTHER', 'LOW', 10, 'PROVIDED', 'USER')],
        ['INVALID_COORDINATES', () => call('fleet_create_request', 'SMART_BIN', 'x', null, 91, 77.6, null, null, 'OTHER', 'LOW', 10, 'PROVIDED', 'USER')],
        ['VALIDATION_ERROR', () => call('fleet_create_request', 'SMART_BIN', 'x', null, 12.9, 77.6, null, null, 'OTHER', 'LOW', 0, 'PROVIDED', 'USER')],
        ['VALIDATION_ERROR', () => call('fleet_create_request', 'SMART_BIN', 'x', null, 12.9, 77.6, null, null, 'SERIOUS_THING', 'LOW', 10, 'PROVIDED', 'USER')],
      ]
      for (const [code, fn] of bad) await failsWithoutChange(code, fn)
    }))

    // ---------------------------------------------------------------- GPS
    test('GPS: newer position accepted, older/equal ignored, history only when accepted', () => tx(async () => {
      const now = Date.now()
      const iso = (ms) => new Date(now + ms).toISOString()
      const hist = async () => Number((await one(`select count(*)::int n from public.fleet_truck_locations`)).n)
      await db.query(`update public.fleet_trucks set last_gps_at = now() - interval '1 hour'`)
      const h0 = await hist()
      const a = await call('fleet_record_gps', 'TR-001', 12.5, 77.5, iso(-10000), 'SIMULATOR', 60)
      assert.equal(a.accepted, true)
      const old = await call('fleet_record_gps', 'TR-001', 1, 1, iso(-20000), 'SIMULATOR', 60)
      assert.equal(old.accepted, false); assert.equal(old.reason, 'OUT_OF_ORDER')
      const same = await call('fleet_record_gps', 'TR-001', 2, 2, iso(-10000), 'SIMULATOR', 60)
      assert.equal(same.accepted, false)
      assert.equal(await hist(), h0 + 1)
      const t = await one(`select last_lat from public.fleet_trucks where truck_code = 'TR-001'`)
      assert.equal(t.last_lat, 12.5)
    }))

    test('GPS: far-future rejected, slight future clamped to server time', () => tx(async () => {
      const fut = await call('fleet_record_gps', 'TR-001', 12.5, 77.5, new Date(Date.now() + 3600e3).toISOString(), 'API', 60)
      assert.equal(fut.ok, false); assert.equal(fut.code, 'TIMESTAMP_IN_FUTURE')
      const slight = await call('fleet_record_gps', 'TR-001', 12.5, 77.5, new Date(Date.now() + 30e3).toISOString(), 'API', 60)
      assert.equal(slight.accepted, true)
      const t = await one(`select (last_gps_at <= now())::boolean ok from public.fleet_trucks where truck_code = 'TR-001'`)
      assert.equal(t.ok, true)
      assert.deepEqual(await invariants(), [])
    }))

    test('GPS: bad coordinates, bad source and unknown truck are rejected', () => tx(async () => {
      const t = new Date().toISOString()
      await failsWithoutChange('INVALID_COORDINATES', () => call('fleet_record_gps', 'TR-001', 100, 0, t, 'API', 60))
      await failsWithoutChange('VALIDATION_ERROR', () => call('fleet_record_gps', 'TR-001', 1, 1, t, 'HACK', 60))
      await failsWithoutChange('TRUCK_NOT_FOUND', () => call('fleet_record_gps', 'NOPE', 1, 1, t, 'API', 60))
    }))

    // ---------------------------------------------------------------- trucks
    test('truck registration validates input and rejects duplicates', () => tx(async () => {
      const ok = await call('fleet_create_truck', 'TR-100', 'KA-01-9999', 800, ['GENERAL'], 'Koramangala', null)
      assert.equal(ok.ok, true); assert.equal(ok.truck.available_capacity_kg, 800)
      await failsWithoutChange('DUPLICATE_TRUCK', () => call('fleet_create_truck', 'TR-100', 'KA-01-8888', 800, ['GENERAL'], null, null))
      await failsWithoutChange('VALIDATION_ERROR', () => call('fleet_create_truck', 'bad code', 'KA-01-7777', 800, ['GENERAL'], null, null))
      await failsWithoutChange('VALIDATION_ERROR', () => call('fleet_create_truck', 'TR-101', 'KA-01-7777', -5, ['GENERAL'], null, null))
      await failsWithoutChange('VALIDATION_ERROR', () => call('fleet_create_truck', 'TR-101', 'KA-01-7777', 500, ['TOXIC'], null, null))
    }))

    test('capacity cannot drop below load + reserved; reserved/load/GPS cannot be edited', () => tx(async () => {
      const r = await failsWithoutChange('CAPACITY_BELOW_COMMITMENTS', () => call('fleet_update_truck', 'TR-002', { max_capacity_kg: 250 }, false, null))
      assert.equal(r.extra.reserved_kg, 100)
      assert.equal((await call('fleet_update_truck', 'TR-002', { max_capacity_kg: 300 }, false, null)).ok, true)
      for (const k of ['reserved_kg', 'current_load_kg', 'last_lat', 'last_gps_at', 'id'])
        await failsWithoutChange('VALIDATION_ERROR', () => call('fleet_update_truck', 'TR-002', { [k]: 1 }, false, null))
    }))

    test('driver linking: must be a driver, unique, not while assignments are active', () => tx(async () => {
      await failsWithoutChange('NOT_A_DRIVER', () => call('fleet_update_truck', 'TR-001', { driver_id: other }, false, null))
      assert.equal((await call('fleet_update_truck', 'TR-001', { driver_id: drv1 }, false, null)).ok, true)
      await call('fleet_create_truck', 'TR-200', 'KA-02-2000', 500, ['GENERAL'], null, null)
      await failsWithoutChange('DRIVER_ALREADY_ASSIGNED', () => call('fleet_update_truck', 'TR-200', { driver_id: drv1 }, false, null))
      // TR-002 has an active seeded assignment
      await failsWithoutChange('TRUCK_HAS_ACTIVE_ASSIGNMENTS', () => call('fleet_update_truck', 'TR-002', { driver_id: drv2 }, false, null))
      assert.equal((await call('fleet_update_truck', 'TR-001', { driver_id: null }, false, null)).ok, true)
    }))

    test('taking a truck out of service needs an explicit cancel of its assignments', () => tx(async () => {
      await failsWithoutChange('TRUCK_HAS_ACTIVE_ASSIGNMENTS', () => call('fleet_update_truck', 'TR-002', { status: 'MAINTENANCE' }, false, null))
      const r = await call('fleet_update_truck', 'TR-002', { status: 'MAINTENANCE' }, true, null)
      assert.equal(r.ok, true, JSON.stringify(r))
      assert.equal(r.released_kg, 100)
      assert.equal((await truck('TR-002')).reserved, 0)
      assert.deepEqual(await invariants(), [])
    }))

    test('load adjustment: bounded by capacity - reserved, reason required, driver owns the truck', () => tx(async () => {
      await db.query('update public.fleet_trucks set driver_id = $1 where id = $2', [drv1, T3])
      const ok = await call('fleet_adjust_load', 'TR-003', 0, 'unloaded at depot', null, 'USER', drv1)
      assert.equal(ok.ok, true); assert.equal((await truck('TR-003')).load, 0)
      await failsWithoutChange('LOAD_EXCEEDS_CAPACITY', () => call('fleet_adjust_load', 'TR-003', 451, 'x', null, 'USER', drv1))
      await failsWithoutChange('VALIDATION_ERROR', () => call('fleet_adjust_load', 'TR-003', -1, 'x', null, 'USER', drv1))
      await failsWithoutChange('VALIDATION_ERROR', () => call('fleet_adjust_load', 'TR-003', 10, '', null, 'USER', drv1))
      await failsWithoutChange('TRUCK_NOT_FOUND', () => call('fleet_adjust_load', 'TR-003', 10, 'x', null, 'USER', drv2))
    }))

    // ---------------------------------------------------------------- privileges
    test('browser roles cannot execute any fleet function; the backend role can', async () => {
      const fns = await rows(`select p.oid::regprocedure::text as sig from pg_proc p join pg_namespace n on n.oid = p.pronamespace
                               where n.nspname = 'public' and p.proname like 'fleet\\_%'`)
      assert.ok(fns.length >= 20, `found ${fns.length} fleet functions`)
      for (const { sig } of fns) {
        for (const role of ['anon', 'authenticated', 'public'])
          assert.equal((await one(`select has_function_privilege('${role}', '${sig}'::regprocedure, 'execute') as ok`)).ok, false, `${role} may execute ${sig}`)
        assert.equal((await one(`select has_function_privilege('service_role', '${sig}'::regprocedure, 'execute') as ok`)).ok, true, sig)
      }
    })

    test('no fleet function is SECURITY DEFINER and all pin the search_path', async () => {
      const bad = await rows(`select p.proname from pg_proc p join pg_namespace n on n.oid = p.pronamespace
        where n.nspname = 'public' and p.proname like 'fleet\\_%' and p.proname <> 'fleet_check_invariants'
          and (p.prosecdef or p.proconfig is null or not (p.proconfig::text like '%search_path=public%'))`)
      assert.deepEqual(bad, [])
    })

    test('migration 003 can be applied a second time and leaves the data alone', async () => {
      const before = await snapshot()
      await db.exec(m003)
      assert.equal(await snapshot(), before)
    })
  })
}
