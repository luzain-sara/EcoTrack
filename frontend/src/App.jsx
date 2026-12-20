import { useMemo, useState } from 'react'
import {
  Activity, AlertTriangle, ArrowUpRight, Bell, Building2,
  CalendarDays, CheckCircle2, ChevronDown, Clock3, Gauge,
  LayoutDashboard, Leaf, MapPin, Menu, Search, Settings,
  ShieldCheck, Truck, Trash2, Wifi, WifiOff, X, Recycle,
  ClipboardList, TrendingUp, Users, Check, CircleAlert,
  MapPinned, Route, PackageCheck, Filter, Download, Save,
  Phone, UserRound, CalendarCheck, RefreshCw
} from 'lucide-react'
import {
  Area, AreaChart, Bar, BarChart, CartesianGrid, Legend,
  ResponsiveContainer, Tooltip, XAxis, YAxis
} from 'recharts'
import { MapContainer, TileLayer, CircleMarker, Popup } from 'react-leaflet'
import 'leaflet/dist/leaflet.css'
import './App.css'


const pageStyles = `
.record-list{display:grid;gap:12px;padding:4px 22px 22px}.record-card{display:flex;align-items:center;gap:14px;padding:16px;border:1px solid #e8eee9;border-radius:12px;background:#fff}.record-done{opacity:.65}.record-icon{display:grid;place-items:center;width:42px;height:42px;flex:0 0 42px;border-radius:12px;background:#fff4e7;color:#c18432}.record-main{flex:1;min-width:0}.record-title,.action-cell{display:flex;align-items:center;gap:10px;flex-wrap:wrap}.record-main p{margin:6px 0;color:#65746c}.record-main small{color:#89958e}.action-button{display:inline-flex;align-items:center;justify-content:center;gap:7px;border:0;border-radius:8px;padding:10px 13px;background:#236b4e;color:white;font:inherit;font-size:13px;cursor:pointer}.action-button:disabled,.text-action:disabled{opacity:.55;cursor:default}.text-action{border:0;background:transparent;color:#237553;font:inherit;font-weight:600;cursor:pointer}.map-hint{color:#718078;font-size:13px}.eco-map{margin:0 22px 14px}.map-legend{display:flex;gap:20px;padding:0 22px 20px;color:#65746c;font-size:13px}.map-legend span{display:flex;align-items:center;gap:7px}.legend-dot{width:9px;height:9px;border-radius:50%;display:inline-block}.normal-dot{background:#269b69}.warning-dot{background:#d49a3d}.critical-dot{background:#d65b4b}.analytics-chart{height:360px;padding:12px 22px 24px}.performance-list{display:grid;gap:18px;padding:8px 22px 22px}.performance-list div{display:flex;justify-content:space-between;gap:12px;color:#718078}.performance-list strong{color:#183c2e}.settings-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:20px}.settings-panel{padding-bottom:20px}.settings-panel .panel-heading{padding:22px}.field-label{display:grid;gap:8px;margin:0 22px 16px;color:#637269;font-size:13px;font-weight:600}.field-label input{width:100%;box-sizing:border-box;padding:12px;border:1px solid #dfe8e1;border-radius:8px;background:#fff;color:#20372c;font:inherit}.setting-toggle{display:flex;justify-content:space-between;align-items:center;gap:16px;padding:15px 22px;border-top:1px solid #edf1ed}.setting-toggle span{display:grid;gap:5px}.setting-toggle strong{font-size:14px;color:#30463a}.setting-toggle small{font-size:12px;color:#87938c}.setting-toggle input{width:18px;height:18px;accent-color:#269b69}.settings-save{display:flex;justify-content:space-between;align-items:center;gap:12px;margin:18px 0;color:#77847c;font-size:13px}.status-badge.on-route,.status-badge.in-progress{background:#eaf2fc;color:#477db7}.status-badge.available,.status-badge.completed,.status-badge.resolved{background:#e8f5ed;color:#258153}.status-badge.maintenance,.status-badge.high,.status-badge.critical{background:#fff0ed;color:#c45d4f}.status-badge.medium,.status-badge.warning{background:#fff5e5;color:#b27c2f}.status-badge.low{background:#eef2f0;color:#69776f}.table-toolbar select{padding:10px 13px;border:1px solid #e0e8e2;border-radius:8px;background:#fff;color:#53645a}.action-cell{min-width:145px}.record-card .status-badge{white-space:nowrap}@media(max-width:850px){.settings-grid{grid-template-columns:1fr}.record-card{align-items:flex-start;flex-wrap:wrap}.record-main{flex-basis:calc(100% - 60px)}.analytics-chart{height:300px}.settings-save{align-items:flex-start;flex-direction:column}}
`

// DEMONSTRATION DATA — replace with API data when the backend is connected.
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
const initialComplaints = [
  { id: 'CMP-1024', citizen: 'Ananya Rao', category: 'Overflowing bin', location: 'CMH Road, Indiranagar', priority: 'High', status: 'Open', date: '20 Dec 2026' },
  { id: 'CMP-1023', citizen: 'Kiran M', category: 'Missed collection', location: 'Cambridge Road, Ulsoor', priority: 'High', status: 'In Progress', date: '19 Dec 2026' },
  { id: 'CMP-1022', citizen: 'Meera N', category: 'Damaged bin', location: 'Domlur Flyover', priority: 'Medium', status: 'Open', date: '18 Dec 2026' },
  { id: 'CMP-1021', citizen: 'Rahul S', category: 'Unclean area', location: '100 Feet Road, Indiranagar', priority: 'Low', status: 'Resolved', date: '17 Dec 2026' }
]
const historyData = [
  { id: 'COL-501', date: '20 Dec 2026', bin: 'IND-002', area: 'Indiranagar', truck: 'TRK-01', weight: '54 kg', result: 'Completed' },
  { id: 'COL-500', date: '20 Dec 2026', bin: 'ULS-001', area: 'Ulsoor', truck: 'TRK-02', weight: '43 kg', result: 'Completed' },
  { id: 'COL-499', date: '19 Dec 2026', bin: 'DML-001', area: 'Domlur', truck: 'TRK-03', weight: '19 kg', result: 'Completed' },
  { id: 'COL-498', date: '19 Dec 2026', bin: 'IND-001', area: 'Indiranagar', truck: 'TRK-04', weight: '42 kg', result: 'Completed' }
]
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
function EmptyRow({ columns, children = 'No records found.' }) { return <tr><td colSpan={columns} className="empty-state">{children}</td></tr> }
function BinTable({ data }) {
  return <div className="table-wrap"><table><thead><tr><th>BIN ID</th><th>AREA / LOCATION</th><th>WEIGHT</th><th>FILL LEVEL</th><th>STATUS</th><th>CONNECTION</th><th>LAST UPDATE</th></tr></thead><tbody>{data.map(bin => <tr key={bin.id}><td><strong className="bin-id">{bin.id}</strong></td><td><strong>{bin.area}</strong><span className="location-sub">{bin.location}</span></td><td>{bin.weight} / {bin.capacity} kg</td><td><div className="fill-cell"><div className="fill-track"><div className={`fill-progress ${bin.fill >= 85 ? 'fill-critical' : bin.fill >= 70 ? 'fill-warning' : ''}`} style={{ width: `${bin.fill}%` }} /></div><strong>{bin.fill}%</strong></div></td><td><StatusBadge status={bin.status} /></td><td><span className={`connection ${bin.online ? 'online' : 'offline'}`}>{bin.online ? <Wifi size={14} /> : <WifiOff size={14} />}{bin.online ? 'Online' : 'Offline'}</span></td><td className="last-update"><Clock3 size={13} />{bin.time}</td></tr>)}{data.length === 0 && <EmptyRow columns={7}>No matching bins found.</EmptyRow>}</tbody></table></div>
}
function TableToolbar({ search, setSearch, placeholder = 'Search records...' }) {
  return <div className="table-toolbar"><div className="search-box"><Search size={17} /><input value={search} onChange={e => setSearch(e.target.value)} placeholder={placeholder} /></div></div>
}

function OverviewPage({ normal, warning, critical, offline, onViewBins }) {
  return <>
    <section className="stats-grid"><StatCard title="Total registered bins" value="105" note="Across 3 demonstration zones" icon={Trash2} color="green" trend="+8.2%" /><StatCard title="Normal bins" value={normal + 71} note="Operating within safe limits" icon={CheckCircle2} color="blue" /><StatCard title="Warning level" value={warning + 12} note="Approaching collection threshold" icon={AlertTriangle} color="orange" /><StatCard title="Critical / Overflowing" value={critical + 8} note="Immediate collection attention" icon={Activity} color="red" /></section>
    <section className="secondary-stats"><div className="mini-stat"><span className="mini-icon purple"><WifiOff size={17} /></span><div><span>Offline bins</span><strong>{offline + 3}</strong></div><small>Sensor disconnected</small></div><div className="mini-stat"><span className="mini-icon orange"><Bell size={17} /></span><div><span>Active alerts</span><strong>{critical + warning + 4}</strong></div><small>Awaiting resolution</small></div><div className="mini-stat"><span className="mini-icon green"><Truck size={17} /></span><div><span>Active trucks</span><strong>18</strong></div><small>Team integration pending</small></div><div className="mini-stat"><span className="mini-icon blue"><Gauge size={17} /></span><div><span>Waste monitored</span><strong>2,480 <small>kg</small></strong></div><small>Illustrative total</small></div></section>
    <section className="dashboard-grid"><div className="panel trend-panel"><div className="panel-heading"><div><h3>Waste collection trends</h3><p>Daily waste generated vs collected</p></div><span className="period-pill">Last 7 days <ChevronDown size={14} /></span></div><div className="chart-legend"><span className="legend-generated" />Generated<span className="legend-collected" />Collected</div><div className="chart-area"><ResponsiveContainer width="100%" height="100%"><AreaChart data={trendData} margin={{ top: 12, right: 8, left: -18, bottom: 0 }}><defs><linearGradient id="generatedFill" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor="#269b69" stopOpacity={0.2} /><stop offset="100%" stopColor="#269b69" stopOpacity={0} /></linearGradient><linearGradient id="collectedFill" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor="#5a91d4" stopOpacity={0.16} /><stop offset="100%" stopColor="#5a91d4" stopOpacity={0} /></linearGradient></defs><CartesianGrid stroke="#edf1ed" strokeDasharray="4 4" vertical={false} /><XAxis dataKey="day" axisLine={false} tickLine={false} /><YAxis axisLine={false} tickLine={false} /><Tooltip /><Area type="monotone" dataKey="waste" name="Generated" stroke="#269b69" strokeWidth={2.5} fill="url(#generatedFill)" /><Area type="monotone" dataKey="collected" name="Collected" stroke="#5a91d4" strokeWidth={2.5} fill="url(#collectedFill)" /></AreaChart></ResponsiveContainer></div></div>
    <div className="panel zone-panel"><div className="panel-heading"><div><h3>Zone distribution</h3><p>Registered bins by area</p></div><MapPin size={19} className="heading-icon" /></div><div className="zone-list">{areaData.map((item, index) => <div className="zone-row" key={item.area}><div className="zone-name"><span className={`zone-dot zone-${index}`} /><strong>{item.area}</strong><span>{item.bins} bins</span></div><div className="zone-track"><div className={`zone-progress progress-${index}`} style={{ width: `${item.bins / 42 * 100}%` }} /></div></div>)}</div><div className="zone-footer"><span>Demonstration coverage</span><strong>3 zones</strong></div></div></section>
    <PagePanel title="Smart bin monitoring" subtitle="Latest available simulated sensor readings" action={<button className="view-all" onClick={onViewBins}>View all bins <ArrowUpRight size={15} /></button>}><BinTable data={bins} /><div className="table-footer">Showing 5 of 105 illustrative bins<span>Sensor data is simulated for demonstration</span></div></PagePanel>
  </>
}
function SmartBinsPage({ filteredBins, search, setSearch, area, setArea }) {
  const normal = filteredBins.filter(b => b.status === 'Normal').length, warning = filteredBins.filter(b => b.status === 'Warning').length, critical = filteredBins.filter(b => b.status === 'Critical').length, offline = filteredBins.filter(b => !b.online).length
  return <><section className="stats-grid"><StatCard title="Total sample bins" value={filteredBins.length} note="Bins matching your filters" icon={Trash2} /><StatCard title="Normal bins" value={normal} note="Operating safely" icon={CheckCircle2} color="blue" /><StatCard title="Warning bins" value={warning} note="Collection approaching" icon={AlertTriangle} color="orange" /><StatCard title="Critical bins" value={critical} note="Immediate collection required" icon={Activity} color="red" /></section><section className="secondary-stats"><div className="mini-stat"><span className="mini-icon purple"><WifiOff size={17} /></span><div><span>Offline bins</span><strong>{offline}</strong></div><small>Sensor disconnected</small></div></section><PagePanel title="Smart Bin Monitoring" subtitle="Individual bin conditions across Bengaluru"><div className="table-toolbar"><div className="search-box"><Search size={17} /><input placeholder="Search bin ID or location..." value={search} onChange={e => setSearch(e.target.value)} /></div><select value={area} onChange={e => setArea(e.target.value)}><option>All areas</option><option>Indiranagar</option><option>Ulsoor</option><option>Domlur</option></select></div><BinTable data={filteredBins} /><div className="table-footer">Showing {filteredBins.length} of 5 sample bins<span>Simulated sensor data</span></div></PagePanel></>
}
function CityMapPage() {
  const [filter, setFilter] = useState('All')
  const visible = bins.filter(b => filter === 'All' || b.status === filter)
  const position = [12.972, 77.632]
  return <><section className="stats-grid"><StatCard title="Mapped bins" value="105" note="Across Bengaluru demo zones" icon={MapPinned} /><StatCard title="Normal locations" value="73" note="No collection action needed" icon={CheckCircle2} color="blue" /><StatCard title="Need attention" value="23" note="Warning and critical bins" icon={AlertTriangle} color="orange" /><StatCard title="Offline sensors" value="4" note="Connection unavailable" icon={WifiOff} color="red" /></section><PagePanel title="Bengaluru Smart Bin Locations" subtitle="Interactive map · Demonstration locations"><div className="table-toolbar"><span className="map-hint">Select a marker to view bin details.</span><select value={filter} onChange={e => setFilter(e.target.value)}><option>All</option><option>Normal</option><option>Warning</option><option>Critical</option></select></div><div className="eco-map" style={{ height: 480, width: '100%', borderRadius: 12, overflow: 'hidden' }}><MapContainer center={position} zoom={13} scrollWheelZoom style={{ height: '100%', width: '100%' }}><TileLayer attribution='&copy; OpenStreetMap contributors' url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png" />{visible.map(bin => <CircleMarker key={bin.id} center={[bin.lat, bin.lng]} radius={10} pathOptions={{ color: bin.status === 'Critical' ? '#d65b4b' : bin.status === 'Warning' ? '#d49a3d' : '#269b69', fillOpacity: 0.85 }}><Popup><strong>{bin.id}</strong><br />{bin.area} · {bin.location}<br />Fill: {bin.fill}%<br />Status: {bin.status}<br />Sensor: {bin.online ? 'Online' : 'Offline'}</Popup></CircleMarker>)}</MapContainer></div><div className="map-legend"><span><i className="legend-dot normal-dot" />Normal</span><span><i className="legend-dot warning-dot" />Warning</span><span><i className="legend-dot critical-dot" />Critical</span></div></PagePanel></>
}
function AlertsPage() {
  const [alerts, setAlerts] = useState([{ id: 'ALT-201', bin: 'IND-002', area: 'Indiranagar · CMH Road', level: 'Critical', fill: 91, time: '1 min ago', resolved: false }, { id: 'ALT-202', bin: 'ULS-001', area: 'Ulsoor · Halasuru Metro Road', level: 'Warning', fill: 76, time: '4 min ago', resolved: false }, { id: 'ALT-203', bin: 'ULS-002', area: 'Ulsoor · Cambridge Road', level: 'Critical', fill: 96, time: '38 min ago', resolved: false }, { id: 'ALT-204', bin: 'DML-001', area: 'Domlur Flyover', level: 'Offline', fill: 32, time: '12 min ago', resolved: false }])
  const resolve = id => setAlerts(old => old.map(a => a.id === id ? { ...a, resolved: true } : a))
  const active = alerts.filter(a => !a.resolved)
  return <><section className="stats-grid"><StatCard title="Active alerts" value={active.length} note="Awaiting action" icon={Bell} color="orange" /><StatCard title="Critical alerts" value={active.filter(a => a.level === 'Critical').length} note="Immediate collection" icon={AlertTriangle} color="red" /><StatCard title="Warning alerts" value={active.filter(a => a.level === 'Warning').length} note="Approaching capacity" icon={Activity} color="orange" /><StatCard title="Resolved alerts" value={alerts.length - active.length} note="Marked resolved in this session" icon={CheckCircle2} color="blue" /></section><PagePanel title="Collection Alerts" subtitle="Monitor and resolve bin conditions requiring attention"><div className="record-list">{alerts.map(a => <article className={`record-card ${a.resolved ? 'record-done' : ''}`} key={a.id}><div className="record-icon"><AlertTriangle size={20} /></div><div className="record-main"><div className="record-title"><strong>{a.id} · {a.bin}</strong><StatusBadge status={a.resolved ? 'Resolved' : a.level} /></div><p>{a.area}</p><small>Fill level: {a.fill}% · Detected {a.time}</small></div><button className="action-button" disabled={a.resolved} onClick={() => resolve(a.id)}>{a.resolved ? <><Check size={15} /> Resolved</> : <><CheckCircle2 size={15} /> Resolve alert</>}</button></article>)}</div></PagePanel></>
}
function TruckPage() {
  const [search, setSearch] = useState('')
  const filtered = initialTrucks.filter(t => `${t.id} ${t.driver} ${t.area}`.toLowerCase().includes(search.toLowerCase()))
  return <><section className="stats-grid"><StatCard title="Registered trucks" value="18" note="Fleet in the demo system" icon={Truck} /><StatCard title="Currently on route" value="12" note="Collecting waste" icon={Route} color="blue" /><StatCard title="Available" value="4" note="Ready for assignment" icon={CheckCircle2} color="green" /><StatCard title="Maintenance" value="2" note="Not available for dispatch" icon={Settings} color="orange" /></section><PagePanel title="Truck and Driver Details" subtitle="Vehicle availability, assigned routes and load status"><TableToolbar search={search} setSearch={setSearch} placeholder="Search truck, driver or area..." /><div className="table-wrap"><table><thead><tr><th>VEHICLE ID</th><th>DRIVER</th><th>CONTACT</th><th>ASSIGNED AREA</th><th>ROUTE</th><th>LOAD</th><th>STATUS</th></tr></thead><tbody>{filtered.map(t => <tr key={t.id}><td><strong className="bin-id">{t.id}</strong></td><td>{t.driver}</td><td>{t.phone}</td><td>{t.area}</td><td>{t.route}</td><td><div className="fill-cell"><div className="fill-track"><div className="fill-progress" style={{ width: `${t.load}%` }} /></div><strong>{t.load}%</strong></div></td><td><StatusBadge status={t.status} /></td></tr>)}{!filtered.length && <EmptyRow columns={7} />}</tbody></table></div><div className="table-footer">Showing {filtered.length} demonstration vehicles<span>Driver and route data is illustrative</span></div></PagePanel></>
}
function ComplaintsPage() {
  const [complaints, setComplaints] = useState(initialComplaints)
  const [search, setSearch] = useState('')
  const update = id => setComplaints(old => old.map(c => c.id === id ? { ...c, status: c.status === 'Open' ? 'In Progress' : 'Resolved' } : c))
  const filtered = complaints.filter(c => `${c.id} ${c.citizen} ${c.category} ${c.location}`.toLowerCase().includes(search.toLowerCase()))
  return <><section className="stats-grid"><StatCard title="Total complaints" value={complaints.length} note="Citizen submissions" icon={Users} /><StatCard title="Open" value={complaints.filter(c => c.status === 'Open').length} note="Awaiting assignment" icon={CircleAlert} color="red" /><StatCard title="In progress" value={complaints.filter(c => c.status === 'In Progress').length} note="Being addressed" icon={Activity} color="orange" /><StatCard title="Resolved" value={complaints.filter(c => c.status === 'Resolved').length} note="Completed cases" icon={CheckCircle2} color="blue" /></section><PagePanel title="Citizen Complaints" subtitle="Review complaints and update their resolution status"><TableToolbar search={search} setSearch={setSearch} placeholder="Search complaint, citizen or location..." /><div className="table-wrap"><table><thead><tr><th>COMPLAINT ID</th><th>CITIZEN</th><th>CATEGORY</th><th>LOCATION</th><th>PRIORITY</th><th>DATE</th><th>STATUS / ACTION</th></tr></thead><tbody>{filtered.map(c => <tr key={c.id}><td><strong className="bin-id">{c.id}</strong></td><td>{c.citizen}</td><td>{c.category}</td><td>{c.location}</td><td><StatusBadge status={c.priority} /></td><td>{c.date}</td><td><div className="action-cell"><StatusBadge status={c.status} /><button className="text-action" disabled={c.status === 'Resolved'} onClick={() => update(c.id)}>{c.status === 'Open' ? 'Start' : 'Resolve'}</button></div></td></tr>)}{!filtered.length && <EmptyRow columns={7} />}</tbody></table></div><div className="table-footer">Citizen complaint records<span>Sample data for interface demonstration</span></div></PagePanel></>
}
function HistoryPage() {
  const [search, setSearch] = useState('')
  const filtered = historyData.filter(r => `${r.id} ${r.bin} ${r.area} ${r.truck}`.toLowerCase().includes(search.toLowerCase()))
  return <><section className="stats-grid"><StatCard title="Collections recorded" value="248" note="Illustrative records" icon={ClipboardList} /><StatCard title="Waste collected" value="2,480 kg" note="Across demonstration zones" icon={PackageCheck} color="blue" /><StatCard title="Completed today" value="16" note="Collection tasks completed" icon={CheckCircle2} color="green" /><StatCard title="Pending records" value="3" note="Awaiting confirmation" icon={Clock3} color="orange" /></section><PagePanel title="Collection History" subtitle="Previous collections, dates, bins and assigned trucks"><TableToolbar search={search} setSearch={setSearch} placeholder="Search collection, bin, area or truck..." /><div className="table-wrap"><table><thead><tr><th>RECORD ID</th><th>DATE</th><th>BIN ID</th><th>AREA</th><th>TRUCK</th><th>COLLECTED</th><th>RESULT</th></tr></thead><tbody>{filtered.map(r => <tr key={r.id}><td><strong className="bin-id">{r.id}</strong></td><td>{r.date}</td><td>{r.bin}</td><td>{r.area}</td><td>{r.truck}</td><td>{r.weight}</td><td><StatusBadge status={r.result} /></td></tr>)}{!filtered.length && <EmptyRow columns={7} />}</tbody></table></div><div className="table-footer">Showing {filtered.length} sample collection records<span>Historical data is illustrative</span></div></PagePanel></>
}
function AnalyticsPage() {
  const [period, setPeriod] = useState('7 days')
  const analyticsData = period === '7 days' ? trendData : period === '30 days' ? [{ day: 'Week 1', waste: 3100, collected: 2750 }, { day: 'Week 2', waste: 3400, collected: 3020 }, { day: 'Week 3', waste: 3250, collected: 2980 }, { day: 'Week 4', waste: 3600, collected: 3210 }] : [{ day: 'Jan', waste: 12500, collected: 11200 }, { day: 'Feb', waste: 11900, collected: 10800 }, { day: 'Mar', waste: 13200, collected: 12100 }, { day: 'Apr', waste: 12800, collected: 11700 }]
  return <><section className="stats-grid"><StatCard title="Waste generated" value="3,850 kg" note="Selected reporting period" icon={Gauge} /><StatCard title="Waste collected" value="3,380 kg" note="88% collection rate" icon={CheckCircle2} color="blue" /><StatCard title="Collection efficiency" value="88%" note="Collected vs generated" icon={TrendingUp} color="green" trend="+4.5%" /><StatCard title="Active zones" value="3" note="Indiranagar, Ulsoor, Domlur" icon={MapPin} color="orange" /></section><PagePanel title="Waste Generation and Collection" subtitle="Compare generated waste against collected waste" action={<select value={period} onChange={e => setPeriod(e.target.value)}><option>7 days</option><option>30 days</option><option>4 months</option></select>}><div className="analytics-chart"><ResponsiveContainer width="100%" height="100%"><BarChart data={analyticsData} margin={{ top: 12, right: 18, left: 0, bottom: 0 }}><CartesianGrid strokeDasharray="4 4" vertical={false} stroke="#edf1ed" /><XAxis dataKey="day" /><YAxis /><Tooltip /><Legend /><Bar dataKey="waste" name="Generated (kg)" fill="#269b69" radius={[5, 5, 0, 0]} /><Bar dataKey="collected" name="Collected (kg)" fill="#5a91d4" radius={[5, 5, 0, 0]} /></BarChart></ResponsiveContainer></div></PagePanel><section className="dashboard-grid"><div className="panel zone-panel"><div className="panel-heading"><div><h3>Area-wise bin distribution</h3><p>Registered bins by demonstration zone</p></div></div><div className="zone-list">{areaData.map((a, i) => <div className="zone-row" key={a.area}><div className="zone-name"><strong>{a.area}</strong><span>{a.bins} bins</span></div><div className="zone-track"><div className={`zone-progress progress-${i}`} style={{ width: `${a.bins / 42 * 100}%` }} /></div></div>)}</div></div><div className="panel zone-panel"><div className="panel-heading"><div><h3>Performance summary</h3><p>Demonstration indicators</p></div></div><div className="performance-list"><div><span>Collection completion</span><strong>88%</strong></div><div><span>Sensor availability</span><strong>96%</strong></div><div><span>Complaint resolution</span><strong>75%</strong></div><div><span>Fleet availability</span><strong>89%</strong></div></div></div></section></>
}
function SettingsPage() {
  const [notifications, setNotifications] = useState({ critical: true, warning: true, complaints: true, daily: false })
  const [profile, setProfile] = useState({ name: 'Municipal Admin', email: 'admin@ecotrack.demo' })
  const [saved, setSaved] = useState(false)
  const toggle = key => { setNotifications(old => ({ ...old, [key]: !old[key] })); setSaved(false) }
  return <><section className="stats-grid"><StatCard title="System status" value="Operational" note="All demo modules available" icon={CheckCircle2} color="green" /><StatCard title="Admin role" value="Administrator" note="Municipal control centre" icon={ShieldCheck} color="blue" /><StatCard title="Notification rules" value={Object.values(notifications).filter(Boolean).length} note="Rules currently enabled" icon={Bell} color="orange" /><StatCard title="Platform" value="EcoTrack" note="Smart city prototype" icon={Recycle} /></section><section className="settings-grid"><div className="panel settings-panel"><div className="panel-heading"><div><h3>Administrator profile</h3><p>Manage the display details for this demo account</p></div><UserRound size={20} /></div><label className="field-label">Display name<input value={profile.name} onChange={e => { setProfile({ ...profile, name: e.target.value }); setSaved(false) }} /></label><label className="field-label">Email address<input type="email" value={profile.email} onChange={e => { setProfile({ ...profile, email: e.target.value }); setSaved(false) }} /></label></div><div className="panel settings-panel"><div className="panel-heading"><div><h3>Notification preferences</h3><p>Choose which updates appear in the control centre</p></div><Bell size={20} /></div>{[['critical', 'Critical bin alerts', 'Immediate overflow and critical-level updates'], ['warning', 'Warning-level alerts', 'Bins approaching collection threshold'], ['complaints', 'Citizen complaint updates', 'New and updated citizen complaints'], ['daily', 'Daily summary', 'Daily operations summary']].map(([key, title, desc]) => <label className="setting-toggle" key={key}><span><strong>{title}</strong><small>{desc}</small></span><input type="checkbox" checked={notifications[key]} onChange={() => toggle(key)} /></label>)}</div></section><div className="settings-save"><span>{saved ? 'Settings saved for this session.' : 'Changes are stored in this browser session only.'}</span><button className="action-button" onClick={() => setSaved(true)}><Save size={16} /> Save settings</button></div></>
}

function App() {
  const [activePage, setActivePage] = useState('Overview')
  const [search, setSearch] = useState('')
  const [area, setArea] = useState('All areas')
  const [mobileOpen, setMobileOpen] = useState(false)
  const [showNotifications, setShowNotifications] = useState(false)
  const filteredBins = useMemo(() => bins.filter(bin => `${bin.id} ${bin.area} ${bin.location}`.toLowerCase().includes(search.toLowerCase()) && (area === 'All areas' || bin.area === area)), [search, area])
  const normal = bins.filter(b => b.status === 'Normal').length
  const warning = bins.filter(b => b.status === 'Warning').length
  const critical = bins.filter(b => b.status === 'Critical').length
  const offline = bins.filter(b => !b.online).length
  const handleNavigation = page => { setActivePage(page); setMobileOpen(false); setSearch(''); setArea('All areas'); setShowNotifications(false) }
  const descriptions = {
    Overview: 'Monitor smart bins, collection activity and city-wide waste operations.',
    'Smart Bins': 'Monitor fill levels, sensor connections and individual smart-bin conditions.',
    'City Map': 'Explore smart-bin locations and their current collection status across Bengaluru.',
    'Collection Alerts': 'Review critical, warning and offline-bin alerts and track their resolution.',
    'Truck Overview': 'Track collection vehicles, drivers, assigned routes and vehicle availability.',
    'Citizen Complaints': 'Review citizen reports and update complaint resolution progress.',
    'Collection History': 'View previous waste collections, dates, bins, trucks and recorded weights.',
    Analytics: 'Understand waste trends, area-wise distribution and collection performance.',
    Settings: 'Manage administrator details and municipal platform notification preferences.'
  }
  return <div className="app-shell">
    <style>{pageStyles}</style>
    {mobileOpen && <button className="mobile-backdrop" onClick={() => setMobileOpen(false)} aria-label="Close menu" />}
    <aside className={`sidebar ${mobileOpen ? 'sidebar-open' : ''}`}>
      <div className="brand"><div className="brand-icon"><Recycle size={25} /></div><div><h2>EcoTrack</h2><span>SMART CITY PLATFORM</span></div><button className="close-sidebar" onClick={() => setMobileOpen(false)}><X size={19} /></button></div>
      <div className="sidebar-section"><p className="nav-heading">MAIN MENU</p>{navigation.map(item => { const Icon = item.icon; return <button key={item.label} className={`nav-item ${activePage === item.label ? 'active' : ''}`} onClick={() => handleNavigation(item.label)}><Icon size={19} /><span>{item.label}</span>{item.label === 'Collection Alerts' && <span className="nav-count">{critical + warning}</span>}</button> })}</div>
      <div className="sidebar-bottom"><div className="support-card"><div className="support-icon"><ShieldCheck size={20} /></div><strong>Municipal Control Centre</strong><p>Monitoring Bengaluru demonstration zones.</p></div><button className={`nav-item ${activePage === 'Settings' ? 'active' : ''}`} onClick={() => handleNavigation('Settings')}><Settings size={19} /><span>Settings</span></button><div className="admin-profile"><div className="avatar">BA</div><div><strong>Municipal Admin</strong><span>BBMP • Administrator</span></div><ChevronDown size={16} /></div></div>
    </aside>
    <main className="main-content">
      <header className="topbar"><div className="topbar-left"><button className="menu-button" onClick={() => setMobileOpen(true)}><Menu size={22} /></button><div className="breadcrumb">Municipal Administration <span>/</span><strong>{activePage}</strong></div></div><div className="topbar-actions"><div className="system-status"><span />System operational</div><button className="notification-button" onClick={() => setShowNotifications(v => !v)} aria-label="Notifications"><Bell size={20} /><i /></button>{showNotifications && <div className="notification-popover"><strong>Notifications</strong><p>2 critical bins need collection attention.</p><p>1 sensor is currently offline.</p></div>}<div className="top-date"><CalendarDays size={17} />20 December 2026</div></div></header>
      <div className="page-content"><section className="welcome-row"><div><div className="eyebrow"><Building2 size={15} />BENGALURU MUNICIPAL OPERATIONS</div><h1>{activePage === 'Overview' ? 'Municipal Overview' : activePage}</h1><p>{descriptions[activePage]}</p></div><div className="demo-label"><span />DEMO DATA · SIMULATED SENSORS</div></section>
        {activePage === 'Overview' && <OverviewPage normal={normal} warning={warning} critical={critical} offline={offline} onViewBins={() => handleNavigation('Smart Bins')} />}
        {activePage === 'Smart Bins' && <SmartBinsPage filteredBins={filteredBins} search={search} setSearch={setSearch} area={area} setArea={setArea} />}
        {activePage === 'City Map' && <CityMapPage />}
        {activePage === 'Collection Alerts' && <AlertsPage />}
        {activePage === 'Truck Overview' && <TruckPage />}
        {activePage === 'Citizen Complaints' && <ComplaintsPage />}
        {activePage === 'Collection History' && <HistoryPage />}
        {activePage === 'Analytics' && <AnalyticsPage />}
        {activePage === 'Settings' && <SettingsPage />}
        <footer className="page-footer"><span><Leaf size={15} />EcoTrack Municipal Platform</span><span>Academic prototype · Not an official BBMP system</span></footer>
      </div>
    </main>
  </div>
}
export default App
