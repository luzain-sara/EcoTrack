import { useState } from 'react'
import { AREAS } from '../lib/constants'
import MapView from './MapView'
import { Alert } from './ui'

/** Address, area and coordinates. Coordinates come from GPS, a map tap or typing. */
export default function LocationFields({ values, onChange }) {
  const [locating, setLocating] = useState(false)
  const [gpsError, setGpsError] = useState('')

  const setPoint = (lat, lng) => onChange({ latitude: lat.toFixed(6), longitude: lng.toFixed(6) })
  const field = (name) => ({
    id: name,
    className: 'input',
    value: values[name],
    onChange: (event) => onChange({ [name]: event.target.value }),
  })

  function findMe() {
    setGpsError('')
    if (!navigator.geolocation) return setGpsError('This browser cannot read your location. Tap the map instead.')
    setLocating(true)
    navigator.geolocation.getCurrentPosition(
      ({ coords }) => { setPoint(coords.latitude, coords.longitude); setLocating(false) },
      (error) => {
        setGpsError(error.code === 1
          ? 'Location permission was denied. Tap the map instead.'
          : 'Could not read your location. Tap the map instead.')
        setLocating(false)
      },
      { enableHighAccuracy: true, timeout: 15000 },
    )
  }

  return (
    <fieldset className="space-y-3">
      <legend className="label">Location *</legend>
      <button type="button" className="btn-secondary w-full sm:w-auto" onClick={findMe} disabled={locating}>
        {locating ? 'Finding you…' : '📍 Use my current location'}
      </button>
      <Alert type="warning">{gpsError}</Alert>
      <p className="text-xs text-slate-500">Or tap the map to drop a pin.</p>
      <MapView latitude={values.latitude} longitude={values.longitude} onPick={setPoint} />
      <div className="grid grid-cols-2 gap-3">
        <div>
          <label className="label" htmlFor="latitude">Latitude *</label>
          <input {...field('latitude')} type="number" step="any" min="-90" max="90" required />
        </div>
        <div>
          <label className="label" htmlFor="longitude">Longitude *</label>
          <input {...field('longitude')} type="number" step="any" min="-180" max="180" required />
        </div>
      </div>
      <div>
        <label className="label" htmlFor="address">Address or landmark *</label>
        <input {...field('address')} required minLength={3} maxLength={300} placeholder="e.g. Opposite the bus stop, 12th Main" />
      </div>
      <div>
        <label className="label" htmlFor="area">Area / ward</label>
        <input {...field('area')} list="areas" maxLength={120} placeholder="e.g. Indiranagar" />
        <datalist id="areas">{AREAS.map((area) => <option key={area} value={area} />)}</datalist>
      </div>
    </fieldset>
  )
}
