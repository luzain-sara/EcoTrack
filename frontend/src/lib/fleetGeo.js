// Smartphone geolocation for the driver portal.
// - Nothing is requested until the driver taps "Start sharing": permission is always explicit.
// - Each fix is sent to POST /driver/location (the server ties it to the driver's own truck).
// - At most one send per MIN_SEND_MS; failures never stop tracking, the next fix retries.
import { useCallback, useEffect, useRef, useState } from 'react'

export const MIN_SEND_MS = 10000
export const KEEPALIVE_MS = 45000     // a parked phone may get no movement events; the office needs a point well inside 2 minutes
export const KEEPALIVE_CHECK_MS = 15000

/** Pure: what the API receives for one browser fix. The clock is clamped so a skewed phone is not refused. */
export function toGpsBody(position, now = Date.now()) {
  const { latitude, longitude } = position.coords
  const at = Math.min(Number.isFinite(position.timestamp) ? position.timestamp : now, now)   // never in the future
  return { latitude, longitude, recorded_at: new Date(at).toISOString(), source: 'DRIVER_PHONE' }
}

/** Pure: throttle. */
export const shouldSend = (lastSentAt, now = Date.now(), minMs = MIN_SEND_MS) => lastSentAt == null || now - lastSentAt >= minMs

/** Pure: has nothing been sent for so long that we should ask the phone for a position ourselves? */
export const needsKeepalive = (lastSentAt, now = Date.now(), keepaliveMs = KEEPALIVE_MS) => lastSentAt == null || now - lastSentAt >= keepaliveMs

/** Pure: plain words for a browser GeolocationPositionError code. */
export function describeGeoError(code) {
  if (code === 1) return { status: 'denied', text: 'Location permission is blocked. Allow location for this site in your browser settings, then tap Start again.' }
  if (code === 2) return { status: 'unavailable', text: 'Your phone cannot find its position right now (no GPS signal?). It will keep trying.' }
  if (code === 3) return { status: 'timeout', text: 'Finding your position is taking too long. It will keep trying.' }
  return { status: 'error', text: 'Your position could not be read.' }
}

/** Pure: can this browser do it at all? */
export function geoSupport(nav = typeof navigator === 'undefined' ? undefined : navigator, secure = typeof window === 'undefined' ? true : window.isSecureContext) {
  if (!nav || !nav.geolocation) return { ok: false, reason: 'This browser cannot share location.' }
  if (!secure) return { ok: false, reason: 'Location only works on a secure (https) page. Open the portal over https.' }
  return { ok: true, reason: '' }
}

const TRACKING = ['asking', 'tracking', 'unavailable', 'timeout']
const IDLE = { status: 'idle', error: '', fix: null, sent: null }

export function useGeoTracking(send, { minSendMs = MIN_SEND_MS } = {}) {
  const [state, setState] = useState(IDLE)
  const [permission, setPermission] = useState('unknown')
  const watch = useRef(null)
  const lastSent = useRef(null)
  const sendRef = useRef(send)
  useEffect(() => { sendRef.current = send })

  // Read the permission state WITHOUT prompting, so the screen can warn about a blocked permission up front.
  useEffect(() => {
    if (typeof navigator === 'undefined' || !navigator.permissions?.query) return undefined
    let cancelled = false
    let handle
    navigator.permissions.query({ name: 'geolocation' }).then((p) => {
      if (cancelled) return
      handle = p
      setPermission(p.state)
      p.onchange = () => setPermission(p.state)
    }).catch(() => {})
    return () => { cancelled = true; if (handle) handle.onchange = null }
  }, [])

  const stop = useCallback(() => {
    if (watch.current != null) navigator.geolocation.clearWatch(watch.current)
    watch.current = null
    setState((s) => ({ ...IDLE, sent: s.sent }))
  }, [])

  const onPosition = useCallback(async (position) => {
    const fix = { latitude: position.coords.latitude, longitude: position.coords.longitude, accuracy: position.coords.accuracy, at: Date.now() }
    setState((s) => ({ ...s, status: 'tracking', error: '', fix }))
    if (!shouldSend(lastSent.current, Date.now(), minSendMs)) return
    lastSent.current = Date.now()
    try {
      const result = await sendRef.current(toGpsBody(position))
      setState((s) => ({ ...s, sent: { at: Date.now(), accepted: result?.accepted !== false, reason: result?.reason ?? '', freshness: result?.freshness ?? null, failed: '' } }))
    } catch (error) {
      lastSent.current = null            // retry with the very next fix
      setState((s) => ({ ...s, sent: { at: Date.now(), accepted: false, reason: '', freshness: null, failed: error?.message || 'send failed' } }))
    }
  }, [minSendMs])

  const onError = useCallback((error) => {
    const { status, text } = describeGeoError(error?.code)
    if (status === 'denied') {
      if (watch.current != null) navigator.geolocation.clearWatch(watch.current)
      watch.current = null
    }
    setState((s) => ({ ...s, status, error: text }))
  }, [])

  const start = useCallback(() => {
    const support = geoSupport()
    if (!support.ok) { setState({ ...IDLE, status: 'unsupported', error: support.reason }); return }
    if (watch.current != null) return
    lastSent.current = null
    setState({ ...IDLE, status: 'asking' })
    watch.current = navigator.geolocation.watchPosition(onPosition, onError, { enableHighAccuracy: true, maximumAge: 5000, timeout: 20000 })
  }, [onPosition, onError])

  useEffect(() => () => { if (watch.current != null) navigator.geolocation.clearWatch(watch.current) }, [])

  // keepalive: while sharing, a phone that is standing still may get no movement events
  useEffect(() => {
    if (!TRACKING.includes(state.status)) return undefined
    const timer = setInterval(() => {
      if (watch.current != null && needsKeepalive(lastSent.current)) {
        // maximumAge 0: a cached fix keeps its OLD timestamp, which the server would treat as a duplicate/out-of-order point
        navigator.geolocation.getCurrentPosition(onPosition, () => {}, { enableHighAccuracy: true, maximumAge: 0, timeout: 20000 })
      }
    }, KEEPALIVE_CHECK_MS)
    return () => clearInterval(timer)
  }, [state.status, onPosition])

  return { ...state, permission, start, stop, tracking: TRACKING.includes(state.status) }
}
