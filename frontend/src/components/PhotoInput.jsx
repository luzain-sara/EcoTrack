import { useEffect, useMemo, useState } from 'react'
import { MAX_IMAGE_MB } from '../lib/constants'
import { Alert } from './ui'

export default function PhotoInput({ file, onChange, label }) {
  const [error, setError] = useState('')
  const preview = useMemo(() => (file ? URL.createObjectURL(file) : null), [file])
  useEffect(() => () => preview && URL.revokeObjectURL(preview), [preview])

  function pick(event) {
    const picked = event.target.files[0]
    let problem = ''
    if (picked && !['image/jpeg', 'image/png', 'image/webp'].includes(picked.type)) {
      problem = 'Please choose a JPEG, PNG or WEBP photo.'
    } else if (picked && picked.size > MAX_IMAGE_MB * 1024 * 1024) {
      problem = `The photo must be smaller than ${MAX_IMAGE_MB} MB.`
    }
    if (problem) event.target.value = ''
    setError(problem)
    onChange(problem ? null : picked ?? null)
  }

  return (
    <div className="space-y-2">
      <label className="label" htmlFor="photo">{label}</label>
      <input id="photo" type="file" accept="image/jpeg,image/png,image/webp" onChange={pick}
        className="block w-full text-sm file:mr-3 file:rounded-lg file:border-0 file:bg-emerald-50 file:px-3 file:py-2 file:font-semibold file:text-emerald-800" />
      <Alert>{error}</Alert>
      {preview && <img src={preview} alt="Selected" className="max-h-48 rounded-lg border" />}
    </div>
  )
}
