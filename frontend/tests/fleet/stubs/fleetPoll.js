// Dashboard test stand-in for the polling hook: the test chooses the state through a global.
// The smart bin poller (loadSmartBins) has its own global so the fleet and bin states stay independent;
// without __BINS_SNAPSHOT it behaves like an unreachable bin service (the dashboard then shows its labelled demo bins).
export function usePolledSnapshot(fetcher) {
  const isBins = fetcher && fetcher.name === 'loadSmartBins'
  const isCollections = fetcher && fetcher.name === 'loadCollections'   // the bins' collection requests: no data unless the test sets it
  const forced = isCollections ? (globalThis.__COLLECTIONS_SNAPSHOT || { errors: {} })
    : isBins ? (globalThis.__BINS_SNAPSHOT || { errors: { bins: 'Failed to fetch' } }) : globalThis.__FLEET_SNAPSHOT
  if (!forced) throw new Error('Set globalThis.__FLEET_SNAPSHOT in the test')
  return { loading: false, errors: {}, updatedAt: Date.parse('2026-12-20T10:00:00Z'), refreshing: false, refresh() {}, ...forced }
}
