import { formatDate, label } from '../lib/constants'

export default function Timeline({ entries }) {
  return (
    <ol className="space-y-4 border-l-2 border-emerald-200 pl-4">
      {entries.map((entry) => (
        <li key={entry.id} className="relative">
          <span className="absolute -left-[22px] top-1.5 h-2.5 w-2.5 rounded-full bg-emerald-600" />
          <p className="text-sm font-semibold text-slate-800">
            {entry.event_type === 'NOTE' ? 'Note' : label(entry.new_status)}
            {entry.is_internal && (
              <span className="ml-2 rounded bg-slate-200 px-1.5 py-0.5 text-xs font-medium text-slate-600">Staff only</span>
            )}
          </p>
          {entry.note && <p className="text-sm text-slate-600">{entry.note}</p>}
          <p className="text-xs text-slate-400">{formatDate(entry.created_at)}</p>
        </li>
      ))}
    </ol>
  )
}
