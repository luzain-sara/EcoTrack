import { useState } from 'react'
import { Alert, Fact } from '../../ui'
import { useAction } from '../../../lib/fleetAction'
import { fleetApi, fleetErrorMessage } from '../../../lib/fleetApi'
import { DRIVER_HINTS } from '../../../lib/fleetConstants'
import { formatKg, freeKg } from '../../../lib/fleetFormat'
import { CapacityBar, CapacityLegend, TruckStatusBadge } from '../FleetBits'

function UnloadForm({ truck, onDone, onProblem }) {
  const [open, setOpen] = useState(false)
  const [kg, setKg] = useState('0')
  const action = useAction(DRIVER_HINTS)
  const target = Number(kg)
  const valid = kg !== '' && Number.isFinite(target) && target >= 0 && target <= truck.current_load_kg

  async function confirm(event) {
    event.preventDefault()
    const result = await action.run(() => fleetApi.driverUnload({ new_load_kg: target, reason: 'Unloaded at depot' }))
    if (result.ok) {
      setOpen(false)
      onDone(`Unloading recorded. Your truck now carries ${formatKg(result.value.current_load_kg)} and has ${formatKg(result.value.available_capacity_kg)} free.`)
    } else if ([404, 409].includes(result.error?.response?.status)) onProblem(fleetErrorMessage(result.error, DRIVER_HINTS))
  }

  if (!open) {
    return <button type="button" className="btn-secondary w-full !py-3 text-base" onClick={() => setOpen(true)} disabled={truck.current_load_kg <= 0}>Unload at depot…</button>
  }
  return (
    <form onSubmit={confirm} className="space-y-2 rounded-lg border-2 border-slate-400 p-3" aria-label="Unload the truck">
      <label className="label" htmlFor="unload-kg">Weight left on the truck after unloading (kg)</label>
      <input id="unload-kg" className="input" type="number" inputMode="decimal" min="0" max={truck.current_load_kg} step="any" value={kg} onChange={(e) => setKg(e.target.value)} />
      <p className="text-xs text-slate-600">You can only reduce the load, from {formatKg(truck.current_load_kg)}. 0 means fully emptied.</p>
      {!valid && kg !== '' && <Alert type="warning">Enter a weight from 0 to {formatKg(truck.current_load_kg)}.</Alert>}
      <Alert>{action.error}</Alert>
      <div className="flex gap-2">
        <button type="submit" className="btn-primary flex-1 !py-3 text-base" disabled={action.busy || !valid}>{action.busy ? 'Saving…' : 'Confirm unloading'}</button>
        <button type="button" className="btn-secondary !py-3" onClick={() => { setOpen(false); action.clear() }}>Cancel</button>
      </div>
    </form>
  )
}

/** The driver's own truck: capacity (loaded / reserved / free) and the unload action. */
export default function TruckCard({ truck, onDone, onProblem = () => {} }) {
  return (
    <section aria-labelledby="truck-title" className="card space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 id="truck-title" className="text-lg font-bold">{truck.truck_id} <span className="text-base font-normal text-slate-500">{truck.registration}</span></h2>
        <TruckStatusBadge status={truck.status} />
      </div>
      <CapacityBar truck={truck} />
      <CapacityLegend />
      <dl className="grid grid-cols-3 gap-3">
        <Fact name="Free now">{formatKg(freeKg(truck))}</Fact>
        <Fact name="Active jobs">{truck.active_assignments}</Fact>
        <Fact name="Area">{truck.home_area || '—'}</Fact>
      </dl>
      {truck.status !== 'ACTIVE' && <Alert type="warning">Your truck is marked {truck.status.toLowerCase()}, so the office will not send new jobs to it.</Alert>}
      <UnloadForm truck={truck} onDone={onDone} onProblem={onProblem} />
    </section>
  )
}
