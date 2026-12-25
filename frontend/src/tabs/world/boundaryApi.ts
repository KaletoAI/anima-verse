/**
 * boundaryApi — the rules for a location's drawn boundary (contract v6 Nr. 1, "Gebiete").
 *
 * TWO EDITORS RESHAPE THE SAME POLYGON. The map tab drags its vertices in WORLD metres and converts them back through
 * the § A1.1 pin transform; the floor-plan editor drags them in the plan's own LOCAL metres, which is the frame the
 * field is stored in. The point caps and the distance bound are the same for both, and in both the shape is a draft:
 * the floor plan's goes with the Save of the place, the map's with the Save of the map (`tabs/map/placeDraft`).
 *
 * The server has the last word on the stored shape: it rounds to the centimetre, drops a repeated closing point, turns
 * the ring into ONE winding (clockwise in map view = positive shoelace) and derives `plan_width_m` from it.
 */
import type { Map3D } from './worldTypes'

/** How many points a boundary may hold (`map3d_sanitize._sanitize_map3d` slices at
 *  64) and the fewest that still enclose an area. Mirrored so an editor says
 *  why instead of losing vertices to a silent truncation. */
export const BOUNDARY_MAX_POINTS = 64
export const BOUNDARY_MIN_POINTS = 3

/** Sanity bound on a boundary point's distance from the pin, in metres — the
 *  same range the world itself is measured in (`MAX_COORD` of the map tab's
 *  terrain tools, the server's own coordinate window). A point beyond it is a
 *  slip, not a plot. */
export const BOUNDARY_MAX_COORD_M = 100000

/** Edge of the square a boundary is SEEDED as when the location has no width
 *  to derive one from — a first shape to drag vertices out of, never a claim
 *  about ground. Same number as the map tray's anchor-less ghost. */
export const BOUNDARY_SEED_M = 10

/**
 * A centred square as a boundary, in LOCAL metres: the seed every location
 * starts from (a square is only the special case of the polygon). Clockwise in
 * map view, which with x east and z south is the POSITIVE shoelace direction
 * the server stores — (−h,−h) → (h,−h) → (h,h) → (−h,h) sums to +4h² > 0 — so
 * the sanitizer keeps the order and the vertices stay where the hand grabbed
 * them. Rounded to the centimetre, like everything the sanitizer keeps.
 */
export function seedSquare(widthM: number): Array<[number, number]> {
  const h = Math.round((widthM / 2) * 100) / 100
  return [[-h, -h], [h, -h], [h, h], [-h, h]]
}

/** What is wrong with a proposed boundary — `message` is the ENGLISH source
 *  string the caller runs through `t()`, `n` the number it names. Null means
 *  the write may go ahead. */
export interface BoundaryComplaint {
  message: string
  n: number
}

/** The three rules a boundary write has to pass, in one place. Stated as a
 *  complaint rather than a toast, because only the calling editor knows how it
 *  talks to its user. */
export function boundaryComplaint(
  points: Array<[number, number]>): BoundaryComplaint | null {
  if (points.length < BOUNDARY_MIN_POINTS) {
    return { message: 'A boundary needs at least {n} points',
             n: BOUNDARY_MIN_POINTS }
  }
  if (points.length > BOUNDARY_MAX_POINTS) {
    return { message: 'A boundary holds at most {n} points',
             n: BOUNDARY_MAX_POINTS }
  }
  const inRange = points.every(([x, z]) =>
    Number.isFinite(x) && Number.isFinite(z)
    && Math.abs(x) <= BOUNDARY_MAX_COORD_M
    && Math.abs(z) <= BOUNDARY_MAX_COORD_M)
  if (!inRange) {
    return { message: 'A boundary point may not lie further than {n} m from the pin',
             n: BOUNDARY_MAX_COORD_M }
  }
  return null
}

type Pt = [number, number]
export type BoundaryGate = NonNullable<Map3D['boundary_openings']>[number]

/** One gesture on the boundary, in the metres it is stored in. */
export type BoundaryEdit = { move: number; to: Pt } | { insert: number; to: Pt } | { remove: number }

/** How far off a gate may lie and still stand on a side, in metres (the ring is rounded to the centimetre). */
const ON_SIDE_M = 0.05
const round = (v: number, digits: number) => Math.round(v * 10 ** digits) / 10 ** digits

/** Where `p` stands along the side a→b (0…1), and how far beside it. */
function along(a: Pt, b: Pt, p: Pt): { at: number; off: number } {
  const [dx, dz] = [b[0] - a[0], b[1] - a[1]]
  const len2 = dx * dx + dz * dz
  const at = len2 ? Math.min(1, Math.max(0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dz) / len2)) : 0
  return { at, off: Math.hypot(a[0] + at * dx - p[0], a[1] + at * dz - p[1]) }
}

/**
 * The boundary after one gesture, with its gates on the sides they stand on. A gate names its side by NUMBER (side i =
 * corner i → i+1), so a corner that comes or goes renumbers the sides behind it.
 *
 * A new corner splits a side: a gate there goes to the half it stands on. A corner that goes takes both of its sides
 * with it, and their gates — unless a gate still stands on the side that closes the gap (the corner lay on a line).
 */
export function reshapeBoundary(ring: Pt[], gates: BoundaryGate[], edit: BoundaryEdit): { boundary: Pt[]; gates: BoundaryGate[] } {
  const n = ring.length
  const known = gates.filter((g) => g.edge >= 0 && g.edge < n)
  if ('move' in edit) return { boundary: ring.map((p, k) => (k === edit.move ? edit.to : p)), gates: known }
  if ('insert' in edit) {
    const split = edit.insert - 1
    const cut = along(ring[split], ring[(split + 1) % n], edit.to).at
    return {
      boundary: [...ring.slice(0, edit.insert), edit.to, ...ring.slice(edit.insert)],
      gates: known.map((g) => {
        if (g.edge !== split) return g.edge < split ? g : { ...g, edge: g.edge + 1 }
        return cut > 0 && g.at <= cut ? { ...g, at: round(g.at / cut, 4) }
          : { ...g, edge: split + 1, at: round(cut < 1 ? (g.at - cut) / (1 - cut) : 0, 4) }
      }),
    }
  }
  const gone = edit.remove
  const before = (gone - 1 + n) % n
  const [a, b] = [ring[before], ring[(gone + 1) % n]]
  return {
    boundary: ring.filter((_, k) => k !== gone),
    gates: known.flatMap((g) => {
      if (g.edge !== gone && g.edge !== before) return [g.edge < gone ? g : { ...g, edge: g.edge - 1 }]
      const [from, to] = [ring[g.edge], ring[(g.edge + 1) % n]]
      const { at, off } = along(a, b, [from[0] + g.at * (to[0] - from[0]), from[1] + g.at * (to[1] - from[1])])
      return off <= ON_SIDE_M ? [{ ...g, edge: before < gone ? before : before - 1, at: round(at, 4) }] : []
    }),
  }
}
