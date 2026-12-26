// One command: start a THROWAWAY PostgreSQL on 127.0.0.1, apply this repository's migrations to it, run the backend's real-database concurrency
// tests (backend/tests/realpg) against it, then stop and delete it.  Usage:   npm install   &&   node run.mjs [-- <extra pytest args>]
//
// SAFETY: the server is started by this script in a temporary folder and listens on 127.0.0.1 only; the only connection string it hands to the tests
// is that one (the Python adapter additionally refuses any non-loopback host). It never reads SUPABASE_* variables, never contacts a hosted project and
// applies nothing to one. Everything it started is stopped at the end, also on Ctrl-C or a failure.
//
// Needs: Node 18+, Python 3.10+ with the backend's requirements plus   pip install "psycopg[binary]"   (see README.md).
import EmbeddedPostgres from 'embedded-postgres'
import pg from 'pg'
import { spawn } from 'node:child_process'
import { randomBytes } from 'node:crypto'
import { existsSync, mkdtempSync, readFileSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const repo = resolve(here, '..', '..', '..')
const PORT = Number(process.env.REALPG_PORT || 54329)
const argv = process.argv.slice(2)
const extra = argv.includes('--') ? argv.slice(argv.indexOf('--') + 1) : argv

// The chain, in the order the project plans to apply it: 001-004, 006, 007, 005, 008, 009, 010 (Member 2), 011 (Member 1). Files a branch does not have are skipped,
// so the same runner serves a branch without 010 and the combined one with it.
const CHAIN = ['001_member3_citizen_portal', '002_member2_fleet_dispatch', '003_member2_fleet_operations', '004_member2_dispatch_engine',
  '006_member2_cancel_guard', '007_member2_quote_guard_and_callback_recovery', '005_member3_dispatch_sync', '008_member1_smart_bins',
  '009_member1_smart_bin_dispatch', '010_member2_smart_bin_request_identity', '011_member1_smart_bin_follow_up_and_official_quantity']
const sql = []
sql.push(['supabase_stub.sql (stand-ins for the Supabase built-ins)', readFileSync(join(here, '..', 'supabase_stub.sql'), 'utf8')])
for (const name of CHAIN) {
  const file = join(repo, 'supabase', 'migrations', `${name}.sql`)
  if (existsSync(file)) sql.push([`migrations/${name}.sql`, readFileSync(file, 'utf8')])
}
// PROPOSALS (never migrations): applied only to this throwaway server so the tests can exercise them.
const proposal = join(repo, 'docs', 'proposals', 'smart_bin_reading_identity.proposal.sql')
if (existsSync(proposal) && process.env.REALPG_PROPOSALS !== '0') sql.push(['docs/proposals/smart_bin_reading_identity.proposal.sql', readFileSync(proposal, 'utf8')])

const dataDir = mkdtempSync(join(tmpdir(), 'ecotrack-realpg-'))
const password = randomBytes(12).toString('hex')               // a throwaway password for a throwaway server
const server = new EmbeddedPostgres({ databaseDir: join(dataDir, 'pgdata'), user: 'ecotrack_test', password, port: PORT, persistent: false, onLog: () => {}, onError: () => {} })
let started = false
let child = null
const cleanup = async () => {
  if (child && child.exitCode === null) child.kill()
  if (started) { started = false; try { await server.stop() } catch (e) { console.error('stopping the test server:', e.message) } }
  try { rmSync(dataDir, { recursive: true, force: true }) } catch { /* a temp folder; the OS removes it eventually */ }
}
for (const signal of ['SIGINT', 'SIGTERM']) process.on(signal, async () => { await cleanup(); process.exit(130) })

const python = () => {
  if (process.env.PYTHON) return process.env.PYTHON
  for (const c of [join(repo, 'venv', 'Scripts', 'python.exe'), join(repo, '.venv', 'Scripts', 'python.exe'), join(repo, 'venv', 'bin', 'python'), join(repo, '.venv', 'bin', 'python'),
    join(repo, 'backend', 'venv', 'Scripts', 'python.exe'), join(repo, 'backend', '.venv', 'Scripts', 'python.exe'), join(repo, 'backend', 'venv', 'bin', 'python'), join(repo, 'backend', '.venv', 'bin', 'python')]) {
    if (existsSync(c)) return c
  }
  return process.platform === 'win32' ? 'python' : 'python3'
}

let code = 1
try {
  console.log(`starting a throwaway PostgreSQL on 127.0.0.1:${PORT} (data in ${dataDir})`)
  await server.initialise()
  await server.start()
  started = true
  const admin = new pg.Client({ host: '127.0.0.1', port: PORT, user: 'ecotrack_test', password, database: 'postgres' })
  await admin.connect()
  console.log('server:', (await admin.query('select version()')).rows[0].version.split(',')[0])
  for (const [label, text] of sql) { await admin.query(text); console.log('applied', label) }
  await admin.end()
  const dsn = `postgresql://ecotrack_test:${password}@127.0.0.1:${PORT}/postgres`
  const env = { ...process.env, REALPG_DSN: dsn }
  for (const key of Object.keys(env)) if (/^SUPABASE_/i.test(key)) delete env[key]     // the tests must not even be able to see a hosted project's settings
  if (process.env.REALPG_PYLIBS) env.PYTHONPATH = [process.env.REALPG_PYLIBS, join(repo, 'backend'), env.PYTHONPATH].filter(Boolean).join(process.platform === 'win32' ? ';' : ':')
  else env.PYTHONPATH = [join(repo, 'backend'), env.PYTHONPATH].filter(Boolean).join(process.platform === 'win32' ? ';' : ':')
  child = spawn(python(), ['-m', 'pytest', 'tests/realpg', '-p', 'no:cacheprovider', '-v', ...extra], { cwd: join(repo, 'backend'), env, stdio: 'inherit' })
  code = await new Promise((done) => child.on('exit', (c) => done(c ?? 1)))
} catch (error) {
  console.error('real-PostgreSQL run failed:', error.message)
} finally {
  await cleanup()
}
process.exit(code)
