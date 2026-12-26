// Member 1: migration 011 against a REAL PostgreSQL that ALREADY holds 009-era data. Opt-in, local, throwaway (never Supabase).
//   cd supabase/tests/realpg && npm install && node check_011_populated.mjs
// The PGlite twin of this file is supabase/tests/smart_bin_011_existing_data.test.mjs; this one adds what only a real server shows: real roles
// (SET ROLE anon / authenticated are refused), real constraint validation on existing rows, and a real re-execution.
// SAFETY: starts its own server in a temporary folder on 127.0.0.1 (REALPG_PORT, default 54331), never reads SUPABASE_* settings, stops it at the end.
import EmbeddedPostgres from 'embedded-postgres'
import pg from 'pg'
import assert from 'node:assert/strict'
import { existsSync, mkdtempSync, readFileSync, rmSync } from 'node:fs'
import { randomBytes } from 'node:crypto'
import { tmpdir } from 'node:os'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const repo = resolve(here, '..', '..', '..')
const PORT = Number(process.env.REALPG_PORT || 54331)
const migration = (name) => readFileSync(join(repo, 'supabase', 'migrations', `${name}.sql`), 'utf8')
const STUB = readFileSync(join(here, '..', 'supabase_stub.sql'), 'utf8')
const BEFORE_011 = ['001_member3_citizen_portal', '002_member2_fleet_dispatch', '003_member2_fleet_operations', '004_member2_dispatch_engine', '006_member2_cancel_guard',
  '007_member2_quote_guard_and_callback_recovery', '005_member3_dispatch_sync', '008_member1_smart_bins', '009_member1_smart_bin_dispatch']
const M010 = '010_member2_smart_bin_request_identity'
const M011 = '011_member1_smart_bin_follow_up_and_official_quantity'
const HAS_010 = existsSync(join(repo, 'supabase', 'migrations', `${M010}.sql`))
const DRAFT = `alter table public.smart_bin_collection_cycles add column if not exists estimate_entered_by uuid, add column if not exists estimate_entered_at timestamptz, add column if not exists estimate_note text;
  alter table public.smart_bin_collection_cycles add constraint smart_bin_cycles_official_quantity_attributed check (
    coalesce(estimate_source = 'OFFICIAL', false) = (estimate_entered_at is not null)
    and (estimate_entered_by is null or coalesce(estimate_source = 'OFFICIAL', false)) and (estimate_note is null or coalesce(estimate_source = 'OFFICIAL', false)));`
const payload = (bin, n, kg) => JSON.stringify({ source: 'SMART_BIN', source_id: bin, reference: `${bin}-C${n}`, category: 'OVERFLOWING_BIN', priority: 'HIGH', estimated_quantity_kg: kg })

const dataDir = mkdtempSync(join(tmpdir(), 'ecotrack-011-'))
const password = randomBytes(12).toString('hex')
const server = new EmbeddedPostgres({ databaseDir: join(dataDir, 'pgdata'), user: 'ecotrack_test', password, port: PORT, persistent: false, onLog: () => {}, onError: () => {} })
let started = false
const results = []
const check = async (label, fn) => { await fn(); results.push(label); console.log('PASS', label) }
const connect = async (database) => { const c = new pg.Client({ host: '127.0.0.1', port: PORT, user: 'ecotrack_test', password, database }); await c.connect(); return c }
const rejects = async (c, sql, params, pattern) => {
  await c.query('begin')
  try { await c.query(sql, params) } catch (e) { await c.query('rollback'); assert.match(e.message, pattern, e.message); return }
  await c.query('rollback'); assert.fail(`was accepted: ${sql.slice(0, 90)}`)
}

// Unexpected success and unrelated SQL errors must escape as failures, never accepted by message text.
async function requirePermissionDenied(c, sql, params = []) {
  await assert.rejects(() => c.query(sql, params), (error) => {
    assert.equal(error.code, '42501', `expected permission denial, received ${error.code}`)
    return true
  })
}

async function populated(database, first) {
  const admin = await connect('postgres')
  await admin.query(`create database ${database}`)
  await admin.end()
  const c = await connect(database)
  await c.query(first ? STUB : STUB.replace(/^create role .*$/gim, ''))
  await c.query('alter default privileges in schema public grant all on tables to anon, authenticated, service_role')   // Supabase's automatic grants, the worst case
  for (const name of BEFORE_011) await c.query(migration(name))
  const ids = {}
  const bin = async (code) => (await c.query(`insert into public.smart_bins (bin_id, label, latitude, longitude, capacity_kg) values ($1, 'Bin', 12.97, 77.64, 100) returning id`, [code])).rows[0].id
  const cycle = async (name, code, no, cols, vals) => {
    ids[`bin_${code}`] ??= await bin(code)
    const all = ['bin_id', 'cycle_no', 'cycle_key', ...cols]
    ids[name] = (await c.query(`insert into public.smart_bin_collection_cycles (${all.join(',')}) values (${all.map((_, i) => `$${i + 1}`).join(',')}) returning id`, [ids[`bin_${code}`], no, `${code}-C${no}`, ...vals])).rows[0].id
  }
  const frozen = ['state', 'trigger_source', 'estimated_kg', 'estimate_source', 'payload', 'payload_frozen_at', 'next_attempt_at']
  await cycle('waiting', 'OLD-001', 1, ['state', 'trigger_source', 'last_error_code'], ['AWAITING_WEIGHT', 'FILL', 'NO_VALID_WEIGHT'])
  await cycle('pending_sensor', 'OLD-002', 1, [...frozen, 'attempts', 'send_uncertain', 'last_error_code', 'last_http_status'], ['PENDING_SEND', 'WEIGHT', 12.5, 'SENSOR_NET_WEIGHT', payload('OLD-002', 1, 12.5), '2026-12-01T10:00:00Z', '2026-12-01T10:05:00Z', 2, true, 'FLEET_TIMEOUT', 504])
  await cycle('pending_legacy_official', 'OLD-003', 1, [...frozen, 'attempts'], ['PENDING_SEND', 'MANUAL', 40, 'OFFICIAL', payload('OLD-003', 1, 40), '2026-12-01T11:00:00Z', '2026-12-01T11:00:00Z', 0])
  await cycle('active_legacy_official', 'OLD-004', 1, [...frozen, 'fleet_request_id', 'fleet_status', 'next_poll_at'], ['ACTIVE', 'MANUAL', 55.25, 'OFFICIAL', payload('OLD-004', 1, 55.25), '2026-12-01T12:00:00Z', null, 'DR-9004', 'ASSIGNED', '2026-12-01T12:31:00Z'])
  await cycle('failed', 'OLD-006', 1, [...frozen, 'attempts', 'last_error_code'], ['FAILED', 'WEIGHT', 20, 'SENSOR_NET_WEIGHT', payload('OLD-006', 1, 20), '2026-12-01T09:00:00Z', null, 8, 'FLEET_RETRIES_EXHAUSTED'])
  await cycle('completed', 'OLD-007', 1, [...frozen, 'fleet_request_id', 'fleet_status', 'collected_at', 'closed_at'], ['COLLECTED', 'WEIGHT', 70, 'SENSOR_NET_WEIGHT', payload('OLD-007', 1, 70), '2026-11-20T09:00:00Z', null, 'DR-9007', 'COLLECTED', '2026-11-20T11:00:00Z', '2026-11-20T11:01:00Z'])
  await cycle('completed_legacy_official', 'OLD-007', 2, [...frozen, 'fleet_request_id', 'fleet_status', 'collected_at', 'closed_at'], ['COLLECTED', 'MANUAL', 33, 'OFFICIAL', payload('OLD-007', 2, 33), '2026-11-25T09:00:00Z', null, 'DR-9008', 'COLLECTED', '2026-11-25T11:00:00Z', '2026-11-25T11:01:00Z'])
  await cycle('cancelled', 'OLD-007', 3, [...frozen, 'cancelled_at', 'closed_at', 'cancel_state', 'cancel_reason'], ['CANCELLED', 'WEIGHT', 15, 'SENSOR_NET_WEIGHT', payload('OLD-007', 3, 15), '2026-12-02T09:00:00Z', null, '2026-12-02T09:30:00Z', '2026-12-02T09:30:00Z', 'NONE', 'Emptied by hand'])
  return { c, ids }
}
const snapshot = async (c) => (await c.query('select * from public.smart_bin_collection_cycles order by cycle_key')).rows
const NEW = ['follow_up_blocked_since', 'follow_up_checks', 'estimate_entered_by', 'estimate_entered_at', 'estimate_note', 'follow_up_open_count', 'fleet_open_follow_ups', 'fleet_cancelled_follow_ups', 'fleet_follow_ups_read_at']
const strip = (r) => Object.fromEntries(Object.entries(r).filter(([k]) => !NEW.includes(k)))

let code = 1
try {
  await server.initialise(); await server.start(); started = true
  const probe = await connect('postgres')
  console.log('server:', (await probe.query('select version()')).rows[0].version.split(',')[0], HAS_010 ? '(010 present)' : '(NO 010 in this checkout)')
  await probe.end()

  // ---- A: the corrected 011 on a populated database, in the planned order (010 then 011)
  const { c, ids } = await populated('populated_a', true)
  const before = await snapshot(c)
  assert.equal(before.length, 8)
  if (HAS_010) await c.query(migration(M010))
  const afterTen = await snapshot(c)
  assert.deepEqual(afterTen, before, '010 changed a populated cycle row')
  await c.query(migration(M011))
  const row = async (name) => (await c.query('select * from public.smart_bin_collection_cycles where id=$1', [ids[name]])).rows[0]

  await check('011 applies on top of populated data; no row deleted, reset or rewritten', async () => {
    const after = await snapshot(c)
    assert.equal(after.length, before.length)
    assert.deepEqual(after.map(strip), before)
    for (const r of after) { assert.equal(r.follow_up_checks, 0); for (const k of NEW.filter((k) => k !== 'follow_up_checks')) assert.equal(r[k], null, k) }
  })
  await check('the legacy OFFICIAL rows keep quantity, source and payload, with no invented author', async () => {
    for (const [n, kg] of [['pending_legacy_official', 40], ['active_legacy_official', 55.25], ['completed_legacy_official', 33]]) {
      const r = await row(n); assert.equal(r.estimate_source, 'OFFICIAL'); assert.equal(Number(r.estimated_kg), kg); assert.equal(r.estimate_entered_at, null); assert.equal(r.payload.estimated_quantity_kg, kg)
    }
  })
  await check('the poller keeps writing to legacy rows (the draft constraint would have refused this)', async () => {
    await c.query(`update public.smart_bin_collection_cycles set last_polled_at=now(), fleet_status='IN_PROGRESS' where id=$1`, [ids.active_legacy_official])
    await c.query(`update public.smart_bin_collection_cycles set state='COLLECTED', collected_at=now(), closed_at=now(), fleet_status='COLLECTED', fleet_open_follow_ups=0, fleet_cancelled_follow_ups=1, fleet_follow_ups_read_at=now() where id=$1`, [ids.active_legacy_official])
    await c.query(`update public.smart_bin_collection_cycles set state='ACTIVE', fleet_request_id='DR-9100', attempts=1 where id=$1`, [ids.pending_legacy_official])
    await c.query(`update public.smart_bin_collection_cycles set state='PENDING_SEND', attempts=0, next_attempt_at=now(), follow_up_open_count=2, follow_up_checks=1, follow_up_blocked_since=now() where id=$1`, [ids.failed])
    assert.equal((await row('active_legacy_official')).state, 'COLLECTED')
  })
  await check('a legacy official quantity stays frozen; new official quantities need their attribution; counts are kept consistent', async () => {
    await rejects(c, `update public.smart_bin_collection_cycles set estimate_entered_at=now() where id=$1`, [ids.completed_legacy_official], /frozen/)
    await rejects(c, `update public.smart_bin_collection_cycles set estimated_kg=99 where id=$1`, [ids.completed_legacy_official], /frozen/)
    await rejects(c, `update public.smart_bin_collection_cycles set estimate_source='OFFICIAL' where id=$1`, [ids.pending_sensor], /frozen/)
    await rejects(c, `update public.smart_bin_collection_cycles set state='PENDING_SEND', estimated_kg=9, estimate_source='OFFICIAL', payload=$2::jsonb, payload_frozen_at=now(), next_attempt_at=now() where id=$1`, [ids.waiting, payload('OLD-001', 1, 9)], /records when it was entered/)
    await c.query(`update public.smart_bin_collection_cycles set state='PENDING_SEND', estimated_kg=9, estimate_source='OFFICIAL', estimate_entered_at=now(), payload=$2::jsonb, payload_frozen_at=now(), next_attempt_at=now() where id=$1`, [ids.waiting, payload('OLD-001', 1, 9)])
    await rejects(c, `update public.smart_bin_collection_cycles set fleet_open_follow_ups=1 where id=$1`, [ids.completed], /follow_up_counts_pair/)
    await rejects(c, `update public.smart_bin_collection_cycles set fleet_open_follow_ups=-1, fleet_cancelled_follow_ups=0, fleet_follow_ups_read_at=now() where id=$1`, [ids.completed], /check|fleet_open_follow_ups/)
  })
  await check('the 009 lifecycle guard is unchanged on populated data', async () => {
    await rejects(c, `update public.smart_bin_collection_cycles set state='ACTIVE' where id=$1`, [ids.cancelled], /closed|cannot go from/)
    await rejects(c, `update public.smart_bin_collection_cycles set closed_at=null where id=$1`, [ids.completed], /closed collection cycle/)
    await rejects(c, `update public.smart_bin_collection_cycles set payload='{}'::jsonb where id=$1`, [ids.completed], /frozen/)
  })
  await check('restricted roles: exact 42501, protected rows unchanged; service_role SELECT and UPDATE work', async () => {
    const before = await snapshot(c)
    const target = ids.active_legacy_official
    const update = `update public.smart_bin_collection_cycles set last_polled_at='2099-01-01T00:00:00Z' where id=$1 returning id`
    for (const role of ['anon', 'authenticated']) {
      await c.query('begin')
      let failure
      try {
        await c.query(`set local role ${role}`)
        assert.equal((await c.query('select current_user AS role')).rows[0].role, role)
        await c.query('savepoint denied_select')
        await requirePermissionDenied(c, 'select count(*) from public.smart_bin_collection_cycles')
        await c.query('rollback to savepoint denied_select')
        await requirePermissionDenied(c, update, [target])
      } catch (error) { failure = error } finally { await c.query('rollback') }
      assert.deepEqual(await snapshot(c), before)
      if (failure) throw failure
      for (const fn of ['smart_bin_cycle_guard', 'smart_bin_cycle_official_insert_guard'])
        assert.equal((await c.query(`select has_function_privilege('${role}', 'public.${fn}()', 'execute') ok`)).rows[0].ok, false)
    }
    await c.query('begin')
    try {
      await c.query('set local role service_role')
      assert.equal((await c.query('select current_user AS role')).rows[0].role, 'service_role')
      assert.ok((await c.query('select count(*)::int n from public.smart_bin_collection_cycles')).rows[0].n >= 8)
      const changed = await c.query(update, [target])
      assert.equal(changed.rowCount, 1)
      assert.equal(changed.rows[0].id, target)
    } finally { await c.query('rollback') }
    assert.deepEqual(await snapshot(c), before)
  })
  await check('NEGATIVE CONTROL: intentionally permitted restricted-role UPDATE is detected, then rolled back', async () => {
    const before = await snapshot(c)
    await c.query('begin')
    try {
      await c.query('grant select, update on public.smart_bin_collection_cycles to anon')
      // Test-only fault injection: make the granted UPDATE reach the actual protected row.
      await c.query('alter table public.smart_bin_collection_cycles disable row level security')
      await c.query('set local role anon')
      assert.equal((await c.query('select current_user AS role')).rows[0].role, 'anon')
      await assert.rejects(() => requirePermissionDenied(c,
        `update public.smart_bin_collection_cycles set last_polled_at='2099-01-01T00:00:00Z' where id=$1 returning id`, [ids.active_legacy_official]),
        (error) => error.code === 'ERR_ASSERTION' && /Missing expected rejection/.test(error.message))
      assert.equal(new Date((await c.query('select last_polled_at from public.smart_bin_collection_cycles where id=$1', [ids.active_legacy_official])).rows[0].last_polled_at).getUTCFullYear(), 2099)
    } finally { await c.query('rollback') }
    assert.deepEqual(await snapshot(c), before)
  })
  await check('NEGATIVE CONTROL: unrelated division-by-zero SQLSTATE 22012 cannot pass as 42501', async () => {
    const before = await snapshot(c)
    await c.query('begin')
    try {
      await c.query('set local role authenticated')
      await assert.rejects(() => requirePermissionDenied(c, 'select 1/0'),
        (error) => error.code === 'ERR_ASSERTION' && error.actual === '22012' && error.expected === '42501')
    } finally { await c.query('rollback') }
    assert.deepEqual(await snapshot(c), before)
  })
  await check('re-executing 011 twice changes nothing and leaves one of each trigger', async () => {
    const first = await snapshot(c)
    await c.query(migration(M011)); await c.query(migration(M011))
    assert.deepEqual(await snapshot(c), first)
    assert.equal((await c.query(`select count(*)::int n from pg_trigger where tgname in ('smart_bin_cycles_guard','smart_bin_cycles_official_insert_guard') and not tgisinternal`)).rows[0].n, 2)
  })
  if (HAS_010) await check('re-executing 010 after 011 (the chain applied twice) still leaves the populated rows untouched', async () => {
    const first = await snapshot(c)
    await c.query(migration(M010)); await c.query(migration(M011))
    assert.deepEqual(await snapshot(c), first)
  })
  await c.end()

  // ---- B: negative control on a real server: the first draft of 011 is refused by the same data
  const b = await populated('populated_b', false)
  await check('NEGATIVE CONTROL: the draft constraint cannot be added to the populated database (real server)', async () => {
    await assert.rejects(b.c.query(DRAFT), /official_quantity_attributed|violated by some row/)
  })
  await b.c.end()
  const d = await populated('populated_d', false)
  await check('NEGATIVE CONTROL: a NOT VALID draft would have refused the poller\'s next ordinary write to a legacy row', async () => {
    await d.c.query(DRAFT.replace(/\)\);$/, ')) not valid;'))
    await assert.rejects(d.c.query(`update public.smart_bin_collection_cycles set last_polled_at=now() where id=$1`, [d.ids.active_legacy_official]), /official_quantity_attributed/)
  })
  await d.c.end()
  console.log(`\nRESULT: ${results.length} real-PostgreSQL checks passed (010 ${HAS_010 ? 'applied' : 'absent'}); the corrected 011 is compatible with existing data`)
  code = 0
} catch (error) {
  console.error('FAILED:', error.message)
} finally {
  if (started) { try { await server.stop() } catch (e) { console.error('stopping the test server:', e.message) } }
  try { rmSync(dataDir, { recursive: true, force: true }) } catch { /* temp folder */ }
}
process.exitCode = code
