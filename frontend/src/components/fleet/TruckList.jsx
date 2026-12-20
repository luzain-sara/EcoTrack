import { Empty } from '../ui'
import { CapacityBar, CapacityLegend, FreshnessBadge, TruckStatusBadge } from './FleetBits'

/** One selectable card per truck: status, driver, capacity bar, GPS freshness. */
export default function TruckList({ trucks, selectedId, onSelect }) {
  if (trucks.length === 0) return <Empty>No trucks are registered yet. Use “Register a truck” to add one.</Empty>
  return (
    <div className="space-y-2">
      <CapacityLegend />
      <ul className="space-y-2" aria-label="Trucks">
        {trucks.map((truck) => {
          const selected = truck.truck_id === selectedId
          return (
            <li key={truck.truck_id}>
              <button type="button" aria-pressed={selected} onClick={() => onSelect(truck.truck_id)}
                className={`w-full space-y-2 rounded-lg border p-3 text-left transition ${selected ? 'border-emerald-600 bg-emerald-50' : 'border-slate-200 bg-white hover:bg-slate-50'}`}>
                <span className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-semibold">{truck.truck_id} <span className="font-normal text-slate-500">{truck.registration}</span></span>
                  <span className="flex flex-wrap gap-2"><TruckStatusBadge status={truck.status} /><FreshnessBadge location={truck.location} /></span>
                </span>
                <CapacityBar truck={truck} />
                <span className="block text-xs text-slate-600">
                  {truck.driver_name ? `Driver: ${truck.driver_name}` : 'No driver linked'} · {truck.active_assignments} active job{truck.active_assignments === 1 ? '' : 's'}
                  {truck.home_area ? ` · ${truck.home_area}` : ''}
                </span>
              </button>
            </li>
          )
        })}
      </ul>
    </div>
  )
}
