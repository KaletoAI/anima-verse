import type * as THREE_NS from 'three'
import {
  MeshBuilder, Pixels, adjustRgb, clamp, hexToRgb, lerp, mixRgb, mulberry32, pixelsTexture, scaleRgb, subSeed, valueNoise3,
  v3add, v3cross, v3dot, v3norm, v3perp, v3rotate, v3scale, v3sub,
  type Rgb, type ThreeModule, type Vec3,
} from './procGen'

/**
 * Procedural PLANT generator (bushes, shrubs, ferns, flower clumps, grass and
 * reed clumps, dry shrubs) — the small-vegetation counterpart of the tree
 * builder. Everything is built in the browser with three and exported as a
 * full and a low GLB by `PlantBuildPanel`; the very same function runs in the
 * node smoke `scripts/smoke_prop_generators.mjs`.
 *
 * Geometry: woody stems are tubes, foliage is leaf cards (bent quads) and
 * blade strips. Everything shares ONE alpha-cut, double-sided material with a
 * 2×2 texture atlas painted procedurally: tile 0 light foliage, tile 1 dark
 * (inner) foliage, tile 2 the accent (flower head, seed plume, cattail, dry
 * leaves), tile 3 opaque bark. Foliage normals are bent towards the outside of
 * the plant's volume (a sphere/box gradient, or "up" for blades) so the clump
 * shades softly as one mass instead of a pile of flat cards.
 *
 * Card counts follow fixed formulas of the density (see each preset), so the
 * triangle count of a build is known in advance; only placement is random.
 * The model is built at unit height and scaled at the end so its bounding box
 * height is exactly `size_m` with the base at y = 0.
 */

export type PlantPreset = 'bush' | 'hedge' | 'fern' | 'flowers' | 'grass' | 'reed' | 'dry_shrub'
export type PlantSeason = 'default' | 'spring' | 'summer' | 'autumn' | 'winter'

export interface PlantPresetDef {
  id: PlantPreset
  label: string
  defaultSize: number
  leaf: string
  leaf2: string
  flower: string
  /** Has an accent (flower, plume, cattail) whose colour the panel offers. */
  usesFlowerColour: boolean
}

export const PLANT_PRESETS: readonly PlantPresetDef[] = [
  { id: 'bush', label: 'Round leafy bush', defaultSize: 1.2, leaf: '#4f7a2e', leaf2: '#7da443', flower: '#f2f0e6', usesFlowerColour: false },
  { id: 'hedge', label: 'Hedge-like shrub', defaultSize: 1.4, leaf: '#35592a', leaf2: '#5c8236', flower: '#f2f0e6', usesFlowerColour: false },
  { id: 'fern', label: 'Fern', defaultSize: 0.7, leaf: '#4c8a32', leaf2: '#86b54a', flower: '#f2f0e6', usesFlowerColour: false },
  { id: 'flowers', label: 'Flower clump', defaultSize: 0.5, leaf: '#4e7f31', leaf2: '#7aa848', flower: '#d8433c', usesFlowerColour: true },
  { id: 'grass', label: 'Tall grass clump', defaultSize: 0.9, leaf: '#6b8f3a', leaf2: '#a9b766', flower: '#cdbb84', usesFlowerColour: true },
  { id: 'reed', label: 'Reed clump', defaultSize: 1.8, leaf: '#5d7f3c', leaf2: '#8ea05a', flower: '#5a3b22', usesFlowerColour: true },
  { id: 'dry_shrub', label: 'Dead / dry shrub', defaultSize: 1.0, leaf: '#8a6a3c', leaf2: '#a88a55', flower: '#f2f0e6', usesFlowerColour: false },
]

export const PLANT_SEASONS: readonly { id: PlantSeason; label: string }[] = [
  { id: 'default', label: 'As coloured' },
  { id: 'spring', label: 'Spring (fresh green)' },
  { id: 'summer', label: 'Summer (deep green)' },
  { id: 'autumn', label: 'Autumn (yellow-red)' },
  { id: 'winter', label: 'Winter (bare / dry)' },
]

export interface PlantParams {
  preset: PlantPreset
  seed: number
  /** Height of the finished model in metres (bounding box). */
  size_m: number
  /** Fullness 0..1: how many leaf cards / blades / fronds. */
  density: number
  leaf_color: string
  leaf_color2: string
  flower_color: string
  season: PlantSeason
  low?: boolean
}

export interface BuiltPlant {
  group: THREE_NS.Group
  triangles: number
  /** Leaf cards + blade strips + fronds (the foliage elements). */
  cards: number
  dims: { width_m: number; depth_m: number; height_m: number }
  /** The raw buffers, for the smoke's determinism check. */
  positions: Float32Array
  texture: Uint8ClampedArray
  dispose: () => void
}

export function plantPresetDef(id: string): PlantPresetDef {
  return PLANT_PRESETS.find((p) => p.id === id) ?? PLANT_PRESETS[0]
}

/** The description marker of a variant this generator built; the server
 *  infers the generator type `plant` from it when the key is missing
 *  (`props._infer_variant_generator`). */
export const PLANT_MARKER = '(Procedural Plant)'

/** First guess of the preset from the prop's name and variant description
 *  (English and German words). */
export function inferPlantPreset(hint: string): PlantPreset {
  const h = hint.toLowerCase()
  for (const def of PLANT_PRESETS) if (h.includes(def.label.toLowerCase())) return def.id
  if (/(fern|farn)/.test(h)) return 'fern'
  if (/(reed|schilf|cattail|rohrkolben|bulrush|binse)/.test(h)) return 'reed'
  if (/(flower|blume|blüte|bloom)/.test(h)) return 'flowers'
  if (/(grass|gras|tussock|halm)/.test(h)) return 'grass'
  if (/(dead|dry|withered|tot|trocken|dürr|verdorrt)/.test(h)) return 'dry_shrub'
  if (/(hedge|hecke|box|buchs|privet|liguster)/.test(h)) return 'hedge'
  return 'bush'
}

// ── Palette ─────────────────────────────────────────────────────────────

interface Palette {
  leaf: Rgb
  leaf2: Rgb
  flower: Rgb
  bark: Rgb
  /** Autumn: every leaf picks one of these instead of leaf/leaf2. */
  autumn: Rgb[] | null
  /** Winter: the deciduous presets lose their foliage. */
  bare: boolean
  /** Winter: grass/fern/flower foliage turns to straw. */
  dry: boolean
}

const STRAW: Rgb = [178, 152, 100]
const STRAW_DARK: Rgb = [132, 104, 66]

function palette(p: PlantParams): Palette {
  const leaf = hexToRgb(p.leaf_color, hexToRgb(plantPresetDef(p.preset).leaf))
  const leaf2 = hexToRgb(p.leaf_color2, hexToRgb(plantPresetDef(p.preset).leaf2))
  const flower = hexToRgb(p.flower_color, hexToRgb(plantPresetDef(p.preset).flower))
  const bark: Rgb = p.preset === 'dry_shrub' ? [104, 92, 80] : [92, 72, 52]
  const base: Palette = { leaf, leaf2, flower, bark, autumn: null, bare: false, dry: false }
  switch (p.season) {
    case 'spring':
      return { ...base, leaf: adjustRgb(mixRgb(leaf, [128, 186, 64], 0.35), 1.08, 1.1), leaf2: adjustRgb(mixRgb(leaf2, [176, 214, 92], 0.35), 1.08, 1.1) }
    case 'summer':
      return { ...base, leaf: adjustRgb(leaf, 0.9, 1.08), leaf2: adjustRgb(leaf2, 0.92, 1.05) }
    case 'autumn':
      if (p.preset === 'hedge') return { ...base, leaf: mixRgb(leaf, [120, 92, 40], 0.3), leaf2: mixRgb(leaf2, [170, 120, 50], 0.4) }
      if (p.preset === 'grass' || p.preset === 'reed') {
        return { ...base, leaf: mixRgb(leaf, STRAW, 0.6), leaf2: mixRgb(leaf2, [206, 180, 112], 0.75) }
      }
      if (p.preset === 'fern') return { ...base, leaf: mixRgb(leaf, [168, 118, 46], 0.6), leaf2: mixRgb(leaf2, [196, 150, 60], 0.65) }
      return { ...base, autumn: [[201, 130, 31], [212, 161, 42], [181, 68, 29], [143, 47, 24], mixRgb(leaf, [201, 130, 31], 0.4)] }
    case 'winter':
      if (p.preset === 'hedge') return { ...base, leaf: adjustRgb(leaf, 0.72, 0.7), leaf2: adjustRgb(leaf2, 0.75, 0.7) }
      if (p.preset === 'bush' || p.preset === 'dry_shrub') return { ...base, bare: true, leaf: [120, 92, 60], leaf2: [146, 112, 72] }
      return { ...base, dry: true, leaf: STRAW_DARK, leaf2: STRAW, flower: [120, 96, 70] }
    default:
      return base
  }
}

// ── Atlas painting ──────────────────────────────────────────────────────

/** Tile i of the 2×2 atlas: its pixel rectangle. */
function tileRect(size: number, tile: number): [number, number, number, number] {
  const t = size / 2
  const x0 = (tile % 2) * t, y0 = Math.floor(tile / 2) * t
  return [x0, y0, x0 + t, y0 + t]
}

/** uv of tile-local (s, t), both 0..1, t = 0 at the top of the tile. A half
 *  texel inset keeps bilinear filtering inside the tile. */
function tileUv(size: number, tile: number, s: number, t: number): [number, number] {
  const inset = 1.5 / size
  const u0 = (tile % 2) * 0.5, v0 = Math.floor(tile / 2) * 0.5
  return [u0 + inset + clamp(s, 0, 1) * (0.5 - 2 * inset), v0 + inset + clamp(t, 0, 1) * (0.5 - 2 * inset)]
}

type Painter = (px: Pixels, rect: [number, number, number, number], rng: () => number) => void

function at(rect: [number, number, number, number], s: number, t: number): [number, number] {
  return [rect[0] + s * (rect[2] - rect[0]), rect[1] + t * (rect[3] - rect[1])]
}

/** A pointed leaf outline (lens with a little asymmetry) from base to tip. */
function leafOutline(bx: number, by: number, tx: number, ty: number, width: number, round: number): [number, number][] {
  const dx = tx - bx, dy = ty - by
  const len = Math.hypot(dx, dy) || 1
  const nx = -dy / len, ny = dx / len
  const pts: [number, number][] = []
  const n = 12
  for (let i = 0; i <= n; i++) {
    const t = i / n
    const w = Math.pow(Math.sin(Math.PI * Math.pow(t, round)), 0.85) * width / 2
    pts.push([bx + dx * t + nx * w, by + dy * t + ny * w])
  }
  for (let i = n - 1; i > 0; i--) {
    const t = i / n
    const w = Math.pow(Math.sin(Math.PI * Math.pow(t, round)), 0.85) * width / 2
    pts.push([bx + dx * t - nx * w, by + dy * t - ny * w])
  }
  return pts
}

function leafColour(pal: Palette, rng: () => number, dark: boolean): Rgb {
  let c: Rgb
  if (pal.autumn) c = pal.autumn[Math.floor(rng() * pal.autumn.length)]
  else c = mixRgb(pal.leaf, pal.leaf2, rng() * 0.8)
  return scaleRgb(c, (dark ? 0.7 : 0.92) + rng() * 0.22)
}

/** Many leaves on a forked twig, filling the tile: the bush / hedge card. */
function paintLeafCluster(pal: Palette, dark: boolean, leaves: number, leafLen: number, leafW: number, round: number): Painter {
  return (px, rect, rng) => {
    const tw = (rect[2] - rect[0])
    const twig = scaleRgb(pal.bark, 0.9)
    const [b0x, b0y] = at(rect, 0.5, 0.97)
    const [b1x, b1y] = at(rect, 0.5 + (rng() - 0.5) * 0.1, 0.45)
    px.stroke(b0x, b0y, b1x, b1y, tw * 0.02, tw * 0.01, twig, 1, rect)
    for (let i = 0; i < leaves; i++) {
      // Leaves sit on a disc around the twig top and along the twig.
      const ang = rng() * Math.PI * 2
      const rr = Math.sqrt(rng()) * 0.3
      const cs = 0.5 + Math.cos(ang) * rr
      const ct = 0.47 + Math.sin(ang) * rr * 0.9
      const dir = ang + (rng() - 0.5) * 0.9
      const len = leafLen * (0.75 + rng() * 0.5)
      const [bx, by] = at(rect, cs - Math.cos(dir) * len * 0.15, ct - Math.sin(dir) * len * 0.15)
      const [tx, ty] = at(rect, clamp(cs + Math.cos(dir) * len, 0.04, 0.96), clamp(ct + Math.sin(dir) * len, 0.04, 0.96))
      const col = leafColour(pal, rng, dark)
      const w = leafW * tw * (0.8 + rng() * 0.4)
      const outline = leafOutline(bx, by, tx, ty, w, round)
      // A slight gradient across the leaf (lit side / shaded side).
      const shade = (x: number, y: number): Rgb => {
        const side = ((x - bx) * -(ty - by) + (y - by) * (tx - bx)) / (Math.hypot(tx - bx, ty - by) * w + 1e-6)
        return scaleRgb(col, 1 + clamp(side, -1, 1) * 0.12)
      }
      px.polygon(outline, shade, 1, rect)
      px.stroke(bx, by, lerp(bx, tx, 0.85), lerp(by, ty, 0.85), Math.max(1, w * 0.09), 0.6, scaleRgb(col, 1.22), 0.55, rect)
    }
  }
}

/** Two or three grass blades side by side, base at the bottom of the tile. */
function paintBlades(pal: Palette, count: number, dark: boolean): Painter {
  return (px, rect, rng) => {
    const tw = rect[2] - rect[0]
    for (let b = 0; b < count; b++) {
      const cx = (b + 0.5) / count + (rng() - 0.5) * 0.06
      const top = 0.02 + rng() * 0.25
      const lean = (rng() - 0.5) * 0.12
      const halfW = (0.42 / count) * (0.75 + rng() * 0.3)
      const base = scaleRgb(dark ? mixRgb(pal.leaf, STRAW_DARK, 0.15) : pal.leaf, dark ? 0.68 : 0.82)
      const tip = dark ? mixRgb(pal.leaf2, STRAW, 0.35) : pal.leaf2
      const pts: [number, number][] = []
      const n = 14
      for (let i = 0; i <= n; i++) {
        const t = i / n // 0 = base
        const w = halfW * Math.pow(1 - t, 0.55)
        const y = lerp(0.99, top, t)
        pts.push(at(rect, cx - w + lean * t * t, y))
      }
      for (let i = n; i >= 0; i--) {
        const t = i / n
        const w = halfW * Math.pow(1 - t, 0.55)
        const y = lerp(0.99, top, t)
        pts.push(at(rect, cx + w + lean * t * t, y))
      }
      const [, y0] = at(rect, 0, 0.99)
      const [, y1] = at(rect, 0, top)
      const shade = (x: number, y: number): Rgb => {
        const t = clamp((y0 - y) / (y0 - y1 + 1e-6), 0, 1)
        const c = mixRgb(base, tip, Math.pow(t, 0.8))
        const across = Math.abs(((x - rect[0]) / tw) - (cx + lean * t * t)) / (halfW + 1e-6)
        return scaleRgb(c, 1.08 - across * 0.18)
      }
      px.polygon(pts, shade, 1, rect)
      const [mx0, my0] = at(rect, cx, 0.98)
      const [mx1, my1] = at(rect, cx + lean * 0.8, lerp(0.99, top, 0.85))
      px.stroke(mx0, my0, mx1, my1, Math.max(1, tw * 0.006), 0.5, scaleRgb(tip, 1.15), 0.5, rect)
    }
  }
}

/** A pinnate fern frond: rachis from the bottom to the top of the tile. */
function paintFrond(pal: Palette, dark: boolean): Painter {
  return (px, rect, rng) => {
    const tw = rect[2] - rect[0]
    const rachis = scaleRgb(mixRgb(pal.leaf, pal.bark, 0.35), dark ? 0.7 : 0.9)
    const [r0x, r0y] = at(rect, 0.5, 0.995)
    const [r1x, r1y] = at(rect, 0.5, 0.02)
    px.stroke(r0x, r0y, r1x, r1y, tw * 0.018, tw * 0.004, rachis, 1, rect)
    const pairs = 16
    for (let k = 0; k < pairs; k++) {
      const t = 0.12 + (k / pairs) * 0.86 // 0 = base, 1 = tip
      const y = lerp(0.97, 0.03, t)
      const len = 0.47 * Math.sin(Math.PI * Math.min(1, 0.18 + t * 0.92)) * (0.9 + rng() * 0.15)
      if (len < 0.03) continue
      for (const side of [-1, 1]) {
        const col = leafColour(pal, rng, dark)
        const ang = side * (1.2 + (rng() - 0.5) * 0.12)
        const [bx, by] = at(rect, 0.5, y)
        const tx = bx + Math.sin(ang) * len * tw
        const ty = by - Math.cos(ang) * len * tw * 0.4
        const pts = leafOutline(bx, by, tx, ty, tw * len * 0.15, 0.75)
        px.polygon(pts, col, 1, rect)
        // Lobes: a saw-tooth edge suggested by darker notches.
        for (let l = 1; l < 6; l++) {
          const f = l / 6
          const lx = lerp(bx, tx, f), ly = lerp(by, ty, f)
          px.stroke(lx, ly, lx + side * tw * 0.006, ly + tw * 0.012, 1, 0.6, scaleRgb(col, 0.7), 0.6, rect)
        }
        px.stroke(bx, by, lerp(bx, tx, 0.9), lerp(by, ty, 0.9), 1, 0.5, scaleRgb(col, 1.2), 0.5, rect)
      }
    }
  }
}

function paintFlower(pal: Palette, petals: number): Painter {
  return (px, rect, rng) => {
    const tw = rect[2] - rect[0]
    const [cx, cy] = at(rect, 0.5, 0.5)
    const pr = tw * 0.42
    for (let layer = 0; layer < 2; layer++) {
      for (let i = 0; i < petals; i++) {
        const a = (i / petals) * Math.PI * 2 + layer * (Math.PI / petals) + (rng() - 0.5) * 0.15
        const len = pr * (layer ? 0.7 : 1) * (0.88 + rng() * 0.12)
        const col = scaleRgb(pal.flower, (layer ? 1.08 : 0.92) + rng() * 0.08)
        const tx = cx + Math.cos(a) * len, ty = cy + Math.sin(a) * len
        const pts = leafOutline(cx, cy, tx, ty, len * 0.62, 1.1)
        const shade = (x: number, y: number): Rgb => {
          const d = Math.hypot(x - cx, y - cy) / len
          return scaleRgb(col, 0.78 + 0.3 * clamp(d, 0, 1))
        }
        px.polygon(pts, shade, 1, rect)
      }
    }
    const heart: Rgb = adjustRgb(mixRgb([232, 186, 40], pal.flower, 0.15), 1, 1.1)
    px.ellipse(cx, cy, tw * 0.1, tw * 0.1, 0, heart, 1, rect)
    for (let i = 0; i < 14; i++) {
      const a = rng() * Math.PI * 2, r = rng() * tw * 0.08
      px.ellipse(cx + Math.cos(a) * r, cy + Math.sin(a) * r, 1.4, 1.4, 0, scaleRgb(heart, 0.6), 0.8, rect)
    }
  }
}

/** A grass seed plume on its stalk (stalk at the bottom of the tile). */
function paintPlume(pal: Palette): Painter {
  return (px, rect, rng) => {
    const tw = rect[2] - rect[0]
    const stalk = scaleRgb(mixRgb(pal.leaf, STRAW, 0.4), 0.85)
    const [sx0, sy0] = at(rect, 0.5, 0.995)
    const [sx1, sy1] = at(rect, 0.5, 0.04)
    px.stroke(sx0, sy0, sx1, sy1, tw * 0.008, tw * 0.005, stalk, 1, rect)
    const plume = pal.flower
    for (let i = 0; i < 120; i++) {
      const t = rng()
      const y = lerp(0.48, 0.05, t)
      const spread = 0.16 * Math.sin(Math.PI * Math.min(1, t * 1.1 + 0.05))
      const side = rng() < 0.5 ? -1 : 1
      const len = spread * (0.5 + rng() * 0.5)
      const [bx, by] = at(rect, 0.5, y)
      const tx = bx + side * len * tw, ty = by - len * tw * 0.6
      px.stroke(bx, by, tx, ty, tw * 0.007, tw * 0.002, scaleRgb(plume, 0.95 + rng() * 0.3), 0.9, rect)
    }
  }
}

/** Cattail head: opaque brown velvet (wrapped round a tube). */
function paintCattail(pal: Palette): Painter {
  return (px, rect, rng) => {
    const tw = rect[2] - rect[0]
    px.polygon([at(rect, 0, 0), at(rect, 1, 0), at(rect, 1, 1), at(rect, 0, 1)], pal.flower, 1, rect)
    for (let i = 0; i < 700; i++) {
      const [x, y] = at(rect, rng(), rng())
      px.ellipse(x, y, tw * 0.012, tw * 0.02, rng() * 3, scaleRgb(pal.flower, 0.7 + rng() * 0.6), 0.6, rect)
    }
  }
}

/** Opaque bark: streaky along v (the stem direction). */
function paintBark(pal: Palette): Painter {
  return (px, rect, rng) => {
    const tw = rect[2] - rect[0]
    px.polygon([at(rect, 0, 0), at(rect, 1, 0), at(rect, 1, 1), at(rect, 0, 1)], pal.bark, 1, rect)
    for (let i = 0; i < 90; i++) {
      const s = rng(), t0 = rng(), len = 0.1 + rng() * 0.4
      const [x0, y0] = at(rect, s, t0)
      const [x1, y1] = at(rect, s + (rng() - 0.5) * 0.04, Math.min(1, t0 + len))
      px.stroke(x0, y0, x1, y1, tw * (0.01 + rng() * 0.03), tw * 0.008, scaleRgb(pal.bark, 0.6 + rng() * 0.6), 0.55, rect)
    }
  }
}

/** A few curled dry leaves on a twig (winter bush, dry shrub). */
function paintDryLeaves(pal: Palette): Painter {
  const dry: Palette = { ...pal, autumn: [[138, 98, 52], [160, 118, 62], [112, 80, 46], [176, 140, 84]] }
  return paintLeafCluster(dry, false, 9, 0.2, 0.12, 0.9)
}

interface AtlasPlan { tiles: [Painter, Painter, Painter, Painter] }

function atlasPlan(p: PlantParams, pal: Palette): AtlasPlan {
  const bark = paintBark(pal)
  switch (p.preset) {
    case 'bush':
      return { tiles: [paintLeafCluster(pal, false, 30, 0.17, 0.11, 1), paintLeafCluster(pal, true, 30, 0.17, 0.11, 1), paintDryLeaves(pal), bark] }
    case 'hedge':
      return { tiles: [paintLeafCluster(pal, false, 46, 0.12, 0.08, 1.15), paintLeafCluster(pal, true, 46, 0.12, 0.08, 1.15), paintDryLeaves(pal), bark] }
    case 'fern':
      return { tiles: [paintFrond(pal, false), paintFrond(pal, true), paintDryLeaves(pal), bark] }
    case 'flowers':
      return { tiles: [paintBlades(pal, 3, false), paintBlades(pal, 3, true), paintFlower(pal, 6), bark] }
    case 'grass':
      return { tiles: [paintBlades(pal, 3, false), paintBlades(pal, 3, true), paintPlume(pal), bark] }
    case 'reed':
      return { tiles: [paintBlades(pal, 2, false), paintBlades(pal, 2, true), paintCattail(pal), bark] }
    default:
      return { tiles: [paintDryLeaves(pal), paintDryLeaves(pal), paintDryLeaves(pal), bark] }
  }
}

function paintAtlas(p: PlantParams, pal: Palette, size: number): Pixels {
  const px = new Pixels(size, size)
  const plan = atlasPlan(p, pal)
  plan.tiles.forEach((paint, i) => paint(px, tileRect(size, i), mulberry32(subSeed(p.seed, 'tile' + i))))
  // Keep the RGB of the transparent background close to the leaf colours so
  // mip levels never pull the cut edges towards black.
  px.bleed(size >= 512 ? 8 : 5)
  for (let i = 3; i < px.data.length; i += 4) {
    if (px.data[i] === 0 && px.data[i - 1] === 0 && px.data[i - 2] === 0 && px.data[i - 3] === 0) {
      px.data[i - 3] = pal.leaf[0]; px.data[i - 2] = pal.leaf[1]; px.data[i - 1] = pal.leaf[2]
    }
  }
  return px
}

// ── Geometry primitives ─────────────────────────────────────────────────

interface Ctx {
  mb: MeshBuilder
  atlas: number
  rng: () => number
  low: boolean
}

type NormalFn = (p: Vec3, face: Vec3) => Vec3

/** A leaf card: a quad of w × h centred on c, facing `n`, bent along its
 *  height (two segments) unless `flat`. Returns its triangle count. */
function card(ctx: Ctx, c: Vec3, n: Vec3, upHint: Vec3, w: number, h: number, tile: number, bend: number,
  normalFn: NormalFn, flat: boolean, sMirror = false): number {
  const nn = v3norm(n)
  let r = v3cross(upHint, nn)
  if (Math.hypot(r[0], r[1], r[2]) < 1e-4) r = v3perp(nn)
  r = v3norm(r)
  const u = v3cross(nn, r)
  const rows = flat ? [0, 1] : [0, 0.5, 1]
  const ids: number[][] = []
  for (const t of rows) {
    const row: number[] = []
    // A bent card bows its middle towards the front and droops its tip.
    const bow = flat ? 0 : Math.sin(Math.PI * t) * bend * h * 0.22 - t * t * bend * h * 0.18
    for (const s of [0, 1]) {
      const p = v3add(v3add(c, v3scale(r, (s - 0.5) * w)), v3add(v3scale(u, (0.5 - t) * h), v3scale(nn, bow)))
      const [uu, vv] = tileUv(ctx.atlas, tile, sMirror ? 1 - s : s, t)
      row.push(ctx.mb.vertex(p, normalFn(p, nn), uu, vv))
    }
    ids.push(row)
  }
  let tris = 0
  for (let i = 0; i + 1 < ids.length; i++) {
    const [tl, tr] = ids[i], [bl, br] = ids[i + 1]
    ctx.mb.tri(bl, br, tl)
    ctx.mb.tri(br, tr, tl)
    tris += 2
  }
  return tris
}

/** A blade / frond strip from `base` along `dir`, bending under gravity.
 *  Base at tile t = 1, tip at t = 0. The strip faces upwards. */
function strip(ctx: Ctx, base: Vec3, dir0: Vec3, length: number, width: number, gravity: number, segs: number,
  tile: number, taper: number, normalFn: NormalFn, twist = 0): number {
  let dir = v3norm(dir0)
  const horiz = v3norm([dir[0], 0, dir[2]].some((x) => Math.abs(x) > 1e-6) ? [dir[0], 0, dir[2]] : [1, 0, 0])
  let right = v3norm(v3cross(horiz, [0, 1, 0]))
  right = v3rotate(right, dir, twist)
  const seg = length / segs
  let p: Vec3 = base
  const ids: [number, number][] = []
  for (let i = 0; i <= segs; i++) {
    const t = i / segs
    const w = width * lerp(1, taper, t)
    let face = v3norm(v3cross(right, dir))
    let rr = right
    if (face[1] < 0) { face = v3scale(face, -1); rr = v3scale(right, -1) }
    const a = v3add(p, v3scale(rr, -w / 2)), b = v3add(p, v3scale(rr, w / 2))
    const [ua, va] = tileUv(ctx.atlas, tile, 0, 1 - t)
    const [ub, vb] = tileUv(ctx.atlas, tile, 1, 1 - t)
    ids.push([ctx.mb.vertex(a, normalFn(a, face), ua, va), ctx.mb.vertex(b, normalFn(b, face), ub, vb)])
    p = v3add(p, v3scale(dir, seg))
    dir = v3norm(v3add(dir, [0, -gravity * (1 / segs), 0]))
  }
  let tris = 0
  for (let i = 0; i < segs; i++) {
    const [l0, r0] = ids[i], [l1, r1] = ids[i + 1]
    // Wind so the geometric normal matches the chosen (upward) face normal.
    const pl0 = vtx(ctx.mb, l0), pr0 = vtx(ctx.mb, r0), pl1 = vtx(ctx.mb, l1)
    const g = v3cross(v3sub(pr0, pl0), v3sub(pl1, pl0))
    const nrm: Vec3 = [ctx.mb.nrm[l0 * 3], ctx.mb.nrm[l0 * 3 + 1], ctx.mb.nrm[l0 * 3 + 2]]
    if (v3dot(g, nrm) >= 0) { ctx.mb.tri(l0, r0, l1); ctx.mb.tri(r0, r1, l1) }
    else { ctx.mb.tri(l0, l1, r0); ctx.mb.tri(r0, l1, r1) }
    tris += 2
  }
  return tris
}

function vtx(mb: MeshBuilder, i: number): Vec3 {
  return [mb.pos[i * 3], mb.pos[i * 3 + 1], mb.pos[i * 3 + 2]]
}

/** A tapered tube through `pts` (bark tile unless `tile` is given). */
function tube(ctx: Ctx, pts: Vec3[], radii: number[], sides: number, tile = 3): number {
  const rings: number[][] = []
  let n1: Vec3 | null = null
  for (let i = 0; i < pts.length; i++) {
    const tan = v3norm(i === 0 ? v3sub(pts[1], pts[0]) : i === pts.length - 1 ? v3sub(pts[i], pts[i - 1]) : v3sub(pts[i + 1], pts[i - 1]))
    // Parallel transport of the ring frame keeps the tube from twisting.
    n1 = n1 ? v3norm(v3sub(n1, v3scale(tan, v3dot(n1, tan)))) : v3perp(tan)
    const n2 = v3cross(tan, n1)
    const ring: number[] = []
    for (let k = 0; k <= sides; k++) {
      const a = (k / sides) * Math.PI * 2
      const e = v3add(v3scale(n1, Math.cos(a)), v3scale(n2, Math.sin(a)))
      const [u, v] = tileUv(ctx.atlas, tile, k / sides, 1 - i / (pts.length - 1))
      ring.push(ctx.mb.vertex(v3add(pts[i], v3scale(e, radii[i])), e, u, v))
    }
    rings.push(ring)
  }
  let tris = 0
  for (let i = 0; i + 1 < rings.length; i++) {
    for (let k = 0; k < sides; k++) {
      const a = rings[i][k], b = rings[i][k + 1], c = rings[i + 1][k], d = rings[i + 1][k + 1]
      ctx.mb.tri(a, b, c)
      ctx.mb.tri(b, d, c)
      tris += 2
    }
  }
  return tris
}

/** A curved stem path: from `base` along `dir`, `segs` segments, drifting
 *  by a little random curl. */
function stemPath(rng: () => number, base: Vec3, dir: Vec3, length: number, segs: number, curl: number, droop = 0): Vec3[] {
  const pts: Vec3[] = [base]
  let d = v3norm(dir)
  let p = base
  for (let i = 0; i < segs; i++) {
    d = v3norm(v3add(d, [(rng() - 0.5) * curl, -droop, (rng() - 0.5) * curl]))
    p = v3add(p, v3scale(d, length / segs))
    pts.push(p)
  }
  return pts
}

function randomUnit(rng: () => number): Vec3 {
  const z = rng() * 2 - 1
  const a = rng() * Math.PI * 2
  const r = Math.sqrt(1 - z * z)
  return [r * Math.cos(a), z, r * Math.sin(a)]
}

function dirFromAngles(azimuth: number, elevation: number): Vec3 {
  return [Math.cos(elevation) * Math.cos(azimuth), Math.sin(elevation), Math.cos(elevation) * Math.sin(azimuth)]
}

// ── Presets ─────────────────────────────────────────────────────────────

interface Built { cards: number }

/** Leafy volume (bush: ellipsoid, hedge: rounded box). Cards: full
 *  round(base + span · density), low 30 % of that (min 8) at 1.6× the size;
 *  stems only on the full tier. */
function buildLeafy(ctx: Ctx, p: PlantParams, pal: Palette, hedge: boolean): Built {
  const { rng, low } = ctx
  const d = clamp(p.density, 0, 1)
  const R: Vec3 = hedge ? [0.78, 0.5, 0.46] : [0.6, 0.47, 0.55]
  const c: Vec3 = [0, hedge ? 0.5 : 0.53, 0]
  const expo = hedge ? 4 : 2
  const grad = (q: Vec3): Vec3 => {
    const x = (q[0] - c[0]) / R[0], y = (q[1] - c[1]) / R[1], z = (q[2] - c[2]) / R[2]
    return v3norm([
      Math.sign(x) * Math.pow(Math.abs(x), expo - 1) / R[0],
      Math.sign(y) * Math.pow(Math.abs(y), expo - 1) / R[1] + 0.25,
      Math.sign(z) * Math.pow(Math.abs(z), expo - 1) / R[2],
    ])
  }
  const soft: NormalFn = (q, face) => v3norm(v3add(v3scale(face, 0.2), v3scale(grad(q), 0.8)))
  const lumpNoise = valueNoise3(subSeed(p.seed, 'lumps'))
  // Woody stems: a fan from the root to inside the crown (full: 6 / 8 stems
  // of 4 segments × 5 sides; low: 3 stems of 2 segments × 3 sides, which also
  // keep the low model standing on the ground like the full one).
  const stems = low ? 3 : hedge ? 8 : 6
  const segs = low ? 2 : 4
  for (let i = 0; i < stems; i++) {
    const az = (i / stems) * Math.PI * 2 + rng() * 0.6
    const top: Vec3 = [Math.cos(az) * R[0] * 0.45, c[1] + (rng() - 0.3) * R[1] * 0.6, Math.sin(az) * R[2] * 0.45]
    const base: Vec3 = [(rng() - 0.5) * 0.06, 0, (rng() - 0.5) * 0.06]
    const path = stemPath(rng, base, v3sub(top, base), Math.hypot(...v3sub(top, base)), segs, 0.25)
    tube(ctx, path, path.map((_, k) => lerp(0.024, 0.007, k / segs)), low ? 3 : 5)
  }
  if (pal.bare) {
    // Winter: the branch skeleton with a few clinging dry leaves.
    return buildTwigs(ctx, p, c, R, 0.12)
  }
  const fullCount = Math.round(hedge ? 140 + 280 * d : 120 + 260 * d)
  const count = low ? Math.max(8, Math.round(fullCount * 0.3)) : fullCount
  const baseSize = (hedge ? 0.3 : 0.32) * (1.2 - 0.4 * d) * (low ? 1.6 : 1)
  for (let i = 0; i < count; i++) {
    let dir = randomUnit(rng)
    if (dir[1] < -0.55) dir = [dir[0], -0.55, dir[2]]
    dir = v3norm(dir)
    // Lumps: the outer shell swells and dents with the direction, so the
    // crown is not a perfect ball.
    const lump = 1 + (lumpNoise(dir[0] * 1.7 + 5, dir[1] * 1.7 + 9, dir[2] * 1.7 + 2) - 0.5) * (hedge ? 0.25 : 0.55)
    const rad = (0.5 + 0.5 * Math.pow(rng(), 0.6)) * lump
    let q: Vec3
    if (hedge) {
      // Push the point onto the rounded box: scale the direction until the
      // superellipsoid value reaches rad^expo.
      const sv = Math.pow(Math.pow(Math.abs(dir[0]), expo) + Math.pow(Math.abs(dir[1]), expo) + Math.pow(Math.abs(dir[2]), expo), 1 / expo)
      q = [c[0] + (dir[0] / sv) * R[0] * rad, c[1] + (dir[1] / sv) * R[1] * rad, c[2] + (dir[2] / sv) * R[2] * rad]
    } else {
      q = [c[0] + dir[0] * R[0] * rad, c[1] + dir[1] * R[1] * rad, c[2] + dir[2] * R[2] * rad]
    }
    const size = baseSize * (0.8 + rng() * 0.4)
    if (q[1] - size * 0.5 < 0.02) q[1] = 0.02 + size * 0.5
    const facing = v3norm(v3add(grad(q), v3scale(randomUnit(rng), 0.55)))
    const up = v3norm(v3add([0, 1, 0], v3scale(randomUnit(rng), 1.2)))
    const inner = rad < 0.78 * lump || q[1] < c[1] - R[1] * 0.45
    card(ctx, q, facing, up, size, size, inner ? 1 : 0, 0.6 + rng() * 0.6, soft, low, rng() < 0.5)
  }
  return { cards: count }
}

/** Branching dry twigs filling an ellipsoid (dry shrub, bare winter bush)
 *  plus `leafShare` × count clinging dry-leaf cards. */
function buildTwigs(ctx: Ctx, p: PlantParams, c: Vec3, R: Vec3, leafShare: number): Built {
  const { rng, low } = ctx
  const d = clamp(p.density, 0, 1)
  const mains = 5 + Math.round(3 * d)
  const tips: { at: Vec3; dir: Vec3 }[] = []
  const grow = (base: Vec3, dir: Vec3, len: number, rad: number, level: number) => {
    const segs = level === 0 ? 4 : level === 1 ? 3 : 2
    const path = stemPath(rng, base, dir, len, segs, 0.35)
    const sides = low ? 3 : [5, 4, 3][level]
    tube(ctx, path, path.map((_, k) => lerp(rad, rad * 0.35, k / segs)), sides)
    const end = path[path.length - 1]
    if (level >= (low ? 1 : 2)) { tips.push({ at: end, dir: v3norm(v3sub(end, path[path.length - 2])) }); return }
    const kids = level === 0 ? 3 : 2
    for (let k = 0; k < kids; k++) {
      const at = path[1 + Math.floor(rng() * (path.length - 1))]
      const out = v3norm(v3add(dir, v3scale(randomUnit(rng), 0.9)))
      const kidDir: Vec3 = v3norm([out[0], Math.abs(out[1]) * 0.8 + 0.2, out[2]])
      grow(at, kidDir, len * 0.58, rad * 0.55, level + 1)
    }
    tips.push({ at: end, dir: v3norm(v3sub(end, path[path.length - 2])) })
  }
  for (let i = 0; i < mains; i++) {
    const az = (i / mains) * Math.PI * 2 + rng() * 0.5
    const el = 0.95 + rng() * 0.45
    const dir = dirFromAngles(az, el)
    const len = Math.hypot(R[0] * Math.cos(el), (c[1] + R[1]) * Math.sin(el)) * (0.85 + rng() * 0.25)
    grow([(rng() - 0.5) * 0.05, 0, (rng() - 0.5) * 0.05], dir, len, 0.028, 0)
  }
  const soft: NormalFn = (q, face) => v3norm(v3add(v3scale(face, 0.4), v3scale(v3norm(v3sub(q, [0, c[1] * 0.6, 0])), 0.6)))
  const leaves = Math.round(tips.length * leafShare * (0.5 + d))
  for (let i = 0; i < leaves; i++) {
    const tip = tips[Math.floor(rng() * tips.length)]
    const size = 0.16 * (0.8 + rng() * 0.4) * (low ? 1.5 : 1)
    card(ctx, tip.at, v3norm(v3add(tip.dir, randomUnit(rng))), [0, 1, 0], size, size, 2, 0.5, soft, low, rng() < 0.5)
  }
  return { cards: leaves }
}

/** Fern: fronds = round(12 + 14 · density) on the full tier (6 segments each),
 *  half of them (3 segments, 1.25× wider) on the low tier. */
function buildFern(ctx: Ctx, p: PlantParams, pal: Palette): Built {
  const { rng, low } = ctx
  const d = clamp(p.density, 0, 1)
  const full = Math.round(12 + 14 * d)
  const count = low ? Math.max(4, Math.round(full * 0.5)) : full
  const up: NormalFn = (q, face) => v3norm(v3add(v3scale(face, 0.45), v3add([0, 0.55, 0], v3scale(v3norm([q[0], 0.001, q[2]]), 0.25))))
  for (let i = 0; i < count; i++) {
    const az = (i / count) * Math.PI * 2 + (rng() - 0.5) * 0.5
    const young = i % 3 === 0
    const el = pal.dry ? 0.3 + rng() * 0.3 : (young ? 1.2 : 0.85) + rng() * 0.25
    const len = (young ? 0.85 : 1.1) * (0.85 + rng() * 0.2)
    const base: Vec3 = [Math.cos(az) * 0.02, 0.01, Math.sin(az) * 0.02]
    strip(ctx, base, dirFromAngles(az, el), len, len * 0.3 * (low ? 1.25 : 1), pal.dry ? 1.6 : 1.35, low ? 3 : 6,
      young ? 0 : 1, 0.25, up, (rng() - 0.5) * 0.5)
  }
  return { cards: count }
}

/** Blade clumps (flowers' leaves, grass, reed): blade bunches on strips. */
function blades(ctx: Ctx, count: number, lenLo: number, lenHi: number, tiltLo: number, tiltHi: number, width: number,
  gravity: number, dry: boolean, spread = 0.04): void {
  const { rng, low } = ctx
  const up: NormalFn = (q, face) => v3norm(v3add(v3scale(face, 0.35), v3add([0, 0.6, 0], v3scale(v3norm([q[0], 0.001, q[2]]), 0.3))))
  for (let i = 0; i < count; i++) {
    const az = rng() * Math.PI * 2
    const tilt = lerp(tiltLo, tiltHi, Math.pow(rng(), 0.8)) * (dry ? 1.35 : 1)
    const len = lerp(lenLo, lenHi, rng())
    const base: Vec3 = [Math.cos(az) * spread * Math.sqrt(rng()), 0, Math.sin(az) * spread * Math.sqrt(rng())]
    strip(ctx, base, dirFromAngles(az, Math.PI / 2 - tilt), len, width * (low ? 1.4 : 1), gravity * (dry ? 1.6 : 1),
      low ? 2 : 4, rng() < 0.4 ? 1 : 0, 0.7, up, (rng() - 0.5) * 1.2)
  }
}

/** Flower clump: leaves round(10 + 14·d) and flowers round(5 + 9·d) — on
 *  the low tier 40 % of the leaves and half the flowers without stem tubes and
 *  with one head card. */
function buildFlowers(ctx: Ctx, p: PlantParams, pal: Palette): Built {
  const { rng, low } = ctx
  const d = clamp(p.density, 0, 1)
  const leavesFull = Math.round(10 + 14 * d)
  const leaves = low ? Math.max(4, Math.round(leavesFull * 0.4)) : leavesFull
  blades(ctx, leaves, 0.45, 0.72, 0.3, 0.85, 0.16, 0.7, pal.dry)
  let cards = leaves
  const share = pal.dry ? 0 : p.season === 'autumn' ? 0.35 : 1
  const flowersFull = Math.round((5 + 9 * d) * share)
  const flowers = low ? Math.round(flowersFull * 0.5) : flowersFull
  const headN: NormalFn = (_q, face) => v3norm(v3add(face, [0, 0.8, 0]))
  for (let i = 0; i < flowers; i++) {
    const az = rng() * Math.PI * 2
    const tilt = 0.1 + rng() * 0.5
    const h = 0.62 + rng() * 0.38
    const dir = dirFromAngles(az, Math.PI / 2 - tilt)
    const root: Vec3 = [Math.cos(az) * 0.08 * rng(), 0, Math.sin(az) * 0.08 * rng()]
    const top = v3add(root, v3scale(dir, h))
    if (!low) tube(ctx, stemPath(rng, root, dir, h, 2, 0.08), [0.012, 0.009, 0.007], 3, 1)
    const hs = (0.16 + rng() * 0.06) * (low ? 1.2 : 1)
    const face = v3norm(v3add([0, 1, 0], v3scale([dir[0], 0, dir[2]], 1.4)))
    card(ctx, top, face, [dir[0] + 0.01, 0, dir[2]], hs, hs, 2, 0, headN, true)
    cards++
    if (!low) {
      const side = v3norm([Math.cos(az + 1.4), 0.25, Math.sin(az + 1.4)])
      card(ctx, top, side, [0, 1, 0], hs * 0.9, hs * 0.55, 2, 0, headN, true)
      cards++
    }
  }
  return { cards }
}

/** Tall grass: blades round(24 + 56·d), plumes round(3 + 6·d) (none in
 *  winter); low tier 35 % of the blades and half the plumes. */
function buildGrass(ctx: Ctx, p: PlantParams, pal: Palette): Built {
  const { rng, low } = ctx
  const d = clamp(p.density, 0, 1)
  const full = Math.round(24 + 56 * d)
  const count = low ? Math.max(6, Math.round(full * 0.35)) : full
  blades(ctx, count, 0.62, 0.95, 0.06, 0.6, 0.13, 0.55, pal.dry, 0.06)
  let cards = count
  const plumesFull = pal.dry ? 0 : Math.round(3 + 6 * d)
  const plumes = low ? Math.round(plumesFull * 0.5) : plumesFull
  // Plume cards stand upright and are seen from both sides: keep their
  // normals close to the face so the back face (whose normal the renderer
  // flips) is not shaded as if it looked at the ground.
  const n: NormalFn = (_q, face) => v3norm(v3add(face, [0, 0.25, 0]))
  for (let i = 0; i < plumes; i++) {
    const az = rng() * Math.PI * 2
    const lean = rng() * 0.18
    const h = 0.9 + rng() * 0.1
    const dir = dirFromAngles(az, Math.PI / 2 - lean)
    const ctr = v3scale(dir, h / 2)
    const facing = v3norm([Math.cos(az + 1.57), 0, Math.sin(az + 1.57)])
    card(ctx, ctr, facing, dir, 0.13, h, 2, 0, n, true)
    cards++
    if (!low) { card(ctx, ctr, v3cross(facing, dir), dir, 0.13, h, 2, 0, n, true); cards++ }
  }
  return { cards }
}

/** Reed: blades round(16 + 30·d), cattails round(3 + 5·d) — stem tube,
 *  velvet head tube and a spike; low tier 35 % blades, half the cattails. */
function buildReed(ctx: Ctx, p: PlantParams, pal: Palette): Built {
  const { rng, low } = ctx
  const d = clamp(p.density, 0, 1)
  const full = Math.round(16 + 30 * d)
  const count = low ? Math.max(6, Math.round(full * 0.35)) : full
  blades(ctx, count, 0.72, 0.98, 0.03, 0.3, 0.075, 0.35, pal.dry, 0.13)
  const tailsFull = Math.round(3 + 5 * d)
  const tails = low ? Math.max(1, Math.round(tailsFull * 0.5)) : tailsFull
  for (let i = 0; i < tails; i++) {
    const az = rng() * Math.PI * 2
    const dir = dirFromAngles(az, Math.PI / 2 - rng() * 0.12)
    const h = 0.86 + rng() * 0.12
    const headAt = h * (0.74 + rng() * 0.06)
    const sides = low ? 4 : 6
    const root: Vec3 = [Math.cos(az) * 0.12 * rng(), 0, Math.sin(az) * 0.12 * rng()]
    const along = (f: number): Vec3 => v3add(root, v3scale(dir, f))
    tube(ctx, [root, along(headAt * 0.5), along(headAt)], [0.008, 0.007, 0.006], low ? 3 : 4, 1)
    const hl = 0.13
    const head: Vec3[] = [0, 0.15, 0.5, 0.85, 1].map((f) => along(headAt + f * hl))
    tube(ctx, head, [0.012, 0.021, 0.023, 0.021, 0.012], sides, 2)
    if (!low) tube(ctx, [along(headAt + hl), along(h)], [0.004, 0.0015], 3, 1)
  }
  return { cards: count }
}

// ── Assembly ────────────────────────────────────────────────────────────

export function buildPlant(THREE: ThreeModule, params: PlantParams): BuiltPlant {
  const p: PlantParams = {
    ...params,
    seed: Math.max(0, Math.floor(params.seed)),
    size_m: clamp(params.size_m, 0.1, 8),
    density: clamp(params.density, 0, 1),
  }
  const low = !!p.low
  const pal = palette(p)
  const atlasSize = low ? 256 : 512
  const ctx: Ctx = { mb: new MeshBuilder(), atlas: atlasSize, rng: mulberry32(subSeed(p.seed, 'plant:' + p.preset)), low }
  let built: Built
  switch (p.preset) {
    case 'bush': built = buildLeafy(ctx, p, pal, false); break
    case 'hedge': built = buildLeafy(ctx, p, pal, true); break
    case 'fern': built = buildFern(ctx, p, pal); break
    case 'flowers': built = buildFlowers(ctx, p, pal); break
    case 'grass': built = buildGrass(ctx, p, pal); break
    case 'reed': built = buildReed(ctx, p, pal); break
    default: built = buildTwigs(ctx, p, [0, 0.5, 0], [0.55, 0.5, 0.55], p.season === 'winter' ? 0.15 : 0.9)
  }
  const mb = ctx.mb
  // Nothing may hang below the ground: drooping tips rest on it.
  for (let i = 1; i < mb.pos.length; i += 3) if (mb.pos[i] < 0) mb.pos[i] = 0
  const bb = mb.bounds()
  mb.transform(p.size_m / Math.max(1e-6, bb.max[1]), 0)
  const fb = mb.bounds()
  const dims = {
    width_m: Math.round((fb.max[0] - fb.min[0]) * 1000) / 1000,
    depth_m: Math.round((fb.max[2] - fb.min[2]) * 1000) / 1000,
    height_m: Math.round((fb.max[1] - fb.min[1]) * 1000) / 1000,
  }
  const geom = mb.toGeometry(THREE)
  const atlas = paintAtlas(p, pal, atlasSize)
  const tex = pixelsTexture(THREE, atlas, { srgb: true, repeat: false, name: 'plant_' + p.preset + '_atlas' })
  const mat = new THREE.MeshStandardMaterial({
    name: 'plant_' + p.preset,
    map: tex,
    alphaTest: 0.5,
    side: THREE.DoubleSide,
    roughness: 0.82,
    metalness: 0,
  })
  const mesh = new THREE.Mesh(geom, mat)
  mesh.name = 'plant_' + p.preset
  const group = new THREE.Group()
  group.name = 'plant_' + p.preset
  group.add(mesh)
  return {
    group,
    triangles: mb.triangles,
    cards: built.cards,
    dims,
    positions: new Float32Array(mb.pos),
    texture: atlas.data,
    dispose: () => { geom.dispose(); mat.dispose(); tex.dispose() },
  }
}
