#!/usr/bin/env node
/** The tab Variant and "Create variant" in a real browser against a real server, in both kinds of world.
 *
 * Usage:  node scripts/smoke_variant_browser.mjs [screenshot dir]   (from the repo root, after npm run build)
 *         PYTHON, PLAYWRIGHT, CHROME_BIN: see admin_browser.mjs, which brings the temp world and the server.
 *
 * Expected, by hand (the worlds are those of smoke_variant_sync.py: the base's newest export brings 7 new and 2 deleted objects, 1 conflict):
 *   ORDINARY WORLD  no tab Variant, #/variant opens Characters, GET /admin/variant is asked once and no other route of it. Setup -> Build
 *      export has the form; a created variant shows 4 commands and 4 notes.
 *   VARIANT  1. The tab is there; Setup -> Build export says one line. The head: export 1 taken over, and the newest one.
 *               Waiting: the ring, for demo-holder (smoke_variant_routes.py). Characters: the one without an age.
 *            2. Conflicts (1): "Hall", "Base hall", "Our hall". Keep the variant is pressed; Overrides, Only here: Take the base for the lamp l9.
 *               Both are counted, the tab asks before it is left. Preview: Changes lists 3 deleted (shed, quarry, the lamp).
 *            3. Sync now asks, because one decision is for the base. Then: "Export … is taken over", no conflict, no decision left, 1 own version.
 *            4. Undo last sync asks, and says that Automatic goes off; afterwards it is off and the conflict is back.
 *            2b. The question whether this is a variant fails once: #/variant stays and it is asked again. The base renames the hall and exports while
 *               both are decided: the decision about the hall is dropped and named, that about the lamp stays. Once more, unseen, and Sync now at once:
 *               refused, and the same happens. After the sync "take the base" for the coin, which lies in rooms: named, and still pressed.
 *            2c. What the page says about dropped decisions goes when the hall is decided anew, and with "Drop decisions".
 *            2d. What came: the ground area is called "Grass", the scenery "Viaduct" and "Train line". Why an undo is not possible is said.
 *            5. No list is wider than the page, also at 900 px.
 *   OWN OBJECTS  (the worlds of smoke_variant_conflicts.py; the rule differs in two values, two lamps stand in the attic, and the table t1 shows the lamp's second variant, which the base switches off) Preview: Changes lists the two
 *             lamps under Parked, told apart by their ids a8 and a9, without an empty column "What". Sync now does not ask, and says that 2 objects have no room now; the overview says
 *             so afterwards. Conflicts (5): shed, rule and t1, and two positions.
 *            a. The rule: "Take the base" for the text, then "Keep the variant" for all of it: 1 decision, that for all. Then again for the text: 1, that one. And the category
 *               kept: 2. Nothing is asked of the shed. t1: under Own version its prop goes back to the base, under Conflicts its variant is kept: Preview is refused, for the two belong together. Taken back.
 *               The lists are said to be out of date then, and are loaded again by themselves once one decision is taken back.
 *               With an invented answer: two lamps that read the same show their ids, on both sides of a position. Files, chosen models and pictures have words and their real names, two orders are told apart, and nothing shows an inner name.
 *            b. Position: the lamp in the den is kept, its row is gone at once. "Take the base" for the one in the hall is counted: 3, and it is pressed in Only here as well.
 *            c. Parked (2): one is set down in the barn, the other deleted after a question that names its id; with an open World Dev run both buttons are off. The list is empty.
 *               "Set down" is green only with a room. Two rooms with one name (invented) show their ids, the others do not. That it looks different now is said (invented answer).
 *            d. Sync now asks about 2 objects (the rule and the lamp). While it runs the shed is kept as well: that decision is still there afterwards. The answer of the
 *               state names a person without a place (invented), and so does the page. Then the rule is an own version with its category alone, beside t1, and two conflicts are left (the shed and t1).
 *            e. The question of Undo names what was parked.
 *   LARGE     780 rules and 78 places with 24 props each; 100 rules and 10 places are taken over, 60 rules changed here. New: 680 rules and 68 places,
 *             14 pages of rules. "rule 77" finds rule 770 to 779 (77 itself is not new). A rule of 5000 characters is cut to 160.
 */
import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import { withAdminBrowser } from './admin_browser.mjs'

const shots = process.argv[2]
const root = fileURLToPath(new URL('../', import.meta.url))
/** Something happens in the world of the base, in a process of its own; its answer. */
const inBase = (folder, role, ...args) => {
  const done = spawnSync(process.env.PYTHON ?? root + '.venv/bin/python', ['-c', `
import json, sys
from pathlib import Path
sys.path.insert(0, "scripts")
import smoke_variant_routes as more
print("=> " + json.dumps(more.run(Path(sys.argv[1]), *sys.argv[2:])))`, folder, role, ...args.map(String)], { cwd: root, env: { ...process.env, PYTHONPATH: root }, encoding: 'utf8' })
  assert.equal(done.status, 0, done.stderr)
  return JSON.parse(done.stdout.split('\n').filter(line => line.startsWith('=> ')).pop().slice(3))
}
const worlds = `
import json, os, sys
from pathlib import Path
sys.path.insert(0, "scripts")
import smoke_variant_sync as worlds
root = paths.get_storage_dir()
`

console.log('an ordinary world')
await withAdminBrowser({ name: 'variant-base', shots, prepare: worlds + `
worlds.make_base(root)
ready = str(root.parent / "winter")
` }, async ({ page, base, ready: target, openSetup, shot, step }) => {
  const asked = []
  page.on('request', (r) => { if (r.url().includes('/admin/variant')) asked.push(r.url().slice(base.length)) })
  await page.goto(base + '/game-admin#/variant')
  await page.waitForFunction(() => location.hash === '#/characters')
  assert.equal(await page.getByRole('tab', { name: 'Variant', exact: true }).count(), 0)
  assert.deepEqual(asked, ['/admin/variant'])
  step('no tab, one question')
  await openSetup({ 'ga-setup-subtab': 'build_export' })
  await page.getByLabel('Name of the variant').or(page.locator('.ga-field', { hasText: 'Name of the variant' }).locator('input')).first().fill('Winter')
  await page.locator('.ga-field', { hasText: 'Folder on the server' }).locator('input').fill(target)
  await shot('base-form')
  await page.getByRole('button', { name: 'Create variant' }).click()
  const commands = page.getByRole('textbox', { name: 'Commands' })
  await commands.waitFor({ timeout: 60_000 })
  assert.equal((await commands.inputValue()).split('\n').length, 4)
  assert.equal(await page.getByText('BOOTSTRAP ADMIN').count(), 1)
  await commands.scrollIntoViewIfNeeded()
  await shot('base-created')
  step('a variant is created, its commands are shown')
})

console.log('a variant')
await withAdminBrowser({ name: 'variant', shots, prepare: worlds + `
main = root.parent / "main"
main.mkdir()
worlds.run(main, "make_base", script=worlds.__file__)
said = {"base": str(main), "base_id": json.loads((main / "build_export/world.json").read_text())["id"], "name": "Winter", "created_at": "2026-01-01T00:00:00+00:00"}
(root / "variant.json").write_text(json.dumps(said))
for where, role in ((root, "fill"), (root, "play"), (main, "change_base")):
    worlds.run(where, role, script=worlds.__file__)
import smoke_variant_routes as more
more.run(root, "ageless")
ready = [more.run(main, "held"), str(main)]
` }, async ({ page, base, ready: [first, folder], openSetup, shot, step }) => {
  let newest = first, refused = 0
  await page.route(url => url.pathname === '/admin/variant', route => refused++ ? route.continue() : route.fulfill({ status: 409, json: { detail: 'not now' } }))
  await page.goto(base + '/game-admin#/variant')
  await page.waitForTimeout(1500)
  assert.deepEqual([refused, await page.evaluate(() => location.hash)], [1, '#/variant'], 'a failed question is no answer')
  await page.locator('.ga-variant').waitFor({ timeout: 15_000 })
  step('the question failed once: no other tab opens, and it is asked again')
  await openSetup({ 'ga-setup-subtab': 'build_export' })
  await page.getByText('This world is a variant.').waitFor()
  assert.equal(await page.getByRole('button', { name: 'Write build export' }).count(), 0)
  const main = page.locator('.ga-variant')
  const press = (name) => main.getByRole('button', { name, exact: true }).click()
  const sub = (name) => main.locator('.ga-subtabs button', { hasText: name })
  const fits = async (where) => assert.ok(await main.evaluate((el) => el.scrollWidth <= el.clientWidth + 1), where + ': wider than the page')
  await page.getByRole('tab', { name: 'Variant', exact: true }).click()
  await main.getByText('The base has a newer export.').waitFor()
  assert.match(await main.locator('.ga-atm-grid').innerText(), new RegExp(`Export 1[^]*Export ${newest}`))
  await sub('Conflicts (1)').waitFor()
  await shot('variant-overview')
  step('the head')
  await sub('Waiting (1)').click()
  assert.ok((await main.locator('tr[data-object^="item:"]').innerText()).includes('demo-holder'))
  await shot('variant-waiting')
  await sub('Characters (1)').click()
  assert.equal(await main.locator('tbody tr').count(), 1)
  await shot('variant-characters')
  step('what waits, and who is retired')

  await sub('Conflicts').click()
  const hall = main.locator('tr[data-object^="room:"]')
  await hall.waitFor()
  for (const said of ['Hall', 'Base hall', 'Our hall', 'Changed in both worlds.']) assert.ok((await hall.innerText()).includes(said), said)
  await hall.getByRole('button', { name: 'Keep the variant' }).click()
  await shot('variant-conflict')
  await fits('conflicts')
  await sub('Overrides').click()
  await press('Only here (2)')
  const lamp = main.locator('tr[data-object$="/l9"]')
  await lamp.getByRole('button', { name: 'Take the base' }).click()
  await main.getByText('Decisions for the next sync: 2').waitFor()
  await shot('variant-overrides')

  newest = inBase(folder, 'rename', 'Great hall')
  await main.getByText('These have changed since you decided about them.').waitFor({ timeout: 25_000 })
  await main.getByText('Decisions for the next sync: 1').waitFor()
  await main.getByRole('alert').getByText('Our hall').waitFor()
  await shot('variant-outdated')
  await sub('Conflicts').click()
  await hall.getByText('Great hall').waitFor()
  await hall.getByRole('button', { name: 'Keep the variant' }).click()
  await main.getByText('Decisions for the next sync: 2').waitFor()
  const notice = main.getByText('These have changed since you decided about them.')
  assert.equal(await notice.count(), 0, 'decided anew, and the page still asks for it')
  const quiet = url => url.pathname === '/admin/variant'
  await page.route(quiet, route => route.abort('aborted'))        // the page does not learn of the next export by itself
  newest = inBase(folder, 'rename', 'Greater hall')
  await press('Sync now')
  await page.getByRole('dialog', { name: 'Sync now' }).getByRole('button', { name: 'Sync now' }).click()
  await main.getByText('is not as it was when you decided about it').waitFor()
  await main.getByText('Decisions for the next sync: 1').waitFor()
  await page.unroute(quiet)
  await hall.getByText('Greater hall').waitFor()
  await notice.waitFor()
  await press('Drop decisions')
  assert.equal(await notice.count(), 0, 'no decision is left, and the page still asks for one')
  await sub('Overrides').click()
  await press('Only here (2)')
  await lamp.getByRole('button', { name: 'Take the base' }).click()
  await sub('Conflicts').click()
  await hall.getByRole('button', { name: 'Keep the variant' }).click()
  await main.getByText('Decisions for the next sync: 2').waitFor()
  step('decisions that are outdated are dropped and named, before a sync and after a refused one')
  await page.getByRole('tab', { name: 'Rules', exact: true }).click()
  await page.getByRole('button', { name: 'Stay' }).click()
  await press('Preview')
  for (const [kind, name] of [['terrain_area', 'Grass'], ['scenery', 'Viaduct'], ['scenery', 'Train line']])
    await main.locator(`tr[data-object^="${kind}:"]`).getByText(name, { exact: true }).waitFor()
  await press('Deleted (3)')
  await main.locator('tr[data-object="place:Q"]').waitFor()
  assert.equal(await main.locator('tr[data-object]').count(), 3)
  await shot('variant-changes')
  await fits('changes')
  step('decided and previewed')

  await press('Sync now')
  const dialog = page.getByRole('dialog', { name: 'Sync now' })
  assert.ok((await dialog.innerText()).includes('For 1 objects'))
  await shot('variant-sync-asks')
  await dialog.getByRole('button', { name: 'Sync now' }).click()
  await main.getByText(`Export ${newest} is taken over: 7 new`).waitFor({ timeout: 60_000 })
  await sub('Overview').click()
  await main.getByText('This variant stands at the newest export of the base.').waitFor()
  assert.equal(await sub('Conflicts (').count(), 0)
  assert.equal(await main.getByText('Decisions for the next sync').count(), 0)
  await press('Show what changed')
  await main.locator('tr[data-object]').first().waitFor()
  await shot('variant-synced')
  await sub('Overrides').click()
  await press('Own version (1)')
  await press('Only here (1)')
  const coin = main.locator('tr[data-object^="item:"]')
  await coin.getByRole('button', { name: 'Take the base' }).click()
  await press('Sync now')
  await page.getByRole('dialog', { name: 'Sync now' }).getByRole('button', { name: 'Sync now' }).click()
  await main.getByRole('alert').getByText('Coin').waitFor()
  await main.getByText('Decisions for the next sync: 1').waitFor()
  assert.equal(await coin.getByRole('button', { name: 'Take the base' }).getAttribute('aria-pressed'), 'true')
  await shot('variant-not-carried-out')
  await press('Drop decisions')
  step('synced')

  await press('Undo last sync')
  const undo = page.getByRole('dialog', { name: 'Undo last sync' })
  assert.ok((await undo.innerText()).includes('Automatic is switched off'))
  await shot('variant-undo-asks')
  await undo.getByRole('button', { name: 'Undo last sync' }).click()
  await main.getByText('The last sync is undone.').waitFor({ timeout: 60_000 })
  await sub('Conflicts (1)').waitFor()
  assert.equal(await main.getByRole('checkbox').isChecked(), false)
  await sub('Conflicts').click()
  await hall.waitFor()
  const late = 'The program was updated since the last sync, so that sync cannot be undone any more.'
  await page.route(quiet, async route => { const said = await route.fetch(); await route.fulfill({ response: said, json: { ...await said.json(), undo_hint: late } }) })
  await main.getByText(late).waitFor({ timeout: 25_000 })
  await page.unroute(quiet)
  await page.setViewportSize({ width: 900, height: 900 })
  await fits('narrow')
  await shot('variant-undone-narrow')
  step('undone')
  await page.setViewportSize({ width: 1500, height: 950 })
  const german = page.waitForRequest(r => r.url().includes('/admin/variant') && r.headers()['accept-language'] === 'de')
  await page.locator('header select').selectOption('de')
  await german
  await main.getByText('In beiden Welten geändert.').waitFor()
  await sub('Übersicht').click()
  await shot('variant-german')
  assert.ok(page.url().startsWith(base))
  step('in German')
})

console.log('own objects that stand in the way')
await withAdminBrowser({ name: 'variant-own', shots, prepare: worlds + `
import smoke_variant_conflicts as cases
main = root.parent / "main"
main.mkdir()
cases.run(main, "make_town", "more")
said = {"base": str(main), "base_id": json.loads((main / "build_export/world.json").read_text())["id"], "name": "Winter", "created_at": "2026-01-01T00:00:00+00:00"}
(root / "variant.json").write_text(json.dumps(said))
cases.run(root, "fill")
cases.run(root, "own", "more")
cases.run(main, "rebuild", "more")
` }, async ({ page, base, shot, step }) => {
  const main = page.locator('.ga-variant')
  const press = (name) => main.getByRole('button', { name, exact: true }).click()
  const sub = (name) => main.locator('.ga-subtabs button', { hasText: name })
  const fits = async (where) => assert.ok(await main.evaluate((el) => el.scrollWidth <= el.clientWidth + 1), where + ': wider than the page')
  const clear = async (what) => assert.ok(await main.evaluate((el) => {        // the fixed buttons on the right edge
    const edge = Math.min(...[...document.querySelectorAll('button[title="Help"], button[title="Translate"], button[title="Prompt Help"]')].map(one => one.getBoundingClientRect().left))
    return Number.isFinite(edge) && [...el.querySelectorAll('p')].every(one => one.getBoundingClientRect().right <= edge)
  }), what + ': text under the fixed buttons')
  const counted = (n) => main.getByText('Decisions for the next sync: ' + n).waitFor()
  const pressed = (button) => button.getAttribute('aria-pressed')
  await page.goto(base + '/game-admin#/variant')
  await sub('Changes').click()
  await press('Parked (2)')
  await main.locator('tr[data-object="placement:P/attic/a9"]').waitFor()
  assert.equal(await sub('Parked').count(), 0, 'nothing is parked yet')
  const column = (name) => main.getByRole('columnheader', { name, exact: true })
  assert.deepEqual([await column('Name').count(), await column('What').count()], [1, 0], 'an empty column')
  assert.deepEqual((await main.locator('tr[data-object] .ga-variant-name .ga-sched-muted:last-child').allInnerTexts()).map(one => one.trim()).sort(), ['a8', 'a9'])
  await shot('own-changes-parked')
  await press('Sync now')
  await main.getByText('Own objects without a room now: 2.').waitFor({ timeout: 60_000 })
  await sub('Parked (2)').waitFor()
  await sub('Overview').click()
  await main.getByText('Own objects parked: 2.').waitFor()
  await shot('own-overview')
  step('parked by a sync')

  await sub('Conflicts (5)').click()
  const t1 = main.locator('tr[data-object="placement:P/hall/t1"]')
  await t1.getByRole('button', { name: 'Keep the variant' }).click()
  await sub('Overrides').click()
  await press('Own version (1)')
  await t1.locator('[data-field="prop_id"]').getByRole('button', { name: 'Take the base' }).click()
  await counted(2)
  await press('Preview')
  await main.getByRole('alert').getByText('you decided differently about things that belong together').waitFor()
  const before = main.getByText('The lists are those of an earlier comparison and not up to date.')
  await before.waitFor()
  await shot('own-contradiction')
  await fits('a contradiction')
  await sub('Conflicts').click()
  await before.waitFor()
  await t1.getByRole('button', { name: 'Keep the variant' }).click()
  await counted(1)
  await before.waitFor({ state: 'detached' })
  assert.equal(await main.getByRole('alert').count(), 0, 'one is taken back, and the refusal is still there')
  await t1.getByRole('button', { name: 'Keep the variant' }).click()
  await press('Preview')
  await before.waitFor()
  await press('Drop decisions')
  await before.waitFor({ state: 'detached' })
  assert.equal(await main.getByRole('alert').count(), 0, 'nothing is decided, and the refusal is still there')
  step('a contradiction is refused')

  const listed = url => url.pathname === '/admin/variant/rows'
  const names = { '#files.props/lamp/extra~1glb': 'File: props/lamp/extra.glb', '#selected.model-v3~1old': 'Chosen model: model-v3.old', '#gallery.image_types': 'Details of the pictures: image_types',
    'layout.props.#order': 'Order: Props', 'layout.markers.#order': 'Order: Markers', 'layout.lights.#unnamed': 'Entries without an id: Lights', 'texts.a~1b': 'texts.a.b', '#plan': 'Floor plan' }
  await page.route(listed, route => route.fulfill({ json: { total: 1, rows: [{ kind: 'room', id: 'P/zz', name: 'Room', inside: [], mark: 'm', choices: ['base', 'variant'],
    values: Object.keys(names).map(field => ({ field, base: '1', new: '2', variant: '3', reason: 'both changed', mark: field })) }] } }))
  await sub('Overview').click()
  await sub('Conflicts (5)').click()
  const invented = main.locator('tr[data-object="room:P/zz"]')
  await invented.waitFor()
  assert.deepEqual(await invented.locator('[data-field]').evaluateAll(all => all.map(one => one.querySelector('strong, code').innerText)), Object.values(names))
  assert.deepEqual(await invented.locator('[data-field] [role=group]').evaluateAll(all => all.map(one => one.getAttribute('aria-label'))), Object.values(names).map(name => 'Decision: ' + name))
  assert.equal(await invented.locator('[data-field] [title]').count(), 0, 'an inner name as a tooltip')
  await shot('own-names')
  await page.unroute(listed)
  const lampAt = (id, more = {}) => ({ kind: 'placement', id: 'P/hall/' + id, name: 'Lamp', inside: ['Place', 'Hall'], apart: id, ...more })
  await page.route(listed, route => route.fulfill({ json: { total: 2, rows: ['l1', 'l2'].map(id => lampAt(id, { what: 'overlaps', mark: 'm', only_here_mark: 'm', other: lampAt('b' + id) })) } }))
  await press('Position (2)')
  await main.locator('tr[data-object="placement:P/hall/l2"]').waitFor()
  assert.deepEqual((await main.locator('tr[data-object]').allInnerTexts()).map(one => one.match(/\bb?l[12]\b/g)), [['l1', 'bl1'], ['l2', 'bl2']])
  await shot('own-same-names')
  await page.unroute(listed)
  await sub('Overview').click()
  await sub('Conflicts (5)').click()
  step('every value has a name of its own')

  const rule = main.locator('tr[data-object="rule:r1"]')
  const text = rule.locator('[data-field="text"]').getByRole('button', { name: 'Take the base' }), whole = rule.locator('td').last().getByRole('button', { name: 'Keep the variant' })
  await text.click()
  await counted(1)
  await whole.click()
  await counted(1)
  assert.deepEqual([await pressed(text), await pressed(whole)], ['false', 'true'])
  await text.click()
  await counted(1)
  assert.deepEqual([await pressed(text), await pressed(whole)], ['true', 'false'])
  await rule.locator('[data-field="category"]').getByRole('button', { name: 'Keep the variant' }).click()
  await counted(2)
  assert.equal(await main.locator('tr[data-object="room:P/shed"] .ga-variant-choice').count(), 1, 'one value has no buttons of its own')
  await shot('own-fields')
  await fits('fields')
  step('one value alone, and all of it')

  await press('Position (2)')
  const den = main.locator('tr[data-object="placement:P/den/d9"]'), hall = main.locator('tr[data-object="placement:P/hall/h9"]')
  await den.getByText('It reaches out of its room, through a wall.').waitFor()
  assert.match(await hall.innerText(), /takes up the same space as this object of the base: Prop in a room Place › Hall › Table/)
  await shot('own-position')
  await clear('position')
  await fits('position')
  await den.getByRole('button', { name: 'Keep the variant' }).click()
  await main.getByText('Lamp stays where it is.').waitFor()
  await den.waitFor({ state: 'detached' })
  await hall.getByRole('button', { name: 'Take the base' }).click()
  await counted(3)
  await sub('Overrides').click()
  await press('Only here (2)')
  assert.equal(await pressed(main.locator('tr[data-object="placement:P/hall/h9"]').getByRole('button')), 'true')
  step('a hint is dismissed, and one object given up')

  const waiting = url => url.pathname === '/admin/variant/parked', rows = main.locator('tr[data-parked]')
  await page.route(waiting, async route => { const said = await (await route.fetch()).json(); said.rooms.push({ place: 'P2', place_name: 'Place', room: 'barn2', room_name: 'Barn' }); await route.fulfill({ json: said }) })
  await sub('Parked (2)').click()
  await rows.first().waitFor()
  const offered = (await rows.first().locator('option').allInnerTexts()).slice(1)
  assert.deepEqual(offered.filter(one => one.includes('Barn')), ['Place › Barn (P › barn)', 'Place › Barn (P2 › barn2)'])
  assert.ok(offered.includes('Place › Hall'), 'ids only where they are needed')
  await shot('own-parked-same-names')
  await page.unroute(waiting)
  await sub('Overview').click()
  await sub('Parked (2)').click()
  await rows.first().waitFor()
  const ids = (await rows.locator('.ga-variant-name .ga-sched-muted').allInnerTexts()).map(one => one.trim())
  assert.deepEqual([...ids].sort(), ['a8', 'a9'])
  const down = rows.first().getByRole('button', { name: 'Set down' }), green = () => down.evaluate(one => one.classList.contains('ga-btn-primary'))
  assert.deepEqual([await down.isDisabled(), await green()], [true, false], 'no room is chosen')
  await rows.first().getByLabel('New room').selectOption({ label: 'Place › Barn' })
  assert.deepEqual([await down.isDisabled(), await green()], [false, true])
  await shot('own-parked')
  await clear('parked')
  await fits('parked')
  const quiet = url => url.pathname === '/admin/variant'
  await page.route(quiet, async route => { const said = await route.fetch(); await route.fulfill({ response: said, json: { ...await said.json(), run_open: true } }) })
  await main.getByText('A World Dev run is open.').waitFor({ timeout: 25_000 })
  for (const name of ['Set down', 'Delete']) assert.equal(await rows.first().getByRole('button', { name }).isDisabled(), true, name)
  await page.unroute(quiet)
  await main.getByText('A World Dev run is open.').waitFor({ state: 'detached', timeout: 25_000 })
  const placing = url => url.pathname.endsWith('/place')
  await page.route(placing, async route => { const said = await route.fetch(); await route.fulfill({ response: said, json: { ...await said.json(), other_variant: true } }) })
  await down.click()
  await main.getByText('Lamp stands in Place › Barn now.').waitFor()
  await main.getByText('It looks different: the variant of the prop it showed is not available any more').waitFor()
  await page.unroute(placing)
  await sub('Parked (1)').waitFor()
  await shot('own-set-down')
  await rows.first().getByRole('button', { name: 'Delete' }).click()
  const sure = page.getByRole('dialog', { name: 'Delete' })
  assert.ok((await sure.innerText()).includes(`“Lamp (${ids[1]})” is deleted for good. “Undo last sync” does not bring it back.`))
  await shot('own-delete-asks')
  await sure.getByRole('button', { name: 'Delete' }).click()
  await main.getByText('Lamp is deleted.').waitFor()
  await main.getByText('Nothing is parked.').waitFor()
  await counted(3)
  step('set down, and deleted')

  await sub('Conflicts').click()
  await press('Sync now')
  const dialog = page.getByRole('dialog', { name: 'Sync now' })
  assert.ok((await dialog.innerText()).includes('For 2 objects'))
  const syncing = url => url.pathname === '/admin/variant/sync'
  let go
  const held = new Promise(done => { go = done })
  await page.route(syncing, async route => { await held; await route.continue() })
  await page.route(quiet, async route => { const said = await route.fetch(); await route.fulfill({ response: said, json: { ...await said.json(), homeless: ['demo-four'] } }) })
  await dialog.getByRole('button', { name: 'Sync now' }).click()
  await main.getByRole('button', { name: 'Sync is running…' }).waitFor()
  const shed = main.locator('tr[data-object="room:P/shed"]').getByRole('button', { name: 'Keep the variant' })
  await shed.click()
  await counted(4)
  go()
  await counted(1)
  assert.equal(await pressed(shed), 'true', 'what was decided during the sync is lost')
  await main.getByText('they have no place now: demo-four.').waitFor()
  await shot('own-decided-meanwhile')
  await page.unroute(syncing)
  await page.unroute(quiet)
  await press('Drop decisions')
  await sub('Conflicts (2)').waitFor()
  await sub('Overrides').click()
  await press('Own version (2)')
  assert.deepEqual(await rule.locator('[data-field]').evaluateAll(all => all.map(one => one.dataset.field)), ['category'])
  await shot('own-synced')
  await press('Undo last sync')
  const undo = page.getByRole('dialog', { name: 'Undo last sync' })
  assert.ok((await undo.innerText()).includes('What it parked stands in its old room again.'))
  await shot('own-undo-asks')
  await undo.getByRole('button', { name: 'Undo last sync' }).click()
  await main.getByText('The last sync is undone.').waitFor({ timeout: 60_000 })
  await sub('Conflicts (4)').click()
  await press('Position (1)')
  await page.setViewportSize({ width: 900, height: 900 })
  await hall.waitFor()
  await fits('narrow')
  await page.locator('header select').selectOption('de')
  await main.getByText('Es überschneidet sich mit diesem Objekt der Basis:').waitFor()
  await shot('own-german-narrow')
  step('synced, undone, in German')
})

console.log('a large variant')
await withAdminBrowser({ name: 'variant-large', shots, prepare: worlds + `
import smoke_variant_routes as more
main = root.parent / "main"
main.mkdir()
worlds.run(main, "make_base", script=worlds.__file__)
more.run(main, "large", 0, 100)
worlds.run(main, "write_export", script=worlds.__file__)
said = {"base": str(main), "base_id": json.loads((main / "build_export/world.json").read_text())["id"], "name": "Winter", "created_at": "2026-01-01T00:00:00+00:00"}
(root / "variant.json").write_text(json.dumps(said))
worlds.run(root, "fill", script=worlds.__file__)
more.run(root, "own_rules", 10, 70)
more.run(main, "large", 100, 780)
worlds.run(main, "write_export", script=worlds.__file__)
` }, async ({ page, base, shot, step }) => {
  const main = page.locator('.ga-variant'), rows = main.locator('tr[data-object]')
  await page.goto(base + '/game-admin#/variant')
  await main.locator('.ga-subtabs button', { hasText: 'Changes (748)' }).click({ timeout: 60_000 })
  await main.getByText('1–50 / 748').waitFor()
  await shot('variant-large')
  assert.equal(await rows.count(), 50)
  await main.getByLabel('Object type').selectOption('rule')
  await main.getByText('1–50 / 680').waitFor()
  assert.ok((await rows.first().locator('td').nth(1).innerText()).length <= 160, 'a rule is not named by its whole text')
  const last = main.getByRole('button', { name: 'Next page' })
  for (let i = 1; i < 14; i++) { await last.click(); await main.getByText(`${50 * i + 1}–`).waitFor() }
  await main.getByText('651–680 / 680').waitFor()
  assert.deepEqual([await rows.count(), await last.isDisabled()], [30, true])
  await main.getByPlaceholder('Search name or id').fill('rule 77')
  await main.getByText('/ 680').waitFor({ state: 'detached' })
  assert.equal(await rows.count(), 10)
  await main.locator('.ga-subtabs button', { hasText: 'Overrides (60)' }).click()
  await main.getByText('1–50 / 60').waitFor()
  await main.getByRole('button', { name: 'Next page' }).click()
  await main.getByText('51–60 / 60').waitFor()
  assert.equal(await rows.count(), 10)
  assert.ok(await main.evaluate((el) => el.scrollWidth <= el.clientWidth + 1), 'wider than the page')
  await shot('variant-large-overrides')
  const timed = async (work) => { const from = Date.now(); const said = await (await work()).json(); return [Date.now() - from, said] }
  const [preview, look] = await timed(() => page.request.post(base + '/admin/variant/preview', { data: {} }))
  const [again] = await timed(() => page.request.post(base + '/admin/variant/preview', { data: {} }))
  const [some, said] = await timed(() => page.request.get(base + `/admin/variant/rows?token=${look.token}&change=new&offset=700`))
  const [state] = await timed(() => page.request.get(base + '/admin/variant'))
  assert.equal(said.rows.length, 48)
  step(`paged through; preview ${preview} and ${again} ms, rows ${some} ms, state ${state} ms`)
})
console.log('PASS smoke_variant_browser')
