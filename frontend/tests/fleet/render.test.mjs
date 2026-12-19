// Renders the Member 2 placeholder pages with the real router and role guards (same approach as
// ../render.test.mjs). No browser, no network: it checks that pages render, say they are not
// implemented, and that only the right role can open them.
import react from '@vitejs/plugin-react'
import assert from 'node:assert/strict'
import { afterEach, before, test } from 'node:test'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { build } from 'vite'

const at = (file) => fileURLToPath(new URL(file, import.meta.url))
const outDir = at('../../node_modules/.cache/fleet-render-test')   // separate from Member 3's, so files can run in parallel
let renderPage

before(async () => {
  await build({
    configFile: false,
    logLevel: 'error',
    root: at('../..'),
    plugins: [react(), {
      name: 'fleet-test-stubs',
      enforce: 'pre',
      resolveId(source) {
        if (source.endsWith('/hooks/useLoad')) return at('./stubs/useLoad.js')
        if (source.endsWith('/MapView')) return at('../stubs/MapView.jsx')
      },
    }],
    build: { ssr: at('../entry.jsx'), outDir, emptyOutDir: true, rollupOptions: { output: { entryFileNames: 'entry.mjs' } } },
  })
  ;({ renderPage } = await import(pathToFileURL(`${outDir}/entry.mjs`)))
})
afterEach(() => { delete globalThis.__FLEET_LOAD })

const person = (role, officer = false) => ({
  id: 'u1', full_name: 'Test Person', role, is_incident_officer: officer,
  email: 't@x.com', phone: '', ward: '', created_at: '2026-12-01T00:00:00+00:00',
})
const citizen = person('citizen')
const admin = person('admin')
const officer = person('admin', true)
const driver = person('driver')

test('admin opens the fleet dashboard placeholder and sees it is not implemented', () => {
  const html = renderPage('/fleet', admin)
  assert.ok(html.includes('Fleet dashboard'))
  assert.ok(html.includes('Not implemented yet'))
  assert.ok(html.includes('Fleet service:') && html.includes('ok'))
})

test('an incident officer (also admin) can open it', () => {
  assert.ok(renderPage('/fleet', officer).includes('Fleet dashboard'))
})

test('driver opens the driver portal placeholder', () => {
  const html = renderPage('/driver', driver)
  assert.ok(html.includes('Driver portal') && html.includes('Not implemented yet'))
})

test('navigation links appear only for the right roles', () => {
  assert.ok(renderPage('/fleet', admin).includes('href="/fleet"'))
  assert.ok(renderPage('/driver', driver).includes('href="/driver"'))
  assert.ok(!renderPage('/profile', citizen).includes('href="/fleet"'))
  assert.ok(!renderPage('/profile', citizen).includes('href="/driver"'))
})

for (const [who, profile, path] of [
  ['citizen', citizen, '/fleet'], ['driver', driver, '/fleet'],
  ['citizen', citizen, '/driver'], ['admin', admin, '/driver'], ['officer', officer, '/driver'],
]) {
  test(`${who} is blocked from ${path}`, () => {
    const html = renderPage(path, profile)
    assert.ok(html.includes('do not have permission'))
    assert.ok(!html.includes('Fleet dashboard') && !html.includes('Driver portal</h1>') && !html.includes('Fleet service'))
  })
}

test('a visitor gets no fleet content', () => {
  for (const path of ['/fleet', '/driver']) {
    const html = renderPage(path, null)
    assert.ok(!html.includes('Fleet dashboard') && !html.includes('Fleet service'), path)
  }
})

test('loading and error states render (with a retry)', () => {
  globalThis.__FLEET_LOAD = { loading: true }
  assert.ok(renderPage('/fleet', admin).includes('Loading'))
  globalThis.__FLEET_LOAD = { error: 'Cannot reach the server. Check that the backend is running.' }
  const html = renderPage('/fleet', admin)
  assert.ok(html.includes('Cannot reach the server') && html.includes('Try again') && html.includes('role="alert"'))
})

test('Member 3 home placeholder for drivers is untouched', () => {
  assert.ok(renderPage('/', driver).includes('signed in as a driver'))
})
