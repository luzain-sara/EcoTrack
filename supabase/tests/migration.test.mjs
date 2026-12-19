// Applies the real migration to a throwaway Postgres (PGlite) and checks the
// security rules. Run:  cd supabase/tests && npm install && npm test
import { PGlite } from '@electric-sql/pglite'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { after, before, describe, test } from 'node:test'

const read = (file) => readFileSync(new URL(file, import.meta.url), 'utf8')
const stub = read('./supabase_stub.sql')
const migration = read('../migrations/001_member3_citizen_portal.sql')

// Older Supabase projects auto-grant everything on new tables; newer ones grant nothing.
const AUTO_GRANTS = `alter default privileges in schema public
  grant all on tables to anon, authenticated, service_role;`

for (const [label, setup] of [['with automatic grants', AUTO_GRANTS], ['without automatic grants', '']]) {
  describe(`migration ${label}`, () => {
    let db
    const ids = {}

    const one = async (sql, params) => (await db.query(sql, params)).rows[0]

    // Run a query the way a browser holding this user's token would
    async function as(role, userId, sql, { grant } = {}) {
      await db.exec('begin')
      try {
        if (grant) await db.exec(`grant select on ${grant} to authenticated`)
        await db.query(`select set_config('request.jwt.claims', $1, true)`, [JSON.stringify({ sub: userId })])
        await db.exec(`set local role ${role}`)
        return (await db.query(sql)).rows
      } finally {
        await db.exec('rollback')
      }
    }

    before(async () => {
      db = new PGlite()
      await db.exec(stub)
      await db.exec(setup)
      // An account that existed before the migration was run
      await db.query(`insert into auth.users (email) values ('early@x.com')`)
      await db.exec(migration)

      for (const name of ['asha', 'bala', 'admin', 'officer']) {
        const meta = JSON.stringify({ full_name: name, role: 'admin' }) // role must be ignored
        const row = await one(
          'insert into auth.users (email, raw_user_meta_data) values ($1, $2) returning id',
          [`${name}@x.com`, meta])
        ids[name] = row.id
      }
    })
    after(() => db.close())

    test('can be run a second time', async () => {
      await db.exec(migration)
    })

    test('every account gets a citizen profile, whatever sign-up data says', async () => {
      const rows = (await db.query('select role from public.profiles')).rows
      assert.equal(rows.length, 5)
      assert.ok(rows.every((r) => r.role === 'citizen'))
    })

    test('seed data for the access tests', async () => {
      await db.query(`update public.profiles set role = 'admin' where id = $1`, [ids.admin])
      await db.query(`update public.profiles set role = 'admin', is_incident_officer = true where id = $1`,
        [ids.officer])
      const complaint = await one(
        `insert into public.complaints (citizen_id, category, description, address, latitude, longitude)
         values ($1, 'UNCOLLECTED_GARBAGE', 'Garbage not collected', 'MG Road', 12.9, 77.6)
         returning id, tracking_id`, [ids.asha])
      assert.match(complaint.tracking_id, /^BLR-CMP-\d+$/)
      await db.query(`insert into public.complaint_history (complaint_id, note, is_internal)
        values ($1, 'public', false), ($1, 'secret', true)`, [complaint.id])
      const incident = await one(
        `insert into public.incidents (reporter_id, category, description, address, latitude, longitude)
         values ($1, 'OTHER', 'Something suspicious', 'MG Road', 12.9, 77.6) returning id`, [ids.asha])
      const referral = await one(
        `insert into public.police_referrals (incident_id, police_station, summary)
         values ($1, 'Sample', 'Summary') returning reference_number`, [incident.id])
      assert.match(referral.reference_number, /^SIM-REF-\d{4}-\d{4}$/)
      await db.query(`insert into public.notifications (user_id, title, message) values ($1, 't', 'm')`,
        [ids.asha])
    })

    test('a browser cannot read staff data tables directly', async () => {
      for (const table of ['complaints', 'complaint_images', 'complaint_history', 'incidents',
        'incident_history', 'police_referrals', 'audit_logs']) {
        for (const user of ['asha', 'admin', 'officer']) {
          await assert.rejects(as('authenticated', ids[user], `select * from public.${table}`),
            /permission denied/, `${user} ${table}`)
        }
      }
    })

    // The tests below grant access temporarily to prove the row rules hold on their own
    const count = async (user, table) =>
      (await as('authenticated', ids[user], `select * from public.${table}`,
        // child-table policies look up the parent, so grant the parents too
        { grant: `public.${table}, public.complaints, public.incidents` })).length

    test('citizens read only their own rows', async () => {
      assert.equal(await count('asha', 'complaints'), 1)
      assert.equal(await count('bala', 'complaints'), 0)
      assert.equal(await count('asha', 'complaint_history'), 1) // internal note hidden
      assert.equal(await count('asha', 'notifications'), 1)
      assert.equal(await count('bala', 'notifications'), 0)
      assert.equal(await count('asha', 'profiles'), 1)
      assert.equal(await count('asha', 'audit_logs'), 0)
      assert.equal(await count('asha', 'police_referrals'), 0)
    })

    test('admins read complaints but not incidents unless they are officers', async () => {
      assert.equal(await count('admin', 'complaints'), 1)
      assert.equal(await count('admin', 'complaint_history'), 2)
      assert.equal(await count('admin', 'incidents'), 0)
      assert.equal(await count('admin', 'police_referrals'), 0)
      assert.equal(await count('officer', 'incidents'), 1)
      assert.equal(await count('officer', 'police_referrals'), 1)
      assert.equal(await count('bala', 'incidents'), 0)
    })

    test('a browser cannot write anything', async () => {
      const attempts = [
        `update public.profiles set role = 'admin' where id = '${ids.asha}'`,
        `update public.complaints set status = 'RESOLVED'`,
        `delete from public.complaints`,
        `insert into public.notifications (user_id, title, message) values ('${ids.bala}', 'a', 'b')`,
      ]
      for (const sql of attempts) {
        await assert.rejects(as('authenticated', ids.asha, sql), /permission denied/, sql)
      }
    })

    test('a visitor who is not logged in can read nothing', async () => {
      await assert.rejects(as('anon', ids.asha, 'select * from public.complaints'), /permission denied/)
    })

    test('the backend role can write', async () => {
      const rows = await as('service_role', ids.asha,
        `insert into public.complaints (citizen_id, category, description, address, latitude, longitude)
         values ('${ids.bala}', 'OTHER', 'Inserted by backend', 'x road', 1, 1) returning tracking_id`)
      assert.equal(rows.length, 1)
    })

    test('the sign-up trigger function cannot be called by browsers, the role helpers only by users', async () => {
      const can = async (role, fn) =>
        (await one(`select has_function_privilege($1, $2, 'execute') as ok`, [role, fn])).ok
      for (const role of ['anon', 'authenticated']) {
        assert.equal(await can(role, 'public.handle_new_user()'), false, `${role} handle_new_user`)
      }
      assert.equal(await can('anon', 'public.is_admin()'), false)
      assert.equal(await can('authenticated', 'public.is_admin()'), true) // RLS policies need it
    })

    test('buckets are private', async () => {
      const rows = (await db.query('select id, public from storage.buckets order by id')).rows
      assert.deepEqual(rows, [
        { id: 'complaint-images', public: false }, { id: 'incident-evidence', public: false }])
    })
  })
}
