import PhaseNotice from '../../components/fleet/PhaseNotice'
import { Empty, Loaded, PageTitle } from '../../components/ui'
import { useLoad } from '../../hooks/useLoad'

/** Placeholder for the driver portal (Phase 5). Shows only module readiness. */
export default function DriverHome() {
  const health = useLoad('/fleet/health')
  return (
    <div className="space-y-3">
      <PageTitle title="Driver portal" subtitle="Your truck and collection tasks" />
      <PhaseNotice phase="Phase 5">Tasks, navigation and load updates are not built yet.</PhaseNotice>
      <div className="card text-sm">
        <Loaded state={health}>
          {(data) => <p>Fleet service: <strong>{data.status}</strong></p>}
        </Loaded>
      </div>
      <Empty>You have no tasks to show yet.</Empty>
    </div>
  )
}
