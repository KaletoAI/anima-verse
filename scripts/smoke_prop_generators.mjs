/**
 * Procedural Plant + Rock generators of the prop variant tab (terrain look
 * stage 4b): the browser code itself, bundled for node, checked numerically
 * and exported to GLB through three's GLTFExporter, then fed to the server's
 * upload validator (app.core.model_validate.validate_static_glb).
 *
 * Usage:
 *   node scripts/smoke_prop_generators.mjs [--out DIR]
 *     --out DIR   keep every exported GLB (<kind>-<preset>[-<season>]-<tier>.glb)
 *
 * Needs esbuild + three in node_modules and ./.venv/bin/python for the validator
 * (PYTHON=<interpreter> overrides it).
 *
 * Expected triangle counts, derived by hand from the formulas in the
 * generators' docstrings (default density 0.6, i.e. the panel's default):
 *
 * Plants (card = 2 segments = 4 tris full, flat = 2 tris low; strip = 2·segs;
 * tube = 2·segs·sides):
 *   bush     full: cards round(120+260·0.6)=276 → 1104, stems 6 × (4 segs × 5 sides × 2)=240 → 1344
 *            low:  cards round(276·0.3)=83 flat → 166, stems 3 × (2 × 3 × 2)=36 → 202
 *   hedge    full: round(140+280·0.6)=308 → 1232, stems 8 × 40 = 320 → 1552
 *            low:  round(308·0.3)=92 → 184, stems 36 → 220
 *   fern     full: fronds round(12+8.4)=20 × 6 segs × 2 = 240;  low: round(10)=10 × 3 × 2 = 60
 *   flowers  full: leaves round(10+8.4)=18 × 8 = 144; flowers round(5+5.4)=10 × (stem 2×3×2=12 + 2 head cards 4) = 160 → 304
 *            low:  leaves round(18·0.4)=7 × 4 = 28; flowers round(10·0.5)=5 × 2 = 10 → 38
 *   grass    full: blades round(24+33.6)=58 × 8 = 464; plumes round(3+3.6)=7 × 2 cards × 2 = 28 → 492
 *            low:  blades round(58·0.35)=20 × 4 = 80; plumes round(3.5)=4 × 2 = 8 → 88
 *   reed     full: blades round(16+18)=34 × 8 = 272; cattails round(3+3)=6 × (stem 2×4×2=16 + head 4×6×2=48 + spike 1×3×2=6) = 420 → 692
 *            low:  blades round(34·0.35)=12 × 4 = 48; cattails 3 × (stem 2×3×2=12 + head 4×4×2=32) = 132 → 180
 *   dry_shrub full: mains 5+round(1.8)=7, each 40 (4×5×2) + 3 × 24 (3×4×2) + 6 × 12 (2×3×2) = 184 → 1288;
 *                   tips per main 1 + 3 + 6 = 10 → 70, leaves round(70·0.9·1.1)=69 × 4 = 276 → 1564
 *            low:  per main 24 (4×3×2) + 3 × 18 (3×3×2) = 78 → 546; tips 1 + 3 = 4 → 28,
 *                  leaves round(28·0.9·1.1)=28 × 2 = 56 → 602
 *
 * Rocks (IcosahedronGeometry(1, detail) has 20·(detail+1)² triangles):
 *   boulder 11/3 → 2880 / 320;  slab 10/3 → 2420 / 320;  cliff 12/4 → 3380 / 500
 *   cluster main 9/3 (2000/320) + n ∈ [3, 5] satellites 5/1 (720/80)
 *   pebbles n ∈ [14, 22] pebbles 3/1 (320/80), the low tier keeps ceil(n/2)
 *
 * Flat base: the faces lying on y = 0 cover more than 4 % of the bounding
 * footprint (1 % for the pebble pile, whose pebbles mostly lie on each other);
 * an uncut sphere touches the ground in a point, i.e. 0 %.
 */
import assert from 'node:assert/strict'
import { buildSync } from 'esbuild'
import { spawnSync } from 'node:child_process'
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { deflateSync } from 'node:zlib'

const REPO = fileURLToPath(new URL('../', import.meta.url))
const outArg = process.argv.indexOf('--out')
const keepDir = outArg > 0 ? process.argv[outArg + 1] : ''

// ── Browser surface GLTFExporter needs: OffscreenCanvas → PNG, FileReader ──
const CRC = new Int32Array(256).map((_, n) => {
  let c = n
  for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1
  return c
})
function crc32(buf) {
  let c = -1
  for (const b of buf) c = CRC[(c ^ b) & 255] ^ (c >>> 8)
  return (c ^ -1) >>> 0
}
function png(w, h, rgba) {
  const raw = Buffer.alloc((w * 4 + 1) * h)
  for (let y = 0; y < h; y++) {
    raw[y * (w * 4 + 1)] = 0
    Buffer.from(rgba.buffer, rgba.byteOffset + y * w * 4, w * 4).copy(raw, y * (w * 4 + 1) + 1)
  }
  const chunk = (type, data) => {
    const len = Buffer.alloc(4); len.writeUInt32BE(data.length)
    const td = Buffer.concat([Buffer.from(type), data])
    const crc = Buffer.alloc(4); crc.writeUInt32BE(crc32(td))
    return Buffer.concat([len, td, crc])
  }
  const ihdr = Buffer.alloc(13)
  ihdr.writeUInt32BE(w, 0); ihdr.writeUInt32BE(h, 4); ihdr[8] = 8; ihdr[9] = 6
  return Buffer.concat([Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]), chunk('IHDR', ihdr),
    chunk('IDAT', deflateSync(raw)), chunk('IEND', Buffer.alloc(0))])
}
globalThis.ImageData = class { constructor(data, w, h) { this.data = data; this.width = w; this.height = h } }
globalThis.OffscreenCanvas = class {
  constructor(w, h) { this.width = w; this.height = h; this.pixels = null }
  getContext() {
    const canvas = this
    return {
      translate() { throw new Error('unexpected flipY export') }, scale() { throw new Error('unexpected flipY export') },
      putImageData(img) { canvas.pixels = img },
    }
  }
  async convertToBlob({ type }) {
    assert.equal(type, 'image/png')
    return new Blob([png(this.width, this.height, this.pixels.data)], { type })
  }
}
globalThis.FileReader = class {
  readAsArrayBuffer(blob) { blob.arrayBuffer().then((r) => { this.result = r; this.onloadend() }) }
}

const work = mkdtempSync(join(tmpdir(), 'propgen-'))
try {
  const bundle = join(work, 'gen.mjs')
  buildSync({
    stdin: {
      resolveDir: join(REPO, 'frontend/src/tabs/props'),
      contents: "export * as THREE from 'three'\n" +
        "export { GLTFExporter } from 'three/examples/jsm/exporters/GLTFExporter.js'\n" +
        "export { buildPlant, PLANT_PRESETS, PLANT_SEASONS } from './plantGenerator'\n" +
        "export { buildRock, ROCK_PRESETS } from './rockGenerator'\n",
      loader: 'ts',
    },
    bundle: true, format: 'esm', platform: 'node', outfile: bundle, logLevel: 'error',
  })
  const G = await import(pathToFileURL(bundle).href)
  const { THREE } = G
  const exporter = new G.GLTFExporter()
  const glbs = []
  const exportGlb = async (name, built) => {
    const buf = await exporter.parseAsync(built.group, { binary: true, onlyVisible: true })
    assert.ok(buf instanceof ArrayBuffer, name + ': binary GLB')
    const path = join(keepDir || work, name + '.glb')
    writeFileSync(path, Buffer.from(buf))
    // The glTF JSON chunk: what the native importer will read.
    const dv = new DataView(buf)
    const jsonLen = dv.getUint32(12, true)
    const json = JSON.parse(Buffer.from(buf, 20, jsonLen).toString('utf8'))
    glbs.push({ name, path })
    return json
  }
  if (keepDir) mkdirSync(keepDir, { recursive: true })

  const same = (a, b) => a.length === b.length && a.every((v, i) => v === b[i])
  const near = (a, b, eps, why) => assert.ok(Math.abs(a - b) <= eps, why + ': ' + a + ' vs ' + b)
  const bounds = (pos) => {
    const min = [Infinity, Infinity, Infinity], max = [-Infinity, -Infinity, -Infinity]
    for (let i = 0; i < pos.length; i += 3) for (let k = 0; k < 3; k++) {
      min[k] = Math.min(min[k], pos[i + k]); max[k] = Math.max(max[k], pos[i + k])
    }
    return { min, max }
  }

  // ── Plants ──
  const PLANT_TRIS = {
    bush: [1344, 202], hedge: [1552, 220], fern: [240, 60], flowers: [304, 38],
    grass: [492, 88], reed: [692, 180], dry_shrub: [1564, 602],
  }
  const plantRows = []
  for (const def of G.PLANT_PRESETS) {
    const base = { preset: def.id, seed: 7, size_m: def.defaultSize, density: 0.6, leaf_color: def.leaf,
      leaf_color2: def.leaf2, flower_color: def.flower, season: 'default' }
    const full = G.buildPlant(THREE, base)
    const again = G.buildPlant(THREE, base)
    const other = G.buildPlant(THREE, { ...base, seed: 8 })
    const low = G.buildPlant(THREE, { ...base, low: true })
    assert.ok(same(full.positions, again.positions) && same(full.texture, again.texture), def.id + ': same seed, same plant')
    assert.ok(!same(full.positions, other.positions), def.id + ': another seed, another plant')
    assert.deepEqual([full.triangles, low.triangles], PLANT_TRIS[def.id], def.id + ': triangles full/low')
    assert.ok(low.triangles < full.triangles, def.id + ': low tier smaller')
    for (const [tier, b] of [['full', full], ['low', low]]) {
      const bb = bounds(b.positions)
      near(bb.max[1], def.defaultSize, 1e-4, def.id + ' ' + tier + ': height = size')
      near(bb.min[1], 0, 1e-6, def.id + ' ' + tier + ': base at y = 0')
      const json = await exportGlb('plant-' + def.id + '-' + tier, b)
      assert.equal(json.materials.length, 1, def.id + ': one material')
      assert.equal(json.materials[0].alphaMode, 'MASK', def.id + ': alpha cut')
      assert.equal(json.materials[0].doubleSided, true, def.id + ': double sided')
      assert.ok(json.materials[0].pbrMetallicRoughness.baseColorTexture, def.id + ': atlas embedded')
    }
    plantRows.push(def.id + ' ' + full.triangles + '/' + low.triangles + ' (' + full.dims.width_m + '×' + full.dims.depth_m + '×' + full.dims.height_m + ' m)')
    for (const b of [full, again, other, low]) b.dispose()
  }
  // Every season path of the palette builds (bush goes bare in winter, grass dry).
  for (const season of G.PLANT_SEASONS.map((s) => s.id)) {
    for (const preset of ['bush', 'grass', 'flowers']) {
      const def = G.PLANT_PRESETS.find((p) => p.id === preset)
      const b = G.buildPlant(THREE, { preset, seed: 3, size_m: 1, density: 0.6, leaf_color: def.leaf,
        leaf_color2: def.leaf2, flower_color: def.flower, season })
      assert.ok(b.triangles > 0, preset + ' ' + season + ': has geometry')
      near(bounds(b.positions).max[1], 1, 1e-4, preset + ' ' + season + ': height')
      if (keepDir) await exportGlb('plant-' + preset + '-' + season + '-full', b)
      b.dispose()
    }
  }

  // ── Rocks ──
  const rockRows = []
  for (const def of G.ROCK_PRESETS) {
    const base = { preset: def.id, seed: 11, size_m: def.defaultSize, roughness: def.defaultRoughness,
      angularity: def.defaultAngularity, color: def.defaultColor, moss: 0.35 }
    const full = G.buildRock(THREE, base)
    const again = G.buildRock(THREE, base)
    const other = G.buildRock(THREE, { ...base, seed: 12 })
    const low = G.buildRock(THREE, { ...base, low: true })
    assert.ok(same(full.positions, again.positions) && same(full.texture, again.texture), def.id + ': same seed, same rock')
    assert.ok(!same(full.positions, other.positions), def.id + ': another seed, another rock')
    const n = full.stones
    const expected = {
      boulder: [2880, 320], slab: [2420, 320], cliff: [3380, 500],
      cluster: [2000 + (n - 1) * 720, 320 + (n - 1) * 80],
      pebbles: [n * 320, Math.ceil(n / 2) * 80],
    }[def.id]
    if (def.id === 'cluster') assert.ok(n - 1 >= 3 && n - 1 <= 5, 'cluster: 3..5 satellites, got ' + (n - 1))
    if (def.id === 'pebbles') assert.ok(n >= 14 && n <= 22, 'pebbles: 14..22, got ' + n)
    assert.deepEqual([full.triangles, low.triangles], expected, def.id + ': triangles full/low')
    for (const [tier, b] of [['full', full], ['low', low]]) {
      const bb = bounds(b.positions)
      near(Math.max(bb.max[0] - bb.min[0], bb.max[2] - bb.min[2]), def.defaultSize, 1e-4, def.id + ' ' + tier + ': extent = size')
      near(bb.min[1], 0, 1e-6, def.id + ' ' + tier + ': base at y = 0')
      // Flat base: the downward faces lying on y = 0 cover a real share of
      // the footprint (a sphere would touch the ground in one point).
      const g = b.group.children[0].geometry
      const pos = g.getAttribute('position').array, idx = g.getIndex().array
      let baseArea = 0
      for (let i = 0; i < idx.length; i += 3) {
        const [a, c, d] = [idx[i] * 3, idx[i + 1] * 3, idx[i + 2] * 3]
        if (pos[a + 1] > 1e-5 || pos[c + 1] > 1e-5 || pos[d + 1] > 1e-5) continue
        baseArea += Math.abs((pos[c] - pos[a]) * (pos[d + 2] - pos[a + 2]) - (pos[d] - pos[a]) * (pos[c + 2] - pos[a + 2])) / 2
      }
      const foot = (bb.max[0] - bb.min[0]) * (bb.max[2] - bb.min[2])
      assert.ok(baseArea / foot > (def.id === 'pebbles' ? 0.01 : 0.04), def.id + ' ' + tier + ': flat base share ' + (baseArea / foot).toFixed(3))
      const json = await exportGlb('rock-' + def.id + '-' + tier, b)
      assert.ok(json.materials.every((m) => m.normalTexture && m.pbrMetallicRoughness.baseColorTexture), def.id + ': albedo + normal map')
      assert.ok(json.materials.every((m) => !m.alphaMode && !m.doubleSided), def.id + ': opaque, single sided')
      if (tier === 'full') rockRows.push(def.id + ' ' + full.triangles + '/' + low.triangles + ' stones ' + n + ' moss-mats ' + json.materials.length +
        ' (' + full.dims.width_m + '×' + full.dims.depth_m + '×' + full.dims.height_m + ' m)')
    }
    const bare = G.buildRock(THREE, { ...base, moss: 0 })
    assert.equal(bare.group.children[0].material.length ?? 1, 1, def.id + ': no moss = one material')
    for (const b of [full, again, other, low, bare]) b.dispose()
  }

  // ── The server's upload validator on every exported file ──
  const python = process.env.PYTHON || join(REPO, '.venv/bin/python')
  const py = spawnSync(python, ['-c', [
    'import json, sys',
    'sys.path.insert(0, sys.argv[1])',
    'from app.core.model_validate import validate_static_glb',
    'bad = []',
    'for p in sys.argv[2:]:',
    '    r = validate_static_glb(open(p, "rb").read())',
    '    if not r["ok"]: bad.append((p, r["errors"]))',
    'print(json.dumps({"checked": len(sys.argv) - 2, "bad": bad}))',
  ].join('\n'), REPO, ...glbs.map((g) => g.path)], { encoding: 'utf8', env: { ...process.env, PYTHONPATH: REPO } })
  assert.equal(py.status, 0, py.error ? python + ': ' + py.error.message : py.stderr)
  const verdict = JSON.parse(py.stdout.trim().split('\n').pop())
  assert.deepEqual(verdict.bad, [], 'validate_static_glb refused files')
  console.log('plants (full/low tris): ' + plantRows.join('; '))
  console.log('rocks (full/low tris): ' + rockRows.join('; '))
  console.log('prop generators: PASS (' + G.PLANT_PRESETS.length + ' plant + ' + G.ROCK_PRESETS.length +
    ' rock presets; determinism, hand-derived triangle counts, size, base at y = 0, low < full; ' +
    verdict.checked + ' GLBs pass validate_static_glb)')
} finally {
  rmSync(work, { recursive: true, force: true })
}
