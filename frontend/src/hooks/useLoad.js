import { useCallback, useEffect, useState } from 'react'
import { api, errorMessage } from '../lib/api'

/** GET `url` and keep { data, error, loading, reload, setData }. */
export function useLoad(url) {
  const [state, setState] = useState({ url: null, data: null, error: '', status: 0 })
  const [version, setVersion] = useState(0)

  useEffect(() => {
    let cancelled = false // ignore replies that arrive after the page changed
    api.get(url)
      .then((response) => !cancelled && setState({ url, data: response.data, error: '', status: 0 }))
      .catch((error) => !cancelled && setState({
        url, data: null, error: errorMessage(error), status: error?.response?.status ?? 0,
      }))
    return () => { cancelled = true }
  }, [url, version])

  const reload = useCallback(() => setVersion((v) => v + 1), [])
  const setData = useCallback((data) => setState({ url, data, error: '', status: 0 }), [url])
  const current = state.url === url
  return {
    data: current ? state.data : null,
    error: current ? state.error : '',
    status: current ? state.status : 0,
    loading: !current,
    reload,
    setData,
  }
}
