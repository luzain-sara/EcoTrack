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

const task = (id, status, o = {}) => ({
  id, request_id: `DR-${id.toUpperCase()}`, status, truck_id: 'TR-002', reserved_kg: 120, actual_kg: null, leftover_kg: null,
  assigned_at: '2026-12-20T09:50:00Z', completed_at: null, category: 'OVERFLOWING_BIN', priority: 'HIGH', area: 'Indiranagar',
  address: '100 Feet Road', latitude: 12.9784, longitude: 77.6408, estimated_quantity_kg: 120,
  navigation: { google_maps_url: 'https://www.google.com/maps/dir/?api=1&destination=12.9784,77.6408', geo_uri: 'geo:12.9784,77.6408' }, ...o,
})
const ME = {
  driver: { id: 'u1', name: 'Meena S' }, truck: { ...TRUCKS[1], driver_name: 'Meena S' },
  tasks: [task('t1', 'ASSIGNED'), task('t2', 'ARRIVED', { priority: 'LOW' })],
  history: [task('h1', 'COMPLETED', { actual_kg: 75, leftover_kg: 5, completed_at: '2026-12-20T08:00:00Z' }), task('h2', 'DECLINED')],
  open_assistance: [{ id: 'oa1', assignment_id: 't1', kind: 'EXTRA_WASTE', estimated_extra_kg: 60, note: 'Pile <i>behind</i> market', created_at: '2026-12-20T09:58:00Z', follow_up_created: true }],
}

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
test('the driver portal is a real page now (no placeholder notice)', () => {
  globalThis.__FLEET_SNAPSHOT = { me: ME }
  const page = renderPage('/driver', driver)
  assert.ok(page.includes('Driver portal') && page.includes('My jobs') && page.includes('Share my location'))
  assert.ok(!page.includes('Not implemented yet'))
})

test('navigation links appear only for the right roles', () => {
  globalThis.__FLEET_SNAPSHOT = { ...DATA, me: ME }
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
    globalThis.__FLEET_SNAPSHOT = { ...DATA, me: ME }
    const page = renderPage(path, profile)
    assert.ok(page.includes('do not have permission'))
    for (const leak of ['Fleet dashboard', 'Driver portal</h1>', 'TR-002', 'DR-5001', 'Live map', 'My jobs', 'Share my location']) assert.ok(!page.includes(leak), leak)
  })
}

test('a visitor gets no fleet content', () => {
  globalThis.__FLEET_SNAPSHOT = { ...DATA, me: ME }
  for (const path of ['/fleet', '/driver']) {
    const page = renderPage(path, null)
    assert.ok(!page.includes('Fleet dashboard') && !page.includes('TR-002') && !page.includes('My jobs'), path)
  }
})

test('a driver landing on Home is pointed to the portal (Member 3 sentence kept)', () => {
  const page = renderPage('/', driver)
  assert.ok(page.includes('signed in as a driver') && page.includes('Open the driver portal') && page.includes('href="/driver"'))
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

// ---------------------------------------------------------------- driver portal
test('driver portal shows truck, capacity, jobs with priority and location, history and open help', () => {
  globalThis.__FLEET_SNAPSHOT = { me: ME }
  const page = renderPage('/driver', driver)
  for (const text of ['Hello, Meena S', 'TR-002', '200 kg loaded, 100 kg reserved, 200 kg free of 500 kg', 'DR-T1', 'High priority', 'Low priority',
    '100 Feet Road', '12.97840, 77.64080', 'Recent jobs', 'Collected 75 kg, left behind 5 kg', 'Help I asked for', 'About 60 kg extra'.toLowerCase()]) {
    assert.ok(page.toLowerCase().includes(text.toLowerCase()), text)
  }
  assert.ok(page.includes('Navigate (opens Maps)') && page.includes('target="_blank"') && page.includes('rel="noopener noreferrer"'))
  assert.ok(page.includes('&lt;i&gt;behind&lt;/i&gt;') && !page.includes('<i>behind</i>'), 'driver text is escaped')
  assert.ok(page.includes('Unload at depot'))
})

test('driver portal never shows dispatcher data', () => {
  globalThis.__FLEET_SNAPSHOT = { me: ME, ...DATA }
  const page = renderPage('/driver', driver)
  for (const leak of ['Dispatch queue', 'TR-001', 'TR-003', 'Fleet dashboard', 'Register a truck']) assert.ok(!page.includes(leak), leak)
})

test('driver without a truck sees a clear empty state and nothing else', () => {
  globalThis.__FLEET_SNAPSHOT = { me: { driver: { id: 'u1', name: 'New Driver' }, truck: null, tasks: [], history: [], open_assistance: [] } }
  const page = renderPage('/driver', driver)
  assert.ok(page.includes('No truck is linked to your account yet') && !page.includes('My jobs') && !page.includes('Share my location'))
})

test('driver portal: loading, error and stale states', () => {
  globalThis.__FLEET_SNAPSHOT = { loading: true }
  assert.ok(renderPage('/driver', driver).includes('Loading your jobs'))
  globalThis.__FLEET_SNAPSHOT = { errors: { me: 'Cannot reach the server. Check that the backend is running.' } }
  const failed = renderPage('/driver', driver)
  assert.ok(failed.includes('role="alert"') && failed.includes('Cannot reach the server') && failed.includes('Try again') && !failed.includes('My jobs'))
  globalThis.__FLEET_SNAPSHOT = { me: ME, errors: { me: 'The fleet database is unavailable' } }
  const stale = renderPage('/driver', driver)
  assert.ok(stale.includes('may be out of date') && stale.includes('My jobs'))
})

test('a driver with no jobs is told new jobs appear by themselves', () => {
  globalThis.__FLEET_SNAPSHOT = { me: { ...ME, tasks: [], history: [], open_assistance: [] } }
  const page = renderPage('/driver', driver)
  assert.ok(page.includes('No jobs right now') && page.includes('No finished jobs yet') && !page.includes('Help I asked for'))
})

const GEO = { status: 'idle', error: '', fix: null, sent: null, permission: 'prompt', tracking: false, start() {}, stop() {} }
const OK = { ok: true, reason: '' }

test('location sharing: never starts by itself and says so', () => {
  const out = h('LocationSharing', { truck: ME.truck, geo: GEO, support: OK })
  assert.ok(out.includes('Not sharing') && out.includes('Start sharing my location') && !out.includes('Stop sharing'))
  assert.ok(out.includes('Live GPS'), 'the server-side freshness is shown')
})

test('location sharing states: asking, tracking (with accuracy and last sent), denied, unsupported', () => {
  const tracking = h('LocationSharing', { truck: ME.truck, now: 100000, support: OK, geo: { ...GEO, status: 'tracking', tracking: true,
    fix: { latitude: 1, longitude: 1, accuracy: 12.4, at: 95000 }, sent: { at: 90000, accepted: true, reason: '', failed: '' } } })
  assert.ok(tracking.includes('Stop sharing') && tracking.includes('5 s ago, ±12 m') && tracking.includes('10 s ago'))
  assert.ok(h('LocationSharing', { truck: ME.truck, support: OK, geo: { ...GEO, status: 'asking', tracking: true } }).includes('Waiting for your phone'))
  const denied = h('LocationSharing', { truck: ME.truck, support: OK, geo: { ...GEO, status: 'denied', error: 'Location permission is blocked. Allow location for this site' } })
  assert.ok(denied.includes('role="alert"') && denied.includes('Location permission is blocked') && denied.includes('Start sharing my location'))
  const blocked = h('LocationSharing', { truck: ME.truck, support: OK, geo: { ...GEO, permission: 'denied' } })
  assert.ok(blocked.includes('Location is blocked for this site'))
  const unsupported = h('LocationSharing', { truck: ME.truck, support: { ok: false, reason: 'Location only works on a secure (https) page. Open the portal over https.' }, geo: GEO })
  assert.ok(unsupported.includes('secure (https) page') && unsupported.includes('disabled'))
})

test('location sharing reports a refused or unreachable send honestly', () => {
  const refused = h('LocationSharing', { truck: ME.truck, now: 100000, support: OK, geo: { ...GEO, status: 'tracking', tracking: true, sent: { at: 99000, accepted: false, reason: 'OUT_OF_ORDER', failed: '' } } })
  assert.ok(refused.includes('Refused by the office system (out of order)'))
  const down = h('LocationSharing', { truck: ME.truck, now: 100000, support: OK, geo: { ...GEO, status: 'tracking', tracking: true, sent: { at: 99000, accepted: false, reason: '', failed: 'Network Error' } } })
  assert.ok(down.includes('Could not reach the server; will retry'))
})

test('a stale or missing server-side GPS fix is shown on the driver truck', () => {
  const stale = h('LocationSharing', { truck: { ...ME.truck, location: { ...ME.truck.location, freshness: 'STALE', age_seconds: 600 } }, geo: GEO, support: OK })
  assert.ok(stale.includes('Stale GPS · 10 min ago'))
  assert.ok(h('LocationSharing', { truck: { ...ME.truck, location: null }, geo: GEO, support: OK }).includes('No GPS'))
})

test('task card offers exactly the legal next step for each status', () => {
  const buttons = (status) => {
    const out = h('TaskCard', { task: task('t9', status), truck: ME.truck })
    return ['Accept this job', 'Start driving (on my way)', 'I have arrived', 'Complete collection', 'Decline this job…'].filter((label) => out.includes(label))
  }
  assert.deepEqual(buttons('ASSIGNED'), ['Accept this job', 'Start driving (on my way)', 'Decline this job…'])
  assert.deepEqual(buttons('ACCEPTED'), ['Start driving (on my way)', 'Decline this job…'])
  assert.deepEqual(buttons('EN_ROUTE'), ['I have arrived'])
  assert.deepEqual(buttons('ARRIVED'), ['Complete collection'])
  for (const finished of ['COMPLETED', 'CANCELLED', 'DECLINED']) assert.deepEqual(buttons(finished), [], finished)
})

test('completion form has labelled kilogram fields and explains leftover', () => {
  const out = h('TaskCard', { task: task('t2', 'ARRIVED'), truck: { ...ME.truck, available_capacity_kg: 80 } })
  assert.ok(out.includes('Weight collected (kg)') && out.includes('Waste left behind (kg, if any)') && out.includes('Anything you could not fit'))
  assert.ok(out.includes('Planned about 120 kg') && out.includes('200 kg of room for this job'))
})

test('task card shows progress as text, navigation links, and the assistance form', () => {
  const out = h('TaskCard', { task: task('t3', 'EN_ROUTE'), truck: ME.truck })
  assert.ok(out.includes('aria-current="step"') && out.includes('✓ Assigned') && out.includes('En route'))
  assert.ok(out.includes('geo:12.9784,77.6408') && out.includes('Need help with this job?') && out.includes('More waste than expected') && out.includes('Vehicle breakdown'))
})

test('unload: a labelled, confirmed step and nothing to unload when the truck is empty', () => {
  const out = h('DriverTruckCard', { truck: ME.truck, onDone() {} })
  assert.ok(out.includes('Unload at depot…') && !out.includes('disabled=""'))
  assert.ok(h('DriverTruckCard', { truck: { ...ME.truck, current_load_kg: 0 }, onDone() {} }).includes('disabled=""'))
  assert.ok(h('DriverTruckCard', { truck: { ...ME.truck, status: 'MAINTENANCE' }, onDone() {} }).includes('will not send new jobs'))
})

test('simulator panel: off, and on with safe defaults (nothing ticked, controls disabled)', () => {
  const off = h('SimulatorPanel', { trucks: TRUCKS, onTicked() {}, initialStatus: { state: 'off' } })
  assert.ok(off.includes('GPS simulator: off') && off.includes('DEMO_MODE=true') && !off.includes('type="checkbox"'))
  const info = { enabled: true, default_step_m: 250, max_trucks_per_tick: 20, gps_stale_after_seconds: 120 }
  const on = h('SimulatorPanel', { trucks: TRUCKS, onTicked() {}, initialStatus: { state: 'on', info } })
  assert.ok(on.includes('Demo GPS simulator is ON') && on.includes('frozen') && on.includes('Nothing moves by default'))
  assert.equal((on.match(/type="checkbox"/g) ?? []).length, 3)
  assert.ok(!on.includes('checked=""'), 'no truck is ticked by default')
  assert.ok(on.includes('Send one step') && on.includes('Auto-run every 5 s') && /<button[^>]*disabled=""[^>]*>Send one step/.test(on))
})

test('driver and simulator form fields are labelled', () => {
  const info = { enabled: true, default_step_m: 250, max_trucks_per_tick: 20, gps_stale_after_seconds: 120 }
  const pieces = [
    h('TaskCard', { task: task('t2', 'ARRIVED'), truck: ME.truck }), h('DriverTruckCard', { truck: ME.truck, onDone() {} }),
    h('SimulatorPanel', { trucks: TRUCKS, onTicked() {}, initialStatus: { state: 'on', info } }),
  ]
  for (const out of pieces) {
    for (const tag of out.match(/<(select|textarea)\b[^>]*>|<input\b[^>]*type="(?:number|text)"[^>]*>/g) ?? []) {
      const id = tag.match(/\bid="([^"]+)"/)?.[1]
      assert.ok(id, `field without id: ${tag}`)
      assert.ok(out.includes(`for="${id}"`) || tag.includes('aria-label'), `no label for ${id}`)
    }
  }
})
