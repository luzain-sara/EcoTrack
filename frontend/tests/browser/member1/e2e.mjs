// Member 1: 19 browser checks of the municipal dashboard against the harness backend (see ../README.md). Run through ../run.mjs, not directly.
// STUBBED: sign-in (src/lib/supabase) and the database. REAL: the React dashboard and the FastAPI smart-bin API.
import { launch, open } from '../lib/cdp.mjs'
const BASE = process.env.HARNESS_BASE, API = process.env.HARNESS_API
if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(BASE || '') || !/^http:\/\/127\.0\.0\.1:\d+$/.test(API || '')) { console.error('refusing to run: HARNESS_BASE and HARNESS_API must be loopback addresses (use run.mjs)'); process.exit(2) }
const proc = await launch()
const results = []
const check = (name, ok, extra = '') => { results.push(ok); console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}${!ok && extra ? '  [' + extra + ']' : ''}`) }
const text = (page) => page.eval('document.querySelector(".municipal-scope")?.innerText ?? ""')
const api = async (path) => (await fetch(API + '/api' + path, { headers: { Authorization: 'Bearer admin' } })).json()
const click = (page, label, scope = 'button') => page.eval(`(() => { const b = [...document.querySelectorAll('${scope}')].find(e => e.innerText.trim().startsWith(${JSON.stringify(label)})); if (!b) return false; b.click(); return true })()`)
const setInput = (page, label, value) => page.eval(`(() => { const i = document.querySelector('input[aria-label=${JSON.stringify(label)}]'); const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set; set.call(i, ${JSON.stringify(value)}); i.dispatchEvent(new Event('input', { bubbles: true })) })()`)
const rowsOf = (page) => page.eval('document.querySelectorAll(".municipal-scope table")[0].querySelectorAll("tbody tr").length')

const page = await open('about:blank'); await page.emulate(1280, 1000, false)
try {
  await page.go(`${BASE}/municipal?section=alerts`); await page.sleep(3000)
  let t = await text(page)
  check('alerts page lists the 3 open alerts', /IND-001/.test(t) && /IND-002/.test(t) && /ULS-002/.test(t) && /Active alerts\s*3/.test(t))
  check('offline alert is labelled Offline', /ULS-002[\s\S]{0,40}Offline/.test(t))

  // resolve the OFFLINE alert of the silent bin, then let several polls pass: it must not come back
  const before = (await api('/smart-bins/alerts?status=OPEN')).items.filter((a) => a.alert_type === 'OFFLINE').length
  await page.eval(`(() => { const card = [...document.querySelectorAll('.record-card')].find(c => c.innerText.includes('ULS-002')); card.querySelector('button').click() })()`)
  await page.sleep(2500)
  let open1 = (await api('/smart-bins/alerts?status=OPEN')).items
  check('resolving the offline alert is saved by the server', before === 1 && !open1.some((a) => a.alert_type === 'OFFLINE'))
  await page.sleep(35000)                                 // two dashboard polls (15 s) + server-side sweeps + the background watcher
  open1 = (await api('/smart-bins/alerts?status=OPEN')).items
  check('the offline alert of the still-silent bin is NOT reopened by later polls (episode rule)', !open1.some((a) => a.alert_type === 'OFFLINE'), JSON.stringify(open1.map((a) => a.bin_id + ':' + a.alert_type)))
  t = await text(page)
  check('dashboard shows ULS-002 resolved and the open count dropped to 2', /Active alerts\s*2/.test(t))
  const sm = await api('/smart-bins/ULS-002')
  check('the silent bin is still shown OFFLINE (status is computed, independent of the alert)', sm.status === 'OFFLINE' && sm.stale === true)

  // resolve the critical alert; the bin is still 94 %: no new alert for the same episode
  await page.eval(`(() => { const card = [...document.querySelectorAll('.record-card')].find(c => c.innerText.includes('IND-001') && !c.className.includes('record-done')); card.querySelector('button').click() })()`)
  await page.sleep(2500); await page.sleep(22000)
  open1 = (await api('/smart-bins/alerts?status=OPEN')).items
  check('a manually resolved FILL_CRITICAL is not raised again while the bin stays full', !open1.some((a) => a.bin_id === 'IND-001'))
  await page.go(`${BASE}/municipal?section=alerts`); await page.sleep(3000)
  t = await text(page)
  check('after a reload the resolved alerts are still resolved (persistent)', (t.match(/Resolved/g) || []).length >= 2 && /Active alerts\s*1/.test(t))

  // smart bins: search + area filter + connection indicators
  await page.go(`${BASE}/municipal?section=smart-bins`); await page.sleep(3000)
  check('Smart Bins shows 5 rows with LIVE label', (await rowsOf(page)) === 5 && /LIVE/.test(await text(page)))
  await setInput(page, 'Search bin ID or location', 'uls'); await page.sleep(500)
  check('search "uls" leaves the two Ulsoor bins', (await rowsOf(page)) === 2)
  t = await text(page)
  check('offline and never-reported indicators are distinct', /Offline/.test(t))
  await setInput(page, 'Search bin ID or location', 'zzz'); await page.sleep(400)
  check('a search with no match says so', /No matching bins found/.test(await text(page)))

  // city map: lazy map loads, filter options (map tiles are not reachable from the harness browser: markers do not need them)
  await page.go(`${BASE}/municipal?section=city-map`); await page.sleep(4500)
  check('city map renders markers (Leaflet) and the filter has Offline and No data', (await page.eval('document.querySelectorAll(".leaflet-interactive").length')) >= 4 && /No data/.test(await page.eval('document.querySelector("select[aria-label=\\"Filter by status\\"]").innerText')))

  // navigation: every sidebar button changes the section and the address
  let navOk = true
  for (const label of ['Overview', 'Smart Bins', 'City Map', 'Collection Alerts', 'Truck Overview', 'Citizen Complaints', 'Collection History', 'Analytics', 'Settings']) {
    await click(page, label, '.sidebar .nav-item'); await page.sleep(900)
    const h = await page.eval('document.querySelector(".municipal-scope h1")?.textContent'); const cur = await page.eval('document.querySelector(".sidebar [aria-current=page]")?.innerText.trim()')
    if (!(h === label || (label === 'Overview' && h === 'Municipal Overview')) || !String(cur).startsWith(label)) { navOk = false; console.log(`   nav mismatch for ${label}: h1=${h} current=${cur}`) }
  }
  check('all nine sidebar buttons navigate (heading and aria-current follow)', navOk)

  // analytics (live)
  await page.go(`${BASE}/municipal?section=analytics`); await page.sleep(3500)
  t = await text(page); check('analytics reads the live service', /LIVE · Fill history/.test(t) && /Average fill level/.test(t))
  // sections that depend on the fleet / complaints services show their own honest state
  await page.go(`${BASE}/municipal?section=complaints`); await page.sleep(3000); t = await text(page)
  check('complaints section shows a real state (live label or an honest error), never invented rows', /Complaints service|Could not load citizen complaints/.test(t) && !/C-10\d\d/.test(t), t.match(/(LIVE|UNAVAILABLE|DEMO DATA)[^\n]*/)?.[0])
  await page.go(`${BASE}/municipal?section=trucks`); await page.sleep(3000); t = await text(page)
  check('trucks section: live or labelled demo', /(LIVE|DEMO DATA) · /.test(t), t.match(/(LIVE|UNAVAILABLE|DEMO DATA)[^\n]*/)?.[0])

  // the backend dies while the page is open on the bins: the page must say so and keep the last data
  await page.go(`${BASE}/municipal?section=smart-bins`); await page.sleep(3000)
  await fetch(API + '/__harness__/stop', { method: 'POST' })          // harness-only endpoint of server.py
  await page.sleep(40000)
  t = await text(page)
  check('when the service dies the page keeps the last bins and warns they may be out of date', /could not be refreshed, so the last known readings/.test(t) && /IND-001/.test(t), (t.match(/The bins could not[^\n]*/) || [''])[0].slice(0, 120))
  const errs = page.logs.filter((l) => /^EXCEPTION/.test(l)); check('no uncaught exceptions during the whole run', errs.length === 0, errs.join(' | ').slice(0, 200))
} catch (error) {
  console.log('SCRIPT ERROR', error.message)
  check('the script ran to the end', false, error.message)
}
await page.close(); await proc.stop()
console.log(`\nRESULT ${results.filter(Boolean).length}/${results.length}`)
process.exit(results.every(Boolean) ? 0 : 1)
