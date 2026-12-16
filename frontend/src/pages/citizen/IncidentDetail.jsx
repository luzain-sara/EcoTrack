import { Link, useParams } from 'react-router-dom'
import Timeline from '../../components/Timeline'
import { Alert, Fact, Loaded, PageTitle, StatusBadge } from '../../components/ui'
import { useLoad } from '../../hooks/useLoad'
import { INCIDENT_CATEGORIES, formatDate } from '../../lib/constants'

export default function IncidentDetail() {
  const { id } = useParams()
  const state = useLoad(`/incidents/${id}`)

  return (
    <div className="mx-auto max-w-2xl space-y-3">
      <Link className="link text-sm" to="/incidents">← My incident reports</Link>
      <Loaded state={state}>
        {(i) => (
          <>
            <PageTitle title={i.tracking_id} subtitle={INCIDENT_CATEGORIES[i.category]}>
              <StatusBadge status={i.status} />
            </PageTitle>
            {i.referral_reference && (
              <Alert type="warning">
                Simulated referral recorded: <strong>{i.referral_reference}</strong>. This is a prototype record only,
                not an FIR or an official police case.
              </Alert>
            )}
            <div className="card space-y-3">
              <dl className="grid gap-3 sm:grid-cols-2">
                <Fact name="Reported">{formatDate(i.created_at)}</Fact>
                <Fact name="Location">{i.address}</Fact>
              </dl>
              <Fact name="Your description">{i.description}</Fact>
            </div>
            <div className="card">
              <h2 className="mb-3 font-bold">Status history</h2>
              <Timeline entries={i.history} />
            </div>
          </>
        )}
      </Loaded>
    </div>
  )
}
