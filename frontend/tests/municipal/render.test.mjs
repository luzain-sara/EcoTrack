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
afterEach(() => { delete globalThis.__FLEET_SNAPSHOT; delete globalThis.__useLoadOverride })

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
  assert.ok(html.includes('DEMO DATA · Bins, trends and zones') && html.includes('LIVE · Active trucks (fleet service)'))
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

test('the sidebar shows the logged-in admin, not a hard-coded name', async () => {
  const html = await page('overview')
  assert.ok(html.includes('<strong>Test Person</strong>') && html.includes('class="avatar">TP<'))
})
