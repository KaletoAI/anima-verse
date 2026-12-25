/**
 * The PLACES in the map's draft: where they stand, how they are turned, whether they are on the map and how far they
 * reach. They wait in a buffer beside the terrain, height and prop buffers and go with the map's one Save, through
 * `POST /world/locations/placements`.
 *
 * An entry holds only what was changed, never the record: the rest of a place (its floor plan above all) belongs to the
 * place editor. The draft is laid over the loaded list for drawing (`applyPlaces`), so a refetch never eats it.
 *
 * The stamp of an entry is the revision its BOUNDARY was drawn on. A boundary somebody else changed since is refused;
 * a position has no revision, the last one stands.
 *
 * Pure like `pendingBuffer`; checked by `scripts/smoke_place_draft.mjs`.
 */
import { dropPending, type BulkRejection, type PendingEntry, type PendingMap } from './pendingBuffer'
import type { EditorLocation } from './mapTypes'
import type { BoundaryGate } from '../world/boundaryApi'

export interface PlaceChange {
  id: string
  pos_x?: number
  pos_z?: number
  yaw_deg?: number
  /** Take it off the map; never together with a position. */
  unplace?: true
  /** LOCAL metres around the pin, as the field is stored. */
  boundary?: Array<[number, number]>
  /** The gates on that boundary; always beside it, because they name its sides. */
  gates?: BoundaryGate[]
}
export type PlaceBuffer = PendingMap<PlaceChange>

/** One place as the server holds it after a save. */
export type SavedPlace = Pick<EditorLocation, 'id' | 'pos_x' | 'pos_z' | 'yaw_deg' | 'map3d' | 'revision'>
export interface PlacementsResp { saved?: SavedPlace[]; rejected?: BulkRejection[]; gates_removed?: number }

const onMap = (loc: EditorLocation) => typeof loc.pos_x === 'number' && typeof loc.pos_z === 'number'
const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b)

/** The change without what the server holds already; null = nothing is left of it. */
function rest(stored: EditorLocation, change: PlaceChange): PlaceChange | null {
  const out = { ...change }
  if (out.pos_x === stored.pos_x && out.pos_z === stored.pos_z) { delete out.pos_x; delete out.pos_z }
  if (out.yaw_deg === (stored.yaw_deg || 0)) delete out.yaw_deg
  if (out.unplace && !onMap(stored)) delete out.unplace
  if (out.boundary && same(out.boundary, stored.map3d?.boundary) && same(out.gates || [], stored.map3d?.boundary_openings || [])) {
    delete out.boundary
    delete out.gates
  }
  return Object.keys(out).length > 1 ? out : null
}

/** One more edit of a place. `stored` is its record as LOADED, without the draft. While a Save of this place runs
 *  (`underway`) nothing counts as "as it is stored": the record is about to change, and `settlePlaces` compares. */
export function changePlace(buf: PlaceBuffer, stored: EditorLocation, patch: Omit<PlaceChange, 'id'>, underway = false): PlaceBuffer {
  const prev = buf.get(stored.id)
  // A place that only the draft had put on the map goes back to the tray as it is stored.
  if (patch.unplace && !onMap(stored) && !underway) return dropPending(buf, stored.id)
  const next: PlaceChange = { ...prev?.obj, ...patch, id: stored.id }
  if (patch.unplace) { delete next.pos_x; delete next.pos_z; delete next.yaw_deg }
  else if (patch.pos_x !== undefined || patch.yaw_deg !== undefined) delete next.unplace
  const obj = underway ? next : rest(stored, next)
  if (!obj) return dropPending(buf, stored.id)
  const entry: PendingEntry<PlaceChange> = {
    op: 'upsert', obj, tempId: '', stamp: prev?.obj.boundary ? prev.stamp : stored.revision || '',
  }
  return new Map(buf).set(stored.id, entry)
}

/** The width the server derives from a boundary: the wider side of its box. */
function widthOf(ring: Array<[number, number]>): number {
  const side = (axis: 0 | 1) => Math.max(...ring.map((p) => p[axis])) - Math.min(...ring.map((p) => p[axis]))
  return Math.round(Math.max(side(0), side(1)) * 100) / 100
}

/** The loaded list as the draft sees it. */
export function applyPlaces(list: EditorLocation[], buf: PlaceBuffer): EditorLocation[] {
  if (!buf.size) return list
  return list.map((loc) => {
    const change = buf.get(loc.id)?.obj
    if (!change) return loc
    const { boundary, gates, unplace, ...position } = change
    const out: EditorLocation = { ...loc, ...position }
    if (unplace) { out.pos_x = null; out.pos_z = null }
    if (boundary) {
      out.map3d = { ...loc.map3d, boundary, plan_width_m: widthOf(boundary), boundary_openings: gates?.length ? gates : undefined }
      delete out.boundary_problems   // they are about the stored one
    }
    return out
  })
}

/** The request body. A turned place names its position too: the server never reads a missing one as "unplace". */
export function placementsBody(list: EditorLocation[], buf: PlaceBuffer): { placements: Array<Record<string, unknown>> } {
  const stored = new Map(list.map((loc) => [loc.id, loc]))
  return {
    placements: [...buf].map(([id, { obj, stamp }]) => {
      const { boundary, gates, ...rest } = obj
      const turned = rest.yaw_deg !== undefined || rest.pos_x !== undefined
      const loc = stored.get(id)
      return {
        ...(turned ? { pos_x: loc?.pos_x, pos_z: loc?.pos_z } : {}), ...rest,
        ...(boundary ? { boundary, boundary_openings: gates || [], base_revision: stamp } : {}),
      }
    }),
  }
}

/** The loaded list with what a save stored. */
export function mergeSaved(list: EditorLocation[], saved: SavedPlace[]): EditorLocation[] {
  const byId = new Map(saved.map((row) => [row.id, row]))
  return list.map((loc) => {
    const row = byId.get(loc.id)
    return row ? { ...loc, ...row, map3d: row.map3d ?? undefined } : loc
  })
}

/** The buffer after a save of `sent`: the refused places with their reason, and what was edited while it ran. */
export function settlePlaces(buf: PlaceBuffer, sent: PlaceBuffer, answer: PlacementsResp, list: EditorLocation[]): PlaceBuffer {
  const reasons = new Map((answer.rejected || []).map((row) => [row.id, row.reason]))
  const saved = new Map((answer.saved || []).map((row) => [row.id, row]))
  const next = new Map<string, PendingEntry<PlaceChange>>()
  for (const [id, entry] of buf) {
    const reason = reasons.get(id)
    const row = saved.get(id)
    const before = sent.get(id)
    if (entry === before && row) continue
    const edited = { ...entry.obj }
    // Stored as it was sent; the server may have written it a little differently (a gate as wide as its side).
    if (row && before && edited.boundary === before.obj.boundary) { delete edited.boundary; delete edited.gates }
    const loc = list.find((l) => l.id === id)
    const obj = loc && before && entry !== before ? rest(loc, edited) : edited
    if (!obj) continue
    next.set(id, {
      ...entry, obj, ...(reason !== undefined ? { reason } : {}),
      stamp: row && before?.obj.boundary ? row.revision || '' : entry.stamp,
    })
  }
  return next
}
