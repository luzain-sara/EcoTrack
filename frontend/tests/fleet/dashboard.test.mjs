// Pure dashboard logic: what the screens show is decided by these helpers, from server data only.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import * as C from '../../src/lib/fleetConstants.js'
import * as F from '../../src/lib/fleetFormat.js'
import { KEEPALIVE_MS, describeGeoError, geoSupport, needsKeepalive, shouldSend, toGpsBody } from '../../src/lib/fleetGeo.js'
import { mergeSnapshot } from '../../src/lib/fleetPoll.js'

const loc = (freshness, age = 10, lat = 12.97, lon = 77.64) => ({ latitude: lat, longitude: lon, recorded_at: '2026-12-20T10:00:00Z', age_seconds: age, freshness, source: 'API' })
const truck = (id, o = {}) => ({
  truck_id: id, registration: `${id}-REG`, status: 'ACTIVE', max_capacity_kg: 500, current_load_kg: 200, reserved_kg: 100,
  available_capacity_kg: 200, active_assignments: 0, location: loc('FRESH'), ...o,
})
const req = (id, o = {}) => ({ request_id: id, status: 'PENDING_APPROVAL', priority: 'MEDIUM', source: 'SMART_BIN', latitude: 12.98, longitude: 77.65, estimated_quantity_kg: 180, created_at: '2026-12-20T09:00:00Z', ...o })
const asg = (id, truckId, requestId, o = {}) => ({ id, truck_id: truckId, status: 'ASSIGNED', reserved_kg: 180, request: { request_id: requestId }, ...o })

test('capacity bar segments: loaded, reserved, free add up and never overflow', () => {
  assert.deepEqual(F.capacitySegments(truck('A')), { loaded: 40, reserved: 20, free: 40 })
  const over = F.capacitySegments({ max_capacity_kg: 100, current_load_kg: 90, reserved_kg: 50 })
  assert.equal(over.loaded + over.reserved + over.free, 100)
  assert.deepEqual(F.capacitySegments({ max_capacity_kg: 0, current_load_kg: 0, reserved_kg: 0 }), { loaded: 0, reserved: 0, free: 100 })
})

test('free kg prefers the server value', () => {
  assert.equal(F.freeKg({ ...truck('A'), available_capacity_kg: 123 }), 123)
  assert.equal(F.freeKg({ max_capacity_kg: 500, current_load_kg: 200, reserved_kg: 100 }), 200)
})

test('GPS state is worded, not just coloured, and comes from the server value', () => {
  assert.deepEqual(F.freshnessInfo(loc('FRESH', 12)), { key: 'FRESH', label: 'Live GPS', detail: '12 s ago', tone: 'emerald' })
  assert.equal(F.freshnessInfo(loc('STALE', 400)).label, 'Stale GPS')
  assert.equal(F.freshnessInfo(loc('STALE', 400)).detail, '7 min ago')
  assert.equal(F.freshnessInfo(null).label, 'No GPS')
  assert.equal(F.freshnessInfo(loc('NO_FIX')).label, 'No GPS')
})

test('summary counts what the server returned', () => {
  const s = F.summarize({
    trucks: [truck('A'), truck('B', { location: loc('STALE', 500) }), truck('C', { status: 'MAINTENANCE', location: null })],
    requests: [req('DR-1'), req('DR-2', { status: 'NO_TRUCK_AVAILABLE' }), req('DR-3', { status: 'IN_PROGRESS' }), req('DR-4', { status: 'COLLECTED' })],
    assignments: [asg('a', 'A', 'DR-3'), asg('b', 'B', 'DR-4', { status: 'COMPLETED' })],
    assistance: [{ status: 'OPEN' }, { status: 'ACTIONED' }],
  })
  assert.deepEqual([s.trucks, s.active, s.unavailable, s.liveGps, s.gpsProblems], [3, 2, 1, 1, 2])
  assert.deepEqual([s.queued, s.noTruck, s.inProgress, s.activeAssignments, s.openAssistance], [2, 1, 1, 1, 1])
  assert.equal(s.committedPct, 60)          // only ACTIVE trucks: (300+300)/1000
  assert.equal(s.freeKg, 400)
  assert.equal(F.summarize({}).committedPct, 0)
})

test('queue order: priority first, then oldest', () => {
  const order = F.sortQueue([
    req('LOW-OLD', { priority: 'LOW', created_at: '2026-12-20T01:00:00Z' }),
    req('HIGH-NEW', { priority: 'HIGH', created_at: '2026-12-20T09:30:00Z' }),
    req('HIGH-OLD', { priority: 'HIGH', created_at: '2026-12-20T08:00:00Z' }),
    req('MED', { priority: 'MEDIUM' }),
  ]).map((r) => r.request_id)
  assert.deepEqual(order, ['HIGH-OLD', 'HIGH-NEW', 'MED', 'LOW-OLD'])
})

test('approval body always names the truck and carries the version the officer saw', () => {
  assert.deepEqual(F.approveBody({ recommendation_version: 4 }, 'TR-002'), { truck_id: 'TR-002', recommendation_version: 4 })
  assert.deepEqual(F.approveBody({}, 'TR-002'), { truck_id: 'TR-002' })
  assert.deepEqual(F.approveBody({ recommendation_version: 0 }, 'TR-002'), { truck_id: 'TR-002', recommendation_version: 0 })
})

test('only a 409 forces a reload of server state', () => {
  assert.equal(F.needsRefresh({ response: { status: 409 } }), true)
  assert.equal(F.needsRefresh({ response: { status: 403 } }), false)
  assert.equal(F.needsRefresh(new Error('network')), false)
})

test('staff may cancel bin and driver requests, never complaints (server enforces it too)', () => {
  assert.deepEqual(['SMART_BIN', 'DRIVER_ASSISTANCE', 'CITIZEN_COMPLAINT'].map((source) => F.staffMayCancel({ source })), [true, true, false])
})

test('a complaint request that lost its truck is recognised as re-approvable', () => {
  const list = [asg('a', 'A', 'DR-1', { status: 'CANCELLED' }), asg('b', 'B', 'DR-2')]
  assert.equal(F.hadCancelledAssignment('DR-1', list), true)
  assert.equal(F.hadCancelledAssignment('DR-2', list), false)
})

test('map model: trucks with a position, waiting requests, assignment and preview lines', () => {
  const model = F.mapModel({
    trucks: [truck('A'), truck('B', { location: loc('STALE', 900, 12.95, 77.60) }), truck('C', { location: null })],
    requests: [req('DR-1'), req('DR-2', { status: 'ASSIGNED' }), req('DR-3', { status: 'COLLECTED' }), req('DR-4', { latitude: 999 })],
    assignments: [asg('x', 'A', 'DR-2'), asg('y', 'B', 'DR-3', { status: 'COMPLETED' })],
    selectedTruck: 'A', selectedRequest: 'DR-1', previewTruck: 'B',
  })
  assert.deepEqual(model.trucks.map((t) => t.id), ['A', 'B'])            // C has no GPS: not drawn
  assert.deepEqual(model.requests.map((r) => r.id), ['DR-1', 'DR-2'])    // collected and invalid ones are not drawn
  assert.equal(model.trucks.find((t) => t.id === 'B').fresh.label, 'Stale GPS')
  assert.equal(model.trucks.find((t) => t.id === 'A').selected, true)
  assert.deepEqual(model.lines.map((l) => l.kind), ['assignment', 'preview'])
  assert.equal(model.empty, false)
  assert.equal(F.mapModel({}).empty, true)
})

test('polling merge keeps the last good data of a failed section and reports its error', () => {
  const first = mergeSnapshot({ loading: true, errors: {}, updatedAt: null }, { trucks: [1], requests: [2], errors: {} }, 1000)
  assert.deepEqual([first.trucks, first.requests, first.updatedAt, first.loading], [[1], [2], 1000, false])
  const second = mergeSnapshot(first, { trucks: [9], errors: { requests: 'down' } }, 2000)
  assert.deepEqual([second.trucks, second.requests, second.errors, second.updatedAt], [[9], [2], { requests: 'down' }, 2000])
  const third = mergeSnapshot(second, { errors: { trucks: 'down', requests: 'down' } }, 3000)
  assert.deepEqual([third.trucks, third.updatedAt], [[9], 2000])         // nothing refreshed: timestamp not advanced
})

// Every error code the UI explains must be one the backend can actually return.
const rpcPy = readFileSync(new URL('../../../backend/app/fleet/rpc.py', import.meta.url), 'utf8')
const routerCodes = readFileSync(new URL('../../../backend/app/fleet/routers/dispatch.py', import.meta.url), 'utf8')
test('every error hint matches a code the backend defines', () => {
  for (const code of Object.keys(C.ERROR_HINTS)) {
    assert.ok(rpcPy.includes(`"${code}"`) || routerCodes.includes(`"${code}"`), `${code} is not defined in the backend`)
  }
})

test('relative times', () => {
  const now = Date.parse('2026-12-20T10:00:00Z')
  assert.equal(F.sinceText('2026-12-20T09:57:00Z', now), '3 min ago')
  assert.equal(F.sinceText(null, now), '—')
  assert.equal(F.sinceText('2026-12-20T10:00:30Z', now), '0 s ago')   // clock skew never shows a negative age
})

// ---------------------------------------------------------------- driver portal helpers
const sql = readFileSync(new URL('../../../supabase/migrations/003_member2_fleet_operations.sql', import.meta.url), 'utf8')

test('the buttons a driver is shown match the legal transitions in the database function', () => {
  // v_ok := (p_to = 'ACCEPTED' and a.status = 'ASSIGNED') or (p_to = 'EN_ROUTE' and a.status in ('ASSIGNED', 'ACCEPTED')) ...
  const block = sql.match(/v_ok := ([\s\S]*?);\s*if not v_ok/)[1]
  const legal = {}
  for (const clause of block.split(/\bor\b\s*\n?/)) {
    const to = clause.match(/p_to = '([A-Z_]+)'/)?.[1]
    const from = [...(clause.match(/a\.status (?:=|in) \(?([^)]*?)\)?\s*\)?\s*$/)?.[1] ?? '').matchAll(/'([A-Z_]+)'/g)].map((m) => m[1])
    if (to) for (const f of from) (legal[f] ??= []).push(to)
  }
  const toAction = { ACCEPTED: 'accept', EN_ROUTE: 'enRoute', ARRIVED: 'arrive', DECLINED: 'decline' }
  for (const [status, targets] of Object.entries(legal)) {
    assert.deepEqual([...C.DRIVER_ACTIONS[status].filter((a) => a !== 'complete')].sort(), targets.map((t) => toAction[t]).sort(), status)
  }
  assert.deepEqual(Object.keys(legal).sort(), ['ACCEPTED', 'ASSIGNED', 'EN_ROUTE'])      // the statuses a driver can move FROM
  assert.deepEqual(C.DRIVER_ACTIONS.ARRIVED, ['complete'])       // only an ARRIVED assignment can be completed
  assert.match(sql, /a\.status <> 'ARRIVED' then\s+return public\.fleet_fail\('INVALID_TRANSITION', 'Only an arrived/)
})

test('actions per status', () => {
  assert.deepEqual(['ASSIGNED', 'ACCEPTED', 'EN_ROUTE', 'ARRIVED', 'COMPLETED', 'CANCELLED', 'DECLINED', undefined].map((status) => F.driverActionsFor({ status })),
    [['accept', 'enRoute', 'decline'], ['enRoute', 'decline'], ['arrive'], ['complete'], [], [], [], []])
  assert.deepEqual(['ASSIGNED', 'EN_ROUTE', 'ARRIVED', 'COMPLETED', 'DECLINED'].map(F.stepIndex), [0, 2, 3, 4, -1])
})

test('completion input check: positive weight, sane leftover, nothing about capacity', () => {
  assert.deepEqual(F.checkCompletion({ actual: '175', leftover: '' }), { ok: true, errors: {}, actual: 175, leftover: 0 })
  assert.equal(F.checkCompletion({ actual: '', leftover: '0' }).ok, false)
  assert.ok(F.checkCompletion({ actual: '0', leftover: '0' }).errors.actual)
  assert.ok(F.checkCompletion({ actual: '-5', leftover: '0' }).errors.actual)
  assert.ok(F.checkCompletion({ actual: 'abc', leftover: '0' }).errors.actual)
  assert.ok(F.checkCompletion({ actual: '100001', leftover: '0' }).errors.actual)
  assert.ok(F.checkCompletion({ actual: '10', leftover: '-1' }).errors.leftover)
  assert.ok(F.checkCompletion({ actual: '10', leftover: '5001' }).errors.leftover)
  assert.equal(F.checkCompletion({ actual: '99999', leftover: '5000' }).ok, true)      // 99,999 kg is the form's business only if the server accepts it
})

test('after "does not fit" the suggested split keeps the total the driver collected', () => {
  assert.deepEqual(F.splitForCapacity({ actual: '200', leftover: '0' }, 120), { actual: 120, leftover: 80 })
  assert.deepEqual(F.splitForCapacity({ actual: '150', leftover: '30' }, 120), { actual: 120, leftover: 60 })
  assert.deepEqual(F.splitForCapacity({ actual: '100', leftover: '0' }, 0), { actual: 0, leftover: 100 })
  assert.deepEqual(F.splitForCapacity({ actual: '10.1', leftover: '0.2' }, 5.05), { actual: 5.05, leftover: 5.25 })
})

test('help request kinds that need a kilogram figure (mirrors the DB constraint)', () => {
  assert.deepEqual(['EXTRA_WASTE', 'TRUCK_FULL', 'BREAKDOWN', 'OTHER'].map(F.assistanceNeedsKg), [true, true, false, false])
  assert.ok(readFileSync(new URL('../../../supabase/migrations/002_member2_fleet_dispatch.sql', import.meta.url), 'utf8').includes("kind not in ('EXTRA_WASTE', 'TRUCK_FULL') or estimated_extra_kg is not null"))
})

test('completion message tells the driver what happened, including leftovers and replays', () => {
  const text = F.completionMessage({ actual_kg: 120, truck: { available_capacity_kg: 80 }, leftover_request_id: 'DR-5100', idempotent_replay: false })
  assert.equal(text, 'Collection recorded: 120 kg added to your truck. 80 kg free now. The office was asked to arrange the leftover (DR-5100).')
  assert.ok(F.completionMessage({ actual_kg: 120, idempotent_replay: true }).includes('nothing was added twice'))
})

test('simulator results are described in words', () => {
  assert.equal(F.describeSimResult({ outcome: 'MOVED', remaining_m: 1500 }), 'moved toward its job, 1.5 km to go')
  assert.equal(F.describeSimResult({ outcome: 'HEARTBEAT', accepted: false }), 'reported its position (position refused by the server)')
  assert.equal(F.describeSimResult({ outcome: 'SOMETHING_NEW' }), 'something new')
})

// ---------------------------------------------------------------- geolocation helpers
const fix = (timestamp) => ({ coords: { latitude: 12.97, longitude: 77.64, accuracy: 8 }, timestamp })

test('a phone fix becomes the API body; a clock in the future is clamped, never sent as future', () => {
  const now = Date.parse('2026-12-20T10:00:00Z')
  assert.deepEqual(toGpsBody(fix(now - 5000), now), { latitude: 12.97, longitude: 77.64, recorded_at: '2026-12-20T09:59:55.000Z', source: 'DRIVER_PHONE' })
  assert.equal(toGpsBody(fix(now + 3600_000), now).recorded_at, '2026-12-20T10:00:00.000Z')
  assert.equal(toGpsBody(fix(undefined), now).recorded_at, '2026-12-20T10:00:00.000Z')
})

test('sending is throttled to one per ten seconds', () => {
  assert.equal(shouldSend(null, 1000), true)
  assert.equal(shouldSend(1000, 10999), false)
  assert.equal(shouldSend(1000, 11000), true)
})

test('geolocation errors map to plain words and the right state', () => {
  assert.equal(describeGeoError(1).status, 'denied')
  assert.match(describeGeoError(1).text, /blocked/)
  assert.deepEqual([2, 3, 99, undefined].map((c) => describeGeoError(c).status), ['unavailable', 'timeout', 'error', 'error'])
})

test('geolocation support check: needs the API and a secure page', () => {
  assert.equal(geoSupport({ geolocation: {} }, true).ok, true)
  assert.match(geoSupport({}, true).reason, /cannot share location/)
  assert.match(geoSupport({ geolocation: {} }, false).reason, /https/)
  assert.equal(geoSupport(undefined, true).ok, false)
})

test('a parked phone gets a keepalive well before the 120 s GPS freshness limit', () => {
  assert.ok(KEEPALIVE_MS <= 60000, 'keepalive must leave room inside the 120 s freshness window')
  assert.equal(needsKeepalive(1000, 1000 + KEEPALIVE_MS - 1), false)
  assert.equal(needsKeepalive(1000, 1000 + KEEPALIVE_MS), true)
  assert.equal(needsKeepalive(null, 5000), true, 'nothing sent yet (or the last send failed)')
})

test('the job being worked on is listed first, otherwise the server order is kept', () => {
  const t = (id, status) => ({ id, status })
  const sorted = F.tasksInWorkOrder([t('a', 'ASSIGNED'), t('b', 'ASSIGNED'), t('c', 'ARRIVED'), t('d', 'EN_ROUTE'), t('e', 'ACCEPTED')])
  assert.deepEqual(sorted.map((x) => x.id), ['c', 'd', 'e', 'a', 'b'])
  const input = [t('a', 'ASSIGNED')]
  F.tasksInWorkOrder(input)
  assert.equal(input.length, 1, 'does not mutate its input')
})
