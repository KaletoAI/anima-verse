/**
 * THE CLOTH MOTION ON A THREE FIGURE — the three half of `clothMotion.ts` (the native twin is
 * `native/Figures/ClothMotionModifier.cs`). Every skinned piece whose node carries `extras.garment.cloth`
 * (docs/schnittstellen-3d.md § A3a; GLTFLoader puts node extras into `userData`) moves as cloth against the figure's
 * real skin: the drawn body and the body hidden under the clothing (`body_under`, an undrawn mesh of the GLB that
 * `bodyUnderLoaderPlugin` registers at load, shown while the cloth moves).
 *
 * The simulated vertices go back into BIND space, into the piece's own geometry copy: the mesh keeps its skeleton,
 * its material and every shader patch (the garment push, the pose shapes' morphs are not used by such a piece).
 * Ownership (the disposal ledger of the 3D clients): the binding creates the geometry copies and the hidden body's
 * mesh object and frees exactly those — the hidden body's geometry belongs to the loaded template.
 *
 * `three` is a parameter, never an import (package rule).
 */
import type { BufferAttribute, BufferGeometry, Material, Matrix4, Object3D, SkinnedMesh } from 'three'
import { ClothBody, ClothMotion, ClothSkin, clothFabricOf, clothPartOf } from './clothMotion'
import type { ClothFabric } from './clothMotion'
import { inGarment } from './figure'

type Three = typeof import('three')

/** How far round each cloth point the skin is read as the collision surface (metres). */
const BODY_REACH_M = 0.12
/** A root that moved further than this, or turned more than `JUMP_TURN` (radians), in one frame jumped. */
const JUMP_M = 1.5
const JUMP_TURN = 1.0

/** The body geometries' hidden faces (`body_under`), by the drawn body geometry they share their vertices with. */
const UNDER = new WeakMap<BufferGeometry, BufferGeometry[]>()

/** The `body_under` geometries registered for a body geometry (none = []). */
export function bodyUnderOf(geometry: BufferGeometry): readonly BufferGeometry[] {
  return UNDER.get(geometry) ?? []
}

interface ParserLike {
  json: { meshes?: { name?: string; extras?: Record<string, unknown> }[] }
  getDependency(type: 'mesh', index: number): Promise<Object3D>
}

/**
 * A GLTFLoader plugin (`loader.register(parser => bodyUnderLoaderPlugin(parser))`): after the scene is built, the
 * GLB's `body_under` mesh — no node uses it, so three never builds it — is loaded and each of its geometries
 * registered with the drawn body geometry whose vertices it shares (the same position attribute). Adds nothing to
 * the scene, so mesh counts and orders stay as the server counts them.
 */
export function bodyUnderLoaderPlugin(parser: ParserLike) {
  return {
    name: 'anima_body_under',
    async afterRoot(result: { scene: Object3D }): Promise<void> {
      const meshes = parser.json.meshes ?? []
      const index = meshes.findIndex(m => m.name === 'body_under' || m.extras?.body_under === true)
      if (index < 0) return
      const loaded = await parser.getDependency('mesh', index)
      const under: BufferGeometry[] = []
      loaded.traverse((o) => { const g = (o as { geometry?: BufferGeometry }).geometry; if (g) under.push(g) })
      const bodies: BufferGeometry[] = []
      result.scene.traverse((o) => {
        const m = o as SkinnedMesh
        if (m.isSkinnedMesh && !inGarment(m)) bodies.push(m.geometry)
      })
      for (const g of under) {
        const pos = g.getAttribute('position') as BufferAttribute | undefined
        const body = bodies.find(b => {
          const bp = b.getAttribute('position') as BufferAttribute | undefined
          return !!bp && !!pos && (bp === pos || bp.array === pos.array)
        })
        if (!body) continue
        UNDER.set(body, [...(UNDER.get(body) ?? []), g])
      }
    },
  }
}

export interface ClothBinding {
  /** The simulated pieces: name, fabric, particles, held particles (empty until built). */
  readonly pieces: { name: string; fabric: string; particles: number; held: number }[]
  /** Whether the pieces wear their simulated copies now. */
  readonly simulating: boolean
  /** The piece meshes (an owner keeps them out of its own garment push while they simulate). */
  readonly meshes: readonly SkinnedMesh[]
  /** After the pose is final (and the matrices are up to date): one step. `on` false = the template pieces. */
  update(dt: number, opts?: { on?: boolean; frozen?: boolean }): void
  /** The next step starts every piece from its drape. */
  reset(): void
  dispose(): void
}

interface Piece {
  mesh: SkinnedMesh
  template: BufferGeometry
  fabric: ClothFabric
  copy: BufferGeometry | null
  motion: ClothMotion | null
  toCommon: Matrix4
  fromCommon: Matrix4
}

/** One skinned mesh's skin matrices, 12 numbers per bone of its skeleton, row major: world axes about `origin`,
 *  taking the mesh's COMMON bind space (its geometry through `bindMatrix`) to the world. */
function skinMatrices(three: Three, mesh: SkinnedMesh, origin: { x: number; y: number; z: number }, scratch: Matrix4,
  into: Float64Array, at: number): void {
  const bones = mesh.skeleton.bones, inverses = mesh.skeleton.boneInverses
  for (let b = 0; b < bones.length; b++) {
    scratch.copy(mesh.matrixWorld).multiply(mesh.bindMatrixInverse).multiply(bones[b].matrixWorld).multiply(inverses[b])
    const e = scratch.elements, o = at + b * 12
    into[o] = e[0]; into[o + 1] = e[4]; into[o + 2] = e[8]; into[o + 3] = e[12] - origin.x
    into[o + 4] = e[1]; into[o + 5] = e[5]; into[o + 6] = e[9]; into[o + 7] = e[13] - origin.y
    into[o + 8] = e[2]; into[o + 9] = e[6]; into[o + 10] = e[10]; into[o + 11] = e[14] - origin.z
  }
  void three
}

/** A geometry's skinned arrays in the common bind space (`toCommon` = the mesh's bind matrix), bones offset by `base`. */
function skinnedArrays(three: Three, g: BufferGeometry, toCommon: Matrix4, base: number) {
  const pos = g.getAttribute('position') as BufferAttribute
  const nrm = g.getAttribute('normal') as BufferAttribute | undefined
  const si = g.getAttribute('skinIndex') as BufferAttribute | undefined
  const sw = g.getAttribute('skinWeight') as BufferAttribute | undefined
  if (!pos || !nrm || !si || !sw) return null
  const n = pos.count
  const rest = new Float64Array(n * 3), normals = new Float64Array(n * 3)
  const bones = new Int32Array(n * 4), weights = new Float64Array(n * 4)
  const v = new three.Vector3()
  const normalMat = new three.Matrix3().getNormalMatrix(toCommon)
  for (let i = 0; i < n; i++) {
    v.fromBufferAttribute(pos, i).applyMatrix4(toCommon)
    rest[3 * i] = v.x; rest[3 * i + 1] = v.y; rest[3 * i + 2] = v.z
    v.fromBufferAttribute(nrm, i).applyMatrix3(normalMat).normalize()
    normals[3 * i] = v.x; normals[3 * i + 1] = v.y; normals[3 * i + 2] = v.z
    for (let k = 0; k < 4; k++) { bones[4 * i + k] = si.getComponent(i, k) + base; weights[4 * i + k] = sw.getComponent(i, k) }
  }
  return { rest, normals, bones, weights, n }
}

/** The piece's own geometry: the template's, with its own plain float position and normal (the solver writes them). */
function ownCopy(three: Three, template: BufferGeometry): BufferGeometry {
  const copy = template.clone()
  // No morphs: the solver's result is the whole shape. The mesh keeps its influences (the pose shapes go on writing
  // them), so they act again the moment the template is back.
  copy.morphAttributes = {}
  for (const name of ['position', 'normal'] as const) {
    const src = template.getAttribute(name)
    const out = new Float32Array(src.count * 3)
    for (let i = 0; i < src.count; i++) { out[3 * i] = src.getX(i); out[3 * i + 1] = src.getY(i); out[3 * i + 2] = src.getZ(i) }
    const attr = new three.BufferAttribute(out, 3)
    attr.setUsage(three.DynamicDrawUsage)
    copy.setAttribute(name, attr)
  }
  return copy
}

/** The binding of every cloth piece of `instance` (null: no piece with `extras.garment.cloth`, or no skinned body).
 *  `root` = the figure's root (its world position and turn are the frame the cloth swings in; default the instance). */
export function bindClothMotion(three: Three, instance: Object3D, opts: { root?: Object3D } = {}): ClothBinding | null {
  const root = opts.root ?? instance
  const pieces: Piece[] = []
  const bodies: SkinnedMesh[] = []
  instance.traverse((o) => {
    const m = o as SkinnedMesh
    if (!m.isSkinnedMesh || !m.geometry?.index) return
    if (!inGarment(m)) { bodies.push(m); return }
    let fabric: ClothFabric | null = null
    for (let n: Object3D | null = m; n && !fabric; n = n === instance ? null : n.parent)
      fabric = clothFabricOf((n.userData as { garment?: { cloth?: unknown } } | undefined)?.garment?.cloth)
    if (!fabric) return
    pieces.push({ mesh: m, template: m.geometry, fabric, copy: null, motion: null,
      toCommon: m.bindMatrix.clone(), fromCommon: m.bindMatrix.clone().invert() })
  })
  if (pieces.length === 0 || bodies.length === 0) return null

  let body: ClothBody | null = null
  let built = false
  let failed = false
  let shown = false
  let placed = false
  const unders: SkinnedMesh[] = []
  const origin = new three.Vector3(), lastOrigin = new three.Vector3()
  let lastYaw = 0
  const scratch = new three.Matrix4()
  // per body mesh its bone range in the body's matrices
  const bodyBase: number[] = []
  let bodyBones = 0
  for (const b of bodies) { bodyBase.push(bodyBones); bodyBones += b.skeleton.bones.length }
  const bodyMats = new Float64Array(bodyBones * 12)

  function build(): void {
    built = true
    const parts: NonNullable<ReturnType<typeof skinnedArrays>>[] = []
    bodies.forEach((b, i) => {
      for (const g of [b.geometry, ...bodyUnderOf(b.geometry)]) {
        const a = skinnedArrays(three, g, b.bindMatrix, bodyBase[i])
        if (a) parts.push(a)
      }
    })
    const total = parts.reduce((s, a) => s + a.n, 0)
    const rest = new Float64Array(total * 3), normals = new Float64Array(total * 3)
    const bones = new Int32Array(total * 4), weights = new Float64Array(total * 4)
    let at = 0
    for (const a of parts) {
      rest.set(a.rest, at * 3); normals.set(a.normals, at * 3); bones.set(a.bones, at * 4); weights.set(a.weights, at * 4)
      at += a.n
    }
    const cloth: ArrayLike<number>[] = []
    const arrays = pieces.map(p => skinnedArrays(three, p.template, p.toCommon, 0))
    for (const a of arrays) if (a) cloth.push(a.rest)
    const all = new Float64Array(cloth.reduce((s, c) => s + c.length, 0))
    let off = 0
    for (const c of cloth) { all.set(c as Float64Array, off); off += c.length }
    body = ClothBody.build(rest, normals, bones, weights, all, BODY_REACH_M)
    if (!body) { failed = true; return }
    pieces.forEach((p, i) => {
      const a = arrays[i]
      if (!a) return
      const skin = new ClothSkin(a.rest, a.normals, a.bones, a.weights, true)
      const names = p.mesh.skeleton.bones.map(b => b.name)
      const part = Array.from({ length: skin.count }, (_, v) => clothPartOf(names[skin.dominant(v)] ?? ''))
      p.motion = new ClothMotion(p.fabric, skin, p.template.index!.array as ArrayLike<number>, part, body!)
    })
    // layers: wherever one piece lies over another, the lower keeps under it
    for (const a of pieces) for (const b of pieces) if (a !== b && a.motion && b.motion) a.motion.wornUnder(b.motion)
  }

  function show(on: boolean): void {
    if (on === shown) return
    shown = on
    for (const p of pieces) {
      if (on && p.motion) {
        p.copy ??= ownCopy(three, p.template)
        p.mesh.geometry = p.copy
      } else {
        p.mesh.geometry = p.template
        p.copy?.dispose()
        p.copy = null
      }
    }
    if (on && unders.length === 0) {
      for (const b of bodies) for (const g of bodyUnderOf(b.geometry)) {
        const u = new three.SkinnedMesh(g, b.material as Material)
        u.name = 'body_under'
        u.userData.clothUnder = true
        u.position.copy(b.position); u.quaternion.copy(b.quaternion); u.scale.copy(b.scale)
        u.frustumCulled = false
        u.bindMode = b.bindMode
        u.bind(b.skeleton, b.bindMatrix)
        b.parent?.add(u)
        unders.push(u)
      }
    }
    for (const u of unders) u.visible = on
    placed = false
  }

  const binding: ClothBinding = {
    get pieces() {
      return pieces.filter(p => p.motion).map(p => ({ name: p.mesh.name, fabric: p.fabric.fabric, particles: p.motion!.particles,
        held: p.motion!.heldCount }))
    },
    get simulating() { return shown },
    meshes: pieces.map(p => p.mesh),
    update(dt, o = {}) {
      if (o.on === false || failed) { show(false); return }
      if (!built) build()
      if (!body) { show(false); return }
      show(true)
      if (o.frozen || !(dt > 0)) return
      // the hidden body wears what the body wears now (a viewer may swap the body's material)
      unders.forEach((u, i) => { const b = bodies.find(x => bodyUnderOf(x.geometry).includes(u.geometry)) ?? bodies[i]; u.material = b.material })
      root.updateWorldMatrix(true, false)
      origin.setFromMatrixPosition(root.matrixWorld)
      const e = root.matrixWorld.elements
      const yaw = Math.atan2(e[8], e[10])
      let shift = [origin.x - lastOrigin.x, origin.y - lastOrigin.y, origin.z - lastOrigin.z]
      let turn = yaw - lastYaw
      turn -= 2 * Math.PI * Math.round(turn / (2 * Math.PI))
      let fresh = !placed || Math.hypot(shift[0], shift[1], shift[2]) > JUMP_M || Math.abs(turn) > JUMP_TURN || dt > 0.25
      if (fresh) { shift = [0, 0, 0]; turn = 0 }
      lastOrigin.copy(origin)
      lastYaw = yaw
      bodies.forEach((b, i) => skinMatrices(three, b, origin, scratch, bodyMats, bodyBase[i] * 12))
      body.pose(bodyMats, shift, fresh)
      const v = new three.Vector3()
      const normalMat = new three.Matrix3()
      for (const p of pieces) {
        if (!p.motion || !p.copy) continue
        const mats = new Float64Array(p.mesh.skeleton.bones.length * 12)
        skinMatrices(three, p.mesh, origin, scratch, mats, 0)
        if (fresh) p.motion.reset()
        p.motion.step(mats, shift, turn, dt)
        const pos = p.copy.getAttribute('position') as BufferAttribute
        const nrm = p.copy.getAttribute('normal') as BufferAttribute
        const n = pos.count
        const outP = new Float64Array(n * 3), outN = new Float64Array(n * 3)
        p.motion.toBind(outP, outN)
        normalMat.getNormalMatrix(p.fromCommon)
        for (let i = 0; i < n; i++) {
          v.set(outP[3 * i], outP[3 * i + 1], outP[3 * i + 2]).applyMatrix4(p.fromCommon)
          pos.setXYZ(i, v.x, v.y, v.z)
          v.set(outN[3 * i], outN[3 * i + 1], outN[3 * i + 2]).applyMatrix3(normalMat).normalize()
          nrm.setXYZ(i, v.x, v.y, v.z)
        }
        pos.needsUpdate = true
        nrm.needsUpdate = true
      }
      placed = true
      fresh = false
    },
    reset() { placed = false },
    dispose() {
      show(false)
      for (const u of unders) u.removeFromParent()
      unders.length = 0
    },
  }
  return binding
}
