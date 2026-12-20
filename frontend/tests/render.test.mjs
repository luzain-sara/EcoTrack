// Renders every page to HTML with sample data: catches crashes and checks which
// role may open which page. It does not click anything or run a real browser.
import react from '@vitejs/plugin-react'
import assert from 'node:assert/strict'
import { before, test } from 'node:test'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { build } from 'vite'

const at = (file) => fileURLToPath(new URL(file, import.meta.url))
const outDir = at('../node_modules/.cache/render-test')
let renderPage

before(async () => {
  await build({
    configFile: false,
    logLevel: 'error',
    root: at('..'),
    plugins: [react(), {
      name: 'test-stubs',
      enforce: 'pre',
      resolveId(source) {
        if (source.endsWith('/hooks/useLoad')) return at('./stubs/useLoad.js')
        if (source.endsWith('/MapView')) return at('./stubs/MapView.jsx')
      },
    }],
    build: { ssr: at('./entry.jsx'), outDir, emptyOutDir: true, rollupOptions: { output: { entryFileNames: 'entry.mjs' } } },
  })
  ;({ renderPage } = await import(pathToFileURL(`${outDir}/entry.mjs`)))
})

const person = (role, officer = false) => ({
  id: 'u1', full_name: 'Test Person', role, is_incident_officer: officer,
  email: 't@x.com', phone: '', ward: '', created_at: '2026-12-01T00:00:00+00:00',
})
const citizen = person('citizen')
const admin = person('admin')
const officer = person('admin', true)
const driver = person('driver')

const PAGES = [
  [citizen, '/', 'Report a new issue'],
  [citizen, '/complaints', 'BLR-CMP-1001'],
  [citizen, '/complaints/new', 'Use my current location'],
  [citizen, '/complaints/c1', 'Status history'],
  [citizen, '/incidents', 'BLR-INC-101'],
  [citizen, '/incidents/new', 'Do not touch'],
  [citizen, '/incidents/n1', 'A sealed box'],
  [citizen, '/notifications', 'Complaint verified'],
  [citizen, '/profile', 'Save changes'],
  [null, '/login', 'Create a citizen account'],
  [null, '/register', 'Confirm password'],
  [admin, '/admin/complaints', 'Complaint review'],
  [admin, '/admin/complaints/c1', 'Approve dispatch'],
  [officer, '/admin/incidents', 'IMMEDIATE DANGER'],
  [officer, '/admin/incidents/n1', 'Record a police referral (SIMULATED)'],
  [driver, '/', 'signed in as a driver'],
]

for (const [profile, path, expected] of PAGES) {
  test(`${profile?.role ?? 'visitor'} sees ${path}`, () => {
    assert.ok(renderPage(path, profile).includes(expected), `"${expected}" missing`)
  })
}

const BLOCKED = [
  [citizen, '/admin/complaints'], [citizen, '/admin/complaints/c1'], [citizen, '/admin/incidents'],
  [citizen, '/admin/incidents/n1'], [driver, '/admin/complaints'], [driver, '/complaints/new'],
  [driver, '/incidents/n1'], [admin, '/admin/incidents'], [admin, '/admin/incidents/n1'],
]

for (const [profile, path] of BLOCKED) {
  test(`${profile.role} is blocked from ${path}`, () => {
    const html = renderPage(path, profile)
    assert.ok(html.includes('do not have permission'))
    assert.ok(!html.includes('BLR-'), 'page content leaked')
  })
}

test('a visitor gets no protected content', () => {
  for (const path of ['/', '/complaints', '/admin/complaints', '/admin/incidents/n1']) {
    assert.ok(!renderPage(path, null).includes('BLR-'), path)
  }
})

// ---- small usability fixes ----
const withLoad = (override, fn) => {
  globalThis.__useLoadOverride = override
  try { return fn() } finally { delete globalThis.__useLoadOverride }
}

test('admin list with nothing submitted says so, not "match these filters"', () => {
  const html = withLoad({ data: { items: [], total: 0 } }, () => renderPage('/admin/complaints', admin))
  assert.ok(html.includes('No complaints have been submitted yet.'))
  assert.ok(!html.includes('match these filters'))
})

test('a 404 has no retry button but a server error does', () => {
  const missing = withLoad({ error: 'Complaint not found', status: 404 }, () => renderPage('/complaints/c1', citizen))
  assert.ok(missing.includes('Complaint not found'))
  assert.ok(!missing.includes('Try again'))
  const broken = withLoad({ error: 'Database error', status: 502 }, () => renderPage('/complaints/c1', citizen))
  assert.ok(broken.includes('Try again'))
})

test('a malformed id in the address gives a plain sentence', async () => {
  const { errorMessage } = await import(pathToFileURL(`${outDir}/entry.mjs`))
  const bad = { response: { status: 422, data: { detail: [{ loc: ['path', 'incident_id'], msg: 'Input should be a valid UUID' }] } } }
  assert.equal(errorMessage(bad), 'This link is not valid. Go back and open the item from your list.')
  const form = { response: { data: { detail: [{ loc: ['body', 'address'], msg: 'too short' }] } } }
  assert.equal(errorMessage(form), 'address: too short')
})

test('the navigation wraps on small screens instead of scrolling sideways', () => {
  const html = renderPage('/', citizen)
  const nav = html.match(/<nav[^>]*>/)[0]
  assert.ok(nav.includes('flex-wrap'))
  assert.ok(!nav.includes('overflow-x'))
  for (const tab of ['Dashboard', 'Report', 'My complaints', 'Incidents']) assert.ok(html.includes(tab), tab)
})

// ---- M3-R1 / M3-R3: dispatch errors, fresh recommendations, cancellation ----
const entry = () => import(pathToFileURL(`${outDir}/entry.mjs`))
const apiError = (status, data) => ({ response: { status, data }, message: 'Request failed' })

test('a refusal from the dispatch service keeps its meaning instead of "did not respond correctly"', async () => {
  const { dispatchProblem } = await entry()
  const problem = dispatchProblem(apiError(409, {
    detail: 'The recommended truck no longer has enough free capacity (needs 180 kg, 100 kg free). Request a new recommendation.',
    code: 'INSUFFICIENT_CAPACITY', kind: 'BUSINESS', retryable: false, outcome_uncertain: false }))
  assert.equal(problem.code, 'INSUFFICIENT_CAPACITY')
  assert.match(problem.message, /needs 180 kg, 100 kg free/)
  assert.deepEqual([problem.kind, problem.retryable, problem.uncertain, problem.fromDispatch], ['BUSINESS', false, false, true])
})

test('a timeout from the dispatch service is retryable and says the action may have happened', async () => {
  const { dispatchProblem } = await entry()
  const problem = dispatchProblem(apiError(504, {
    detail: 'The truck dispatch service did not answer in time. The action may or may not have gone through. Repeating it is safe.',
    code: 'DISPATCH_TIMEOUT', kind: 'TIMEOUT', retryable: true, outcome_uncertain: true }))
  assert.deepEqual([problem.kind, problem.retryable, problem.uncertain], ['TIMEOUT', true, true])
  assert.match(problem.message, /may or may not have gone through/)
})

test('when OUR server cannot be reached the page cannot know whether the action happened', async () => {
  const { dispatchProblem } = await entry()
  for (const code of ['ERR_NETWORK', 'ECONNABORTED']) {
    const problem = dispatchProblem({ code, message: 'x' })
    assert.equal(problem.uncertain, true)
    assert.match(problem.message, /reload before repeating/)
  }
})

test('errors that are not about dispatch keep their ordinary message', async () => {
  const { dispatchProblem } = await entry()
  assert.equal(dispatchProblem(apiError(409, { detail: 'A complaint cannot move from IN_PROGRESS to REJECTED' })).message,
    'A complaint cannot move from IN_PROGRESS to REJECTED')
  assert.equal(dispatchProblem(apiError(422, { detail: [{ loc: ['body', 'note'], msg: 'too short' }] })).message, 'note: too short')
  assert.equal(dispatchProblem(undefined).fromDispatch, false)
})

test('a second click while an action is running is ignored, and the lock is released afterwards, even after a failure', async () => {
  const { singleFlight } = await entry()
  const once = singleFlight()
  let runs = 0
  let release
  const first = once(() => { runs += 1; return new Promise((resolve) => { release = resolve }) })
  assert.equal(await once(() => { runs += 1 }), undefined) // the repeated click
  assert.equal(runs, 1)
  release('done')
  assert.equal(await first, 'done')
  await assert.rejects(once(async () => { throw new Error('boom') }), /boom/)
  assert.equal(await once(async () => 'again'), 'again')
})

test('only complaints that are not yet being collected can be rejected or marked duplicate', async () => {
  const { canReject } = await entry()
  for (const status of ['SUBMITTED', 'UNDER_REVIEW', 'VERIFIED', 'ASSIGNED']) assert.equal(canReject(status), true, status)
  for (const status of ['IN_PROGRESS', 'RESOLVED', 'REJECTED', 'DUPLICATE']) assert.equal(canReject(status), false, status)
})

const truck = { truck_id: 'TR-002', registration: 'KA-01-TR-002', driver_name: 'Ravi', distance_km: 1.1, available_capacity_kg: 200, eta_minutes: 3 }
const detail = (over = {}, dispatch = undefined) => ({
  id: 'c1', tracking_id: 'BLR-CMP-1001', category: 'OVERFLOWING_BIN', description: 'Bin is overflowing', address: 'MG Road',
  area: 'Shivaji Nagar', latitude: 12.97, longitude: 77.6, status: 'VERIFIED', created_at: '2026-12-10T10:00:00+00:00',
  updated_at: '2026-12-10T10:00:00+00:00', priority: 'HIGH', citizen: { full_name: 'Asha', phone: '99999' },
  bin_id: null, images: [], history: [], collection: null,
  dispatch: dispatch === undefined ? { request_id: 'DR-5001', approved: false, truck, outcome: 'RECOMMENDED', message: null,
    rejected: [], recommended_at: '2026-12-20T09:00:00+00:00', expired: false, cancellation: null } : dispatch,
  ...over,
})
const page = (data) => withLoad({ data }, () => renderPage('/admin/complaints/c1', admin))

test('a fresh recommendation can be approved or replaced', () => {
  const html = page(detail())
  assert.ok(html.includes('Approve dispatch') && html.includes('Request a new recommendation'))
})

test('an expired recommendation cannot be approved, only replaced', () => {
  const html = page(detail({}, { request_id: 'DR-5001', approved: false, truck, outcome: 'RECOMMENDED', expired: true, rejected: [], cancellation: null }))
  assert.ok(!html.includes('Approve dispatch'), 'an expired recommendation must not offer Approve')
  assert.ok(html.includes('This recommendation has expired') && html.includes('Request a new recommendation'))
})

test('no eligible truck is explained truck by truck and offers to ask again', () => {
  const html = page(detail({}, { request_id: 'DR-5001', approved: false, truck: null, outcome: 'NO_TRUCK_AVAILABLE',
    message: 'No truck can take this collection right now. Considered: 2 trucks with too little free capacity.',
    rejected: [{ truck_id: 'TR-001', reasons: [{ code: 'INSUFFICIENT_CAPACITY', message: 'Needs 180 kg but only 50 kg free' }] },
      { truck_id: 'TR-003', reasons: [{ code: 'TRUCK_NOT_ACTIVE', message: '' }] }], expired: false, cancellation: null }))
  assert.ok(html.includes('No truck can take this collection right now'))
  assert.ok(html.includes('TR-001') && html.includes('Needs 180 kg but only 50 kg free') && html.includes('Truck not active'))
  assert.ok(html.includes('Ask again') && !html.includes('Approve dispatch'))
})

test('a recommendation the dispatch service refused is gone, with the reason, and a new one can be requested', () => {
  const html = page(detail({}, { request_id: 'DR-5001', approved: false, truck: null, outcome: 'INVALIDATED',
    message: 'The recommended truck no longer has enough free capacity. Request a new recommendation.', rejected: [], expired: false, cancellation: null }))
  assert.ok(html.includes('no longer has enough free capacity') && html.includes('Ask again'))
  assert.ok(!html.includes('Approve dispatch') && !html.includes('KA-01-TR-002'))
})

test('an unavailable recommendation says so', () => {
  const html = page(detail({}, { request_id: 'DR-5001', approved: false, truck: null, outcome: 'UNAVAILABLE',
    message: 'The dispatch service has not produced a truck recommendation yet. Try again in a moment.', rejected: [], expired: false, cancellation: null }))
  assert.ok(html.includes('has not produced a truck recommendation yet') && html.includes('Ask again'))
})

test('a complaint that was never sent offers the first request', () => {
  const html = page(detail({}, null))
  assert.ok(html.includes('Request truck recommendation') && !html.includes('Ask again'))
})

test('an assigned complaint can be rejected, with a warning that the truck request is cancelled first', () => {
  const html = page(detail({ status: 'ASSIGNED' }, { request_id: 'DR-5001', approved: true, truck, outcome: 'RECOMMENDED', expired: false, rejected: [], cancellation: null }))
  assert.ok(html.includes('Reject or mark as duplicate'))
  assert.ok(html.includes('first cancels the truck request and frees the truck'))
})

test('a complaint that was never dispatched gets no cancellation warning', () => {
  const html = page(detail({ status: 'UNDER_REVIEW' }, null))
  assert.ok(html.includes('Reject or mark as duplicate') && !html.includes('first cancels the truck request'))
})

test('a collection that is under way or finished cannot be rejected from the page', () => {
  for (const status of ['IN_PROGRESS', 'RESOLVED']) {
    const html = page(detail({ status }, { request_id: 'DR-5001', approved: true, truck, outcome: 'RECOMMENDED', expired: false, rejected: [], cancellation: null }))
    assert.ok(!html.includes('Reject or mark as duplicate'), status)
  }
})

test('an unconfirmed cancellation is shown as unfinished, with a way to check and to retry', () => {
  const html = page(detail({ status: 'ASSIGNED' }, { request_id: 'DR-5001', approved: true, truck, outcome: 'RECOMMENDED', expired: false, rejected: [],
    cancellation: { status: 'PENDING', attempts: 1, error: 'DISPATCH_TIMEOUT', cancelled_at: null } }))
  assert.ok(html.includes('Cancellation not confirmed') && html.includes('has not been closed'))
  assert.ok(html.includes('Check fleet status') && html.includes('Reject or mark as duplicate'))
})

test('while a cancellation is unfinished no dispatch buttons are offered', () => {
  const html = page(detail({}, { request_id: 'DR-5001', approved: false, truck, outcome: 'RECOMMENDED', expired: false, rejected: [],
    cancellation: { status: 'PENDING', attempts: 1, error: 'DISPATCH_TIMEOUT', cancelled_at: null } }))
  assert.ok(!html.includes('Approve dispatch') && !html.includes('Request a new recommendation') && !html.includes('Ask again'))
})

test('a cancellation the fleet confirmed but the complaint has not caught up with says how to finish', () => {
  const html = page(detail({ status: 'ASSIGNED' }, { request_id: 'DR-5001', approved: true, truck, outcome: 'RECOMMENDED', expired: false, rejected: [],
    cancellation: { status: 'CONFIRMED', attempts: 1, error: null, cancelled_at: '2026-12-20T09:30:00+00:00' } }))
  assert.ok(html.includes('Truck request cancelled') && html.includes('to finish closing this complaint'))
  assert.ok(!html.includes('Check fleet status'))
})

test('a closed complaint records that the fleet confirmed the cancellation', () => {
  const html = page(detail({ status: 'REJECTED' }, { request_id: 'DR-5001', approved: true, truck, outcome: 'RECOMMENDED', expired: false, rejected: [],
    cancellation: { status: 'CONFIRMED', attempts: 1, error: null, cancelled_at: '2026-12-20T09:30:00+00:00' } }))
  assert.ok(html.includes('confirmed this truck request was cancelled'))
  assert.ok(!html.includes('Cancellation not confirmed'))
})

test('the result of a fleet status check is shown, and a mismatch is a warning', () => {
  const mismatch = page(detail({ status: 'ASSIGNED' }, { request_id: 'DR-5001', approved: true, truck, outcome: 'RECOMMENDED', expired: false, rejected: [], cancellation: null,
    reconciliation: { upstream_status: 'CANCELLED', consistent: false, message: 'The fleet service shows this request as cancelled but the complaint is still Assigned.' } }))
  assert.ok(mismatch.includes('shows this request as cancelled but the complaint is still Assigned'))
})

test('citizens never see dispatch or cancellation details', () => {
  const html = withLoad({ data: { ...detail({ status: 'ASSIGNED' }, null), collection: { registration: 'KA-01-TR-002', eta_minutes: 3, assigned_at: null, is_mock: false } } },
    () => renderPage('/complaints/c1', citizen))
  for (const secret of ['DR-5001', 'Check fleet status', 'cancel', 'dispatch service']) assert.ok(!html.toLowerCase().includes(secret.toLowerCase()), secret)
})

// ---- final integration corrections: cancellation safety, eligibility reasons, reassignment ----
const reassigned = { request_id: 'DR-5001', approved: false, truck: null, outcome: 'REASSIGNED', expired: false, rejected: [], cancellation: null,
  message: 'The fleet team withdrew the truck that was assigned to this request, so it is waiting for a new truck. The complaint is back to Verified.',
  reassigned_at: '2026-12-20T10:00:00+00:00' }

test('a refused cancellation shows the fleet\'s reason as plain words and keeps its code', async () => {
  const { dispatchProblem } = await entry()
  const problem = dispatchProblem(apiError(409, {
    detail: 'The truck is already on its way to this collection (or at the site), so it cannot be cancelled from the complaint portal. The complaint has not been changed.',
    code: 'REQUEST_IN_PROGRESS', kind: 'BUSINESS', retryable: false, outcome_uncertain: false, extra: { status: 'EN_ROUTE' } }))
  assert.equal(problem.code, 'REQUEST_IN_PROGRESS')
  assert.ok(problem.message.includes('already on its way') && problem.message.includes('has not been changed'))
  assert.equal(problem.uncertain, false)
  assert.equal(problem.retryable, false)
  assert.equal(problem.fromDispatch, true)
})

test('structured eligibility reasons never render as [object Object]', async () => {
  const { dispatchProblem } = await entry()
  const problem = dispatchProblem(apiError(409, {
    detail: 'The recommended truck can no longer take this job: the truck has no recent GPS position; the truck has no driver linked. Request a new recommendation.',
    code: 'TRUCK_NOT_ELIGIBLE', kind: 'BUSINESS', retryable: false, outcome_uncertain: false,
    extra: { reasons: [{ code: 'GPS_NOT_FRESH', message: 'The truck has no recent GPS position.' }, { code: 'NO_DRIVER', message: 'The truck has no driver linked.' }] } }))
  assert.ok(problem.message.includes('no recent GPS position') && problem.message.includes('no driver linked'))
  assert.ok(!problem.message.includes('[object Object]'))
})

test('the reject warning says an under-way collection cannot be cancelled from here', async () => {
  const { REJECT_WARNING } = await entry()
  assert.ok(REJECT_WARNING.includes('already on its way'))
})

test('an assigned complaint can be compared with the fleet at any time', () => {
  const html = page(detail({ status: 'ASSIGNED' }, { request_id: 'DR-5001', approved: true, truck, outcome: 'RECOMMENDED', expired: false, rejected: [], cancellation: null }))
  assert.ok(html.includes('Check fleet status'))
})

test('the manual fleet check is only offered while a truck request is live', async () => {
  const { canCheckFleet } = await entry()
  const live = { request_id: 'DR-5001', cancellation: null }
  for (const status of ['VERIFIED', 'ASSIGNED', 'IN_PROGRESS']) assert.equal(canCheckFleet({ status, dispatch: live }), true, status)
  for (const status of ['RESOLVED', 'REJECTED', 'DUPLICATE', 'SUBMITTED']) assert.equal(canCheckFleet({ status, dispatch: live }), false, status)
  assert.equal(canCheckFleet({ status: 'ASSIGNED', dispatch: null }), false)
  assert.equal(canCheckFleet({ status: 'ASSIGNED', dispatch: { request_id: 'DR-5001', cancellation: { status: 'PENDING' } } }), false)
})

test('only an assigned complaint with a truck request is checked automatically, and a quiet check shows only what it found', async () => {
  const { shouldAutoCheck, autoCheckFoundSomething } = await entry()
  assert.equal(shouldAutoCheck({ status: 'ASSIGNED', dispatch: { request_id: 'DR-5001', cancellation: null } }), true)
  for (const c of [{ status: 'VERIFIED', dispatch: { request_id: 'DR-5001' } }, { status: 'IN_PROGRESS', dispatch: { request_id: 'DR-5001' } },
    { status: 'ASSIGNED', dispatch: null }, { status: 'ASSIGNED', dispatch: { request_id: 'DR-5001', cancellation: { status: 'PENDING' } } }, null]) {
    assert.equal(shouldAutoCheck(c), false, JSON.stringify(c))
  }
  const before = { status: 'ASSIGNED' }
  assert.equal(autoCheckFoundSomething(before, { status: 'ASSIGNED', dispatch: { reconciliation: { consistent: true } } }), false)
  assert.equal(autoCheckFoundSomething(before, { status: 'VERIFIED', dispatch: { reconciliation: { consistent: true, reassigned: true } } }), true)
  assert.equal(autoCheckFoundSomething(before, { status: 'ASSIGNED', dispatch: { reconciliation: { consistent: false } } }), true)
  assert.equal(autoCheckFoundSomething(before, undefined), false)
})

test('after the fleet withdraws a truck the official sees why, no stale truck, no Approve, and can ask for a new one', () => {
  const html = page(detail({}, reassigned))
  assert.ok(html.includes('The fleet team withdrew the truck') && html.includes('Request a new truck'))
  assert.ok(!html.includes('Approve dispatch') && !html.includes('KA-01-TR-002') && !html.includes('Recommended truck') && !html.includes('Dispatched truck'))
  assert.ok(!html.includes('Request a new recommendation'), 'there is no truck to refresh: the only action is to ask for a new one')
})

test('the check that found a withdrawn truck says so in a success banner, not a warning', () => {
  const html = page(detail({}, { ...reassigned, reconciliation: { upstream_status: 'OPEN', consistent: true, reassigned: true, message: 'Back to Verified; request a new truck.' } }))
  assert.ok(html.includes('Back to Verified; request a new truck.'))
})

test('a fresh recommendation after reassignment is approvable again', () => {
  const html = page(detail())
  assert.ok(html.includes('Approve dispatch') && html.includes('KA-01-TR-002'))
})

test('the citizen sees a verified complaint after reassignment: no truck and no fleet detail', () => {
  const html = withLoad({ data: { ...detail({}, null), collection: null } }, () => renderPage('/complaints/c1', citizen))
  for (const secret of ['KA-01-TR-002', 'DR-5001', 'withdrew', 'Check fleet status', 'REASSIGNED']) assert.ok(!html.includes(secret), secret)
})
