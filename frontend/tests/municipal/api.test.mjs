// API connectivity of the municipal dashboard: runs the REAL axios instance and the dashboard's real loader against a
// fake network adapter, so these tests prove which URL, method and credentials each section sends, and how the
// answers (including failures) are turned into rows. Nothing here touches a server, a database or a key.
import react from '@vitejs/plugin-react'
import assert from 'node:assert/strict'
import { before, beforeEach, test } from 'node:test'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { build } from 'vite'

const at = (file) => fileURLToPath(new URL(file, import.meta.url))
const outDir = at('../../node_modules/.cache/municipal-api-test')
let m
let calls
let respond

before(async () => {
  await build({
    configFile: false, logLevel: 'error', root: at('../..'),
    plugins: [react(), { name: 'municipal-api-stubs', enforce: 'pre', resolveId(source) { if (/(^|\/)supabase$/.test(source) && !source.includes('@supabase')) return at('./stubs/supabase.js') } }],
    build: { ssr: at('./apiEntry.js'), outDir, emptyOutDir: true, rollupOptions: { output: { entryFileNames: 'entry.mjs' } } },
  })
  m = await import(pathToFileURL(`${outDir}/entry.mjs`))
  m.api.defaults.adapter = async (config) => {
    calls.push({ method: config.method, url: config.url, params: config.params, data: config.data, auth: config.headers.Authorization, baseURL: config.baseURL })
    const result = respond(config)
    if (result.status >= 400) {
      const error = new Error(`status ${result.status}`)
      error.response = { status: result.status, data: result.data }
      throw error
    }
    return { data: result.data, status: result.status ?? 200, statusText: 'OK', headers: {}, config }
  }
})
beforeEach(() => { calls = []; respond = () => ({ data: [] }) })

const TRUCK = { truck_id: 'TR-001', registration: 'KA-01', status: 'ACTIVE', activity: 'EN_ROUTE', max_capacity_kg: 500, current_load_kg: 250, utilization_pct: 50, active_assignments: 2, driver_name: 'D', home_area: 'Ulsoor', location: { freshness: 'FRESH' } }

test('the complaints section asks the admin endpoint for the latest 100, with the logged-in admin token', async () => {
  respond = () => ({ data: { items: [], total: 0 } })
  await m.api.get(m.COMPLAINTS_URL)
  assert.equal(m.COMPLAINTS_URL, '/admin/complaints?limit=100')
  assert.deepEqual(calls.map((c) => [c.method, c.url, c.auth]), [['get', '/admin/complaints?limit=100', 'Bearer test-admin-token']])
  assert.ok(calls[0].baseURL.endsWith('/api'), calls[0].baseURL)
})

test('the fleet poll reads trucks and assignments only (two GETs), authorised the same way', async () => {
  respond = (c) => ({ data: c.url === '/fleet/trucks' ? [TRUCK] : [] })
  const snapshot = await m.loadMunicipalFleet()
  assert.deepEqual(calls.map((c) => [c.method, c.url, c.params?.limit, c.auth]).sort(),
    [['get', '/fleet/assignments', 100, 'Bearer test-admin-token'], ['get', '/fleet/trucks', undefined, 'Bearer test-admin-token']])
  assert.deepEqual(Object.keys(snapshot).sort(), ['assignments', 'errors', 'trucks'])
  assert.deepEqual(snapshot.errors, {})
  assert.ok(calls.every((c) => c.method === 'get'), 'the dashboard never writes to the fleet service')
})

test('one failing fleet list does not hide the other', async () => {
  respond = (c) => c.url === '/fleet/trucks' ? { status: 503, data: { detail: 'Fleet module needs migration 006', code: 'MIGRATION_REQUIRED' } } : { data: [] }
  const snapshot = await m.loadMunicipalFleet()
  assert.ok(!('trucks' in snapshot) && Array.isArray(snapshot.assignments))
  assert.match(snapshot.errors.trucks, /./)
  assert.ok(!snapshot.errors.assignments)
})

test('a 403 (a non-admin token) is reported, not turned into data', async () => {
  respond = () => ({ status: 403, data: { detail: 'Administrator access required' } })
  const snapshot = await m.loadMunicipalFleet()
  assert.ok(!snapshot.trucks && !snapshot.assignments)
  assert.match(snapshot.errors.trucks, /Administrator access required/)
})

test('complaint rows keep the review link, the real category wording and a placeholder for a missing citizen', () => {
  const [row] = m.complaintRows([{ id: 'abc', tracking_id: 'BLR-CMP-9', category: 'MISSED_COLLECTION', address: 'Lane 4', area: 'Jayanagar', priority: 'MEDIUM', status: 'UNDER_REVIEW', created_at: '2026-12-10T10:00:00+00:00', citizen: null }])
  assert.deepEqual([row.id, row.detailPath, row.category, row.priority, row.status, row.bucket, row.citizen, row.location],
    ['BLR-CMP-9', '/admin/complaints/abc', 'Missed garbage collection', 'Medium', 'Under review', 'open', 'Unknown citizen', 'Lane 4'])
})

test('complaint statistics: rejected and duplicate complaints do not count against the resolution rate', () => {
  const s = m.complaintStats([{ status: 'RESOLVED' }, { status: 'RESOLVED' }, { status: 'IN_PROGRESS' }, { status: 'REJECTED' }, { status: 'DUPLICATE' }], 40)
  assert.deepEqual([s.total, s.loaded, s.open, s.progress, s.resolved, s.closed, s.resolutionPct], [40, 5, 0, 1, 2, 2, 67])
  assert.equal(m.complaintStats([]).resolutionPct, null)
  assert.equal(m.complaintStats([{ status: 'REJECTED' }]).resolutionPct, null)
})

test('truck status wording: maintenance and offline win; otherwise the activity decides', () => {
  const s = (status, activity) => m.truckDisplayStatus({ status, activity })
  assert.deepEqual([s('ACTIVE', 'IDLE'), s('ACTIVE', 'EN_ROUTE'), s('ACTIVE', 'AT_SITE'), s('MAINTENANCE', 'EN_ROUTE'), s('OFFLINE', 'IDLE'), s('UNAVAILABLE', 'IDLE')],
    ['Available', 'On Route', 'At Site', 'Maintenance', 'Offline', 'Unavailable'])
})

test('truck rows never carry a phone number, and say plainly what is missing', () => {
  const [row] = m.truckRows([{ ...TRUCK, driver_name: null, home_area: null, location: null, active_assignments: 0, activity: 'IDLE', utilization_pct: undefined }])
  assert.equal(row.driver, 'No driver linked')
  assert.equal(row.area, '—')
  assert.equal(row.route, 'No active job')
  assert.equal(row.gps, 'No GPS')
  assert.equal(row.load, 0)
  assert.ok(!('phone' in row))
  assert.equal(m.truckRows([TRUCK])[0].route, '2 active jobs, en route')
})

test('history keeps only completed jobs, newest first, and says "—" where no weight was reported', () => {
  const rows = m.historyRows([
    { id: 'aaaaaaaa-1', status: 'COMPLETED', actual_kg: null, completed_at: '2026-12-01T00:00:00Z', truck_id: 'TR-1', request: { request_id: 'DR-1', source: 'SMART_BIN', source_id: 'BIN-9' } },
    { id: 'bbbbbbbb-2', status: 'COMPLETED', actual_kg: 12, leftover_kg: 0, completed_at: '2026-12-02T00:00:00Z', truck_id: 'TR-2', request: { request_id: 'DR-2', source: 'DRIVER_ASSISTANCE', source_id: 'x', reference: null } },
    { id: 'cccccccc-3', status: 'DECLINED', request: { request_id: 'DR-3' } },
  ])
  assert.deepEqual(rows.map((r) => [r.id, r.bin, r.weight]), [['DR-2', 'DR-2', '12 kg'], ['DR-1', 'BIN-9', '—']])
})

test('history statistics count today by the local calendar day and open jobs by status', () => {
  const now = Date.parse('2026-12-20T12:00:00')
  const s = m.historyStats([
    { status: 'COMPLETED', actual_kg: 10.5, completed_at: '2026-12-20T08:00:00' }, { status: 'COMPLETED', actual_kg: 4, completed_at: '2026-12-19T08:00:00' },
    { status: 'ASSIGNED' }, { status: 'EN_ROUTE' }, { status: 'CANCELLED' },
  ], now)
  assert.deepEqual([s.recorded, s.wasteKg, s.today, s.open], [2, 14.5, 1, 2])
})

// ---------------------------------------------------------------- Member 1's smart bin backend
const BIN = { bin_id: 'IND-101', label: 'Lamp post', area: 'Indiranagar', latitude: 12.97, longitude: 77.64, capacity_kg: 40, rated_kg: 10, fill_level_percent: 40, weight_kg: 6.5,
  seconds_since_last_reading: 20, online: true, stale: false, status: 'NORMAL', has_data: true, weight_alarm: false, open_alerts: 0, report_interval_seconds: 30 }

test('the bin poll reads the bin list, the open alerts and the latest resolved ones (three GETs, admin token)', async () => {
  respond = (c) => ({ data: c.url === '/smart-bins' ? { items: [BIN], total: 1 } : { items: [], total: 0 } })
  const snapshot = await m.loadSmartBins()
  assert.deepEqual(calls.map((c) => [c.method, c.url, c.params?.status, c.params?.limit, c.auth]),
    [['get', '/smart-bins', undefined, undefined, 'Bearer test-admin-token'], ['get', '/smart-bins/alerts', 'OPEN', 200, 'Bearer test-admin-token'], ['get', '/smart-bins/alerts', 'RESOLVED', 20, 'Bearer test-admin-token']])
  assert.deepEqual(Object.keys(snapshot).sort(), ['alerts', 'bins', 'errors', 'resolved'])
  assert.deepEqual(snapshot.errors, {})
  assert.ok(calls.every((c) => c.method === 'get'), 'polling never writes')
})

test('a failing alert list does not hide the bins, and each failure keeps its own message', async () => {
  respond = (c) => c.url === '/smart-bins/alerts' ? { status: 502, data: { detail: 'The database service returned an error' } } : { data: { items: [BIN], total: 1 } }
  const snapshot = await m.loadSmartBins()
  assert.ok(snapshot.bins && !snapshot.alerts && !snapshot.resolved)
  assert.match(snapshot.errors.alerts, /database service returned an error/)
  assert.ok(!snapshot.errors.bins)
})

test('a 403 (a non-admin token) or an unreachable service is reported, never turned into bins', async () => {
  respond = () => ({ status: 403, data: { detail: 'Administrator access required' } })
  const snapshot = await m.loadSmartBins()
  assert.ok(!snapshot.bins)
  assert.match(snapshot.errors.bins, /Administrator access required/)
})

test('Resolve sends one POST to the alert, with the admin token, and an optional note', async () => {
  respond = () => ({ data: { id: 'al-1', status: 'RESOLVED' } })
  await m.resolveAlert('al-1')
  await m.resolveAlert('al-2', 'emptied by crew')
  assert.deepEqual(calls.map((c) => [c.method, c.url, c.auth]), [['post', '/smart-bins/alerts/al-1/resolve', 'Bearer test-admin-token'], ['post', '/smart-bins/alerts/al-2/resolve', 'Bearer test-admin-token']])
  assert.ok(!calls.some((c) => /device|key|secret/i.test(JSON.stringify(c))))
})

test('a failed Resolve rejects with the server message (the dashboard shows it, the alert stays open)', async () => {
  respond = () => ({ status: 404, data: { detail: 'Alert not found', code: 'ALERT_NOT_FOUND' } })
  await assert.rejects(m.resolveAlert('nope'), (error) => error.response.status === 404)
})

test('an alert id is escaped in the URL', async () => {
  respond = () => ({ data: {} })
  await m.resolveAlert('a/b?c')
  assert.equal(calls[0].url, '/smart-bins/alerts/a%2Fb%3Fc/resolve')
})

test('analytics asks for the chosen period only', async () => {
  respond = () => ({ data: { daily: [] } })
  await m.binsApi.analytics(30)
  assert.deepEqual([calls[0].url, calls[0].params], ['/smart-bins/analytics', { days: 30 }])
})

test('bin rows: states, offline and never-reported bins, units, and no invented numbers', () => {
  const rows = m.binRows([
    BIN,
    { ...BIN, bin_id: 'B2', status: 'OFFLINE', online: false, stale: true, seconds_since_last_reading: 7200, weight_kg: 5.123456 },
    { ...BIN, bin_id: 'B3', status: 'NO_DATA', online: false, has_data: false, fill_level_percent: null, weight_kg: null, seconds_since_last_reading: null, area: null, latitude: null, longitude: null },
    { ...BIN, bin_id: 'B4', status: 'CRITICAL', weight_alarm: true, open_alerts: 2 },
  ])
  assert.deepEqual(rows.map((r) => r.status), ['Normal', 'Offline', 'No data', 'Critical'])
  assert.deepEqual(rows.map((r) => r.time), ['20 s ago', '2 h ago', 'never', '20 s ago'])
  assert.equal(rows[1].weight, 5.12)
  assert.deepEqual([rows[2].fill, rows[2].weight, rows[2].online, rows[2].hasData, rows[2].area, rows[2].lat], [null, null, false, false, '—', null])
  assert.deepEqual([rows[3].weightAlarm, rows[3].openAlerts], [true, 2])
  assert.equal(m.statusWord('SOMETHING_NEW'), 'No data', 'an unknown state is never shown as healthy')
})

test('bin statistics count every state, and the monitored weight ignores bins that are not reporting', () => {
  const rows = m.binRows([BIN, { ...BIN, bin_id: 'B2', status: 'WARNING', weight_kg: 3.5, open_alerts: 1 }, { ...BIN, bin_id: 'B3', status: 'OFFLINE', online: false, weight_kg: 9 }, { ...BIN, bin_id: 'B4', status: 'NO_DATA', online: false, weight_kg: null }])
  assert.deepEqual(m.binStats(rows), { total: 4, normal: 1, warning: 1, critical: 0, offline: 1, noData: 1, online: 2, openAlerts: 1 })
  assert.equal(m.monitoredKg(rows), 10)
  assert.deepEqual(m.areaCounts(rows), [{ area: 'Indiranagar', bins: 4 }])
})

test('alert rows: type decides the label, resolved alerts are marked, unknown severities stay a warning', () => {
  const base = { id: 'x', bin_id: 'B1', bin_label: 'Lamp', area: 'Ulsoor', status: 'OPEN', message: 'msg', opened_at: '2026-12-20T09:00:00+00:00' }
  const now = Date.parse('2026-12-20T09:30:00Z')
  const rows = m.alertRows([
    { ...base, alert_type: 'FILL_CRITICAL', severity: 'CRITICAL' }, { ...base, alert_type: 'FILL_WARNING', severity: 'WARNING' }, { ...base, alert_type: 'OFFLINE', severity: 'WARNING' },
    { ...base, alert_type: 'WEIGHT_NEAR_RATING', severity: 'WARNING' }, { ...base, alert_type: 'FILL_WARNING', severity: 'ODD' }, { ...base, alert_type: 'FILL_WARNING', severity: 'WARNING', status: 'RESOLVED' },
  ], now)
  assert.deepEqual(rows.map((r) => r.level), ['Critical', 'Warning', 'Offline', 'Sensor fault', 'Warning', 'Warning'])
  assert.deepEqual(rows.map((r) => r.resolved), [false, false, false, false, false, true])
  assert.equal(rows[0].time, '30 min ago')
  assert.equal(rows[0].area, 'Ulsoor · Lamp')
})

test('analytics helpers: daily series and availability only over bins that have reported', () => {
  const analytics = { daily: [{ date: '2026-12-19', readings: 10, average_fill_percent: 50, max_fill_percent: 80 }], bins: [{ readings: 10, availability_percent: 90 }, { readings: 5, availability_percent: 70 }, { readings: 0, availability_percent: 0 }] }
  assert.deepEqual(m.dailySeries(analytics), [{ day: '19 Dec', average: 50, peak: 80, readings: 10 }])
  assert.equal(m.availabilityPct(analytics), 80)
  assert.equal(m.availabilityPct({ bins: [] }), null)
  assert.deepEqual(m.dailySeries(null), [])
})

test('relative times', () => {
  assert.deepEqual([5, 45, 300, 7200, 400000].map(m.ago), ['just now', '45 s ago', '5 min ago', '2 h ago', '5 d ago'])
  assert.equal(m.ago(null), 'never')
  assert.equal(m.ago(Number.NaN), 'never')
})


test('the collection poll is one GET of the collections list with the admin token, and it never writes', async () => {
  respond = () => ({ data: { items: [], total: 0, integration: { enabled: false } } })
  const snapshot = await m.loadCollections()
  assert.deepEqual(calls.map((c) => [c.method, c.url, c.auth]), [['get', '/smart-bins/collections', 'Bearer test-admin-token']])
  assert.deepEqual(Object.keys(snapshot).sort(), ['collections', 'errors'])
})

test('a failing collection poll reports its own error and never throws', async () => {
  respond = () => ({ status: 502, data: { detail: 'The database service returned an error' } })
  const snapshot = await m.loadCollections()
  assert.ok(!snapshot.collections)
  assert.match(snapshot.errors.collections, /database service returned an error/)
})

test('request, retry and cancel are single POSTs to the bin with an escaped id and the admin token', async () => {
  respond = () => ({ data: { stage: 'WAITING_TO_SEND' } })
  await m.requestCollection('IND/1?x')
  await m.requestCollection('IND-2')
  await m.retryCollection('IND-2')
  await m.cancelCollection('IND-2', 'not needed')
  await m.rearmCollection('IND-2')
  assert.deepEqual(calls.map((c) => [c.method, c.url, c.auth]), [
    ['post', '/smart-bins/IND%2F1%3Fx/collection', 'Bearer test-admin-token'], ['post', '/smart-bins/IND-2/collection', 'Bearer test-admin-token'],
    ['post', '/smart-bins/IND-2/collection/retry', 'Bearer test-admin-token'], ['post', '/smart-bins/IND-2/collection/cancel', 'Bearer test-admin-token'],
    ['post', '/smart-bins/IND-2/collection/rearm', 'Bearer test-admin-token']])
  assert.deepEqual(JSON.parse(calls[0].data ?? '{}'), {})
  assert.deepEqual(JSON.parse(calls[1].data ?? '{}'), {}, 'without an entry the body is empty: the bin\'s sensor weight is used and nothing is defaulted')
  assert.deepEqual(JSON.parse(calls[4].data), { confirm_no_related_work: true })
  assert.ok(!calls.some((c) => /estimated_quantity/.test(c.data ?? '')))
})

test('an official\'s measured quantity is sent with its confirmation, validated first, and never defaulted', async () => {
  respond = () => ({ data: { stage: 'WAITING_TO_SEND' } })
  await m.requestCollection('IND-2', { quantity: '12.345', confirmed: true, note: '  depot scale  ' })
  assert.deepEqual(JSON.parse(calls[0].data), { measured_quantity_kg: 12.35, confirm_measured: true, note: 'depot scale' })
  await m.requestCollection('IND-2', { quantity: '7', confirmed: true })
  assert.deepEqual(JSON.parse(calls[1].data), { measured_quantity_kg: 7, confirm_measured: true }, 'no note key when there is no note')
  const before = calls.length
  for (const bad of [{ quantity: '', confirmed: true }, { quantity: '0', confirmed: true }, { quantity: '0.009', confirmed: true }, { quantity: '2000.01', confirmed: true },
    { quantity: '-3', confirmed: true }, { quantity: 'abc', confirmed: true }, { quantity: '1e3', confirmed: true }, { quantity: '12', confirmed: false }, { quantity: '12' }]) {
    assert.throws(() => m.requestCollection('IND-2', bad), Error, JSON.stringify(bad))
  }
  assert.equal(calls.length, before, 'nothing invalid reaches the server')
  assert.ok(calls.every((c) => !/120/.test(c.data ?? '')))
})

test('the measured quantity is checked like the fleet checks it: 0.01 to 2000, two decimals, digits only', () => {
  const cases = [['0.01', 0.01], ['2000', 2000], ['12.5', 12.5], ['12.345', 12.35], ['  7 ', 7], ['0.014', 0.01], ['0.015', 0.02]]
  for (const [text, value] of cases) assert.equal(m.measuredQuantity(text), value, text)
  for (const text of ['', ' ', '0', '0.00', '0.009', '2000.01', '5000', '-1', 'x', '1e2', '1,5', '١٢', null, undefined]) assert.equal(m.measuredQuantity(text), null, String(text))
})

test('a held request keeps its follow-up facts in the row and is counted apart from failures', () => {
  const rows = m.collectionRows([{ cycle_id: 'a', bin_id: 'B1', cycle_key: 'B1-C1', state: 'PENDING_SEND', stage: 'BLOCKED_BY_FOLLOW_UP', stage_label: 'Waiting for earlier follow-up work to close',
    needs_attention: false, can_retry: true, can_cancel: true, follow_up: { blocked: true, since: '2026-12-20T10:00:00+00:00', checks: 2, next_check_at: '2026-12-20T10:02:00+00:00' }, send: { attempts: 0 } },
  { cycle_id: 'b', bin_id: 'B2', cycle_key: 'B2-C1', state: 'FAILED', stage: 'SEND_FAILED', needs_attention: true, can_retry: true, can_cancel: true, send: { attempts: 8 } }])
  assert.deepEqual([rows[0].blocked, rows[0].blockedChecks, rows[0].tone, rows[1].blocked, rows[1].tone], [true, 2, 'wait', false, 'bad'])
  assert.deepEqual([m.collectionStats(rows).blocked, m.collectionStats(rows).failed, m.collectionStats(rows).needsAttention], [1, 1, 1])
})

test('the dashboard has no way to approve a truck or call the fleet directly', async () => {
  const names = Object.keys(m.binsApi)
  assert.ok(!names.some((n) => /approve|assign/i.test(n)), names.join())
  respond = () => ({ data: {} })
  await m.requestCollection('B1'); await m.retryCollection('B1'); await m.cancelCollection('B1', 'x'); await m.rearmCollection('B1')
  assert.ok(calls.every((c) => c.url.startsWith('/smart-bins/')), 'only the smart bin service is called')
})

test('collection rows keep the figures the dashboard shows, with no invented values', async () => {
  const rows = m.collectionRows([{ cycle_id: 'c1', cycle_key: 'B1-C1', bin_id: 'B1', state: 'PENDING_SEND', stage: 'SEND_FAILED', stage_label: 'Could not be sent', needs_attention: true, estimated_quantity_kg: 36, can_retry: true, send: { attempts: 8, max_attempts: 8 } }])
  assert.equal(rows[0].tone, 'bad'); assert.equal(rows[0].kg, 36); assert.equal(rows[0].fleetId, null); assert.equal(rows[0].truck, null); assert.equal(rows[0].canRetry, true)
  const stats = m.collectionStats(rows)
  assert.equal(stats.failed, 1); assert.equal(stats.needsAttention, 1); assert.equal(stats.open, 1)
  assert.deepEqual(m.collectionRows(), [])
})

test('a collected request that waits for an official carries the re-arm state and is counted', async () => {
  const rows = m.collectionRows([{ cycle_id: 'c2', cycle_key: 'B1-C1', bin_id: 'B1', state: 'COLLECTED', stage: 'COLLECTED', rearm: { held: true, can_confirm: false } },
    { cycle_id: 'c3', cycle_key: 'B2-C1', bin_id: 'B2', state: 'COLLECTED', stage: 'COLLECTED', rearm: { held: true, can_confirm: true } },
    { cycle_id: 'c4', cycle_key: 'B3-C1', bin_id: 'B3', state: 'ACTIVE', stage: 'ASSIGNED' }])
  assert.deepEqual(rows.map((r) => [r.rearmHeld, r.canConfirmRearm]), [[true, false], [true, true], [false, false]])
  assert.equal(m.collectionStats(rows).awaitingRearm, 2)
})
