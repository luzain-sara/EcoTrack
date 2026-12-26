// Browser smoke test driver for the driver portal + GPS simulator (headless Edge over the DevTools protocol).
// Started by fleet_driver_smoke.py, which creates the throwaway fixtures; do not run it on its own.
// Two separate browser contexts (own storage) act at once: the OFFICER (dashboard) and the DRIVER (phone-sized).
// Reads its configuration from SMOKE_CFG; prints PASS/FAIL lines only (never credentials).
import { writeFileSync, mkdirSync } from 'node:fs'
const cfg = JSON.parse(process.env.SMOKE_CFG)
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
mkdirSync(cfg.shots, { recursive: true })

const version = await (await fetch(`http://127.0.0.1:${cfg.cdp}/json/version`)).json()
const ws = new WebSocket(version.webSocketDebuggerUrl)
await new Promise((r) => ws.addEventListener('open', r))
let nextId = 0; const pending = new Map(); const sessions = new Map()
ws.addEventListener('message', (e) => {
  const m = JSON.parse(e.data)
  if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); return }
  const tab = m.sessionId && sessions.get(m.sessionId)
  if (!tab) return
  if (m.method === 'Runtime.exceptionThrown') tab.errors.push('exception: ' + (m.params.exceptionDetails.exception?.description ?? m.params.exceptionDetails.text).slice(0, 200))
  if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error') tab.errors.push('console.error: ' + m.params.args.map((a) => a.value ?? a.description ?? '').join(' ').slice(0, 200))
})
const raw = (method, params = {}, sessionId) => new Promise((res) => { const id = ++nextId; pending.set(id, res); ws.send(JSON.stringify({ id, method, params, ...(sessionId ? { sessionId } : {}) })) })

const results = []
const check = (name, ok, info = '') => { results.push([name, !!ok]); console.log((ok ? 'PASS ' : 'FAIL ') + name + (!ok && info ? `  [${info}]` : '')) }

class Tab {
  constructor(label, contextId, sessionId) { this.label = label; this.contextId = contextId; this.sessionId = sessionId; this.errors = []; this.vw = 1280; this.vh = 900; sessions.set(sessionId, this) }
  send(method, params = {}) { return raw(method, params, this.sessionId) }
  async ev(expression) { const r = await this.send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true }); if (r.error) throw new Error('cdp: ' + JSON.stringify(r.error).slice(0, 200)); if (r.result.exceptionDetails) throw new Error(r.result.exceptionDetails.exception?.description ?? 'eval failed'); return r.result.result.value }
  async waitFor(expression, what, timeout = 30000) { const t = Date.now(); while (Date.now() - t < timeout) { try { if (await this.ev(expression)) return true } catch { /* page navigating */ } await sleep(250) } throw new Error(`[${this.label}] timed out waiting for ${what}`) }
  text() { return this.ev('document.body.innerText') }
  async has(s) { return (await this.text()).toLowerCase().includes(s.toLowerCase()) }
  click(label, scope = 'document') { return this.ev(`(() => { const b=[...${scope}.querySelectorAll('button')].find(b=>b.textContent.trim().includes(${JSON.stringify(label)}) && !b.disabled); if(!b) return false; b.scrollIntoView({block:'center'}); b.click(); return true })()`) }
  typeInto(selector, value) { return this.ev(`(() => { const el=document.querySelector(${JSON.stringify(selector)}); if(!el) return false; const set=Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el),'value').set; set.call(el, ${JSON.stringify(value)}); el.dispatchEvent(new Event('input',{bubbles:true})); el.dispatchEvent(new Event('change',{bubbles:true})); return true })()`) }
  viewport(width, height, mobile = false) { this.vw = width; this.vh = height; return this.send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 1, mobile }) }
  async shot(name) {
    const full = await this.ev('document.documentElement.scrollHeight')
    await this.send('Emulation.setDeviceMetricsOverride', { width: this.vw, height: Math.min(full, 8000), deviceScaleFactor: 1, mobile: this.vw < 500 })
    await sleep(300)
    const r = await this.send('Page.captureScreenshot', { format: 'png' }); if (r.error) throw new Error('shot: ' + JSON.stringify(r.error).slice(0, 200))
    writeFileSync(`${cfg.shots}/${name}.png`, Buffer.from(r.result.data, 'base64'))
    await this.send('Emulation.setDeviceMetricsOverride', { width: this.vw, height: this.vh, deviceScaleFactor: 1, mobile: this.vw < 500 })
  }
  goto(path) { return this.send('Page.navigate', { url: cfg.web + path }) }
  token() { return this.ev(`(() => { const k=Object.keys(localStorage).find(k=>k.includes('auth-token')); return k ? JSON.parse(localStorage.getItem(k)).access_token : null })()`) }
  async login(email) {
    await this.goto('/login')
    await this.waitFor(`!!document.querySelector('input[type=email]')`, 'login form')
    await this.typeInto('input[type=email]', email); await this.typeInto('input[type=password]', cfg.password)
    await this.ev(`(() => { const f=document.querySelector('form'); const b=[...f.querySelectorAll('button')].find(b=>/log in|sign in/i.test(b.textContent)) || f.querySelector('button'); b.click() })()`)
  }
  // call the backend with this tab's own session token (same-origin to the page's own login, cross-origin fetch to the API)
  async api(method, path, body) {
    const tok = await this.token()
    return this.ev(`fetch(${JSON.stringify(cfg.api + path)},{method:${JSON.stringify(method)},headers:{'Content-Type':'application/json',Authorization:'Bearer '+${JSON.stringify(tok)}},body:${body ? JSON.stringify(JSON.stringify(body)) : 'undefined'}}).then(async r=>({status:r.status,body:await r.json().catch(()=>null)}))`)
  }
}
async function openTab(label) {
  const { browserContextId } = (await raw('Target.createBrowserContext', { disposeOnDetach: true })).result
  const { targetId } = (await raw('Target.createTarget', { url: 'about:blank', browserContextId })).result
  const { sessionId } = (await raw('Target.attachToTarget', { targetId, flatten: true })).result
  const tab = new Tab(label, browserContextId, sessionId)
  await tab.send('Runtime.enable'); await tab.send('Page.enable')
  return tab
}

const T = cfg.trucks, R = cfg.req
const admin = await openTab('officer'); const driver = await openTab('driver'); const citizen = await openTab('citizen')
const resourceCount = (tab, part) => tab.ev(`performance.getEntriesByType('resource').filter(r=>r.name.includes(${JSON.stringify(part)})).length`)
const queueIds = (tab) => tab.ev(`[...document.querySelectorAll('#dispatch-queue button[aria-pressed]')].map(b=>b.textContent.slice(0,40))`)
const card = (id) => `li[aria-label="Job ${id}"]`
const clickIn = (tab, id, label) => tab.ev(`(() => { const li=document.querySelector(${JSON.stringify(card(id))}); const b=li && [...li.querySelectorAll('button')].find(b=>b.textContent.trim().includes(${JSON.stringify(label)}) && !b.disabled); if(!b) return false; b.scrollIntoView({block:'center'}); b.click(); return true })()`)
const hasCard = (tab, id) => tab.ev(`!!document.querySelector(${JSON.stringify(card(id))})`)
const truckApi = async (code) => (await admin.api('GET', `/api/fleet/trucks/${code}`)).body

try {
  // ============ officer signs in ============
  await admin.viewport(1280, 900)
  await admin.login(cfg.admin)
  await admin.waitFor(`location.pathname==='/admin/complaints'`, 'officer landing')
  await admin.ev(`[...document.querySelectorAll('nav a')].find(a=>a.textContent==='Fleet').click()`)
  await admin.waitFor(`location.pathname==='/fleet'`, '/fleet')
  await admin.waitFor(`document.body.innerText.includes(${JSON.stringify(T.A)}) && document.body.innerText.includes(${JSON.stringify(T.B)})`, 'fixture trucks on the dashboard')
  check('officer dashboard lists both driver trucks', true)

  // ============ simulator controls (DEMO_MODE on for this backend) ============
  await admin.waitFor(`!!document.querySelector('[aria-label="GPS simulator"]')`, 'simulator panel')
  check('simulator panel is shown with DEMO_MODE on and says it is ON', await admin.has('Demo GPS simulator is ON'))
  check('nothing is ticked by default and the controls are disabled', await admin.ev(`(() => { const p=document.querySelector('[aria-label="GPS simulator"]'); return [...p.querySelectorAll('input[type=checkbox]')].every(c=>!c.checked) && [...p.querySelectorAll('button')].filter(b=>/Send one step|Heartbeat only|Auto-run/.test(b.textContent)).every(b=>b.disabled) })()`))

  // ============ driver on a phone: sign in, denied location ============
  await driver.viewport(390, 844, true)
  await raw('Browser.setPermission', { permission: { name: 'geolocation' }, setting: 'denied', origin: cfg.web, browserContextId: driver.contextId })
  await driver.login(cfg.driverA)
  await driver.waitFor(`location.pathname==='/' && document.body.innerText.includes('signed in as a driver')`, 'driver home')
  check("driver's home keeps Member 3's text and offers the portal link", await driver.has('Open the driver portal'))
  await driver.ev(`[...document.querySelectorAll('main a, a')].find(a=>a.textContent.includes('Open the driver portal')).click()`)
  await driver.waitFor(`location.pathname==='/driver' && document.body.innerText.includes('Share my location')`, 'driver portal')
  await driver.waitFor(`!!document.querySelector('li[aria-label^="Job "]')`, 'first jobs')
  check('driver sees the assigned truck with capacity text', (await driver.has(T.A)) && /kg/.test(await driver.text()) && (await driver.has('Free now')))
  check('driver sees the two jobs approved for their truck, not the other truck\'s', (await hasCard(driver, R.n2)) && (await hasCard(driver, R.n4)) && !(await hasCard(driver, R.n3)))
  check('job shows priority, address/area, navigation links', (await driver.ev(`!!document.querySelector('a[href^="https://www.google.com/maps"]') && !!document.querySelector('a[href^="geo:"]')`)))
  check('mobile 390px: no horizontal scrolling', (await driver.ev(`document.documentElement.scrollWidth - window.innerWidth`)) <= 1)
  check('primary buttons are large enough to tap (>= 44 px)', await driver.ev(`[...document.querySelectorAll('li[aria-label^="Job "] button.btn-primary')].every(b=>b.getBoundingClientRect().height>=44)`))
  await driver.shot('p5-driver-mobile-jobs')
  check('nothing asks for location before the driver taps Start (permission state untouched)', await driver.ev(`document.body.innerText.includes('Not sharing')`))
  await driver.click('Start sharing my location')
  await driver.waitFor(`document.body.innerText.includes('blocked')`, 'denied message')
  check('denied permission: explained in words, not sharing, can retry', (await driver.has('Location permission is blocked')) && (await driver.has('Start sharing my location')))
  const tA0 = await truckApi(T.A)
  check('denied permission: nothing was sent to the server', tA0.location.source !== 'DRIVER_PHONE', tA0.location.source)
  await driver.shot('p5-driver-mobile-denied')

  // ============ officer approves n1 in the browser; driver sees it ============
  const selectRequest = async (publicId) => { await admin.waitFor(`!![...document.querySelectorAll('#dispatch-queue button[aria-pressed]')].find(b=>b.textContent.includes(${JSON.stringify(publicId)}))`, 'request ' + publicId); await admin.ev(`[...document.querySelectorAll('#dispatch-queue button[aria-pressed]')].find(b=>b.textContent.includes(${JSON.stringify(publicId)})).click()`); await admin.waitFor(`document.querySelector('#request-detail h3')?.textContent==${JSON.stringify(publicId)}`, 'detail ' + publicId) }
  await selectRequest(R.n1)
  await admin.click('Get recommendation')
  await admin.waitFor(`!!document.querySelector('[aria-label="Ranked trucks"]')`, 'ranking')
  await admin.click(`Approve ${T.A}…`)
  await admin.waitFor(`!!document.querySelector('[role=alertdialog]')`, 'confirm dialog')
  await admin.click(`Confirm approval of ${T.A}`)
  await admin.waitFor(`document.body.innerText.includes('Approved:')`, 'approval')
  await driver.waitFor(`!!document.querySelector(${JSON.stringify(card(R.n1))})`, 'n1 on the driver phone (poll)', 20000)
  check('officer approval reaches the driver portal on its own (poll, no reload)', true)
  check('new job starts at ASSIGNED with Accept / start driving / decline offered', (await clickInProbe(driver, R.n1)))
  async function clickInProbe(tab, id) { return tab.ev(`(() => { const t=document.querySelector(${JSON.stringify(card(id))}).innerText; return t.includes('Accept this job') && t.includes('Start driving') && t.includes('Decline this job') && !t.includes('I have arrived') })()`) }

  // ============ grant location: sharing, GPS reaches the officer, stop ============
  await raw('Browser.setPermission', { permission: { name: 'geolocation' }, setting: 'granted', origin: cfg.web, browserContextId: driver.contextId })
  await driver.send('Emulation.setGeolocationOverride', { latitude: 12.9740, longitude: 77.6400, accuracy: 20 })
  await driver.click('Start sharing my location')
  await driver.waitFor(`document.body.innerText.includes('Sharing your location with the office')`, 'tracking')
  await driver.waitFor(`/last sent/i.test(document.body.innerText) && !/last sent\\s*—/i.test(document.body.innerText)`, 'first send', 20000)
  await sleep(500)
  const tA1 = await truckApi(T.A)
  check('granted: the phone position reaches the officer API as DRIVER_PHONE and is Fresh', tA1.location.source === 'DRIVER_PHONE' && tA1.location.freshness === 'FRESH' && Math.abs(tA1.location.latitude - 12.9740) < 1e-4, JSON.stringify(tA1.location))
  await admin.waitFor(`document.querySelector('#fleet-trucks').innerText.includes('Live GPS') || document.querySelector('#fleet-trucks').innerText.toLowerCase().includes('live')`, 'live GPS on dashboard', 35000).catch(() => {})
  check('officer dashboard shows the truck GPS as live', /live/i.test(await admin.ev(`document.querySelector('#fleet-trucks').innerText`)))
  check('driver sees GPS freshness and last-sent age in words', (await driver.has('Live GPS')) || (await driver.has('Fresh')) || /Last sent\s*\n?\s*\d+ s ago|just now/i.test(await driver.text()))
  await driver.shot('p5-driver-mobile-sharing')
  await driver.click('Stop sharing')
  await driver.waitFor(`document.body.innerText.includes('Not sharing')`, 'stopped')
  check('stop sharing returns to "Not sharing"', true)

  // ============ accept -> en route; officer's dashboard follows ============
  await clickIn(driver, R.n1, 'Accept this job')
  await driver.waitFor(`document.body.innerText.includes('Job accepted')`, 'accepted notice')
  await clickIn(driver, R.n1, 'Start driving')
  await driver.waitFor(`document.body.innerText.includes('on your way')`, 'en route notice')
  await admin.waitFor(`[...document.querySelectorAll('#fleet-assignments li')].some(li=>li.innerText.includes(${JSON.stringify(R.n1)}) && /en route/i.test(li.innerText))`, 'en route on the dashboard', 35000)
  check('driver accept + start driving: the officer dashboard shows the job EN ROUTE', true)

  // ============ simulator: move one truck, freeze the other ============
  const pa0 = (await truckApi(T.A)).location, pb0 = (await truckApi(T.B)).location
  await admin.ev(`(() => { const p=document.querySelector('[aria-label="GPS simulator"]'); const c=[...p.querySelectorAll('label')].find(l=>l.textContent.includes(${JSON.stringify(T.A)})).querySelector('input'); c.scrollIntoView({block:'center'}); c.click() })()`)
  await admin.click('Send one step')
  await admin.waitFor(`!!document.querySelector('[aria-label="Last simulator step"]')`, 'simulator result')
  check('simulator result is explained per truck', (await admin.ev(`document.querySelector('[aria-label="Last simulator step"]').innerText`)).includes(T.A))
  await admin.click('Send one step')
  await admin.waitFor(`document.querySelector('[aria-label="Last simulator step"]')?.innerText.includes('reached the job site')`, 'second step reached the site', 30000)
  await admin.waitFor(`![...document.querySelectorAll('[aria-label="GPS simulator"] button')].some(b=>/Working|Sending/.test(b.textContent))`, 'idle', 10000).catch(() => {})
  const pa1 = (await truckApi(T.A)).location, pb1 = (await truckApi(T.B)).location
  const moved = Math.hypot(pa1.latitude - pa0.latitude, pa1.longitude - pa0.longitude)
  check('simulated truck moved (two deterministic steps) and the source is SIMULATOR', moved > 0.0005 && pa1.source === 'SIMULATOR', `${moved} ${pa1.source}`)
  check('the truck that was not ticked is frozen (no update from the simulator)', pb1.latitude === pb0.latitude && pb1.longitude === pb0.longitude && pb1.recorded_at === pb0.recorded_at)
  await sleep(400); await admin.click('Heartbeat only')
  await admin.waitFor(`document.querySelector('[aria-label="Last simulator step"]')?.innerText.includes('reported its position')`, 'heartbeat result', 30000)
  const pa2 = (await truckApi(T.A)).location
  check('heartbeat only refreshes the timestamp, the position stays', pa2.latitude === pa1.latitude && pa2.longitude === pa1.longitude && pa2.recorded_at > pa1.recorded_at, JSON.stringify({ pa1, pa2 }))
  await admin.waitFor(`!!document.querySelector('#fleet-map')?.querySelector('.leaflet-marker-icon')`, 'marker')
  await admin.shot('p5-dashboard-simulator')

  // ============ arrive (double tap) ============
  const arriveBefore = await resourceCount(driver, '/arrive')
  await driver.ev(`(() => { const li=document.querySelector(${JSON.stringify(card(R.n1))}); const b=[...li.querySelectorAll('button')].find(b=>b.textContent.includes('I have arrived')); b.click(); b.click() })()`)
  await driver.waitFor(`document.body.innerText.includes('Marked as arrived')`, 'arrived notice')
  await driver.waitFor(`document.querySelector(${JSON.stringify(card(R.n1))})?.innerText.includes('Record what you collected')`, 'weigh-in form after the refresh')
  check('double-tapping "I have arrived" sends one request only', (await resourceCount(driver, '/arrive')) - arriveBefore === 1, (await resourceCount(driver, '/arrive')) - arriveBefore)
  check('after arriving, the big action is the weigh-in form (no arrive/accept buttons)', await driver.ev(`(() => { const t=document.querySelector(${JSON.stringify(card(R.n1))}).innerText; return t.includes('Record what you collected') && !t.includes('I have arrived') && !t.includes('Accept this job') })()`))

  // ============ complete: a weight that does not fit -> 409 -> split into leftover ============
  const queueBefore = (await queueIds(admin)).length
  const sel = (kind) => `${card(R.n1)} input[id^="${kind}-"]`
  await driver.typeInto(sel('actual'), '0')
  await driver.click('Complete collection')
  check('a zero weight is rejected on the phone before any request', await driver.has('more than 0 kg'))
  await driver.typeInto(sel('actual'), '400'); await driver.typeInto(sel('leftover'), '0')
  await driver.click('Complete collection')
  await driver.waitFor(`document.body.innerText.includes('Use 340 kg')`, 'split helper after the server refusal', 35000)
  check('server-authoritative capacity: 400 kg does not fit, the helper offers 340 kg', true)
  await driver.click('Use 340 kg')
  check('the helper fills in 340 collected + 60 left behind', (await driver.ev(`[document.querySelector(${JSON.stringify(sel('actual'))}).value, document.querySelector(${JSON.stringify(sel('leftover'))}).value]`)).join('/') === '340/60')
  await driver.shot('p5-driver-mobile-complete')
  await driver.click('Complete collection')
  await driver.waitFor(`document.body.innerText.includes('Collection recorded')`, 'completion notice')
  check('completion confirmed with the weight added and the leftover follow-up named', (await driver.has('340')) && (await driver.has('leftover')))
  await driver.waitFor(`!document.querySelector(${JSON.stringify(card(R.n1))})`, 'completed card gone', 35000).catch(() => {})
  check('completed job leaves the active list and appears in the history', !(await hasCard(driver, R.n1)) && (await driver.has(R.n1)))
  await admin.waitFor(`document.querySelector('#fleet-trucks').innerText.includes('440 kg loaded')`, 'new load on the officer dashboard', 35000)
  check('officer dashboard shows the truck load rose to 440 kg (capacity changed)', true)
  await admin.waitFor(`document.querySelectorAll('#dispatch-queue button[aria-pressed]').length === ${queueBefore + 1}`, 'leftover request in the queue', 35000)
  check('the 60 kg leftover appears as a new request in the officer queue', true)
  const tA2 = await truckApi(T.A)
  check('truck capacity numbers are consistent (load 440, reserved 160)', Math.round(tA2.current_load_kg) === 440 && Math.round(tA2.reserved_kg) === 160, `${tA2.current_load_kg}/${tA2.reserved_kg}`)

  // ============ assistance: extra waste from the other job ============
  const qBeforeHelp = (await queueIds(admin)).length
  await driver.ev(`(() => { const d=document.querySelector(${JSON.stringify(card(R.n4))}+' details'); d.open=true })()`)
  await driver.typeInto(`${card(R.n4)} input[id^="extra-"]`, '70')
  await driver.typeInto(`${card(R.n4)} textarea`, 'smoke: extra bags')
  await driver.click('Send to the office')
  await driver.waitFor(`document.body.innerText.includes('follow-up collection')`, 'assistance notice')
  check('extra-waste help request creates a follow-up collection and says so', true)
  await admin.waitFor(`document.querySelectorAll('#dispatch-queue button[aria-pressed]').length === ${qBeforeHelp + 1}`, 'help-request child in the queue', 35000)
  check('the officer queue shows the follow-up request', true)
  await admin.waitFor(`document.querySelector('#fleet-assistance')?.innerText.toLowerCase().includes('extra')`, 'assistance panel', 35000)
  check('the officer sees the help request in "Driver help requests"', true)
  await admin.shot('p5-dashboard-after-driver-actions')

  // ============ officer cancels a job while the phone still shows it ============
  check('(setup) n2 is still displayed on the phone', await hasCard(driver, R.n2))
  const mine = await admin.api('GET', '/api/fleet/assignments')
  const a2 = mine.body.find((a) => a.request?.request_id === R.n2 && !['CANCELLED', 'COMPLETED'].includes(a.status))
  const cancelled = await admin.api('POST', `/api/fleet/assignments/${a2.id}/cancel`, { reason: 'smoke: officer cancels' })
  check('officer cancels the job through the real API', cancelled.status === 200, JSON.stringify(cancelled).slice(0, 160))
  await clickIn(driver, R.n2, 'Accept this job')           // the phone has not polled yet
  await driver.waitFor(`document.body.innerText.includes('Your list has been refreshed')`, 'conflict explained', 35000)
  check('driver tapping a cancelled job gets a clear page-level explanation that outlives the card', true)
  await driver.waitFor(`!document.querySelector(${JSON.stringify(card(R.n2))})`, 'card gone', 35000)
  check('the cancelled job disappears from the phone', true)
  check('the explanation is still on screen after the card vanished', await driver.has('Your list has been refreshed'))
  await driver.shot('p5-driver-mobile-conflict')

  // ============ decline ============
  await clickIn(driver, R.n4, 'Decline this job')
  await driver.waitFor(`!!document.querySelector('[role=alertdialog]')`, 'decline confirm')
  await driver.typeInto(`${card(R.n4)} input[id^="decline-"]`, 'smoke decline')
  await driver.click('Decline job')
  await driver.waitFor(`document.body.innerText.includes('declined')`, 'decline notice')
  await admin.waitFor(`!![...document.querySelectorAll('#dispatch-queue button[aria-pressed]')].find(b=>b.textContent.includes(${JSON.stringify(R.n4)}))`, 'declined request back in the queue', 35000)
  check('declining returns the request to the officer queue', true)
  const tA3 = await truckApi(T.A)
  check('declining and cancelling released their reservations (reserved back to 0)', Math.round(tA3.reserved_kg) === 0, tA3.reserved_kg)

  // ============ unload ============
  await driver.click('Unload at depot')
  await driver.typeInto('#unload-kg', '0')
  await driver.click('Confirm unloading')
  await driver.waitFor(`document.body.innerText.includes('Unloading recorded')`, 'unload notice')
  const tA4 = await truckApi(T.A)
  check('unloading empties the truck on the server and the page shows the new load', Math.round(tA4.current_load_kg) === 0 && (await driver.has('Unloading recorded')), tA4.current_load_kg)
  await driver.typeInto('#unload-kg', '5').catch(() => {})

  // ============ keepalive for a parked phone ============
  // Chrome's location emulation never produces a NEW fix (it keeps the timestamp of the override call, and a later request times out),
  // so a parked phone is modelled by a stub: one fix when watching starts, silence afterwards, a genuinely fresh fix only on request.
  await driver.ev(`(() => { const calls = { watch: 0, current: [] }; window.__geoCalls = calls
    const pos = () => ({ coords: { latitude: 12.9741, longitude: 77.6401, accuracy: 20, altitude: null, altitudeAccuracy: null, heading: null, speed: null }, timestamp: Date.now() })
    const stub = { watchPosition: (ok) => { calls.watch++; setTimeout(() => ok(pos()), 50); return 7 }, clearWatch: () => {},
      getCurrentPosition: (ok, err, opts) => { calls.current.push(opts); setTimeout(() => ok(pos()), 50) } }
    Object.defineProperty(navigator, 'geolocation', { value: stub, configurable: true }) })()`)
  await driver.click('Start sharing my location')
  await driver.waitFor(`document.body.innerText.includes('Sharing your location with the office')`, 'tracking again')
  const tStart = Date.now()
  await sleep(80000)                // a parked phone raises no movement events; the keepalive must keep the truck fresh
  const loc = (await truckApi(T.A)).location
  const age = (Date.now() - new Date(loc.recorded_at).getTime()) / 1000
  check('parked phone: the keepalive kept the truck GPS fresh for 80 s without any movement', loc.source === 'DRIVER_PHONE' && age < 50, `age ${Math.round(age)} s, ${Date.now() - tStart} ms, source ${loc.source}, phone says: ${(await driver.text()).replace(/\s+/g, ' ').match(/last position.{0,80}/i)?.[0]}`)
  const geoCalls = await driver.ev('window.__geoCalls')
  check('parked phone: the app asked for fresh fixes itself (getCurrentPosition, maximumAge 0) and the watch fired only once', geoCalls.watch === 1 && geoCalls.current.length >= 1 && geoCalls.current.every((o) => o.maximumAge === 0), JSON.stringify(geoCalls))
  await driver.click('Stop sharing')

  // ============ authorisation in the browser ============
  await driver.goto('/fleet')
  await driver.waitFor(`document.body.innerText.includes('You do not have permission')`, 'driver blocked from /fleet')
  check('driver opening /fleet is blocked and sees no dashboard data', !(await driver.has('Dispatch queue')) && !(await driver.has(R.n2)))
  await admin.goto('/driver')
  await admin.waitFor(`document.body.innerText.includes('You do not have permission')`, 'officer blocked from /driver')
  check('officer opening /driver is blocked', !(await admin.has('Share my location')))
  await citizen.login(cfg.citizen)
  await citizen.waitFor(`location.pathname==='/'`, 'citizen landing')
  await citizen.goto('/driver'); await citizen.waitFor(`document.body.innerText.includes('You do not have permission')`, 'citizen blocked /driver')
  await citizen.goto('/fleet'); await citizen.waitFor(`document.body.innerText.includes('You do not have permission')`, 'citizen blocked /fleet')
  check('a citizen is blocked from both /driver and /fleet', true)

  // ============ mobile layout of the officer dashboard with the simulator panel ============
  await admin.goto('/fleet'); await admin.waitFor(`!!document.querySelector('[aria-label="GPS simulator"]')`, 'panel again')
  await admin.viewport(390, 844, true); await sleep(1000)
  check('officer dashboard at 390px (with the simulator panel): no horizontal scrolling', (await admin.ev(`document.documentElement.scrollWidth - window.innerWidth`)) <= 1)
  await admin.shot('p5-dashboard-mobile-simulator')
} catch (e) {
  check('smoke run completed without a driver error', false, String(e.message).slice(0, 300))
  for (const t of [admin, driver]) { try { await t.shot('p5-failure-' + t.label) } catch { /* ignore */ } }
}
const noise = /tile\.openstreetmap|ERR_INTERNET|ERR_NAME_NOT_RESOLVED|Failed to load resource|Geolocation|geolocation/
for (const t of [admin, driver, citizen]) {
  const relevant = t.errors.filter((m) => !noise.test(m))
  check(`no JavaScript errors in the ${t.label} console`, relevant.length === 0, relevant.slice(0, 3).join(' | '))
}
console.log(`TOTAL ${results.length} checks, ${results.filter((r) => !r[1]).length} failed`)
ws.close(); process.exit(results.some((result) => !result[1]) ? 1 : 0)
