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
 *            5. No list is wider than the page, also at 900 px.
 */
import assert from 'node:assert/strict'
import { withAdminBrowser } from './admin_browser.mjs'

const shots = process.argv[2]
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
ready = more.run(main, "held")
` }, async ({ page, base, ready: newest, openSetup, shot, step }) => {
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
  await page.getByRole('tab', { name: 'Rules', exact: true }).click()
  await page.getByRole('button', { name: 'Stay' }).click()
  await press('Preview')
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
  await page.setViewportSize({ width: 900, height: 900 })
  await fits('narrow')
  await shot('variant-undone-narrow')
  step('undone')
  await page.setViewportSize({ width: 1500, height: 950 })
  await page.locator('header select').selectOption('de')
  await main.getByText('In beiden Welten geändert.').waitFor()
  await sub('Übersicht').click()
  await shot('variant-german')
  assert.ok(page.url().startsWith(base))
  step('in German')
})
console.log('PASS smoke_variant_browser')
