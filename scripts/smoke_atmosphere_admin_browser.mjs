#!/usr/bin/env node
/** Setup -> Atmosphere in a real browser: the zone list and the zone map against a real server.
 *
 * Usage:  node scripts/smoke_atmosphere_admin_browser.mjs [screenshot dir]   (from the repo root, after npm run build)
 *         PYTHON=/path/to/python       (default ./.venv/bin/python)
 *         PLAYWRIGHT=/path/to/playwright-core   (default: the newest one npx has cached)
 *         CHROME_BIN=/path/to/chrome   (default: the newest under ~/.cache/ms-playwright)
 *
 * A temp world and instance on a free port (never 8000), without the lifespan: no agent loop, no queue, no LLM.
 * The ground: meadow, a square (-100,-100)…(100,100); pond, a 200-point circle of 80 m around (250,0); one
 * place at (0,0). Clicks are aimed through the drawn meadow: its corners give pixels per metre and the origin.
 *
 * Expected, by hand:
 *   1. The page opens on World; Zones (0) says "No zones" and is remembered over a reload. In every field group of
 *      the world one changed value says own and, dropped, leaves nothing to save (world dusk). The hints of Fog,
 *      Lights and Weather are as wide as their grid and below the last field. No "World" mark; Save on the untouched page writes nothing, and
 *      sending the loaded values again leaves config.json byte for byte; a world preset alone stores {settings: {preset: dusk}} and no zones key.
 *   2. Esc drops a half-drawn outline. Clicks at (-60,-60) (60,-60) (60,60) (-60,60) and on the first corner
 *      give 4 points within half a pixel (rounded to two decimals), id zone-<8 hex>, nothing else stored.
 *   3. The copied pond has 64 points (ZONE_POINTS), each one of the circle's own.
 *   4. Dragging corner 3 by (+20,+30) moves only that one to about (80,90); a click in the middle of the first edge
 *      inserts a point there (5), a double-click removes it (4).
 *   5. World dusk (sky.stars true): a fresh zone says World everywhere; preset neon_night marks fog.start_m
 *      preset and 15; an own 40 is own; dropped it is 15 again. Another preset asks before it drops own values.
 *   6. Priority "-5" can be typed. The transition line of blend 40 is drawn 40 m outside.
 *   7. A corner dragged across the outline turns it red DURING the drag and shows a message, the fields stay
 *      usable, Save is refused, the reason stands at that zone; dragged back it saves, and a reload shows it.
 *   8. blend 301 is refused by the server at the second zone, not the first; saved from the World tab it opens
 *      Zones and scrolls to it, the map keeps its view. World fog end 100 under dusk's start 120 is refused with
 *      a toast, the tab stays.
 *   9. Another save in between: "Settings changed elsewhere", nothing overwritten.
 *  10. Revert brings back a zone changed on the map. 32 zones: both create buttons are off; 33 are refused.
 *  11. Deleting asks first; one of two zones and the fog of the other go in one save. Without the last zone the key atmosphere.zones is gone from config.json.
 *  12. a, b: a corner goes only when both presses of a double-click hit it. c, d: the answer to a copy that was left or
 *      cancelled makes no zone. e: dusk has no height fog, so a zone's half of one is nothing. f: colour own, strength
 *      set by nobody. g-i as named.
 */
import assert from 'node:assert/strict'
import { spawn, spawnSync } from 'node:child_process'
import { existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync } from 'node:fs'
import { createServer } from 'node:net'
import { homedir, tmpdir } from 'node:os'
import { join } from 'node:path'
import { pathToFileURL, fileURLToPath } from 'node:url'

const root = fileURLToPath(new URL('../', import.meta.url))
const shots = process.argv[2]
const python = process.env.PYTHON ?? join(root, '.venv/bin/python')
const newest = (dir, tail) => (existsSync(dir) ? readdirSync(dir) : []).sort().reverse().map(d => join(dir, d, tail)).find(existsSync)
const driver = process.env.PLAYWRIGHT ?? newest(join(homedir(), '.npm/_npx'), 'node_modules/playwright-core')
const chrome = process.env.CHROME_BIN ?? newest(join(homedir(), '.cache/ms-playwright'), 'chrome-headless-shell-linux64/chrome-headless-shell')
assert.ok(driver && chrome, 'needs playwright-core (PLAYWRIGHT) and Chromium (CHROME_BIN)')
const { chromium } = await import(pathToFileURL(join(driver, 'index.mjs')).href)

const tmp = mkdtempSync(join(tmpdir(), 'atmosphere-browser-'))
const world = join(tmp, 'world'), instance = join(tmp, 'instance')
for (const dir of [world, instance]) mkdirSync(dir)
if (shots) mkdirSync(shots, { recursive: true })
const env = { ...process.env, PYTHONPATH: root, STORAGE_DIR: world, INSTANCE_DIR: instance, ANIMATION_CLIPS_DIR: join(tmp, 'clips') }
mkdirSync(env.ANIMATION_CLIPS_DIR)
let server, browser

try {
  const prep = spawnSync(python, ['-c', `
import json, math
from app.core import paths
paths.init(); paths.init_instance()
from app.core import config, db
config.load(paths.get_config_path()); db.init_schema()
from app.core import users
users.ensure_default_admin()
from app.models import terrain, world
meadow = terrain.save_area({"kind": "grass", "polygon": [[-100, -100], [100, -100], [100, 100], [-100, 100]]})["id"]
pond = terrain.save_area({"kind": "water", "polygon":
    [[250 + 80 * math.cos(i * math.tau / 200), 80 * math.sin(i * math.tau / 200)] for i in range(200)]})
world.upsert_location({"id": "hall", "name": "Hall", "pos_x": 0, "pos_z": 0, "rooms": [],
    "map3d": {"boundary": [[-10, -10], [10, -10], [10, 10], [-10, 10]]}}, sync_world=False)
print("READY " + json.dumps({"meadow": meadow, "pond": pond["id"], "ring": pond["polygon"]}))
`], { cwd: root, env, encoding: 'utf8' })
  assert.equal(prep.status, 0, prep.stderr)
  const ground = JSON.parse(prep.stdout.split('\n').find(line => line.startsWith('READY ')).slice(6))
  const password = /BOOTSTRAP ADMIN CREATED.*password='([^']+)'/.exec(prep.stdout + prep.stderr)?.[1]
  assert.ok(password, 'no bootstrap admin in the log')

  const port = await new Promise(done => { const s = createServer().listen(0, '127.0.0.1', () => { const p = s.address().port; s.close(() => done(p)) }) })
  assert.notEqual(port, 8000)
  const base = `http://127.0.0.1:${port}`
  let output = ''
  server = spawn(python, ['-m', 'uvicorn', 'app.server:app', '--host', '127.0.0.1', '--port', String(port), '--lifespan', 'off'], { cwd: root, env })
  for (const stream of [server.stdout, server.stderr]) stream.on('data', chunk => { output += chunk })
  for (let i = 0; ; i++) {
    if (await fetch(base + '/health').then(r => r.ok, () => false)) break
    assert.ok(i < 240 && server.exitCode === null, 'server did not start: ' + output.slice(-2000))
    await new Promise(done => setTimeout(done, 250))
  }

  browser = await chromium.launch({ executablePath: chrome })
  const page = await (await browser.newContext({ viewport: { width: 1500, height: 950 }, locale: 'en-US' })).newPage()
  const errors = []
  page.on('pageerror', e => errors.push(String(e)))
  page.on('console', m => { if (m.type() === 'error' && !/status of (400|409)/.test(m.text())) errors.push(m.text()) })
  const login = await page.request.post(base + '/auth/login', { data: { username: 'admin', password } })
  assert.equal(login.status(), 200, await login.text())

  const get = async () => (await page.request.get(base + '/admin/world-settings')).json()
  const stored = async () => (await get()).values.atmosphere ?? {}
  const put = async (change, resets = []) => {
    const now = await get()
    change(now.values)
    return page.request.put(base + '/admin/world-settings', { data: { values: now.values, resets, base_revision: now.revision } })
  }
  const file = () => readFileSync(join(world, 'config.json'), 'utf8')
  /** The ground is drawn and the first fit of the view is through. */
  const loaded = async () => {
    await page.locator(`[data-area="${ground.meadow}"]`).waitFor({ state: 'attached' })
    await page.evaluate(() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(() => done()))))
  }
  /** The two sub-tabs, by place: the labels are translated. */
  const tab = i => page.locator('.ga-setup-content > .ga-subtabs button').nth(i)
  const open = async (sub = 'zones') => {
    await page.goto(base + '/game-admin')
    await page.evaluate(id => {
      localStorage.setItem('ga-setup-subtab', 'atmosphere')
      localStorage.setItem('ga-atmosphere-subtab', id)
    }, sub)
    await page.reload()
    await page.getByRole('button', { name: 'Setup', exact: true }).or(page.getByRole('tab', { name: 'Setup', exact: true })).first().click()
    if (sub === 'zones') await loaded()
    else await tab(0).waitFor()
  }
  const save = async () => {
    const answer = page.waitForResponse(r => r.request().method() === 'PUT' && r.url().endsWith('/admin/world-settings'))
    await page.getByRole('button', { name: 'Save', exact: true }).first().click()
    const status = (await answer).status()
    await page.waitForFunction(() => !document.querySelector('fieldset.ga-setup-content')?.disabled)
    return status
  }
  const shot = async name => { if (shots) await page.screenshot({ path: join(shots, name + '.png') }) }
  const step = text => console.log('  ok  ', text)
  const map = page.locator('.ga-atm-map-canvas')
  const toMap = () => map.evaluate(el => el.scrollIntoView({ block: 'center' }))
  /** World metres -> page pixels, from the two corners of the drawn meadow. */
  const scale = () => page.evaluate(id => {
    const path = document.querySelector(`[data-area="${id}"]`)
    const box = path.ownerSVGElement.getBoundingClientRect()
    const [x0, y0, x1] = path.getAttribute('d').match(/-?[\d.]+/g).map(Number)
    return { ppm: (x1 - x0) / 200, x: box.x + (x0 + x1) / 2, y: box.y + y0 + (x1 - x0) / 2 }
  }, ground.meadow)
  const at = async (x, z) => { const s = await scale(); return [s.x + x * s.ppm, s.y + z * s.ppm] }
  const click = async (x, z) => page.mouse.click(...await at(x, z))
  const drag = async (from, to, during) => {
    await page.mouse.move(...await at(...from))
    await page.mouse.down()
    await page.mouse.move(...await at((from[0] + to[0]) / 2, (from[1] + to[1]) / 2), { steps: 4 })
    await page.mouse.move(...await at(...to), { steps: 4 })
    if (during) await during()
    await page.mouse.up()
  }
  const near = async (got, want, why) => {
    const slack = 0.75 / (await scale()).ppm
    assert.equal(got.length, want.length, why)
    got.forEach((p, i) => assert.ok(Math.hypot(p[0] - want[i][0], p[1] - want[i][1]) <= slack * 1.5, `${why}: point ${i} ${p}, want ${want[i]}`))
  }
  const rows = page.locator('.ga-atm-zone')
  const field = (row, label) => row.locator('.ga-atm-field').filter({ has: page.locator('span', { hasText: label }) }).first()

  const unsaved = () => page.getByText('Unsaved changes').count()

  // 1 — no zones
  await page.goto(base + '/game-admin')
  await page.evaluate(() => localStorage.setItem('ga-setup-subtab', 'atmosphere'))
  await page.reload()
  await page.getByRole('button', { name: 'Setup', exact: true }).or(page.getByRole('tab', { name: 'Setup', exact: true })).first().click()
  await page.getByText('How the 3D world looks').waitFor()
  assert.deepEqual(await tab(0).locator('..').getByRole('button').allTextContents(), ['World', 'Zones (0)'])
  assert.equal(await page.locator('.ga-atm-zones').count(), 0)
  assert.equal(await page.locator('.ga-atm-field small', { hasText: 'World' }).count(), 0)
  assert.equal(await unsaved(), 0)
  const fresh = file()
  await page.getByRole('button', { name: 'Save', exact: true }).first().click()
  await page.getByText('Saved', { exact: true }).first().waitFor()
  assert.equal(file(), fresh, 'an untouched page writes nothing')
  assert.equal((await put(() => {})).status(), 200)
  const before = file()
  assert.equal((await put(() => {})).status(), 200)
  assert.equal(file(), before)
  await open('world')
  await page.locator('.ga-form > .ga-atm-grid select').first().selectOption('dusk')
  assert.equal(await save(), 200)
  assert.deepEqual(JSON.parse(file()).atmosphere, { settings: { preset: 'dusk' } })
  await shot('01-no-zones')
  for (const [group, label, change] of [
    ['Time and daylight', 'Daylight max', '0.5'], ['Sky', 'Stars', 'check'], ['Ambient light', 'Day: intensity', '2'],
    ['Fog', 'End (m)', '400'], ['Bloom', 'Threshold', '2'], ['Lights', 'Light budget', 'button'],
    ['Weather', 'Mode', 'fixed'], ['Tone map', 'Exposure', '2'],
  ]) {
    const set = page.locator('fieldset.ga-atm-section').filter({ has: page.locator('legend', { hasText: new RegExp('^' + group) }) })
    assert.equal(await set.count(), 1, group)
    const one = field(set, label)
    assert.equal(await one.locator('small').textContent(), 'preset', group)
    if (change === 'check') await one.locator('input').click()
    else if (change === 'button') await one.getByRole('button').click()
    else if (await one.locator('select').count()) await one.locator('select').selectOption(change)
    else await one.locator('input').fill(change)
    await one.getByText('own ×').waitFor()
    assert.equal(await unsaved(), 1, group)
    await one.getByText('own ×').click()
    assert.equal(await one.locator('small').textContent(), 'preset', group)
    assert.equal(await unsaved(), 0, group + ': nothing is left of it')
  }
  for (const group of ['Fog', 'Lights', 'Weather']) {
    const [grid, hint, last] = await page.locator('fieldset.ga-atm-section').filter({ has: page.locator('legend', { hasText: new RegExp('^' + group) }) })
      .evaluate(set => [set.querySelector('.ga-atm-grid'), set.querySelector('p.ga-hint'), [...set.querySelectorAll('.ga-atm-field')].pop()]
        .map(el => { const r = el.getBoundingClientRect(); return { w: r.width, top: r.top, bottom: r.bottom } }))
    assert.ok(Math.abs(grid.w - hint.w) < 1 && hint.top >= last.bottom, group + ': the hint has its own row')
  }
  await tab(1).click()
  await page.getByText('No zones: the world looks the same everywhere.').waitFor()
  assert.equal(await page.getByText('How the 3D world looks').isVisible(), false)
  await page.reload()
  await page.getByRole('button', { name: 'Setup', exact: true }).or(page.getByRole('tab', { name: 'Setup', exact: true })).first().click()
  await loaded()
  assert.equal(await tab(1).getAttribute('aria-pressed'), 'true', 'the last tab is remembered')
  step('1 a world without zones')

  // 2 — draw
  await toMap()
  await page.getByRole('button', { name: '+ Draw a zone' }).click()
  await click(-60, -60); await click(60, -60)
  await page.keyboard.press('Escape')
  assert.equal(await rows.count(), 0)
  await page.getByRole('button', { name: '+ Draw a zone' }).click()
  for (const p of [[-60, -60], [60, -60], [60, 60], [-60, 60]]) await click(...p)
  await page.mouse.move(...await at(-60, 0))
  await shot('02-drawing')
  await click(-60, -60)
  assert.equal(await rows.count(), 1)
  assert.equal(await save(), 200)
  let zones = (await stored()).zones
  assert.deepEqual(Object.keys(zones[0]).sort(), ['id', 'label', 'polygon'])
  assert.match(zones[0].id, /^zone-[0-9a-f]{8}$/)
  await near(zones[0].polygon, [[-60, -60], [60, -60], [60, 60], [-60, 60]], 'drawn')
  assert.ok(zones[0].polygon.flat().every(v => Math.abs(v * 100 - Math.round(v * 100)) < 1e-6), 'two decimals')
  step('2 drawn, Esc cancels')

  // 3 — copy
  await page.getByRole('button', { name: '+ Copy a terrain area' }).click()
  await page.mouse.move(...await at(250, 0))
  await shot('03-copying')
  await click(250, 0)
  await page.waitForFunction(() => document.querySelectorAll('.ga-atm-zone').length === 2)
  assert.equal(await map.locator('circle[style*="move"]').count(), 64)
  assert.equal(await save(), 200)
  zones = (await stored()).zones
  const ring = new Set(ground.ring.map(String))
  assert.equal(zones[1].polygon.length, 64)
  assert.ok(zones[1].polygon.every(p => ring.has(String(p))), 'a copy of the points')
  step('3 copied, 64 points')

  // 4 — drag, insert, delete
  await click(0, 30)
  assert.equal(await rows.nth(0).evaluate(el => el.classList.contains('is-selected')), true)
  await drag([60, 60], [80, 90])
  await click(0, -60)
  assert.equal(await map.locator('circle[style*="move"]').count(), 5)
  assert.equal(await save(), 200)
  await near((await stored()).zones[0].polygon, [[-60, -60], [0, -60], [60, -60], [80, 90], [-60, 60]], 'dragged and inserted')
  await page.mouse.dblclick(...await at(0, -60))
  assert.equal(await map.locator('circle[style*="move"]').count(), 4)
  assert.equal(await save(), 200)
  await near((await stored()).zones[0].polygon, [[-60, -60], [60, -60], [80, 90], [-60, 60]], 'removed')
  step('4 drag, insert, delete')

  // 5 — inherited, preset, own
  const first = rows.nth(0)
  await first.getByRole('button', { name: /Values/ }).click()
  const marks = await first.locator('fieldset .ga-atm-field small').allTextContents()
  assert.ok(marks.length > 20 && marks.every(m => m === 'World'), marks.join())
  await field(first, 'Preset').locator('select').selectOption('neon_night')
  const fogStart = field(first, 'Start (m)')
  assert.equal(await fogStart.locator('small').textContent(), 'preset')
  assert.equal(await fogStart.locator('input').inputValue(), '15')
  await fogStart.locator('input').fill('40')
  assert.equal(await fogStart.getByRole('button').textContent(), 'own ×')
  await shot('04-values')
  await field(first, 'Preset').locator('select').selectOption('')
  await page.getByText('Start over from the preset?').waitFor()
  await page.getByRole('dialog').getByRole('button', { name: 'Cancel' }).click()
  assert.equal(await fogStart.locator('input').inputValue(), '40')
  await fogStart.getByRole('button').click()
  assert.equal(await fogStart.locator('input').inputValue(), '15')
  await fogStart.locator('input').fill('40')
  await field(first, 'Preset').locator('select').selectOption('default')
  await page.getByRole('dialog').getByRole('button', { name: 'Start over' }).click()
  assert.equal(await fogStart.locator('input').inputValue(), '220')
  assert.equal(await fogStart.locator('small').textContent(), 'preset')
  await field(first, 'Preset').locator('select').selectOption('neon_night')
  step('5 marks and presets')

  // 6 — numbers and the transition line
  await field(first, 'Name').locator('input').fill('Neon south')
  const priority = field(first, 'Priority').locator('input')
  await priority.click({ clickCount: 3 })
  await priority.pressSequentially('-5')
  await field(first, 'Transition (m)').locator('input').fill('40')
  await toMap()
  const reach = await page.evaluate(() => Number(document.querySelector('[data-transition="40"] mask path').getAttribute('stroke-width')))
  assert.ok(Math.abs(reach / 2 / (await scale()).ppm - 40) < 0.01, 'the band reaches 40 m')
  await shot('05-transition')
  assert.equal(await save(), 200)
  const neon = (await stored()).zones[0]
  assert.deepEqual([neon.label, neon.priority, neon.blend_m, neon.preset, 'fog' in neon], ['Neon south', -5, 40, 'neon_night', false])
  step('6 priority -5, transition 40 m')

  // 7 — a crossing outline
  await toMap()
  const red = () => map.locator('path[stroke="#f85149"]').count()
  await drag([-60, 60], [90, -20], async () => { assert.ok(await red() > 0, 'red while dragging'); await shot('06-crossing-drag') })
  await page.getByText('The outline crosses itself and cannot be saved like this: Neon south').waitFor()
  await field(first, 'Name').locator('input').fill('Neon')
  assert.equal(await save(), 400)
  assert.match(await first.getByRole('alert').first().textContent(), /Not saved.*crosses itself/)
  await shot('07-crossing-refused')
  await toMap()
  await drag([90, -20], [-60, 60])
  assert.equal(await red(), 0)
  assert.equal(await first.locator('.ga-atm-refused').count(), 0)
  assert.equal(await save(), 200)
  await open()
  assert.equal(await field(rows.nth(0), 'Name').locator('input').inputValue(), 'Neon')
  await near((await stored()).zones[0].polygon, [[-60, -60], [60, -60], [80, 90], [-60, 60]], 'after the reload')
  step('7 crossing: red, refused, repaired, reloaded')

  // 8 — refused at the second zone
  await rows.nth(0).getByRole('button', { name: /Values/ }).click()
  await field(rows.nth(1), 'Transition (m)').locator('input').fill('301')
  const was = await scale()
  await tab(0).click()
  assert.equal(await rows.nth(1).isVisible(), false)
  assert.equal(await save(), 400)
  await rows.nth(1).getByRole('alert').waitFor()
  await page.waitForTimeout(300)
  assert.match(await rows.nth(1).getByRole('alert').textContent(), /blend_m/)
  assert.equal(await rows.nth(0).locator('.ga-atm-refused').count(), 0)
  const box = await rows.nth(1).getByRole('alert').boundingBox()
  assert.ok(box.y > 140 && box.y < 950, 'scrolled to it')
  const tools = await page.getByRole('button', { name: 'Fit view' }).boundingBox()
  assert.ok(tools.y >= 140, 'the map stays below the toolbar of the page')
  await shot('08-refused')
  await field(rows.nth(1), 'Transition (m)').locator('input').fill('0')
  assert.equal(await save(), 200)
  assert.equal(Math.abs((await scale()).ppm - was.ppm) < 1e-6, true, 'the map kept its view')
  await tab(0).click()
  const end = field(page.locator('fieldset.ga-atm-section').filter({ has: page.locator('legend', { hasText: /^Fog/ }) }).first(), 'End (m)')
  await end.locator('input').fill('100')
  await tab(1).click()
  assert.equal(await save(), 400)
  await page.getByText(/Error: atmosphere: 'fog.start_m'/).waitFor()
  assert.equal(await tab(1).getAttribute('aria-pressed'), 'true')
  assert.equal(await page.locator('.ga-atm-zone .ga-atm-refused').count(), 0)
  await tab(0).click()
  await end.getByText('own ×').click()
  assert.equal(await unsaved(), 0)
  await tab(1).click()
  step('8 refused at its zone')

  // 9 — stale
  assert.equal((await put(values => { values.atmosphere.zones[0].label = 'From elsewhere' })).status(), 200)
  await field(rows.nth(0), 'Name').locator('input').fill('Mine')
  assert.equal(await save(), 409)
  await page.getByText('Settings changed elsewhere').waitFor()
  await shot('09-stale')
  assert.equal((await stored()).zones[0].label, 'From elsewhere')
  await page.getByRole('dialog').getByRole('button', { name: 'Reload' }).click()
  await page.waitForFunction(() => [...document.querySelectorAll('.ga-atm-zone input')].some(i => i.value === 'From elsewhere'))
  await loaded()
  step('9 a stale save')

  // 10 — Revert, the limit
  await toMap()
  await click(0, 30)
  await drag([-60, -60], [-90, -90])
  await page.getByRole('button', { name: 'Revert' }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Discard' }).click()
  assert.equal(await unsaved(), 0)
  await near((await stored()).zones[0].polygon, [[-60, -60], [60, -60], [80, 90], [-60, 60]], 'reverted')
  const many = n => values => {
    values.atmosphere.zones = Array.from({ length: n }, (_, i) => {
      const x = -100 + (i % 8) * 50, z = -100 + Math.floor(i / 8) * 50
      return { id: 'z' + i, label: 'Z' + i, blend_m: 5, polygon: [[x, z], [x + 30, z], [x + 30, z + 30], [x, z + 30]] }
    })
  }
  assert.equal((await put(many(33))).status(), 400)
  assert.equal((await put(many(31))).status(), 200)
  await open()
  assert.equal(await page.getByRole('button', { name: '+ Draw a zone' }).isDisabled(), false)
  assert.equal((await put(many(32))).status(), 200)
  await open()
  for (const name of ['+ Draw a zone', '+ Copy a terrain area']) assert.equal(await page.getByRole('button', { name }).isDisabled(), true)
  await toMap()
  await shot('10-limit')
  step('10 Revert, 32 zones')

  // 11 — delete
  assert.equal((await put(values => { many(2)(values); values.atmosphere.zones[0].fog = { start_m: 30, end_m: 90 } })).status(), 200)
  await open()
  await rows.nth(0).getByRole('button', { name: 'Delete' }).click()
  await page.getByText('Delete this zone?').waitFor()
  await page.getByRole('dialog').getByRole('button', { name: 'Cancel' }).click()
  assert.equal(await rows.count(), 2)
  await rows.nth(1).getByRole('button', { name: 'Delete' }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Delete' }).click()
  await rows.nth(0).getByRole('button', { name: /Values/ }).click()
  await rows.nth(0).getByRole('button', { name: 'Drop own values' }).click()
  assert.equal(await save(), 200)
  zones = (await stored()).zones
  assert.deepEqual(zones.map(zone => [zone.id, 'fog' in zone]), [['z0', false]])
  await rows.nth(0).getByRole('button', { name: 'Delete' }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Delete' }).click()
  assert.equal(await rows.count(), 0)
  assert.equal(await save(), 200)
  assert.deepEqual(JSON.parse(file()).atmosphere, { settings: { preset: 'dusk' } })

  step('11 delete')

  // 12 — each case on its own, so that one failure does not hide the others
  const handles = () => map.locator('circle[style*="move"]').count()
  const square = { id: 'sq', label: 'Square', blend_m: 5, polygon: [[-60, -60], [60, -60], [60, 60], [-60, 60]] }
  const begin = async (atmosphere, sub) => {
    // An empty list is said as a reset, as the page does it.
    assert.equal((await put(values => { values.atmosphere = atmosphere }, atmosphere.zones.length ? [] : ['atmosphere.zones'])).status(), 200)
    await open(sub)
    if (sub !== 'world') await toMap()
  }
  /** The next page load sees other stored values than the server would accept. */
  const altered = async (change, run) => {
    await page.route('**/admin/world-settings', async route => {
      if (route.request().method() !== 'GET') return route.continue()
      const answer = await route.fetch(), body = await answer.json()
      change(body.values)
      return route.fulfill({ response: answer, json: body })
    })
    try { await open(); await run() } finally { await page.unroute('**/admin/world-settings') }
  }
  const slow = async run => {
    await page.route('**/area-outline*', async route => { await new Promise(done => setTimeout(done, 1500)); await route.continue().catch(() => {}) })
    try { await run() } finally { await page.unroute('**/area-outline*') }
  }
  const cases = {
    'a a double-click closes a drawing and keeps its corners': async () => {
      await begin({ settings: { preset: 'dusk' }, zones: [] })
      await page.getByRole('button', { name: '+ Draw a zone' }).click()
      for (const p of [[-60, -60], [60, -60], [60, 60], [-60, 60]]) await click(...p)
      await page.mouse.dblclick(...await at(-60, -60))
      assert.deepEqual([await rows.count(), await handles()], [1, 4])
    },
    'b a double-click selects a zone and keeps its corner; on a line it inserts one point': async () => {
      await begin({ settings: {}, zones: [square] })
      const [x, y] = await at(-60, -60)
      await page.mouse.dblclick(x + 3, y + 3)
      assert.equal(await handles(), 4)
      await page.waitForTimeout(600)
      await page.mouse.dblclick(...await at(0, -60))
      assert.equal(await handles(), 5)
      await page.waitForTimeout(600)
      await page.mouse.dblclick(...await at(0, -60))
      assert.equal(await handles(), 4)
    },
    'c a late copy is dropped after leaving the page': () => slow(async () => {
      await begin({ settings: {}, zones: [square] })
      await page.getByRole('button', { name: '+ Copy a terrain area' }).click()
      await click(250, 0)
      await page.locator('.ga-setup > .ga-subtabs button', { hasText: 'Gameplay' }).click()
      const number = page.locator('.ga-setup-content input[type="number"]').first()
      const typed = String(Number(await number.inputValue() || await number.getAttribute('placeholder') || 1) + 1)
      await number.fill(typed)
      await page.waitForTimeout(2200)
      assert.equal(await number.inputValue(), typed)
      await page.locator('.ga-setup > .ga-subtabs button', { hasText: 'Atmosphere' }).click()
      await loaded()
      assert.equal(await rows.count(), 1)
    }),
    'd a cancelled copy does not answer the next one; the tool waits': () => slow(async () => {
      await begin({ settings: {}, zones: [square] })
      await page.getByRole('button', { name: '+ Copy a terrain area' }).click()
      await click(250, 0)
      assert.equal(await page.getByLabel('Terrain area').isDisabled(), true)
      await page.getByRole('button', { name: 'Cancel', exact: true }).click()
      await page.getByRole('button', { name: '+ Copy a terrain area' }).click()
      await page.waitForTimeout(2200)
      assert.equal(await rows.count(), 1)
      assert.equal(await page.getByLabel('Terrain area').isDisabled(), false)
    }),
    'e half of a height fog goes with the other half when the world has none': async () => {
      await begin({ settings: { preset: 'dusk' }, zones: [square] })
      await rows.nth(0).getByRole('button', { name: /Values/ }).click()
      const height = field(rows.nth(0), 'Height fog')
      await height.locator('input').click()
      await field(rows.nth(0), 'Fog height (m)').getByRole('button').click()
      assert.equal(await height.locator('input').isChecked(), false)
      assert.equal(await height.locator('small').textContent(), 'World')
      assert.equal(await unsaved(), 0)
    },
    'f a glow strength nobody sets is called missing': async () => {
      await altered(values => { values.atmosphere = { settings: { sky: { horizon_glow: null } }, zones: [{ ...square, sky: { horizon_glow: { color: '#112233' } } }] } }, async () => {
        await rows.nth(0).getByRole('button', { name: /Values/ }).click()
        const strength = field(rows.nth(0), 'Glow strength')
        assert.deepEqual([await strength.locator('small').textContent(), await strength.locator('input').inputValue()], ['missing', ''])
      })
    },
    'g an unknown stored preset is shown and can be left': async () => {
      await altered(values => { values.atmosphere = { settings: {}, zones: [{ ...square, preset: 'gone' }] } }, async () => {
        const preset = field(rows.nth(0), 'Preset').locator('select')
        assert.equal(await preset.inputValue(), 'gone')
        await preset.selectOption('')
        assert.equal(await preset.inputValue(), '')
        assert.equal(await preset.locator('option', { hasText: 'gone' }).count(), 0)
      })
    },
    'h a click on the name of a field focuses it and presses no button': async () => {
      await begin({ settings: { fog: { start_m: 50 } }, zones: [] }, 'world')
      const fog = page.locator('fieldset.ga-atm-section').filter({ has: page.locator('legend', { hasText: /^Fog/ }) })
      await fog.getByText('Start (m)').click({ position: { x: 5, y: 8 } })
      assert.equal(await field(fog, 'Start (m)').getByText('own ×').count(), 1)
      assert.equal(await field(fog, 'Start (m)').locator('input').evaluate(el => el === document.activeElement), true)
      await page.getByText('Zenith (day)').click({ position: { x: 5, y: 8 } })
      assert.equal(await unsaved(), 0)
    },
    'i a zone made and deleted again leaves nothing to save': async () => {
      await begin({ settings: { preset: 'dusk' }, zones: [] })
      await page.getByRole('button', { name: '+ Draw a zone' }).click()
      for (const p of [[-60, -60], [60, -60], [60, 60], [-60, -60]]) await click(...p)
      assert.equal(await rows.count(), 1)
      await rows.nth(0).getByRole('button', { name: 'Delete' }).click()
      await page.getByRole('dialog').getByRole('button', { name: 'Delete' }).click()
      assert.equal(await unsaved(), 0)
    },
  }
  const failed = []
  for (const [name, run] of Object.entries(cases)) {
    try { await run(); console.log('  ok   12' + name) } catch (e) {
      failed.push(name)
      console.log('  FAIL 12' + name + ': ' + String(e.message).split('\n').filter(Boolean).slice(0, 6).join(' | '))
    }
  }
  assert.deepEqual(failed, [])

  // the narrow and the German page, to be looked at
  if (shots) {
    assert.equal((await put(many(3))).status(), 200)
    await page.setViewportSize({ width: 800, height: 1000 })
    await open()
    await rows.nth(0).evaluate(el => el.scrollIntoView())
    await shot('11-narrow')
    await page.setViewportSize({ width: 1500, height: 950 })
    await open('world')
    await page.locator('select').filter({ has: page.locator('option[value="de"]') }).first().selectOption('de')
    await page.getByText('Uhrzeit und Tageslicht').waitFor()
    assert.equal(await page.locator('.ga-atm-field > span', { hasText: 'Lichtbudget' }).count(), 1)
    await page.locator('fieldset.ga-atm-section').nth(3).evaluate(el => el.scrollIntoView({ block: 'center' }))
    await shot('de-world')
    await tab(1).click()
    await loaded()
    await rows.nth(0).getByRole('button', { name: /Werte/ }).click()
    await shot('de-zones')
  }
  assert.deepEqual(errors, [])
  console.log('atmosphere admin browser: OK')
} finally {
  await browser?.close()
  server?.kill()
  rmSync(tmp, { recursive: true, force: true })
}
