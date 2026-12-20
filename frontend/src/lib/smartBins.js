// Smart bin data layer of the municipal dashboard (Member 1's backend: app/smartbins, docs/SMART_BIN_BACKEND.md).
// Pure functions plus one loader, so the mapping from real API answers to the dashboard can be tested without a browser.
//
//   Smart Bins, City Map, Overview bin figures  GET  /api/smart-bins                 (admin JWT)
//   Collection Alerts                           GET  /api/smart-bins/alerts?status=OPEN  and
//                                               POST /api/smart-bins/alerts/{id}/resolve  (persistent)
//   Analytics (fill trend, availability ...)    GET  /api/smart-bins/analytics?days=N
// When the bin service cannot be reached the dashboard falls back to its labelled demonstration bins; it never mixes the two.
import { api, errorMessage } from './api'

export const BIN_POLL_MS = 15000                      // sensors report every 30 s by default; this is an overview
const data = (response) => response.data

export const binsApi = {
  list: () => api.get('/smart-bins').then(data),
  alerts: (status = 'OPEN', limit = 200) => api.get('/smart-bins/alerts', { params: { status, limit } }).then(data),
  analytics: (days = 7) => api.get('/smart-bins/analytics', { params: { days } }).then(data),
  resolve: (id, note) => api.post(`/smart-bins/alerts/${encodeURIComponent(id)}/resolve`, note ? { note } : {}).then(data),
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
  }))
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
