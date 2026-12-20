// Fleet test stand-in for the network hook. Tests choose the state through a global
// (the stub lives inside the same bundle, so the global is the simplest switch).
export function useLoad(url) {
  const forced = globalThis.__FLEET_LOAD
  if (forced) return { reload() {}, setData() {}, data: null, error: '', loading: false, ...forced }
  if (url === '/fleet/health') {
    return { data: { module: 'fleet', status: 'ok', stage: 'foundation' }, error: '', loading: false, reload() {}, setData() {} }
  }
  throw new Error(`No sample data for ${url}`)
}
