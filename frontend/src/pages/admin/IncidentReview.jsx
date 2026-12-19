import { useState } from 'react'
import { Link } from 'react-router-dom'
import { Alert, Empty, Loaded, PageTitle, StatusBadge } from '../../components/ui'
import { useLoad } from '../../hooks/useLoad'
import { INCIDENT_CATEGORIES, INCIDENT_STATUSES, formatDate, label } from '../../lib/constants'

export default function IncidentReview() {
  const [status, setStatus] = useState('')
  const state = useLoad(status ? `/admin/incidents?status=${status}` : '/admin/incidents')

  return (
    <div className="space-y-3">
      <PageTitle title="Serious incidents" subtitle="Restricted to authorised incident officers" />
      <Alert type="warning">Confidential. Every time you open this information it is recorded in the audit log.</Alert>
      <select aria-label="Filter by status" className="input sm:w-60" value={status} onChange={(e) => setStatus(e.target.value)}>
        <option value="">All statuses</option>
        {INCIDENT_STATUSES.map((s) => <option key={s} value={s}>{label(s)}</option>)}
      </select>
      <Loaded state={state}>
        {(items) => (items.length === 0
          ? <Empty>No incidents to show.</Empty>
          : items.map((i) => (
            <Link key={i.id} to={`/admin/incidents/${i.id}`}
              className={`card flex items-center justify-between gap-3 hover:border-emerald-400 ${i.immediate_danger ? 'border-l-4 !border-l-red-600' : ''}`}>
              <div className="min-w-0">
                <p className="text-xs font-semibold text-slate-500">
                  {i.tracking_id} {i.immediate_danger && <span className="text-red-700">· IMMEDIATE DANGER REPORTED</span>}
                </p>
                <p className="font-semibold">{INCIDENT_CATEGORIES[i.category]}</p>
                <p className="truncate text-xs text-slate-400">{i.address} · {formatDate(i.created_at)}</p>
              </div>
              <StatusBadge status={i.status} />
            </Link>
          )))}
      </Loaded>
    </div>
  )
}
