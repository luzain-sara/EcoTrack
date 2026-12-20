// Runs one button-triggered API call and tracks { busy, error, code, extra }. Resolves to { ok, value } or
// { ok:false, error } so callers can decide what to refresh after a failure (e.g. after a 409).
// A second call while one is running is ignored (double taps on a phone must not send two requests).
import { useCallback, useRef, useState } from 'react'
import { fleetErrorMessage } from './fleetApi'

export function useAction(hints) {
  const [state, setState] = useState({ busy: false, error: '', code: '', extra: null })
  const running = useRef(false)
  const run = useCallback(async (call) => {
    if (running.current) return { ok: false, skipped: true, error: null }
    running.current = true
    setState({ busy: true, error: '', code: '', extra: null })
    try {
      const value = await call()
      setState({ busy: false, error: '', code: '', extra: null })
      return { ok: true, value }
    } catch (error) {
      const body = error?.response?.data
      setState({ busy: false, error: fleetErrorMessage(error, hints), code: body?.code ?? '', extra: body?.extra ?? null })
      return { ok: false, error }
    } finally {
      running.current = false
    }
  }, [hints])
  const clear = useCallback(() => setState((s) => ({ ...s, error: '', code: '', extra: null })), [])
  return { ...state, run, clear }
}
