/** The outline of an atmosphere zone on the map: reading, checking and editing its points. Pure. */
import type { Json } from './schemaValues'

export type Pt = [number, number]

/** Metre coordinates are kept with two decimals, like terrain areas. */
const r2 = (v: number): number => Math.round(v * 100) / 100 + 0
export const roundPt = (x: number, z: number): Pt => [r2(x), r2(z)]

/** A stored outline; an unusable one is empty. */
export function readOutline(value: Json | undefined): Pt[] {
  if (!Array.isArray(value)) return []
  const out: Pt[] = []
  for (const p of value) {
    if (!Array.isArray(p) || typeof p[0] !== 'number' || typeof p[1] !== 'number') return []
    out.push([p[0], p[1]])
  }
  return out
}

/** Twice the signed area of the triangle abc. */
const orient = (a: Pt, b: Pt, c: Pt): number => (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
const onSegment = (a: Pt, b: Pt, p: Pt): boolean =>
  Math.min(a[0], b[0]) - 1e-12 <= p[0] && p[0] <= Math.max(a[0], b[0]) + 1e-12
  && Math.min(a[1], b[1]) - 1e-12 <= p[1] && p[1] <= Math.max(a[1], b[1]) + 1e-12

/** Whether two closed segments touch; a grazing contact counts. */
function segmentsTouch(p0: Pt, p1: Pt, q0: Pt, q1: Pt): boolean {
  const d1 = orient(q0, q1, p0)
  const d2 = orient(q0, q1, p1)
  const d3 = orient(p0, p1, q0)
  const d4 = orient(p0, p1, q1)
  if (d1 && d2 && d3 && d4) return d1 > 0 !== d2 > 0 && d3 > 0 !== d4 > 0
  return (d1 === 0 && onSegment(q0, q1, p0)) || (d2 === 0 && onSegment(q0, q1, p1))
    || (d3 === 0 && onSegment(p0, p1, q0)) || (d4 === 0 && onSegment(p0, p1, q1))
}

/** Whether an outline crosses or touches itself — the server's test
 *  (world_geometry.polygon_self_intersects); `closed` false leaves out the edge back to the start. */
export function outlineCrosses(points: readonly Pt[], closed = true): boolean {
  const n = points.length
  const edges = closed ? n : n - 1
  for (let i = 0; i < edges; i++) {
    for (let j = i + 2; j < edges; j++) {
      if (closed && i === 0 && j === n - 1) continue // neighbours across the start
      if (segmentsTouch(points[i], points[i + 1], points[j], points[(j + 1) % n])) return true
    }
  }
  return false
}
