// Municipal dashboard (Member 1, Vaishnavi: feature/municipal-dashboard 7d78353), mounted by Member 3 at
// /municipal (admin only, lazy-loaded). Her pages and markup are kept. The integration changes are:
//  - her App.css and inline <style> moved into municipal.css, scoped under .municipal-scope
//  - the Leaflet map moved to MunicipalBinMap.jsx, loaded only when City Map is opened
//  - Citizen Complaints, Truck Overview, Collection History and two Analytics rows read the real APIs
//    (mapping in src/lib/municipal.js)
//  - Member 1's backend is connected (src/lib/smartBins.js): Smart Bins, City Map, Collection Alerts (persistent resolve),
//    the Overview bin figures and the Analytics section read /api/smart-bins. If that service cannot be reached the page
//    falls back to her demonstration bins, labelled as such, and never mixes the two
//  - Smart Bins also shows the bins' collection requests to the fleet service (weight and fill against the collection threshold,
//    request id, truck, progress, failures, retry, cancel). A fleet officer still approves every truck; nothing here approves one
//  - one source label per section (LIVE / DEMO DATA) instead of a single "demo" banner
import { lazy, Suspense, useMemo, useState } from 'react'
import {
  Activity, AlertTriangle, ArrowUpRight, Bell, Building2,
  CalendarDays, CheckCircle2, ChevronDown, Clock3, Gauge,
  LayoutDashboard, Leaf, MapPin, Menu, Search, Settings,
  ShieldCheck, Truck, Trash2, Wifi, WifiOff, X, Recycle,
  ClipboardList, TrendingUp, Users, Check, CircleAlert,
  MapPinned, Route, PackageCheck, Save, UserRound
} from 'lucide-react'
import {
  Area, AreaChart, Bar, BarChart, CartesianGrid, Legend,
  ResponsiveContainer, Tooltip, XAxis, YAxis
} from 'recharts'
import './municipal.css'
import { Link, useSearchParams } from 'react-router-dom'
import { Spinner } from '../../components/ui'
import { useAuth } from '../../context/auth'
import { useLoad } from '../../hooks/useLoad'
import { usePolledSnapshot } from '../../lib/fleetPoll'
import { errorMessage } from '../../lib/api'
import {
  BIN_POLL_MS, PERIODS, alertRows, areaCounts, availabilityPct, binRows, binStats, cancelCollection, collectionByBin, collectionRows, collectionStats,
  dailySeries, loadCollections, loadSmartBins, measuredQuantity, monitoredKg, rearmCollection, requestCollection, resolveAlert, retryCollection,
} from '../../lib/smartBins'
import {
  COMPLAINT_LIMIT, COMPLAINTS_URL, FLEET_POLL_MS, complaintRows, complaintStats, historyRows, historyStats,
  loadMunicipalFleet, truckRows, truckStats,
} from '../../lib/municipal'

// Leaflet needs a browser: keep it out of the main bundle and out of server-side rendering
const BinMap = lazy(() => import('./MunicipalBinMap'))

// DEMONSTRATION DATA — shown only while the smart bin service cannot be reached (labelled DEMO DATA).
const bins = [
  { id: 'IND-001', area: 'Indiranagar', location: '100 Feet Road', weight: 42, capacity: 60, fill: 68, status: 'Normal', online: true, time: '2 min ago', lat: 12.9719, lng: 77.6412 },
  { id: 'IND-002', area: 'Indiranagar', location: 'CMH Road', weight: 54, capacity: 60, fill: 91, status: 'Critical', online: true, time: '1 min ago', lat: 12.9784, lng: 77.6408 },
  { id: 'ULS-001', area: 'Ulsoor', location: 'Halasuru Metro Road', weight: 43, capacity: 60, fill: 76, status: 'Warning', online: true, time: '4 min ago', lat: 12.9816, lng: 77.6194 },
  { id: 'DML-001', area: 'Domlur', location: 'Domlur Flyover', weight: 19, capacity: 60, fill: 32, status: 'Normal', online: true, time: '3 min ago', lat: 12.9609, lng: 77.6387 },
  { id: 'ULS-002', area: 'Ulsoor', location: 'Cambridge Road', weight: 56, capacity: 60, fill: 96, status: 'Critical', online: false, time: '38 min ago', lat: 12.9742, lng: 77.6168 }
]

const trendData = [
  { day: 'Mon', waste: 420, collected: 360 }, { day: 'Tue', waste: 510, collected: 450 },
  { day: 'Wed', waste: 460, collected: 410 }, { day: 'Thu', waste: 620, collected: 540 },
  { day: 'Fri', waste: 550, collected: 490 }, { day: 'Sat', waste: 700, collected: 610 },
  { day: 'Sun', waste: 590, collected: 520 }
]
const areaData = [ { area: 'Indiranagar', bins: 42 }, { area: 'Ulsoor', bins: 35 }, { area: 'Domlur', bins: 28 } ]
const initialTrucks = [
  { id: 'TRK-01', driver: 'Ravi Kumar', phone: '90000 10001', area: 'Indiranagar', route: 'IND-01 → IND-05', status: 'On Route', load: 72 },
  { id: 'TRK-02', driver: 'Manoj S', phone: '90000 10002', area: 'Ulsoor', route: 'ULS-01 → ULS-04', status: 'Available', load: 18 },
  { id: 'TRK-03', driver: 'Suresh R', phone: '90000 10003', area: 'Domlur', route: 'DML-01 → DML-06', status: 'Maintenance', load: 0 },
  { id: 'TRK-04', driver: 'Arun P', phone: '90000 10004', area: 'Indiranagar', route: 'IND-06 → IND-09', status: 'On Route', load: 54 }
]
// Fallback rows for Truck Overview when the fleet service cannot be reached (same shape as truckRows())
const demoTruckRows = initialTrucks.map(t => ({ key: t.id, id: t.id, sub: '', driver: t.driver, area: t.area, route: t.route, load: t.load, loadText: `${t.load}%`, gps: '—', status: t.status }))
const historyData = [
  { id: 'COL-501', date: '20 Dec 2026', bin: 'IND-002', area: 'Indiranagar', truck: 'TRK-01', weight: '54 kg', result: 'Completed' },
  { id: 'COL-500', date: '20 Dec 2026', bin: 'ULS-001', area: 'Ulsoor', truck: 'TRK-02', weight: '43 kg', result: 'Completed' },
  { id: 'COL-499', date: '19 Dec 2026', bin: 'DML-001', area: 'Domlur', truck: 'TRK-03', weight: '19 kg', result: 'Completed' },
  { id: 'COL-498', date: '19 Dec 2026', bin: 'IND-001', area: 'Indiranagar', truck: 'TRK-04', weight: '42 kg', result: 'Completed' }
]
// The open section lives in the address (/municipal?section=trucks), so refresh, back and shared links work.
const SECTIONS = {
  overview: 'Overview', 'smart-bins': 'Smart Bins', 'city-map': 'City Map', alerts: 'Collection Alerts',
  trucks: 'Truck Overview', complaints: 'Citizen Complaints', history: 'Collection History',
  analytics: 'Analytics', settings: 'Settings',
}
const navigation = [
  { label: 'Overview', icon: LayoutDashboard }, { label: 'Smart Bins', icon: Trash2 },
  { label: 'City Map', icon: MapPin }, { label: 'Collection Alerts', icon: Bell },
  { label: 'Truck Overview', icon: Truck }, { label: 'Citizen Complaints', icon: Users },
  { label: 'Collection History', icon: ClipboardList }, { label: 'Analytics', icon: TrendingUp }
]

function StatCard({ title, value, note, icon: Icon, color = 'green', trend }) {
  return <div className="stat-card"><div className="stat-top"><span className={`stat-icon ${color}`}><Icon size={21} /></span>{trend && <span className="stat-trend"><ArrowUpRight size={14} />{trend}</span>}</div><p className="stat-label">{title}</p><h2>{value}</h2><p className="stat-note">{note}</p></div>
}
function StatusBadge({ status }) {
  const cls = status.toLowerCase().replaceAll(' ', '-')
  return <span className={`status-badge ${cls}`}>{status}</span>
}
function PagePanel({ title, subtitle, children, action }) {
  return <section className="panel bins-panel"><div className="panel-heading bins-heading"><div><h3>{title}</h3><p>{subtitle}</p></div>{action}</div>{children}</section>
}
function DataNote({ type = 'warn', children, onRetry }) {
  return <div className={`data-note ${type}`} role={type === 'error' ? 'alert' : 'status'}>{children}{onRetry && <> <button type="button" onClick={onRetry}>Try again</button></>}</div>
}
function SourceTag({ live }) { return <span className={`source-tag ${live ? 'live' : 'mock'}`}>{live ? 'LIVE' : 'DEMO'}</span> }
function SourceLabels({ items }) {
  return <div className="welcome-labels">{items.map(([text, kind]) => <div key={text} className={`source-label ${kind}`}><span />{{ live: 'LIVE', mock: 'DEMO DATA', down: 'UNAVAILABLE' }[kind]} · {text}</div>)}</div>
}
function EmptyRow({ columns, children = 'No records found.' }) { return <tr><td colSpan={columns} className="empty-state">{children}</td></tr> }
const pct = value => value == null ? null : `${value}%`
function utilisationNote(bin) {
  if (bin.weightPercent == null && bin.fillPercent == null) return null
  const parts = []
  if (bin.weightPercent != null) parts.push(`${pct(bin.weightPercent)} of capacity${bin.collectWeight != null ? ` · collects at ${bin.collectWeight}%` : ''}`)
  else if (bin.weightFresh === false && bin.capacityKnown) parts.push('weight reading is stale')
  return parts.length ? parts.join(' · ') : null
}
function BinTable({ data, collections }) {
  const connection = bin => bin.online ? ['online', 'Online'] : bin.hasData === false ? ['offline', 'Never reported'] : ['offline', 'Offline']
  const fillClass = bin => bin.stale ? 'fill-stale' : bin.status === 'Critical' ? 'fill-critical' : bin.status === 'Warning' ? 'fill-warning' : bin.fill >= 85 ? 'fill-critical' : bin.fill >= 70 && bin.status === undefined ? 'fill-warning' : ''
  return <div className="table-wrap"><table aria-label="Smart bins"><thead><tr><th>BIN ID</th><th>AREA / LOCATION</th><th>WEIGHT</th><th>FILL LEVEL</th><th>STATUS</th><th>CONNECTION</th><th>LAST UPDATE</th>{collections && <th>COLLECTION</th>}</tr></thead><tbody>{data.map(bin => { const [state, text] = connection(bin); return <tr key={bin.id}><td><strong className="bin-id">{bin.id}</strong></td><td><strong>{bin.area}</strong><span className="location-sub">{bin.location}</span></td><td>{bin.weight == null ? '—' : bin.weight}{bin.capacity != null ? ` / ${bin.capacity}` : ''} kg{bin.weightAlarm && <span className="location-sub">near the load cell rating</span>}{collections && utilisationNote(bin) && <span className="location-sub">{utilisationNote(bin)}</span>}{collections && bin.signalsDisagree && <span className="location-sub">weight and fill disagree: check the sensors</span>}</td><td>{bin.fill == null ? '—' : <div className="fill-cell" title={bin.stale ? 'Last reading received; the sensor is not reporting now' : undefined}><div className="fill-track"><div className={`fill-progress ${fillClass(bin)}`} style={{ width: `${bin.fill}%` }} /></div><strong>{bin.fill}%</strong></div>}</td><td><StatusBadge status={bin.status} /></td><td><span className={`connection ${state}`}>{bin.online ? <Wifi size={14} /> : <WifiOff size={14} />}{text}</span></td><td className="last-update"><Clock3 size={13} />{bin.time}</td>{collections && <td>{collections[bin.id] ? <span className={`stage-chip ${collections[bin.id].tone}`}>{collections[bin.id].stageLabel}</span> : <span className="location-sub">No open request</span>}</td>}</tr> })}{data.length === 0 && <EmptyRow columns={collections ? 8 : 7}>No matching bins found.</EmptyRow>}</tbody></table></div>
}
function TableToolbar({ search, setSearch, placeholder = 'Search records...' }) {
  return <div className="table-toolbar"><div className="search-box"><Search size={17} /><input aria-label={placeholder.replace(/\.{3}$/, '')} value={search} onChange={e => setSearch(e.target.value)} placeholder={placeholder} /></div></div>
}

function OverviewPage({ f, rows, live, onViewBins, activeTrucks }) {
  const maxZone = Math.max(1, ...f.zones.map(z => z.bins))
  return <>
    <section className="stats-grid"><StatCard title="Total registered bins" value={f.total} note={f.totalNote} icon={Trash2} color="green" trend={live ? undefined : '+8.2%'} /><StatCard title="Normal bins" value={f.normal} note="Operating within safe limits" icon={CheckCircle2} color="blue" /><StatCard title="Warning level" value={f.warning} note="Approaching collection threshold" icon={AlertTriangle} color="orange" /><StatCard title="Critical / Overflowing" value={f.critical} note="Immediate collection attention" icon={Activity} color="red" /></section>
    <section className="secondary-stats"><div className="mini-stat"><span className="mini-icon purple"><WifiOff size={17} /></span><div><span>Offline bins</span><strong>{f.offline}</strong></div><small>{live ? 'Sensor silent or never reported' : 'Sensor disconnected'}</small></div><div className="mini-stat"><span className="mini-icon orange"><Bell size={17} /></span><div><span>Active alerts</span><strong>{f.alerts}</strong></div><small>Awaiting resolution</small></div><div className="mini-stat"><span className="mini-icon green"><Truck size={17} /></span><div><span>Active trucks</span><strong>{activeTrucks.value}</strong></div><small>{activeTrucks.note}</small></div><div className="mini-stat"><span className="mini-icon blue"><Gauge size={17} /></span><div><span>Waste monitored</span><strong>{f.weight} <small>kg</small></strong></div><small>{live ? 'Weight on the bins reporting now' : 'Illustrative total'}</small></div></section>
    <section className="dashboard-grid">{live ? <div className="panel trend-panel"><div className="panel-heading"><div><h3>Fill level by bin</h3><p>Latest reading of each registered bin</p></div></div><div className="chart-area">{rows.filter(b => b.fill != null).length === 0 ? <p className="empty-state">{rows.length === 0 ? 'No bins are registered yet.' : 'No bin has reported a fill level yet.'}</p> : <ResponsiveContainer width="100%" height="100%"><BarChart data={rows.filter(b => b.fill != null).map(b => ({ bin: b.id, fill: b.fill }))} margin={{ top: 12, right: 8, left: -18, bottom: 0 }}><CartesianGrid stroke="#edf1ed" strokeDasharray="4 4" vertical={false} /><XAxis dataKey="bin" axisLine={false} tickLine={false} /><YAxis domain={[0, 100]} axisLine={false} tickLine={false} /><Tooltip /><Bar dataKey="fill" name="Fill level (%)" fill="#269b69" radius={[5, 5, 0, 0]} /></BarChart></ResponsiveContainer>}</div></div> : <div className="panel trend-panel"><div className="panel-heading"><div><h3>Waste collection trends</h3><p>Daily waste generated vs collected</p></div><span className="period-pill">Last 7 days <ChevronDown size={14} /></span></div><div className="chart-legend"><span className="legend-generated" />Generated<span className="legend-collected" />Collected</div><div className="chart-area"><ResponsiveContainer width="100%" height="100%"><AreaChart data={trendData} margin={{ top: 12, right: 8, left: -18, bottom: 0 }}><defs><linearGradient id="generatedFill" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor="#269b69" stopOpacity={0.2} /><stop offset="100%" stopColor="#269b69" stopOpacity={0} /></linearGradient><linearGradient id="collectedFill" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor="#5a91d4" stopOpacity={0.16} /><stop offset="100%" stopColor="#5a91d4" stopOpacity={0} /></linearGradient></defs><CartesianGrid stroke="#edf1ed" strokeDasharray="4 4" vertical={false} /><XAxis dataKey="day" axisLine={false} tickLine={false} /><YAxis axisLine={false} tickLine={false} /><Tooltip /><Area type="monotone" dataKey="waste" name="Generated" stroke="#269b69" strokeWidth={2.5} fill="url(#generatedFill)" /><Area type="monotone" dataKey="collected" name="Collected" stroke="#5a91d4" strokeWidth={2.5} fill="url(#collectedFill)" /></AreaChart></ResponsiveContainer></div></div>}
    <div className="panel zone-panel"><div className="panel-heading"><div><h3>Zone distribution</h3><p>Registered bins by area</p></div><MapPin size={19} className="heading-icon" /></div><div className="zone-list">{f.zones.map((item, index) => <div className="zone-row" key={item.area}><div className="zone-name"><span className={`zone-dot zone-${index % 3}`} /><strong>{item.area}</strong><span>{item.bins} {item.bins === 1 ? 'bin' : 'bins'}</span></div><div className="zone-track"><div className={`zone-progress progress-${index % 3}`} style={{ width: `${item.bins / maxZone * 100}%` }} /></div></div>)}</div><div className="zone-footer"><span>{live ? 'Registered coverage' : 'Demonstration coverage'}</span><strong>{f.zones.length} {f.zones.length === 1 ? 'zone' : 'zones'}</strong></div></div></section>
    <PagePanel title="Smart bin monitoring" subtitle={live ? 'Latest readings sent by the bin sensors' : 'Latest available simulated sensor readings'} action={<button className="view-all" onClick={onViewBins}>View all bins <ArrowUpRight size={15} /></button>}><BinTable data={rows.slice(0, 5)} /><div className="table-footer">{live ? `Showing ${Math.min(5, rows.length)} of ${rows.length} registered bins` : 'Showing 5 of 105 illustrative bins'}<span>{live ? 'Live from the smart bin service, refreshed every 15 seconds' : 'Sensor data is simulated for demonstration'}</span></div></PagePanel>
  </>
}
function CollectionPanel({ snapshot, refreshAll, binIds }) {
  const [busy, setBusy] = useState(null)
  const [failure, setFailure] = useState('')
  const [cancelling, setCancelling] = useState(null)
  const [reason, setReason] = useState('')
  const [bin, setBin] = useState('')
  const [rearming, setRearming] = useState(null)
  const [confirmed, setConfirmed] = useState(false)
  const [entering, setEntering] = useState(null)                          // the row whose measured quantity is being typed
  const [typed, setTyped] = useState({ quantity: '', confirmed: false, note: '' })
  const [formEntry, setFormEntry] = useState({ quantity: '', confirmed: false, note: '' })
  const data = snapshot.collections
  const rows = collectionRows(data?.items)
  const stats = collectionStats(rows)
  const integration = data?.integration
  const act = async (key, work) => {
    setBusy(key); setFailure('')
    try { await work(); setCancelling(null); setReason(''); setRearming(null); setConfirmed(false); setEntering(null); setTyped({ quantity: '', confirmed: false, note: '' }) } catch (error) { setFailure(errorMessage(error)) } finally { setBusy(null) }
    refreshAll()
  }
  const submitRequest = event => {
    event.preventDefault()
    if (!bin) { setFailure('Choose a bin first.'); return }
    const entry = formEntry.quantity.trim() === '' ? null : formEntry
    act('new', async () => { await requestCollection(bin, entry); setBin(''); setFormEntry({ quantity: '', confirmed: false, note: '' }) })
  }
  return <PagePanel title="Collection requests" subtitle="Requests the bins send to the fleet service. A fleet officer approves every truck; nothing here approves one">
    {snapshot.errors?.collections && <DataNote type={data ? 'warn' : 'error'} onRetry={snapshot.refresh}>{data ? 'Collection requests could not be refreshed, so the last known data is shown and may be out of date.' : 'Collection requests could not be loaded.'} ({snapshot.errors.collections})</DataNote>}
    {integration && !integration.enabled && <DataNote type="info">The dispatch integration is switched off (no fleet address is configured), so requests wait here and nothing is sent to the fleet service.</DataNote>}
    {integration?.enabled && !integration.key_configured && <DataNote type="warn">The fleet integration key is not configured on the server, so requests wait here and are not sent.</DataNote>}
    {failure && <DataNote type="error">{failure}</DataNote>}
    <section className="collection-stats" aria-label="Collection request summary"><div><span>Open requests</span><strong>{stats.open}</strong></div><div><span>Waiting for a truck</span><strong>{stats.waitingForTruck}</strong></div><div><span>Truck on its way</span><strong>{stats.enRoute}</strong></div><div><span>Needs attention</span><strong>{stats.needsAttention}</strong></div><div><span>Awaiting re-arm</span><strong>{stats.awaitingRearm}</strong></div><div><span>Held for earlier follow-up</span><strong>{stats.blocked}</strong></div></section>
    <div className="table-wrap"><table aria-label="Collection requests"><thead><tr><th>BIN</th><th>QUANTITY</th><th>PROGRESS</th><th>FLEET REQUEST</th><th>TRUCK</th><th>DETAILS</th><th>ACTIONS</th></tr></thead><tbody>
      {rows.map(r => <tr key={r.key}>
        <td><strong className="bin-id">{r.binId}</strong><span className="location-sub">{r.cycleKey}</span></td>
        <td className="collection-quantity">{r.kg == null ? <>no weight yet<span className="location-sub">nothing is sent without a measured weight</span></> : r.kgSource === 'OFFICIAL' ? <>{r.kg} kg<span className="location-sub">measured and entered by an official{r.enteredAt ? ` · ${new Date(r.enteredAt).toLocaleString()}` : ''}{r.enteredNote ? ` · ${r.enteredNote}` : ''}</span></> : <>{r.kg} kg<span className="location-sub">measured net weight (sensor)</span></>}</td>
        <td><span className={`stage-chip ${r.tone}`}>{r.stageLabel}</span>{r.waiting && <span className="location-sub">waiting for a truck</span>}</td>
        <td>{r.fleetId || '—'}</td>
        <td>{r.truck || '—'}{r.assignment && <span className="location-sub">{r.assignment.toLowerCase().replaceAll('_', ' ')}</span>}{r.reassignments > 0 && <span className="location-sub">reassigned {r.reassignments}×</span>}</td>
        <td className="collection-details">{r.message}{r.stillFull && <strong className="still-full">Collected, but the bin still reports full: check the bin.</strong>}{r.rearmHeld && <span className="location-sub">{r.leftovers ? `fleet follow-up requests: ${r.leftovers.open} open, ${r.leftovers.cancelled} cancelled` : 'the fleet did not report follow-up counts'}; the bin raises no new automatic request until an official confirms{r.leftovers && r.leftovers.open > 0 ? ' (refused while any is open)' : ''}</span>}{r.disagree && <span className="location-sub">weight and fill disagree</span>}{r.error && r.errorCode && <span className="location-sub">{r.errorCode}</span>}{r.attempts > 0 && r.maxAttempts != null && r.state === 'PENDING_SEND' && <span className="location-sub">attempt {r.attempts} of {r.maxAttempts}</span>}{r.uncertain && <span className="location-sub">the last send may have reached the fleet: it is checked before sending again</span>}{r.blocked && <span className="location-sub">{r.openFollowUps != null ? `${r.openFollowUps} open follow-up request(s); ` : ''}held {r.blockedChecks} {r.blockedChecks === 1 ? 'time' : 'times'}{r.blockedSince ? ` since ${new Date(r.blockedSince).toLocaleString()}` : ''}; the same request is checked again{r.nextCheck ? ` at ${new Date(r.nextCheck).toLocaleTimeString()}` : ' automatically'} and sent when the earlier work closes</span>}</td>
        <td>{entering === r.key
          ? <div className="collection-actions"><label>Measured quantity (kg)<input type="number" inputMode="decimal" min="0.01" max="2000" step="0.01" aria-label={`Measured quantity for ${r.binId}`} value={typed.quantity} onChange={e => setTyped({ ...typed, quantity: e.target.value })} /></label><label className="rearm-confirm"><input type="checkbox" checked={typed.confirmed} onChange={e => setTyped({ ...typed, confirmed: e.target.checked })} />I measured this quantity (it is not an estimate)</label><input aria-label={`Note for ${r.binId}`} maxLength={200} value={typed.note} onChange={e => setTyped({ ...typed, note: e.target.value })} placeholder="How it was measured (optional)" /><button className="action-button" disabled={busy === r.key || measuredQuantity(typed.quantity) == null || !typed.confirmed} onClick={() => act(r.key, () => requestCollection(r.binId, typed))}>{busy === r.key ? 'Working…' : 'Send measured quantity'}</button><button type="button" className="link-button" onClick={() => setEntering(null)}>Keep waiting</button></div>
          : rearming === r.key
          ? <div className="collection-actions"><label className="rearm-confirm"><input type="checkbox" checked={confirmed} onChange={e => setConfirmed(e.target.checked)} />I checked the fleet dashboard: no leftover or driver-assistance work remains for {r.binId}</label><button className="action-button" disabled={busy === r.key || !confirmed || !r.canConfirmRearm} onClick={() => act(r.key, () => rearmCollection(r.binId))}>{busy === r.key ? 'Working…' : 'Re-arm bin'}</button>{!r.canConfirmRearm && <span className="location-sub">the bin must first read below its re-arm level</span>}<button type="button" className="link-button" onClick={() => { setRearming(null); setConfirmed(false) }}>Keep waiting</button></div>
          : cancelling === r.key
          ? <div className="collection-actions"><input aria-label={`Reason to cancel ${r.binId}`} value={reason} maxLength={200} onChange={e => setReason(e.target.value)} placeholder="Reason" /><button className="action-button" disabled={busy === r.key || !reason.trim()} onClick={() => act(r.key, () => cancelCollection(r.binId, reason.trim()))}>Confirm cancel</button><button type="button" className="link-button" onClick={() => setCancelling(null)}>Keep</button></div>
          : <div className="collection-actions">{r.canRetry && integration?.enabled !== false && <button className="action-button" disabled={busy === r.key} onClick={() => act(r.key, () => retryCollection(r.binId))}>{busy === r.key ? 'Working…' : 'Retry now'}</button>}{r.canCancel && <button className="link-button" onClick={() => { setCancelling(r.key); setReason('') }}>Cancel request</button>}{r.canEnterQuantity && <button className="action-button" onClick={() => { setEntering(r.key); setTyped({ quantity: '', confirmed: false, note: '' }) }}>Enter measured quantity</button>}{r.rearmHeld && <button className="action-button" onClick={() => { setRearming(r.key); setConfirmed(false) }}>Confirm and re-arm</button>}{(!r.canRetry || integration?.enabled === false) && !r.canCancel && !r.rearmHeld && !r.canEnterQuantity && '—'}</div>}</td>
      </tr>)}
      {rows.length === 0 && <EmptyRow columns={7}>{data ? 'No open collection requests. A request is created when a bin reaches its collection threshold.' : 'No collection data.'}</EmptyRow>}
    </tbody></table></div>
    <form className="collection-form" onSubmit={submitRequest}><strong>Request a collection</strong><label>Bin<select value={bin} onChange={e => setBin(e.target.value)}><option value="">Choose a bin</option>{binIds.map(id => <option key={id} value={id}>{id}</option>)}</select></label><button className="action-button" disabled={busy === 'new'}>{busy === 'new' ? 'Sending…' : 'Request collection'}</button><details className="collection-entry"><summary>The bin has no valid weight reading?</summary><label>Measured quantity (kg)<input type="number" inputMode="decimal" min="0.01" max="2000" step="0.01" aria-label="Measured quantity" value={formEntry.quantity} onChange={e => setFormEntry({ ...formEntry, quantity: e.target.value })} /></label><label className="rearm-confirm"><input type="checkbox" checked={formEntry.confirmed} onChange={e => setFormEntry({ ...formEntry, confirmed: e.target.checked })} />I measured this quantity (it is not an estimate)</label><input aria-label="How it was measured" maxLength={200} value={formEntry.note} onChange={e => setFormEntry({ ...formEntry, note: e.target.value })} placeholder="How it was measured (optional)" /></details><small>The request carries the bin's latest measured net waste weight. Only when the bin has no valid weight reading can an official enter a quantity they measured (0.01 to 2000 kg); it is recorded with who entered it and when. Nothing is filled in automatically.</small></form>
    <div className="table-footer">Showing {rows.length} open {rows.length === 1 ? 'request' : 'requests'}<span>Live from the smart bin service, refreshed every 15 seconds</span></div>
  </PagePanel>
}
function SmartBinsPage({ filteredBins, allRows, live, search, setSearch, area, setArea, collections, refreshAll }) {
  const stats = live ? (s => ({ ...s, offline: s.offline + s.noData }))(binStats(filteredBins)) : { normal: filteredBins.filter(b => b.status === 'Normal').length, warning: filteredBins.filter(b => b.status === 'Warning').length, critical: filteredBins.filter(b => b.status === 'Critical').length, offline: filteredBins.filter(b => !b.online).length }
  const areas = live ? [...new Set(allRows.map(b => b.area))].sort() : ['Indiranagar', 'Ulsoor', 'Domlur']
  return <><section className="stats-grid"><StatCard title={live ? 'Registered bins' : 'Total sample bins'} value={filteredBins.length} note="Bins matching your filters" icon={Trash2} /><StatCard title="Normal bins" value={stats.normal} note="Operating safely" icon={CheckCircle2} color="blue" /><StatCard title="Warning bins" value={stats.warning} note="Collection approaching" icon={AlertTriangle} color="orange" /><StatCard title="Critical bins" value={stats.critical} note="Immediate collection required" icon={Activity} color="red" /></section><section className="secondary-stats"><div className="mini-stat"><span className="mini-icon purple"><WifiOff size={17} /></span><div><span>Offline bins</span><strong>{stats.offline}</strong></div><small>{live ? 'Sensor silent (last reading greyed) or never reported' : 'Sensor disconnected'}</small></div></section><PagePanel title="Smart Bin Monitoring" subtitle="Individual bin conditions across Bengaluru"><div className="table-toolbar"><div className="search-box"><Search size={17} /><input aria-label="Search bin ID or location" placeholder="Search bin ID or location..." value={search} onChange={e => setSearch(e.target.value)} /></div><select aria-label="Filter by area" value={area} onChange={e => setArea(e.target.value)}><option>All areas</option>{areas.map(a => <option key={a}>{a}</option>)}</select></div><BinTable data={filteredBins} collections={live ? collectionByBin(collectionRows(collections?.collections?.items)) : undefined} />{live && allRows.length === 0 && <p className="empty-state">No bins are registered yet. An official registers one with POST /api/smart-bins and issues its device key; see docs/SMART_BIN_BACKEND.md.</p>}<div className="table-footer">{live ? `Showing ${filteredBins.length} of ${allRows.length} registered bins` : `Showing ${filteredBins.length} of 5 sample bins`}<span>{live ? 'Live from the smart bin service' : 'Simulated sensor data'}</span></div></PagePanel>{live && <CollectionPanel snapshot={collections} refreshAll={refreshAll} binIds={allRows.map(b => b.id)} />}</>
}
function CityMapPage({ rows, live, f }) {
  const [filter, setFilter] = useState('All')
  const visible = rows.filter(b => filter === 'All' || b.status === filter)
  const attention = f.warning + f.critical
  return <><section className="stats-grid"><StatCard title="Mapped bins" value={f.total} note={live ? 'Registered bins' : 'Across Bengaluru demo zones'} icon={MapPinned} /><StatCard title="Normal locations" value={f.normal} note="No collection action needed" icon={CheckCircle2} color="blue" /><StatCard title="Need attention" value={attention} note="Warning and critical bins" icon={AlertTriangle} color="orange" /><StatCard title="Offline sensors" value={f.offline} note="Connection unavailable" icon={WifiOff} color="red" /></section><PagePanel title="Bengaluru Smart Bin Locations" subtitle={live ? 'Interactive map · Registered bin locations' : 'Interactive map · Demonstration locations'}><div className="table-toolbar"><span className="map-hint">Select a marker to view bin details.</span><select aria-label="Filter by status" value={filter} onChange={e => setFilter(e.target.value)}><option>All</option><option>Normal</option><option>Warning</option><option>Critical</option>{live && <><option>Offline</option><option>No data</option></>}</select></div><div className="eco-map" style={{ height: 480, width: '100%', borderRadius: 12, overflow: 'hidden' }}><Suspense fallback={<Spinner text="Loading map…" />}><BinMap bins={visible} /></Suspense></div><div className="map-legend"><span><i className="legend-dot normal-dot" />Normal</span><span><i className="legend-dot warning-dot" />Warning</span><span><i className="legend-dot critical-dot" />Critical</span>{live && <span><i className="legend-dot offline-dot" />Offline / no data</span>}</div></PagePanel></>
}
function AlertsPage({ smart, live }) {
  const [demo, setDemo] = useState([{ id: 'ALT-201', bin: 'IND-002', area: 'Indiranagar · CMH Road', level: 'Critical', fill: 91, time: '1 min ago', resolved: false }, { id: 'ALT-202', bin: 'ULS-001', area: 'Ulsoor · Halasuru Metro Road', level: 'Warning', fill: 76, time: '4 min ago', resolved: false }, { id: 'ALT-203', bin: 'ULS-002', area: 'Ulsoor · Cambridge Road', level: 'Critical', fill: 96, time: '38 min ago', resolved: false }, { id: 'ALT-204', bin: 'DML-001', area: 'Domlur Flyover', level: 'Offline', fill: 32, time: '12 min ago', resolved: false }])
  const [busy, setBusy] = useState(null)
  const [failure, setFailure] = useState('')
  const alerts = live ? [...alertRows(smart.alerts?.items || []), ...alertRows(smart.resolved?.items || [])] : demo
  const resolvedCount = live ? (smart.resolved?.total ?? 0) : demo.filter(a => a.resolved).length
  const resolve = async id => {
    if (!live) { setDemo(old => old.map(a => a.id === id ? { ...a, resolved: true } : a)); return }
    setBusy(id); setFailure('')
    try { await resolveAlert(id); await smart.refresh() } catch (error) { setFailure(errorMessage(error)) } finally { setBusy(null) }
  }
  const active = alerts.filter(a => !a.resolved)
  const listUnknown = live && !smart.alerts                         // the open-alert list never loaded: 'no alerts' would be a guess
  return <>{failure && <DataNote type="error">The alert was not resolved: {failure}</DataNote>}{live && smart.errors?.alerts && <DataNote type={smart.alerts ? 'warn' : 'error'} onRetry={smart.refresh}>{smart.alerts ? 'The alert list could not be refreshed, so the last known alerts are shown and may be out of date.' : 'The alert list could not be loaded, so nothing can be said about open alerts here.'} ({smart.errors.alerts})</DataNote>}{live && smart.errors?.resolved && smart.alerts && <DataNote type="warn">The recently resolved alerts could not be loaded. ({smart.errors.resolved})</DataNote>}<section className="stats-grid"><StatCard title="Active alerts" value={listUnknown ? '—' : active.length} note="Awaiting action" icon={Bell} color="orange" /><StatCard title="Critical alerts" value={active.filter(a => a.level === 'Critical').length} note="Immediate collection" icon={AlertTriangle} color="red" /><StatCard title="Warning alerts" value={active.filter(a => a.level === 'Warning').length} note="Approaching capacity" icon={Activity} color="orange" /><StatCard title={live ? 'Recently resolved' : 'Resolved alerts'} value={resolvedCount} note={live ? 'Latest resolved, kept on record' : 'Marked resolved in this session'} icon={CheckCircle2} color="blue" /></section><PagePanel title="Collection Alerts" subtitle="Monitor and resolve bin conditions requiring attention"><div className="record-list">{alerts.map(a => <article className={`record-card ${a.resolved ? 'record-done' : ''}`} key={a.id}><div className="record-icon"><AlertTriangle size={20} /></div><div className="record-main"><div className="record-title"><strong>{live ? a.bin : `${a.id} · ${a.bin}`}</strong><StatusBadge status={a.resolved ? 'Resolved' : a.level} /></div><p>{a.area}</p><small>{live ? a.message : `Fill level: ${a.fill}% · Detected ${a.time}`}{live && ` · Opened ${a.time}`}</small></div><button className="action-button" disabled={a.resolved || busy === a.id} onClick={() => resolve(a.id)}>{a.resolved ? <><Check size={15} /> Resolved</> : <><CheckCircle2 size={15} /> {busy === a.id ? 'Resolving…' : 'Resolve alert'}</>}</button></article>)}{alerts.length === 0 && !listUnknown && <p className="empty-state">{live ? 'No open alerts. Bins are within their limits.' : 'No alerts.'}</p>}</div></PagePanel></>
}
function TruckPage({ fleet }) {
  const [search, setSearch] = useState('')
  const live = Boolean(fleet.trucks)
  if (!live && fleet.loading) return <Spinner text="Loading trucks…" />
  const rows = live ? truckRows(fleet.trucks) : demoTruckRows
  const stats = live ? truckStats(fleet.trucks) : { total: 18, onRoute: 12, available: 4, maintenance: 2 }
  const filtered = rows.filter(t => `${t.id} ${t.sub} ${t.driver} ${t.area}`.toLowerCase().includes(search.toLowerCase()))
  return <>
    {fleet.errors.trucks && <DataNote type={live ? 'warn' : 'error'} onRetry={fleet.refresh}>{live ? 'Trucks could not be refreshed, so the last known data is shown and may be out of date.' : 'The fleet service could not be reached, so demonstration trucks are shown instead.'} ({fleet.errors.trucks})</DataNote>}
    <section className="stats-grid"><StatCard title="Registered trucks" value={stats.total} note={live ? 'Fleet service' : 'Fleet in the demo system'} icon={Truck} /><StatCard title="Currently on route" value={stats.onRoute} note="Collecting waste" icon={Route} color="blue" /><StatCard title="Available" value={stats.available} note="Ready for assignment" icon={CheckCircle2} color="green" /><StatCard title="Maintenance" value={stats.maintenance} note="Not available for dispatch" icon={Settings} color="orange" /></section>
    <PagePanel title="Truck and Driver Details" subtitle="Vehicle availability, active jobs, load and GPS status" action={live && <Link className="review-link" to="/fleet">Open the fleet dashboard to dispatch <ArrowUpRight size={13} /></Link>}>
      <TableToolbar search={search} setSearch={setSearch} placeholder="Search truck, driver or area..." />
      <div className="table-wrap"><table aria-label="Trucks and drivers"><thead><tr><th>VEHICLE ID</th><th>DRIVER</th><th>ASSIGNED AREA</th><th>{live ? 'ACTIVE JOBS' : 'ROUTE'}</th><th>LOAD</th><th>GPS</th><th>STATUS</th></tr></thead><tbody>{filtered.map(t => <tr key={t.key}><td><strong className="bin-id">{t.id}</strong>{t.sub && <span className="location-sub">{t.sub}</span>}</td><td>{t.driver}</td><td>{t.area}</td><td>{t.route}</td><td><div className="fill-cell"><div className="fill-track"><div className={`fill-progress ${t.load >= 90 ? 'fill-critical' : t.load >= 75 ? 'fill-warning' : ''}`} style={{ width: `${Math.min(t.load, 100)}%` }} /></div><strong>{t.load}%</strong></div><span className="location-sub">{t.loadText}</span></td><td>{t.gps === '—' ? '—' : <StatusBadge status={t.gps} />}</td><td><StatusBadge status={t.status} /></td></tr>)}{!filtered.length && <EmptyRow columns={7}>{live && !rows.length ? 'No trucks are registered yet.' : 'No records found.'}</EmptyRow>}</tbody></table></div>
      <div className="table-footer">Showing {filtered.length} {live ? 'trucks' : 'demonstration vehicles'}<span>{live ? 'Live from the fleet service, refreshed every 15 seconds' : 'Driver and route data is illustrative'}</span></div>
    </PagePanel>
  </>
}
function ComplaintsPage({ state }) {
  const [search, setSearch] = useState('')
  if (state.loading) return <Spinner text="Loading complaints…" />
  if (state.error) return <DataNote type="error" onRetry={state.reload}>Could not load citizen complaints: {state.error}</DataNote>
  const { items, total } = state.data
  const stats = complaintStats(items, total)
  const rows = complaintRows(items)
  const filtered = rows.filter(c => `${c.id} ${c.citizen} ${c.category} ${c.location}`.toLowerCase().includes(search.toLowerCase()))
  const partial = stats.total > stats.loaded
  return <>
    {partial && <DataNote type="info">The cards and table cover the latest {COMPLAINT_LIMIT} of {stats.total} complaints. <Link className="review-link" to="/admin/complaints">Open Complaint review</Link> to see all of them.</DataNote>}
    <section className="stats-grid"><StatCard title="Total complaints" value={stats.total} note="Citizen submissions" icon={Users} /><StatCard title="Open" value={stats.open} note="Awaiting review or verification" icon={CircleAlert} color="red" /><StatCard title="In progress" value={stats.progress} note="Assigned or being collected" icon={Activity} color="orange" /><StatCard title="Resolved" value={stats.resolved} note="Completed cases" icon={CheckCircle2} color="blue" /></section>
    <PagePanel title="Citizen Complaints" subtitle="Review complaints; verifying, dispatching and resolving happen on each complaint's review page" action={<Link className="review-link" to="/admin/complaints">Complaint review <ArrowUpRight size={13} /></Link>}>
      <TableToolbar search={search} setSearch={setSearch} placeholder="Search complaint, citizen or location..." />
      <div className="table-wrap"><table aria-label="Citizen complaints"><thead><tr><th>COMPLAINT ID</th><th>CITIZEN</th><th>CATEGORY</th><th>LOCATION</th><th>PRIORITY</th><th>DATE</th><th>STATUS / ACTION</th></tr></thead><tbody>{filtered.map(c => <tr key={c.key}><td><strong className="bin-id">{c.id}</strong></td><td>{c.citizen}</td><td>{c.category}</td><td>{c.location}</td><td><StatusBadge status={c.priority} /></td><td>{c.date}</td><td><div className="action-cell"><StatusBadge status={c.status} /><Link className="review-link" to={c.detailPath}>Review</Link></div></td></tr>)}{!filtered.length && <EmptyRow columns={7}>{rows.length ? 'No matching complaints found.' : 'No complaints have been submitted yet.'}</EmptyRow>}</tbody></table></div>
      <div className="table-footer">Showing {filtered.length} of {stats.loaded} loaded complaints{stats.closed > 0 && ` (${stats.closed} rejected or duplicate)`}<span>Live from the complaints service</span></div>
    </PagePanel>
  </>
}
function HistoryPage({ fleet }) {
  const [search, setSearch] = useState('')
  const live = Boolean(fleet.assignments)
  if (!live && fleet.loading) return <Spinner text="Loading collections…" />
  const rows = live ? historyRows(fleet.assignments) : historyData.map(r => ({ ...r, key: r.id }))
  const stats = live ? historyStats(fleet.assignments) : { recorded: 248, wasteKg: 2480, today: 16, open: 3 }
  const filtered = rows.filter(r => `${r.id} ${r.bin} ${r.area} ${r.truck}`.toLowerCase().includes(search.toLowerCase()))
  return <>
    {fleet.errors.assignments && <DataNote type={live ? 'warn' : 'error'} onRetry={fleet.refresh}>{live ? 'Collections could not be refreshed, so the last known data is shown and may be out of date.' : 'The fleet service could not be reached, so demonstration records are shown instead.'} ({fleet.errors.assignments})</DataNote>}
    {live && fleet.assignments.length >= 100 && <DataNote type="info">Only the latest 100 fleet assignments are loaded, so totals cover those.</DataNote>}
    <section className="stats-grid"><StatCard title="Collections recorded" value={stats.recorded} note={live ? 'Completed fleet jobs' : 'Illustrative records'} icon={ClipboardList} /><StatCard title="Waste collected" value={`${Math.round(stats.wasteKg).toLocaleString('en-IN')} kg`} note={live ? 'Weight reported by drivers' : 'Across demonstration zones'} icon={PackageCheck} color="blue" /><StatCard title="Completed today" value={stats.today} note="Collection tasks completed" icon={CheckCircle2} color="green" /><StatCard title={live ? 'Open collections' : 'Pending records'} value={stats.open} note={live ? 'Assigned or under way' : 'Awaiting confirmation'} icon={Clock3} color="orange" /></section>
    <PagePanel title="Collection History" subtitle="Previous collections, dates, bins and assigned trucks">
      <TableToolbar search={search} setSearch={setSearch} placeholder="Search collection, bin, area or truck..." />
      <div className="table-wrap"><table aria-label="Collection history"><thead><tr><th>RECORD ID</th><th>DATE</th><th>BIN / REFERENCE</th><th>AREA</th><th>TRUCK</th><th>COLLECTED</th><th>RESULT</th></tr></thead><tbody>{filtered.map(r => <tr key={r.key}><td><strong className="bin-id">{r.id}</strong></td><td>{r.date}</td><td>{r.bin}</td><td>{r.area}</td><td>{r.truck}</td><td>{r.weight}</td><td><StatusBadge status={r.result} /></td></tr>)}{!filtered.length && <EmptyRow columns={7}>{live && !rows.length ? 'No collection has been completed yet.' : 'No records found.'}</EmptyRow>}</tbody></table></div>
      <div className="table-footer">Showing {filtered.length} {live ? 'completed collections' : 'sample collection records'}<span>{live ? 'Live from the fleet service' : 'Historical data is illustrative'}</span></div>
    </PagePanel>
  </>
}

function DemoAnalytics({ complaintPct, fleetPct }) {
  const [period, setPeriod] = useState('7 days')
  const analyticsData = period === '7 days' ? trendData : period === '30 days' ? [{ day: 'Week 1', waste: 3100, collected: 2750 }, { day: 'Week 2', waste: 3400, collected: 3020 }, { day: 'Week 3', waste: 3250, collected: 2980 }, { day: 'Week 4', waste: 3600, collected: 3210 }] : [{ day: 'Jan', waste: 12500, collected: 11200 }, { day: 'Feb', waste: 11900, collected: 10800 }, { day: 'Mar', waste: 13200, collected: 12100 }, { day: 'Apr', waste: 12800, collected: 11700 }]
  return <><section className="stats-grid"><StatCard title="Waste generated" value="3,850 kg" note="Selected reporting period" icon={Gauge} /><StatCard title="Waste collected" value="3,380 kg" note="88% collection rate" icon={CheckCircle2} color="blue" /><StatCard title="Collection efficiency" value="88%" note="Collected vs generated" icon={TrendingUp} color="green" trend="+4.5%" /><StatCard title="Active zones" value="3" note="Indiranagar, Ulsoor, Domlur" icon={MapPin} color="orange" /></section><PagePanel title="Waste Generation and Collection" subtitle="Compare generated waste against collected waste" action={<select aria-label="Reporting period" value={period} onChange={e => setPeriod(e.target.value)}><option>7 days</option><option>30 days</option><option>4 months</option></select>}><div className="analytics-chart"><ResponsiveContainer width="100%" height="100%"><BarChart data={analyticsData} margin={{ top: 12, right: 18, left: 0, bottom: 0 }}><CartesianGrid strokeDasharray="4 4" vertical={false} stroke="#edf1ed" /><XAxis dataKey="day" /><YAxis /><Tooltip /><Legend /><Bar dataKey="waste" name="Generated (kg)" fill="#269b69" radius={[5, 5, 0, 0]} /><Bar dataKey="collected" name="Collected (kg)" fill="#5a91d4" radius={[5, 5, 0, 0]} /></BarChart></ResponsiveContainer></div></PagePanel><section className="dashboard-grid"><div className="panel zone-panel"><div className="panel-heading"><div><h3>Area-wise bin distribution</h3><p>Registered bins by demonstration zone</p></div></div><div className="zone-list">{areaData.map((a, i) => <div className="zone-row" key={a.area}><div className="zone-name"><strong>{a.area}</strong><span>{a.bins} bins</span></div><div className="zone-track"><div className={`zone-progress progress-${i}`} style={{ width: `${a.bins / 42 * 100}%` }} /></div></div>)}</div></div><div className="panel zone-panel"><div className="panel-heading"><div><h3>Performance summary</h3><p>Rows tagged LIVE come from the complaints and fleet services; the others are demonstration values</p></div></div><div className="performance-list"><div><span>Collection completion<SourceTag live={false} /></span><strong>88%</strong></div><div><span>Sensor availability<SourceTag live={false} /></span><strong>96%</strong></div><div><span>Complaint resolution<SourceTag live={complaintPct != null} /></span><strong>{complaintPct != null ? `${complaintPct}%` : '75%'}</strong></div><div><span>Fleet availability (trucks in service)<SourceTag live={fleetPct != null} /></span><strong>{fleetPct != null ? `${fleetPct}%` : '89%'}</strong></div></div></div></section></>
}
function LiveAnalytics({ rows, complaintPct, fleetPct }) {
  const [period, setPeriod] = useState('7 days')
  const days = PERIODS[period]
  const report = useLoad(`/smart-bins/analytics?days=${days}`)
  const a = report.data
  const series = dailySeries(a)
  const summary = a?.summary
  const availability = availabilityPct(a)
  return <>{report.error && <DataNote type="error" onRetry={report.reload}>Could not load the analytics: {report.error}</DataNote>}{a?.sampled && <DataNote type="info">This period holds more readings than one request can carry, so the daily fill figures are an even sample across it. Reading counts and availability are exact.</DataNote>}
    <section className="stats-grid"><StatCard title="Average fill level" value={summary?.average_fill_percent == null ? '—' : `${summary.average_fill_percent}%`} note="Bins reporting now" icon={Gauge} /><StatCard title="Collections detected" value={summary?.collections_detected ?? '—'} note={`Sharp falls in fill level, last ${days} days`} icon={CheckCircle2} color="blue" /><StatCard title="Bins online" value={summary ? `${summary.bins_online} / ${summary.bins_total}` : '—'} note="Reporting within their offline window" icon={Wifi} color="green" /><StatCard title="Open alerts" value={summary?.open_alerts ?? '—'} note="Awaiting resolution" icon={Bell} color="orange" /></section>
    <PagePanel title="Fill level history" subtitle="Average and peak fill level of all bins per day" action={<select aria-label="Reporting period" value={period} onChange={e => setPeriod(e.target.value)}>{Object.keys(PERIODS).map(p => <option key={p}>{p}</option>)}</select>}><div className="analytics-chart">{report.loading ? <Spinner text="Loading analytics…" /> : series.length === 0 ? <p className="empty-state">No readings in this period yet.</p> : <ResponsiveContainer width="100%" height="100%"><BarChart data={series} margin={{ top: 12, right: 18, left: 0, bottom: 0 }}><CartesianGrid strokeDasharray="4 4" vertical={false} stroke="#edf1ed" /><XAxis dataKey="day" /><YAxis domain={[0, 100]} /><Tooltip /><Legend /><Bar dataKey="average" name="Average fill (%)" fill="#269b69" radius={[5, 5, 0, 0]} /><Bar dataKey="peak" name="Peak fill (%)" fill="#5a91d4" radius={[5, 5, 0, 0]} /></BarChart></ResponsiveContainer>}</div></PagePanel>
    <section className="dashboard-grid"><div className="panel zone-panel"><div className="panel-heading"><div><h3>Area-wise bin distribution</h3><p>Registered bins by area</p></div></div><div className="zone-list">{areaCounts(rows).map((x, i) => <div className="zone-row" key={x.area}><div className="zone-name"><strong>{x.area}</strong><span>{x.bins} {x.bins === 1 ? 'bin' : 'bins'}</span></div><div className="zone-track"><div className={`zone-progress progress-${i % 3}`} style={{ width: `${x.bins / Math.max(1, ...areaCounts(rows).map(z => z.bins)) * 100}%` }} /></div></div>)}</div></div><div className="panel zone-panel"><div className="panel-heading"><div><h3>Performance summary</h3><p>Rows tagged LIVE come from the bin, complaints and fleet services</p></div></div><div className="performance-list"><div><span>Sensor availability<SourceTag live={availability != null} /></span><strong>{availability != null ? `${availability}%` : '—'}</strong></div><div><span>Alerts opened in {days} days<SourceTag live={Boolean(a)} /></span><strong>{a ? a.bins.reduce((sum, b) => sum + b.alerts_opened, 0) : '—'}</strong></div><div><span>Complaint resolution<SourceTag live={complaintPct != null} /></span><strong>{complaintPct != null ? `${complaintPct}%` : '75%'}</strong></div><div><span>Fleet availability (trucks in service)<SourceTag live={fleetPct != null} /></span><strong>{fleetPct != null ? `${fleetPct}%` : '89%'}</strong></div></div></div></section></>
}
function AnalyticsPage({ live, rows, complaintPct, fleetPct }) {
  return live ? <LiveAnalytics rows={rows} complaintPct={complaintPct} fleetPct={fleetPct} /> : <DemoAnalytics complaintPct={complaintPct} fleetPct={fleetPct} />
}
function SettingsPage({ account, status = ['Checking', 'Contacting the smart bin service'] }) {
  const [notifications, setNotifications] = useState({ critical: true, warning: true, complaints: true, daily: false })
  const [profile, setProfile] = useState({ name: account.full_name || 'Municipal Admin', email: account.email || '' })
  const [saved, setSaved] = useState(false)
  const toggle = key => { setNotifications(old => ({ ...old, [key]: !old[key] })); setSaved(false) }
  return <><section className="stats-grid"><StatCard title="System status" value={status[0]} note={status[1]} icon={CheckCircle2} color={status[0] === 'Operational' ? 'green' : 'orange'} /><StatCard title="Admin role" value="Administrator" note="Municipal control centre" icon={ShieldCheck} color="blue" /><StatCard title="Notification rules" value={Object.values(notifications).filter(Boolean).length} note="Rules currently enabled" icon={Bell} color="orange" /><StatCard title="Platform" value="EcoTrack" note="Smart city prototype" icon={Recycle} /></section><section className="settings-grid"><div className="panel settings-panel"><div className="panel-heading"><div><h3>Administrator profile</h3><p>Starts from your login. Changes here stay in this browser session; to change your real account use <Link className="review-link" to="/profile">Profile</Link></p></div><UserRound size={20} /></div><label className="field-label">Display name<input value={profile.name} onChange={e => { setProfile({ ...profile, name: e.target.value }); setSaved(false) }} /></label><label className="field-label">Email address<input type="email" value={profile.email} onChange={e => { setProfile({ ...profile, email: e.target.value }); setSaved(false) }} /></label></div><div className="panel settings-panel"><div className="panel-heading"><div><h3>Notification preferences</h3><p>Choose which updates appear in the control centre</p></div><Bell size={20} /></div>{[['critical', 'Critical bin alerts', 'Immediate overflow and critical-level updates'], ['warning', 'Warning-level alerts', 'Bins approaching collection threshold'], ['complaints', 'Citizen complaint updates', 'New and updated citizen complaints'], ['daily', 'Daily summary', 'Daily operations summary']].map(([key, title, desc]) => <label className="setting-toggle" key={key}><span><strong>{title}</strong><small>{desc}</small></span><input type="checkbox" checked={notifications[key]} onChange={() => toggle(key)} /></label>)}</div></section><div className="settings-save"><span>{saved ? 'Settings saved for this session.' : 'Changes are stored in this browser session only (no settings service exists yet).'}</span><button className="action-button" onClick={() => setSaved(true)}><Save size={16} /> Save settings</button></div></>
}

export default function MunicipalDashboard() {
  const { profile } = useAuth()
  const complaints = useLoad(COMPLAINTS_URL)                 // GET /api/admin/complaints with the admin's token
  const fleet = usePolledSnapshot(loadMunicipalFleet, FLEET_POLL_MS)   // GET /api/fleet/trucks and /api/fleet/assignments
  const smart = usePolledSnapshot(loadSmartBins, BIN_POLL_MS)          // GET /api/smart-bins and /api/smart-bins/alerts (Member 1)
  const collections = usePolledSnapshot(loadCollections, BIN_POLL_MS)    // GET /api/smart-bins/collections: the bins' fleet requests (Member 1)
  const binsLive = Boolean(smart.bins)
  // Reported from what the smart bin service actually answered; never a fixed "Operational"
  const systemStatus = binsLive ? (smart.errors.bins ? ['Degraded', 'Showing the last known readings'] : ['Operational', 'Smart bin service reachable'])
    : smart.loading ? ['Checking', 'Contacting the smart bin service'] : ['Demonstration', 'Smart bin service unreachable, demonstration data shown']
  const refreshAll = () => { smart.refresh(); collections.refresh() }
  const liveRows = useMemo(() => binRows(smart.bins?.items), [smart.bins])
  const rows = binsLive ? liveRows : bins                                // demonstration bins only while the service is unreachable
  const figures = useMemo(() => {
    if (binsLive) {
      const st = binStats(liveRows)
      return { total: st.total, totalNote: 'Registered in the smart bin service', normal: st.normal, warning: st.warning, critical: st.critical,
        offline: st.offline + st.noData, alerts: smart.alerts?.total ?? st.openAlerts, weight: monitoredKg(liveRows).toLocaleString('en-IN'), zones: areaCounts(liveRows) }
    }
    const count = (status) => bins.filter(b => b.status === status).length
    return { total: 105, totalNote: 'Across 3 demonstration zones', normal: count('Normal') + 71, warning: count('Warning') + 12, critical: count('Critical') + 8,
      offline: bins.filter(b => !b.online).length + 3, alerts: count('Critical') + count('Warning') + 4, weight: '2,480', zones: areaData }
  }, [binsLive, liveRows, smart.alerts])
  const trucksLive = Boolean(fleet.trucks), assignmentsLive = Boolean(fleet.assignments), complaintsLive = Boolean(complaints.data)
  const tStats = trucksLive ? truckStats(fleet.trucks) : null
  const cStats = complaintsLive ? complaintStats(complaints.data.items, complaints.data.total) : null
  const activeTrucks = tStats ? { value: tStats.active, note: 'Live · fleet service' } : { value: fleet.loading ? '…' : 18, note: fleet.loading ? 'Loading' : 'Demo figure: fleet service unreachable' }
  const degraded = Boolean(complaints.error || fleet.errors.trucks || fleet.errors.assignments)
  const fleetSource = (what, live) => [live ? `${what} (fleet service)` : fleet.loading ? `${what}: loading` : `${what}: fleet service unreachable, demonstration rows`, live ? 'live' : 'mock']
  const binSource = (what, extra) => binsLive ? [`${what} (smart bin service)`, 'live']
    : smart.errors.bins ? [`${what}: smart bin service unreachable, demonstration bins`, 'mock']
    : smart.loading ? [`${what}: loading`, 'mock'] : [extra ? `${what}: demonstration data, ${extra}` : `${what}: demonstration data`, 'mock']
  const sources = {
    Overview: [binSource('Bins, alerts and zones'), fleetSource('Active trucks', trucksLive)],
    'Smart Bins': [binSource('Bins and sensors')],
    'City Map': [binSource('Bin locations')],
    'Collection Alerts': [binsLive ? ['Alerts from the smart bin service; Resolve is saved', 'live'] : binSource('Alerts', 'Resolve is session-only')],
    'Truck Overview': [fleetSource('Trucks', trucksLive)],
    'Citizen Complaints': [complaints.error ? ['Complaints service unreachable', 'down'] : ['Complaints service', 'live']],
    'Collection History': [fleetSource('Completed collections', assignmentsLive)],
    Analytics: [binsLive ? ['Fill history and bin figures (smart bin service)', 'live'] : ['Charts and bin figures', 'mock'], ['Complaint and fleet rows tagged LIVE', complaintsLive || trucksLive ? 'live' : 'mock']],
    Settings: [['Name and email from your login', 'live'], ['Preferences kept in this session only', 'mock']],
  }
  const initials = (profile?.full_name || 'Municipal Admin').split(/\s+/).filter(Boolean).slice(0, 2).map(w => w[0].toUpperCase()).join('')
  const [today] = useState(() => new Date().toLocaleDateString('en-IN', { day: 'numeric', month: 'long', year: 'numeric' }))
  const [params, setParams] = useSearchParams()
  const activePage = SECTIONS[params.get('section')] ?? 'Overview'
  const setActivePage = page => setParams(page === 'Overview' ? {} : { section: Object.keys(SECTIONS).find(k => SECTIONS[k] === page) })
  const [search, setSearch] = useState('')
  const [area, setArea] = useState('All areas')
  const [mobileOpen, setMobileOpen] = useState(false)
  const [showNotifications, setShowNotifications] = useState(false)
  const filteredBins = useMemo(() => rows.filter(bin => `${bin.id} ${bin.area} ${bin.location}`.toLowerCase().includes(search.toLowerCase()) && (area === 'All areas' || bin.area === area)), [rows, search, area])
  const binsLoading = smart.loading && !binsLive
  const binNote = smart.errors.bins && (binsLive
    ? <DataNote type="warn" onRetry={smart.refresh}>The bins could not be refreshed, so the last known readings are shown and may be out of date. ({smart.errors.bins})</DataNote>
    : <DataNote type="error" onRetry={smart.refresh}>The smart bin service could not be reached, so demonstration bins are shown instead. ({smart.errors.bins})</DataNote>)
  const handleNavigation = page => { setActivePage(page); setMobileOpen(false); setSearch(''); setArea('All areas'); setShowNotifications(false) }
  const descriptions = {
    Overview: 'Monitor smart bins, collection activity and city-wide waste operations.',
    'Smart Bins': 'Monitor fill levels, sensor connections and individual smart-bin conditions.',
    'City Map': 'Explore smart-bin locations and their current collection status across Bengaluru.',
    'Collection Alerts': 'Review critical, warning and offline-bin alerts and track their resolution.',
    'Truck Overview': 'Track collection vehicles, drivers, assigned routes and vehicle availability.',
    'Citizen Complaints': 'Review citizen reports; each complaint opens its review page for verification, dispatch and resolution.',
    'Collection History': 'View previous waste collections, dates, bins, trucks and recorded weights.',
    Analytics: 'Understand waste trends, area-wise distribution and collection performance.',
    Settings: 'Manage administrator details and municipal platform notification preferences.'
  }
  return <div className="municipal-scope"><div className="app-shell">
    {mobileOpen && <button className="mobile-backdrop" onClick={() => setMobileOpen(false)} aria-label="Close menu" />}
    <aside className={`sidebar ${mobileOpen ? 'sidebar-open' : ''}`}>
      <div className="brand"><div className="brand-icon"><Recycle size={25} /></div><div><h2>EcoTrack</h2><span>SMART CITY PLATFORM</span></div><button className="close-sidebar" aria-label="Close the menu" onClick={() => setMobileOpen(false)}><X size={19} /></button></div>
      <nav className="sidebar-section" aria-label="Municipal sections"><p className="nav-heading">MAIN MENU</p>{navigation.map(item => { const Icon = item.icon; return <button key={item.label} className={`nav-item ${activePage === item.label ? 'active' : ''}`} aria-current={activePage === item.label ? 'page' : undefined} onClick={() => handleNavigation(item.label)}><Icon size={19} /><span>{item.label}</span>{item.label === 'Collection Alerts' && <span className="nav-count">{figures.alerts}</span>}</button> })}</nav>
      <div className="sidebar-bottom"><div className="support-card"><div className="support-icon"><ShieldCheck size={20} /></div><strong>Municipal Control Centre</strong><p>Monitoring Bengaluru demonstration zones.</p></div><button className={`nav-item ${activePage === 'Settings' ? 'active' : ''}`} aria-current={activePage === 'Settings' ? 'page' : undefined} onClick={() => handleNavigation('Settings')}><Settings size={19} /><span>Settings</span></button><div className="admin-profile"><div className="avatar">{initials}</div><div><strong>{profile?.full_name || 'Municipal Admin'}</strong><span>BBMP • Administrator</span></div><ChevronDown size={16} /></div></div>
    </aside>
    <main className="main-content">
      <header className="topbar"><div className="topbar-left"><button className="menu-button" aria-label="Open the menu" aria-expanded={mobileOpen} onClick={() => setMobileOpen(true)}><Menu size={22} /></button><div className="breadcrumb">Municipal Administration <span>/</span><strong>{activePage}</strong></div></div><div className="topbar-actions"><div className="system-status"><span />{degraded ? 'Some data sources unavailable' : 'System operational'}</div><button className="notification-button" onClick={() => setShowNotifications(v => !v)} aria-label="Notifications" aria-expanded={showNotifications}><Bell size={20} /><i /></button>{showNotifications && <div className="notification-popover"><strong>Notifications</strong>{binsLive ? <><p>{figures.critical} critical and {figures.warning} warning bins.</p><p>{figures.offline} sensors offline or not reporting.</p><p>{figures.alerts} open collection alerts.</p></> : <><p>2 critical bins need collection attention.</p><p>1 sensor is currently offline.</p><p>Demonstration bins only. Your real notifications are on the Notifications page.</p></>}</div>}<div className="top-date"><CalendarDays size={17} />{today}</div></div></header>
      <div className="page-content"><section className="welcome-row"><div><div className="eyebrow"><Building2 size={15} />BENGALURU MUNICIPAL OPERATIONS</div><h1>{activePage === 'Overview' ? 'Municipal Overview' : activePage}</h1><p>{descriptions[activePage]}</p></div><SourceLabels items={sources[activePage]} /></section>
        {['Overview', 'Smart Bins', 'City Map', 'Collection Alerts'].includes(activePage) && binNote}
        {activePage === 'Overview' && (binsLoading ? <Spinner text="Loading bins…" /> : <OverviewPage f={figures} rows={rows} live={binsLive} activeTrucks={activeTrucks} onViewBins={() => handleNavigation('Smart Bins')} />)}
        {activePage === 'Smart Bins' && (binsLoading ? <Spinner text="Loading bins…" /> : <SmartBinsPage filteredBins={filteredBins} allRows={rows} live={binsLive} search={search} setSearch={setSearch} area={area} setArea={setArea} collections={collections} refreshAll={refreshAll} />)}
        {activePage === 'City Map' && (binsLoading ? <Spinner text="Loading bins…" /> : <CityMapPage rows={rows} live={binsLive} f={figures} />)}
        {activePage === 'Collection Alerts' && (binsLoading ? <Spinner text="Loading alerts…" /> : <AlertsPage smart={smart} live={binsLive} />)}
        {activePage === 'Truck Overview' && <TruckPage fleet={fleet} />}
        {activePage === 'Citizen Complaints' && <ComplaintsPage state={complaints} />}
        {activePage === 'Collection History' && <HistoryPage fleet={fleet} />}
        {activePage === 'Analytics' && <AnalyticsPage live={binsLive} rows={rows} complaintPct={cStats?.resolutionPct ?? null} fleetPct={tStats?.activePct ?? null} />}
        {activePage === 'Settings' && <SettingsPage account={profile || {}} status={systemStatus} />}
        <footer className="page-footer"><span><Leaf size={15} />EcoTrack Municipal Platform</span><span>Academic prototype · Not an official BBMP system</span></footer>
      </div>
    </main>
  </div></div>
}

