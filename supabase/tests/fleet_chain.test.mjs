// Member 2: the WHOLE migration chain together (001 -> 002 -> 003 -> 004 -> 005 -> 006) on a throwaway Postgres (PGlite),
// in the order the shared project will get them AND with Member 3's 005 applied before 002-004, plus re-runs.
// Member 3's 005 only adds columns to public.complaints; this proves it does not collide with the fleet schema,
// the backend-only function privileges, or the seed data. One connection: no parallel-race claims.
import { PGlite } from '@electric-sql/pglite'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { after, before, describe, test } from 'node:test'

const read = (f) => readFileSync(new URL(f, import.meta.url), 'utf8')
const [stub, m001, m002, m003, m004, m005, m006, m007, m010, seed] = [
  './supabase_stub.sql', '../migrations/001_member3_citizen_portal.sql', '../migrations/002_member2_fleet_dispatch.sql',
  '../migrations/003_member2_fleet_operations.sql', '../migrations/004_member2_dispatch_engine.sql',
  '../migrations/005_member3_dispatch_sync.sql', '../migrations/006_member2_cancel_guard.sql', '../migrations/007_member2_quote_guard_and_callback_recovery.sql', '../migrations/010_member2_smart_bin_request_identity.sql',
  '../seed/fleet_demo_seed.sql'].map(read)

const AUTO_GRANTS = `
  alter default privileges in schema public grant all on tables to anon, authenticated, service_role;
  alter default privileges in schema public grant execute on functions to anon, authenticated;`
const NEW_COLUMNS = ['dispatch_meta', 'dispatch_cancel_status', 'dispatch_cancel_attempts', 'dispatch_cancel_error', 'dispatch_cancelled_at']
const ORDERS = {
  'in numeric order (001, 002, 003, 004, 005, 006, 007, 010)': (run) => [m001, m002, m003, m004, m005, m006, m007, m010].reduce((p, m) => p.then(() => run(m)), Promise.resolve()),
  '005 before the fleet migrations (001, 005, 002, 003, 004, 006, 007, 010)': (run) => [m001, m005, m002, m003, m004, m006, m007, m010].reduce((p, m) => p.then(() => run(m)), Promise.resolve()),
  'the hosted order (001-004 live, then 006, 007, 005, 010)': (run) => [m001, m002, m003, m004, m006, m007, m005, m010].reduce((p, m) => p.then(() => run(m)), Promise.resolve()),
}

for (const [grants, setup] of [['with automatic grants', AUTO_GRANTS], ['without automatic grants', '']]) {
  for (const [order, apply] of Object.entries(ORDERS)) {
    describe(`migration chain ${order}, ${grants}`, () => {
      let db
      const rows = async (sql, p) => (await db.query(sql, p)).rows
      before(async () => {
        db = new PGlite()
        await db.exec(stub); await db.exec(setup)
        await apply((m) => db.exec(m))
        await db.exec(seed)
      })
      after(() => db.close())

      test('every migration applied and the complaints columns of 005 exist', async () => {
        const cols = (await rows(`select column_name from information_schema.columns where table_schema='public' and table_name='complaints'`)).map((r) => r.column_name)
        for (const c of NEW_COLUMNS) assert.ok(cols.includes(c), c)
        assert.equal((await rows(`select count(*)::int n from public.fleet_trucks`))[0].n, 3)
      })

      test('re-running 004, 005, 006, 007 and 010 changes nothing and breaks nothing', async () => {
        await db.exec(m004); await db.exec(m005); await db.exec(m006); await db.exec(m007); await db.exec(m010)
        assert.deepEqual(await rows('select * from public.fleet_check_invariants()'), [])
        assert.equal((await rows(`select count(*)::int n from public.fleet_trucks`))[0].n, 3)
      })

      test('005 does not disturb the fleet privilege rule: fleet_* stay backend-only', async () => {
        const bad = await rows(`select p.oid::regprocedure::text as sig,
            has_function_privilege('anon', p.oid, 'execute') as a, has_function_privilege('authenticated', p.oid, 'execute') as u,
            has_function_privilege('service_role', p.oid, 'execute') as s
          from pg_proc p join pg_namespace n on n.oid = p.pronamespace where n.nspname='public' and p.proname like 'fleet\\_%'`)
        assert.ok(bad.length >= 15, 'expected the fleet functions to exist')
        assert.deepEqual(bad.filter((r) => r.a || r.u || !r.s), [])
      })

      test('the 006 cancel guard exists in the full chain and answers (unknown request -> REQUEST_NOT_FOUND, guard on and off)', async () => {
        for (const block of [true, false]) {
          const r = (await rows(`select public.fleet_cancel_request_guarded('00000000-0000-4000-8000-0000000000aa', 'x', null, 'INTEGRATION', $1) as r`, [block]))[0].r
          assert.equal(r.code, 'REQUEST_NOT_FOUND')
        }
      })

      test('the 007 approval guard is live in the full chain; re-running 004 restores the OLD approve, re-running 007 puts the guard back', async () => {
        const staleKeyApprove = async () => {
          await db.exec('begin')
          try {
            await db.exec('set local role service_role')
            const q = (await rows(`select public.fleet_create_request('SMART_BIN', 'CHAIN-G', 'B', 12.97, 77.6, 'Indiranagar', null, 'OVERFLOWING_BIN', 'MEDIUM', 50, 'PROVIDED', 'INTEGRATION') as r`))[0].r
            // a key names TR-002 although nothing was ever quoted to it
            return (await rows(`select public.fleet_approve_quoted($1::uuid, 'TR-002', null, null, 'INTEGRATION', 'x', 120, 3) as r`, [q.request.id]))[0].r
          } finally { await db.exec('rollback') }
        }
        assert.equal((await staleKeyApprove()).code, 'STALE_RECOMMENDATION')
        await db.exec(m004)                                             // the documented hazard: 004 alone puts 004's version back ...
        assert.notEqual((await staleKeyApprove()).code, 'STALE_RECOMMENDATION')
        await db.exec(m007)                                             // ... and 007 restores the guard
        assert.equal((await staleKeyApprove()).code, 'STALE_RECOMMENDATION')
        assert.deepEqual(await rows('select * from public.fleet_check_invariants()'), [])
      })

      test('the 010 identity rules are live in the full chain; re-running 003 restores the OLD create (which then fails against the new index), re-running 010 puts it back', async () => {
        const create = async (ref) => {
          await db.exec('begin')
          try {
            await db.exec('set local role service_role')
            return (await rows(`select public.fleet_create_request('SMART_BIN', 'CHAIN-010', $1, 12.97, 77.6, 'Indiranagar', null, 'OVERFLOWING_BIN', 'MEDIUM', 50, 'PROVIDED', 'INTEGRATION') as r`, [ref]))[0].r
          } finally { await db.exec('rollback') }
        }
        assert.equal((await create('CHAIN-010-C1')).ok, true)
        await db.exec('begin')
        try {                                                          // a keyed competing cycle is an explicit conflict (the 010 block is live)
          await db.exec('set local role service_role')
          await rows(`select public.fleet_create_request('SMART_BIN', 'CHAIN-010', 'CHAIN-010-C1', 12.97, 77.6, null, null, 'OVERFLOWING_BIN', 'MEDIUM', 50, 'PROVIDED', 'INTEGRATION')`)
          const conflict = (await rows(`select public.fleet_create_request('SMART_BIN', 'CHAIN-010', 'CHAIN-010-C2', 12.97, 77.6, null, null, 'OVERFLOWING_BIN', 'MEDIUM', 50, 'PROVIDED', 'INTEGRATION') as r`))[0].r
          assert.equal(conflict.code, 'ACTIVE_REQUEST_EXISTS')
        } finally { await db.exec('rollback') }
        const lockedAssistance = async () => (await rows(`select pg_get_functiondef(p.oid) d from pg_proc p where p.proname = 'fleet_create_assistance'`))[0].d.includes('fleet_chain_root(a.request_id), a.request_id')
        assert.equal(await lockedAssistance(), true, '010 replaces fleet_create_assistance with the lock-first version')
        await db.exec(m003)                                            // the documented hazard: 003 again puts 003's create back ...
        await assert.rejects(create('CHAIN-010-C1'), (e) => e.code === '42P10')
        assert.equal(await lockedAssistance(), false, '... and the unlocked assistance function')
        await db.exec(m010)                                            // ... and 010 restores both
        assert.equal(await lockedAssistance(), true)
        assert.equal((await create('CHAIN-010-C1')).ok, true)
        assert.deepEqual(await rows('select * from public.fleet_check_invariants()'), [])
      })

      test('a complaint with a pending cancellation can sit next to its fleet request (no coupling between the schemas)', async () => {
        await db.exec('begin')
        try {
          const citizen = (await rows(`insert into auth.users (email) values ('c@x.com') returning id`))[0].id
          const id = (await rows(`insert into public.complaints (citizen_id, category, description, address, latitude, longitude, dispatch_request_id,
              dispatch_cancel_status) values ($1, 'UNCOLLECTED_GARBAGE', 'Garbage not collected', 'MG Road', 12.9, 77.6, 'DR-4001', 'PENDING') returning id`, [citizen]))[0].id
          assert.ok(id)
          assert.deepEqual(await rows('select * from public.fleet_check_invariants()'), [])
          await assert.rejects(db.query(`insert into public.complaints (citizen_id, category, description, address, latitude, longitude, dispatch_cancel_status)
              values ($1, 'UNCOLLECTED_GARBAGE', 'Garbage not collected', 'MG Road', 12.9, 77.6, 'PENDING')`, [citizen]), /dispatch_cancel_needs_request/)
        } finally { await db.exec('rollback') }
      })
    })
  }
}
