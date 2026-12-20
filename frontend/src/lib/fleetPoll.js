// Polling hook for the fleet dashboard (no realtime infrastructure). Lives here, not in src/hooks,
// because that folder is Member 3's. Behaviour:
//  - first load shows a spinner; later refreshes keep the data on screen
//  - one request at a time (a slow reply never stacks up more)
//  - paused while the browser tab is hidden; refreshes at once when it becomes visible again
//  - a section that fails keeps its last good data and reports an error, so the page never goes blank
import { useCallback, useEffect, useRef, useState } from 'react'

/** Folds a fresh snapshot into the previous state: failed sections keep their old data. */
export function mergeSnapshot(previous, snapshot, now = Date.now()) {
  const next = { ...previous, errors: snapshot.errors ?? {}, loading: false, updatedAt: previous.updatedAt }
  let anyOk = false
  for (const key of Object.keys(snapshot)) {
    if (key === 'errors') continue
    next[key] = snapshot[key]
    anyOk = true
  }
  if (anyOk) next.updatedAt = now
  return next
}

export function usePolledSnapshot(fetcher, intervalMs) {
  const [state, setState] = useState({ loading: true, errors: {}, updatedAt: null, refreshing: false })
  const fetcherRef = useRef(fetcher)
  const busy = useRef(false)
  const again = useRef(false)   // an action asked for fresh data while a poll was still running
  const alive = useRef(true)
  useEffect(() => { fetcherRef.current = fetcher })

  const refresh = useCallback(async function refresh() {
    if (busy.current) { again.current = true; return }
    busy.current = true
    setState((s) => ({ ...s, refreshing: true }))
    try {
      const snapshot = await fetcherRef.current()
      if (alive.current) setState((s) => ({ ...mergeSnapshot(s, snapshot), refreshing: false }))
    } finally {
      busy.current = false
      if (again.current && alive.current) { again.current = false; refresh() }
    }
  }, [])

  useEffect(() => {
    alive.current = true
    const visible = () => typeof document === 'undefined' || !document.hidden
    const tick = () => { if (visible() && !busy.current) refresh() }   // a slow poll is never doubled up
    tick()
    const timer = setInterval(tick, intervalMs)
    document.addEventListener('visibilitychange', tick)
    return () => {
      alive.current = false
      clearInterval(timer)
      document.removeEventListener('visibilitychange', tick)
    }
  }, [refresh, intervalMs])

  return { ...state, refresh }
}
