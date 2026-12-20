// Member 1: migration 008 (smart bins, devices, readings, alerts) on a throwaway Postgres (PGlite).
// Proves the constraints, the "one open alert" and "retried reading" unique indexes, the backend-only privileges, re-running,
// and that 008 works in EVERY position of the chain (it depends only on 001), including Luzain's planned order 006 -> 007 -> 005
// (007 does not exist yet: this checks 008 around 006 and 005, and the file name sorts after 007).
import { PGlite } from '@electric-sql/pglite'
import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import { after, before, describe, test } from 'node:test'

const read = (file) => readFileSync(new URL(file, import.meta.url), 'utf8')
const stub = read('./supabase_stub.sql')
const M = Object.fromEntries(['001_member3_citizen_portal', '002_member2_fleet_dispatch', '003_member2_fleet_operations', '004_member2_dispatch_engine',
  '005_member3_dispatch_sync', '006_member2_cancel_guard', '007_member2_quote_guard_and_callback_recovery', '008_member1_smart_bins'].map((n) => [n.slice(0, 3), read(`../migrations/${n}.sql`)]))
const AUTO_GRANTS = `alter default privileges in schema public grant all on tables to anon, authenticated, service_role;`

const fresh = async (setup, order) => {
  const db = new PGlite()
  await db.exec(stub)
  if (setup) await db.exec(setup)
  for (const k of order) await db.exec(M[k])
  return db
}
const BIN = (id = 'IND-001', extra = '') => `insert into public.smart_bins (bin_id, label, latitude, longitude ${extra ? ', ' + extra.split('=')[0] : ''}) values ('${id}', 'Bin', 12.97, 77.64 ${extra ? ', ' + extra.split('=')[1] : ''}) returning id`

for (const [label, setup] of [['with automatic grants', AUTO_GRANTS], ['without automatic grants', '']]) {
  describe(`migration 008 ${label}`, () => {
    let db
    let bin
    const q = async (sql, params) => (await db.query(sql, params)).rows
    const rejects = (sql, params, pattern) => assert.rejects(db.query(sql, params), pattern)

    before(async () => {
      db = await fresh(setup, ['001', '008'])
      bin = (await q(BIN()))[0].id
    })
    after(() => db.close())

    test('the registry defaults are the agreed thresholds and interval', async () => {
      const row = (await q('select * from public.smart_bins where id = $1', [bin]))[0]
      assert.deepEqual([row.warning_percent, row.critical_percent, row.clear_percent, row.report_interval_seconds, row.offline_after_seconds, row.is_active],
        [75, 90, 70, 30, 90, true])
      assert.equal(row.level_state, null)
      assert.equal(row.weight_alarm, false)
    })

    for (const [name, id] of [['too short', 'AB'], ['lower case', 'ind-001'], ['spaces', 'IND 001'], ['leading hyphen', '-IND-001'], ['too long', 'A'.repeat(41)]]) {
      test(`rejects a bin id that is ${name}`, () => rejects(BIN(id), [], /smart_bins_bin_id_check|violates check/))
    }
    test('bin ids are unique', () => rejects(BIN(), [], /unique|duplicate/))
    test('rejects impossible coordinates and capacities', async () => {
      await rejects(`insert into public.smart_bins (bin_id,label,latitude,longitude) values ('IND-100','x',91,0)`, [], /check/)
      await rejects(`insert into public.smart_bins (bin_id,label,latitude,longitude) values ('IND-101','x',0,181)`, [], /check/)
      await rejects(BIN('IND-102', 'capacity_kg=0'), [], /check/)
      await rejects(BIN('IND-103', 'rated_kg=-5'), [], /check/)
    })
    test('rejects inconsistent thresholds, distances and offline window', async () => {
      await rejects(`insert into public.smart_bins (bin_id,label,latitude,longitude,warning_percent,critical_percent) values ('IND-110','x',0,0,95,90)`, [], /smart_bins_thresholds/)
      await rejects(`insert into public.smart_bins (bin_id,label,latitude,longitude,clear_percent) values ('IND-111','x',0,0,80)`, [], /smart_bins_thresholds/)
      await rejects(`insert into public.smart_bins (bin_id,label,latitude,longitude,empty_distance_cm,full_distance_cm) values ('IND-112','x',0,0,10,30)`, [], /smart_bins_distances/)
      await rejects(`insert into public.smart_bins (bin_id,label,latitude,longitude,report_interval_seconds,offline_after_seconds) values ('IND-113','x',0,0,300,100)`, [], /smart_bins_offline_window/)
    })

    test('a device stores a 64-hex hash only, unique, with a status that matches revoked_at', async () => {
      const hash = 'a'.repeat(64)
      await q(`insert into public.smart_bin_devices (bin_id, key_prefix, key_hash) values ($1, 'bdk_abcd', $2)`, [bin, hash])
      await rejects(`insert into public.smart_bin_devices (bin_id, key_prefix, key_hash) values ($1, 'bdk_efgh', $2)`, [bin, hash], /unique|duplicate/)
      await rejects(`insert into public.smart_bin_devices (bin_id, key_prefix, key_hash) values ($1, 'bdk_x1', 'not-a-hash')`, [bin], /check/)
      await rejects(`insert into public.smart_bin_devices (bin_id, key_prefix, key_hash, status) values ($1, 'bdk_x2', $2, 'REVOKED')`, [bin, 'b'.repeat(64)], /smart_bin_devices_revoked/)
      await q(`update public.smart_bin_devices set status='REVOKED', revoked_at=now() where key_hash=$1`, [hash])
    })

    test('readings: validated ranges, at least one measurement, and a retried device timestamp is a duplicate', async () => {
      const ok = `insert into public.smart_bin_readings (bin_id, fill_level_percent, weight_kg, distance_cm, measured_at) values ($1, 40, 1.2, 30, '2026-12-20T10:00:00Z')`
      await q(ok, [bin])
      await rejects(ok, [bin], /unique|duplicate/)
      await q(`insert into public.smart_bin_readings (bin_id, fill_level_percent) values ($1, 10)`, [bin])
      await q(`insert into public.smart_bin_readings (bin_id, fill_level_percent) values ($1, 10)`, [bin])           // no device time: never a duplicate
      await rejects(`insert into public.smart_bin_readings (bin_id, fill_level_percent) values ($1, 101)`, [bin], /check/)
      await rejects(`insert into public.smart_bin_readings (bin_id, weight_kg) values ($1, -1)`, [bin], /check/)
      await rejects(`insert into public.smart_bin_readings (bin_id, distance_cm) values ($1, 1)`, [bin], /check/)
      await rejects(`insert into public.smart_bin_readings (bin_id, device_id) values ($1, null)`, [bin], /smart_bin_readings_has_data/)
      assert.equal((await q('select count(*)::int as n from public.smart_bin_readings'))[0].n, 3)
    })

    test('alerts: at most one OPEN alert per bin and type, and a resolved one does not block the next', async () => {
      const open = `insert into public.smart_bin_alerts (bin_id, alert_type, severity, message) values ($1, 'FILL_CRITICAL', 'CRITICAL', 'full')`
      await q(open, [bin])
      await rejects(open, [bin], /smart_bin_alerts_one_open|unique|duplicate/)
      await q(`insert into public.smart_bin_alerts (bin_id, alert_type, severity, message) values ($1, 'OFFLINE', 'WARNING', 'silent')`, [bin])
      await q(`update public.smart_bin_alerts set status='RESOLVED', resolved_at=now(), resolution='MANUAL' where alert_type='FILL_CRITICAL'`)
      await q(open, [bin])
      assert.equal((await q(`select count(*)::int as n from public.smart_bin_alerts where status='OPEN'`))[0].n, 2)
    })

    test('alert rows must be consistent: type, severity, and resolved fields together', async () => {
      await rejects(`insert into public.smart_bin_alerts (bin_id, alert_type, severity, message) values ($1, 'BOGUS', 'INFO', 'x')`, [bin], /check/)
      await rejects(`insert into public.smart_bin_alerts (bin_id, alert_type, severity, message) values ($1, 'OFFLINE', 'LOUD', 'x')`, [bin], /check/)
      await rejects(`insert into public.smart_bin_alerts (bin_id, alert_type, severity, message, status) values ($1, 'FILL_WARNING', 'WARNING', 'x', 'RESOLVED')`, [bin], /smart_bin_alerts_resolution/)
      await rejects(`insert into public.smart_bin_alerts (bin_id, alert_type, severity, message, resolved_at) values ($1, 'FILL_WARNING', 'WARNING', 'x', now())`, [bin], /smart_bin_alerts_resolution/)
    })

    test('updated_at moves when a bin changes', async () => {
      const before = (await q('select updated_at from public.smart_bins where id=$1', [bin]))[0].updated_at
      await new Promise((r) => setTimeout(r, 15))
      await q(`update public.smart_bins set label='Renamed' where id=$1`, [bin])
      assert.ok((await q('select updated_at from public.smart_bins where id=$1', [bin]))[0].updated_at > before)
    })

    test('deleting a bin removes its devices, readings and alerts; deleting a device keeps its readings', async () => {
      const other = (await q(BIN('IND-050')))[0].id
      const dev = (await q(`insert into public.smart_bin_devices (bin_id,key_prefix,key_hash) values ($1,'bdk_zzzz',$2) returning id`, [other, 'c'.repeat(64)]))[0].id
      await q(`insert into public.smart_bin_readings (bin_id, device_id, fill_level_percent) values ($1,$2,50)`, [other, dev])
      await q(`delete from public.smart_bin_devices where id=$1`, [dev])
      assert.equal((await q(`select count(*)::int n from public.smart_bin_readings where bin_id=$1 and device_id is null`, [other]))[0].n, 1)
      await q(`delete from public.smart_bins where id=$1`, [other])
      assert.equal((await q(`select count(*)::int n from public.smart_bin_readings where bin_id=$1`, [other]))[0].n, 0)
    })

    test('all four tables are backend-only: no access for anon or authenticated, full access for service_role, RLS on', async () => {
      for (const t of ['smart_bins', 'smart_bin_devices', 'smart_bin_readings', 'smart_bin_alerts']) {
        for (const role of ['anon', 'authenticated']) {
          for (const priv of ['select', 'insert', 'update', 'delete']) {
            assert.equal((await q(`select has_table_privilege('${role}', 'public.${t}', '${priv}') as ok`))[0].ok, false, `${role} ${priv} ${t}`)
          }
        }
        for (const priv of ['select', 'insert', 'update', 'delete']) {
          assert.equal((await q(`select has_table_privilege('service_role', 'public.${t}', '${priv}') as ok`))[0].ok, true, `service_role ${priv} ${t}`)
        }
        assert.equal((await q(`select relrowsecurity as on from pg_class where oid = 'public.${t}'::regclass`))[0].on, true, `RLS on ${t}`)
      }
      assert.equal((await q(`select has_sequence_privilege('service_role', 'public.smart_bin_readings_id_seq', 'usage') as ok`))[0].ok, true)
      assert.equal((await q(`select has_sequence_privilege('authenticated', 'public.smart_bin_readings_id_seq', 'usage') as ok`))[0].ok, false)
    })

    test('re-running 008 changes nothing and loses nothing', async () => {
      const before = (await q('select count(*)::int n from public.smart_bin_readings'))[0].n
      await db.exec(M['008'])
      await db.exec(M['008'])
      assert.equal((await q('select count(*)::int n from public.smart_bin_readings'))[0].n, before)
      assert.equal((await q('select count(*)::int n from public.smart_bins where bin_id=$1', ['IND-001']))[0].n, 1)
    })
  })
}

describe('migration 008 in the chain (it depends only on 001; 007 is now on Luzain\'s remote)', () => {
  const orders = {
    "Luzain's planned order 001-004, 006, 007, 005, then 008": ['001', '002', '003', '004', '006', '007', '005', '008'],
    'numeric order 001-008': ['001', '002', '003', '004', '005', '006', '007', '008'],
    '008 straight after 001': ['001', '008', '002', '003', '004', '006', '007', '005'],
    '008 before 005, 006 and 007': ['001', '002', '003', '004', '008', '006', '007', '005'],
    '008 between 006 and 007': ['001', '002', '003', '004', '006', '008', '007', '005'],
    'without 007 (not yet applied)': ['001', '002', '003', '004', '006', '005', '008'],
    '008 alone on 001': ['001', '008'],
  }
  for (const [name, order] of Object.entries(orders)) {
    test(name, async () => {
      const db = await fresh(AUTO_GRANTS, order)
      try {
        await db.exec(order.map((k) => M[k]).join('\n'))                              // and a full re-run of the whole chain
        const tables = (await db.query(`select count(*)::int n from information_schema.tables where table_schema='public' and table_name like 'smart_bin%'`)).rows[0].n
        assert.equal(tables, 4)
        if (order.includes('005')) {
          const cols = (await db.query(`select count(*)::int n from information_schema.columns where table_name='complaints' and column_name like 'dispatch_cancel%'`)).rows[0].n
          assert.ok(cols >= 3, '005 columns survive')
        }
        if (order.includes('007')) {
          assert.equal((await db.query(`select count(*)::int n from pg_proc where proname='fleet_callback_requeue'`)).rows[0].n, 1, '007 function survives')
        }
        if (order.includes('006')) {
          assert.equal((await db.query(`select count(*)::int n from pg_proc where proname='fleet_cancel_request_guarded'`)).rows[0].n, 1)
        }
      } finally { await db.close() }
    })
  }
  test('008 touches no table, column or function of 001-006', async () => {
    const sql = M['008']
    for (const forbidden of [/alter\s+table\s+public\.(complaints|profiles|fleet_|incidents|notifications|audit_logs)/i, /drop\s+(table|function)\s+(if exists\s+)?public\.(?!smart_bin)/i]) {
      assert.doesNotMatch(sql, forbidden)
    }
  })
  test('the migration folder has no number clash for 008', () => {
    const names = readdirSync(new URL('../migrations/', import.meta.url)).filter((f) => f.startsWith('008'))
    assert.deepEqual(names, ['008_member1_smart_bins.sql'])
  })
})
