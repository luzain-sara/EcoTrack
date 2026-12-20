// API integration: runs the REAL fleetApi + axios instance against a fake network adapter, so these
// tests prove which URL / method / body every dashboard action sends and how errors are explained.
import react from '@vitejs/plugin-react'
import assert from 'node:assert/strict'
import { before, beforeEach, test } from 'node:test'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { build } from 'vite'

const at = (file) => fileURLToPath(new URL(file, import.meta.url))
const outDir = at('../../node_modules/.cache/fleet-api-test')
let m
let calls
let respond

before(async () => {
  await build({
    configFile: false, logLevel: 'error', root: at('../..'),
    plugins: [react(), { name: 'fleet-api-stubs', enforce: 'pre', resolveId(source) { if (/(^|\/)supabase$/.test(source) && !source.includes('@supabase')) return at('./stubs/supabase.js') } }],
    build: { ssr: at('./apiEntry.js'), outDir, emptyOutDir: true, rollupOptions: { output: { entryFileNames: 'entry.mjs' } } },
  })
  m = await import(pathToFileURL(`${outDir}/entry.mjs`))
  m.api.defaults.adapter = async (config) => {
    calls.push({ method: config.method, url: config.url, params: config.params, data: config.data ? JSON.parse(config.data) : undefined, auth: config.headers.Authorization })
    const result = respond(config)
    if (result.status >= 400) {
      const error = new Error(`status ${result.status}`)
      error.response = { status: result.status, data: result.data }
      throw error
    }
    return { data: result.data, status: result.status ?? 200, statusText: 'OK', headers: {}, config }
  }
})
beforeEach(() => { calls = []; respond = () => ({ status: 200, data: {} }) })

test('read calls are GETs with the logged-in token and nothing else', async () => {
  await m.fleetApi.trucks(); await m.fleetApi.requests(); await m.fleetApi.assignments(); await m.fleetApi.assistance(); await m.fleetApi.drivers()
  assert.deepEqual(calls.map((c) => `${c.method} ${c.url}`),
    ['get /fleet/trucks', 'get /dispatch/requests', 'get /fleet/assignments', 'get /fleet/assistance-requests', 'get /fleet/drivers'])
  assert.ok(calls.every((c) => c.auth === 'Bearer test-token'))
  assert.deepEqual(calls[1].params, { limit: 100 })
})

test('loading the dashboard NEVER requests a recommendation (that call is a server-side write)', async () => {
  await m.loadSnapshot()
  assert.equal(calls.length, 4)
  assert.ok(calls.every((c) => c.method === 'get'), 'a poll must only read')
  assert.ok(!calls.some((c) => c.url.includes('recommendation') || c.url.includes('approve')))
})

test('one failing list does not blank the others', async () => {
  respond = (config) => (config.url === '/fleet/assignments'
    ? { status: 503, data: { detail: 'The fleet database is unavailable', code: 'DATABASE_UNAVAILABLE' } }
    : { status: 200, data: [{ id: 1 }] })
  const snapshot = await m.loadSnapshot()
  assert.deepEqual(Object.keys(snapshot).sort(), ['assistance', 'errors', 'requests', 'trucks'])
  assert.match(snapshot.errors.assignments, /unavailable/)
})

test('recommendation refresh is an explicit POST without a body', async () => {
  await m.fleetApi.recommend('DR-5001')
  assert.deepEqual([calls[0].method, calls[0].url, calls[0].data], ['post', '/dispatch/requests/DR-5001/recommendation', undefined])
})

test('approval names the truck and the recommendation version the officer saw', async () => {
  await m.fleetApi.approve('DR-5001', { truck_id: 'TR-002', recommendation_version: 3 })
  assert.deepEqual([calls[0].method, calls[0].url, calls[0].data],
    ['post', '/dispatch/requests/DR-5001/approve', { truck_id: 'TR-002', recommendation_version: 3 }])
})

test('ids are URL-encoded so a crafted id cannot change the path', async () => {
  await m.fleetApi.updateTruck('TR-1/../x', { status: 'OFFLINE' })
  assert.equal(calls[0].url, '/fleet/trucks/TR-1%2F..%2Fx')
})

test('management calls send exactly the changed fields', async () => {
  await m.fleetApi.updateTruck('TR-002', { driver_id: null })
  await m.fleetApi.updateTruck('TR-002', { status: 'MAINTENANCE', cancel_assignments: true })
  await m.fleetApi.adjustLoad('TR-002', { new_load_kg: 0, reason: 'emptied' })
  await m.fleetApi.cancelAssignment('abc', 'driver unwell')
  await m.fleetApi.cancelRequest('DR-5002', 'duplicate')
  assert.deepEqual(calls.map((c) => [c.method, c.url, c.data]), [
    ['patch', '/fleet/trucks/TR-002', { driver_id: null }],
    ['patch', '/fleet/trucks/TR-002', { status: 'MAINTENANCE', cancel_assignments: true }],
    ['post', '/fleet/trucks/TR-002/load-adjustment', { new_load_kg: 0, reason: 'emptied' }],
    ['post', '/fleet/assignments/abc/cancel', { reason: 'driver unwell' }],
    ['post', '/dispatch/requests/DR-5002/cancel', { reason: 'duplicate' }],
  ])
})

const failure = (status, code, detail) => ({ response: { status, data: { code, detail } } })

test('known error codes get a plain-language hint; others show the server message', () => {
  assert.match(m.fleetErrorMessage(failure(409, 'STALE_RECOMMENDATION', 'x')), /changed after you loaded/)
  assert.match(m.fleetErrorMessage(failure(409, 'INSUFFICIENT_CAPACITY', 'x')), /free capacity/)
  assert.match(m.fleetErrorMessage(failure(403, 'APPROVAL_VIA_SOURCE_REQUIRED', 'x')), /complaint review page/)
  assert.equal(m.fleetErrorMessage(failure(409, 'TRUCK_HAS_ACTIVE_ASSIGNMENTS', 'This truck has active assignments; cancel them')), 'This truck has active assignments; cancel them')
  assert.match(m.fleetErrorMessage({ code: 'ERR_NETWORK', message: 'x' }), /Cannot reach the server/)
})

// ---------------------------------------------------------------- driver portal + simulator
test('driver actions hit the driver routes with the right verb, path and body', async () => {
  await m.fleetApi.driverMe()
  await m.fleetApi.driverAccept('a1'); await m.fleetApi.driverEnRoute('a1'); await m.fleetApi.driverArrive('a1')
  await m.fleetApi.driverDecline('a2', 'tyre burst'); await m.fleetApi.driverDecline('a3')
  await m.fleetApi.driverComplete('a1', { actual_kg: 120, leftover_kg: 5 })
  await m.fleetApi.driverAssistance({ assignment_id: 'a1', kind: 'EXTRA_WASTE', estimated_extra_kg: 60 })
  await m.fleetApi.driverUnload({ new_load_kg: 0, reason: 'Unloaded at depot' })
  await m.fleetApi.driverLocation({ latitude: 12.97, longitude: 77.6, recorded_at: '2026-12-20T10:00:00.000Z', source: 'DRIVER_PHONE' })
  assert.deepEqual(calls.map((c) => [c.method, c.url, c.data]), [
    ['get', '/driver/me', undefined],
    ['post', '/driver/assignments/a1/accept', undefined], ['post', '/driver/assignments/a1/en-route', undefined], ['post', '/driver/assignments/a1/arrive', undefined],
    ['post', '/driver/assignments/a2/decline', { reason: 'tyre burst' }], ['post', '/driver/assignments/a3/decline', {}],
    ['post', '/driver/assignments/a1/complete', { actual_kg: 120, leftover_kg: 5 }],
    ['post', '/driver/assistance', { assignment_id: 'a1', kind: 'EXTRA_WASTE', estimated_extra_kg: 60 }],
    ['post', '/driver/truck/unload', { new_load_kg: 0, reason: 'Unloaded at depot' }],
    ['post', '/driver/location', { latitude: 12.97, longitude: 77.6, recorded_at: '2026-12-20T10:00:00.000Z', source: 'DRIVER_PHONE' }],
  ])
  assert.ok(calls.every((c) => c.auth === 'Bearer test-token'))
})

test('driver ids are URL-encoded', async () => {
  await m.fleetApi.driverAccept('../../fleet/trucks')
  assert.equal(calls[0].url, '/driver/assignments/..%2F..%2Ffleet%2Ftrucks/accept')
})

test('the driver poll is one read-only call and keeps working when it fails', async () => {
  respond = () => ({ status: 200, data: { driver: { id: 'u' }, truck: null, tasks: [], history: [], open_assistance: [] } })
  const ok = await m.loadDriverSnapshot()
  assert.deepEqual(Object.keys(ok).sort(), ['errors', 'me'])
  assert.deepEqual(calls.map((c) => `${c.method} ${c.url}`), ['get /driver/me'])
  respond = () => ({ status: 403, data: { detail: 'Only drivers can do this', code: 'FORBIDDEN' } })
  const bad = await m.loadDriverSnapshot()
  assert.equal(bad.me, undefined)
  assert.equal(bad.errors.me, 'Only drivers can do this')
})

test('"does not fit" and "task gone" errors are explained, and the server numbers stay available', () => {
  assert.match(m.fleetErrorMessage(failure(409, 'LOAD_EXCEEDS_CAPACITY', 'x')), /Enter what fits/)
  // driver wording is opt-in, so the dashboard never shows driver instructions
  assert.match(m.fleetErrorMessage(failure(404, 'ASSIGNMENT_NOT_FOUND', 'x'), m.DRIVER_HINTS), /no longer on your truck/)
  assert.match(m.fleetErrorMessage(failure(404, 'TRUCK_NOT_FOUND', 'x'), m.DRIVER_HINTS), /linked to your account/)
  assert.doesNotMatch(m.fleetErrorMessage(failure(404, 'TRUCK_NOT_FOUND', 'Truck not found')), /your account|your truck/)
  assert.doesNotMatch(m.fleetErrorMessage(failure(404, 'ASSIGNMENT_NOT_FOUND', 'Assignment not found')), /your truck/)
  assert.match(m.fleetErrorMessage(failure(409, 'INVALID_TRANSITION', 'x')), /not allowed from the current status/)
  assert.match(m.fleetErrorMessage(failure(422, 'TIMESTAMP_IN_FUTURE', 'x'), m.DRIVER_HINTS), /clock/)
})

test('simulator calls: status is a GET, a tick names its trucks and never carries a key', async () => {
  await m.fleetApi.simulatorStatus()
  await m.fleetApi.simulatorTick({ truck_ids: ['DM-001'], step_m: 250, heartbeat_only: false })
  assert.deepEqual(calls.map((c) => [c.method, c.url, c.data]), [
    ['get', '/fleet/simulator/status', undefined],
    ['post', '/fleet/simulator/tick', { truck_ids: ['DM-001'], step_m: 250, heartbeat_only: false }],
  ])
  assert.ok(calls.every((c) => c.auth === 'Bearer test-token'))
})
