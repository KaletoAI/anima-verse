/** The controls every Game-Admin tab shares: resting buttons, messages, number fields, sub-tabs.
 *
 *   node scripts/smoke_admin_controls.mjs
 *
 * Expected, derived by hand from the rules (Task 4.1 of the review of 2026-12-25):
 *   button   the style sheet of the Game-Admin has ONE rule for `.ga-btn:disabled`, and no `.ga-btn…:hover` that also
 *            meets a resting button. The state at d2ceaea6e has three rules, each for one part of a tab, and three
 *            hovers (plain, primary, danger).
 *   message  at most 4 are shown. Errors E1..E6 -> list of 6, shown E3 E4 E5 E6, 2 more. The same error three times ->
 *            one entry that counts 3. The same words as an error and as a note are two entries (they look different).
 *            A repeated message is the newest again: E1 E2 E1 -> E2 E1(2). A note goes after 3000 ms, an error never.
 *   number   a number field is 7em wide unless its place says otherwise, also inside a <Field>, whose rule for the other
 *            controls is 100 %.
 *   subtabs  `ga-subtabs` is written by the one component SubTabs and by nobody else; at d2ceaea6e 14 files
 *            write it: 13 of the Game-Admin and the avatar's own panel of the HUD.
 *   dialog   every question of a server page is AdminCore's: Enter meets Cancel (it holds the focus), Escape and the
 *            backdrop answer no, and the page's focus comes back. A line of text holds the focus itself, Enter takes it.
 *            settings.js builds no dialog; at 47d5e9c19 it had an overlay of its own that focused the red button.
 * What it looks like: case "controls" of scripts/smoke_admin_saving_browser.mjs.
 */
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { readFileSync, readdirSync } from 'node:fs'
import { createRequire } from 'node:module'
import { join, relative } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = fileURLToPath(new URL('../', import.meta.url)), OLD = 'd2ceaea6e'
const read = path => readFileSync(join(root, path), 'utf8')
const old = path => execFileSync('git', ['show', `${OLD}:${path}`], { cwd: root, encoding: 'utf8', maxBuffer: 1 << 26 })
const SHEET = 'frontend/src/styles/game-admin.css'

/** [selector, body] of every rule, comments removed. */
const rules = css => [...css.replace(/\/\*[\s\S]*?\*\//g, '').matchAll(/([^{}]+)\{([^{}]*)\}/g)].map(m => [m[1].trim(), m[2].trim()])

function buttons(css) {
  const all = rules(css).map(([selector]) => selector)
  return {
    resting: all.filter(s => /\.ga-btn[\w-]*:disabled/.test(s.replace(/:not\([^)]*\)/g, ''))).length,
    hovers: all.filter(s => /\.ga-btn[\w-]*:hover(?!:not\(:disabled)/.test(s)).length,
  }
}
assert.deepEqual(buttons(read(SHEET)), { resting: 1, hovers: 0 })
assert.deepEqual(buttons(old(SHEET)), { resting: 3, hovers: 3 })
console.log('  ok button')

const ts = createRequire(join(root, 'package.json'))('typescript')
const { addToast, visibleToasts, NOTE_MS } = await import('data:text/javascript,' + encodeURIComponent(ts.transpileModule(
  read('packages/player-ui/src/toastStack.ts'), { compilerOptions: { target: 'ES2022', module: 'ES2022' } }).outputText))
let id = 0
const say = (...said) => said.reduce((list, [msg, kind = 'error']) => addToast(list, msg, kind, ++id), [])
const words = list => list.map(entry => entry.msg + (entry.count > 1 ? '*' + entry.count : ''))
const six = visibleToasts(say(['E1'], ['E2'], ['E3'], ['E4'], ['E5'], ['E6']))
assert.deepEqual([words(six.shown), six.waiting], [['E3', 'E4', 'E5', 'E6'], 2])
assert.deepEqual(words(say(['E1'], ['E1'], ['E1'])), ['E1*3'])
assert.deepEqual(words(say(['same'], ['same', 'info'])), ['same', 'same'])
assert.deepEqual(words(say(['E1'], ['E2'], ['E1'])), ['E2', 'E1*2'])
assert.equal(visibleToasts([]).waiting, 0)

// The server pages' twin, on a document that only holds what it is given. Its timers are kept, not run.
const node = () => ({ style: {}, attributes: {}, children: [], on: {}, textContent: '',
  setAttribute(k, v) { this.attributes[k] = v }, appendChild(c) { this.children.push(c) },
  replaceChildren(...c) { this.children = c }, addEventListener(k, run) { this.on[k] = run } })
const body = node(), timers = []
const document = { body, createElement: node, getElementById: wanted => body.children.find(c => c.id === wanted) }
const window = {}
new Function('window', 'document', 'setTimeout', read('static/admin/admin-core.js'))(window, document, (run, ms) => timers.push([run, ms]))
const shown = () => body.children[0].children.map(box => box.children[0].textContent)
for (const text of ['E1', 'E2', 'E3', 'E4', 'E5', 'E6', 'E6']) window.AdminCore.toast(text, 'error')
assert.deepEqual(shown(), ['2 more', 'E3', 'E4', 'E5', 'E6 ×2'])
assert.equal(timers.length, 0, 'an error goes by itself')
window.AdminCore.toast('Saved', 'success')
assert.deepEqual(shown(), ['3 more', 'E4', 'E5', 'E6 ×2', 'Saved'])
assert.deepEqual([NOTE_MS, timers.map(([, ms]) => ms)], [3000, [3000]])
timers[0][0]()
body.children[0].children.at(-1).children[1].on.click() // × on E6
assert.deepEqual(shown(), ['1 more', 'E2', 'E3', 'E4', 'E5'])
body.children[0].children[0].children[1].on.click() // Close all
assert.deepEqual(shown(), [])
console.log('  ok message')

// The questions, on a document that knows its focus.
async function asked(name, args, act) {
  const held = { focus: () => { page.activeElement = held } }, keys = {}
  const element = tag => ({ ...node(), tag, className: '', focus() { page.activeElement = this }, select() {}, remove() { page.body.children = [] } })
  const page = { body: element('body'), activeElement: held, createElement: element,
    addEventListener(k, run) { keys[k] = run }, removeEventListener(k) { delete keys[k] } }
  const own = {}
  new Function('window', 'document', 'setTimeout', read('static/admin/admin-core.js'))(own, page, run => run())
  const answer = own.AdminCore[name](...args)
  const backdrop = page.body.children[0], first = page.activeElement
  act({ backdrop, first, escape: () => keys.keydown({ key: 'Escape', preventDefault() {} }) })
  return { first: first.textContent || first.tag, answer: await answer, back: page.activeElement === held, open: page.body.children.length }
}
const row = backdrop => backdrop.children[0].children.at(-1).children
for (const [name, args, yes] of [['askConfirm', ['Remove this item?', 'Remove'], 'Remove'], ['askDiscard', [], 'Discard']]) {
  const no = { first: 'Cancel', answer: false, back: true, open: 0 }
  assert.deepEqual(await asked(name, args, ({ first }) => first.on.click()), no, name)
  assert.deepEqual(await asked(name, args, ({ escape }) => escape()), no, name)
  assert.deepEqual(await asked(name, args, ({ backdrop }) => backdrop.on.mousedown({ target: backdrop })), no, name)
  assert.deepEqual(await asked(name, args, ({ backdrop }) => {
    assert.deepEqual([...row(backdrop)].map(b => [b.textContent, b.className]), [['Cancel', 'btn'], [yes, 'btn btn-danger']])
    row(backdrop)[1].on.click()
  }), { ...no, answer: true }, name)
}
assert.deepEqual(await asked('askText', ['New entry key:', 'abc'], ({ first }) => first.on.keydown({ key: 'Enter', preventDefault() {} })),
  { first: 'input', answer: 'abc', back: true, open: 0 })
assert.equal((await asked('askText', ['New entry key:', 'abc'], ({ escape }) => escape())).answer, null)
const ownDialog = text => /aria-modal|position:fixed;inset:0/.test(text)
assert.deepEqual(readdirSync(join(root, 'static/admin')).filter(name => name.endsWith('.js') && ownDialog(read('static/admin/' + name))), ['admin-core.js'])
assert.ok(ownDialog(execFileSync('git', ['show', '47d5e9c19:static/admin/settings.js'], { cwd: root, encoding: 'utf8' })))
console.log('  ok dialog')

const rule = (css, selector) => rules(css).find(([s]) => s.split(',').some(part => part.trim() === selector))?.[1] ?? ''
const form = read('packages/player-ui/src/character/character.css'), sheet = read(SHEET)
assert.match(rule(sheet, '.ga-input:where([type="number"])'), /width: 7em/)
assert.match(rule(form, '.ga-field-control > .ga-input:where([type="number"])'), /width: 7em/)
assert.match(rule(form, '.ga-field-control > .ga-input'), /width: 100%/)
assert.ok(sheet.indexOf('.ga-input:where([type="number"])') > sheet.indexOf('\n.ga-input {'), 'the same weight: the later one counts')
console.log('  ok number')

const writers = list => list.filter(([, text]) => /ga-subtabs/.test(text)).map(([name]) => name).sort()
const files = dir => readdirSync(join(root, dir), { recursive: true }).filter(name => name.endsWith('.tsx')).map(name => join(dir, name))
assert.deepEqual(writers(['frontend/src', 'packages/player-ui/src', 'hud/src'].flatMap(files).map(name => [relative(root, join(root, name)), read(name)])),
  ['packages/player-ui/src/SubTabs.tsx'])
const before = execFileSync('git', ['ls-tree', '-r', '--name-only', OLD, 'frontend/src', 'packages/player-ui/src'], { cwd: root, encoding: 'utf8' })
  .split('\n').filter(name => name.endsWith('.tsx'))
assert.equal(writers(before.map(name => [name, old(name)])).length, 14)
assert.doesNotMatch(rule(form, '.ga-subtab.is-active'), /--(primary|secondary|accent|success)/)
console.log('  ok subtabs')

console.log('PASS smoke_admin_controls')
