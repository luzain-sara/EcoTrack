// Member 3: 37 browser checks of the citizen portal and the official's screens against the harness backend (see ../README.md). Run through ../run.mjs.
// STUBBED: sign-in (src/lib/supabase) and the database/storage. REAL: the React app and the FastAPI complaint / incident / notification API.
import { launch, open } from '../lib/cdp.mjs'
import fs from 'node:fs'
const BASE = process.env.HARNESS_BASE
const dir = process.env.HARNESS_DIR
if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(BASE || '') || !dir) { console.error('refusing to run: HARNESS_BASE must be a loopback address (use run.mjs)'); process.exit(2) }
const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==', 'base64')
fs.writeFileSync(dir + '/ok.png', png)
fs.writeFileSync(dir + '/fake.png', 'this is plain text pretending to be a png')
const PORT = Number(process.env.CDP_PORT)
const results = []
const check = (name, ok, extra = '') => { results.push({ name, ok: !!ok }); console.log(ok ? 'PASS' : 'FAIL', ' ', name, ok ? '' : ' [' + String(extra).slice(0, 300) + ']') }
const proc = await launch(PORT)
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
let p
const captureFailure = async (label, details = {}) => {
  const evidence = { label, ...details }
  const bounded = async (work) => {
    let timer
    try { return await Promise.race([work, new Promise((_, reject) => { timer = setTimeout(() => reject(new Error('evidence timeout')), 5000) })]) }
    finally { clearTimeout(timer) }
  }
  try {
    evidence.page = await bounded(p.eval('({ url: location.href, text: document.body.innerText })'))
    evidence.console = p.logs
    await bounded(p.shot(`${dir}/m3_${label}.png`, false))
  } catch (error) { evidence.captureError = error.message }
  fs.writeFileSync(`${dir}/m3_${label}.json`, JSON.stringify(evidence, null, 2))
}
const visit = async (path, as, width = 390) => { if (p) await p.close(); p = await open(`${BASE}${path}${as ? (path.includes("?") ? "&" : "?") + "as=" + as : ""}`, PORT); await p.emulate(width); await p.go(`${BASE}${path}${as ? (path.includes('?') ? '&' : '?') + 'as=' + as : ''}`); await p.sleep(1200) }
const text = () => p.eval('document.body.innerText')
const until = async (fn, ms = 6000) => { const end = Date.now() + ms; while (Date.now() < end) { try { if (await fn()) return true } catch {} await sleep(250) } return false }
const waitFor = (id) => until(() => p.eval(`!!document.getElementById(${JSON.stringify(id)})`), 8000)
const fill = async (id, value) => { await waitFor(id); return p.eval(`(() => { const el = document.getElementById(${JSON.stringify(id)}); const proto = el.tagName === 'SELECT' ? HTMLSelectElement.prototype : el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype; Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, ${JSON.stringify(value)}); el.dispatchEvent(new Event(el.tagName === 'SELECT' ? 'change' : 'input', { bubbles: true })); return true })()`) }
const fillByLabel = (label, value) => p.eval(`(() => { const el = document.querySelector('[aria-label=${JSON.stringify(label)}]'); const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype; Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, ${JSON.stringify(value)}); el.dispatchEvent(new Event('input', { bubbles: true })); return true })()`)
const click = (re) => p.eval(`(() => { const b = [...document.querySelectorAll('button, a')].find((x) => new RegExp(${JSON.stringify(re)}, 'i').test(x.innerText.trim()) && !x.disabled); if (!b) return false; b.click(); return true })()`)
const overflow = () => p.eval('document.documentElement.scrollWidth - window.innerWidth')
const attach = async (file) => { const doc = await p.send('DOM.getDocument'); const q = await p.send('DOM.querySelector', { nodeId: doc.result.root.nodeId, selector: '#photo' }); await p.send('DOM.setFileInputFiles', { files: [file], nodeId: q.result.nodeId }) }
const errorsOf = () => p.logs.filter((l) => /^error|EXCEPTION/.test(l) && !/Failed to load resource|favicon|fake\.local/.test(l))
try {
  // ---- citizen
  await visit('/', 'asha')
  let t = await text()
  check('citizen home loads for Asha', /Asha|complaint/i.test(t), t.slice(0, 200))
  check('citizen home: no horizontal overflow at 390px', (await overflow()) <= 1)

  await visit('/complaints/new', 'asha')
  await fill('category', 'ROAD_DUMPING'); await fill('description', 'short'); await fill('latitude', '12.9719'); await fill('longitude', '77.6412'); await fill('address', '12th Main Road'); await fill('area', 'Indiranagar')
  await click('Submit complaint'); await sleep(600)
  t = await text()
  check('a description under 10 characters is refused in the form, nothing submitted', /at least 10 characters|Please describe|Complaint submitted/.test(t) && !/Complaint submitted/.test(t), t.slice(0, 300))

  await fill('description', 'Large pile of garbage dumped on the footpath for three days')
  await attach(dir + '/fake.png'); await sleep(500)
  await click('Submit complaint'); await until(async () => /Only JPEG|Complaint submitted|image/i.test(await text()))
  t = await text()
  check('a text file renamed .png is refused by the server and the user is told', /Only JPEG, PNG or WEBP/.test(t) && !/Complaint submitted/.test(t), t.slice(0, 300))

  await attach(dir + '/ok.png'); await sleep(500)
  await click('Submit complaint')
  check('a valid complaint with a real PNG is accepted and shows a tracking id', await until(async () => /Complaint submitted/.test(await text())) && /BLR-CMP-\d+/.test(await text()), (await text()).slice(0, 300))
  const tracking = (await text()).match(/BLR-CMP-\d+/)?.[0]
  await p.shot(dir + '/m3_submitted_390.png', false)

  await click('Track this complaint'); await sleep(1500)
  t = await text()
  check('tracking page shows the complaint, its status and its history', t.includes(tracking) && /Submitted/i.test(t) && /Indiranagar|footpath/.test(t), t.slice(0, 300))
  const complaintUrl = await p.eval('location.pathname')
  check('tracking page: no horizontal overflow at 390px', (await overflow()) <= 1)

  // ---- another citizen cannot open it
  await visit(complaintUrl, 'bala')
  t = await text()
  check('another citizen opening that complaint sees "not found", not the complaint', /not found/i.test(t) && !t.includes('footpath'), t.slice(0, 200))

  // ---- admin: review and verify
  await visit('/admin/complaints', 'admin', 1280)
  t = await text()
  check('admin sees the complaint in the review list', t.includes(tracking), t.slice(0, 300))
  await visit(complaintUrl.replace('/complaints/', '/admin/complaints/'), 'admin', 1280)
  check('admin detail shows the citizen and the actions', /Asha/.test(await text()) && /Start review/.test(await text()))
  await click('^Start review$'); await until(async () => !/Start review/.test(await text()) && /Under review/i.test(await text()))
  await click('^Verify$'); await until(async () => /Verified/i.test(await text()) && !/Verify\n/.test(await text()))
  check('admin: Start review then Verify moves the complaint to VERIFIED', /Verified/i.test(await text()))

  await visit(complaintUrl, 'asha')
  t = await text()
  check('the citizen sees the new status on the tracking page', /Verified/i.test(t) && /Under review/i.test(t), t.slice(0, 300))
  await visit('/notifications', 'asha')
  t = await text()
  check('the citizen has notifications for submitted, review and verified', /received/i.test(t) && /verified/i.test(t), t.slice(0, 300))

  // ---- a second complaint is rejected with a reason
  await visit('/complaints/new', 'asha')
  await fill('category', 'ROAD_DUMPING'); await fill('description', 'Test report that the official will reject for no evidence'); await fill('latitude', '12.97'); await fill('longitude', '77.64'); await fill('address', 'Near the park gate')
  await click('Submit complaint'); await until(async () => /Complaint submitted/.test(await text()))
  await click('Track this complaint'); await sleep(1200)
  const url2 = await p.eval('location.pathname')
  await visit(url2.replace('/complaints/', '/admin/complaints/'), 'admin', 1280)
  await p.eval(`document.querySelector('details')?.setAttribute('open','')`)
  check('Reject stays disabled until a reason is typed', await p.eval(`[...document.querySelectorAll('button')].find((b) => b.innerText.trim() === 'Reject')?.disabled === true`))

  // ---- incidents
  await visit('/incidents/new', 'asha')
  await fill('category', 'SUSPICIOUS_OBJECT'); await fill('description', 'Unattended sealed box left near the bins at the market'); await fill('latitude', '12.97'); await fill('longitude', '77.59'); await fill('address', 'Market Road')
  await click('Submit incident report'); check('incident report is accepted', await until(async () => /BLR-INC-\d+/.test(await text())), (await text()).slice(0, 300))
  const inc = (await text()).match(/BLR-INC-\d+/)?.[0]
  await click('Track this report'); await sleep(1200)
  const incUrl = await p.eval('location.pathname')
  await visit(incUrl, 'bala'); t = await text()
  check('another citizen cannot open the incident', /not found/i.test(t) && !/sealed box/.test(t), t.slice(0, 200))
  await visit('/admin/incidents', 'admin', 1280); t = await text()
  check('an ordinary admin cannot open the incident list (permission message, no incident)', !t.includes(inc) && /permission|not allowed|only|officer/i.test(t), t.slice(0, 250))
  await visit('/admin/incidents', 'officer', 1280); t = await text()
  check('the incident officer sees the incident', t.includes(inc), t.slice(0, 250))
  await visit(incUrl.replace('/incidents/', '/admin/incidents/'), 'officer', 1280)
  await fillByLabel('Officer note', 'Private remark for officers only')
  await click('^Start review$'); await until(async () => /Under review/i.test(await text()) && !/Start review/.test(await text()))
  check('the officer can move the incident to under review', /Under review/i.test(await text()), (await text()).slice(0, 300))
  await visit(incUrl, 'asha')
  // Wait for this incident's data, never for the private remark to disappear.
  // A loaded page containing that remark must fail the original privacy predicate.
  const incidentLoaded = await until(async () => {
    const content = await text()
    return content.includes(inc) && /Under review/i.test(content) && /sealed box/i.test(content) && !/Loading…/.test(content)
  }, 8000)
  t = await text()
  if (!incidentLoaded || !(/Under review/i.test(t) && !/Private remark/.test(t))) {
    await captureFailure('incident_privacy', { incident: inc, incidentLoaded })
  }
  check('the reporter sees the status but not the officer private note', incidentLoaded && /Under review/i.test(t) && !/Private remark/.test(t), t.slice(0, 300))

  // ---- session ended on the server: 401 with a browser that still holds a session
  await visit('/', 'revoked')
  await until(async () => /\/login/.test(await p.eval('location.pathname')))
  t = await text()
  check('a session the server rejects returns the user to the login page', /\/login/.test(await p.eval('location.pathname')), await p.eval('location.pathname'))
  check('...with the one-line explanation', /Your session has ended/.test(t), t.slice(0, 200))
  check('...ended locally only (scope local), once', (await p.eval('window.__signOutOpts?.scope')) === 'local' && (await p.eval('window.__signOutCalls')) === 1, String(await p.eval('window.__signOutCalls')))
  await p.go(`${BASE}/login`); await sleep(800)
  check('the notice is shown once: a reload of the login page no longer shows it', !/Your session has ended/.test(await text()))

  // ---- 390px sweep of the main pages per role
  const sweep = [['asha', ['/', '/complaints', '/complaints/new', '/incidents', '/incidents/new', '/notifications', '/profile']], ['admin', ['/', '/admin/complaints', '/notifications', '/profile']], ['officer', ['/', '/admin/incidents']]]
  for (const [who, paths] of sweep) for (const path of paths) { await visit(path, who); const o = await overflow(); const e = errorsOf(); check(`${who} ${path}: loads at 390px without overflow or console errors`, o <= 1 && e.length === 0 && (await text()).length > 40, `overflow=${o} errors=${e.join(' | ')}`) }
  await visit('/complaints', 'asha'); await p.shot(dir + '/m3_complaints_390.png', false)
} catch (e) { await captureFailure('script_error', { error: e.message }); console.log('SCRIPT ERROR', e.message); check('script ran to the end', false, e.message) }
console.log(`\nRESULT ${results.filter((r) => r.ok).length}/${results.length}`)
if (p) await p.close()
await proc.stop()
process.exit(results.every((r) => r.ok) ? 0 : 1)
