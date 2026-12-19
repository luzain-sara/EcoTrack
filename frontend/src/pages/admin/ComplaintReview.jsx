import { useState } from 'react'
import ComplaintCard from '../../components/ComplaintCard'
import { Empty, Loaded, PageTitle } from '../../components/ui'
import { useLoad } from '../../hooks/useLoad'
import { CATEGORIES, STATUSES, label } from '../../lib/constants'

const PAGE_SIZE = 20
const NO_FILTERS = { status: '', category: '', area: '', from: '', to: '' }

export default function ComplaintReview() {
  const [filters, setFilters] = useState(NO_FILTERS)
  const [page, setPage] = useState(0)

  const query = new URLSearchParams({ limit: PAGE_SIZE, offset: page * PAGE_SIZE })
  Object.entries(filters).forEach(([key, value]) => value && query.set(key, value))
  const state = useLoad(`/admin/complaints?${query}`)

  const filtered = Object.values(filters).some(Boolean)

  const filter = (name) => ({
    'aria-label': name, className: 'input', value: filters[name],
    onChange: (e) => { setFilters({ ...filters, [name]: e.target.value }); setPage(0) },
  })

  return (
    <div className="space-y-3">
      <PageTitle title="Complaint review" subtitle="Citizen complaints for verification and collection" />
      <div className="card grid gap-2 sm:grid-cols-3 lg:grid-cols-5">
        <select {...filter('status')}>
          <option value="">All statuses</option>
          {STATUSES.map((s) => <option key={s} value={s}>{label(s)}</option>)}
        </select>
        <select {...filter('category')}>
          <option value="">All categories</option>
          {Object.entries(CATEGORIES).map(([value, text]) => <option key={value} value={value}>{text}</option>)}
        </select>
        <input {...filter('area')} placeholder="Area" />
        <label className="flex items-center gap-1 text-xs text-slate-500">From<input type="date" {...filter('from')} /></label>
        <label className="flex items-center gap-1 text-xs text-slate-500">To<input type="date" {...filter('to')} /></label>
      </div>
      <Loaded state={state}>
        {({ items, total }) => (
          <>
            <p className="text-sm text-slate-500">{total} complaint{total === 1 ? '' : 's'}</p>
            {items.length === 0 && (
              <Empty>{filtered ? 'No complaints match these filters.' : 'No complaints have been submitted yet.'}</Empty>
            )}
            {items.map((c) => (
              <ComplaintCard key={c.id} complaint={c} to={`/admin/complaints/${c.id}`}>
                <p className="text-xs text-slate-500">
                  Priority: {label(c.priority)} · {c.citizen?.full_name || 'Unknown citizen'}
                </p>
              </ComplaintCard>
            ))}
            {total > PAGE_SIZE && (
              <div className="flex items-center justify-center gap-3">
                <button type="button" className="btn-secondary" disabled={page === 0} onClick={() => setPage(page - 1)}>Previous</button>
                <span className="text-sm">Page {page + 1} of {Math.ceil(total / PAGE_SIZE)}</span>
                <button type="button" className="btn-secondary" disabled={(page + 1) * PAGE_SIZE >= total} onClick={() => setPage(page + 1)}>Next</button>
              </div>
            )}
          </>
        )}
      </Loaded>
    </div>
  )
}
