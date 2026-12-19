import { Link } from 'react-router-dom'
import { CATEGORIES, formatDate } from '../lib/constants'
import { StatusBadge } from './ui'

export default function ComplaintCard({ complaint, to, children }) {
  return (
    <Link to={to} className="card block transition hover:border-emerald-400">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="text-xs font-semibold text-slate-500">{complaint.tracking_id}</p>
          <p className="font-semibold">{CATEGORIES[complaint.category]}</p>
        </div>
        <StatusBadge status={complaint.status} />
      </div>
      <p className="mt-1 line-clamp-2 text-sm text-slate-600">{complaint.description}</p>
      <p className="mt-2 text-xs text-slate-400">
        {complaint.area || complaint.address} · {formatDate(complaint.created_at)}
      </p>
      {children}
    </Link>
  )
}
