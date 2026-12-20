// Dashboard test stand-in for the polling hook: the test chooses the state through a global.
export function usePolledSnapshot() {
  const forced = globalThis.__FLEET_SNAPSHOT
  if (!forced) throw new Error('Set globalThis.__FLEET_SNAPSHOT in the test')
  return { loading: false, errors: {}, updatedAt: Date.parse('2026-12-20T10:00:00Z'), refreshing: false, refresh() {}, ...forced }
}
