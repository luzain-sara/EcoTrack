import { useCallback, useState } from 'react'
import { Alert, Empty, PageTitle, Spinner } from '../../components/ui'
import LocationSharing from '../../components/fleet/driver/LocationSharing'
import { History, OpenAssistance } from '../../components/fleet/driver/Lists'
import TaskCard from '../../components/fleet/driver/TaskCard'
import TruckCard from '../../components/fleet/driver/TruckCard'
import { loadDriverSnapshot } from '../../lib/fleetApi'
import { POLL_MS } from '../../lib/fleetConstants'
import { tasksInWorkOrder } from '../../lib/fleetFormat'
import { usePolledSnapshot } from '../../lib/fleetPoll'

/** Mobile-first driver portal: my truck, my location, my jobs. The server decides what is allowed. */
export default function DriverHome() {
  const live = usePolledSnapshot(loadDriverSnapshot, POLL_MS.driver)
  const [notice, setNotice] = useState(null)         // { text, tone: 'success' | 'warning' }
  const { me, errors, loading, refreshing, refresh } = live

  const done = useCallback((text) => { setNotice({ text, tone: 'success' }); refresh() }, [refresh])
  // a conflict (the office changed the job): the card may vanish, so the reason is kept on the page
  const problem = useCallback((text) => { setNotice({ text, tone: 'warning' }); refresh() }, [refresh])

  if (loading) {
    return (
      <div className="mx-auto max-w-xl space-y-3">
        <PageTitle title="Driver portal" subtitle="Your truck, your location and your jobs" />
        <Spinner text="Loading your jobs…" />
      </div>
    )
  }

  const error = errors?.me
  return (
    <div className="mx-auto max-w-xl space-y-4">
      <PageTitle title="Driver portal" subtitle={me ? `Hello, ${me.driver.name || 'driver'}` : 'Your truck, your location and your jobs'}>
        <button type="button" className="btn-secondary !px-3 !py-1.5" disabled={refreshing} onClick={refresh}>{refreshing ? 'Refreshing…' : 'Refresh'}</button>
      </PageTitle>

      {error && (
        <Alert type={me ? 'warning' : 'error'}>
          {me ? `Could not refresh: ${error}. Showing what was loaded earlier, which may be out of date.` : error}{' '}
          <button type="button" className="cursor-pointer font-semibold underline" onClick={refresh}>Try again</button>
        </Alert>
      )}
      {notice && (
        <div role="status" className={`flex items-start justify-between gap-3 rounded-lg border p-3 text-sm ${notice.tone === 'success' ? 'border-emerald-300 bg-emerald-50 text-emerald-900' : 'border-amber-300 bg-amber-50 text-amber-900'}`}>
          <span>{notice.text}</span>
          <button type="button" className="shrink-0 font-semibold underline" onClick={() => setNotice(null)}>Dismiss</button>
        </div>
      )}

      {me && !me.truck && <Empty>No truck is linked to your account yet. Ask the municipal office to link you to a truck.</Empty>}

      {me?.truck && (
        <>
          <TruckCard truck={me.truck} onDone={done} onProblem={problem} />
          <LocationSharing truck={me.truck} />

          <section aria-labelledby="jobs-title" className="space-y-3">
            <h2 id="jobs-title" className="text-lg font-bold">My jobs</h2>
            {me.tasks.length === 0
              ? <Empty>No jobs right now. New jobs appear here by themselves.</Empty>
              : <ul className="space-y-3">{tasksInWorkOrder(me.tasks).map((t) => <TaskCard key={t.id} task={t} truck={me.truck} onDone={done} onRefresh={problem} />)}</ul>}
          </section>

          {me.open_assistance.length > 0 && (
            <section aria-labelledby="help-title" className="space-y-2">
              <h2 id="help-title" className="text-lg font-bold">Help I asked for</h2>
              <OpenAssistance items={me.open_assistance} />
            </section>
          )}

          <section aria-labelledby="history-title" className="card space-y-2">
            <h2 id="history-title" className="text-lg font-bold">Recent jobs</h2>
            <History items={me.history} />
          </section>
        </>
      )}
    </div>
  )
}
