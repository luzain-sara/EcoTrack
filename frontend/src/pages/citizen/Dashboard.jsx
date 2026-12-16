import { Link } from 'react-router-dom'
import ComplaintCard from '../../components/ComplaintCard'
import { Empty, Loaded } from '../../components/ui'
import { useAuth } from '../../context/auth'
import { useLoad } from '../../hooks/useLoad'

const TILES = [
  ['total', 'Submitted'], ['pending', 'Pending'], ['under_review', 'Under review'],
  ['in_progress', 'Being collected'], ['resolved', 'Resolved'],
]

export default function Dashboard() {
  const { profile } = useAuth()
  const stats = useLoad('/complaints/my/stats')
  const complaints = useLoad('/complaints/my')

  return (
    <div className="space-y-5">
      <section className="rounded-xl bg-emerald-700 p-5 text-white">
        <h1 className="text-xl font-bold">Welcome, {profile.full_name || 'citizen'}</h1>
        <p className="mt-1 text-sm text-emerald-50">Seen a waste problem? Tell BBMP and track it until it is fixed.</p>
        <div className="mt-4 flex flex-col gap-2 sm:flex-row">
          <Link to="/complaints/new" className="btn bg-white text-emerald-800 hover:bg-emerald-50">+ Report a new issue</Link>
          <Link to="/incidents/new" className="btn border border-emerald-300 hover:bg-emerald-600">Report a serious incident</Link>
        </div>
      </section>

      <Loaded state={stats}>
        {(data) => (
          <section className="grid grid-cols-2 gap-3 sm:grid-cols-5">
            {TILES.map(([key, text]) => (
              <div key={key} className="card">
                <p className="text-2xl font-bold text-emerald-700">{data[key]}</p>
                <p className="text-xs text-slate-500">{text}</p>
              </div>
            ))}
          </section>
        )}
      </Loaded>

      <section className="space-y-3">
        <div className="flex items-center justify-between">
          <h2 className="font-bold">Recent complaints</h2>
          <Link className="link text-sm" to="/complaints">View all</Link>
        </div>
        <Loaded state={complaints}>
          {(items) => (items.length === 0
            ? <Empty>You have not reported anything yet.</Empty>
            : items.slice(0, 3).map((c) => <ComplaintCard key={c.id} complaint={c} to={`/complaints/${c.id}`} />))}
        </Loaded>
      </section>
    </div>
  )
}
