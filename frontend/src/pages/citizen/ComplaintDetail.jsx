import { Link, useParams } from 'react-router-dom'
import MapView from '../../components/MapView'
import Timeline from '../../components/Timeline'
import { Alert, Fact, Loaded, MockBadge, PageTitle, StatusBadge } from '../../components/ui'
import { useLoad } from '../../hooks/useLoad'
import { CATEGORIES, formatDate } from '../../lib/constants'

export default function ComplaintDetail() {
  const { id } = useParams()
  const state = useLoad(`/complaints/${id}`)

  return (
    <div className="mx-auto max-w-2xl space-y-3">
      <Link className="link text-sm" to="/complaints">← My complaints</Link>
      <Loaded state={state}>
        {(c) => (
          <>
            <PageTitle title={c.tracking_id} subtitle={CATEGORIES[c.category]}>
              <StatusBadge status={c.status} />
            </PageTitle>

            {c.status === 'REJECTED' && <Alert type="warning">Not accepted: {c.rejection_reason}</Alert>}
            {c.status === 'DUPLICATE' && <Alert type="info">Duplicate of {c.duplicate_of_tracking_id}</Alert>}
            {c.status === 'RESOLVED' && (
              <Alert type="success">
                Resolved on {formatDate(c.resolved_at)}. {c.resolution_notes}
              </Alert>
            )}

            <div className="card space-y-3">
              <dl className="grid gap-3 sm:grid-cols-2">
                <Fact name="Submitted">{formatDate(c.created_at)}</Fact>
                <Fact name="Location">{c.address}{c.area ? `, ${c.area}` : ''}</Fact>
              </dl>
              <Fact name="Description">{c.description}</Fact>
              {c.images.map((image) => image.url && (
                <img key={image.id} src={image.url} alt="Submitted evidence" className="max-h-80 rounded-lg border" />
              ))}
              <MapView latitude={c.latitude} longitude={c.longitude} />
            </div>

            {c.collection && (
              <div className="card space-y-2">
                <h2 className="flex items-center gap-2 font-bold">
                  Collection assigned {c.collection.is_mock && <MockBadge />}
                </h2>
                <dl className="grid gap-3 sm:grid-cols-3">
                  <Fact name="Truck">{c.collection.registration ?? '—'}</Fact>
                  <Fact name="Estimated time">{c.collection.eta_minutes ? `${c.collection.eta_minutes} min` : '—'}</Fact>
                  <Fact name="Assigned">{formatDate(c.collection.assigned_at)}</Fact>
                </dl>
              </div>
            )}

            <div className="card">
              <h2 className="mb-3 font-bold">Status history</h2>
              <Timeline entries={c.history} />
            </div>
          </>
        )}
      </Loaded>
    </div>
  )
}
