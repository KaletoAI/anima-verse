#!/usr/bin/env node
/**
 * Rulings A141 / A142: the pose shapes of a draped template garment (`packages/scene-render/src/poseShapes.ts`; the same
 * rule as `blend` in `app/blender/scripts/garment_template_build.py`). Every expected number is derived BY HAND
 * below (§ B5a).
 *
 * Usage: node scripts/smoke_pose_shapes.mjs   (no server, no world; bundles scene-render with esbuild)
 *
 * Samples (σ 0.5): rest (anchor) with all four segments (0,−1,0); sit (target "sit") with the thighs (0,0,1) and
 * the shins (0,−1,0).
 * [1] features = rest: d_rest = 0; d_sit² = 2·(π/2)² = 4.9348 → g_sit = exp(−4.9348 / (2·0.25)) = exp(−9.8696)
 *     = 5.1723e−5 → sit = 5.1723e−5 / (1 + 5.1723e−5) = 5.1720e−5.
 * [2] features = sit: the mirror case → sit = 1 / (1 + 5.1723e−5) = 0.99994828.
 * [3] thighs at 45° forward (0, −√½, √½), shins (0,−1,0): d_rest² = d_sit² = 2·(π/4)² → sit = 0.5 exactly.
 * [4] validPoseShapes (payload version 2 = groups): the payload passes; a sample with three directions fails; σ 0
 *     fails; a version-1 payload (no groups) fails.
 * [5] bindPoseShapes on a built rig: hips (0,1,0); thighs from (±0.1,0.95,0) to (±0.1,0.5,0); shins to
 *     (±0.1,0.05,0); one skinned garment with a morph target "sit" and the payload in userData.garment.
 *     a) bind pose → sit 5.1720e−5 (= [1]);
 *     b) both UpLegs rotated −90° about X: a thigh (0,−1,0) turns to (0, −cos θ, −sin θ) = (0, 0, 1); the Legs +90°
 *        about X: the shin turns by the sum 0 → (0,−1,0) → the sit sample → 0.99994828 (= [2]);
 *     c) b) with the hips leaned 30° about X and the figure root turned 90° about Y: the hips' rotation since bind is
 *        taken out and the root cancels → the same 0.99994828;
 *     d) the morph influence written is that number.
 * [6] bindPoseShapes without a pose-shaped garment → null.
 * [7] Ruling A142 arm groups, one per side (frame Spine2, σ 0.55, segments upper arm + forearm): samples rest (anchor,
 *     both segments (1,0,0) for the left arm) and arms_down (target "arms_down_l", both (0,−1,0)). The rig gets a
 *     spine and a left arm along +X from (0.15,1.4,0): ForeArm at +0.25, Hand at +0.5.
 *     a) bind pose: d_down² = 2·(π/2)² = 4.9348 → g = exp(−4.9348 / (2·0.3025)) = exp(−8.15669) = 2.8681e−4 →
 *        arms_down_l = 2.8681e−4 / (1 + 2.8681e−4) = 2.8673e−4;
 *     b) LeftArm rotated −90° about Z (+X turns to −Y): both segments (0,−1,0) → the down sample →
 *        1 / (1 + 2.8681e−4) = 0.99971327; the leg group's "sit" is unchanged by the arm (still [5a]);
 *     c) b) with Spine2 leaned 30° about X: the frame's rotation is taken out → the same 0.99971327.
 *
 * THE SHARED VECTORS shared/test-vectors/pose_shapes.json — the same cases for this rule and its native port
 * (native/tests/PoseShapesVectorTests.cs), replayed here through the TypeScript. The labels [1]–[7] are the cases above in
 * closed form: with four quarter turns apart d² / 2σ² = 2·(π/2)² / (2·0.25) = π², so G = exp(−π²) = 5.1723186e−5; two at
 * σ 0.55: (π²/2) / 0.605 = π²/1.21, so A = exp(−π²/1.21) = 2.8681e−4. The rig is that of [5]/[7], but the hips' bind
 * rotation is 90° about Y (its world positions stay), so the frame's own bind rotation counts; a "turn" is about a model
 * axis through the joint. Beyond [1]–[7]:
 * [3b] two samples of one target (sit twice) half way: three equal Gaussians → 2/3.
 * [3c] σ 0.01 half way: d² = 2·(π/4)² = 1.2337, exp(−1.2337 / 2e−4) underflows to 0 for both samples → 0, not NaN.
 * [3d] every segment (0,1,0): d_rest² = 4π² → 8π²; d_sit² = 2·(π/2)² + 2π² = 2.5π² → 5π² → 1 / (1 + exp(−3π²)).
 * [5c] adds a root that is moved and scaled 0.9: neither changes a unit direction.
 * [5e] thighs −45°, shins +45°: features (0,−√½,√½) twice, down twice → 0.5 (= [3]).
 * [8] a payload with a third sample kneel (shins (0,0,−1)), whose target the mesh does not carry: it is dropped but keeps
 *     its share. Bind pose: rest 1, sit G, kneel G → sit = G / (1 + 2G). Sitting: sit 1, rest G, kneel four quarter
 *     turns → G² → 1 / (1 + G + G²). The mesh's own target "other", in no payload, stays 0.
 * [9] arm_r names joints the rig lacks: the group is left out, arms_down_r stays 0; a payload of that group alone binds
 *     nothing.
 * [10] The fixture native/fixtures/poseshapes/figure.glb (native/tools/pose_shapes_glb.py) through three's GLTFLoader,
 *     deformed as three draws it (morphs, then the skin): in the pose of [5c] without the root every skirt vertex p
 *     (rigid on the hips) stands at h + R_x(30°)·(p + w·(0, 0, 0.2·(1 − p_y)) − h), h = (0,1,0), w = 1 / (1 + G + G²).
 *     `--check poseshapes` (native/Check/PoseShapeCheck.cs P4) asserts the same formula on Godot's import.
 * [11] Two garments on one rig, left arm down: A has legs and arm_l, B legs and an arm_l whose hand joint does not exist.
 *     A's arms_down_l is 1 / (1 + A); B's group is left out, so B's arms_down_l is 0, whatever A has.
 * [12] The fixture's skirt under the cloth motion, sitting: the solver holds the drape (≤ 1 mm), and that is what is
 *     drawn: no morph on top (it would put the hem 0.1 m off). Switched off, every vertex stands at
 *     p + w·(0, 0, 0.2·(1 − p_y)) at once, without another update of the pose shapes; w = 1 / (1 + G + G²).
 */
import assert from 'node:assert/strict'
import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises'
import { join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { loadVectors, runVectors } from '../shared/test-vectors/vectors.mjs'

const ROOT = resolve(fileURLToPath(new URL('.', import.meta.url)), '..')

async function loadSR() {
  const dir = await mkdtemp(join(ROOT, 'scripts/.smoke-pose-shapes-'))
  try {
    const esbuild = await import(join(ROOT, 'node_modules/esbuild/lib/main.js'))
    const built = await esbuild.build({
      stdin: { contents: "export * from './packages/scene-render/src/index';", resolveDir: ROOT, loader: 'ts' },
      bundle: true, platform: 'node', format: 'esm', write: false,
      outfile: join(dir, 'sr.mjs'), external: ['three', 'three/*'], logLevel: 'error',
    })
    const file = join(dir, 'sr.mjs')
    await writeFile(file, built.outputFiles[0].text, 'utf8')
    return await import(`file://${file}`)
  } finally {
    await rm(dir, { recursive: true, force: true })
  }
}

const SR = await loadSR()
const THREE = await import(join(ROOT, 'node_modules/three/build/three.module.js'))
const near = (a, b, eps, msg) => assert.ok(Math.abs(a - b) <= eps, `${msg}: ${a} vs ${b}`)

const down = [0, -1, 0]
const samples = [
  { pose: 'rest', target: null, dirs: [down, down, down, down] },
  { pose: 'sit', target: 'sit', dirs: [[0, 0, 1], [0, 0, 1], down, down] },
]
const SIT_AT_REST = 5.1723e-5 / (1 + 5.1723e-5)
const SIT_AT_SIT = 1 / (1 + 5.1723e-5)
near(SR.poseShapeInfluences([down, down, down, down], samples, 0.5).sit, SIT_AT_REST, 1e-8, '[1] rest')
near(SR.poseShapeInfluences([[0, 0, 1], [0, 0, 1], down, down], samples, 0.5).sit, SIT_AT_SIT, 1e-8, '[2] sit')
const h = Math.SQRT1_2
near(SR.poseShapeInfluences([[0, -h, h], [0, -h, h], down, down], samples, 0.5).sit, 0.5, 1e-12, '[3] half')

const legs = {
  name: 'legs', frame: 'Hips', sigma: 0.5, targets: ['sit'], samples,
  segments: [['LeftUpLeg', 'LeftLeg'], ['RightUpLeg', 'RightLeg'], ['LeftLeg', 'LeftFoot'], ['RightLeg', 'RightFoot']],
}
const armL = {
  name: 'arm_l', frame: 'Spine2', sigma: 0.55, targets: ['arms_down_l'],
  segments: [['LeftArm', 'LeftForeArm'], ['LeftForeArm', 'LeftHand']],
  samples: [{ pose: 'rest', target: null, dirs: [[1, 0, 0], [1, 0, 0]] },
    { pose: 'arms_down', target: 'arms_down_l', dirs: [down, down] }],
}
let payload = { version: 2, targets: ['sit'], groups: [legs] }
assert.equal(SR.validPoseShapes(payload), true)                                                  // [4]
assert.equal(SR.validPoseShapes({ ...payload, groups: [{ ...legs, samples: [{ pose: 'x', target: null, dirs: [down, down, down] }] }] }), false)
assert.equal(SR.validPoseShapes({ ...payload, groups: [{ ...legs, sigma: 0 }] }), false)
assert.equal(SR.validPoseShapes({ version: 1, ...legs }), false)

function rig(withShapes, withArm = false) {                                                                       // [5]
  const root = new THREE.Group()
  const inst = new THREE.Group()
  root.add(inst)
  const bone = (name, x, y, z, parent) => {
    const b = new THREE.Bone(); b.name = name; b.position.set(x, y, z); (parent ?? inst).add(b); return b
  }
  const hips = bone('mixamorigHips', 0, 1, 0)
  const bones = [hips]
  for (const [side, x] of [['Left', 0.1], ['Right', -0.1]]) {
    const up = bone(`mixamorig${side}UpLeg`, x, -0.05, 0, hips)
    const leg = bone(`mixamorig${side}Leg`, 0, -0.45, 0, up)
    const foot = bone(`mixamorig${side}Foot`, 0, -0.45, 0, leg)
    bones.push(up, leg, foot)
  }
  if (withArm) {
    const spine = bone('mixamorigSpine2', 0, 0.3, 0, hips)
    const armB = bone('mixamorigLeftArm', 0.15, 0.1, 0, spine)
    const fore = bone('mixamorigLeftForeArm', 0.25, 0, 0, armB)
    const hand = bone('mixamorigLeftHand', 0.25, 0, 0, fore)
    bones.push(spine, armB, fore, hand)
  }
  inst.updateMatrixWorld(true)
  const geo = new THREE.BufferGeometry()
  geo.setAttribute('position', new THREE.Float32BufferAttribute([0, 1, 0, 0.1, 0.9, 0, -0.1, 0.9, 0], 3))
  geo.setAttribute('skinIndex', new THREE.Uint16BufferAttribute([0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], 4))
  geo.setAttribute('skinWeight', new THREE.Float32BufferAttribute([1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0], 4))
  const target = () => new THREE.Float32BufferAttribute([0, 0, 0, 0, 0, 0.1, 0, 0, 0.1], 3)
  geo.morphAttributes.position = withArm ? [target(), target()] : [target()]
  const mesh = new THREE.SkinnedMesh(geo, new THREE.MeshBasicMaterial())
  mesh.updateMorphTargets()
  mesh.morphTargetDictionary = withArm ? { sit: 0, arms_down_l: 1 } : { sit: 0 }
  if (withShapes) mesh.userData.garment = { kind: 'clothing', pose_shapes: payload }
  inst.add(mesh)
  mesh.bind(new THREE.Skeleton(bones))
  return { root, inst, mesh, byName: n => bones.find(b => b.name === `mixamorig${n}`) }
}
const r = rig(true)
const ps = SR.bindPoseShapes(THREE, r.inst)
assert.ok(ps, '[5] bound')
ps.update()
near(ps.last.influences.sit, SIT_AT_REST, 1e-6, '[5a] bind pose')
for (const s of ['Left', 'Right']) {
  r.byName(`${s}UpLeg`).rotateX(-Math.PI / 2)
  r.byName(`${s}Leg`).rotateX(Math.PI / 2)
}
ps.update()
near(ps.last.influences.sit, SIT_AT_SIT, 1e-6, '[5b] sit')
r.byName('Hips').rotateX(Math.PI / 6)
r.root.rotateY(Math.PI / 2)
ps.update()
near(ps.last.influences.sit, SIT_AT_SIT, 1e-6, '[5c] hips leaned, root turned')
near(r.mesh.morphTargetInfluences[0], SIT_AT_SIT, 1e-6, '[5d] written')
assert.equal(SR.bindPoseShapes(THREE, rig(false).inst), null)                                    // [6]
payload = { version: 2, targets: ['sit', 'arms_down_l'], groups: [legs, armL] }                   // [7]
const ra = rig(true, true)
const pa = SR.bindPoseShapes(THREE, ra.inst)
assert.ok(pa, '[7] bound')
pa.update()
const G = Math.exp(-2 * (Math.PI / 2) ** 2 / (2 * 0.55 * 0.55))
near(G, 2.8681e-4, 1e-8, '[7] hand-derived g')
near(pa.last.influences.arms_down_l, G / (1 + G), 1e-6, '[7a] bind pose')
ra.byName('LeftArm').rotateZ(-Math.PI / 2)
pa.update()
near(pa.last.influences.arms_down_l, 1 / (1 + G), 1e-6, '[7b] arm down')
near(pa.last.influences.sit, SIT_AT_REST, 1e-6, '[7b] legs untouched')
ra.byName('Spine2').rotateX(Math.PI / 6)
pa.update()
near(pa.last.influences.arms_down_l, 1 / (1 + G), 1e-6, '[7c] spine leaned')
near(ra.mesh.morphTargetInfluences[1], 1 / (1 + G), 1e-6, '[7c] written')

// ---- the shared vectors ----
const rad = deg => deg * Math.PI / 180
const turnQ = t => t ? new THREE.Quaternion().setFromAxisAngle(new THREE.Vector3(...t[0]), rad(t[1])) : new THREE.Quaternion()
function vectorRig(spec, payloadIn, morphs) {
  const root = new THREE.Group(), inst = new THREE.Group()
  root.add(inst)
  const bind = spec.map(b => new THREE.Matrix4().compose(new THREE.Vector3(...b.at), turnQ(b.turn), new THREE.Vector3(1, 1, 1)))
  const bones = spec.map((b, i) => {
    const o = new THREE.Bone(); o.name = b.name
    const local = b.parent === null ? bind[i].clone() : bind[b.parent].clone().invert().multiply(bind[i])
    local.decompose(o.position, o.quaternion, o.scale)
    return o
  })
  spec.forEach((b, i) => (b.parent === null ? inst : bones[b.parent]).add(bones[i]))
  inst.updateMatrixWorld(true)
  const geo = new THREE.BufferGeometry()
  geo.setAttribute('position', new THREE.Float32BufferAttribute([0, 1, 0], 3))
  geo.setAttribute('skinIndex', new THREE.Uint16BufferAttribute([0, 0, 0, 0], 4))
  geo.setAttribute('skinWeight', new THREE.Float32BufferAttribute([1, 0, 0, 0], 4))
  geo.morphAttributes.position = morphs.map(() => new THREE.Float32BufferAttribute([0, 0, 0.1], 3))
  const mesh = new THREE.SkinnedMesh(geo, new THREE.MeshBasicMaterial())
  mesh.updateMorphTargets()
  mesh.morphTargetDictionary = Object.fromEntries(morphs.map((m, i) => [m, i]))
  mesh.userData.garment = { kind: 'clothing', pose_shapes: payloadIn }
  inst.add(mesh)
  mesh.bind(new THREE.Skeleton(bones))
  return { root, inst, mesh, bones }
}
/** Turn a joint about a MODEL axis: local' = local · B⁻¹ · Q · B, B the joint's bind rotation in the model. */
function turnJoint(o, bindQ, axis, deg) {
  o.quaternion.multiply(bindQ.clone().invert()).multiply(turnQ([axis, deg])).multiply(bindQ)
}
const DISPATCH = {
  influences: (features, s, sigma) => SR.poseShapeInfluences(features, s, sigma),
  valid: p => SR.validPoseShapes(p),
  pose: (spec, payloadIn, morphs, pose) => {
    const v = vectorRig(spec, payloadIn, morphs)
    const bound = SR.bindPoseShapes(THREE, v.inst)
    if (!bound) return null
    for (const [name, axis, deg] of pose.turns) {
      const i = spec.findIndex(b => b.name === `mixamorig:${name}`)
      turnJoint(v.bones[i], turnQ(spec[i].turn), axis, deg)
    }
    if (pose.root) {
      v.root.position.set(...pose.root.at); v.root.quaternion.copy(turnQ(pose.root.turn)); v.root.scale.setScalar(pose.root.scale)
    }
    bound.update()
    return { features: bound.last.features, weights: Object.fromEntries(morphs.map((m, i) => [m, v.mesh.morphTargetInfluences[i]])) }
  },
}
const ran = runVectors(loadVectors('pose_shapes'), DISPATCH)
assert.equal(ran.failed, 0, 'shared vectors')

// ---- [10] the native fixture, deformed as three draws it ----
const { GLTFLoader } = await import(join(ROOT, 'node_modules/three/examples/jsm/loaders/GLTFLoader.js'))
const bytes = await readFile(join(ROOT, 'native/fixtures/poseshapes/figure.glb'))
const loadFixture = () => new GLTFLoader().parseAsync(bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.length), '')
const gltf = await loadFixture()
gltf.scene.updateMatrixWorld(true)
const fps = SR.bindPoseShapes(THREE, gltf.scene)
const joint = {}
gltf.scene.traverse(o => { if (o.isBone) joint[o.name.replace(/^mixamorig:?/, '')] = o })
for (const [name, deg] of [['Hips', 30], ['LeftUpLeg', -90], ['LeftLeg', 90], ['RightUpLeg', -90], ['RightLeg', 90]])
  turnJoint(joint[name], turnQ(name === 'Hips' ? [[0, 1, 0], 90] : null), [1, 0, 0], deg)
fps.update()
gltf.scene.updateMatrixWorld(true)
const skirt = gltf.scene.getObjectByName('garment_clothing_skirt')
skirt.skeleton.update()
const G5 = Math.exp(-(Math.PI ** 2)), w10 = 1 / (1 + G5 + G5 * G5)
const hip = new THREE.Vector3(0, 1, 0), lean = turnQ([[1, 0, 0], 30])
let worst = 0, moved = 0
for (let i = 0; i < skirt.geometry.attributes.position.count; i++) {
  const p = new THREE.Vector3().fromBufferAttribute(skirt.geometry.attributes.position, i)
  const plain = p.clone().sub(hip).applyQuaternion(lean).add(hip)
  const want = p.clone().add(new THREE.Vector3(0, 0, w10 * 0.2 * (1 - p.y))).sub(hip).applyQuaternion(lean).add(hip)
  const got = skirt.localToWorld(skirt.getVertexPosition(i, new THREE.Vector3()))
  worst = Math.max(worst, got.distanceTo(want)); moved = Math.max(moved, got.distanceTo(plain))
}
near(worst, 0, 1e-6, '[10] deformed skirt (m)')
near(moved, 0.1 * w10, 1e-6, '[10] the hem moves 0.1 m')
console.log(`smoke_pose_shapes: ${ran.passed} shared cases; [10] worst ${worst.toExponential(1)} m, hem ${moved.toFixed(4)} m`)

// ---- [11] a left-out group takes nothing from another garment ----
{
  const file = loadVectors('pose_shapes').fixtures
  const v = vectorRig(file.RIG, file.BOTH, ['sit', 'arms_down_l'])
  const other = structuredClone(file.BOTH)
  other.groups[1].segments[1][1] = 'NoSuchHand'
  const b = v.mesh.clone()
  b.morphTargetInfluences = [0, 0]
  b.userData = { garment: { kind: 'clothing', pose_shapes: other } }
  v.inst.add(b)
  const bound = SR.bindPoseShapes(THREE, v.inst)
  turnJoint(v.bones[8], turnQ(file.RIG[8].turn), [0, 0, 1], -90)
  bound.update()
  const A11 = Math.exp(-(Math.PI ** 2) / 1.21)
  near(v.mesh.morphTargetInfluences[1], 1 / (1 + A11), 1e-9, '[11] garment A')
  near(b.morphTargetInfluences[1], 0, 0, '[11] garment B')
  near(b.morphTargetInfluences[0], v.mesh.morphTargetInfluences[0], 0, '[11] the legs of both')
}

// ---- [12] the cloth motion and the pose shapes ----
{
  const { scene } = await loadFixture()
  scene.updateMatrixWorld(true)
  const shapes = SR.bindPoseShapes(THREE, scene), cloth = SR.bindClothMotion(THREE, scene)
  const j = {}
  scene.traverse(o => { if (o.isBone) j[o.name.replace(/^mixamorig:?/, '')] = o })
  for (const [name, deg] of [['LeftUpLeg', -90], ['LeftLeg', 90], ['RightUpLeg', -90], ['RightLeg', 90]]) turnJoint(j[name], turnQ(null), [1, 0, 0], deg)
  const mesh = scene.getObjectByName('garment_clothing_skirt'), rest = mesh.geometry.attributes.position
  const off = shape => {
    let far = 0
    for (let i = 0; i < rest.count; i++) {
      const p = new THREE.Vector3().fromBufferAttribute(rest, i)
      far = Math.max(far, mesh.localToWorld(mesh.getVertexPosition(i, new THREE.Vector3())).distanceTo(p.clone().setZ(p.z + shape * 0.2 * (1 - p.y))))
    }
    return far
  }
  for (let i = 0; i < 30; i++) { shapes.update(); scene.updateMatrixWorld(true); mesh.skeleton.update(); cloth.update(1 / 60, { on: true }) }
  assert.ok(cloth.simulating, '[12] simulating')
  near(off(0), 0, 1e-3, '[12] simulated: drawn on the drape (m)')
  cloth.update(1 / 60, { on: false })
  assert.ok(!cloth.simulating, '[12] off')
  near(off(w10), 0, 1e-6, '[12] switched off: the shape is back at once (m)')
}
console.log('smoke_pose_shapes: ALL OK')
