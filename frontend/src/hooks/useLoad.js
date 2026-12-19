import { useCallback, useEffect, useState } from 'react'
import { api, errorMessage } from '../lib/api'

/** GET `url` and keep { data, error, loading, reload, setData }. */
export function useLoad(url) {
  const [state, setState] = useState({ url: null, data: null, error: '' })
  const [version, setVersion] = useState(0)

  useEffect(() => {
    let cancelled = false // ignore replies that arrive after the page changed
    api.get(url)
      .then((response) => !cancelled && setState({ url, data: response.data, error: '' }))
      .catch((error) => !cancelled && setState({ url, data: null, error: errorMessage(error) }))
    return () => { cancelled = true }
  }, [url, version])

  const reload = useCallback(() => setVersion((v) => v + 1), [])
  const setData = useCallback((data) => setState({ url, data, error: '' }), [url])
  const current = state.url === url
  return {
    data: current ? state.data : null,
    error: current ? state.error : '',
    loading: !current,
    reload,
    setData,
  }
}
