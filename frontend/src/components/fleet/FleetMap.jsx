// Leaflet / OpenStreetMap live map. Loaded lazily by the dashboard (Leaflet needs a browser, and the
// lazy import keeps it out of every other page's bundle and out of the server-side render tests).
// It only draws the `model` produced by lib/fleetFormat.mapModel(): positions, freshness and
// assignments all come from the server.
import L from 'leaflet'
import { useEffect, useRef } from 'react'
import { MapContainer, Marker, Polyline, Popup, TileLayer, useMap } from 'react-leaflet'

const BENGALURU = [12.9716, 77.5946]
const TONE_COLOUR = { emerald: '#047857', amber: '#b45309', red: '#b91c1c' }

// Icons are cached by look (tone + selected): a new icon object on every 5 s poll would rebuild every
// marker's DOM, and drop keyboard focus.
const iconCache = new Map()
const cached = (key, make) => {
  if (!iconCache.has(key)) iconCache.set(key, make())
  return iconCache.get(key)
}

const makeTruckIcon = (marker) => L.divIcon({
  className: '',
  iconSize: [30, 30],
  iconAnchor: [15, 15],
  html: `<span style="display:flex;align-items:center;justify-content:center;width:${marker.selected ? 34 : 28}px;height:${marker.selected ? 34 : 28}px;`
    + `border-radius:9999px;background:${TONE_COLOUR[marker.fresh.tone]};color:#fff;font:700 12px sans-serif;`
    + `border:${marker.selected ? '4px solid #0f172a' : '2px solid #fff'};box-shadow:0 1px 4px rgba(0,0,0,.5)">T</span>`,
})

const truckIcon = (marker) => cached(`t-${marker.fresh.tone}-${marker.selected}`, () => makeTruckIcon(marker))
const requestIcon = (marker) => cached(`r-${marker.status}-${marker.selected}`, () => makeRequestIcon(marker))

const makeRequestIcon = (marker) => L.divIcon({
  className: '',
  iconSize: [26, 26],
  iconAnchor: [13, 13],
  html: `<span style="display:flex;align-items:center;justify-content:center;width:24px;height:24px;transform:rotate(45deg);`
    + `background:${marker.status === 'NO_TRUCK_AVAILABLE' ? '#b91c1c' : marker.status === 'ASSIGNED' || marker.status === 'IN_PROGRESS' ? '#6d28d9' : '#0369a1'};`
    + `border:${marker.selected ? '4px solid #0f172a' : '2px solid #fff'};box-shadow:0 1px 4px rgba(0,0,0,.5)">`
    + '<b style="transform:rotate(-45deg);color:#fff;font:700 11px sans-serif">R</b></span>',
})

/** Fit once when markers first appear, then pan only when the officer selects something NEW
 *  (never on a poll: the officer may have dragged the map to look around). */
function View({ model, selectedId, focus }) {
  const map = useMap()
  const fitted = useRef(false)
  const points = [...model.trucks, ...model.requests].map((m) => m.position)
  const key = points.length
  useEffect(() => {
    if (fitted.current || points.length === 0) return
    fitted.current = true
    map.fitBounds(L.latLngBounds(points), { padding: [30, 30], maxZoom: 15 })
  }, [map, key]) // eslint-disable-line react-hooks/exhaustive-deps
  const focusRef = useRef(focus)
  useEffect(() => { focusRef.current = focus })
  useEffect(() => {
    if (selectedId && focusRef.current) map.panTo(focusRef.current)
  }, [map, selectedId])
  return null
}

export default function FleetMap({ model, onSelectTruck, onSelectRequest }) {
  const selected = [...model.trucks, ...model.requests].find((m) => m.selected)
  return (
    <MapContainer center={BENGALURU} zoom={11} scrollWheelZoom={false} aria-label="Live fleet map"
      className="h-72 w-full rounded-lg border border-slate-300 sm:h-96">
      <TileLayer attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
        url="https://tile.openstreetmap.org/{z}/{x}/{y}.png" />
      {model.lines.map((line) => (
        <Polyline key={line.id} positions={line.positions}
          pathOptions={line.kind === 'preview'
            ? { color: '#047857', weight: 3, dashArray: '6 8' }
            : { color: '#6d28d9', weight: 3 }} />
      ))}
      {model.requests.map((m) => (
        <Marker key={m.id} position={m.position} icon={requestIcon(m)} title={m.label}
          eventHandlers={{ click: () => onSelectRequest(m.id) }}>
          <Popup>{m.label}<br />{m.status.replaceAll('_', ' ').toLowerCase()} · {m.priority.toLowerCase()} priority</Popup>
        </Marker>
      ))}
      {model.trucks.map((m) => (
        <Marker key={m.id} position={m.position} icon={truckIcon(m)} title={m.label}
          eventHandlers={{ click: () => onSelectTruck(m.id) }}>
          <Popup>{m.label}<br />{m.fresh.label} · {m.fresh.detail}</Popup>
        </Marker>
      ))}
      <View model={model} selectedId={selected?.id} focus={selected?.position} />
    </MapContainer>
  )
}
