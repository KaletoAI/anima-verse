#!/usr/bin/env node
/**
 * THE CLOTH MOTION of the Game-Admin preview (`packages/scene-render/src/clothMotion.ts`) against the shared vector
 * `shared/test-vectors/cloth_motion.json`, whose numbers are derived by hand in `native/tests/Derivations/cloth_motion.md`
 * (the native client runs the same file in `native/tests/ClothMotionVectorTests.cs`). The cases: [1] the part of a bone
 * name, [2]/[3] the build of a quad (particles, threads, bends, held), [4] at rest nothing moves, [5] a walk lags by
 * the integrator's closed form, [6] a tilted part falls by the relative gravity, [7] the way back to bind space,
 * [8] a stretched pose holds its drape, [9] the reach holds the tilted part, [10]-[12] the room by fit and opening, [13]-[15] the seam.
 *
 * Usage: node scripts/smoke_cloth_motion.mjs   (no server, no world; bundles scene-render with esbuild)
 */
import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises'
import { join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const ROOT = resolve(fileURLToPath(new URL('.', import.meta.url)), '..')

async function loadSR() {
  const dir = await mkdtemp(join(ROOT, 'scripts/.smoke-cloth-motion-'))
  try {
    const esbuild = await import(join(ROOT, 'node_modules/esbuild/lib/main.js'))
    const built = await esbuild.build({ stdin: { contents: "export * from './packages/scene-render/src/clothMotion';", resolveDir: ROOT, loader: 'ts' },
      bundle: true, platform: 'node', format: 'esm', write: false, outfile: join(dir, 'sr.mjs'), external: ['three', 'three/*'],
      logLevel: 'error' })
    const file = join(dir, 'sr.mjs')
    await writeFile(file, built.outputFiles[0].text, 'utf8')
    return await import(`file://${file}`)
  } finally {
    await rm(dir, { recursive: true, force: true })
  }
}

const SR = await loadSR()
const vec = JSON.parse(await readFile(join(ROOT, 'shared/test-vectors/cloth_motion.json'), 'utf8'))
const resolveFixtures = (v) => Array.isArray(v) ? v.map(resolveFixtures)
  : v && typeof v === 'object' ? ('$fixture' in v ? structuredClone(vec.fixtures[v.$fixture]) : Object.fromEntries(Object.entries(v).map(([k, x]) => [k, resolveFixtures(x)])))
    : v

function build(quad, plane, fab, partName) {
  const rest = quad.rest.flat(), n = rest.length / 3
  const cloth = new SR.ClothSkin(rest, quad.normals.flat(), new Array(n).fill(0), new Array(n).fill(1), true)
  const bodyRest = plane.rest.flat(), m = bodyRest.length / 3
  const body = SR.ClothBody.build(bodyRest, plane.normals.flat(), new Array(m).fill(0), new Array(m).fill(1), rest, 0.12)
  const fabric = SR.clothFabricOf({ fabric: 'silk', ...fab })
  const part = SR.ClothPart[partName]
  return { cloth: new SR.ClothMotion(fabric, cloth, quad.faces, new Array(n).fill(part), body), body }
}

const DISPATCH = {
  partsOf: (names) => names.map(SR.clothPartOf),
  build: (quad, plane, fab, part) => {
    const { cloth } = build(quad, plane, fab, part)
    return { particles: cloth.particles, edges: cloth.edges, bends: cloth.bendCount, held: cloth.heldCount }
  },
  seamed: (quad, plane, fab, part) => [...build(quad, plane, fab, part).cloth.seamed].map(Boolean),
  rooms: (quad, plane, fab, part) => [...build(quad, plane, fab, part).cloth.room],
  run: (quad, plane, fab, part, frames) => {
    const { cloth, body } = build(quad, plane, fab, part)
    frames.forEach((f, i) => { body.pose(f.mats, f.shift, i === 0); cloth.step(f.mats, f.shift, 0, 1 / 60) })
    const out = []
    for (let v = 0; v < cloth.outPoint.length / 3; v++) out.push([...cloth.outPoint.subarray(3 * v, 3 * v + 3)])
    return out
  },
  toBind: (m, p, n) => {
    const pos = new Float64Array(3), nrm = new Float64Array(3)
    SR.clothUnskin(m, 0, p, n, pos, nrm, 0)
    return { pos: [...pos], nrm: [...nrm] }
  },
}

function near(got, want, eps, path = '') {
  if (typeof want === 'number') return typeof got === 'number' && Math.abs(got - want) <= eps ? null : `${path}: got ${got}, want ${want}`
  if (Array.isArray(want)) {
    if (!Array.isArray(got) || got.length !== want.length) return `${path}: length ${got?.length} vs ${want.length}`
    for (let i = 0; i < want.length; i++) { const e = near(got[i], want[i], eps, `${path}[${i}]`); if (e) return e }
    return null
  }
  for (const k of Object.keys(want)) { const e = near(got?.[k], want[k], eps, `${path}.${k}`); if (e) return e }
  return null
}

let failures = 0
for (const c of vec.cases) {
  const fn = DISPATCH[c.fn]
  if (!fn) { console.log(`FAIL  ${c.label} — no dispatch for ${c.fn}`); failures++; continue }
  const err = near(fn(...resolveFixtures(c.args)), c.expect, c.eps ?? 1e-9)
  console.log(`${err ? 'FAIL' : 'PASS'}  ${c.label}${err ? ` — ${err}` : ''}`)
  if (err) failures++
}
if (failures) { console.log(`${failures} failure(s)`); process.exit(1) }
console.log('all ok')
