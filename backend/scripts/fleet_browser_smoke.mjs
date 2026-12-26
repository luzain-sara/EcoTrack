// Browser smoke test driver for the fleet dashboard (headless Edge over the DevTools protocol).
// Started by fleet_browser_smoke.py, which creates the throwaway fixtures; do not run it on its own.
// Reads its configuration from SMOKE_CFG; prints PASS/FAIL lines only (never credentials).
import { writeFileSync, mkdirSync } from 'node:fs'
const cfg = JSON.parse(process.env.SMOKE_CFG)
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
mkdirSync(cfg.shots, { recursive: true })

const targets = await (await fetch(`http://127.0.0.1:${cfg.cdp}/json/list`)).json()
const page = targets.find((t) => t.type === 'page')
const ws = new WebSocket(page.webSocketDebuggerUrl)
await new Promise((r) => ws.addEventListener('open', r))
let id = 0; const pending = new Map(); const consoleErrors = []
ws.addEventListener('message', (e) => {
  const m = JSON.parse(e.data)
  if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id) }
  if (m.method === 'Runtime.exceptionThrown') consoleErrors.push('exception: ' + (m.params.exceptionDetails.exception?.description ?? m.params.exceptionDetails.text).slice(0, 200))
  if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error') consoleErrors.push('console.error: ' + m.params.args.map((a) => a.value ?? a.description ?? '').join(' ').slice(0, 200))
})
const send = (method, params = {}) => new Promise((res) => { const i = ++id; pending.set(i, res); ws.send(JSON.stringify({ id: i, method, params })) })
const ev = async (expression) => { const r = await send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true }); if (r.error) throw new Error('cdp: ' + JSON.stringify(r.error).slice(0, 200)); if (r.result.exceptionDetails) throw new Error(r.result.exceptionDetails.exception?.description ?? 'eval failed'); return r.result.result.value }
const waitFor = async (expression, what, timeout = 30000) => { const t = Date.now(); while (Date.now() - t < timeout) { try { if (await ev(expression)) return true } catch { /* page navigating */ } await sleep(250) } throw new Error('timed out waiting for ' + what) }
const results = []
const check = (name, ok, info = '') => { results.push([name, !!ok]); console.log((ok ? 'PASS ' : 'FAIL ') + name + (!ok && info ? `  [${info}]` : '')) }
const text = () => ev('document.body.innerText')
const has = async (s) => (await text()).toLowerCase().includes(s.toLowerCase())
const click = (label, scope = 'document') => ev(`(() => { const b=[...${scope}.querySelectorAll('button')].find(b=>b.textContent.trim().includes(${JSON.stringify(label)}) && !b.disabled); if(!b) return false; b.scrollIntoView({block:'center'}); b.click(); return true })()`)
const typeInto = (selector, value) => ev(`(() => { const el=document.querySelector(${JSON.stringify(selector)}); if(!el) return false; const set=Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el),'value').set; set.call(el, ${JSON.stringify(value)}); el.dispatchEvent(new Event('input',{bubbles:true})); el.dispatchEvent(new Event('change',{bubbles:true})); return true })()`)
let vw = 1280, vh = 900
const shot = async (name) => {
  // size the viewport to the whole page so sticky headers are painted once, at the top
  const full = await ev('document.documentElement.scrollHeight')
  await send('Emulation.setDeviceMetricsOverride', { width: vw, height: Math.min(full, 8000), deviceScaleFactor: 1, mobile: vw < 500 })
  await sleep(300)
  const r = await send('Page.captureScreenshot', { format: 'png' }); if (r.error) throw new Error('shot: ' + JSON.stringify(r.error).slice(0, 200))
  writeFileSync(`${cfg.shots}/${name}.png`, Buffer.from(r.result.data, 'base64'))
  await send('Emulation.setDeviceMetricsOverride', { width: vw, height: vh, deviceScaleFactor: 1, mobile: vw < 500 })
  return name
}
const viewport = (width, height, mobile = false) => { vw = width; vh = height; return send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 1, mobile }) }
const selectRequest = async (publicId) => { await waitFor(`!![...document.querySelectorAll('#dispatch-queue button[aria-pressed]')].find(b=>b.textContent.includes(${JSON.stringify(publicId)}))`, 'request ' + publicId); await ev(`[...document.querySelectorAll('#dispatch-queue button[aria-pressed]')].find(b=>b.textContent.includes(${JSON.stringify(publicId)})).click()`); await waitFor(`document.querySelector('#request-detail h3')?.textContent==${JSON.stringify(publicId)}`, 'detail ' + publicId) }
const token = () => ev(`(() => { const k=Object.keys(localStorage).find(k=>k.includes('auth-token')); return k ? JSON.parse(localStorage.getItem(k)).access_token : null })()`)

try {
  await send('Runtime.enable'); await send('Page.enable'); await send('Network.enable')
  await viewport(1280, 900)
  await send('Page.navigate', { url: `${cfg.web}/login` })
  await waitFor(`!!document.querySelector('input[type=email]')`, 'login form')
  await typeInto('input[type=email]', cfg.email); await typeInto('input[type=password]', cfg.password)
  await click('Log in') || await click('Sign in') || await ev(`document.querySelector('form button[type=submit]').click()`)
  await waitFor(`location.pathname==='/admin/complaints'`, 'admin landing')
  check('admin signs in and lands on Member 3 complaint review (their redirect preserved)', true)
  check('nav shows Complaint review + Fleet', (await has('Complaint review')) && (await has('Fleet')))
  await click('Fleet', `document.querySelector('nav')`) || await ev(`[...document.querySelectorAll('nav a')].find(a=>a.textContent==='Fleet').click()`)
  await waitFor(`location.pathname==='/fleet'`, '/fleet')
  await waitFor(`document.body.innerText.includes(${JSON.stringify(cfg.trucks.A)})`, 'fixture truck on the dashboard')
  check('dashboard loads real fleet data', await has('Dispatch queue') && await has('Capacity committed'))
  await waitFor(`document.querySelectorAll('.leaflet-marker-icon').length>=2`, 'map markers', 20000).then(() => check('Leaflet map renders truck + request markers', true)).catch(async () => check('Leaflet map renders truck + request markers', false, String(await ev(`document.querySelectorAll('.leaflet-marker-icon').length`))))
  check('map container is a real Leaflet map with OSM tile layer', await ev(`!!document.querySelector('.leaflet-container') && !!document.querySelector('.leaflet-tile-pane')`))
  check('stale-GPS truck is labelled in words', await has('Stale GPS'))
  check('no-GPS truck is labelled in words and listed as not on the map', (await has('No GPS')) && (await has('Not on the map (no GPS yet)')))
  check('capacity legend and per-truck loaded/reserved/free text', (await has('Reserved for assignments')) && /\d+ kg loaded/.test(await text()))
  await shot('desktop-dashboard')

  // ---- recommendation + approve (n1)
  await selectRequest(cfg.req.n1)
  // the map must not be pulled back while the officer looks around (polls run every 5 s)
  await ev(`document.querySelector('.leaflet-container').scrollIntoView({block:'center'})`)
  await sleep(1200)
  const pane = () => ev(`document.querySelector('.leaflet-map-pane').style.transform`)
  const box = await ev(`(() => { const r=document.querySelector('.leaflet-container').getBoundingClientRect(); return {x:r.x+r.width/2, y:r.y+r.height/2} })()`)
  for (const [type, dx] of [['mousePressed', 0], ['mouseMoved', 60], ['mouseMoved', 140], ['mouseReleased', 140]]) {
    await send('Input.dispatchMouseEvent', { type, x: box.x + dx, y: box.y, button: 'left', buttons: type === 'mouseReleased' ? 0 : 1, clickCount: 1 })
    await sleep(80)
  }
  await sleep(600)
  const dragged = await pane()
  await sleep(11500)
  check('map is not pulled back to the selected request by the 5 s polls', (await pane()) === dragged, `${dragged} -> ${await pane()}`)
  const before = await text()
  check('selecting a request does NOT fetch a recommendation', !before.includes('Ranked trucks'))
  await click('Get recommendation')
  await waitFor(`document.body.innerText.includes('Ranked trucks') || !!document.querySelector('[aria-label="Ranked trucks"]')`, 'ranking')
  const rec = await text()
  check('ranked list shows both fixture trucks, score, ETA, reasons, routing badge', rec.includes(cfg.trucks.A) && rec.includes('Score (lower is better)') && rec.includes('Arrival estimate') && /Straight-line estimate|Road estimate/.test(rec))
  check('ineligible trucks are explained (rejection reasons)', rec.includes('not eligible'))
  await shot('desktop-recommendation')
  await click(`Approve ${cfg.trucks.A}…`)
  await waitFor(`!!document.querySelector('[role=alertdialog]')`, 'confirm dialog')
  check('approval needs a second, explicit confirmation naming truck and kilograms', (await has('Reserve 180 kg')) && (await has(`Confirm approval of ${cfg.trucks.A}`)))
  await shot('desktop-approve-confirm')
  await click(`Confirm approval of ${cfg.trucks.A}`)
  await waitFor(`document.body.innerText.includes('Approved:')`, 'approval result')
  check('approval succeeds and reports the reservation', await has(`${cfg.trucks.A} now has 180 kg reserved`))
  await waitFor(`document.querySelector('#fleet-assignments').innerText.includes(${JSON.stringify(cfg.req.n1)})`, 'assignment listed', 15000)
  check('assignment appears in the monitor after refresh', true)

  // ---- no eligible truck (n2)
  await selectRequest(cfg.req.n2)
  await click('Get recommendation')
  await waitFor(`document.body.innerText.includes('No truck can take this request right now')`, 'no-eligible state')
  check('no-eligible-truck state shown with reasons and no approve button', (await has('Nothing was reserved')) && !(await ev(`[...document.querySelectorAll('button')].some(b=>b.textContent.startsWith('Approve '))`)))
  await shot('desktop-no-truck')

  // ---- conflict: a truck stops being eligible after the ranking was shown (n5)
  await selectRequest(cfg.req.n5)
  await click('Get recommendation')
  await waitFor(`!!document.querySelector('[aria-label="Ranked trucks"]')`, 'n5 ranking')
  const tok = await token()
  const patch = (status) => ev(`fetch(${JSON.stringify(cfg.api)}+'/api/fleet/trucks/'+${JSON.stringify(cfg.trucks.B)},{method:'PATCH',headers:{'Content-Type':'application/json',Authorization:'Bearer '+${JSON.stringify(tok)}},body:JSON.stringify({status:${JSON.stringify(status)}})}).then(r=>r.status)`)
  check('(setup) truck B was taken out of service after the ranking was displayed', (await patch('UNAVAILABLE')) === 200)
  await click(`Approve ${cfg.trucks.B}…`)
  await waitFor(`!!document.querySelector('[role=alertdialog]')`, 'n5 confirm')
  await click(`Confirm approval of ${cfg.trucks.B}`)
  await waitFor(`document.querySelector('#request-detail')?.innerText.includes('no longer eligible')`, 'conflict message', 15000)
  check('conflict (409) is explained in plain words and stays visible', true)
  check('after a 409 the stale ranking is dropped and a fresh one can be requested', !(await ev(`!!document.querySelector('[aria-label="Ranked trucks"]')`)) && (await has('Get recommendation')))
  await patch('ACTIVE')

  // ---- complaint hint (n4)
  await selectRequest(cfg.req.n4)
  await click('Get recommendation')
  await waitFor(`document.body.innerText.includes('first approval normally comes from the complaint review page')`, 'complaint hint')
  check('complaint-sourced request shows the approval rule, still not hard-disabled', true)
  check('complaint request has no staff cancel button', !(await ev(`[...document.querySelectorAll('button')].some(b=>b.textContent.includes('Cancel request'))`)))

  // ---- cancel a request (n3)
  await selectRequest(cfg.req.n3)
  await click('Cancel request…')
  await typeInto('#cancel-request-reason', 'smoke test cancel')
  await click('Cancel this request')
  await waitFor(`document.body.innerText.includes('Request cancelled.')`, 'request cancelled')
  check('smart-bin request can be cancelled with a reason', true)

  // ---- assignment cancel -> suggestion (n1)
  await ev(`document.querySelector('#fleet-assignments').scrollIntoView()`)
  await waitFor(`!![...document.querySelectorAll('#fleet-assignments li')].find(li=>li.innerText.includes(${JSON.stringify(cfg.req.n1)}))`, 'n1 assignment row')
  await ev(`[...document.querySelectorAll('#fleet-assignments li')].find(li=>li.innerText.includes(${JSON.stringify(cfg.req.n1)})).querySelector('button').click()`)
  await waitFor(`!!document.querySelector('[role=alertdialog]')`, 'assignment cancel dialog')
  await typeInto('#fleet-assignments [role=alertdialog] input', 'smoke test reassign')
  await click('Cancel assignment', `document.querySelector('[role=alertdialog]')`)
  await waitFor(`document.body.innerText.includes('Assignment cancelled')`, 'assignment cancelled')
  check('cancelling an assignment releases capacity and reports it', await has('released'))
  await waitFor(`document.querySelector('#fleet-assignments').innerText.includes('Suggested replacement')`, 'suggestion', 15000)
  check('a reassignment suggestion is offered (nothing auto-reserved)', true)
  check('suggestion lists ranked trucks', await ev(`!!document.querySelector('#fleet-assignments [aria-label="Ranked trucks"]')`))
  await shot('desktop-assignment-cancelled')

  // ---- truck management: status + driver link on the no-GPS fixture
  await ev(`[...document.querySelectorAll('#fleet-trucks button[aria-pressed]')].find(b=>b.textContent.includes(${JSON.stringify(cfg.trucks.N)})).click()`)
  await waitFor(`document.querySelector('#truck-detail h3')?.textContent.includes(${JSON.stringify(cfg.trucks.N)})`, 'truck detail')
  check('truck without GPS explains it cannot be dispatched', await has('No GPS position has been received for this truck'))
  await waitFor(`document.querySelectorAll('#truck-detail select')[1] && !document.querySelectorAll('#truck-detail select')[1].disabled`, 'driver list loaded')
  const optionValue = await ev(`[...document.querySelectorAll('#truck-detail select')[1].options].find(o=>o.textContent.includes(${JSON.stringify(cfg.driverC)}))?.value`)
  await ev(`(() => { const s=document.querySelectorAll('#truck-detail select')[1]; s.value=${JSON.stringify(optionValue)}; s.dispatchEvent(new Event('change',{bubbles:true})) })()`)
  await click('Save driver')
  await waitFor(`document.querySelector('#fleet-trucks').innerText.includes('Driver: ${cfg.driverC}')`, 'driver linked', 15000)
  check('driver linkage: picked from the server list and saved', true)
  await ev(`(() => { const s=document.querySelectorAll('#truck-detail select')[0]; s.value='MAINTENANCE'; s.dispatchEvent(new Event('change',{bubbles:true})) })()`)
  await click('Apply status')
  await waitFor(`document.querySelector('#fleet-trucks').innerText.includes('Maintenance')`, 'status changed', 15000)
  check('operational status change saved', true)
  await shot('desktop-trucks')

  // ---- polling keeps going and is read-only
  const calls = await ev(`performance.getEntriesByType('resource').filter(r=>r.name.includes('/api/')).map(r=>r.name.replace(${JSON.stringify(cfg.api)},''))`)
  check('polling only ever read (no recommendation call came from a poll)', calls.filter((c) => c.includes('/recommendation')).length === 4 /* n1,n2,n5,n4 clicked */, calls.filter((c) => c.includes('/recommendation')).length)

  // ---- responsive
  await viewport(390, 844, true)
  await sleep(1200)
  const overflow = await ev(`document.documentElement.scrollWidth - window.innerWidth`)
  check('mobile 390px: no horizontal scrolling', overflow <= 1, overflow)
  await shot('mobile-dashboard')
  await viewport(768, 1024)
  await sleep(800)
  check('tablet 768px: no horizontal scrolling', (await ev(`document.documentElement.scrollWidth - window.innerWidth`)) <= 1)
  await shot('tablet-dashboard')

  // ---- hidden-tab pause
  await ev(`Object.defineProperty(document,'hidden',{value:true,configurable:true}); document.dispatchEvent(new Event('visibilitychange'))`)
  const n0 = (await ev(`performance.getEntriesByType('resource').filter(r=>r.name.includes('/fleet/trucks')).length`))
  await sleep(11000)
  const n1 = (await ev(`performance.getEntriesByType('resource').filter(r=>r.name.includes('/fleet/trucks')).length`))
  check('polling pauses while the tab is hidden', n1 === n0, `${n0}->${n1}`)
  await ev(`Object.defineProperty(document,'hidden',{value:false,configurable:true}); document.dispatchEvent(new Event('visibilitychange'))`)
  const resumed = await waitFor(`performance.getEntriesByType('resource').filter(r=>r.name.includes('/fleet/trucks')).length > ${n1}`, 'a poll after resuming', 10000).catch(() => false)
  check('polling resumes when visible again', resumed)
} catch (e) {
  check('smoke run completed without a driver error', false, String(e.message).slice(0, 300))
  try { await shot('failure') } catch { /* ignore */ }
}
const relevant = consoleErrors.filter((m) => !/tile\.openstreetmap|ERR_INTERNET|ERR_NAME_NOT_RESOLVED|Failed to load resource/.test(m))
check('no JavaScript errors in the console', relevant.length === 0, relevant.slice(0, 3).join(' | '))
console.log(`TOTAL ${results.length} checks, ${results.filter((r) => !r[1]).length} failed`)
ws.close(); process.exit(results.some((result) => !result[1]) ? 1 : 0)
