import { lazy, Suspense, useCallback, useState } from 'react'
import { Alert, Empty, PageTitle, Spinner } from '../../components/ui'
import AssignmentPanel from '../../components/fleet/AssignmentPanel'
import AssistancePanel from '../../components/fleet/AssistancePanel'
import { Section } from '../../components/fleet/FleetBits'
import RegisterTruck from '../../components/fleet/RegisterTruck'
import RequestDetail from '../../components/fleet/RequestDetail'
import RequestQueue from '../../components/fleet/RequestQueue'
import SimulatorPanel from '../../components/fleet/SimulatorPanel'
import SummaryCards from '../../components/fleet/SummaryCards'
import TruckDetail from '../../components/fleet/TruckDetail'
import TruckList from '../../components/fleet/TruckList'
import { loadSnapshot } from '../../lib/fleetApi'
import { POLL_MS } from '../../lib/fleetConstants'
import { mapModel } from '../../lib/fleetFormat'
import { usePolledSnapshot } from '../../lib/fleetPoll'

// Leaflet needs a browser: keep it out of the main bundle and out of server-side rendering
const FleetMap = lazy(() => import('../../components/fleet/FleetMap'))

const SECTION_NAMES = { trucks: 'trucks', requests: 'requests', assignments: 'assignments', assistance: 'driver help requests' }
const scrollTo = (id) => document.getElementById(id)?.scrollIntoView({ behavior: 'smooth', block: 'nearest' })

function MapLegend({ trucks }) {
  const hidden = trucks.filter((t) => !t.location).map((t) => t.truck_id)
  return (
    <div className="space-y-1 text-xs text-slate-600">
      <p className="flex flex-wrap gap-x-4 gap-y-1">
        <span><strong className="text-emerald-700">T</strong> Truck, live GPS</span>
        <span><strong className="text-amber-700">T</strong> Truck, stale GPS (position may be old)</span>
        <span><strong className="text-sky-700">R</strong> Request waiting</span>
        <span><strong className="text-red-700">R</strong> No truck available</span>
        <span><strong className="text-violet-700">R</strong> Assigned / in progress</span>
        <span>Solid line: active assignment · Dashed: truck being considered</span>
      </p>
      {hidden.length > 0 && <p>Not on the map (no GPS yet): {hidden.join(', ')}.</p>}
    </div>
  )
}

/** Municipal fleet dashboard: summary, live map, dispatch queue, trucks, assignments, driver help. */
export default function FleetDashboard() {
  const live = usePolledSnapshot(loadSnapshot, POLL_MS.dashboard)
  const [selectedTruck, setSelectedTruck] = useState(null)
  const [selectedRequest, setSelectedRequest] = useState(null)
  const [previewTruck, setPreviewTruck] = useState(null)

  const { trucks = [], requests = [], assignments = [], assistance = [], errors, loading, updatedAt, refreshing, refresh } = live
  const failed = Object.entries(errors).map(([name, message]) => `${SECTION_NAMES[name]}: ${message}`)
  const haveAny = ['trucks', 'requests', 'assignments', 'assistance'].some((k) => live[k])

  const selectTruck = useCallback((code) => { setSelectedTruck(code); setPreviewTruck(null); setTimeout(() => scrollTo('truck-detail'), 0) }, [])
  const selectRequest = useCallback((id) => { setSelectedRequest(id); setPreviewTruck(null); setTimeout(() => scrollTo('request-detail'), 0) }, [])
  const showTruck = useCallback((code) => { setPreviewTruck(code); setSelectedTruck(code) }, [])

  if (loading) {
    return (
      <div className="space-y-3">
        <PageTitle title="Fleet dashboard" subtitle="Trucks, collection requests and dispatch recommendations" />
        <Spinner text="Loading fleet data…" />
      </div>
    )
  }

  const truck = trucks.find((t) => t.truck_id === selectedTruck)
  const request = requests.find((r) => r.request_id === selectedRequest)
  const model = mapModel({ trucks, requests, assignments, selectedTruck, selectedRequest, previewTruck })

  return (
    <div className="space-y-4">
      <PageTitle title="Fleet dashboard" subtitle="Trucks, collection requests and dispatch recommendations">
        <div className="flex items-center gap-3 text-xs text-slate-500">
          <span>{updatedAt ? `Updated ${new Date(updatedAt).toLocaleTimeString()}` : 'Not updated yet'}</span>
          <button type="button" className="btn-secondary !px-3 !py-1.5" disabled={refreshing} onClick={refresh}>
            {refreshing ? 'Refreshing…' : 'Refresh now'}
          </button>
        </div>
      </PageTitle>

      {failed.length > 0 && (
        <Alert type={haveAny ? 'warning' : 'error'}>
          {haveAny ? 'Some data could not be refreshed. The last known values are still shown, so they may be out of date.' : 'Could not load fleet data.'}
          <ul className="mt-1 list-disc pl-5">{failed.map((f) => <li key={f}>{f}</li>)}</ul>
          <button type="button" className="mt-1 cursor-pointer font-semibold underline" onClick={refresh}>Try again</button>
        </Alert>
      )}

      {!haveAny && <Empty>The fleet service is not reachable right now. Nothing is shown rather than guessing.</Empty>}
      {haveAny && <SummaryCards data={{ trucks, requests, assignments, assistance }} />}

      {haveAny && (
        <>
      <Section id="fleet-map" title="Live map" hint="OpenStreetMap. Positions are the latest GPS reports; stale ones are marked.">
        {model.empty
          ? <Empty>Nothing to show on the map yet: no truck has reported a position and no requests are open.</Empty>
          : (
            <Suspense fallback={<Spinner text="Loading map…" />}>
              <FleetMap model={model} onSelectTruck={selectTruck} onSelectRequest={selectRequest} />
            </Suspense>
          )}
        <MapLegend trucks={trucks} />
        <SimulatorPanel trucks={trucks} onTicked={refresh} />
      </Section>

      <Section id="dispatch-queue" title="Dispatch queue" hint="Choose a request, ask for a recommendation, then approve a truck yourself.">
        <div className="grid gap-4 lg:grid-cols-2">
          <RequestQueue requests={requests} selectedId={selectedRequest} onSelect={selectRequest} />
          <div>
            {request
              ? <RequestDetail key={request.request_id} request={request} assignments={assignments} onChanged={refresh} onShowTruck={showTruck} />
              : <Empty>{selectedRequest ? 'That request is no longer listed.' : 'Select a request to see its details and trucks.'}</Empty>}
          </div>
        </div>
      </Section>

      <Section id="fleet-trucks" title="Trucks" hint="Capacity, driver and GPS state of every truck.">
        <div className="grid gap-4 lg:grid-cols-2">
          <div className="space-y-3">
            <TruckList trucks={trucks} selectedId={selectedTruck} onSelect={selectTruck} />
            <RegisterTruck onRegistered={(created) => { refresh(); setSelectedTruck(created.truck_id) }} />
          </div>
          <div>
            {truck
              ? <TruckDetail key={truck.truck_id} truck={truck} onChanged={refresh} onClose={() => { setSelectedTruck(null); setPreviewTruck(null) }} />
              : <Empty>{selectedTruck ? 'That truck is no longer listed.' : 'Select a truck to manage it.'}</Empty>}
          </div>
        </div>
      </Section>

      <Section id="fleet-assignments" title="Assignments" hint="Jobs holding truck capacity. Cancelling releases it at once.">
        <AssignmentPanel assignments={assignments} onChanged={refresh} onShowTruck={showTruck} />
      </Section>

      <Section id="fleet-assistance" title="Driver help requests" hint="Raised by drivers from the field. Shown for information.">
        <AssistancePanel items={assistance} assignments={assignments} />
      </Section>
        </>
      )}
    </div>
  )
}
