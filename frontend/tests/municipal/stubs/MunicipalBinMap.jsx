// Leaflet needs a browser: the dashboard's bin map is replaced by a marker so tests can see it was requested.
export default function MunicipalBinMap({ bins }) {
  return <div>[bin map: {bins.length} bins]</div>
}
