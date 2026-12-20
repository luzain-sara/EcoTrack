// What an official sees and may do about a complaint's truck dispatch. Pure functions (no React,
// no network) so the rules can be tested. The server enforces every rule again.
import { errorMessage } from './api'

/**
 * Turns a failed request into { message, code, kind, retryable, uncertain, fromDispatch }.
 * The backend sends {detail, code, kind, retryable, outcome_uncertain} for failures that involve
 * the truck dispatch service; anything else falls back to the plain sentence.
 *   kind: BUSINESS (they said no) | NETWORK | TIMEOUT | UPSTREAM | AUTH | CONTRACT
 *   uncertain: the action may already have happened, so repeating it is the safe next step.
 */
export function dispatchProblem(error) {
  const data = error?.response?.data
  if (data && typeof data.detail === 'string' && typeof data.kind === 'string') {
    return {
      message: data.detail,
      code: typeof data.code === 'string' ? data.code : 'DISPATCH_ERROR',
      kind: data.kind,
      retryable: Boolean(data.retryable),
      uncertain: Boolean(data.outcome_uncertain),
      fromDispatch: true,
    }
  }
  // The browser could not get an answer from OUR server: we cannot know whether it acted.
  if (error?.code === 'ERR_NETWORK' || error?.code === 'ECONNABORTED') {
    return { message: errorMessage(error) + ' The action may or may not have gone through; reload before repeating it.',
      code: 'CLIENT_NO_ANSWER', kind: 'NETWORK', retryable: true, uncertain: true, fromDispatch: false }
  }
  return { message: errorMessage(error), code: error?.response?.data?.code ?? null, kind: null,
    retryable: false, uncertain: false, fromDispatch: false }
}

/** Run one action at a time: a second click (or a click during a slow request) is ignored, not queued. */
export function singleFlight() {
  let running = false
  return async (action) => {
    if (running) return undefined
    running = true
    try { return await action() } finally { running = false }
  }
}

// A complaint may be rejected / marked duplicate before the collection starts. Mirrors the
// backend table (constants.py): IN_PROGRESS, RESOLVED and the closed states are not cancellable.
export const canReject = (status) => ['SUBMITTED', 'UNDER_REVIEW', 'VERIFIED', 'ASSIGNED'].includes(status)

export const REJECT_WARNING =
  'This complaint was sent for collection. Rejecting it first cancels the truck request and frees the truck\'s reserved space. ' +
  'If the truck is already on its way, or the dispatch service cannot confirm the cancellation, nothing changes and the fleet team has to be asked.'

/**
 * Should the page quietly compare an ASSIGNED complaint with the fleet's own record when it opens?
 * The fleet team can withdraw a truck and nothing is pushed to us, so this is how a reassignment is noticed.
 */
export const shouldAutoCheck = (complaint) =>
  complaint?.status === 'ASSIGNED' && Boolean(complaint?.dispatch?.request_id) && !complaint?.dispatch?.cancellation

/** Show the result of that quiet check only if it found something: the complaint moved, or the two sides disagree. */
export const autoCheckFoundSomething = (before, after) =>
  Boolean(after) && (after.status !== before?.status || after.dispatch?.reconciliation?.consistent === false)

/** The manual "Check fleet status" button: a complaint that holds, or held, a truck request and is still open.
 *  While a cancellation is unfinished the notice above carries its own check button, so this one stays away. */
export const canCheckFleet = (complaint) =>
  Boolean(complaint?.dispatch?.request_id) && !complaint.dispatch.cancellation && ['VERIFIED', 'ASSIGNED', 'IN_PROGRESS'].includes(complaint.status)

/** Banner for a cancellation that was started but not finished (null when there is none or the complaint is closed). */
export function cancellationNotice(complaint) {
  const cancellation = complaint?.dispatch?.cancellation
  if (!cancellation || ['REJECTED', 'DUPLICATE'].includes(complaint.status)) return null
  if (cancellation.status === 'PENDING') {
    return {
      tone: 'warning', canCheck: true,
      title: 'Cancellation not confirmed',
      text: 'The dispatch service has not confirmed that the truck request was cancelled, so this complaint has not been closed. ' +
        'Check the fleet status, or press Reject / Mark duplicate again to retry; repeating it is safe.',
    }
  }
  return {
    tone: 'info', canCheck: false,
    title: 'Truck request cancelled',
    text: 'The dispatch service has cancelled its request. Press Reject (or Mark duplicate) again to finish closing this complaint.',
  }
}

/**
 * What the "Garbage collection" box shows for a VERIFIED complaint.
 *   state: NONE | RECOMMENDED | EXPIRED | NO_TRUCK | UNAVAILABLE | DISCARDED | REASSIGNED | CANCELLING
 */
export function dispatchPanel(complaint) {
  if (complaint?.status !== 'VERIFIED') return null
  const dispatch = complaint.dispatch ?? null
  const truck = dispatch?.truck ?? null
  const outcome = dispatch?.outcome ?? null
  let state = 'NONE'
  if (dispatch?.cancellation) state = 'CANCELLING'
  else if (truck && dispatch.expired) state = 'EXPIRED'
  else if (truck) state = 'RECOMMENDED'
  else if (outcome === 'NO_TRUCK_AVAILABLE') state = 'NO_TRUCK'
  else if (outcome === 'UNAVAILABLE') state = 'UNAVAILABLE'
  else if (outcome === 'REASSIGNED') state = 'REASSIGNED'
  else if (outcome === 'INVALIDATED' || outcome === 'EXPIRED') state = 'DISCARDED'
  const asking = ['NONE', 'NO_TRUCK', 'UNAVAILABLE', 'DISCARDED', 'REASSIGNED'].includes(state)
  return {
    state,
    message: state === 'EXPIRED'
      ? 'This recommendation has expired. Request a new one before approving.'
      : (dispatch?.message ?? null),
    reasons: state === 'NO_TRUCK' ? (dispatch?.rejected ?? []) : [],
    // Approve exists ONLY for a fresh recommendation: an expired or refused one can never be approved by accident.
    canApprove: state === 'RECOMMENDED',
    canRequest: asking,
    requestLabel: state === 'NONE' ? 'Request truck recommendation' : state === 'REASSIGNED' ? 'Request a new truck' : 'Ask again',
    canRefresh: state === 'RECOMMENDED' || state === 'EXPIRED',
    refreshLabel: 'Request a new recommendation',
  }
}
