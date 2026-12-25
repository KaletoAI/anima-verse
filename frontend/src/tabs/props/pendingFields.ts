import { sameValue } from '../../lib/recordDraft'
import type { PropSlotValues, PropVariantGenerator } from './propTypes'
import { waterChanges, type WaterFields } from './waterDraft'

/**
 * The prop detail's CHANGE BUFFER — one local draft, one explicit Save.
 *
 * Every field of a prop used to write through the moment it lost focus: the
 * name on blur, each of the three metres on blur, the subject on blur, the
 * sink on a debounce, a season chip on click, a marker slider on a debounce.
 * Authoring ONE variant — three metres, a subject, a sink, a season tag, two
 * markers — was seven requests and seven sidecar writes for one thought, and
 * every one of them made the whole tab reload. The edits collect here now and
 * go out in ONE request (`POST /world/props/{id}/bulk`).
 *
 * WHY THIS IS NOT `tabs/map/pendingBuffer`, which does the same job for the
 * map editor: that buffer holds WHOLE OBJECTS and the last one wins — a
 * dragged polygon replaces the polygon before it, and the extra machinery it
 * carries (deletes, client-side temp ids, per-object `updated_at` stamps,
 * per-object rejections) is what drawing a map needs. A prop detail edits
 * FIELDS of records that already exist: the size, then the subject, then a
 * marker of the SAME variant must all survive, so the entries MERGE key by key
 * instead of replacing each other, and nothing here is ever created or deleted
 * by a Save. Sharing one module would have meant a union of two shapes with
 * half of it inert on either side; the two laws they DO share ("the last thing
 * decided about a target", "the draft laid over the server's list so a refetch
 * cannot eat unsaved work") are stated once in each and read the same.
 *
 * THE RULES, each one a case somebody actually produces:
 *
 * - Type a width, then a subject, then drag a marker, then Save → ONE request
 *   carrying three fields of one variant. `queueFields` MERGES the patch into
 *   what the target already has.
 * - Type a width, then type it again → one field, the last value. Within one
 *   field the last write wins, exactly as the map buffer does per object.
 * - The three dims travel as ONE `dims` object, never as three keys: a prop is
 *   scaled uniformly, so the trio is one statement (how big, and what shape) —
 *   and "Save (1)" for one resize is what the admin actually did.
 * - Delete a variant (an immediate operation, see below) → its pending fields
 *   go with its UUID. Surviving targets never shift to another identity.
 * - Actions share the general draft; serialization moves them to the canonical
 *   top-level `actions` field. Bindings share each variant's UUID-keyed patch.
 *
 * - Turn a mesh and turn it back → nothing is waiting: a field that says what
 *   is stored leaves the buffer (`queueFields`, `stored`).
 * - The orientation fix and the water areas live in the variant's model FILE,
 *   but they are fields like any other here: the server writes them under the
 *   same revision. A water area contributes one key per value
 *   (`water:<area>:<name>`, waterDraft.ts), so only what was changed is sent.
 *
 * WHAT IS NOT IN THE BUFFER, deliberately: everything that makes, moves or
 * removes a file. Rendering or uploading a source image, meshing, picking a
 * mesh from the gallery, looking for areas or water in it, and the variant
 * verbs add / delete. A draft of them would be a promise about files that do
 * not exist yet, and the strip's own gallery would be reading a list the server
 * has never heard of. They stay immediate and their reload lands under the
 * draft, which `applyVariantDraft` then puts back on top.
 *
 * The module is PURE: every function returns a new Map and touches no state of
 * its own, which is what makes it testable without React
 * (`scripts/smoke_prop_fields_buffer.mjs`) and safe as React state.
 */

/** One target's pending fields — `{dims, description, …}` for a variant,
 *  `{name, category, tags, sway_factor, slots}` for the prop itself. */
export type FieldPatch = Record<string, unknown>

/** target key → the fields decided about it so far. */
export type PendingFields = ReadonlyMap<string, FieldPatch>

/** The prop's own fields (name / category / tags / sway / slots) live under
 *  this one key — the batch body's `general`. */
export const GENERAL_TARGET = 'general'

/** Stable variant identity, never the recyclable store index. */
export function variantTarget(uid: string): string {
  return `v:${uid}`
}

export function emptyFields(): PendingFields {
  return new Map<string, FieldPatch>()
}

/**
 * How many FIELDS are waiting — the number in the Save button.
 *
 * Fields, not targets: "Save (5)" for five edited fields says how much unsaved
 * work there is, while a count of targets would say "1" for a whole variant
 * rewritten. The dims trio counts as ONE, because it travels as one `dims`
 * object and one resize is one edit.
 */
export function pendingFieldCount(buf: PendingFields): number {
  let n = 0
  for (const patch of buf.values()) n += Object.keys(patch).length
  return n
}

/** Is anything waiting? The dirty flag behind the guards. */
export function isFieldsDirty(buf: PendingFields): boolean {
  return pendingFieldCount(buf) > 0
}

/**
 * Remember these fields for this target. The patch is MERGED into what the
 * target already holds — a later edit of another field must not drop the
 * earlier one — and within one field the last value wins. `stored`: the values
 * the server holds; a field edited back to its own is no edit any more.
 */
export function queueFields(buf: PendingFields, target: string,
  patch: FieldPatch, stored: FieldPatch = {}): PendingFields {
  const fields = { ...(buf.get(target) || {}), ...patch }
  for (const key of Object.keys(patch)) {
    if (key in stored && sameValue(fields[key], stored[key])) delete fields[key]
  }
  const next = new Map(buf)
  if (Object.keys(fields).length) next.set(target, fields)
  else next.delete(target)
  return next
}

const isWater = (field: string) => field.startsWith('water:')

/** The unsaved water values of one variant. */
export function pendingWater(buf: PendingFields, uid: string): WaterFields {
  return Object.fromEntries(Object.entries(buf.get(variantTarget(uid)) || {})
    .filter(([field]) => isWater(field))) as WaterFields
}

/** The variants `waits` have their water found again, their list of areas is empty until then: `stored` with the areas
 *  they had `before`, so that no edit of one conflicts with nothing or is taken for gone. */
export function withWaitingWater(stored: AuthorFields, before: AuthorFields, waits: readonly string[]): AuthorFields {
  const next = new Map(stored)
  for (const target of waits.map(variantTarget)) {
    const water = Object.entries(before.get(target) || {}).filter(([field]) => isWater(field))
    if (water.length && next.has(target)) next.set(target, { ...next.get(target), ...Object.fromEntries(water) })
  }
  return next
}

/** Without the water values of areas that are gone from the stored list: nothing on screen could save or drop them. */
export function dropGoneWater(buf: PendingFields, stored: AuthorFields): PendingFields {
  let next = buf
  for (const [target, patch] of buf) {
    const fields = stored.get(target)
    for (const field of Object.keys(patch)) {
      if (fields && isWater(field) && !(field in fields)) next = dropPendingField(next, target, field)
    }
  }
  return next
}

/**
 * What one field says RIGHT NOW: the buffered value when the field was edited,
 * the stored one otherwise.
 *
 * Every commit compares against THIS and not against the server's value —
 * a field typed away and back must end up with what is on screen, and a
 * comparison against the stored value would let the first edit stand in the
 * buffer while the input shows the second.
 */
export function draftValue<T>(buf: PendingFields, target: string,
  field: string, stored: T): T {
  const patch = buf.get(target)
  return patch && field in patch ? (patch[field] as T) : stored
}

/** Deletion removes only the deleted identity, never renumbers drafts. */
export function dropDeletedVariant(buf: PendingFields,
  uid: string): PendingFields {
  const next = new Map(buf)
  next.delete(variantTarget(uid))
  return next
}

/** The body of one batch save (`POST /world/props/{id}/bulk`). An empty half
 *  is left out entirely, so a body says what it changes and nothing else. */
export function toBulkFieldBody(buf: PendingFields, baseRevision: string): {
  base_revision: string
  actions?: unknown
  general?: FieldPatch
  variants?: Record<string, FieldPatch>
} {
  const body: { base_revision: string; actions?: unknown; general?: FieldPatch;
    variants?: Record<string, FieldPatch> } = { base_revision: baseRevision }
  const variants: Record<string, FieldPatch> = {}
  for (const [target, patch] of buf) {
    if (!Object.keys(patch).length) continue
    if (target === GENERAL_TARGET) {
      const { actions, ...general } = patch
      if ('actions' in patch) body.actions = actions
      if (Object.keys(general).length) body.general = general
    } else if (target.startsWith('v:')) {
      const areas = waterChanges(patch as WaterFields)
      variants[target.slice(2)] = {
        ...Object.fromEntries(Object.entries(patch).filter(([field]) => !isWater(field))),
        ...(areas.length ? { water: areas } : {}),
      }
    }
  }
  if (Object.keys(variants).length) body.variants = variants
  return body
}

/** The variant fields this buffer may carry, spelled the way the server's
 *  batch save spells them. */
interface VariantDraftFields {
  index: number
  uid: string
  dims: { width_m: number; depth_m: number; height_m: number }
  dims_estimated: boolean
  description: string
  ground_offset_m: number
  markers: unknown[]
  seasons: string[]
  generator?: PropVariantGenerator
  target_faces_high?: number | null
  target_faces_low?: number | null
  active: boolean
  area_defaults?: PropSlotValues
  rotation: { x: number; y: number; z: number }
}

/**
 * The variant list as the DRAFT sees it: the server's records with every
 * buffered field laid on top.
 *
 * This is what keeps a refetch from eating unsaved work — and a refetch
 * happens on its own here, because the immediate operations beside the draft
 * (a mesh generated, a variant added) reload the list. The order and every
 * untouched field stay the server's.
 *
 * `dims` MERGES rather than replaces: a patch may name one metre, and the
 * other two are then still the stored ones. A dims patch also clears
 * `dims_estimated` in the draft, because storing a size does exactly that —
 * the hint must not go on claiming the number is a guess the admin just typed
 * over.
 *
 * `face_targets` (v2 E5) is spread the same way, onto the two flat fields the
 * records carry — a nested patch object left on the record would be invisible
 * to every reader of `target_faces_high`. A `null` inside it is a real value:
 * it is how a budget is CLEARED, so it has to reach the draft as null and not
 * be skipped as "nothing said".
 */
export function applyVariantDraft<T extends VariantDraftFields>(
  list: T[], buf: PendingFields): T[] {
  if (!buf.size) return list
  return list.map((v) => {
    const patch = buf.get(variantTarget(v.uid))
    if (!patch || !Object.keys(patch).length) return v
    const out = { ...v, ...patch } as T
    if (patch.dims) {
      out.dims = { ...v.dims, ...(patch.dims as Partial<T['dims']>) }
      out.dims_estimated = false
    }
    if (patch.face_targets) {
      const ft = patch.face_targets as Record<string, number | null>
      if ('target_faces_high' in ft) out.target_faces_high = ft.target_faces_high
      if ('target_faces_low' in ft) out.target_faces_low = ft.target_faces_low
      // The nested patch key itself has no business on a RECORD — it is a
      // batch-body shape, and a reader looking for `target_faces_low` must not
      // find a second, stale copy of it under another name.
      delete (out as Record<string, unknown>).face_targets
    }
    // The same for the water values: who shows the areas lays them on top (`draftRegions`).
    for (const field of Object.keys(patch)) if (isWater(field)) delete (out as Record<string, unknown>)[field]
    return out
  })
}

/** A server snapshot uses the same stable targets as the draft. File/status
 * metadata is deliberately absent: only author fields can overlap local edits. */
export type AuthorFields = ReadonlyMap<string, FieldPatch>

export interface FieldConflict {
  target: string
  field: string
  previous: unknown
  server: unknown
  local: unknown
  missing: boolean
}

/** Compare only locally edited fields. Arrays (especially actions/bindings)
 * are indivisible: never merge two authors' lists by position or label. */
export function fieldConflicts(buf: PendingFields, previous: AuthorFields,
  next: AuthorFields): FieldConflict[] {
  const conflicts: FieldConflict[] = []
  for (const [target, patch] of buf) {
    const before = previous.get(target)
    const after = next.get(target)
    for (const [field, local] of Object.entries(patch)) {
      const oldValue = before?.[field]
      const newValue = after?.[field]
      if (!after || JSON.stringify(oldValue) !== JSON.stringify(newValue)) {
        conflicts.push({ target, field, previous: oldValue, server: newValue,
          local, missing: !after })
      }
    }
  }
  return conflicts
}

/** Resolve one overlap in favour of the server without dropping other edits. */
export function dropPendingField(buf: PendingFields, target: string,
  field: string): PendingFields {
  const next = new Map(buf)
  const patch = { ...next.get(target) }
  delete patch[field]
  if (Object.keys(patch).length) next.set(target, patch)
  else next.delete(target)
  return next
}
