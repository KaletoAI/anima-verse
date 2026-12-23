#!/usr/bin/env node
/** Game-Admin -> Setup -> Atmosphere: the page resolves world and zones exactly like the server.
 *
 * Usage:  node scripts/smoke_atmosphere_admin_math.mjs   (from the repo root; bundles with node_modules/esbuild)
 *         PYTHON=/path/to/python …                       (default ./.venv/bin/python)
 *
 * The page shows EFFECTIVE values and marks where each one comes from, so its TypeScript twin of
 * app/core/atmosphere.py (frontend/src/tabs/setup/atmosphereMath.ts) must give the server's answer.
 *
 * [1] By hand, from the PRESETS and DEFAULTS of atmosphere.py and the order of the zones spec § 1
 *     (defaults -> world preset -> world values -> zone preset -> zone values):
 *   a) World {overcast, fog.start_m 80}, zone {fog.end_m 200}, no preset: the zone inherits. fog.start_m 80
 *      (world), fog.end_m 200 (own; overcast has 360), daylight_max 0.6 and mapper filmic (world, overcast),
 *      fog.density 1 (world: nobody names it, it still comes from there), preset "overcast".
 *   b) World {neon_night, bloom.threshold 0.7}, zone {dusk}: dusk names visual_hour 17.6, the glow
 *      #ff8a4c / 0.3, fog 120–450 and bloom threshold 1 -> origin preset, also over the world's own 0.7.
 *      It does not name sky.stars (neon: false), fog.density (neon: 0.92), light_budget (neon: 16) -> world.
 *   c) World {rain_night}, zone {default, visual_hour 5}: nothing is inherited. visual_hour 5 (own),
 *      weather.mode off, stars true, mapper linear, light_budget null -> all origin preset.
 *   d) World {neon_night}, zone {sky.horizon_glow null, sky.horizon_day "#ABCDEF"}: null switches the glow
 *      off and is an own value; the colour comes back in lower case as the server stores it.
 *   e) The world itself, {neon_night, fog.end_m 90}: fog.end_m 90 own, fog.start_m 15 preset, and sky.moon
 *      false preset; a world never says "world".
 * [2] The same cases, every preset in every other and some odd ones through atmosphere.resolve /
 *     resolve_zone: deep equal, the preset name included.
 * [3] putValue: sets one leaf and leaves the input alone; dropping the last value of a group drops the group,
 *     and the emptied object inside a group (ambient.day);
 *     dropping one of two keeps the other. dropValue: half of a height fog or glow goes with the other half when
 *     the layer below has none (default has no height fog), and stays when it has.
 * [4] zoneId: the server's form zone-<8 hex> (set_atmosphere_zone: secrets.token_hex(4)), never a taken one.
 * [5] refusedZones finds the zones a refusal names by label (config_admin puts "atmosphere: " in front),
 *     (cut at 80 characters), by id without a label, by "#n" without both; nothing for a refusal about the world. The texts come from
 *     the server's own validate_world.
 * [6] outlineCrosses is world_geometry.polygon_self_intersects. By hand: the bow tie (0,0) (4,4) (4,0) (0,4)
 *     crosses at (2,2) (x = z meets x + z = 4), as an open line too: those are its first and third edge; the L
 *     does not; (0,0) (4,0) (4,4) (2,0) touches its first edge with the last corner -> true. An open line leaves
 *     out the edge back to the start: (0,0) (4,4) (8,0) (8,3) is clean while drawn, closed its last edge
 *     z = 3x/8 meets the second, z = 8 - x, at x = 5.82 -> true. Then 400 pseudo-random rings: the server's answer.
 */
import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'

const A = [{ preset: 'overcast', fog: { start_m: 80 } }, { fog: { end_m: 200 } }]
const B = [{ preset: 'neon_night', bloom: { threshold: 0.7 } }, { preset: 'dusk' }]
const C = [{ preset: 'rain_night' }, { preset: 'default', visual_hour: 5 }]
const D = [{ preset: 'neon_night' }, { sky: { horizon_glow: null, horizon_day: '#ABCDEF' } }]
const E = { preset: 'neon_night', fog: { end_m: 90 } }
const NAMES = ['default', 'neon_night', 'rain_night', 'overcast', 'dusk']
const CASES = [A, B, C, D, [{}, {}], [E, {}],
  ...NAMES.flatMap(world => NAMES.map(zone => [{ preset: world, sky: { stars: true } }, { preset: zone, ambient: { day: { intensity: 2 } } }])),
  [{ preset: 'gone' }, { preset: 'gone too' }],
  [{ fog: { height: { height_m: 4, falloff_m: 12 } } }, { fog: { height: { height_m: 9 } } }],
  [{ visual_hour: [20, 4] }, { visual_hour: 'follow', light_budget: null, weather: { mode: 'fixed', wetness: null } }]]
const SQUARE = [[0, 0], [10, 0], [10, 10], [0, 10]]
const TIE = [[0, 0], [4, 4], [4, 0], [0, 4]]
const ELL = [[0, 0], [40, 0], [40, 20], [20, 20], [20, 40], [0, 40]]
const PIN = [[0, 0], [4, 0], [4, 4], [2, 0]]
let seed = 7
const roll = n => (seed = (seed * 1103515245 + 12345) % 2147483648) % n
const RINGS = [TIE, ELL, PIN, ...Array.from({ length: 400 }, () =>
  Array.from({ length: 4 + roll(6) }, () => [roll(97) % 12, roll(89) % 12]))]
  .filter(ring => String(ring[0]) !== String(ring[ring.length - 1])) // refused for another reason
const REFUSED = [
  [{}, [{ id: 'a', label: 'North', polygon: SQUARE }, { id: 'b', label: 'Neon', polygon: SQUARE, blend_m: 301 }], [1]],
  [{}, [{ id: 'a', label: 'Same', polygon: SQUARE }, { id: 'b', label: 'Same', polygon: SQUARE, priority: 1.5 }], [0, 1]],
  [{}, [{ id: 'a', label: '', polygon: SQUARE }], [0]],
  [{}, [{ id: '', label: ' ', polygon: SQUARE }], [0]],
  [{}, [{ id: 'a', label: 'x'.repeat(81), polygon: SQUARE }], [0]],
  [{ fog: { start_m: 20, end_m: 100 } }, [{ id: 'a', label: 'Heir', polygon: SQUARE, fog: { start_m: 150 } }], [0]],
  [{ fog: { start_m: 200, end_m: 100 } }, [{ id: 'a', label: 'Heir', polygon: SQUARE }], []],
]

if (!process.env.ATMOSPHERE_MATH_BUNDLED) {
  const tmp = mkdtempSync(join(tmpdir(), 'atmosphere-math-'))
  try {
    const root = fileURLToPath(new URL('../', import.meta.url))
    const py = spawnSync(process.env.PYTHON ?? './.venv/bin/python', ['-c', [
      'import json, sys',
      'from app.core import atmosphere as a',
      'from app.routes.world_settings import get_atmosphere_catalog',
      'sent = json.load(sys.stdin)',
      'from app.core.world_geometry import polygon_self_intersects',
      'def refusal(world, zones):',
      '    try:',
      '        a.validate_world({"settings": world, "zones": zones})',
      '    except ValueError as e:',
      '        return f"atmosphere: {e}"',
      'print(json.dumps({"catalog": get_atmosphere_catalog(),',
      '  "resolved": [[a.resolve(w), a.resolve_zone(w, z)] for w, z in sent["cases"]],',
      '  "crosses": [polygon_self_intersects(r) for r in sent["rings"]],',
      '  "refusals": [refusal(w, z) for w, z, _ in sent["refused"]]}))',
    ].join('\n')], { encoding: 'utf8', input: JSON.stringify({ cases: CASES, refused: REFUSED, rings: RINGS }),
      env: { ...process.env, PYTHONPATH: root, STORAGE_DIR: tmp, INSTANCE_DIR: tmp } })
    assert.equal(py.status, 0, py.error ? String(py.error) : py.stderr)
    const output = join(tmp, 'smoke.mjs')
    const built = spawnSync('node_modules/esbuild/bin/esbuild', [fileURLToPath(import.meta.url), '--bundle',
      '--platform=node', '--format=esm', `--outfile=${output}`], { stdio: 'inherit' })
    assert.equal(built.status, 0)
    const run = spawnSync('node', [output], { stdio: 'inherit',
      env: { ...process.env, ATMOSPHERE_MATH_BUNDLED: '1', ATMOSPHERE_SERVER: py.stdout.trim().split('\n').pop() } })
    process.exitCode = run.status ?? 1
  } finally { rmSync(tmp, { recursive: true, force: true }) }
} else {
  const math = await import('../frontend/src/tabs/setup/atmosphereMath.ts')
  const { getAt } = await import('../frontend/src/tabs/setup/schemaValues.ts')
  const server = JSON.parse(process.env.ATMOSPHERE_SERVER)
  const cat = server.catalog

  // [1] by hand
  const zoneCase = (name, [world, zone], preset, expected) => {
    const got = math.resolveZone(cat, world, zone)
    const origin = math.zoneOrigins(cat, zone)
    if (preset) assert.equal(got.preset, preset, name)
    for (const [path, value, from] of expected) {
      assert.deepEqual(getAt(got, path), value, `${name}: ${path}`)
      assert.equal(origin(path), from, `${name}: origin of ${path}`)
    }
  }
  zoneCase('a', A, 'overcast', [['fog.start_m', 80, 'world'], ['fog.end_m', 200, 'own'], ['daylight_max', 0.6, 'world'],
    ['tonemap.mapper', 'filmic', 'world'], ['fog.density', 1, 'world']])
  zoneCase('b', B, 'dusk', [['visual_hour', 17.6, 'preset'], ['sky.horizon_glow', { color: '#ff8a4c', strength: 0.3 }, 'preset'],
    ['fog.start_m', 120, 'preset'], ['fog.end_m', 450, 'preset'], ['bloom.threshold', 1, 'preset'],
    ['sky.stars', false, 'world'], ['fog.density', 0.92, 'world'], ['light_budget', 16, 'world']])
  zoneCase('c', C, 'default', [['visual_hour', 5, 'own'], ['weather.mode', 'off', 'preset'], ['sky.stars', true, 'preset'],
    ['tonemap.mapper', 'linear', 'preset'], ['light_budget', null, 'preset']])
  zoneCase('d', D, 'neon_night', [['sky.horizon_glow', null, 'own'], ['sky.horizon_day', '#abcdef', 'own']])
  const world = math.resolveWorld(cat, E)
  const origin = math.worldOrigins(E)
  for (const [path, value, from] of [['fog.end_m', 90, 'own'], ['fog.start_m', 15, 'preset'], ['sky.moon', false, 'preset']]) {
    assert.deepEqual(getAt(world, path), value, 'e: ' + path)
    assert.equal(origin(path), from, 'e: origin of ' + path)
  }

  // [2] the server
  CASES.forEach(([w, z], i) => {
    assert.deepEqual(math.resolveWorld(cat, w), server.resolved[i][0], `world of case ${i}`)
    assert.deepEqual(math.resolveZone(cat, w, z), server.resolved[i][1], `zone of case ${i}`)
  })

  // [3] one own value
  const own = { preset: 'dusk', fog: { start_m: 50 } }
  assert.deepEqual(math.putValue(own, 'sky.horizon_glow.strength', 1), { ...own, sky: { horizon_glow: { strength: 1 } } })
  assert.deepEqual(math.putValue(own, 'fog.start_m', undefined), { preset: 'dusk' })
  assert.deepEqual(math.putValue({ fog: { start_m: 50, end_m: 90 } }, 'fog.end_m', undefined), { fog: { start_m: 50 } })
  assert.deepEqual(math.putValue({ ambient: { day: { intensity: 2 } } }, 'ambient.day.intensity', undefined), {})
  assert.deepEqual(math.putValue({ ambient: { day: { intensity: 2 }, night: { intensity: 1 } } }, 'ambient.day.intensity', undefined),
    { ambient: { night: { intensity: 1 } } })
  assert.deepEqual(math.putValue({ visual_hour: 3 }, 'visual_hour', undefined), {})
  assert.deepEqual(own, { preset: 'dusk', fog: { start_m: 50 } })

  const drop = (world, zone, path) => math.dropValue(zone, path, own => math.resolveZone(cat, world, own))
  const mist = { fog: { height: { height_m: 9, falloff_m: 12 } } }
  assert.deepEqual(drop({}, mist, 'fog.height.height_m'), {})
  assert.deepEqual(drop({ fog: { height: { height_m: 4, falloff_m: 6 } } }, mist, 'fog.height.height_m'), { fog: { height: { falloff_m: 12 } } })
  assert.deepEqual(drop({ sky: { horizon_glow: null } }, { sky: { stars: false, horizon_glow: { color: '#112233', strength: 0.4 } } },
    'sky.horizon_glow.color'), { sky: { stars: false } })
  assert.deepEqual(drop({}, { fog: { start_m: 50, end_m: 90 } }, 'fog.end_m'), { fog: { start_m: 50 } })

  // [4] ids
  const ids = Array.from({ length: 50 }, () => math.zoneId([]))
  for (const id of ids) assert.match(id, /^zone-[0-9a-f]{8}$/)
  let calls = 0
  assert.equal(math.zoneId([{ id: 'zone-00000001' }], () => (calls++ ? '00000002' : '00000001')), 'zone-00000002')

  // [5] whose refusal
  REFUSED.forEach(([, zones, expected], i) => {
    const message = server.refusals[i]
    assert.ok(message, `the server refuses case ${i}`)
    const got = math.refusedZones(cat, message, zones)
    assert.deepEqual(got.at, expected, message)
    if (expected.length) assert.ok(got.reason && !got.reason.includes('zone "'), got.reason)
  })
  // [6] a crossing outline
  const { outlineCrosses } = await import('../frontend/src/tabs/setup/zoneOutline.ts')
  assert.deepEqual([TIE, ELL, PIN].map(ring => outlineCrosses(ring)), [true, false, true])
  assert.equal(outlineCrosses(TIE, false), true)
  assert.equal(outlineCrosses(ELL, false), false)
  const late = [[0, 0], [4, 4], [8, 0], [8, 3]]
  assert.deepEqual([outlineCrosses(late, false), outlineCrosses(late)], [false, true])
  RINGS.forEach((ring, i) => assert.equal(outlineCrosses(ring), server.crosses[i], JSON.stringify(ring)))
  assert.ok(new Set(server.crosses).size === 2)

  console.log(`atmosphere admin math: ${CASES.length} cases equal to the server, hand cases a-e, put, ids, refusals, ${RINGS.length} outlines: OK`)
}
