import { Link } from 'react-router-dom'
import { Empty, Loaded, PageTitle, StatusBadge } from '../../components/ui'
import { useLoad } from '../../hooks/useLoad'
import { INCIDENT_CATEGORIES, formatDate } from '../../lib/constants'

export default function MyIncidents() {
  const state = useLoad('/incidents/my')
  return (
    <div className="space-y-3">
      <PageTitle title="My incident reports" subtitle="Private to you and authorised officers">
        <Link to="/incidents/new" className="btn-danger">Report incident</Link>
      </PageTitle>
      <Loaded state={state}>
        {(items) => (items.length === 0
          ? <Empty>You have not reported any serious incidents.</Empty>
          : items.map((i) => (
            <Link key={i.id} to={`/incidents/${i.id}`} className="card flex items-center justify-between gap-3 hover:border-emerald-400">
              <div className="min-w-0">
                <p className="text-xs font-semibold text-slate-500">{i.tracking_id}</p>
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
