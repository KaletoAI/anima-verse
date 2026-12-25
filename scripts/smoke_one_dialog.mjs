#!/usr/bin/env node
/** One dialog: every dialog of Game-Admin and the HUD is built from `Modal` (packages/player-ui/src/Modal.tsx), or from
 * ConfirmDialog / PromptDialog, which are built from it. A frame of one's own has its own Escape, its own focus and its
 * own rule for a click beside it, and mostly lacks one of them.
 *
 * Usage:  node scripts/smoke_one_dialog.mjs
 *
 * Looked for in every .tsx of frontend/src, hud/src and packages/<name>/src, comments left out:
 *   frame     a className with `ga-modal-backdrop` or `ga-modal` as a whole word
 *   role      role="dialog" / 'dialog' / alertdialog, or aria-modal
 *   overlay   an inline style with position 'fixed' and inset 0 (or top, right, bottom and left 0)
 * and in every .css of the same folders:
 *   cover     a rule with position: fixed and inset: 0
 * What is found must be in ALLOWED, with the reason why it is no dialog; an entry that finds nothing any more fails too.
 *
 * EXPECTED, by hand
 *   self-test  the six snippets below: 1 frame, 1 role, 1 overlay (two spellings), 0 in a comment, 0 for ga-modal-body
 *   d2ceaea6e  before the change: every one of the 56 dialogs of the review had its frame. Files with a frame of their own:
 *              at least 50; ImportExport and ExpressionsTab only as an inline overlay (that is why it is looked for)
 *   now        0 besides ALLOWED
 * And of every dialog: with `busy` its Cancel and Close rest too, or a way out opens while the request is on its way
 * (36404c6f7: five did not).
 * The order of what covers the page, from below: help panel < dialog < question < message; picture viewer < message.
 */
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { existsSync, readdirSync, readFileSync } from 'node:fs'
import { dirname, join, relative } from 'node:path'
import { fileURLToPath } from 'node:url'

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..')
const OLD = 'd2ceaea6e'
const MODAL = 'packages/player-ui/src/Modal.tsx'

/** file -> { kind: reason } */
const ALLOWED = {
  [MODAL]: { frame: 'the one frame', role: 'the one frame' },
  'hud/src/hud/ItemMenu.tsx': { frame: 'context menu at the pointer; the backdrop class tells the HUD that it is open', role: 'context menu' },
  'hud/src/hud/PlaceMenu.tsx': { frame: 'context menu at the pointer; the backdrop class tells the HUD that it is open', role: 'context menu' },
  'hud/src/hud/PartyBadge.tsx': { role: 'panel that drops from its badge, the game goes on beside it' },
  'packages/player-ui/src/StatHistoryPopover.tsx': { role: 'popover at the stat it explains' },
  'packages/player-ui/src/Lightbox.tsx': { role: 'the one picture viewer, with its own paging, zoom and keys' },
  'packages/player-ui/src/GalleryPanel.tsx': { overlay: 'picture view of the gallery with paging; what it deletes is asked by ConfirmDialog' },
  'packages/player-ui/src/ErrorBoundary.tsx': { overlay: 'the crash page: nothing below it is alive' },
  'frontend/src/tabs/characters/TemplateCutTextureBox.tsx': { role: 'a question that opens in the row of its button, nothing is covered' },
  'frontend/src/styles/game-admin.css': { cover: '.ga-modal-backdrop' },
  'hud/src/hud/hud.css': { cover: '#hud, .ga-modal-backdrop, #hud-title, #hud .place-menu-backdrop' },
  'packages/player-ui/src/Lightbox.css': { cover: '.lb-overlay' },
}

const code = (text) => text.replace(/\/\*[\s\S]*?\*\//g, '').replace(/(^|[^:'"`])\/\/.*$/gm, '$1')

function inTsx(text) {
  const src = code(text)
  const found = []
  const strings = src.match(/className=(?:"[^"]*"|\{[^\n]*)|className: [^\n]*/g) || []
  if (strings.some((s) => /(^|[\s"'`])ga-modal(-backdrop)?(?=[\s"'`])/.test(s))) found.push('frame')
  if (/role(=|: ?)\{?["'](alert)?dialog["']|aria-modal/.test(src)) found.push('role')
  for (const [style] of src.matchAll(/\{[^{}]*position: ['"]fixed['"][^{}]*\}/g)) {
    if (/inset: 0/.test(style) || ['top', 'right', 'bottom', 'left'].every((side) => new RegExp(side + ': 0\\b').test(style))) {
      found.push('overlay')
      break
    }
  }
  return found
}

function covers(text) {
  return [...code(text).matchAll(/([^{}]+)\{([^{}]*)\}/g)]
    .filter(([, , body]) => /position: fixed/.test(body) && /inset: 0/.test(body)).map(([, selector]) => selector.trim())
}

const SCOPE = /^(frontend\/src|hud\/src|packages\/[^/]+\/src)\/.*\.(tsx|css)$/

function walk(dir) {
  return readdirSync(join(ROOT, dir), { withFileTypes: true }).flatMap((entry) => (
    entry.name === 'node_modules' ? [] : entry.isDirectory() ? walk(dir + '/' + entry.name) : [dir + '/' + entry.name]))
}

/** file -> what was found there */
function scan(files, read) {
  const out = {}
  for (const file of files.filter((f) => SCOPE.test(f))) {
    const found = file.endsWith('.css') ? (covers(read(file)).length ? ['cover'] : []) : inTsx(read(file))
    if (found.length) out[file] = found
  }
  return out
}

// ── the scanner itself ──
assert.deepEqual(inTsx('<div className="ga-modal-backdrop">'), ['frame'])
assert.deepEqual(inTsx('<div role="dialog">'), ['role'])
assert.deepEqual(inTsx("style={{ position: 'fixed', inset: 0 }}"), ['overlay'])
assert.deepEqual(inTsx("style={{ position: 'fixed', top: 0, left: 0, right: 0, bottom: 0 }}"), ['overlay'])
assert.deepEqual(inTsx('// <div className="ga-modal-backdrop">'), [])
assert.deepEqual(inTsx('<div className="ga-modal-body">'), [])
console.log('  ok  the scanner finds what it looks for')

// ── the old code fails ──
const git = (...args) => execFileSync('git', args, { cwd: ROOT, encoding: 'utf8', maxBuffer: 1 << 28 })
const old = scan(git('ls-tree', '-r', '--name-only', OLD).trim().split('\n'), (file) => git('show', OLD + ':' + file))
const oldFrames = Object.keys(old).filter((file) => !ALLOWED[file] && old[file].includes('frame'))
assert.ok(oldFrames.length >= 50, `${OLD}: ${oldFrames.length} files with a frame of their own`)
for (const file of ['frontend/src/components/ImportExport.tsx', 'frontend/src/tabs/characters/ExpressionsTab.tsx']) {
  assert.deepEqual(old[file], ['overlay'], file)
}
console.log(`  ok  ${OLD} had ${oldFrames.length} files with a frame of their own`)

// ── now ──
const now = scan(['frontend/src', 'hud/src', ...readdirSync(join(ROOT, 'packages'), { withFileTypes: true })
  .filter((entry) => entry.isDirectory() && existsSync(join(ROOT, 'packages', entry.name, 'src'))).map(({ name }) => `packages/${name}/src`)]
  .flatMap(walk).map((file) => relative(ROOT, join(ROOT, file))), (file) => readFileSync(join(ROOT, file), 'utf8'))
const problems = []
for (const [file, kinds] of Object.entries(now)) {
  for (const kind of kinds) if (!ALLOWED[file]?.[kind]) problems.push(`${file}: ${kind} of its own — build it from Modal`)
}
for (const [file, kinds] of Object.entries(ALLOWED)) {
  for (const kind of Object.keys(kinds)) if (!now[file]?.includes(kind)) problems.push(`${file}: ${kind} is allowed but no longer there`)
  if (kinds.cover && now[file]) {
    const there = covers(readFileSync(join(ROOT, file), 'utf8')).join(', ')
    if (there !== kinds.cover) problems.push(`${file}: covers the page: ${there}; allowed: ${kinds.cover}`)
  }
}
/** The Cancel / Close buttons of a dialog with `busy` that do not rest. */
const awake = (file, text) => [...code(text).matchAll(/<Modal\b[^]*?<\/Modal>/g)].map(([dialog]) => dialog)
  .filter((dialog) => /\bbusy=/.test(dialog.slice(0, dialog.indexOf('footer=') + 1 || undefined)))
  .flatMap((dialog) => dialog.match(/<button\b(?:(?!<\/button>)[^])*?t\('(?:Cancel|Close)'\)[^]*?<\/button>/g) || [])
  .filter((button) => !/disabled=/.test(button)).map(() => `${file}: Cancel or Close works while the dialog is busy`)
const AWAKE = ['frontend/src/tabs/quests/GenerateDialog.tsx', 'frontend/src/tabs/quests/StartRunDialog.tsx', 'frontend/src/tabs/quests/QuestImportDialog.tsx',
  'frontend/src/tabs/improvements/NewImprovementDialog.tsx', 'frontend/src/tabs/props/PictureVariantDialog.tsx']
const tsx = (files) => files.filter((f) => SCOPE.test(f) && f.endsWith('.tsx'))
assert.deepEqual(tsx(git('ls-tree', '-r', '--name-only', '36404c6f7').trim().split('\n'))
  .flatMap((f) => awake(f, git('show', '36404c6f7:' + f))).map((p) => p.split(':')[0]).sort(), [...AWAKE].sort())
problems.push(...tsx(['frontend/src', 'hud/src', 'packages/player-ui/src'].flatMap(walk)).flatMap((f) => awake(f, readFileSync(join(ROOT, f), 'utf8'))))

const layer = (file, what) => {
  const text = readFileSync(join(ROOT, file), 'utf8')
  const rule = what.startsWith('.') ? new RegExp('^' + what.replace('.', '\\.') + ' \\{[^}]*z-index: (\\d+)', 'm') : /zIndex: (\d+)/
  return Number(rule.exec(text)?.[1])
}
const viewer = layer('packages/player-ui/src/Lightbox.css', '.lb-overlay')
for (const [page, css, below] of [['Game-Admin', 'frontend/src/styles/game-admin.css', Math.max(...['Shell', 'Dock'].map((n) => layer(`frontend/src/help/SidePanel${n}.tsx`, 'inline')))],
  ['HUD', 'hud/src/hud/hud.css', 20]]) {
  const [dialog, question, message] = ['.ga-modal-backdrop', '.ga-confirm-backdrop', '.ga-toasts'].map((what) => layer(css, what))
  if (!(below < dialog && dialog < question && question < message && viewer < message)) {
    problems.push(`${page}: order of the layers: below ${below}, dialog ${dialog}, question ${question}, viewer ${viewer}, message ${message}`)
  }
}
if (problems.length) {
  console.log(problems.map((p) => '  FAIL  ' + p).join('\n'))
  process.exit(1)
}
console.log('  ok  no dialog frame besides Modal')
console.log('PASS smoke_one_dialog')
