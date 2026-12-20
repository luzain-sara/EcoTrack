import { useCallback, useEffect, useRef, useState } from 'react'
import { Alert } from '../ui'
import { useAction } from '../../lib/fleetAction'
import { fleetApi } from '../../lib/fleetApi'
import { describeSimResult } from '../../lib/fleetFormat'
import { TruckStatusBadge } from './FleetBits'

const STEPS = [100, 250, 500, 1000]
const AUTO_MS = 5000

/**
 * Demo GPS simulator controls. Shown only when the server says DEMO_MODE is on (the status call is a 404
 * otherwise). Trucks are ticked only if the officer ticks them; leaving one unticked freezes it, so its GPS
 * goes stale after two minutes. Auto-run is the browser repeating the same admin-authorised tick call:
 * no key or secret is involved, and nothing keeps running once this page is closed.
 */
export default function SimulatorPanel({ trucks, onTicked, intervalMs = AUTO_MS, initialStatus = { state: 'checking' } }) {
  const [status, setStatus] = useState(initialStatus)     // checking | off | on | error
  const [picked, setPicked] = useState([])
  const [step, setStep] = useState(250)
  const [auto, setAuto] = useState(false)
  const [results, setResults] = useState([])
  const action = useAction()
  const { run } = action
  const ref = useRef({ picked, step })
  useEffect(() => { ref.current = { picked, step } })

  useEffect(() => {
    if (initialStatus.state !== 'checking') return undefined      // tests start from a known state
    let cancelled = false
    fleetApi.simulatorStatus()
      .then((s) => !cancelled && (setStatus({ state: 'on', info: s }), setStep(s.default_step_m)))
      .catch((error) => !cancelled && setStatus(error?.response?.status === 404 ? { state: 'off' } : { state: 'error' }))
    return () => { cancelled = true }
  }, [initialStatus.state])

  const tick = useCallback(async (heartbeatOnly = false) => {
    const { picked: ids, step: stepM } = ref.current
    if (ids.length === 0) return
    const result = await run(() => fleetApi.simulatorTick({ truck_ids: ids, step_m: stepM, heartbeat_only: heartbeatOnly }))
    if (result.ok) { setResults(result.value.results); onTicked() } else setAuto(false)
  }, [run, onTicked])

  useEffect(() => {
    if (!auto) return undefined
    const timer = setInterval(() => { if (!document.hidden) tick() }, intervalMs)
    return () => clearInterval(timer)
  }, [auto, tick, intervalMs])

  if (status.state === 'checking') return null
  if (status.state === 'off') {
    return <p className="text-xs text-slate-500">GPS simulator: off. The server only offers it when started with DEMO_MODE=true (demo and test environments).</p>
  }
  if (status.state === 'error') return <p className="text-xs text-slate-500">GPS simulator: could not check its availability.</p>

  const candidates = trucks.filter((t) => t.status === 'ACTIVE')
  const toggle = (id) => setPicked((p) => (p.includes(id) ? p.filter((x) => x !== id) : [...p, id].slice(0, status.info.max_trucks_per_tick)))
  const nothing = picked.length === 0

  return (
    <div className="space-y-3 rounded-lg border border-violet-300 bg-violet-50 p-3" aria-label="GPS simulator">
      <p className="text-sm"><strong>Demo GPS simulator is ON.</strong> It only moves the trucks you tick, a fixed {step} m per step, toward their current job (or reports their position). Trucks left unticked are frozen: their GPS goes stale after {Math.round(status.info.gps_stale_after_seconds / 60)} minutes.</p>
      <fieldset className="space-y-1">
        <legend className="text-sm font-semibold">Trucks to simulate</legend>
        {candidates.length === 0 && <p className="text-sm text-slate-600">No active trucks.</p>}
        {candidates.map((t) => (
          <label key={t.truck_id} className="flex min-h-9 items-center gap-2 text-sm">
            <input type="checkbox" checked={picked.includes(t.truck_id)} onChange={() => toggle(t.truck_id)} />
            <span className="font-medium">{t.truck_id}</span> <TruckStatusBadge status={t.status} />
            <span className="text-xs text-slate-500">{picked.includes(t.truck_id) ? 'simulated' : 'frozen (no updates from here)'}</span>
          </label>
        ))}
      </fieldset>
      <div className="flex flex-wrap items-end gap-3">
        <div>
          <label className="label" htmlFor="sim-step">Step size</label>
          <select id="sim-step" className="input !w-auto" value={step} onChange={(e) => setStep(Number(e.target.value))}>
            {STEPS.map((s) => <option key={s} value={s}>{s} m per step</option>)}
          </select>
        </div>
        <button type="button" className="btn-secondary" disabled={nothing || action.busy} onClick={() => tick()}>Send one step</button>
        <button type="button" className="btn-secondary" disabled={nothing || action.busy} onClick={() => tick(true)}>Heartbeat only</button>
        <button type="button" className={auto ? 'btn-danger' : 'btn-primary'} disabled={nothing && !auto} aria-pressed={auto} onClick={() => setAuto((a) => !a)}>
          {auto ? 'Stop auto-run' : `Auto-run every ${intervalMs / 1000} s`}
        </button>
      </div>
      {nothing && <p className="text-xs text-slate-600">Tick at least one truck to enable the controls. Nothing moves by default.</p>}
      <Alert>{action.error}</Alert>
      {results.length > 0 && (
        <ul className="text-sm" aria-label="Last simulator step">
          {results.map((r) => <li key={r.truck_id}><span className="font-medium">{r.truck_id}</span>: {describeSimResult(r)}</li>)}
        </ul>
      )}
    </div>
  )
}
