import { ACTIVE_ASSIGNMENT_STATUSES, QUEUE_STATUSES, STAFF_CANCELLABLE_SOURCES } from './fleetConstants.js'

// Pure helpers for fleet screens (no React, no network) - unit tested with node --test.
// Capacity rule (BR-01): available = max - load - reserved.

const round2 = (value) => Math.round(value * 100) / 100

export function availableKg(truck) {
  return round2(truck.max_capacity_kg - truck.current_load_kg - truck.reserved_kg)
}

/** Share of the truck physically loaded, 0-100. */
export function utilizationPct(truck) {
  return truck.max_capacity_kg > 0 ? round1(100 * truck.current_load_kg / truck.max_capacity_kg) : 0
}

/** Share loaded or promised to assignments, 0-100. */
export function committedPct(truck) {
  return truck.max_capacity_kg > 0
    ? round1(100 * (truck.current_load_kg + truck.reserved_kg) / truck.max_capacity_kg) : 0
}

function round1(value) { return Math.round(value * 10) / 10 }

export function formatKg(value) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return '—'
  return `${Number(value).toLocaleString('en-IN', { maximumFractionDigits: 2 })} kg`
}

/** "12 s ago", "3 min ago", "2 h ago". */
export function ageText(seconds) {
  if (seconds === null || seconds === undefined) return 'never'
  if (seconds < 60) return `${Math.max(0, Math.round(seconds))} s ago`
  if (seconds < 3600) return `${Math.round(seconds / 60)} min ago`
  return `${Math.round(seconds / 3600)} h ago`
}

export const labelOf = (map, key) => map[key] ?? String(key ?? '—').replaceAll('_', ' ').toLowerCase()

// ---------------------------------------------------------------------------------------------
// Dashboard helpers (Phase 4). They only SHOW what the server computed: no eligibility, ranking or
// scoring happens here. Freshness, capacity, scores and reasons all come from the API.

export const isQueued = (request) => QUEUE_STATUSES.includes(request?.status)
export const isActiveAssignment = (assignment) => ACTIVE_ASSIGNMENT_STATUSES.includes(assignment?.status)

/** Free kg as reported by the server (falls back to max - load - reserved if the field is missing). */
export const freeKg = (truck) => truck.available_capacity_kg ?? availableKg(truck)

/**
 * Widths (0-100) for the three parts of the capacity bar: loaded, reserved (promised), free.
 * Clamped so rounding or bad data can never overflow the bar.
 */
export function capacitySegments(truck) {
  const max = Number(truck.max_capacity_kg) || 0
  if (max <= 0) return { loaded: 0, reserved: 0, free: 100 }
  const loaded = Math.min(100, Math.max(0, 100 * truck.current_load_kg / max))
  const reserved = Math.min(100 - loaded, Math.max(0, 100 * truck.reserved_kg / max))
  return { loaded: round1(loaded), reserved: round1(reserved), free: round1(Math.max(0, 100 - loaded - reserved)) }
}

/** Text + tone for a truck's GPS state. Never colour-only: the label always says what it means. */
export function freshnessInfo(location) {
  if (!location || location.freshness === 'NO_FIX') return { key: 'NO_FIX', label: 'No GPS', detail: 'no position received', tone: 'red' }
  if (location.freshness === 'STALE') return { key: 'STALE', label: 'Stale GPS', detail: ageText(location.age_seconds), tone: 'amber' }
  return { key: 'FRESH', label: 'Live GPS', detail: ageText(location.age_seconds), tone: 'emerald' }
}

/** "5 min ago" for an ISO timestamp, relative to `now` (ms). */
export function sinceText(iso, now = Date.now()) {
  const time = Date.parse(iso)
  if (!iso || Number.isNaN(time)) return '—'
  return ageText(Math.max(0, (now - time) / 1000))
}

export const formatKm = (km) => (km === null || km === undefined || Number.isNaN(Number(km)) ? '—' : `${Number(km).toFixed(1)} km`)
export const formatEta = (minutes) => (minutes === null || minutes === undefined || Number.isNaN(Number(minutes)) ? '—' : `${Math.round(minutes)} min`)

const PRIORITY_RANK = { HIGH: 0, MEDIUM: 1, LOW: 2 }

/** Queue display order: priority first, then the oldest request. Presentation only. */
export function sortQueue(requests) {
  return [...requests].sort((a, b) =>
    (PRIORITY_RANK[a.priority] ?? 3) - (PRIORITY_RANK[b.priority] ?? 3)
    || Date.parse(a.created_at ?? 0) - Date.parse(b.created_at ?? 0))
}

/** Counts for the summary cards. Pure counting of what the server returned. */
export function summarize({ trucks = [], requests = [], assignments = [], assistance = [] }) {
  const fresh = trucks.filter((t) => t.location?.freshness === 'FRESH').length
  const capacity = trucks.filter((t) => t.status === 'ACTIVE')
  const max = capacity.reduce((sum, t) => sum + t.max_capacity_kg, 0)
  const committed = capacity.reduce((sum, t) => sum + t.current_load_kg + t.reserved_kg, 0)
  return {
    trucks: trucks.length,
    active: capacity.length,
    unavailable: trucks.length - capacity.length,
    liveGps: fresh,
    gpsProblems: trucks.length - fresh,
    queued: requests.filter(isQueued).length,
    noTruck: requests.filter((r) => r.status === 'NO_TRUCK_AVAILABLE').length,
    inProgress: requests.filter((r) => r.status === 'IN_PROGRESS').length,
    activeAssignments: assignments.filter(isActiveAssignment).length,
    openAssistance: assistance.filter((a) => a.status === 'OPEN').length,
    committedPct: max > 0 ? round1(100 * committed / max) : 0,
    freeKg: round2(capacity.reduce((sum, t) => sum + freeKg(t), 0)),
  }
}

/** Body for POST /dispatch/requests/{id}/approve: always names the truck the officer picked. */
export function approveBody(recommendation, truckId) {
  const body = { truck_id: truckId }
  if (Number.isInteger(recommendation?.recommendation_version)) body.recommendation_version = recommendation.recommendation_version
  return body
}

/** Errors after which what is on screen may be out of date: reload server state, drop old rankings. */
export const needsRefresh = (error) => (error?.response?.status ?? 0) === 409

/** Staff may cancel only some sources; the server enforces it, the UI just explains it. */
export const staffMayCancel = (request) => STAFF_CANCELLABLE_SOURCES.includes(request?.source)

/** True when an earlier truck assignment for this request was cancelled (BR-15: staff may then re-approve). */
export function hadCancelledAssignment(requestId, assignments) {
  return assignments.some((a) => a.request?.request_id === requestId && a.status === 'CANCELLED')
}

const validPoint = (lat, lon) => Number.isFinite(lat) && Number.isFinite(lon) && Math.abs(lat) <= 90 && Math.abs(lon) <= 180

/**
 * What the map should draw, from server data only: truck markers (those with a position), request
 * markers, and one line per active assignment (truck -> request) plus a dashed preview line from the
 * selected request to the truck the officer is considering.
 */
export function mapModel({ trucks = [], requests = [], assignments = [], selectedTruck = null, selectedRequest = null, previewTruck = null }) {
  const truckMarkers = trucks
    .filter((t) => t.location && validPoint(t.location.latitude, t.location.longitude))
    .map((t) => ({
      id: t.truck_id, position: [t.location.latitude, t.location.longitude], fresh: freshnessInfo(t.location),
      selected: t.truck_id === selectedTruck, status: t.status, label: `${t.truck_id} · ${t.registration}`,
    }))
  const shownRequests = requests.filter((r) => (isQueued(r) || ['ASSIGNED', 'IN_PROGRESS'].includes(r.status))
    && validPoint(r.latitude, r.longitude))
  const requestMarkers = shownRequests.map((r) => ({
    id: r.request_id, position: [r.latitude, r.longitude], status: r.status, priority: r.priority,
    selected: r.request_id === selectedRequest, label: `${r.request_id} · ${formatKg(r.estimated_quantity_kg)}`,
  }))
  const byTruck = new Map(truckMarkers.map((m) => [m.id, m]))
  const byRequest = new Map(requests.filter((r) => validPoint(r.latitude, r.longitude)).map((r) => [r.request_id, r]))
  const lines = []
  for (const a of assignments.filter(isActiveAssignment)) {
    const truck = byTruck.get(a.truck_id)
    const request = byRequest.get(a.request?.request_id)
    if (truck && request) lines.push({ id: a.id, kind: 'assignment', positions: [truck.position, [request.latitude, request.longitude]] })
  }
  const target = selectedRequest && byRequest.get(selectedRequest)
  const preview = previewTruck && byTruck.get(previewTruck)
  if (target && preview) lines.push({ id: 'preview', kind: 'preview', positions: [preview.position, [target.latitude, target.longitude]] })
  return { trucks: truckMarkers, requests: requestMarkers, lines, empty: truckMarkers.length === 0 && requestMarkers.length === 0 }
}
