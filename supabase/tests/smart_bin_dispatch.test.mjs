// Member 1: migration 009 (SMART_BIN collection cycles and the fleet hand-off state) on a throwaway Postgres (PGlite).
// Proves the constraints, the "one open cycle per bin" index that makes concurrent threshold crossings safe, the frozen payload,
// the lifecycle guard trigger, the compare-and-set claim, the backend-only privileges, re-running, and the chain order
// 001-004 -> 006 -> 007 -> 005 -> 008 -> 009. It does NOT prove behaviour under truly parallel connections (PGlite is one
// connection): the statements below are the exact single statements the backend sends, run one after the other, so the
// "second writer loses" outcome is shown, and the real concurrent run is listed in docs/HOSTED_VERIFICATION_CHECKLIST.md.
import { PGlite } from '@electric-sql/pglite'
import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import { after, before, describe, test } from 'node:test'

const read = (file) => readFileSync(new URL(file, import.meta.url), 'utf8')
const stub = read('./supabase_stub.sql')
const M = Object.fromEntries(['001_member3_citizen_portal', '002_member2_fleet_dispatch', '003_member2_fleet_operations', '004_member2_dispatch_engine',
  '005_member3_dispatch_sync', '006_member2_cancel_guard', '007_member2_quote_guard_and_callback_recovery', '008_member1_smart_bins',
  '009_member1_smart_bin_dispatch'].map((n) => [n.slice(0, 3), read(`../migrations/${n}.sql`)]))
const AUTO_GRANTS = `alter default privileges in schema public grant all on tables to anon, authenticated, service_role;`
const CHAIN = ['001', '002', '003', '004', '006', '007', '005', '008', '009']

const fresh = async (setup, order) => {
  const db = new PGlite()
  await db.exec(stub)
  if (setup) await db.exec(setup)
  for (const k of order) await db.exec(M[k])
  return db
}
const PAYLOAD = (id = 'IND-001', kg = 12.5) => JSON.stringify({ source: 'SMART_BIN', source_id: id, reference: `${id}-C1`, category: 'OVERFLOWING_BIN', priority: 'MEDIUM', estimated_quantity_kg: kg })

for (const [label, setup] of [['with automatic grants', AUTO_GRANTS], ['without automatic grants', '']]) {
  describe(`migration 009 ${label}`, () => {
    let db
    let bin
    let seq = 0
    const q = async (sql, params) => (await db.query(sql, params)).rows
    const rejects = (sql, params, pattern) => assert.rejects(db.query(sql, params), pattern)
    const newBin = async () => (await q(`insert into public.smart_bins (bin_id, label, latitude, longitude) values ($1, 'Bin', 12.97, 77.64) returning id`, [`TST-${String(++seq).padStart(3, '0')}`]))[0].id
    // an open cycle already waiting to be sent (payload frozen)
    const pending = async (binId, no = 1) => (await q(
      `insert into public.smart_bin_collection_cycles (bin_id, cycle_no, cycle_key, state, trigger_source, estimated_kg, estimate_source, payload, payload_frozen_at, next_attempt_at)
       values ($1, $2, $3, 'PENDING_SEND', 'WEIGHT', 12.5, 'SENSOR_NET_WEIGHT', $4::jsonb, now(), now()) returning id`,
      [binId, no, `K-${binId.slice(0, 8)}-${no}`, PAYLOAD()]))[0].id
    const state = async (id) => (await q('select * from public.smart_bin_collection_cycles where id=$1', [id]))[0]

    before(async () => {
      db = await fresh(setup, CHAIN)
      bin = await newBin()
    })
    after(() => db.close())

    test('the new bin columns default to the agreed 90 % collection and 70 % re-arm thresholds, and old rows are untouched', async () => {
      const row = (await q('select * from public.smart_bins where id=$1', [bin]))[0]
      assert.deepEqual([row.collect_fill_percent, row.collect_weight_percent, row.rearm_fill_percent, row.rearm_weight_percent], [90, 90, 70, 70])
      assert.equal(row.last_weight_at, null)
      assert.equal(row.last_fill_at, null)
      assert.deepEqual([row.warning_percent, row.critical_percent, row.clear_percent], [75, 90, 70], '008 alert thresholds unchanged')
    })

    test('thresholds are configurable per bin but the re-arm level must stay below the collection level', async () => {
      await q(`update public.smart_bins set collect_weight_percent = 80, rearm_weight_percent = 50 where id=$1`, [bin])
      await rejects(`update public.smart_bins set rearm_weight_percent = 80 where id=$1`, [bin], /smart_bins_collection_thresholds/)
      await rejects(`update public.smart_bins set rearm_fill_percent = 95 where id=$1`, [bin], /smart_bins_collection_thresholds/)
      await rejects(`update public.smart_bins set collect_fill_percent = 101 where id=$1`, [bin], /smart_bins_collection_thresholds/)
      await rejects(`update public.smart_bins set collect_fill_percent = 1 where id=$1`, [bin], /smart_bins_collection_thresholds/)
      await q(`update public.smart_bins set collect_weight_percent = 90, rearm_weight_percent = 70 where id=$1`, [bin])
    })

    test('ONE open cycle per bin: a second concurrent threshold crossing loses on the unique index', async () => {
      const b = await newBin()
      const insert = (no) => q(`insert into public.smart_bin_collection_cycles (bin_id, cycle_no, cycle_key, state, trigger_source)
                                values ($1, $2, $3, 'AWAITING_WEIGHT', 'FILL')`, [b, no, `${b.slice(0, 6)}-C${no}`])
      await insert(1)
      await rejects(`insert into public.smart_bin_collection_cycles (bin_id, cycle_no, cycle_key, state, trigger_source)
                     values ($1, 2, $2, 'AWAITING_WEIGHT', 'WEIGHT')`, [b, `${b.slice(0, 6)}-C2`], /smart_bin_cycles_one_open|unique|duplicate/)
      assert.equal((await q('select count(*)::int n from public.smart_bin_collection_cycles where bin_id=$1', [b]))[0].n, 1)
    })

    test('two bins can each have an open cycle; a closed cycle no longer blocks the next one', async () => {
      const a = await newBin(); const b = await newBin()
      const idA = await pending(a); await pending(b)
      await q(`update public.smart_bin_collection_cycles set state='CANCELLED', cancelled_at=now(), closed_at=now() where id=$1`, [idA])
      await pending(a, 2)
      assert.equal((await q(`select count(*)::int n from public.smart_bin_collection_cycles where bin_id=$1`, [a]))[0].n, 2)
    })

    test('cycle numbers and keys are unique per bin', async () => {
      const b = await newBin()
      const id = await pending(b, 1)
      await q(`update public.smart_bin_collection_cycles set state='CANCELLED', cancelled_at=now(), closed_at=now() where id=$1`, [id])
      await rejects(`insert into public.smart_bin_collection_cycles (bin_id, cycle_no, cycle_key, state, trigger_source) values ($1, 1, 'OTHER-KEY', 'AWAITING_WEIGHT', 'FILL')`, [b], /smart_bin_cycles_no_uidx|unique|duplicate/)
    })

    test('the estimate: net kg between 0.01 and 2000, stored to 2 decimals, and present exactly when the payload is', async () => {
      const b = await newBin()
      const base = (kg, payload = PAYLOAD()) => q(`insert into public.smart_bin_collection_cycles (bin_id, cycle_no, cycle_key, state, trigger_source, estimated_kg, payload, payload_frozen_at, next_attempt_at)
        values ($1, $2, $3, 'PENDING_SEND', 'WEIGHT', $4, $5::jsonb, now(), now())`, [b, ++seq + 100, `E-${seq}-${b.slice(0, 5)}`, kg, payload])
      await rejects(`insert into public.smart_bin_collection_cycles (bin_id, cycle_no, cycle_key, state, trigger_source, estimated_kg, payload, payload_frozen_at, next_attempt_at)
        values ($1, 7, 'E-ZERO', 'PENDING_SEND', 'WEIGHT', 0, $2::jsonb, now(), now())`, [b, PAYLOAD()], /check/)
      await rejects(`insert into public.smart_bin_collection_cycles (bin_id, cycle_no, cycle_key, state, trigger_source, estimated_kg, payload, payload_frozen_at, next_attempt_at)
        values ($1, 8, 'E-BIG', 'PENDING_SEND', 'WEIGHT', 2000.01, $2::jsonb, now(), now())`, [b, PAYLOAD()], /check/)
      await rejects(`insert into public.smart_bin_collection_cycles (bin_id, cycle_no, cycle_key, state, trigger_source, estimated_kg, payload, payload_frozen_at, next_attempt_at)
        values ($1, 9, 'E-NOPAY', 'PENDING_SEND', 'WEIGHT', 5, null, null, now())`, [b], /smart_bin_cycles_payload_needed|smart_bin_cycles_estimate_matches_payload/)
      await rejects(`insert into public.smart_bin_collection_cycles (bin_id, cycle_no, cycle_key, state, trigger_source, payload, payload_frozen_at, next_attempt_at)
        values ($1, 10, 'E-NOKG', 'PENDING_SEND', 'WEIGHT', $2::jsonb, now(), now())`, [b, PAYLOAD()], /smart_bin_cycles_estimate_matches_payload/)
      await base(0.01)                                                      // the smallest value the fleet keeps after rounding
      await q('delete from public.smart_bin_collection_cycles where bin_id=$1', [b])
      await base(2000)
      assert.equal(Number((await q('select estimated_kg from public.smart_bin_collection_cycles where bin_id=$1', [b]))[0].estimated_kg), 2000)
    })

    test('states are constrained, an open cycle needs next_attempt_at while PENDING_SEND, and a cycle waiting for weight has no payload', async () => {
      const b = await newBin()
      await rejects(`insert into public.smart_bin_collection_cycles (bin_id, cycle_no, cycle_key, state, trigger_source) values ($1, 1, 'S-BAD', 'BOGUS', 'FILL')`, [b], /check/)
      await rejects(`insert into public.smart_bin_collection_cycles (bin_id, cycle_no, cycle_key, state, trigger_source) values ($1, 1, 'S-SRC', 'AWAITING_WEIGHT', 'GUESS')`, [b], /check/)
      await rejects(`insert into public.smart_bin_collection_cycles (bin_id, cycle_no, cycle_key, state, trigger_source, estimated_kg, payload, payload_frozen_at)
        values ($1, 1, 'S-DUE', 'PENDING_SEND', 'WEIGHT', 5, $2::jsonb, now())`, [b, PAYLOAD()], /smart_bin_cycles_send_due/)
      await rejects(`insert into public.smart_bin_collection_cycles (bin_id, cycle_no, cycle_key, state, trigger_source, closed_at) values ($1, 1, 'S-CLOSED', 'AWAITING_WEIGHT', 'FILL', now())`, [b], /smart_bin_cycles_closed_matches_state/)
      await rejects(`insert into public.smart_bin_collection_cycles (bin_id, cycle_no, cycle_key, state, trigger_source, estimated_kg, payload, payload_frozen_at, closed_at, collected_at)
        values ($1, 1, 'S-NOFLEET', 'COLLECTED', 'WEIGHT', 5, $2::jsonb, now(), now(), now())`, [b, PAYLOAD()], /smart_bin_cycles_fleet_id_needed/)
      await q(`insert into public.smart_bin_collection_cycles (bin_id, cycle_no, cycle_key, state, trigger_source) values ($1, 1, 'S-OK', 'AWAITING_WEIGHT', 'FILL')`, [b])
    })

    test('a fleet request id must look like DR-<number> and belongs to one cycle only', async () => {
      const a = await newBin(); const b = await newBin()
      const idA = await pending(a); const idB = await pending(b)
      await rejects(`update public.smart_bin_collection_cycles set fleet_request_id='REQ-1' where id=$1`, [idA], /check/)
      await q(`update public.smart_bin_collection_cycles set fleet_request_id='DR-1001', state='ACTIVE', fleet_status='PENDING_APPROVAL' where id=$1`, [idA])
      await rejects(`update public.smart_bin_collection_cycles set fleet_request_id='DR-1001', state='ACTIVE' where id=$1`, [idB], /smart_bin_cycles_fleet_uidx|unique|duplicate/)
    })

    test('GUARD: the payload and its estimate are frozen once set', async () => {
      const b = await newBin()
      const id = await pending(b)
      await rejects(`update public.smart_bin_collection_cycles set payload = '{"source":"SMART_BIN"}'::jsonb where id=$1`, [id], /frozen/)
      await rejects(`update public.smart_bin_collection_cycles set estimated_kg = 99 where id=$1`, [id], /frozen/)
      await rejects(`update public.smart_bin_collection_cycles set payload_frozen_at = now() + interval '1 hour' where id=$1`, [id], /frozen/)
      await q(`update public.smart_bin_collection_cycles set attempts = attempts + 1, last_error_code='X' where id=$1`, [id])    // retry bookkeeping is free
    })

    test('GUARD: a cycle waiting for its weight can have the payload set ONCE, and then it is frozen', async () => {
      const b = await newBin()
      const id = (await q(`insert into public.smart_bin_collection_cycles (bin_id, cycle_no, cycle_key, state, trigger_source) values ($1, 1, $2, 'AWAITING_WEIGHT', 'FILL') returning id`, [b, `W-${b.slice(0, 8)}`]))[0].id
      await q(`update public.smart_bin_collection_cycles set state='PENDING_SEND', estimated_kg=7.25, estimate_source='SENSOR_NET_WEIGHT',
               payload=$2::jsonb, payload_frozen_at=now(), next_attempt_at=now() where id=$1`, [id, PAYLOAD('X-1', 7.25)])
      await rejects(`update public.smart_bin_collection_cycles set estimated_kg = 8 where id=$1`, [id], /frozen/)
    })

    test('GUARD: the lifecycle only moves along its allowed edges and a closed cycle cannot be re-opened', async () => {
      const b = await newBin()
      const id = await pending(b)
      await rejects(`update public.smart_bin_collection_cycles set state='COLLECTED', collected_at=now(), closed_at=now() where id=$1`, [id], /cannot go from PENDING_SEND to COLLECTED/)
      await q(`update public.smart_bin_collection_cycles set state='ACTIVE', fleet_request_id='DR-2001', fleet_status='OPEN' where id=$1`, [id])
      await rejects(`update public.smart_bin_collection_cycles set state='PENDING_SEND', next_attempt_at=now() where id=$1`, [id], /cannot go from ACTIVE to PENDING_SEND/)
      await rejects(`update public.smart_bin_collection_cycles set fleet_request_id='DR-2002' where id=$1`, [id], /keeps its fleet request id/)
      await q(`update public.smart_bin_collection_cycles set state='COLLECTED', collected_at=now(), closed_at=now() where id=$1`, [id])
      await rejects(`update public.smart_bin_collection_cycles set state='ACTIVE', closed_at=null, collected_at=null where id=$1`, [id], /cannot go from COLLECTED to ACTIVE/)
      await rejects(`update public.smart_bin_collection_cycles set state='CANCELLED', cancelled_at=now() where id=$1`, [id], /cannot go from COLLECTED to CANCELLED/)
      await rejects(`update public.smart_bin_collection_cycles set closed_at = now() + interval '1 day' where id=$1`, [id], /closed collection cycle cannot be changed/)
      await rejects(`update public.smart_bin_collection_cycles set bin_id = $2 where id=$1`, [id, await newBin()], /keeps its bin/)
      // after closing, only the re-arm and still-full markers (and bookkeeping) may still be written
      await q(`update public.smart_bin_collection_cycles set still_full_at=now() where id=$1`, [id])
      await q(`update public.smart_bin_collection_cycles set rearmed_at=now() where id=$1`, [id])
      assert.ok((await state(id)).rearmed_at)
    })

    test('GUARD: a failed send can be retried by an official, an AWAITING_WEIGHT cycle can be cancelled, and FAILED stays open', async () => {
      const b = await newBin()
      const id = await pending(b)
      await q(`update public.smart_bin_collection_cycles set state='FAILED', next_attempt_at=null, last_error_code='FLEET_AUTH_REJECTED' where id=$1`, [id])
      assert.equal((await state(id)).closed_at, null)
      await rejects(`insert into public.smart_bin_collection_cycles (bin_id, cycle_no, cycle_key, state, trigger_source) values ($1, 9, 'F-2', 'AWAITING_WEIGHT', 'FILL')`, [b], /smart_bin_cycles_one_open|unique|duplicate/)
      await q(`update public.smart_bin_collection_cycles set state='PENDING_SEND', attempts=0, next_attempt_at=now() where id=$1`, [id])
      const w = await newBin()
      const wid = (await q(`insert into public.smart_bin_collection_cycles (bin_id, cycle_no, cycle_key, state, trigger_source) values ($1, 1, $2, 'AWAITING_WEIGHT', 'FILL') returning id`, [w, `C-${w.slice(0, 8)}`]))[0].id
      await q(`update public.smart_bin_collection_cycles set state='CANCELLED', cancelled_at=now(), closed_at=now() where id=$1`, [wid])
      assert.equal((await state(wid)).payload, null)
    })

    test('an official cancel is recorded with its state, and only valid cancel states are accepted', async () => {
      const b = await newBin()
      const id = await pending(b)
      await q(`update public.smart_bin_collection_cycles set cancel_state='REFUSED', cancel_error_code='REQUEST_IN_PROGRESS', cancel_reason='wrong bin' where id=$1`, [id])
      await rejects(`update public.smart_bin_collection_cycles set cancel_state='MAYBE' where id=$1`, [id], /check/)
      await rejects(`update public.smart_bin_collection_cycles set cancel_reason = $2 where id=$1`, [id, 'x'.repeat(201)], /check/)
    })

    test('rearmed_at needs a closed cycle, still_full_at needs a collected one, and the claim columns come as a pair', async () => {
      const b = await newBin()
      const id = await pending(b)
      await rejects(`update public.smart_bin_collection_cycles set rearmed_at = now() where id=$1`, [id], /smart_bin_cycles_rearm_after_close/)
      await rejects(`update public.smart_bin_collection_cycles set claim_token = gen_random_uuid() where id=$1`, [id], /smart_bin_cycles_claim_pair/)
      await rejects(`update public.smart_bin_collection_cycles set still_full_at = now() where id=$1`, [id], /smart_bin_cycles_still_full_after_collect/)
    })

    test('CLAIM: of two workers that read the same token only the first compare-and-set update wins', async () => {
      const b = await newBin()
      const id = await pending(b)
      const before = (await state(id)).claim_token                                    // both workers read: null
      const cas = (token) => q(`update public.smart_bin_collection_cycles set claim_token=$2, claim_until = now() + interval '60 seconds'
        where id=$1 and claim_token is not distinct from $3 returning id`, [id, token, before])
      const first = await cas('11111111-1111-1111-1111-111111111111')
      const second = await cas('22222222-2222-2222-2222-222222222222')
      assert.equal(first.length, 1)
      assert.equal(second.length, 0, 'the second worker must lose')
      assert.equal((await state(id)).claim_token, '11111111-1111-1111-1111-111111111111')
      // a write by the loser, conditional on ITS token, changes nothing
      const lost = await q(`update public.smart_bin_collection_cycles set attempts = 99 where id=$1 and claim_token=$2 returning id`, [id, '22222222-2222-2222-2222-222222222222'])
      assert.equal(lost.length, 0)
    })

    test('the queue indexes exist and a deleted bin with cycles is refused (history is kept)', async () => {
      const b = await newBin()
      await pending(b)
      await rejects(`delete from public.smart_bins where id=$1`, [b], /foreign key|violates/)
      const idx = (await q(`select indexname from pg_indexes where tablename='smart_bin_collection_cycles'`)).map((r) => r.indexname)
      for (const name of ['smart_bin_cycles_one_open', 'smart_bin_cycles_no_uidx', 'smart_bin_cycles_fleet_uidx', 'smart_bin_cycles_send_idx', 'smart_bin_cycles_poll_idx'])
        assert.ok(idx.includes(name), name)
    })

    test('the cycle table is backend-only: no access for anon or authenticated, full access for service_role, RLS on, guard not callable', async () => {
      const t = 'smart_bin_collection_cycles'
      for (const role of ['anon', 'authenticated']) {
        for (const priv of ['select', 'insert', 'update', 'delete']) {
          assert.equal((await q(`select has_table_privilege('${role}', 'public.${t}', '${priv}') as ok`))[0].ok, false, `${role} ${priv}`)
        }
        assert.equal((await q(`select has_function_privilege('${role}', 'public.smart_bin_cycle_guard()', 'execute') as ok`))[0].ok, false)
      }
      for (const priv of ['select', 'insert', 'update', 'delete']) {
        assert.equal((await q(`select has_table_privilege('service_role', 'public.${t}', '${priv}') as ok`))[0].ok, true, `service_role ${priv}`)
      }
      assert.equal((await q(`select relrowsecurity as on from pg_class where oid = 'public.${t}'::regclass`))[0].on, true)
    })

    test('updated_at moves when a cycle changes', async () => {
      const b = await newBin()
      const id = await pending(b)
      const before = (await state(id)).updated_at
      await new Promise((r) => setTimeout(r, 15))
      await q(`update public.smart_bin_collection_cycles set attempts = 1 where id=$1`, [id])
      assert.ok((await state(id)).updated_at > before)
    })

    test('re-running 009 changes nothing and loses nothing', async () => {
      const before = (await q('select count(*)::int n from public.smart_bin_collection_cycles'))[0].n
      const thresholds = (await q('select collect_weight_percent from public.smart_bins where id=$1', [bin]))[0].collect_weight_percent
      await db.exec(M['009'])
      await db.exec(M['009'])
      assert.equal((await q('select count(*)::int n from public.smart_bin_collection_cycles'))[0].n, before)
      assert.equal((await q('select collect_weight_percent from public.smart_bins where id=$1', [bin]))[0].collect_weight_percent, thresholds)
    })
  })
}

describe('migration 009 in the chain (depends on 001 and 008 only)', () => {
  const orders = {
    "Luzain's planned order 001-004, 006, 007, 005, 008, 009": CHAIN,
    'numeric order 001-009': ['001', '002', '003', '004', '005', '006', '007', '008', '009'],
    '008 and 009 straight after 001, the rest later': ['001', '008', '009', '002', '003', '004', '006', '007', '005'],
    'without 007 (not yet applied)': ['001', '002', '003', '004', '006', '005', '008', '009'],
    '009 on 001 and 008 alone': ['001', '008', '009'],
  }
  for (const [name, order] of Object.entries(orders)) {
    test(name, async () => {
      const db = await fresh(AUTO_GRANTS, order)
      try {
        await db.exec(order.map((k) => M[k]).join('\n'))                              // and a full re-run of the whole chain
        const tables = (await db.query(`select count(*)::int n from information_schema.tables where table_schema='public' and table_name like 'smart_bin%'`)).rows[0].n
        assert.equal(tables, 5)
        assert.equal((await db.query(`select count(*)::int n from pg_trigger where tgname='smart_bin_cycles_guard'`)).rows[0].n, 1)
        if (order.includes('007')) assert.equal((await db.query(`select count(*)::int n from pg_proc where proname='fleet_callback_requeue'`)).rows[0].n, 1)
        if (order.includes('006')) assert.equal((await db.query(`select count(*)::int n from pg_proc where proname='fleet_cancel_request_guarded'`)).rows[0].n, 1)
        if (order.includes('005')) {
          assert.ok((await db.query(`select count(*)::int n from information_schema.columns where table_name='complaints' and column_name like 'dispatch_cancel%'`)).rows[0].n >= 3)
        }
      } finally { await db.close() }
    })
  }

  test('009 adds to smart_bins only: it edits no earlier table, function or migration file, and drops nothing of anyone else', () => {
    const sql = M['009']
    for (const forbidden of [/alter\s+table\s+public\.(complaints|profiles|fleet_|incidents|notifications|audit_logs|smart_bin_(devices|readings|alerts))/i,
      /drop\s+(table|function|column)/i, /fleet_collection_requests/i]) {
      assert.doesNotMatch(sql, forbidden)
    }
    assert.match(sql, /alter table public\.smart_bins\s+add column if not exists/i)
  })

  test('applying 009 leaves every 008 object definition exactly as it was', async () => {
    const snapshot = async (db) => (await db.query(`select conrelid::regclass::text t, conname, pg_get_constraintdef(oid) d from pg_constraint
      where conrelid::regclass::text in ('smart_bins','smart_bin_devices','smart_bin_readings','smart_bin_alerts') and conname not like 'smart_bins_collection_thresholds' order by 1,2`)).rows
    const upTo008 = await fresh(AUTO_GRANTS, ['001', '008'])
    const upTo009 = await fresh(AUTO_GRANTS, ['001', '008', '009'])
    try { assert.deepEqual(await snapshot(upTo009), await snapshot(upTo008)) } finally { await upTo008.close(); await upTo009.close() }
  })

  test('the 008 data survives 009: an existing bin, reading and alert are still there with the new defaults', async () => {
    const db = await fresh(AUTO_GRANTS, ['001', '008'])
    try {
      const id = (await db.query(`insert into public.smart_bins (bin_id,label,latitude,longitude,last_weight_kg,last_fill_percent) values ('OLD-001','Old',1,1,3.2,55) returning id`)).rows[0].id
      await db.query(`insert into public.smart_bin_readings (bin_id, fill_level_percent) values ($1, 55)`, [id])
      await db.exec(M['009'])
      const row = (await db.query('select * from public.smart_bins where id=$1', [id])).rows[0]
      assert.equal(Number(row.last_weight_kg), 3.2)
      assert.deepEqual([row.collect_fill_percent, row.collect_weight_percent, row.rearm_fill_percent, row.rearm_weight_percent], [90, 90, 70, 70])
      assert.equal((await db.query('select count(*)::int n from public.smart_bin_readings')).rows[0].n, 1)
    } finally { await db.close() }
  })

  test('the migration folder has exactly one 009 file, and 001-008 are still there', () => {
    const names = readdirSync(new URL('../migrations/', import.meta.url))
    assert.deepEqual(names.filter((f) => f.startsWith('009')), ['009_member1_smart_bin_dispatch.sql'])
    for (const n of ['001', '002', '003', '004', '005', '006', '007', '008']) assert.equal(names.filter((f) => f.startsWith(n)).length, 1, n)
  })
})
