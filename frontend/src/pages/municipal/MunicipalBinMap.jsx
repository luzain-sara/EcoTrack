// The City Map's Leaflet map, moved out of MunicipalDashboard.jsx unchanged (Vaishnavi's markup) so that it
// can be loaded lazily: Leaflet needs a browser, so nothing outside this file imports it. Leaflet's own
// stylesheet is already loaded globally by src/index.css.
import { CircleMarker, MapContainer, Popup, TileLayer } from 'react-leaflet'

const position = [12.972, 77.632]

// Offline and no-data bins are grey so a silent sensor is never mistaken for a healthy one
const markerColour = (status) => status === 'Critical' ? '#d65b4b' : status === 'Warning' ? '#d49a3d' : status === 'Offline' || status === 'No data' ? '#8a968f' : '#269b69'

export default function MunicipalBinMap({ bins }) {
  return (
    <MapContainer center={position} zoom={13} scrollWheelZoom style={{ height: '100%', width: '100%' }}>
      <TileLayer attribution='&copy; OpenStreetMap contributors' url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png" />
      {bins.filter((bin) => bin.lat != null && bin.lng != null).map((bin) => (
        <CircleMarker key={bin.id} center={[bin.lat, bin.lng]} radius={10}
          pathOptions={{ color: markerColour(bin.status), fillOpacity: 0.85 }}>
          <Popup><strong>{bin.id}</strong><br />{bin.area} · {bin.location}<br />Fill: {bin.fill == null ? 'no reading yet' : `${bin.fill}%`}{bin.stale ? ' (last reading)' : ''}<br />Status: {bin.status}<br />Sensor: {bin.online ? 'Online' : bin.hasData === false ? 'Never reported' : 'Offline'}<br />Updated: {bin.time}</Popup>
        </CircleMarker>
      ))}
    </MapContainer>
  )
}
