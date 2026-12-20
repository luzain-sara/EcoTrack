import { useState } from 'react'
import { Alert } from '../ui'
import { useAction } from '../../lib/fleetAction'
import { fleetApi } from '../../lib/fleetApi'

const EMPTY = { truck_id: '', registration: '', max_capacity_kg: '', home_area: '', hazardous: false }

/** Collapsible form: register a new truck (admin only; the server validates every field). */
export default function RegisterTruck({ onRegistered }) {
  const [form, setForm] = useState(EMPTY)
  const action = useAction()
  const set = (name) => (e) => setForm((f) => ({ ...f, [name]: e.target.type === 'checkbox' ? e.target.checked : e.target.value }))
  const valid = form.truck_id.trim() && form.registration.trim().length >= 3 && Number(form.max_capacity_kg) > 0

  async function submit(e) {
    e.preventDefault()
    const body = {
      truck_id: form.truck_id.trim().toUpperCase(), registration: form.registration.trim(),
      max_capacity_kg: Number(form.max_capacity_kg), waste_types: form.hazardous ? ['GENERAL', 'HAZARDOUS'] : ['GENERAL'],
    }
    if (form.home_area.trim()) body.home_area = form.home_area.trim()
    const result = await action.run(() => fleetApi.registerTruck(body))
    if (result.ok) { setForm(EMPTY); onRegistered(result.value) }
  }

  return (
    <details className="rounded-lg border border-slate-200 p-3">
      <summary className="cursor-pointer text-sm font-semibold text-slate-700">Register a truck</summary>
      <form className="mt-3 grid gap-3 sm:grid-cols-2" onSubmit={submit}>
        <div><label className="label" htmlFor="new-truck-code">Truck code</label>
          <input id="new-truck-code" className="input" placeholder="TR-004" maxLength={20} value={form.truck_id} onChange={set('truck_id')} /></div>
        <div><label className="label" htmlFor="new-truck-reg">Registration</label>
          <input id="new-truck-reg" className="input" placeholder="KA-01-AB-1234" maxLength={20} value={form.registration} onChange={set('registration')} /></div>
        <div><label className="label" htmlFor="new-truck-cap">Capacity (kg)</label>
          <input id="new-truck-cap" className="input" type="number" min="1" max="100000" step="any" value={form.max_capacity_kg} onChange={set('max_capacity_kg')} /></div>
        <div><label className="label" htmlFor="new-truck-area">Home area (optional)</label>
          <input id="new-truck-area" className="input" maxLength={120} value={form.home_area} onChange={set('home_area')} /></div>
        <label className="flex items-center gap-2 text-sm sm:col-span-2">
          <input type="checkbox" checked={form.hazardous} onChange={set('hazardous')} /> Certified for hazardous waste
        </label>
        <div className="sm:col-span-2"><Alert>{action.error}</Alert></div>
        <div className="sm:col-span-2"><button type="submit" className="btn-primary" disabled={action.busy || !valid}>{action.busy ? 'Registering…' : 'Register truck'}</button></div>
      </form>
    </details>
  )
}
