import { useState } from 'react'
import { Alert, Fact } from '../../ui'
import { useAction } from '../../../lib/fleetAction'
import { fleetApi, fleetErrorMessage } from '../../../lib/fleetApi'
import { ASSISTANCE_KINDS, ASSIGNMENT_STATUSES, DRIVER_HINTS, DRIVER_STEPS } from '../../../lib/fleetConstants'
import { assistanceNeedsKg, checkCompletion, completionMessage, driverActionsFor, formatKg, labelOf, splitForCapacity, stepIndex } from '../../../lib/fleetFormat'
import { PriorityBadge, Pill } from '../FleetBits'

const ACTIONS = {
  accept: { label: 'Accept this job', call: (id) => fleetApi.driverAccept(id), done: 'Job accepted.', primary: true },
  enRoute: { label: 'Start driving (on my way)', call: (id) => fleetApi.driverEnRoute(id), done: 'Marked as on your way. The office can see it.', primary: true },
  arrive: { label: 'I have arrived', call: (id) => fleetApi.driverArrive(id), done: 'Marked as arrived. Load the waste, then record the weight.', primary: true },
}
// 404 (no longer yours) or 409 (the job moved on): the card may disappear, so the message goes to the page
const changed = (error) => [404, 409].includes(error?.response?.status)
const sameLanguage = (status) => (labelOf(ASSIGNMENT_STATUSES, status))

/** Step indicator that does not rely on colour: numbered steps with the current one named. */
function Progress({ status }) {
  const index = stepIndex(status)
  return (
    <ol className="flex flex-wrap gap-1 text-xs" aria-label="Progress">
      {DRIVER_STEPS.filter((s) => s !== 'ACCEPTED' || index >= 1).map((step) => {
        const i = stepIndex(step)
        const state = i < index ? 'done' : i === index ? 'current' : 'todo'
        return (
          <li key={step} aria-current={state === 'current' ? 'step' : undefined}
            className={`rounded-full px-2 py-0.5 ${state === 'current' ? 'bg-emerald-700 font-bold text-white' : state === 'done' ? 'bg-emerald-100 text-emerald-900' : 'bg-slate-100 text-slate-500'}`}>
            {state === 'done' ? '✓ ' : ''}{sameLanguage(step)}
          </li>
        )
      })}
    </ol>
  )
}

function CompleteForm({ task, truck, onDone, onRefresh }) {
  const [actual, setActual] = useState('')
  const [leftover, setLeftover] = useState('0')
  const [problems, setProblems] = useState({})
  const action = useAction(DRIVER_HINTS)
  const maxFits = action.code === 'LOAD_EXCEEDS_CAPACITY' ? action.extra?.max_actual_kg : undefined

  async function submit(event) {
    event.preventDefault()
    const check = checkCompletion({ actual, leftover })
    setProblems(check.errors)
    if (!check.ok) return
    const result = await action.run(() => fleetApi.driverComplete(task.id, { actual_kg: check.actual, leftover_kg: check.leftover }))
    if (result.ok) onDone(completionMessage(result.value))
    else if (changed(result.error) && result.error.response.data?.code !== 'LOAD_EXCEEDS_CAPACITY') onRefresh(fleetErrorMessage(result.error, DRIVER_HINTS))
  }

  return (
    <form onSubmit={submit} noValidate className="space-y-3 rounded-lg border-2 border-emerald-600 p-3" aria-label="Record the collection">
      <p className="text-sm font-semibold">Record what you collected</p>
      <p className="text-xs text-slate-600">Planned about {formatKg(task.reserved_kg)}. Your truck has {formatKg(truck.available_capacity_kg + task.reserved_kg)} of room for this job.</p>
      <div>
        <label className="label" htmlFor={`actual-${task.id}`}>Weight collected (kg)</label>
        <input id={`actual-${task.id}`} className="input" type="number" inputMode="decimal" min="0" step="any" value={actual}
          aria-invalid={!!problems.actual} aria-describedby={problems.actual ? `actual-err-${task.id}` : undefined} onChange={(e) => setActual(e.target.value)} />
        {problems.actual && <p id={`actual-err-${task.id}`} className="mt-1 text-sm text-red-700">{problems.actual}</p>}
      </div>
      <div>
        <label className="label" htmlFor={`leftover-${task.id}`}>Waste left behind (kg, if any)</label>
        <input id={`leftover-${task.id}`} className="input" type="number" inputMode="decimal" min="0" step="any" value={leftover}
          aria-invalid={!!problems.leftover} onChange={(e) => setLeftover(e.target.value)} />
        {problems.leftover && <p className="mt-1 text-sm text-red-700">{problems.leftover}</p>}
        <p className="mt-1 text-xs text-slate-500">Anything you could not fit is reported here; the office arranges another collection.</p>
      </div>
      <Alert>{action.error}</Alert>
      {maxFits !== undefined && (
        <button type="button" className="btn-secondary w-full" onClick={() => {
          const fix = splitForCapacity({ actual, leftover }, maxFits)
          setActual(String(fix.actual)); setLeftover(String(fix.leftover)); action.clear()
        }}>
          Use {formatKg(maxFits)} and report the rest as leftover
        </button>
      )}
      <button type="submit" className="btn-primary w-full !py-3.5 text-base" disabled={action.busy}>{action.busy ? 'Saving…' : 'Complete collection'}</button>
    </form>
  )
}

function AssistanceForm({ task, onDone, onRefresh }) {
  const [kind, setKind] = useState('EXTRA_WASTE')
  const [kg, setKg] = useState('')
  const [note, setNote] = useState('')
  const action = useAction(DRIVER_HINTS)
  const needsKg = assistanceNeedsKg(kind)
  const valid = !needsKg || (Number(kg) > 0 && Number(kg) <= 5000)

  async function submit(event) {
    event.preventDefault()
    if (!valid) return
    const body = { assignment_id: task.id, kind }
    if (needsKg) body.estimated_extra_kg = Number(kg)
    if (note.trim()) body.note = note.trim()
    const result = await action.run(() => fleetApi.driverAssistance(body))
    if (result.ok) {
      setKg(''); setNote('')
      onDone(result.value.request_id
        ? `The office has been told. A follow-up collection (${result.value.request_id}) was created for the extra waste.`
        : 'The office has been told and will contact you.')
    } else if (changed(result.error)) onRefresh(fleetErrorMessage(result.error, DRIVER_HINTS))
  }

  return (
    <details className="rounded-lg border border-slate-300 p-3">
      <summary className="cursor-pointer text-sm font-semibold text-slate-700">Need help with this job?</summary>
      <form onSubmit={submit} noValidate className="mt-3 space-y-3" aria-label="Ask the office for help">
        <div>
          <label className="label" htmlFor={`kind-${task.id}`}>What is the problem?</label>
          <select id={`kind-${task.id}`} className="input" value={kind} onChange={(e) => { setKind(e.target.value); action.clear() }}>
            {Object.entries(ASSISTANCE_KINDS).map(([value, text]) => <option key={value} value={value}>{text}</option>)}
          </select>
        </div>
        {needsKg && (
          <div>
            <label className="label" htmlFor={`extra-${task.id}`}>About how many extra kg?</label>
            <input id={`extra-${task.id}`} className="input" type="number" inputMode="decimal" min="1" max="5000" step="any" value={kg} onChange={(e) => setKg(e.target.value)} />
          </div>
        )}
        <div>
          <label className="label" htmlFor={`note-${task.id}`}>Note (optional)</label>
          <textarea id={`note-${task.id}`} className="input" rows={2} maxLength={500} value={note} onChange={(e) => setNote(e.target.value)} />
        </div>
        <Alert>{action.error}</Alert>
        <button type="submit" className="btn-secondary w-full !py-3" disabled={action.busy || !valid}>{action.busy ? 'Sending…' : 'Send to the office'}</button>
      </form>
    </details>
  )
}

/** One active job with the single next step as the big button. Rules are enforced by the server. */
export default function TaskCard({ task, truck, onDone, onRefresh }) {
  const [declining, setDeclining] = useState(false)
  const [reason, setReason] = useState('')
  const action = useAction(DRIVER_HINTS)
  const available = driverActionsFor(task)

  async function run(name) {
    const spec = ACTIONS[name]
    const result = await action.run(() => spec.call(task.id))
    if (result.ok) onDone(spec.done)
    else if (changed(result.error)) onRefresh(fleetErrorMessage(result.error, DRIVER_HINTS))
  }

  async function decline() {
    const result = await action.run(() => fleetApi.driverDecline(task.id, reason.trim()))
    if (result.ok) { setDeclining(false); onDone(`Job ${task.request_id} declined. The office has been told and will pick another truck.`) }
    else if (changed(result.error)) { setDeclining(false); onRefresh(fleetErrorMessage(result.error, DRIVER_HINTS)) }
  }

  return (
    <li className="card space-y-3" aria-label={`Job ${task.request_id}`}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-base font-bold">{task.request_id}</h3>
        <span className="flex flex-wrap gap-2"><PriorityBadge priority={task.priority} /><Pill tone="violet">{sameLanguage(task.status)}</Pill></span>
      </div>
      <Progress status={task.status} />
      <dl className="grid grid-cols-2 gap-3">
        <Fact name="Where">{[task.address, task.area].filter(Boolean).join(', ') || 'See the map link'}</Fact>
        <Fact name="Kind of waste">{task.category?.replaceAll('_', ' ').toLowerCase()}</Fact>
        <Fact name="Planned">{formatKg(task.reserved_kg)}</Fact>
        <Fact name="Coordinates">{task.latitude != null ? `${Number(task.latitude).toFixed(5)}, ${Number(task.longitude).toFixed(5)}` : '—'}</Fact>
      </dl>
      {task.navigation && (
        <div className="flex flex-wrap gap-2">
          <a className="btn-secondary flex-1 !py-3" href={task.navigation.google_maps_url} target="_blank" rel="noopener noreferrer">Navigate (opens Maps)</a>
          <a className="btn-secondary !py-3" href={task.navigation.geo_uri}>Phone maps app</a>
        </div>
      )}

      {available.filter((a) => ACTIONS[a]).map((name) => (
        <button key={name} type="button" className="btn-primary w-full !py-3.5 text-base" disabled={action.busy} onClick={() => run(name)}>
          {action.busy ? 'Working…' : ACTIONS[name].label}
        </button>
      ))}
      {available.includes('complete') && <CompleteForm task={task} truck={truck} onDone={onDone} onRefresh={onRefresh} />}
      {available.includes('decline') && !declining && (
        <button type="button" className="btn-secondary w-full !py-3" disabled={action.busy} onClick={() => setDeclining(true)}>Decline this job…</button>
      )}
      {declining && (
        <div role="alertdialog" aria-label="Confirm declining" className="space-y-2 rounded-lg border-2 border-red-600 p-3">
          <p className="text-sm">Declining returns the job to the office, who will choose another truck.</p>
          <label className="label" htmlFor={`decline-${task.id}`}>Reason (optional)</label>
          <input id={`decline-${task.id}`} className="input" maxLength={200} value={reason} onChange={(e) => setReason(e.target.value)} />
          <div className="flex gap-2">
            <button type="button" className="btn-danger flex-1 !py-3" disabled={action.busy} onClick={decline}>{action.busy ? 'Declining…' : 'Decline job'}</button>
            <button type="button" className="btn-secondary !py-3" onClick={() => { setDeclining(false); action.clear() }}>Keep it</button>
          </div>
        </div>
      )}
      <Alert>{action.error}</Alert>
      <AssistanceForm task={task} onDone={onDone} onRefresh={onRefresh} />
    </li>
  )
}
