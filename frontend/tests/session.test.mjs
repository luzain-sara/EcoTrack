import assert from 'node:assert/strict'
import { test } from 'node:test'
import {
  endSessionOn401, SESSION_ENDED_KEY, takeSessionEndedNotice,
} from '../src/lib/session.js'

const memory = () => {
  const data = new Map()
  return {
    getItem: (k) => (data.has(k) ? data.get(k) : null),
    setItem: (k, v) => void data.set(k, v),
    removeItem: (k) => void data.delete(k),
    has: (k) => data.has(k),
  }
}

function fakeClient({ session = { access_token: 't' }, signOutFails = false, slow = false } = {}) {
  const calls = { getSession: 0, signOut: [] }
  return {
    calls,
    auth: {
      getSession: async () => {
        calls.getSession += 1
        if (slow) await new Promise((resolve) => setTimeout(resolve, 5))
        return { data: { session } }
      },
      signOut: async (options) => {
        calls.signOut.push(options)
        if (signOutFails) throw new Error('network')
      },
    },
  }
}

const status = (code) => ({ response: { status: code } })

test('a 401 for a logged-in browser ends the local session once and leaves a notice', async () => {
  const client = fakeClient()
  const storage = memory()
  assert.equal(await endSessionOn401(status(401), client, storage), true)
  assert.deepEqual(client.calls.signOut, [{ scope: 'local' }]) // this browser only, not every device
  assert.equal(storage.getItem(SESSION_ENDED_KEY), '1')
})

test('the notice is shown once and then forgotten', () => {
  const storage = memory()
  storage.setItem(SESSION_ENDED_KEY, '1')
  assert.equal(takeSessionEndedNotice(storage), true)
  assert.equal(takeSessionEndedNotice(storage), false)
  assert.equal(storage.has(SESSION_ENDED_KEY), false)
})

test('a 401 when nobody is logged in is an ordinary error: no sign-out, no notice', async () => {
  const client = fakeClient({ session: null })
  const storage = memory()
  assert.equal(await endSessionOn401(status(401), client, storage), false)
  assert.equal(client.calls.signOut.length, 0)
  assert.equal(storage.has(SESSION_ENDED_KEY), false)
})

for (const code of [400, 403, 404, 409, 422, 429, 500, 502, 503, 504]) {
  test(`HTTP ${code} never ends the session`, async () => {
    const client = fakeClient()
    assert.equal(await endSessionOn401(status(code), client, memory()), false)
    assert.equal(client.calls.getSession, 0)
    assert.equal(client.calls.signOut.length, 0)
  })
}

test('a network error without a response never ends the session', async () => {
  const client = fakeClient()
  assert.equal(await endSessionOn401({ code: 'ERR_NETWORK' }, client, memory()), false)
  assert.equal(client.calls.signOut.length, 0)
})

test('several requests failing together end the session once', async () => {
  const client = fakeClient({ slow: true })
  const results = await Promise.all([1, 2, 3, 4].map(() => endSessionOn401(status(401), client, memory())))
  assert.deepEqual(results, [true, true, true, true])
  assert.equal(client.calls.signOut.length, 1)
})

test('a later 401 is handled again (the guard is released)', async () => {
  const client = fakeClient()
  await endSessionOn401(status(401), client, memory())
  await endSessionOn401(status(401), client, memory())
  assert.equal(client.calls.signOut.length, 2)
})

test('a failing sign-out does not throw, so the caller still gets the original error', async () => {
  const client = fakeClient({ signOutFails: true })
  assert.equal(await endSessionOn401(status(401), client, memory()), false)
})

test('storage that refuses writes (private mode) still signs out', async () => {
  const client = fakeClient()
  const storage = { setItem() { throw new Error('denied') }, getItem() { throw new Error('denied') }, removeItem() {} }
  assert.equal(await endSessionOn401(status(401), client, storage), true)
  assert.equal(client.calls.signOut.length, 1)
  assert.equal(takeSessionEndedNotice(storage), false)
})

test('no Supabase client (not configured) or no storage (server rendering) is harmless', async () => {
  assert.equal(await endSessionOn401(status(401), null, memory()), false)
  assert.equal(await endSessionOn401(status(401), fakeClient(), undefined), true)
  assert.equal(takeSessionEndedNotice(undefined), false)
})
