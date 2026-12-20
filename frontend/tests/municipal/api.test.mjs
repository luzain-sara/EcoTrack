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
    calls.push({ method: config.method, url: config.url, params: config.params, auth: config.headers.Authorization, baseURL: config.baseURL })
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
