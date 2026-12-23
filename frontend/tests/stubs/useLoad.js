// Stands in for the network: returns sample data shaped like the API responses
const when = '2026-12-10T10:00:00+00:00'

const complaint = {
  id: 'c1', tracking_id: 'BLR-CMP-1001', category: 'OVERFLOWING_BIN', description: 'Bin is overflowing',
  address: 'MG Road', area: 'Shivaji Nagar', latitude: 12.97, longitude: 77.6, status: 'VERIFIED',
  created_at: when, updated_at: when, priority: 'HIGH', citizen: { full_name: 'Asha', phone: '99999' },
}
const complaintDetail = {
  ...complaint, bin_id: 'BIN-001', images: [{ id: 'i1', url: 'https://example.test/a.png' }],
  history: [{ id: 1, event_type: 'STATUS_CHANGE', new_status: 'VERIFIED', created_at: when, is_internal: false }],
  bin_info: { label: 'Sample bin', fill_level_percent: 92, weight_kg: 41, is_mock: true },
  collection: null,
  dispatch: { request_id: 'MOCK-1', approved: false, truck: { registration: 'KA-01-MOCK-0001', is_mock: true } },
}
const incident = {
  id: 'n1', tracking_id: 'BLR-INC-101', category: 'SUSPICIOUS_OBJECT', address: 'Market Road',
  area: null, status: 'UNDER_REVIEW', immediate_danger: true, created_at: when, updated_at: when,
}
const incidentDetail = {
  ...incident, description: 'A sealed box', latitude: 12.97, longitude: 77.6, history: [],
  reporter: { full_name: 'Asha', phone: '99999' }, evidence_url: null, referral: null, referral_reference: null,
}

function sample(url) {
  if (url.startsWith('/complaints/my/stats')) {
    return { total: 7, pending: 2, under_review: 1, in_progress: 1, resolved: 3, closed_without_action: 0 }
  }
  if (url.startsWith('/complaints/my')) return [complaint]
  if (url.startsWith('/complaints/')) return complaintDetail
  if (url.startsWith('/admin/complaints')) return { items: [complaint], total: 1 }
  if (url.startsWith('/incidents/my') || url.startsWith('/admin/incidents')) return [incident]
  if (url.startsWith('/incidents/')) return incidentDetail
  if (url.startsWith('/smart-bins/analytics')) {
    return globalThis.__BINS_ANALYTICS || { window_days: 7, sampled: false, summary: { bins_total: 0, bins_online: 0, bins_offline: 0, bins_no_data: 0, critical: 0, warning: 0, normal: 0, open_alerts: 0, average_fill_percent: null, collections_detected: 0 }, bins: [], daily: [] }
  }
  if (url.startsWith('/notifications')) {
    return { unread_count: 1, items: [{ id: 'x', title: 'Complaint verified', message: 'm', is_read: false, created_at: when }] }
  }
  throw new Error(`No sample data for ${url}`)
}

export function useLoad(url) {
  // a test can force one response, e.g. an empty list or a 404
  if (globalThis.__useLoadOverride) return { reload() {}, setData() {}, loading: false, data: null, error: '', ...globalThis.__useLoadOverride }
  return { data: sample(url), error: '', loading: false, reload() {}, setData() {} }
}
