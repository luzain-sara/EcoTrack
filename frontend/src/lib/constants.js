// Keep in sync with backend/app/constants.py
export const CATEGORIES = {
  OVERFLOWING_BIN: 'Overflowing garbage bin',
  UNCOLLECTED_GARBAGE: 'Uncollected garbage',
  MISSED_COLLECTION: 'Missed garbage collection',
  ILLEGAL_DUMPING: 'Illegal dumping',
  ROAD_DUMPING: 'Garbage on the roadside',
  HAZARDOUS_WASTE: 'Hazardous waste',
  OTHER: 'Other waste problem',
}

export const INCIDENT_CATEGORIES = {
  SUSPICIOUS_OBJECT: 'Suspicious object',
  POSSIBLE_HUMAN_REMAINS: 'Possible human remains',
  BIOMEDICAL_WASTE: 'Biomedical waste (syringes, medical waste)',
  CHEMICAL_HAZARD: 'Chemical hazard',
  OTHER: 'Other serious concern',
}

export const STATUSES = [
  'SUBMITTED', 'UNDER_REVIEW', 'VERIFIED', 'ASSIGNED',
  'IN_PROGRESS', 'RESOLVED', 'REJECTED', 'DUPLICATE',
]

export const INCIDENT_STATUSES = ['SUBMITTED', 'UNDER_REVIEW', 'REFERRED', 'CLOSED', 'REJECTED']

export const AREAS = [
  'Banashankari', 'Basavanagudi', 'BTM Layout', 'Electronic City', 'HSR Layout', 'Hebbal',
  'Indiranagar', 'Jayanagar', 'JP Nagar', 'Koramangala', 'Malleshwaram', 'Marathahalli',
  'Rajajinagar', 'Shivaji Nagar', 'Whitefield', 'Yelahanka',
]

export const MAX_IMAGE_MB = 5

export const label = (value) =>
  value ? value.charAt(0) + value.slice(1).toLowerCase().replaceAll('_', ' ') : ''

export const formatDate = (value) =>
  value ? new Date(value).toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short' }) : '—'
