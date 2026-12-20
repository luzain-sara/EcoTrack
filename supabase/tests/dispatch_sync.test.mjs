// Checks migration 005 (dispatch error handling + cancellation sync) on a throwaway Postgres.
// It is applied on top of 001 exactly as it will be on the shared project.
import { PGlite } from '@electric-sql/pglite'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { after, before, describe, test } from 'node:test'

const read = (file) => readFileSync(new URL(file, import.meta.url), 'utf8')
const stub = read('./supabase_stub.sql')
const base = read('../migrations/001_member3_citizen_portal.sql')
const sync = read('../migrations/005_member3_dispatch_sync.sql')

const AUTO_GRANTS = `alter default privileges in schema public
  grant all on tables to anon, authenticated, service_role;`

for (const [label, setup] of [['with automatic grants', AUTO_GRANTS], ['without automatic grants', '']]) {
  describe(`migration 005 ${label}`, () => {
    let db
    let citizen
    let withRequest
    let withoutRequest

    const insertComplaint = async (dispatchId) => (await db.query(
      `insert into public.complaints (citizen_id, category, description, address, latitude, longitude, dispatch_request_id)
       values ($1, 'UNCOLLECTED_GARBAGE', 'Garbage not collected', 'MG Road', 12.9, 77.6, $2) returning id`,
      [citizen, dispatchId])).rows[0].id

    const rejects = (sql, params, pattern) => assert.rejects(db.query(sql, params), pattern)

    before(async () => {
      db = new PGlite()
      await db.exec(stub)
      await db.exec(setup)
      await db.exec(base)
      // complaints that exist BEFORE 005 is applied must survive it
      citizen = (await db.query(`insert into auth.users (email) values ('asha@x.com') returning id`)).rows[0].id
      withRequest = await insertComplaint('DR-1')
      withoutRequest = await insertComplaint(null)
      await db.exec(sync)
    })
    after(() => db.close())

    test('can be run a second time', async () => {
      await db.exec(sync)
    })

    test('existing complaints keep their data and get safe defaults', async () => {
      const row = (await db.query('select * from public.complaints where id = $1', [withRequest])).rows[0]
      assert.equal(row.dispatch_request_id, 'DR-1')
      assert.equal(row.status, 'SUBMITTED')
      assert.equal(row.dispatch_meta, null)
      assert.equal(row.dispatch_cancel_status, null)
      assert.equal(row.dispatch_cancel_attempts, 0)
      assert.equal(row.dispatch_cancel_error, null)
      assert.equal(row.dispatch_cancelled_at, null)
    })

    test('a cancellation can go PENDING, then CONFIRMED, and be recorded', async () => {
      await db.query(`update public.complaints set dispatch_cancel_status = 'PENDING',
        dispatch_cancel_attempts = 1, dispatch_cancel_error = 'DISPATCH_TIMEOUT' where id = $1`, [withRequest])
      await db.query(`update public.complaints set dispatch_cancel_status = 'CONFIRMED', dispatch_cancel_error = null,
        dispatch_cancelled_at = now(), dispatch_cancel_attempts = 2 where id = $1`, [withRequest])
      const row = (await db.query('select dispatch_cancel_status, dispatch_cancel_attempts from public.complaints where id = $1',
        [withRequest])).rows[0]
      assert.deepEqual(row, { dispatch_cancel_status: 'CONFIRMED', dispatch_cancel_attempts: 2 })
    })

    test('the cancellation marker can be cleared again (a definite failure releases the claim)', async () => {
      await db.query(`update public.complaints set dispatch_cancel_status = null, dispatch_cancelled_at = null where id = $1`, [withRequest])
    })

    test('recommendation details are stored as json', async () => {
      await db.query(`update public.complaints set dispatch_meta = $2::jsonb where id = $1`,
        [withRequest, JSON.stringify({ outcome: 'NO_TRUCK_AVAILABLE', rejected: [{ truck_id: 'TR-1', reasons: [{ code: 'X' }] }] })])
      const row = (await db.query(`select dispatch_meta->>'outcome' as outcome,
        dispatch_meta->'rejected'->0->>'truck_id' as truck from public.complaints where id = $1`, [withRequest])).rows[0]
      assert.deepEqual(row, { outcome: 'NO_TRUCK_AVAILABLE', truck: 'TR-1' })
    })

    test('a withdrawn truck can be written back (ASSIGNED -> VERIFIED, truck cleared, request kept) with no new column', async () => {
      // exactly the conditional update the backend makes when the fleet team takes a truck back (docs/MEMBER3_PLAN.md)
      await db.query(`update public.complaints set status = 'ASSIGNED', assigned_truck_id = 'TR-002', assigned_at = now(),
        assigned_truck_info = '{"registration": "KA-01-TR-002"}'::jsonb where id = $1`, [withRequest])
      const changed = await db.query(`update public.complaints set status = 'VERIFIED', assigned_truck_id = null, assigned_truck_info = null,
        assigned_at = null, dispatch_meta = $2::jsonb where id = $1 and status = 'ASSIGNED' and dispatch_request_id = 'DR-1'
        and dispatch_cancel_status is null returning id`,
      [withRequest, JSON.stringify({ outcome: 'REASSIGNED', recommendation_version: null, previous_truck_id: 'TR-002', reassigned_at: '2026-12-20T10:00:00Z' })])
      assert.equal(changed.rows.length, 1)
      const row = (await db.query(`select status, assigned_truck_id, assigned_truck_info, assigned_at, dispatch_request_id,
        dispatch_meta->>'outcome' as outcome from public.complaints where id = $1`, [withRequest])).rows[0]
      assert.deepEqual(row, { status: 'VERIFIED', assigned_truck_id: null, assigned_truck_info: null, assigned_at: null,
        dispatch_request_id: 'DR-1', outcome: 'REASSIGNED' })
      // the guard really is conditional: a second run (or a complaint that moved on) matches nothing
      const again = await db.query(`update public.complaints set status = 'VERIFIED' where id = $1 and status = 'ASSIGNED' returning id`, [withRequest])
      assert.equal(again.rows.length, 0)
    })

    test('an unknown cancellation status is refused', async () => {
      await rejects(`update public.complaints set dispatch_cancel_status = 'DONE' where id = $1`, [withRequest], /check constraint/)
    })

    test('a cancellation cannot be recorded for a complaint that was never sent to the fleet', async () => {
      await rejects(`update public.complaints set dispatch_cancel_status = 'PENDING' where id = $1`, [withoutRequest], /check constraint/)
    })

    test('CONFIRMED needs a confirmation time', async () => {
      await rejects(`update public.complaints set dispatch_cancel_status = 'CONFIRMED', dispatch_cancelled_at = null where id = $1`,
        [withRequest], /check constraint/)
    })

    test('the attempt counter cannot go negative', async () => {
      await rejects(`update public.complaints set dispatch_cancel_attempts = -1 where id = $1`, [withRequest], /check constraint/)
    })

    test('the stored error is a short code, never free text from the upstream', async () => {
      for (const bad of ['upstream said: boom', 'lower_case', 'X', 'A'.repeat(61), 'KEY=abc123']) {
        await rejects(`update public.complaints set dispatch_cancel_status = 'PENDING', dispatch_cancel_error = $2 where id = $1`,
          [withRequest, bad], /check constraint/)
      }
      await db.query(`update public.complaints set dispatch_cancel_status = 'PENDING', dispatch_cancel_error = 'CANCEL_TIMEOUT' where id = $1`, [withRequest])
      await db.query(`update public.complaints set dispatch_cancel_status = null where id = $1`, [withRequest])
    })

    test('the reconciliation index only covers unfinished cancellations', async () => {
      const row = (await db.query(`select indexdef from pg_indexes where indexname = 'complaints_dispatch_cancel_pending_idx'`)).rows[0]
      assert.match(row.indexdef, /PENDING/)
    })

    test('the backend can use the new columns, browsers still cannot touch complaints', async () => {
      await db.exec('begin')
      try {
        await db.exec('set local role service_role')
        const rows = (await db.query('select dispatch_cancel_status, dispatch_meta from public.complaints')).rows
        assert.equal(rows.length, 2)
      } finally {
        await db.exec('rollback')
      }
      for (const role of ['anon', 'authenticated']) {
        await db.exec('begin')
        try {
          await db.exec(`set local role ${role}`)
          await assert.rejects(db.query('select dispatch_cancel_status from public.complaints'), /permission denied/, role)
        } finally {
          await db.exec('rollback')
        }
      }
    })

    test('citizen-facing rules from 001 are unchanged', async () => {
      await db.exec('begin')
      try {
        await db.query(`select set_config('request.jwt.claims', $1, true)`, [JSON.stringify({ sub: citizen })])
        await db.exec('grant select on public.complaints to authenticated')
        await db.exec('set local role authenticated')
        const rows = (await db.query('select id from public.complaints')).rows
        assert.equal(rows.length, 2) // their own complaints are still visible
      } finally {
        await db.exec('rollback')
      }
    })
  })
}
