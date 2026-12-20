// Renders the Member 2 pages with the real router and role guards (same approach as ../render.test.mjs).
// No browser, no network: polling and the Leaflet map are replaced by stubs, so these tests check what
// each state (loading, error, empty, data, stale GPS, no eligible truck) shows and who may open what.
// Clicking through the real app is covered by the browser smoke test (docs/member2/RUNBOOK.md).
import react from '@vitejs/plugin-react'
import assert from 'node:assert/strict'
import { afterEach, before, test } from 'node:test'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { build } from 'vite'

const at = (file) => fileURLToPath(new URL(file, import.meta.url))
const outDir = at('../../node_modules/.cache/fleet-render-test')   // separate from Member 3's, so files can run in parallel
let renderPage
let C   // single components (componentsEntry.jsx)

before(async () => {
  await build({
    configFile: false,
    logLevel: 'error',
    root: at('../..'),
    plugins: [react(), {
      name: 'fleet-test-stubs',
      enforce: 'pre',
      resolveId(source) {
        if (source.endsWith('/hooks/useLoad')) return at('./stubs/useLoad.js')
        if (source.endsWith('/MapView')) return at('../stubs/MapView.jsx')
        if (source.endsWith('/lib/fleetPoll')) return at('./stubs/fleetPoll.js')
        if (source.endsWith('/components/fleet/FleetMap')) return at('./stubs/FleetMap.jsx')
      },
    }],
    build: { ssr: at('../entry.jsx'), outDir, emptyOutDir: true, rollupOptions: { output: { entryFileNames: 'entry.mjs' } } },
  })
  ;({ renderPage } = await import(pathToFileURL(`${outDir}/entry.mjs`)))

  const componentsDir = at('../../node_modules/.cache/fleet-components-test')
  await build({
    configFile: false,
    logLevel: 'error',
    root: at('../..'),
    plugins: [react()],
    build: { ssr: at('./componentsEntry.jsx'), outDir: componentsDir, emptyOutDir: true, rollupOptions: { output: { entryFileNames: 'entry.mjs' } } },
  })
  C = await import(pathToFileURL(`${componentsDir}/entry.mjs`))
})
afterEach(() => { delete globalThis.__FLEET_LOAD; delete globalThis.__FLEET_SNAPSHOT })

const person = (role, officer = false) => ({
  id: 'u1', full_name: 'Test Person', role, is_incident_officer: officer,
  email: 't@x.com', phone: '', ward: '', created_at: '2026-12-01T00:00:00+00:00',
})
const citizen = person('citizen')
const admin = person('admin')
const officer = person('admin', true)
const driver = person('driver')

// ---------------------------------------------------------------- sample server data
const NOW = Date.parse('2026-12-20T10:00:00Z')
const loc = (freshness, age) => ({ latitude: 12.97, longitude: 77.64, recorded_at: '2026-12-20T09:59:00Z', age_seconds: age, freshness, source: 'API' })
const truck = (id, o = {}) => ({
  truck_id: id, registration: `KA-${id}`, status: 'ACTIVE', activity: 'IDLE', max_capacity_kg: 500, current_load_kg: 200,
  reserved_kg: 100, available_capacity_kg: 200, utilization_pct: 40, committed_pct: 60, waste_types: ['GENERAL'], home_area: 'Indiranagar',
  active_assignments: 0, driver_id: null, driver_name: null, location: loc('FRESH', 12), ...o,
})
const TRUCKS = [
  truck('TR-001', { current_load_kg: 450, reserved_kg: 0, available_capacity_kg: 50, utilization_pct: 90, committed_pct: 90, location: loc('STALE', 600), driver_name: 'Ravi Kumar' }),
  truck('TR-002', { driver_name: 'Meena S', active_assignments: 1 }),
  truck('TR-003', { current_load_kg: 100, reserved_kg: 50, available_capacity_kg: 350, location: null }),
]
const request = (id, o = {}) => ({
  request_id: id, source: 'SMART_BIN', source_id: `bin-${id}`, reference: null, status: 'PENDING_APPROVAL', category: 'OVERFLOWING_BIN',
  priority: 'HIGH', estimated_quantity_kg: 180, estimated_quantity_source: 'PROVIDED', latitude: 12.97, longitude: 77.64,
  area: 'Indiranagar', address: null, created_at: '2026-12-20T09:50:00Z', ...o,
})
const REQUESTS = [
  request('DR-5001'),
  request('DR-5002', { status: 'NO_TRUCK_AVAILABLE', priority: 'LOW', area: 'Whitefield' }),
  request('DR-5003', { status: 'ASSIGNED', source: 'CITIZEN_COMPLAINT', reference: 'BLR-CMP-1001' }),
]
const ASSIGNMENTS = [
  { id: 'a1', truck_id: 'TR-002', status: 'EN_ROUTE', reserved_kg: 100, actual_kg: null, leftover_kg: null, assigned_at: '2026-12-20T09:55:00Z', request: REQUESTS[2] },
  { id: 'a0', truck_id: 'TR-001', status: 'COMPLETED', reserved_kg: 80, actual_kg: 75, leftover_kg: 5, assigned_at: '2026-12-19T09:55:00Z', request: request('DR-4900', { status: 'COLLECTED' }) },
]
const ASSISTANCE = [{ id: 'h1', assignment_id: 'a1', kind: 'EXTRA_WASTE', estimated_extra_kg: 60, note: 'Pile behind the market <b>x</b>', status: 'OPEN', spawned_request_id: null, created_at: '2026-12-20T09:58:00Z' }]
const DATA = { trucks: TRUCKS, requests: REQUESTS, assignments: ASSIGNMENTS, assistance: ASSISTANCE }

const RECOMMENDATION = {
  request_id: 'DR-5001', status: 'PENDING_APPROVAL', is_new: false, estimated_quantity_kg: 180, estimated_quantity_source: 'PROVIDED',
  routing_method: 'STRAIGHT_LINE_ESTIMATE', routing_fallback_reason: null, recommendation_version: 2, recommended_at: '2026-12-20T09:59:30Z',
  recommended_truck: { truck_id: 'TR-002' },
  candidates: [
    { rank: 1, truck_id: 'TR-002', registration: 'KA-TR-002', driver_name: 'Meena S', distance_km: 2.1, eta_minutes: 8, available_capacity_kg: 200, available_after_kg: 20, score: 8.25, reasons: ['Nearest eligible truck', 'Fits with 20 kg to spare'] },
    { rank: 2, truck_id: 'TR-003', registration: 'KA-TR-003', driver_name: null, distance_km: 3.4, eta_minutes: 11, available_capacity_kg: 350, available_after_kg: 170, score: 11.23, reasons: ['More free capacity'] },
  ],
  rejected: [{ truck_id: 'TR-001', reasons: [{ code: 'INSUFFICIENT_CAPACITY', message: 'Only 50 kg free; the request needs 180 kg' }] }],
}
const NO_ELIGIBLE = { ...RECOMMENDATION, status: 'NO_TRUCK_AVAILABLE', recommended_truck: null, candidates: [],
  rejected: [{ truck_id: 'TR-001', reasons: [{ code: 'GPS_STALE', message: 'GPS position is 10 minutes old' }, { code: 'INSUFFICIENT_CAPACITY', message: 'Only 50 kg free' }] }] }

const h = (name, props) => C.renderComponent(name, { now: NOW, ...props })

// ---------------------------------------------------------------- dashboard page
test('admin opens the fleet dashboard (no placeholder notice any more)', () => {
  globalThis.__FLEET_SNAPSHOT = DATA
  const page = renderPage('/fleet', admin)
  assert.ok(page.includes('Fleet dashboard'))
  assert.ok(!page.includes('Not implemented yet'))
  for (const heading of ['Live map', 'Dispatch queue', 'Trucks', 'Assignments', 'Driver help requests']) assert.ok(page.includes(`>${heading}</h2>`), heading)
})

test('an incident officer (also admin) can open it', () => {
  globalThis.__FLEET_SNAPSHOT = DATA
  assert.ok(renderPage('/fleet', officer).includes('Fleet dashboard'))
})

test('summary cards, trucks, queue and the map request render from server data', () => {
  globalThis.__FLEET_SNAPSHOT = DATA
  const page = renderPage('/fleet', admin)
  assert.ok(page.includes('aria-label="Fleet summary"') && page.includes('Live GPS'))
  assert.ok(page.includes('TR-001') && page.includes('TR-002') && page.includes('TR-003'))
  assert.ok(page.includes('DR-5001') && page.includes('DR-5002') && page.includes('No truck available'))
  assert.ok(page.includes('[fleet map: 2 trucks, 3 requests, 1 lines]'), 'the map receives 2 trucks with GPS, 3 requests and the one active assignment line')
  assert.ok(page.includes('Select a request to see its details') && page.includes('Select a truck to manage it'))
})

test('stale and missing GPS are written out, and a truck without GPS is listed as not on the map', () => {
  globalThis.__FLEET_SNAPSHOT = DATA
  const page = renderPage('/fleet', admin)
  assert.ok(page.includes('Stale GPS · 10 min ago'))
  assert.ok(page.includes('No GPS'))
  assert.ok(page.includes('Not on the map (no GPS yet): TR-003'))
  assert.ok(page.includes('Live GPS · 12 s ago'))
})

test('empty fleet: every section explains what to do', () => {
  globalThis.__FLEET_SNAPSHOT = { trucks: [], requests: [], assignments: [], assistance: [] }
  const page = renderPage('/fleet', admin)
  for (const text of ['No trucks are registered yet', 'No requests are waiting for a truck', 'Nothing to show on the map',
    'No active assignments', 'No drivers have asked for help']) assert.ok(page.includes(text), text)
})

test('loading state', () => {
  globalThis.__FLEET_SNAPSHOT = { loading: true }
  assert.ok(renderPage('/fleet', admin).includes('Loading fleet data'))
})

test('total failure: an error with retry and no invented data', () => {
  globalThis.__FLEET_SNAPSHOT = { errors: { trucks: 'Cannot reach the server. Check that the backend is running.', requests: 'down', assignments: 'down', assistance: 'down' } }
  const page = renderPage('/fleet', admin)
  assert.ok(page.includes('role="alert"') && page.includes('Could not load fleet data') && page.includes('Try again'))
  assert.ok(page.includes('Cannot reach the server'))
  assert.ok(!page.includes('TR-001') && !page.includes('Live map'))
})

test('partial failure keeps the last known data and says it may be out of date', () => {
  globalThis.__FLEET_SNAPSHOT = { ...DATA, errors: { assignments: 'The fleet database is unavailable' } }
  const page = renderPage('/fleet', admin)
  assert.ok(page.includes('last known values are still shown') && page.includes('assignments: The fleet database is unavailable'))
  assert.ok(page.includes('TR-002'))
})

// ---------------------------------------------------------------- roles and navigation
test('driver opens the driver portal placeholder', () => {
  const page = renderPage('/driver', driver)
  assert.ok(page.includes('Driver portal') && page.includes('Not implemented yet'))
})

test('navigation links appear only for the right roles', () => {
  globalThis.__FLEET_SNAPSHOT = DATA
  assert.ok(renderPage('/fleet', admin).includes('href="/fleet"'))
  assert.ok(renderPage('/driver', driver).includes('href="/driver"'))
  assert.ok(!renderPage('/profile', citizen).includes('href="/fleet"'))
  assert.ok(!renderPage('/profile', citizen).includes('href="/driver"'))
})

for (const [who, profile, path] of [
  ['citizen', citizen, '/fleet'], ['driver', driver, '/fleet'],
  ['citizen', citizen, '/driver'], ['admin', admin, '/driver'], ['officer', officer, '/driver'],
]) {
  test(`${who} is blocked from ${path}`, () => {
    globalThis.__FLEET_SNAPSHOT = DATA
    const page = renderPage(path, profile)
    assert.ok(page.includes('do not have permission'))
    for (const leak of ['Fleet dashboard', 'Driver portal</h1>', 'TR-002', 'DR-5001', 'Live map']) assert.ok(!page.includes(leak), leak)
  })
}

test('a visitor gets no fleet content', () => {
  globalThis.__FLEET_SNAPSHOT = DATA
  for (const path of ['/fleet', '/driver']) {
    const page = renderPage(path, null)
    assert.ok(!page.includes('Fleet dashboard') && !page.includes('TR-002'), path)
  }
})

test('Member 3 home placeholder for drivers is untouched', () => {
  assert.ok(renderPage('/', driver).includes('signed in as a driver'))
})

// ---------------------------------------------------------------- components
test('capacity bar distinguishes loaded, reserved and free in words as well as shapes', () => {
  const out = h('CapacityBar', { truck: TRUCKS[1] })
  assert.ok(out.includes('200 kg loaded, 100 kg reserved, 200 kg free of 500 kg'))   // accessible name
  assert.ok(out.includes('width:40%') && out.includes('width:20%'))
  assert.ok(out.includes('reserved') && out.includes('free'))
})

test('ranked recommendation shows rank, score, ETA, distance, capacity after, reasons and the routing method', () => {
  const out = h('RecommendationPanel', { request: REQUESTS[0], recommendation: RECOMMENDATION })
  for (const text of ['#1', 'TR-002', 'Best match', '8.25', '11.23', '8 min', '2.1 km', '20 kg', 'Free after job', 'Score (lower is better)',
    'Fits with 20 kg to spare', 'Straight-line estimate', 'Approve TR-002…', 'Approve TR-003…', 'Show on map']) assert.ok(out.includes(text), text)
  assert.ok(out.includes('Why 1 truck was not eligible') && out.includes('Only 50 kg free; the request needs 180 kg'))
  assert.ok(!out.includes('alertdialog'), 'nothing is reserved or confirmed until a truck is chosen')
})

test('no eligible truck: says so, shows why each truck was rejected, offers no approve button', () => {
  const out = h('RecommendationPanel', { request: REQUESTS[1], recommendation: NO_ELIGIBLE })
  assert.ok(out.includes('No truck can take this request right now') && out.includes('Nothing was reserved'))
  assert.ok(out.includes('GPS position is 10 minutes old') && out.includes('Only 50 kg free'))
  assert.ok(out.includes('<details') && out.includes('open=""'))
  assert.ok(!out.includes('Approve '))
})

test('OSRM fallback reason is visible', () => {
  const out = h('RecommendationPanel', { request: REQUESTS[0], recommendation: { ...RECOMMENDATION, routing_fallback_reason: 'road routing timed out' } })
  assert.ok(out.includes('Fallback: road routing timed out'))
})

test('a queued smart-bin request offers a recommendation and cancellation; recommendations are never fetched on render', () => {
  const out = h('RequestDetail', { request: REQUESTS[0], assignments: [], onChanged() {}, onShowTruck() {} })
  assert.ok(out.includes('Get recommendation') && out.includes('Cancel request…'))
  assert.ok(!out.includes('Ranked trucks'))
})

test('a complaint request explains the approval rule, has no cancel button, and the server still decides', () => {
  const complaint = request('DR-5004', { source: 'CITIZEN_COMPLAINT', status: 'OPEN' })
  const out = h('RequestDetail', { request: complaint, assignments: [], onChanged() {}, onShowTruck() {} })
  assert.ok(out.includes('Get recommendation'), 'approval is not hard-disabled: BR-15 allows re-approval after a cancellation')
  assert.ok(out.includes('Citizen complaints are cancelled from the complaint review page'))
  assert.ok(!out.includes('Cancel request…'))
})

test('an assigned request shows its truck instead of dispatch actions', () => {
  const out = h('RequestDetail', { request: REQUESTS[2], assignments: ASSIGNMENTS, onChanged() {}, onShowTruck() {} })
  assert.ok(out.includes('Assigned to') && out.includes('TR-002') && !out.includes('Get recommendation'))
})

test('truck detail: stale GPS warning, management forms with labels, driver locked while jobs are active', () => {
  const stale = h('TruckDetail', { truck: TRUCKS[0] })
  assert.ok(stale.includes('last GPS position is old') && stale.includes('not eligible for new dispatch'))
  const busy = h('TruckDetail', { truck: TRUCKS[1] })
  assert.ok(busy.includes('Operational status') && busy.includes('Linked driver') && busy.includes('Correct the loaded weight'))
  assert.ok(busy.includes('cannot be changed while the truck has active jobs'))
  assert.ok(h('TruckDetail', { truck: TRUCKS[2] }).includes('No GPS position has been received'))
})

test('assignment monitor: active jobs with cancel, history of finished ones', () => {
  const out = h('AssignmentPanel', { assignments: ASSIGNMENTS, onChanged() {}, onShowTruck() {} })
  assert.ok(out.includes('DR-5003 → TR-002') && out.includes('En route') && out.includes('Cancel assignment…'))
  assert.ok(out.includes('Recent history (1)') && out.includes('collected 75 kg, leftover 5 kg'))
  assert.ok(h('AssignmentPanel', { assignments: [], onChanged() {}, onShowTruck() {} }).includes('No active assignments'))
})

test('assistance requests render driver text as plain text (no markup injection)', () => {
  const out = h('AssistancePanel', { items: ASSISTANCE, assignments: ASSIGNMENTS })
  assert.ok(out.includes('More waste than expected') && out.includes('about 60 kg extra') && out.includes('TR-002 on DR-5003'))
  assert.ok(out.includes('&lt;b&gt;x&lt;/b&gt;') && !out.includes('<b>x</b>'))
})

test('queue and truck lists are real buttons with a selected state', () => {
  const queue = h('RequestQueue', { requests: REQUESTS, selectedId: 'DR-5001', onSelect() {} })
  assert.ok(queue.includes('aria-pressed="true"') && queue.includes('type="button"'))
  assert.ok(queue.indexOf('DR-5001') < queue.indexOf('DR-5002'), 'higher priority first')
  assert.ok(queue.includes('Assigned, in progress and closed (1)'))
  const list = h('TruckList', { trucks: TRUCKS, selectedId: null })
  assert.ok(list.includes('aria-pressed="false"') && list.includes('Driver: Ravi Kumar') && list.includes('No driver linked'))
})

test('every form field has a label or an accessible name', () => {
  const pieces = [
    h('TruckDetail', { truck: TRUCKS[2] }),
    h('RequestDetail', { request: REQUESTS[0], assignments: [], onChanged() {}, onShowTruck() {} }),
  ]
  for (const out of pieces) {
    for (const tag of out.match(/<(input|select|textarea)\b[^>]*>/g) ?? []) {
      const id = tag.match(/\bid="([^"]+)"/)?.[1]
      assert.ok(id, `field without id: ${tag}`)
      assert.ok(out.includes(`for="${id}"`) || tag.includes('aria-label'), `no label for ${id}`)
    }
  }
})
