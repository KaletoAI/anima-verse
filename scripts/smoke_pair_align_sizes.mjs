#!/usr/bin/env node
/**
 * Auto-align at REAL heights (`packages/scene-render/src/pairAlignSizes.ts`), THE CONE and THE RANGE STAGES
 * (`pairAlign.ts`). Every expected number is derived by hand here, never recorded from a run.
 *
 * Usage: node scripts/smoke_pair_align_sizes.mjs   (no server, no world; bundles scene-render with esbuild)
 *
 * FIXTURE (metres). The contact at the pivot C = (0, 0), height 1: opening O = (0, 1, 0), axis u = +Z, depth 0.15; the part
 * level, root (0, 1, −0.02), tip (0, 1, 0.10). The bodies: STAND (hips 1.03, hip 0.96, knee 0.52, ankle 0.08) lowers only,
 * by at most 0.15; LYING (hips 0.15) takes nothing (poses and classes derived in scripts/smoke_pair_height.mjs).
 *
 *   [1] 170/170: nothing changes: offset 0, angle 0, root at −20 mm, residual 0.
 *       186/170: a_p = 186/170 = 1.0941176, the part rises to 1.0941176: gap 94.12 mm. The standing part lowers by it:
 *       offset 0, residual 0; its root at −0.02·a_p = −21.882 mm. The score of the pair 0.
 *       160/185: a_p = 0.9411765, a_r = 1.0882353: the part lies 147.059 mm UNDER the opening. A standing part may not
 *       rise; the standing receiver lowers by 0.147059 (< 0.15): offset 0, residual 0. All pairs hold, the score is 0.
 *   [2] THE SAME PAIR LYING (receiver LYING): at 160/185 nobody can close the gap: residual −147.059 mm, and across the
 *       level axis that is the offset: 147.059 mm. The score 147.059; the pairs do not hold.
 *   [3] AWAY FROM THE PIVOT: the pivot at (0.1, 0): the part's x becomes 0.1 − 0.1·a_p, the opening's 0.1 − 0.1·a_r; at
 *       186/170 the offset is 0.1·(a_p − 1) = 9.4118 mm, at 160/185 0.1·(a_r − a_p) = 14.7059 mm.
 *   [4] AN ANGLE is the same at every height: the part turned 10° in the level plane about O (root = −0.02·d,
 *       d = (sin 10°, 0, cos 10°)): 10° at every pair, offset 0; the score = the lever 200·sin 5° = 17.4311 mm.
 *   [5] THE ORDER: two candidates, axis error 5 and 12 mm at 1.70 m, at real heights 147 and 14 mm → the second; without
 *       a size measure on both, the first.
 *   [6] THE CONE (half-angle 35°, funnel 0.03): a level shaft 40° off the axis on every frame, tip inside → never within
 *       35° → {40, 35}; with one frame at 30° → null; with that frame's tip 0.05 in front of the opening (beyond the
 *       funnel) → {40, 35} again; no cone known, or a point target → null. The verdict carries it as the note 'cone'.
 *   [7] THE RANGE STAGES: none of its own → 8, 15, 25, 40; own 8 → 8; own 5 → 5; own 12 → 8, 12; own 40 → all four.
 *       A wider range is asked for by a shift on its limit, not by an angle.
 */
import assert from 'node:assert/strict'
import { mkdtemp, rm, writeFile } from 'node:fs/promises'
import { join, resolve } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

const ROOT = resolve(fileURLToPath(new URL('.', import.meta.url)), '..')
async function loadSR() {
  const dir = await mkdtemp(join(ROOT, 'scripts/.smoke-pair-sizes-'))
  try {
    const esbuild = await import(join(ROOT, 'node_modules/esbuild/lib/main.js'))
    const built = await esbuild.build({ stdin: { contents: "export * from '@anima/scene-render';", resolveDir: ROOT, loader: 'ts' },
      bundle: true, platform: 'node', format: 'esm', write: false, external: ['three', 'three/*'], logLevel: 'error' })
    const file = join(dir, 'b.mjs')
    await writeFile(file, built.outputFiles[0].text, 'utf8')
    return await import(pathToFileURL(file).href)
  } finally { await rm(dir, { recursive: true, force: true }) }
}
const S = await loadSR()
let n = 0
const ok = (label) => { n++; console.log('  ok', label) }
const near = (got, want, eps, label) => assert.ok(Math.abs(got - want) <= eps, `${label}: ${got} vs ${want}`)

const leg = (x, hipY, kneeY, kneeZ, ankleY) => ({ hip: [x, hipY, 0], knee: [x, kneeY, kneeZ], ankle: [x, ankleY, 0] })
const body = (hipsM, ...l) => ({ groundM: 0, floorM: 0, hipsM, legs: [leg(0.1, ...l), leg(-0.1, ...l)] })
const STAND = body(1.03, 0.96, 0.52, Math.sqrt(0.0089), 0.08)
const LYING = body(0.15, 0.12, 0.12, 0.45, 0.10)
/** The part's shaft 0.12 long through O at `deg` in the level plane, its tip `tipS` along it. */
const contact = (deg = 0, tipS = 0.10, extra = {}) => {
  const a = deg * Math.PI / 180, d = [Math.sin(a), 0, Math.cos(a)], at = (s) => [d[0] * s, 1, d[2] * s]
  return { tip: at(tipS), base: at(tipS - 0.12), chain: [at(tipS - 0.12), at(tipS)], o: [0, 1, 0], u: [0, 0, 1], pivot: [0, 1, -0.1],
    channel: true, depthM: 0.15, tipRadiusM: 0.015, ...extra }
}
const frames = (sample, receiver) => Array.from({ length: 4 }, () => ({ sample, part: STAND, receiver }))
const C = { x: 0, z: 0 }
{
  const r = S.sizePairRows(frames(contact(), STAND), C)
  assert.deepEqual(r.map((x) => [x.partCm, x.receiverCm]), [[170, 170], [186, 170], [160, 185]])
  for (const x of r) { near(x.offMedMm, 0, 1e-6, 'offset'); near(x.degMed, 0, 1e-5, 'angle'); near(x.residualMm, 0, 1e-6, 'residual') }
  near(r[0].rootMm, -20, 1e-9, 'root'); near(r[1].rootMm, -21.88235, 1e-4, 'root 186')
  near(S.sizeScoreMm(r), 0, 1e-5, 'score'); assert.equal(S.sizesHold(r), true)
  ok('[1] standing pair: the offsets of 94 and 147 mm are closed at 186/170 and 160/185')
}
{
  const r = S.sizePairRows(frames(contact(), LYING), C)
  near(r[1].offMedMm, 0, 1e-6, '186'); near(r[2].residualMm, -147.0588, 1e-3, 'residual'); near(r[2].offMedMm, 147.0588, 1e-3, 'offset')
  near(S.sizeScoreMm(r), 147.0588, 1e-3, 'score'); assert.equal(S.sizesHold(r), false)
  ok('[2] a lying receiver: 160/185 keeps 147.06 mm and decides the score')
}
{
  const r = S.sizePairRows(frames(contact(), STAND), { x: 0.1, z: 0 })
  near(r[0].offMedMm, 0, 1e-9, '170'); near(r[1].offMedMm, 9.41176, 1e-4, '186'); near(r[2].offMedMm, 14.70588, 1e-4, '160')
  ok('[3] a contact 10 cm beside the pivot: 9.41 and 14.71 mm')
}
{
  const r = S.sizePairRows(frames(contact(10), STAND), C)
  for (const x of r) { near(x.degMed, 10, 1e-6, 'angle'); near(x.offMedMm, 0, 1e-6, 'offset') }
  near(S.sizeScoreMm(r), 17.43115, 1e-4, 'score')
  ok('[4] an angle stays 10° at every height: score 17.43 mm')
}
{
  const c = (axisMm, sizeMm) => ({ applied: true, deepOk: true, clearOk: true, axisMm, depthMm: 50, ...(sizeMm === undefined ? {} : { sizeMm }) })
  assert.ok(S.compareCandidates(c(5, 147), c(12, 14)) > 0); assert.ok(S.compareCandidates(c(5), c(12, 14)) < 0)
  ok('[5] the candidate that holds at real heights wins over the one that is exact at 1.70 m')
}
{
  const e = { coneDeg: 35, funnelM: 0.03 }, f = (deg, tip = 0.10, x = e) => contact(deg, tip, x)
  const miss = (xs, inside = true) => S.coneMiss(S.keyReport(xs), inside)
  const m = miss([f(40), f(40)]); near(m.minDeg, 40, 1e-6, 'min'); assert.equal(m.coneDeg, 35)
  assert.equal(miss([f(40), f(30)]), null)
  near(miss([f(40), f(30, -0.05 / Math.cos(Math.PI / 6))]).minDeg, 40, 1e-6, 'far frame')
  assert.equal(miss([f(40, 0.1, {})]), null); assert.equal(miss([f(40)], false), null)
  const rep = S.keyReport([f(40), f(40)])
  assert.ok(S.alignVerdict(rep, rep, true, []).notes.some((x) => x.code === 'cone' && x.coneDeg === 35))
  ok('[6] the cone: 40° on every frame never engages; one frame at 30° near the opening does')
}
{
  assert.deepEqual([null, 8, 5, 12, 40].map((v) => S.alignRangeStages(v)), [[8, 15, 25, 40], [8], [5], [8, 12], [8, 15, 25, 40]])
  assert.equal(S.wantsWiderRange(['tilt', 'pitch']), false); assert.equal(S.wantsWiderRange(['tilt', 'up']), true)
  ok('[7] the range stages')
}
console.log(`smoke_pair_align_sizes: ${n} ok`)
