#!/usr/bin/env node
/** Setup -> Atmosphere -> Backdrop in a real browser: compass, sections and what the server then sends.
 *
 * Usage:  node scripts/smoke_backdrop_admin_browser.mjs [screenshot dir]   (from the repo root, after npm run build)
 *         PYTHON, PLAYWRIGHT, CHROME_BIN: see admin_browser.mjs, which brings the temp world and the server.
 *
 * Expected, by hand (degrees: 0 = south, 90 = east, 180 = north, 270 = west; 45° a direction; see
 * smoke_backdrop_admin_math.mjs [3]):
 *   1. Gameplay shows neither the switch nor "[object Object]". A fresh world: eight empty segments, no card; Save
 *      rests. The switch on makes one mountain section on all eight; payload `backdrop` with [0, 360]; "Add section"
 *      is off with a reason. Discard changes takes both back.
 *   2. S, SE, SW, E, W freed by click: NW, N, NE stay, payload [112.5, 247.5]. The new section gets E, the first free one
 *      clockwise. As a skyline (keyboard: Enter and Space) with SE, S, SW and without E: `backdrops`, first the
 *      skyline [292.5, 427.5] with its dials, then the mountains; no `backdrop`. A reload shows the same.
 *   3. Section 2 selected takes N from section 1 and gives it back. The last direction of a section stays, by a click of its
 *      own section and of another, with the reason below the compass; Discard changes takes the reason away with the state it speaks of.
 *   4. Mountains show height and seed only; back to the skyline its values are all there. Flying cars 0 hide their density.
 *      Palette: one colour more, one less, the last one stays.
 *   5. Nothing left to save: a section added and deleted; a direction freed and given back; a height changed and back.
 *      Discard changes brings a deleted section back.
 *   6. Height 301 in section 2, saved from Gameplay: refused, Atmosphere -> Backdrop opens, the reason stands at section 2
 *      and not at 1, an edit clears it. A lowest tower 9 m below the highest is said before the save and refused by it.
 *   7. Another save in between: "Settings changed elsewhere", nothing overwritten.
 *   8. Off keeps both sections, the payload has neither key. Deleting asks first; without the last section the switch is
 *      off, the save asks nothing and config.json holds neither key.
 */
import assert from 'node:assert/strict'
import { withAdminBrowser } from './admin_browser.mjs'

const shots = process.argv[2]
await withAdminBrowser({ name: 'backdrop', shots }, async ({ page, base, get, put, file, openSetup, save, tab, unsaved, shot, step }) => {
  const stored = async () => {
    const { backdrop_enabled: on, backdrop_sections: sections } = (await get()).values.game ?? {}
    return { on, sections }
  }
  const drawn = async () => {
    const answer = await page.request.get(base + '/play/worldmap')
    assert.equal(answer.status(), 200)
    const { backdrop, backdrops } = await answer.json()
    return { ...(backdrop && { backdrop }), ...(backdrops && { backdrops }) }
  }
  const open = async () => {
    await openSetup({ 'ga-setup-subtab': 'atmosphere', 'ga-atmosphere-subtab': 'backdrop' })
    await page.locator('.ga-bd-compass').waitFor()
  }
  const setupTab = name => page.locator('.ga-setup > .ga-subtabs button', { hasText: name })
  const segment = word => page.locator(`.ga-bd-compass [data-direction="${word}"]`)
  const click = async (...words) => { for (const word of words) await segment(word).click() }
  /** Who holds N, NE, E … NW: the section numbers, "-" for nobody. */
  const ring = async () => {
    const out = []
    for (const word of ['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW']) out.push(await segment(word).getAttribute('data-owner') ?? '-')
    return out.join('')
  }
  const cards = page.locator('.ga-bd-section')
  const field = (card, label) => cards.nth(card).locator('.ga-atm-field').filter({ has: page.locator('span', { hasText: label }) }).first()
  const labels = card => cards.nth(card).locator('.ga-atm-grid > .ga-atm-field > span').allTextContents()
  const title = card => cards.nth(card).locator('strong').textContent()
  const select = card => cards.nth(card).locator('strong').click()
  const number = (card, label) => field(card, label).locator('input')
  const enable = page.getByLabel('Draw the far backdrop')
  const add = page.getByRole('button', { name: '+ Add section' })
  const note = page.locator('.ga-bd-side [role="status"]')
  const dialog = page.getByRole('dialog')
  const remove = async card => {
    await cards.nth(card).getByRole('button', { name: 'Delete', exact: true }).click()
    await dialog.getByRole('button', { name: 'Delete' }).click()
  }

  // 1
  await openSetup({ 'ga-setup-subtab': 'gameplay' })
  await page.getByText('Travel speed (m/s)').waitFor()
  assert.doesNotMatch(await page.locator('.ga-setup-content').innerText(), /backdrop|object Object/i)
  await open()
  assert.equal(await tab(2).textContent(), 'Backdrop')
  assert.equal(await tab(2).getAttribute('aria-selected'), 'true')
  assert.deepEqual([await ring(), await cards.count(), await enable.isChecked(), await unsaved()], ['--------', 0, false, 0])
  assert.equal(await segment('NE').getAttribute('aria-label'), 'North-east: empty')
  await shot('01-empty')
  const fresh = file()
  assert.equal(await page.getByRole('button', { name: 'Save', exact: true }).first().isDisabled(), true, 'nothing to save')
  assert.equal(file(), fresh, 'an untouched page writes nothing')
  await click('N')
  assert.equal(await note.textContent(), 'Add a section first.')
  await enable.check()
  assert.deepEqual([await ring(), await cards.count(), await title(0), await unsaved()], ['11111111', 1, 'Mountains – all around', 1])
  assert.equal(await add.isDisabled(), true)
  assert.equal(await page.getByText('No direction is free: take one away from a section first.').count(), 1)
  await page.getByRole('button', { name: 'Discard changes' }).click()
  await dialog.getByRole('button', { name: 'Discard' }).click()
  assert.deepEqual([await cards.count(), await enable.isChecked(), await unsaved()], [0, false, 0])
  await enable.check()
  assert.equal(await save(), 200)
  assert.deepEqual(await stored(), { on: true, sections: [{ style: 'mountains', arcs: ['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW'] }] })
  assert.deepEqual(await drawn(), { backdrop: { height_m: 120, seed: 1, arcs: [[0, 360]] } })
  await shot('02-all-around')
  step('1 fresh world, the switch')

  // 2
  await click('S', 'SE', 'SW', 'E', 'W')
  assert.deepEqual([await ring(), await title(0)], ['11-----1', 'Mountains – NW, N, NE'])
  await number(0, 'Height (m)').fill('200')
  assert.equal(await save(), 200)
  assert.deepEqual(await drawn(), { backdrop: { height_m: 200, seed: 1, arcs: [[112.5, 247.5]] } })
  await add.click()
  assert.deepEqual([await ring(), await title(1)], ['112----1', 'Mountains – E'])
  await field(1, 'Style').locator('select').selectOption('skyline')
  for (const [word, key] of [['SE', 'Enter'], ['S', ' '], ['SW', 'Enter'], ['E', ' ']]) {
    await segment(word).focus()
    await page.keyboard.press(key)
  }
  assert.deepEqual([await ring(), await title(1)], ['11-222-1', 'City skyline – SE, S, SW'])
  assert.deepEqual([await segment('S').getAttribute('aria-label'), await segment('S').getAttribute('aria-pressed'), await segment('N').getAttribute('aria-pressed')],
    ['South: section 2, City skyline', 'true', 'false'])
  const fills = await page.evaluate(() => ['N', 'NE', 'S', 'E'].map(word => getComputedStyle(document.querySelector(`[data-direction="${word}"] path`)).fill))
  assert.ok(fills[0] === fills[1] && new Set(fills).size === 3, fills.join())
  for (const [label, value] of [['Highest tower (m)', '150'], ['Lowest tower (m)', '40'], ['Density', '0.5'], ['Seed', '7'], ['Flying cars', '3']]) await number(1, label).fill(value)
  await number(1, 'Density of the flying cars').fill('0.8')
  await field(1, 'Colours of the signs').getByLabel('Colour 1', { exact: true }).fill('#112233')
  assert.equal(await save(), 200)
  const skyline = { height_m: 150, seed: 7, arcs: [[292.5, 427.5]], style: 'skyline', tower_min_m: 40, density: 0.5,
    palette: ['#112233', '#00e5ff', '#ffb000', '#7cff4f'], air_traffic: { lanes: 3, density: 0.8 } }
  assert.deepEqual(await drawn(), { backdrops: [skyline, { height_m: 200, seed: 1, arcs: [[112.5, 247.5]] }] })
  await open()
  assert.deepEqual([await ring(), await title(0), await title(1), await unsaved()],
    ['11-222-1', 'Mountains – NW, N, NE', 'City skyline – SE, S, SW', 0])
  assert.equal(await number(1, 'Highest tower (m)').inputValue(), '150')
  await shot('03-two-sections')
  step('2 two sections, by mouse and keyboard, and their payload')

  // 3
  await select(1)
  await click('N')
  assert.equal(await ring(), '21-222-1')
  await click('NE')
  assert.equal(await note.textContent(), '')
  await click('NW')
  assert.equal(await ring(), '22-222-1')
  assert.match(await note.textContent(), /last direction of section 1/)
  await shot('04-last-direction')
  await select(0)
  await click('NW')
  assert.equal(await ring(), '22-222-1')
  await click('N', 'NE')
  assert.deepEqual([await ring(), await note.textContent(), await unsaved()], ['11-222-1', '', 0])
  await select(1)
  await click('N', 'NE', 'NW')
  assert.match(await note.textContent(), /last direction of section 1/)
  await page.getByRole('button', { name: 'Discard changes' }).click()
  await dialog.getByRole('button', { name: 'Discard' }).click()
  assert.deepEqual([await ring(), await note.textContent()], ['11-222-1', ''])
  step('3 a direction changes hands, the last one stays')

  // 4
  await field(1, 'Style').locator('select').selectOption('mountains')
  assert.deepEqual(await labels(1), ['Style', 'Height (m)', 'Seed'])
  assert.deepEqual([await number(1, 'Height (m)').inputValue(), await number(1, 'Seed').inputValue()], ['150', '7'])
  await field(1, 'Style').locator('select').selectOption('skyline')
  assert.deepEqual([await number(1, 'Lowest tower (m)').inputValue(), await unsaved()], ['40', 0])
  await number(1, 'Flying cars').fill('0')
  assert.deepEqual(await labels(1), ['Style', 'Highest tower (m)', 'Lowest tower (m)', 'Density', 'Seed', 'Flying cars (lanes)', 'Colours of the signs'])
  const colours = field(1, 'Colours of the signs')
  await colours.getByRole('button', { name: 'Add a colour' }).click()
  assert.equal(await colours.locator('input').count(), 5)
  for (let i = 0; i < 4; i++) await colours.getByRole('button', { name: 'Remove: Colour 1' }).click()
  assert.deepEqual([await colours.locator('input').count(), await colours.getByRole('button', { name: /Remove/ }).count()], [1, 0])
  const widest = await cards.nth(1).locator('.ga-atm-grid .ga-input').evaluateAll(all => Math.max(...all.map(el => el.getBoundingClientRect().width)))
  assert.ok(widest < 330, `short fields: ${widest}`)
  await page.getByRole('button', { name: 'Discard changes' }).click()
  await dialog.getByRole('button', { name: 'Discard' }).click()
  assert.deepEqual([await colours.locator('input').count(), await unsaved()], [4, 0])
  step('4 the dials of a style')

  // 5
  await add.click()
  assert.deepEqual([await cards.count(), await unsaved()], [3, 1])
  await remove(2)
  assert.deepEqual([await cards.count(), await unsaved()], [2, 0])
  await select(1)
  await click('S')
  assert.equal(await unsaved(), 1)
  await click('S')
  assert.equal(await unsaved(), 0)
  await number(0, 'Seed').fill('5')
  assert.equal(await unsaved(), 1)
  await number(0, 'Seed').fill('1')
  assert.equal(await unsaved(), 0)
  await remove(0)
  assert.deepEqual([await cards.count(), await ring()], [1, '---111--'])
  await page.getByRole('button', { name: 'Discard changes' }).click()
  await dialog.getByRole('button', { name: 'Discard' }).click()
  assert.deepEqual([await cards.count(), await ring(), await unsaved()], [2, '11-222-1', 0])
  step('5 the way back leaves nothing to save')

  // 6
  await number(1, 'Highest tower (m)').fill('301')
  await tab(0).click()
  await setupTab('Gameplay').click()
  assert.equal(await save(), 400)
  await cards.nth(1).locator('.ga-atm-refused').waitFor()
  assert.equal(await tab(2).getAttribute('aria-selected'), 'true')
  assert.match(await cards.nth(1).locator('.ga-atm-refused').textContent(), /^Not saved: 'height_m' must be a number 20…300/)
  assert.equal(await cards.nth(0).locator('.ga-atm-refused').count(), 0)
  assert.equal(await cards.nth(1).evaluate(el => el.classList.contains('is-selected')), true)
  await page.waitForTimeout(300)
  await shot('05-refused')
  await number(1, 'Highest tower (m)').fill('49')
  assert.equal(await cards.nth(1).locator('.ga-atm-refused').count(), 0)
  await cards.nth(1).getByText('The lowest tower must stay at least 10 m below the highest.').waitFor()
  assert.equal(await save(), 400)
  assert.match(await cards.nth(1).locator('.ga-atm-refused').textContent(), /'tower_min_m' \(40\)/)
  await number(1, 'Highest tower (m)').fill('150')
  assert.equal(await unsaved(), 0)
  step('6 refused at its section')

  // 7
  assert.equal((await put(values => { values.game.backdrop_sections[0].seed = 77 })).status(), 200)
  await number(0, 'Seed').fill('5')
  assert.equal(await save(), 409)
  await page.getByText('Settings changed elsewhere').waitFor()
  assert.equal((await stored()).sections[0].seed, 77)
  await dialog.getByRole('button', { name: 'Reload' }).click()
  await page.waitForFunction(() => [...document.querySelectorAll('.ga-bd-section input')].some(i => i.value === '77'))
  assert.equal(await unsaved(), 0)
  step('7 a stale save')

  // 8
  await enable.uncheck()
  assert.equal(await page.getByText('Switched off: the sections are kept, but not drawn.').count(), 1)
  assert.equal(await save(), 200)
  assert.deepEqual([await drawn(), (await stored()).sections.length], [{}, 2])
  await enable.check()
  assert.equal(await cards.count(), 2)
  assert.equal(await save(), 200)
  assert.equal((await drawn()).backdrops.length, 2)
  await cards.nth(0).getByRole('button', { name: 'Delete', exact: true }).click()
  await page.getByText('“Mountains – NW, N, NE” and its values go; its directions are empty then. It is final with Save.').waitFor()
  await shot('06-delete')
  await dialog.getByRole('button', { name: 'Cancel' }).click()
  assert.equal(await cards.count(), 2)
  await remove(0)
  assert.equal(await enable.isChecked(), true)
  await remove(0)
  assert.deepEqual([await cards.count(), await enable.isChecked(), await unsaved()], [0, false, 1])
  assert.equal(await save(), 200)
  assert.deepEqual(Object.keys(JSON.parse(file()).game ?? {}).filter(key => key.startsWith('backdrop')), [])
  assert.deepEqual([await drawn(), await unsaved()], [{}, 0])
  step('8 off keeps the sections, without the last one it is off')

  // the narrow and the German page, to be looked at
  if (shots) {
    assert.equal((await put(values => {
      values.game = { ...values.game, backdrop_enabled: true, backdrop_sections: [
        { arcs: ['NW', 'N', 'NE'], height_m: 200 }, { style: 'skyline', arcs: ['SE', 'S', 'SW'], air_traffic: 2 }, { arcs: ['E'], seed: 4 }] }
    })).status(), 200)
    await page.setViewportSize({ width: 800, height: 1000 })
    await open()
    await shot('07-narrow')
    await page.setViewportSize({ width: 1500, height: 950 })
    await open()
    await page.locator('select').filter({ has: page.locator('option[value="de"]') }).first().selectOption('de')
    await page.getByText('Fernkulisse zeichnen').waitFor()
    assert.equal(await cards.nth(1).locator('strong').textContent(), 'Skyline – SO, S, SW')
    assert.equal(await segment('E').getAttribute('aria-label'), 'Ost: Abschnitt 3, Berge')
    await shot('de-backdrop')
    await segment('E').click()
    await cards.nth(2).locator('strong').click()
    await segment('E').click()
    await shot('de-last-direction')
  }
})
console.log('backdrop admin browser: OK')
