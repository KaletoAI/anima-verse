/**
 * The theme sheets hold only what a page can match (review 2026-12-25, #13).
 *
 * static/themes/base.css and dark.css came from the vanilla-JS interface that was removed in 2026-07. Today ONE page
 * links them, frontend/index.html, and nearly all their rules named classes nobody writes any more.
 *
 * A selector is alive when every class and id in it is written somewhere:
 *  - a name with a hyphen: as a word of a string in frontend/ or packages/ (comments do not count), or in a class="…"
 *    of index.html or the plugins. The HUD and the server pages link other sheets; the check makes sure of that first;
 *  - a name without one (`message`, `modal`) is also an ordinary word, so it counts only on a line about classes;
 *  - a name built at run time: any literal that ends in "-" right before a \${…} or a + keeps every name it can start,
 *    and one that begins with "-" right after keeps every name it can end.
 * Names in NOT_A_CLASS are strings with another meaning, each checked by hand.
 * A keyframe is alive when a sheet of that page plays it, a token of dark.css when anything reads it.
 *
 * Usage: node scripts/smoke_theme_dead_rules.mjs [--list]     (--list prints what is dead and exits)
 */
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import postcss from 'postcss'

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const read = path => readFileSync(join(root, path), 'utf8')
const BEFORE = '47d5e9c19'

/** string → why it is no class. */
const NOT_A_CLASS = {
  'instagram-feed': 'a sync topic (InstagramPanel.tsx)',
}

// statSync follows the symlinks of plugins/ into the private packs.
const walk = dir => !existsSync(join(root, dir)) ? [] : readdirSync(join(root, dir)).flatMap(name => {
  if (['node_modules', 'dist', '__pycache__', '.git'].includes(name)) return []
  const path = join(dir, name)
  let info
  try { info = statSync(join(root, path)) } catch { return [] }
  return info.isDirectory() ? walk(path) : [path]
})
const uncomment = text => text.replace(/\/\*[\s\S]*?\*\//g, ' ').replace(/(^|\s)\/\/.*$/gm, ' ')

const script = [...walk('frontend/src'), ...walk('packages')]
  .filter(path => /\.(tsx?|jsx?|mjs)$/.test(path)).map(path => uncomment(read(path))).join('\n')
const markup = ['frontend/index.html', ...walk('plugins')]
  .filter(path => /\.(py|html|md|js|ya?ml|json)$/.test(path)).map(read).join('\n')

const NAME = /[A-Za-z_][\w-]*/g
const about = script.split('\n').filter(line => /class|cls/i.test(line)).join('\n')
const strings = text => [...text.matchAll(/'[^'\n]*'|"[^"\n]*"|`[^`]*`/g)].map(match => match[0]).join('\n')
const inStrings = new Set(strings(script).match(NAME))
const inClassLines = new Set(strings(about).match(NAME))
const inMarkup = new Set([...markup.matchAll(/(?:class|id)=\\?["']([^"']*)/g)].flatMap(match => match[1].match(NAME) || []))
const starts = new Set([...about.matchAll(/([A-Za-z][\w-]*-)(?:\$\{|['"`]\s*\+)/g)].map(match => match[1]))
const ends = new Set([...about.matchAll(/(?:\}|\+\s*['"`])(-[\w-]+)/g)].map(match => match[1]))

export const written = name => !(name in NOT_A_CLASS) && (inMarkup.has(name)
  || (name.includes('-') ? inStrings : inClassLines).has(name)
  || [...starts].some(start => name.startsWith(start)) || [...ends].some(end => name.endsWith(end)))
const names = selector => [...selector.replace(/:not\((?:[^()]|\([^()]*\))*\)/g, '').replace(/\[[^\]]*\]/g, '')
  .matchAll(/[.#]([A-Za-z_][\w-]*)/g)].map(match => match[1])
const alive = selector => names(selector).every(written)

/** Take out of a sheet what nothing can match; the comments of an emptied section go with it. */
export function strip(css, plays) {
  const sheet = postcss.parse(css)
  const gone = []
  sheet.walkRules(rule => {
    if (/keyframes$/.test(rule.parent.name || '')) return
    const kept = rule.selectors.filter(alive)
    if (kept.length === rule.selectors.length) return
    gone.push(...rule.selectors.filter(selector => !alive(selector)))
    if (kept.length) rule.selectors = kept
    else rule.remove()
  })
  sheet.walkAtRules('media', media => { if (!media.nodes.length) media.remove() })
  const played = sheet.toString().match(/animation[^;}]*/g)?.join(' ') + ' ' + plays
  sheet.walkAtRules(/keyframes$/, frames => {
    if (!new RegExp(`(?<![\\w-])${frames.params}(?![\\w-])`).test(played)) { gone.push('@keyframes ' + frames.params); frames.remove() }
  })
  if (gone.length) sheet.each(node => {
    if (node.type === 'comment' && node !== sheet.first && (!node.next() || node.next().type === 'comment')) node.remove()
  })
  return { css: sheet.toString(), gone }
}

const others = [...walk('frontend/src'), ...walk('packages')].filter(path => /\.css$/.test(path)).map(read).join('\n')
export const plays = (others + '\n' + script).match(/animation[^;}\n]*/g)?.join(' ') || ''
/** The tokens dark.css defines and neither a sheet of the page, a script nor another live token reads. */
export function deadTokens(dark, base) {
  const sheet = postcss.parse(dark)
  const gone = []
  for (let found = true; found;) {
    found = false
    const text = sheet.toString() + base + others + script
    sheet.walkDecls(/^--/, token => {
      if (new RegExp(`var\\(\\s*${token.prop}(?![\\w-])|['"\`]${token.prop}['"\`]`).test(text)) return
      gone.push(token.prop); token.remove(); found = true
    })
  }
  return { css: sheet.toString(), gone }
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const base = strip(read('static/themes/base.css'), plays)
  const dark = strip(read('static/themes/dark.css'), plays)
  const tokens = deadTokens(dark.css, base.css)
  if (process.argv.includes('--list')) {
    console.log([...base.gone, ...dark.gone, ...tokens.gone].join('\n'))
    process.exit(0)
  }

  const linking = ['frontend/index.html', ...walk('hud'), ...walk('app'), ...walk('static/admin'), ...walk('plugins')]
    .filter(path => /\.(html|py|css|js|tsx?)$/.test(path) && /themes\/(base|dark)\.css/.test(read(path)))
  assert.deepEqual(linking, ['frontend/index.html'], 'only Game-Admin links the theme sheets')

  // By hand: DailyScheduleGrid writes .tagesablauf-cell, WaterPanel .tool-status-spinner; .chat-container and
  // .gallery-panel belonged to the chat page; `message` and `modal` are words the scripts use all the time.
  for (const name of ['tagesablauf-cell', 'soul-tab', 'tool-status-spinner']) assert.ok(written(name), `.${name} is in use`)
  for (const name of ['chat-container', 'gallery-panel', 'message', 'modal', 'instagram-feed']) assert.ok(!written(name), `.${name} is dead`)
  // A name put together at run time counts: Toast writes `ga-toast-${kind}`.
  assert.ok(written('ga-toast-error'))
  console.log('  ok  the names: written, built and dead ones')

  // The sheet that was there had more than a thousand dead selectors, so the check sees them.
  const old = execFileSync('git', ['show', `${BEFORE}:static/themes/base.css`], { cwd: root, encoding: 'utf8' })
  assert.ok(strip(old, plays).gone.length > 1000)
  assert.deepEqual(base.gone, [], 'rules of static/themes/base.css nothing can match')
  assert.deepEqual(dark.gone, [], 'rules of static/themes/dark.css nothing can match')
  assert.deepEqual(tokens.gone, [], 'tokens of static/themes/dark.css nothing reads')
  console.log('  ok  base.css and dark.css hold nothing dead')
  console.log('PASS smoke_theme_dead_rules')
}
