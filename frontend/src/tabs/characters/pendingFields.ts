/**
 * The character detail's CHANGE BUFFER — one local draft, one explicit Save.
 *
 * Every field of a character sheet used to write through the moment it lost
 * focus: the name on blur, the appearance prompt on blur, a select the instant
 * it changed. Filling in a new character — a dozen fields of one thought — was
 * a dozen requests and a dozen toasts, each one a point at which half a sheet
 * was already stored, and there was no way back from a typo except typing the
 * old value again. The edits collect here now and go out together when the
 * toolbar's Save is pressed.
 *
 * WHY THIS IS ITS OWN MODULE and not `tabs/props/pendingFields`, which does the
 * same job for a prop: the shapes agree, the TARGETS do not. A prop batches
 * into ONE route (`/world/props/{id}/bulk`) whose body has two halves; a
 * character has no batch route at all — its stores are six separate endpoints
 * (`/profile`, `/config`, `/outfit-imagegen`, `/body-slots/{slot}`,
 * `/home-location`, `/skills/{skill}`), each with a body of its own. So
 * the target vocabulary, the body shape and the number of requests a Save
 * produces are all different, and a shared module would have been a union with
 * half of it inert on either side. The two laws they DO share ("the last thing
 * decided about a target", "the draft laid over the server's values so a
 * refetch cannot eat unsaved work") are stated once in each and read the same.
 *
 * THE RULES, each one a case somebody actually produces:
 *
 * - Type a name, then an age, then pick a gender, then Save → ONE request to
 *   `/profile` carrying three fields. `queueFields` MERGES the patch into what
 *   the target already has.
 * - Type an age, then type it again → one field, the last value. Within one
 *   field the last write wins.
 * - A profile field and a config field edited together → two requests, one per
 *   store, because that is how many stores were touched — never one request per
 *   field.
 * - `status_effects` is ONE profile field whose value happens to be an object:
 *   the form merges the whole map and queues it under that single key, so two
 *   edited effects are one pending field, exactly as one `/profile` request
 *   carrying one key is what they produce.
 *
 * - Home place and home room are ONE decision in one request: the route clears
 *   what it is not told, so both always travel together and count as one.
 *
 * WHAT IS NOT IN THE BUFFER, deliberately: everything that moves a FILE or runs
 * a pipeline — rendering, uploading, meshing, deleting, the template switch,
 * the memory verbs. A draft of those would be a promise about files that do not
 * exist yet. They stay immediate.
 *
 * The module is PURE: every function returns a new Map and touches no state of
 * its own, which is what makes it safe as React state.
 */

import { sameValue } from '../../lib/recordDraft'

/** One target's pending fields — `{name, age, …}` for the profile store,
 *  `{chat_mode, …}` for the config store. */
export type FieldPatch = Record<string, unknown>

/** target key → the fields decided about it so far. */
export type PendingFields = ReadonlyMap<string, FieldPatch>

/** The character profile store (`POST /characters/{n}/profile {fields}`). */
export const PROFILE_TARGET = 'profile'
/** The per-character config store (`POST /characters/{n}/config {fields}`). */
export const CONFIG_TARGET = 'config'
/** The image-generation override record (`PUT /characters/{n}/outfit-imagegen`).
 *  That route takes a PARTIAL record (keys left out keep their stored value),
 *  so its patch is the body — the edited keys only. */
export const IMAGEGEN_TARGET = 'imagegen'

/** One body slot's values (`POST /characters/{n}/body-slots/{slot} {values}`).
 *  Each slot is its own request, so each slot is its own target. */
export function bodyTarget(slotId: string): string {
  return `body:${slotId}`
}

/** Home place and room (`POST /characters/{n}/home-location`), always both. */
export const HOME_TARGET = 'home'
export interface HomePlace { home_location: string; home_room: string }

/** One skill's settings (`POST /characters/{n}/skills/{skill} {config}`), without its on/off switch. */
export function skillTarget(skillId: string): string {
  return `skill:${skillId}`
}

/** The slot id behind a body target key, or '' for anything else. */
function bodySlotId(target: string): string {
  return target.startsWith('body:') ? target.slice(5) : ''
}

/** Shared empty patch — a stable identity, so a `targetPatch` of a target that
 *  holds nothing does not invalidate a memo on every render. */
const NO_FIELDS: FieldPatch = Object.freeze({})

export function emptyFields(): PendingFields {
  return new Map<string, FieldPatch>()
}

/**
 * How many FIELDS are waiting — the number in the Save button.
 *
 * Fields, not targets: "Save (5)" for five edited fields says how much unsaved
 * work there is, while a count of targets would say "1" for a whole sheet
 * rewritten. The imagegen target counts like the others — its sections queue
 * one key per edit.
 */
export function pendingFieldCount(buf: PendingFields): number {
  let n = 0
  for (const [target, patch] of buf) {
    n += target === HOME_TARGET ? 1 : Object.keys(patch).length
  }
  return n
}

/** Is anything waiting? The dirty flag behind the guards. */
export function isFieldsDirty(buf: PendingFields): boolean {
  return pendingFieldCount(buf) > 0
}

/**
 * Remember these fields for this target. The patch is MERGED into what the
 * target already holds — a later edit of another field must not drop the
 * earlier one — and within one field the last value wins.
 */
export function queueFields(buf: PendingFields, target: string,
  patch: FieldPatch): PendingFields {
  const next = new Map(buf)
  next.set(target, { ...(buf.get(target) || {}), ...patch })
  return next
}

/** The same for a target whose stored values the caller holds: a field set back to its stored value is not pending. */
export function queueAgainst(buf: PendingFields, target: string,
  patch: FieldPatch, stored: FieldPatch): PendingFields {
  const left = Object.entries({ ...targetPatch(buf, target), ...patch })
    .filter(([key, value]) => !sameValue(value, stored[key]))
  const next = new Map(buf)
  if (left.length) next.set(target, Object.fromEntries(left))
  else next.delete(target)
  return next
}

/** What a number field holds when it is left. `entered` is its text and value when it got the focus: the same text again
 *  is that value, so an empty field nobody filled stays empty. An emptied number is 0, an int takes no fraction. */
export function numberOnLeave(type: 'int' | 'float', text: string, entered: { text: string; value: unknown }): unknown {
  if (text === entered.text) return entered.value
  const num = type === 'float' ? parseFloat(text) : parseInt(text, 10)
  return Number.isNaN(num) ? 0 : num
}

/** Remember home place and room; back to the stored pair is nothing pending. */
export function queueHome(buf: PendingFields, home: HomePlace, stored: HomePlace): PendingFields {
  const next = new Map(buf)
  if (sameValue(home, stored)) next.delete(HOME_TARGET)
  else next.set(HOME_TARGET, { ...home })
  return next
}

/** These targets were stored as they stood in `sent`. What was typed since the save began stays pending. */
export function dropSaved(buf: PendingFields, sent: PendingFields, targets: string[]): PendingFields {
  const next = new Map(buf)
  for (const target of targets) {
    if (!buf.has(target)) continue
    const was = targetPatch(sent, target)
    const now = targetPatch(buf, target)
    const left = target === HOME_TARGET
      ? (sameValue(now, was) ? [] : Object.entries(now))
      : Object.entries(now).filter(([key, value]) => !sameValue(value, was[key]))
    if (left.length) next.set(target, Object.fromEntries(left))
    else next.delete(target)
  }
  return next
}

/**
 * Everything decided about one target so far — the layer a form lays OVER the
 * server's values so a refetch cannot eat unsaved work, and so a field typed
 * away and back shows what is on screen rather than what is stored.
 */
export function targetPatch(buf: PendingFields, target: string): FieldPatch {
  return buf.get(target) || NO_FIELDS
}

/** What one field says RIGHT NOW: the buffered value when the field was
 *  edited, the stored one otherwise. */
export function draftValue<T>(buf: PendingFields, target: string,
  field: string, stored: T): T {
  const patch = buf.get(target)
  return patch && field in patch ? (patch[field] as T) : stored
}

/**
 * The buffer split by STORE — one entry per request the Save has to make.
 *
 * An empty half is left out entirely, so the caller sends what actually
 * changed and nothing else: no `/config` request for a sheet where only
 * profile fields were touched.
 */
export function toSaveBody(buf: PendingFields): {
  profile?: FieldPatch
  config?: FieldPatch
  imagegen?: FieldPatch
  body?: Record<string, FieldPatch>
  home?: FieldPatch
  skills?: Record<string, FieldPatch>
} {
  const out: {
    profile?: FieldPatch
    config?: FieldPatch
    imagegen?: FieldPatch
    body?: Record<string, FieldPatch>
    home?: FieldPatch
    skills?: Record<string, FieldPatch>
  } = {}
  const body: Record<string, FieldPatch> = {}
  const skills: Record<string, FieldPatch> = {}
  for (const [target, patch] of buf) {
    if (!Object.keys(patch).length) continue
    if (target === PROFILE_TARGET) { out.profile = patch; continue }
    if (target === CONFIG_TARGET) { out.config = patch; continue }
    if (target === IMAGEGEN_TARGET) { out.imagegen = patch; continue }
    if (target === HOME_TARGET) { out.home = patch; continue }
    if (target.startsWith('skill:')) { skills[target.slice(6)] = patch; continue }
    const slot = bodySlotId(target)
    if (slot) body[slot] = patch
  }
  if (Object.keys(body).length) out.body = body
  if (Object.keys(skills).length) out.skills = skills
  return out
}
