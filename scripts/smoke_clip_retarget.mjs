#!/usr/bin/env node
/**
 * Smoke check for the shared BIND-RELATIVE CLIP TRANSPLANT —
 * `packages/scene-render/src/clipRetarget.ts`, the ONE routine both renderers
 * bind a library clip with (the browser 3D scene's `adaptExternalClips` and the admin's
 * `Model3DViewer`). Numbers, not screenshots (§ B5a).
 *
 * Usage: node scripts/smoke_clip_retarget.mjs
 *
 * ===========================================================================
 * WHY THIS FILE EXISTS
 * ===========================================================================
 * Until 2026-08-31 both renderers copied the library's LOCAL quaternion
 * tracks 1:1. That sets every bone to the DONOR rig's orientation and so
 * throws away whatever the target rig holds in its own bind pose — the mesh
 * is skinned to that bind, so each limb is twisted around its own axis by the
 * difference of the two bone frames (measured over 20 generated characters on
 * `idle.fbx`: mean 30.4° across the arm bones, 166° at worst).
 *
 * The fix of 2026-08-31 was ONE factor from LOCAL rests, `q = c·d⁻¹·t`. Its
 * derivation held the parent "at its bind orientation" and thereby assumed
 * the two rigs' parent frames agree — they do not. Worse, a LOCAL rest is not
 * a geometric property of a bone at all: it records how a rigger split the
 * orientation across the chain, so two skeletons with the SAME world rest can
 * hold very different local ones. Measured at the consumer, mean over the six
 * arm axes against the posed reference skeleton:
 *
 *      rig                     1:1 copy   local one-factor   world two-factor
 *      figure/x-bot.fbx           0.0°           9.3°              3.0°
 *      20 generated characters    1.4°          15.9°              8.6°
 *
 * The middle column is worse than doing nothing on the figure that matches
 * the library best, and it is the only one of the three whose error depends
 * on the CLIP. Since 2026-09-03 the rule is the two-factor form below; what
 * it leaves is the character's OWN bind deviation and nothing else — over 20
 * characters × 3 clips × 4 sample times the posed deviation equals the REST
 * deviation to 0.000° and the deformation error is 0.00°.
 *
 * ---------------------------------------------------------------------------
 * THE RULE, hand-derived
 * ---------------------------------------------------------------------------
 * `R_b` is a bone's REST orientation in WORLD space (the product of the local
 * rest rotations from the root down to `b`), `W_b(t)` its animated world
 * orientation, `c_b` the clip's local value, `q_b` what the target is driven
 * with. Skinning shows `M_b = W_b(t)·R_b⁻¹`, and "the same motion on this
 * body" is `M_t,b = M_d,b`, so
 *
 *      W_t,b = W_d,b · K_b        K_b = R_d,b⁻¹ · R_t,b
 *
 * With `W_t,b = W_t,p·q_b` and the same relation at the parent
 * (`W_t,p⁻¹·W_d,p = K_p⁻¹`):
 *
 *      q_b = K_p⁻¹ · c_b · K_b
 *
 * The cases below check exactly that, on rotations chosen so every expected
 * value can be written down by hand.
 *
 * [1] ONE BONE under an unrotated root: the parent factor is the identity and
 *     the rule falls back to the single factor. R_d = Ry(30°), R_t = Ry(50°)
 *     -> K = Ry(20°).
 * [2] IDENTITY: R_t = R_d -> both factors are the identity, `restCorrections`
 *     reports the bone NOT AT ALL, and `bindRelativeValues` answers null so
 *     the caller keeps its array. That is what makes "target == reference rig"
 *     exact rather than merely close.
 * [3] THE DEFORMATION CANCELS. With R_d = Ry(30), R_t = Ry(50), c = Ry(30+A):
 *     q = c·K = Ry(30+A)·Ry(20) = Ry(50+A), so q·R_t⁻¹ = Ry(A) = c·R_d⁻¹. The
 *     target is deformed by A, exactly like the donor — and it starts from
 *     ITS OWN rest, so at A = 0 it sits at Ry(50°), not at the donor's 30°.
 * [4] RED COUNTER-PROBE, the other order. `K·c` = Ry(20)·Ry(30+A) is the same
 *     in [3] because rotations about ONE axis commute — so the probe uses two
 *     AXES: R_d = Rx(40°), R_t = Ry(50°)·R_d, c = R_d (the clip at rest).
 *     Right order: q = c·K = R_d·R_d⁻¹·R_t = R_t, the target sits at its own
 *     rest, deformation identity. Wrong order: q = K·c, deformation
 *     R_d⁻¹·Ry(50)·R_d·Ry(-50) — 40° about x̂ against 40° about Ry(50)·x̂, so
 *     cos(Ψ/2) = cos²20° + sin²20°·cos50° = 0.958215, Ψ = 33.2°. A figure at
 *     rest would be bent.
 * [5] THE CHAIN — what the local one-factor form gets wrong. Parent P and
 *     child C, donor both at the identity, target P = Ry(20°) and
 *     C = Ry(-20°). The two rigs' WORLD rest at C is therefore the SAME
 *     (Ry(20)·Ry(-20) = 1) while the LOCAL rests differ by 20°.
 *       - world rule: K_C = 1, K_P = Ry(20) -> q_C = Ry(-20)·c_C. With
 *         c_P = 1 and c_C = Rx(40°) the target's world C is
 *         Ry(20)·Ry(-20)·Rx(40) = Rx(40) = the donor's, deformation 0.
 *       - local rule: k_C = Ry(-20) applied on the RIGHT while the parent is
 *         driven to Ry(20) leaves Ry(20)·Rx(40)·Ry(-20) — 40° about x̂ against
 *         40° about Ry(20)·x̂, so cos(Ψ/2) = cos²20° + sin²20°·cos20° =
 *         0.992946 and Ψ = 13.62° of deformation out of nowhere.
 * [6] THE ROOT FRAME. Rests are compared as `R̃ = R_root⁻¹·R`, so a rig's
 *     global attitude divides out. Donor hips and spine at the identity,
 *     target hips at Ry(15°) with the spine at the identity below it: the
 *     WHOLE figure is turned 15°, `R̃` is the identity on both bones, and
 *     NOTHING is corrected — the clip plays verbatim and the figure stands
 *     the way the clip stands. Turn only the pelvis instead (hips Ry(15°),
 *     spine Ry(-15°), so the torso is upright and the pelvis is not) and the
 *     spine IS corrected, by Ry(-15°): that difference is a body feature and
 *     is kept. The deformation of BOTH bones in the first case is the same
 *     constant `G = R_d,root·R_t,root⁻¹` = Ry(-15°) — a rigid rotation of the
 *     character, which is what "stood upright as a piece" means. With the
 *     armature rotated (target root object at Rx(90°)) only the root bone is
 *     corrected, left = Rx(-90°) = A_t⁻¹ — the client's `hipsRotFix`.
 *
 *     Every rig below hangs under a `Hips` root bone for this reason: a lone
 *     bone WOULD be the root, and its own rest would divide itself out.
 * [7] bindRelativeClip touches quaternion tracks only; a position track (the
 *     hips height) passes through unchanged, and a clip with nothing to
 *     correct is returned as the SAME object.
 *     TOLERANCE: three stores every keyframe track in a Float32Array, so a
 *     transplanted value comes back rounded. Component eps 1.2e-7 makes the
 *     dot product miss 1 by ~2e-8, and `angleTo` = 2·acos(dot) amplifies that
 *     to 2·sqrt(2·2e-8) ≈ 4e-4 rad ≈ 0.023°. The check allows 0.05°. The
 *     UNCORRECTED case has no such error at all — the original array is kept
 *     rather than rewritten, which is what makes case [2] exact.
 * [8] LEG STANCE (`legStance`, tolerance 3°). Hips at the origin, UpLeg at
 *     x = ±0.1, Leg and Foot each 0.45 below — the donor straight down. A
 *     target UpLeg at Rz(θ) on the left and Rz(-θ) on the right turns the
 *     hip→ankle line (0,-0.9,0) into (±0.9·sinθ, -0.9·cosθ): frontal angle
 *     atan2(x,-y) = ±θ, i.e. θ OUTWARD on both sides.
 *     - θ = 6° > 3°: S = Rz(∓6°), so K_UpLeg = S·Rz(±6°) = 1 and K_Leg =
 *       K_Foot = S·1·... = 1 as well — every leg factor is the identity, the
 *       corrections hold NO leg bone and the clip plays verbatim: a swing
 *       c = Rx(30°) puts the foot at (±0.1, -0.9·cos30, -0.9·sin30) =
 *       (±0.1, -0.779423, -0.45), exactly under the hip like the donor's.
 *       Without the stance rule K_UpLeg = Rz(±6°) and the foot would sit
 *       0.9·sin6° = 0.094076 further out.
 *     - θ = 2° ≤ 3°: the rig keeps its stance, K_UpLeg = Rz(±2°) (2°) and the
 *       Leg's left factor is its inverse.
 *     - left +8° outward, right 4° INWARD (Rz(+4°) on the right): pair mean
 *       (8 − 4)/2 = 2° ≤ 3°, so neither leg is touched: K_UpLeg,left = Rz(8°).
 *     - FORE/AFT (tolerance 7°, 2026-12-16): Rx(φ) takes (0,−0.9,0) to
 *       (0, −0.9·cosφ, −0.9·sinφ), sagittal angle atan2(z,−y) = −φ. A leg at
 *       Rz(6°)·Rx(10°) has frontal angle exactly 6° (Rx keeps x = 0, Rz then
 *       gives x = 0.9·cos10·sin6, y = −0.9·cos10·cos6); after the sideways
 *       turn Rz(−6°) its line is (0, −0.9·cos10, −0.9·sin10): sagittal −10°.
 *       · one leg leaning (left Rz(6°)·Rx(10°), right Rz(−6°)): pair mean
 *         (−10 + 0)/2 = −5°, |5| ≤ 7 → the lean stays, K_UpLeg = Rx(10°) =
 *         (sin5°, 0, 0, cos5°) = (0.0871557427, 0, 0, 0.9961946981).
 *       · both legs Rz(±6°)·Rx(10°): mean −10° → S = Rx(−10°)·Rz(∓6°), so
 *         K_UpLeg = Rx(−10°)·Rx(10°) = 1: no leg bone is corrected.
 *       · both legs Rx(9°), no spread: mean −9° → S = Rx(−9°), no leg bone.
 *       · both legs Rx(6°): mean −6°, |6| ≤ 7 → K_UpLeg = Rx(6°) =
 *         (sin3°, 0, 0, cos3°) = (0.0523359562, 0, 0, 0.9986295348), left 1.
 *       · both legs Rx(10°), then the clip swings the left UpLeg Rx(30°): K = 1,
 *         so the foot lands where the donor's does, (0.1, −0.779423, −0.45).
 * [9] TORSO STANCE. Spine is at y=.1, each upper link is .1 long.
 *     Rx(-10°) at Spine leans all four links -10°; S=Rx(10°) cancels it.
 *     Identity donor clips then put Spine1/Spine2/Neck/Head at y=.2/.3/.4/.5,
 *     Shoulder at (.05,.35,0), with no leg factors. -7° now corrects; -5° stays unchanged.
 *     (-9-9+0)/3=-6° stays; (-12-12-1)/3=-8.333° corrects each link separately.
 *     Rx(-10°)·Rz(5°) sends a link to (-.1 sin5,.1 cos5 cos10,-.1 cos5 sin10);
 *     S restores (-.1 sin5,.1 cos5,0): the sideways component stays.
 *     Neck-only 15° has trunk mean 0 and cannot trigger a correction.
 * [10] SOLE STANCE. With identity joint rotations, heel=(0,-.1+a,-.1),
 *     toe=(0,-.1,.2) about the ankle and a=.3 tan(tilt), sole tilt is
 *     atan2(a,.3). Rx(-tilt) gives delta y=-a cos(tilt)+.3 sin(tilt)=0.
 *     +10° triggers; +5° and -10° do not; (10+4)/2=7° levels each side.
 *     Undoing Rz(±6°) leg spread before the foot turn levels the same points.
 *
 * Shared retarget.json adapters: bones are ordered records
 * [normalisedName, parentName|null, localTurns, localPosition]. A turn is
 * [axis, degrees], multiplied in listed order; armature holds the outer turns.
 * The adapter accumulates WORLD orientations and positions into RestPose data,
 * never a scene object. soles are ankle-relative heel/toe points; it transforms
 * these INPUT points into the root-bone frame. omitPositions removes samples
 * for missing-data probes. C# should assemble the same pose maps.
 * retargetConstantDeformations returns donorDeformation^-1*targetDeformation
 * for each bone, checking the common rigid G of [6]. retargetPositions also
 * accepts a per-bone animated turns object (identity when omitted).
 * retargetFactors returns left/right quaternion arrays [x,y,z,w]; retargetKeys
 * returns the ordered corrected names; retargetDrive/Values apply a local
 * rotation; retargetPositions drives every joint with identity and returns
 * world heads. retargetSoleDeltas returns heel.y-toe.y after deformation.
 * retargetDeformation multiplies the driven value by inverse target world
 * rest; retargetWorld accumulates driven orientations; retargetHas checks
 * presence; bindRelativeClipSummary also exposes track/clip object identity.
 * For [3], A=17 -> (.1478094111,.9890158634), A=-35 ->
 * (-.3007057995,.9537169507) as sin/cos(A/2), A=0 -> identity.
 * All original scene-object, skinning and identity/invariant probes stay below.
 *
 * Numeric expansions for the shared expectations, BY HAND:
 * a rotation by d has component sin(d/2) and scalar cos(d/2).
 * For d=2,8,10,15,20,30,40,50,67 degrees these pairs are respectively
 * (.0174524064,.9998476952), (.0697564737,.9975640503),
 * (.0871557427,.9961946981), (.1305261922,.9914448614),
 * (.1736481777,.9848077530), (.2588190451,.9659258263),
 * (.3420201433,.9396926208), (.4226182617,.9063077870),
 * (.5519369853,.8338858221). For -5 and -9 degrees they are
 * (-.0436193874,.9990482216), (-.0784590957,.9969173337).
 * [4] Ry(50)*Rx(40) gives (cy*sx,sy*cx,-sy*sx,cy*cx) =
 * (.3099755192,.3971312620,-.1445439585,.8516507396).
 * [5] Ry(-20)*Rx(40) gives (.3368240888,-.1631759112,
 * .0593911746,.9254165784). [6] Rx(-90)=(−sqrt(.5),0,0,sqrt(.5)).
 * [9] With no stance correction, K_spine=Rx(angle); when corrected all
 * sagittal factors cancel. Head alone 15 degrees retains neck/head factors.
 * sin5*.1=.0087155743 and .1+.1*cos5=.1996194698.
 * [10] heel.y=-.1+.3*tan(tilt): 10 -> -.0471019058,
 * 4 -> -.0790219564, 5 -> -.0737534009, -10 -> -.1528980942.
 * The levelled heel-minus-toe y is 0 on both sides, including spread=6.
 */
import { loadVectorFile, runVectors } from '../shared/test-vectors/vectors.mjs'
import { retargetVectorDispatch } from './retargetVectorDispatch.mjs'
import { spawnSync } from 'child_process'
import * as fs from 'fs'
import * as path from 'path'
import { fileURLToPath } from 'url'

const __filename = fileURLToPath(import.meta.url)
const __dirname = path.dirname(__filename)

async function main() {
  if (!process.env.SMOKE_BUNDLED) {
    const bundlePath = '/tmp/smoke_clip_retarget_bundled.mjs'
    const root = path.join(__dirname, '../')
    const bin = ['node_modules/.bin/esbuild']
      .map((rel) => path.join(root, rel)).find((p) => fs.existsSync(p))
    if (!bin) {
      console.error('esbuild not found (npm install) — nothing was checked')
      process.exit(1)
    }
    const built = spawnSync(bin, [
      __filename, '--bundle', '--platform=node', '--format=esm',
      `--outfile=${bundlePath}`,
    ], { cwd: root, stdio: 'inherit' })
    if (built.status !== 0) process.exit(built.status ?? 1)
    const run = spawnSync('node', [bundlePath], {
      stdio: 'inherit', env: { ...process.env, SMOKE_BUNDLED: '1' }, cwd: root,
    })
    process.exit(run.status ?? 1)
  }

  const { restPoseOf, restCorrections, bindRelativeValues, bindRelativeClip } =
    await import('../packages/scene-render/src/clipRetarget.ts')
  const THREE = await import('three')

  const vectorResult = runVectors(loadVectorFile(path.join(process.cwd(), 'shared/test-vectors/retarget.json')), retargetVectorDispatch(THREE,
    { restCorrections, bindRelativeValues, bindRelativeClip }))
  const failures = vectorResult.failed ? ['shared retarget vectors'] : []
  const check = (label, ok, detail = '') => {
    console.log(`  ${ok ? '✓' : '✗'} ${label}${detail ? ` — ${detail}` : ''}`)
    if (!ok) failures.push(label)
  }
  const DEG = 180 / Math.PI
  const rad = (d) => (d * Math.PI) / 180
  const qAxis = (axis, deg) =>
    new THREE.Quaternion().setFromAxisAngle(axis, rad(deg))
  const RY = (deg) => qAxis(new THREE.Vector3(0, 1, 0), deg)
  const RX = (deg) => qAxis(new THREE.Vector3(1, 0, 0), deg)
  const ID = () => new THREE.Quaternion()
  /** rotation angle of a quaternion, degrees */
  const ang = (q) => 2 * Math.acos(Math.min(1, Math.abs(q.w))) * DEG
  const near = (a, b, eps = 1e-6) => Math.abs(a - b) <= eps
  /** q = left · c · right, the rule under test, spelled out */
  const drive = (k, c) => c.clone().premultiply(k.left).multiply(k.right)

  const bone = (name, q) => {
    const b = new THREE.Bone()
    b.name = name
    b.quaternion.copy(q)
    return b
  }
  /** `mixamorig:Hips` (the ROOT bone, always at the identity here) carrying the
   *  chain `qs`, under a root object holding `rootQ` (the armature frame). */
  const skeleton = (qs, rootQ = ID(), hipsQ = ID()) => {
    const root = new THREE.Object3D()
    root.quaternion.copy(rootQ)
    const hips = bone('mixamorig:Hips', hipsQ)
    root.add(hips)
    let tip = hips
    for (const [name, q] of qs) {
      const b = bone(name, q)
      tip.add(b)
      tip = b
    }
    return root
  }
  /** One bone BELOW the root, so the transplant applies to it. */
  const rig = (q) => skeleton([['mixamorig:LeftFoot', q]])
  /** Shoulder `p` with child arm `c`, below the root. */
  const chain = (p, c) =>
    skeleton([['mixamorig:LeftShoulder', p], ['mixamorig:LeftArm', c]])

  console.log('[1] K = R_d⁻¹ · R_t, one bone under an unrotated root')
  const donor = restPoseOf(THREE, rig(RY(30)))
  check('restPoseOf reads the rest, normalised name', donor.world.has('leftfoot'),
    `keys ${[...donor.world.keys()].join(',')}`)
  let corr = restCorrections(THREE, donor, rig(RY(50)))
  check('R_d = Ry(30°), R_t = Ry(50°) → K = Ry(20°)',
    corr.has('leftfoot') && near(ang(corr.get('leftfoot').right), 20, 1e-4),
    `${ang(corr.get('leftfoot').right).toFixed(4)}°`)
  check('and the parent factor is the identity',
    near(ang(corr.get('leftfoot').left), 0, 1e-4),
    `${ang(corr.get('leftfoot').left).toFixed(4)}°`)

  console.log('\n[2] the identity case is EXACT, not close')
  corr = restCorrections(THREE, donor, rig(RY(30)))
  check('R_t = R_d → the bone is not reported at all', corr.size === 0,
    `${corr.size} corrections`)
  check('and bindRelativeValues answers null, so the caller keeps its array',
    bindRelativeValues(THREE, new Float32Array(8), corr.get('leftfoot')) === null)
  corr = restCorrections(THREE, donor, rig(RY(30.04)))
  check('a 0.04° difference stays under the threshold', corr.size === 0)
  corr = restCorrections(THREE, donor, rig(RY(30.2)))
  check('a 0.2° difference is corrected', corr.size === 1)

  console.log('\n[3] the deformation cancels: q·R_t⁻¹ = c·R_d⁻¹')
  const d = RY(30), t = RY(50)
  const k = restCorrections(THREE, restPoseOf(THREE, rig(d)), rig(t)).get('leftfoot')
  for (const A of [0, 17, -35]) {
    const c = RY(30 + A)
    const vals = bindRelativeValues(THREE, [c.x, c.y, c.z, c.w], k)
    const q = new THREE.Quaternion(vals[0], vals[1], vals[2], vals[3])
    const deform = q.clone().multiply(t.clone().invert())
    const donorDeform = c.clone().multiply(d.clone().invert())
    check(`A = ${A}°: q = Ry(${50 + A}°)`, near(q.angleTo(RY(50 + A)), 0, 1e-6),
      `${(q.angleTo(RY(50 + A)) * DEG).toFixed(6)}° off`)
    check(`A = ${A}°: the target deforms exactly like the donor`,
      near(deform.angleTo(donorDeform), 0, 1e-6),
      `${(deform.angleTo(donorDeform) * DEG).toFixed(6)}° off`)
  }

  console.log('\n[4] RED COUNTER-PROBE — the other multiplication order')
  const d2 = RX(40), t2 = RY(50).clone().multiply(d2)
  const k2 = restCorrections(THREE, restPoseOf(THREE, rig(d2)), rig(t2)).get('leftfoot')
  const c2 = d2.clone()                            // the clip sits at the donor rest
  const right = drive(k2, c2)                      // q = c · K
  const wrong = k2.right.clone().multiply(c2)      // q = K · c
  check('right order: a clip at the donor rest leaves the target at ITS rest',
    near(right.angleTo(t2), 0, 1e-6), `${(right.angleTo(t2) * DEG).toFixed(6)}° off`)
  const wrongDeform = wrong.clone().multiply(t2.clone().invert())
  check('wrong order bends the figure at rest instead — 33.2° by hand',
    Math.abs(ang(wrongDeform) - 33.2) < 0.05,
    `deformation ${ang(wrongDeform).toFixed(2)}° instead of 0°`)

  console.log('\n[5] THE CHAIN — the parent factor is what the local rule lacks')
  // donor: both bones at the identity. target: Ry(20°) over Ry(-20°), so the
  // child's WORLD rest agrees with the donor's while its LOCAL rest is 20° off.
  const donorChain = restPoseOf(THREE, chain(ID(), ID()))
  const targetChain = chain(RY(20), RY(-20))
  const cc = restCorrections(THREE, donorChain, targetChain)
  const kP = cc.get('leftshoulder'), kC = cc.get('leftarm')
  check('the child\'s own factor is the identity — the world rests agree',
    near(ang(kC.right), 0, 1e-4), `${ang(kC.right).toFixed(4)}°`)
  check('its LEFT factor carries the parent\'s 20° instead',
    near(ang(kC.left), 20, 1e-4), `${ang(kC.left).toFixed(4)}°`)
  const cP = ID(), cChild = RX(40)
  const qP = drive(kP, cP), qC = drive(kC, cChild)
  // world orientation of the driven child, and the donor's for comparison
  const worldC = qP.clone().multiply(qC)
  const donorWorldC = cP.clone().multiply(cChild)
  check('the driven child lands on the donor\'s world orientation',
    near(worldC.angleTo(donorWorldC), 0, 1e-6),
    `${(worldC.angleTo(donorWorldC) * DEG).toFixed(6)}° off`)
  // R_t of the child is Ry(20)·Ry(-20) = identity, so deformation == world
  check('deformation 0° — the character keeps its own bind',
    near(ang(worldC.clone().multiply(donorWorldC.clone().invert())), 0, 1e-4),
    `${ang(worldC.clone().multiply(donorWorldC.clone().invert())).toFixed(4)}°`)
  // the SUPERSEDED local rule: q = c · (d⁻¹·t) per bone, no parent factor
  const localK = (dLocal, tLocal) => dLocal.clone().invert().multiply(tLocal)
  const lqP = cP.clone().multiply(localK(ID(), RY(20)))
  const lqC = cChild.clone().multiply(localK(ID(), RY(-20)))
  const localWorld = lqP.clone().multiply(lqC)
  const localErr = ang(localWorld.clone().multiply(donorWorldC.clone().invert()))
  check('the local one-factor rule invents 13.62° here — 33.2° by hand in [4]',
    Math.abs(localErr - 13.62) < 0.05, `${localErr.toFixed(2)}°`)

  console.log('\n[6] the ROOT FRAME — a global attitude divides out')
  const spine = [['mixamorig:Spine', ID()]]
  const donorSpine = restPoseOf(THREE, skeleton(spine))
  // the WHOLE figure turned 15° at the hips: nothing is a body feature here
  const leaning = skeleton(spine, ID(), RY(15))
  const leaningCorr = restCorrections(THREE, donorSpine, leaning)
  check('a figure leaning as a WHOLE is not corrected at all —'
    + ' it stands the way the clip stands', leaningCorr.size === 0,
    `keys ${[...leaningCorr.keys()].join(',') || '(none)'}`)
  // the deformation both bones then undergo is ONE constant G = Ry(-15°)
  const gOf = (boneRest, driven) => driven.clone().multiply(boneRest.clone().invert())
  const cH = RY(70), cS = RX(25)                    // any clip values
  const defHips = gOf(RY(15), cH)                   // R_t,hips = Ry(15)
  const defSpine = gOf(RY(15), cH.clone().multiply(cS))
  const donorDefHips = gOf(ID(), cH)
  const donorDefSpine = gOf(ID(), cH.clone().multiply(cS))
  const gH = donorDefHips.clone().invert().multiply(defHips)
  const gS = donorDefSpine.clone().invert().multiply(defSpine)
  check('and both bones deform by the SAME constant G = Ry(-15°)',
    near(ang(gH), 15, 1e-4) && near(gH.angleTo(gS), 0, 1e-6),
    `hips ${ang(gH).toFixed(4)}°, spread ${(gH.angleTo(gS) * DEG).toFixed(6)}°`)
  // only the PELVIS turned, torso upright: that IS a body feature
  const kinked = restCorrections(THREE, donorSpine,
    skeleton([['mixamorig:Spine', RY(-15)]], ID(), RY(15)))
  check('a turned pelvis under an upright torso IS kept: spine right = Ry(-15°)',
    near(ang(kinked.get('spine').right), 15, 1e-4),
    `${ang(kinked.get('spine').right).toFixed(4)}°`)
  const tiltedArm = skeleton(spine, RX(90))
  const armCorr = restCorrections(THREE, donorSpine, tiltedArm)
  const kH = armCorr.get('hips')
  const armature = tiltedArm.quaternion.clone()
  check('with a rotated armature ONLY the root is corrected, left = A_t⁻¹ —'
    + ' the client\'s hipsRotFix, generalised',
    armCorr.size === 1 && near(kH.left.angleTo(armature.clone().invert()), 0, 1e-6),
    `${armCorr.size} correction(s),`
    + ` ${(kH.left.angleTo(armature.clone().invert()) * DEG).toFixed(6)}° off`)
  check('so the driven root lands on the DONOR\'s world orientation',
    near(ang(armature.clone().multiply(drive(kH, ID()))), 0, 1e-4),
    `${ang(armature.clone().multiply(drive(kH, ID()))).toFixed(4)}°`)

  console.log('\n[7] bindRelativeClip — quaternion tracks only')
  const times = [0, 1]
  const qt = new THREE.QuaternionKeyframeTrack('mixamorig:LeftFoot.quaternion',
    times, [d.x, d.y, d.z, d.w, d.x, d.y, d.z, d.w])
  const pt = new THREE.VectorKeyframeTrack('mixamorig:Hips.position',
    times, [0, 100, 0, 0, 110, 0])
  const clip = new THREE.AnimationClip('idle', 1, [qt, pt])
  const out = bindRelativeClip(THREE, clip, new Map([['leftfoot', k]]))
  const outQ = out.tracks.find((tr) => tr.name.endsWith('.quaternion'))
  const outP = out.tracks.find((tr) => tr.name.endsWith('.position'))
  const first = new THREE.Quaternion(outQ.values[0], outQ.values[1],
    outQ.values[2], outQ.values[3])
  check('the quaternion track is transplanted',
    first.angleTo(t) * DEG <= 0.05,
    `${(first.angleTo(t) * DEG).toFixed(4)}° off Ry(50°) (float32 track storage)`)
  check('the hips POSITION track passes through untouched',
    outP === pt && outP.values[1] === 100 && outP.values[4] === 110)
  check('nothing to correct → the SAME clip object comes back',
    bindRelativeClip(THREE, clip, new Map()) === clip)

  console.log('\n[8] leg stance — only where the pair is spread beyond 3°')
  const legs = (left, right) => {
    const root = new THREE.Object3D()
    const hips = bone('mixamorig:Hips', ID())
    root.add(hips)
    for (const [side, x, q] of [['Left', 0.1, left], ['Right', -0.1, right]]) {
      const up = bone(`mixamorig:${side}UpLeg`, q)
      up.position.set(x, 0, 0)
      const leg = bone(`mixamorig:${side}Leg`, ID())
      leg.position.set(0, -0.45, 0)
      const foot = bone(`mixamorig:${side}Foot`, ID())
      foot.position.set(0, -0.45, 0)
      hips.add(up); up.add(leg); leg.add(foot)
    }
    root.updateMatrixWorld(true)
    return root
  }
  const RZ = (deg) => qAxis(new THREE.Vector3(0, 0, 1), deg)
  const donorLegs = restPoseOf(THREE, legs(ID(), ID()))
  const spread = restCorrections(THREE, donorLegs, legs(RZ(6), RZ(-6)))
  const legKeys = ['leftupleg', 'leftleg', 'leftfoot', 'rightupleg', 'rightleg', 'rightfoot']
  check('6° spread: every leg factor is the identity, no leg bone corrected',
    legKeys.every((key) => !spread.has(key)), [...spread.keys()].join(',') || 'none')
  const swing = legs(RZ(6), RZ(-6))
  const swingUp = swing.getObjectByName('mixamorig:LeftUpLeg')
  swingUp.quaternion.copy(spread.get('leftupleg') ? drive(spread.get('leftupleg'), RX(30)) : RX(30))
  swing.updateMatrixWorld(true)
  const foot = swing.getObjectByName('mixamorig:LeftFoot').getWorldPosition(new THREE.Vector3())
  check('a 30° swing puts the foot under the hip: (0.1, -0.779423, -0.45)',
    near(foot.x, 0.1, 1e-6) && near(foot.y, -0.779423, 1e-6) && near(foot.z, -0.45, 1e-6),
    `(${foot.x.toFixed(6)}, ${foot.y.toFixed(6)}, ${foot.z.toFixed(6)})`)
  const small = restCorrections(THREE, donorLegs, legs(RZ(2), RZ(-2)))
  check('2° spread keeps the rig\'s own stance: K_UpLeg = Rz(2°)',
    near(small.get('leftupleg').right.angleTo(RZ(2)), 0, 1e-6)
    && near(small.get('leftleg').left.angleTo(RZ(-2)), 0, 1e-6),
    `${ang(small.get('leftupleg').right).toFixed(4)}°`)
  const mixed = restCorrections(THREE, donorLegs, legs(RZ(8), RZ(4)))
  check('+8° out / 4° in: pair mean 2° ≤ 3°, left keeps Rz(8°)',
    near(mixed.get('leftupleg').right.angleTo(RZ(8)), 0, 1e-6),
    `${ang(mixed.get('leftupleg').right).toFixed(4)}°`)
  const oneLean = restCorrections(THREE, donorLegs, legs(RZ(6).multiply(RX(10)), RZ(-6)))
  check('one leg leaning 10°: pair mean 5° ≤ 7°, K_UpLeg = Rx(10°)',
    near(oneLean.get('leftupleg').right.angleTo(RX(10)), 0, 1e-6),
    `${(oneLean.get('leftupleg').right.angleTo(RX(10)) * DEG).toFixed(6)}° off`)
  const bothLean = restCorrections(THREE, donorLegs,
    legs(RZ(6).multiply(RX(10)), RZ(-6).multiply(RX(10))))
  check('both legs spread 6° and leaning 10°: no leg bone corrected',
    legKeys.every((key) => !bothLean.has(key)), [...bothLean.keys()].join(',') || 'none')
  const lean6 = restCorrections(THREE, donorLegs, legs(RX(6), RX(6)))
  check('both legs leaning 6° ≤ 7°: K_UpLeg = Rx(6°)',
    near(lean6.get('leftupleg').right.angleTo(RX(6)), 0, 1e-6),
    `${(lean6.get('leftupleg').right.angleTo(RX(6)) * DEG).toFixed(6)}° off`)
  const lean9 = restCorrections(THREE, donorLegs, legs(RX(9), RX(9)))
  check('both legs leaning 9° > 7°: no leg bone corrected',
    legKeys.every((key) => !lean9.has(key)), [...lean9.keys()].join(',') || 'none')

  console.log('\n[9] TORSO STANCE — trunk mean beyond 6°, head together with trunk')
  const torso = (angles, sideways = 0, rootQ = ID()) => {
    const root = skeleton([], ID(), rootQ)
    let parent = root.getObjectByName('mixamorig:Hips')
    let previous = 0
    for (const [i, name] of ['Spine', 'Spine1', 'Spine2', 'Neck', 'Head'].entries()) {
      const angle = angles[Math.min(i, 3)]
      const q = RX(angle - previous)
      if (i === 0) q.multiply(RZ(sideways))
      const b = bone(`mixamorig:${name}`, q)
      b.position.set(0, .1, 0)
      parent.add(b)
      if (i === 2) {
        const shoulder = bone('mixamorig:LeftShoulder', ID())
        shoulder.position.set(.05, .05, 0)
        b.add(shoulder)
      }
      parent = b
      previous = angle
    }
    const leg = bone('mixamorig:LeftUpLeg', ID())
    leg.position.set(.1, -.1, 0)
    root.getObjectByName('mixamorig:Hips').add(leg)
    return root
  }
  const donorTorso = restPoseOf(THREE, torso([0, 0, 0, 0]))
  // Missing Head disables the torso rule, leaving the old factors available.
  const withoutTorso = { ...donorTorso, position: new Map(donorTorso.position) }
  withoutTorso.position.delete('head')
  const sameFactors = (a, b) => a.size === b.size && [...a].every(([key, k]) =>
    b.has(key) && k.left.equals(b.get(key).left) && k.right.equals(b.get(key).right))
  const posedTorso = (angles, sideways = 0, rootQ = ID()) => {
    const target = torso(angles, sideways, rootQ)
    const corrections = restCorrections(THREE, donorTorso, target)
    target.traverse((b) => {
      if (!b.isBone) return
      const k = corrections.get(b.name.replace('mixamorig:', '').toLowerCase())
      b.quaternion.copy(k ? drive(k, ID()) : ID())
    })
    target.updateMatrixWorld(true)
    return { target, corrections }
  }
  const at = (target, name, xyz) => {
    const p = target.getObjectByName(`mixamorig:${name}`).getWorldPosition(new THREE.Vector3())
    return xyz.every((v, i) => near(p.getComponent(i), v))
  }
  const corrected = posedTorso([-10, -10, -10, -10])
  check('-10°: chain and shoulder reach donor coordinates',
    [['Spine1', .2], ['Spine2', .3], ['Neck', .4], ['Head', .5]]
      .every(([name, y]) => at(corrected.target, name, [0, y, 0]))
      && at(corrected.target, 'LeftShoulder', [.05, .35, 0]))
  check('leg factors remain absent', !corrected.corrections.has('leftupleg'))
  for (const [label, angles] of [['-5°', [-5, -5, -5, -5]],
    ['mean exactly -6°', [-9, -9, 0, 0]], ['head alone 15°', [0, 0, 0, 15]]]) {
    const target = torso(angles)
    check(`${label}: identical keys and factors to the old rule`,
      sameFactors(restCorrections(THREE, donorTorso, target),
        restCorrections(THREE, withoutTorso, target)))
  }
  check('-7° now reaches donor Head coordinates',
    at(posedTorso([-7, -7, -7, -7]).target, 'Head', [0, .5, 0]))
  const varied = posedTorso([-12, -12, -1, -15])
  check('mean -8.33°: independent corrections include neck→head',
    at(varied.target, 'Head', [0, .5, 0]) && at(varied.target, 'Neck', [0, .4, 0]))
  const lateral = posedTorso([-10, -10, -10, -10], 5)
  check('sideways component stays: link retains 5° frontal tilt',
    at(lateral.target, 'Spine1', [-.0087155743, .1996194698, 0]))
  const rootTilt = posedTorso([-10, -10, -10, -10], 0, RX(23))
  check('root attitude divides out before measuring lean', at(rootTilt.target, 'Head', [0, .5, 0]))
  const missingTarget = torso([-10, -10, -10, -10])
  missingTarget.getObjectByName('mixamorig:Head').removeFromParent()
  check('missing target Head disables torso correction',
    sameFactors(restCorrections(THREE, donorTorso, missingTarget),
      restCorrections(THREE, withoutTorso, missingTarget)))

  console.log('\n[10] SOLE STANCE — heel-up pair mean beyond 6°')
  const feet = (left, right, spread = 0, mesh = true) => {
    const root = legs(RZ(spread), RZ(-spread))
    const bones = [], positions = [], indices = [], weights = []
    for (const [side, tilt] of [['Left', left], ['Right', right]]) {
      const foot = root.getObjectByName(`mixamorig:${side}Foot`)
      const toe = bone(`mixamorig:${side}ToeBase`, ID())
      toe.position.set(0, -.05, .12); foot.add(toe)
      root.updateMatrixWorld(true)
      for (const [joint, offset] of [[foot, [0, -.1 + .3 * Math.tan(tilt / DEG), -.1]],
        [toe, [0, -.1, .2]], [foot, [0, .05, -.05]], [toe, [0, .05, .16]]]) {
        // Positions are ankle-relative; the bind inverse locates ToeBase weights.
        positions.push(...new THREE.Vector3(...offset).applyMatrix4(foot.matrixWorld).toArray())
        if (!bones.includes(joint)) bones.push(joint)
        indices.push(bones.indexOf(joint), 0, 0, 0); weights.push(1, 0, 0, 0)
      }
    }
    if (mesh) {
      const geometry = new THREE.BufferGeometry()
      geometry.setAttribute('position', new THREE.Float32BufferAttribute(positions, 3))
      geometry.setAttribute('skinIndex', new THREE.Uint16BufferAttribute(indices, 4))
      geometry.setAttribute('skinWeight', new THREE.Float32BufferAttribute(weights, 4))
      const skin = new THREE.SkinnedMesh(geometry, new THREE.MeshBasicMaterial())
      root.add(skin); root.updateMatrixWorld(true); skin.bind(new THREE.Skeleton(bones))
    }
    return root
  }
  const donorFeet = restPoseOf(THREE, feet(0, 0, 0, false))
  const poseFeet = (target) => {
    const corrections = restCorrections(THREE, donorFeet, target)
    target.traverse((b) => {
      if (!b.isBone) return
      const k = corrections.get(b.name.replace('mixamorig:', '').toLowerCase())
      b.quaternion.copy(k ? drive(k, ID()) : ID())
    })
    target.updateMatrixWorld(true)
    return target
  }
  const level = (target) => {
    const skin = target.children.find((n) => n.isSkinnedMesh)
    return [0, 4].every((i) => {
      const heel = skin.getVertexPosition(i, new THREE.Vector3()).applyMatrix4(skin.matrixWorld)
      const toe = skin.getVertexPosition(i + 1, new THREE.Vector3()).applyMatrix4(skin.matrixWorld)
      return near(heel.y, toe.y, 1e-6)
    })
  }
  check('both +10°: skinned sole low points level (1e-6), verifying rotation sign',
    level(poseFeet(feet(10, 10))))
  for (const tilt of [5, -10]) {
    check(`both ${tilt}°: identical map to no foot rule`,
      sameFactors(restCorrections(THREE, donorFeet, feet(tilt, tilt)),
        restCorrections(THREE, donorFeet, feet(tilt, tilt, 0, false))))
  }
  check('mean 7°: each sole levelled separately', level(poseFeet(feet(10, 4))))
  const combined = poseFeet(feet(10, 10, 6))
  check('6° leg spread: soles level and leg lines on donor',
    level(combined) && at(combined, 'LeftFoot', [.1, -.9, 0])
      && at(combined, 'RightFoot', [-.1, -.9, 0]))
  for (const missing of ['Foot', 'ToeBase']) {
    const target = feet(10, 10)
    target.getObjectByName(`mixamorig:Right${missing}`).removeFromParent()
    check(`missing right ${missing}: no foot correction`,
      restCorrections(THREE, donorFeet, target).size === 0)
  }
  for (const part of ['heel', 'toe']) {
    const target = feet(10, 10)
    const position = target.children.find((n) => n.isSkinnedMesh).geometry.getAttribute('position')
    // Move both right-side vertices into the ankle→ball gap: that sole part is empty.
    for (const i of part === 'heel' ? [4, 6] : [5, 7]) position.setZ(i, .06)
    check(`empty right ${part}: no foot correction`,
      restCorrections(THREE, donorFeet, target).size === 0)
  }
  check('no SkinnedMesh: no foot correction',
    restCorrections(THREE, donorFeet, feet(10, 10, 0, false)).size === 0)

  console.log(`shared retarget: ${vectorResult.passed} ok, ${vectorResult.failed} failed`)
  console.log(failures.length
    ? `\n${failures.length} FAILED: ${failures.join(', ')}`
    : '\nall checks passed')
  process.exit(failures.length ? 1 : 0)
}

main()
