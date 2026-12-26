// One command for the reproducible browser checks:   node tests/browser/run.mjs <member1|member3>      (or: npm run test:browser -- member1)
//
// It starts, on free loopback ports only: (1) the REAL FastAPI app over an IN-MEMORY fake database (auth = a token table, no Supabase), (2) the real frontend
// through Vite with src/lib/supabase REPLACED BY A STUB, (3) headless Chrome that can only reach 127.0.0.1. Then it runs the suite's checks and stops
// everything it started. Nothing here can reach a hosted Supabase/Vercel project: see README.md "Safety".
import { spawn, spawnSync } from 'node:child_process'
import { cpSync, existsSync, mkdirSync, mkdtempSync, rmSync } from 'node:fs'
import { createServer } from 'node:net'
import { tmpdir } from 'node:os'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { findChrome } from './lib/cdp.mjs'

const here = dirname(fileURLToPath(import.meta.url))
const frontend = resolve(here, '..', '..')
const repo = resolve(frontend, '..')
const suiteName = process.argv[2]
const SUITES = { member1: 19, member3: 37 }          // the number of checks each suite must report: a silently shrinking suite fails
const available = Object.keys(SUITES).filter((s) => existsSync(join(here, s, 'e2e.mjs')))
if (!suiteName || !available.includes(suiteName)) {
  console.error(`usage: node tests/browser/run.mjs <${available.join('|') || 'member1|member3'}>   (suites present on this branch: ${available.join(', ') || 'none'})`)
  process.exit(2)
}
const suite = join(here, suiteName)

const freePort = () => new Promise((ok, fail) => { const s = createServer(); s.listen(0, '127.0.0.1', () => { const { port } = s.address(); s.close(() => ok(port)) }); s.on('error', fail) })
const python = () => {
  if (process.env.PYTHON) return process.env.PYTHON
  for (const c of [join(repo, 'venv', 'Scripts', 'python.exe'), join(repo, '.venv', 'Scripts', 'python.exe'), join(repo, 'venv', 'bin', 'python'), join(repo, '.venv', 'bin', 'python'),
    join(repo, 'backend', 'venv', 'Scripts', 'python.exe'), join(repo, 'backend', '.venv', 'Scripts', 'python.exe'), join(repo, 'backend', 'venv', 'bin', 'python'), join(repo, 'backend', '.venv', 'bin', 'python')]) if (existsSync(c)) return c
  return process.platform === 'win32' ? 'python' : 'python3'
}
const stopTree = (child) => {
  if (!child || child.exitCode !== null || !child.pid) return
  if (process.platform === 'win32') spawnSync('taskkill', ['/pid', String(child.pid), '/T', '/F'], { stdio: 'ignore' })
  else { try { process.kill(-child.pid, 'SIGTERM') } catch { child.kill() } }
}
const waitFor = async (what, test, ms = 90000) => { const end = Date.now() + ms; while (Date.now() < end) { try { if (await test()) return } catch (error) { if (error.fatal) throw error /* else: not up yet */ } await new Promise((r) => setTimeout(r, 300)) } throw new Error(`timed out waiting for ${what}`) }

const chrome = findChrome()
if (!chrome) { console.error('No Chrome/Chromium/Edge found. Install one or set CHROME_PATH.'); process.exit(2) }
if (!existsSync(join(frontend, 'node_modules', 'vite'))) { console.error('Run `npm install` in frontend/ first.'); process.exit(2) }

const clean = { ...process.env }
for (const key of Object.keys(clean)) if (/^(SUPABASE|VITE_SUPABASE|SERVICE_ROLE|DISPATCH_API|BIN_API|BIN_FLEET|INTEGRATION_API|FLEET_)/i.test(key)) delete clean[key]   // the harness must not even see them
const scratch = mkdtempSync(join(tmpdir(), 'ecotrack-harness-'))
const emptyEnvDir = join(scratch, 'no-env'); const artifacts = join(scratch, 'artifacts'); const emptyCwd = join(scratch, 'cwd')
for (const d of [emptyEnvDir, artifacts, emptyCwd]) spawnSync(process.execPath, ['-e', `require('fs').mkdirSync(${JSON.stringify(d)},{recursive:true})`])
const [apiPort, webPort, cdpPort] = [await freePort(), await freePort(), await freePort()]
const api = `http://127.0.0.1:${apiPort}`; const web = `http://127.0.0.1:${webPort}`
const children = []
let retainScratch = false
const start = (label, cmd, args, opts) => { const c = spawn(cmd, args, { stdio: ['ignore', 'pipe', 'pipe'], detached: process.platform !== 'win32', ...opts }); c.label = label; children.push(c); c.stdout.on('data', (d) => { if (process.env.HARNESS_VERBOSE) process.stdout.write(`[${label}] ${d}`) }); c.stderr.on('data', (d) => { if (process.env.HARNESS_VERBOSE) process.stderr.write(`[${label}] ${d}`) }); return c }
const cleanup = () => { for (const c of children.reverse()) stopTree(c); if (!retainScratch) { try { rmSync(scratch, { recursive: true, force: true }) } catch { /* temp */ } } }
process.on('SIGINT', () => { cleanup(); process.exit(130) })
process.on('SIGTERM', () => { cleanup(); process.exit(143) })

let exitCode = 1
try {
  console.log(`suite ${suiteName}: backend ${api} (in-memory database, stubbed auth), frontend ${web} (src/lib/supabase stubbed), Chrome on 127.0.0.1:${cdpPort} (only 127.0.0.1 reachable)`)
  let ready = false
  const be = start('backend', python(), [join(suite, 'server.py')], { cwd: emptyCwd, env: { ...clean, HARNESS_BACKEND_DIR: join(repo, 'backend'), HARNESS_PORT: String(apiPort), HARNESS_WEB_ORIGIN: web, PYTHONUNBUFFERED: '1', PYTHONDONTWRITEBYTECODE: '1' } })
  be.stdout.on('data', (d) => { if (String(d).includes('READY')) ready = true })
  let beOutput = ''; be.stderr.on('data', (d) => { beOutput += d })
  await waitFor('the backend harness', () => { if (be.exitCode !== null) throw Object.assign(new Error('the backend harness exited:\n' + beOutput.slice(-1500)), { fatal: true }); return ready }, 60000)
  start('vite', process.execPath, [join(frontend, 'node_modules', 'vite', 'bin', 'vite.js'), '--config', join(here, 'lib', 'vite.harness.config.mjs'), '--clearScreen', 'false'], {
    cwd: frontend, env: { ...clean, HARNESS_FRONTEND: frontend, HARNESS_STUB: join(suite, 'supabase_stub.js'), HARNESS_API: api, HARNESS_WEB_PORT: String(webPort), HARNESS_EMPTY_ENV_DIR: emptyEnvDir } })
  await waitFor('the frontend dev server', async () => (await fetch(web)).ok, 90000)
  const lines = []
  const e2e = start('checks', process.execPath, [join(suite, 'e2e.mjs')], { cwd: frontend, env: { ...clean, HARNESS_BASE: web, HARNESS_API: api, HARNESS_DIR: artifacts, CHROME_PATH: chrome, CDP_PORT: String(cdpPort) } })
  e2e.stdout.on('data', (d) => { process.stdout.write(d); lines.push(...String(d).split(/\r?\n/)) })
  e2e.stderr.on('data', (d) => process.stderr.write(d))
  const code = await new Promise((done) => e2e.on('exit', (c) => done(c ?? 1)))
  const passed = lines.filter((l) => /^PASS\b/.test(l)).length; const failed = lines.filter((l) => /^FAIL\b/.test(l)).length
  console.log(`\n${suiteName}: ${passed} passed, ${failed} failed (expected ${SUITES[suiteName]} checks)`)
  exitCode = code === 0 && failed === 0 && passed === SUITES[suiteName] ? 0 : 1
  if (exitCode && passed + failed !== SUITES[suiteName]) console.error(`the suite reported ${passed + failed} checks, expected ${SUITES[suiteName]}: a check did not run`)
} catch (error) {
  console.error('browser harness failed:', error.message)
} finally {
  if (exitCode !== 0 && existsSync(artifacts)) {
    // Keep failure evidence inside this test repository before removing owned temp files.
    const evidence = join(repo, '.browser-test-failures', `${suiteName}-${Date.now()}`)
    try { mkdirSync(evidence, { recursive: true }); cpSync(artifacts, evidence, { recursive: true }); console.error(`Failure evidence retained: ${evidence}`) }
    catch (error) { retainScratch = true; console.error('Could not copy browser failure evidence:', error.code, `Original evidence retained: ${scratch}`) }
  }
  cleanup()
}
process.exit(exitCode)
