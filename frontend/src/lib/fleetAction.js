// Runs one button-triggered API call and tracks { busy, error }. Resolves to { ok, value } or
// { ok:false, error } so callers can decide what to refresh after a failure (e.g. after a 409).
import { useCallback, useState } from 'react'
import { fleetErrorMessage } from './fleetApi'

export function useAction() {
  const [state, setState] = useState({ busy: false, error: '' })
  const run = useCallback(async (call) => {
    setState({ busy: true, error: '' })
    try {
      const value = await call()
      setState({ busy: false, error: '' })
      return { ok: true, value }
    } catch (error) {
      setState({ busy: false, error: fleetErrorMessage(error) })
      return { ok: false, error }
    }
  }, [])
  const clear = useCallback(() => setState((s) => ({ ...s, error: '' })), [])
  return { ...state, run, clear }
}
