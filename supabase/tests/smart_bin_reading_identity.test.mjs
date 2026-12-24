// Member 1: the reading-identity PROPOSAL (docs/proposals/smart_bin_reading_identity.proposal.sql) on a throwaway Postgres (PGlite).
// The proposal is NOT a migration: it has no number and is not in supabase/migrations. This proves it would be safe to apply (additive, re-runnable,
// after 008 / 009 / 011 in any of them), and that the database refuses a second copy of a reading with the same (bin, id). PGlite is one connection:
// real concurrent connections are exercised by backend/tests/realpg/. NOT applied to any hosted project.
import { PGlite } from '@electric-sql/pglite'
import assert from 'node:assert/strict'
import { existsSync, readFileSync, readdirSync } from 'node:fs'
import { after, before, describe, test } from 'node:test'

const read = (file) => readFileSync(new URL(file, import.meta.url), 'utf8')
const stub = read('./supabase_stub.sql')
const NAMES = ['001_member3_citizen_portal', '008_member1_smart_bins', '009_member1_smart_bin_dispatch', '011_member1_smart_bin_follow_up_and_official_quantity']
const M = Object.fromEntries(NAMES.map((n) => [n.slice(0, 3), read(`../migrations/${n}.sql`)]))
const PROPOSAL = read('../../docs/proposals/smart_bin_reading_identity.proposal.sql')
const AUTO_GRANTS = `alter default privileges in schema public grant all on tables to anon, authenticated, service_role;`

const fresh = async (setup, order) => {
  const db = new PGlite()
  await db.exec(stub)
  if (setup) await db.exec(setup)
  for (const k of order) await db.exec(k === 'P' ? PROPOSAL : M[k])
  return db
}

describe('the proposal is a proposal', () => {
  test('it is not in supabase/migrations and carries no migration number', () => {
    assert.equal(existsSync(new URL('../migrations/010_member1_reading_identity.sql', import.meta.url)), false)
    assert.ok(!readdirSync(new URL('../migrations/', import.meta.url)).some((f) => /reading_identity/.test(f)), 'a proposal file was placed among the migrations')
    assert.ok(!readdirSync(new URL('../migrations/', import.meta.url)).some((f) => f.startsWith('010') && !f.startsWith('010_member2_')), '010 is reserved for the fleet branch (Member 2); only 010_member2_* may carry it')
  })
  test('it is additive only: no drop, delete, truncate or alter of an existing column', () => {
    const code = PROPOSAL.split('\n').filter((l) => !l.trim().startsWith('--')).join('\n').toLowerCase()
    assert.doesNotMatch(code, /\b(drop|delete|truncate|update)\b/)
    assert.doesNotMatch(code, /alter\s+column/)
  })
})

for (const [label, setup] of [['with automatic grants', AUTO_GRANTS], ['without automatic grants', '']]) {
  describe(`reading identity proposal ${label}`, () => {
    let db, binA, binB
    const q = async (sql, params) => (await db.query(sql, params)).rows
    const bin = async (id) => (await q(`insert into public.smart_bins (bin_id, label, latitude, longitude) values ('${id}', 'Bin', 12.97, 77.64) returning id`))[0].id
    const put = (b, id, extra = '') => db.query(`insert into public.smart_bin_readings (bin_id, fill_level_percent, device_reading_id ${extra ? ', ' + extra.split('=')[0] : ''}) values ($1, 40, $2 ${extra ? ', ' + extra.split('=')[1] : ''})`, [b, id])
    const count = async (where = 'true') => (await q(`select count(*)::int as n from public.smart_bin_readings where ${where}`))[0].n

    before(async () => {
      db = await fresh(setup, ['001', '008', '009', '011'])
      binA = await bin('IND-001')
      binB = await bin('IND-002')
      // readings that existed BEFORE the proposal: they must stay valid and untouched
      await db.query(`insert into public.smart_bin_readings (bin_id, fill_level_percent) values ($1, 10), ($1, 11)`, [binA])
      await db.exec(PROPOSAL)
    })
    after(() => db.close())

    test('existing rows are untouched: the new column is NULL for all of them', async () => {
      assert.equal(await count('device_reading_id is null'), 2)
    })
    test('re-running the proposal changes nothing and does not fail', async () => {
      await db.exec(PROPOSAL)
      assert.equal(await count(), 2)
    })
    test('rows without an id (every older client) are never constrained: many NULLs, many identical readings', async () => {
      for (let i = 0; i < 4; i++) await db.query(`insert into public.smart_bin_readings (bin_id, fill_level_percent) values ($1, 40)`, [binA])
      assert.equal(await count('device_reading_id is null'), 6)
    })
    test('the same (bin, id) twice is refused by the database, whichever connection sends it', async () => {
      await put(binA, '9f3a51c2-1')
      await assert.rejects(put(binA, '9f3a51c2-1'), /smart_bin_readings_dedupe_device_id|unique|duplicate/)
    })
    test('the same id string on ANOTHER bin is a different reading', async () => {
      await put(binB, '9f3a51c2-1')
      assert.equal(await count(`device_reading_id = '9f3a51c2-1'`), 2)
    })
    test('another number, and the same number after a restart (new nonce), are different readings', async () => {
      await put(binA, '9f3a51c2-2')
      await put(binA, '51c0ffee-1')
      assert.equal(await count(`bin_id = '${binA}' and device_reading_id is not null`), 3)
    })
    test('a malformed id is refused by the check constraint', async () => {
      for (const bad of ['', 'has space', 'x'.repeat(41), 'semi;colon', 'ünï', '../x']) await assert.rejects(put(binA, bad), /check/, JSON.stringify(bad))
    })
    test('the existing device-time index still works next to it', async () => {
      const ok = `insert into public.smart_bin_readings (bin_id, fill_level_percent, measured_at) values ($1, 40, '2026-12-20T10:00:00Z')`
      await db.query(ok, [binA])
      await assert.rejects(db.query(ok, [binA]), /unique|duplicate/)
    })
    test('a reading carrying both a time and an id is refused by either index', async () => {
      await db.query(`insert into public.smart_bin_readings (bin_id, fill_level_percent, measured_at, device_reading_id) values ($1, 40, '2026-12-20T10:00:05Z', 'bothkeys-1')`, [binB])
      await assert.rejects(db.query(`insert into public.smart_bin_readings (bin_id, fill_level_percent, measured_at, device_reading_id) values ($1, 40, '2026-12-20T10:00:06Z', 'bothkeys-1')`, [binB]), /unique|duplicate/)
      await assert.rejects(db.query(`insert into public.smart_bin_readings (bin_id, fill_level_percent, measured_at, device_reading_id) values ($1, 40, '2026-12-20T10:00:05Z', 'bothkeys-2')`, [binB]), /unique|duplicate/)
    })
    test('the table is still backend-only: nothing new for anon or authenticated, service_role can write the column', async () => {
      for (const role of ['anon', 'authenticated']) {
        for (const priv of ['select', 'insert', 'update', 'delete']) {
          assert.equal((await q(`select has_table_privilege('${role}', 'public.smart_bin_readings', '${priv}') as ok`))[0].ok, false, `${role} ${priv}`)
        }
      }
      assert.equal((await q(`select has_column_privilege('service_role', 'public.smart_bin_readings', 'device_reading_id', 'insert') as ok`))[0].ok, true)
    })
    test('deleting a stored reading (the backend does this when a state update fails) frees its id for the retry', async () => {
      await put(binA, 'retry-1')
      await db.query(`delete from public.smart_bin_readings where bin_id = $1 and device_reading_id = 'retry-1'`, [binA])
      await put(binA, 'retry-1')
      assert.equal(await count(`bin_id = '${binA}' and device_reading_id = 'retry-1'`), 1)
    })
  })
}

describe('the proposal applies in every position it could be used in', () => {
  for (const order of [['001', '008', 'P'], ['001', '008', '009', 'P'], ['001', '008', '009', '011', 'P'], ['001', '008', 'P', '009', '011']]) {
    test(`order ${order.join(' > ')}`, async () => {
      const db = await fresh(AUTO_GRANTS, order)
      const cols = (await db.query(`select column_name from information_schema.columns where table_name='smart_bin_readings' and column_name='device_reading_id'`)).rows
      assert.equal(cols.length, 1)
      await db.close()
    })
  }
})
