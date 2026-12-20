// The City Map's Leaflet map, moved out of MunicipalDashboard.jsx unchanged (Vaishnavi's markup) so that it
// can be loaded lazily: Leaflet needs a browser, so nothing outside this file imports it. Leaflet's own
// stylesheet is already loaded globally by src/index.css.
import { CircleMarker, MapContainer, Popup, TileLayer } from 'react-leaflet'

const position = [12.972, 77.632]

export default function MunicipalBinMap({ bins }) {
  return (
    <MapContainer center={position} zoom={13} scrollWheelZoom style={{ height: '100%', width: '100%' }}>
      <TileLayer attribution='&copy; OpenStreetMap contributors' url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png" />
      {bins.map((bin) => (
        <CircleMarker key={bin.id} center={[bin.lat, bin.lng]} radius={10}
          pathOptions={{ color: bin.status === 'Critical' ? '#d65b4b' : bin.status === 'Warning' ? '#d49a3d' : '#269b69', fillOpacity: 0.85 }}>
          <Popup><strong>{bin.id}</strong><br />{bin.area} · {bin.location}<br />Fill: {bin.fill}%<br />Status: {bin.status}<br />Sensor: {bin.online ? 'Online' : 'Offline'}</Popup>
        </CircleMarker>
      ))}
    </MapContainer>
  )
}
