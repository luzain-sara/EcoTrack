import { useState } from 'react'
import { Link } from 'react-router-dom'
import ComplaintCard from '../../components/ComplaintCard'
import { Empty, Loaded, PageTitle } from '../../components/ui'
import { useLoad } from '../../hooks/useLoad'
import { STATUSES, label } from '../../lib/constants'

export default function MyComplaints() {
  const [status, setStatus] = useState('')
  const state = useLoad(status ? `/complaints/my?status=${status}` : '/complaints/my')

  return (
    <div className="space-y-3">
      <PageTitle title="My complaints">
        <Link to="/complaints/new" className="btn-primary">+ New</Link>
      </PageTitle>
      <select aria-label="Filter by status" className="input sm:w-60" value={status} onChange={(e) => setStatus(e.target.value)}>
        <option value="">All statuses</option>
        {STATUSES.map((s) => <option key={s} value={s}>{label(s)}</option>)}
      </select>
      <Loaded state={state}>
        {(items) => (items.length === 0
          ? <Empty>No complaints to show.</Empty>
          : items.map((c) => <ComplaintCard key={c.id} complaint={c} to={`/complaints/${c.id}`} />))}
      </Loaded>
    </div>
  )
}
