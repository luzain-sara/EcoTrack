// Member 2: migration 010 (SMART_BIN request identity) on the REAL chain 001-004 -> 006 -> 007 -> 005 -> 008 -> 009 -> 010 (PGlite,
// one connection, every test in a rolled-back transaction), with and without automatic grants.
//
// WHAT THIS PROVES: the exact statements the backend sends, one after the other. WHAT IT CANNOT PROVE: true parallelism. PGlite has
// ONE connection, so the "concurrent" tests below are sequential simulations of the LOSING transaction (the winner is already
// committed when the loser runs). The advisory-lock / row-lock ordering is reasoned from PostgreSQL's READ COMMITTED rules and is
// proven only by the two-connection script backend/scripts/m2_010_concurrency_check.py (needs an authorised throwaway Postgres).
import { PGlite } from '@electric-sql/pglite'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { after, before, describe, test } from 'node:test'

const read = (f) => readFileSync(new URL(f, import.meta.url), 'utf8')
const CHAIN = ['001_member3_citizen_portal', '002_member2_fleet_dispatch', '003_member2_fleet_operations', '004_member2_dispatch_engine',
  '006_member2_cancel_guard', '007_member2_quote_guard_and_callback_recovery', '005_member3_dispatch_sync', '008_member1_smart_bins',
  '009_member1_smart_bin_dispatch', '010_member2_smart_bin_request_identity']
const AUTO_GRANTS = `alter default privileges in schema public grant all on tables to anon, authenticated, service_role;
  alter default privileges in schema public grant execute on functions to anon, authenticated;`
const T3 = 'f1ee7000-0000-4000-8000-000000000003'

for (const [label, setup] of [['with automatic grants', AUTO_GRANTS], ['without automatic grants', '']]) {
  describe(`migration 010: SMART_BIN request identity (${label})`, () => {
    let db, drv, stranger, seq = 0, uniq = 0
    const rows = async (sql, p) => (await db.query(sql, p)).rows
    const one = async (sql, p) => (await rows(sql, p))[0]
    async function tx(fn) {
      await db.exec('begin')
      try { await db.exec('set local role service_role'); return await fn() } finally { await db.exec('rollback') }
    }
    const call = async (name, ...args) => (await one(`select public.${name}(${args.map((_, i) => `$${i + 1}`).join(', ')}) as r`, args)).r
    const create = (id, kg = 3.4, ref, source = 'SMART_BIN') =>
      call('fleet_create_request', source, id, ref, 12.9784, 77.6408, 'Indiranagar', null, 'OVERFLOWING_BIN', 'HIGH', kg, 'PROVIDED', 'INTEGRATION')
    const bin = () => `B010-${++seq}`
    const key = (id, n) => `${id}-C${n}`
    const prime = () => db.query('update public.fleet_trucks set driver_id = $1, last_gps_at = now() where id = $2', [drv, T3])
    const status = async (uuid) => (await one('select status from public.fleet_collection_requests where id = $1', [uuid])).status
    const count = async (id) => (await one(`select count(*)::int n from public.fleet_collection_requests where source_type = 'SMART_BIN' and source_id = $1`, [id])).n
    const row = (uuid) => one('select status, reference, estimated_kg::float kg, priority from public.fleet_collection_requests where id = $1', [uuid])
    async function collect(requestUuid, actual, leftover) {
      const a = await call('fleet_approve_assignment', requestUuid, 'TR-003', null, 'USER', 'dispatcher', 120, 3)
      assert.equal(a.ok, true, JSON.stringify(a))
      for (const to of ['EN_ROUTE', 'ARRIVED']) assert.equal((await call('fleet_transition_assignment', a.assignment.id, to, null, 'USER', drv, null)).ok, true)
      const done = await call('fleet_complete_assignment', a.assignment.id, actual, leftover, null, 'USER', drv)
      assert.equal(done.ok, true, JSON.stringify(done))
      return done
    }
    const cancel = (uuid) => call('fleet_cancel_request', uuid, 'official cancelled', null, 'USER')
    const children = (uuid) => rows(`select id, status, source_type from public.fleet_collection_requests where parent_request_id = $1 order by public_id`, [uuid])
    /** a chain of directly inserted descendants (all COLLECTED unless told otherwise): returns the last id */
    async function chain(rootUuid, depth, lastStatus = 'COLLECTED') {
      let parent = rootUuid
      for (let i = 1; i <= depth; i++) {
        parent = (await one(`insert into public.fleet_collection_requests (source_type, source_id, lat, lon, category, estimated_kg, estimated_kg_source, status, parent_request_id)
                             values ('DRIVER_ASSISTANCE', $1, 12, 77, 'OTHER', 1, 'DRIVER', $2, $3) returning id`,
        [`chain-${++uniq}`, i === depth ? lastStatus : 'COLLECTED', parent])).id
      }
      return parent
    }
    const collectedRoot = async (id, n = 1) => {          // a SMART_BIN request of the bin that is COLLECTED without a leftover, written directly
      const q = await create(id, 3.4, key(id, n))
      await db.query(`update public.fleet_collection_requests set status = 'COLLECTED' where id = $1`, [q.request.id])
      return q
    }

    before(async () => {
      db = new PGlite()
      await db.exec(read('./supabase_stub.sql')); if (setup) await db.exec(setup)
      for (const m of CHAIN) await db.exec(read(`../migrations/${m}.sql`))
      await db.exec(read('../seed/fleet_demo_seed.sql'))
      drv = (await one(`insert into auth.users (email) values ('d@x.com') returning id`)).id
      await db.query(`update public.profiles set role = 'driver' where id = $1`, [drv])
      stranger = (await one(`insert into auth.users (email) values ('o@x.com') returning id`)).id
    })
    after(() => db.close())

    // ============================================================ replay of history
    test('same-reference replay after COLLECTION returns the collected request and creates nothing', () => tx(async () => {
      await prime()
      const id = bin(), q = await create(id, 3.4, key(id, 1))
      await collect(q.request.id, 3.4, 0)
      assert.equal(await status(q.request.id), 'COLLECTED')
      const late = await create(id, 3.4, key(id, 1))                     // a delayed retry of the completed cycle's frozen payload
      assert.equal(late.ok, true); assert.equal(late.is_new, false); assert.equal(late.reopened, false)
      assert.equal(late.request.request_id, q.request.request_id); assert.equal(late.request.status, 'COLLECTED')
      assert.equal(await count(id), 1)
      assert.deepEqual(await rows('select * from public.fleet_check_invariants()'), [])
    }))

    test('same-reference replay after CANCELLATION returns the cancelled request unchanged (never reopened, quantity and reference kept)', () => tx(async () => {
      const id = bin(), q = await create(id, 3.4, key(id, 1))
      await cancel(q.request.id)
      const late = await create(id, 9.9, key(id, 1))
      assert.equal(late.ok, true); assert.equal(late.is_new, false); assert.equal(late.reopened, false)
      assert.equal(late.request.request_id, q.request.request_id)
      assert.deepEqual(await row(q.request.id), { status: 'CANCELLED', reference: key(id, 1), kg: 3.4, priority: 'HIGH' })
      assert.equal(await count(id), 1)
    }))

    test('a historical retry while a NEWER cycle is active gets ITS OWN request, and the newer cycle is not touched', () => tx(async () => {
      const id = bin(), c1 = await create(id, 3.4, key(id, 1))
      await cancel(c1.request.id)
      const c2 = await create(id, 5, key(id, 2))                         // the next cycle: a NEW request, not a reopen
      assert.equal(c2.is_new, true); assert.notEqual(c2.request.request_id, c1.request.request_id)
      const late = await create(id, 8, key(id, 1))                       // cycle 1's delayed retry, different quantity
      assert.equal(late.request.request_id, c1.request.request_id); assert.equal(late.is_new, false)
      assert.deepEqual(await row(c2.request.id), { status: 'OPEN', reference: key(id, 2), kg: 5, priority: 'HIGH' })
      assert.equal(await count(id), 2)
    }))

    test('a historical COLLECTED retry while a newer cycle is active also gets its own request', () => tx(async () => {
      await prime()
      const id = bin(), c1 = await create(id, 3.4, key(id, 1))
      await collect(c1.request.id, 3.4, 0)
      const c2 = await create(id, 5, key(id, 2))
      assert.equal(c2.is_new, true)
      const late = await create(id, 3.4, key(id, 1))
      assert.equal(late.request.request_id, c1.request.request_id); assert.equal(late.request.status, 'COLLECTED')
      assert.equal((await row(c2.request.id)).kg, 5)
    }))

    test('the next cycle after a cancellation is a NEW request with a new id (the cancelled one is history)', () => tx(async () => {
      const id = bin(), c1 = await create(id, 3.4, key(id, 1))
      await cancel(c1.request.id)
      const c2 = await create(id, 5, key(id, 2))
      assert.equal(c2.ok, true); assert.equal(c2.is_new, true); assert.equal(c2.reopened, false)
      assert.notEqual(c2.request.request_id, c1.request.request_id)
      assert.equal(await status(c1.request.id), 'CANCELLED')
    }))

    // ============================================================ competing cycles and identity
    test('a DIFFERENT keyed reference while a cycle is live is an explicit conflict: nothing is created, adopted or rewritten', () => tx(async () => {
      const id = bin(), c1 = await create(id, 3.4, key(id, 1))
      const other = await create(id, 9, key(id, 2))
      assert.equal(other.ok, false); assert.equal(other.code, 'ACTIVE_REQUEST_EXISTS')
      assert.deepEqual(other.extra, { request_id: c1.request.request_id, status: c1.request.status, reference: key(id, 1) })
      assert.equal(await count(id), 1)
      assert.equal((await row(c1.request.id)).kg, 3.4)
    }))

    test('a keyed reference while a staff-created request without reference is live is the same explicit conflict', () => tx(async () => {
      const id = bin(), staff = await create(id, 3.4, null)
      const keyed = await create(id, 3.4, key(id, 1))
      assert.equal(keyed.ok, false); assert.equal(keyed.code, 'ACTIVE_REQUEST_EXISTS'); assert.equal(keyed.extra.request_id, staff.request.request_id)
      assert.equal(keyed.extra.reference, null)
    }))

    test('same-reference repeat while live is idempotent (same id, no new row); only its own reference may change its quantity', () => tx(async () => {
      const id = bin(), c1 = await create(id, 3.4, key(id, 1))
      const again = await create(id, 3.4, key(id, 1))
      assert.equal(again.is_new, false); assert.equal(again.request.request_id, c1.request.request_id); assert.equal(await count(id), 1)
      const changed = await create(id, 7, key(id, 1))                    // same cycle, new estimate: still allowed (003 behaviour)
      assert.equal(changed.request.request_id, c1.request.request_id); assert.equal((await row(c1.request.id)).kg, 7)
    }))

    test('an UNKEYED or null-reference repeat never rewrites a keyed live request (Part C)', () => tx(async () => {
      const id = bin(), c1 = await create(id, 3.4, key(id, 1))
      for (const ref of [null, 'whatever', '']) {
        const r = await create(id, 99, ref)
        assert.equal(r.ok, true, JSON.stringify(r)); assert.equal(r.request.request_id, c1.request.request_id); assert.equal(r.is_new, false)
      }
      assert.equal((await row(c1.request.id)).kg, 3.4)
      assert.equal(await count(id), 1)
    }))

    test('SEQUENTIAL SIMULATION of concurrent creates (the pre-check path only; the re-check after ON CONFLICT cannot be reached on one connection): same reference adopts the winner, a different reference gets the conflict', () => tx(async () => {
      const a = bin(), w1 = await create(a, 3.4, key(a, 1)), l1 = await create(a, 3.4, key(a, 1))
      assert.equal(l1.request.request_id, w1.request.request_id); assert.equal(await count(a), 1)
      const b = bin(), w2 = await create(b, 3.4, key(b, 1)), l2 = await create(b, 3.4, key(b, 2))
      assert.equal(l2.code, 'ACTIVE_REQUEST_EXISTS'); assert.equal(l2.extra.request_id, w2.request.request_id); assert.equal(await count(b), 1)
    }))

    // ============================================================ reference normalisation, truncation, null compatibility
    test('a SMART_BIN reference over 64 characters is refused, never silently truncated into another identity', () => tx(async () => {
      const id = bin()
      const r = await create(id, 3.4, key(id, 1) + 'x'.repeat(64))
      assert.equal(r.ok, false); assert.equal(r.code, 'VALIDATION_ERROR'); assert.equal(await count(id), 0)
      // a REAL 64-character cycle key (53-character bin id + '-C' + 9 digits): accepted, stored whole, and replayed by its full text
      const long = 'b'.repeat(53), k64 = `${long}-C777777777`
      assert.equal(k64.length, 64)
      const ok = await create(long, 3.4, k64)
      assert.equal(ok.ok, true, JSON.stringify(ok)); assert.equal(ok.is_new, true)
      assert.equal((await row(ok.request.id)).reference, k64)
      const again = await create(long, 9, k64)
      assert.equal(again.is_new, false); assert.equal(again.request.request_id, ok.request.request_id)
      const tooLong = await create(long, 3.4, `${long}-C7777777770`)                   // 65 characters: refused, not cut back to the 64-character key above
      assert.equal(tooLong.code, 'VALIDATION_ERROR'); assert.equal(await count(long), 1)
      // other sources keep today's behaviour (the API already caps at 64): a complaint reference is truncated, not refused
      const cmp = await create(`cmp-${seq}`, 40, 'c'.repeat(80), 'CITIZEN_COMPLAINT')
      assert.equal(cmp.ok, true)
    }))

    test('identity is exact and scoped to the bin: case, spaces, leading zeros, another bin\'s key and bare references are NOT cycle keys', () => tx(async () => {
      await prime()
      const id = bin(), c1 = await create(id, 3.4, key(id, 1))
      await collect(c1.request.id, 3.4, 0)
      // none of these is the key of C1 and none is a cycle key at all: each creates a request, and after that request is COLLECTED the
      // SAME text creates ANOTHER one (an unkeyed reference has no replay protection) - a keyed reference would have replayed instead
      for (const ref of [key(id, 1).toLowerCase(), ' ' + key(id, 1), key(id, 1) + ' ', `${id}-Cx`, `${id}-C`, `${id}-C1x`, `${id}-C1234567890`, id, 'REF']) {
        const r = await create(id, 3.4, ref)
        assert.equal(r.ok, true, `${ref}: ${JSON.stringify(r)}`); assert.equal(r.is_new, true, ref)
        assert.notEqual(r.request.request_id, c1.request.request_id, ref)
        await db.query(`update public.fleet_collection_requests set status = 'COLLECTED' where id = $1`, [r.request.id])
        const second = await create(id, 3.4, ref)
        assert.equal(second.is_new, true, `${ref} is not a cycle key, so it must not replay`); assert.notEqual(second.request.request_id, r.request.request_id, ref)
        await db.query(`update public.fleet_collection_requests set status = 'COLLECTED' where id = $1`, [second.request.id])
      }
      // a leading zero IS a cycle key and a DIFFERENT identity from C1: it creates its own request, then replays as that one
      const c01 = await create(id, 3.4, `${id}-C01`)
      assert.equal(c01.is_new, true); assert.notEqual(c01.request.request_id, c1.request.request_id)
      await db.query(`update public.fleet_collection_requests set status = 'COLLECTED' where id = $1`, [c01.request.id])
      const c01again = await create(id, 3.4, `${id}-C01`)
      assert.equal(c01again.is_new, false); assert.equal(c01again.request.request_id, c01.request.request_id)
      // another bin's key sent for THIS bin is not this bin's cycle key either
      const other = bin(), r2 = await create(id, 3.4, key(other, 1))
      assert.equal(r2.is_new, true); assert.equal(r2.request.request_id === c1.request.request_id, false)
    }))

    test('null and unkeyed references keep the legacy behaviour: idempotent while live, a new request after COLLECTED, a new request (not a reopen) after CANCELLED', () => tx(async () => {
      const id = bin(), a = await create(id, 3.4, null), b = await create(id, 3.4, null)
      assert.equal(b.is_new, false); assert.equal(b.request.request_id, a.request.request_id)
      await db.query(`update public.fleet_collection_requests set status = 'COLLECTED' where id = $1`, [a.request.id])
      const c = await create(id, 3.4, null); assert.equal(c.is_new, true)
      await cancel(c.request.id)
      const d = await create(id, 3.4, null); assert.equal(d.is_new, true); assert.equal(d.reopened, false); assert.notEqual(d.request.request_id, c.request.request_id)
    }))

    test('legacy duplicates of one keyed reference fail closed (REFERENCE_AMBIGUOUS): no replay of either, nothing created', () => tx(async () => {
      const id = bin()
      for (const s of ['COLLECTED', 'COLLECTED']) {      // what the old function allowed: the same reference landing again after COLLECTED
        await db.query(`insert into public.fleet_collection_requests (source_type, source_id, reference, lat, lon, category, estimated_kg, estimated_kg_source, status)
                        values ('SMART_BIN', $1, $2, 12, 77, 'OTHER', 1, 'PROVIDED', $3)`, [id, key(id, 1), s])
      }
      const r = await create(id, 3.4, key(id, 1))
      assert.equal(r.ok, false); assert.equal(r.code, 'REFERENCE_AMBIGUOUS'); assert.equal(r.extra.matches, 2); assert.equal(await count(id), 2)
    }))

    // ============================================================ follow-ups block a new cycle (defect B)
    test('an open leftover blocks the next cycle (FOLLOW_UP_OPEN); a NESTED open leftover still blocks; a cancelled leftover does not', () => tx(async () => {
      await prime()
      const id = bin(), c1 = await create(id, 6, key(id, 1))
      await collect(c1.request.id, 4, 2)
      const blocked = await create(id, 3, key(id, 2))
      assert.equal(blocked.ok, false); assert.equal(blocked.code, 'FOLLOW_UP_OPEN'); assert.deepEqual(blocked.extra, { reason: 'OPEN_FOLLOW_UP', open_follow_ups: 1 })
      assert.equal(await count(id), 1)
      const [kid] = await children(c1.request.id)
      await collect(kid.id, 1.5, 0.5)                                     // the leftover is collected but leaves a leftover of its own
      assert.equal((await create(id, 3, key(id, 2))).code, 'FOLLOW_UP_OPEN')
      const [grand] = await children(kid.id)
      assert.equal((await cancel(grand.id)).ok, true)
      const freed = await create(id, 3, key(id, 2))
      assert.equal(freed.ok, true, JSON.stringify(freed)); assert.equal(freed.is_new, true)
      assert.deepEqual(await rows('select * from public.fleet_check_invariants()'), [])
    }))

    test('collecting the leftover completely releases the bin; a cancelled intermediate request does not hide its open child', () => tx(async () => {
      await prime()
      const id = bin(), c1 = await create(id, 6, key(id, 1))
      await collect(c1.request.id, 4, 2)
      const [kid] = await children(c1.request.id)
      assert.equal((await create(id, 3, key(id, 2))).code, 'FOLLOW_UP_OPEN')
      await collect(kid.id, 2, 0)                                         // fully collected: no more leftover
      assert.equal((await create(id, 3, key(id, 2))).is_new, true)
      // a cancelled child that has its own OPEN child still blocks (the walk passes through finished intermediates)
      const id2 = bin(), root = await collectedRoot(id2, 1)
      const mid = await chain(root.request.id, 1, 'CANCELLED')
      await chain(mid, 1, 'OPEN')
      assert.equal((await create(id2, 3, key(id2, 2))).code, 'FOLLOW_UP_OPEN')
    }))

    test('a leftover of an OLDER request of the bin blocks too (the walk covers every request the bin ever had)', () => tx(async () => {
      const id = bin(), first = await collectedRoot(id, 1), second = await collectedRoot(id, 2)
      await chain(first.request.id, 1, 'OPEN')
      assert.equal(second.ok, true)
      assert.equal((await create(id, 3, key(id, 3))).code, 'FOLLOW_UP_OPEN')
    }))

    test('the follow-up walk FAILS CLOSED: 50 levels pass, 51 levels and a parent loop block with their own reason', () => tx(async () => {
      const ok = bin(), r1 = await collectedRoot(ok, 1)
      await chain(r1.request.id, 50)
      assert.equal((await create(ok, 3, key(ok, 2))).is_new, true, 'a finished chain of exactly 50 levels is fine')
      const deep = bin(), r2 = await collectedRoot(deep, 1)
      await chain(r2.request.id, 51)
      const refused = await create(deep, 3, key(deep, 2))
      assert.equal(refused.code, 'FOLLOW_UP_OPEN'); assert.equal(refused.extra.reason, 'CHAIN_TOO_DEEP'); assert.equal(await count(deep), 1)
      const loop = bin(), r3 = await collectedRoot(loop, 1)
      const kid = await chain(r3.request.id, 1)
      await db.query('update public.fleet_collection_requests set parent_request_id = $1 where id = $2', [kid, r3.request.id])      // R -> child -> R
      const malformed = await create(loop, 3, key(loop, 2))
      assert.equal(malformed.code, 'FOLLOW_UP_OPEN'); assert.equal(malformed.extra.reason, 'CHAIN_MALFORMED'); assert.equal(await count(loop), 1)
    }))

    test('replay of history is answered even while a follow-up is open (it creates nothing, so it is not blocked)', () => tx(async () => {
      await prime()
      const id = bin(), c1 = await create(id, 6, key(id, 1))
      await collect(c1.request.id, 4, 2)
      const replay = await create(id, 6, key(id, 1))
      assert.equal(replay.ok, true); assert.equal(replay.request.request_id, c1.request.request_id); assert.equal(replay.is_new, false)
    }))

    // ============================================================ other sources, privileges, objects
    test('complaints and driver assistance behave as before: a cancelled complaint request is REOPENED, a collected complaint is refused, assistance is idempotent', () => tx(async () => {
      const a = await create('cmp-010', 40, 'CMP-010', 'CITIZEN_COMPLAINT')
      await cancel(a.request.id)
      const again = await create('cmp-010', 40, 'CMP-010', 'CITIZEN_COMPLAINT')
      assert.equal(again.reopened, true); assert.equal(again.request.request_id, a.request.request_id)
      await db.query(`update public.fleet_collection_requests set status = 'COLLECTED' where id = $1`, [a.request.id])
      assert.equal((await create('cmp-010', 40, 'CMP-010', 'CITIZEN_COMPLAINT')).code, 'REQUEST_ALREADY_COLLECTED')
      const d1 = await create('assist-010', 5, null, 'DRIVER_ASSISTANCE'), d2 = await create('assist-010', 5, null, 'DRIVER_ASSISTANCE')
      assert.equal(d2.is_new, false); assert.equal(d2.request.request_id, d1.request.request_id)
    }))

    test('the live-key index excludes CANCELLED SMART_BIN rows only; the old ON CONFLICT predicate no longer matches it, the new one does', async () => {
      const def = (await one(`select indexdef from pg_indexes where schemaname = 'public' and indexname = 'fleet_requests_source_uidx'`)).indexdef
      assert.match(def, /COLLECTED/); assert.match(def, /SMART_BIN/); assert.match(def, /CANCELLED/)
      await db.exec('begin')
      try {
        await db.exec('savepoint s1')
        await assert.rejects(db.query(`insert into public.fleet_collection_requests (source_type, source_id, lat, lon, category, estimated_kg)
          values ('SMART_BIN', 'IDX-1', 12, 77, 'OTHER', 1) on conflict (source_type, source_id) where status <> 'COLLECTED' do nothing`), (e) => e.code === '42P10')
        await db.exec('rollback to savepoint s1')
        for (let i = 0; i < 2; i++) await db.query(`insert into public.fleet_collection_requests (source_type, source_id, lat, lon, category, estimated_kg, status)
          values ('SMART_BIN', 'IDX-2', 12, 77, 'OTHER', 1, 'CANCELLED')`)                                  // two cancelled bin rows can coexist
        await db.query(`insert into public.fleet_collection_requests (source_type, source_id, lat, lon, category, estimated_kg)
          values ('SMART_BIN', 'IDX-2', 12, 77, 'OTHER', 1) on conflict (source_type, source_id)
          where status <> 'COLLECTED' and not (source_type = 'SMART_BIN' and status = 'CANCELLED') do nothing`)
        await db.exec('savepoint s2')
        await assert.rejects(db.query(`insert into public.fleet_collection_requests (source_type, source_id, lat, lon, category, estimated_kg)
          values ('SMART_BIN', 'IDX-2', 12, 77, 'OTHER', 1)`), (e) => e.code === '23505')                  // a second LIVE row for the bin is still impossible
        await db.exec('rollback to savepoint s2')
        // complaints keep one row per key even when cancelled
        await db.query(`insert into public.fleet_collection_requests (source_type, source_id, lat, lon, category, estimated_kg, status) values ('CITIZEN_COMPLAINT', 'IDX-3', 12, 77, 'OTHER', 1, 'CANCELLED')`)
        await assert.rejects(db.query(`insert into public.fleet_collection_requests (source_type, source_id, lat, lon, category, estimated_kg) values ('CITIZEN_COMPLAINT', 'IDX-3', 12, 77, 'OTHER', 1)`), (e) => e.code === '23505')
      } finally { await db.exec('rollback') }
    })

    // ============================================================ fleet_create_assistance: request locks first, then revalidate
    async function arrived(requestUuid) {
      const a = await call('fleet_approve_assignment', requestUuid, 'TR-003', null, 'USER', 'dispatcher', 120, 3)
      assert.equal(a.ok, true, JSON.stringify(a))
      for (const to of ['EN_ROUTE', 'ARRIVED']) assert.equal((await call('fleet_transition_assignment', a.assignment.id, to, null, 'USER', drv, null)).ok, true)
      return a.assignment.id
    }
    const assist = (assignment, kind = 'EXTRA_WASTE', kg = 25, driver = drv) => call('fleet_create_assistance', assignment, driver, kind, kg, 'n')
    const STRAY = `select p.source_id from public.fleet_collection_requests c
      join public.fleet_collection_requests p on p.id = c.parent_request_id and p.source_type = 'SMART_BIN'
      join public.fleet_collection_requests l on l.source_type = 'SMART_BIN' and l.source_id = p.source_id and l.id <> p.id
     where c.status not in ('COLLECTED', 'CANCELLED') and l.status not in ('COLLECTED', 'CANCELLED')`

    test('assistance on an active assignment still works for every kind: the same answers, the child under the request, ownership enforced', () => tx(async () => {
      await prime()
      const id = bin(), q = await create(id, 3.4, key(id, 1)), asg = await arrived(q.request.id)
      const extra = await assist(asg, 'EXTRA_WASTE', 25.5)
      assert.equal(extra.ok, true, JSON.stringify(extra)); assert.equal(extra.request.source_type ?? 'DRIVER_ASSISTANCE', 'DRIVER_ASSISTANCE')
      assert.equal(extra.request.estimated_kg, 25.5); assert.equal(extra.request.estimated_kg_source, 'DRIVER'); assert.ok(extra.assistance_id)
      const full = await assist(asg, 'TRUCK_FULL', 10); assert.equal(full.ok, true)
      for (const kind of ['BREAKDOWN', 'OTHER']) { const r = await assist(asg, kind, null); assert.equal(r.ok, true); assert.equal(r.request, null) }
      assert.equal((await children(q.request.id)).length, 2)
      assert.equal((await one(`select count(*)::int n from public.fleet_assistance_requests where assignment_id = $1`, [asg])).n, 4)
      assert.equal((await one(`select count(*)::int n from public.audit_logs where action = 'ASSISTANCE_REQUESTED' and entity_id = $1`, [q.request.id])).n, 4)
      // ownership and validation answers are unchanged, and nothing was written for them
      assert.equal((await assist(asg, 'EXTRA_WASTE', 5, stranger)).code, 'ASSIGNMENT_NOT_FOUND')
      assert.equal((await assist(asg, 'EXTRA_WASTE', 5, null)).code, 'ASSIGNMENT_NOT_FOUND')
      assert.equal((await assist('00000000-0000-4000-8000-0000000000ff', 'OTHER', null)).code, 'ASSIGNMENT_NOT_FOUND')
      assert.equal((await assist(asg, 'NOPE', 5)).code, 'VALIDATION_ERROR'); assert.equal((await assist(asg, 'EXTRA_WASTE', 0)).code, 'VALIDATION_ERROR')
      assert.equal((await assist(asg, 'EXTRA_WASTE', 5001)).code, 'VALIDATION_ERROR')
      assert.equal((await call('fleet_create_assistance', asg, drv, 'OTHER', null, 'x'.repeat(501))).code, 'VALIDATION_ERROR')
      assert.equal((await children(q.request.id)).length, 2)
      assert.deepEqual(await rows('select * from public.fleet_check_invariants()'), [])               // assistance never touches the reservation
      assert.equal((await one(`select reserved_kg::float r from public.fleet_trucks where truck_code = 'TR-003'`)).r > 0, true)
    }))

    test('(sequential; the OLD function also passes this) assistance after the completion, or after a cancel, is refused (INVALID_TRANSITION) and attaches nothing', () => tx(async () => {
      await prime()
      const a = bin(), qa = await create(a, 3.4, key(a, 1)), asgA = await arrived(qa.request.id)
      assert.equal((await call('fleet_complete_assignment', asgA, 3.4, 0, null, 'USER', drv)).ok, true)
      const late = await assist(asgA); assert.equal(late.ok, false); assert.equal(late.code, 'INVALID_TRANSITION'); assert.equal(late.extra.status, 'COMPLETED')
      assert.equal((await children(qa.request.id)).length, 0)
      const b = bin(), qb = await create(b, 3.4, key(b, 1)), asgB = await arrived(qb.request.id)
      assert.equal((await cancel(qb.request.id)).ok, true)
      const cancelled = await assist(asgB); assert.equal(cancelled.code, 'INVALID_TRANSITION')
      assert.equal((await children(qb.request.id)).length, 0)
    }))

    test('(behavioural: fails against 003) the request is revalidated UNDER the lock: an active assignment on a request that is no longer ASSIGNED / IN_PROGRESS gets no child (fail closed)', () => tx(async () => {
      await prime()
      const id = bin(), q = await create(id, 3.4, key(id, 1)), asg = await arrived(q.request.id)
      for (const bad of ['COLLECTED', 'CANCELLED', 'OPEN']) {
        await db.query(`update public.fleet_collection_requests set status = $2 where id = $1`, [q.request.id, bad])   // an impossible state, forced
        const r = await assist(asg); assert.equal(r.ok, false, bad); assert.equal(r.code, 'INVALID_TRANSITION', bad); assert.equal(r.extra.status, bad)
      }
      assert.equal((await children(q.request.id)).length, 0)
      assert.equal((await one(`select count(*)::int n from public.fleet_assistance_requests where assignment_id = $1`, [asg])).n, 0, 'no assistance row either')
    }))

    test('(sequential replay of the three orders; the OLD function also passes this, only RUNBOOK 4b proves the real interleaving) assistance, completion and the next cycle: never a live bin request together with an open follow-up', () => tx(async () => {
      await prime()
      // order 1: assistance first, then completion, then the create: the child is open, so the next cycle is FOLLOW_UP_OPEN
      const a = bin(), qa = await create(a, 3.4, key(a, 1)), asgA = await arrived(qa.request.id)
      assert.equal((await assist(asgA, 'EXTRA_WASTE', 30)).ok, true)
      assert.equal((await call('fleet_complete_assignment', asgA, 3.4, 0, null, 'USER', drv)).ok, true)
      const blocked = await create(a, 3.4, key(a, 2)); assert.equal(blocked.code, 'FOLLOW_UP_OPEN'); assert.equal(blocked.extra.reason, 'OPEN_FOLLOW_UP')
      // order 2: completion first, then the assistance attempt (refused), then the create: allowed, and no stray child exists
      const b = bin(), qb = await create(b, 3.4, key(b, 1)), asgB = await arrived(qb.request.id)
      assert.equal((await call('fleet_complete_assignment', asgB, 3.4, 0, null, 'USER', drv)).ok, true)
      assert.equal((await assist(asgB, 'EXTRA_WASTE', 30)).code, 'INVALID_TRANSITION')
      const next = await create(b, 3.4, key(b, 2)); assert.equal(next.ok, true); assert.equal(next.is_new, true)
      // order 3: the next cycle is live while the first is still active: assistance attaches under the FIRST request, the create is a conflict
      const c = bin(), qc = await create(c, 3.4, key(c, 1)), asgC = await arrived(qc.request.id)
      assert.equal((await create(c, 3.4, key(c, 2))).code, 'ACTIVE_REQUEST_EXISTS')
      assert.equal((await assist(asgC, 'TRUCK_FULL', 8)).ok, true)
      assert.deepEqual(await rows(STRAY), [], 'no bin has a live request AND an open follow-up of an earlier one')
      assert.deepEqual(await rows('select * from public.fleet_check_invariants()'), [])
    }))

    test('an assistance request on a FOLLOW-UP assignment (a child of a collected root) still works and keeps the chain callback rules', () => tx(async () => {
      await prime()
      const id = bin(), q = await create(id, 3.4, key(id, 1)), asg = await arrived(q.request.id)
      const done = await call('fleet_complete_assignment', asg, 2, 1.5, null, 'USER', drv)           // partial: leftover child
      assert.equal(done.ok, true); const child = done.leftover_request
      const asg2 = await arrived(child.id)
      const deeper = await assist(asg2, 'EXTRA_WASTE', 4); assert.equal(deeper.ok, true, JSON.stringify(deeper))
      assert.equal((await children(child.id)).length, 1)
      assert.equal((await call('fleet_complete_assignment', asg2, 1.5, 0, null, 'USER', drv)).ok, true)
      assert.equal((await one(`select callback_pending from public.fleet_collection_requests where id = $1`, [q.request.id])).callback_pending ?? null, null,
        'the root is not reported COLLECTED while a descendant is open')
    }))

    test('(source-text order assertion, not behaviour) fleet_create_assistance: same signature, volatile, security invoker, locks the request chain BEFORE the truck and the assignment and before it writes', async () => {
      const p = await one(`select p.provolatile, p.prosecdef, pg_get_functiondef(p.oid) as def, pg_get_function_identity_arguments(p.oid) as args
                             from pg_proc p where p.proname = 'fleet_create_assistance'`)
      assert.equal(p.provolatile, 'v'); assert.equal(p.prosecdef, false)
      assert.equal(p.args, 'p_assignment uuid, p_driver_id uuid, p_kind text, p_extra_kg numeric, p_note text')
      const at = (needle) => { const i = p.def.indexOf(needle); assert.ok(i > 0, needle); return i }
      const chainLock = at('fleet_chain_root(a.request_id), a.request_id) order by id for update'), requestLock = at('where id = a.request_id for update'),
        truckLock = at('fleet_trucks where id = a.truck_id for update'), assignmentLock = at('fleet_assignments where id = p_assignment for update'),
        firstWrite = at('insert into public.fleet_assistance_requests')
      assert.ok(chainLock < requestLock && requestLock < truckLock && truckLock < assignmentLock && assignmentLock < firstWrite, 'request chain -> request -> truck -> assignment -> writes')
      assert.ok(!p.def.includes('pg_advisory'), 'assistance never takes the per-bin create lock: no reverse order against creates')
      assert.equal((await rows(`select 1 from pg_proc where proname = 'fleet_create_assistance'`)).length, 1, 'one overload only')
    })

    test('fleet_create_request keeps its signature, is volatile (a fresh snapshot per statement), security invoker, and its source TEXT places the advisory lock before the row lock (textual order only: real lock behaviour is proven by the hosted two-session protocol)', async () => {
      const p = await one(`select p.provolatile, p.prosecdef, pg_get_functiondef(p.oid) as def, pg_get_function_identity_arguments(p.oid) as args
                             from pg_proc p where p.proname = 'fleet_create_request'`)
      assert.equal(p.provolatile, 'v'); assert.equal(p.prosecdef, false)
      assert.match(p.args, /p_source text, p_source_id text, p_reference text/)
      assert.ok(p.def.indexOf('pg_advisory_xact_lock') > 0 && p.def.indexOf('pg_advisory_xact_lock') < p.def.indexOf('for update'), 'advisory lock first')
      assert.equal((await rows(`select 1 from pg_proc where proname = 'fleet_create_request'`)).length, 1, 'one overload only')
    })

    test('privileges stay backend-only for every fleet_* function', async () => {
      const bad = await rows(`select p.oid::regprocedure::text as sig from pg_proc p join pg_namespace n on n.oid = p.pronamespace
        where n.nspname = 'public' and p.proname like 'fleet\\_%'
          and (has_function_privilege('anon', p.oid, 'execute') or has_function_privilege('authenticated', p.oid, 'execute') or not has_function_privilege('service_role', p.oid, 'execute'))`)
      assert.deepEqual(bad, [])
    })

    test('re-running 010 changes nothing; re-running 003 AFTER 010 breaks creates (42P10) and re-running 010 restores them', async () => {
      const m010 = read('../migrations/010_member2_smart_bin_request_identity.sql')
      const shape = async () => ({
        fn: (await rows(`select pg_get_functiondef(p.oid) as d from pg_proc p where p.proname in ('fleet_create_request', 'fleet_create_assistance') order by p.proname`)).map((x) => x.d),
        idx: await rows(`select indexname, indexdef from pg_indexes where tablename = 'fleet_collection_requests' order by indexname`),
        acl: await rows(`select p.oid::regprocedure::text sig, p.proacl::text acl from pg_proc p where p.proname like 'fleet\\_%' order by 1`),
      })
      const before = await shape()
      await db.exec(m010)
      assert.deepEqual(await shape(), before, 're-running 010 must leave the function, the indexes and the privileges exactly as they were')
      await db.exec('begin')
      try { await db.exec('set local role service_role'); assert.equal((await create('RERUN-1', 3.4, 'RERUN-1-C1')).ok, true) } finally { await db.exec('rollback') }
      assert.deepEqual(await rows('select * from public.fleet_check_invariants()'), [])
      const fresh = new PGlite()
      try {
        await fresh.exec(read('./supabase_stub.sql')); if (setup) await fresh.exec(setup)
        for (const m of CHAIN) await fresh.exec(read(`../migrations/${m}.sql`))
        await fresh.exec(read('../migrations/003_member2_fleet_operations.sql'))                 // the old function is back (and 003 re-runs cleanly)
        assert.ok(!(await fresh.query(`select pg_get_functiondef(p.oid) d from pg_proc p where p.proname = 'fleet_create_assistance'`)).rows[0].d.includes('fleet_chain_root(a.request_id), a.request_id'),
          '003 restores the OLD, unlocked assistance function too')
        await fresh.exec('set role service_role')
        await assert.rejects(fresh.query(`select public.fleet_create_request('SMART_BIN','R3-1','R3-1-C1',12.9,77.6,null,null,'OTHER','LOW',1,'PROVIDED','INTEGRATION')`), (e) => e.code === '42P10')
        await fresh.exec('reset role'); await fresh.exec(m010); await fresh.exec('set role service_role')
        assert.equal((await fresh.query(`select public.fleet_create_request('SMART_BIN','R3-1','R3-1-C1',12.9,77.6,null,null,'OTHER','LOW',1,'PROVIDED','INTEGRATION') as r`)).rows[0].r.ok, true)
        assert.ok((await fresh.query(`select pg_get_functiondef(p.oid) d from pg_proc p where p.proname = 'fleet_create_assistance'`)).rows[0].d.includes('fleet_chain_root(a.request_id), a.request_id'), 're-running 010 restores the locked assistance function')
      } finally { await fresh.close() }
    })
  })
}
