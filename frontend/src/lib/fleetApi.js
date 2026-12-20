// Fleet / dispatch API client. Reuses Member 3's axios instance (base URL, auth header).
// Every call goes through the backend, which checks the caller's role; nothing here talks to the
// database directly and no key or secret is used (the logged-in user's token is attached by `api`).
//
// JSDoc contracts (full detail: docs/member2/API_CONTRACT.md)
// @typedef {{ latitude:number, longitude:number, recorded_at:string, age_seconds:number,
//             freshness:'FRESH'|'STALE'|'NO_FIX', source:string }} FleetLocation
// @typedef {{ truck_id:string, registration:string, status:string, activity:string,
//             max_capacity_kg:number, current_load_kg:number, reserved_kg:number,
//             available_capacity_kg:number, utilization_pct:number, committed_pct:number,
//             active_assignments:number, driver_id:string|null, driver_name:string|null,
//             location:FleetLocation|null }} FleetTruck
// @typedef {{ detail:string, code?:string, extra?:object }} FleetError
import { api, errorMessage } from './api'
import { DRIVER_HINTS, ERROR_HINTS } from './fleetConstants'

const data = (response) => response.data
const enc = encodeURIComponent

export const fleetApi = {
  /** Readiness of the fleet module (public). */
  health: () => api.get('/fleet/health').then(data),

  // ---- reads (polled) ------------------------------------------------------------------
  trucks: () => api.get('/fleet/trucks').then(data),
  requests: (params = { limit: 100 }) => api.get('/dispatch/requests', { params }).then(data),
  assignments: (params = { limit: 100 }) => api.get('/fleet/assignments', { params }).then(data),
  assistance: () => api.get('/fleet/assistance-requests', { params: { limit: 50 } }).then(data),
  drivers: () => api.get('/fleet/drivers').then(data),

  // ---- truck management ----------------------------------------------------------------
  registerTruck: (body) => api.post('/fleet/trucks', body).then(data),
  updateTruck: (code, body) => api.patch(`/fleet/trucks/${enc(code)}`, body).then(data),
  adjustLoad: (code, body) => api.post(`/fleet/trucks/${enc(code)}/load-adjustment`, body).then(data),

  // ---- dispatch ------------------------------------------------------------------------
  /** Recomputes the ranking. A WRITE on the server (saves the snapshot), so only on an officer's click. */
  recommend: (requestId) => api.post(`/dispatch/requests/${enc(requestId)}/recommendation`).then(data),
  /** Reserves capacity on the named truck. `body` = { truck_id, recommendation_version? } */
  approve: (requestId, body) => api.post(`/dispatch/requests/${enc(requestId)}/approve`, body).then(data),
  cancelRequest: (requestId, reason) => api.post(`/dispatch/requests/${enc(requestId)}/cancel`, { reason }).then(data),
  cancelAssignment: (assignmentId, reason) => api.post(`/fleet/assignments/${enc(assignmentId)}/cancel`, { reason }).then(data),

  // ---- driver portal (logged-in driver; the server only ever answers about the driver's own truck) ----
  driverMe: () => api.get('/driver/me').then(data),
  driverAccept: (id) => api.post(`/driver/assignments/${enc(id)}/accept`).then(data),
  driverDecline: (id, reason) => api.post(`/driver/assignments/${enc(id)}/decline`, reason ? { reason } : {}).then(data),
  driverEnRoute: (id) => api.post(`/driver/assignments/${enc(id)}/en-route`).then(data),
  driverArrive: (id) => api.post(`/driver/assignments/${enc(id)}/arrive`).then(data),
  driverComplete: (id, body) => api.post(`/driver/assignments/${enc(id)}/complete`, body).then(data),
  driverAssistance: (body) => api.post('/driver/assistance', body).then(data),
  driverUnload: (body) => api.post('/driver/truck/unload', body).then(data),
  driverLocation: (body) => api.post('/driver/location', body).then(data),

  // ---- GPS simulator (admin; the server answers 404 unless DEMO_MODE=true) ----
  simulatorStatus: () => api.get('/fleet/simulator/status').then(data),
  simulatorTick: (body) => api.post('/fleet/simulator/tick', body).then(data),
}

/** The driver portal's one poll. Same shape as loadSnapshot so the polling hook can be shared. */
export async function loadDriverSnapshot(calls = fleetApi) {
  try {
    return { me: await calls.driverMe(), errors: {} }
  } catch (error) {
    return { errors: { me: fleetErrorMessage(error, DRIVER_HINTS) } }
  }
}

/**
 * Loads everything the dashboard shows. One failing list does not blank the others: each section
 * reports its own error and the page keeps showing the rest.
 */
export async function loadSnapshot(calls = fleetApi) {
  const names = ['trucks', 'requests', 'assignments', 'assistance']
  const settled = await Promise.allSettled(names.map((name) => calls[name]()))
  const snapshot = { errors: {} }
  settled.forEach((result, index) => {
    if (result.status === 'fulfilled') snapshot[names[index]] = result.value
    else snapshot.errors[names[index]] = fleetErrorMessage(result.reason)
  })
  return snapshot
}

/** Readable text for an error from the fleet API, preferring a known code's hint. */
export function fleetErrorMessage(error, hints = {}) {
  const code = error?.response?.data?.code
  return (code && (hints[code] || ERROR_HINTS[code])) || errorMessage(error)
}
