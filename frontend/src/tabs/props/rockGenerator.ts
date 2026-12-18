import type * as THREE_NS from 'three'
import {
  MeshBuilder, Pixels, clamp, hexToRgb, lerp, mixRgb, mulberry32, normalMapFromHeight, pixelsTexture, scaleRgb,
  subSeed, tileableFbm, v3dot, v3norm, valueNoise3,
  type Rgb, type ThreeModule, type Vec3,
} from './procGen'

/**
 * Procedural ROCK generator (boulder, slab, stone cluster, cliff chunk,
 * pebble pile), the counterpart of `plantGenerator.ts` for what lies on the
 * ground. Built in the browser with three, exported as a full and a low GLB by
 * `RockBuildPanel`; the same function runs in `scripts/smoke_prop_generators.mjs`.
 *
 * One stone is a geodesic sphere (three's `IcosahedronGeometry`, which has
 * 20·(detail+1)² triangles) pushed into shape by a SHAPE FUNCTION of the unit
 * direction: a per-preset ellipsoid, 3-D fractal noise (roughness) and a set
 * of planar cuts (angularity) that leave flat facets and sharp edges. The
 * bottom is cut flat at a preset share of the height and the stone stands on
 * y = 0. The full and the low tier evaluate the same shape function on a fine
 * and a coarse sphere, so the low model is the same rock with fewer facets.
 *
 * Normals are creased at 40° (smooth inside a facet, hard at a cut edge),
 * uvs are a box projection per triangle in metres (tileable maps), and a
 * triangle facing up enough gets the MOSS material (`moss` 0..1). Both
 * materials carry an albedo and a tangent-space normal map painted from the
 * same tileable height field.
 *
 * Scale: the largest horizontal extent of the finished model is exactly
 * `size_m`; the height follows from the preset's proportions.
 */

export type RockPreset = 'boulder' | 'slab' | 'cluster' | 'cliff' | 'pebbles'

export interface RockPresetDef {
  id: RockPreset
  label: string
  defaultSize: number
  defaultColor: string
  defaultRoughness: number
  defaultAngularity: number
}

export const ROCK_PRESETS: readonly RockPresetDef[] = [
  { id: 'boulder', label: 'Boulder', defaultSize: 1.4, defaultColor: '#8a877f', defaultRoughness: 0.45, defaultAngularity: 0.35 },
  { id: 'slab', label: 'Flat slab', defaultSize: 1.8, defaultColor: '#8f8a80', defaultRoughness: 0.3, defaultAngularity: 0.55 },
  { id: 'cluster', label: 'Stone cluster', defaultSize: 1.6, defaultColor: '#858178', defaultRoughness: 0.45, defaultAngularity: 0.45 },
  { id: 'cliff', label: 'Cliff chunk', defaultSize: 2.5, defaultColor: '#7c776e', defaultRoughness: 0.55, defaultAngularity: 0.85 },
  { id: 'pebbles', label: 'Pebble pile', defaultSize: 0.9, defaultColor: '#9a958b', defaultRoughness: 0.15, defaultAngularity: 0.1 },
]

export interface RockParams {
  preset: RockPreset
  seed: number
  /** Largest horizontal extent of the finished model, metres. */
  size_m: number
  /** 0..1: noise amplitude of the surface. */
  roughness: number
  /** 0..1: how many planar cuts and how deep (0 = rounded, 1 = blocky). */
  angularity: number
  color: string
  /** 0..1: how far down the sides moss grows from the top. */
  moss: number
  low?: boolean
}

export interface BuiltRock {
  group: THREE_NS.Group
  triangles: number
  stones: number
  dims: { width_m: number; depth_m: number; height_m: number }
  positions: Float32Array
  texture: Uint8ClampedArray
  dispose: () => void
}

export function rockPresetDef(id: string): RockPresetDef {
  return ROCK_PRESETS.find((p) => p.id === id) ?? ROCK_PRESETS[0]
}

/** The description marker of a variant this generator built; the server
 *  infers the generator type `rock` from it when the key is missing
 *  (`props._infer_variant_generator`). */
export const ROCK_MARKER = '(Procedural Rock)'

/** First guess of the preset from the prop's name and variant description
 *  (English and German words). */
export function inferRockPreset(hint: string): RockPreset {
  const h = hint.toLowerCase()
  for (const def of ROCK_PRESETS) if (h.includes(def.label.toLowerCase())) return def.id
  if (/(pebble|gravel|kies|geröll|scree)/.test(h)) return 'pebbles'
  if (/(slab|platte|flat stone|flagstone)/.test(h)) return 'slab'
  if (/(cliff|crag|klippe|felswand|outcrop)/.test(h)) return 'cliff'
  if (/(cluster|stones|steine|rocks)/.test(h)) return 'cluster'
  return 'boulder'
}

/** One stone of the model: where it stands, its proportions and its detail. */
interface StoneSpec {
  at: Vec3
  radius: number
  scale: Vec3
  yaw: number
  detailFull: number
  detailLow: number
  rough: number
  angular: number
  /** Share of the height cut away at the bottom (the flat base). */
  baseCut: number
  /** Cut normals lean horizontal (cliff: vertical faces) or vertical (slab). */
  cutBias: 'none' | 'vertical' | 'horizontal'
  seed: number
}

/** The stones of a preset (positions in units of the model's radius 1).
 *  Detail levels per tier (triangles = 20·(detail+1)² each):
 *  boulder 11/3 (2880/320), slab 10/3 (2420/320), cliff 12/4 (3380/500),
 *  cluster main 9/3 (2000/320) + 3..5 satellites 5/1 (720/80),
 *  pebble pile 14..22 pebbles 3/1 (320/80) — the low tier keeps every
 *  second pebble (index 0, 2, 4, …). */
function stoneSpecs(p: RockParams): StoneSpec[] {
  const rng = mulberry32(subSeed(p.seed, 'rock:' + p.preset))
  const r = clamp(p.roughness, 0, 1)
  const a = clamp(p.angularity, 0, 1)
  const jitter = (k: number) => 1 + (rng() - 0.5) * k
  const one = (o: Partial<StoneSpec>): StoneSpec => ({
    at: [0, 0, 0], radius: 1, scale: [1, 0.72, 0.88], yaw: rng() * Math.PI * 2, detailFull: 11, detailLow: 3,
    rough: r, angular: a, baseCut: 0.14, cutBias: 'none', seed: subSeed(p.seed, 'stone' + rng()), ...o,
  })
  switch (p.preset) {
    case 'slab':
      return [one({ scale: [1, 0.26 * jitter(0.3), 0.72 * jitter(0.2)], detailFull: 10, baseCut: 0.08, cutBias: 'vertical' })]
    case 'cliff':
      return [one({ scale: [1, 0.95 * jitter(0.2), 0.72 * jitter(0.2)], detailFull: 12, detailLow: 4, baseCut: 0.1, cutBias: 'horizontal' })]
    case 'cluster': {
      const out = [one({ scale: [1, 0.78 * jitter(0.2), 0.9], detailFull: 9 })]
      const n = 3 + Math.floor(rng() * 3)
      for (let i = 0; i < n; i++) {
        const ang = (i / n) * Math.PI * 2 + rng() * 0.7
        const rad = 0.3 + rng() * 0.22
        const dist = 0.95 + rad * 0.6 + rng() * 0.2
        out.push(one({ at: [Math.cos(ang) * dist, 0, Math.sin(ang) * dist], radius: rad,
          scale: [1, 0.62 * jitter(0.4), 0.85 * jitter(0.3)], detailFull: 5, detailLow: 1, baseCut: 0.18 }))
      }
      return out
    }
    case 'pebbles': {
      const out: StoneSpec[] = []
      const n = 14 + Math.floor(rng() * 9)
      for (let i = 0; i < n; i++) {
        const ang = rng() * Math.PI * 2
        const d = Math.sqrt(rng()) * 0.85
        const rad = 0.16 + rng() * 0.13
        // A mound: pebbles near the centre ride higher.
        const lift = (1 - d) * 0.32 * rng()
        out.push(one({ at: [Math.cos(ang) * d, lift, Math.sin(ang) * d], radius: rad,
          scale: [1, 0.55 * jitter(0.3), 0.75 * jitter(0.3)], detailFull: 3, detailLow: 1,
          rough: r * 0.5, angular: a * 0.5, baseCut: 0.22 }))
      }
      return out
    }
    default:
      return [one({ scale: [1, 0.7 * jitter(0.25), 0.86 * jitter(0.15)] })]
  }
}

interface Shape {
  apply(dir: Vec3): Vec3
}

/** The shape function of one stone (unit direction → local point). */
function stoneShape(s: StoneSpec): Shape {
  const noise = valueNoise3(subSeed(s.seed, 'noise'))
  const rng = mulberry32(subSeed(s.seed, 'cuts'))
  const cuts: { n: Vec3; d: number }[] = []
  const count = Math.round(lerp(1, 13, s.angular))
  for (let i = 0; i < count; i++) {
    let n: Vec3 = v3norm([rng() * 2 - 1, rng() * 2 - 1, rng() * 2 - 1])
    if (s.cutBias === 'horizontal') n = v3norm([n[0], n[1] * 0.35, n[2]])
    if (s.cutBias === 'vertical') n = v3norm([n[0] * 0.5, n[1] * 1.6, n[2] * 0.5])
    cuts.push({ n, d: lerp(0.97, 0.62, s.angular * (0.45 + rng() * 0.55)) })
  }
  const amp = 0.04 + s.rough * 0.26
  const cy = Math.cos(s.yaw), sy = Math.sin(s.yaw)
  return {
    apply(dir: Vec3): Vec3 {
      const f1 = noise(dir[0] * 1.6 + 11, dir[1] * 1.6 + 23, dir[2] * 1.6 + 5)
      const f2 = noise(dir[0] * 4.1 + 31, dir[1] * 4.1 + 7, dir[2] * 4.1 + 19)
      const f3 = noise(dir[0] * 9.3 + 3, dir[1] * 9.3 + 41, dir[2] * 9.3 + 13)
      const rad = 1 + amp * ((f1 - 0.5) * 1.4 + (f2 - 0.5) * 0.6 + (f3 - 0.5) * 0.25)
      let p: Vec3 = [dir[0] * rad, dir[1] * rad, dir[2] * rad]
      for (const c of cuts) {
        const over = v3dot(p, c.n) - c.d
        if (over > 0) p = [p[0] - c.n[0] * over, p[1] - c.n[1] * over, p[2] - c.n[2] * over]
      }
      p = [p[0] * s.scale[0], p[1] * s.scale[1], p[2] * s.scale[2]]
      return [p[0] * cy - p[2] * sy, p[1], p[0] * sy + p[2] * cy]
    },
  }
}

/** Geodesic sphere directions, welded (shared vertices, indexed triangles). */
function sphere(THREE: ThreeModule, detail: number): { dirs: Vec3[]; tris: number[] } {
  const g = new THREE.IcosahedronGeometry(1, detail)
  const pos = g.getAttribute('position')
  const key = (i: number) => [pos.getX(i), pos.getY(i), pos.getZ(i)].map((v) => Math.round(v * 1e5)).join(',')
  const map = new Map<string, number>()
  const dirs: Vec3[] = []
  const tris: number[] = []
  for (let i = 0; i < pos.count; i++) {
    const k = key(i)
    let id = map.get(k)
    if (id === undefined) {
      id = dirs.length
      map.set(k, id)
      dirs.push(v3norm([pos.getX(i), pos.getY(i), pos.getZ(i)]))
    }
    tris.push(id)
  }
  g.dispose()
  return { dirs, tris }
}

const CREASE = Math.cos((40 * Math.PI) / 180)

/** Add one shaped stone to the builder: flat base, creased normals, box uvs,
 *  slot 0 = rock, slot 1 = moss. */
function addStone(THREE: ThreeModule, mb: MeshBuilder, s: StoneSpec, low: boolean, uvScale: number, moss: number,
  mossNoise: (x: number, y: number, z: number) => number): void {
  const { dirs, tris } = sphere(THREE, low ? s.detailLow : s.detailFull)
  const shape = stoneShape(s)
  const pts = dirs.map((d) => shape.apply(d))
  let minY = Infinity, maxY = -Infinity
  for (const p of pts) { minY = Math.min(minY, p[1]); maxY = Math.max(maxY, p[1]) }
  const cut = minY + (maxY - minY) * s.baseCut
  for (const p of pts) {
    if (p[1] < cut) p[1] = cut
    p[0] = p[0] * s.radius + s.at[0]
    p[1] = (p[1] - cut) * s.radius + s.at[1]
    p[2] = p[2] * s.radius + s.at[2]
  }
  // Face normals, then per corner the average of the adjacent faces within
  // the crease angle (hard edges at the planar cuts and the base).
  const faceN: Vec3[] = []
  const adj: number[][] = dirs.map(() => [])
  for (let f = 0; f < tris.length / 3; f++) {
    const a = pts[tris[f * 3]], b = pts[tris[f * 3 + 1]], c = pts[tris[f * 3 + 2]]
    const n = v3norm([
      (b[1] - a[1]) * (c[2] - a[2]) - (b[2] - a[2]) * (c[1] - a[1]),
      (b[2] - a[2]) * (c[0] - a[0]) - (b[0] - a[0]) * (c[2] - a[2]),
      (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]),
    ])
    faceN.push(n)
    for (let k = 0; k < 3; k++) adj[tris[f * 3 + k]].push(f)
  }
  for (let f = 0; f < faceN.length; f++) {
    const fn = faceN[f]
    const ids: number[] = []
    // Box projection: the dominant axis of the face picks the plane.
    const ax = Math.abs(fn[0]), ay = Math.abs(fn[1]), az = Math.abs(fn[2])
    for (let k = 0; k < 3; k++) {
      const vi = tris[f * 3 + k]
      const p = pts[vi]
      let n: Vec3 = [0, 0, 0]
      for (const g of adj[vi]) {
        const gn = faceN[g]
        if (v3dot(gn, fn) >= CREASE) n = [n[0] + gn[0], n[1] + gn[1], n[2] + gn[2]]
      }
      const u = ay >= ax && ay >= az ? p[0] : ax >= az ? p[2] : p[0]
      const v = ay >= ax && ay >= az ? p[2] : p[1]
      ids.push(mb.vertex(p, n, u / uvScale, -v / uvScale))
    }
    const c = [0, 1, 2].map((k) => pts[tris[f * 3 + k]])
    const ctr: Vec3 = [(c[0][0] + c[1][0] + c[2][0]) / 3, (c[0][1] + c[1][1] + c[2][1]) / 3, (c[0][2] + c[1][2] + c[2][2]) / 3]
    const wobble = (mossNoise(ctr[0] * 3, ctr[1] * 3, ctr[2] * 3) - 0.5) * 0.5
    const mossy = moss > 0.02 && fn[1] + wobble > 1 - moss * 1.35
    mb.tri(ids[0], ids[1], ids[2], mossy ? 1 : 0)
  }
}

/** Tileable height field + albedo of the rock (`moss` = false) or of the
 *  mossy rock (patches of moss over the same stone). */
function paintRock(seed: number, size: number, colour: Rgb, rough: number, mossy: boolean): { albedo: Pixels; normal: Pixels } {
  const big = tileableFbm(subSeed(seed, 'big'), size, 4, 5)
  const grain = tileableFbm(subSeed(seed, 'grain'), size, 32, 3)
  const vein = tileableFbm(subSeed(seed, 'vein'), size, 3, 4)
  const vein2 = tileableFbm(subSeed(seed, 'vein2'), size, 6, 3)
  const veinMask = tileableFbm(subSeed(seed, 'veinmask'), size, 3, 2)
  const tint = tileableFbm(subSeed(seed, 'tint'), size, 2, 3)
  const mossF = tileableFbm(subSeed(seed, 'moss'), size, 6, 4)
  const height = new Float32Array(size * size)
  const albedo = new Pixels(size, size)
  const dark = scaleRgb(colour, 0.55)
  const light = mixRgb(colour, [235, 230, 220], 0.25)
  const mossC: Rgb = [56, 78, 30]
  const mossL: Rgb = [98, 122, 44]
  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      const b = big(x, y), g = grain(x, y)
      // Cracks: thin valleys where a vein noise crosses 0.5, only in some
      // regions (the mask) so they read as fractures, not as a contour map.
      const mask = clamp((veinMask(x, y) - 0.5) * 5, 0, 1)
      const crack = mask * Math.max(Math.max(0, 1 - Math.abs(vein(x, y) - 0.5) * 70), 0.6 * Math.max(0, 1 - Math.abs(vein2(x, y) - 0.5) * 90))
      let h = b * 0.7 + g * 0.3 - crack * 0.3
      const warm = mixRgb(scaleRgb(colour, 1), [colour[0] * 1.08, colour[1] * 1.0, colour[2] * 0.9], clamp((tint(x, y) - 0.4) * 3, 0, 1))
      let c = mixRgb(scaleRgb(warm, 0.62), mixRgb(warm, light, 0.3), clamp(b * 1.2 - 0.1 + (g - 0.5) * 0.6, 0, 1))
      c = mixRgb(c, scaleRgb(dark, 0.7), crack * 0.55)
      // Lichen-like light specks.
      if (g > 0.78) c = mixRgb(c, light, (g - 0.78) * 3)
      if (mossy) {
        const m = mossF(x, y) + (g - 0.5) * 0.35
        const cover = clamp((m - 0.36) * 4, 0, 1)
        if (cover > 0) {
          const mc = mixRgb(mossC, mossL, clamp(g * 1.3 - 0.2, 0, 1))
          c = mixRgb(c, mc, cover)
          h = lerp(h, 0.55 + g * 0.35, cover)
        }
      }
      height[y * size + x] = h
      const i = (y * size + x) * 4
      albedo.data[i] = c[0]; albedo.data[i + 1] = c[1]; albedo.data[i + 2] = c[2]; albedo.data[i + 3] = 255
    }
  }
  return { albedo, normal: normalMapFromHeight(height, size, (1.5 + rough * 4) * (size / 256)) }
}

export function buildRock(THREE: ThreeModule, params: RockParams): BuiltRock {
  const p: RockParams = {
    ...params,
    seed: Math.max(0, Math.floor(params.seed)),
    size_m: clamp(params.size_m, 0.05, 30),
    roughness: clamp(params.roughness, 0, 1),
    angularity: clamp(params.angularity, 0, 1),
    moss: clamp(params.moss, 0, 1),
  }
  const low = !!p.low
  const specs = stoneSpecs(p).filter((_, i) => !(low && p.preset === 'pebbles' && i % 2 === 1))
  const mb = new MeshBuilder()
  const mossNoise = valueNoise3(subSeed(p.seed, 'mossmask'))
  // uvs in metres of the FINISHED model: the stones are built at radius ~1,
  // so one texture repeat spans ~0.9 m of a 1.4 m boulder.
  const repeatM = clamp(p.size_m * 0.55, 0.25, 4)
  const unitToM = p.size_m / 2.4
  for (const s of specs) addStone(THREE, mb, s, low, repeatM / unitToM, p.moss, mossNoise)
  // Stand on y = 0 and scale to the requested horizontal extent.
  const bb = mb.bounds()
  const extent = Math.max(bb.max[0] - bb.min[0], bb.max[2] - bb.min[2])
  const k = p.size_m / Math.max(1e-6, extent)
  mb.transform(k, -bb.min[1] * k)
  // Re-centre horizontally on the bounding box.
  const cb = mb.bounds()
  const cx = (cb.max[0] + cb.min[0]) / 2, cz = (cb.max[2] + cb.min[2]) / 2
  for (let i = 0; i < mb.pos.length; i += 3) { mb.pos[i] -= cx; mb.pos[i + 2] -= cz }
  const fb = mb.bounds()
  const dims = {
    width_m: Math.round((fb.max[0] - fb.min[0]) * 1000) / 1000,
    depth_m: Math.round((fb.max[2] - fb.min[2]) * 1000) / 1000,
    height_m: Math.round((fb.max[1] - fb.min[1]) * 1000) / 1000,
  }
  const geom = mb.toGeometry(THREE)
  const colour = hexToRgb(p.color, hexToRgb(rockPresetDef(p.preset).defaultColor))
  const texSize = low ? 256 : 512
  const rock = paintRock(p.seed, texSize, colour, p.roughness, false)
  const textures: THREE_NS.Texture[] = [
    pixelsTexture(THREE, rock.albedo, { srgb: true, repeat: true, name: 'rock_albedo' }),
    pixelsTexture(THREE, rock.normal, { srgb: false, repeat: true, name: 'rock_normal' }),
  ]
  // The maps are written in glTF's convention (+Y up, no tangents stored).
  // three reads a tangent-less normal map with the green channel the other
  // way round (GLTFLoader negates normalScale.y on import), so the material
  // carries y = -1: the viewer shades it right and GLTFExporter writes the
  // map unchanged (its green flip only runs for normalScale.y > 0).
  const normalScale = new THREE.Vector2(1, -1)
  const mats: THREE_NS.MeshStandardMaterial[] = [new THREE.MeshStandardMaterial({
    name: 'rock_' + p.preset, map: textures[0], normalMap: textures[1], normalScale, roughness: 0.92, metalness: 0,
  })]
  if (mb.idx.length > 1 && mb.idx[1].length) {
    const moss = paintRock(subSeed(p.seed, 'mossy'), texSize, colour, p.roughness, true)
    textures.push(
      pixelsTexture(THREE, moss.albedo, { srgb: true, repeat: true, name: 'rock_moss_albedo' }),
      pixelsTexture(THREE, moss.normal, { srgb: false, repeat: true, name: 'rock_moss_normal' }),
    )
    mats.push(new THREE.MeshStandardMaterial({
      name: 'rock_' + p.preset + '_moss', map: textures[2], normalMap: textures[3], normalScale, roughness: 1, metalness: 0,
    }))
  }
  const mesh = new THREE.Mesh(geom, mats.length > 1 ? mats : mats[0])
  mesh.name = 'rock_' + p.preset
  const group = new THREE.Group()
  group.name = 'rock_' + p.preset
  group.add(mesh)
  return {
    group,
    triangles: mb.triangles,
    stones: specs.length,
    dims,
    positions: new Float32Array(mb.pos),
    texture: rock.albedo.data,
    dispose: () => { geom.dispose(); for (const m of mats) m.dispose(); for (const t of textures) t.dispose() },
  }
}
