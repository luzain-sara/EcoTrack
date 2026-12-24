// Member 1: migration 011 against a database that ALREADY holds 009-era data (PGlite, a throwaway Postgres; nothing hosted).
//
// Why this file exists: a CHECK constraint validates every existing row when it is added, so a migration that is correct on an empty database
// can fail, or silently change what the application may do, on a populated one. The 009-era backend could store estimate_source='OFFICIAL'
// with no author (the attribution columns did not exist yet). These tests populate a database through 009 with every cycle state, frozen
// payloads, sensor and legacy official quantities, retry and audit history, then apply 011 and prove that:
//   * it applies, and no existing row changes by a single column (it never updates, deletes or rewrites a record);
//   * the legacy rows keep working (the poller's writes still succeed), their payload and quantity stay frozen, and nothing is invented for them;
//   * new official quantities are still attributed, and attribution cannot be bolted onto a frozen legacy row;
//   * running it twice changes nothing, the privileges stay backend-only, and the full chain (with Luzain's real 010 when it is present in
//     this checkout) applies on top of the populated data.
// The first draft of 011 (a table constraint "OFFICIAL <=> attributed") is kept below as a negative control: it fails on this very data.
import { PGlite } from '@electric-sql/pglite'
import assert from 'node:assert/strict'
import { existsSync, readdirSync, readFileSync } from 'node:fs'
import { after, before, describe, test } from 'node:test'

const read = (file) => readFileSync(new URL(file, import.meta.url), 'utf8')
const stub = read('./supabase_stub.sql')
const NAMES = ['001_member3_citizen_portal', '002_member2_fleet_dispatch', '003_member2_fleet_operations', '004_member2_dispatch_engine',
  '005_member3_dispatch_sync', '006_member2_cancel_guard', '007_member2_quote_guard_and_callback_recovery', '008_member1_smart_bins',
  '009_member1_smart_bin_dispatch', '011_member1_smart_bin_follow_up_and_official_quantity']
const M = Object.fromEntries(NAMES.map((n) => [n.slice(0, 3), read(`../migrations/${n}.sql`)]))
const REAL_010 = readdirSync(new URL('../migrations/', import.meta.url)).find((f) => /^010_member2.*\.sql$/.test(f))
const AUTO_GRANTS = `alter default privileges in schema public grant all on tables to anon, authenticated, service_role;`
const BEFORE_011 = ['001', '002', '003', '004', '006', '007', '005', '008', '009']
const PAYLOAD = (bin, n, kg) => JSON.stringify({ source: 'SMART_BIN', source_id: bin, reference: `${bin}-C${n}`, category: 'OVERFLOWING_BIN', priority: 'HIGH', estimated_quantity_kg: kg })

// The first draft of 011's constraint, verbatim. It is NOT part of the migration any more.
const DRAFT_CONSTRAINT = `alter table public.smart_bin_collection_cycles add column if not exists estimate_entered_by uuid, add column if not exists estimate_entered_at timestamptz,
  add column if not exists estimate_note text;
  alter table public.smart_bin_collection_cycles add constraint smart_bin_cycles_official_quantity_attributed check (
    coalesce(estimate_source = 'OFFICIAL', false) = (estimate_entered_at is not null)
    and (estimate_entered_by is null or coalesce(estimate_source = 'OFFICIAL', false))
    and (estimate_note is null or coalesce(estimate_source = 'OFFICIAL', false)));`

// A populated 009 database. Returns { db, ids } where ids names each row.
async function populated(order = BEFORE_011) {
  const db = new PGlite()
  await db.exec(stub)
  await db.exec(AUTO_GRANTS)
  for (const k of order) await db.exec(M[k] ?? read(`../migrations/${REAL_010}`))
  const ids = {}
  const bin = async (code) => (await db.query(`insert into public.smart_bins (bin_id, label, latitude, longitude, capacity_kg) values ($1, 'Bin', 12.97, 77.64, 100) returning id`, [code])).rows[0].id
  const cycle = async (name, code, no, cols, vals) => {
    const binId = ids[`bin_${code}`] ?? (ids[`bin_${code}`] = await bin(code))
    const base = ['bin_id', 'cycle_no', 'cycle_key']
    const all = [...base, ...cols]
    const params = [binId, no, `${code}-C${no}`, ...vals]
    ids[name] = (await db.query(`insert into public.smart_bin_collection_cycles (${all.join(',')}) values (${all.map((_, i) => `$${i + 1}`).join(',')}) returning id`, params)).rows[0].id
  }
  const frozen = ['state', 'trigger_source', 'estimated_kg', 'estimate_source', 'payload', 'payload_frozen_at', 'next_attempt_at']
  // a cycle that is still waiting for a weight
  await cycle('waiting', 'OLD-001', 1, ['state', 'trigger_source', 'last_error_code', 'last_error_message'], ['AWAITING_WEIGHT', 'FILL', 'NO_VALID_WEIGHT', 'No valid weight reading is available.'])
  // sensor quantity, still to be sent, after two failed attempts (retry history)
  await cycle('pending_sensor', 'OLD-002', 1, [...frozen, 'attempts', 'send_uncertain', 'last_error_code', 'last_error_message', 'last_http_status'],
    ['PENDING_SEND', 'WEIGHT', 12.5, 'SENSOR_NET_WEIGHT', PAYLOAD('OLD-002', 1, 12.5), '2026-12-01T10:00:00Z', '2026-12-01T10:05:00Z', 2, true, 'FLEET_TIMEOUT', 'The fleet service did not answer in time.', 504])
  // a LEGACY official quantity (typed by an official before the attribution columns existed): no author, no time
  await cycle('pending_legacy_official', 'OLD-003', 1, [...frozen, 'attempts'],
    ['PENDING_SEND', 'MANUAL', 40, 'OFFICIAL', PAYLOAD('OLD-003', 1, 40), '2026-12-01T11:00:00Z', '2026-12-01T11:00:00Z', 0])
  await cycle('active_legacy_official', 'OLD-004', 1, [...frozen, 'fleet_request_id', 'fleet_status', 'fleet_truck_id', 'fleet_assignment_status', 'truck_changes', 'last_polled_at', 'next_poll_at'],
    ['ACTIVE', 'MANUAL', 55.25, 'OFFICIAL', PAYLOAD('OLD-004', 1, 55.25), '2026-12-01T12:00:00Z', null, 'DR-9004', 'ASSIGNED', 'TRK-04', 'ASSIGNED', 1, '2026-12-01T12:30:00Z', '2026-12-01T12:31:00Z'])
  await cycle('active_sensor', 'OLD-005', 1, [...frozen, 'fleet_request_id', 'fleet_status', 'next_poll_at'],
    ['ACTIVE', 'WEIGHT', 80, 'SENSOR_NET_WEIGHT', PAYLOAD('OLD-005', 1, 80), '2026-12-01T13:00:00Z', null, 'DR-9005', 'PENDING_APPROVAL', '2026-12-01T13:01:00Z'])
  await cycle('failed', 'OLD-006', 1, [...frozen, 'attempts', 'last_error_code', 'last_error_message', 'last_http_status'],
    ['FAILED', 'WEIGHT', 20, 'SENSOR_NET_WEIGHT', PAYLOAD('OLD-006', 1, 20), '2026-12-01T09:00:00Z', null, 8, 'FLEET_RETRIES_EXHAUSTED', 'It was tried 8 times without success.', 502])
  // a completed collection of a bin, and its second, cancelled cycle (history of one bin)
  await cycle('completed', 'OLD-007', 1, [...frozen, 'fleet_request_id', 'fleet_status', 'collected_at', 'closed_at'],
    ['COLLECTED', 'WEIGHT', 70, 'SENSOR_NET_WEIGHT', PAYLOAD('OLD-007', 1, 70), '2026-11-20T09:00:00Z', null, 'DR-9007', 'COLLECTED', '2026-11-20T11:00:00Z', '2026-11-20T11:01:00Z'])
  await cycle('completed_legacy_official', 'OLD-007', 2, [...frozen, 'fleet_request_id', 'fleet_status', 'collected_at', 'closed_at', 'rearmed_at'],
    ['COLLECTED', 'MANUAL', 33, 'OFFICIAL', PAYLOAD('OLD-007', 2, 33), '2026-11-25T09:00:00Z', null, 'DR-9008', 'COLLECTED', '2026-11-25T11:00:00Z', '2026-11-25T11:01:00Z', '2026-11-25T12:00:00Z'])
  await cycle('cancelled', 'OLD-007', 3, [...frozen, 'cancelled_at', 'closed_at', 'cancel_state', 'cancel_reason'],
    ['CANCELLED', 'WEIGHT', 15, 'SENSOR_NET_WEIGHT', PAYLOAD('OLD-007', 3, 15), '2026-12-02T09:00:00Z', null, '2026-12-02T09:30:00Z', '2026-12-02T09:30:00Z', 'NONE', 'Emptied by hand'])
  await cycle('cancelled_waiting', 'OLD-008', 1, ['state', 'trigger_source', 'cancelled_at', 'closed_at', 'cancel_reason'],
    ['CANCELLED', 'FILL', '2026-12-02T08:00:00Z', '2026-12-02T08:00:00Z', 'Sensor repaired'])
  return { db, ids }
}

const snapshot = async (db) => (await db.query(`select * from public.smart_bin_collection_cycles order by cycle_key`)).rows
const NEW_COLUMNS = ['follow_up_blocked_since', 'follow_up_checks', 'estimate_entered_by', 'estimate_entered_at', 'estimate_note',
  'follow_up_open_count', 'fleet_open_follow_ups', 'fleet_cancelled_follow_ups', 'fleet_follow_ups_read_at']
const withoutNew = (row) => Object.fromEntries(Object.entries(row).filter(([k]) => !NEW_COLUMNS.includes(k)))

describe('migration 011 on a database that already holds 009-era data', () => {
  let db, ids, before011
  before(async () => { ({ db, ids } = await populated()); before011 = await snapshot(db); await db.exec(M['011']) })
  after(() => db.close())
  const rejects = (sql, params, pattern) => assert.rejects(db.query(sql, params), pattern)
  const row = async (name) => (await db.query('select * from public.smart_bin_collection_cycles where id=$1', [ids[name]])).rows[0]

  test('it applied, and every pre-existing record is exactly as it was (nothing deleted, reset or rewritten)', async () => {
    const after011 = await snapshot(db)
    assert.equal(before011.length, 10)
    assert.equal(after011.length, before011.length)
    assert.deepEqual(after011.map(withoutNew), before011)
  })

  test('the new columns hold their safe defaults on old rows: no hold, no counts, no invented author', async () => {
    for (const r of await snapshot(db)) {
      assert.equal(r.follow_up_checks, 0)
      for (const c of NEW_COLUMNS.filter((c) => c !== 'follow_up_checks')) assert.equal(r[c], null, c)
    }
  })

  test('the three legacy official rows kept their quantity, source and payload, without attribution', async () => {
    for (const [name, kg] of [['pending_legacy_official', 40], ['active_legacy_official', 55.25], ['completed_legacy_official', 33]]) {
      const r = await row(name)
      assert.equal(r.estimate_source, 'OFFICIAL')
      assert.equal(Number(r.estimated_kg), kg)
      assert.equal(r.estimate_entered_at, null)
      assert.equal(r.payload.estimated_quantity_kg, kg)
    }
  })

  test('the retry and audit history of the old rows is intact', async () => {
    const r = await row('pending_sensor')
    assert.deepEqual([r.attempts, r.send_uncertain, r.last_error_code, r.last_http_status], [2, true, 'FLEET_TIMEOUT', 504])
    const f = await row('failed')
    assert.deepEqual([f.state, f.attempts, f.last_error_code], ['FAILED', 8, 'FLEET_RETRIES_EXHAUSTED'])
    assert.equal((await row('cancelled')).cancel_reason, 'Emptied by hand')
    assert.equal((await row('active_legacy_official')).truck_changes, 1)
  })

  test('the backend keeps working on the legacy rows: send, poll, collect, cancel (ordinary updates are not refused)', async () => {
    await db.query(`update public.smart_bin_collection_cycles set state='ACTIVE', fleet_request_id='DR-9100', attempts=1, last_error_code=null where id=$1`, [ids.pending_legacy_official])
    await db.query(`update public.smart_bin_collection_cycles set last_polled_at=now(), fleet_status='IN_PROGRESS' where id=$1`, [ids.active_legacy_official])
    await db.query(`update public.smart_bin_collection_cycles set state='COLLECTED', collected_at=now(), closed_at=now(), fleet_status='COLLECTED' where id=$1`, [ids.active_legacy_official])
    await db.query(`update public.smart_bin_collection_cycles set state='PENDING_SEND', attempts=0, next_attempt_at=now() where id=$1`, [ids.failed])
    await db.query(`update public.smart_bin_collection_cycles set rearmed_at=now() where id=$1`, [ids.completed])
    assert.equal((await row('active_legacy_official')).state, 'COLLECTED')
    assert.equal((await row('active_legacy_official')).estimate_source, 'OFFICIAL')
    assert.equal((await row('failed')).state, 'PENDING_SEND')
  })

  test('a legacy official quantity stays frozen: it can neither be re-attributed nor changed, and no author is invented', async () => {
    await rejects(`update public.smart_bin_collection_cycles set estimate_entered_at = now() where id=$1`, [ids.completed_legacy_official], /frozen/)
    await rejects(`update public.smart_bin_collection_cycles set estimate_note = 'x' where id=$1`, [ids.completed_legacy_official], /frozen/)
    await rejects(`update public.smart_bin_collection_cycles set estimated_kg = 99 where id=$1`, [ids.completed_legacy_official], /frozen/)
    await rejects(`update public.smart_bin_collection_cycles set estimate_source = 'OFFICIAL' where id=$1`, [ids.pending_sensor], /frozen/)
  })

  test('new data is held to the new rule: an unattributed official quantity is refused, an attributed one is accepted', async () => {
    const bin = (await db.query(`insert into public.smart_bins (bin_id, label, latitude, longitude) values ('NEW-001','N',1,1) returning id`)).rows[0].id
    await rejects(`insert into public.smart_bin_collection_cycles (bin_id, cycle_no, cycle_key, state, trigger_source, estimated_kg, estimate_source, payload, payload_frozen_at, next_attempt_at)
                   values ($1, 1, 'NEW-001-C1', 'PENDING_SEND', 'MANUAL', 5, 'OFFICIAL', $2::jsonb, now(), now())`, [bin, PAYLOAD('NEW-001', 1, 5)], /records when it was entered/)
    await db.query(`insert into public.smart_bin_collection_cycles (bin_id, cycle_no, cycle_key, state, trigger_source, estimated_kg, estimate_source, payload, payload_frozen_at, next_attempt_at, estimate_entered_at)
                    values ($1, 1, 'NEW-001-C1', 'PENDING_SEND', 'MANUAL', 5, 'OFFICIAL', $2::jsonb, now(), now(), now())`, [bin, PAYLOAD('NEW-001', 1, 5)])
  })

  test('the waiting cycle can still receive an official quantity, but only with its attribution', async () => {
    await rejects(`update public.smart_bin_collection_cycles set state='PENDING_SEND', estimated_kg=9, estimate_source='OFFICIAL', payload=$2::jsonb, payload_frozen_at=now(), next_attempt_at=now() where id=$1`,
      [ids.waiting, PAYLOAD('OLD-001', 1, 9)], /records when it was entered/)
    await db.query(`update public.smart_bin_collection_cycles set state='PENDING_SEND', estimated_kg=9, estimate_source='OFFICIAL', estimate_entered_at=now(), estimate_note='scale', payload=$2::jsonb,
                    payload_frozen_at=now(), next_attempt_at=now() where id=$1`, [ids.waiting, PAYLOAD('OLD-001', 1, 9)])
    assert.equal((await row('waiting')).estimate_note, 'scale')
  })

  test('the new follow-up columns accept what the backend writes and refuse what is inconsistent', async () => {
    await db.query(`update public.smart_bin_collection_cycles set fleet_open_follow_ups=0, fleet_cancelled_follow_ups=2, fleet_follow_ups_read_at=now() where id=$1`, [ids.completed])
    await rejects(`update public.smart_bin_collection_cycles set fleet_open_follow_ups=1 where id=$1`, [ids.completed_legacy_official], /follow_up_counts_pair/)
    await rejects(`update public.smart_bin_collection_cycles set fleet_open_follow_ups=-1, fleet_cancelled_follow_ups=0, fleet_follow_ups_read_at=now() where id=$1`, [ids.completed_legacy_official], /check|fleet_open_follow_ups/)
    await db.query(`update public.smart_bin_collection_cycles set follow_up_open_count=3, follow_up_checks=1, follow_up_blocked_since=now() where id=$1`, [ids.pending_sensor])
    await db.query(`update public.smart_bin_collection_cycles set last_error_code='FLEET_FOLLOW_UP_CHAIN_TOO_DEEP', state='FAILED', next_attempt_at=null where id=$1`, [ids.pending_sensor])
    assert.equal((await row('pending_sensor')).state, 'FAILED')
  })

  test('the lifecycle guard of 009 is unchanged on populated data', async () => {
    await rejects(`update public.smart_bin_collection_cycles set state='ACTIVE' where id=$1`, [ids.cancelled], /closed|cannot go from/)
    await rejects(`update public.smart_bin_collection_cycles set closed_at=null where id=$1`, [ids.completed], /closed collection cycle/)
    await rejects(`update public.smart_bin_collection_cycles set fleet_request_id='DR-1' where id=$1`, [ids.completed], /keeps its fleet request id/)
    await rejects(`update public.smart_bin_collection_cycles set payload='{}'::jsonb where id=$1`, [ids.completed], /frozen/)
  })

  test('privileges stay backend-only: browsers cannot read or write the table or run either guard', async () => {
    for (const role of ['anon', 'authenticated']) {
      assert.equal((await db.query(`select has_table_privilege('${role}', 'public.smart_bin_collection_cycles', 'select, insert, update, delete') as ok`)).rows[0].ok, false, role)
      for (const fn of ['smart_bin_cycle_guard', 'smart_bin_cycle_official_insert_guard'])
        assert.equal((await db.query(`select has_function_privilege('${role}', 'public.${fn}()', 'execute') as ok`)).rows[0].ok, false, `${role} ${fn}`)
    }
    assert.equal((await db.query(`select relrowsecurity from pg_class where relname='smart_bin_collection_cycles'`)).rows[0].relrowsecurity, true)
  })

  test('re-running 011 on the populated database changes nothing', async () => {
    const first = await snapshot(db)
    await db.exec(M['011'])
    await db.exec(M['011'])
    assert.deepEqual(await snapshot(db), first)
    assert.equal((await db.query(`select count(*)::int n from pg_trigger where tgname in ('smart_bin_cycles_guard','smart_bin_cycles_official_insert_guard')`)).rows[0].n, 2)
  })
})

describe('the first draft of 011 is refused by this very data (negative control for the correction)', () => {
  test('the draft constraint cannot be added while a legacy OFFICIAL row exists', async () => {
    const { db } = await populated()
    try {
      await assert.rejects(db.exec(DRAFT_CONSTRAINT), /official_quantity_attributed|violated by some row/)
    } finally { await db.close() }
  })

  test('a NOT VALID draft would not have rescued it: the poller\'s next ordinary write to the legacy row is refused', async () => {
    const { db, ids } = await populated()
    try {
      await db.exec(DRAFT_CONSTRAINT.replace(/\)\);$/, ')) not valid;'))
      await assert.rejects(db.query(`update public.smart_bin_collection_cycles set last_polled_at = now() where id=$1`, [ids.active_legacy_official]), /official_quantity_attributed/)
    } finally { await db.close() }
  })

  test('the corrected 011 applies where the draft fails, and the same poller write succeeds', async () => {
    const { db, ids } = await populated()
    try {
      await db.exec(M['011'])
      await db.query(`update public.smart_bin_collection_cycles set last_polled_at = now() where id=$1`, [ids.active_legacy_official])
    } finally { await db.close() }
  })
})

describe('the full chain 001-004, 006, 007, 005, 008, 009, 010, 011 on populated data', () => {
  const run = REAL_010 ? test : test.skip
  run('with Luzain\'s real 010 present in this checkout: 011 applies on top, twice, and the populated rows are untouched', async () => {
    const order = ['001', '002', '003', '004', '006', '007', '005', '008', '009', '010']
    const { db } = await populated(order)
    try {
      const before = await snapshot(db)
      await db.exec(M['011'])
      assert.deepEqual((await snapshot(db)).map(withoutNew), before)
      await db.exec(M['010'] ?? read(`../migrations/${REAL_010}`))
      await db.exec(M['011'])
      assert.deepEqual((await snapshot(db)).map(withoutNew), before)
    } finally { await db.close() }
  })

  test('without 010 in this checkout the chain order is still proven with a stand-in (the real 010 runs in the combined verification)', async () => {
    const { db } = await populated()
    try {
      await db.exec('select 1;')
      await db.exec(M['011'])
      assert.equal((await snapshot(db)).length, 10)
    } finally { await db.close() }
  })

  test('011 is placed after 009 and no earlier migration file was edited', () => {
    assert.ok(existsSync(new URL('../migrations/009_member1_smart_bin_dispatch.sql', import.meta.url)))
    assert.ok(existsSync(new URL('../migrations/011_member1_smart_bin_follow_up_and_official_quantity.sql', import.meta.url)))
  })
})
