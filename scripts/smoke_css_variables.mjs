/** A custom property that is used without a fallback exists: `color: var(--nothing)` is no colour at all, and nobody is told.
 *
 *   node scripts/smoke_css_variables.mjs
 *
 * Expected, by hand. Three surfaces load their own sheets, so each is judged alone:
 *   Game-Admin    frontend/src, the shared packages, static/themes
 *   HUD           hud/src, packages/player-ui (theme-fantasy.css, no static/themes)
 *   server pages  static/admin, the HTML in app/routes
 * A property exists where a sheet declares it (`--x: …`), a style object names it (`'--x': …`) or setProperty sets it.
 * A use with a fallback, `var(--x, red)`, is never a find. The state at 47d5e9c19 has exactly one: --error, used by three
 * error lines of the expression pictures, which were therefore not red.
 */
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { readFileSync, readdirSync } from 'node:fs'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = fileURLToPath(new URL('../', import.meta.url)), OLD = '47d5e9c19'
const SURFACES = {
  'Game-Admin': ['frontend/src', 'packages', 'static/themes'],
  HUD: ['hud/src', 'packages/player-ui/src'],
  'server pages': ['static/admin', 'app/routes'],
}
const clean = text => text.replace(/\/\*[^]*?\*\//g, note => note.replace(/[^\n]/g, ' '))

/** [file, text] of a surface -> "file:line --name" of every use without a value. */
function missing(files) {
  const known = new Set(), uses = []
  for (const [file, raw] of files) {
    const text = clean(raw)
    for (const [, name] of text.matchAll(/(?:^|[\s;{(,'"`[])(--[\w-]+)['"`]?(?:\s+as\s[^\]]*)?\]?\s*:/g)) known.add(name)
    for (const [, name] of text.matchAll(/setProperty\(\s*['"`](--[\w-]+)/g)) known.add(name)
    for (const use of text.matchAll(/var\(\s*(--[\w-]+)\s*\)/g)) uses.push([file + ':' + text.slice(0, use.index).split('\n').length, use[1]])
  }
  return uses.filter(([, name]) => !known.has(name)).map(use => use.join(' ')).sort()
}
const one = text => missing([['a', text]])
assert.deepEqual(one('p { color: var(--gone) }'), ['a:1 --gone'])
assert.deepEqual(one('p { color: var(--gone, red) }'), [])
assert.deepEqual(one(':root{--here:red} p { color: var( --here ) }'), [])
assert.deepEqual(one("<i style={{ ['--here' as string]: 1, color: 'var(--here)' }} />"), [])
assert.deepEqual(one("el.style.setProperty('--here', v); 'var(--here)'"), [])
assert.deepEqual(one('/* --gone: red; */ p { color: var(--gone) }'), ['a:1 --gone'])

const wanted = name => /\.(css|tsx?|js|py)$/.test(name) && !/(^|\/)(node_modules|dist|__pycache__)\//.test(name)
const walk = dir => readdirSync(join(root, dir), { withFileTypes: true }).flatMap(entry => entry.name === 'node_modules' ? []
  : entry.isDirectory() ? walk(join(dir, entry.name)) : [join(dir, entry.name)])
const git = (...args) => execFileSync('git', args, { cwd: root, encoding: 'utf8', maxBuffer: 1 << 28 })

const before = git('ls-tree', '-r', '--name-only', OLD, ...SURFACES['Game-Admin']).trim().split('\n').filter(wanted)
  .filter(name => name !== 'static/themes/base.css')   // its dead rules used five more; they are gone (smoke_theme_dead_rules.mjs)
assert.deepEqual(missing(before.map(name => [name, git('show', OLD + ':' + name)])).map(find => find.split(' ')[1]), ['--error', '--error', '--error'])
console.log('  ok  ' + OLD + ' used --error, which nobody declared')

for (const [surface, dirs] of Object.entries(SURFACES)) {
  const files = dirs.flatMap(walk).filter(wanted)
  assert.ok(files.length > 10, surface)
  assert.deepEqual(missing(files.map(name => [name, readFileSync(join(root, name), 'utf8')])), [], surface)
  console.log('  ok  ' + surface + ': ' + files.length + ' files')
}
console.log('PASS smoke_css_variables')
