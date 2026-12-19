import { label } from '../lib/constants'

const STATUS_COLOURS = {
  SUBMITTED: 'bg-slate-100 text-slate-700',
  UNDER_REVIEW: 'bg-amber-100 text-amber-800',
  VERIFIED: 'bg-sky-100 text-sky-800',
  ASSIGNED: 'bg-indigo-100 text-indigo-800',
  IN_PROGRESS: 'bg-violet-100 text-violet-800',
  REFERRED: 'bg-violet-100 text-violet-800',
  RESOLVED: 'bg-emerald-100 text-emerald-800',
  CLOSED: 'bg-emerald-100 text-emerald-800',
  REJECTED: 'bg-red-100 text-red-800',
  DUPLICATE: 'bg-orange-100 text-orange-800',
}

export function StatusBadge({ status }) {
  return (
    <span className={`inline-block shrink-0 whitespace-nowrap rounded-full px-2.5 py-1 text-xs font-semibold ${STATUS_COLOURS[status] ?? 'bg-slate-100'}`}>
      {label(status)}
    </span>
  )
}

export function MockBadge() {
  return (
    <span className="rounded bg-amber-200 px-1.5 py-0.5 text-xs font-bold text-amber-900"
      title="Sample data until the other module's API is connected">
      MOCK DATA
    </span>
  )
}

const ALERT_STYLES = {
  error: 'border-red-300 bg-red-50 text-red-800',
  success: 'border-emerald-300 bg-emerald-50 text-emerald-900',
  warning: 'border-amber-300 bg-amber-50 text-amber-900',
  info: 'border-sky-300 bg-sky-50 text-sky-900',
}

export function Alert({ type = 'error', children }) {
  if (!children) return null
  return (
    <div role={type === 'error' ? 'alert' : 'status'} className={`rounded-lg border p-3 text-sm ${ALERT_STYLES[type]}`}>
      {children}
    </div>
  )
}

export function Spinner({ text = 'Loading…' }) {
  return (
    <div className="flex items-center justify-center gap-3 p-8 text-slate-500">
      <span className="h-5 w-5 animate-spin rounded-full border-2 border-emerald-700 border-t-transparent" />
      {text}
    </div>
  )
}

export function PageTitle({ title, subtitle, children }) {
  return (
    <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
      <div>
        <h1 className="text-xl font-bold text-slate-900 sm:text-2xl">{title}</h1>
        {subtitle && <p className="text-sm text-slate-500">{subtitle}</p>}
      </div>
      {children}
    </div>
  )
}

export function Empty({ children }) {
  return <div className="card text-center text-slate-500">{children}</div>
}

// Asking again cannot fix these: the item does not exist or the address is malformed
const PERMANENT_ERRORS = [404, 422]

/** Wraps a useLoad() result: spinner, error (with retry unless it is permanent), then the content. */
export function Loaded({ state, children }) {
  if (state.loading) return <Spinner />
  if (state.error) {
    return (
      <Alert>
        {state.error}{' '}
        {!PERMANENT_ERRORS.includes(state.status) && (
          <button type="button" className="cursor-pointer font-semibold underline" onClick={state.reload}>Try again</button>
        )}
      </Alert>
    )
  }
  return children(state.data)
}

export function Fact({ name, children }) {
  return (
    <div>
      <dt className="text-xs font-semibold uppercase tracking-wide text-slate-500">{name}</dt>
      <dd className="mt-0.5 break-words text-sm text-slate-800">{children}</dd>
    </div>
  )
}
