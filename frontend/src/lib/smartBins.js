// Smart bin data layer of the municipal dashboard (Member 1's backend: app/smartbins, docs/SMART_BIN_BACKEND.md).
// Pure functions plus one loader, so the mapping from real API answers to the dashboard can be tested without a browser.
//
//   Smart Bins, City Map, Overview bin figures  GET  /api/smart-bins                 (admin JWT)
//   Collection Alerts                           GET  /api/smart-bins/alerts?status=OPEN  and
//                                               POST /api/smart-bins/alerts/{id}/resolve  (persistent)
//   Analytics (fill trend, availability ...)    GET  /api/smart-bins/analytics?days=N
//   Collection requests (Smart Bins page)       GET  /api/smart-bins/collections, and per bin POST /{id}/collection[/retry|/cancel]
//                                               (the bins' requests to the fleet service; approving a truck is never done here)
// When the bin service cannot be reached the dashboard falls back to its labelled demonstration bins; it never mixes the two.
import { api, errorMessage } from './api'

export const BIN_POLL_MS = 15000                      // sensors report every 30 s by default; this is an overview
const data = (response) => response.data

export const binsApi = {
  list: () => api.get('/smart-bins').then(data),
  alerts: (status = 'OPEN', limit = 200) => api.get('/smart-bins/alerts', { params: { status, limit } }).then(data),
  analytics: (days = 7) => api.get('/smart-bins/analytics', { params: { days } }).then(data),
  resolve: (id, note) => api.post(`/smart-bins/alerts/${encodeURIComponent(id)}/resolve`, note ? { note } : {}).then(data),
  collections: () => api.get('/smart-bins/collections').then(data),
  // Without an entry the body is empty and the server uses the bin's measured net waste weight (which only it knows). An entry is an
  // official's MEASURED quantity for a bin with no valid weight (measuredBody validates it and requires the confirmation).
  requestCollection: (binId, entry) => api.post(`/smart-bins/${encodeURIComponent(binId)}/collection`, measuredBody(entry)).then(data),
  rearmCollection: (binId) => api.post(`/smart-bins/${encodeURIComponent(binId)}/collection/rearm`, { confirm_no_related_work: true }).then(data),
  retryCollection: (binId) => api.post(`/smart-bins/${encodeURIComponent(binId)}/collection/retry`).then(data),
  cancelCollection: (binId, reason) => api.post(`/smart-bins/${encodeURIComponent(binId)}/collection/cancel`, { reason }).then(data),
}

export const RESOLVED_SHOWN = 20

/** One poll: bins, open alerts and the latest resolved ones. A failing list reports its own error and the others still load. */
export async function loadSmartBins(calls = binsApi) {
  const names = ['bins', 'alerts', 'resolved']
  const settled = await Promise.allSettled([calls.list(), calls.alerts('OPEN', 200), calls.alerts('RESOLVED', RESOLVED_SHOWN)])
  const snapshot = { errors: {} }
  settled.forEach((result, index) => {
    if (result.status === 'fulfilled') snapshot[names[index]] = result.value
    else snapshot.errors[names[index]] = errorMessage(result.reason)
  })
  return snapshot
}

export const resolveAlert = (id, note, calls = binsApi) => calls.resolve(id, note)

/** The collection requests, polled on their own so a failure here never hides the bins. */
export async function loadCollections(calls = binsApi) {
  try { return { collections: await calls.collections(), errors: {} } }
  catch (error) { return { errors: { collections: errorMessage(error) } } }
}
export const requestCollection = (binId, entry = null, calls = binsApi) => calls.requestCollection(binId, entry)
export const rearmCollection = (binId, calls = binsApi) => calls.rearmCollection(binId)
export const retryCollection = (binId, calls = binsApi) => calls.retryCollection(binId)
export const cancelCollection = (binId, reason, calls = binsApi) => calls.cancelCollection(binId, reason)

// ---------------------------------------------------------------- words and times
const STATUS_WORDS = { NORMAL: 'Normal', WARNING: 'Warning', CRITICAL: 'Critical', OFFLINE: 'Offline', NO_DATA: 'No data' }
export const statusWord = (status) => STATUS_WORDS[status] || 'No data'

/** "just now", "5 min ago", "2 h ago", "3 d ago" from a number of seconds. */
export function ago(seconds) {
  if (seconds == null || !Number.isFinite(seconds)) return 'never'
  if (seconds < 10) return 'just now'
  if (seconds < 60) return `${Math.round(seconds)} s ago`
  if (seconds < 3600) return `${Math.round(seconds / 60)} min ago`
  if (seconds < 172800) return `${Math.round(seconds / 3600)} h ago`
  return `${Math.round(seconds / 86400)} d ago`
}

const secondsSince = (iso, now) => (iso ? Math.max(0, (now - Date.parse(iso)) / 1000) : null)
const num = (value) => (value == null ? null : Number(value))
const trim = (value) => (value == null ? null : Math.round(Number(value) * 100) / 100)

// ---------------------------------------------------------------- bins
/** Rows in the shape the dashboard's tables and map already use (id, area, location, weight, capacity, fill, status, online, time, lat, lng). */
export function binRows(items = []) {
  return items.map((b) => ({
    key: b.bin_id, id: b.bin_id, area: b.area || '—', location: b.label, address: b.address || null,
    weight: trim(b.weight_kg), capacity: num(b.capacity_kg), ratedKg: num(b.rated_kg),
    fill: b.fill_level_percent, status: statusWord(b.status), online: b.online === true, hasData: b.has_data === true,
    stale: b.stale === true, weightAlarm: b.weight_alarm === true, time: ago(b.seconds_since_last_reading),
    lat: b.latitude, lng: b.longitude, openAlerts: b.open_alerts ?? 0, intervalSeconds: b.report_interval_seconds,
    // collection (dispatch) figures: each signal as a percentage, only while it is fresh; null when it cannot be told
    weightPercent: b.utilization?.weight_percent ?? null, fillPercent: b.utilization?.fill_percent ?? null,
    weightFresh: b.utilization?.weight_fresh === true, capacityKnown: b.utilization?.weight_capacity_known === true,
    signalsDisagree: b.utilization?.signals_disagree === true,
    collectWeight: b.collection_thresholds?.collect_weight_percent ?? null, collectFill: b.collection_thresholds?.collect_fill_percent ?? null,
    rearmWeight: b.collection_thresholds?.rearm_weight_percent ?? null, rearmFill: b.collection_thresholds?.rearm_fill_percent ?? null,
    warnings: b.warnings || [],
  }))
}

// ---------------------------------------------------------------- collection requests (SMART_BIN requests to the fleet service)
const STAGE_TONE = { SEND_FAILED: 'bad', AWAITING_WEIGHT: 'bad', NO_TRUCK: 'wait', PENDING_APPROVAL: 'wait', RECOMMENDING: 'wait', WAITING_TO_SEND: 'wait',
  RETRYING: 'wait', BLOCKED_BY_FOLLOW_UP: 'wait', NEEDS_INVESTIGATION: 'bad', COMPETING_REQUEST: 'bad', REQUEST_LEFT_IN_FLEET: 'bad', INTEGRATION_OFF: 'wait', ASSIGNED: 'info', EN_ROUTE: 'info', COLLECTED: 'ok', CANCELLED: 'idle' }

/** A quantity an official MEASURED (0.01 to 2000 kg, two decimals), checked here the way the server checks it. Returns the number, or null. */
export function measuredQuantity(text) {
  const raw = String(text ?? '').trim()
  if (!/^\d+(\.\d+)?$/.test(raw)) return null
  const value = Number(raw)
  return value >= 0.01 && value <= 2000 ? Math.round(value * 100) / 100 : null
}
/** The body of a manual request: empty (the bin's sensor weight is used) or an official's measured quantity with their confirmation. */
export function measuredBody(entry) {
  if (!entry) return {}
  const quantity = measuredQuantity(entry.quantity)
  if (quantity == null) throw new Error('Enter the measured quantity in kilograms, between 0.01 and 2000.')
  if (entry.confirmed !== true) throw new Error('Confirm that this quantity was measured, not estimated.')
  const note = String(entry.note ?? '').trim()
  return { measured_quantity_kg: quantity, confirm_measured: true, ...(note ? { note: note.slice(0, 200) } : {}) }
}
/** One row per open collection request (and per collected one whose bin still reads full), in the shape the dashboard table uses. */
export function collectionRows(items = []) {
  return items.map((c) => ({
    key: c.cycle_id, binId: c.bin_id, cycleKey: c.cycle_key, state: c.state, stage: c.stage, stageLabel: c.stage_label, tone: STAGE_TONE[c.stage] || 'idle',
    message: c.message, needsAttention: c.needs_attention === true, waiting: c.waiting_for_truck === true,
    kg: trim(c.estimated_quantity_kg), kgSource: c.estimate_source, trigger: c.trigger?.source || null,
    enteredAt: c.estimate_entry?.entered_at || null, enteredNote: c.estimate_entry?.note || null, canEnterQuantity: c.can_enter_quantity === true,
    openFollowUps: c.follow_up?.open_follow_ups ?? null, leftoverStatus: c.leftover_status || null, leftovers: c.leftovers || null,
    blocked: c.follow_up?.blocked === true, blockedSince: c.follow_up?.since || null, blockedChecks: c.follow_up?.checks ?? 0, nextCheck: c.follow_up?.next_check_at || null,
    fleetId: c.fleet?.request_id || null, truck: c.fleet?.truck_id || null, assignment: c.fleet?.assignment_status || null, reassignments: c.fleet?.reassignments || 0,
    attempts: c.send?.attempts ?? 0, maxAttempts: c.send?.max_attempts ?? null, uncertain: c.send?.outcome_uncertain === true, nextAttempt: c.send?.next_attempt_at || null,
    error: c.error?.message || null, errorCode: c.error?.code || null, cancelState: c.cancel?.state || 'NONE', stillFull: c.still_full === true,
    rearmHeld: c.rearm?.held === true, canConfirmRearm: c.rearm?.can_confirm === true,
    canRetry: c.can_retry === true, canCancel: c.can_cancel === true, weightNow: trim(c.current?.weight_kg), disagree: c.current?.signals_disagree === true,
  }))
}
export const collectionByBin = (rows = []) => Object.fromEntries(rows.map((r) => [r.binId, r]))
export function collectionStats(rows = []) {
  const count = (test) => rows.filter(test).length
  return { open: count((r) => r.state !== 'COLLECTED'), needsAttention: count((r) => r.needsAttention), waitingForTruck: count((r) => r.waiting),
    enRoute: count((r) => r.stage === 'EN_ROUTE'), failed: count((r) => ['SEND_FAILED', 'NEEDS_INVESTIGATION', 'COMPETING_REQUEST', 'REQUEST_LEFT_IN_FLEET'].includes(r.stage)), awaitingRearm: count((r) => r.rearmHeld),
    blocked: count((r) => r.blocked) }
}

export function binStats(rows = []) {
  const count = (status) => rows.filter((r) => r.status === status).length
  return { total: rows.length, normal: count('Normal'), warning: count('Warning'), critical: count('Critical'), offline: count('Offline'), noData: count('No data'),
    online: rows.filter((r) => r.online).length, openAlerts: rows.reduce((sum, r) => sum + r.openAlerts, 0) }
}

/** Total weight on the sensors that are currently reporting (stale and offline bins are not counted as current). */
export const monitoredKg = (rows = []) => Math.round(100 * rows.filter((r) => r.online && r.weight != null).reduce((sum, r) => sum + r.weight, 0)) / 100

export function areaCounts(rows = []) {
  const counts = new Map()
  for (const r of rows) counts.set(r.area, (counts.get(r.area) || 0) + 1)
  return [...counts].map(([area, bins]) => ({ area, bins })).sort((a, b) => b.bins - a.bins || a.area.localeCompare(b.area))
}

// ---------------------------------------------------------------- alerts
const ALERT_WORDS = { CRITICAL: 'Critical', WARNING: 'Warning', INFO: 'Warning' }
export function alertRows(items = [], now = Date.now()) {
  return items.map((a) => ({
    id: a.id, bin: a.bin_id, type: a.alert_type, level: a.alert_type === 'OFFLINE' ? 'Offline' : a.alert_type === 'WEIGHT_NEAR_RATING' ? 'Sensor fault' : ALERT_WORDS[a.severity] || 'Warning',
    area: [a.area, a.bin_label].filter(Boolean).join(' · ') || a.bin_id, fill: a.fill_level_percent, message: a.message,
    time: ago(secondsSince(a.opened_at, now)), resolved: a.status === 'RESOLVED', weight: a.weight_kg,
  }))
}

// ---------------------------------------------------------------- analytics
export const PERIODS = { '7 days': 7, '30 days': 30, '90 days': 90 }
export function dailySeries(analytics) {
  return (analytics?.daily || []).map((d) => ({
    day: new Date(`${d.date}T00:00:00Z`).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', timeZone: 'UTC' }),
    average: d.average_fill_percent, peak: d.max_fill_percent, readings: d.readings,
  }))
}

/** Average availability of the bins that have ever reported (share of expected readings actually received). */
export function availabilityPct(analytics) {
  const reporting = (analytics?.bins || []).filter((b) => b.readings > 0)
  if (!reporting.length) return null
  return Math.round(reporting.reduce((sum, b) => sum + b.availability_percent, 0) / reporting.length)
}
