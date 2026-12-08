#!/usr/bin/env node
/**
 * Exporter and smoke of the CHANNEL GUIDANCE vectors for the native port (the pair contact, native stages 1 and 2):
 * shared/test-vectors/channel_rules.json (the pure rules: the channel frame and zones, radial guidance, depth scale,
 * engagement, gate, suppression, region binding, the mouth and hand targets, partner selection, the chain bend; the
 * partner capsule contact, the open mouth, the opening at the surface with its binding on a skinned patch, the
 * readout and its reports) and shared/test-vectors/channel_frame.json (two posed synthetic figures run through the
 * two-phase frame end to end). Every expectation is the OUTPUT OF THE TYPESCRIPT IMPLEMENTATION
 * (packages/scene-render/src/channels.ts, partnerContact.ts, partnerFrame.ts, contactTarget.ts, chainBend.ts,
 * pairFit.ts, mouthOpen.ts, channelOpening.ts, channelReadout.ts, secondaryMotion.ts and hud/src/game/
 * readoutReports.ts, bundled by esbuild exactly as the Game-Admin preview has them), never of the C# one — native/tests/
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
 *   partnerCapsules('hair'|'extension', [regions]) → [indices kept]
 *   broadPhase(joint, lever, [{a, b, r}]) → [indices]        nearestCapsules({c, r}, [{a, b, r}], max) → [indices]
 *   chainPartners([{a, b, r}], joint, lever, max) → [indices] — the list is one partner's 'extension' pool of limb capsules
 *   contactAnglePair(L, [own spheres {c, r}], [partner spheres], limit) → radians|null — the depth function of the
 *     fixture: the tip at (L cos θ, L sin θ, 0) after a turn θ, each depth max(0, max over the spheres of r − |tip − c|)
 *   releasedAngle(prevDeg, wantDeg, dt) → degrees
 *   mouthPassHeight({open_height?, teeth_gap?}|null) → metres        mouthOpenFor(radius, openHeight) → 0 … 1
 *   mouthDrive([{channel, w, approach, radii: [link radii]}], height) → 0 … 1 — figureRuntime.ts driveMouth (private to
 *     FigureRuntime; its lines are copied into this script over mouthOpen.ts mouthOpenFor)
 *   jawOpen({bind (the jaw's bind matrix in the model), deg|null (the bone's mouth_open_deg), jaw, morph}, anim q,
 *     [contact values]) → [{value, q, morph|null}]|null — bindMouthOpen on one bone (named Jaw when jaw, else Head) and
 *     a mesh with the morph mouth_open when morph; per value the bone is first set to anim (what a clip wrote), then
 *     setContact(value): q is the bone's local rotation after it. Null = neither jaw nor morph.
 *   openingBand(r, band|null, channelR|null)        openedDistance(d, r, options|null, channelR|null)
 *   openingWeight(s, ch, falloff|null)              openingCandidates(positions, ch, falloff|null, slack|null) → [indices]
 *   openingDisplacement(p, ch, [{a, b, r}], options|null) → [x, y, z]|null
 *   channelOpening(positions, [candidates], ch, segments, options|null) → {displacements, maxPush, moved}
 *   openingReach(segments, ch, options|null) → {sMin, sMax, rhoMax}
 *   openingPatch(data) → {candidates: [per channel], steps: [{results: [{changed, applied, maxPush, moved, visited}],
 *     open, positions, normals, world}]} — bindChannelOpening on ONE skinned body mesh (data.mesh: positions, normals,
 *     indices, weights four per vertex over every bone in order, triangles) for data.channels, all sharing the
 *     mesh's clone. Per step: the pose ([[bone, qx, qy, qz, qw]]) and moves, then per entry of apply ({channel,
 *     segments, at?: channel fields that replace the bound ones, e.g. a grown r}) the consumer's rule of
 *     figureRuntime.ts applyChannelOpenings — no segments = restore(), else apply() only when changed(). Recorded:
 *     whether the clone is on the mesh (open), the bind-space positions and normals the mesh shows, and every vertex
 *     skinned into the world (three's getVertexPosition). The comparison bound is 1e-6 (the positions are Float32).
 *   channelReadout({o, u, depth, r}, [{a, b, r}], k|null) → ChannelReadoutValues|null
 *   readoutReports([{t, readouts: [{receiver, channel, entering, insertionOfDepth, partRadiusM, restRadiusM, depthM}]}],
 *     {receiver: scene id}, intervalMs|null) → [{t, scene_id, readouts: [row]}] — createReadoutReporter fed frame by
 *     frame with the clock t; every send with the t it happened at.
 *
 * pairFrame(data): data = {entering: {bones, positions, indices, weights, motion, collision}, receiving: {bones,
 *   positions, indices, weights, collision}, interaction: {entering: {id, kind}|null, receiving: {id, kind}|null},
 *   target, limits (wire), rootAngle (wire)|null, frames: [{dt, entering?: {pose, move}, receiving?: {pose, move}}],
 *   record: [frame numbers]}. Each figure is one skinned mesh over every bone on an identity root. Per frame, in the
 *   order of runFigureFrame: (A) both figures take the frame's pose (pose = [[bone, qx, qy, qz, qw]], move =
 *   [[bone, x, y, z]]; anything not named keeps its last value); (snapshot) B's channels are updated from its bones
 *   and copied, and B's capsules are bound and handed over (partnerContact.ts snapshotPartner) unless data.capsules is
 *   false; (B) A's secondary motion update(dt, {partners: [snapshot], interaction}); then A's root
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
 *         [f8]–[f10] the partner capsule contact: one partner capsule (a sphere r 0.1 fixed to the hips) under the
 *         chain's path. [f8] no channel engages (another interaction): the tip's deepest point in the capsule over the
 *         loop is at most 0.6 × the depth without the capsules (printed: 14.56 mm → 7.46 mm; the links' angle limits
 *         bound what a turn can do). [f9] the declared channel runs through the capsule and lists it in suppress: the
 *         engaged tip goes in (> 25 mm deep). [f10] the same channel without the suppress list: the capsule pushes
 *         the engaged tip back (at most 0.7 × the depth of [f9]).
 *   [pk1] partnerCapsules: the part ('extension') takes every region but chest_hair / shoulder_hair; hair takes all;
 *         a set with outer_trunk drops torso for both.
 *   [pk2] joint at 0; X = (0.2, 0…1, 0) r 0.05 (distance 0.2), Y = (0.14, −1…1, 0) r 0.05 (0.14), Z = point (0, 0.3, 0)
 *         r 0.19 (0.3). broadPhase lever 0.1: X 0.2 > 0.15, Y 0.14 ≤ 0.15, Z 0.3 > 0.29 → [Y]; lever 0.16 → all.
 *         nearestCapsules by distance − r: Y 0.09, Z 0.11, X 0.15 → [Y, Z, X]. chainPartners(max 2) → the two nearest
 *         in list order [Y, Z].
 *   [pk3] contactAnglePair: L 0.1, a partner sphere r 0.02 about the tip's place at θ = 0: the tip is out when the
 *         chord 2 L sin(θ/2) reaches 0.02 → θ = 2 asin(0.1) = 0.200335 rad (to the search's 2e-5). Outside at 0 → null;
 *         limit 0 → null.
 *   [pk4] releasedAngle(30, 10, 0.1) = max(10, 30 − 9) = 21; (30, 45) = 45; (30, 25) = 25; (5, 0, 1) = 0; dt < 0 holds.
 *   [mo1] mouthPassHeight: teeth_gap when > 0, else open_height, else 0. mouthOpenFor(0.01, 0.03) = (0.02 + 0.004) /
 *         0.03 = 0.8; (0.02, 0.03) = 1.467 → 1; no radius or no height → 0.
 *   [mo2] mouthDrive, thickest link 0.01, height 0.03: engaged w 0.5 → mouthOpenFor(0.005) = 0.014 / 0.03; approaching
 *         0.5 → 0.5 × 0.8 = 0.4; w 0.25 with approach 1 → max(0.3, 0.8) = 0.8; another channel → 0.
 *   [mo3] jawOpen, the bind frame unrotated (axis = the bone's +X), values 0, 0.5, 1, 0, 0: the bone keeps the clip's
 *         rotation at the first 0 (never driven), is rest · turn(+X, 15°) = (sin 7.5°, 0, 0, cos 7.5°) at 0.5, is its
 *         REST (identity) at the first 0 after, and the clip's again at the next; the morph is the value. With
 *         mouth_open_deg 20, value 1 → (sin 10°, 0, 0, cos 10°). Neither jaw nor morph → null.
 *   [o1]  openingBand = max(0.015, 1.5 · max(r, R)): r 0.01 → 0.015; r 0.02 → 0.03; r 0.005 in a channel R 0.02 → 0.03.
 *   [o2]  openedDistance, r 0.01: T = 0.012, b = T + 0.015 = 0.027: f(0) = 0.012; f(0.0135) = 0.0135 + 0.012 · ¼ = 0.0165;
 *         f(0.027) = 0.027.
 *   [o3]  openingWeight on K (D 0.1, F 0.03, falloff 0.02): 1 for −0.03 ≤ s ≤ 0.1; 0.01 past either end → 1 −
 *         smoothstep(½) = 0.5; 0.02 past → 0.
 *   [o4]  openingDisplacement on K (R 0.02 → band 0.03, b = 0.042), an occupant r 0.01 on the channel's axis: a point
 *         0.021 = b/2 beside it → f = 0.021 + 0.012 · ¼ = 0.024, a push of 0.003 radially; a point ON both axes leaves
 *         along the fixed perpendicular u × (1, 0, 0) = (0, 1, 0) by f(0) = 0.012; 0.05 beside (≥ b) → null.
 *   [o5]  openingReach of that segment (s −0.05 … 0.05, ρ 0): ± (b 0.042 + pose slack 0.01) → s −0.102 … 0.102, ρ ≤ 0.052.
 *   [o6]  openingPatch: a 9 × 9 grid of 1 cm in the plane z = 0 about the channel's opening, in two halves sharing the
 *         column x = 0 (a seam), skinned to two bones by x: 90 candidates; after the first apply the seam vertex at
 *         the opening's centre lies openedDistance(|(0.002, 0.001)|, 0.01, R 0.012) from the occupant's axis, in the
 *         plane; a segment moved within the skip tolerance (1 mm) is not recomputed and the surface is bit for bit
 *         the same; restoring the first of two channels keeps the clone on the mesh, restoring both puts the
 *         template back with its positions and normals.
 *   [ro1] channelReadout on K (D 0.1, R 0.02), one link s −0.02 … 0.03, r 0.025, k 0.9: front 0.03 + 0.025 = 0.055 →
 *         insertion 0.055, of the depth 0.55; the share inside 0.03 / 0.05 = 0.6; stretch 0.025 − 0.02 = 0.005 from
 *         s 0 (diameter 0.01, ratio 0.25), the same at the opening; part radius 0.025.
 *   [rr1] readoutReports, one key with frames at 0, 500, 1000, 1500 ms (insertion share 0.5, 1.0, 1.2, 0.8; part
 *         radius 0.01 … 0.04) and an empty frame at 2500: the window opened at 0 is sent at 1000 with the means of its
 *         three frames (0.9, 0.02), the last depth, and ONE reach (the edge at 500; still reached at 1000); the window
 *         opened at 1500 is sent at 2500 with no reach.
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
      "export * as CO from '" + SRC + "channelOpening.ts'",
      "export * as CR from '" + SRC + "channelReadout.ts'",
      "export * as RR from '" + root + "hud/src/game/readoutReports.ts'",
      "export * as S from '" + SRC + "secondaryMotion.ts'"].join('\n'), resolveDir: root, loader: 'ts' },
      bundle: true, platform: 'node', format: 'esm', write: false, external: ['three', 'three/*'], logLevel: 'error' })
    const file = join(dir, 'channels.mjs')
    await writeFile(file, result.outputFiles[0].text)
    return await import('file://' + file)
  } finally { await rm(dir, { recursive: true, force: true }) }
}
const { CH, C, PC, PF, CT, CB, FIT, MO, CO, CR, RR, S } = await modules()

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
    const capsules = data.capsules === false ? null : C.bindCollision(THREE, B.group, data.receiving.collision)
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
      // the snapshot, once, before any solve (the capsules only when the case hands them over: see the docstring)
      channels?.update()
      const snap = capsules ? { ...PC.snapshotPartner('B', capsules, data.interaction.receiving), channels: [...(channels?.channels ?? [])] }
        : { name: 'B', capsules: [], channels: [...(channels?.channels ?? [])], interaction: data.interaction.receiving }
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

/** The depth pair of the contactAnglePair fixture: a tip on a circle of radius L in the xy plane against spheres. */
const sphereDepth = (tip, spheres) => spheres.reduce((d, s) => Math.max(d, s.r - Math.hypot(tip[0] - s.c[0], tip[1] - s.c[1], tip[2] - s.c[2])), 0)
const partnerListOf = caps => PC.fillPartnerList(PC.createPartnerList(), 'extension',
  [{ name: 'P', capsules: caps.map((now, i) => ({ id: 'c' + i, region: 'limb', now })), channels: [], interaction: null }])

/** mouthOpen.ts bindMouthOpen on a one-bone rig (see the docstring's jawOpen). */
function jawOpenValue(data, anim, values) {
  const group = new THREE.Group()
  const bone = new THREE.Bone(); bone.name = data.jaw ? 'mixamorig:Jaw' : 'mixamorig:Head'
  mat(data.bind).decompose(bone.position, bone.quaternion, bone.scale)
  if (data.deg !== null && data.deg !== undefined) bone.userData = { mouth_open_deg: data.deg }
  group.add(bone)
  const mesh = skinOn(group, [bone], { positions: [0, 0, 0], indices: [0, 0, 0, 0], weights: [1, 0, 0, 0] }, 'body')
  if (data.morph) { mesh.morphTargetDictionary = { [MO.MOUTH_OPEN_TARGET]: 0 }; mesh.morphTargetInfluences = [0] }
  try {
    const mouth = MO.bindMouthOpen(group)
    if (!mouth) return null
    return values.map(v => {
      bone.quaternion.fromArray(anim)   // what a mixer wrote this frame
      mouth.setContact(v)
      return { value: mouth.value, q: bone.quaternion.toArray(), morph: data.morph ? mesh.morphTargetInfluences[0] : null }
    })
  } finally { disposeAll([mesh]) }
}

/** channelOpening.ts bindChannelOpening on a synthetic skinned patch (see the docstring's openingPatch). */
function openingPatchValue(data) {
  const { group, bones } = makeRig(data.bones)
  const geo = new THREE.BufferGeometry()
  geo.setAttribute('position', new THREE.Float32BufferAttribute(data.mesh.positions, 3))
  geo.setAttribute('normal', new THREE.Float32BufferAttribute(data.mesh.normals, 3))
  geo.setAttribute('skinIndex', new THREE.Uint16BufferAttribute(data.mesh.indices, 4))
  geo.setAttribute('skinWeight', new THREE.Float32BufferAttribute(data.mesh.weights, 4))
  geo.setIndex(data.mesh.triangles)
  const mesh = new THREE.SkinnedMesh(geo, new THREE.MeshBasicMaterial())
  mesh.name = 'body'
  group.add(mesh); group.updateMatrixWorld(true)
  mesh.bind(new THREE.Skeleton(bones))
  const shared = CO.createOpeningGeometries()
  const bindings = data.channels.map(ch => CO.bindChannelOpening(THREE, group, chNow(ch), {}, shared))
  const v = new THREE.Vector3()
  try {
    const steps = data.steps.map(step => {
      for (const [i, ...q] of step.pose ?? []) bones[i].quaternion.fromArray(q)
      for (const [i, ...p] of step.move ?? []) bones[i].position.fromArray(p)
      group.updateMatrixWorld(true)
      const results = (step.apply ?? []).map(a => {
        const b = bindings[a.channel], ch = chNow({ ...data.channels[a.channel], ...(a.at ?? {}) })
        if (!b) return null
        // the consumer's rule (figureRuntime.ts applyChannelOpenings): no segments = restore, else apply when changed
        if (!a.segments.length) { b.restore(); return { changed: false, applied: false, maxPush: 0, moved: 0, visited: 0 } }
        const changed = b.changed(ch, a.segments)
        if (!changed) return { changed, applied: false, maxPush: 0, moved: 0, visited: 0 }
        return { changed, applied: true, ...b.apply(ch, a.segments) }
      })
      const pos = mesh.geometry.attributes.position, nrm = mesh.geometry.attributes.normal
      const world = []
      for (let i = 0; i < pos.count; i++) { mesh.getVertexPosition(i, v).applyMatrix4(mesh.matrixWorld); world.push(v.x, v.y, v.z) }
      return { results, open: mesh.geometry !== geo, positions: Array.from(pos.array), normals: Array.from(nrm.array), world }
    })
    return { candidates: bindings.map(b => (b ? b.candidates : 0)), steps }
  } finally { for (const b of bindings) b?.dispose(); geo.dispose(); mesh.material.dispose() }
}

export const dispatch = {
  partnerCapsules: (consumer, regions) => PC.partnerCapsules(consumer, regions.map((region, i) => ({ capsule: { region }, i }))).map(e => e.i),
  broadPhase: (joint, lever, caps) => PC.broadPhase(joint, lever, caps),
  nearestCapsules: (sphere, caps, max) => PC.nearestCapsules(sphere, caps, max),
  chainPartners: (caps, joint, lever, max) => { const out = [], dist = []; const n = PC.chainPartners(partnerListOf(caps), joint, lever, max, out, dist); return out.slice(0, n) },
  contactAnglePair: (L, own, partner, limit) => {
    const at = a => { const tip = [L * Math.cos(a), L * Math.sin(a), 0]; return [sphereDepth(tip, own), sphereDepth(tip, partner)] }
    return PC.contactAnglePair(at, at(0), limit)
  },
  releasedAngle: (prev, want, dt) => PC.releasedAngle(prev, want, dt),
  mouthPassHeight: ch => MO.mouthPassHeight(ch),
  mouthOpenFor: (r, h) => MO.mouthOpenFor(r, h),
  // figureRuntime.ts driveMouth is private to FigureRuntime: its three lines over MO.mouthOpenFor, copied here.
  mouthDrive: (occupants, height) => {
    let value = 0
    for (const occ of occupants) {
      if (occ.channel !== CT.MOUTH_CHANNEL_ID) continue
      let r = 0
      for (const sr of occ.radii) r = Math.max(r, sr)
      value = Math.max(value, MO.mouthOpenFor(r * occ.w, height), (occ.approach ?? 0) * MO.mouthOpenFor(r, height))
    }
    return value
  },
  jawOpen: jawOpenValue,
  openingBand: (r, band, channelR) => CO.openingBand(r, band ?? undefined, channelR ?? undefined),
  openedDistance: (d, r, options, channelR) => CO.openedDistance(d, r, options ?? {}, channelR ?? undefined),
  openingWeight: (s, ch, falloff) => CO.openingWeight(s, chNow(ch), falloff ?? undefined),
  openingCandidates: (positions, ch, falloff, slack) => CO.openingCandidates(positions, chNow(ch), falloff ?? undefined, slack ?? undefined),
  openingDisplacement: (p, ch, segments, options) => CO.openingDisplacement(p, chNow(ch), segments, options ?? {}),
  channelOpening: (positions, candidates, ch, segments, options) => {
    const out = []
    const got = CO.channelOpening(positions, candidates, chNow(ch), segments, out, options ?? {})
    return { displacements: out, maxPush: got.maxPush, moved: got.moved }
  },
  openingReach: (segments, ch, options) => CO.openingReach(segments, chNow(ch), options ?? {}),
  openingPatch: openingPatchValue,
  channelReadout: (ch, segments, k) => CR.channelReadout(ch, segments, k ?? undefined),
  readoutReports: (frames, scenes, interval) => {
    const sent = []
    let now = 0
    const feed = RR.createReadoutReporter(report => sent.push({ t: now, ...report }), receiver => scenes[receiver] ?? '', interval ?? undefined)
    for (const f of frames) { now = f.t; feed(f.readouts, f.t) }
    return sent
  },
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

  // [f8]–[f10] the partner's capsules handed over (partner capsule contact): ONE capsule, a sphere r 0.1 about
  // (0, 0.93, 0.22) fixed to the partner's hips; the entering figure advances 0.08 at x 0.03, y 1.01, so its chain runs
  // over the sphere's top and its tip would dip 14.6 mm into it (obliquely: head-on the way out is along the lever,
  // there is no turn axis and the TypeScript applies no turn). The declared channel runs through the same sphere.
  const near = Array.from({ length: N }, (_, i) => {
    const z = 0.04 * (1 - Math.cos(2 * Math.PI * i / 60)), a = 6 * Math.sin(2 * Math.PI * i / 45)
    return { dt, entering: { move: [[0, 0.03, 1.01, z]] }, receiving: { pose: [[1, ...qAxis([1, 0, 0], a)], [2, ...qAxis([1, 0, 0], a * 0.5)]] } }
  })
  const ball = [0, 0.93, 0.22]
  const hipsOnly = { ...receiving.collision, capsules: [{ id: 'thigh', a: 'mixamorig:Hips', b: 'mixamorig:Hips', r: 0.1, region: 'limb', a_pos: ball, b_pos: ball }],
    channels: [{ ...channel, suppress: ['thigh'] }] }
  const other = { entering: I, receiving: { id: 'pair-2', kind: 'hug' } }
  const solid = { ...base, frames: near, target: 'none', interaction: other, receiving: { ...receiving, collision: hipsOnly } }
  const opened = { ...base, frames: near, target: 'none', receiving: { ...receiving, collision: hipsOnly } }
  const closed = { ...opened, receiving: { ...receiving, collision: { ...hipsOnly, channels: [{ ...channel, suppress: [] }] } } }
  const everyFrame = { record: Array.from({ length: N }, (_, k) => k + 1) }
  // the deepest the chain's tip gets into the hips capsule over the loop (B's hips do not move)
  const deepest = data => Math.max(...pairFrameValue({ ...data, ...everyFrame }).frames.map(f => {
    const tip = f.points[f.points.length - 1]
    return 0.1 - Math.hypot(tip[0] - ball[0], tip[1] - ball[1], tip[2] - ball[2])
  }))
  const free = deepest({ ...solid, capsules: false }), kept = deepest(solid), inside = deepest(opened), shut = deepest(closed)
  console.log('  [f8] tip depth in the partner capsule: without capsules ' + (free * 1000).toFixed(2) + ' mm, with ' + (kept * 1000).toFixed(2)
    + ' mm; [f9] suppressed (in the channel) ' + (inside * 1000).toFixed(2) + ' mm; [f10] the same channel without a suppress list ' + (shut * 1000).toFixed(2) + ' mm')
  assert.ok(free > 0.012, '[f8] the unguided chain passes through the partner capsule (' + free + ')')
  assert.ok(kept < free * 0.6, '[f8] the capsule contact turns the tip out of it, as far as the links\' limits allow (' + kept + ')')
  assert.ok(inside > 0.025, '[f9] the suppress list lets the tip into the channel (' + inside + ')')
  assert.ok(shut < inside * 0.7, '[f10] without the suppress list the capsule pushes the engaged tip back (' + shut + ')')
  add('frame', '[f8] the partner\'s capsules, no channel (another interaction): the tip is kept out of the body', 'pairFrame', [solid], FE)
  add('frame', '[f9] the partner\'s capsules and its channel: the suppress list lets the engaged tip in', 'pairFrame', [opened], FE)
  add('frame', '[f10] the same channel without a suppress list: the capsule keeps the tip out', 'pairFrame', [closed], FE)
}

// [pk] partner capsule contact, the pure rules
{
  assert.deepEqual(add('rules', '[pk1] partnerCapsules: the part takes everything but the hair-only regions', 'partnerCapsules',
    ['extension', ['torso', 'limb', 'chest_hair', 'head', 'shoulder_hair']]), [0, 1, 3])
  assert.deepEqual(add('rules', '[pk1] partnerCapsules: hair takes every region', 'partnerCapsules', ['hair', ['torso', 'limb', 'chest_hair', 'head']]), [0, 1, 2, 3])
  assert.deepEqual(add('rules', '[pk1] partnerCapsules: an outer trunk drops the torso', 'partnerCapsules', ['extension', ['torso', 'outer_trunk', 'limb', 'torso']]), [1, 2])
  assert.deepEqual(add('rules', '[pk1] partnerCapsules: … for hair too', 'partnerCapsules', ['hair', ['torso', 'outer_trunk', 'chest_hair']]), [1, 2])
  const caps = [{ a: [0.2, 0, 0], b: [0.2, 1, 0], r: 0.05 }, { a: [0.14, -1, 0], b: [0.14, 1, 0], r: 0.05 }, { a: [0, 0.3, 0], b: [0, 0.3, 0], r: 0.19 }]
  assert.deepEqual(add('rules', '[pk2] broadPhase: within lever + r of the joint', 'broadPhase', [[0, 0, 0], 0.1, caps]), [1])
  assert.deepEqual(add('rules', '[pk2] broadPhase: a longer lever', 'broadPhase', [[0, 0, 0], 0.16, caps]), [0, 1, 2])
  assert.deepEqual(add('rules', '[pk2] nearestCapsules: by distance − r', 'nearestCapsules', [{ c: [0, 0, 0], r: 0.1 }, caps, 4]), [1, 2, 0])
  assert.deepEqual(add('rules', '[pk2] nearestCapsules: at most max', 'nearestCapsules', [{ c: [0, 0, 0], r: 0.1 }, caps, 2]), [1, 2])
  assert.deepEqual(add('rules', '[pk2] nearestCapsules: equal distances keep the order', 'nearestCapsules', [{ c: [0, 0, 0], r: 0.1 }, [caps[1], caps[1], caps[0]], 2]), [0, 1])
  assert.deepEqual(add('rules', '[pk2] chainPartners: all the broad phase keeps', 'chainPartners', [caps, [0, 0, 0], 0.16, 4]), [0, 1, 2])
  assert.deepEqual(add('rules', '[pk2] chainPartners: beyond max the nearest, in list order', 'chainPartners', [caps, [0, 0, 0], 0.16, 2]), [1, 2])
  assert.deepEqual(add('rules', '[pk2] chainPartners: max 1', 'chainPartners', [[caps[0], caps[2], caps[1]], [0, 0, 0], 0.16, 1]), [2])
  assert.deepEqual(add('rules', '[pk2] chainPartners: nobody in reach', 'chainPartners', [caps, [5, 0, 0], 0.1, 4]), [])
  const ball = { c: [0.1, 0, 0], r: 0.02 }
  const edge = add('rules', '[pk3] contactAnglePair: the smallest turn out of a partner sphere', 'contactAnglePair', [0.1, [], [ball], 0.5], 1e-9)
  assert.ok(near(edge, 2 * Math.asin(0.1), 2e-5), 'pk3 ' + edge)
  assert.equal(add('rules', '[pk3] contactAnglePair: outside both at 0', 'contactAnglePair', [0.1, [], [{ c: [0.2, 0, 0], r: 0.02 }], 0.5]), null)
  assert.equal(add('rules', '[pk3] contactAnglePair: no limit', 'contactAnglePair', [0.1, [], [ball], 0]), null)
  add('rules', '[pk3] contactAnglePair: the limit ends inside — the least deep angle', 'contactAnglePair', [0.1, [], [ball], 0.1], 1e-9)
  add('rules', '[pk3] contactAnglePair: an own sphere behind the partner\'s — own depth first', 'contactAnglePair',
    [0.1, [{ c: [0.09, 0.045, 0], r: 0.02 }], [ball], 0.6], 1e-9)
  add('rules', '[pk3] contactAnglePair: a gap between two partner spheres', 'contactAnglePair',
    [0.1, [], [ball, { c: [0.094, 0.034, 0], r: 0.012 }], 0.8], 1e-9)
  add('rules', '[pk3] contactAnglePair: nothing better than staying', 'contactAnglePair', [0.1, [], [{ c: [0.08, 0.06, 0], r: 0.08 }], 0.3], 1e-9)
  assert.equal(add('rules', '[pk4] releasedAngle falls by 90°/s', 'releasedAngle', [30, 10, 0.1]), 21)
  assert.equal(add('rules', '[pk4] releasedAngle: engaging is immediate', 'releasedAngle', [30, 45, 0.1]), 45)
  assert.equal(add('rules', '[pk4] releasedAngle: never below the wanted angle', 'releasedAngle', [30, 25, 0.1]), 25)
  assert.equal(add('rules', '[pk4] releasedAngle: down to 0', 'releasedAngle', [5, 0, 1]), 0)
  assert.equal(add('rules', '[pk4] releasedAngle: a negative dt holds', 'releasedAngle', [30, 10, -1]), 30)
}
// [mo] the open mouth
{
  assert.equal(add('rules', '[mo1] mouthPassHeight: the lips\' opening', 'mouthPassHeight', [{ open_height: 0.03 }]), 0.03)
  assert.equal(add('rules', '[mo1] mouthPassHeight: the teeth gap when the body has teeth', 'mouthPassHeight', [{ open_height: 0.03, teeth_gap: 0.02 }]), 0.02)
  assert.equal(add('rules', '[mo1] mouthPassHeight: a teeth gap of 0 does not count', 'mouthPassHeight', [{ open_height: 0.03, teeth_gap: 0 }]), 0.03)
  assert.equal(add('rules', '[mo1] mouthPassHeight: no built mouth', 'mouthPassHeight', [null]), 0)
  assert.ok(near(add('rules', '[mo1] mouthOpenFor: (2r + margin) / height', 'mouthOpenFor', [0.01, 0.03]), 0.8, 1e-12))
  assert.equal(add('rules', '[mo1] mouthOpenFor: clamped to 1', 'mouthOpenFor', [0.02, 0.03]), 1)
  assert.equal(add('rules', '[mo1] mouthOpenFor: no radius', 'mouthOpenFor', [0, 0.03]), 0)
  assert.equal(add('rules', '[mo1] mouthOpenFor: no height', 'mouthOpenFor', [0.01, 0]), 0)
  const occ = (w, approach, over = {}) => ({ channel: 'mouth', w, approach, radii: [0.008, 0.01, 0.009], ...over })
  assert.ok(near(add('rules', '[mo2] mouthDrive: engaged, the radius × w', 'mouthDrive', [[occ(0.5, 0)], 0.03]), 0.014 / 0.03, 1e-12))
  assert.ok(near(add('rules', '[mo2] mouthDrive: approaching, approach × the whole part', 'mouthDrive', [[occ(0, 0.5)], 0.03]), 0.4, 1e-12))
  assert.ok(near(add('rules', '[mo2] mouthDrive: the larger of both', 'mouthDrive', [[occ(0.25, 1)], 0.03]), 0.8, 1e-12))
  assert.equal(add('rules', '[mo2] mouthDrive: another channel does not open the mouth', 'mouthDrive', [[occ(1, 1, { channel: 'pkg:k' })], 0.03]), 0)
  assert.equal(add('rules', '[mo2] mouthDrive: nobody', 'mouthDrive', [[], 0.03]), 0)
  add('rules', '[mo2] mouthDrive: two occupants, the thicker one decides', 'mouthDrive', [[occ(0.5, 0), occ(0.3, 0.2, { radii: [0.014] })], 0.04])
  assert.equal(add('rules', '[mo2] mouthDrive: a mouth that was not built (height 0)', 'mouthDrive', [[occ(1, 1)], 0]), 0)
  const anim = qAxis([0, 0, 1], 12)
  const jaw = add('rules', '[mo3] jawOpen: untouched at 0, rest · turn about the model\'s +X, the rest once on the way back', 'jawOpen',
    [{ bind: T(0, 1.6, 0.05), deg: null, jaw: true, morph: true }, anim, [0, 0.5, 1, 0, 0]], 1e-12)
  const h = 7.5 * DEG
  assert.ok(nearV(jaw[0].q, anim, 1e-12) && nearV(jaw[1].q, [Math.sin(h), 0, 0, Math.cos(h)], 1e-12) && nearV(jaw[3].q, [0, 0, 0, 1], 1e-12)
    && nearV(jaw[4].q, anim, 1e-12) && jaw[1].morph === 0.5 && jaw[2].morph === 1 && jaw[3].morph === 0, 'mo3')
  const own = add('rules', '[mo3] jawOpen: the bone\'s own mouth_open_deg', 'jawOpen', [{ bind: T(0, 1.6, 0.05), deg: 20, jaw: true, morph: false }, anim, [1]], 1e-12)
  assert.ok(nearV(own[0].q, [Math.sin(10 * DEG), 0, 0, Math.cos(10 * DEG)], 1e-12) && own[0].morph === null, 'mo3 deg')
  add('rules', '[mo3] jawOpen: a turned bind frame (the axis is the model\'s +X in the bone\'s own axes) with a rest rotation', 'jawOpen',
    [{ bind: arr(new THREE.Matrix4().makeRotationFromQuaternion(new THREE.Quaternion().fromArray(qAxis([0.2, 1, 0.1], 70))).setPosition(0, 1.6, 0.05)),
      deg: 95, jaw: true, morph: true }, anim, [0.3, 1.4, -1]], 1e-12)
  add('rules', '[mo3] jawOpen: the morph alone (no jaw bone)', 'jawOpen', [{ bind: T(0, 1.6, 0), deg: null, jaw: false, morph: true }, anim, [0.25, 0]], 1e-12)
  assert.equal(add('rules', '[mo3] jawOpen: neither morph nor jaw — nothing is driven', 'jawOpen', [{ bind: T(0, 1.6, 0), deg: null, jaw: false, morph: false }, anim, [1]]), null)
}
// [o] the opening at the surface
{
  assert.ok(near(add('rules', '[o1] openingBand of a thin part', 'openingBand', [0.01, null, null]), 0.015, 1e-12))
  assert.ok(near(add('rules', '[o1] openingBand grows with the part', 'openingBand', [0.02, null, null]), 0.03, 1e-12))
  assert.ok(near(add('rules', '[o1] openingBand grows with the channel', 'openingBand', [0.005, null, 0.02]), 0.03, 1e-12))
  assert.ok(near(add('rules', '[o2] openedDistance on the axis: r + margin', 'openedDistance', [0, 0.01, null, null]), 0.012, 1e-12))
  assert.ok(near(add('rules', '[o2] openedDistance at half the band', 'openedDistance', [0.0135, 0.01, null, null]), 0.0165, 1e-12))
  assert.ok(near(add('rules', '[o2] openedDistance at the band\'s end', 'openedDistance', [0.027, 0.01, null, null]), 0.027, 1e-12))
  add('rules', '[o2] openedDistance with options and a grown channel', 'openedDistance', [0.01, 0.012, { margin: 0.001, band: 0.02 }, 0.025])
  for (const [s, want] of [[0.05, 1], [0.11, 0.5], [-0.04, 0.5], [0.12, 0], [-0.03, 1], [0.1, 1], [0.105, null]]) {
    const got = add('rules', '[o3] openingWeight at s ' + s, 'openingWeight', [s, K, null])
    if (want !== null) assert.ok(near(got, want, 1e-12), 'o3 ' + s + ' ' + got)
  }
  assert.equal(add('rules', '[o3] openingWeight without a falloff', 'openingWeight', [0.1001, K, 0]), 0)
  const seg = [{ a: [0, 1, -0.05], b: [0, 1, 0.05], r: 0.01 }]
  assert.ok(nearV(add('rules', '[o4] openingDisplacement: radially away from the occupant', 'openingDisplacement', [[0.021, 1, 0.02], K, seg, null]), [0.003, 0, 0], 1e-12))
  assert.ok(nearV(add('rules', '[o4] openingDisplacement on both axes: a fixed perpendicular of u', 'openingDisplacement', [[0, 1, 0.02], K, seg, null]), [0, 0.012, 0], 1e-12))
  assert.equal(add('rules', '[o4] openingDisplacement beyond the band', 'openingDisplacement', [[0.05, 1, 0.02], K, seg, null]), null)
  assert.equal(add('rules', '[o4] openingDisplacement past the bottom\'s falloff', 'openingDisplacement', [[0.005, 1, 0.13], K, seg, null]), null)
  assert.equal(add('rules', '[o4] openingDisplacement without segments', 'openingDisplacement', [[0.005, 1, 0.02], K, [], null]), null)
  const two = [{ a: [0.004, 1.002, -0.04], b: [0.006, 1.001, 0.03], r: 0.012 }, { a: [0.006, 1.001, 0.03], b: [0.003, 0.998, 0.07], r: 0.009 }]
  add('rules', '[o4] openingDisplacement: the nearest segment by its surface', 'openingDisplacement', [[0.012, 1.004, 0.031], K, two, null])
  add('rules', '[o4] openingDisplacement on the occupant\'s axis, off the channel\'s', 'openingDisplacement', [[0.005, 1.0015, -0.005], K, two, null])
  add('rules', '[o4] openingDisplacement in the falloff before the opening', 'openingDisplacement', [[0.01, 1.004, -0.04], K, two, { falloff: 0.03, margin: 0.003 }])
  const cloud = []
  // Float32 values, as a vertex buffer holds them
  for (let i = 0; i < 60; i++) cloud.push(...[0.14 * Math.sin(i * 1.7), 1 + 0.14 * Math.sin(i * 2.3 + 1), 0.04 + 0.12 * Math.sin(i * 0.9 + 2)].map(Math.fround))
  const cand = add('rules', '[o5] openingCandidates of a point cloud', 'openingCandidates', [cloud, K, null, null])
  assert.ok(cand.length > 5 && cand.length < 60, 'o5 candidates ' + cand.length)
  add('rules', '[o5] openingCandidates with a narrow slack', 'openingCandidates', [cloud, K, 0.01, 0.02])
  add('rules', '[o5] channelOpening over the candidates', 'channelOpening', [cloud.map((x, i) => Math.fround(i % 3 === 1 ? 1 + (x - 1) * 0.2 : x * 0.2)),
    Array.from({ length: 60 }, (_, i) => i), K, two, null])
  const reach = add('rules', '[o5] openingReach', 'openingReach', [seg, K, null])
  // b = T + B = 0.012 + 0.03 (the band follows the channel's R 0.02) = 0.042; s −0.05 … 0.05, ρ 0, pose slack 0.01
  assert.ok(near(reach.sMin, -0.102, 1e-12) && near(reach.sMax, 0.102, 1e-12) && near(reach.rhoMax, 0.052, 1e-12), 'o5 reach')
  add('rules', '[o5] openingReach of two segments', 'openingReach', [two, K, { margin: 0.003 }])

  // [o6] the binding on a synthetic skinned patch: a 9 × 9 grid of 1 cm in the plane z = 0 about (0, 1, 0), split into
  // two halves that share the column x = 0 (a seam: two vertices per rest position), skinned to two bones by x.
  const bones = [{ name: 'Root', parent: null, matrix: T(0, 1, 0) }, { name: 'L', parent: 0, matrix: T(-0.1, 0, 0) }, { name: 'R', parent: 0, matrix: T(0.1, 0, 0) }]
  const positions = [], normals = [], indices = [], weights = [], triangles = []
  const half = (from, to) => {
    const base = positions.length / 3, cols = to - from + 1
    for (let j = -4; j <= 4; j++) for (let i = from; i <= to; i++) {
      const x = i * 0.01
      positions.push(x, 1 + j * 0.01, 0); normals.push(0, 0, -1)
      const wr = (x + 0.04) / 0.08
      indices.push(1, 2, 0, 0); weights.push(1 - wr, wr, 0, 0)
    }
    for (let j = 0; j < 8; j++) for (let i = 0; i < cols - 1; i++) {
      const a = base + j * cols + i, b = a + 1, c = a + cols, d = c + 1
      triangles.push(a, c, b, b, c, d)
    }
  }
  half(-4, 0); half(0, 4)
  const P1 = { id: 'pkg:one', o: [0, 1, 0], u: [0, 0, 1], depth: 0.1, r: 0.012, coneDeg: 30, funnel: 0.03, accepts: ['attached_part'], minLength: 0, compressMin: 0.6,
    kinds: null, suppress: [] }
  const P2 = { ...P1, id: 'pkg:two', o: [0.03, 1.03, 0] }
  const in1 = [{ a: [0.002, 1.001, -0.03], b: [0.002, 1.001, 0.05], r: 0.01 }]
  const in1b = [{ a: [0.0022, 1.001, -0.0302], b: [0.002, 1.0013, 0.05], r: 0.0104 }]
  const in1c = [{ a: [0.004, 0.997, -0.03], b: [0.001, 1.002, 0.02], r: 0.011 }, { a: [0.001, 1.002, 0.02], b: [0, 1.004, 0.06], r: 0.008 }]
  const in2 = [{ a: [0.031, 1.029, -0.02], b: [0.03, 1.03, 0.04], r: 0.007 }]
  const patch = { bones, mesh: { positions, normals, indices, weights, triangles }, channels: [P1, P2], steps: [
    { apply: [{ channel: 0, segments: in1 }] },
    { apply: [{ channel: 0, segments: in1b }] },                                     // within the skip tolerance: not recomputed
    { apply: [{ channel: 0, segments: in1c }] },                                     // moved: recomputed
    { pose: [[2, ...qAxis([0, 1, 0], 10)], [1, ...qAxis([1, 0, 0], -6)]], apply: [{ channel: 0, segments: in1c }] },   // the body moved under it
    { apply: [{ channel: 0, segments: in1c }, { channel: 1, segments: in2 }] },      // a second channel on the same mesh
    { apply: [{ channel: 0, segments: [] }, { channel: 1, segments: in2 }] },        // the first restored, the clone stays
    { apply: [{ channel: 0, segments: [] }, { channel: 1, segments: [] }] },         // both restored: the template is back
    { apply: [{ channel: 0, segments: in1, at: { r: 0.02 } }] }] }                   // a grown channel (A161)
  const got = add('rules', '[o6] the opening binding on a skinned patch (candidates, narrowing, write-back, normals, skip, restore, a shared clone)', 'openingPatch', [patch], 1e-6)
  const s = got.steps
  assert.ok(got.candidates[0] === 90 && got.candidates[1] > 0, 'o6 candidates ' + got.candidates)
  assert.ok(s[0].results[0].applied && s[0].open && s[0].results[0].moved > 0, 'o6 first apply')
  // the vertex nearest the occupant's axis at rest ((0, 1, 0), both seam copies) ends r + margin·… from it: check by the rule
  {
    const i = positions.findIndex((x, k) => k % 3 === 0 && Math.abs(x) < 1e-12 && Math.abs(positions[k + 1] - 1) < 1e-12) / 3
    const w = s[0].world.slice(3 * i, 3 * i + 3)
    const d0 = Math.hypot(0.002, 0.001), d1 = Math.hypot(w[0] - 0.002, w[1] - 1.001)
    assert.ok(near(d1, CO.openedDistance(d0, 0.01, {}, 0.012), 1e-6) && Math.abs(w[2]) < 1e-6, 'o6 the opened distance of the centre vertex ' + d1)
  }
  assert.ok(!s[1].results[0].changed && !s[1].results[0].applied && nearV(s[1].positions, s[0].positions, 0), 'o6 skip')
  assert.ok(s[2].results[0].applied && s[3].results[0].changed, 'o6 recompute')
  assert.ok(s[5].open && !s[6].open && nearV(s[6].positions, positions.map(Math.fround), 0) && nearV(s[6].normals, normals, 0), 'o6 restore')
}
// [ro] the readout and its reports
{
  const ro = add('rules', '[ro1] channelReadout of one link across the opening', 'channelReadout', [{ o: K.o, u: K.u, depth: K.depth, r: K.r },
    [{ a: [0, 1, -0.02], b: [0, 1, 0.03], r: 0.025 }], 0.9])
  assert.ok(near(ro.insertionM, 0.055, 1e-12) && near(ro.insertionOfDepth, 0.55, 1e-12) && near(ro.insertionOfLength, 0.6, 1e-12) && ro.compressK === 0.9
    && near(ro.stretchM, 0.005, 1e-12) && near(ro.stretchDiameterM, 0.01, 1e-12) && near(ro.stretchRatio, 0.25, 1e-12) && ro.stretchAtM === 0
    && near(ro.stretchOpeningM, 0.005, 1e-12) && ro.partRadiusM === 0.025 && ro.depthM === 0.1 && ro.restRadiusM === 0.02, 'ro1')
  assert.equal(add('rules', '[ro1] channelReadout without segments', 'channelReadout', [{ o: K.o, u: K.u, depth: K.depth, r: K.r }, [], null]), null)
  add('rules', '[ro1] channelReadout of a chain past the bottom, thinner than the channel', 'channelReadout', [{ o: [0.1, 1.2, 0.05], u: [0.6, 0, 0.8], depth: 0.08, r: 0.02 },
    [{ a: [0.05, 1.2, 0], b: [0.11, 1.201, 0.06], r: 0.012 }, { a: [0.11, 1.201, 0.06], b: [0.16, 1.2, 0.13], r: 0.022 }, { a: [0.16, 1.2, 0.13], b: [0.17, 1.2, 0.14], r: 0.01 }], null])
  add('rules', '[ro1] channelReadout of a part in front of the opening', 'channelReadout', [{ o: K.o, u: K.u, depth: K.depth, r: K.r }, [{ a: [0, 1, -0.2], b: [0, 1, -0.1], r: 0.03 }], null])
  const row = (insertionOfDepth, partRadiusM, over = {}) => ({ receiver: 'B', channel: 'pkg:k', entering: 'A', insertionOfDepth, partRadiusM, restRadiusM: 0.02, depthM: 0.1, ...over })
  const sent = add('rules', '[rr1] readoutReports: one window per key and second — means, the last radius and depth, the reaches as edges', 'readoutReports',
    [[{ t: 0, readouts: [row(0.5, 0.01)] }, { t: 500, readouts: [row(1.0, 0.02)] }, { t: 1000, readouts: [row(1.2, 0.03, { depthM: 0.11 })] },
      { t: 1500, readouts: [row(0.8, 0.04)] }, { t: 2500, readouts: [] }], { B: 's1' }, null])
  assert.equal(sent.length, 2)
  assert.ok(sent[0].t === 1000 && sent[0].scene_id === 's1' && near(sent[0].readouts[0].insertion_of_depth, 0.9, 1e-12) && near(sent[0].readouts[0].part_radius_m, 0.02, 1e-12)
    && sent[0].readouts[0].reaches === 1 && sent[0].readouts[0].depth_m === 0.11 && sent[1].t === 2500 && sent[1].readouts[0].reaches === 0, 'rr1')
  add('rules', '[rr1] readoutReports: two scenes, a receiver in no scene, a reach across a window, out and in again', 'readoutReports',
    [[{ t: 0, readouts: [row(1.1, 0.01), row(0.4, 0.02, { receiver: 'C' }), row(0.2, 0.01, { receiver: 'D', entering: 'E' })] },
      { t: 400, readouts: [row(1.3, 0.01), row(1.0, 0.012, { receiver: 'D', entering: 'E' })] },
      { t: 800, readouts: [row(0.2, 0.01, { receiver: 'D', entering: 'E' })] },
      { t: 1200, readouts: [row(1.05, 0.015), row(1.4, 0.012, { receiver: 'D', entering: 'E' }), row(0.3, 0.02, { channel: 'mouth' })] },
      { t: 1700, readouts: [row(1.2, 0.015)] }, { t: 2300, readouts: [row(0.9, 0.015)] }, { t: 3300, readouts: [] }, { t: 3400, readouts: [] }],
    { B: 's1', D: 's2' }, 1000])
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
