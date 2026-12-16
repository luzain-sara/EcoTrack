import { useEffect } from 'react'
import { CircleMarker, MapContainer, TileLayer, useMap, useMapEvents } from 'react-leaflet'

const BENGALURU = [12.9716, 77.5946]

function ClickToPick({ onPick }) {
  useMapEvents({ click: (event) => onPick(event.latlng.lat, event.latlng.lng) })
  return null
}

function Follow({ position }) {
  const map = useMap()
  const [lat, lng] = position ?? []
  useEffect(() => {
    if (lat !== undefined) map.setView([lat, lng], Math.max(map.getZoom(), 15))
  }, [map, lat, lng])
  return null
}

/** Shows a location. Pass onPick to let the user choose one by tapping. */
export default function MapView({ latitude, longitude, onPick }) {
  const lat = Number.parseFloat(latitude)
  const lng = Number.parseFloat(longitude)
  const valid = Math.abs(lat) <= 90 && Math.abs(lng) <= 180
  const position = valid ? [lat, lng] : null

  return (
    <MapContainer center={position ?? BENGALURU} zoom={position ? 15 : 11} scrollWheelZoom={false}
      className="h-64 w-full rounded-lg border border-slate-300">
      <TileLayer
        attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
        url="https://tile.openstreetmap.org/{z}/{x}/{y}.png" />
      {position && (
        <CircleMarker center={position} radius={10}
          pathOptions={{ color: '#065f46', fillColor: '#10b981', fillOpacity: 0.9 }} />
      )}
      {onPick && <ClickToPick onPick={onPick} />}
      <Follow position={position} />
    </MapContainer>
  )
}
