#!/usr/bin/env node
/** Game-Admin -> Setup -> Atmosphere -> Backdrop: the page's arithmetic against the server's rules.
 *
 * Usage:  node scripts/smoke_backdrop_admin_math.mjs   (from the repo root; bundles with node_modules/esbuild)
 *         PYTHON=/path/to/python …                     (default ./.venv/bin/python)
 *
 * frontend/src/tabs/setup/backdropMath.ts decides which section a direction belongs to and what is stored;
 * app/core/backdrop.py decides what is accepted (validate_settings) and drawn (get_payload).
 *
 * By hand, from the figure compass of contract § A1.8 (0 = south, 90 = east, 180 = north, 270 = west; 45° each):
 *  [1] On a compass with north up and y growing downwards N is (0,-r), E (r,0), S (0,r), W (-r,0),
 *      NE (r/√2, -r/√2). Clockwise from a gap: {N,NE,NW} -> NW,N,NE; {SW,S,SE} -> SE,S,SW; all -> N first.
 *  [2] Sections A {NW,N,NE}, B {SE,S,SW}. A selected: E -> A NW,N,NE,E. SE -> A SE,NW,N,NE (it follows a gap, clockwise from N the first), B S,SW. N again -> A NE,NW
 *      (two runs; clockwise after a gap: NE, NW). A {N}: N -> blocked 0. B {S}, A takes S -> blocked 1. A section
 *      without arcs holds all eight: freeing S leaves seven from SW on to SE. A stored section
 *      with unknown words only ("north") holds nothing, so it loses nothing and blocks no click of another.
 *      The input is never changed.
 *  [3] Payload: [NW,N,NE] alone 3·45-22.5 = 112.5 … 5·45+22.5 = 247.5, key `backdrop`. With B: `backdrops`, S first,
 *      7·45-22.5 = 292.5 … 292.5+135 = 427.5, no seam (E and W are empty). A with E too: its low end is
 *      2·45-22.5 = 67.5, it touches B's SE there: 6° over it each -> A [61.5, 247.5], B [292.5, 433.5].
 *      Switched on with nothing stored: one mountain section, [0, 360].
 *  [4] 400 pseudo-random clicks, additions, removals and switches from an empty world: validate_settings accepts every
 *      state; no direction is lost or doubled. An empty `arcs`, what a block prevents, is refused beside
 *      another section, and alone it draws all around.
 *  [5] A dial of a style changes its payload block, a dial of the other style alone does not (STYLE_DIALS).
 *  [6] storeBackdrop: from {}, from {game: {x: 1}} and from a stored section, a change and its way back give the loaded
 *      values byte for byte; the last stored section says clear; the other fields of `game` stay.
 *  [7] A refusal of the server leads to its section: index 1 for the second, -1 for "on without a section", null for a
 *      refusal of the atmosphere.
 *  [8] tower_min_m 110 under height 120 is allowed, 111 is not (gap 10); mountains do not care.
 *  [9] The switch reads true, 1, 2.5 as on and false, 0, "true", null, nothing as off, like is_enabled.
 */
import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'

if (!process.env.BACKDROP_MATH_TMP) {
  const tmp = mkdtempSync(join(tmpdir(), 'backdrop-math-'))
  try {
    const output = join(tmp, 'smoke.mjs')
    const built = spawnSync('node_modules/esbuild/bin/esbuild', [fileURLToPath(import.meta.url), '--bundle',
      '--platform=node', '--format=esm', `--outfile=${output}`], { stdio: 'inherit' })
    assert.equal(built.status, 0)
    process.exitCode = spawnSync('node', [output], { stdio: 'inherit', env: { ...process.env, BACKDROP_MATH_TMP: tmp,
      PYTHONPATH: fileURLToPath(new URL('../', import.meta.url)), STORAGE_DIR: tmp, INSTANCE_DIR: tmp } }).status ?? 1
  } finally { rmSync(tmp, { recursive: true, force: true }) }
} else {
  const math = await import('../frontend/src/tabs/setup/backdropMath.ts')
  /** Each `game` section as the server sees it: {error, payload, on}. */
  const ask = games => {
    const py = spawnSync(process.env.PYTHON ?? './.venv/bin/python', ['-c', [
      'import json, sys',
      'from app.core import backdrop, config',
      'from app.routes.world_settings import get_atmosphere_catalog',
      'game = {}',
      'config.get = lambda path, default=None: game.get(path.partition(".")[2], default)',
      'out = []',
      'for game in json.load(sys.stdin):',
      '    try:',
      '        backdrop.validate_settings(game); error = None',
      '    except ValueError as e:',
      '        error = f"far backdrop: {e}"',
      '    out.append({"error": error, "payload": backdrop.get_payload(), "on": backdrop.get_enabled()})',
      'print(json.dumps({"catalog": get_atmosphere_catalog()["backdrop"], "out": out}))',
    ].join('\n')], { encoding: 'utf8', input: JSON.stringify(games), maxBuffer: 1 << 26 })
    assert.equal(py.status, 0, py.error ? String(py.error) : py.stderr)
    return JSON.parse(py.stdout.trim().split('\n').pop())
  }
  const cat = ask([]).catalog
  const game = state => ({ backdrop_enabled: state.on, backdrop_sections: state.sections })
  const arcs = sections => sections.map(section => section.arcs)

  // [1]
  const r = 100, d = r / Math.SQRT2
  for (const [word, want] of Object.entries({ N: [0, -r], E: [r, 0], S: [0, r], W: [-r, 0], NE: [d, -d] })) {
    math.compassPoint(cat, word, r).forEach((v, i) => assert.ok(Math.abs(v - want[i]) < 1e-9, word))
  }
  assert.deepEqual(math.clockwise(cat, ['N', 'NE', 'NW']), ['NW', 'N', 'NE'])
  assert.deepEqual(math.clockwise(cat, ['SW', 'S', 'SE']), ['SE', 'S', 'SW'])
  assert.deepEqual(math.clockwise(cat, cat.segments), ['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW'])
  assert.deepEqual(math.clockwise(cat, []), [])

  // [2]
  const A = { style: 'mountains', arcs: ['NW', 'N', 'NE'] }, B = { style: 'skyline', arcs: ['SE', 'S', 'SW'] }
  const click = (sections, at, word) => {
    const before = JSON.stringify(sections), got = math.clickDirection(cat, sections, at, word)
    assert.equal(JSON.stringify(sections), before)
    return 'blocked' in got ? got.blocked : arcs(got.sections)
  }
  assert.deepEqual(click([A, B], 0, 'E'), [['NW', 'N', 'NE', 'E'], B.arcs])
  assert.deepEqual(click([A, B], 0, 'SE'), [['SE', 'NW', 'N', 'NE'], ['S', 'SW']])
  assert.deepEqual(click([A, B], 0, 'N'), [['NE', 'NW'], B.arcs])
  assert.equal(click([{ arcs: ['N'] }, B], 0, 'N'), 0)
  assert.equal(click([A, { arcs: ['S'] }], 0, 'S'), 1)
  assert.deepEqual(click([{ arcs: ['N'] }, { arcs: ['north'] }], 0, 'S'), [['N', 'S'], ['north']])
  assert.equal(click([{ arcs: ['N'] }, { arcs: ['north'] }], 0, 'N'), 0)
  assert.deepEqual(click([{}], 0, 'S'), [['SW', 'W', 'NW', 'N', 'NE', 'E', 'SE']])
  assert.deepEqual(math.freeDirections(cat, [A, B]), ['E', 'W'])
  assert.deepEqual(math.addSection(cat, [A, B])[2], { style: 'mountains', arcs: ['E'] })
  assert.equal(math.addSection(cat, [{}]), null)

  // [3]
  const E = math.clickDirection(cat, [A, B], 0, 'E').sections
  const drawn = ask([{ on: true, sections: [A] }, { on: true, sections: [A, B] }, { on: true, sections: E },
    math.switchBackdrop(cat, { on: false, sections: [] }, true), { on: false, sections: [A, B] }].map(game)).out
  assert.ok(drawn.every(one => one.error === null))
  assert.deepEqual(drawn[0].payload, { backdrop: { height_m: 120, seed: 1, arcs: [[112.5, 247.5]] } })
  assert.deepEqual(Object.keys(drawn[1].payload), ['backdrops'])
  assert.deepEqual(arcs(drawn[1].payload.backdrops), [[[292.5, 427.5]], [[112.5, 247.5]]])
  assert.deepEqual(arcs(drawn[2].payload.backdrops), [[[292.5, 433.5]], [[61.5, 247.5]]])
  assert.deepEqual(drawn[3].payload, { backdrop: { height_m: 120, seed: 1, arcs: [[0, 360]] } })
  assert.deepEqual(drawn[4].payload, {})

  // [4]
  let seed = 11, blocks = 0
  const roll = n => (seed = (seed * 1103515245 + 12345) % 2147483648) % n
  let state = { on: false, sections: [] }
  const walk = []
  for (let i = 0; i < 400; i++) {
    const what = roll(97) % 12, count = state.sections.length
    if (what === 0) state = math.switchBackdrop(cat, state, !state.on)
    else if (what === 1 && count) state = math.removeSection(state, roll(89) % count)
    else if (what < 5) state = { ...state, sections: math.addSection(cat, state.sections) ?? state.sections }
    else if (count) {
      const at = roll(89) % count, word = cat.segments[roll(83) % 8]
      const got = math.clickDirection(cat, state.sections, at, word)
      if ('blocked' in got) blocks++
      else {
        const holds = math.ownerOf(cat, state.sections, word) === at
        assert.equal(math.ownerOf(cat, got.sections, word), holds ? -1 : at)
        state = { ...state, sections: got.sections }
      }
    }
    const held = state.sections.flatMap(section => section.arcs)
    assert.equal(new Set(held).size, held.length)
    assert.equal(held.length + math.freeDirections(cat, state.sections).length, 8)
    walk.push(game(state))
  }
  assert.ok(blocks > 5 && walk.some(one => one.backdrop_sections.length > 3) && walk.some(one => one.backdrop_enabled))
  ask(walk).out.forEach((one, i) => assert.equal(one.error, null, JSON.stringify(walk[i])))
  const emptied = ask([[{ ...A, arcs: [] }, B], [{ ...A, arcs: [] }]].map(sections => game({ on: true, sections }))).out
  assert.match(emptied[0].error, /section 1 \(all around\).*only one/)
  assert.deepEqual(emptied[1].payload.backdrop.arcs, [[0, 360]])

  // [5]
  const other = { height_m: 200, seed: 9, tower_min_m: 50, density: 0.3, palette: ['#010203'], air_traffic: 5, air_traffic_density: 0.9 }
  const probes = Object.keys(cat.styles).flatMap(style => Object.keys(other).map(key => ({ style, key })))
  const blocksOf = ask(probes.flatMap(({ style, key }) => [{}, { [key]: other[key] }].map(change =>
    game({ on: true, sections: [{ style, air_traffic: 2, ...change }] })))).out
  probes.forEach(({ style, key }, i) => {
    const [base, changed] = [blocksOf[2 * i], blocksOf[2 * i + 1]].map(one => { assert.equal(one.error, null); return JSON.stringify(one.payload) })
    assert.equal(base !== changed, cat.styles[style].includes(key), `${style}: ${key}`)
  })
  assert.deepEqual(Object.keys(cat.limits).sort(), Object.keys(other).filter(key => key !== 'palette').sort())

  // [6]
  for (const loaded of [{}, { game: { x: 1 } }, { a: 1, game: { backdrop_sections: [{ height_m: 80, arcs: ['N', 'NE', 'NW'] }], x: 1, backdrop_enabled: true }, b: 2 }]) {
    const store = (values, next) => math.storeBackdrop(cat, values, loaded, next)
    const start = math.readBackdrop(loaded)
    const cleared = math.addSection(cat, start.sections)
    const more = store(loaded, { ...start, sections: cleared })
    assert.equal(math.readBackdrop(more.values).sections.length, start.sections.length + 1)
    assert.equal(more.values.game.x, loaded.game?.x)
    const back = store(more.values, math.removeSection(math.readBackdrop(more.values), start.sections.length))
    assert.deepEqual([JSON.stringify(back.values), back.clear], [JSON.stringify(loaded), false])
    let turned = math.switchBackdrop(cat, start, !start.on)
    const off = store(loaded, turned)
    assert.notEqual(JSON.stringify(off.values), JSON.stringify(loaded))
    if (start.sections.length) {
      assert.equal(JSON.stringify(store(off.values, { ...turned, on: true }).values), JSON.stringify(loaded))
      const none = store(loaded, math.removeSection(start, 0))
      assert.deepEqual([none.clear, none.values.game], [true, { backdrop_sections: [], x: 1, backdrop_enabled: false }])
      // the way back of a direction and of a value, in another order and spelled out
      const freed = math.clickDirection(cat, start.sections, 0, 'N').sections
      const again = math.clickDirection(cat, freed, 0, 'N').sections
      assert.equal(JSON.stringify(store(loaded, { on: true, sections: [{ ...again[0], seed: 1 }] }).values), JSON.stringify(loaded))
      assert.notEqual(JSON.stringify(store(loaded, { on: true, sections: [{ ...again[0], seed: 2 }] }).values), JSON.stringify(loaded))
    }
  }

  // [7], [8]
  const tower = (style, tower_min_m) => ({ style, height_m: 120, tower_min_m, arcs: ['E'] })
  const judged = ask([
    [A, { ...B, height_m: 301 }], [A, { ...B, arcs: ['N'] }], [{ ...B, palette: [] }], [],
    [tower('skyline', 110)], [tower('skyline', 111)], [tower('mountains', 111)],
  ].map(sections => game({ on: true, sections }))).out
  assert.deepEqual(judged.slice(0, 4).map(one => math.refusedBackdrop(one.error).at), [1, 1, 0, -1])
  assert.match(math.refusedBackdrop(judged[0].error).reason, /^'height_m' must be/)
  assert.match(math.refusedBackdrop(judged[3].error).reason, /^the backdrop is switched on but has no section/)
  assert.equal(math.refusedBackdrop('atmosphere: zone "section 1": x'), null)
  assert.equal(math.refusedBackdrop(''), null)
  assert.deepEqual(judged.slice(4).map(one => one.error !== null), [false, true, false])
  assert.deepEqual([tower('skyline', 110), tower('skyline', 111), tower('mountains', 111)].map(one => math.towersTooClose(cat, one)), [false, true, false])

  // [9]
  const raw = [true, 1, 2.5, false, 0, 'true', null]
  const read = [...raw.map(on => ({ backdrop_enabled: on })), {}]
  const want = [true, true, true, false, false, false, false, false]
  assert.deepEqual(read.map(one => math.readBackdrop({ game: one }).on), want)
  assert.deepEqual(ask(read).out.map(one => one.on), want)

  console.log(`backdrop admin math: compass, clicks, payload by hand, ${walk.length} states accepted (${blocks} blocked clicks), dials, way back, refusals: OK`)
}
