import { formatKg, summarize } from '../../lib/fleetFormat'

function Card({ label, value, note, warn }) {
  return (
    <div className={`rounded-xl border p-3 ${warn ? 'border-amber-300 bg-amber-50' : 'border-slate-200 bg-white'}`}>
      <dt className="text-xs font-semibold uppercase tracking-wide text-slate-500">{label}</dt>
      <dd className="mt-1 text-2xl font-bold text-slate-900">{value}</dd>
      {note && <dd className="text-xs text-slate-500">{note}</dd>}
    </div>
  )
}

/** Counts only: everything comes from the lists the server returned. */
export default function SummaryCards({ data }) {
  const s = summarize(data)
  return (
    <dl aria-label="Fleet summary" className="grid grid-cols-2 gap-3 sm:grid-cols-4">
      <Card label="Trucks" value={s.trucks} note={`${s.active} active · ${s.unavailable} not active`} />
      <Card label="Live GPS" value={`${s.liveGps}/${s.trucks}`} note={s.gpsProblems ? `${s.gpsProblems} stale or missing` : 'all reporting'} warn={s.gpsProblems > 0} />
      <Card label="Request queue" value={s.queued} note={s.noTruck ? `${s.noTruck} with no truck available` : 'waiting for approval'} warn={s.noTruck > 0} />
      <Card label="Active jobs" value={s.activeAssignments} note="trucks committed" />
      <Card label="Capacity committed" value={`${s.committedPct}%`} note="active trucks, loaded + reserved" />
      <Card label="Free capacity" value={formatKg(s.freeKg)} note="active trucks" />
      <Card label="Driver help requests" value={s.openAssistance} note="open" warn={s.openAssistance > 0} />
      <Card label="Collections under way" value={s.inProgress} note="driver has started" />
    </dl>
  )
}
