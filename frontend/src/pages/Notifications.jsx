import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { Alert, Empty, Loaded, PageTitle } from '../components/ui'
import { useLoad } from '../hooks/useLoad'
import { api, errorMessage } from '../lib/api'
import { formatDate } from '../lib/constants'

export default function Notifications() {
  const state = useLoad('/notifications')
  const navigate = useNavigate()
  const [error, setError] = useState('')

  async function run(request) {
    setError('')
    try {
      await request()
      window.dispatchEvent(new Event('notifications-changed'))
      return true
    } catch (failure) {
      setError(errorMessage(failure))
      return false
    }
  }

  async function open(note) {
    if (!note.is_read) await run(() => api.patch(`/notifications/${note.id}`, { is_read: true }))
    if (note.link) navigate(note.link)
    else state.reload()
  }

  return (
    <div className="mx-auto max-w-2xl space-y-3">
      <PageTitle title="Notifications">
        <button type="button" className="btn-secondary" disabled={!state.data?.unread_count}
          onClick={async () => (await run(() => api.post('/notifications/read-all'))) && state.reload()}>
          Mark all as read
        </button>
      </PageTitle>
      <Alert>{error}</Alert>
      <Loaded state={state}>
        {({ items }) => (items.length === 0
          ? <Empty>No notifications yet.</Empty>
          : items.map((note) => (
            <button key={note.id} type="button" onClick={() => open(note)}
              className={`card block w-full cursor-pointer text-left hover:border-emerald-400 ${note.is_read ? 'opacity-70' : 'border-l-4 !border-l-emerald-600'}`}>
              <p className="font-semibold">{note.title}</p>
              <p className="text-sm text-slate-600">{note.message}</p>
              <p className="text-xs text-slate-400">{formatDate(note.created_at)}</p>
            </button>
          )))}
      </Loaded>
    </div>
  )
}
