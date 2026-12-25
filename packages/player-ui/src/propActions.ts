import { apiGet, apiPost } from './api'

/** Exact identity from Core's offer; clients never synthesize furniture targets. */
export interface PropActionTarget {
  location_id: string
  room_id: string
  placement_id: string
  variant_uid: string
}
export interface PropActionChoice {
  partner?: string
  enabled: boolean
  reason: string
  /** The server's own words for this refusal (the clothes in the way of a contact clip), already in the
   *  player's language — shown instead of the code's generic sentence (`propActionReason`). */
  reason_text?: string
}
export interface PropActionEffect {
  id: string
  target: 'actor' | 'partner' | 'both'
  type: string
  when: 'start' | 'success' | 'active'
  stat?: string
  amount?: number
  mood?: string
  condition_id?: string
  duration_game_s?: number
  repeat?: string
}
export interface PropActionOffer {
  prop_label: string
  /** Metres from the actor to the piece's nearest place; null without a position. */
  distance_m: number | null
  action_id: string
  definition_revision: string
  placement_id: string
  variant_uid: string
  target: PropActionTarget
  label: string
  description: string
  enabled: boolean
  reason: string
  /** See `PropActionChoice.reason_text`. */
  reason_text?: string
  required_partner: boolean
  available_targets: Array<PropActionChoice & { partner: string }>
  /** How many people the action takes, the actor included (1 solo, 2 pair, 3..5 group). */
  participants: number
  /** A group action (participants > 2): the people in the room who can be
   *  picked; whether one exact choice fits is `checkPropAction`. */
  candidates?: string[]
  effects: PropActionEffect[]
  /** The action's pose has a finale clip (schnittstellen-3d § A8c) — the chip is marked. */
  finale?: boolean
}
/** One participant's gauge of a running action, 0..100 — a package's
 *  (provider `scene.meters`); `label` empty = the neutral word. */
export interface PropActionMeter {
  name: string
  value: number
  /** fill rate in points per REAL second (0 = not filling, or a frozen world) —
   *  the HUD carries `value` forward with it between two reads */
  rate?: number
  label: string
  /** the person may hold this gauge back (`holdPropActionMeter`) / does so now */
  holdable?: boolean
  held?: boolean
}
/** The viewer's ALT halves in a running action with others (G6): what its
 *  clip role may play instead of its own half. Option `id` "" = the role's
 *  own half; `current` the one playing now. */
export interface PropActionAlt {
  current: string
  options: { id: string; label: string }[]
}
export interface PropActionDeparture {
  stand_yaw_deg?: number | null
  seat: [number, number]
  stand: [number, number]
  exit_clip: string
  exit_s: number
}
export interface PropActionMotion {
  execution_id: string
  journey_id: string
  room_id: string
  floor_y: number | null
  waypoints: [number, number][]
  paces_m_s_real: (number | null)[] | null
  departure: PropActionDeparture | null
  access: { x: number; y: number; z: number; yaw: number }
  anchor: { x: number; y: number; z: number; yaw: number; root_offset: number; place_id: string; slot: number }
  entry: { mode: 'bridge' | 'direct'; kind: string; pose_key: string; duration_s: number } | null
  height_cm: number | null
  /** The clip role this figure plays (a..e; null for a solo action). */
  role: 'a' | 'b' | 'c' | 'd' | 'e' | null
}
export interface PropActionResult {
  execution_id: string
  status: string
  reason: string
  /** See `PropActionChoice.reason_text` (a run that failed at the answer). */
  reason_text?: string
  motion?: PropActionMotion | PropActionDeparture | null
  effects?: Record<string, unknown>
}
/** Private lifecycle DTO: only GET /play/prop-actions/state may supply this. */
export interface PropActionExecution extends PropActionResult {
  action_id: string
  definition_revision: string
  target: PropActionTarget
  actor: string
  /** The invitees in invitation order; empty for a solo action. */
  members: string[]
  /** Whose view this row is. */
  viewer: string
  phase: string
  phase_label: string
  label: string
  /** Physical roles: clip role (a..e) -> name, name -> access role. */
  roles: {
    clip: Record<string, string>
    access: Record<string, string>
  }
  can_respond: boolean
  can_cancel: boolean
  /** The held pose has a finale clip. */
  has_finale?: boolean
  /** Gauges of the participants, one bar each. */
  meters?: PropActionMeter[]
  /** The viewer's alt halves while active; null/missing = its role has none. */
  alt?: PropActionAlt | null
  /** The viewer's side of the run. */
  own_role?: 'actor' | 'partner'
  /** Runs with others: "ask" = every invitee consents first, "react" = a pair starts and the partner reacts. */
  consent?: '' | 'ask' | 'react'
  /** While it waits: each invitee's answer so far. */
  consents?: Record<string, 'pending' | 'yes'>
  /** The invitee whose "no" ended it. */
  declined_by?: string
  /** A react run's partner reaction: pending / accepted / resisted / timeout / player / none. */
  reaction?: string
  /** The partner of a react run that has not begun may push it away. */
  can_resist?: boolean
}
export interface PropActionState {
  incoming: PropActionExecution[]
  outgoing: PropActionExecution[]
  current: PropActionExecution[]
  recent_results: PropActionExecution[]
}

/** Presentation only: preserve Core's exact partner verdict, never auto-pick one. */
export function propActionChoices(offer: PropActionOffer): PropActionChoice[] {
  if (!offer.required_partner) return [{ enabled: offer.enabled, reason: offer.reason, reason_text: offer.reason_text }]
  return offer.available_targets.length ? offer.available_targets
    : [{ enabled: false, reason: offer.reason, reason_text: offer.reason_text }]
}

export interface PropActionSnapshot { offers: PropActionOffer[]; state: PropActionState }
let hosted = false
let hostSnapshot: PropActionSnapshot | null = null
const hostListeners = new Set<() => void>()
/** The scene owns reads in an embedded HUD; snapshots cross the existing state bridge. */
export function setPropActionHost(on: boolean): void {
  hosted = on; hostSnapshot = null
  for (const listener of hostListeners) listener()
}
export function isPropActionHosted(): boolean { return hosted }
export function getHostedPropActions(): PropActionSnapshot | null { return hostSnapshot }
export function publishHostedPropActions(snapshot: PropActionSnapshot | null): void {
  hostSnapshot = snapshot
  for (const listener of hostListeners) listener()
}
export function subscribeHostedPropActions(listener: () => void): () => void {
  hostListeners.add(listener)
  return () => { hostListeners.delete(listener) }
}

let pollPeriodMs = 3000
export function setPropActionPollPeriod(ms: number): void { pollPeriodMs = Math.max(3000, ms) }
function cachedRead<T>(load: () => Promise<T>) {
  let pending: Promise<T> | null = null, value: T, hasValue = false
  let started = -Infinity, generation = 0, failed = false, failure: unknown
  return {
    invalidate(coalescePending = false) {
      if (coalescePending && pending) return
      generation++; hasValue = false; failed = false
    },
    async read(): Promise<T> {
      const epoch = generation
      if (pending) {
        try {
          const answer = await pending
          return epoch === generation && hasValue ? answer : this.read()
        } catch (error) {
          // An invalidated flight cannot spend the new room's read, even when it fails.
          if (epoch === generation && failed) throw error
          return this.read()
        }
      }
      const now = Date.now()
      if (now - started < pollPeriodMs) {
        if (hasValue) return value
        if (failed) throw failure
      }
      started = now
      const request = load()
      pending = request
      try {
        const answer = await request
        if (epoch === generation) { value = answer; hasValue = true; failed = false }
        return answer
      } catch (error) {
        if (epoch === generation) { failed = true; failure = error; hasValue = false }
        throw error
      } finally { if (pending === request) pending = null }
    },
  }
}
const offersRead = cachedRead(() => apiGet<PropActionOffer[]>('/play/prop-actions'))
const stateRead = cachedRead(() => apiGet<PropActionState>('/play/prop-actions/state'))

/** Room entry bypasses the cadence while preserving in-flight request coalescing. */
export function invalidatePropActionOffers(coalescePending = false): void { offersRead.invalidate(coalescePending) }

const CHANGED = 'prop-actions:changed'
/** Hosts receive mutation answers immediately. An uncorrelated lifecycle notice keeps the read cadence; a change
 *  the player made here without a mutation answer (hold, alt half, wake up, solo pose — source `local`) invalidates
 *  the cached reads like a mutation, so the next read shows it at once. */
export type PropActionSource = 'request' | 'respond' | 'cancel' | 'local'
export function onPropActionChanged(listener: (requestId?: string, result?: PropActionResult, source?: PropActionSource) => void): () => void {
  const changed = (event: Event) => {
    const detail = (event as CustomEvent<{ request_id?: string; result?: PropActionResult; source?: PropActionSource }>).detail
    listener(detail?.request_id, detail?.result, detail?.source)
  }
  window.addEventListener(CHANGED, changed)
  return () => window.removeEventListener(CHANGED, changed)
}
export function notifyPropActionChanged(requestId?: string, result?: PropActionResult, source?: PropActionSource): void {
  if (requestId !== undefined || source === 'local') {
    offersRead.invalidate(); stateRead.invalidate()
  }
  window.dispatchEvent(new CustomEvent(CHANGED, { detail: { request_id: requestId, result, source } }))
}
/** The player changed their own prop-action state here (hold, alt half, wake up, solo pose): every reader — this
 *  window's and, through the HUD bridge, the scene's — reads fresh. */
export function notifyLocalPropActionChange(): void {
  notifyPropActionChanged(undefined, undefined, 'local')
}
export function getPropActions(): Promise<PropActionOffer[]> {
  return hosted ? Promise.resolve(hostSnapshot?.offers ?? []) : offersRead.read()
}
export function getPropActionState(): Promise<PropActionState> {
  return hosted ? Promise.resolve(hostSnapshot?.state ?? { incoming: [], outgoing: [], current: [], recent_results: [] }) : stateRead.read()
}
let preparation: ((requestId: string, target?: PropActionTarget) => Promise<void>) | null = null
// Transport correlation only, not an execution identity or server request nonce.
const preparationSession = Math.random().toString(36).slice(2)
let preparationSequence = 0
/** One host owns the position-writer barrier; standalone frontend needs none. */
export function setPropActionPreparation(handler: (requestId: string, target?: PropActionTarget) => Promise<void>): () => void {
  preparation = handler
  return () => { if (preparation === handler) preparation = null }
}
async function mutate(path: string, body: unknown): Promise<PropActionResult> {
  const requestId = `${preparationSession}:${++preparationSequence}`
  let result: PropActionResult | undefined
  try {
    const payload = body as { target?: PropActionTarget; execution_id?: string }
    const target = payload.target ?? (path.endsWith('/respond')
      ? hostSnapshot?.state.incoming.find(row => row.execution_id === payload.execution_id)?.target : undefined)
    await preparation?.(requestId, target)
    result = await apiPost<PropActionResult>(path, body)
    return result
  } catch (error) {
    const execution = body as { execution_id?: string }
    result = { execution_id: execution.execution_id ?? '', status: 'failed', reason: String(error) }
    throw error
  } finally {
    // Invalidation releases the host's position barrier even after a refusal.
    // It is never a statement that a request adopted a place or succeeded.
    notifyPropActionChanged(requestId, result, path.slice(path.lastIndexOf('/') + 1) as PropActionSource)
  }
}
/** How a pair action begins, chosen per request: "ask" the partner first, or
 *  "react" — it starts at once and the partner reacts (may push it away). */
export type PropActionConsent = 'ask' | 'react'
/** ``members``: the invitees in invitation order (none for a solo action). */
export function requestPropAction(actionId: string, target: PropActionTarget, revision: string, members: string[] = [],
  consent?: PropActionConsent): Promise<PropActionResult> {
  return mutate('/play/prop-actions/request', { action_id: actionId, target, revision,
    ...(members.length ? { members } : {}), ...(members.length === 1 && consent === 'react' ? { consent } : {}) })
}
/** Read-only preflight of one exact choice of people (a group action). */
export function checkPropAction(actionId: string, target: PropActionTarget, revision: string,
  members: string[]): Promise<PropActionChoice> {
  return apiPost<PropActionChoice>('/play/prop-actions/check', { action_id: actionId, target, revision, members })
}
export function respondPropAction(executionId: string, accept: boolean): Promise<PropActionResult> {
  return mutate('/play/prop-actions/respond', { execution_id: executionId, accept })
}
export function cancelPropAction(executionId: string): Promise<PropActionResult> {
  return mutate('/play/prop-actions/cancel', { execution_id: executionId })
}

/** The own avatar plays an alt half of its role ("" = its own half again). */
export async function setPropActionAlt(executionId: string, alt: string): Promise<void> {
  await apiPost('/play/prop-actions/alt', { execution_id: executionId, alt })
  notifyLocalPropActionChange()
}

/** The own avatar holds its gauge back in a running action (or lets go). */
export async function holdPropActionMeter(executionId: string, hold: boolean): Promise<void> {
  await apiPost('/play/prop-actions/hold', { execution_id: executionId, hold })
  notifyLocalPropActionChange()
}
