import type * as THREE_NS from 'three'

/**
 * Shared building blocks of the procedural Plant and Rock generators
 * (`plantGenerator.ts`, `rockGenerator.ts`): a seeded random source, colour
 * helpers, an RGBA pixel buffer with a few raster primitives (the textures are
 * painted into plain bytes so the very same code runs in the browser and in
 * the node smoke `scripts/smoke_prop_generators.mjs`), periodic value noise
 * for tileable maps and a mesh accumulator.
 *
 * Nothing here imports three at runtime: the caller passes the module in, so
 * the Game-Admin bundle loads three lazily and the smoke can bundle it for node.
 */

export type ThreeModule = typeof THREE_NS
export type Rgb = [number, number, number]

/** Seeded PRNG in [0, 1): the same seed gives the same sequence everywhere. */
export function mulberry32(seed: number): () => number {
  let a = (seed >>> 0) || 1
  return () => {
    a = (a + 0x6d2b79f5) >>> 0
    let t = Math.imul(a ^ (a >>> 15), 1 | a)
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
}

/** A sub-seed for one purpose (`salt`), so adding a draw to one part of a
 *  generator never shifts the random sequence of another part. */
export function subSeed(seed: number, salt: string): number {
  let h = (Math.floor(seed) ^ 0x9e3779b9) >>> 0
  for (let i = 0; i < salt.length; i++) {
    h = Math.imul(h ^ salt.charCodeAt(i), 0x01000193) >>> 0
  }
  return h || 1
}

export function clamp(v: number, lo: number, hi: number): number {
  return Math.max(lo, Math.min(hi, v))
}

export function lerp(a: number, b: number, t: number): number {
  return a + (b - a) * t
}

/** `#rgb` / `#rrggbb` → bytes; anything unreadable gives `fallback`. */
export function hexToRgb(hex: string, fallback: Rgb = [128, 128, 128]): Rgb {
  const clean = String(hex || '').replace('#', '').trim()
  if (!/^[0-9a-fA-F]{3}([0-9a-fA-F]{3})?$/.test(clean)) return [...fallback] as Rgb
  const full = clean.length === 3 ? clean.split('').map((c) => c + c).join('') : clean
  const n = Number.parseInt(full, 16)
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255]
}

export function rgbToHex(c: Rgb): string {
  return '#' + c.map((v) => clamp(Math.round(v), 0, 255).toString(16).padStart(2, '0')).join('')
}

export function mixRgb(a: Rgb, b: Rgb, t: number): Rgb {
  return [lerp(a[0], b[0], t), lerp(a[1], b[1], t), lerp(a[2], b[2], t)]
}

export function scaleRgb(c: Rgb, k: number): Rgb {
  return [c[0] * k, c[1] * k, c[2] * k]
}

/** Shift lightness/saturation in a cheap, deterministic way (no HSL round trip):
 *  `sat` > 1 pushes the channels away from their mean, < 1 towards grey. */
export function adjustRgb(c: Rgb, light: number, sat = 1): Rgb {
  const m = (c[0] + c[1] + c[2]) / 3
  return [
    (m + (c[0] - m) * sat) * light,
    (m + (c[1] - m) * sat) * light,
    (m + (c[2] - m) * sat) * light,
  ]
}

/** An RGBA byte image with straight (non-premultiplied) alpha and a few
 *  anti-aliased raster primitives. Row 0 is the TOP of the picture, which is
 *  glTF's v = 0, so a primitive drawn at pixel (x, y) shows at uv
 *  (x / width, y / height). */
export class Pixels {
  readonly w: number
  readonly h: number
  readonly data: Uint8ClampedArray

  constructor(w: number, h: number) {
    this.w = w
    this.h = h
    this.data = new Uint8ClampedArray(w * h * 4)
  }

  /** "Over" compositing of one pixel; `a` in 0..1. */
  blend(x: number, y: number, c: Rgb, a: number): void {
    if (x < 0 || y < 0 || x >= this.w || y >= this.h || a <= 0) return
    const i = (y * this.w + x) * 4
    const d = this.data
    const da = d[i + 3] / 255
    const oa = a + da * (1 - a)
    if (oa <= 0) return
    for (let k = 0; k < 3; k++) {
      d[i + k] = (c[k] * a + d[i + k] * da * (1 - a)) / oa
    }
    d[i + 3] = oa * 255
  }

  fill(c: Rgb, a = 1): void {
    for (let i = 0; i < this.w * this.h; i++) {
      this.data[i * 4] = c[0]
      this.data[i * 4 + 1] = c[1]
      this.data[i * 4 + 2] = c[2]
      this.data[i * 4 + 3] = a * 255
    }
  }

  /** Fill a polygon (pixel coordinates) clipped to a rectangle, 4×4
   *  supersampled coverage for soft but crisp edges. `shade(px, py)` may
   *  return a per-pixel colour. */
  polygon(pts: readonly [number, number][], c: Rgb | ((x: number, y: number) => Rgb), a = 1,
    clip: [number, number, number, number] = [0, 0, this.w, this.h]): void {
    if (pts.length < 3) return
    let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity
    for (const [x, y] of pts) {
      minX = Math.min(minX, x); maxX = Math.max(maxX, x)
      minY = Math.min(minY, y); maxY = Math.max(maxY, y)
    }
    const x0 = Math.max(clip[0], Math.floor(minX)), x1 = Math.min(clip[2] - 1, Math.ceil(maxX))
    const y0 = Math.max(clip[1], Math.floor(minY)), y1 = Math.min(clip[3] - 1, Math.ceil(maxY))
    const n = pts.length
    for (let y = y0; y <= y1; y++) {
      for (let x = x0; x <= x1; x++) {
        let hits = 0
        for (let sy = 0; sy < 4; sy++) {
          const py = y + (sy + 0.5) / 4
          for (let sx = 0; sx < 4; sx++) {
            const px = x + (sx + 0.5) / 4
            let inside = false
            for (let i = 0, j = n - 1; i < n; j = i++) {
              const [xi, yi] = pts[i]
              const [xj, yj] = pts[j]
              if ((yi > py) !== (yj > py) && px < ((xj - xi) * (py - yi)) / (yj - yi) + xi) inside = !inside
            }
            if (inside) hits++
          }
        }
        if (hits) this.blend(x, y, typeof c === 'function' ? c(x, y) : c, (a * hits) / 16)
      }
    }
  }

  /** A stroke from (x0, y0) to (x1, y1) of width `w0` tapering to `w1`. */
  stroke(x0: number, y0: number, x1: number, y1: number, w0: number, w1: number, c: Rgb, a = 1,
    clip?: [number, number, number, number]): void {
    const dx = x1 - x0, dy = y1 - y0
    const len = Math.hypot(dx, dy) || 1
    const nx = -dy / len, ny = dx / len
    this.polygon([
      [x0 + nx * w0 / 2, y0 + ny * w0 / 2],
      [x1 + nx * w1 / 2, y1 + ny * w1 / 2],
      [x1 - nx * w1 / 2, y1 - ny * w1 / 2],
      [x0 - nx * w0 / 2, y0 - ny * w0 / 2],
    ], c, a, clip)
  }

  /** A rotated ellipse approximated by a 20-gon. */
  ellipse(cx: number, cy: number, rx: number, ry: number, rot: number, c: Rgb | ((x: number, y: number) => Rgb),
    a = 1, clip?: [number, number, number, number]): void {
    const pts: [number, number][] = []
    const cr = Math.cos(rot), sr = Math.sin(rot)
    for (let i = 0; i < 20; i++) {
      const t = (i / 20) * Math.PI * 2
      const ex = Math.cos(t) * rx, ey = Math.sin(t) * ry
      pts.push([cx + ex * cr - ey * sr, cy + ex * sr + ey * cr])
    }
    this.polygon(pts, c, a, clip)
  }

  /** Grow the colour of opaque pixels into fully transparent neighbours
   *  (alpha stays 0) so mipmaps of an alpha-cut texture do not fade the
   *  leaf edges to the black of the empty background. */
  bleed(passes: number): void {
    const { w, h, data } = this
    for (let p = 0; p < passes; p++) {
      const src = data.slice()
      for (let y = 0; y < h; y++) {
        for (let x = 0; x < w; x++) {
          const i = (y * w + x) * 4
          if (src[i + 3] > 0) continue
          let r = 0, g = 0, b = 0, n = 0
          for (const [ox, oy] of [[1, 0], [-1, 0], [0, 1], [0, -1]]) {
            const xx = x + ox, yy = y + oy
            if (xx < 0 || yy < 0 || xx >= w || yy >= h) continue
            const j = (yy * w + xx) * 4
            if (src[j + 3] === 0 && src[j] === 0 && src[j + 1] === 0 && src[j + 2] === 0) continue
            r += src[j]; g += src[j + 1]; b += src[j + 2]; n++
          }
          if (n) { data[i] = r / n; data[i + 1] = g / n; data[i + 2] = b / n }
        }
      }
    }
  }
}

/** 2-D value noise on a lattice that wraps every `period` cells, so a map
 *  sampled over [0, period) tiles seamlessly. */
export function periodicNoise2(seed: number, period: number): (x: number, y: number) => number {
  const rng = mulberry32(seed)
  const table = new Float32Array(period * period)
  for (let i = 0; i < table.length; i++) table[i] = rng()
  const at = (ix: number, iy: number) => table[(((iy % period) + period) % period) * period + (((ix % period) + period) % period)]
  return (x, y) => {
    const ix = Math.floor(x), iy = Math.floor(y)
    const fx = x - ix, fy = y - iy
    const sx = fx * fx * (3 - 2 * fx), sy = fy * fy * (3 - 2 * fy)
    const a = lerp(at(ix, iy), at(ix + 1, iy), sx)
    const b = lerp(at(ix, iy + 1), at(ix + 1, iy + 1), sx)
    return lerp(a, b, sy)
  }
}

/** Tileable fractal noise in [0, 1] over a `size`² map: `octaves` layers,
 *  the first with `base` cells across the map, each next one twice as fine
 *  and half as strong. */
export function tileableFbm(seed: number, size: number, base: number, octaves: number): (x: number, y: number) => number {
  const layers = Array.from({ length: octaves }, (_, o) => periodicNoise2(subSeed(seed, 'oct' + o), base << o))
  let norm = 0
  for (let o = 0; o < octaves; o++) norm += 1 / (1 << o)
  return (x, y) => {
    let v = 0
    for (let o = 0; o < octaves; o++) {
      const cells = base << o
      v += layers[o]((x / size) * cells, (y / size) * cells) / (1 << o)
    }
    return v / norm
  }
}

/** 3-D value noise in [0, 1] (not periodic) for shaping meshes. */
export function valueNoise3(seed: number): (x: number, y: number, z: number) => number {
  const rng = mulberry32(seed)
  const perm = new Uint8Array(512)
  const vals = new Float32Array(256)
  for (let i = 0; i < 256; i++) { perm[i] = i; vals[i] = rng() }
  for (let i = 255; i > 0; i--) {
    const j = Math.floor(rng() * (i + 1))
    const t = perm[i]; perm[i] = perm[j]; perm[j] = t
  }
  for (let i = 0; i < 256; i++) perm[256 + i] = perm[i]
  const v = (x: number, y: number, z: number) => vals[perm[perm[perm[x & 255] + (y & 255)] + (z & 255)]]
  return (x, y, z) => {
    const ix = Math.floor(x), iy = Math.floor(y), iz = Math.floor(z)
    const fx = x - ix, fy = y - iy, fz = z - iz
    const sx = fx * fx * (3 - 2 * fx), sy = fy * fy * (3 - 2 * fy), sz = fz * fz * (3 - 2 * fz)
    const c00 = lerp(v(ix, iy, iz), v(ix + 1, iy, iz), sx)
    const c10 = lerp(v(ix, iy + 1, iz), v(ix + 1, iy + 1, iz), sx)
    const c01 = lerp(v(ix, iy, iz + 1), v(ix + 1, iy, iz + 1), sx)
    const c11 = lerp(v(ix, iy + 1, iz + 1), v(ix + 1, iy + 1, iz + 1), sx)
    return lerp(lerp(c00, c10, sy), lerp(c01, c11, sy), sz)
  }
}

export type Vec3 = [number, number, number]

export function v3add(a: Vec3, b: Vec3): Vec3 { return [a[0] + b[0], a[1] + b[1], a[2] + b[2]] }
export function v3sub(a: Vec3, b: Vec3): Vec3 { return [a[0] - b[0], a[1] - b[1], a[2] - b[2]] }
export function v3scale(a: Vec3, k: number): Vec3 { return [a[0] * k, a[1] * k, a[2] * k] }
export function v3dot(a: Vec3, b: Vec3): number { return a[0] * b[0] + a[1] * b[1] + a[2] * b[2] }
export function v3cross(a: Vec3, b: Vec3): Vec3 {
  return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]
}
export function v3norm(a: Vec3): Vec3 {
  const l = Math.hypot(a[0], a[1], a[2]) || 1
  return [a[0] / l, a[1] / l, a[2] / l]
}
/** Any unit vector perpendicular to `n`. */
export function v3perp(n: Vec3): Vec3 {
  return v3norm(Math.abs(n[1]) < 0.9 ? v3cross(n, [0, 1, 0]) : v3cross(n, [1, 0, 0]))
}
/** Rotate `v` about the unit axis `k` by `ang` (Rodrigues). */
export function v3rotate(v: Vec3, k: Vec3, ang: number): Vec3 {
  const c = Math.cos(ang), s = Math.sin(ang)
  const kxv = v3cross(k, v)
  const kdv = v3dot(k, v)
  return [
    v[0] * c + kxv[0] * s + k[0] * kdv * (1 - c),
    v[1] * c + kxv[1] * s + k[1] * kdv * (1 - c),
    v[2] * c + kxv[2] * s + k[2] * kdv * (1 - c),
  ]
}

/** Accumulates an indexed triangle mesh with normals, uvs and material groups. */
export class MeshBuilder {
  readonly pos: number[] = []
  readonly nrm: number[] = []
  readonly uv: number[] = []
  /** One index list per material slot. */
  readonly idx: number[][] = []

  vertex(p: Vec3, n: Vec3, u: number, v: number): number {
    this.pos.push(p[0], p[1], p[2])
    const nn = v3norm(n)
    this.nrm.push(nn[0], nn[1], nn[2])
    this.uv.push(u, v)
    return this.pos.length / 3 - 1
  }

  tri(a: number, b: number, c: number, slot = 0): void {
    while (this.idx.length <= slot) this.idx.push([])
    this.idx[slot].push(a, b, c)
  }

  get vertexCount(): number { return this.pos.length / 3 }

  get triangles(): number {
    return this.idx.reduce((s, l) => s + l.length / 3, 0)
  }

  /** Uniformly scale and lift every vertex: p' = p · k + (0, dy, 0). */
  transform(k: number, dy: number): void {
    for (let i = 0; i < this.pos.length; i += 3) {
      this.pos[i] *= k
      this.pos[i + 1] = this.pos[i + 1] * k + dy
      this.pos[i + 2] *= k
    }
  }

  bounds(): { min: Vec3; max: Vec3 } {
    const min: Vec3 = [Infinity, Infinity, Infinity]
    const max: Vec3 = [-Infinity, -Infinity, -Infinity]
    for (let i = 0; i < this.pos.length; i += 3) {
      for (let k = 0; k < 3; k++) {
        min[k] = Math.min(min[k], this.pos[i + k])
        max[k] = Math.max(max[k], this.pos[i + k])
      }
    }
    return { min, max }
  }

  /** One BufferGeometry, a group per non-empty material slot (in slot order). */
  toGeometry(THREE: ThreeModule): THREE_NS.BufferGeometry {
    const g = new THREE.BufferGeometry()
    g.setAttribute('position', new THREE.Float32BufferAttribute(this.pos, 3))
    g.setAttribute('normal', new THREE.Float32BufferAttribute(this.nrm, 3))
    g.setAttribute('uv', new THREE.Float32BufferAttribute(this.uv, 2))
    const all: number[] = []
    for (let s = 0; s < this.idx.length; s++) {
      const list = this.idx[s]
      if (!list.length) continue
      g.addGroup(all.length, list.length, s)
      for (const i of list) all.push(i)
    }
    g.setIndex(all)
    g.computeBoundingBox()
    g.computeBoundingSphere()
    return g
  }
}

/** A texture three can render AND GLTFExporter can embed (it writes a
 *  DataTexture through a canvas as PNG). sRGB for colour maps, linear for
 *  normal maps; `repeat` = tileable map. */
export function pixelsTexture(THREE: ThreeModule, px: Pixels, opts: { srgb: boolean; repeat: boolean; name: string }): THREE_NS.DataTexture {
  const tex = new THREE.DataTexture(px.data, px.w, px.h, THREE.RGBAFormat)
  tex.name = opts.name
  tex.colorSpace = opts.srgb ? THREE.SRGBColorSpace : THREE.NoColorSpace
  tex.wrapS = tex.wrapT = opts.repeat ? THREE.RepeatWrapping : THREE.ClampToEdgeWrapping
  tex.magFilter = THREE.LinearFilter
  tex.minFilter = THREE.LinearMipmapLinearFilter
  tex.generateMipmaps = true
  tex.flipY = false
  tex.needsUpdate = true
  return tex
}

/** Tangent-space normal map (OpenGL convention, +Y up as glTF wants) from a
 *  height field in [0, 1] that wraps at the edges. */
export function normalMapFromHeight(height: Float32Array, size: number, strength: number): Pixels {
  const out = new Pixels(size, size)
  const at = (x: number, y: number) => height[(((y + size) % size) * size) + ((x + size) % size)]
  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      const dx = (at(x + 1, y) - at(x - 1, y)) * strength
      const dy = (at(x, y + 1) - at(x, y - 1)) * strength
      // Image rows grow downwards (v grows down), so +v is the image's -y:
      // the green channel carries -dh/dv in the OpenGL (+Y up) convention.
      const n = v3norm([-dx, dy, 1])
      const i = (y * size + x) * 4
      out.data[i] = (n[0] * 0.5 + 0.5) * 255
      out.data[i + 1] = (n[1] * 0.5 + 0.5) * 255
      out.data[i + 2] = (n[2] * 0.5 + 0.5) * 255
      out.data[i + 3] = 255
    }
  }
  return out
}
