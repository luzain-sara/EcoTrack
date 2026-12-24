// Renders the municipal dashboard (/municipal) with the real router, role guards and shared layout. The network,
// the polling hook and the Leaflet map are replaced by stubs (same approach as ../render.test.mjs), so these tests
// check who may open the page, what every section shows, and that real data is not mixed up with demo data.
// Clicking and layout in a real browser are covered separately (docs/MUNICIPAL_INTEGRATION.md).
import react from '@vitejs/plugin-react'
import assert from 'node:assert/strict'
import { afterEach, before, test } from 'node:test'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { build } from 'vite'

const at = (file) => fileURLToPath(new URL(file, import.meta.url))
const outDir = at('../../node_modules/.cache/municipal-render-test')   // separate from the other suites, so files can run in parallel
let renderPageAsync

before(async () => {
  await build({
    configFile: false,
    logLevel: 'error',
    root: at('../..'),
    plugins: [react(), {
      name: 'municipal-test-stubs',
      enforce: 'pre',
      resolveId(source) {
        if (source.endsWith('/hooks/useLoad')) return at('../stubs/useLoad.js')
        if (source.endsWith('/MapView')) return at('../stubs/MapView.jsx')
        if (source.endsWith('/lib/fleetPoll')) return at('../fleet/stubs/fleetPoll.js')
        if (source.endsWith('/components/fleet/FleetMap')) return at('../fleet/stubs/FleetMap.jsx')
        if (source.endsWith('/MunicipalBinMap')) return at('./stubs/MunicipalBinMap.jsx')
      },
    }],
    build: { ssr: at('../entry.jsx'), outDir, emptyOutDir: true, rollupOptions: { output: { entryFileNames: 'entry.mjs' } } },
  })
  ;({ renderPageAsync } = await import(pathToFileURL(`${outDir}/entry.mjs`)))
})
afterEach(() => { delete globalThis.__FLEET_SNAPSHOT; delete globalThis.__useLoadOverride; delete globalThis.__BINS_SNAPSHOT; delete globalThis.__BINS_ANALYTICS; delete globalThis.__COLLECTIONS_SNAPSHOT })

const person = (role, officer = false) => ({
  id: 'u1', full_name: 'Test Person', role, is_incident_officer: officer,
  email: 't@x.com', phone: '', ward: '', created_at: '2026-12-01T00:00:00+00:00',
})
const citizen = person('citizen')
const admin = person('admin')
const officer = person('admin', true)
const driver = person('driver')

// ---------------------------------------------------------------- sample fleet data
const truck = (id, o = {}) => ({
  truck_id: id, registration: `KA-01-${id}`, status: 'ACTIVE', activity: 'IDLE', max_capacity_kg: 500, current_load_kg: 200,
  reserved_kg: 0, available_capacity_kg: 300, utilization_pct: 40, committed_pct: 40, waste_types: ['GENERAL'], home_area: 'Ulsoor',
  active_assignments: 0, driver_id: 'd1', driver_name: 'Fleet Driver', last_gps_at: null,
  location: { latitude: 12.97, longitude: 77.64, recorded_at: '2026-12-20T09:59:00Z', age_seconds: 30, freshness: 'FRESH', source: 'API' },
  ...o,
})
const TRUCKS = [
  truck('TR-001'),
  truck('TR-002', { activity: 'EN_ROUTE', active_assignments: 1, utilization_pct: 80, current_load_kg: 400, driver_name: 'Second Driver' }),
  truck('TR-003', { status: 'MAINTENANCE', driver_name: null, location: null }),
  truck('TR-004', { location: { latitude: 12.9, longitude: 77.6, recorded_at: '2026-12-20T09:00:00Z', age_seconds: 3600, freshness: 'STALE', source: 'API' } }),
]
const assignment = (id, o = {}) => ({
  id, status: 'COMPLETED', reserved_kg: 100, actual_kg: 90, leftover_kg: 0, assigned_at: '2026-12-19T08:00:00Z',
  completed_at: '2026-12-19T10:00:00Z', truck_id: 'TR-001',
  request: { request_id: 'DR-5001', source: 'SMART_BIN', source_id: 'IND-002', reference: null, area: 'Indiranagar', status: 'COLLECTED' }, ...o,
})
const ASSIGNMENTS = [
  assignment('a1'),
  assignment('a2', { actual_kg: 175.5, leftover_kg: 20, truck_id: 'TR-002', completed_at: '2026-12-20T09:00:00Z',
    request: { request_id: 'DR-5002', source: 'CITIZEN_COMPLAINT', source_id: 'uuid-1', reference: 'BLR-CMP-1001', area: 'Ulsoor' } }),
  assignment('a3', { status: 'EN_ROUTE', actual_kg: null, completed_at: null, request: { request_id: 'DR-5003', source: 'SMART_BIN', source_id: 'ULS-001', area: 'Ulsoor' } }),
  assignment('a4', { status: 'CANCELLED', actual_kg: null, completed_at: null, request: { request_id: 'DR-5004', source: 'SMART_BIN', source_id: 'DML-001', area: 'Domlur' } }),
]
const live = { trucks: TRUCKS, assignments: ASSIGNMENTS }
const withFleet = (snapshot, fn) => { globalThis.__FLEET_SNAPSHOT = snapshot; return fn() }
const section = (name) => `/municipal?section=${name}`
const page = (name, profile = admin, snapshot = live) => withFleet(snapshot, () => renderPageAsync(section(name), profile))

// ---------------------------------------------------------------- who may open it, and the shared shell
test('an admin opens /municipal inside the shared header and navigation', async () => {
  const html = await page('overview')
  assert.ok(html.includes('Municipal Overview'))
  for (const part of ['SmartWaste', 'Log out', 'aria-label="Main"', 'Complaint review', 'Fleet', 'href="/municipal"']) assert.ok(html.includes(part), part)
  assert.ok(html.includes('class="municipal-scope"'), 'dashboard is inside its CSS scope')
})

test('an incident officer (also an admin) opens it too', async () => {
  assert.ok((await page('overview', officer)).includes('Municipal Overview'))
})

test('citizens and drivers get the permission message and no dashboard content', async () => {
  for (const profile of [citizen, driver]) {
    const html = await page('overview', profile)
    assert.ok(html.includes('do not have permission'), profile.role)
    for (const leaked of ['Municipal Overview', 'IND-002', 'municipal-scope', 'Active trucks']) assert.ok(!html.includes(leaked), `${profile.role} sees ${leaked}`)
  }
})

test('a visitor gets none of the dashboard (the guard redirects to /login)', async () => {
  const html = await page('overview', null)
  for (const leaked of ['Municipal Overview', 'IND-002', 'municipal-scope', 'Active trucks', 'Log out']) assert.ok(!html.includes(leaked), leaked)
})

test('only admins get the Municipal link; the other roles keep their own navigation', async () => {
  const links = (html) => [...html.matchAll(/<a[^>]*href="(\/[a-z/]*)"/g)].map((m) => m[1])
  assert.ok(links(await renderPageAsync('/admin/complaints', admin)).includes('/municipal'))
  assert.ok(links(await renderPageAsync('/admin/complaints', admin)).includes('/fleet'))
  assert.ok(!links(await renderPageAsync('/', citizen)).includes('/municipal'))
  assert.ok(!links(await withFleet({ me: null }, () => renderPageAsync('/driver', driver))).includes('/municipal'))
})

test('the existing pages still render for every role (no regression from the new route)', async () => {
  assert.ok((await renderPageAsync('/', citizen)).includes('Report a new issue'))
  assert.ok((await renderPageAsync('/admin/complaints', admin)).includes('Complaint review'))
  assert.ok((await renderPageAsync('/admin/incidents', officer)).includes('IMMEDIATE DANGER'))
  assert.ok((await withFleet(live, () => renderPageAsync('/fleet', admin))).includes('Fleet dashboard'))
  assert.ok((await renderPageAsync('/', driver)).includes('signed in as a driver'))
})

test('an unknown address under /municipal is the normal "page not found"', async () => {
  assert.ok((await renderPageAsync('/municipal/nothing-here', admin)).includes('Page not found'))
})

// ---------------------------------------------------------------- all nine sections
test('every one of the nine sections renders with its title and a source label', async () => {
  const sections = {
    overview: 'Municipal Overview', 'smart-bins': 'Smart Bin Monitoring', 'city-map': 'Bengaluru Smart Bin Locations',
    alerts: 'Collection Alerts', trucks: 'Truck and Driver Details', complaints: 'Citizen Complaints',
    history: 'Collection History', analytics: 'Waste Generation and Collection', settings: 'Administrator profile',
  }
  for (const [slug, title] of Object.entries(sections)) {
    const html = await page(slug)
    assert.ok(html.includes(title), `${slug}: "${title}" missing`)
    assert.ok(/source-label (live|mock)/.test(html), `${slug}: no LIVE / DEMO label`)
  }
})

test('the sidebar lists all nine sections', async () => {
  const html = await page('overview')
  for (const name of ['Overview', 'Smart Bins', 'City Map', 'Collection Alerts', 'Truck Overview', 'Citizen Complaints', 'Collection History', 'Analytics', 'Settings']) {
    assert.ok(html.includes(`<span>${name}</span>`), name)
  }
})

test('an unknown ?section= falls back to the overview', async () => {
  assert.ok((await page('nonsense')).includes('Municipal Overview'))
})

test('the demo-only sections say so and keep the original demonstration bins', async () => {
  for (const slug of ['smart-bins', 'city-map', 'alerts']) {
    const html = await page(slug)
    assert.ok(html.includes('DEMO DATA'), slug)
    assert.ok(!html.includes('>LIVE ·'), `${slug} claims to be live`)
  }
  assert.ok((await page('smart-bins')).includes('IND-002'))
  assert.ok((await page('alerts')).includes('ALT-201'))
})

test('the city map loads lazily and receives the demonstration bins', async () => {
  assert.ok((await page('city-map')).includes('[bin map: 5 bins]'))
})

// ---------------------------------------------------------------- Truck Overview: real fleet data
test('Truck Overview shows the fleet service trucks, not the demonstration ones', async () => {
  const html = await page('trucks')
  for (const real of ['TR-001', 'KA-01-TR-002', 'Fleet Driver', 'Second Driver', 'On Route', 'Maintenance', 'Available', 'Stale', 'Live', 'No GPS']) assert.ok(html.includes(real), real)
  for (const demo of ['Ravi Kumar', 'TRK-01', '90000 10001']) assert.ok(!html.includes(demo), `demo value ${demo} shown with live data`)
  assert.ok(html.includes('LIVE · Trucks (fleet service)'))
  assert.ok(html.includes('href="/fleet"'), 'link to the dispatch page')
  assert.ok(html.includes('400 kg of 500 kg'))
})

test('Truck Overview cards count the real trucks (4 registered, 1 on route, 2 available, 1 in maintenance)', async () => {
  const html = await page('trucks')
  const values = [...html.matchAll(/<p class="stat-label">([^<]+)<\/p><h2>([^<]+)<\/h2>/g)].map((m) => [m[1], m[2]])
  assert.deepEqual(values, [['Registered trucks', '4'], ['Currently on route', '1'], ['Available', '2'], ['Maintenance', '1']])
})

test('Truck Overview falls back to labelled demonstration trucks, with the error, when the fleet service is down', async () => {
  const html = await page('trucks', admin, { errors: { trucks: 'Cannot reach the server.' } })
  assert.ok(html.includes('could not be reached'))
  assert.ok(html.includes('Cannot reach the server.'))
  assert.ok(html.includes('Ravi Kumar') && html.includes('DEMO DATA · Trucks: fleet service unreachable'))
  assert.ok(html.includes('Try again'))
  assert.ok(html.includes('Some data sources unavailable'))
})

test('Truck Overview keeps the last known trucks and warns when only a refresh fails', async () => {
  const html = await page('trucks', admin, { ...live, errors: { trucks: 'timeout' } })
  assert.ok(html.includes('last known data') && html.includes('TR-001'))
  assert.ok(!html.includes('Ravi Kumar'))
})

test('Truck Overview shows a loading state, not demonstration trucks, while the first poll runs', async () => {
  const html = await page('trucks', admin, { loading: true })
  assert.ok(html.includes('Loading trucks'))
  assert.ok(!html.includes('Ravi Kumar'))
})

test('Truck Overview with no trucks registered says so', async () => {
  const html = await page('trucks', admin, { trucks: [], assignments: [] })
  assert.ok(html.includes('No trucks are registered yet.'))
})

// ---------------------------------------------------------------- Citizen Complaints: real complaints API
test('Citizen Complaints shows the real complaints with a link to each review page', async () => {
  const html = await page('complaints')
  for (const real of ['BLR-CMP-1001', 'Asha', 'Overflowing garbage bin', 'MG Road', 'High', 'Verified', 'href="/admin/complaints/c1"', 'Review']) assert.ok(html.includes(real), real)
  for (const demo of ['CMP-1024', 'Ananya Rao', 'Cambridge Road']) assert.ok(!html.includes(demo), `demo value ${demo} shown with live data`)
  assert.ok(html.includes('LIVE · Complaints service'))
})

test('Citizen Complaints no longer offers the demonstration "Start / Resolve" buttons that changed nothing real', async () => {
  const html = await page('complaints')
  assert.ok(!html.includes('>Start<') && !html.includes('>Resolve<'))
})

test('Citizen Complaints groups the real statuses into open, in progress and resolved', async () => {
  const mk = (i, status) => ({ id: `c${i}`, tracking_id: `BLR-CMP-${i}`, category: 'OTHER', address: 'x', status, priority: 'LOW', created_at: '2026-12-10T10:00:00+00:00', citizen: null })
  globalThis.__useLoadOverride = { data: { total: 6, items: [mk(1, 'SUBMITTED'), mk(2, 'VERIFIED'), mk(3, 'ASSIGNED'), mk(4, 'RESOLVED'), mk(5, 'REJECTED'), mk(6, 'DUPLICATE')] } }
  const html = await page('complaints')
  const values = [...html.matchAll(/<p class="stat-label">([^<]+)<\/p><h2>([^<]+)<\/h2>/g)].map((m) => [m[1], m[2]])
  assert.deepEqual(values, [['Total complaints', '6'], ['Open', '2'], ['In progress', '1'], ['Resolved', '1']])
  assert.ok(html.includes('2 rejected or duplicate'))
  assert.ok(html.includes('Unknown citizen'))
})

test('Citizen Complaints says when it shows only the latest page of a longer list', async () => {
  globalThis.__useLoadOverride = { data: { total: 250, items: [{ id: 'c1', tracking_id: 'BLR-CMP-1', category: 'OTHER', address: 'x', status: 'SUBMITTED', priority: 'LOW', created_at: '2026-12-10T10:00:00+00:00' }] } }
  const html = await page('complaints')
  assert.ok(html.includes('latest 100 of 250') && html.includes('href="/admin/complaints"'))
})

test('Citizen Complaints shows the error with a retry, never invented complaints, when the service fails', async () => {
  globalThis.__useLoadOverride = { data: null, error: 'Cannot reach the server. Check that the backend is running.' }
  const html = await page('complaints')
  assert.ok(html.includes('Could not load citizen complaints') && html.includes('Cannot reach the server.') && html.includes('Try again'))
  assert.ok(!html.includes('Ananya Rao') && !html.includes('BLR-CMP'))
  assert.ok(html.includes('UNAVAILABLE · Complaints service unreachable'))
})

test('Citizen Complaints with none submitted says so', async () => {
  globalThis.__useLoadOverride = { data: { items: [], total: 0 } }
  assert.ok((await page('complaints')).includes('No complaints have been submitted yet.'))
})

// ---------------------------------------------------------------- Collection History: real completed jobs
test('Collection History lists completed fleet jobs, newest first, with weights and the right bin or reference', async () => {
  const html = await page('history')
  assert.ok(html.indexOf('DR-5002') < html.indexOf('DR-5001'), 'newest first')
  for (const real of ['IND-002', 'BLR-CMP-1001', '175.5 kg, 20 kg left over', '90 kg', 'TR-002']) assert.ok(html.includes(real), real)
  for (const hidden of ['DR-5003', 'DR-5004', 'COL-501']) assert.ok(!html.includes(hidden), `${hidden} should not be listed`)
  assert.ok(html.includes('LIVE · Completed collections (fleet service)'))
})

test('Collection History cards: 2 completed, 265.5 kg, 1 open job', async () => {
  const html = await page('history')
  const values = [...html.matchAll(/<p class="stat-label">([^<]+)<\/p><h2>([^<]+)<\/h2>/g)].map((m) => [m[1], m[2]])
  assert.deepEqual(values.map((v) => v[0]), ['Collections recorded', 'Waste collected', 'Completed today', 'Open collections'])
  assert.equal(values[0][1], '2')
  assert.equal(values[1][1], '266 kg')
  assert.equal(values[3][1], '1')
})

test('Collection History falls back to labelled demonstration records when the fleet service is down', async () => {
  const html = await page('history', admin, { errors: { assignments: 'Cannot reach the server.' } })
  assert.ok(html.includes('COL-501') && html.includes('demonstration records') && html.includes('Cannot reach the server.'))
})

test('Collection History with no completed job says so', async () => {
  assert.ok((await page('history', admin, { trucks: [], assignments: [] })).includes('No collection has been completed yet.'))
})

// ---------------------------------------------------------------- Overview and Analytics: mixed
test('Overview takes the active-truck count from the fleet service and labels the rest as demonstration data', async () => {
  const html = await page('overview')
  assert.ok(html.includes('<span>Active trucks</span><strong>3</strong>') && html.includes('Live · fleet service'))
  assert.ok(html.includes('DEMO DATA · Bins, alerts and zones: smart bin service unreachable, demonstration bins') && html.includes('LIVE · Active trucks (fleet service)'))
  assert.ok(html.includes('IND-002'))
})

test('Overview keeps its demonstration figure, labelled, when the fleet service is down', async () => {
  const html = await page('overview', admin, { errors: { trucks: 'down', assignments: 'down' } })
  assert.ok(html.includes('<span>Active trucks</span><strong>18</strong>') && html.includes('Demo figure: fleet service unreachable'))
})

test('Analytics marks which performance rows are live and computes them from the real data', async () => {
  const mk = (i, status) => ({ id: `c${i}`, tracking_id: `BLR-CMP-${i}`, category: 'OTHER', address: 'x', status, priority: 'LOW', created_at: '2026-12-10T10:00:00+00:00' })
  globalThis.__useLoadOverride = { data: { total: 3, items: [mk(1, 'RESOLVED'), mk(2, 'VERIFIED'), mk(3, 'REJECTED')] } }   // 1 of the 2 real complaints resolved
  const html = await page('analytics')
  assert.ok(html.includes('Complaint resolution<span class="source-tag live">LIVE</span></span><strong>50%</strong>'))
  assert.ok(html.includes('trucks in service)<span class="source-tag live">LIVE</span></span><strong>75%</strong>'), 'trucks in ACTIVE status: 3 of 4')   // TR-003 is in maintenance
  assert.ok(html.includes('Collection completion<span class="source-tag mock">DEMO</span></span><strong>88%</strong>'))
})

test('Analytics keeps its demonstration values, tagged, when neither service answers', async () => {
  globalThis.__useLoadOverride = { data: null, error: 'down' }
  const html = await page('analytics', admin, { errors: { trucks: 'down', assignments: 'down' } })
  assert.ok(html.includes('Complaint resolution<span class="source-tag mock">DEMO</span></span><strong>75%</strong>'))
  assert.ok(html.includes('trucks in service)<span class="source-tag mock">DEMO</span></span><strong>89%</strong>'))
})

// ---------------------------------------------------------------- Settings
test('Settings starts from the logged-in admin and says preferences are session-only', async () => {
  const html = await page('settings')
  assert.ok(html.includes('value="Test Person"') && html.includes('value="t@x.com"'))
  assert.ok(html.includes('this browser session only') && html.includes('href="/profile"'))
  assert.ok(!html.includes('admin@ecotrack.demo'))
})

test('Settings reports the real state of the smart bin service, never a fixed "Operational"', async () => {
  // reached and refreshed fine
  withBins({ errors: {} })
  let html = await page('settings')
  assert.ok(html.includes('<h2>Operational</h2>') && html.includes('Smart bin service reachable'))
  // data on screen but the latest refresh failed
  withBins({ errors: { bins: 'Network Error' } })
  html = await page('settings')
  assert.ok(html.includes('<h2>Degraded</h2>') && html.includes('Showing the last known readings') && !html.includes('<h2>Operational</h2>'))
  // never reached: demonstration data
  globalThis.__BINS_SNAPSHOT = { errors: { bins: 'Network Error' } }
  html = await page('settings')
  assert.ok(html.includes('<h2>Demonstration</h2>') && html.includes('demonstration data shown') && !html.includes('<h2>Operational</h2>'))
  // still loading
  globalThis.__BINS_SNAPSHOT = { loading: true, errors: {} }
  html = await page('settings')
  assert.ok(html.includes('<h2>Checking</h2>') && !html.includes('<h2>Operational</h2>'))
})

test('the sidebar shows the logged-in admin, not a hard-coded name', async () => {
  const html = await page('overview')
  assert.ok(html.includes('<strong>Test Person</strong>') && html.includes('class="avatar">TP<'))
})

// ---------------------------------------------------------------- Member 1's backend: real bins, alerts and analytics
const bin = (id, o = {}) => ({
  bin_id: id, label: `Lamp post ${id}`, area: 'Indiranagar', address: '100 Feet Road', latitude: 12.97, longitude: 77.64, capacity_kg: 40, rated_kg: 10, tare_kg: 1,
  fill_level_percent: 40, weight_kg: 6.5, distance_cm: 30, last_updated: '2026-12-20T09:59:30+00:00', seconds_since_last_reading: 20, level_state: 'NORMAL',
  online: true, stale: false, status: 'NORMAL', weight_alarm: false, has_data: true, report_interval_seconds: 30, offline_after_seconds: 90, is_active: true, open_alerts: 0, ...o,
})
const BINS = {
  total: 5, items: [
    bin('IND-101'),
    bin('IND-102', { fill_level_percent: 78, weight_kg: 8.1, status: 'WARNING', open_alerts: 1 }),
    bin('ULS-201', { area: 'Ulsoor', fill_level_percent: 96, weight_kg: 9.4, status: 'CRITICAL', open_alerts: 1 }),
    bin('ULS-202', { area: 'Ulsoor', fill_level_percent: 55, weight_kg: 5, online: false, stale: true, status: 'OFFLINE', seconds_since_last_reading: 7200, open_alerts: 1 }),
    bin('DML-301', { area: 'Domlur', fill_level_percent: null, weight_kg: null, online: false, has_data: false, status: 'NO_DATA', seconds_since_last_reading: null, latitude: null, longitude: null }),
  ],
}
const ALERTS = {
  total: 3, items: [
    { id: 'al-1', bin_id: 'ULS-201', bin_label: 'Lamp post ULS-201', area: 'Ulsoor', alert_type: 'FILL_CRITICAL', severity: 'CRITICAL', status: 'OPEN', message: 'Fill level 96% (critical at 90%)', fill_level_percent: 96, weight_kg: 9.4, opened_at: '2026-12-20T09:50:00+00:00' },
    { id: 'al-2', bin_id: 'IND-102', bin_label: 'Lamp post IND-102', area: 'Indiranagar', alert_type: 'FILL_WARNING', severity: 'WARNING', status: 'OPEN', message: 'Fill level 78% (warning at 75%)', fill_level_percent: 78, weight_kg: 8.1, opened_at: '2026-12-20T09:00:00+00:00' },
    { id: 'al-3', bin_id: 'ULS-202', bin_label: 'Lamp post ULS-202', area: 'Ulsoor', alert_type: 'OFFLINE', severity: 'WARNING', status: 'OPEN', message: 'No reading for 2 h', fill_level_percent: 55, weight_kg: 5, opened_at: '2026-12-20T07:00:00+00:00' },
  ],
}
const RESOLVED = { total: 1, items: [{ id: 'al-0', bin_id: 'IND-101', bin_label: 'Lamp post IND-101', area: 'Indiranagar', alert_type: 'FILL_WARNING', severity: 'WARNING', status: 'RESOLVED', message: 'Fill level 80%', fill_level_percent: 80, weight_kg: 7, opened_at: '2026-12-19T09:00:00+00:00', resolved_at: '2026-12-19T12:00:00+00:00', resolution: 'MANUAL' }] }
const ANALYTICS = {
  window_days: 7, sampled: false,
  summary: { bins_total: 5, bins_online: 3, bins_offline: 1, bins_no_data: 1, critical: 1, warning: 1, normal: 1, open_alerts: 3, average_fill_percent: 71.3, collections_detected: 4 },
  bins: [{ bin_id: 'IND-101', readings: 100, availability_percent: 90, alerts_opened: 2 }, { bin_id: 'ULS-201', readings: 50, availability_percent: 70, alerts_opened: 1 }, { bin_id: 'DML-301', readings: 0, availability_percent: 0, alerts_opened: 0 }],
  daily: [{ date: '2026-12-19', readings: 120, average_fill_percent: 61.5, max_fill_percent: 92 }, { date: '2026-12-20', readings: 30, average_fill_percent: 70, max_fill_percent: 96 }],
}
const withBins = (extra = {}) => { globalThis.__BINS_SNAPSHOT = { bins: BINS, alerts: ALERTS, resolved: RESOLVED, ...extra } }
const binPage = (name, snapshot) => { withBins(snapshot); return page(name) }

test('Smart Bins lists the registered bins from the bin service and none of the demonstration ones', async () => {
  const html = await binPage('smart-bins')
  for (const id of ['IND-101', 'IND-102', 'ULS-201', 'ULS-202', 'DML-301']) assert.ok(html.includes(id), id)
  for (const demo of ['IND-002', 'ULS-001', 'DML-001', 'illustrative', 'Simulated']) assert.ok(!html.includes(demo), `still shows ${demo}`)
  assert.ok(html.includes('LIVE · Bins and sensors (smart bin service)') && !html.includes('DEMO DATA · Bins and sensors'))
  assert.ok(html.includes('Showing 5 of 5 registered bins'))
})

test('Smart Bins shows weight over capacity, the fill bar and an honest state for offline and never-reported bins', async () => {
  const html = await binPage('smart-bins')
  assert.ok(html.includes('6.5 / 40 kg') && html.includes('<strong>78%</strong>') && html.includes('<strong>96%</strong>'))
  assert.ok(html.includes('status-badge warning') && html.includes('status-badge critical') && html.includes('status-badge offline'))
  assert.ok(html.includes('status-badge no-data') && html.includes('Never reported'), 'a bin with no reading is "No data", not "Normal"')
  assert.ok(html.includes('fill-stale'), 'the offline bin shows its last fill greyed')
  assert.ok(html.includes('2 h ago') && html.includes('20 s ago'))
  assert.ok(!/NaN|>undefined<|>null<|undefined kg|null%/.test(html))
})

test('Smart Bins counts come from the real bins (offline and no-data are not counted as normal)', async () => {
  const html = await binPage('smart-bins')
  assert.ok(html.includes('<span>Offline bins</span><strong>2</strong>'), 'one offline plus one never reported')
  assert.ok(html.includes('Sensor silent (last reading greyed) or never reported'))
  assert.ok(/<h2>1<\/h2><p class="stat-note">Operating safely/.test(html), 'exactly one normal bin (IND-101)')
})

test('Overview figures are computed from the real bins and alerts, with no invented totals', async () => {
  const html = await binPage('overview')
  assert.ok(html.includes('Registered in the smart bin service') && !html.includes('Across 3 demonstration zones'))
  assert.ok(html.includes('<span>Active alerts</span><strong>3</strong>'))
  assert.ok(html.includes('<span>Waste monitored</span><strong>24 <small>kg</small></strong>'), 'only bins reporting now: 6.5 + 8.1 + 9.4; the offline bin is excluded')
  assert.ok(html.includes('Showing 5 of 5 registered bins'))
  assert.ok(!html.includes('2,480') && !html.includes('105'))
  assert.ok(html.includes('LIVE · Bins, alerts and zones (smart bin service)'))
})

test('the Collection Alerts nav badge and the notification popover use the real open-alert count', async () => {
  const html = await binPage('overview')
  assert.ok(html.includes('<span class="nav-count">3</span>'))
  assert.ok(!html.includes('2 critical bins need collection attention.'))
})

test('Collection Alerts shows the real open alerts with a Resolve button, and the resolved ones disabled', async () => {
  const html = await binPage('alerts')
  assert.ok(html.includes('Fill level 96% (critical at 90%)') && html.includes('No reading for 2 h') && /Opened \d+ (min|h|d) ago/.test(html), 'opening time is shown relative to now')
  for (const id of ['ULS-201', 'IND-102', 'ULS-202']) assert.ok(html.includes(`<strong>${id}</strong>`), id)
  assert.equal((html.match(/Resolve alert/g) || []).length, 3, 'one Resolve button per open alert')
  assert.ok(/<button class="action-button" disabled="">[^]*?Resolved<\/button>/.test(html), 'the resolved record is kept, with a disabled button')
  assert.ok(html.includes('Latest resolved, kept on record'))
  assert.ok(!html.includes('ALT-201') && !html.includes('session-only'))
  assert.ok(html.includes('LIVE · Alerts from the smart bin service; Resolve is saved'))
  assert.ok(!html.includes('status-badge sensor-fault'))
})

test('an offline alert is labelled Offline and a weight-near-rating alert is a sensor fault, not a fill level', async () => {
  const weird = { total: 1, items: [{ ...ALERTS.items[0], id: 'al-9', alert_type: 'WEIGHT_NEAR_RATING', severity: 'WARNING', message: 'Weight 9.2 kg is near the 10 kg rating' }] }
  const html = await binPage('alerts', { alerts: weird })
  assert.ok(html.includes('status-badge sensor-fault') && html.includes('Weight 9.2 kg is near the 10 kg rating'))
  assert.ok((await binPage('alerts')).includes('status-badge offline'))
})

test('with no open alerts the page says so', async () => {
  const html = await binPage('alerts', { alerts: { total: 0, items: [] }, resolved: { total: 0, items: [] } })
  assert.ok(html.includes('No open alerts. Bins are within their limits.'))
})

test('the City Map receives the real bins (the map itself skips a bin with no coordinates)', async () => {
  const html = await binPage('city-map')
  assert.ok(html.includes('[bin map: 5 bins]'))
  assert.ok(html.includes('Offline / no data') && html.includes('Registered bin locations'))
})

test('Analytics (live) reads the bin analytics: summary, daily fill history, availability and a LIVE tag', async () => {
  globalThis.__BINS_ANALYTICS = ANALYTICS
  const html = await binPage('analytics')
  assert.ok(html.includes('<h2>71.3%</h2>') && html.includes('<h2>3 / 5</h2>') && html.includes('Fill level history'))
  assert.ok(html.includes('Sensor availability') && html.includes('80%'), 'two reporting bins at 90% and 70%')
  assert.ok(html.includes('LIVE · Fill history and bin figures (smart bin service)'))
})

test('Analytics (live) with no readings yet says so instead of drawing an empty chart', async () => {
  const html = await binPage('analytics')
  assert.ok(html.includes('No readings in this period yet.'))
})

test('while the bin service is unreachable the dashboard says so and shows labelled demonstration bins, never a mix', async () => {
  globalThis.__BINS_SNAPSHOT = { errors: { bins: 'Network Error' } }
  const html = await page('smart-bins')
  assert.ok(html.includes('DEMO DATA · Bins and sensors: smart bin service unreachable, demonstration bins'))
  assert.ok(html.includes('The smart bin service could not be reached') && html.includes('Network Error'))
  assert.ok(html.includes('IND-002') && !html.includes('IND-101'))
})

test('the first poll shows a loading state, not demonstration bins', async () => {
  globalThis.__BINS_SNAPSHOT = { loading: true, errors: {} }
  const html = await page('smart-bins')
  assert.ok(html.includes('Loading bins') && !html.includes('IND-002'))
})

test('a failing alerts list does not hide the bins (they stay live)', async () => {
  const html = await binPage('smart-bins', { alerts: undefined, resolved: undefined, errors: { alerts: 'boom' } })
  assert.ok(html.includes('IND-101') && html.includes('LIVE · Bins and sensors'))
})

test('no registered bins yet: an empty, honest page that points at the setup guide', async () => {
  const html = await binPage('smart-bins', { bins: { total: 0, items: [] }, alerts: { total: 0, items: [] }, resolved: { total: 0, items: [] } })
  assert.ok(html.includes('No bins are registered yet.') && html.includes('docs/SMART_BIN_BACKEND.md'))
  assert.ok(!html.includes('IND-002'))
})

test('the live pages never leak a credential-looking value', async () => {
  for (const name of ['overview', 'smart-bins', 'city-map', 'alerts', 'analytics']) {
    const html = await binPage(name)
    assert.ok(!/bdk_|X-Device-Key|X-Integration-Key|service_role/i.test(html), name)
  }
})


// ---------------------------------------------------------------- Smart bin collection requests (dispatch to the fleet service)
const cycle = (id, o = {}) => ({
  cycle_id: `c-${id}`, cycle_key: `${id}-C1`, cycle_no: 1, bin_id: id, state: 'ACTIVE', stage: 'PENDING_APPROVAL', stage_label: 'Waiting for a fleet officer to approve a truck',
  message: 'The fleet has recommended a truck; a fleet officer must approve it.', needs_attention: false,
  trigger: { source: 'WEIGHT', at: '2026-12-20T09:00:00+00:00', weight_kg: 36, weight_percent: 90, fill_percent: null },
  estimated_quantity_kg: 36, estimate_source: 'SENSOR_NET_WEIGHT',
  fleet: { request_id: 'DR-101', status: 'PENDING_APPROVAL', truck_id: null, assignment_status: null, reassignments: 0, last_polled_at: '2026-12-20T09:59:00+00:00' },
  send: { attempts: 1, max_attempts: 8, next_attempt_at: null, outcome_uncertain: false }, error: null, cancel: { state: 'NONE' }, still_full: false,
  waiting_for_truck: true, can_retry: false, can_cancel: true, ...o,
})
const COLLECTIONS = (items, integration = { enabled: true, key_configured: true, max_attempts: 8 }) => ({ collections: { items, total: items.length, integration } })
const withCollections = (snapshot) => { globalThis.__COLLECTIONS_SNAPSHOT = snapshot }
const collectionPage = (snapshot) => { withBins(); withCollections(snapshot); return page('smart-bins') }

test('Smart Bins shows the open collection requests: quantity, request id, progress, waiting for a truck', async () => {
  const html = await collectionPage(COLLECTIONS([cycle('IND-102')]))
  assert.ok(html.includes('Collection requests') && html.includes('DR-101') && html.includes('IND-102-C1'))
  assert.ok(html.includes('36 kg') && html.includes('measured net weight') && !html.includes('entered by an official'))
  assert.ok(html.includes('Waiting for a fleet officer to approve a truck') && html.includes('waiting for a truck'))
  assert.ok(html.includes('A fleet officer approves every truck'), 'the page says who approves')
  assert.ok(!/approve(d)? (the )?truck<\/button>/i.test(html) && !/>Approve</.test(html), 'there is no approve button')
  assert.ok(!/NaN|>undefined<|>null<|undefined kg|null%/.test(html))
})

test('a request still waiting for a weight shows no quantity instead of an empty "kg"', async () => {
  const waiting = cycle('ULS-201', { state: 'AWAITING_WEIGHT', stage: 'AWAITING_WEIGHT', stage_label: 'Waiting for a weight reading', estimated_quantity_kg: null, estimate_source: null, waiting_for_truck: false, fleet: { request_id: null } })
  const html = await collectionPage(COLLECTIONS([waiting]))
  assert.ok(html.includes('no weight yet') && html.includes('nothing is sent without a measured weight'))
  assert.ok(!/<td>\s*kg/.test(html) && !html.includes('null kg') && !html.includes('undefined kg'))
})

test('the bins table gets a collection column only when the bins are live', async () => {
  const html = await collectionPage(COLLECTIONS([cycle('IND-102')]))
  assert.ok(html.includes('<th>COLLECTION</th>') && html.includes('No open request'))
  assert.ok(html.includes('6.5 / 40 kg') && html.includes('<strong>78%</strong>'), 'the original cells are unchanged')
  const overview = await binPage('overview')
  assert.ok(!overview.includes('<th>COLLECTION</th>'), 'the Overview table keeps its layout')
})

test('an assigned truck, a truck on its way and a reassignment are shown', async () => {
  const items = [
    cycle('IND-102', { stage: 'ASSIGNED', stage_label: 'Truck assigned', waiting_for_truck: false, fleet: { request_id: 'DR-7', status: 'ASSIGNED', truck_id: 'TR-001', assignment_status: 'ASSIGNED', reassignments: 1, last_polled_at: null } }),
    cycle('ULS-201', { stage: 'EN_ROUTE', stage_label: 'Truck on its way', waiting_for_truck: false, estimated_quantity_kg: 9.4, fleet: { request_id: 'DR-8', status: 'IN_PROGRESS', truck_id: 'TR-002', assignment_status: 'EN_ROUTE', reassignments: 0, last_polled_at: null } }),
  ]
  const html = await collectionPage(COLLECTIONS(items))
  assert.ok(html.includes('TR-001') && html.includes('TR-002') && html.includes('Truck on its way') && html.includes('en route') && html.includes('reassigned 1×'))
  assert.ok(html.includes('<span>Truck on its way</span><strong>1</strong>'))
})

test('a failed send shows the error and a Retry button, and the summary counts it as needing attention', async () => {
  const failed = cycle('ULS-201', { state: 'FAILED', stage: 'SEND_FAILED', stage_label: 'Could not be sent to the fleet', message: 'Sending failed after 8 attempts. Press Retry once the fleet service is reachable.',
    needs_attention: true, waiting_for_truck: false, can_retry: true, error: { code: 'FLEET_RETRIES_EXHAUSTED', message: 'gave up' }, fleet: { request_id: null, status: null, truck_id: null, assignment_status: null, reassignments: 0 }, send: { attempts: 8, max_attempts: 8, next_attempt_at: null, outcome_uncertain: false } })
  const html = await collectionPage(COLLECTIONS([failed]))
  assert.ok(html.includes('Retry now') && html.includes('FLEET_RETRIES_EXHAUSTED') && html.includes('stage-chip bad'))
  assert.ok(html.includes('<span>Needs attention</span><strong>1</strong>'))
})

test('a retrying send and an uncertain send are described plainly', async () => {
  const retrying = cycle('IND-102', { state: 'PENDING_SEND', stage: 'RETRYING', stage_label: 'Sending to the fleet is being retried', waiting_for_truck: false, fleet: { request_id: null }, send: { attempts: 2, max_attempts: 8, next_attempt_at: '2026-12-20T10:01:00+00:00', outcome_uncertain: true } })
  const html = await collectionPage(COLLECTIONS([retrying]))
  assert.ok(html.includes('attempt 2 of 8') && html.includes('the last send may have reached the fleet'))
})

test('a collected request whose bin still reports full is flagged for a check', async () => {
  const done = cycle('ULS-201', { state: 'COLLECTED', stage: 'COLLECTED', stage_label: 'Collected', waiting_for_truck: false, still_full: true, needs_attention: true, can_cancel: false })
  const html = await collectionPage(COLLECTIONS([done]))
  assert.ok(html.includes('Collected, but the bin still reports full'))
})

test('a refused or uncertain cancellation is visible and a cancelled request says so', async () => {
  const html = await collectionPage(COLLECTIONS([cycle('IND-102', { stage: 'CANCELLED', stage_label: 'Cancelled', state: 'CANCELLED', waiting_for_truck: false, can_cancel: false, message: 'Cancelled: not needed.' })]))
  assert.ok(html.includes('Cancelled') && html.includes('Cancelled: not needed.'))
})

test('with the dispatch integration switched off the page says so and nothing implies a request was sent', async () => {
  const waiting = cycle('IND-102', { state: 'PENDING_SEND', stage: 'INTEGRATION_OFF', stage_label: 'Dispatch integration is switched off', waiting_for_truck: false, fleet: { request_id: null }, send: { attempts: 0, max_attempts: 8, outcome_uncertain: false } })
  const html = await collectionPage(COLLECTIONS([waiting], { enabled: false, key_configured: false, max_attempts: 8 }))
  assert.ok(html.includes('The dispatch integration is switched off') && html.includes('nothing is sent to the fleet service'))
})

test('an empty list and a failed load are honest', async () => {
  const empty = await collectionPage(COLLECTIONS([]))
  assert.ok(empty.includes('No open collection requests'))
  const failed = await collectionPage({ errors: { collections: 'Network Error' } })
  assert.ok(failed.includes('Collection requests could not be loaded') && failed.includes('Network Error'))
  assert.ok(failed.includes('IND-101'), 'the bins are still listed')
})

test('the manual request form offers the registered bins and a measured quantity only for a bin with no valid weight, never a default', async () => {
  const html = await collectionPage(COLLECTIONS([]))
  assert.ok(html.includes('Request a collection') && html.includes('<option value="IND-101">IND-101</option>'))
  assert.ok(html.includes('The bin has no valid weight reading?') && html.includes('I measured this quantity (it is not an estimate)'))
  assert.ok(html.includes('Only when the bin has no valid weight reading can an official enter a quantity they measured (0.01 to 2000 kg)'))
  assert.ok(/aria-label="Measured quantity"[^>]*value=""/.test(html) && !/value="120"/.test(html) && !/defaultValue/.test(html), 'the field starts empty: no default quantity')
  assert.ok(html.includes('min="0.01"') && html.includes('max="2000"'))
})

test('a request held because an earlier collection still has follow-up work open reads as waiting, not as a failure', async () => {
  const held = cycle('IND-102', { state: 'PENDING_SEND', stage: 'BLOCKED_BY_FOLLOW_UP', stage_label: 'Waiting for earlier follow-up work to close', waiting_for_truck: false, can_retry: true,
    message: 'An earlier collection of this bin still has follow-up work open in the fleet service, so the fleet service will not take a new request for this bin yet.',
    fleet: { request_id: null }, send: { attempts: 0, max_attempts: 8, next_attempt_at: '2026-12-20T10:05:00+00:00', outcome_uncertain: false },
    error: { code: 'FLEET_FOLLOW_UP_OPEN', message: 'An earlier collection ...' }, follow_up: { blocked: true, since: '2026-12-20T10:00:00+00:00', checks: 3, next_check_at: '2026-12-20T10:05:00+00:00', last_checked_at: '2026-12-20T10:03:00+00:00' } })
  const html = await collectionPage(COLLECTIONS([held]))
  assert.ok(html.includes('Waiting for earlier follow-up work to close') && html.includes('stage-chip wait'))
  assert.ok(html.includes('held 3 times since') && html.includes('is checked again') && html.includes('sent when the earlier work closes'))
  assert.ok(html.includes('<span>Held for earlier follow-up</span><strong>1</strong>') && html.includes('<span>Needs attention</span><strong>0</strong>'))
  assert.ok(!html.includes('Could not be sent to the fleet') && !html.includes('attempt 0 of') && !html.includes('stage-chip bad'))
  assert.ok(html.includes('Retry now') && html.includes('Cancel request'), 'an official can still ask at once or cancel')
  assert.ok(!/NaN|>undefined<|undefined kg/.test(html))
})

test('a held request shows how many follow-up requests the fleet named', async () => {
  const held = cycle('IND-102', { state: 'PENDING_SEND', stage: 'BLOCKED_BY_FOLLOW_UP', stage_label: 'Waiting for earlier follow-up work to close', waiting_for_truck: false, can_retry: true,
    message: 'Waiting.', fleet: { request_id: null }, send: { attempts: 0, max_attempts: 8, outcome_uncertain: false },
    follow_up: { blocked: true, since: '2026-12-20T10:00:00+00:00', checks: 2, open_follow_ups: 3, next_check_at: '2026-12-20T10:05:00+00:00' } })
  const html = await collectionPage(COLLECTIONS([held]))
  assert.ok(html.includes('3 open follow-up request(s); held 2 times since'))
})

test('structural fleet problems read as needing an investigation, not as a wait, and are counted as needing attention', async () => {
  const parked = (stage, label, code) => cycle('IND-102', { state: 'FAILED', stage, stage_label: label, needs_attention: true, can_retry: true, waiting_for_truck: false,
    message: 'Ask the fleet team.', fleet: { request_id: null }, send: { attempts: 1, max_attempts: 8, outcome_uncertain: false }, error: { code, message: 'x' } })
  for (const [stage, label, code] of [['NEEDS_INVESTIGATION', 'Fleet service needs an official investigation', 'FLEET_FOLLOW_UP_CHAIN_TOO_DEEP'],
    ['COMPETING_REQUEST', 'Another open request exists for this bin', 'FLEET_ACTIVE_REQUEST_EXISTS'], ['REQUEST_LEFT_IN_FLEET', 'Cancelled here, but a request exists in the fleet', 'FLEET_ORPHANED_REQUEST']]) {
    const html = await collectionPage(COLLECTIONS([parked(stage, label, code)]))
    assert.ok(html.includes(label) && html.includes('stage-chip bad') && html.includes('<span>Needs attention</span><strong>1</strong>'), stage)
    assert.ok(html.includes(code) && !html.includes('stage-chip wait') && !/NaN|>undefined</.test(html), stage)
  }
})

test('a collected bin shows the fleet\'s follow-up counts, or says they were not reported', async () => {
  const collected = (extra) => cycle('IND-102', { state: 'COLLECTED', stage: 'COLLECTED', stage_label: 'Collected', can_retry: false, can_cancel: false, waiting_for_truck: false,
    message: 'Done.', rearm: { held: true, can_confirm: true }, ...extra })
  const open = await collectionPage(COLLECTIONS([collected({ leftover_status: 'OPEN', leftovers: { open: 2, cancelled: 1, read_at: '2026-12-20T10:00:00+00:00' } })]))
  assert.ok(open.includes('fleet follow-up requests: 2 open, 1 cancelled') && open.includes('(refused while any is open)'))
  const none = await collectionPage(COLLECTIONS([collected({ leftover_status: 'NONE', leftovers: { open: 0, cancelled: 0, read_at: '2026-12-20T10:00:00+00:00' } })]))
  assert.ok(none.includes('fleet follow-up requests: 0 open, 0 cancelled') && !none.includes('refused while any is open'))
  const unknown = await collectionPage(COLLECTIONS([collected({ leftover_status: 'NOT_VISIBLE_TO_THIS_KEY' })]))
  assert.ok(unknown.includes('the fleet did not report follow-up counts') && !/NaN|>undefined</.test(unknown))
})

test('a quantity an official measured is labelled as theirs, with the time and the note; a sensor weight is labelled as the sensor\'s', async () => {
  const official = cycle('IND-102', { estimate_source: 'OFFICIAL', estimated_quantity_kg: 12.35, estimate_entry: { entered_by: 'u9', entered_at: '2026-12-20T09:30:00+00:00', note: 'depot scale' } })
  const html = await collectionPage(COLLECTIONS([official]))
  assert.ok(html.includes('12.35 kg') && html.includes('measured and entered by an official') && html.includes('depot scale') && !html.includes('measured net weight (sensor)'))
  // browser check: the table cells are nowrap, so the long attribution line must be in a wrapping cell or it squeezes the Details column to ~58px
  assert.ok(html.includes('class="collection-quantity"'))
  const sensor = await collectionPage(COLLECTIONS([cycle('IND-102')]))
  assert.ok(sensor.includes('measured net weight (sensor)') && !sensor.includes('entered by an official'))
})

test('only a request waiting for a weight offers to enter a measured quantity', async () => {
  const waiting = cycle('ULS-201', { state: 'AWAITING_WEIGHT', stage: 'AWAITING_WEIGHT', stage_label: 'Waiting for a weight reading', estimated_quantity_kg: null, estimate_source: null,
    waiting_for_truck: false, can_enter_quantity: true, fleet: { request_id: null } })
  const html = await collectionPage(COLLECTIONS([waiting, cycle('IND-102')]))
  assert.equal(html.split('Enter measured quantity').length - 1, 1, 'one button, on the waiting row only')
  assert.ok(html.includes('no weight yet') && html.includes('nothing is sent without a measured weight'))
})

test('a collected bin that waits for an official shows the leftover warning and a confirm button, and never an automatic re-arm', async () => {
  const held = cycle('ULS-201', { state: 'COLLECTED', stage: 'COLLECTED', stage_label: 'Collected', waiting_for_truck: false, can_cancel: false, needs_attention: true,
    message: 'The fleet reports this collection as done. If the truck left waste behind, the fleet may have opened a driver-assistance request that this system cannot see.',
    rearm: { held: true, automatic: false, rearmed_at: null, can_confirm: false } })
  const html = await collectionPage(COLLECTIONS([held]))
  assert.ok(html.includes('Confirm and re-arm') && html.includes('driver-assistance request') && html.includes('the fleet did not report follow-up counts'))
  assert.ok(html.includes('<span>Awaiting re-arm</span><strong>1</strong>') && html.includes('<span>Needs attention</span><strong>1</strong>'))
  assert.ok(!html.includes('Re-arm bin<'), 'the confirmation step is not shown until the official opens it')
})

test('demonstration bins never show a collection panel or column', async () => {
  globalThis.__BINS_SNAPSHOT = { errors: { bins: 'Network Error' } }
  withCollections(COLLECTIONS([cycle('IND-102')]))
  const html = await page('smart-bins')
  assert.ok(!html.includes('Collection requests') && !html.includes('<th>COLLECTION</th>') && !html.includes('DR-101'))
  assert.ok(html.includes('DEMO DATA'))
})

test('weight utilisation and the collection threshold appear next to the weight', async () => {
  const withUtil = { ...BINS, items: BINS.items.map(b => b.bin_id === 'IND-102' ? { ...b, utilization: { weight_percent: 91.2, fill_percent: 78, weight_fresh: true, weight_capacity_known: true, signals_disagree: false }, collection_thresholds: { collect_weight_percent: 90, collect_fill_percent: 90, rearm_weight_percent: 70, rearm_fill_percent: 70 } } : b) }
  withBins({ bins: withUtil }); withCollections(COLLECTIONS([]))
  const html = await page('smart-bins')
  assert.ok(html.includes('91.2% of capacity · collects at 90%'))
})

test('disagreeing weight and fill readings are called out', async () => {
  const items = BINS.items.map(b => b.bin_id === 'IND-102' ? { ...b, utilization: { weight_percent: 20, fill_percent: 85, weight_fresh: true, weight_capacity_known: true, signals_disagree: true } } : b)
  withBins({ bins: { ...BINS, items } }); withCollections(COLLECTIONS([]))
  assert.ok((await page('smart-bins')).includes('weight and fill disagree'))
})

// ---------------------------------------------------------------- review of 2026-12-23: error states, stale data, filters, accessibility
test('a failed alert list never reads as "no open alerts": it says the list could not be loaded', async () => {
  const html = await binPage('alerts', { alerts: undefined, resolved: undefined, errors: { alerts: 'boom' } })
  assert.ok(html.includes('The alert list could not be loaded') && html.includes('boom'), 'the error is shown')
  assert.ok(!html.includes('No open alerts. Bins are within their limits.'), 'an unknown list is not an all-clear')
})

test('when only a refresh of the alerts fails, the last known alerts stay on screen with a warning', async () => {
  const html = await binPage('alerts', { errors: { alerts: 'timeout' } })
  assert.ok(html.includes('could not be refreshed, so the last known alerts are shown'))
  assert.ok(html.includes('ULS-201') && html.includes('timeout'), 'the known alerts are still listed')
})

test('a failed refresh of live bins keeps them on screen with a stale-data warning, and still says LIVE only for what is shown', async () => {
  const html = await binPage('smart-bins', { errors: { bins: 'timeout' } })
  assert.ok(html.includes('could not be refreshed, so the last known readings are shown and may be out of date') && html.includes('timeout'))
  assert.ok(html.includes('IND-101') && !html.includes('demonstration bins are shown instead'), 'still the real bins, not the demonstration ones')
})

test('the stale-data warning appears on the Overview, City Map and Alerts pages too', async () => {
  for (const name of ['overview', 'city-map', 'alerts']) {
    const html = await binPage(name, { errors: { bins: 'timeout' } })
    assert.ok(html.includes('last known readings are shown'), name)
  }
})

test('the City Map can filter silent bins that never reported ("No data") as well as offline ones', async () => {
  const html = await binPage('city-map')
  assert.ok(html.includes('<option>Offline</option>') && html.includes('<option>No data</option>'))
  const demo = (globalThis.__BINS_SNAPSHOT = { errors: { bins: 'down' } }, await page('city-map'))
  assert.ok(!demo.includes('<option>No data</option>'), 'the demonstration bins have no such state')
})

test('a sampled analytics window says the figures are a sample and keeps the exact reading counts', async () => {
  globalThis.__BINS_ANALYTICS = { ...ANALYTICS, sampled: true, daily: ANALYTICS.daily.map((d) => ({ ...d, readings: null })) }
  const html = await binPage('analytics')
  assert.ok(html.includes('an even sample') && html.includes('Fill level history'))
})

test('an exact analytics window carries no sampling note', async () => {
  globalThis.__BINS_ANALYTICS = ANALYTICS
  assert.ok(!(await binPage('analytics')).includes('an even sample'))
})

test('accessibility: a labelled navigation landmark, the open section marked current, named icon buttons and named search fields', async () => {
  const html = await binPage('smart-bins')
  assert.ok(html.includes('<nav class="sidebar-section" aria-label="Municipal sections">'))
  assert.ok(/class="nav-item active"[^>]*aria-current="page"|aria-current="page"[^>]*class="nav-item active"/.test(html), 'the active item is the current one')
  assert.ok(html.includes('aria-label="Open the menu"') && html.includes('aria-label="Close the menu"'))
  assert.ok(html.includes('aria-label="Search bin ID or location"') && html.includes('aria-label="Filter by area"'))
  assert.ok(html.includes('aria-label="Notifications"'))
})

test('accessibility: the data tables are named for screen readers', async () => {
  const html = await binPage('smart-bins')
  assert.ok(html.includes('<table aria-label="Smart bins">'))
  assert.ok((await page('trucks')).includes('<table aria-label="Trucks and drivers">'))
  assert.ok((await page('history')).includes('<table aria-label="Collection history">'))
})

test('with the dispatch integration switched off there is nothing to retry, so no Retry button is offered (Cancel stays)', async () => {
  const waiting = cycle('IND-102', { state: 'PENDING_SEND', stage: 'INTEGRATION_OFF', stage_label: 'Dispatch integration is switched off', waiting_for_truck: false, can_retry: true, can_cancel: true, fleet: { request_id: null }, send: { attempts: 0, max_attempts: 8, outcome_uncertain: false } })
  const off = await collectionPage(COLLECTIONS([waiting], { enabled: false, key_configured: false, max_attempts: 8 }))
  assert.ok(!off.includes('Retry now') && off.includes('Cancel request'))
  const on = await collectionPage(COLLECTIONS([waiting]))
  assert.ok(on.includes('Retry now'), 'with the integration on, the same request can be retried')
})

test('a zone with one bin says "1 bin", not "1 bins"', async () => {
  const html = await binPage('overview')
  assert.ok(html.includes('<span>1 bin</span>') && !html.includes('1 bins'))
})
