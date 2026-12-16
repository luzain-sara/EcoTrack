// Renders every page to HTML with sample data: catches crashes and checks which
// role may open which page. It does not click anything or run a real browser.
import react from '@vitejs/plugin-react'
import assert from 'node:assert/strict'
import { before, test } from 'node:test'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { build } from 'vite'

const at = (file) => fileURLToPath(new URL(file, import.meta.url))
const outDir = at('../node_modules/.cache/render-test')
let renderPage

before(async () => {
  await build({
    configFile: false,
    logLevel: 'error',
    root: at('..'),
    plugins: [react(), {
      name: 'test-stubs',
      enforce: 'pre',
      resolveId(source) {
        if (source.endsWith('/hooks/useLoad')) return at('./stubs/useLoad.js')
        if (source.endsWith('/MapView')) return at('./stubs/MapView.jsx')
      },
    }],
    build: { ssr: at('./entry.jsx'), outDir, emptyOutDir: true, rollupOptions: { output: { entryFileNames: 'entry.mjs' } } },
  })
  ;({ renderPage } = await import(pathToFileURL(`${outDir}/entry.mjs`)))
})

const person = (role, officer = false) => ({
  id: 'u1', full_name: 'Test Person', role, is_incident_officer: officer,
  email: 't@x.com', phone: '', ward: '', created_at: '2026-12-01T00:00:00+00:00',
})
const citizen = person('citizen')
const admin = person('admin')
const officer = person('admin', true)
const driver = person('driver')

const PAGES = [
  [citizen, '/', 'Report a new issue'],
  [citizen, '/complaints', 'BLR-CMP-1001'],
  [citizen, '/complaints/new', 'Use my current location'],
  [citizen, '/complaints/c1', 'Status history'],
  [citizen, '/incidents', 'BLR-INC-101'],
  [citizen, '/incidents/new', 'Do not touch'],
  [citizen, '/incidents/n1', 'A sealed box'],
  [citizen, '/notifications', 'Complaint verified'],
  [citizen, '/profile', 'Save changes'],
  [null, '/login', 'Create a citizen account'],
  [null, '/register', 'Confirm password'],
  [admin, '/admin/complaints', 'Complaint review'],
  [admin, '/admin/complaints/c1', 'Approve dispatch'],
  [officer, '/admin/incidents', 'IMMEDIATE DANGER'],
  [officer, '/admin/incidents/n1', 'Record a police referral (SIMULATED)'],
  [driver, '/', 'signed in as a driver'],
]

for (const [profile, path, expected] of PAGES) {
  test(`${profile?.role ?? 'visitor'} sees ${path}`, () => {
    assert.ok(renderPage(path, profile).includes(expected), `"${expected}" missing`)
  })
}

const BLOCKED = [
  [citizen, '/admin/complaints'], [citizen, '/admin/complaints/c1'], [citizen, '/admin/incidents'],
  [citizen, '/admin/incidents/n1'], [driver, '/admin/complaints'], [driver, '/complaints/new'],
  [driver, '/incidents/n1'], [admin, '/admin/incidents'], [admin, '/admin/incidents/n1'],
]

for (const [profile, path] of BLOCKED) {
  test(`${profile.role} is blocked from ${path}`, () => {
    const html = renderPage(path, profile)
    assert.ok(html.includes('do not have permission'))
    assert.ok(!html.includes('BLR-'), 'page content leaked')
  })
}

test('a visitor gets no protected content', () => {
  for (const path of ['/', '/complaints', '/admin/complaints', '/admin/incidents/n1']) {
    assert.ok(!renderPage(path, null).includes('BLR-'), path)
  }
})
