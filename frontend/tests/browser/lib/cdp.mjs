// Minimal Chrome DevTools Protocol driver (Node >= 22: global WebSocket and fetch). TEST TOOLING ONLY.
//
// Safety: Chrome is started with a fresh throw-away profile and with every host except 127.0.0.1 mapped to "not found"
// (--host-resolver-rules), so the page under test cannot reach Supabase, Vercel, a tile server or any other site even if the code tried to.
import { spawn } from 'node:child_process'
import { existsSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

export function findChrome() {
  const candidates = [process.env.CHROME_PATH,
    'C:/Program Files/Google/Chrome/Application/chrome.exe', 'C:/Program Files (x86)/Google/Chrome/Application/chrome.exe',
    process.env.LOCALAPPDATA && join(process.env.LOCALAPPDATA, 'Google/Chrome/Application/chrome.exe'),
    'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe', 'C:/Program Files/Microsoft/Edge/Application/msedge.exe',
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome', '/usr/bin/google-chrome', '/usr/bin/google-chrome-stable', '/usr/bin/chromium', '/usr/bin/chromium-browser']
  return candidates.find((c) => c && existsSync(c)) || null
}

export async function launch(port = Number(process.env.CDP_PORT || 9333)) {
  const chrome = findChrome()
  if (!chrome) throw new Error('No Chrome/Chromium/Edge found. Install one or set CHROME_PATH to its executable.')
  const profile = mkdtempSync(join(tmpdir(), 'ecotrack-browser-'))
  const proc = spawn(chrome, ['--headless=new', '--disable-gpu', `--remote-debugging-port=${port}`, `--user-data-dir=${profile}`, '--no-first-run', '--no-default-browser-check',
    '--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1', '--disable-background-networking', 'about:blank'], { stdio: 'ignore' })
  for (let i = 0; i < 60; i++) { try { await fetch(`http://127.0.0.1:${port}/json/version`); break } catch { await new Promise((r) => setTimeout(r, 250)) } }
  // stop(): end Chrome, wait until it has really exited, then delete its throw-away profile (call this before the script exits)
  proc.stop = async () => {
    if (proc.exitCode === null) { const gone = new Promise((r) => proc.once('exit', r)); proc.kill(); await Promise.race([gone, new Promise((r) => setTimeout(r, 5000))]) }
    try { rmSync(profile, { recursive: true, force: true, maxRetries: 10, retryDelay: 300 }) } catch { /* a temp folder: the OS removes it eventually */ }
  }
  return proc
}

export async function open(url, port = Number(process.env.CDP_PORT || 9333)) {
  const t = await (await fetch(`http://127.0.0.1:${port}/json/new?about:blank`, { method: 'PUT' })).json()
  const ws = new WebSocket(t.webSocketDebuggerUrl); await new Promise((r) => ws.addEventListener('open', r))
  let id = 0; const pending = new Map(); const logs = []
  ws.addEventListener('message', (e) => {
    const m = JSON.parse(e.data)
    if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id) }
    else if (m.method === 'Runtime.consoleAPICalled') logs.push(`${m.params.type}: ${m.params.args.map((a) => a.value ?? a.description).join(' ')}`.slice(0, 300))
    else if (m.method === 'Runtime.exceptionThrown') logs.push('EXCEPTION: ' + (m.params.exceptionDetails.exception?.description || m.params.exceptionDetails.text).slice(0, 300))
  })
  const send = (method, params = {}) => new Promise((res) => { const i = ++id; pending.set(i, res); ws.send(JSON.stringify({ id: i, method, params })) })
  await send('Runtime.enable'); await send('Page.enable')
  const page = {
    logs, send, targetId: t.id,
    async emulate(width, height = 900, mobile = true) { await send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 1, mobile }) },
    async go(u) { await send('Page.navigate', { url: u }); await page.sleep(1500) },
    sleep: (ms) => new Promise((r) => setTimeout(r, ms)),
    async eval(expr) { const r = await send('Runtime.evaluate', { expression: expr, awaitPromise: true, returnByValue: true }); if (r.result.exceptionDetails) throw new Error(r.result.exceptionDetails.exception?.description || 'eval failed'); return r.result.result.value },
    async shot(file, full = true) {
      let clip
      if (full) { const m = await send('Page.getLayoutMetrics'); const s = m.result.cssContentSize || m.result.contentSize; clip = { x: 0, y: 0, width: s.width, height: Math.min(s.height, 6000), scale: 1 } }
      const r = await send('Page.captureScreenshot', { format: 'png', captureBeyondViewport: full, ...(clip ? { clip } : {}) })
      writeFileSync(file, Buffer.from(r.result.data, 'base64'))
    },
    async close() { try { await fetch(`http://127.0.0.1:${port}/json/close/${t.id}`) } catch { /* already gone */ } ws.close() },
  }
  await page.go(url)
  return page
}
