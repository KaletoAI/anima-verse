#!/usr/bin/env node
/** The tab Variant and "Create variant" in a real browser against a real server, in both kinds of world.
 *
 * Usage:  node scripts/smoke_variant_browser.mjs [screenshot dir]   (from the repo root, after npm run build)
 *         PYTHON, PLAYWRIGHT, CHROME_BIN: see admin_browser.mjs, which brings the temp world and the server.
 *
 * Expected, by hand (the worlds are those of smoke_variant_sync.py: the base's newest export brings 7 new and 2 deleted objects, 1 conflict):
 *   ORDINARY WORLD  no tab Variant, #/variant opens Characters, GET /admin/variant is asked once and no other route of it. Setup -> Build
 *      export has the form; an export of an older format (invented) is a line of the page, no error. A created variant shows 4 commands and 4 notes.
 *   VARIANT  1. The tab is there; Setup -> Build export says one line. The head: export 1 taken over, and the newest one.
 *               Waiting: the ring, for demo-holder (smoke_variant_routes.py). Characters (2): demo-holder can be released, and the one
 *               without an age is of this world.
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
 *   CHARACTERS  (the worlds of smoke_variant_acceptance_characters.py) Characters (4) of nine: four can be released, each refused one says why in words, demo-one keeps 2 secrets.
 *            a. Release demo-one asks: what comes, what comes once, what does not, and that everything else comes along. Without "Sync right away" the button says "Release". It arrives.
 *            b. Conflicts → Mentions (1): the text of the place about demo-far, the name marked, and where to change it. "Leave it": gone.
 *            c. Released in an open World Dev run (invented): the sync is refused, the page says that the release stands. Then Take back, which does not leave the world, as it is not here.
 *            d. Exclude demo-one says that it leaves at once and that chats stay; Include again, Release: back without a sync.
 *            d2. demo-late is excluded and an admin makes a demo-late of this world: the page says that this is one of its own, offers neither "Continue as own" nor "Delete here"
 *               nor a release, and excluding again does not say that it leaves. demo-far is deleted here: "Bring back" asks like a release, and it comes. In German the answer
 *               of that sync is German, and English again afterwards.
 *            e. The base has 16 for demo-far, who was here: "Here, but retired: under 18". The base deletes demo-one: Continue as own and Delete here; own asks for the age in an empty field,
 *               and its button is off for nothing, 17, 16-17, 20.5 and 100001 (with the reason); with 30 it belongs to this world. The base deletes demo-late too: no row, for the one here is of this world.
 *            e2. The base deletes demo-far, whose age it had refused: "deleted in the base", and "Continue as own" asks with an empty field again. Then the base has a demo-far of 45: "in the base again:
 *               release it again", with Release, which says that it follows the one the base has now.
 *            f. In German and at 900 px nothing is wider than the page.
 *   MARKS  (the world of smoke_variant_marks.py, role "views"; nothing here is polled, and an ordinary world is asked for no mark in any of these views)
 *            a. Locations: Place and Mill partly own, Kiosk only here; in Place the hall and the shed partly own. 1 hidden (the lamp l1). One question for the view; Save of a new name of the Mill asks once more
 *               and it is an "own version". The button beside "1 hidden here" opens Variant, Overrides, Hidden here, with the lamp. The Variant tab opens as always the next time.
 *            b. Map: the same words behind the names on the canvas. Terrain: 1 hidden, the new area only here. Heights: the hill own. Props: 1 hidden (the light), two lamps on the map (own, only here), the palette with
 *               "one variant is own" for the open sign, nothing for the board (built anew with the same result) and "only here" for the new sign. Railways: viaduct and train only here. Air traffic: the drone own.
 *            c. Props: as in the palette, and the variant of the sign itself is own. Characters: demo-new only here. Setup, Atmosphere: the light only here, 1 hidden.
 *            b2. A prop is open and its model is generated (invented): the page validates it again and again, and asks for no marks.
 *            d. A question that fails (invented): the marks shown stay, a line says so, once per view, and "Try again" asks. An upload that is refused (invented) is said, and asks for no marks.
 *   OWN MEDIA  (its worlds "furnish" and "describe"; the requests that take a job, and what runs, are answered by this file) Nine rows: seven of 1 job, the stool 2, the sign none.
 *            a. Media are off: said above the list, and only the sign can be made. The server builds it and its row goes. The 3D model of the place waits for the picture from the front and has no button.
 *            b. The stool: one request, variant 0 by its uid; "Is being made…" while it runs. Meanwhile only what runs is asked; one comparison at its end, and the row goes when it fits.
 *            c. The cup: accepted, but nothing comes of it: that is said, and it can be made again. A refusal of the server is said on the row.
 *            d. Media are switched off meanwhile: a click sends nothing, the sentence comes and the button is off. With nothing left the page says what it checked and what not.
 *   DISCARD AGAIN  (a real run of World Dev that synced, with the worlds of smoke_world_dev_variant_sync.py; its discard found the world busy) The dialog says that the sync with export 4 is taken back;
 *            afterwards the run is discarded for good and the button is gone.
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
const inBase = (folder, role, ...args) => inWorld('import smoke_variant_routes as more\nsaid = more.run(Path(sys.argv[1]), *sys.argv[2:])', folder, role, ...args)
const amongPeople = (folder, role, ...args) => inWorld('import smoke_variant_sync as worlds\nsaid = worlds.run(Path(sys.argv[1]), *sys.argv[2:], script="scripts/smoke_variant_acceptance_characters.py")', folder, role, ...args)
const joinsBase = (folder, ...args) => inWorld('import smoke_variant_sync as worlds\nsaid = worlds.run(Path(sys.argv[1]), *sys.argv[2:], script="scripts/smoke_variant_release.py")', folder, 'joins', ...args)
const inWorld = (code, folder, role, ...args) => {
  const done = spawnSync(process.env.PYTHON ?? root + '.venv/bin/python', ['-c', `
import json, sys
from pathlib import Path
sys.path.insert(0, "scripts")
${code}
print("=> " + json.dumps(said))`, folder, role, ...args.map(String)], { cwd: root, env: { ...process.env, PYTHONPATH: root }, encoding: 'utf8' })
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
  const state = url => url.pathname === '/admin/build-export'
  await page.route(state, async route => route.fulfill({ json: { ...await (await route.fetch()).json(), number: null, characters: [], enabled: false, older: true } }))
  await page.reload()
  await page.getByText('The last build export was written by an older version of the program. Write a new one.').waitFor()
  assert.equal(await page.getByText('No build export has been written yet.').count(), 0)
  await shot('base-older')
  await page.unroute(state)
  await page.reload()
  await page.getByText('Last export').waitFor()
  step('an export of an older format is said')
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
  for (const view of ['world', 'props', 'map', 'characters']) {
    await page.goto(base + '/game-admin#/' + view)
    await page.locator('.ga-body .ga-list, .ga-map-tray').first().waitFor()
    await page.waitForLoadState('networkidle')
    if (view === 'map') for (const what of ['Terrain', 'Heights', 'Props', 'Railways', 'Air traffic']) await page.locator('.ga-terrain-modes').getByRole('button', { name: what }).click()
    assert.equal(await page.locator('.ga-variant-mark, .ga-variant-hidden').count(), 0, view)
    if (view === 'world') await shot('marks-ordinary-world')
  }
  assert.ok(!asked.some(one => /marks|media/.test(one)), String(asked))
  step('no mark, and no question for one')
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
  const press = (name) => main.getByRole('button', { name, exact: true }).or(main.getByRole('tab', { name, exact: true })).click()
  const sub = (name) => main.locator('.ga-subtabs').first().locator('button', { hasText: name })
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
  await sub('Characters (2)').click()
  await main.locator('tr[data-character="demo-holder"]').getByRole('button', { name: 'Release' }).waitFor()
  assert.deepEqual([await main.locator('tr[data-character]').count(), await main.locator('tbody tr').count()], [1, 2])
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
  await main.locator('input[type="checkbox"]:not(:checked)').waitFor()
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
  const press = (name) => main.getByRole('button', { name, exact: true }).or(main.getByRole('tab', { name, exact: true })).click()
  const sub = (name) => main.locator('.ga-subtabs').first().locator('button', { hasText: name })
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

console.log('the characters of the base')
await withAdminBrowser({ name: 'variant-characters', shots, prepare: worlds + `
import smoke_variant_acceptance_characters as people
main = root.parent / "main"
main.mkdir()
worlds.run(main, "people", script=people.__file__)
said = {"base": str(main), "base_id": json.loads((main / "build_export/world.json").read_text())["id"], "name": "Winter", "created_at": "2026-01-01T00:00:00+00:00"}
(root / "variant.json").write_text(json.dumps(said))
worlds.run(root, "fill", script=worlds.__file__)
ready = str(main)
` }, async ({ page, base, ready: folder, shot, step }) => {
  const main = page.locator('.ga-variant'), dialog = page.getByRole('dialog')
  const sub = (name) => main.locator('.ga-subtabs').first().locator('button', { hasText: name })
  const one = (name) => main.locator(`tr[data-character="${name}"]`)
  const press = (name, label) => one(name).getByRole('button', { name: label, exact: true }).click()
  const sure = async (label, ...words) => { const said = await dialog.innerText(); for (const word of words) assert.ok(said.includes(word), `${word}: ${said}`); await dialog.getByRole('button', { name: label, exact: true }).click() }
  const fits = async (where) => assert.ok(await main.evaluate((el) => el.scrollWidth <= el.clientWidth + 1), where + ': wider than the page')
  await page.goto(base + '/game-admin#/variant')
  await sub('Characters (4)').click()
  await one('demo-one').waitFor()
  assert.equal(await main.locator('tr[data-character]').count(), 9)
  for (const [name, words] of Object.entries({ 'demo-one': 'Waits for your decision', 'demo-young': 'Cannot be released: under 18', 'demo-none': 'Cannot be released: no age', 'demo-range': 'Cannot be released: age is not a plain number',
    'demo-broken': 'Cannot be released: profile not readable', 'demo-twin': 'demo-twin is another body of demo-one. Release demo-one first.' })) {
    assert.ok((await one(name).innerText()).includes(words), name)
    assert.equal(await one(name).getByRole('button', { name: 'Release' }).count(), name === 'demo-one' ? 1 : 0, name)
  }
  assert.ok((await one('demo-one').innerText()).includes('2 secrets stay in the base'))
  await shot('characters-list')
  await fits('the list')
  step('who there is, and why not')

  await press('demo-one', 'Release')
  await dialog.waitFor()
  await shot('characters-release-asks')
  await dialog.getByLabel('Sync right away').uncheck()
  assert.equal(await dialog.getByRole('button', { name: 'Release', exact: true }).count(), 1)
  await dialog.getByLabel('Sync right away').check()
  await sure('Release and sync', 'Comes, and follows the base', 'Comes once', 'Of the places here it knows only its home and those of its daily schedule.', 'Does not come: chats, memories, relationships, diaries and secrets.', 'The sync takes over everything else')
  await main.getByText('Characters that have come: demo-one.').waitFor({ timeout: 60_000 })
  await main.getByText('A player sees them once they are allowed for that player under Users.').waitFor()
  await main.getByText('No home or schedule says where these belong, so they stand nowhere: demo-one.').waitFor()
  await one('demo-one').getByText('Here. It follows the base.').waitFor()
  await sub('Characters (4)').waitFor()          // demo-one is decided, and its other body can be released now
  await shot('characters-arrived')
  step('released, and here')

  await sub('Waiting').click()
  await main.getByText('Release the characters they wait for').waitFor()
  await sub('Conflicts (1)').click()
  const place = main.locator('tr[data-object="place:P"]')
  await place.locator('mark', { hasText: 'demo-far' }).waitFor()
  assert.ok((await place.innerText()).includes('was born here.') && (await place.innerText()).includes('To change it: tab “Locations”'))
  assert.equal(await main.locator('.ga-variant-group').innerText(), 'demo-far')
  await shot('characters-mentions')
  await fits('mentions')
  await place.getByRole('button', { name: 'Leave it' }).click()
  await main.getByText('The texts of Place stay as they are.').waitFor()
  await place.waitFor({ state: 'detached' })
  step('a text that names somebody')

  await sub('Characters').click()
  const syncing = url => url.pathname === '/admin/variant/sync'
  await page.route(syncing, route => route.fulfill({ status: 409, json: { detail: 'A World Dev run is open. Accept or discard it first.' } }))
  await press('demo-far', 'Release')
  await sure('Release and sync')
  await main.getByText('demo-far is released, but the sync did not run. It comes with the next one.').waitFor()
  await one('demo-far').getByText('Released. It comes with the next sync.').waitFor()
  await shot('characters-released-only')
  await page.unroute(syncing)
  await press('demo-far', 'Take back')
  await sure('Take back', 'does not come with the next sync')
  await one('demo-far').getByText('Waits for your decision').waitFor()
  await press('demo-far', 'Release')
  await sure('Release and sync')
  await one('demo-far').getByText('Here. It follows the base.').waitFor({ timeout: 60_000 })
  step('a sync that is refused leaves the release')

  await press('demo-one', 'Exclude')
  await dialog.waitFor()
  await shot('characters-exclude-asks')
  await sure('Exclude', 'demo-one leaves this world at once', 'Its chats, memories and things stay.')
  await one('demo-one').getByText('Excluded. It is here and retired.').waitFor()
  await press('demo-one', 'Include again')
  await one('demo-one').getByText('Here, but retired: its release was taken back').waitFor()
  await press('demo-one', 'Release')
  assert.equal(await dialog.getByLabel('Sync right away').count(), 0)
  await sure('Release', 'is here already and takes part again at once')
  await one('demo-one').getByText('Here. It follows the base.').waitFor()
  step('excluded, and back')

  const lateHere = 'This world has a character of its own with this name.'
  assert.equal((await page.request.delete(base + '/characters/demo-far')).status(), 200)
  await press('demo-late', 'Exclude')
  await sure('Exclude', 'the name is free for a character of this world')
  await main.getByText('demo-late is excluded.').waitFor()
  const made = await page.request.post(base + '/characters/create', { data: { character_name: 'demo-late', template: 'human-default' } })
  assert.equal(made.status(), 200, await made.text())
  await sub('Overview').click()
  await sub('Characters').click()
  await one('demo-late').waitFor()
  await shot('characters-own-of-that-name')
  assert.ok((await one('demo-late').innerText()).includes(lateHere), await one('demo-late').innerText())
  assert.ok(!(await one('demo-late').innerText()).includes('retired'))
  await press('demo-late', 'Include again')
  await one('demo-late').locator('.ga-variant-what > div', { hasText: lateHere }).waitFor()
  await press('demo-late', 'Exclude')
  await dialog.waitFor()
  assert.ok(!(await dialog.innerText()).includes('leaves this world'), await dialog.innerText())
  await sure('Exclude', 'The character of this world with that name stays as it is.')
  await main.getByText('demo-late is excluded.').waitFor()
  await one('demo-late').getByRole('button', { name: 'Include again' }).waitFor()        // the list is loaded after the answer is shown
  assert.deepEqual(await one('demo-late').getByRole('button').allInnerTexts(), ['Include again'])
  step('one of this world with the name of one of the base')

  await one('demo-far').getByText('Deleted in this variant. It stays away.').waitFor()
  await press('demo-far', 'Bring back')
  await dialog.waitFor()
  await shot('characters-bring-back-asks')
  await sure('Bring back and sync', 'Bring back: demo-far', 'comes like a new one', 'Comes, and follows the base', 'Does not come: chats, memories')
  await main.getByText('Characters that have come: demo-far.').waitFor({ timeout: 60_000 })
  await one('demo-far').getByText('Here. It follows the base.').waitFor()
  await page.locator('header select').selectOption('de')
  await main.getByText('Angekommene Charaktere: demo-far.').waitFor()
  assert.equal(await main.getByText('Characters that have come').count(), 0)
  await shot('characters-german-answer')
  await page.locator('header select').selectOption('en')
  await main.getByText('Characters that have come: demo-far.').waitFor()
  step('deleted here, and brought back; what the page answered is in the language shown')

  amongPeople(folder, 'aged', 'demo-far', 16)
  amongPeople(folder, 'leaves', 'demo-twin')
  amongPeople(folder, 'leaves', 'demo-one')
  amongPeople(folder, 'leaves', 'demo-late')
  await main.getByText('Sync now', { exact: true }).click()
  await main.getByText('Retired here: ').waitFor({ timeout: 60_000 })
  await one('demo-far').getByText('Here, but retired: under 18').waitFor()
  await one('demo-one').getByText('Here, but retired: deleted in the base').waitFor()
  assert.equal(await one('demo-one').getByRole('button', { name: 'Delete here' }).count(), 1)
  assert.equal(await one('demo-late').count(), 0)          // the one here is of this world
  await shot('characters-blocked')
  await press('demo-one', 'Delete here')
  assert.ok((await dialog.innerText()).includes('for good, with chats'))
  await dialog.getByRole('button', { name: 'Cancel' }).click()
  await press('demo-one', 'Continue as own')
  await dialog.waitFor()
  const goesOn = dialog.getByRole('button', { name: 'Continue as own' }), howOld = dialog.getByLabel('Age (18 or more)')
  assert.deepEqual([await howOld.inputValue(), await goesOn.isDisabled()], ['', true])
  for (const [said, refused] of [['17', true], ['16-17', true], ['20.5', true], ['100001', true], ['100000', false], ['30', false]]) {
    await howOld.fill(said)
    assert.equal(await goesOn.isDisabled(), refused, said)
    assert.equal(await dialog.getByRole('alert').count(), said === '100001' ? 1 : 0, said)
    if (said === '100001') {
      assert.equal(await dialog.getByRole('alert').innerText(), 'demo-one cannot be older than 100000 years in this world.')
      await shot('characters-own-too-old')
    }
    if (said === '17') await shot('characters-own-asks-age')
  }
  await sure('Continue as own', 'belongs to this world from now on', 'Nobody vouches for the age any more once the character no longer follows the base.')
  await one('demo-one').getByText('Belongs to this world now and does not follow the base.').waitFor()
  step('retired by the base, and one goes on as its own')

  const syncAgain = async (words) => { await main.getByText('Sync now', { exact: true }).click(); await one('demo-far').getByText(words).waitFor({ timeout: 60_000 }) }
  amongPeople(folder, 'leaves', 'demo-far')
  await syncAgain('Here, but retired: deleted in the base')
  await main.getByText('Retired here: demo-far (deleted in the base).').waitFor()
  assert.equal(await main.getByText('There was nothing to take over.').count(), 0, 'somebody was retired')
  await press('demo-far', 'Continue as own')
  await dialog.waitFor()
  assert.equal(await dialog.getByLabel('Age (18 or more)').inputValue(), '')        // not the one entered for demo-one
  await dialog.getByRole('button', { name: 'Cancel' }).click()
  joinsBase(folder, 'demo-far', 45)
  await syncAgain('Here, but retired: in the base again: release it again')
  assert.deepEqual((await one('demo-far').getByRole('button').allInnerTexts()).sort(), ['Exclude', 'Release'])
  await shot('characters-again')
  await press('demo-far', 'Release')
  await dialog.waitFor()
  await shot('characters-again-asks')
  assert.ok((await dialog.innerText()).includes('The one here follows that one from now on'), await dialog.innerText())
  await dialog.getByRole('button', { name: 'Cancel' }).click()
  step('deleted in the base, and there again')

  await page.setViewportSize({ width: 900, height: 900 })
  await fits('narrow')
  await shot('characters-narrow')
  await page.locator('header select').selectOption('de')
  await one('demo-far').getByText('Hier, aber stillgelegt: wieder in der Basis: bitte neu freigeben').waitFor()
  await fits('German')
  await shot('characters-german-narrow')
  await page.setViewportSize({ width: 1500, height: 950 })
  await one("Demo O'Zoë Two").getByRole('button', { name: 'Freigeben' }).click()
  await dialog.waitFor()
  await shot('characters-german-asks')
  step('in German, and narrow')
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
const followed = (furnish, then) => worlds + `
import smoke_variant_marks as marks
main = root.parent / "main"
main.mkdir()
made = marks.run(main, "${furnish}")
said = {"base": str(main), "base_id": json.loads((main / "build_export/world.json").read_text())["id"], "name": "Winter", "created_at": "2026-01-01T00:00:00+00:00"}
(root / "variant.json").write_text(json.dumps(said))
marks.run(root, "fill")
${then}
`

console.log('marks')
await withAdminBrowser({ name: 'variant-marks', shots, prepare: followed('town', 'ready = marks.run(root, "views")') }, async ({ page, base, ready: ids, shot, step }) => {
  await page.route(url => url.pathname.endsWith('/assets/props/lamp/source'), route => route.fulfill({ status: 204 }))      // the lamp has no picture; the chip asks for it anyway
  const asked = []
  page.on('request', (r) => { if (r.url().includes('/admin/variant/marks')) asked.push(r.url()) })
  const marksIn = async (rows, name) => (await rows.filter({ hasText: name }).locator('.ga-variant-mark').allInnerTexts())
  const hidden = page.locator('.ga-variant-hidden')
  const list = page.locator('.ga-list-row')
  await page.goto(base + '/game-admin#/world')
  await list.locator('.ga-variant-mark').first().waitFor()
  assert.deepEqual([await marksIn(list, 'Place'), await marksIn(list, 'Mill'), await marksIn(list, 'Kiosk'), await marksIn(list, 'Quarry')], [['partly own'], ['partly own'], ['only here'], []])
  assert.match(await hidden.innerText(), /^1 hidden here/)
  await list.filter({ hasText: 'Place' }).click()
  const rooms = page.locator('.ga-list-row-nested')
  assert.deepEqual([await marksIn(rooms, 'Hall'), await marksIn(rooms, 'Shed')], [['partly own'], ['partly own']])
  await shot('marks-locations')
  await page.waitForTimeout(11_000)
  assert.equal(asked.length, 1, 'one question for the view')
  await list.filter({ hasText: 'Mill' }).click()
  await page.locator('.ga-field', { hasText: 'Name' }).locator('input').first().fill('Old mill')
  await page.getByRole('button', { name: 'Save', exact: true }).first().click()
  await list.filter({ hasText: 'Old mill' }).locator('.ga-variant-mark', { hasText: 'own version' }).waitFor()
  await page.waitForTimeout(1000)
  assert.ok(asked.length >= 2 && asked.length <= 3, 'after a save: ' + asked.length)
  step('places and rooms, and at once after a save')

  await hidden.getByRole('button', { name: 'Show in Variant' }).click()
  await page.locator('.ga-variant tr[data-object="placement:P/hall/l1"], .ga-variant tr[data-object^="placement:P/"]').first().waitFor({ timeout: 30_000 })
  assert.equal(await page.locator('.ga-variant [role="tab"][aria-selected="true"]', { hasText: 'Hidden here (3)' }).count(), 1)
  await shot('marks-to-hidden')
  await page.goto(base + '/game-admin#/world')
  await list.first().waitFor()
  await page.goto(base + '/game-admin#/variant')
  await page.locator('.ga-variant-counts').waitFor({ timeout: 30_000 })
  step('from the hidden ones to where they are brought back')

  const before = asked.length
  await page.goto(base + '/game-admin#/map')
  const canvas = page.locator('.ga-map-main svg')
  // The first frame stands at 4 px/m, then the view is fitted to the whole map: about 2.3 px/m, where the 10 m of the kiosk are
  // narrower than the 28 px a name needs. Drawn larger it has its name.
  await page.waitForFunction(() => { const at = document.querySelector('[data-view]')?.dataset.view.split(',').map(Number); return at && at[2] !== 4 })
  await page.waitForTimeout(300)
  assert.equal(await canvas.locator('text', { hasText: 'Kiosk' }).count(), 0)
  const pane = await canvas.boundingBox()
  await page.mouse.move(pane.x + pane.width / 2, pane.y + pane.height / 4)
  for (let i = 0; i < 3; i++) await page.mouse.wheel(0, -100)
  await canvas.locator('text', { hasText: 'Kiosk · only here' }).waitFor()
  assert.equal(asked.length, before + 1, 'the map asks when it opens')
  assert.equal(await canvas.locator('text', { hasText: 'Place · partly own' }).count(), 1)
  await shot('marks-map-places')
  await page.getByRole('button', { name: 'Fit view' }).click()
  const mode = (name) => page.locator('.ga-terrain-modes').getByRole('button', { name }).click()
  const tray = page.locator('.ga-map-tray'), items = tray.locator('.ga-map-tray-item')
  await mode('Terrain')
  await items.locator('.ga-variant-mark').first().waitFor()
  assert.deepEqual([await items.locator('.ga-variant-mark').allInnerTexts(), (await hidden.innerText()).startsWith('1 hidden here')], [['only here'], true])
  await shot('marks-map-terrain')
  await mode('Heights')
  assert.deepEqual(await items.locator('.ga-variant-mark').allInnerTexts(), ['own version'])
  await shot('marks-map-heights')
  await mode('Props')
  await tray.locator('.ga-props-palette-card').first().waitFor()
  assert.deepEqual((await items.allInnerTexts()).map(one => one.replace(/\s+/g, ' ')).sort(), ['Lamp only here', 'Lamp own version'])
  const cards = tray.locator('.ga-props-palette-card')
  assert.deepEqual([await marksIn(cards, 'Board'), await marksIn(cards, 'Open sign'), await marksIn(cards, 'New sign'), await marksIn(cards, 'Table')], [[], ['one variant is own'], ['only here'], []])
  await items.filter({ hasText: 'own version' }).click()
  await page.locator('.ga-map-chip .ga-variant-mark', { hasText: 'own version' }).waitFor()
  await shot('marks-map-props')
  await mode('Railways')
  await tray.getByText('High line').waitFor()
  assert.deepEqual(await tray.locator('.ga-variant-mark').allInnerTexts(), ['only here', 'only here'])
  await shot('marks-map-railways')
  await mode('Air traffic')
  assert.deepEqual([await tray.locator('.ga-variant-mark').allInnerTexts(), await hidden.count()], [['own version'], 0])
  await shot('marks-map-flights')
  step('the map')

  await page.goto(base + '/game-admin#/props')
  await list.filter({ hasText: 'Open sign' }).locator('.ga-variant-mark').waitFor()
  assert.deepEqual([await marksIn(list, 'Open sign'), await marksIn(list, 'New sign'), await marksIn(list, 'Table')], [['one variant is own'], ['only here'], []])
  await list.filter({ hasText: 'Open sign' }).click()
  await page.locator('.prop-workspace-container .ga-variant-mark', { hasText: 'own version' }).first().waitFor()
  await shot('marks-props')
  let signStatus = null
  let signRuns = true, checks = 0, writes = 0
  await page.route(url => url.pathname === '/world/props', async one => {
    const answer = await one.fetch(), said = await answer.json(), sign = said.props.find(prop => prop.name === 'Open sign').id
    signStatus = () => (signRuns ? { pending: [sign], generating_variants: { [sign]: [0] }, stamps: { [sign]: String(++writes) } } : { pending: [], generating_variants: {}, stamps: {} })
    await one.fulfill({ response: answer, json: { ...said, ...signStatus() } })
  })
  // The job writes to the prop again and again, so the list is read anew each time.
  await page.route(url => url.pathname === '/world/prop-status', one => one.fulfill({ json: signStatus() }))
  page.on('request', (r) => { if (/^\/world\/props\/[^/]+\/validate$/.test(new URL(r.url()).pathname)) checks++ })
  await page.reload()
  await list.filter({ hasText: 'Open sign' }).click()
  await page.locator('.prop-workspace-container .ga-variant-mark', { hasText: 'own version' }).first().waitFor()
  await page.waitForTimeout(1500)
  const opened = [asked.length, checks]
  await page.waitForTimeout(10_000)
  assert.ok(checks - opened[1] >= 2, 'the draft is checked again and again: ' + checks)
  assert.equal(asked.length, opened[0], 'a check is no save')
  signRuns = false
  await page.waitForTimeout(4000)
  assert.equal(asked.length, opened[0] + 1, 'once when the job has ended')
  await page.unroute(url => url.pathname === '/world/props')
  await page.unroute(url => url.pathname === '/world/prop-status')
  step('a prop that is generated is no question')
  await page.goto(base + '/game-admin#/characters')
  await list.filter({ hasText: 'demo-new' }).locator('.ga-variant-mark', { hasText: 'only here' }).waitFor()
  await shot('marks-characters')
  await page.evaluate(() => { sessionStorage.setItem('ga-setup-subtab', 'atmosphere'); localStorage.setItem('ga-setup-subtab', 'atmosphere') })
  await page.goto(base + '/game-admin#/setup')
  const light = page.locator('fieldset.ga-atm-section legend')
  await light.locator('.ga-variant-mark').first().waitFor()
  assert.deepEqual([await light.locator('.ga-variant-mark').allInnerTexts(), (await hidden.innerText()).startsWith('1 hidden here')], [['only here'], true])
  await light.locator('.ga-variant-mark').first().scrollIntoViewIfNeeded()
  await shot('marks-lights')
  step('props, characters and lights')

  const route = url => url.pathname === '/admin/variant/marks'
  await page.route(route, one => one.fulfill({ status: 409, json: { detail: 'not now' } }))
  await page.goto(base + '/game-admin#/world')
  await page.getByText('What is own here could not be asked.').waitFor()
  assert.deepEqual(await marksIn(list, 'Kiosk'), ['only here'])
  await shot('marks-failed')
  await page.goto(base + '/game-admin#/map')
  await mode('Props')
  await tray.locator('.ga-props-palette-card').first().waitFor()
  await tray.getByText('What is own here could not be asked.').first().waitFor()
  assert.equal(await tray.getByText('What is own here could not be asked.').count(), 1, 'said once')
  await shot('marks-map-failed')
  await page.goto(base + '/game-admin#/world')
  await page.getByText('What is own here could not be asked.').waitFor()
  await page.unroute(route)
  await hidden.getByRole('button', { name: 'Try again' }).click()
  await page.getByText('1 hidden here').waitFor()
  await list.filter({ hasText: 'Place' }).click()
  await page.route(url => url.pathname.startsWith('/thumbs/'), one => one.fulfill({ contentType: 'image/svg+xml', body: '<svg xmlns="http://www.w3.org/2000/svg"/>' }))   // the pictures here are words
  await page.getByRole('tab', { name: '2D world' }).click()
  await page.route(url => url.pathname.endsWith('/background/upload'), one => one.fulfill({ status: 422, json: { detail: 'The picture is too large.' } }))
  const quiet = asked.length
  await page.locator('.ga-gallery-generate input[type="file"]').first().setInputFiles({ name: 'big.png', mimeType: 'image/png', buffer: Buffer.from('big') })
  await page.locator('.ga-toast', { hasText: 'The picture is too large.' }).waitFor()
  await page.waitForTimeout(1000)
  assert.equal(asked.length, quiet, 'an upload that failed is no save')
  await shot('upload-failed')
  await page.setViewportSize({ width: 900, height: 900 })
  assert.ok(await list.locator('strong').evaluateAll(all => all.every(one => one.scrollWidth <= one.clientWidth + 1)), 'a name has no room beside its mark')
  await shot('marks-locations-narrow')
  await page.goto(base + '/game-admin#/map')
  await mode('Props')
  await cards.locator('.ga-variant-mark').first().waitFor()
  await shot('marks-map-narrow')
  await page.setViewportSize({ width: 1500, height: 950 })
  await page.locator('header select').selectOption('de')
  await page.goto(base + '/game-admin#/world')
  await list.filter({ hasText: 'Kiosk' }).locator('.ga-variant-mark', { hasText: 'nur hier' }).waitFor()
  await page.getByText('1 hier ausgeblendet').waitFor()
  await shot('marks-german')
  await page.goto(base + '/game-admin#/map')
  await mode('Props')
  await cards.locator('.ga-variant-mark', { hasText: 'eine Variante ist eigen' }).first().waitFor()
  await shot('marks-map-german')
  assert.equal(typeof ids.mill, 'string')
  step('failed once, narrow, and in German')
})

console.log('own media')
await withAdminBrowser({ name: 'variant-media', shots, prepare: followed('furnish', 'marks.run(root, "describe", made[1])\nready = made[1]') }, async ({ page, base, ready: cup, shot, step }) => {
  const main = page.locator('.ga-variant')
  let change = said => said, enabled = false, runs = [], compared = 0, looked = 0
  await page.route(url => url.pathname === '/admin/variant/media', async route => {
    compared++
    const answer = await route.fetch(), said = await answer.json()
    await route.fulfill({ response: answer, json: change({ ...said, media_enabled: enabled }) })
  })
  await page.route(url => url.pathname === '/admin/variant/media/running', route => {
    looked++
    return route.fulfill({ json: { media_enabled: enabled, running: new URL(route.request().url()).searchParams.getAll('job').filter(job => runs.some(one => job.includes(one))) } })
  })
  const sent = []
  let answers = { status: 200, json: {} }, starts = []
  await page.route(url => /\/(generate|generate-image|gallery)$/.test(url.pathname), route => {
    if (route.request().method() === 'GET') return route.continue()
    sent.push([route.request().method(), new URL(route.request().url()).pathname, route.request().postDataJSON()])
    runs = starts
    return route.fulfill(answers)
  })
  const row = (key) => main.locator(`tr[data-media^="${key}"]`)
  const make = (key) => row(key).getByRole('button', { name: /^Make/ })
  const open = async () => {
    await page.goto(base + '/game-admin#/variant')
    await page.reload()
    await main.locator('.ga-subtabs button', { hasText: 'Overrides' }).click()
    await main.getByRole('tab', { name: 'Own media (9)' }).click()
    await row('prop_variant:stool').waitFor()
  }
  await open()
  const jobs = (await main.locator('tr[data-media] td:nth-child(3)').allInnerTexts()).sort()
  assert.deepEqual(jobs, [...Array(7).fill('1 job'), '2 jobs', 'no job, the server builds it'])
  assert.deepEqual((await row('prop_variant:stool').locator('td').first().innerText()).split(/\n+/), ['Stool', 'Variant 1', 'Prop variant'])
  await main.getByText('What takes a job cannot be made now.').waitFor()
  assert.deepEqual([await make('prop_variant:stool').isDisabled(), await make('item:' + cup).isDisabled(), await make('prop_variant:neon').isDisabled()], [true, true, false], 'media are off')
  await page.setViewportSize({ width: 900, height: 900 })
  assert.ok(await main.evaluate(el => el.scrollWidth <= el.clientWidth + 1), 'wider than the page')
  await shot('media-off-narrow')
  await page.setViewportSize({ width: 1500, height: 950 })
  await make('prop_variant:neon').click()
  await row('prop_variant:neon').waitFor({ state: 'detached', timeout: 20_000 })
  assert.deepEqual(sent, [], 'the sign takes no job')
  step('media are off; a sign is built at once all the same')

  enabled = true
  await main.locator('.ga-subtabs button', { hasText: 'Overview' }).click()
  await page.reload()
  await main.locator('.ga-subtabs button', { hasText: 'Overrides' }).click()
  await main.getByRole('tab', { name: 'Own media (8)' }).click()
  const model = row('place:P:3D model')
  assert.deepEqual([await model.locator('td').nth(2).innerText(), await model.getByRole('button').count()], ['1 job', 0])
  await model.getByText('First the picture from the front.').waitFor()
  await shot('media-list')

  let there = true
  change = said => ({ ...said, rows: said.rows.filter(one => there || one.id.split('/')[0] !== 'stool') })
  starts = ['stool']
  const before = [compared, looked]
  await make('prop_variant:stool').click()
  await row('prop_variant:stool').getByText('Is being made…').waitFor()
  assert.equal(sent.length, 1)
  assert.deepEqual([sent[0].slice(0, 2), Object.keys(sent[0][2])], [['POST', '/world/props/stool/variants/0/generate'], ['variant_uid']])
  await shot('media-running')
  await page.waitForTimeout(11_000)
  assert.ok(looked - before[1] >= 2, 'what runs is asked: ' + looked)
  assert.equal(compared, before[0], 'and nothing compared meanwhile')
  runs = starts = []
  there = false
  await row('prop_variant:stool').waitFor({ state: 'detached', timeout: 15_000 })
  await page.waitForTimeout(6000)
  assert.equal(compared, before[0] + 1, 'one comparison at its end')
  step('one request for one medium; the row goes when it fits')

  await make('item:' + cup).click()
  await row('item:' + cup).getByText('It has ended, and the medium still does not fit.').waitFor({ timeout: 20_000 })
  assert.equal(await make('item:' + cup).isEnabled(), true)
  answers = { status: 409, json: { detail: 'This is being made already.' } }
  await make('item:' + cup).click()
  await row('item:' + cup).getByRole('alert').getByText('This is being made already.').waitFor()
  await shot('media-ended')
  step('what comes to nothing is said, and so is a refusal')

  const count = sent.length
  await main.locator('tr[data-media^="room:"] button:enabled').first().waitFor()      // the refusal asked for the list again
  enabled = false
  await make('room:').first().click()
  await main.getByText('What takes a job cannot be made now.').waitFor()
  assert.equal(await make('room:').first().isDisabled(), true)
  assert.equal(sent.length, count, 'switched off meanwhile')
  await page.locator('header select').selectOption('de')
  await main.getByText('Eigenes Medium fehlt').first().waitFor()
  await row('place:P:3D model').getByText('Zuerst das Bild von vorn.').waitFor()
  await shot('media-german')
  change = said => ({ ...said, rows: [] })
  await page.locator('header select').selectOption('en')
  await main.getByText('Not checked: the pictures of characters who wear a changed item.').waitFor()
  await shot('media-none')
  step('switched off meanwhile, in German, and with nothing left')
})

console.log('discard again')
await withAdminBrowser({ name: 'variant-discard', shots, prepare: worlds + `
import smoke_world_dev_variant as first
here = "scripts/smoke_world_dev_variant_sync.py"
main = root.parent / "main"
main.mkdir()
worlds.run(main, "town", script=first.__file__)
go = lambda where, role, *args: worlds.run(where, role, *args, script=here, noisy=True)
go(main, "more_base"); go(main, "names")
said = {"base": str(main), "base_id": json.loads((main / "build_export/world.json").read_text())["id"], "name": "Winter", "created_at": "2026-01-01T00:00:00+00:00"}
(root / "variant.json").write_text(json.dumps(said))
go(root, "fill"); go(root, "play"); go(root, "in_a_mood"); go(main, "later_base")
turns = [[["update_location", {"id": "R", "patch": {"name": "Crest"}}]], [["reset_to_base", {"kind": "place", "id": "R"}], ["sync_variant", {}]]]
done = go(root, "dev", json.dumps({"turns": turns, "end": "discard", "busy": 1}))
assert (done["status"], done["again"]) == ("rollback_incomplete", True), done
ready = done["run"]
` }, async ({ page, base, ready: run, shot, step }) => {
  await page.goto(base + '/game-admin#/world-dev')
  await page.getByText('a task').first().click()
  const button = page.getByRole('button', { name: 'Discard again' })
  await button.waitFor()
  await button.scrollIntoViewIfNeeded()
  await shot('discard-again')
  await button.click()
  const dialog = page.getByRole('dialog')
  await dialog.waitFor()
  await shot('discard-again-asks')
  await dialog.getByText('the sync with export 4 of the base is taken back').waitFor({ timeout: 5000 })
  await dialog.getByRole('button', { name: /Discard/ }).click()
  await button.waitFor({ state: 'detached', timeout: 60_000 })
  const after = await (await page.request.get(base + '/world-dev/free/' + run)).json()
  assert.deepEqual([after.run.status, after.discard_again ?? false], ['rolled_back', false])
  await shot('discard-again-done')
  step('a real run: the dialog names the sync, and the second discard takes it back')
})

console.log('PASS smoke_variant_browser')
