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
 *   6. The server pages without a mouse: a filter chip, a row of the backend list, a capability switch, a table heading and
 *      the head and the id of a trace do on Enter or Space what a click does, and the focus stays on them although all
 *      but the heading and the trace head are drawn anew.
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

  /** Presses a key on an element; the focus must be on its (new) self afterwards. */
  const press = async (selector, key, name) => {
    await page.locator(selector).first().focus()
    await page.evaluate(() => { window.before = document.activeElement })
    await page.keyboard.press(key)
    await page.waitForTimeout(400)
    const [same, drawnAnew] = await page.evaluate(selector => [document.activeElement === document.querySelector(selector), !window.before.isConnected], selector)
    assert.ok(same, name + ': the focus is lost')
    return drawnAnew
  }
  await page.goto(base + '/admin/settings#llm_routing::tasks')
  await page.locator('.rt-chip').first().waitFor({ timeout: 8000 }).catch(async () => { await page.locator('#nav-links a[data-section^="llm_routing"]').first().click() })
  const chip = '.rt-chip[onclick*="\'cat\', \'"]:nth-of-type(2)'
  await page.locator(chip).waitFor()
  assert.ok(await press(chip, 'Enter', 'category chip'))
  assert.match(await page.locator(chip).getAttribute('class'), /\bon\b/)
  await page.locator('#nav-links a[data-section="image_generation::backends"], #nav-links a[data-section*="backends"]').first().click()
  for (let i = 0; i < 2; i++) { await page.locator('.md-list button', { hasText: '+ Add' }).click(); await page.waitForTimeout(300) }
  const other = '.md-row:nth-child(1)'
  assert.doesNotMatch(await page.locator(other).getAttribute('class'), /active/)
  assert.ok(await press(other, 'Enter', 'list row'))
  assert.match(await page.locator(other).getAttribute('class'), /active/)

  page.on('dialog', dialog => dialog.accept())   // the two new entries are not saved
  await page.goto(base + '/admin/models')
  const cap = '.cap-toggle'
  await page.locator(cap).first().waitFor()
  const was = await page.locator(cap).first().innerText()
  assert.ok(await press(cap, ' ', 'capability switch'))
  assert.notEqual(await page.locator(cap).first().innerText(), was)

  await page.goto(base + '/dashboard')
  await page.waitForTimeout(600)
  assert.equal(await press('#modelStatsTable th[data-mcol="count"]', 'Enter', 'table heading'), false)

  const call = n => ({ starttime: '2026-12-01T10:00:0' + n, task: 'intent', service: 'Kira', trace_id: 'trace-1', trace_kind: 'chat', duration_s: 1, prompt: {}, tokens: {} })
  await page.route('**/logs/llm/data?*', route => route.fulfill({ json: { entries: [call(2), call(1)], total: 2, tasks: [], models: [], trace_totals: { 'trace-1': 2 } } }))
  await page.goto(base + '/logs/llm')
  await page.locator('.trace-header').waitFor()
  assert.equal(await press('.trace-header', 'Enter', 'trace head'), false)
  assert.equal(await page.locator('.trace-body.open').count(), 0)
  assert.ok(await press('.badge-trace-id', 'Enter', 'trace id'))
  assert.equal(await page.locator('#searchInput').inputValue(), 'trace-1')
  await shot('trace')
  step('6 the server pages by key, the focus stays')
})
console.log('PASS smoke_admin_flows_browser')
