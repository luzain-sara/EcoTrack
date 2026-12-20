// Member 2 Phase 6B corrective pass (migration 007), the parts that are not about a withdrawn truck:
//   * controlled staff recovery of a PARKED outbound callback (fleet_callback_requeue)   -- Opus review I2
//   * permissions of the new functions and the trigger
//   * truck-code format (a code must start with a letter or digit) and the migration's pre-flight  -- truck-code mismatch
// Real 001-004 + 006 + 007 SQL in a throwaway Postgres (PGlite); every test runs in a rolled-back transaction.
import { PGlite } from '@electric-sql/pglite'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { after, before, describe, test } from 'node:test'

const read = (f) => readFileSync(new URL(f, import.meta.url), 'utf8')
const [stub, m001, m002, m003, m004, m006, m007, seed] = [
  './supabase_stub.sql', '../migrations/001_member3_citizen_portal.sql', '../migrations/002_member2_fleet_dispatch.sql',
  '../migrations/003_member2_fleet_operations.sql', '../migrations/004_member2_dispatch_engine.sql',
  '../migrations/006_member2_cancel_guard.sql', '../migrations/007_member2_quote_guard_and_callback_recovery.sql',
  '../seed/fleet_demo_seed.sql'].map(read)
const AUTO_GRANTS = `
  alter default privileges in schema public grant all on tables to anon, authenticated, service_role;
  alter default privileges in schema public grant execute on functions to anon, authenticated;`
const T2 = 'f1ee7000-0000-4000-8000-000000000002'
const MAX = 8          // callback_max_attempts (the backend passes its setting)
const ADMIN = '00000000-0000-4000-8000-0000000000ad'

for (const [label, setup] of [['with automatic grants', AUTO_GRANTS], ['without automatic grants', '']]) {
  describe(`parked-callback recovery, permissions and truck-code format ${label}`, () => {
    let db, drv, admin
    const rows = async (sql, p) => (await db.query(sql, p)).rows
    const one = async (sql, p) => (await rows(sql, p))[0]
    async function tx(fn, role = 'service_role') {
      await db.exec('begin')
      try { if (role) await db.exec(`set local role ${role}`); return await fn() } finally { await db.exec('rollback') }
    }
    const call = async (name, ...args) => (await one(`select public.${name}(${args.map((_, i) => `$${i + 1}`).join(', ')}) as r`, args)).r
    const invariants = () => rows('select * from public.fleet_check_invariants()')
    const request = (id) => one('select * from public.fleet_collection_requests where id = $1', [id])
    const truck = (id) => one('select reserved_kg::float r, current_load_kg::float l from public.fleet_trucks where id = $1', [id])
    const assignments = (id) => rows('select id, status, reserved_kg::float kg from public.fleet_assignments where request_id = $1 order by id', [id])
    const requeue = (id, status, reason = 'Member 3 deployed the receiver fix', maxAttempts = MAX, actor = admin) =>
      call('fleet_callback_requeue', id, status, maxAttempts, reason, actor)
    const go = async (assignment, to) => {
      const r = await call('fleet_transition_assignment', assignment, to, null, 'USER', drv, null)
      assert.equal(r.ok, true, JSON.stringify(r))
    }

    // a complaint request approved on TR-002 (50 kg)
    async function approvedComplaint(sourceId) {
      await db.query('update public.fleet_trucks set driver_id = $1, last_gps_at = now() where id = $2', [drv, T2])
      const q = await call('fleet_create_request', 'CITIZEN_COMPLAINT', sourceId, 'REF-' + sourceId, 12.97, 77.6, 'Indiranagar', null, 'OTHER', 'MEDIUM', 50, 'PROVIDED', 'INTEGRATION')
      assert.equal(q.ok, true, JSON.stringify(q))
      assert.equal((await call('fleet_save_recommendation', q.request.id, '{}', 'TR-002', true)).ok, true)
      const a = await call('fleet_approve_quoted', q.request.id, null, 1, null, 'INTEGRATION', 'dispatcher', 120, 3)
      assert.equal(a.ok, true, JSON.stringify(a))
      return { id: q.request.id, assignment: a.assignment.id }
    }
    // collected complaint whose COLLECTED report was parked by the sender (attempts 1000)
    async function parkedCollected(sourceId) {
      const x = await approvedComplaint(sourceId)
      await go(x.assignment, 'EN_ROUTE'); await go(x.assignment, 'ARRIVED')
      const done = await call('fleet_complete_assignment', x.assignment, 50, 0, null, 'USER', drv)
      assert.equal(done.ok, true, JSON.stringify(done))
      assert.equal((await request(x.id)).callback_pending, 'COLLECTED')
      assert.equal((await call('fleet_callback_giveup', x.id, 'COLLECTED', 'MAX_ATTEMPTS')).updated, true)
      assert.equal((await request(x.id)).callback_attempts, 1000)
      return x
    }

    before(async () => {
      db = new PGlite()
      await db.exec(stub); await db.exec(setup)
      for (const m of [m001, m002, m003, m004, m006, m007, seed]) await db.exec(m)
      const mk = async (email, role) => {
        const id = (await one(`insert into auth.users (email) values ($1) returning id`, [email])).id
        await db.query(`update public.profiles set role = $2 where id = $1`, [id, role]); return id
      }
      drv = await mk('d@x.com', 'driver'); admin = await mk('a@x.com', 'admin')
    })
    after(() => db.close())

    // ------------------------------------------------------------------ I2: requeue
    test('a parked COLLECTED report can be requeued by staff: ONLY the attempt counter changes (state, assignment, capacity and the pending status are untouched), and it is audited', () => tx(async () => {
      const x = await parkedCollected('R-1')
      const [reqBefore, asgBefore, truckBefore] = [await request(x.id), await assignments(x.id), await truck(T2)]
      const r = await requeue(x.id, 'COLLECTED')
      assert.equal(r.ok, true, JSON.stringify(r)); assert.equal(r.requeued, true); assert.equal(r.previous_attempts, 1000); assert.equal(r.status, 'COLLECTED')
      const after = await request(x.id)
      assert.equal(after.callback_attempts, 0); assert.equal(after.callback_pending, 'COLLECTED')
      for (const k of ['status', 'recommendation_version', 'quoted_truck_id', 'estimated_kg', 'source_id', 'public_id'])
        assert.deepEqual(after[k], reqBefore[k], k)
      assert.deepEqual(await assignments(x.id), asgBefore); assert.deepEqual(await truck(T2), truckBefore)
      const audit = await one(`select actor_id, details from public.audit_logs where action = 'CALLBACK_REQUEUED' and entity_id = $1`, [x.id])
      assert.equal(audit.actor_id, admin); assert.equal(audit.details.status, 'COLLECTED'); assert.equal(audit.details.previous_attempts, 1000)
      assert.match(audit.details.reason, /receiver fix/)
      assert.deepEqual(await invariants(), [])
    }))

    test('after a requeue the normal outbox rules apply again: a delivered ack clears it, a failed one counts, a stale-status ack changes nothing', () => tx(async () => {
      const x = await parkedCollected('R-2')
      await requeue(x.id, 'COLLECTED')
      await call('fleet_ack_callback', x.id, 'IN_PROGRESS', true)                 // delivering a different status can not clear it
      assert.equal((await request(x.id)).callback_pending, 'COLLECTED')
      await call('fleet_ack_callback', x.id, 'COLLECTED', false)                  // a failed try counts again from 0
      assert.equal((await request(x.id)).callback_attempts, 1)
      await call('fleet_ack_callback', x.id, 'COLLECTED', true)
      assert.equal((await request(x.id)).callback_pending, null)
      assert.equal((await requeue(x.id, 'COLLECTED')).code, 'CALLBACK_NOT_PENDING', 'nothing left to requeue once delivered')
    }))

    test('a second requeue is refused (it is no longer parked) and does not reset the counter again; the operator can park-and-requeue again only after the sender parks it', () => tx(async () => {
      const x = await parkedCollected('R-3')
      assert.equal((await requeue(x.id, 'COLLECTED')).ok, true)
      const again = await requeue(x.id, 'COLLECTED')
      assert.equal(again.ok, false); assert.equal(again.code, 'CALLBACK_NOT_PARKED'); assert.equal(again.extra.attempts, 0)
      await call('fleet_ack_callback', x.id, 'COLLECTED', false); await call('fleet_ack_callback', x.id, 'COLLECTED', false)
      assert.equal((await requeue(x.id, 'COLLECTED')).code, 'CALLBACK_NOT_PARKED', 'still being retried (2 of 8)')
      assert.equal((await call('fleet_callback_giveup', x.id, 'COLLECTED', 'MAX_ATTEMPTS')).updated, true)
      assert.equal((await requeue(x.id, 'COLLECTED')).ok, true)
      assert.equal((await rows(`select 1 from public.audit_logs where action = 'CALLBACK_REQUEUED' and entity_id = $1`, [x.id])).length, 2)
    }))

    test('the threshold is the configured maximum, not a magic number: attempts at or above it count as parked (the sender never selects them)', () => tx(async () => {
      const x = await parkedCollected('R-4')
      await db.query('update public.fleet_collection_requests set callback_attempts = 8 where id = $1', [x.id])    // ran out of attempts, giveup call lost
      assert.equal((await requeue(x.id, 'COLLECTED', 'r', 9)).code, 'CALLBACK_NOT_PARKED', 'with a maximum of 9, eight attempts is not parked')
      assert.equal((await requeue(x.id, 'COLLECTED', 'r', 8)).ok, true)
    }))

    test('compare-and-set: the status the operator saw must still be the waiting one (a newer callback is never requeued by mistake)', () => tx(async () => {
      const x = await parkedCollected('R-5')
      const wrong = await requeue(x.id, 'IN_PROGRESS')
      assert.equal(wrong.ok, false); assert.equal(wrong.code, 'CALLBACK_CHANGED'); assert.equal(wrong.extra.status, 'COLLECTED')
      assert.equal((await request(x.id)).callback_attempts, 1000, 'refused: nothing changed')
    }))

    test('a parked IN_PROGRESS report (request under way) can be requeued; the request keeps its state', () => tx(async () => {
      const x = await approvedComplaint('R-6')
      await go(x.assignment, 'EN_ROUTE')
      assert.equal((await request(x.id)).callback_pending, 'IN_PROGRESS')
      assert.equal((await call('fleet_callback_giveup', x.id, 'IN_PROGRESS', 'REJECTED')).updated, true)
      const r = await requeue(x.id, 'IN_PROGRESS')
      assert.equal(r.ok, true, JSON.stringify(r))
      const after = await request(x.id)
      assert.equal(after.callback_attempts, 0); assert.equal(after.status, 'IN_PROGRESS'); assert.equal(after.callback_pending, 'IN_PROGRESS')
      assert.deepEqual(await invariants(), [])
    }))

    test('a parked IN_PROGRESS report on a COLLECTED request whose leftover child is still open can be requeued (the COLLECTED report is deferred, the IN_PROGRESS one is still owed)', () => tx(async () => {
      const x = await approvedComplaint('R-6b')
      await go(x.assignment, 'EN_ROUTE'); await go(x.assignment, 'ARRIVED')
      const done = await call('fleet_complete_assignment', x.assignment, 30, 20, null, 'USER', drv)           // 20 kg left over: a child request stays open
      assert.equal(done.ok, true, JSON.stringify(done))
      const r = await request(x.id)
      assert.equal(r.status, 'COLLECTED'); assert.equal(r.callback_pending, 'IN_PROGRESS', 'COLLECTED is withheld while the child is open')
      assert.equal((await call('fleet_callback_giveup', x.id, 'IN_PROGRESS', 'MAX_ATTEMPTS')).updated, true)
      const q = await requeue(x.id, 'IN_PROGRESS')
      assert.equal(q.ok, true, JSON.stringify(q)); assert.equal((await request(x.id)).callback_attempts, 0)
    }))

    test('ordering: the report stays a single slot. A newer COLLECTED replaces a parked IN_PROGRESS with attempts 0, so the IN_PROGRESS requeue is refused (CALLBACK_CHANGED)', () => tx(async () => {
      const x = await approvedComplaint('R-7')
      await go(x.assignment, 'EN_ROUTE')
      await call('fleet_callback_giveup', x.id, 'IN_PROGRESS', 'REJECTED')
      await go(x.assignment, 'ARRIVED')
      const done = await call('fleet_complete_assignment', x.assignment, 50, 0, null, 'USER', drv)
      assert.equal(done.ok, true, JSON.stringify(done))
      const r = await request(x.id)
      assert.equal(r.callback_pending, 'COLLECTED'); assert.equal(r.callback_attempts, 0)       // the newest state is queued fresh by the transition itself
      assert.equal((await requeue(x.id, 'IN_PROGRESS')).code, 'CALLBACK_CHANGED')
      assert.equal((await requeue(x.id, 'COLLECTED')).code, 'CALLBACK_NOT_PARKED')
    }))

    test('a marker that does not match the authoritative state is refused (CALLBACK_NOT_REQUEUEABLE) instead of being resent', () => tx(async () => {
      const x = await approvedComplaint('R-8')
      // synthetic states that the real transitions never produce: a COLLECTED report for a request that is not collected
      await db.query(`update public.fleet_collection_requests set callback_pending = 'COLLECTED', callback_attempts = 1000 where id = $1`, [x.id])
      const r = await requeue(x.id, 'COLLECTED')
      assert.equal(r.ok, false); assert.equal(r.code, 'CALLBACK_NOT_REQUEUEABLE'); assert.equal(r.extra.status, 'ASSIGNED')
      // ... and a callback on a non-complaint request
      const bin = await call('fleet_create_request', 'SMART_BIN', 'R-BIN', 'B', 12.97, 77.6, 'Indiranagar', null, 'OVERFLOWING_BIN', 'MEDIUM', 50, 'PROVIDED', 'USER')
      await db.query(`update public.fleet_collection_requests set callback_pending = 'IN_PROGRESS', callback_attempts = 1000, status = 'IN_PROGRESS' where id = $1`, [bin.request.id])
      assert.equal((await requeue(bin.request.id, 'IN_PROGRESS')).code, 'CALLBACK_NOT_REQUEUEABLE')
      // a cancelled request never has a waiting callback (cancel clears it)
      const y = await approvedComplaint('R-9')
      await call('fleet_cancel_request', y.id, 'Complaint rejected', null, 'INTEGRATION')
      assert.equal((await request(y.id)).callback_pending, null)
      assert.equal((await requeue(y.id, 'COLLECTED')).code, 'CALLBACK_NOT_PENDING')
    }))

    test('validation: unknown request, unknown status, empty / over-long reason and a bad maximum change nothing', () => tx(async () => {
      const x = await parkedCollected('R-10')
      assert.equal((await requeue('00000000-0000-4000-8000-0000000000aa', 'COLLECTED')).code, 'REQUEST_NOT_FOUND')
      for (const bad of ['', '   ', 'x'.repeat(201), null]) assert.equal((await requeue(x.id, 'COLLECTED', bad)).code, 'VALIDATION_ERROR', JSON.stringify(bad))
      for (const bad of ['SENT', null, 'collected']) assert.equal((await requeue(x.id, bad)).code, 'VALIDATION_ERROR', String(bad))
      for (const bad of [0, -1, null]) assert.equal((await requeue(x.id, 'COLLECTED', 'ok', bad)).code, 'VALIDATION_ERROR', String(bad))
      assert.equal((await request(x.id)).callback_attempts, 1000)
      assert.equal((await requeue(x.id, 'COLLECTED', 'x'.repeat(200))).ok, true, 'exactly 200 characters is allowed')
    }))

    test('a re-request of the collected complaint is still REQUEST_ALREADY_COLLECTED: recovery goes through the requeue, never through a new request', () => tx(async () => {
      const x = await parkedCollected('R-11')
      await requeue(x.id, 'COLLECTED')
      const again = await call('fleet_create_request', 'CITIZEN_COMPLAINT', 'R-11', 'REF-R-11', 12.97, 77.6, 'Indiranagar', null, 'OTHER', 'MEDIUM', 50, 'PROVIDED', 'INTEGRATION')
      assert.equal(again.code, 'REQUEST_ALREADY_COLLECTED')
    }))

    // ------------------------------------------------------------------ permissions
    test('the new functions are backend-only: anon and authenticated are refused, service_role is not', async () => {
      const sqls = [
        `select public.fleet_callback_requeue('00000000-0000-4000-8000-0000000000aa'::uuid, 'COLLECTED', 8, 'x', null)`,
        `select public.fleet_approve_quoted('00000000-0000-4000-8000-0000000000aa'::uuid, null, null, null, 'INTEGRATION', 'x', 120, 3)`,
        `select public.fleet_requests_quote_guard()`]
      for (const role of ['anon', 'authenticated']) {
        for (const sql of sqls) {
          await db.exec('begin')
          try {
            await db.exec(`set local role ${role}`)
            await assert.rejects(() => db.query(sql), /permission denied/i, `${role}: ${sql}`)
          } finally { await db.exec('rollback') }
        }
      }
      await tx(async () => {
        assert.equal((await requeue('00000000-0000-4000-8000-0000000000aa', 'COLLECTED')).code, 'REQUEST_NOT_FOUND')
        assert.equal((await call('fleet_approve_quoted', '00000000-0000-4000-8000-0000000000aa', null, null, null, 'INTEGRATION', 'x', 120, 3)).code, 'REQUEST_NOT_FOUND')
      })
    })

    test('every fleet_* function (including the three new objects) is backend-only', async () => {
      const bad = await rows(`select p.oid::regprocedure::text as sig,
          has_function_privilege('anon', p.oid, 'execute') as a, has_function_privilege('authenticated', p.oid, 'execute') as u,
          has_function_privilege('service_role', p.oid, 'execute') as s
        from pg_proc p join pg_namespace n on n.oid = p.pronamespace where n.nspname='public' and p.proname like 'fleet\\_%'`)
      for (const name of ['fleet_callback_requeue', 'fleet_approve_quoted', 'fleet_requests_quote_guard'])
        assert.equal(bad.filter((r) => r.sig.startsWith(name + '(')).length, 1, name)
      assert.deepEqual(bad.filter((r) => r.a || r.u || !r.s), [])
    })

    test('the trigger does not need the updating role to hold EXECUTE on it (a plain table update by service_role still bumps)', () => tx(async () => {
      const x = await approvedComplaint('R-12')
      await db.query(`update public.fleet_collection_requests set quoted_truck_id = null where id = $1`, [x.id])
      assert.equal((await request(x.id)).recommendation_version, 2)
    }))

    // ------------------------------------------------------------------ truck-code format
    test('a truck code must start with a letter or digit (the format Member 3 can read); ordinary codes still work', () => tx(async () => {
      for (const bad of ['-AB', '--', '-1-2']) {
        await db.exec('savepoint s')
        await assert.rejects(() => call('fleet_create_truck', bad, 'KA01-' + bad.length + 'XY', 500, ['GENERAL'], null, null), /fleet_trucks_code_format/, bad)
        await db.exec('rollback to savepoint s')
      }
      for (const good of ['TR-004', 'A1', '9-9', 'ABCDEFGHIJ0123456789']) {
        const r = await call('fleet_create_truck', good, 'KA02-' + good.slice(0, 10), 500, ['GENERAL'], null, null)
        assert.equal(r.ok, true, `${good}: ${JSON.stringify(r)}`)
      }
      assert.equal((await call('fleet_create_truck', 'ABCDEFGHIJ01234567890', 'KA03-LONG', 500, ['GENERAL'], null, null)).code, 'VALIDATION_ERROR')
      assert.deepEqual(await invariants(), [])
    }))

    test('the migration refuses to run (before changing anything) when an existing truck code would break the rule, and is harmless to run twice', async () => {
      await db.exec('begin')
      try {
        await db.exec('alter table public.fleet_trucks drop constraint fleet_trucks_code_format')
        await db.query(`insert into public.fleet_trucks (truck_code, registration, max_capacity_kg) values ('-BAD', 'KA09-BAD', 100)`)
        await db.exec('savepoint s')
        await assert.rejects(() => db.exec(m007), /stopped before changing anything: truck code\(s\) -BAD/)
        await db.exec('rollback to savepoint s')
        await db.query(`delete from public.fleet_trucks where truck_code = '-BAD'`)
        await db.exec(m007); await db.exec(m007)                                  // now it applies, and again
        assert.equal((await rows(`select 1 from pg_trigger where tgname = 'fleet_requests_quote_guard'`)).length, 1)
        assert.equal((await rows(`select 1 from pg_constraint where conname = 'fleet_trucks_code_format'`)).length, 1)
      } finally { await db.exec('rollback') }
    })
  })
}
