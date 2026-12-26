/** The server pages share ONE set of basics, static/admin/base.css.
 *
 *   node scripts/smoke_admin_base_css.mjs
 *
 * Expected, by hand (review of 2026-12-25, admin-ui-uniformity #12):
 *   pages    the ten pages (settings, users, LLM stats, agent loop, templates, models, dashboard, three logs) link base.css,
 *            once and before their own sheet.
 *   copies   a page's sheet says nothing base.css already says: no declaration of a selector that stands there word for
 *            word, no reset, no font or ground of the body. At 47d5e9c19 eight sheets reset `*` and four drew `.btn`.
 *   buttons  every button of the ten pages carries a class; a tab (role="tab") gets its look from its strip. At 47d5e9c19
 *            21 in the HTML had neither (models 1, templates 7, agent loop 1, logs 3 x 4): drawn per page, or not at all (two pagers).
 * That the pages look the same is seen, not asserted; the texts and the flow are checked by the page smokes.
 */
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { readFileSync, readdirSync } from 'node:fs'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = fileURLToPath(new URL('../', import.meta.url)), OLD = '47d5e9c19'
const HTML = ['admin', 'admin_settings', 'dashboard', 'logs'].map(name => `app/routes/${name}.py`)
const now = path => readFileSync(join(root, path), 'utf8')
const old = path => execFileSync('git', ['show', OLD + ':' + path], { cwd: root, encoding: 'utf8', maxBuffer: 1 << 26 })

/** The sheets each page links, page by page. */
const pages = read => HTML.flatMap(path => read(path).split(/<!DOCTYPE html>/i).slice(1))
  .map(page => [...page.matchAll(/<link rel="stylesheet" href="\/static\/admin\/([\w-]+\.css)">/g)].map(m => m[1])).filter(list => list.length)
const linked = pages(now)
assert.equal(linked.length, 10)
assert.equal(pages(old).length, 10)
for (const sheets of linked) assert.deepEqual([sheets[0], sheets.filter(s => s === 'base.css').length, sheets.length > 1], ['base.css', 1, true], sheets.join(' '))
console.log('  ok  ten pages link base.css first')

const squeeze = text => text.replace(/\s+/g, ' ').replace(/\s*([:,>])\s*/g, '$1').replace(/\b0\./g, '.').trim()
/** "selector { property:value" of every declaration outside of @media and @keyframes. */
const says = css => [...css.replace(/\/\*[^]*?\*\//g, '').replace(/@[^{]+\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}/g, '').matchAll(/([^{}]+)\{([^{}]*)\}/g)]
  .flatMap(([, selectors, body]) => selectors.split(/,(?![^(]*\))/).flatMap(s => body.split(';').filter(d => d.trim()).map(d => squeeze(s) + ' { ' + squeeze(d))))
const base = new Set(says(now('static/admin/base.css')))
const copies = css => says(css).filter(one => base.has(one) || one.startsWith('* {') || /^(body|:root) \{ (font-family|background|color|color-scheme):/.test(one))
const sheets = readdirSync(join(root, 'static/admin')).filter(name => name.endsWith('.css') && name !== 'base.css')
assert.deepEqual(sheets.flatMap(name => copies(now('static/admin/' + name)).map(one => name + ': ' + one)), [])
const count = (what) => sheets.filter(name => says(old('static/admin/' + name)).some(one => one.startsWith(what))).length
assert.deepEqual([count('* {'), count('.btn {')], [8, 4])
console.log('  ok  ' + sheets.length + ' sheets repeat nothing')

const bare = text => [...text.matchAll(/<button\b(?:[^>"']|"[^"]*"|'[^']*')*>/g)].map(m => m[0]).filter(tag => !/\bclass=|role="tab"/.test(tag))
assert.equal(HTML.flatMap(path => bare(old(path))).length, 21)
const scripts = readdirSync(join(root, 'static/admin')).filter(name => name.endsWith('.js')).map(name => 'static/admin/' + name)
assert.deepEqual([...HTML, ...scripts].flatMap(path => bare(now(path)).map(tag => path + ': ' + tag)), [])
console.log('  ok  no button without a look')
console.log('PASS smoke_admin_base_css')
