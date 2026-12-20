// Leaflet needs a browser: the fleet map is replaced by a marker so tests can see it was requested.
export default function FleetMap({ model }) {
  return <div>[fleet map: {model.trucks.length} trucks, {model.requests.length} requests, {model.lines.length} lines]</div>
}
