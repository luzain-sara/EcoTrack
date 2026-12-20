import { useState } from 'react'
import { Alert } from '../ui'
import { useAction } from '../../lib/fleetAction'
import { fleetApi, fleetErrorMessage } from '../../lib/fleetApi'
import { ROUTING_METHODS } from '../../lib/fleetConstants'
import { approveBody, formatEta, formatKg, formatKm, labelOf, needsRefresh, sinceText } from '../../lib/fleetFormat'
import { Pill } from './FleetBits'

function Candidate({ candidate, best, onApprove, onShow, busy, approveDisabled }) {
  return (
    <li className={`rounded-lg border p-3 ${best ? 'border-emerald-400 bg-emerald-50' : 'border-slate-200 bg-white'}`}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-lg font-bold text-slate-900">#{candidate.rank}</span>
          <span className="font-semibold">{candidate.truck_id}</span>
          <span className="text-sm text-slate-500">{candidate.registration}</span>
          {best && <Pill tone="emerald">Best match</Pill>}
        </div>
        <div className="flex flex-wrap gap-2">
          <button type="button" className="btn-secondary !px-3 !py-1.5" onClick={() => onShow(candidate.truck_id)}>Show on map</button>
          <button type="button" className="btn-primary !px-3 !py-1.5" disabled={busy || approveDisabled}
            onClick={() => onApprove(candidate)}>
            Approve {candidate.truck_id}…
          </button>
        </div>
      </div>
      <dl className="mt-2 grid grid-cols-2 gap-x-4 gap-y-2 text-sm sm:grid-cols-3">
        <div><dt className="text-xs text-slate-500">Score (lower is better)</dt><dd className="font-semibold">{candidate.score}</dd></div>
        <div><dt className="text-xs text-slate-500">Arrival estimate</dt><dd className="font-semibold">{formatEta(candidate.eta_minutes)}</dd></div>
        <div><dt className="text-xs text-slate-500">Distance</dt><dd className="font-semibold">{formatKm(candidate.distance_km)}</dd></div>
        <div><dt className="text-xs text-slate-500">Free now</dt><dd className="font-semibold">{formatKg(candidate.available_capacity_kg)}</dd></div>
        <div><dt className="text-xs text-slate-500">Free after job</dt><dd className="font-semibold">{formatKg(candidate.available_after_kg)}</dd></div>
      </dl>
      {candidate.driver_name && <p className="mt-1 text-xs text-slate-500">Driver: {candidate.driver_name}</p>}
      {candidate.reasons?.length > 0 && (
        <ul className="mt-2 list-disc space-y-0.5 pl-5 text-xs text-slate-600">
          {candidate.reasons.map((reason, i) => <li key={`${i}-${reason}`}>{reason}</li>)}
        </ul>
      )}
    </li>
  )
}

/**
 * Ranked trucks for one request, straight from the server (rank, score, ETA, reasons, rejections).
 * Nothing is recomputed here. Approving is a two-step action: pick a truck, then confirm.
 * Props: request {request_id, estimated_quantity_kg}, recommendation (API response), hint (optional
 * warning shown above the list), onApproved(result), onStale(message) (called after any 409 so the page
 * reloads server state and drops this ranking; `message` explains why), onShowTruck(code).
 */
export default function RecommendationPanel({ request, recommendation, hint, onApproved, onStale, onShowTruck, now }) {
  const [pending, setPending] = useState(null)
  const action = useAction()
  const { candidates = [], rejected = [] } = recommendation

  async function confirm() {
    const result = await action.run(() => fleetApi.approve(request.request_id, approveBody(recommendation, pending.truck_id)))
    if (result.ok) { setPending(null); onApproved(result.value) } else if (needsRefresh(result.error)) { setPending(null); onStale(fleetErrorMessage(result.error)) }
  }

  return (
    <div className="space-y-3" aria-label={`Recommendation for ${request.request_id}`}>
      <p className="flex flex-wrap items-center gap-2 text-xs text-slate-500">
        {recommendation.routing_method && <Pill tone={recommendation.routing_method === 'ROAD_OSRM' ? 'sky' : 'amber'}>{labelOf(ROUTING_METHODS, recommendation.routing_method)}</Pill>}
        {recommendation.routing_fallback_reason && <span>Fallback: {recommendation.routing_fallback_reason}</span>}
        {recommendation.recommended_at && <span>Computed {sinceText(recommendation.recommended_at, now)}</span>}
        <span>Request needs about {formatKg(recommendation.estimated_quantity_kg)} ({recommendation.estimated_quantity_source?.toLowerCase().replaceAll('_', ' ')})</span>
      </p>
      {hint && <Alert type="warning">{hint}</Alert>}

      {candidates.length === 0 ? (
        <Alert type="warning">
          <strong>No truck can take this request right now.</strong> Free capacity on a truck, bring one online or wait for a
          fresh GPS position, then get a new recommendation. Nothing was reserved.
        </Alert>
      ) : (
        <ol className="space-y-2" aria-label="Ranked trucks">
          {candidates.map((c, index) => (
            <Candidate key={c.truck_id} candidate={c} best={index === 0} busy={action.busy || !!pending}
              approveDisabled={false} onApprove={setPending} onShow={onShowTruck} />
          ))}
        </ol>
      )}

      {pending && (
        <div role="alertdialog" aria-label="Confirm approval" className="space-y-2 rounded-lg border-2 border-emerald-600 bg-white p-3">
          <p className="text-sm">
            Reserve <strong>{formatKg(recommendation.estimated_quantity_kg)}</strong> on <strong>{pending.truck_id}</strong> ({pending.registration}).
            It will have <strong>{formatKg(pending.available_after_kg)}</strong> free afterwards. The server re-checks capacity
            and GPS at this moment and may refuse.
          </p>
          <div className="flex gap-2">
            <button type="button" className="btn-primary" disabled={action.busy} onClick={confirm}>
              {action.busy ? 'Approving…' : `Confirm approval of ${pending.truck_id}`}
            </button>
            <button type="button" className="btn-secondary" disabled={action.busy} onClick={() => { setPending(null); action.clear() }}>Back</button>
          </div>
        </div>
      )}
      <Alert>{action.error}</Alert>

      {rejected.length > 0 && (
        <details className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-sm" open={candidates.length === 0}>
          <summary className="cursor-pointer font-semibold text-slate-700">Why {rejected.length} truck{rejected.length === 1 ? ' was' : 's were'} not eligible</summary>
          <ul className="mt-2 space-y-2">
            {rejected.map((r) => (
              <li key={r.truck_id}>
                <span className="font-semibold">{r.truck_id}</span>
                <ul className="list-disc pl-5 text-slate-600">
                  {r.reasons.map((reason, i) => <li key={`${i}-${reason.code}`}>{reason.message}</li>)}
                </ul>
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  )
}
