import PhaseNotice from '../../components/fleet/PhaseNotice'
import { Empty, Loaded, PageTitle } from '../../components/ui'
import { useLoad } from '../../hooks/useLoad'

/** Placeholder for the municipal fleet dashboard (Phase 4). Shows only module readiness. */
export default function FleetDashboard() {
  const health = useLoad('/fleet/health')
  return (
    <div className="space-y-3">
      <PageTitle title="Fleet dashboard" subtitle="Trucks, collection requests and dispatch recommendations" />
      <PhaseNotice phase="Phase 4">The fleet map, request queue and recommendations are not built yet.</PhaseNotice>
      <div className="card text-sm">
        <Loaded state={health}>
          {(data) => <p>Fleet service: <strong>{data.status}</strong></p>}
        </Loaded>
      </div>
      <Empty>No fleet data to show yet.</Empty>
    </div>
  )
}
