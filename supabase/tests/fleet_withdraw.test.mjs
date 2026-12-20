// Member 2 Phase 6B: what Member 3's reconcile relies on when the fleet WITHDRAWS (or swaps) a truck
// on a citizen-complaint request (ASSIGNED -> VERIFIED on their side). These are the Member 2 half of that flow, run on the
// real 001-004 + 006 + 007 SQL in a throwaway Postgres (PGlite), every test in a rolled-back transaction, one connection.
// Member 3's side of the same flow is tested in backend/tests/test_dispatch_cancel_reassign.py (fakes) and
// backend/tests/test_fleet_phase6b_member3_flow.py (their real code against our real routes).
import { PGlite } from '@electric-sql/pglite'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { after, before, describe, test } from 'node:test'

const read = (f) => readFileSync(new URL(f, import.meta.url), 'utf8')
const [stub, m001, m002, m003, m004, m006, m007, seed] = [
  './supabase_stub.sql', '../migrations/001_member3_citizen_portal.sql', '../migrations/002_member2_fleet_dispatch.sql',
  '../migrations/003_member2_fleet_operations.sql', '../migrations/004_member2_dispatch_engine.sql',
  '../migrations/006_member2_cancel_guard.sql', '../migrations/007_member2_quote_guard_and_callback_recovery.sql', '../seed/fleet_demo_seed.sql'].map(read)
const AUTO_GRANTS = `
  alter default privileges in schema public grant all on tables to anon, authenticated, service_role;
  alter default privileges in schema public grant execute on functions to anon, authenticated;`
const T2 = 'f1ee7000-0000-4000-8000-000000000002'
const T3 = 'f1ee7000-0000-4000-8000-000000000003'

for (const [label, setup] of [['with automatic grants', AUTO_GRANTS], ['without automatic grants', '']]) {
  describe(`withdrawn / swapped truck on a complaint request ${label}`, () => {
    let db, drv, drv2
    const rows = async (sql, p) => (await db.query(sql, p)).rows
    const one = async (sql, p) => (await rows(sql, p))[0]
    async function tx(fn) {
      await db.exec('begin')
      try { await db.exec('set local role service_role'); return await fn() } finally { await db.exec('rollback') }
    }
    const call = async (name, ...args) => (await one(`select public.${name}(${args.map((_, i) => `$${i + 1}`).join(', ')}) as r`, args)).r
    const invariants = () => rows('select * from public.fleet_check_invariants()')
    const request = (id) => one('select * from public.fleet_collection_requests where id = $1', [id])
    const reserved = async (truck) => Number((await one('select reserved_kg::float r from public.fleet_trucks where id = $1', [truck])).r)
    const assignments = (id) => rows('select id, truck_id, status, reserved_kg::float as kg, supersedes_assignment_id, cancel_reason from public.fleet_assignments where request_id = $1 order by created_at, id', [id])
    // one function for both callers (007 replaced 004's): the quote rule applies to a SOURCE KEY (INTEGRATION) only, staff (USER) are exempt
    const approveQuoted = (req, code, version, kind = 'INTEGRATION') =>
      call('fleet_approve_quoted', req, code, version, null, kind, 'dispatcher', 120, 3)
    const staffApprove = (req, code, version) => approveQuoted(req, code, version, 'USER')
    const version = async (id) => (await request(id)).recommendation_version
    const quote = (req, code) => call('fleet_save_recommendation', req, '{}', code, true)          // what a key caller's POST /requests stores
    const go = async (assignment, to, driver) => {
      const r = await call('fleet_transition_assignment', assignment, to, null, 'USER', driver, null)
      assert.equal(r.ok, true, JSON.stringify(r))
    }
    const withdraw = (assignment) => call('fleet_cancel_assignment', assignment, 'Truck broke down', null, 'USER')

    // a complaint request that Member 3 approved onto TR-002 (50 kg)
    async function approvedComplaint(sourceId) {
      await db.query('update public.fleet_trucks set driver_id = $1, last_gps_at = now() where id = $2', [drv, T2])
      await db.query('update public.fleet_trucks set driver_id = $1, last_gps_at = now() where id = $2', [drv2, T3])
      const q = await call('fleet_create_request', 'CITIZEN_COMPLAINT', sourceId, 'REF-' + sourceId, 12.97, 77.6, 'Indiranagar', null, 'OTHER', 'MEDIUM', 50, 'PROVIDED', 'INTEGRATION')
      assert.equal(q.ok, true, JSON.stringify(q))
      const id = q.request.id
      assert.equal((await quote(id, 'TR-002')).ok, true)
      const a = await approveQuoted(id, null, 1)
      assert.equal(a.ok, true, JSON.stringify(a))
      return { id, publicId: q.request.request_id, assignment: a.assignment.id }
    }

    before(async () => {
      db = new PGlite()
      await db.exec(stub); await db.exec(setup)
      for (const m of [m001, m002, m003, m004, m006, m007, seed]) await db.exec(m)
      const mk = async (email) => {
        const id = (await one(`insert into auth.users (email) values ($1) returning id`, [email])).id
        await db.query(`update public.profiles set role = 'driver' where id = $1`, [id]); return id
      }
      drv = await mk('d@x.com'); drv2 = await mk('d2@x.com')
    })
    after(() => db.close())

    test('withdrawing the assignment returns the request to OPEN, frees the capacity once and keeps the history', () => tx(async () => {
      const x = await approvedComplaint('W-1')
      assert.equal(await reserved(T2), 150)                                  // seed 100 + this 50
      const w = await withdraw(x.assignment)
      assert.equal(w.ok, true, JSON.stringify(w)); assert.equal(w.released_kg, 50)
      const r = await request(x.id)
      assert.equal(r.status, 'OPEN'); assert.equal(r.recommendation, null); assert.equal(r.quoted_truck_id, null)
      assert.equal(r.recommendation_version, 2, 'the withdrawn quote is invalidated: the version advanced from 1 to 2')
      assert.equal(await reserved(T2), 100)
      const history = await assignments(x.id)
      assert.deepEqual(history.map((a) => a.status), ['CANCELLED']); assert.equal(history[0].cancel_reason, 'Truck broke down')
      assert.equal((await withdraw(x.assignment)).released_kg, 0, 'a repeat releases nothing')
      assert.equal(await version(x.id), 2, 'a repeat withdrawal does not advance the version again')
      assert.equal(await reserved(T2), 100)
      assert.deepEqual(await invariants(), [])
    }))

    test('the withdrawn request is waiting for a truck in a status Member 3 treats as "awaiting" (OPEN, never CANCELLED)', () => tx(async () => {
      const x = await approvedComplaint('W-2')
      await withdraw(x.assignment)
      assert.ok(['OPEN', 'PENDING_APPROVAL', 'NO_TRUCK_AVAILABLE'].includes((await request(x.id)).status))
      // and a request that really was cancelled stays distinguishable
      const y = await approvedComplaint('W-2b')
      assert.equal((await call('fleet_cancel_request', y.id, 'Complaint rejected', null, 'INTEGRATION')).request.status, 'CANCELLED')
    }))

    test('a queued IN_PROGRESS callback of the withdrawn assignment is cleared (it can never reach the complaint); COLLECTED is kept', () => tx(async () => {
      const x = await approvedComplaint('W-3')
      await go(x.assignment, 'EN_ROUTE', drv)
      assert.equal((await request(x.id)).callback_pending, 'IN_PROGRESS')
      await withdraw(x.assignment)
      assert.equal((await request(x.id)).callback_pending, null)
      // (synthetic state: a COLLECTED marker cannot coexist with an active assignment in practice) the clearing rule touches IN_PROGRESS only
      const y = await approvedComplaint('W-3b')
      await db.query(`update public.fleet_collection_requests set callback_pending = 'COLLECTED' where id = $1`, [y.id])
      await withdraw(y.assignment)
      assert.equal((await request(y.id)).callback_pending, 'COLLECTED')
    }))

    test('asking again for a recommendation reuses the SAME request (no duplicate) with a NEW version; every earlier version is stale', () => tx(async () => {
      const x = await approvedComplaint('W-4')
      await withdraw(x.assignment)
      const again = await call('fleet_create_request', 'CITIZEN_COMPLAINT', 'W-4', 'REF-W-4', 12.97, 77.6, 'Indiranagar', null, 'OTHER', 'MEDIUM', 50, 'PROVIDED', 'INTEGRATION')
      assert.equal(again.ok, true); assert.equal(again.is_new, false); assert.equal(again.request.id, x.id); assert.equal(again.request.request_id, x.publicId)
      const saved = await quote(x.id, 'TR-003')
      assert.equal(saved.ok, true, JSON.stringify(saved)); assert.equal(saved.recommendation_version, 3)      // 1 first quote, 2 withdrawal, 3 new quote
      assert.equal((await request(x.id)).status, 'PENDING_APPROVAL')
      for (const old of [1, 2]) {
        const stale = await approveQuoted(x.id, 'TR-002', old)
        assert.equal(stale.ok, false); assert.equal(stale.code, 'STALE_RECOMMENDATION'); assert.equal(stale.extra.current_version, 3)
      }
      assert.equal((await rows('select count(*)::int n from public.fleet_collection_requests where source_id = $1', ['W-4']))[0].n, 1)
    }))

    test('the new approval makes a second assignment that supersedes the first; one reservation, invariants hold', () => tx(async () => {
      const x = await approvedComplaint('W-5')
      await withdraw(x.assignment)
      await quote(x.id, 'TR-003')
      const t3Before = await reserved(T3)
      const b = await approveQuoted(x.id, 'TR-003', 3)
      assert.equal(b.ok, true, JSON.stringify(b)); assert.equal(b.idempotent_replay, false)
      const history = await assignments(x.id)
      // (one transaction = one now(): created_at ties here, so look rows up by id instead of by position)
      assert.deepEqual(history.map((a) => a.status).sort(), ['ASSIGNED', 'CANCELLED'])
      assert.equal(history.find((a) => a.id === x.assignment).status, 'CANCELLED')
      assert.equal(history.find((a) => a.id === b.assignment.id).supersedes_assignment_id, x.assignment)
      assert.equal(await reserved(T2), 100, 'the old truck stays released'); assert.equal(await reserved(T3), t3Before + 50)
      assert.equal((await request(x.id)).status, 'ASSIGNED')
      assert.deepEqual(await invariants(), [])
    }))

    test('the same truck may come back: a new assignment on the same request, reserved exactly once', () => tx(async () => {
      const x = await approvedComplaint('W-6')
      await withdraw(x.assignment)
      await quote(x.id, 'TR-002')
      const b = await approveQuoted(x.id, null, 3)
      assert.equal(b.ok, true, JSON.stringify(b)); assert.notEqual(b.assignment.id, x.assignment)
      assert.equal(await reserved(T2), 150)
      assert.deepEqual(await invariants(), [])
    }))

    test('swap adoption: after the fleet re-approves a truck itself, Member 3\'s approve of THAT truck is an idempotent replay (no 2nd reservation)', () => tx(async () => {
      const x = await approvedComplaint('W-7')
      await withdraw(x.assignment)
      const staff = await call('fleet_approve_assignment', x.id, 'TR-003', null, 'USER', 'dispatcher', 120, 3)     // the dashboard re-approval
      assert.equal(staff.ok, true, JSON.stringify(staff))                                                         // allowed: a first assignment existed (BR-15)
      const t3 = await reserved(T3)
      const m3 = await approveQuoted(x.id, 'TR-003', null)                                                        // what Member 3 sends: the truck it was shown, no version
      assert.equal(m3.ok, true, JSON.stringify(m3)); assert.equal(m3.idempotent_replay, true); assert.equal(m3.assignment.id, staff.assignment.id)
      assert.equal(await reserved(T3), t3); assert.equal((await assignments(x.id)).length, 2)
      // a different truck is refused, never silently swapped again
      assert.equal((await approveQuoted(x.id, 'TR-002', null)).code, 'ALREADY_ASSIGNED')
      // a body-less approve has no quote after a withdrawal and says so instead of guessing (Member 3 always names the truck)
      assert.equal((await approveQuoted(x.id, null, null)).code, 'NO_RECOMMENDATION')
      assert.deepEqual(await invariants(), [])
    }))

    test('a withdrawn request with no new quote cannot be approved without a truck (NO_RECOMMENDATION), nothing reserved', () => tx(async () => {
      const x = await approvedComplaint('W-8')
      await withdraw(x.assignment)
      const before = [await reserved(T2), await reserved(T3)]
      const r = await approveQuoted(x.id, null, null)
      assert.equal(r.ok, false); assert.equal(r.code, 'NO_RECOMMENDATION')
      assert.deepEqual([await reserved(T2), await reserved(T3)], before)
    }))

    test('a new en-route report after a withdrawal queues a FRESH IN_PROGRESS callback with the attempt counter reset', () => tx(async () => {
      const x = await approvedComplaint('W-9')
      await go(x.assignment, 'EN_ROUTE', drv)
      for (let i = 0; i < 3; i++) await call('fleet_ack_callback', x.id, 'IN_PROGRESS', false)         // earlier tries failed
      assert.equal((await request(x.id)).callback_attempts, 3)
      await withdraw(x.assignment)
      await quote(x.id, 'TR-003')
      const b = await approveQuoted(x.id, 'TR-003', 3)
      await go(b.assignment.id, 'EN_ROUTE', drv2)
      const r = await request(x.id)
      assert.equal(r.callback_pending, 'IN_PROGRESS'); assert.equal(r.callback_attempts, 0)
      // delivering the OLD status can not clear the new state's marker, delivering the right one does
      await call('fleet_ack_callback', x.id, 'COLLECTED', true)
      assert.equal((await request(x.id)).callback_pending, 'IN_PROGRESS')
      await call('fleet_ack_callback', x.id, 'IN_PROGRESS', true)
      assert.equal((await request(x.id)).callback_pending, null)
      assert.deepEqual(await invariants(), [])
    }))

    // ---- I1 (Opus review): a quote that was withdrawn can never be approved again by a source key
    test('right after a withdrawal a source key naming the old truck + the old version is refused (STALE), nothing is re-reserved', () => tx(async () => {
      const x = await approvedComplaint('W-11')
      const before = await reserved(T2)
      await withdraw(x.assignment)
      const stale = await approveQuoted(x.id, 'TR-002', 1)                 // no new quote was saved in between
      assert.equal(stale.ok, false); assert.equal(stale.code, 'STALE_RECOMMENDATION'); assert.equal(stale.extra.current_version, 2)
      assert.equal(await reserved(T2), before - 50, 'the release stays released'); assert.equal((await request(x.id)).status, 'OPEN')
      assert.equal((await assignments(x.id)).filter((a) => a.status !== 'CANCELLED').length, 0, 'no new assignment')
      assert.deepEqual(await invariants(), [])
    }))

    test('... and naming the old truck WITHOUT a version is refused too (a key may only approve what is currently quoted to it)', () => tx(async () => {
      const x = await approvedComplaint('W-11b')
      await withdraw(x.assignment)
      const noVersion = await approveQuoted(x.id, 'TR-002', null)
      assert.equal(noVersion.ok, false); assert.equal(noVersion.code, 'STALE_RECOMMENDATION')
      assert.equal((await approveQuoted(x.id, null, null)).code, 'NO_RECOMMENDATION', 'a body-less approve still says there is nothing quoted')
      assert.equal(await reserved(T2), 100); assert.deepEqual(await invariants(), [])
    }))

    test('the guard also holds when the quote is replaced: a key naming a truck that is NOT the current quote is refused', () => tx(async () => {
      const x = await approvedComplaint('W-13')
      await withdraw(x.assignment)
      await quote(x.id, 'TR-003')                                           // version 3, quoted TR-003
      const wrong = await approveQuoted(x.id, 'TR-002', null)
      assert.equal(wrong.code, 'STALE_RECOMMENDATION'); assert.equal(wrong.extra.current_version, 3)
      const ok = await approveQuoted(x.id, 'TR-003', null)                  // the quoted truck, no version: accepted
      assert.equal(ok.ok, true, JSON.stringify(ok))
      assert.equal(await reserved(T2), 100); assert.deepEqual(await invariants(), [])
    }))

    test('the quote and version are invalidated on EVERY release path (decline, cancel, changed estimate), once', () => tx(async () => {
      // driver declines
      const a = await approvedComplaint('W-14')
      const declined = await call('fleet_transition_assignment', a.assignment, 'DECLINED', null, 'USER', drv, 'busy')
      assert.equal(declined.ok, true, JSON.stringify(declined))
      let r = await request(a.id); assert.equal(r.quoted_truck_id, null); assert.equal(r.recommendation_version, 2)
      // the request is cancelled by its source
      const b = await approvedComplaint('W-15')
      assert.equal((await call('fleet_cancel_request', b.id, 'Complaint rejected', null, 'INTEGRATION')).ok, true)
      assert.equal(await version(b.id), 2)
      // the estimate changes while a quote is waiting (no assignment at all)
      const q = await call('fleet_create_request', 'CITIZEN_COMPLAINT', 'W-16', 'REF', 12.97, 77.6, 'Indiranagar', null, 'OTHER', 'MEDIUM', 50, 'PROVIDED', 'INTEGRATION')
      await quote(q.request.id, 'TR-003'); assert.equal(await version(q.request.id), 1)
      await call('fleet_create_request', 'CITIZEN_COMPLAINT', 'W-16', 'REF', 12.97, 77.6, 'Indiranagar', null, 'OTHER', 'MEDIUM', 80, 'PROVIDED', 'INTEGRATION')
      r = await request(q.request.id); assert.equal(r.quoted_truck_id, null); assert.equal(r.recommendation_version, 2)
      assert.equal((await approveQuoted(q.request.id, 'TR-003', 1)).code, 'STALE_RECOMMENDATION')
      assert.equal((await approveQuoted(q.request.id, 'TR-003', null)).code, 'STALE_RECOMMENDATION', 'the old quote is gone')
      // a dashboard refresh (quote=false) never moves the version; a key refresh does, exactly once
      await call('fleet_save_recommendation', q.request.id, '{}', 'TR-002', false); assert.equal(await version(q.request.id), 2)
      await quote(q.request.id, null); assert.equal(await version(q.request.id), 3)                 // "no truck" quote bumps by 1, not twice
      assert.deepEqual(await invariants(), [])
    }))

    test('a withdrawal advances the version even when no quote was ever held (a staff-approved request): the status leaving ASSIGNED is what counts', () => tx(async () => {
      await db.query('update public.fleet_trucks set driver_id = $1, last_gps_at = now() where id = $2', [drv2, T3])
      const q = await call('fleet_create_request', 'SMART_BIN', 'BIN-9', 'B9', 12.97, 77.6, 'Indiranagar', null, 'OVERFLOWING_BIN', 'MEDIUM', 50, 'PROVIDED', 'USER')
      const a = await staffApprove(q.request.id, 'TR-003', null)
      assert.equal(a.ok, true, JSON.stringify(a)); assert.equal(await version(q.request.id), 0)
      assert.equal((await withdraw(a.assignment.id)).ok, true)
      const r = await request(q.request.id)
      assert.equal(r.status, 'OPEN'); assert.equal(r.recommendation_version, 1)
      assert.equal((await withdraw(a.assignment.id)).released_kg, 0); assert.equal(await version(q.request.id), 1, 'only once')
    }))

    test('cancelling a staff-approved request (no quote) from ASSIGNED advances the version too', () => tx(async () => {
      await db.query('update public.fleet_trucks set driver_id = $1, last_gps_at = now() where id = $2', [drv2, T3])
      const q = await call('fleet_create_request', 'SMART_BIN', 'BIN-10', 'B10', 12.97, 77.6, 'Indiranagar', null, 'OVERFLOWING_BIN', 'MEDIUM', 50, 'PROVIDED', 'USER')
      assert.equal((await staffApprove(q.request.id, 'TR-003', null)).ok, true)
      assert.equal(await version(q.request.id), 0)
      assert.equal((await call('fleet_cancel_request', q.request.id, 'Bin emptied', null, 'USER')).ok, true)
      const r = await request(q.request.id)
      assert.equal(r.status, 'CANCELLED'); assert.equal(r.recommendation_version, 1)
    }))

    test('STAFF keep their explicit-truck approval: no quote needed, any eligible truck, but a stale VERSION is still refused', () => tx(async () => {
      const x = await approvedComplaint('W-17')
      await withdraw(x.assignment)
      assert.equal((await staffApprove(x.id, 'TR-003', 1)).code, 'STALE_RECOMMENDATION', 'staff may send a version; if they do it must be current')
      const t3 = await reserved(T3)
      const ok = await staffApprove(x.id, 'TR-003', null)                   // a first assignment existed, so BR-15 lets staff approve this complaint
      assert.equal(ok.ok, true, JSON.stringify(ok)); assert.equal(ok.truck.truck_id, 'TR-003')
      assert.equal(await reserved(T3), t3 + 50)
      assert.deepEqual(await invariants(), [])
    }))

    test('staff explicit truck on a request that never had a quote works (bin request), the key rule does not apply to staff', () => tx(async () => {
      await db.query('update public.fleet_trucks set driver_id = $1, last_gps_at = now() where id = $2', [drv2, T3])
      const q = await call('fleet_create_request', 'SMART_BIN', 'BIN-1', 'B1', 12.97, 77.6, 'Indiranagar', null, 'OVERFLOWING_BIN', 'MEDIUM', 50, 'PROVIDED', 'USER')
      const before = await reserved(T3)
      const ok = await staffApprove(q.request.id, 'TR-003', null)
      assert.equal(ok.ok, true, JSON.stringify(ok)); assert.equal(await reserved(T3), before + 50)
      // ... while the SAME explicit choice by a key is refused: nothing was quoted to it
      const q2 = await call('fleet_create_request', 'SMART_BIN', 'BIN-2', 'B2', 12.97, 77.6, 'Indiranagar', null, 'OVERFLOWING_BIN', 'MEDIUM', 50, 'PROVIDED', 'INTEGRATION')
      assert.equal((await approveQuoted(q2.request.id, 'TR-003', null)).code, 'STALE_RECOMMENDATION')
      assert.equal(await reserved(T3), before + 50); assert.deepEqual(await invariants(), [])
    }))

    test('replays and the key rule\'s other edges: replay is idempotent, an unknown truck is TRUCK_NOT_FOUND, a cancelled request keeps its own error', () => tx(async () => {
      const x = await approvedComplaint('W-18')
      const again = await approveQuoted(x.id, 'TR-002', 1)                  // same truck, same version, nothing changed: replay (no 2nd reservation)
      assert.equal(again.ok, true); assert.equal(again.idempotent_replay, true); assert.equal(again.assignment.id, x.assignment)
      assert.equal(await reserved(T2), 150)
      assert.equal((await approveQuoted(x.id, 'TR-003', 1)).code, 'ALREADY_ASSIGNED', 'an active assignment is never second-guessed: the callee decides')
      const y = await call('fleet_create_request', 'CITIZEN_COMPLAINT', 'W-19', 'REF', 12.97, 77.6, 'Indiranagar', null, 'OTHER', 'MEDIUM', 50, 'PROVIDED', 'INTEGRATION')
      assert.equal((await approveQuoted(y.request.id, 'NOPE-1', null)).code, 'TRUCK_NOT_FOUND')
      await call('fleet_cancel_request', y.request.id, 'Complaint rejected', null, 'INTEGRATION')
      assert.equal((await approveQuoted(y.request.id, 'TR-003', null)).code, 'REQUEST_NOT_APPROVABLE')
      assert.deepEqual(await invariants(), [])
    }))

    test('DELIBERATE: after a withdraw-and-readopt of the SAME truck, a retry with the OLD version is STALE, a retry without a version is a replay', () => tx(async () => {
      const x = await approvedComplaint('W-20')
      await withdraw(x.assignment)
      const staff = await staffApprove(x.id, 'TR-002', null)                // the fleet puts the same truck back
      assert.equal(staff.ok, true, JSON.stringify(staff))
      assert.equal((await approveQuoted(x.id, 'TR-002', 1)).code, 'STALE_RECOMMENDATION', 'the version answers "is this still what I was shown?"')
      const replay = await approveQuoted(x.id, 'TR-002', null)              // swap adoption sends no version
      assert.equal(replay.ok, true); assert.equal(replay.idempotent_replay, true); assert.equal(replay.assignment.id, staff.assignment.id)
      assert.equal(await reserved(T2), 150)
    }))

    test('a collected complaint request still refuses a re-request (REQUEST_ALREADY_COLLECTED): the way out is the staff callback requeue (fleet_recovery.test.mjs), not a new request', () => tx(async () => {
      const x = await approvedComplaint('W-12')
      await go(x.assignment, 'EN_ROUTE', drv); await go(x.assignment, 'ARRIVED', drv)
      const done = await call('fleet_complete_assignment', x.assignment, 50, 0, null, 'USER', drv)
      assert.equal(done.ok, true, JSON.stringify(done))
      assert.equal((await request(x.id)).callback_pending, 'COLLECTED')
      const again = await call('fleet_create_request', 'CITIZEN_COMPLAINT', 'W-12', 'REF-W-12', 12.97, 77.6, 'Indiranagar', null, 'OTHER', 'MEDIUM', 50, 'PROVIDED', 'INTEGRATION')
      assert.equal(again.ok, false); assert.equal(again.code, 'REQUEST_ALREADY_COLLECTED')
      assert.deepEqual(await invariants(), [])
    }))

    // ---- the data Member 3's receiver reconciles from (backend/app/services/collection_reconcile.py): what the fleet really holds
    // after withdraw -> staff approve B -> B drives and collects. Their receiver reads request status + the LATEST assignment's status.
    test('after a withdrawal and a new truck, the lifecycle the receiver reads is coherent: IN_PROGRESS then COLLECTED, newest assignment COMPLETED, no stale marker', () => tx(async () => {
      const x = await approvedComplaint('W-18')
      await withdraw(x.assignment)
      // (the test's single transaction has ONE now(); in production the two bookings are separate transactions, so the first is older)
      await db.query(`update public.fleet_assignments set assigned_at = assigned_at - interval '1 hour' where id = $1`, [x.assignment])
      const t3Start = await reserved(T3)
      const b = await call('fleet_approve_assignment', x.id, 'TR-003', null, 'USER', 'dispatcher', 120, 3)         // the dashboard re-approval
      assert.equal(b.ok, true, JSON.stringify(b)); assert.equal(await reserved(T3), t3Start + 50)
      assert.equal((await request(x.id)).status, 'ASSIGNED'); assert.equal((await request(x.id)).callback_pending, null)
      await go(b.assignment.id, 'EN_ROUTE', drv2)
      let r = await request(x.id)
      assert.equal(r.status, 'IN_PROGRESS'); assert.equal(r.callback_pending, 'IN_PROGRESS', 'the report is for the NEW truck, from a clean counter'); assert.equal(r.callback_attempts, 0)
      await go(b.assignment.id, 'ARRIVED', drv2)
      const done = await call('fleet_complete_assignment', b.assignment.id, 50, 0, null, 'USER', drv2)
      assert.equal(done.ok, true, JSON.stringify(done))
      r = await request(x.id)
      assert.equal(r.status, 'COLLECTED'); assert.equal(r.callback_pending, 'COLLECTED', 'the later report supersedes the earlier one')
      const history = await assignments(x.id)
      assert.deepEqual(history.map((a) => a.status).sort(), ['CANCELLED', 'COMPLETED'])
      const newest = await one('select status from public.fleet_assignments where request_id = $1 order by assigned_at desc, created_at desc limit 1', [x.id])
      assert.equal(newest.status, 'COMPLETED', 'the newest assignment is the collecting one, not the withdrawn one')
      assert.equal(await reserved(T2), 100, 'the withdrawn truck stays released'); assert.equal(await reserved(T3), t3Start, 'the collecting truck released exactly the load it took')
      assert.deepEqual(await invariants(), [])
    }))

    test('the withdrawn truck\'s driver can no longer move the old assignment (it is no longer theirs to work)', () => tx(async () => {
      const x = await approvedComplaint('W-10')
      await go(x.assignment, 'EN_ROUTE', drv)
      await withdraw(x.assignment)
      const late = await call('fleet_transition_assignment', x.assignment, 'ARRIVED', null, 'USER', drv, null)
      assert.equal(late.ok, false); assert.equal(late.code, 'INVALID_TRANSITION')
      assert.equal((await request(x.id)).status, 'OPEN'); assert.equal(await reserved(T2), 100)
      assert.deepEqual(await invariants(), [])
    }))
  })
}
