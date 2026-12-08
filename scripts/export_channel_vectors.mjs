#!/usr/bin/env node
/**
 * Exporter and smoke of the CHANNEL GUIDANCE vectors for the native port (native stage 1 of the pair contact):
 * shared/test-vectors/channel_rules.json (the pure rules: the channel frame and zones, radial guidance, depth scale,
 * engagement, gate, suppression, region binding, the mouth and hand targets, partner selection, the chain bend) and
 * shared/test-vectors/channel_frame.json (two posed synthetic figures run through the two-phase frame end to end).
 * Every expectation is the OUTPUT OF THE TYPESCRIPT IMPLEMENTATION (packages/scene-render/src/channels.ts,
 * partnerContact.ts, partnerFrame.ts, contactTarget.ts, chainBend.ts, pairFit.ts, mouthOpen.ts, secondaryMotion.ts,
 * bundled by esbuild exactly as the Game-Admin preview has them), never of the C# one — native/tests/
 * ChannelVectorTests.cs replays the two files. Like the hair-chain files these are generated; before anything is
 * written this script asserts the HAND-DERIVED numbers below on the TypeScript (a drift of the TypeScript away from
 * its derivation stops the export), so the simple cases of the files are hand-derived, not merely recorded.
 *
 * Usage:
 *   node scripts/export_channel_vectors.mjs           write the two files
 *   node scripts/export_channel_vectors.mjs --check   the smoke: assert the hand numbers, regenerate in memory, replay
 *                                                     the files on disk through the TypeScript and fail when a file
 *                                                     differs from what the TypeScript gives now
 * No server, no world, no DOM. Needs the root node_modules (three, esbuild).
 *
 * ADAPTERS (mirrored by native/tests/ChannelVectorTests.cs). Points [x,y,z]; matrices column-major 16 numbers; a
 * channel in the current frame is {id, o, u, depth, r, coneDeg, funnel, accepts, minLength, compressMin, kinds|null,
 * suppress: [ids]} (the Set as an array in payload order).
 *   channelCoords(p, ch) → {s, rho}                 inZone(s, rho, ch, grow|null) → 'cylinder'|'funnel'|null
 *   allowedRadius(s, ch, rC)                        effectiveChannelRadius(r, rPart)      channelForPart(ch, rPart) → ch
 *   radialGuidanceAngle(joint, tip, ch, rC) → {angle, axis}|null
 *   depthJoint([s]) → index                         depthScale(sTip, sE, ch, rC)
 *   stepEngagement(prev, [input], ch, dt) → [{engaged, w}] — one step per input, each from the one before
 *     (input.leverAngleDeg 1e9 = no lever in the zone)
 *   channelGate(group{op?, length}, ch, readerInteraction|null, partnerInteraction|null) → bool
 *   suppressedIds(tip, ch) → [ids]                  mouthApproach(s, rho, leverDeg, ch) → 0 … 1
 *   regionWeights(positions, skinIndex, skinWeight, p, k, maxM|null) → [[joint, weight]] ascending by joint | null
 *   bindChannels(rig) → [ch] | null. rig = {bones: [{name, parent (index|null), matrix}], meshes: [{positions,
 *     indices, weights, garment?}], payload, pose: [[index, matrix]]}: every mesh is skinned over every bone in order
 *     on an identity root (bindMatrix = identity), a garment mesh is named garment_…; bindChannels, then the pose,
 *     then update().
 *   mouthChannel(bones, [suppress ids]) → ch|null   targetFrame(id, bones) → {id, o, u, r}|null
 *   orientAlong(id, u, tip, base) → u
 *   bodySphere([{a, b, r}]) → {c, r}|null           reachSphere(body, lever, [hair spheres]|null) → {c, r}
 *   selectPartners(reach, [member names], [{name, body}], max) → [names]
 *   planPartnerFrame([{name, root, bindRadius, reader, lever, members, body|null, reach|null}], max)
 *     → {plan: [[reader, [names]]], asked: [names whose body() or reach() was called, "<name>:body" / "<name>:reach"]}
 *   bendLimitsOf(wire) → {raised: {totalDeg}, resting: {totalDeg}}     bendLimitAt(limits, raised) → degrees
 *   bendShares(n, raised) → [c]                     bendGate(sTip) → 0 … 1               rootAngleOf(wire) → {pitchDeg, yawDeg}
 *   solveChainBend(points, o, u, limitDeg, {channel?, raised?}) → BendResult
 *   rootTurnOf(points, {side, up}, {pitchDeg, yawDeg}|null) → {q, points}|null
 *   bodyFrameOf(hips, spine, leftUpLeg, rightUpLeg) → {side, up}|null
 *   findContact(entering{chains: [{op, segments: [{a, b}]}]}, receiving{channels: [{id, accepts}], targets: [{id}]},
 *     target) → {chain, channel}|null
 *   contactSample(entering{chains: [{op, raised, segments}]}, receiving{channels: [{id, o, u}], targets: [{id, o, u}]},
 *     hit) → {tip, base, o, u, chain, raised, channel}|null (pairFit.ts contactSampleOf, pivot 0)
 *   bendSample(sample{chain, o, u, raised, channel}, limits) → {chain, bend: BendResult|null}
 *   pairFrame(data) → {frames: [{frame, points, matrices, occupants, bend, rootTurned}]} — the two-phase frame of
 *     frameLoop.ts runFigureFrame for an entering figure A and a receiving figure B (below).
 *
 * pairFrame(data): data = {entering: {bones, positions, indices, weights, motion, collision}, receiving: {bones,
 *   positions, indices, weights, collision}, interaction: {entering: {id, kind}|null, receiving: {id, kind}|null},
 *   target, limits (wire), rootAngle (wire)|null, frames: [{dt, entering?: {pose, move}, receiving?: {pose, move}}],
 *   record: [frame numbers]}. Each figure is one skinned mesh over every bone on an identity root. Per frame, in the
 *   order of runFigureFrame: (A) both figures take the frame's pose (pose = [[bone, qx, qy, qz, qw]], move =
 *   [[bone, x, y, z]]; anything not named keeps its last value); (snapshot) B's channels are updated from its bones
 *   and copied — B's capsules are NOT handed over ([]): the native port has no partner capsule contact yet, so the
 *   fixture carries none; (B) A's secondary motion update(dt, {partners: [snapshot], interaction}); then A's root
 *   angle as FigureRuntime.applyRootAngle (the first chain with an attached-part op, about the body frame of
 *   FigureRuntime.bodyFrame: bodyFrameOf(hips, spine, leftupleg, rightupleg), else the root's +X/+Y); (afterSecondary)
 *   the chain bend of the Poses tab's place preview: findContact(A, B, target) → contactSampleOf → bendSample(limits)
 *   → bendChain(turns). Recorded per frame: A's op-chain points after the bend (joints, then the tip), every bone
 *   world matrix of A, channelOccupants() (partner, channel, w, k, channelR, approach, segments) and the bend
 *   (deg, wantDeg, limitDeg, gate, atLimit, rootDeg, innerDeg; null without a hit).
 *
 * HAND DERIVATIONS (asserted on the TypeScript before the export; channel K: O = (0, 1, 0), u = (0, 0, 1), D = 0.1,
 * R = 0.02, cone α = 45° (tan α = 1), F = 0.03, compress_min 0.6):
 *   [c1]  channelCoords of P = (0.03, 1.04, 0.02): P − O = (0.03, 0.04, 0.02) → s = 0.02, ρ = hypot(0.03, 0.04) = 0.05.
 *   [c2]  inZone: (0.05, 0.02) cylinder (ρ = R); (0.05, 0.0201) none; (0.11, 0.01) none (s > D) but cylinder under
 *         CHANNEL_GROW (pastBottom); (−0.01, 0.03) funnel (R + 0.01·1 = 0.03); (−0.01, 0.0301) none; (−0.031, 0) none
 *         (s < −F) but funnel under CHANNEL_GROW (F + h = 0.035); (0.05, 0.0249) cylinder under grow (R + h = 0.025).
 *   [c3]  allowedRadius: s 0.05, r_c 0.005 → 0.015; s −0.01 → 0.02 + 0.01 − 0.005 = 0.025; r_c 0.05 → 0.
 *   [c4]  effectiveChannelRadius(0.02, 0.018) = 0.023 (part + 5 mm); (0.02, 0.01) = 0.02; (0.02, 0) = 0.02.
 *   [c5]  radialGuidanceAngle: joint J = (0, 1, −0.1) ON the axis, lever 0.2 tilted θ₀ = 20° toward +x: tip =
 *         J + 0.2 (sin θ₀, 0, cos θ₀), s = −0.1 + 0.2 cos θ₀ = 0.0879 ≥ 0, ρ = 0.2 sin θ. r_c 0.005 → R' = 0.015; the
 *         tip is on R' at 0.2 sin θ* = 0.015, θ* = asin(0.075) = 4.301223°; the turn is θ₀ − θ* = 15.698777° about
 *         e × lever = (1,0,0) × (sin, 0, cos) ∝ (0, −1, 0). A tip already inside (θ₀ = 2°: ρ = 0.00698 ≤ 0.015) → null.
 *         A tip in front of the funnel (J = (0, 1, −0.4), s = −0.212 < −F) → null.
 *   [c6]  depthJoint: [−0.05, −0.01, 0.02] → 2 (the first at s ≥ 0); [−0.05, −0.01] → 1 (nearest before);
 *         [−0.02, −0.02] → 1 (the later one on a tie); [0.01, 0.05] → 0; [] → −1.
 *   [c7]  depthScale (r_c 0.005, floor D − r_c = 0.095): s_tip 0.12, s_e 0.02 → 0.075 / 0.1 = 0.75; s_tip 0.2,
 *         s_e 0.02 → 0.075 / 0.18 = 0.4167 → compress_min 0.6; s_tip 0.09 → 1; s_tip 0.12, s_e −0.03 → 0.125 / 0.15 =
 *         0.8333 (the joint before the opening).
 *   [c8]  stepEngagement, dt 0.05 (δ = 0.05 / 0.2 = 0.25): in the zone with the lever at 10° ≤ 45° → engaged, w 0.25,
 *         0.5, 0.75, 1, 1; then out of the grown zone → released, w 0.75, 0.5, 0.25, 0, 0. A lever at 50° > α never
 *         engages (w 0); a failed gate never engages.
 *   [c9]  channelGate: accepted op, length ≥ min, same interaction id, kind allowed → true; any one of: op not
 *         accepted, no op, length below min_length, another interaction id, no interaction on either side, a kind
 *         outside interaction_kinds → false.
 *   [c10] suppressedIds: a tip in C → the channel's list; in the funnel or outside → [].
 *   [c11] mouthApproach (mouth M: R 0.02, F 0.03, α 35°; the approach cone is α + 15° = 50°, the run-in A = 0.04 m):
 *         on the axis s = −0.05: t = (−0.05 + 0.03 + 0.04) / 0.04 = 0.5; s = 0 → 1 (clamped); s = −0.07 → 0; a lever at
 *         51° → 0, at 49° → 0.5; ρ 0.5 (outside the widened cone) → 0; s = −0.06, ρ 0.01 → 0.25.
 *   [rw1] regionWeights: vertices V0 (0,0,0) {j0: 1}, V1 (0.01,0,0) {j0: 0.5, j1: 0.5}, V2 (0.02,0,0) {j1: 1},
 *         V3 (1,0,0) {j2: 1}; p = (0,0,0). k 2 (V0, V1): total 2 → j0 0.75, j1 0.25. k 32, maxM 0.035 (V0–V2): total 3 →
 *         j0 0.5, j1 0.5. maxM 0.005 (V0 only) → j0 1. p = (5,0,0), maxM 0.035 → null. Uncapped (maxM null), k 32: all
 *         four → j0 0.375, j1 0.375, j2 0.25.
 *   [bc1] bindChannels, THE BINDING on fixture R (Hips at (0, 0.9, 0); LeftUpLeg and RightUpLeg children at ±0.1 x;
 *         one body mesh: a ring of 8 vertices of radius 0.01 about O = (0, 0.8, 0.05), each 0.5 LeftUpLeg + 0.5
 *         RightUpLeg; channel on Hips, a_pos O, b_pos Bt = (0, 0.8, 0.15), r 0.02, cone 30°, funnel 0.04). At bind:
 *         o = O, u = (0, 0, 1), depth 0.1, r 0.02, funnel 0.04. POSE: both legs moved by (0, 0, 0.1) (a translation, so
 *         the blend Σ w_j M_j is that translation): the opening's weights are the ring's (0.5 / 0.5) and the bottom's
 *         the same mesh's nearest 32, uncapped = the same 8 vertices → o = (0, 0.8, 0.15), bottom (0, 0.8, 0.25),
 *         u = (0, 0, 1), depth 0.1 — the joint rule would have left o at O (Hips did not move): 0.1 m off.
 *   [bc2] the same with only LeftUpLeg moved by (0, 0, 0.1): the blend is ½ the translation → o = (0, 0.8, 0.1).
 *   [bc3] FALLBACK: the ring moved 1 m along +x (no vertex within 0.035 of O): the joint rule, o = O after [bc1]'s pose.
 *   [bc4] a GARMENT mesh never gives weights: the ring in a garment mesh, no body vertex in reach → o = O as [bc3];
 *         a payload of another version → null.
 *   [m1]  mouthChannel, the docstring case of contactTarget.ts: H = (0, 1.6, 0), head-top (0, 1.8, 0) (L 0.2, h +Y),
 *         eyes (±0.03, 1.65, 0.08) (f = +Z after removing its h share): O = H + f·0.5·L + h·0.15·L = (0, 1.63, 0.1);
 *         u₀ = −f turned by +20° about s = h × f = +X: (0, sin 20°, −cos 20°) = (0, 0.342020, −0.939693); D 0.1, R 0.02,
 *         F 0.03, α 35°, min length 0, compress_min 0.6, any interaction. No head → null.
 *   [m2]  the MEASURED mouth: mouthO (0, 1.62, 0.09), mouthB (0, 1.62, 0.04) → o = mouthO, u₀ = (0, 0, −1), the same tilt.
 *   [t1]  targetFrame hand_left: hand (0,0,0), middle root (0.1,0,0), index (0.09,0,0.02), pinky (0.09,0,−0.03):
 *         O = ½ (hand + middle) = (0.05, 0, 0), u = (pinky − index)/|…| = (0, 0, −1), r 0.025. Without the middle root:
 *         O = ½ (hand + ½ (index + pinky)) = (0.045, 0, −0.0025). No index → null. orientAlong: a hand's u is flipped to
 *         run base → tip ((0,0,−1) with the shaft along +z → (0,0,1)); a channel's is kept.
 *   [ps1] bodySphere of one capsule (0,0,0)–(0,2,0) r 0.1: centre (0,1,0), radius 1 + 0.1 = 1.1; none → null.
 *         reachSphere(lever 0.2) → r 1.3; with a hair sphere c (0, 2.5, 0) r 0.1 → max(1.3, 1.5 + 0.1) = 1.6.
 *   [ps2] selectPartners, reach c (0,0,0) r 1: candidates P (c x 1.5, r 0.6: gap −0.1), Q (x 1.2, r 0.5: gap −0.3),
 *         S (x 3, r 0.5: gap 1.5 → out), M (x 1.59, r 0.6: gap −0.01): by gap Q, P, M; with M a member: M, Q, P; max 2
 *         keeps the first two.
 *   [pp1] planPartnerFrame: reader A (root 0, bindRadius 1, lever 0.2), B at x 2.5 (bindRadius 1; prefilter
 *         2.5 ≤ 1 + 0.2 + 1 + 1 ✓.), C at x 5 (5 > 3.2: never asked for its body). A's reach r 1.2, B's body c x 2.5
 *         r 1.4: gap 2.5 − 1.2 − 1.4 = −0.1 → A reads [B]; B is no reader (no entry); a reader alone gets [].
 *   [b1]  bendLimitAt({raised 15, resting 120}, r): 0 → 120, 1 → 15, 0.5 → 67.5; bendLimitsOf({raised: {total_deg: 10}})
 *         → raised 10, resting 120. bendShares(4, 0) = ¼ each; (4, 1) = [1, 0, 0, 0]; (4, 0.5) = [0.625, 0.125 × 3].
 *         bendGate(−0.08) = 0, (−0.03) = 1, (−0.055) = 0.5, (0.02) = 1.
 *   [b2]  solveChainBend, the root alone (r = 1): S(4, 0.03) along +x, a point target, the line parallel at d = 0.01
 *         (o = (0.12, 0.01, 0), s_tip = 0, gate 1): θ = asin(0.01 / 0.12) = 4.780192°, one turn at joint 0.
 *   [b3]  the hand case of the distribution (chainBend.ts docstring, scripts/smoke_chain_bend.mjs [12]), r = 0: every
 *         joint φ with 0.03 Σ_{k=1..4} sin kφ = 0.01 (bisection): φ = 1.91341°, total 4φ = 7.65365°.
 *   [b4]  the gate: the same chain with the target 0.08 further (o = (0.20, 0.01, 0), s_tip = −0.08) → no turn.
 *         The limit: d = 0.05, limit 4°, r = 0.5 → total 4, root 2.5, inner 1.5, at the limit.
 *   [b5]  rootTurnOf: a straight 2-link chain P_k = (0, 0, 0.1k), side +X, up +Y; pitch +30° is a turn of −30° about
 *         +X: tip (0, 0.2 sin 30°, 0.2 cos 30°) = (0, 0.1, 0.173205); yaw +30° is a turn of −30° about +Y: tip
 *         (−0.1, 0, 0.173205) — the figure's RIGHT (its left is +X). Pitch 90° is clamped to 60°. bodyFrameOf(hips 0,
 *         spine (0, 0.1, 0.02), left (0.1, 0, 0), right (−0.1, 0, 0)) → side +X, up (0, 0.1, 0.02)/|…|.
 *   [f]   channel_frame.json — recorded end to end (the part's spring is stiff on purpose: a soft one lags the
 *         advancing figure by more than a link's lever, the rendered lever collapses to 1e-12 and its direction is
 *         rounding noise — nothing two implementations can agree on); the asserted properties: with the partner's channel (same
 *         interaction) the tip's largest distance from the channel's BIND axis while it is fully engaged past the
 *         opening is SMALLER (× 0.8 at most) than without partners (the opening itself moves a little with the
 *         receiving figure's legs, so the bound is loose on purpose); w reaches 1 and ramps by dt / 0.2 per frame; k < 1 once the tip passes D − r_c.
 */
import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { join } from 'node:path'
import assert from 'node:assert/strict'
import { build } from 'esbuild'
import * as THREE from 'three'
import { parseVectors, runVectors } from '../shared/test-vectors/vectors.mjs'

const root = fileURLToPath(new URL('../', import.meta.url))
const SRC = root + 'packages/scene-render/src/'

async function modules() {
  const dir = await mkdtemp(join(root, 'scripts/.export-channel-vectors-'))
  try {
    const result = await build({ stdin: { contents: [
      "export * as CH from '" + SRC + "channels.ts'",
      "export * as C from '" + SRC + "collision.ts'",
      "export * as PC from '" + SRC + "partnerContact.ts'",
      "export * as PF from '" + SRC + "partnerFrame.ts'",
      "export * as CT from '" + SRC + "contactTarget.ts'",
      "export * as CB from '" + SRC + "chainBend.ts'",
      "export * as FIT from '" + SRC + "pairFit.ts'",
      "export * as MO from '" + SRC + "mouthOpen.ts'",
      "export * as S from '" + SRC + "secondaryMotion.ts'"].join('\n'), resolveDir: root, loader: 'ts' },
      bundle: true, platform: 'node', format: 'esm', write: false, external: ['three', 'three/*'], logLevel: 'error' })
    const file = join(dir, 'channels.mjs')
    await writeFile(file, result.outputFiles[0].text)
    return await import('file://' + file)
  } finally { await rm(dir, { recursive: true, force: true }) }
}
const { CH, C, PC, PF, CT, CB, FIT, MO, S } = await modules()

const DEG = Math.PI / 180
const mat = m => new THREE.Matrix4().fromArray(m)
const arr = m => Array.from(m.elements)
const T = (x, y, z) => arr(new THREE.Matrix4().makeTranslation(x, y, z))
const qAxis = (axis, deg) => new THREE.Quaternion().setFromAxisAngle(new THREE.Vector3(...axis).normalize(), deg * DEG).toArray()

// ---- shapes -----------------------------------------------------------------------------------------------------

/** JSON channel → ChannelNow (the suppress list as a Set). */
const chNow = c => ({ ...c, kinds: c.kinds ?? null, suppress: new Set(c.suppress ?? []) })
/** ChannelNow → JSON. */
const chJson = c => c && ({ id: c.id, o: [...c.o], u: [...c.u], depth: c.depth, r: c.r, coneDeg: c.coneDeg, funnel: c.funnel,
  accepts: [...c.accepts], minLength: c.minLength, compressMin: c.compressMin, kinds: c.kinds ? [...c.kinds] : null,
  suppress: [...c.suppress] })
const bendJson = b => b && ({ points: b.points, turns: b.turns.map(t => ({ joint: t.joint, q: [...t.q] })), deg: b.deg, wantDeg: b.wantDeg,
  limitDeg: b.limitDeg, maxDeg: b.maxDeg, gate: b.gate, rootDeg: b.rootDeg, innerDeg: b.innerDeg, atLimit: b.atLimit })

function makeRig(bonesData) {
  const group = new THREE.Group()
  const bones = bonesData.map(b => {
    const bone = new THREE.Bone(); bone.name = b.name
    mat(b.matrix).decompose(bone.position, bone.quaternion, bone.scale)
    return bone
  })
  bonesData.forEach((b, i) => (b.parent === null ? group : bones[b.parent]).add(bones[i]))
  return { group, bones }
}
function skinOn(group, bones, m, name) {
  const geo = new THREE.BufferGeometry()
  geo.setAttribute('position', new THREE.Float32BufferAttribute(m.positions, 3))
  geo.setAttribute('skinIndex', new THREE.Uint16BufferAttribute(m.indices, 4))
  geo.setAttribute('skinWeight', new THREE.Float32BufferAttribute(m.weights, 4))
  const mesh = new THREE.SkinnedMesh(geo, new THREE.MeshBasicMaterial())
  if (name) mesh.name = name
  group.add(mesh); group.updateMatrixWorld(true)
  mesh.bind(new THREE.Skeleton(bones))
  return mesh
}
const disposeAll = meshes => { for (const m of meshes) { m.geometry.dispose(); m.material.dispose() } }

function bindChannelsValue(data) {
  const { group, bones } = makeRig(data.bones)
  const meshes = data.meshes.map((m, i) => skinOn(group, bones, m, m.garment ? 'garment_top_' + i : 'body_' + i))
  try {
    const bound = CH.bindChannels(THREE, group, data.payload)
    if (!bound) return null
    for (const [i, m] of data.pose ?? []) mat(m).decompose(bones[i].position, bones[i].quaternion, bones[i].scale)
    group.updateMatrixWorld(true)
    bound.update()
    return bound.channels.map(chJson)
  } finally { disposeAll(meshes) }
}

/** FigureRuntime.bodyFrame on a bone list. */
function bodyFrameNow(group, bones) {
  const at = key => {
    const b = bones.find(x => x.name.replace(/^mixamorig:?/i, '').replace(/:/g, '').toLowerCase() === key)
    const e = b?.matrixWorld.elements
    return e ? [e[12], e[13], e[14]] : null
  }
  const h = at('hips'), sp = at('spine'), l = at('leftupleg'), r = at('rightupleg')
  const f = h && sp && l && r ? CB.bodyFrameOf(h, sp, l, r) : null
  if (f) return f
  const e = group.matrixWorld.elements
  const unit = (x, y, z) => { const n = Math.hypot(x, y, z) || 1; return [x / n, y / n, z / n] }
  return { side: unit(e[0], e[1], e[2]), up: unit(e[4], e[5], e[6]) }
}
/** FigureRuntime.targetsNow on a bone list. */
function targetsNow(bones) {
  const tb = {}
  for (const k of CT.TARGET_BONE_NAMES) {
    const b = bones.find(x => x.name.replace(/^mixamorig:?/i, '').replace(/:/g, '').toLowerCase() === k)
    if (!b) continue
    const e = b.matrixWorld.elements
    tb[k] = [e[12], e[13], e[14]]
    if (k === 'head') { const l = Math.hypot(e[8], e[9], e[10]) || 1; tb.headZ = [e[8] / l, e[9] / l, e[10] / l] }
  }
  return CT.targetFrames(tb)
}

function pairFrameValue(data) {
  const A = makeRig(data.entering.bones), B = makeRig(data.receiving.bones)
  const meshA = skinOn(A.group, A.bones, data.entering, 'body_a'), meshB = skinOn(B.group, B.bones, data.receiving, 'body_b')
  const motion = S.createSecondaryMotion(THREE, A.group, data.entering.motion)
  try {
    if (data.entering.collision) motion.setCollision(data.entering.collision)
    const channels = CH.bindChannels(THREE, B.group, data.receiving.collision)
    const limits = CB.bendLimitsOf(data.limits)
    const rootAngle = data.rootAngle ? CB.rootAngleOf(data.rootAngle) : null
    const record = new Set(data.record)
    const frames = []
    const apply = (rig, f) => {
      for (const [i, ...q] of f?.pose ?? []) rig.bones[i].quaternion.fromArray(q)
      for (const [i, ...p] of f?.move ?? []) rig.bones[i].position.fromArray(p)
      rig.group.updateMatrixWorld(true)
    }
    data.frames.forEach((f, k) => {
      // phase A: both figures posed
      apply(A, f.entering); apply(B, f.receiving)
      // the snapshot, once, before any solve (no capsules: see the docstring)
      channels?.update()
      const snap = { name: 'B', capsules: [], channels: [...(channels?.channels ?? [])], interaction: data.interaction.receiving }
      // phase B: the reader's secondary motion, then its root angle (FigureRuntime.updateSecondary)
      const inter = data.interaction.entering
      motion.update(f.dt, data.partners === false ? {} : { partners: [snap], interaction: inter ? { id: inter.id } : null })
      let rootTurned = false
      if (rootAngle && (rootAngle.pitchDeg || rootAngle.yawDeg)) {
        const chains = motion.opChains()
        const ci = chains.findIndex(c => c.segments.length > 0 && CT.POINT_TARGET_OPS.includes(c.op))
        if (ci >= 0) {
          const segs = chains[ci].segments
          const got = CB.rootTurnOf([...segs.map(s => s.a), segs[segs.length - 1].b], bodyFrameNow(A.group, A.bones), rootAngle)
          if (got) { motion.bendChain(ci, [{ joint: 0, q: got.q }]); rootTurned = true }
        }
      }
      // afterSecondary: the chain bend of the place preview (bendBones)
      channels?.update()
      const ie = { chains: motion.opChains(), channels: [], targets: [] }
      const ir = { chains: [], channels: (channels?.channels ?? []).map(ch => ({ id: ch.id, o: ch.o, u: ch.u, accepts: ch.accepts })),
        targets: targetsNow(B.bones) }
      const hit = FIT.findContact(ie, ir, data.target)
      const w = hit ? FIT.contactSampleOf(ie, ir, hit, [0, 0, 0]) : null
      const bend = w ? FIT.bendSample(w, limits).bend : null
      if (bend && bend.turns.length) motion.bendChain(hit.chain, bend.turns)
      if (record.has(k + 1)) {
        const chain = motion.opChains()[0]
        frames.push({ frame: k + 1,
          points: chain ? [...chain.segments.map(s => s.a), chain.segments[chain.segments.length - 1].b] : [],
          raised: chain ? chain.raised : 0,
          matrices: A.bones.map(b => arr(b.matrixWorld)),
          occupants: motion.channelOccupants().map(o => ({ partner: o.partner, channel: o.channel, w: o.w, k: o.k, channelR: o.channelR,
            approach: o.approach, segments: o.segments })),
          rootTurned,
          bend: bend ? { deg: bend.deg, wantDeg: bend.wantDeg, limitDeg: bend.limitDeg, gate: bend.gate, atLimit: bend.atLimit,
            rootDeg: bend.rootDeg, innerDeg: bend.innerDeg } : null })
      }
    })
    return { frames }
  } finally { motion.dispose(); disposeAll([meshA, meshB]) }
}

export const dispatch = {
  channelCoords: (p, ch) => CH.channelCoords(p, chNow(ch)),
  inZone: (s, rho, ch, grow) => CH.inZone(s, rho, chNow(ch), grow ?? undefined),
  allowedRadius: (s, ch, rC) => CH.allowedRadius(s, chNow(ch), rC),
  effectiveChannelRadius: (r, rPart) => CH.effectiveChannelRadius(r, rPart),
  channelForPart: (ch, rPart) => chJson(CH.channelForPart(chNow(ch), rPart)),
  radialGuidanceAngle: (joint, tip, ch, rC) => CH.radialGuidanceAngle(joint, tip, chNow(ch), rC),
  depthJoint: list => CH.depthJoint(list),
  depthScale: (sTip, sE, ch, rC) => CH.depthScale(sTip, sE, chNow(ch), rC),
  stepEngagement: (prev, inputs, ch, dt) => {
    const out = []
    let state = prev
    for (const input of inputs) {
      state = CH.stepEngagement(state, { ...input, leverAngleDeg: input.leverAngleDeg >= 1e9 ? Infinity : input.leverAngleDeg }, chNow(ch), dt)
      out.push({ engaged: state.engaged, w: state.w })
    }
    return out
  },
  channelGate: (group, ch, reader, partner) => CH.channelGate(group, chNow(ch), { interaction: reader },
    { name: 'P', capsules: [], channels: [], interaction: partner }),
  suppressedIds: (tip, ch) => [...CH.suppressedIds(tip, chNow(ch))],
  mouthApproach: (s, rho, leverDeg, ch) => MO.mouthApproach(s, rho, leverDeg, ch),
  regionWeights: (positions, indices, weights, p, k, maxM) => {
    const got = CH.regionWeights(positions, indices, weights, p, k, maxM ?? Infinity)
    return got ? [...got].sort((x, y) => x[0] - y[0]) : null
  },
  bindChannels: bindChannelsValue,
  mouthChannel: (bones, suppress) => chJson(CT.mouthChannel(bones, new Set(suppress))),
  targetFrame: (id, bones) => CT.targetFrame(id, bones),
  orientAlong: (id, u, tip, base) => CT.orientAlong(id, u, tip, base),
  bodySphere: caps => PC.bodySphere(caps),
  reachSphere: (body, lever, hair) => PC.reachSphere(body, lever, hair ?? undefined),
  selectPartners: (reach, members, candidates, max) => PC.selectPartners(reach, new Set(members), candidates, max),
  planPartnerFrame: (figures, max) => {
    const asked = []
    const plan = PF.planPartnerFrame(figures.map(f => ({ name: f.name, root: f.root, bindRadius: f.bindRadius, reader: f.reader,
      lever: f.lever, members: f.members, body: () => { asked.push(f.name + ':body'); return f.body },
      reach: () => { asked.push(f.name + ':reach'); return f.reach } })), max)
    return { plan: [...plan], asked }
  },
  bendLimitsOf: v => CB.bendLimitsOf(v),
  bendLimitAt: (limits, raised) => CB.bendLimitAt(limits, raised),
  bendShares: (n, raised) => CB.bendShares(n, raised),
  bendGate: s => CB.bendGate(s),
  rootAngleOf: v => CB.rootAngleOf(v),
  solveChainBend: (points, o, u, limitDeg, opts) => bendJson(CB.solveChainBend(points, o, u, limitDeg, opts ?? {})),
  rootTurnOf: (points, frame, angle) => { const g = CB.rootTurnOf(points, frame, angle); return g ? { q: [...g.q], points: g.points } : null },
  bodyFrameOf: (h, sp, l, r) => CB.bodyFrameOf(h, sp, l, r),
  findContact: (entering, receiving, target) => FIT.findContact(entering, receiving, target),
  contactSample: (entering, receiving, hit) => {
    const w = FIT.contactSampleOf(entering, receiving, hit, [0, 0, 0])
    return w ? { tip: w.tip, base: w.base, o: w.o, u: w.u, chain: w.chain, raised: w.raised, channel: w.channel } : null
  },
  bendSample: (sample, limits) => { const g = FIT.bendSample({ ...sample, tip: sample.chain[sample.chain.length - 1], base: sample.chain[0], pivot: [0, 0, 0] }, limits)
    return { chain: g.sample.chain, bend: bendJson(g.bend) } },
  pairFrame: pairFrameValue,
}

// ---- the cases --------------------------------------------------------------------------------------------------

const cases = { rules: [], frame: [] }
const add = (file, label, fn, rawArgs, eps) => {
  const args = JSON.parse(JSON.stringify(rawArgs))
  const expect = dispatch[fn](...structuredClone(args))
  cases[file].push({ label, fn, args, expect: expect === undefined ? null : JSON.parse(JSON.stringify(expect)), ...(eps !== undefined ? { eps } : {}) })
  return expect
}
const near = (a, b, eps) => Math.abs(a - b) <= eps
const nearV = (a, b, eps) => a.length === b.length && a.every((x, i) => Math.abs(x - b[i]) <= eps)

const K = { id: 'pkg:k', o: [0, 1, 0], u: [0, 0, 1], depth: 0.1, r: 0.02, coneDeg: 45, funnel: 0.03, accepts: ['attached_part'],
  minLength: 0.5, compressMin: 0.6, kinds: null, suppress: ['hips', 'outer_waist'] }
const GROW = { h: CH.CHANNEL_HYST_M, deg: CH.CHANNEL_HYST_DEG, pastBottom: true }
assert.deepEqual({ ...CH.CHANNEL_GROW }, GROW)
assert.equal(CH.CHANNEL_BLEND_S, 0.2)

// [c1]
{
  const got = add('rules', '[c1] channelCoords of (0.03, 1.04, 0.02)', 'channelCoords', [[0.03, 1.04, 0.02], K])
  assert.ok(near(got.s, 0.02, 1e-12) && near(got.rho, 0.05, 1e-12), 'c1')
  add('rules', '[c1] channelCoords on a tilted channel', 'channelCoords', [[0.4, 1.3, -0.2],
    { ...K, o: [0.1, 1.2, 0.05], u: [0.6, 0, 0.8] }])
}
// [c2]
for (const [s, rho, grow, want] of [[0.05, 0.02, null, 'cylinder'], [0.05, 0.0201, null, null], [0.11, 0.01, null, null],
  [0.11, 0.01, GROW, 'cylinder'], [-0.01, 0.03, null, 'funnel'], [-0.01, 0.0301, null, null], [-0.031, 0, null, null],
  [-0.031, 0, GROW, 'funnel'], [0.05, 0.0249, GROW, 'cylinder'], [0, 0, null, 'cylinder'], [0.1, 0.02, null, 'cylinder'],
  [-0.03, 0.0499, null, 'funnel'], [0.3, 0.0251, GROW, null], [-0.02, 0.05, { h: 0.005 }, null]]) {
  const got = add('rules', '[c2] inZone(' + s + ', ' + rho + ')' + (grow ? ' grown ' + JSON.stringify(grow) : ''), 'inZone', [s, rho, K, grow])
  assert.equal(got, want, 'c2 ' + s + ' ' + rho)
}
// [c3]
for (const [s, rC, want] of [[0.05, 0.005, 0.015], [-0.01, 0.005, 0.025], [0.05, 0.05, 0], [0.5, 0.005, 0.015], [-0.03, 0, 0.05]])
  assert.ok(near(add('rules', '[c3] allowedRadius(s ' + s + ', r_c ' + rC + ')', 'allowedRadius', [s, K, rC]), want, 1e-12), 'c3')
// [c4]
for (const [r, rPart, want] of [[0.02, 0.018, 0.023], [0.02, 0.01, 0.02], [0.02, 0, 0.02], [0.02, 0.015, 0.02]])
  assert.ok(near(add('rules', '[c4] effectiveChannelRadius(' + r + ', ' + rPart + ')', 'effectiveChannelRadius', [r, rPart]), want, 1e-12), 'c4')
assert.ok(near(add('rules', '[c4] channelForPart grows R only', 'channelForPart', [K, 0.018]).r, 0.023, 1e-12))
assert.equal(add('rules', '[c4] channelForPart of a thin part: unchanged', 'channelForPart', [K, 0.01]).r, 0.02)
// [c5]
{
  const J = [0, 1, -0.1]
  const tipAt = deg => [J[0] + 0.2 * Math.sin(deg * DEG), 1, J[2] + 0.2 * Math.cos(deg * DEG)]
  const got = add('rules', '[c5] radialGuidanceAngle: lever 0.2 from the axis, tilted 20°', 'radialGuidanceAngle', [J, tipAt(20), K, 0.005])
  assert.ok(near(got.angle, 20 * DEG - Math.asin(0.075), 1e-9) && nearV(got.axis, [0, -1, 0], 1e-12), 'c5 ' + JSON.stringify(got))
  assert.ok(near(got.angle / DEG, 15.698777, 1e-5))
  assert.equal(add('rules', '[c5] a tip inside R\' needs no turn', 'radialGuidanceAngle', [J, tipAt(2), K, 0.005]), null)
  assert.equal(add('rules', '[c5] a tip in front of the funnel', 'radialGuidanceAngle', [[0, 1, -0.4], [0.2 * Math.sin(20 * DEG), 1, -0.4 + 0.2 * Math.cos(20 * DEG)], K, 0.005]), null)
  add('rules', '[c5] a tip in the funnel (s < 0)', 'radialGuidanceAngle', [[0.01, 1, -0.2], [0.05, 1.01, -0.02], K, 0.005])
  add('rules', '[c5] a joint off the axis, R\' = 0: the closest approach', 'radialGuidanceAngle', [[0.08, 1, 0.01], [0.09, 1.02, 0.07], K, 0.03])
  add('rules', '[c5] a purely radial lever: the plane of the lever and u', 'radialGuidanceAngle', [[0.01, 1, 0.05], [0.06, 1, 0.05], K, 0.005])
  add('rules', '[c5] a zero lever', 'radialGuidanceAngle', [[0.03, 1, 0.05], [0.03, 1, 0.05], K, 0.005])
  let seed = 9001
  const rnd = () => { seed = (seed * 1103515245 + 12345) % 2147483648; return seed / 2147483648 }
  for (let n = 0; n < 24; n++) {
    const ch = { ...K, o: [rnd() - 0.5, 1 + rnd() * 0.2, rnd() - 0.5], coneDeg: 15 + rnd() * 40, funnel: 0.02 + rnd() * 0.05,
      r: 0.012 + rnd() * 0.02, depth: 0.06 + rnd() * 0.1 }
    const d = [rnd() - 0.5, rnd() - 0.5, rnd() - 0.5], dl = Math.hypot(...d)
    ch.u = d.map(x => x / dl)
    const sJ = -0.12 + rnd() * 0.12, sT = sJ + 0.04 + rnd() * 0.12
    const side = [ch.u[1], -ch.u[0], 0], sl = Math.hypot(...side) || 1
    const e1 = side.map(x => x / sl), e2 = [ch.u[1] * e1[2] - ch.u[2] * e1[1], ch.u[2] * e1[0] - ch.u[0] * e1[2], ch.u[0] * e1[1] - ch.u[1] * e1[0]]
    const at = (s, a, b) => ch.o.map((x, i) => x + ch.u[i] * s + e1[i] * a + e2[i] * b)
    add('rules', '[c5] random ' + String(n).padStart(2, '0'), 'radialGuidanceAngle',
      [at(sJ, (rnd() - 0.5) * 0.04, (rnd() - 0.5) * 0.04), at(sT, (rnd() - 0.5) * 0.12, (rnd() - 0.5) * 0.12), ch, rnd() * 0.012])
  }
}
// [c6]
for (const [list, want] of [[[-0.05, -0.01, 0.02], 2], [[-0.05, -0.01], 1], [[-0.02, -0.02], 1], [[0.01, 0.05], 0], [[], -1], [[-0.01, -0.05], 0]])
  assert.equal(add('rules', '[c6] depthJoint(' + JSON.stringify(list) + ')', 'depthJoint', [list]), want)
// [c7]
for (const [sTip, sE, want] of [[0.12, 0.02, 0.75], [0.2, 0.02, 0.6], [0.09, 0.02, 1], [0.12, -0.03, 0.125 / 0.15], [0.095, 0.02, 1], [0.12, 0.12, 1]])
  assert.ok(near(add('rules', '[c7] depthScale(s_tip ' + sTip + ', s_e ' + sE + ')', 'depthScale', [sTip, sE, K, 0.005]), want, 1e-12), 'c7')
// [c8]
{
  const inZone = { gate: true, tipInZone: true, tipInGrownZone: true, leverAngleDeg: 10 }
  const out = { gate: true, tipInZone: false, tipInGrownZone: false, leverAngleDeg: 1e9 }
  const got = add('rules', '[c8] engage over 0.2 s, hold, release over 0.2 s', 'stepEngagement',
    [{ engaged: false, w: 0 }, [inZone, inZone, inZone, inZone, inZone, out, out, out, out, out], K, 0.05])
  assert.ok(nearV(got.map(x => x.w), [0.25, 0.5, 0.75, 1, 1, 0.75, 0.5, 0.25, 0, 0], 1e-12), 'c8 ' + JSON.stringify(got))
  assert.deepEqual(got.map(x => x.engaged), [true, true, true, true, true, false, false, false, false, false])
  const steep = add('rules', '[c8] a lever at 50° > α never engages', 'stepEngagement', [{ engaged: false, w: 0 }, [{ ...inZone, leverAngleDeg: 50 }, { ...inZone, leverAngleDeg: 50 }], K, 0.05])
  assert.ok(steep.every(x => !x.engaged && x.w === 0))
  const gate = add('rules', '[c8] a failed gate never engages, and releases', 'stepEngagement', [{ engaged: true, w: 1 }, [{ ...inZone, gate: false }, inZone, { ...inZone, tipInZone: false }], K, 0.1])
  assert.deepEqual(gate.map(x => x.engaged), [false, true, true])
  add('rules', '[c8] engaged stays engaged in the grown zone only', 'stepEngagement', [{ engaged: true, w: 0.4 }, [{ ...out, tipInGrownZone: true }, out], K, 0.03])
  add('rules', '[c8] a negative dt does not move w', 'stepEngagement', [{ engaged: false, w: 0.3 }, [inZone], K, -1])
}
// [c9]
{
  const kinds = { ...K, kinds: ['hug', 'dance'] }
  const I = { id: 'i1', kind: 'hug' }
  for (const [label, group, ch, reader, partner, want] of [
    ['accepted, same interaction', { op: 'attached_part', length: 1 }, K, { id: 'i1' }, I, true],
    ['op not accepted', { op: 'protrusion', length: 1 }, K, { id: 'i1' }, I, false],
    ['no op', { length: 1 }, K, { id: 'i1' }, I, false],
    ['length below min_length', { op: 'attached_part', length: 0.4 }, K, { id: 'i1' }, I, false],
    ['length at min_length', { op: 'attached_part', length: 0.5 }, K, { id: 'i1' }, I, true],
    ['another interaction', { op: 'attached_part', length: 1 }, K, { id: 'i2' }, I, false],
    ['the reader in none', { op: 'attached_part', length: 1 }, K, null, I, false],
    ['the partner in none', { op: 'attached_part', length: 1 }, K, { id: 'i1' }, null, false],
    ['a kind among interaction_kinds', { op: 'attached_part', length: 1 }, kinds, { id: 'i1' }, I, true],
    ['a kind outside interaction_kinds', { op: 'attached_part', length: 1 }, kinds, { id: 'i1' }, { id: 'i1', kind: 'wave' }, false]])
    assert.equal(add('rules', '[c9] channelGate: ' + label, 'channelGate', [group, ch, reader, partner]), want, label)
}
// [c10]
assert.deepEqual(add('rules', '[c10] suppressedIds: a tip in C', 'suppressedIds', [[0.01, 1, 0.05], K]), ['hips', 'outer_waist'])
assert.deepEqual(add('rules', '[c10] suppressedIds: a tip in the funnel', 'suppressedIds', [[0.01, 1, -0.01], K]), [])
assert.deepEqual(add('rules', '[c10] suppressedIds: a tip outside', 'suppressedIds', [[0.2, 1, 0.05], K]), [])
// [c11]
{
  const M = { r: 0.02, funnel: 0.03, coneDeg: 35 }
  for (const [s, rho, lever, want] of [[-0.05, 0, 0, 0.5], [0, 0, 0, 1], [-0.07, 0, 0, 0], [-0.05, 0, 51, 0], [-0.05, 0, 49, 0.5], [-0.05, 0.5, 0, 0], [-0.06, 0.01, 20, 0.25]])
    assert.ok(near(add('rules', '[c11] mouthApproach(s ' + s + ', ρ ' + rho + ', lever ' + lever + '°)', 'mouthApproach', [s, rho, lever, M]), want, 1e-12), 'c11 ' + s)
}
// [rw1]
{
  const pos = [0, 0, 0, 0.01, 0, 0, 0.02, 0, 0, 1, 0, 0]
  const idx = [0, 0, 0, 0, 0, 1, 0, 0, 1, 0, 0, 0, 2, 0, 0, 0]
  const wts = [1, 0, 0, 0, 0.5, 0.5, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0]
  const W = (label, p, k, maxM, want) => {
    const got = add('rules', '[rw1] regionWeights: ' + label, 'regionWeights', [pos, idx, wts, p, k, maxM])
    if (want === null) assert.equal(got, null, label)
    else assert.ok(got.length === want.length && got.every((e, i) => e[0] === want[i][0] && near(e[1], want[i][1], 1e-12)), label + ' ' + JSON.stringify(got))
  }
  W('the 2 nearest', [0, 0, 0], 2, 0.035, [[0, 0.75], [1, 0.25]])
  W('within 0.035', [0, 0, 0], 32, 0.035, [[0, 0.5], [1, 0.5]])
  W('within 0.005', [0, 0, 0], 32, 0.005, [[0, 1]])
  W('none in reach', [5, 0, 0], 32, 0.035, null)
  W('uncapped', [0, 0, 0], 32, null, [[0, 0.375], [1, 0.375], [2, 0.25]])
  W('the nearest replaces a farther one (k 1)', [0.019, 0, 0], 1, 0.035, [[1, 1]])
}
// [bc] the binding
const ringAt = (c, r, n = 8) => Array.from({ length: n }, (_, i) => [c[0] + r * Math.cos(i * 2 * Math.PI / n), c[1], c[2] + r * Math.sin(i * 2 * Math.PI / n)]).flat()
const rep = (row, n) => Array.from({ length: n }, () => row).flat()
const Rbones = [{ name: 'mixamorig:Hips', parent: null, matrix: T(0, 0.9, 0) }, { name: 'mixamorig:LeftUpLeg', parent: 0, matrix: T(0.1, 0, 0) },
  { name: 'mixamorig:RightUpLeg', parent: 0, matrix: T(-0.1, 0, 0) }]
const Rchannel = { id: 'pkg:chan', kind: 'channel', a: 'mixamorig:Hips', b: 'mixamorig:Hips', a_pos: [0, 0.8, 0.05], b_pos: [0, 0.8, 0.15], r: 0.02,
  cone_deg: 30, funnel: 0.04, accepts: ['attached_part'], min_length: 0, compress_min: 0.6, suppress: ['hips'],
  frame: { side: [1, 0, 0], up: [0, 1, 0], front: [0, 0, 1] }, placement: 'declared', applied: null }
const Rpayload = { version: C.COLLISION_VERSION, capsules: [{ id: 'hips', a: 'mixamorig:Hips', b: 'mixamorig:Hips', r: 0.1, region: 'torso' }], channels: [Rchannel] }
const Rring = { positions: ringAt([0, 0.8, 0.05], 0.01), indices: rep([1, 2, 0, 0], 8), weights: rep([0.5, 0.5, 0, 0], 8) }
{
  const bind = add('rules', '[bc1] bindChannels at bind', 'bindChannels', [{ bones: Rbones, meshes: [Rring], payload: Rpayload, pose: [] }])
  assert.ok(bind.length === 1 && nearV(bind[0].o, [0, 0.8, 0.05], 1e-7) && nearV(bind[0].u, [0, 0, 1], 1e-7) && near(bind[0].depth, 0.1, 1e-7)
    && near(bind[0].r, 0.02, 1e-12) && near(bind[0].funnel, 0.04, 1e-12) && bind[0].coneDeg === 30, 'bc1 bind ' + JSON.stringify(bind))
  const both = add('rules', '[bc1] both legs moved 0.1 along +z: the opening follows its skin', 'bindChannels',
    [{ bones: Rbones, meshes: [Rring], payload: Rpayload, pose: [[1, T(0.1, 0, 0.1)], [2, T(-0.1, 0, 0.1)]] }])
  assert.ok(nearV(both[0].o, [0, 0.8, 0.15], 1e-7) && nearV(both[0].u, [0, 0, 1], 1e-7) && near(both[0].depth, 0.1, 1e-7), 'bc1 ' + JSON.stringify(both))
  const one = add('rules', '[bc2] one leg moved: half the way', 'bindChannels',
    [{ bones: Rbones, meshes: [Rring], payload: Rpayload, pose: [[1, T(0.1, 0, 0.1)]] }])
  assert.ok(nearV(one[0].o, [0, 0.8, 0.1], 1e-7), 'bc2 ' + JSON.stringify(one))
  const far = { ...Rring, positions: Rring.positions.map((v, i) => (i % 3 === 0 ? v + 1 : v)) }
  const joint = add('rules', '[bc3] no vertex in reach: the joint rule', 'bindChannels',
    [{ bones: Rbones, meshes: [far], payload: Rpayload, pose: [[1, T(0.1, 0, 0.1)], [2, T(-0.1, 0, 0.1)]] }])
  assert.ok(nearV(joint[0].o, [0, 0.8, 0.05], 1e-7), 'bc3 ' + JSON.stringify(joint))
  const garment = add('rules', '[bc4] a garment mesh gives no weights', 'bindChannels',
    [{ bones: Rbones, meshes: [far, { ...Rring, garment: true }], payload: Rpayload, pose: [[1, T(0.1, 0, 0.1)], [2, T(-0.1, 0, 0.1)]] }])
  assert.ok(nearV(garment[0].o, [0, 0.8, 0.05], 1e-7), 'bc4 ' + JSON.stringify(garment))
  assert.equal(add('rules', '[bc4] another payload version → null', 'bindChannels',
    [{ bones: Rbones, meshes: [Rring], payload: { ...Rpayload, version: 8 }, pose: [] }]), null)
  // the legs turned (the hip flexion of Ruling A116), a second body mesh with more vertices in reach, the mouth last
  const hull = { positions: [...ringAt([0, 0.8, 0.05], 0.02, 12), ...ringAt([0, 0.8, 0.15], 0.02, 6)], indices: rep([0, 1, 0, 0], 18), weights: rep([0.7, 0.3, 0, 0], 18) }
  const TR = (t, q) => arr(new THREE.Matrix4().compose(new THREE.Vector3(...t), new THREE.Quaternion(...q), new THREE.Vector3(1, 1, 1)))
  const flex = [[1, TR([0.1, 0, 0], qAxis([1, 0, 0], -70))], [2, TR([-0.1, 0, 0], qAxis([1, 0, 0], -55))]]
  add('rules', '[bc5] hips flexed: ring mesh', 'bindChannels', [{ bones: Rbones, meshes: [Rring], payload: Rpayload, pose: flex }])
  add('rules', '[bc5] hips flexed: the mesh with the most vertices in reach wins (hull 12 > ring 8)', 'bindChannels',
    [{ bones: Rbones, meshes: [Rring, hull], payload: Rpayload, pose: flex }])
  const headBones = [...Rbones, { name: 'mixamorig:Head', parent: 0, matrix: T(0, 0.7, 0) }, { name: 'mixamorig:HeadTop_End', parent: 3, matrix: T(0, 0.2, 0) },
    { name: 'mixamorig:LeftEye', parent: 3, matrix: T(0.03, 0.05, 0.08) }, { name: 'mixamorig:RightEye', parent: 3, matrix: T(-0.03, 0.05, 0.08) }]
  const withHead = { ...Rpayload, capsules: [...Rpayload.capsules, { id: 'head', a: 'mixamorig:Head', b: 'mixamorig:Head', r: 0.1, region: 'head' }] }
  const head = add('rules', '[bc6] a figure with a head gets its mouth channel last', 'bindChannels',
    [{ bones: headBones, meshes: [Rring], payload: withHead, pose: [[3, TR([0, 0.7, 0], qAxis([0, 1, 0], 25))]] }])
  assert.ok(head.length === 2 && head[1].id === 'mouth' && head[1].suppress.join() === 'head', 'bc6')
  add('rules', '[bc6] the measured mouth of the payload, bound to the head joint', 'bindChannels',
    [{ bones: headBones, meshes: [Rring], payload: { ...withHead, mouth: { a: 'mixamorig:Head', a_pos: [0, 1.62, 0.09], b_pos: [0, 1.62, 0.04] } },
      pose: [[3, TR([0, 0.7, 0], qAxis([1, 0, 0], 15))]] }])
  add('rules', '[bc6] a BUILT mouth channel in the payload: no head-bone mouth beside it', 'bindChannels',
    [{ bones: headBones, meshes: [Rring], payload: { ...withHead, channels: [Rchannel, { ...Rchannel, id: 'mouth', a: 'mixamorig:Head', b: 'mixamorig:Head',
      a_pos: [0, 1.63, 0.1], b_pos: [0, 1.64, 0.02], r: 0.018 }] }, pose: [] }])
  add('rules', '[bc6] only a head, no declared channel', 'bindChannels',
    [{ bones: headBones, meshes: [Rring], payload: { ...withHead, channels: [] }, pose: [] }])
  assert.equal(add('rules', '[bc6] neither a channel nor a head → null', 'bindChannels',
    [{ bones: Rbones, meshes: [Rring], payload: { ...Rpayload, channels: [] }, pose: [] }]), null)
}
// [m] the mouth
{
  const bones = { head: [0, 1.6, 0], headtop_end: [0, 1.8, 0], lefteye: [0.03, 1.65, 0.08], righteye: [-0.03, 1.65, 0.08] }
  const got = add('rules', '[m1] mouthChannel from the head bones', 'mouthChannel', [bones, ['head']])
  assert.ok(nearV(got.o, [0, 1.63, 0.1], 1e-12) && nearV(got.u, [0, Math.sin(20 * DEG), -Math.cos(20 * DEG)], 1e-12)
    && near(got.depth, 0.1, 1e-12) && near(got.r, 0.02, 1e-12) && near(got.funnel, 0.03, 1e-12) && got.coneDeg === 35
    && got.minLength === 0 && got.compressMin === 0.6 && got.kinds === null && got.id === 'mouth', 'm1 ' + JSON.stringify(got))
  assert.ok(nearV(got.u, [0, 0.342020, -0.939693], 1e-6))
  assert.equal(add('rules', '[m1] no head → null', 'mouthChannel', [{ lefteye: [0, 0, 0] }, []]), null)
  add('rules', '[m1] no head-top end: the head bone\'s +Y and scale', 'mouthChannel', [{ head: [0, 1.6, 0], headY: [0, 1.1, 0], headZ: [0, 0, 1] }, []])
  assert.equal(add('rules', '[m1] no face direction → null', 'mouthChannel', [{ head: [0, 1.6, 0], headtop_end: [0, 1.8, 0] }, []]), null)
  const measured = add('rules', '[m2] the measured mouth', 'mouthChannel', [{ ...bones, mouthO: [0, 1.62, 0.09], mouthB: [0, 1.62, 0.04] }, []])
  assert.ok(nearV(measured.o, [0, 1.62, 0.09], 1e-12) && nearV(measured.u, [0, Math.sin(20 * DEG), -Math.cos(20 * DEG)], 1e-12), 'm2')
  add('rules', '[m2] a tilted head', 'mouthChannel', [{ head: [0.1, 1.5, 0.2], headtop_end: [0.13, 1.69, 0.24], lefteye: [0.14, 1.56, 0.27], righteye: [0.07, 1.57, 0.28] }, ['head', 'skull']])
}
// [t] the hand
{
  const hand = { lefthand: [0, 0, 0], lefthandmiddle1: [0.1, 0, 0], lefthandindex1: [0.09, 0, 0.02], lefthandpinky1: [0.09, 0, -0.03] }
  const got = add('rules', '[t1] targetFrame hand_left', 'targetFrame', ['hand_left', hand])
  assert.ok(nearV(got.o, [0.05, 0, 0], 1e-12) && nearV(got.u, [0, 0, -1], 1e-12) && got.r === 0.025, 't1')
  const noMid = add('rules', '[t1] without the middle-finger root', 'targetFrame', ['hand_left', { lefthand: hand.lefthand, lefthandindex1: hand.lefthandindex1, lefthandpinky1: hand.lefthandpinky1 }])
  assert.ok(nearV(noMid.o, [0.045, 0, -0.0025], 1e-12), 't1 mid')
  assert.equal(add('rules', '[t1] no index root → null', 'targetFrame', ['hand_left', { lefthand: [0, 0, 0], lefthandpinky1: [0.09, 0, -0.03] }]), null)
  assert.equal(add('rules', '[t1] the other hand has no bones → null', 'targetFrame', ['hand_right', hand]), null)
  add('rules', '[t1] targetFrame hand_right', 'targetFrame', ['hand_right', { righthand: [0.4, 1.1, 0.2], righthandmiddle1: [0.45, 1.02, 0.25],
    righthandindex1: [0.47, 1.04, 0.23], righthandpinky1: [0.42, 1.01, 0.28] }])
  assert.ok(nearV(add('rules', '[t1] orientAlong flips a hand along the shaft', 'orientAlong', ['hand_left', [0, 0, -1], [0, 0, 0.3], [0, 0, 0.1]]), [0, 0, 1], 0))
  assert.ok(nearV(add('rules', '[t1] orientAlong keeps a channel', 'orientAlong', ['pkg:k', [0, 0, -1], [0, 0, 0.3], [0, 0, 0.1]]), [0, 0, -1], 0))
}
// [ps] spheres and selection
{
  const body = add('rules', '[ps1] bodySphere of one capsule', 'bodySphere', [[{ a: [0, 0, 0], b: [0, 2, 0], r: 0.1 }]])
  assert.ok(nearV(body.c, [0, 1, 0], 1e-12) && near(body.r, 1.1, 1e-12), 'ps1')
  assert.equal(add('rules', '[ps1] bodySphere of none', 'bodySphere', [[]]), null)
  add('rules', '[ps1] bodySphere of three capsules', 'bodySphere', [[{ a: [0, 0.9, 0], b: [0, 1.4, 0.02], r: 0.14 }, { a: [0.2, 1.4, 0], b: [0.5, 1.2, 0.1], r: 0.05 }, { a: [0, 1.6, 0], b: [0, 1.7, 0], r: 0.1 }]])
  assert.ok(near(add('rules', '[ps1] reachSphere grows by the lever', 'reachSphere', [body, 0.2, null]).r, 1.3, 1e-12))
  assert.ok(near(add('rules', '[ps1] reachSphere reaches a hair sphere', 'reachSphere', [body, 0.2, [{ c: [0, 2.5, 0], r: 0.1 }]]).r, 1.6, 1e-12))
  assert.ok(near(add('rules', '[ps1] a negative lever grows nothing', 'reachSphere', [body, -1, null]).r, 1.1, 1e-12))
  const reach = { c: [0, 0, 0], r: 1 }
  const cands = [{ name: 'P', body: { c: [1.5, 0, 0], r: 0.6 } }, { name: 'Q', body: { c: [1.2, 0, 0], r: 0.5 } }, { name: 'S', body: { c: [3, 0, 0], r: 0.5 } },
    { name: 'M', body: { c: [1.59, 0, 0], r: 0.6 } }]
  assert.deepEqual(add('rules', '[ps2] selectPartners by gap', 'selectPartners', [reach, [], cands, 4]), ['Q', 'P', 'M'])
  assert.deepEqual(add('rules', '[ps2] members first', 'selectPartners', [reach, ['M', 'S'], cands, 4]), ['M', 'Q', 'P'])
  assert.deepEqual(add('rules', '[ps2] at most max', 'selectPartners', [reach, ['M'], cands, 2]), ['M', 'Q'])
  assert.deepEqual(add('rules', '[ps2] equal gaps keep the candidates\' order', 'selectPartners', [reach, [], [cands[0], { name: 'P2', body: cands[0].body }], 4]), ['P', 'P2'])
  assert.deepEqual(add('rules', '[ps2] max 0', 'selectPartners', [reach, [], cands, 0]), [])
  const fig = (name, x, over = {}) => ({ name, root: [x, 0, 0], bindRadius: 1, reader: false, lever: 0, members: [], body: { c: [x, 1, 0], r: 1.4 }, reach: { c: [x, 1, 0], r: 1.4 }, ...over })
  const A = fig('A', 0, { reader: true, lever: 0.2, reach: { c: [0, 1, 0], r: 1.2 }, body: { c: [0, 1, 0], r: 1 } })
  const got = add('rules', '[pp1] planPartnerFrame: one reader, one partner in reach, one beyond the prefilter', 'planPartnerFrame', [[A, fig('B', 2.5), fig('C', 5)], 4])
  assert.deepEqual(got, { plan: [['A', ['B']]], asked: ['A:reach', 'B:body'] })
  assert.deepEqual(add('rules', '[pp1] a reader alone reads nobody (no sphere asked)', 'planPartnerFrame', [[A], 4]), { plan: [['A', []]], asked: [] })
  assert.deepEqual(add('rules', '[pp1] no reader → an empty plan', 'planPartnerFrame', [[fig('B', 2.5), fig('C', 5)], 4]), { plan: [], asked: [] })
  add('rules', '[pp1] two readers, members first, a body asked once', 'planPartnerFrame',
    [[{ ...A, members: ['C'] }, fig('B', 1.5, { reader: true, lever: 0.1 }), fig('C', 2.4), fig('D', 2.0, { body: null })], 4])
  add('rules', '[pp1] a reader whose capsules cannot be bound', 'planPartnerFrame', [[{ ...A, reach: null }, fig('B', 2.5)], 4])
  add('rules', '[pp1] the same name is never a partner', 'planPartnerFrame', [[A, fig('A', 1.0), fig('B', 2.5)], 1])
}
// [b] the chain bend
const alongX = n => Array.from({ length: n + 1 }, (_, k) => [0.03 * k, 0, 0])
const alongZ = (n, y = 0) => Array.from({ length: n + 1 }, (_, k) => [0, y, 0.03 * k])
{
  const D = { raised: { totalDeg: 15 }, resting: { totalDeg: 120 } }
  for (const [r, want] of [[0, 120], [1, 15], [0.5, 67.5], [2, 15], [-1, 120]])
    assert.ok(near(add('rules', '[b1] bendLimitAt(raised ' + r + ')', 'bendLimitAt', [D, r]), want, 1e-12), 'b1')
  assert.deepEqual(add('rules', '[b1] bendLimitsOf completes from the defaults', 'bendLimitsOf', [{ raised: { total_deg: 10 } }]), { raised: { totalDeg: 10 }, resting: { totalDeg: 120 } })
  assert.deepEqual(add('rules', '[b1] bendLimitsOf of junk', 'bendLimitsOf', ['x']), D)
  assert.deepEqual(add('rules', '[b1] bendLimitsOf ignores a stale per-joint key', 'bendLimitsOf', [{ raised: { joint_deg: 5 }, resting: { total_deg: 90 } }]), { raised: { totalDeg: 15 }, resting: { totalDeg: 90 } })
  assert.deepEqual(add('rules', '[b1] rootAngleOf', 'rootAngleOf', [{ pitch_deg: 12, yaw_deg: -4 }]), { pitchDeg: 12, yawDeg: -4 })
  assert.deepEqual(add('rules', '[b1] rootAngleOf of junk', 'rootAngleOf', [{ pitch_deg: '12' }]), { pitchDeg: 0, yawDeg: 0 })
  assert.ok(nearV(add('rules', '[b1] bendShares(4, 0)', 'bendShares', [4, 0]), [0.25, 0.25, 0.25, 0.25], 1e-12))
  assert.ok(nearV(add('rules', '[b1] bendShares(4, 1)', 'bendShares', [4, 1]), [1, 0, 0, 0], 1e-12))
  assert.ok(nearV(add('rules', '[b1] bendShares(4, 0.5)', 'bendShares', [4, 0.5]), [0.625, 0.125, 0.125, 0.125], 1e-12))
  assert.deepEqual(add('rules', '[b1] bendShares(0, 0)', 'bendShares', [0, 0]), [])
  for (const [s, want] of [[-0.08, 0], [-0.03, 1], [-0.055, 0.5], [0.02, 1], [-0.2, 0]])
    assert.ok(near(add('rules', '[b1] bendGate(' + s + ')', 'bendGate', [s]), want, 1e-12), 'gate')
  const rootOnly = add('rules', '[b2] the root alone (r 1): asin(0.01 / 0.12)', 'solveChainBend', [alongX(4), [0.12, 0.01, 0], [1, 0, 0], 120, { raised: 1 }])
  assert.ok(near(rootOnly.deg, Math.asin(0.01 / 0.12) / DEG, 1e-6) && near(rootOnly.deg, 4.780192, 1e-5) && rootOnly.turns.length === 1 && rootOnly.turns[0].joint === 0, 'b2 ' + rootOnly.deg)
  let lo = 0, hi = 0.2
  for (let i = 0; i < 80; i++) { const m = (lo + hi) / 2; if (0.03 * [1, 2, 3, 4].reduce((a, k) => a + Math.sin(k * m), 0) - 0.01 < 0) lo = m; else hi = m }
  assert.ok(near(lo / DEG, 1.91341, 1e-4))
  const arc = add('rules', '[b3] the uniform arc (r 0): every joint φ', 'solveChainBend', [alongX(4), [0.12, 0.01, 0], [1, 0, 0], 120, { raised: 0 }])
  assert.ok(near(arc.deg, 4 * lo / DEG, 1e-5) && near(arc.rootDeg, lo / DEG, 1e-5) && near(arc.points[4][1], 0.01, 1e-7) && arc.turns.length === 4, 'b3 ' + arc.deg)
  const gated = add('rules', '[b4] the tip 8 cm before the opening: no turn', 'solveChainBend', [alongX(4), [0.20, 0.01, 0], [1, 0, 0], 120, { raised: 0 }])
  assert.ok(gated.deg === 0 && gated.gate === 0 && gated.turns.length === 0, 'b4')
  const cut = add('rules', '[b4] the limit cuts the turn (r 0.5, 4°)', 'solveChainBend', [alongX(4), [0.12, 0.05, 0], [1, 0, 0], 4, { raised: 0.5 }])
  assert.ok(near(cut.deg, 4, 1e-9) && near(cut.rootDeg, 2.5, 1e-9) && near(cut.innerDeg, 1.5, 1e-9) && cut.atLimit, 'b4 cut')
  add('rules', '[b4] the limit cuts the root-only turn', 'solveChainBend', [alongX(4), [0.12, 0.05, 0], [1, 0, 0], 10, { raised: 1 }])
  add('rules', '[b4] a half gate (s_tip −0.055)', 'solveChainBend', [alongX(4), [0.175, 0.03, 0], [1, 0, 0], 15, { raised: 1 }])
  add('rules', '[b4] a channel: the joints near the opening follow the axis (r 1)', 'solveChainBend', [alongZ(4), [0, 0.01, 0.07], [0, 0, 1], 15, { channel: true, raised: 1 }])
  add('rules', '[b4] a channel, resting', 'solveChainBend', [alongZ(4), [0, 0.01, 0.07], [0, 0, 1], 120, { channel: true, raised: 0 }])
  add('rules', '[b4] a channel, half raised, a skew axis', 'solveChainBend', [alongZ(5), [0.004, 0.012, 0.1], [0.05, -0.1, 0.9937303457], 67.5, { channel: true, raised: 0.5 }])
  add('rules', '[b4] a single link', 'solveChainBend', [[[0, 0, 0], [0, 0, 0.1]], [0.01, 0, 0.1], [0, 0, 1], 120, { raised: 0 }])
  add('rules', '[b4] no options: the root alone', 'solveChainBend', [alongX(3), [0.09, 0.01, 0], [1, 0, 0], 120, null])
  add('rules', '[b4] a limit of 0', 'solveChainBend', [alongX(4), [0.12, 0.01, 0], [1, 0, 0], 0, { raised: 0 }])
  add('rules', '[b4] already on the axis', 'solveChainBend', [alongX(4), [0.12, 0, 0], [1, 0, 0], 120, { raised: 0 }])
  let seed = 777
  const rnd = () => { seed = (seed * 1103515245 + 12345) % 2147483648; return seed / 2147483648 }
  for (let n = 0; n < 16; n++) {
    const links = 1 + Math.floor(rnd() * 5)
    const pts = [[rnd() - 0.5, 1 + rnd() * 0.2, rnd() - 0.5]]
    for (let k = 0; k < links; k++) pts.push([pts[k][0] + (rnd() - 0.5) * 0.02, pts[k][1] + (rnd() - 0.5) * 0.02, pts[k][2] + 0.02 + rnd() * 0.03])
    const d = [(rnd() - 0.5) * 0.6, (rnd() - 0.5) * 0.6, 1], dl = Math.hypot(...d)
    const tip = pts[links]
    const o = [tip[0] + (rnd() - 0.5) * 0.04, tip[1] + (rnd() - 0.5) * 0.04, tip[2] + (rnd() - 0.6) * 0.08]
    add('rules', '[b4] random ' + String(n).padStart(2, '0') + ' (' + links + ' links)', 'solveChainBend',
      [pts, o, d.map(x => x / dl), 10 + rnd() * 110, { channel: rnd() < 0.5, raised: n % 4 === 0 ? 1 : n % 4 === 1 ? 0 : rnd() }])
  }
  const straight = [[0, 0, 0], [0, 0, 0.1], [0, 0, 0.2]], frame = { side: [1, 0, 0], up: [0, 1, 0] }
  const pitch = add('rules', '[b5] rootTurnOf pitch +30°', 'rootTurnOf', [straight, frame, { pitchDeg: 30, yawDeg: 0 }])
  assert.ok(nearV(pitch.points[2], [0, 0.1, 0.2 * Math.cos(30 * DEG)], 1e-12), 'b5 pitch ' + pitch.points[2])
  const yaw = add('rules', '[b5] rootTurnOf yaw +30°', 'rootTurnOf', [straight, frame, { pitchDeg: 0, yawDeg: 30 }])
  assert.ok(nearV(yaw.points[2], [-0.1, 0, 0.2 * Math.cos(30 * DEG)], 1e-12), 'b5 yaw ' + yaw.points[2])
  const clamped = add('rules', '[b5] rootTurnOf pitch 90° is clamped to 60°', 'rootTurnOf', [straight, frame, { pitchDeg: 90, yawDeg: 0 }])
  assert.ok(nearV(clamped.points[2], [0, 0.2 * Math.sin(60 * DEG), 0.1], 1e-12), 'b5 clamp')
  assert.equal(add('rules', '[b5] rootTurnOf of a zero angle', 'rootTurnOf', [straight, frame, { pitchDeg: 0, yawDeg: 0 }]), null)
  assert.equal(add('rules', '[b5] rootTurnOf of no angle', 'rootTurnOf', [straight, frame, null]), null)
  add('rules', '[b5] rootTurnOf pitch and yaw in a turned body frame', 'rootTurnOf', [[[0.1, 1, 0.2], [0.12, 1.01, 0.25], [0.13, 1.0, 0.31]],
    { side: [0.8, 0, -0.6], up: [0.06, 0.995, 0.08] }, { pitchDeg: -25, yawDeg: 12 }])
  const bf = add('rules', '[b5] bodyFrameOf', 'bodyFrameOf', [[0, 0, 0], [0, 0.1, 0.02], [0.1, 0, 0], [-0.1, 0, 0]])
  assert.ok(nearV(bf.side, [1, 0, 0], 1e-12) && nearV(bf.up, [0, 0.1 / Math.hypot(0.1, 0.02), 0.02 / Math.hypot(0.1, 0.02)], 1e-12), 'b5 frame')
  assert.equal(add('rules', '[b5] bodyFrameOf of coincident hips', 'bodyFrameOf', [[0, 0, 0], [0, 0.1, 0], [0.1, 0, 0], [0.1, 0, 0]]), null)
  add('rules', '[b5] bodyFrameOf of a leaning body', 'bodyFrameOf', [[0.2, 0.9, 0.1], [0.25, 1.0, 0.16], [0.29, 0.88, 0.05], [0.11, 0.9, 0.13]])
}
// [fc] finding the contact and sampling it
{
  const seg = (z0, z1) => ({ a: [0, 1, z0], b: [0, 1, z1], r: 0.01 })
  const entering = { chains: [{ op: 'protrusion', raised: 0, segments: [seg(0, 0.05)] }, { op: 'attached_part', raised: 0.4, segments: [seg(0.05, 0.09), seg(0.09, 0.13)] },
    { op: 'appendage_chain', raised: 1, segments: [] }] }
  const receiving = { channels: [{ id: 'mouth', o: [0, 1.6, 0.3], u: [0, 0.342, -0.94], accepts: ['attached_part', 'appendage_chain'] },
    { id: 'pkg:k', o: [0.01, 1, 0.2], u: [0, 0, 2], accepts: ['attached_part'] }],
    targets: [{ id: 'hand_left', o: [0.2, 1.1, 0.15], u: [0, 0, -1] }] }
  assert.deepEqual(add('rules', '[fc1] findContact channel: a declared one, never the mouth', 'findContact', [entering, receiving, 'channel']), { chain: 1, channel: 'pkg:k' })
  assert.deepEqual(add('rules', '[fc1] findContact mouth', 'findContact', [entering, receiving, 'mouth']), { chain: 1, channel: 'mouth' })
  assert.deepEqual(add('rules', '[fc1] findContact hand_left', 'findContact', [entering, receiving, 'hand_left']), { chain: 1, channel: 'hand_left' })
  assert.equal(add('rules', '[fc1] findContact hand_right: no such target', 'findContact', [entering, receiving, 'hand_right']), null)
  assert.equal(add('rules', '[fc1] findContact none', 'findContact', [entering, receiving, 'none']), null)
  assert.equal(add('rules', '[fc1] findContact: no accepted chain', 'findContact', [{ chains: [entering.chains[0]] }, receiving, 'channel']), null)
  const smp = add('rules', '[fc2] contactSample of a channel: unit axis, the chain points', 'contactSample', [entering, receiving, { chain: 1, channel: 'pkg:k' }])
  assert.ok(nearV(smp.u, [0, 0, 1], 1e-12) && smp.chain.length === 3 && smp.channel === true && smp.raised === 0.4, 'fc2')
  const hand = add('rules', '[fc2] contactSample of a hand: the axis runs along the shaft', 'contactSample', [entering, receiving, { chain: 1, channel: 'hand_left' }])
  assert.ok(nearV(hand.u, [0, 0, 1], 1e-12) && hand.channel === false, 'fc2 hand')
  assert.equal(add('rules', '[fc2] contactSample: a missing channel', 'contactSample', [entering, receiving, { chain: 1, channel: 'pkg:x' }]), null)
  add('rules', '[fc3] bendSample at the raised fraction (0.4)', 'bendSample', [{ chain: alongZ(4, 1), o: [0, 1.01, 0.14], u: [0, 0, 1], raised: 0.4, channel: true },
    { raised: { totalDeg: 15 }, resting: { totalDeg: 120 } }])
  assert.equal(add('rules', '[fc3] bendSample without a chain', 'bendSample', [{ chain: [[0, 0, 0]], o: [0, 0, 0], u: [0, 0, 1], raised: 0, channel: true },
    { raised: { totalDeg: 15 }, resting: { totalDeg: 120 } }]).bend, null)
}

// [f] the two-phase frame, end to end
{
  const part = { freq_hz: 12, zeta: 0.7, gravity: 0, gravity_scale: 1, gain: 1, max_deg: 40, sag_max_deg: 40, spill_max_deg: 0,
    head_sag: 1, axis_gain: [1, 1, 1], flatten: 0, stretch: 0, spread: 0.5, flatten_floor: 1, spill: 0, translate: 0,
    squash: [0.8, 1.2], length: 1, girth: 1, rest_deg: 0, rest_max_deg: 90, straighten_deg: 0, freetext_clothing_gain: 1 }
  const motionOf = over => ({ rev: 'fixture', groups: { part: { ...part, op: 'attached_part', bones: ['PartA', 'PartB', 'PartC'], ...over } } })
  const entering = {
    bones: [{ name: 'mixamorig:Hips', parent: null, matrix: T(0, 1, 0) }, { name: 'mixamorig:Spine', parent: 0, matrix: T(0, 0.2, 0) },
      { name: 'mixamorig:LeftUpLeg', parent: 0, matrix: T(0.1, -0.05, 0) }, { name: 'mixamorig:RightUpLeg', parent: 0, matrix: T(-0.1, -0.05, 0) },
      { name: 'PartA', parent: 0, matrix: T(0, 0, 0.05) }, { name: 'PartB', parent: 4, matrix: T(0, 0, 0.04) }, { name: 'PartC', parent: 5, matrix: T(0, 0, 0.04) }],
    positions: [0, 1, 0.07, 0, 1, 0.11, 0, 1, 0.15, 0, 1, 0], indices: [4, 0, 0, 0, 5, 0, 0, 0, 6, 0, 0, 0, 0, 0, 0, 0], weights: rep([1, 0, 0, 0], 4),
    collision: { version: C.COLLISION_VERSION, capsules: [
      { id: 'pkg:PartA', a: 'PartA', b: 'PartB', r: 0.012, r_surface: 0.015, region: 'attached_part' },
      { id: 'pkg:PartB', a: 'PartB', b: 'PartC', r: 0.012, r_surface: 0.014, region: 'attached_part' },
      { id: 'pkg:PartC', a: 'PartC', b: 'PartC', r: 0.011, r_surface: 0.013, region: 'attached_part', b_pos: [0, 1, 0.15] }] },
  }
  const channel = { id: 'pkg:chan', kind: 'channel', a: 'mixamorig:Hips', b: 'mixamorig:Hips', a_pos: [0.014, 1.008, 0.2], b_pos: [0.014, 1.008, 0.3], r: 0.02,
    cone_deg: 30, funnel: 0.04, accepts: ['attached_part'], min_length: 0, compress_min: 0.6, suppress: ['hips'],
    frame: { side: [1, 0, 0], up: [0, 1, 0], front: [0, 0, -1] }, placement: 'declared', applied: null }
  const receiving = {
    bones: [{ name: 'mixamorig:Hips', parent: null, matrix: T(0, 1, 0.3) }, { name: 'mixamorig:LeftUpLeg', parent: 0, matrix: T(0.1, -0.05, 0) },
      { name: 'mixamorig:RightUpLeg', parent: 0, matrix: T(-0.1, -0.05, 0) }, { name: 'mixamorig:Head', parent: 0, matrix: T(0, -0.03, 0.02) },
      { name: 'mixamorig:HeadTop_End', parent: 3, matrix: T(0, 0.2, 0) }, { name: 'mixamorig:LeftEye', parent: 3, matrix: T(-0.03, 0.05, -0.08) },
      { name: 'mixamorig:RightEye', parent: 3, matrix: T(0.03, 0.05, -0.08) }],
    positions: [...ringAt([0.014, 1.008, 0.2], 0.012), ...ringAt([0.014, 1.008, 0.3], 0.012, 4)],
    indices: [...rep([1, 2, 0, 0], 8), ...rep([0, 0, 0, 0], 4)], weights: [...rep([0.5, 0.3, 0.2, 0], 8), ...rep([1, 0, 0, 0], 4)],
    collision: { version: C.COLLISION_VERSION, capsules: [{ id: 'hips', a: 'mixamorig:Hips', b: 'mixamorig:Hips', r: 0.12, region: 'torso' },
      { id: 'head', a: 'mixamorig:Head', b: 'mixamorig:Head', r: 0.1, region: 'head' }], channels: [channel] },
  }
  const dt = 1 / 60, N = 90
  // A's hips run 0.16 forward and back (one loop of 60 frames), B's legs breathe a little: the opening moves with them.
  const loop = Array.from({ length: N }, (_, i) => {
    const z = 0.08 * (1 - Math.cos(2 * Math.PI * i / 60)), a = 6 * Math.sin(2 * Math.PI * i / 45)
    return { dt, entering: { move: [[0, 0, 1, z]] }, receiving: { pose: [[1, ...qAxis([1, 0, 0], a)], [2, ...qAxis([1, 0, 0], a * 0.5)]] } }
  })
  const I = { id: 'pair-1', kind: 'hug' }
  const base = { entering: { ...entering, motion: motionOf({}) }, receiving, interaction: { entering: I, receiving: I }, target: 'channel',
    limits: { raised: { total_deg: 15 }, resting: { total_deg: 120 } }, rootAngle: null, frames: loop, record: Array.from({ length: 30 }, (_, k) => (k + 1) * 3) }
  const FE = 1e-8
  const all = { ...base, record: Array.from({ length: N }, (_, k) => k + 1) }
  const guided = pairFrameValue(all)
  const unguided = pairFrameValue({ ...all, partners: false, target: 'none' })
  // the asserted properties ([f] of the docstring)
  const axis = { o: [0.014, 1.008, 0.2], u: [0, 0, 1] }
  const lateral = p => Math.hypot(p[0] - axis.o[0], p[1] - axis.o[1])
  let worstGuided = 0, worstFree = 0, sawFull = false, sawDepth = false, prevW = 0
  guided.frames.forEach((f, i) => {
    const tip = f.points[f.points.length - 1], free = unguided.frames[i].points
    const occ = f.occupants[0]
    const w = occ ? occ.w : 0
    assert.ok(Math.abs(w - prevW) <= dt / 0.2 + 1e-12, '[f] w ramps by at most dt / 0.2 (frame ' + f.frame + ': ' + prevW + ' → ' + w + ')')
    prevW = w
    if (w === 1) sawFull = true
    if (occ && occ.k < 1) sawDepth = true
    if (w === 1 && tip[2] > 0.2) { worstGuided = Math.max(worstGuided, lateral(tip)); worstFree = Math.max(worstFree, lateral(free[free.length - 1])) }
  })
  assert.ok(sawFull && sawDepth, '[f] w reaches 1 and the depth scale acts')
  assert.ok(worstGuided < worstFree * 0.8, '[f] guided ' + worstGuided + ' < unguided ' + worstFree)
  console.log('  [f] tip off the axis while fully engaged inside: guided ' + (worstGuided * 1000).toFixed(2) + ' mm, unguided ' + (worstFree * 1000).toFixed(2) + ' mm')
  add('frame', '[f1] resting chain into a declared channel (guidance, depth scale, bend at every joint)', 'pairFrame', [base], FE)
  add('frame', '[f2] the same without partners and without a contact (the unguided chain)', 'pairFrame', [{ ...base, partners: false, target: 'none' }], FE)
  add('frame', '[f3] a raised, rigid chain with the clip\'s root angle (bend at the root)', 'pairFrame',
    [{ ...base, entering: { ...entering, motion: motionOf({ rest_deg: 20, straighten_deg: 20, rigid: 1 }) }, rootAngle: { pitch_deg: -8, yaw_deg: 5 } }], FE)
  add('frame', '[f4] another interaction: the gate fails, no engagement, the bend alone', 'pairFrame',
    [{ ...base, interaction: { entering: I, receiving: { id: 'pair-2', kind: 'hug' } } }], FE)
  add('frame', '[f5] the mouth as the target (head bones), an approach before w', 'pairFrame',
    [{ ...base, target: 'mouth', receiving: { ...receiving, bones: receiving.bones.map((b, i) => (i === 3 ? { ...b, matrix: T(0.004, -0.03, 0.02) } : b)) } }], FE)
  add('frame', '[f6] a thick part grows the channel (A161), half raised', 'pairFrame',
    [{ ...base, entering: { ...entering, motion: motionOf({ rest_deg: 10, straighten_deg: 20, girth: 1.8 }) } }], FE)
  add('frame', '[f7] a state length below min_length: the declared channel refuses the chain (its gate), the mouth still takes it', 'pairFrame',
    [{ ...base, receiving: { ...receiving, collision: { ...receiving.collision, channels: [{ ...channel, min_length: 1.2 }] } } }], FE)
}

// ---- write / check -------------------------------------------------------------------------------------------------

const files = {
  channel_rules: { format: 'anima-test-vectors/1', source: 'scripts/export_channel_vectors.mjs', fixtures: {}, cases: cases.rules },
  channel_frame: { format: 'anima-test-vectors/1', source: 'scripts/export_channel_vectors.mjs', fixtures: {}, cases: cases.frame },
}
/** JSON with one key per line, but every array of plain numbers / strings on one line (the files stay readable). */
function format(v, pad = '') {
  if (Array.isArray(v)) {
    if (v.every(x => x === null || typeof x !== 'object')) return JSON.stringify(v).replaceAll(',', ', ')
    return '[\n' + v.map(x => pad + '  ' + format(x, pad + '  ')).join(',\n') + '\n' + pad + ']'
  }
  if (v && typeof v === 'object') {
    const keys = Object.keys(v)
    if (!keys.length) return '{}'
    return '{\n' + keys.map(k => pad + '  ' + JSON.stringify(k) + ': ' + format(v[k], pad + '  ')).join(',\n') + '\n' + pad + '}'
  }
  return JSON.stringify(v)
}
let failed = 0
for (const [name, data] of Object.entries(files)) {
  const path = root + 'shared/test-vectors/' + name + '.json'
  const text = format(data) + '\n'
  parseVectors(text)
  if (process.argv.includes('--check')) {
    const disk = await readFile(path, 'utf8')
    const r = runVectors(parseVectors(disk), dispatch)
    failed += r.failed
    if (disk !== text) { console.log('DRIFT ' + name + '.json differs from what the TypeScript gives now'); failed++ }
    else console.log('same  ' + name + '.json (' + data.cases.length + ' cases)')
  } else {
    await writeFile(path, text)
    console.log('wrote shared/test-vectors/' + name + '.json (' + data.cases.length + ' cases)')
  }
}
process.exit(failed ? 1 : 0)
