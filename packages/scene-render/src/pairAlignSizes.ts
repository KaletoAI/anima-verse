/**
 * THE SIZE PAIRS (2026-12-22): what an arrangement aligned on two 1.70 m figures does to figures of REAL heights — the
 * measure Auto-align ranks its candidates by. A result that is exact at 1.70 m may fall apart at 1.86 / 1.70 m; the one
 * to keep is the one whose WORST pair is best.
 *
 * No figure is rendered again. Everything the clients do to a pair of real heights is linear in the 1.70 m frames:
 *   - each figure grows by a = height / 1.70 about the contact pivot C (horizontally, `pairScale.ts`) and about its ground
 *     g (vertically): (x, y, z) → (C.x + a·(x − C.x), g + a·(y − g), C.z + a·(z − C.z)); lengths (the channel's depth, the
 *     part's radius) grow by their figure's a, angles do not change;
 *   - the vertical gap that leaves is closed by `pairHeight.ts` from the scaled bodies, as in the game: o_part, o_receiver
 *     are added to y. Two figures of 1.70 m get no compensation (the reference size).
 * What is not modelled: another body shape, and the chain's own dynamics.
 *
 * Pure maths, no three.js. Hand-derived checks: scripts/smoke_pair_align_sizes.mjs.
 */
import type { Vec3 } from './collision'
import { ALIGN_AXIS_LEVER_M, keyReport, LAMP_GREEN, visibleRootDepth, type AlignSample } from './pairAlign'
import { pairHeightOffsets, pairRelationFrame, type PairHeightRoleFrame } from './pairHeight'
import { pairFigureScale, type PairXZ } from './pairScale'

/** The height pairs [part's figure, receiving figure] in cm: the reference, a tall one on a middling one, a short one on
 *  a tall one. */
export const ALIGN_SIZE_PAIRS_CM: readonly (readonly [number, number])[] = Object.freeze([[170, 170], [186, 170], [160, 185]] as const)

/** One sampled frame of a relation at 1.70 m (stage space, metres): the contact and both bodies. */
export interface SizeFrame { sample: AlignSample; part: PairHeightRoleFrame; receiver: PairHeightRoleFrame }
/** One height pair over the loop: the shaft's angle (median, deepest frame), the median offset at the opening, the
 *  visible root's deepest depth (mm, + = inside), and the vertical gap the compensation left (mm). */
export interface SizePairRow { partCm: number; receiverCm: number; degMed: number; degDeep: number; offMedMm: number
  rootMm: number; residualMm: number }

/** The rows of every height pair; [] without frames. `pivot` = the contact pivot C on the stage. */
export function sizePairRows(frames: readonly SizeFrame[], pivot: PairXZ,
  pairs: readonly (readonly [number, number])[] = ALIGN_SIZE_PAIRS_CM): SizePairRow[] {
  if (!frames.length) return []
  return pairs.map(([partCm, receiverCm]) => {
    const ap = pairFigureScale(partCm / 100), ar = pairFigureScale(receiverCm / 100)
    const at = (p: Vec3, a: number, g: number): Vec3 => [pivot.x + a * (p[0] - pivot.x), g + a * (p[1] - g), pivot.z + a * (p[2] - pivot.z)]
    const body = (f: PairHeightRoleFrame, a: number): PairHeightRoleFrame => ({ ...f, hipsM: f.groundM + a * (f.hipsM - f.groundM),
      legs: f.legs.map((l) => ({ hip: at(l.hip, a, f.groundM), knee: at(l.knee, a, f.groundM), ankle: at(l.ankle, a, f.groundM) })) })
    const scaled = frames.map(({ sample: s, part, receiver }): AlignSample => {
      const p = (v: Vec3) => at(v, ap, part.groundM)
      return { ...s, tip: p(s.tip), base: p(s.base), chain: s.chain?.map(p), o: at(s.o, ar, receiver.groundM),
        depthM: (s.depthM ?? 0) * ar, funnelM: (s.funnelM ?? 0) * ar, tipRadiusM: (s.tipRadiusM ?? 0) * ap,
        rootLeadM: (s.rootLeadM ?? 0) * ap, rootRingM: (s.rootRingM ?? 0) * ap }
    })
    let op = 0, or = 0, residual = 0
    if (ap !== 1 || ar !== 1) {
      const solve = pairHeightOffsets({ roles: { p: { frames: frames.map((f) => body(f.part, ap)) }, r: { frames: frames.map((f) => body(f.receiver, ar)) } },
        relations: [{ key: 'c', part: 'p', receiver: 'r', frames: scaled.map((s) => pairRelationFrame([s.chain?.[0] ?? s.base, s.tip], s.o,
          s.channel !== false ? s.u : null, s.guideRad ?? 0)) }] })
      op = solve.offsets.p ?? 0; or = solve.offsets.r ?? 0; residual = solve.residuals.c ?? 0
    }
    const up = (v: Vec3, d: number): Vec3 => [v[0], v[1] + d, v[2]]
    const moved = scaled.map((s) => ({ ...s, tip: up(s.tip, op), base: up(s.base, op), chain: s.chain?.map((v) => up(v, op)), o: up(s.o, or) }))
    const rep = keyReport(moved)!
    // a point target (a hand) has no opening plane and no inside
    const channel = frames[0].sample.channel !== false
    return { partCm, receiverCm, degMed: rep.loop.shaftDegMed, degDeep: rep.deep.shaftDeg,
      offMedMm: channel ? rep.loop.openOffMedMm : rep.loop.lineOffMedMm,
      rootMm: channel ? Math.max(...moved.map((s) => visibleRootDepth(s, s.chain?.[0] ?? s.base) * 1000)) : -Infinity, residualMm: residual * 1000 }
  })
}

/** THE SCORE a candidate is ranked by (mm, smaller = better): the worst height pair's median offset plus the lever of its
 *  median angle (L·2 sin(θ/2), L = `ALIGN_AXIS_LEVER_M`) plus how far its visible root is inside. */
export function sizeScoreMm(rows: readonly SizePairRow[]): number {
  return Math.max(...rows.map((r) => r.offMedMm + ALIGN_AXIS_LEVER_M * 2000 * Math.sin(r.degMed * Math.PI / 360) + Math.max(0, r.rootMm)))
}
/** Whether every height pair keeps the lamp's green medians with its root outside — else the other role is tried too. */
export function sizesHold(rows: readonly SizePairRow[]): boolean {
  return rows.every((r) => r.offMedMm <= LAMP_GREEN.medianOffMm && r.degMed <= LAMP_GREEN.medianDeg && r.rootMm <= 0)
}
