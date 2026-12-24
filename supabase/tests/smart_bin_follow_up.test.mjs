// Member 1: migration 011 (the FOLLOW_UP_OPEN hold record and the attribution of an official's measured quantity) on a throwaway Postgres
// (PGlite). 011 depends only on 009. It is numbered 011 because 010 is reserved for Luzain's fleet migration; these tests prove it works
// both with and without a 010 in the chain (a stand-in 010 is applied in one of the orders), and that it changes nothing of 009 except
// the two extra frozen columns in the guard. NOT applied to any hosted project. PGlite is one connection: this proves the constraints and
// the guard, not behaviour under truly parallel connections (docs/HOSTED_VERIFICATION_CHECKLIST.md).
import { PGlite } from '@electric-sql/pglite'
import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import { after, before, describe, test } from 'node:test'

const read = (file) => readFileSync(new URL(file, import.meta.url), 'utf8')
const stub = read('./supabase_stub.sql')
const NAMES = ['001_member3_citizen_portal', '002_member2_fleet_dispatch', '003_member2_fleet_operations', '004_member2_dispatch_engine',
  '005_member3_dispatch_sync', '006_member2_cancel_guard', '007_member2_quote_guard_and_callback_recovery', '008_member1_smart_bins',
  '009_member1_smart_bin_dispatch', '011_member1_smart_bin_follow_up_and_official_quantity']
const M = Object.fromEntries(NAMES.map((n) => [n.slice(0, 3), read(`../migrations/${n}.sql`)]))
M['010'] = 'select 1;'                                                  // a stand-in for Luzain's fleet migration: this file must not depend on what it does
const AUTO_GRANTS = `alter default privileges in schema public grant all on tables to anon, authenticated, service_role;`
const CHAIN = ['001', '002', '003', '004', '006', '007', '005', '008', '009', '011']

const fresh = async (setup, order) => {
  const db = new PGlite()
  await db.exec(stub)
  if (setup) await db.exec(setup)
  for (const k of order) await db.exec(M[k])
  return db
}
const PAYLOAD = JSON.stringify({ source: 'SMART_BIN', source_id: 'IND-001', reference: 'IND-001-C1', category: 'OVERFLOWING_BIN', priority: 'HIGH', estimated_quantity_kg: 12.5 })

for (const [label, setup] of [['with automatic grants', AUTO_GRANTS], ['without automatic grants', '']]) {
  describe(`migration 011 ${label}`, () => {
    let db
    let seq = 0
    const q = async (sql, params) => (await db.query(sql, params)).rows
    const rejects = (sql, params, pattern) => assert.rejects(db.query(sql, params), pattern)
    const newBin = async () => (await q(`insert into public.smart_bins (bin_id, label, latitude, longitude) values ($1, 'Bin', 12.97, 77.64) returning id`, [`TST-${String(++seq).padStart(3, '0')}`]))[0].id
    const waiting = async (binId, no = 1) => (await q(
      `insert into public.smart_bin_collection_cycles (bin_id, cycle_no, cycle_key, state, trigger_source) values ($1, $2, $3, 'AWAITING_WEIGHT', 'FILL') returning id`,
      [binId, no, `K-${binId.slice(0, 8)}-${no}`]))[0].id
    const pending = async (binId, no = 1, extra = '') => (await q(
      `insert into public.smart_bin_collection_cycles (bin_id, cycle_no, cycle_key, state, trigger_source, estimated_kg, estimate_source, payload, payload_frozen_at, next_attempt_at ${extra ? ', ' + extra.cols : ''})
       values ($1, $2, $3, 'PENDING_SEND', 'WEIGHT', 12.5, ${extra ? extra.source : "'SENSOR_NET_WEIGHT'"}, $4::jsonb, now(), now() ${extra ? ', ' + extra.vals : ''}) returning id`,
      [binId, no, `K-${binId.slice(0, 8)}-${no}`, PAYLOAD]))[0].id
    const row = async (id) => (await q('select * from public.smart_bin_collection_cycles where id=$1', [id]))[0]

    before(async () => { db = await fresh(setup, CHAIN) })
    after(() => db.close())

    test('the new columns exist with safe defaults and old rows are untouched', async () => {
      const id = await waiting(await newBin())
      const r = await row(id)
      assert.equal(r.follow_up_blocked_since, null)
      assert.equal(r.follow_up_checks, 0)
      assert.equal(r.estimate_entered_by, null)
      assert.equal(r.estimate_entered_at, null)
      assert.equal(r.estimate_note, null)
      assert.equal(r.attempts, 0)
    })

    test('a FOLLOW_UP_OPEN hold is an ordinary PENDING_SEND update: nothing about the request changes, and the hold is stored', async () => {
      const id = await pending(await newBin())
      const before = await row(id)
      await q(`update public.smart_bin_collection_cycles set follow_up_checks = 1, follow_up_blocked_since = now(), last_error_code = 'FLEET_FOLLOW_UP_OPEN',
               last_http_status = 409, next_attempt_at = now() + interval '30 seconds' where id=$1`, [id])
      const after = await row(id)
      assert.equal(after.state, 'PENDING_SEND')
      assert.equal(after.attempts, before.attempts)
      assert.equal(after.cycle_key, before.cycle_key)
      assert.deepEqual(after.payload, before.payload)
      assert.equal(after.fleet_request_id, null)
      assert.equal(after.last_error_code, 'FLEET_FOLLOW_UP_OPEN')
      assert.equal(after.follow_up_checks, 1)
    })

    test('the hold record is consistent: a count needs a start time and a start time needs a count', async () => {
      const id = await pending(await newBin())
      await rejects(`update public.smart_bin_collection_cycles set follow_up_checks = 2 where id=$1`, [id], /smart_bin_cycles_follow_up_pair/)
      await rejects(`update public.smart_bin_collection_cycles set follow_up_blocked_since = now() where id=$1`, [id], /smart_bin_cycles_follow_up_pair/)
      await rejects(`update public.smart_bin_collection_cycles set follow_up_checks = -1, follow_up_blocked_since = now() where id=$1`, [id], /check|follow_up/)
      await q(`update public.smart_bin_collection_cycles set follow_up_checks = 3, follow_up_blocked_since = now() where id=$1`, [id])
      assert.equal((await row(id)).follow_up_checks, 3)
    })

    test('the hold history is kept when the cycle is finally sent and when it is cancelled', async () => {
      const sent = await pending(await newBin())
      await q(`update public.smart_bin_collection_cycles set follow_up_checks = 2, follow_up_blocked_since = now(), last_error_code = 'FLEET_FOLLOW_UP_OPEN' where id=$1`, [sent])
      await q(`update public.smart_bin_collection_cycles set state='ACTIVE', fleet_request_id='DR-7001', last_error_code=null where id=$1`, [sent])
      assert.equal((await row(sent)).follow_up_checks, 2)
      const cancelled = await pending(await newBin())
      await q(`update public.smart_bin_collection_cycles set follow_up_checks = 1, follow_up_blocked_since = now() where id=$1`, [cancelled])
      await q(`update public.smart_bin_collection_cycles set state='CANCELLED', cancelled_at=now(), closed_at=now() where id=$1`, [cancelled])
      assert.equal((await row(cancelled)).follow_up_checks, 1)
    })

    test('a NEW official quantity is always attributed, and nothing but an official quantity may carry attribution', async () => {
      const bin = await newBin()
      await rejects(`insert into public.smart_bin_collection_cycles (bin_id, cycle_no, cycle_key, state, trigger_source, estimated_kg, estimate_source, payload, payload_frozen_at, next_attempt_at)
                     values ($1, 1, 'A-1', 'PENDING_SEND', 'MANUAL', 5, 'OFFICIAL', $2::jsonb, now(), now())`, [bin, PAYLOAD], /an official quantity records when it was entered/)
      await rejects(`insert into public.smart_bin_collection_cycles (bin_id, cycle_no, cycle_key, state, trigger_source, estimated_kg, estimate_source, payload, payload_frozen_at, next_attempt_at, estimate_entered_at)
                     values ($1, 1, 'A-1', 'PENDING_SEND', 'WEIGHT', 5, 'SENSOR_NET_WEIGHT', $2::jsonb, now(), now(), now())`, [bin, PAYLOAD], /smart_bin_cycles_attribution_only_official/)
      await rejects(`insert into public.smart_bin_collection_cycles (bin_id, cycle_no, cycle_key, state, trigger_source, estimate_entered_at) values ($1, 1, 'A-2', 'AWAITING_WEIGHT', 'FILL', now())`,
        [bin], /smart_bin_cycles_attribution_only_official/)                                     // a NULL source must not slip through the check
      await rejects(`insert into public.smart_bin_collection_cycles (bin_id, cycle_no, cycle_key, state, trigger_source, estimate_note) values ($1, 1, 'A-3', 'AWAITING_WEIGHT', 'FILL', 'note')`,
        [bin], /smart_bin_cycles_attribution_only_official/)
      const ok = await pending(bin, 1, { cols: 'estimate_entered_at, estimate_note', source: "'OFFICIAL'", vals: "now(), 'weighed on the depot scale'" })
      assert.equal((await row(ok)).estimate_source, 'OFFICIAL')
    })

    test('a waiting cycle that GAINS the official source must be attributed at the same time', async () => {
      const id = await waiting(await newBin())
      await rejects(`update public.smart_bin_collection_cycles set state='PENDING_SEND', estimated_kg=5, estimate_source='OFFICIAL', payload=$2::jsonb, payload_frozen_at=now(), next_attempt_at=now() where id=$1`,
        [id, PAYLOAD], /an official quantity records when it was entered/)
      await q(`update public.smart_bin_collection_cycles set state='PENDING_SEND', estimated_kg=5, estimate_source='OFFICIAL', estimate_entered_at=now(), payload=$2::jsonb, payload_frozen_at=now(), next_attempt_at=now() where id=$1`,
        [id, PAYLOAD])
      assert.equal((await row(id)).estimate_source, 'OFFICIAL')
    })

    test('the note is limited to 200 characters', async () => {
      const bin = await newBin()
      await rejects(`insert into public.smart_bin_collection_cycles (bin_id, cycle_no, cycle_key, state, trigger_source, estimated_kg, estimate_source, payload, payload_frozen_at, next_attempt_at, estimate_entered_at, estimate_note)
                     values ($1, 1, 'N-1', 'PENDING_SEND', 'MANUAL', 5, 'OFFICIAL', $2::jsonb, now(), now(), now(), $3)`, [bin, PAYLOAD, 'x'.repeat(201)], /check|estimate_note/)
    })

    test('the quantity limits of 009 still apply to an official quantity (0.01 to 2000 kg)', async () => {
      const bin = await newBin()
      for (const [no, kg] of [[1, 0], [2, -1], [3, 2000.01]]) {          // (0.009 is stored as 0.01 by numeric(9,2); the application refuses it before it gets here)
        await rejects(`insert into public.smart_bin_collection_cycles (bin_id, cycle_no, cycle_key, state, trigger_source, estimated_kg, estimate_source, payload, payload_frozen_at, next_attempt_at, estimate_entered_at)
                       values ($1, $2, $3, 'PENDING_SEND', 'MANUAL', $4, 'OFFICIAL', $5::jsonb, now(), now(), now())`, [bin, no, `L-${no}`, kg, PAYLOAD], /estimated_kg|check/)
      }
    })

    test('an official may supply the quantity of a WAITING cycle once: it is then frozen with its attribution', async () => {
      const bin = await newBin()
      const id = await waiting(bin)
      await q(`update public.smart_bin_collection_cycles set state='PENDING_SEND', estimated_kg=7.25, estimate_source='OFFICIAL', estimate_entered_at=now(), estimate_note='scale',
               payload=$2::jsonb, payload_frozen_at=now(), next_attempt_at=now() where id=$1`, [id, PAYLOAD])
      for (const change of ["estimate_source = 'SENSOR_NET_WEIGHT', estimate_entered_at = null, estimate_note = null", "estimate_note = 'changed'", "estimate_entered_at = now() + interval '1 day'",
        'estimated_kg = 9', "payload = '{}'::jsonb"]) {
        await rejects(`update public.smart_bin_collection_cycles set ${change} where id=$1`, [id], /frozen|smart_bin_cycles/)
      }
      assert.equal((await row(id)).estimate_note, 'scale')
    })

    test('deleting the official does not break the cycle: the moment stays, the person link is cleared', async () => {
      const email = `official${++seq}@x.com`
      const user = (await q(`insert into auth.users (email) values ($1) returning id`, [email]))[0].id
      assert.equal((await q('select count(*)::int n from public.profiles where id=$1', [user]))[0].n, 1)
      const id = await pending(await newBin(), 1, { cols: 'estimate_entered_by, estimate_entered_at', source: "'OFFICIAL'", vals: `'${user}', now()` })
      assert.equal((await row(id)).estimate_entered_by, user)
      await q('delete from auth.users where id=$1', [user])                                     // cascades to the profile, which sets estimate_entered_by to null through the guard
      const after = await row(id)
      assert.equal(after.estimate_entered_by, null)
      assert.notEqual(after.estimate_entered_at, null)
      assert.equal(after.estimate_source, 'OFFICIAL')
    })

    test('the guard of 009 still holds in full: payload, fleet id, lifecycle and closed cycles', async () => {
      const bin = await newBin()
      const id = await pending(bin)
      await rejects(`update public.smart_bin_collection_cycles set payload = '{}'::jsonb where id=$1`, [id], /frozen/)
      await rejects(`update public.smart_bin_collection_cycles set estimated_kg = 1 where id=$1`, [id], /frozen/)
      await rejects(`update public.smart_bin_collection_cycles set cycle_key = 'other' where id=$1`, [id], /keeps its bin, number and key/)
      await rejects(`update public.smart_bin_collection_cycles set state = 'COLLECTED', collected_at = now(), closed_at = now() where id=$1`, [id], /cannot go from PENDING_SEND to COLLECTED/)
      await q(`update public.smart_bin_collection_cycles set state='ACTIVE', fleet_request_id='DR-8001' where id=$1`, [id])
      await rejects(`update public.smart_bin_collection_cycles set fleet_request_id='DR-8002' where id=$1`, [id], /keeps its fleet request id/)
      await q(`update public.smart_bin_collection_cycles set state='COLLECTED', collected_at=now(), closed_at=now() where id=$1`, [id])
      await rejects(`update public.smart_bin_collection_cycles set closed_at = null where id=$1`, [id], /closed collection cycle cannot be changed/)
      await rejects(`update public.smart_bin_collection_cycles set state = 'ACTIVE' where id=$1`, [id], /cannot go from COLLECTED to ACTIVE/)
    })

    test('ONE open cycle per bin and unique numbers are unchanged', async () => {
      const bin = await newBin()
      await waiting(bin, 1)
      await rejects(`insert into public.smart_bin_collection_cycles (bin_id, cycle_no, cycle_key, state, trigger_source) values ($1, 2, 'U-2', 'AWAITING_WEIGHT', 'FILL')`, [bin], /smart_bin_cycles_one_open|unique|duplicate/)
    })

    test('the guard function stays backend-only (no public, anon or authenticated execute)', async () => {
      const rows = await q(`select has_function_privilege('anon', 'public.smart_bin_cycle_guard()', 'execute') a, has_function_privilege('authenticated', 'public.smart_bin_cycle_guard()', 'execute') b`)
      assert.deepEqual([rows[0].a, rows[0].b], [false, false])
    })

    test('the table is still closed to browsers: RLS on, no grants to anon or authenticated', async () => {
      const t = (await q(`select relrowsecurity r from pg_class where oid = 'public.smart_bin_collection_cycles'::regclass`))[0]
      assert.equal(t.r, true)
      const grants = await q(`select grantee from information_schema.role_table_grants where table_name='smart_bin_collection_cycles' and grantee in ('anon','authenticated','public','PUBLIC')`)
      assert.deepEqual(grants, [])
    })

    test('re-running 011 changes nothing and loses nothing', async () => {
      const id = await pending(await newBin(), 1, { cols: 'estimate_entered_at', source: "'OFFICIAL'", vals: 'now()' })
      await q(`update public.smart_bin_collection_cycles set follow_up_checks = 4, follow_up_blocked_since = now() where id=$1`, [id])
      const before = await row(id)
      await db.exec(M['011'])
      await db.exec(M['011'])
      assert.deepEqual(await row(id), before)
    })
  })
}

describe('migration 011 in the chain (it depends on 009 only; 010 is Luzain\'s and may arrive before or after)', () => {
  const orders = {
    "the planned order, 011 last": CHAIN,
    'with a 010 in between (Luzain\'s fleet migration lands first)': ['001', '002', '003', '004', '006', '007', '005', '008', '009', '010', '011'],
    'without 010 at all (the gap is harmless)': ['001', '002', '003', '004', '006', '005', '008', '009', '011'],
    'numeric order with 010 after 011 (it lands later)': ['001', '002', '003', '004', '005', '006', '007', '008', '009', '011', '010'],
    '011 on 001, 008 and 009 alone': ['001', '008', '009', '011'],
  }
  for (const [name, order] of Object.entries(orders)) {
    test(name, async () => {
      const db = await fresh(AUTO_GRANTS, order)
      try {
        await db.exec(order.map((k) => M[k]).join('\n'))                                          // and a full re-run of the whole chain
        const cols = (await db.query(`select count(*)::int n from information_schema.columns where table_name='smart_bin_collection_cycles'
                                      and column_name in ('follow_up_blocked_since','follow_up_checks','estimate_entered_by','estimate_entered_at','estimate_note',
                                      'follow_up_open_count','fleet_open_follow_ups','fleet_cancelled_follow_ups','fleet_follow_ups_read_at')`)).rows[0].n
        assert.equal(cols, 9)
        assert.equal((await db.query(`select count(*)::int n from pg_trigger where tgname='smart_bin_cycles_guard'`)).rows[0].n, 1)
        assert.equal((await db.query(`select count(*)::int n from information_schema.tables where table_schema='public' and table_name like 'smart_bin%'`)).rows[0].n, 5)
      } finally { await db.close() }
    })
  }

  test('011 is additive: it edits no earlier table but the cycles table, drops nothing, and names nothing of the fleet', () => {
    const sql = M['011'].replace(/--.*$/gm, '')                                               // statements only: the header may talk about the fleet
    for (const forbidden of [/alter\s+table\s+public\.(complaints|profiles|fleet_|incidents|notifications|audit_logs|smart_bins\b|smart_bin_(devices|readings|alerts))/i,
      /drop\s+(table|function|column|constraint)/i, /fleet_collection_requests|fleet_assignments|DRIVER_ASSISTANCE|parent_request|descend/i]) {
      assert.doesNotMatch(sql, forbidden)
    }
    assert.match(sql, /alter table public\.smart_bin_collection_cycles\s+add column if not exists/i)
  })

  test('applying 011 leaves every 008 and 009 constraint and index exactly as it was', async () => {
    const snapshot = async (db) => ({
      constraints: (await db.query(`select conrelid::regclass::text t, conname, pg_get_constraintdef(oid) d from pg_constraint
        where conrelid::regclass::text like 'smart_bin%' and conname not in ('smart_bin_cycles_attribution_only_official','smart_bin_cycles_follow_up_pair')
        and conname not like '%follow_up%' and conname not like '%estimate_entered%' and conname not like '%estimate_note%' order by 1,2`)).rows,
      indexes: (await db.query(`select indexname, indexdef from pg_indexes where tablename like 'smart_bin%' order by 1`)).rows,
    })
    const upTo009 = await fresh(AUTO_GRANTS, ['001', '008', '009'])
    const upTo011 = await fresh(AUTO_GRANTS, ['001', '008', '009', '011'])
    try { assert.deepEqual(await snapshot(upTo011), await snapshot(upTo009)) } finally { await upTo009.close(); await upTo011.close() }
  })

  test('the 009 data survives 011: an existing cycle keeps every value and gets the new defaults', async () => {
    const db = await fresh(AUTO_GRANTS, ['001', '008', '009'])
    try {
      const bin = (await db.query(`insert into public.smart_bins (bin_id,label,latitude,longitude) values ('OLD-001','Old',1,1) returning id`)).rows[0].id
      const id = (await db.query(`insert into public.smart_bin_collection_cycles (bin_id, cycle_no, cycle_key, state, trigger_source, estimated_kg, estimate_source, payload, payload_frozen_at, next_attempt_at, attempts)
                                   values ($1, 1, 'OLD-001-C1', 'PENDING_SEND', 'WEIGHT', 12.5, 'SENSOR_NET_WEIGHT', $2::jsonb, now(), now(), 3) returning id`, [bin, PAYLOAD])).rows[0].id
      await db.exec(M['011'])
      const r = (await db.query('select * from public.smart_bin_collection_cycles where id=$1', [id])).rows[0]
      assert.equal(r.attempts, 3)
      assert.equal(Number(r.estimated_kg), 12.5)
      assert.equal(r.estimate_source, 'SENSOR_NET_WEIGHT')
      assert.deepEqual([r.follow_up_checks, r.follow_up_blocked_since, r.estimate_entered_at], [0, null, null])
    } finally { await db.close() }
  })

  test('the migration folder has exactly one 011 file, no Member 1 file numbered 010, and 001-009 are still there', () => {
    const names = readdirSync(new URL('../migrations/', import.meta.url))
    assert.deepEqual(names.filter((f) => f.startsWith('011')), ['011_member1_smart_bin_follow_up_and_official_quantity.sql'])
    assert.deepEqual(names.filter((f) => /^010_member1/.test(f)), [], '010 is reserved for Luzain (Member 2); Member 1 does not create it')
    for (const n of ['001', '002', '003', '004', '005', '006', '007', '008', '009']) assert.equal(names.filter((f) => f.startsWith(n)).length, 1, n)
  })
})
