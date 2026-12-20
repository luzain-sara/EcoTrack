// Data layer of the municipal dashboard (/municipal, admin only). Pure functions plus one loader, so the
// mapping from real API responses to the dashboard's tables can be tested without a browser.
//
// Which sections use real data (everything else in the dashboard stays labelled demonstration data):
//   Citizen Complaints            GET /api/admin/complaints               (Member 3, admin JWT)
//   Truck Overview, Overview card GET /api/fleet/trucks                   (Member 2, admin JWT)
//   Collection History            GET /api/fleet/assignments (COMPLETED)  (Member 2, admin JWT)
//   Analytics: two summary rows   complaints + trucks, as above
// Smart bins, the map, alerts, trends and settings preferences have no API yet (Member 1's sensor
// ingestion backend is not built), so they keep the demonstration data of the original dashboard.
import { CATEGORIES, label } from './constants'
import { fleetApi, fleetErrorMessage } from './fleetApi'
import { GPS_FRESHNESS } from './fleetConstants'

export const COMPLAINT_LIMIT = 100                        // the API's maximum page size
export const COMPLAINTS_URL = `/admin/complaints?limit=${COMPLAINT_LIMIT}`
export const FLEET_POLL_MS = 15000                         // slower than the fleet page (5 s): this is an overview
export const ASSIGNMENT_LIMIT = 100

const OPEN = ['SUBMITTED', 'UNDER_REVIEW', 'VERIFIED']
const IN_PROGRESS = ['ASSIGNED', 'IN_PROGRESS']
const ACTIVE_JOB = ['ASSIGNED', 'ACCEPTED', 'EN_ROUTE', 'ARRIVED']

export const formatDay = (value) =>
  value ? new Date(value).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' }) : '—'

const sameDay = (a, b) => new Date(a).toDateString() === new Date(b).toDateString()
const kg = (value) => `${Math.round(Number(value) * 100) / 100} kg`

// ---------------------------------------------------------------- complaints
export const complaintBucket = (status) =>
  OPEN.includes(status) ? 'open' : IN_PROGRESS.includes(status) ? 'progress' : status === 'RESOLVED' ? 'resolved' : 'closed'

/** Rows for the dashboard table, from `GET /admin/complaints` items. */
export function complaintRows(items = []) {
  return items.map((c) => ({
    key: c.id,
    id: c.tracking_id,
    detailPath: `/admin/complaints/${c.id}`,
    citizen: c.citizen?.full_name || 'Unknown citizen',
    category: CATEGORIES[c.category] || label(c.category),
    location: c.address || c.area || '—',
    priority: label(c.priority),
    date: formatDay(c.created_at),
    status: label(c.status),
    bucket: complaintBucket(c.status),
  }))
}

export function complaintStats(items = [], total = items.length) {
  const count = (bucket) => items.filter((c) => complaintBucket(c.status) === bucket).length
  const resolved = count('resolved')
  const valid = items.length - count('closed')           // rejected / duplicate complaints are not "unresolved"
  return {
    total, loaded: items.length, open: count('open'), progress: count('progress'), resolved, closed: count('closed'),
    resolutionPct: valid > 0 ? Math.round((100 * resolved) / valid) : null,
  }
}

// ---------------------------------------------------------------- trucks
/** The label and the badge colour of a truck: what a dispatcher would call it. */
export function truckDisplayStatus(truck) {
  if (truck.status === 'MAINTENANCE') return 'Maintenance'
  if (truck.status === 'OFFLINE') return 'Offline'
  if (truck.status === 'UNAVAILABLE') return 'Unavailable'
  if (truck.activity === 'EN_ROUTE') return 'On Route'
  if (truck.activity === 'AT_SITE') return 'At Site'
  return 'Available'
}

export function truckRows(trucks = []) {
  return trucks.map((t) => {
    const jobs = t.active_assignments || 0
    const activity = { EN_ROUTE: 'en route', AT_SITE: 'at the site', IDLE: 'idle' }[t.activity] || 'idle'
    return {
      key: t.truck_id,
      id: t.truck_id,
      sub: t.registration,
      driver: t.driver_name || 'No driver linked',
      area: t.home_area || '—',
      route: jobs ? `${jobs} active job${jobs === 1 ? '' : 's'}, ${activity}` : 'No active job',
      load: Math.round(t.utilization_pct ?? 0),
      loadText: `${kg(t.current_load_kg)} of ${kg(t.max_capacity_kg)}`,
      gps: GPS_FRESHNESS[t.location?.freshness || 'NO_FIX'] || 'No GPS',
      status: truckDisplayStatus(t),
    }
  })
}

export function truckStats(trucks = []) {
  const status = (t) => truckDisplayStatus(t)
  return {
    total: trucks.length,
    onRoute: trucks.filter((t) => ['On Route', 'At Site'].includes(status(t))).length,
    available: trucks.filter((t) => status(t) === 'Available').length,
    maintenance: trucks.filter((t) => status(t) === 'Maintenance').length,
    active: trucks.filter((t) => t.status === 'ACTIVE').length,
    activePct: trucks.length ? Math.round((100 * trucks.filter((t) => t.status === 'ACTIVE').length) / trucks.length) : null,
  }
}

// ---------------------------------------------------------------- collection history
/** Completed jobs, newest first. `bin` is the smart-bin id, or the complaint / request reference. */
export function historyRows(assignments = []) {
  return assignments
    .filter((a) => a.status === 'COMPLETED')
    .sort((a, b) => String(b.completed_at || '').localeCompare(String(a.completed_at || '')))
    .map((a) => {
      const r = a.request || {}
      return {
        key: a.id,
        id: r.request_id || a.id.slice(0, 8),
        date: formatDay(a.completed_at),
        bin: r.source === 'SMART_BIN' ? r.source_id : r.reference || r.request_id || '—',
        area: r.area || '—',
        truck: a.truck_id || '—',
        weight: a.actual_kg == null ? '—' : kg(a.actual_kg) + (a.leftover_kg > 0 ? `, ${kg(a.leftover_kg)} left over` : ''),
        result: 'Completed',
      }
    })
}

export function historyStats(assignments = [], now = Date.now()) {
  const done = assignments.filter((a) => a.status === 'COMPLETED')
  return {
    recorded: done.length,
    wasteKg: done.reduce((sum, a) => sum + (Number(a.actual_kg) || 0), 0),
    today: done.filter((a) => a.completed_at && sameDay(a.completed_at, now)).length,
    open: assignments.filter((a) => ACTIVE_JOB.includes(a.status)).length,
  }
}

// ---------------------------------------------------------------- loading
/**
 * One poll of the fleet service for the dashboard: trucks and assignments, through Member 2's own
 * client (admin JWT attached by the shared axios instance). A failing list reports its own error and the
 * other still loads; `usePolledSnapshot` keeps the last good data of a failing list.
 */
export async function loadMunicipalFleet(calls = fleetApi) {
  const names = ['trucks', 'assignments']
  const settled = await Promise.allSettled([calls.trucks(), calls.assignments({ limit: ASSIGNMENT_LIMIT })])
  const snapshot = { errors: {} }
  settled.forEach((result, index) => {
    if (result.status === 'fulfilled') snapshot[names[index]] = result.value
    else snapshot.errors[names[index]] = fleetErrorMessage(result.reason)
  })
  return snapshot
}
