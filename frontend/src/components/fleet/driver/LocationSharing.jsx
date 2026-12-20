import { useEffect, useState } from 'react'
import { Alert } from '../../ui'
import { fleetApi } from '../../../lib/fleetApi'
import { geoSupport, useGeoTracking } from '../../../lib/fleetGeo'
import { ageText } from '../../../lib/fleetFormat'
import { FreshnessBadge } from '../FleetBits'

const STATUS_TEXT = {
  idle: 'Not sharing. The office cannot see where you are.',
  asking: 'Waiting for your phone to allow location…',
  tracking: 'Sharing your location with the office.',
  unavailable: 'Sharing is on, but your phone has no position yet.',
  timeout: 'Sharing is on, but finding your position is slow.',
}

/**
 * Start / stop sharing the phone's location. Nothing is asked until the driver taps Start.
 * Props: truck (from /driver/me, for the server-side GPS freshness), now (tests only).
 */
export default function LocationSharing({ truck, now: fixedNow, geo: injected, support: injectedSupport }) {
  const own = useGeoTracking(fleetApi.driverLocation)
  const [ticking, setTicking] = useState(() => Date.now())      // ages ("12 s ago") move on by themselves
  useEffect(() => {
    const timer = setInterval(() => setTicking(Date.now()), 1000)
    return () => clearInterval(timer)
  }, [])
  const now = fixedNow ?? ticking
  const geo = injected ?? own
  const support = injectedSupport ?? geoSupport()
  const sent = geo.sent
  return (
    <section aria-labelledby="share-title" className="card space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 id="share-title" className="text-lg font-bold">Share my location</h2>
        <span title="What the office currently sees for your truck"><FreshnessBadge location={truck?.location} /></span>
      </div>
      <p role="status" className="text-sm text-slate-700">{STATUS_TEXT[geo.status] ?? ''}</p>

      {geo.permission === 'denied' && geo.status !== 'tracking' && (
        <Alert type="warning">Location is blocked for this site. Allow it in your browser settings (the lock icon next to the address), then tap Start.</Alert>
      )}
      {!support.ok && <Alert type="warning">{support.reason}</Alert>}
      {geo.error && geo.status !== 'idle' && <Alert type={geo.status === 'denied' || geo.status === 'unsupported' ? 'error' : 'warning'}>{geo.error}</Alert>}

      {geo.tracking
        ? <button type="button" className="btn-secondary w-full !py-3.5 text-base" onClick={geo.stop}>Stop sharing</button>
        : <button type="button" className="btn-primary w-full !py-3.5 text-base" onClick={geo.start} disabled={!support.ok}>Start sharing my location</button>}

      <dl className="grid grid-cols-2 gap-3 text-sm">
        <div>
          <dt className="text-xs font-semibold uppercase tracking-wide text-slate-500">Last position</dt>
          <dd>{geo.fix ? `${ageText((now - geo.fix.at) / 1000)}${geo.fix.accuracy ? `, ±${Math.round(geo.fix.accuracy)} m` : ''}` : '—'}</dd>
        </div>
        <div>
          <dt className="text-xs font-semibold uppercase tracking-wide text-slate-500">Last sent</dt>
          <dd>
            {!sent ? '—' : sent.failed ? 'Could not reach the server; will retry'
              : !sent.accepted ? `Refused by the office system${sent.reason ? ` (${sent.reason.toLowerCase().replaceAll('_', ' ')})` : ''}`
                : ageText((now - sent.at) / 1000)}
          </dd>
        </div>
      </dl>
      <p className="text-xs text-slate-500">Only your truck’s position is shared with the municipal office, and only while sharing is on. Keep this page open while you drive.</p>
    </section>
  )
}
