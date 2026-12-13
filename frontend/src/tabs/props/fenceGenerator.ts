import type * as THREE_NS from 'three'

export type FenceStyle = 'picket' | 'ranch' | 'stone_wall' | 'iron' | 'slat'

export interface FenceStyleDef {
  id: FenceStyle
  label: string
  defaultHeight: number
  defaultLength: number
  defaultColor: string
  materialKind: 'wood' | 'stone' | 'iron'
}

export const FENCE_STYLES: readonly FenceStyleDef[] = [
  { id: 'picket', label: 'Wooden picket fence', defaultHeight: 1.2, defaultLength: 2.5, defaultColor: '#a6825b', materialKind: 'wood' },
  { id: 'ranch', label: 'Split-rail ranch fence', defaultHeight: 1.15, defaultLength: 3.0, defaultColor: '#8c6b48', materialKind: 'wood' },
  { id: 'stone_wall', label: 'Coursed stone wall', defaultHeight: 1.35, defaultLength: 2.5, defaultColor: '#8d8b84', materialKind: 'stone' },
  { id: 'iron', label: 'Wrought-iron fence', defaultHeight: 1.5, defaultLength: 2.5, defaultColor: '#2c3035', materialKind: 'iron' },
  { id: 'slat', label: 'Modern privacy slat fence', defaultHeight: 1.8, defaultLength: 2.5, defaultColor: '#7a5c42', materialKind: 'wood' },
]

export interface FenceParams {
  style: FenceStyle
  length_m: number
  height_m: number
  thickness_m?: number
  seed: number
  color: string
  weathering: number // 0..1
  low?: boolean
}

export interface BuiltFence {
  group: THREE_NS.Group
  triangles: number
  dims: { width_m: number; depth_m: number; height_m: number }
  dispose: () => void
}

function mulberry32(seed: number): () => number {
  let a = (seed >>> 0) || 1
  return () => {
    a = (a + 0x6d2b79f5) >>> 0
    let t = Math.imul(a ^ (a >>> 15), 1 | a)
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
}

function hexToRgb(hex: string): [number, number, number] {
  const clean = hex.replace('#', '').trim()
  const full = clean.length === 3
    ? clean.split('').map((c) => c + c).join('')
    : clean.padEnd(6, '8').slice(0, 6)
  const n = Number.parseInt(full, 16)
  if (!Number.isFinite(n)) return [140, 120, 95]
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255]
}

function clampByte(v: number): number {
  return Math.max(0, Math.min(255, Math.round(v)))
}

function makeProceduralTexture(
  THREE: typeof THREE_NS,
  kind: 'wood' | 'stone' | 'iron',
  hex: string,
  weathering: number,
  seed: number,
): THREE_NS.CanvasTexture {
  const size = 512
  const canvas = document.createElement('canvas')
  canvas.width = size
  canvas.height = size
  const ctx = canvas.getContext('2d')!
  const [br, bg, bb] = hexToRgb(hex)
  const rng = mulberry32(seed + (kind === 'wood' ? 11 : kind === 'stone' ? 29 : 53))
  const w = Math.max(0, Math.min(1, weathering))

  ctx.fillStyle = `rgb(${br},${bg},${bb})`
  ctx.fillRect(0, 0, size, size)

  if (kind === 'wood') {
    // Wood grain streaks + subtle knots and weathering grime
    for (let y = 0; y < size; y += 2) {
      const wave = Math.sin(y * 0.07 + seed) * 10 + (rng() - 0.5) * (16 + w * 22)
      const dirt = w * (rng() * 24)
      ctx.fillStyle = `rgb(${clampByte(br + wave - dirt)},${clampByte(bg + wave * 0.9 - dirt)},${clampByte(bb + wave * 0.7 - dirt)})`
      ctx.fillRect(0, y, size, 2)
    }
    for (let i = 0; i < 40; i++) {
      const x = rng() * size
      const y = rng() * size
      const len = 30 + rng() * 140
      ctx.fillStyle = `rgba(30,20,10,${0.05 + w * 0.12})`
      ctx.fillRect(x, y, len, 1 + rng() * 2)
    }
  } else if (kind === 'stone') {
    // Coursed stone blocks with mortar lines + surface speckles
    const rows = 8
    const rowH = size / rows
    ctx.fillStyle = `rgb(${clampByte(br - 45)},${clampByte(bg - 45)},${clampByte(bb - 42)})`
    ctx.fillRect(0, 0, size, size)
    for (let r = 0; r < rows; r++) {
      const cols = 4
      const offset = (r % 2) * (size / (cols * 2))
      for (let c = -1; c <= cols; c++) {
        const bx = c * (size / cols) + offset
        const bw = size / cols - 4
        const delta = (rng() - 0.5) * (30 + w * 28)
        const moss = w > 0.35 && rng() < w * 0.4 ? 14 : 0
        ctx.fillStyle = `rgb(${clampByte(br + delta - moss * 0.5)},${clampByte(bg + delta + moss * 0.4)},${clampByte(bb + delta - moss * 0.6)})`
        ctx.fillRect(bx + 2, r * rowH + 2, bw, rowH - 4)
      }
    }
    for (let i = 0; i < 1800; i++) {
      const x = rng() * size
      const y = rng() * size
      const d = (rng() - 0.5) * 40
      ctx.fillStyle = d > 0 ? `rgba(255,255,255,${0.05 + w * 0.08})` : `rgba(0,0,0,${0.06 + w * 0.12})`
      ctx.fillRect(x, y, 2, 2)
    }
  } else {
    // Brushed wrought iron + optional rust flecks with weathering
    for (let i = 0; i < 1400; i++) {
      const x = rng() * size
      const y = rng() * size
      const d = (rng() - 0.5) * 24
      ctx.fillStyle = `rgba(${clampByte(br + d)},${clampByte(bg + d)},${clampByte(bb + d)},0.35)`
      ctx.fillRect(x, y, 6 + rng() * 20, 2)
    }
    if (w > 0.1) {
      for (let i = 0; i < Math.round(w * 260); i++) {
        ctx.fillStyle = `rgba(128,58,24,${0.12 + rng() * 0.25})`
        ctx.fillRect(rng() * size, rng() * size, 3 + rng() * 10, 3 + rng() * 8)
      }
    }
  }

  const tex = new THREE.CanvasTexture(canvas)
  tex.colorSpace = THREE.SRGBColorSpace
  tex.wrapS = THREE.RepeatWrapping
  tex.wrapT = THREE.RepeatWrapping
  tex.flipY = false
  tex.needsUpdate = true
  return tex
}

function makeBox(
  THREE: typeof THREE_NS,
  w: number,
  h: number,
  d: number,
  x: number,
  y: number,
  z: number,
  rotZ = 0,
  rotX = 0,
): THREE_NS.BufferGeometry {
  const g = new THREE.BoxGeometry(w, h, d)
  if (rotZ !== 0) g.rotateZ(rotZ)
  if (rotX !== 0) g.rotateX(rotX)
  g.translate(x, y, z)
  return g
}

export async function buildFenceMesh(params: FenceParams): Promise<BuiltFence> {
  const [THREE, { mergeGeometries }] = await Promise.all([
    import('three'),
    import('three/examples/jsm/utils/BufferGeometryUtils.js'),
  ])

  const length = Math.max(0.5, Math.min(20, params.length_m))
  const height = Math.max(0.3, Math.min(6, params.height_m))
  const weathering = Math.max(0, Math.min(1, params.weathering))
  const low = !!params.low
  const rng = mulberry32(params.seed)
  const styleDef = FENCE_STYLES.find((s) => s.id === params.style) ?? FENCE_STYLES[0]
  const parts: THREE_NS.BufferGeometry[] = []

  const addBox = (w: number, h: number, d: number, x: number, y: number, z: number, rz = 0, rx = 0) => {
    parts.push(makeBox(THREE, w, h, d, x, y, z, rz, rx))
  }

  const postCount = Math.max(2, Math.round(length / 2.2) + 1)
  const postStep = length / (postCount - 1)

  if (params.style === 'picket') {
    const postW = 0.095
    for (let i = 0; i < postCount; i++) {
      const px = -length / 2 + i * postStep
      const tilt = (rng() - 0.5) * 0.02 * weathering
      addBox(postW, height, postW, px, height / 2, 0, tilt)
      if (!low) {
        addBox(postW * 1.2, 0.035, postW * 1.2, px, height + 0.017, 0, tilt)
      }
    }
    // Two horizontal rails
    addBox(length, 0.07, 0.035, 0, height * 0.25, 0.025)
    addBox(length, 0.07, 0.035, 0, height * 0.76, 0.025)
    // Pickets
    const picketSpacing = low ? 0.19 : 0.13
    const picketW = low ? 0.12 : 0.088
    const count = Math.max(4, Math.floor((length - 0.06) / picketSpacing))
    const step = (length - 0.08) / Math.max(1, count - 1)
    for (let i = 0; i < count; i++) {
      const x = -length / 2 + 0.04 + i * step
      const hJitter = (rng() - 0.5) * 0.03 * weathering
      const rz = (rng() - 0.5) * 0.03 * weathering
      const ph = height * 0.94 + hJitter
      addBox(picketW, ph, 0.022, x, ph / 2 + 0.03, 0.052, rz)
      if (!low) {
        // Pointed tip cap
        const tip = new THREE.ConeGeometry(picketW * 0.62, 0.075, 4)
        tip.rotateY(Math.PI / 4)
        tip.scale(1, 1, 0.25)
        tip.translate(x, ph + 0.03 + 0.037, 0.052)
        parts.push(tip)
      }
    }
  } else if (params.style === 'ranch') {
    const postW = 0.12
    for (let i = 0; i < postCount; i++) {
      const px = -length / 2 + i * postStep
      const tilt = (rng() - 0.5) * 0.035 * weathering
      addBox(postW, height, postW, px, height / 2, 0, tilt)
    }
    const rails = height >= 1.3 ? 3 : 2
    for (let r = 0; r < rails; r++) {
      const y = height * (0.34 + (r * 0.52) / Math.max(1, rails - 1))
      const rz = (rng() - 0.5) * 0.015 * weathering
      addBox(length, 0.095, 0.045, 0, y, 0.065, rz)
    }
  } else if (params.style === 'stone_wall') {
    const wallD = params.thickness_m && params.thickness_m >= 0.1
      ? Math.max(0.15, Math.min(2.0, params.thickness_m))
      : Math.max(0.28, Math.min(0.65, height * 0.3))
    const capH = 0.09
    const bodyH = Math.max(0.2, height - capH)
    if (low) {
      addBox(length, bodyH, wallD, 0, bodyH / 2, 0)
      addBox(length + 0.02, capH, wallD + 0.06, 0, bodyH + capH / 2, 0)
    } else {
      const courses = Math.max(3, Math.round(bodyH / 0.24))
      const rowH = bodyH / courses
      const cols = Math.max(3, Math.round(length / 0.45))
      const colW = length / cols
      for (let r = 0; r < courses; r++) {
        const stagger = (r % 2) * (colW * 0.5)
        for (let c = 0; c < cols; c++) {
          const x0 = -length / 2 + c * colW + stagger
          let bw = colW - 0.014
          if (x0 >= length / 2) continue
          if (x0 + bw > length / 2) bw = length / 2 - x0
          if (bw < 0.08) continue
          const dz = (rng() - 0.5) * 0.024 * (0.4 + weathering)
          const dw = wallD + (rng() - 0.5) * 0.03 * (0.4 + weathering)
          addBox(bw, rowH - 0.01, dw, x0 + bw / 2, r * rowH + rowH / 2, dz)
        }
        if (stagger > 0.08) {
          const bw = stagger - 0.014
          addBox(bw, rowH - 0.01, wallD, -length / 2 + bw / 2, r * rowH + rowH / 2, 0)
        }
      }
      // Coping stones on top
      const capCols = Math.max(3, Math.round(length / 0.55))
      const capW = length / capCols
      for (let c = 0; c < capCols; c++) {
        const cx = -length / 2 + (c + 0.5) * capW
        addBox(capW - 0.012, capH, wallD + 0.07, cx, bodyH + capH / 2, 0)
      }
    }
  } else if (params.style === 'iron') {
    const postW = 0.08
    for (let i = 0; i < postCount; i++) {
      const px = -length / 2 + i * postStep
      addBox(postW, height, postW, px, height / 2, 0)
      if (!low) {
        const finial = new THREE.ConeGeometry(postW * 0.72, 0.14, 4)
        finial.rotateY(Math.PI / 4)
        finial.translate(px, height + 0.07, 0)
        parts.push(finial)
      }
    }
    // Bottom plinth & top/mid rails
    addBox(length, 0.04, 0.045, 0, 0.12, 0)
    addBox(length, 0.04, 0.045, 0, height * 0.84, 0)
    const barSpacing = low ? 0.2 : 0.12
    const barCount = Math.max(4, Math.floor((length - 0.14) / barSpacing))
    const step = (length - 0.16) / Math.max(1, barCount - 1)
    for (let i = 0; i < barCount; i++) {
      const x = -length / 2 + 0.08 + i * step
      const bh = height * 0.92
      addBox(0.022, bh, 0.022, x, bh / 2 + 0.04, 0)
      if (!low) {
        const spear = new THREE.ConeGeometry(0.024, 0.09, 4)
        spear.rotateY(Math.PI / 4)
        spear.translate(x, bh + 0.04 + 0.045, 0)
        parts.push(spear)
      }
    }
  } else {
    // Modern horizontal slat privacy fence
    const postW = 0.09
    for (let i = 0; i < postCount; i++) {
      const px = -length / 2 + i * postStep
      addBox(postW, height, postW, px, height / 2, 0)
    }
    const slatH = low ? 0.2 : 0.12
    const gap = 0.016
    const count = Math.max(3, Math.floor((height - 0.06) / (slatH + gap)))
    const step = (height - 0.08) / count
    for (let r = 0; r < count; r++) {
      const y = 0.05 + (r + 0.5) * step
      addBox(length - 0.02, step - gap, 0.026, 0, y, 0.045)
    }
  }

  // Ensure every geometry is non-indexed or consistently indexed before merging
  const normalized = parts.map((g) => (g.index ? g.toNonIndexed() : g))
  const merged = mergeGeometries(normalized, false)
  for (const g of parts) g.dispose()
  for (const g of normalized) g.dispose()
  if (!merged) throw new Error('Failed to merge fence geometry')

  // Ground strictly at y = 0 and generate clean planar UVs scaled in metres
  merged.computeBoundingBox()
  const bb = merged.boundingBox!
  if (Math.abs(bb.min.y) > 1e-5) {
    merged.translate(0, -bb.min.y, 0)
    merged.computeBoundingBox()
  }
  const finalBb = merged.boundingBox!
  const dims = {
    width_m: Math.max(0.05, Math.round((finalBb.max.x - finalBb.min.x) * 1000) / 1000),
    depth_m: Math.max(0.05, Math.round((finalBb.max.z - finalBb.min.z) * 1000) / 1000),
    height_m: Math.max(0.05, Math.round((finalBb.max.y - finalBb.min.y) * 1000) / 1000),
  }
  merged.computeVertexNormals()

  const pos = merged.attributes.position
  const norm = merged.attributes.normal
  const uvs = new Float32Array(pos.count * 2)
  for (let i = 0; i < pos.count; i++) {
    const nx = Math.abs(norm.getX(i))
    const ny = Math.abs(norm.getY(i))
    const nz = Math.abs(norm.getZ(i))
    if (ny >= nx && ny >= nz) {
      uvs[i * 2] = pos.getX(i) * 0.6
      uvs[i * 2 + 1] = pos.getZ(i) * 0.6
    } else if (nx >= nz) {
      uvs[i * 2] = pos.getZ(i) * 0.6
      uvs[i * 2 + 1] = pos.getY(i) * 0.6
    } else {
      uvs[i * 2] = pos.getX(i) * 0.6
      uvs[i * 2 + 1] = pos.getY(i) * 0.6
    }
  }
  merged.setAttribute('uv', new THREE.BufferAttribute(uvs, 2))

  const tex = makeProceduralTexture(THREE, styleDef.materialKind, params.color || styleDef.defaultColor, weathering, params.seed)
  const mat = new THREE.MeshStandardMaterial({
    name: `fence_${params.style}`,
    map: tex,
    roughness: styleDef.materialKind === 'iron' ? 0.45 + weathering * 0.35 : styleDef.materialKind === 'stone' ? 0.92 : 0.84,
    metalness: styleDef.materialKind === 'iron' ? 0.78 - weathering * 0.35 : 0.0,
  })
  const mesh = new THREE.Mesh(merged, mat)
  mesh.name = `fence_${params.style}`
  const group = new THREE.Group()
  group.name = `fence_${params.style}`
  group.add(mesh)

  const triangles = Math.round((merged.index ? merged.index.count : pos.count) / 3)
  return {
    group,
    triangles,
    dims,
    dispose: () => {
      merged.dispose()
      mat.dispose()
      tex.dispose()
    },
  }
}
