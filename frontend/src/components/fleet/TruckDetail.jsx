import { useEffect, useState } from 'react'
import { Alert, Fact } from '../ui'
import { useAction } from '../../lib/fleetAction'
import { fleetApi } from '../../lib/fleetApi'
import { TRUCK_STATUSES } from '../../lib/fleetConstants'
import { formatKg, needsRefresh } from '../../lib/fleetFormat'
import { CapacityBar, FreshnessBadge, TruckStatusBadge } from './FleetBits'

function StatusForm({ truck, onChanged }) {
  const [status, setStatus] = useState(truck.status)
  const [cancelJobs, setCancelJobs] = useState(false)
  const [confirming, setConfirming] = useState(false)
  const action = useAction()
  const leaving = truck.status === 'ACTIVE' && status !== 'ACTIVE'
  const needsConfirm = leaving && truck.active_assignments > 0

  async function apply() {
    const body = { status }
    if (needsConfirm && cancelJobs) body.cancel_assignments = true
    const result = await action.run(() => fleetApi.updateTruck(truck.truck_id, body))
    if (result.ok) { setConfirming(false); setCancelJobs(false); onChanged() } else if (needsRefresh(result.error)) onChanged()
  }

  return (
    <form className="space-y-2" onSubmit={(e) => { e.preventDefault(); if (needsConfirm && !confirming) setConfirming(true); else apply() }}>
      <label className="label" htmlFor={`status-${truck.truck_id}`}>Operational status</label>
      <div className="flex flex-wrap gap-2">
        <select id={`status-${truck.truck_id}`} className="input !w-auto" value={status}
          onChange={(e) => { setStatus(e.target.value); setConfirming(false); action.clear() }}>
          {Object.entries(TRUCK_STATUSES).map(([value, text]) => <option key={value} value={value}>{text}</option>)}
        </select>
        <button type="submit" className="btn-secondary" disabled={action.busy || status === truck.status}>
          {action.busy ? 'Saving…' : needsConfirm && !confirming ? 'Review change…' : 'Apply status'}
        </button>
      </div>
      {needsConfirm && confirming && (
        <div role="alertdialog" aria-label="Confirm status change" className="space-y-1 rounded-lg border-2 border-amber-500 bg-amber-50 p-3 text-sm">
          <p>{truck.truck_id} has {truck.active_assignments} active job{truck.active_assignments === 1 ? '' : 's'} holding {formatKg(truck.reserved_kg)}. A non-active truck cannot be dispatched.</p>
          <label className="flex items-center gap-2">
            <input type="checkbox" checked={cancelJobs} onChange={(e) => setCancelJobs(e.target.checked)} />
            Also cancel its active assignments (the requests go back to the queue)
          </label>
          <p className="text-xs text-slate-600">Without this box the server refuses the change.</p>
          <button type="submit" className="btn-danger" disabled={action.busy}>Confirm status change</button>
        </div>
      )}
      <Alert>{action.error}</Alert>
    </form>
  )
}

function DriverForm({ truck, onChanged }) {
  const [drivers, setDrivers] = useState({ loading: true, items: [], error: '' })
  const [choice, setChoice] = useState(truck.driver_id ?? '')
  const action = useAction()
  const locked = truck.active_assignments > 0

  useEffect(() => {
    let cancelled = false
    fleetApi.drivers()
      .then((items) => !cancelled && setDrivers({ loading: false, items, error: '' }))
      .catch(() => !cancelled && setDrivers({ loading: false, items: [], error: 'Could not load the driver list.' }))
    return () => { cancelled = true }
  }, [truck.truck_id])

  async function save(e) {
    e.preventDefault()
    const result = await action.run(() => fleetApi.updateTruck(truck.truck_id, { driver_id: choice || null }))
    if (result.ok || needsRefresh(result.error)) onChanged()
  }

  return (
    <form className="space-y-2" onSubmit={save}>
      <label className="label" htmlFor={`driver-${truck.truck_id}`}>Linked driver</label>
      <div className="flex flex-wrap gap-2">
        <select id={`driver-${truck.truck_id}`} className="input !w-auto" value={choice} disabled={drivers.loading || locked}
          onChange={(e) => { setChoice(e.target.value); action.clear() }}>
          <option value="">— no driver —</option>
          {drivers.items.map((d) => (
            <option key={d.id} value={d.id} disabled={!!d.truck_id && d.truck_id !== truck.truck_id}>
              {d.full_name}{d.truck_id && d.truck_id !== truck.truck_id ? ` (drives ${d.truck_id})` : ''}
            </option>
          ))}
        </select>
        <button type="submit" className="btn-secondary" disabled={action.busy || drivers.loading || locked || choice === (truck.driver_id ?? '')}>Save driver</button>
      </div>
      {locked && <p className="text-xs text-slate-500">The driver cannot be changed while the truck has active jobs.</p>}
      {!drivers.loading && !drivers.error && drivers.items.length === 0 && <p className="text-xs text-slate-500">No driver accounts exist yet.</p>}
      <Alert>{drivers.error}</Alert>
      <Alert>{action.error}</Alert>
    </form>
  )
}

function LoadForm({ truck, onChanged }) {
  const [kg, setKg] = useState('')
  const [reason, setReason] = useState('')
  const action = useAction()
  const valid = kg !== '' && Number(kg) >= 0 && reason.trim().length > 0

  async function save(e) {
    e.preventDefault()
    const result = await action.run(() => fleetApi.adjustLoad(truck.truck_id, { new_load_kg: Number(kg), reason: reason.trim() }))
    if (result.ok) { setKg(''); setReason('') }
    if (result.ok || needsRefresh(result.error)) onChanged()
  }

  return (
    <form className="space-y-2" onSubmit={save}>
      <p className="label !mb-0">Correct the loaded weight</p>
      <p className="text-xs text-slate-500">For emptying at the depot or fixing a weighbridge reading. Currently {formatKg(truck.current_load_kg)} loaded.</p>
      <div className="grid gap-2 sm:grid-cols-[8rem_1fr_auto]">
        <div>
          <label className="sr-only" htmlFor={`load-${truck.truck_id}`}>New loaded weight in kilograms</label>
          <input id={`load-${truck.truck_id}`} className="input" type="number" min="0" max={truck.max_capacity_kg} step="any" placeholder="New load, kg" value={kg} onChange={(e) => setKg(e.target.value)} />
        </div>
        <div>
          <label className="sr-only" htmlFor={`load-reason-${truck.truck_id}`}>Reason for the correction</label>
          <input id={`load-reason-${truck.truck_id}`} className="input" maxLength={200} placeholder="Reason (required)" value={reason} onChange={(e) => setReason(e.target.value)} />
        </div>
        <button type="submit" className="btn-secondary" disabled={action.busy || !valid}>Update load</button>
      </div>
      <Alert>{action.error}</Alert>
    </form>
  )
}

/** Details and management of the selected truck. All limits are enforced by the server. */
export default function TruckDetail({ truck, onChanged, onClose }) {
  return (
    <div className="space-y-4" id="truck-detail">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-base font-bold">{truck.truck_id} · {truck.registration}</h3>
        <button type="button" className="btn-secondary !px-3 !py-1.5" onClick={onClose}>Close</button>
      </div>
      <div className="flex flex-wrap gap-2"><TruckStatusBadge status={truck.status} /><FreshnessBadge location={truck.location} /></div>
      <CapacityBar truck={truck} />
      <dl className="grid grid-cols-2 gap-3 sm:grid-cols-3">
        <Fact name="Activity">{truck.activity?.replaceAll('_', ' ').toLowerCase()}</Fact>
        <Fact name="Active jobs">{truck.active_assignments}</Fact>
        <Fact name="Driver">{truck.driver_name || 'None linked'}</Fact>
        <Fact name="Waste types">{truck.waste_types?.join(', ').toLowerCase()}</Fact>
        <Fact name="Home area">{truck.home_area || '—'}</Fact>
        <Fact name="Utilisation">{truck.utilization_pct}% loaded · {truck.committed_pct}% committed</Fact>
      </dl>
      {truck.location && truck.location.freshness !== 'FRESH' && (
        <Alert type="warning">
          {truck.location.freshness === 'STALE'
            ? 'This truck’s last GPS position is old, so it is not eligible for new dispatch until it reports again.'
            : 'No GPS position has been received for this truck.'}
        </Alert>
      )}
      {!truck.location && <Alert type="warning">No GPS position has been received for this truck, so it is not eligible for dispatch.</Alert>}
      <StatusForm key={`${truck.truck_id}-${truck.status}`} truck={truck} onChanged={onChanged} />
      <DriverForm key={`${truck.truck_id}-${truck.driver_id}`} truck={truck} onChanged={onChanged} />
      <LoadForm truck={truck} onChanged={onChanged} />
    </div>
  )
}
