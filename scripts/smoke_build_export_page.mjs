/**
 * Smoke: the build export page of Game-Admin (frontend/src/tabs/setup/BuildExport.tsx), rendered with a small stand-in for React.
 *
 * Usage: node scripts/smoke_build_export_page.mjs
 *
 * No server, no browser. t() marks what went through it ("[text]"), so an untranslated text is visible. Expected, by hand:
 *   a  the first GET fails            the error and Reload, and the button "Write build export"; no list
 *   b  it answers                     1 rule left out beside the place that lost a condition, one suspect with its button
 *   c  a write whose GET afterwards fails   the error above everything, and still: the button, "Build export 2 is written." behind it,
 *                                     the lists as they were known
 *   d  marking                        the answer stands behind "Mark as made in play" and not behind the other button; it stays
 *                                     when the list of suspects is empty afterwards. A refused mark: its error stands there too
 *   f  an ordinary world has the form "Create variant" below everything; not while it is unknown whether it is one. A variant has one line and no
 *      button at all
 *   e  every request carries ?lang=de, so that the server can say its refusal in German
 */
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { runInNewContext } from 'node:vm'

const require = createRequire(new URL('../frontend/package.json', import.meta.url))
const ts = require('typescript')
const source = readFileSync(new URL('../frontend/src/tabs/setup/BuildExport.tsx', import.meta.url), 'utf8')

const cells = []
let at = 0, effects = []
const react = {
  useState: (initial) => {
    const i = at++
    if (!(i in cells)) cells[i] = initial
    return [cells[i], (v) => { cells[i] = typeof v === 'function' ? v(cells[i]) : v }]
  },
  useCallback: (fn) => fn,
  useEffect: (fn) => { const i = at++; if (!(i in cells)) { cells[i] = true; effects.push(fn) } },
}
const jsx = (type, props) => (typeof type === 'function' ? type(props) : { type, props })
const answers = [], asked = []
let isVariant = false
const answer = (method) => async (path) => {
  asked.push(`${method} ${path}`)
  const next = answers.shift()
  if (next instanceof Error) throw next
  return next
}
const imports = {
  react, 'react/jsx-runtime': { jsx, jsxs: jsx, Fragment: 'fragment' },
  '@anima/player-ui': { Field: ({ label, children }) => ({ type: 'field', props: { children: [label, children] } }) },
  '../../i18n/I18nProvider': { useI18n: () => ({ t: (text) => `[${text}]`, lang: 'de' }) },
  '../../lib/api': { apiGet: answer('GET'), apiPost: answer('POST') },
  '../../lib/clockFormat': { formatDateTime: (v) => v, useClockSettings: () => ({}) },
  '../../lib/formatBytes': { formatBytes: (v) => `${v} B` },
  '../../lib/variant': { useIsVariant: () => isVariant },
  './CreateVariant': { CreateVariant: ({ onCreated }) => ({ type: 'form', props: { children: 'CREATE', onCreated } }) },
}
const module = { exports: {} }
runInNewContext(ts.transpileModule(source, { compilerOptions: {
  target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX } }).outputText,
{ module, exports: module.exports, encodeURIComponent, require: (id) => { assert.ok(id in imports, id); return imports[id] } })

const text = (n) => Array.isArray(n) ? n.map(text).join('') : n && typeof n === 'object' ? text(n.props.children)
  : n == null || typeof n === 'boolean' ? '' : String(n)
const all = (n) => Array.isArray(n) ? n.flatMap(all) : n && typeof n === 'object' ? [n, ...all(n.props.children)] : []
const render = () => { at = 0; return module.exports.BuildExport() }
const settle = async () => { for (const fn of effects.splice(0)) fn(); await new Promise((r) => setTimeout(r, 0)); return render() }
const button = (page, label) => all(page).find((n) => n.type === 'button' && text(n).includes(label))
/** The smallest block that holds the button: what a reader sees beside it. */
const beside = (page, label) => text(all(page).filter((n) => n.type === 'div' && all(n).includes(button(page, label))).pop())
const press = async (page, label) => { button(page, label).props.onClick(); return settle() }

const known = { enabled: true, number: 1, created_at: 'then', files: 3, bytes: 5, run_open: false,
  characters: [{ name: 'demo-minor', refusal: 'under 18' }], dropped_conditions: [{ id: 'L1', name: 'Wood', conditions: 1 }],
  dropped_rules: 4, suspects: [{ id: 'item_quill', name: 'Quill' }] }
const RULES = '[{count} rules were left out because they name a character who is not exported. A place may be open that is locked here.]'

// a
answers.push(new Error('no answer'))
render()
let page = await settle()
assert.ok(text(page).includes('[Failed to load]: no answer'), 'a: the error')
assert.ok(button(page, 'Reload') && button(page, 'Write build export'), 'a: both buttons')
assert.ok(!text(page).includes('Wood'), 'a: no list')
// b
answers.push(known)
page = await press(page, 'Reload')
assert.ok(!text(page).includes('Failed'), 'b: no error left')
assert.ok(text(page).includes(RULES.replace('{count}', '4')), 'b: the rules left out')
assert.ok(text(page).includes('Wood') && text(page).includes('Quill') && text(page).includes('[under 18]'), 'b: the lists')
// c
answers.push({ number: 2, written: true }, new Error('gone'))
page = await press(page, 'Write build export')
assert.ok(text(page).indexOf('[Failed to load]: gone') === 0, 'c: the error comes first')
assert.ok(beside(page, 'Write build export').includes('[Build export 2 is written.]'), 'c: the answer stays')
assert.ok(text(page).includes('Wood') && text(page).includes('Quill'), 'c: the lists stay')
// d
all(page).find((n) => n.type === 'input').props.onChange({ target: { checked: true } })
answers.push(new Error('refused'), known)
page = await press(render(), 'Mark as made in play')
assert.ok(beside(page, 'Mark as made in play').includes('refused'), 'd: the refusal beside its button')
assert.ok(!beside(page, 'Write build export').includes('refused'), 'd: and not beside the other')
answers.push({ marked: 1 }, { ...known, suspects: [] })
page = await press(page, 'Mark as made in play')
assert.ok(text(page).includes('[Marked as made in play: 1]'), 'd: the answer stays with an empty list')
assert.ok(!beside(page, 'Write build export').includes('Marked'), 'd: not beside the other button')
// f
assert.ok(text(page).endsWith('CREATE'), 'f: the form comes last')
isVariant = null
assert.ok(!text(render()).includes('CREATE'), 'f: not known yet')
isVariant = true
page = render()
assert.equal(text(page), '[This world is a variant. It follows the build export of its base and writes none itself.] [See the tab “Variant”.]', 'f: a variant')
assert.ok(!all(page).some((n) => n.type === 'button' || n.type === 'form'), 'f: nothing to press')
// e
assert.deepEqual(asked.filter((path) => !path.endsWith('?lang=de')), [], 'e: the language')
assert.equal(answers.length, 0, 'every answer was asked for')
console.log('PASS smoke_build_export_page')
