/**
 * What can be clicked can be named and pressed (review 2026-12-25, #14), and waiting looks the same everywhere (#15).
 *
 *   node scripts/smoke_admin_accessibility.mjs
 *
 * React (frontend, packages/player-ui, hud), read as a syntax tree:
 *   [A] a button whose content is only a sign (✕, ‹, <Icon/>) carries title or aria-label.
 *   [B] an element that is no control and has onClick is reachable by key: {...pressable(…)}, {...pressableRow(…)},
 *       {...enlarge(…)}, or role + tabIndex + onKeyDown of its own. No finds: a handler that only stops the event, and
 *       the places of POINTER_ONLY.
 *   [C] "Loading…" is said by <Loading/>, never by an element of its own (an <option> or a plain string may hold it).
 *   [D] a read that is repeated runs on guardedInterval; the setIntervals that stay are listed with their reason.
 * Server pages (static/admin, app/routes):
 *   [E] the same two rules for the HTML they write: a sign button has a title, an onclick on a non-control a tabindex;
 *       admin-core.js presses it on Enter and Space.
 * Then pressable and the key handler of admin-core.js themselves.
 *
 * Counted by hand at 47d5e9c19, so the check sees what it is for: 9 sign buttons in React without a name (SurfaceBlendEditor,
 * PropPlaces 2, RunsView, PlanMarkerStrip 2, RoomItems, InstagramPanel 2) and 2 in settings.js (the eye, the × of a list
 * entry).
 */
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { readdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import ts from 'typescript'

const root = fileURLToPath(new URL('../', import.meta.url)), OLD = '47d5e9c19'
const UI = ['frontend/src', 'packages/player-ui/src', 'hud/src']

/** Clicked with the pointer only, on purpose. */
const POINTER_ONLY = {
  'frontend/src/tabs/characters/Model3DViewer.tsx': 'a cut is drawn point by point on the model',
  'frontend/src/tabs/characters/PictureModal.tsx': 'the picture closes the dialog; Escape and the × do too',
  'frontend/src/tabs/characters/AnimationSituations.tsx': 'the row repeats the button in its first cell',
  'frontend/src/tabs/map/PolygonHandles.tsx': 'a point is set where the line is clicked',
  'frontend/src/tabs/world/PlanCanvas.tsx': 'the floor plan: things are placed and dragged at a position',
  'packages/player-ui/src/GalleryPanel.tsx': 'the backdrop; Escape and the × close too',
  'packages/player-ui/src/Lightbox.tsx': 'the backdrop; Escape and the × close too',
  'packages/player-ui/src/Modal.tsx': 'the backdrop; Escape and the × close too',
  'hud/src/hud/Minimap.tsx': 'the map is clicked at a position',
}
/** setInterval in frontend/src: what it does instead of asking the server again. */
const OWN_TIMER = {
  'frontend/src/lib/guardedPoll.ts': 1,                       // the one that all others use
  'frontend/src/components/GameClock.tsx': 1,                 // moves the shown clock on
  'frontend/src/tabs/characters/GarmentStepGrid.tsx': 1,      // counts the seconds of a running job
  'frontend/src/tabs/characters/FieldModel3D.tsx': 1,         // has the guard inside, and a second condition (in view)
}

const files = (dir, ending) => readdirSync(join(root, dir), { withFileTypes: true }).flatMap(entry =>
  entry.name === 'node_modules' || entry.name === '__pycache__' ? []
    : entry.isDirectory() ? files(dir + '/' + entry.name, ending) : ending.test(entry.name) ? [dir + '/' + entry.name] : [])
const now = path => readFileSync(join(root, path), 'utf8')
const git = (...args) => execFileSync('git', args, { cwd: root, encoding: 'utf8', maxBuffer: 1 << 28 })
const SAYS = /\p{L}{2,}|\p{N}/u

function react(path, text) {
  const file = ts.createSourceFile(path, text, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX)
  const finds = { nameless: [], keyless: [], loading: [] }
  const at = node => path + ':' + (file.getLineAndCharacterOfPosition(node.getStart()).line + 1)
  const attr = (opening, name) => opening.attributes.properties.find(p => ts.isJsxAttribute(p) && p.name.getText() === name)
  const spreads = opening => opening.attributes.properties.filter(ts.isJsxSpreadAttribute).map(p => p.expression.getText())
  const unwrap = node => { while (node && ts.isParenthesizedExpression(node)) node = node.expression; return node }

  // Can this content put a word on the button?
  const speaks = node => {
    if (ts.isJsxText(node)) return SAYS.test(node.text)
    if (ts.isJsxExpression(node)) return !!node.expression && value(node.expression)
    if (ts.isJsxElement(node)) return !!attr(node.openingElement, 'aria-label') || node.children.some(speaks)
    if (ts.isJsxFragment(node)) return node.children.some(speaks)
    if (ts.isJsxSelfClosingElement(node)) {
      const tag = node.tagName.getText()
      if (tag === 'img') return !!attr(node, 'alt') && attr(node, 'alt').getText() !== 'alt=""'
      return !/^(Icon|\w*Icon|br|span|i|svg|use|path)$/.test(tag)
    }
    return false
  }
  const value = raw => {
    const node = unwrap(raw)
    if (ts.isStringLiteralLike(node)) return SAYS.test(node.text)
    if (ts.isConditionalExpression(node)) return value(node.whenTrue) || value(node.whenFalse)
    if (ts.isBinaryExpression(node) && node.operatorToken.kind === ts.SyntaxKind.AmpersandAmpersandToken) return false
    if (ts.isJsxElement(node) || ts.isJsxSelfClosingElement(node) || ts.isJsxFragment(node)) return speaks(node)
    return true
  }
  const onlyStops = handler => {
    const fn = unwrap(handler?.initializer?.expression)
    return !!fn && ts.isArrowFunction(fn) && /^\{?\s*\w+\.stopPropagation\(\);?\s*\}?$/.test(fn.body.getText())
  }
  const isLoading = raw => {
    const node = unwrap(raw)
    if (!node) return false
    if (ts.isConditionalExpression(node)) return isLoading(node.whenTrue) || isLoading(node.whenFalse)
    if (ts.isBinaryExpression(node)) return node.operatorToken.kind === ts.SyntaxKind.AmpersandAmpersandToken && isLoading(node.right)
    return /^t\('Loading…'\)$/.test(node.getText())
  }
  const visit = node => {
    if (ts.isJsxElement(node) || ts.isJsxSelfClosingElement(node)) {
      const opening = ts.isJsxElement(node) ? node.openingElement : node, tag = opening.tagName.getText()
      if (tag === 'button') {
        if (!['title', 'aria-label', 'aria-labelledby'].some(name => attr(opening, name)) && !spreads(opening).length
          && !(node.children || []).some(speaks)) finds.nameless.push(at(node))
      } else if (/^[a-z]/.test(tag) && attr(opening, 'onClick') && !/^(a|input|select|textarea|summary|label|option|video|audio)$/.test(tag)) {
        const byKey = attr(opening, 'tabIndex') && attr(opening, 'onKeyDown') || attr(opening, 'onFocus')
        if (!byKey && !onlyStops(attr(opening, 'onClick')) && !(path in POINTER_ONLY)) finds.keyless.push(at(node))
      }
      if (tag !== 'option' && ts.isJsxElement(node) && node.children.some(child => ts.isJsxExpression(child) && isLoading(child.expression))) finds.loading.push(at(node))
      if (tag === 'EmptyState' && isLoading(attr(opening, 'title')?.initializer?.expression)) finds.loading.push(at(node))
    }
    ts.forEachChild(node, visit)
  }
  visit(file)
  return finds
}
const all = (paths, read) => {
  const finds = { nameless: [], keyless: [], loading: [] }
  for (const path of paths) for (const [kind, list] of Object.entries(react(path, read(path)))) finds[kind].push(...list)
  return finds
}
const one = text => Object.fromEntries(Object.entries(react('x.tsx', text)).map(([kind, list]) => [kind, list.length]))
assert.deepEqual(one('<button>✕</button>'), { nameless: 1, keyless: 0, loading: 0 })
assert.deepEqual(one("<button title={t('Remove')}>✕</button>"), { nameless: 0, keyless: 0, loading: 0 })
assert.deepEqual(one("<button>{open ? '▾' : '▸'}</button>"), { nameless: 1, keyless: 0, loading: 0 })
assert.deepEqual(one("<button>−90°</button>"), { nameless: 0, keyless: 0, loading: 0 })
assert.deepEqual(one('<div onClick={go} />'), { nameless: 0, keyless: 1, loading: 0 })
assert.deepEqual(one('<div {...pressable(go)} />'), { nameless: 0, keyless: 0, loading: 0 })
assert.deepEqual(one('<div onClick={(e) => e.stopPropagation()} />'), { nameless: 0, keyless: 0, loading: 0 })
assert.deepEqual(one("<p>{busy ? t('Loading…') : x}</p>"), { nameless: 0, keyless: 0, loading: 1 })
assert.deepEqual(one("<option>{t('Loading…')}</option>"), { nameless: 0, keyless: 0, loading: 0 })

/** The HTML a server page writes: string pieces joined over their +, then every tag up to its >. */
function html(path, text) {
  const flat = text.replace(/'\s*\n\s*\+\s*'/g, '')
  const line = index => path + ':' + flat.slice(0, index).split('\n').length
  const nameless = [...flat.matchAll(/<button\b((?:(?!<button\b|<\/button>)[^\n])*?)>([^<>\n]{0,40})<\/button>/g)]
    .filter(([, attrs, inside]) => !/\b(title|aria-label)=/.test(attrs) && !/[A-Za-z]{2,}|\d|\$\{|' \+/.test(inside.replace(/&#?\w+;/g, ''))).map(m => line(m.index))
  const keyless = [...flat.matchAll(/<(div|span|tr|td|th|li|img|a)\b(?=\s)((?:(?!<\w)[^\n])*?)\bonclick=/g)]
    .filter(([, tag, attrs]) => !/\btabindex=/.test(attrs) && !(tag === 'a' && /\bhref=/.test(attrs))).map(m => line(m.index))
  return { nameless, keyless }
}
assert.deepEqual(html('x', "'<button class=\"a\" '\n + 'onclick=\"go()\">✕</button>'"), { nameless: ['x:1'], keyless: [] })
assert.deepEqual(html('x', '<button title="Delete">✕</button><span onclick="go()">'), { nameless: [], keyless: ['x:1'] })

const uiFiles = UI.flatMap(dir => files(dir, /\.tsx$/)).filter(path => !path.endsWith('/Loading.tsx'))
const oldTree = new Set(git('ls-tree', '-r', '--name-only', OLD, ...UI, 'static/admin', 'app/routes').trim().split('\n'))
const before = all(uiFiles.filter(path => oldTree.has(path)), path => git('show', OLD + ':' + path))
assert.equal(before.nameless.length, 9, before.nameless.join('\n'))
assert.ok(before.keyless.length >= 15 && before.loading.length > 80)
assert.equal(html('settings.js', git('show', OLD + ':static/admin/settings.js')).nameless.length, 2)
console.log('  ok  ' + OLD + ': 11 nameless buttons, ' + before.keyless.length + ' clicks without a key, ' + before.loading.length + ' own "Loading…"')

const state = all(uiFiles, now)
assert.deepEqual(state.nameless, [], '[A] a button without a name')
assert.deepEqual(state.keyless, [], '[B] clickable, but not by key')
assert.deepEqual(state.loading, [], '[C] use <Loading/>')
for (const path of Object.keys(POINTER_ONLY)) assert.ok(/onClick=/.test(now(path)), path + ' needs no exception any more')
const timers = Object.fromEntries(files('frontend/src', /\.tsx?$/).map(path => [path, (now(path).match(/\bsetInterval\(/g) || []).length
  - (path.endsWith('guardedPoll.ts') ? 2 : 0)]).filter(([, n]) => n > 0))
assert.deepEqual(timers, OWN_TIMER, '[D] use guardedInterval')
console.log('  ok  ' + uiFiles.length + ' React files')

const pages = [...files('static/admin', /\.js$/), ...['admin', 'admin_settings', 'dashboard', 'logs'].map(name => 'app/routes/' + name + '.py')]
const served = pages.map(path => html(path, now(path)))
assert.deepEqual(served.flatMap(finds => finds.nameless), [], '[E] a button without a name')
assert.deepEqual(served.flatMap(finds => finds.keyless), [], '[E] clickable, but not by key')
console.log('  ok  ' + pages.length + ' files of the server pages')

const js = ts.transpile(now('packages/player-ui/src/pressable.ts'), { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 })
const { pressable, pressableRow } = await import('data:text/javascript,' + encodeURIComponent(js))
let pressed = 0, held = 0
const props = pressable(() => pressed++), self = {}
const key = (name, target) => props.onKeyDown({ key: name, target, currentTarget: self, preventDefault: () => held++ })
props.onClick({}); key('Enter', self); key(' ', self); key('a', self); key('Enter', {})
assert.deepEqual([pressed, held, props.role, props.tabIndex], [3, 2, 'button', 0])
assert.equal('role' in pressableRow(() => {}), false)

const core = now('static/admin/admin-core.js')
const press = new Function(core.slice(core.indexOf('function pressByKey'), core.indexOf("if (typeof window !== 'undefined')")) + 'return pressByKey')()
const node = matches => ({ clicks: 0, matches: () => matches, click() { this.clicks++ } })
const row = node(true), field = node(false)
for (const [name, target] of [['Enter', row], [' ', row], ['x', row], ['Enter', field]]) press({ key: name, target, preventDefault() {} })
assert.deepEqual([row.clicks, field.clicks], [2, 0])
console.log('  ok  Enter and Space press, a key on an inner control does not')
console.log('PASS smoke_admin_accessibility')
