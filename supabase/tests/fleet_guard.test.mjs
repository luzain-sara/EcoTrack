// Member 2 Phase 6A: the source-key cancellation guard (migration 006, fleet_cancel_request_guarded).
// Throwaway Postgres (PGlite), every test in a rolled-back transaction. One connection: this proves the logic,
// "a refusal changes nothing" and idempotency. The cancel-vs-en-route race needs two sessions; the lock-order
// argument is in the migration header and the live two-thread check is backend/scripts/m3_contract_check.py.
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

for (const [label, setup] of [['with automatic grants', AUTO_GRANTS], ['without automatic grants', '']]) {
  describe(`cancel guard (migration 006) ${label}`, () => {
    let db, drv
    const rows = async (sql, p) => (await db.query(sql, p)).rows
    const one = async (sql, p) => (await rows(sql, p))[0]
    async function tx(fn) {
      await db.exec('begin')
      try { await db.exec('set local role service_role'); return await fn() } finally { await db.exec('rollback') }
    }
    const call = async (name, ...args) => (await one(`select public.${name}(${args.map((_, i) => `$${i + 1}`).join(', ')}) as r`, args)).r
    const invariants = () => rows('select * from public.fleet_check_invariants()')
    const snapshot = async () => JSON.stringify([
      await rows('select * from public.fleet_trucks order by id'),
      await rows('select * from public.fleet_collection_requests order by id'),
      await rows('select * from public.fleet_assignments order by id'),
    ])
    const key = (id, block = true) => call('fleet_cancel_request_guarded', id, 'Complaint rejected', null, 'INTEGRATION', block)
    const reserved = async () => Number((await one(`select reserved_kg::float r from public.fleet_trucks where id = $1`, [T3])).r)

    // A complaint-free SMART_BIN request, assigned to TR-003 (free 250 kg), driver linked, GPS fresh
    async function assigned(srcId, kg = 40) {
      await db.query('update public.fleet_trucks set driver_id = $1 where id = $2', [drv, T3])
      await db.query('update public.fleet_trucks set last_gps_at = now()')
      const q = await call('fleet_create_request', 'SMART_BIN', srcId, 'REF-' + srcId, 12.97, 77.6, 'Indiranagar', null, 'OVERFLOWING_BIN', 'MEDIUM', kg, 'PROVIDED', 'INTEGRATION')
      assert.equal(q.ok, true, JSON.stringify(q))
      const id = q.request.id
      const a = await call('fleet_approve_assignment', id, 'TR-003', null, 'INTEGRATION', 'test', 120, 3)
      assert.equal(a.ok, true, JSON.stringify(a))
      return { id, assignment: a.assignment.id }
    }
    const go = async (assignment, to) => {
      const r = await call('fleet_transition_assignment', assignment, to, null, 'USER', drv, null)
      assert.equal(r.ok, true, JSON.stringify(r))
    }

    before(async () => {
      db = new PGlite()
      await db.exec(stub); await db.exec(setup)
      for (const m of [m001, m002, m003, m004, m006, m007, seed]) await db.exec(m)
      const id = (await one(`insert into auth.users (email) values ('d@x.com') returning id`)).id
      await db.query(`update public.profiles set role = 'driver' where id = $1`, [id]); drv = id
    })
    after(() => db.close())

    test('ASSIGNED and ACCEPTED: the key may cancel; the reservation is released once', () => tx(async () => {
      const x = await assigned('G-1'); const before = await reserved()
      const r = await key(x.id)
      assert.equal(r.ok, true, JSON.stringify(r)); assert.equal(r.released_kg, 40)
      assert.equal(await reserved(), before - 40)
      assert.equal(r.request.status, 'CANCELLED')
      const y = await assigned('G-2'); await go(y.assignment, 'ACCEPTED')
      assert.equal((await key(y.id)).ok, true)
      assert.deepEqual(await invariants(), [])
    }))

    for (const step of ['EN_ROUTE', 'ARRIVED']) {
      test(`${step}: the key is refused with REQUEST_IN_PROGRESS and NOTHING changes`, () => tx(async () => {
        const x = await assigned('G-3'); await go(x.assignment, 'EN_ROUTE'); if (step === 'ARRIVED') await go(x.assignment, 'ARRIVED')
        const before = await snapshot(), res = await reserved()
        const r = await key(x.id)
        assert.equal(r.ok, false); assert.equal(r.code, 'REQUEST_IN_PROGRESS')
        assert.equal(r.extra.assignment_status, step); assert.equal(r.extra.status, 'IN_PROGRESS')
        assert.equal(await snapshot(), before, 'a refusal must not write anything'); assert.equal(await reserved(), res)
        assert.deepEqual(await invariants(), [])
        // the refusal leaves the job fully workable: the driver can still finish it
        if (step === 'EN_ROUTE') await go(x.assignment, 'ARRIVED')
        const c = await call('fleet_complete_assignment', x.assignment, 40, 0, null, 'USER', drv)
        assert.equal(c.ok, true, JSON.stringify(c))
        assert.deepEqual(await invariants(), [])
      }))

      test(`${step}: staff cancellation (guard off) still works and releases capacity`, () => tx(async () => {
        const x = await assigned('G-4'); await go(x.assignment, 'EN_ROUTE'); if (step === 'ARRIVED') await go(x.assignment, 'ARRIVED')
        const before = await reserved()
        const r = await key(x.id, false)
        assert.equal(r.ok, true, JSON.stringify(r)); assert.equal(r.released_kg, 40); assert.equal(await reserved(), before - 40)
        assert.deepEqual(await invariants(), [])
      }))
    }

    test('a repeat cancel after a staff cancel is still an idempotent success for the key (the guard comes after the idempotency checks)', () => tx(async () => {
      const x = await assigned('G-5'); await go(x.assignment, 'EN_ROUTE')
      assert.equal((await key(x.id, false)).ok, true)
      const again = await key(x.id, true)
      assert.equal(again.ok, true, JSON.stringify(again)); assert.equal(again.released_kg, 0)
      assert.deepEqual(await invariants(), [])
    }))

    test('COLLECTED, unknown id and a bad reason keep their own answers', () => tx(async () => {
      const x = await assigned('G-6'); await go(x.assignment, 'EN_ROUTE'); await go(x.assignment, 'ARRIVED')
      assert.equal((await call('fleet_complete_assignment', x.assignment, 40, 0, null, 'USER', drv)).ok, true)
      assert.equal((await key(x.id)).code, 'REQUEST_ALREADY_COLLECTED')
      assert.equal((await key('00000000-0000-4000-8000-0000000000aa')).code, 'REQUEST_NOT_FOUND')
      assert.equal((await call('fleet_cancel_request_guarded', x.id, '  ', null, 'INTEGRATION', true)).code, 'VALIDATION_ERROR')
    }))

    test('a null guard flag means "off" (same as fleet_cancel_request); the guard is explicit opt-in', () => tx(async () => {
      const x = await assigned('G-7'); await go(x.assignment, 'EN_ROUTE')
      const r = await call('fleet_cancel_request_guarded', x.id, 'staff', null, 'USER', null)
      assert.equal(r.ok, true, JSON.stringify(r))
    }))

    test('the guarded function is backend-only (not executable by anon / authenticated), and 006 re-runs cleanly', async () => {
      await db.exec(m006)
      const r = await one(`select has_function_privilege('anon', p.oid, 'execute') a, has_function_privilege('authenticated', p.oid, 'execute') u,
           has_function_privilege('service_role', p.oid, 'execute') s from pg_proc p where p.proname = 'fleet_cancel_request_guarded'`)
      assert.deepEqual(r, { a: false, u: false, s: true })
      assert.equal((await rows(`select 1 from pg_proc where proname = 'fleet_cancel_request_guarded'`)).length, 1)
    })
  })
}
