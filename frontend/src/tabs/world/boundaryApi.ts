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
/** How many points a boundary may hold (`world_ops._sanitize_map3d` slices at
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
