#!/usr/bin/env node
/** Game-Admin as a user walks through it, in a real browser against a real server (temp world, no LLM, no GPU).
 *
 * Usage:  node scripts/smoke_admin_flows_browser.mjs [screenshot dir]   (after npm run build; environment: see admin_browser.mjs)
 *
 * Expected, by hand. The world starts with three places: "Tavern" and two called "Mill".
 *   1. Every tab opens without an error in the page.
 *   2. Locations lists 3 rows; the two mills show their ids.
 *   3. "Tavern" once more: refused inside the dialog, still 3 places.
 *   4. A typed description, then another tab: the shell asks; staying keeps the text. After Save nothing is asked.
 *   5. Deleting one mill asks, and leaves 2 places, one of them a mill.
 */
import assert from 'node:assert/strict'
import { withAdminBrowser } from './admin_browser.mjs'

const prepare = `
from app.models import world as w
ready = [w.add_location(n, "", rooms=[], create_new=True)["id"] for n in ("Tavern", "Mill", "Mill")]
`

await withAdminBrowser({ name: 'admin-flows', shots: process.argv[2], prepare }, async ({ page, base, ready, shot, step }) => {
  const places = async () => { const r = await (await page.request.get(base + '/world/locations')).json(); return r.locations ?? r }
  await page.goto(base + '/game-admin')
  const tabs = page.locator('.ga-tabs button, [role="tablist"].ga-tabs [role="tab"]')
  await tabs.first().waitFor()
  const n = await tabs.count()
  assert.ok(n >= 21, 'tabs: ' + n)
  for (let i = 0; i < n; i++) { await tabs.nth(i).click(); await page.waitForTimeout(400) }
  step('1 ' + n + ' tabs open')
  const open = async name => { await tabs.filter({ hasText: new RegExp('^' + name + '$') }).first().click() }

  await open('Locations')
  await page.getByText('Tavern', { exact: false }).first().waitFor()
  await shot('places')
  const body = await page.locator('body').innerText()
  assert.ok(ready.slice(1).every(id => body.includes(id)), 'both mills show their ids')
  assert.equal((await places()).length, 3)
  step('2 three places, the mills told apart')

  await page.getByRole('button', { name: '+ New' }).first().click()
  const box = page.locator('[role=dialog], .ga-modal').last()
  await box.getByRole('textbox').first().fill('tavern')
  await box.locator('.ga-btn-primary').click()
  await box.getByText(/already/i).waitFor()
  await shot('taken')
  assert.equal((await places()).length, 3)
  await box.getByRole('button', { name: 'Cancel' }).click()
  step('3 a taken name is refused in the dialog')

  await page.getByText('Tavern', { exact: true }).first().click()
  const area = page.locator('.ga-detail textarea, textarea').first()
  await area.fill('A warm room')
  await open('Items')
  const ask = page.getByText(/unsaved/i).last()
  await ask.waitFor()
  await shot('leave')
  await page.getByRole('button', { name: 'Stay' }).click()
  assert.equal(await area.inputValue(), 'A warm room')
  await page.getByRole('button', { name: 'Save', exact: true }).first().click()
  await page.waitForTimeout(800)
  await open('Items')
  await page.waitForTimeout(400)
  assert.equal(await area.count() ? await area.inputValue() === 'A warm room' : false, false, 'Items is open')
  const tavern = (await places()).find(p => p.id === ready[0])
  assert.equal(tavern.description, 'A warm room')
  step('4 leaving asks, staying keeps, Save stores')

  await open('Locations')
  await page.getByText(ready[1]).first().click()
  await page.getByRole('button', { name: 'Delete', exact: true }).first().click()
  await shot('delete')
  await page.getByRole('button', { name: /Delete|Remove/ }).last().click()
  await page.waitForTimeout(800)
  assert.deepEqual((await places()).map(p => p.id).sort(), [ready[0], ready[2]].sort())
  step('5 one mill goes, the other stays')
})
console.log('PASS smoke_admin_flows_browser')
