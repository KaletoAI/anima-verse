/**
 * THE CLOTH MOTION of worn pieces (docs/schnittstellen-3d.md § A3a `garment.cloth`) — the port of the native client's
 * `native/Core/Figures/ClothMotion.cs` for the Game-Admin preview. Rule for rule the same solver: extended
 * position-based dynamics with small substeps; the draped, skinned piece is the rest shape and the place it belongs
 * to; gravity relative to the drape (the drape already carries the weight it was draped under); the figure's own
 * movement, the body's one-sided push with friction and a weak settle spring do the rest. Positions are world axes
 * relative to a moving origin (the figure's root). The drift guard between the two is
 * `shared/test-vectors/cloth_motion.json` (derivations: `native/tests/Derivations/cloth_motion.md`; smoke
 * `scripts/smoke_cloth_motion.mjs`). Pure TypeScript, no three — `clothBinding.ts` is the three half.
 *
 * Arrays are flat (x, y, z per point); matrices 12 numbers per bind, row major (3×4).
 */

/** What a piece's cloth is made of (the server decides, `app/core/cloth_fabrics.py`). `reach` = how far (m) a particle
 *  may move from its draped place at the piece's opening (the neckline): real cloth hangs from the shoulders and hardly
 *  stretches, so it swings and slips within this and never balloons off the body; `bodyReach` / `sleeveReach` = the
 *  same away from the opening on the trunk and legs / the arms (the fabric's reach times the fit, 0 = tight);
 *  `openingBand` = over how much cloth (m) the reach falls from `reach` at the opening's edge to those (0 = none);
 *  `seam` = how stiff the edges are, as if a seam ran along them (0 = the cloth's own bend .. 1 = fully stiff): a bend
 *  whose two particles both lie within `ClothMotion.SEAM_BAND_M` of a border bends with `bend + (1 - bend) seam`,
 *  and such a particle settles `SEAM_SETTLE ^ seam` times as strongly. */
export interface ClothFabric {
  fabric: string; bend: number; friction: number; drag: number; settle: number; reach: number
  bodyReach: number; sleeveReach: number; openingBand: number; seam: number
}

/** The block of `extras.garment.cloth`; null when a number is missing or out of range (the piece stays skinned). */
export function clothFabricOf(block: unknown): ClothFabric | null {
  if (!block || typeof block !== 'object') return null
  const b = block as Record<string, unknown>
  const num = (v: unknown, lo: number, hi: number) => typeof v === 'number' && Number.isFinite(v) && v >= lo && v <= hi
  if (!num(b.bend, 0, 1) || !num(b.friction, 0, 2) || !num(b.drag, 0, 50) || !num(b.settle, 0, 5000)
    || !num(b.reach, 0.001, 0.5) || !num(b.body_reach, 0, 0.5) || !num(b.sleeve_reach, 0, 0.5)
    || !num(b.opening_band, 0, 0.5) || !num(b.seam, 0, 1)) return null
  return { fabric: typeof b.fabric === 'string' ? b.fabric : '', bend: b.bend as number, friction: b.friction as number,
    drag: b.drag as number, settle: b.settle as number, reach: b.reach as number, bodyReach: b.body_reach as number,
    sleeveReach: b.sleeve_reach as number, openingBand: b.opening_band as number, seam: b.seam as number }
}

/** Which part of the figure a garment vertex belongs to: cloth of two parts never shares a particle. */
export const ClothPart = { Trunk: 0, Neck: 1, LeftArm: 2, RightArm: 3, LeftLeg: 4, RightLeg: 5 } as const
export type ClothPartId = typeof ClothPart[keyof typeof ClothPart]

/** The part a bone (Mixamo name, any prefix) carries: neck and head; arm, forearm and hand per side; upper leg, leg,
 *  foot and toe per side; everything else (hips, spine, shoulders) the trunk. */
export function clothPartOf(bone: string): ClothPartId {
  const colon = bone.lastIndexOf(':')
  const n = (colon >= 0 ? bone.slice(colon + 1) : bone).split('mixamorig').join('')
  const left = n.startsWith('Left'), right = n.startsWith('Right')
  if (n === 'Neck' || n === 'Head') return ClothPart.Neck
  if ((left || right) && (n.includes('Arm') || n.includes('Hand'))) return left ? ClothPart.LeftArm : ClothPart.RightArm
  if ((left || right) && (n.includes('Leg') || n.includes('Foot') || n.includes('Toe'))) return left ? ClothPart.LeftLeg : ClothPart.RightLeg
  return ClothPart.Trunk
}

const f32 = Math.fround

/** C#'s `(int)MathF.Floor(p / s)` on floats: the f32 quotient, so a cell boundary falls where the client's does. */
function cellOf(p: number, s: number): number {
  return Math.floor(f32(f32(p) / f32(s)))
}

/** C#'s `MathF.Round` (to even) of the f32 product. */
function roundEven(v: number): number {
  const r = Math.round(v)
  return Math.abs(v % 1) === 0.5 ? 2 * Math.round(v / 2) : r
}

function key3(a: number, b: number, c: number): string { return `${a},${b},${c}` }

/** A linear-blend-skinned point set: `pose(mats)` poses the points. */
export class ClothSkin {
  readonly count: number
  readonly slots: number
  readonly rest: Float64Array
  readonly restNormal: Float64Array
  readonly point: Float64Array
  readonly normal: Float64Array
  /** The blended matrix of every point as of the last `pose` (only with `keepMatrices`). */
  readonly blend: Float64Array
  private readonly bones: Int32Array
  private readonly weights: Float64Array

  constructor(rest: ArrayLike<number>, normals: ArrayLike<number>, bones: ArrayLike<number>, weights: ArrayLike<number>,
    keepMatrices: boolean) {
    this.count = rest.length / 3
    this.slots = this.count === 0 ? 0 : bones.length / this.count
    this.rest = Float64Array.from(rest)
    this.restNormal = Float64Array.from(normals)
    this.bones = Int32Array.from(bones)
    this.weights = Float64Array.from(weights)
    this.point = Float64Array.from(rest)
    this.normal = Float64Array.from(normals)
    this.blend = new Float64Array(keepMatrices ? this.count * 12 : 0)
  }

  /** The bind with the largest weight of a point. */
  dominant(v: number): number {
    let best = 0
    for (let k = 1; k < this.slots; k++) if (this.weights[v * this.slots + k] > this.weights[v * this.slots + best]) best = k
    return this.bones[v * this.slots + best]
  }

  pose(mats: ArrayLike<number>): void {
    const m = new Float64Array(12)
    const { rest, restNormal, point, normal } = this
    for (let v = 0; v < this.count; v++) {
      m.fill(0)
      let sum = 0
      for (let k = 0; k < this.slots; k++) {
        const w = this.weights[v * this.slots + k]
        if (w <= 0) continue
        const at = this.bones[v * this.slots + k] * 12
        if (at < 0 || at >= mats.length) continue
        sum += w
        for (let i = 0; i < 12; i++) m[i] += w * mats[at + i]
      }
      if (sum > 1e-6 && Math.abs(sum - 1) > 1e-5) for (let i = 0; i < 12; i++) m[i] /= sum
      const rx = rest[3 * v], ry = rest[3 * v + 1], rz = rest[3 * v + 2]
      point[3 * v] = m[0] * rx + m[1] * ry + m[2] * rz + m[3]
      point[3 * v + 1] = m[4] * rx + m[5] * ry + m[6] * rz + m[7]
      point[3 * v + 2] = m[8] * rx + m[9] * ry + m[10] * rz + m[11]
      const nx = restNormal[3 * v], ny = restNormal[3 * v + 1], nz = restNormal[3 * v + 2]
      unitInto(normal, 3 * v, m[0] * nx + m[1] * ny + m[2] * nz, m[4] * nx + m[5] * ny + m[6] * nz, m[8] * nx + m[9] * ny + m[10] * nz)
      if (this.blend.length > 0) this.blend.set(m, v * 12)
    }
  }
}

/** The unit vector of (x, y, z) written at `out[at..]`; (0, 1, 0) for a null vector (C#'s `ClothSkin.Unit`). */
function unitInto(out: Float64Array, at: number, x: number, y: number, z: number): void {
  const l = x * x + y * y + z * z
  if (l > 1e-20) {
    const s = 1 / Math.sqrt(l)
    out[at] = x * s; out[at + 1] = y * s; out[at + 2] = z * s
  } else { out[at] = 0; out[at + 1] = 1; out[at + 2] = 0 }
}

interface Found { d: number; i: number }
const byDistance = (a: Found, b: Found) => a.d - b.d || a.i - b.i

/** Points in cubic cells, for the radius searches of the build. */
class PointGrid {
  private readonly cells = new Map<string, number[]>()
  constructor(private readonly points: Float64Array, private readonly s: number) {
    for (let i = 0; i < points.length / 3; i++) {
      const k = key3(cellOf(points[3 * i], s), cellOf(points[3 * i + 1], s), cellOf(points[3 * i + 2], s))
      const list = this.cells.get(k)
      if (list) list.push(i)
      else this.cells.set(k, [i])
    }
  }

  within(px: number, py: number, pz: number, r: number, found: Found[], skip = -1): void {
    found.length = 0
    const n = Math.ceil(r / this.s)
    const cx = cellOf(px, this.s), cy = cellOf(py, this.s), cz = cellOf(pz, this.s)
    for (let x = -n; x <= n; x++) for (let y = -n; y <= n; y++) for (let z = -n; z <= n; z++) {
      const list = this.cells.get(key3(cx + x, cy + y, cz + z))
      if (!list) continue
      for (const i of list) {
        if (i === skip) continue
        const dx = this.points[3 * i] - px, dy = this.points[3 * i + 1] - py, dz = this.points[3 * i + 2] - pz
        const d = dx * dx + dy * dy + dz * dz
        if (d <= r * r) found.push({ d, i })
      }
    }
  }
}

/**
 * The body as the cloth feels it: one skinned surface point per `SPACING` cell of the bind pose, with its neighbours —
 * a cloth particle walks over that graph to stay at its nearest point.
 */
export class ClothBody {
  static readonly SPACING = 0.009
  static readonly NEIGHBOURS = 8
  /** The posed points of the previous frame, relative to this frame's origin. */
  readonly before: Float64Array
  private posed = false

  private constructor(readonly skin: ClothSkin, readonly near: Int32Array) {
    this.before = new Float64Array(skin.count * 3)
  }

  get count(): number { return this.skin.count }

  /** The points of `rest` within `reach` of a cloth point, one per cell; null when too few. */
  static build(rest: ArrayLike<number>, normals: ArrayLike<number>, bones: ArrayLike<number>, weights: ArrayLike<number>,
    cloth: ArrayLike<number>, reach: number): ClothBody | null {
    const nRest = rest.length / 3
    if (nRest === 0 || cloth.length === 0) return null
    const near = new Set<string>()
    for (let c = 0; c < cloth.length / 3; c++) {
      const kx = cellOf(cloth[3 * c], reach), ky = cellOf(cloth[3 * c + 1], reach), kz = cellOf(cloth[3 * c + 2], reach)
      for (let x = -1; x <= 1; x++) for (let y = -1; y <= 1; y++) for (let z = -1; z <= 1; z++) near.add(key3(kx + x, ky + y, kz + z))
    }
    // Two walls of a thin part share a cell but not a side: the normal's octant is part of the key.
    const cells = new Map<string, number>()
    const S = ClothBody.SPACING
    for (let v = 0; v < nRest; v++) {
      const px = rest[3 * v], py = rest[3 * v + 1], pz = rest[3 * v + 2]
      if (!near.has(key3(cellOf(px, reach), cellOf(py, reach), cellOf(pz, reach)))) continue
      const side = (normals[3 * v] > 0 ? 1 : 0) | (normals[3 * v + 1] > 0 ? 2 : 0) | (normals[3 * v + 2] > 0 ? 4 : 0)
      const k = `${cellOf(px, S)},${cellOf(py, S)},${cellOf(pz, S)},${side}`
      if (!cells.has(k)) cells.set(k, v)
    }
    if (cells.size < ClothBody.NEIGHBOURS + 1) return null
    const pick = [...cells.values()].sort((a, b) => a - b)
    const slots = bones.length / nRest
    const pr = new Float64Array(pick.length * 3), pn = new Float64Array(pick.length * 3)
    const pb = new Int32Array(pick.length * slots), pw = new Float64Array(pick.length * slots)
    pick.forEach((v, i) => {
      for (let k = 0; k < 3; k++) { pr[3 * i + k] = rest[3 * v + k]; pn[3 * i + k] = normals[3 * v + k] }
      for (let k = 0; k < slots; k++) { pb[i * slots + k] = bones[v * slots + k]; pw[i * slots + k] = weights[v * slots + k] }
    })
    const skin = new ClothSkin(pr, pn, pb, pw, false)
    const grid = new PointGrid(skin.rest, S * 2)
    const N = ClothBody.NEIGHBOURS
    const graph = new Int32Array(skin.count * N)
    const found: Found[] = []
    const rn = skin.restNormal
    for (let v = 0; v < skin.count; v++) {
      grid.within(skin.rest[3 * v], skin.rest[3 * v + 1], skin.rest[3 * v + 2], S * 3, found, v)
      // A neighbour across a fold (the other wall, the other leg) looks the other way.
      const kept = found.filter(f => rn[3 * f.i] * rn[3 * v] + rn[3 * f.i + 1] * rn[3 * v + 1] + rn[3 * f.i + 2] * rn[3 * v + 2] >= 0)
      kept.sort(byDistance)
      for (let k = 0; k < N; k++) graph[v * N + k] = k < kept.length ? kept[k].i : v
    }
    return new ClothBody(skin, graph)
  }

  /** Pose for this frame; `shift` = how far the origin moved since the last one. */
  pose(mats: ArrayLike<number>, shift: readonly number[], fresh: boolean): void {
    const pts = this.skin.point
    if (this.posed && !fresh) for (let i = 0; i < this.count; i++)
      for (let k = 0; k < 3; k++) this.before[3 * i + k] = pts[3 * i + k] - shift[k]
    this.skin.pose(mats)
    if (!this.posed || fresh) this.before.set(pts)
    this.posed = true
  }

  nearest(px: number, py: number, pz: number): number {
    let best = 0, bd = Infinity
    const r = this.skin.rest
    for (let i = 0; i < this.count; i++) {
      const dx = r[3 * i] - px, dy = r[3 * i + 1] - py, dz = r[3 * i + 2] - pz
      const d = dx * dx + dy * dy + dz * dz
      if (d < bd) { bd = d; best = i }
    }
    return best
  }
}

/** A min-heap of (distance, index) for the tethers' shortest paths. */
class Heap {
  private readonly d: number[] = []
  private readonly i: number[] = []
  get size(): number { return this.d.length }
  push(d: number, i: number): void {
    let at = this.d.length
    this.d.push(d); this.i.push(i)
    while (at > 0) {
      const up = (at - 1) >> 1
      if (this.d[up] <= d) break
      this.d[at] = this.d[up]; this.i[at] = this.i[up]; at = up
    }
    this.d[at] = d; this.i[at] = i
  }
  pop(): [number, number] {
    const top: [number, number] = [this.d[0], this.i[0]]
    const d = this.d.pop()!, i = this.i.pop()!
    if (this.d.length) {
      let at = 0
      const n = this.d.length
      for (;;) {
        const l = 2 * at + 1, r = l + 1
        let m = at, md = d
        if (l < n && this.d[l] < md) { m = l; md = this.d[l] }
        if (r < n && this.d[r] < md) { m = r }
        if (m === at) break
        this.d[at] = this.d[m]; this.i[at] = this.i[m]; at = m
      }
      this.d[at] = d; this.i[at] = i
    }
    return top
  }
}

/** A point and a normal through the inverse of one 3×4 skin matrix (row major) at `m[o..o+12]`; the normal comes
 *  back unit (C#'s `ClothMotion.Unskin`). */
export function clothUnskin(m: ArrayLike<number>, o: number, point: readonly number[], normal: readonly number[],
  pos: Float64Array | Float32Array, nrm: Float64Array | Float32Array, at: number): void {
  const a = m[o], b = m[o + 1], c = m[o + 2], d = m[o + 4], e = m[o + 5], f = m[o + 6], g = m[o + 8], h = m[o + 9], i = m[o + 10]
  const A = e * i - f * h, B = f * g - d * i, C = d * h - e * g
  const det = a * A + b * B + c * C
  const s = Math.abs(det) > 1e-20 ? 1 / det : 0
  let x = point[0] - m[o + 3], y = point[1] - m[o + 7], z = point[2] - m[o + 11]
  const r00 = A * s, r01 = (c * h - b * i) * s, r02 = (b * f - c * e) * s
  const r10 = B * s, r11 = (a * i - c * g) * s, r12 = (c * d - a * f) * s
  const r20 = C * s, r21 = (b * g - a * h) * s, r22 = (a * e - b * d) * s
  pos[at] = r00 * x + r01 * y + r02 * z
  pos[at + 1] = r10 * x + r11 * y + r12 * z
  pos[at + 2] = r20 * x + r21 * y + r22 * z
  x = normal[0]; y = normal[1]; z = normal[2]
  const nx = r00 * x + r01 * y + r02 * z, ny = r10 * x + r11 * y + r12 * z, nz = r20 * x + r21 * y + r22 * z
  const l = nx * nx + ny * ny + nz * nz
  if (l > 1e-20) { const q = 1 / Math.sqrt(l); nrm[at] = nx * q; nrm[at + 1] = ny * q; nrm[at + 2] = nz * q }
  else { nrm[at] = 0; nrm[at + 1] = 1; nrm[at + 2] = 0 }
}

/** The cloth of ONE garment (C#'s `ClothMotion`; see the file head). */
export class ClothMotion {
  /** A thread pulls fully and pushes back only this share: cloth buckles, it does not stand like a strut. */
  static readonly COMPRESS = 0.35
  static readonly GRAVITY = 9.81
  static readonly SUBSTEPS = 5
  static readonly MAX_SUBSTEPS = 10
  static readonly SKIN = 0.003
  static readonly WELD_LIMIT = 9000
  static readonly CELL_SIZE = 0.012
  static readonly LOST_M = 1.2
  static readonly TURN_CARRY = 0.8
  static readonly LAYER_M = 0.012
  private static readonly HOLD_BAND_M = 0.02
  /** How far along the cloth from a border a particle is seamed (m). */
  static readonly SEAM_BAND_M = 0.015
  /** How much a seam strengthens the pull back to the drape: settle x SEAM_SETTLE^seam on its particles (1 = the
   *  cloth's own, 1000 = the edge held on its drape). */
  static readonly SEAM_SETTLE = 1000
  private static readonly BAND_GAP_M = 0.013
  private static readonly BAND_FLAT_M = 0.015

  readonly particles: number
  readonly held: Uint8Array
  /** Particle position now, relative to the frame's origin. */
  readonly position: Float64Array
  readonly velocity: Float64Array
  /** The place the skinned drape has for each particle this frame. */
  readonly target: Float64Array
  readonly outPoint: Float64Array
  readonly outNormal: Float64Array

  private readonly targetBefore: Float64Array
  private readonly previous: Float64Array
  private readonly w: Float64Array
  private readonly gravity: Float64Array
  private readonly at: Int32Array
  private readonly gap: Float64Array
  private readonly lid: Float64Array
  // thread and bend lengths of the bind drape (`el0`, `bl0`) and of this frame's POSED drape (`el`, `bl`)
  private readonly ea: Int32Array
  private readonly eb: Int32Array
  private readonly el0: Float64Array
  private readonly el: Float64Array
  private readonly ba: Int32Array
  private readonly bb: Int32Array
  private readonly bl0: Float64Array
  private readonly bl: Float64Array
  private readonly anchor: Int32Array
  /** Along the bind drape, and this frame's (never short of the posed drape). */
  private readonly reach0: Float64Array
  private readonly reach: Float64Array
  /** How far each particle may move from its draped place (`rooms`). */
  readonly room: Float64Array
  /** Per particle whether it is seamed, per bend its stiffness (`seams`). */
  readonly seamed: Uint8Array
  private readonly bk: Float64Array
  /** Per particle its settle: the fabric's, times `SEAM_SETTLE ^ seam` where it is seamed. */
  private readonly settleOf: Float64Array
  private readonly link: Int32Array
  private readonly linkW: Float64Array
  private readonly links: number
  private readonly memberAt: Int32Array
  private readonly member: Int32Array
  private readonly weld: Int32Array
  private readonly shapeN: Float64Array
  private readonly nowN: Float64Array
  private readonly now: Float64Array
  private placed = false

  get edges(): number { return this.ea.length }
  get bendCount(): number { return this.ba.length }
  get heldCount(): number { let n = 0; for (const h of this.held) n += h; return n }

  constructor(readonly fabric: ClothFabric, readonly mesh: ClothSkin, private readonly faces: ArrayLike<number>,
    part: ArrayLike<number>, private readonly body: ClothBody) {
    const n = mesh.count
    const mr = mesh.rest
    const { map: weld, count: welded } = ClothMotion.weldOf(mr)
    this.weld = weld
    const cells = welded > ClothMotion.WELD_LIMIT
    let owner: Int32Array
    if (cells) {
      const ids = new Map<string, number>()
      owner = new Int32Array(n)
      const S = ClothMotion.CELL_SIZE
      for (let v = 0; v < n; v++) {
        const k = `${cellOf(mr[3 * v], S)},${cellOf(mr[3 * v + 1], S)},${cellOf(mr[3 * v + 2], S)},${part[v]}`
        let id = ids.get(k)
        if (id === undefined) { id = ids.size; ids.set(k, id) }
        owner[v] = id
      }
      this.particles = ids.size
    } else {
      const layered = ClothMotion.layers(mr, faces, part, weld, welded)
      owner = layered.map
      this.particles = layered.count
    }

    const p = this.particles
    this.memberAt = new Int32Array(p + 1)
    for (const o of owner) this.memberAt[o + 1]++
    for (let i = 0; i < p; i++) this.memberAt[i + 1] += this.memberAt[i]
    this.member = new Int32Array(n)
    const fill = Int32Array.from(this.memberAt)
    for (let v = 0; v < n; v++) this.member[fill[owner[v]]++] = v

    const rest = new Float64Array(p * 3)
    const parts = new Int32Array(p)
    for (let i = 0; i < p; i++) {
      const lo = this.memberAt[i], hi = this.memberAt[i + 1]
      for (let k = lo; k < hi; k++) for (let c = 0; c < 3; c++) rest[3 * i + c] += mr[3 * this.member[k] + c]
      for (let c = 0; c < 3; c++) rest[3 * i + c] /= hi - lo
      parts[i] = part[this.member[lo]]
    }

    // threads: every edge of the particle mesh; bends: the two corners across an inner edge
    const edges = new Map<string, { a: number; b: number; opp: number; uses: number }>()
    const bends = new Map<string, [number, number]>()
    const seen = new Set<string>()
    const area = new Float64Array(p)
    const thread = (a: number, b: number, opp: number) => {
      if (a === b) return
      const lo = Math.min(a, b), hi = Math.max(a, b)
      const k = `${lo},${hi}`
      const e = edges.get(k)
      if (!e) { edges.set(k, { a: lo, b: hi, opp, uses: opp < 0 ? 0 : 1 }); return }
      if (opp < 0) return
      if (e.opp >= 0 && e.opp !== opp) {
        const x = Math.min(e.opp, opp), y = Math.max(e.opp, opp)
        bends.set(`${x},${y}`, [x, y])
      }
      e.opp = opp
      e.uses++
    }
    for (let f = 0; f + 2 < faces.length; f += 3) {
      const a = owner[faces[f]], b = owner[faces[f + 1]], c = owner[faces[f + 2]]
      const va = 3 * faces[f], vb = 3 * faces[f + 1], vc = 3 * faces[f + 2]
      const ux = mr[vb] - mr[va], uy = mr[vb + 1] - mr[va + 1], uz = mr[vb + 2] - mr[va + 2]
      const wx = mr[vc] - mr[va], wy = mr[vc + 1] - mr[va + 1], wz = mr[vc + 2] - mr[va + 2]
      const third = Math.hypot(uy * wz - uz * wy, uz * wx - ux * wz, ux * wy - uy * wx) / 6
      area[a] += third; area[b] += third; area[c] += third
      if (a === b || b === c || a === c) { thread(a, b, -1); thread(b, c, -1); continue }
      const lo = Math.min(a, b, c), hi = Math.max(a, b, c)
      const k = key3(lo, a + b + c - lo - hi, hi)
      if (seen.has(k)) continue
      seen.add(k)
      thread(a, b, c); thread(b, c, a); thread(c, a, b)
    }
    const dist = (i: number, j: number) =>
      Math.hypot(rest[3 * i] - rest[3 * j], rest[3 * i + 1] - rest[3 * j + 1], rest[3 * i + 2] - rest[3 * j + 2])
    const threads = [...edges.values()].sort((x, y) => x.a - y.a || x.b - y.b)
    this.ea = Int32Array.from(threads, e => e.a)
    this.eb = Int32Array.from(threads, e => e.b)
    this.el0 = Float64Array.from(threads, e => dist(e.a, e.b))
    this.el = Float64Array.from(this.el0)
    const across = [...bends.entries()].filter(([k]) => !edges.has(k)).map(([, v]) => v).sort((x, y) => x[0] - y[0] || x[1] - y[1])
    this.ba = Int32Array.from(across, e => e[0])
    this.bb = Int32Array.from(across, e => e[1])
    this.bl0 = Float64Array.from(across, e => dist(e[0], e[1]))
    this.bl = Float64Array.from(this.bl0)

    // the skin under every particle, and the room the drape leaves there
    this.at = new Int32Array(p)
    this.gap = new Float64Array(p)
    this.lid = new Float64Array(p).fill(Infinity)
    const gap = new Float64Array(p)
    const br = body.skin.rest, bn = body.skin.restNormal
    for (let i = 0; i < p; i++) {
      const b = this.at[i] = body.nearest(rest[3 * i], rest[3 * i + 1], rest[3 * i + 2])
      gap[i] = (rest[3 * i] - br[3 * b]) * bn[3 * b] + (rest[3 * i + 1] - br[3 * b + 1]) * bn[3 * b + 1]
        + (rest[3 * i + 2] - br[3 * b + 2]) * bn[3 * b + 2]
      this.gap[i] = Math.min(Math.max(gap[i], -0.02), ClothMotion.SKIN)
    }

    this.held = ClothMotion.holds(rest, parts, gap, cells ? null : edges, p)
    this.w = new Float64Array(p)
    this.gravity = new Float64Array(p * 3)
    const t = this.tethers(p, this.held)
    this.anchor = t.anchor
    this.reach0 = t.reach
    this.reach = Float64Array.from(t.reach)
    this.room = this.rooms(rest, parts, cells ? null : edges, p)
    const seams = this.seams(cells ? null : edges, p)
    this.seamed = seams.seamed
    this.bk = seams.k
    this.settleOf = new Float64Array(p)
    for (let i = 0; i < p; i++)
      this.settleOf[i] = this.fabric.settle * (this.seamed[i] ? ClothMotion.SEAM_SETTLE ** this.fabric.seam : 1)
    for (let i = 0; i < p; i++) this.w[i] = this.held[i] ? 0 : 1 / Math.max(area[i], 1e-9)

    // render vertex → particles
    this.links = cells ? 4 : 1
    this.link = new Int32Array(n * this.links)
    this.linkW = new Float64Array(n * this.links)
    if (cells) {
      const S = ClothMotion.CELL_SIZE
      const grid = new PointGrid(rest, S)
      const found: Found[] = []
      for (let v = 0; v < n; v++) {
        grid.within(mr[3 * v], mr[3 * v + 1], mr[3 * v + 2], S * 2, found)
        const kept = found.filter(e => parts[e.i] === part[v]).sort(byDistance)
        let sum = 0
        for (let k = 0; k < this.links; k++) {
          const at = v * this.links + k
          this.link[at] = k < kept.length ? kept[k].i : owner[v]
          this.linkW[at] = k < kept.length ? Math.exp(-kept[k].d / (S * S * 0.5)) : k === 0 ? 1 : 0
          sum += this.linkW[at]
        }
        for (let k = 0; k < this.links; k++) this.linkW[v * this.links + k] /= sum
      }
    } else for (let v = 0; v < n; v++) { this.link[v] = owner[v]; this.linkW[v] = 1 }

    this.position = Float64Array.from(rest)
    this.velocity = new Float64Array(p * 3)
    this.target = Float64Array.from(rest)
    this.targetBefore = Float64Array.from(rest)
    this.previous = new Float64Array(p * 3)
    this.shapeN = new Float64Array(welded * 3)
    this.nowN = new Float64Array(welded * 3)
    this.now = new Float64Array(n * 3)
    this.outPoint = new Float64Array(n * 3)
    this.outNormal = new Float64Array(n * 3)
  }

  /** This piece is worn under `over`: where that one lies on it, it keeps it down. */
  wornUnder(over: ClothMotion): void {
    const grid = new PointGrid(over.target, 0.02)
    const found: Found[] = []
    const br = this.body.skin.rest, bn = this.body.skin.restNormal
    const T = this.target, O = over.target
    for (let i = 0; i < this.particles; i++) {
      grid.within(T[3 * i], T[3 * i + 1], T[3 * i + 2], 0.03, found)
      if (found.length === 0) continue
      found.sort(byDistance)
      const b = this.at[i], o = found[0].i
      const along = (P: Float64Array, j: number) => (P[3 * j] - br[3 * b]) * bn[3 * b] + (P[3 * j + 1] - br[3 * b + 1]) * bn[3 * b + 1]
        + (P[3 * j + 2] - br[3 * b + 2]) * bn[3 * b + 2]
      const mine = along(T, i), its = along(O, o)
      if (its < mine) continue
      this.lid[i] = Math.max(this.gap[i], Math.min(this.lid[i], its - 0.001))
      // and the upper one lies on this one, not on the skin
      over.gap[o] = Math.max(over.gap[o], Math.min(its, mine + 0.002))
    }
  }

  /** Per particle the held particle nearest along the cloth and that distance (-1: none reaches it). */
  private tethers(count: number, held: Uint8Array): { anchor: Int32Array; reach: Float64Array } {
    const { from: anchor, dist: reach } = this.along(count, held)
    for (let i = 0; i < count; i++) if (held[i] || anchor[i] < 0) anchor[i] = -1
    return { anchor, reach }
  }

  /** Per particle the nearest of the `sources` along the threads (bind lengths) and that distance (-1 / Infinity:
   *  none reaches it). */
  private along(count: number, sources: Uint8Array): { from: Int32Array; dist: Float64Array } {
    const adj: [number, number][][] = Array.from({ length: count }, () => [])
    for (let e = 0; e < this.ea.length; e++) {
      adj[this.ea[e]].push([this.eb[e], this.el0[e]])
      adj[this.eb[e]].push([this.ea[e], this.el0[e]])
    }
    const from = new Int32Array(count).fill(-1)
    const dist = new Float64Array(count).fill(Infinity)
    const queue = new Heap()
    for (let i = 0; i < count; i++) if (sources[i]) { from[i] = i; dist[i] = 0; queue.push(0, i) }
    while (queue.size > 0) {
      const [d, at] = queue.pop()
      if (d > dist[at]) continue
      for (const [to, l] of adj[at])
        if (d + l < dist[to]) { dist[to] = d + l; from[to] = from[at]; queue.push(dist[to], to) }
    }
    return { from, dist }
  }

  /**
   * Per particle whether it lies within `SEAM_BAND_M` of a border (along the threads, a welded mesh with `seam` > 0;
   * every border ring, the hem and the cuffs too), and per bend its stiffness: `bend + (1 - bend) seam` when both its
   * particles are seamed, else the fabric's `bend`.
   */
  private seams(edges: Map<string, { a: number; b: number; uses: number }> | null, count: number):
    { seamed: Uint8Array; k: Float64Array } {
    const f = this.fabric
    const seamed = new Uint8Array(count)
    const k = new Float64Array(this.ba.length).fill(f.bend)
    if (f.seam <= 0 || !edges) return { seamed, k }
    const border = new Uint8Array(count)
    for (const ring of borderRings(edges)) for (const i of ring) border[i] = 1
    const { dist } = this.along(count, border)
    for (let i = 0; i < count; i++) seamed[i] = dist[i] < ClothMotion.SEAM_BAND_M ? 1 : 0
    const stiff = f.bend + (1 - f.bend) * f.seam
    for (let e = 0; e < this.ba.length; e++) if (seamed[this.ba[e]] && seamed[this.bb[e]]) k[e] = stiff
    return { seamed, k }
  }

  /**
   * How far each particle may move from its draped place: `sleeveReach` on the arms, `bodyReach` elsewhere — and,
   * when the piece has an opening (`openingBand` > 0, a welded mesh), the full `reach` on the opening's edge, falling
   * linearly to that over the band along the cloth. The opening is the highest border ring (by its highest point)
   * that is not a cuff — a neckline reaches up to the neck, the hem stays lower — together with every other non-cuff
   * border piece nearer than the band to it (a neckline cut by a placket or a collar).
   */
  private rooms(rest: Float64Array, part: Int32Array, edges: Map<string, { a: number; b: number; uses: number }> | null,
    count: number): Float64Array {
    const f = this.fabric
    const room = new Float64Array(count)
    const arm = (i: number) => part[i] === ClothPart.LeftArm || part[i] === ClothPart.RightArm
    for (let i = 0; i < count; i++) room[i] = arm(i) ? f.sleeveReach : f.bodyReach
    if (f.openingBand <= 0 || !edges) return room
    const rings = borderRings(edges)
      .filter(r => !r.every(i => part[i] === ClothPart.LeftArm) && !r.every(i => part[i] === ClothPart.RightArm))
    let first = -1
    let top = -Infinity
    for (let r = 0; r < rings.length; r++) {
      if (rings[r].length < 8) continue
      let y = -Infinity
      for (const i of rings[r]) y = Math.max(y, rest[3 * i + 1])
      if (y > top) { top = y; first = r }
    }
    if (first < 0) return room
    // a neckline is often cut into pieces (a placket, a collar): every border piece nearer than the band to the
    // opening belongs to it, the hem far below does not
    const edge = new Uint8Array(count)
    const taken = new Uint8Array(rings.length)
    taken[first] = 1
    for (const i of rings[first]) edge[i] = 1
    const d = (i: number, j: number) => Math.hypot(rest[3 * i] - rest[3 * j], rest[3 * i + 1] - rest[3 * j + 1],
      rest[3 * i + 2] - rest[3 * j + 2])
    for (let grew = true; grew;) {
      grew = false
      for (let r = 0; r < rings.length; r++) {
        if (taken[r]) continue
        let near = false
        for (const i of rings[r]) {
          for (let j = 0; j < count && !near; j++) if (edge[j] && d(i, j) < f.openingBand) near = true
          if (near) break
        }
        if (!near) continue
        taken[r] = 1
        grew = true
        for (const i of rings[r]) edge[i] = 1
      }
    }
    const { dist } = this.along(count, edge)
    for (let i = 0; i < count; i++)
      if (dist[i] < f.openingBand) room[i] = f.reach + (room[i] - f.reach) * (dist[i] / f.openingBand)
    return room
  }

  /**
   * The particles a piece hangs from. `edges` null = a cell mesh. (1) what lies round the neck; (2) a closed, flat
   * border ring that sits close (a cuff, a crew neck); (3) when no shoulder, neck or arm carries the piece: its upper
   * edge, per part.
   */
  private static holds(rest: Float64Array, part: Int32Array, gap: Float64Array,
    edges: Map<string, { a: number; b: number; uses: number }> | null, count: number): Uint8Array {
    const held = new Uint8Array(count)
    let carried = false
    for (let i = 0; i < count; i++) {
      if (part[i] === ClothPart.Neck) held[i] = 1
      if (part[i] === ClothPart.Neck || part[i] === ClothPart.LeftArm || part[i] === ClothPart.RightArm) carried = true
    }
    if (edges) {
      for (const ring of borderRings(edges)) {
        if (ring.length < 8) continue
        const arm = ring.every(i => part[i] === ClothPart.LeftArm) || ring.every(i => part[i] === ClothPart.RightArm)
        const neck = ring.some(i => part[i] === ClothPart.Neck)
        if (!arm && !neck) continue
        const meanGap = ring.reduce((s, i) => s + gap[i], 0) / ring.length
        if (meanGap > ClothMotion.BAND_GAP_M || flatness(rest, ring) > ClothMotion.BAND_FLAT_M) continue
        for (const i of ring) held[i] = 1
      }
    }
    if (!carried) {
      const groups = new Map<number, number[]>()
      for (let i = 0; i < count; i++) { const g = groups.get(part[i]); if (g) g.push(i); else groups.set(part[i], [i]) }
      const hasTrunk = groups.has(ClothPart.Trunk)
      for (const [key, ids] of groups) {
        // legs hang from the trunk's band when there is one
        if (key !== ClothPart.Trunk && hasTrunk) continue
        const cx = ids.reduce((s, i) => s + rest[3 * i], 0) / ids.length
        const cz = ids.reduce((s, i) => s + rest[3 * i + 2], 0) / ids.length
        const slice = (i: number) => Math.floor(f32(f32(Math.atan2(rest[3 * i + 2] - cz, rest[3 * i] - cx) + Math.PI) / f32(Math.PI / 12)))
        const top = new Map<number, number>()
        for (const i of ids) top.set(slice(i), Math.max(top.get(slice(i)) ?? -Infinity, rest[3 * i + 1]))
        for (const i of ids) if (rest[3 * i + 1] > top.get(slice(i))! - ClothMotion.HOLD_BAND_M) held[i] = 1
      }
    }
    return held
  }

  /**
   * A drape is a closed shell — the cloth's outer and inner face, its thickness apart. Each vertex is joined with the
   * vertex facing it across the thickness (opposite normal, on the normal's line, same body part). Vertex → particle.
   */
  private static layers(rest: Float64Array, faces: ArrayLike<number>, part: ArrayLike<number>, weld: Int32Array,
    welded: number): { map: Int32Array; count: number } {
    const pos = new Float64Array(welded * 3)
    const nrm = new Float64Array(welded * 3)
    const wpart = new Int32Array(welded)
    for (let v = 0; v < rest.length / 3; v++) {
      for (let c = 0; c < 3; c++) pos[3 * weld[v] + c] = rest[3 * v + c]
      wpart[weld[v]] = part[v]
    }
    for (let f = 0; f + 2 < faces.length; f += 3) {
      const a = 3 * weld[faces[f]], b = 3 * weld[faces[f + 1]], c = 3 * weld[faces[f + 2]]
      const ux = pos[b] - pos[a], uy = pos[b + 1] - pos[a + 1], uz = pos[b + 2] - pos[a + 2]
      const wx = pos[c] - pos[a], wy = pos[c + 1] - pos[a + 1], wz = pos[c + 2] - pos[a + 2]
      const gx = uy * wz - uz * wy, gy = uz * wx - ux * wz, gz = ux * wy - uy * wx
      for (const q of [a, b, c]) { nrm[q] += gx; nrm[q + 1] += gy; nrm[q + 2] += gz }
    }
    for (let i = 0; i < welded; i++) unitInto(nrm, 3 * i, nrm[3 * i], nrm[3 * i + 1], nrm[3 * i + 2])
    const root = Int32Array.from({ length: welded }, (_, i) => i)
    const find = (i: number) => { while (root[i] !== i) i = root[i] = root[root[i]]; return i }
    const grid = new PointGrid(pos, ClothMotion.LAYER_M)
    const found: Found[] = []
    for (let i = 0; i < welded; i++) {
      grid.within(pos[3 * i], pos[3 * i + 1], pos[3 * i + 2], ClothMotion.LAYER_M, found, i)
      found.sort(byDistance)
      for (const { d: d2, i: j } of found) {
        if (wpart[j] !== wpart[i]) continue
        if (nrm[3 * i] * nrm[3 * j] + nrm[3 * i + 1] * nrm[3 * j + 1] + nrm[3 * i + 2] * nrm[3 * j + 2] > -0.5) continue
        const dx = pos[3 * j] - pos[3 * i], dy = pos[3 * j + 1] - pos[3 * i + 1], dz = pos[3 * j + 2] - pos[3 * i + 2]
        if (Math.abs(dx * nrm[3 * i] + dy * nrm[3 * i + 1] + dz * nrm[3 * i + 2]) < 0.7 * Math.sqrt(d2)) continue
        const ri = find(i), rj = find(j)
        if (ri !== rj) root[Math.max(ri, rj)] = Math.min(ri, rj)
        break                         // the nearest one facing it
      }
    }
    const id = new Map<number, number>()
    const map = new Int32Array(rest.length / 3)
    for (let v = 0; v < map.length; v++) {
      const r = find(weld[v])
      let k = id.get(r)
      if (k === undefined) { k = id.size; id.set(r, k) }
      map[v] = k
    }
    return { map, count: id.size }
  }

  private static weldOf(rest: Float64Array): { map: Int32Array; count: number } {
    const ids = new Map<string, number>()
    const map = new Int32Array(rest.length / 3)
    const q = (x: number) => roundEven(f32(f32(x) * 20000))
    for (let v = 0; v < map.length; v++) {
      const k = key3(q(rest[3 * v]), q(rest[3 * v + 1]), q(rest[3 * v + 2]))
      let id = ids.get(k)
      if (id === undefined) { id = ids.size; ids.set(k, id) }
      map[v] = id
    }
    return { map, count: ids.size }
  }

  /** The next `step` starts from the drape (a teleport, a new pose without a way to it). */
  reset(): void { this.placed = false }

  /**
   * One frame: `mats` pose the garment's bind points (world axes, relative to this frame's origin); `shift` = how far
   * that origin moved since the last frame, `turn` = how far the figure turned about it (radians, + = counter-clockwise
   * from above). The body is posed by the caller first.
   */
  step(mats: ArrayLike<number>, shift: readonly number[], turn: number, dt: number): void {
    const mesh = this.mesh
    mesh.pose(mats)
    const n = this.particles
    const T = this.target, TB = this.targetBefore, X = this.position, V = this.velocity
    for (let i = 0; i < n; i++) for (let k = 0; k < 3; k++) TB[3 * i + k] = T[3 * i + k] - shift[k]
    const blend = mesh.blend, mp = mesh.point
    for (let i = 0; i < n; i++) {
      const lo = this.memberAt[i], hi = this.memberAt[i + 1]
      let sx = 0, sy = 0, sz = 0
      for (let k = lo; k < hi; k++) { const v = 3 * this.member[k]; sx += mp[v]; sy += mp[v + 1]; sz += mp[v + 2] }
      const c = hi - lo
      T[3 * i] = sx / c; T[3 * i + 1] = sy / c; T[3 * i + 2] = sz / c
      const o = this.member[lo] * 12
      unitInto(this.gravity, 3 * i, blend[o + 1], blend[o + 5], blend[o + 9])
      this.gravity[3 * i] *= ClothMotion.GRAVITY
      this.gravity[3 * i + 1] = (this.gravity[3 * i + 1] - 1) * ClothMotion.GRAVITY
      this.gravity[3 * i + 2] *= ClothMotion.GRAVITY
    }
    // The drape AS POSED is the shape the cloth belongs to. Skinning stretches and squeezes it a little in every pose;
    // lengths kept from the bind drape would fight that and push the cloth off the body, so the threads and bends take
    // this frame's lengths, and a tether always reaches the particle's own drape place.
    const len = (i: number, j: number) =>
      Math.hypot(T[3 * i] - T[3 * j], T[3 * i + 1] - T[3 * j + 1], T[3 * i + 2] - T[3 * j + 2])
    for (let e = 0; e < this.ea.length; e++) this.el[e] = len(this.ea[e], this.eb[e])
    for (let e = 0; e < this.ba.length; e++) this.bl[e] = len(this.ba[e], this.bb[e])
    for (let i = 0; i < n; i++) if (this.anchor[i] >= 0) this.reach[i] = Math.max(this.reach0[i], len(i, this.anchor[i]))
    if (!this.placed) {
      X.set(T)
      TB.set(T)
      V.fill(0)
      this.placed = true
      for (let i = 0; i < n; i++) this.follow(i, 40)
      this.render()
      return
    }
    const a = turn * ClothMotion.TURN_CARRY, cs = Math.cos(a), sn = Math.sin(a)
    for (let i = 0; i < n; i++) {
      const x = X[3 * i] - shift[0], z = X[3 * i + 2] - shift[2]
      X[3 * i] = x * cs + z * sn; X[3 * i + 1] -= shift[1]; X[3 * i + 2] = -x * sn + z * cs
      const vx = V[3 * i], vz = V[3 * i + 2]
      V[3 * i] = vx * cs + vz * sn; V[3 * i + 2] = -vx * sn + vz * cs
    }
    dt = Math.min(Math.max(dt, 1 / 240), 1 / 20)
    const steps = Math.min(Math.max(roundEven(dt * 60 * ClothMotion.SUBSTEPS), 2), ClothMotion.MAX_SUBSTEPS)
    const h = dt / steps
    for (let s = 1; s <= steps; s++) this.substep(h, s / steps, 1 / steps)
    const lost = ClothMotion.LOST_M * ClothMotion.LOST_M
    for (let i = 0; i < n; i++) {
      const dx = X[3 * i] - T[3 * i], dy = X[3 * i + 1] - T[3 * i + 1], dz = X[3 * i + 2] - T[3 * i + 2]
      if (!(dx * dx + dy * dy + dz * dz < lost)) {
        for (let k = 0; k < 3; k++) { X[3 * i + k] = T[3 * i + k]; V[3 * i + k] = 0 }
      }
      this.follow(i, 4)
    }
    this.render()
  }

  /** Walk to the nearest skin point over the graph. */
  private follow(i: number, hops: number): void {
    const pts = this.body.skin.point, near = this.body.near, deg = ClothBody.NEIGHBOURS, X = this.position
    const px = X[3 * i], py = X[3 * i + 1], pz = X[3 * i + 2]
    const d2 = (j: number) => { const dx = pts[3 * j] - px, dy = pts[3 * j + 1] - py, dz = pts[3 * j + 2] - pz; return dx * dx + dy * dy + dz * dz }
    let at = this.at[i]
    let best = d2(at)
    for (let h = 0; h < hops; h++) {
      const from = at
      for (let k = from * deg, e = k + deg; k < e; k++) {
        const d = d2(near[k])
        if (d < best) { best = d; at = near[k] }
      }
      if (at === from) break
    }
    this.at[i] = at
  }

  private substep(h: number, t: number, share: number): void {
    const n = this.particles
    const X = this.position, V = this.velocity, P = this.previous, T = this.target, TB = this.targetBefore, G = this.gravity
    const keep = Math.exp(-this.fabric.drag * h)
    // the pull back is a damped spring, taken implicitly (stable for any strength)
    for (let i = 0; i < n; i++) {
      const k = this.settleOf[i], soft = 1 / (1 + h * h * k)
      for (let c = 0; c < 3; c++) {
        const j = 3 * i + c
        P[j] = X[j]
        const goal = TB[j] + (T[j] - TB[j]) * t
        if (this.w[i] === 0) { X[j] = goal; continue }
        const v = V[j] * keep + G[j] * h
        X[j] = (X[j] + v * h + goal * (h * h * k)) * soft
      }
    }
    this.threads()
    // a bend as the distance across an edge
    this.bends()
    this.threads()
    this.tether()
    this.leash(t)
    this.contacts(t, share)
    const inv = 1 / h
    for (let j = 0; j < n * 3; j++) V[j] = (X[j] - P[j]) * inv
  }

  private threads(): void {
    const X = this.position, W = this.w, a = this.ea, b = this.eb, len = this.el
    for (let e = 0; e < a.length; e++) {
      const i = a[e], j = b[e]
      const w = W[i] + W[j]
      if (w === 0) continue
      const dx = X[3 * j] - X[3 * i], dy = X[3 * j + 1] - X[3 * i + 1], dz = X[3 * j + 2] - X[3 * i + 2]
      const l = Math.sqrt(dx * dx + dy * dy + dz * dz)
      if (l < 1e-9) continue
      let c = l - len[e]
      if (c < 0) c *= ClothMotion.COMPRESS
      const s = c / (l * w)
      const wi = W[i] * s, wj = W[j] * s
      X[3 * i] += dx * wi; X[3 * i + 1] += dy * wi; X[3 * i + 2] += dz * wi
      X[3 * j] -= dx * wj; X[3 * j + 1] -= dy * wj; X[3 * j + 2] -= dz * wj
    }
  }

  private tether(): void {
    const X = this.position
    for (let i = 0; i < this.particles; i++) {
      const a = this.anchor[i]
      if (a < 0) continue
      const dx = X[3 * i] - X[3 * a], dy = X[3 * i + 1] - X[3 * a + 1], dz = X[3 * i + 2] - X[3 * a + 2]
      const l = Math.sqrt(dx * dx + dy * dy + dz * dz)
      if (l > this.reach[i]) {
        const s = this.reach[i] / l
        X[3 * i] = X[3 * a] + dx * s; X[3 * i + 1] = X[3 * a + 1] + dy * s; X[3 * i + 2] = X[3 * a + 2] + dz * s
      }
    }
  }

  /** No free particle further than its room (`rooms`) from its draped place at this substep. */
  private leash(t: number): void {
    const X = this.position, T = this.target, TB = this.targetBefore
    for (let i = 0; i < this.particles; i++) {
      if (this.w[i] === 0) continue
      const r = this.room[i]
      const gx = TB[3 * i] + (T[3 * i] - TB[3 * i]) * t, gy = TB[3 * i + 1] + (T[3 * i + 1] - TB[3 * i + 1]) * t,
        gz = TB[3 * i + 2] + (T[3 * i + 2] - TB[3 * i + 2]) * t
      const dx = X[3 * i] - gx, dy = X[3 * i + 1] - gy, dz = X[3 * i + 2] - gz
      const l = Math.sqrt(dx * dx + dy * dy + dz * dz)
      if (l > r) {
        const s = r / l
        X[3 * i] = gx + dx * s; X[3 * i + 1] = gy + dy * s; X[3 * i + 2] = gz + dz * s
      }
    }
  }

  private bends(): void {
    const X = this.position, W = this.w
    for (let e = 0; e < this.ba.length; e++) {
      const i = this.ba[e], j = this.bb[e], k = this.bk[e]
      const w = W[i] + W[j]
      if (w === 0) continue
      const dx = X[3 * j] - X[3 * i], dy = X[3 * j + 1] - X[3 * i + 1], dz = X[3 * j + 2] - X[3 * i + 2]
      const l = Math.sqrt(dx * dx + dy * dy + dz * dz)
      if (l < 1e-9) continue
      const s = k * (l - this.bl[e]) / (l * w)
      const wi = W[i] * s, wj = W[j] * s
      X[3 * i] += dx * wi; X[3 * i + 1] += dy * wi; X[3 * i + 2] += dz * wi
      X[3 * j] -= dx * wj; X[3 * j + 1] -= dy * wj; X[3 * j + 2] -= dz * wj
    }
  }

  private contacts(t: number, share: number): void {
    const X = this.position, P = this.previous
    const now = this.body.skin.point, before = this.body.before, normal = this.body.skin.normal
    const friction = this.fabric.friction
    for (let i = 0; i < this.particles; i++) {
      if (this.w[i] === 0) continue
      const b = 3 * this.at[i]
      const nx = normal[b], ny = normal[b + 1], nz = normal[b + 2]
      const px = before[b] + (now[b] - before[b]) * t, py = before[b + 1] + (now[b + 1] - before[b + 1]) * t,
        pz = before[b + 2] + (now[b + 2] - before[b + 2]) * t
      const d = (X[3 * i] - px) * nx + (X[3 * i + 1] - py) * ny + (X[3 * i + 2] - pz) * nz
      let push: number
      if (d < this.gap[i]) push = this.gap[i] - d
      else if (d > this.lid[i]) push = this.lid[i] - d
      else continue
      X[3 * i] += nx * push; X[3 * i + 1] += ny * push; X[3 * i + 2] += nz * push
      // friction against the moving skin (Coulomb, position level)
      let sx = X[3 * i] - P[3 * i] - (now[b] - before[b]) * share
      let sy = X[3 * i + 1] - P[3 * i + 1] - (now[b + 1] - before[b + 1]) * share
      let sz = X[3 * i + 2] - P[3 * i + 2] - (now[b + 2] - before[b + 2]) * share
      const along = sx * nx + sy * ny + sz * nz
      sx -= nx * along; sy -= ny * along; sz -= nz * along
      const s = Math.sqrt(sx * sx + sy * sy + sz * sz)
      if (s < 1e-9) continue
      const hold = friction * Math.abs(push)
      const f = hold >= s ? 1 : hold / s
      X[3 * i] -= sx * f; X[3 * i + 1] -= sy * f; X[3 * i + 2] -= sz * f
    }
  }

  /** The garment's vertices and normals where the cloth is (`outPoint` / `outNormal`). */
  private render(): void {
    const n = this.mesh.count, L = this.links, X = this.position, T = this.target, mp = this.mesh.point
    for (let v = 0; v < n; v++) {
      let ox = 0, oy = 0, oz = 0
      for (let k = v * L, e = k + L; k < e; k++) {
        const p = 3 * this.link[k], w = this.linkW[k]
        ox += (X[p] - T[p]) * w; oy += (X[p + 1] - T[p + 1]) * w; oz += (X[p + 2] - T[p + 2]) * w
      }
      this.now[3 * v] = this.outPoint[3 * v] = mp[3 * v] + ox
      this.now[3 * v + 1] = this.outPoint[3 * v + 1] = mp[3 * v + 1] + oy
      this.now[3 * v + 2] = this.outPoint[3 * v + 2] = mp[3 * v + 2] + oz
    }
    // The stored normals carry detail the faces do not: they are kept and turned by what the faces turned.
    this.faceNormals(mp, this.shapeN)
    this.faceNormals(this.now, this.nowN)
    const mn = this.mesh.normal, out = this.outNormal
    for (let v = 0; v < n; v++) {
      const w = 3 * this.weld[v]
      const ax = this.shapeN[w], ay = this.shapeN[w + 1], az = this.shapeN[w + 2]
      const bx = this.nowN[w], by = this.nowN[w + 1], bz = this.nowN[w + 2]
      const mx = mn[3 * v], my = mn[3 * v + 1], mz = mn[3 * v + 2]
      const c = ax * bx + ay * by + az * bz
      if (c < -0.99) { out[3 * v] = -mx; out[3 * v + 1] = -my; out[3 * v + 2] = -mz; continue }
      const qx = ay * bz - az * by, qy = az * bx - ax * bz, qz = ax * by - ay * bx
      const k = (qx * mx + qy * my + qz * mz) / (1 + c)
      // Rodrigues with sin = |axis|, 1/(1+cos)
      unitInto(out, 3 * v, mx * c + (qy * mz - qz * my) + qx * k, my * c + (qz * mx - qx * mz) + qy * k,
        mz * c + (qx * my - qy * mx) + qz * k)
    }
  }

  private faceNormals(pts: Float64Array, into: Float64Array): void {
    into.fill(0)
    const F = this.faces, W = this.weld
    for (let f = 0; f + 2 < F.length; f += 3) {
      const a = 3 * F[f], b = 3 * F[f + 1], c = 3 * F[f + 2]
      const ux = pts[b] - pts[a], uy = pts[b + 1] - pts[a + 1], uz = pts[b + 2] - pts[a + 2]
      const wx = pts[c] - pts[a], wy = pts[c + 1] - pts[a + 1], wz = pts[c + 2] - pts[a + 2]
      const gx = uy * wz - uz * wy, gy = uz * wx - ux * wz, gz = ux * wy - uy * wx
      for (const q of [3 * W[F[f]], 3 * W[F[f + 1]], 3 * W[F[f + 2]]]) { into[q] += gx; into[q + 1] += gy; into[q + 2] += gz }
    }
    for (let i = 0; i < into.length / 3; i++) unitInto(into, 3 * i, into[3 * i], into[3 * i + 1], into[3 * i + 2])
  }

  /** The vertices back in BIND space: skinning them with the same matrices lands exactly on `outPoint`. */
  toBind(pos: Float32Array | Float64Array, nrm: Float32Array | Float64Array): void {
    const m = this.mesh.blend
    const p = [0, 0, 0], q = [0, 0, 0]
    for (let v = 0; v < this.mesh.count; v++) {
      for (let k = 0; k < 3; k++) { p[k] = this.outPoint[3 * v + k]; q[k] = this.outNormal[3 * v + k] }
      clothUnskin(m, v * 12, p, q, pos, nrm, 3 * v)
    }
  }
}

/** The closed borders of a welded mesh: the edges one face uses, joined into rings (in the order of their lowest
 *  particle). */
function borderRings(edges: Map<string, { a: number; b: number; uses: number }>): number[][] {
  const next = new Map<number, number[]>()
  const add = (a: number, b: number) => { const l = next.get(a); if (l) l.push(b); else next.set(a, [b]) }
  for (const e of edges.values()) {
    if (e.uses !== 1) continue
    add(e.a, e.b)
    add(e.b, e.a)
  }
  const rings: number[][] = []
  const done = new Set<number>()
  for (const start of [...next.keys()].sort((a, b) => a - b)) {
    if (done.has(start)) continue
    done.add(start)
    const ring: number[] = []
    const open = [start]
    while (open.length > 0) {
      const at = open.pop()!
      ring.push(at)
      for (const o of next.get(at)!) if (!done.has(o)) { done.add(o); open.push(o) }
    }
    rings.push(ring)
  }
  return rings
}

/** The RMS distance of points from their best plane (smallest eigenvalue of the covariance, closed form). */
function flatness(rest: Float64Array, ids: readonly number[]): number {
  let cx = 0, cy = 0, cz = 0
  for (const i of ids) { cx += rest[3 * i]; cy += rest[3 * i + 1]; cz += rest[3 * i + 2] }
  cx /= ids.length; cy /= ids.length; cz /= ids.length
  let xx = 0, xy = 0, xz = 0, yy = 0, yz = 0, zz = 0
  for (const i of ids) {
    const dx = rest[3 * i] - cx, dy = rest[3 * i + 1] - cy, dz = rest[3 * i + 2] - cz
    xx += dx * dx; xy += dx * dy; xz += dx * dz; yy += dy * dy; yz += dy * dz; zz += dz * dz
  }
  const q0 = (xx + yy + zz) / 3, p1 = xy * xy + xz * xz + yz * yz
  const p2 = (xx - q0) ** 2 + (yy - q0) ** 2 + (zz - q0) ** 2 + 2 * p1
  const s = Math.sqrt(p2 / 6)
  if (s < 1e-12) return 0
  const bx = (xx - q0) / s, by = (yy - q0) / s, bz = (zz - q0) / s, bxy = xy / s, bxz = xz / s, byz = yz / s
  const r = (bx * (by * bz - byz * byz) - bxy * (bxy * bz - byz * bxz) + bxz * (bxy * byz - by * bxz)) / 2
  const phi = Math.acos(Math.min(Math.max(r, -1), 1)) / 3
  const least = q0 + 2 * s * Math.cos(phi + 2 * Math.PI / 3)
  return Math.sqrt(Math.max(0, least) / ids.length)
}
