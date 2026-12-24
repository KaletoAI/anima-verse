#!/usr/bin/env node
/**
 * Check of the sliders' panel on the Base body tab (`frontend/src/tabs/characters/BodyShapePanel.tsx`), rendered once
 * per tab (react-dom/server, en) with the payload the server really sends (`body_shape.info`, read through Python).
 *
 * Usage:  node scripts/check_body_shape_panel.mjs
 *
 * Self-bundling via esbuild; no server, no world. Exit 1 with the mismatch list, 0 when every case holds.
 *
 * THE CASES, DERIVED BY HAND
 * --------------------------
 * [1] Every group renders, each slider of the group once with its label, and the section headings stand in the order of
 *     the payload. A payload without a start skin would throw here (it did, 2026-12-22).
 * [2] The face in three groups: "Forehead and eyebrows" < "Eyes" with their colours, "Nose" < "Cheeks", "Mouth" < "Chin
 *     and jaw".
 * [3] An unchanged draft: "Save for this character" and Discard are disabled; Reset too, because the values are the
 *     start values. One moved slider: all three are enabled.
 *     Every slider has its own button back to the start value, enabled for the moved slider only.
 * [4] The template row offers "Save as template", the own template by its name under "My templates"; the picture button
 *     beside the group tabs carries a symbol and names the open group; the word "Save" alone stands on no button.
 * [5] A draft with a picture's head: "Take the head again" shows, every slider of the head and the skin is disabled, the
 *     body's are not; another head alone is something to save, and Reset (sliders) is not about it. With its texture alone
 *     the face sliders stay on and only the skin tone is off. Without a head nothing of it is disabled.
 * [6] The tabs "Skin" and "Face texture" stand last; both show their ready-made skins of one gender by origin and then by age.
 */
import { execFileSync } from 'node:child_process'
import { existsSync, writeFileSync } from 'node:fs'
import { mkdtemp, rm } from 'node:fs/promises'
import { createRequire } from 'node:module'
import { tmpdir } from 'node:os'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const require_ = createRequire(import.meta.url)
const failures = []
const check = (label, ok, detail = '') => {
  console.log(`${ok ? '  OK  ' : '  FAIL'} ${label}${ok ? '' : `: ${detail}`}`)
  if (!ok) failures.push(label)
}

const dir = await mkdtemp(join(tmpdir(), 'check-body-shape-'))
let render, info
try {
  const own = join(ROOT, '.venv/bin/python')
  const python = process.env.PYTHON || (existsSync(own) ? own : 'python3')
  info = JSON.parse(execFileSync(python, ['-c', [
    'import json', 'from app.core import paths', `paths.init(${JSON.stringify(dir)}); paths.init_instance(${JSON.stringify(dir)})`,
    'from app.core import body_shape',
    'print(json.dumps(body_shape.info({"gender": "female", "age": 34, "height": 168})))',
  ].join('\n')], { cwd: ROOT, env: { ...process.env, PYTHONPATH: ROOT }, encoding: 'utf8' }).trim().split('\n').pop())
  const esbuild = require_(join(ROOT, 'node_modules/esbuild'))
  const at = (rel) => JSON.stringify(join(ROOT, rel))
  const entry = join(dir, 'entry.tsx')
  writeFileSync(entry, [
    `import { renderToStaticMarkup } from 'react-dom/server'`,
    `import { I18nProvider } from ${at('frontend/src/i18n/I18nProvider.tsx')}`,
    `import { ToastProvider } from ${at('frontend/src/lib/Toast.tsx')}`,
    `import { BodyShapePanel } from ${at('frontend/src/tabs/characters/BodyShapePanel.tsx')}`,
    `export const render = (shape, draft, group = shape.groups[0].id) => renderToStaticMarkup(<I18nProvider><ToastProvider>`,
    `  <BodyShapePanel character="demo" shape={shape} draft={draft} group={group} onGroup={() => {}} disabled={false} onDraft={() => {}} onSave={() => {}} />`,
    `</ToastProvider></I18nProvider>)`,
  ].join('\n'))
  const file = join(dir, 'ssr.cjs')
  await esbuild.build({
    entryPoints: [entry], outfile: file, bundle: true, format: 'cjs', platform: 'node', jsx: 'automatic', logLevel: 'silent',
    absWorkingDir: ROOT, nodePaths: [join(ROOT, 'node_modules')], define: { 'process.env.NODE_ENV': '"production"' },
    loader: { '.css': 'empty' },
  });
  ({ render } = require_(file))
} finally {
  await rm(dir, { recursive: true, force: true })
}

const text = (s) => s.replace(/&/g, '&amp;').replace(/'/g, '&#x27;')
const draft = { phenotypes: info.phenotypes, details: info.details, skin: info.skin }
const pages = {}
for (const group of info.groups) {
  const html = pages[group.id] = render(info, draft, group.id)
  const rows = info.sliders.filter((s) => s.group === group.id)
  const missing = rows.filter((s) => !html.includes(`aria-label="${text(s.label)}"`)).map((s) => s.label)
  check(`[1] ${group.label}: ${rows.length} sliders`, !missing.length && html.split('type="range"').length - 1 === rows.length,
    `missing ${missing}`)
  const heads = [...new Set(rows.map((s) => s.section))].filter(Boolean).map((s) => html.indexOf(`>${text(s)}</div>`))
  check(`[1] ${group.label}: headings in order`, heads.every((h, i) => h > 0 && (!i || h > heads[i - 1])), String(heads))
}
for (const [group, parts] of [['eyes', ['>Forehead and eyebrows<', 'Eyebrow colour', '>Eyes</div>', 'Eye colour']],
  ['nose', ['>Nose</div>', '>Cheeks</div>']], ['mouth', ['>Mouth</div>', '>Chin and jaw<']]]) {
  const order = parts.map((s) => pages[group].indexOf(s))
  check(`[2] ${group} from top to bottom, colours at their part`, order.every((h, i) => h > 0 && (!i || h > order[i - 1])), String(order))
}

const button = (html, label) => {
  const m = [...html.matchAll(/<button([^>]*)>([^<]*)<\/button>/g)].find((b) => b[2] === label)
  return m ? (/\sdisabled/.test(m[1]) ? 'off' : 'on') : 'none'
}
const three = (html) => ['Save for this character', 'Discard', 'Reset'].map((b) => button(html, b)).join()
check('[3] unchanged: nothing to save, discard or reset', three(pages.body) === 'off,off,off', three(pages.body))
const moved = render(info, { ...draft, details: { 'nose-hump-incr': 0.5 } })
check('[3] one slider moved: all three', three(moved) === 'on,on,on', three(moved))
const backs = (html) => [...html.matchAll(/<button([^>]*)>↺<\/button>/g)].map((b) => !/\sdisabled/.test(b[1]))
const nose = render(info, { ...draft, details: { 'nose-hump-incr': 0.5 } }, 'nose')
check('[3] every slider its own way back', backs(nose).length === info.sliders.filter((s) => s.group === 'nose').length
  && backs(nose).filter(Boolean).length === 1 && !backs(pages.nose).some(Boolean), String(backs(nose)))
const chest = render(info, draft, 'chest')
const size = info.sliders.find((s) => s.key === 'cupsize')
// value 0.5 lies in the first of five steps, which ends at 0.583: position 0.5 / 0.583 / 5 = 0.1715, shown as 17
check('[3] the chest size stands along its scale', size.scale.length === 6 && info.phenotypes.cupsize === 0.5
  && /min="0" max="1" step="0\.01"[^>]*aria-label="Chest size"[^>]*value="0\.171/.test(chest), chest.slice(chest.indexOf('Chest size'), chest.indexOf('Chest size') + 700))
const withOwn = render({ ...info, own_presets: [{ id: 'a1', name: 'Demo build', ...draft }] }, draft)
check('[4] the template row', withOwn.includes('label="My templates"') && withOwn.includes('<option value="a1">Demo build</option>')
  && button(withOwn, 'Save as template…') === 'on' && /aria-label="“Body” from the picture"[^>]*>🖼️</.test(withOwn)
  && button(withOwn, 'Save') === 'none', 'see the markup')

const worn = { ...draft, head: { id: 'abc', colour: '#a07664', hair: '' } }
const ranges = (html) => [...html.matchAll(/<input([^>]*type="range"[^>]*)>/g)].map((m) => /\sdisabled/.test(m[1]))
const locked = ['head', 'eyes', 'nose', 'mouth', 'skin'].map((g) => ranges(render(info, worn, g)))
check('[5] the head sliders and the skin are off', locked.every((r) => r.length > 0 && r.every(Boolean)), JSON.stringify(locked))
check('[5] the body sliders are on', ranges(render(info, worn, 'body')).every((off) => !off) && ranges(pages.head).every((off) => !off))
const skinOnly = { ...draft, head: { ...worn.head, texture_only: true } }
const free = ['head', 'eyes', 'nose', 'mouth'].map((g) => ranges(render(info, skinOnly, g)))
check('[5] the texture alone: the face sliders stay on, the skin tone is off', free.every((r) => r.length > 0 && r.every((off) => !off))
  && ranges(render(info, skinOnly, 'skin')).every(Boolean), JSON.stringify(free))
check('[5] the texture alone against the whole head: something to save', button(render(info, skinOnly), 'Take the head again') === 'on'
 )
const faces = [{ id: 'young_asian_male', age: 'young', origin: 'asian', gender: 'male', label: 'Natural' },
  { id: 'old_asian_male', age: 'old', origin: 'asian', gender: 'male', label: 'Natural' },
  { id: 'young_african_male', age: 'young', origin: 'african', gender: 'male', label: 'Freckles' },
  { id: 'old_asian_female', age: 'old', origin: 'asian', gender: 'female', label: 'Natural' }]
const withFaces = { ...info, skin_catalog: { ...info.skin_catalog, faces, bodies: faces } }
const facedDraft = { ...draft, skin: { ...draft.skin, face: 'young_asian_male' } }
const ready = render(withFaces, facedDraft, 'face')
const tiles = (html) => [...html.matchAll(/<button[^>]*aria-pressed="(true|false)"[^>]*aria-label="([^"]*: [^"]*)"/g)].map((m) => `${m[2]}${m[1] === 'true' ? '*' : ''}`).join('|')
check('[6] the faces of the worn one\'s gender, by origin and then by age', tiles(ready) === 'African, Young: Freckles|Asian, Young: Natural*|Asian, Old: Natural', tiles(ready))
check('[6] nothing worn: the gender of the body', tiles(render(withFaces, draft, 'face')) === 'Asian, Old: Natural', tiles(render(withFaces, draft, 'face')))
const bodied = render(withFaces, { ...draft, skin: { ...draft.skin, body: 'old_asian_male' } }, 'skin')
check('[6] body skins under the tone sliders', tiles(bodied) === 'African, Young: Freckles|Asian, Young: Natural|Asian, Old: Natural*'
  && ranges(bodied).length === 2 && ranges(bodied).every((off) => !off) && button(bodied, 'Save for this character') === 'on', tiles(bodied))
check('[6] the last tabs', render(info, draft).indexOf('>Skin<') > 0 && render(info, draft).indexOf('>Skin<') < render(info, draft).indexOf('>Face texture<'))
check('[6] the skin tone stays on with a ready-made face', ranges(render(withFaces, facedDraft, 'skin')).every((off) => !off) && button(ready, 'Save for this character') === 'on')
const both = render(withFaces, worn, 'face'), shapeOnly = { ...worn, head: { ...worn.head, shape_only: true } }
check('[5] the head from the picture: every face texture can be picked', ['Painted', 'From the picture'].every((b) => button(both, b) === 'on')
  && !/<button[^>]*\sdisabled[^>]*aria-label="Asian/.test(both))
const pressed = (html) => [...html.matchAll(/<button([^>]*aria-pressed="true"[^>]*)>([^<]*)</g)].map((m) => m[2] || /aria-label="([^"]*)"/.exec(m[1])[1])
  .filter((b) => b !== 'Women' && b !== 'Men').join()
const shapeFaced = render(withFaces, { ...shapeOnly, skin: facedDraft.skin }, 'face')
check('[5] which is worn', pressed(both) === 'Picture,From the picture' && pressed(render(withFaces, shapeOnly, 'face')) === 'Picture,Painted'
  && pressed(shapeFaced) === 'Picture,Asian, Young: Natural', [pressed(both), pressed(render(withFaces, shapeOnly, 'face')), pressed(shapeFaced)].join(' / '))
check('[5] the shape alone: the skin tone counts, the face sliders do not', ranges(render(withFaces, shapeOnly, 'skin')).every((off) => !off)
  && ranges(render(withFaces, shapeOnly, 'nose')).every(Boolean) && button(render(withFaces, shapeOnly), 'Save for this character') === 'on')
check('[5] the head row', button(render(info, worn), 'Take the head again') === 'on' && button(pages.body, 'Take the head again') === 'none'
  && !/<button[^>]*\sdisabled[^>]*aria-label="“Nose/.test(pages.nose) && /<button[^>]*\sdisabled[^>]*aria-label="“Nose/.test(render(info, worn, 'nose'))
  && three(render(info, worn)) === 'on,on,off', three(render(info, worn)))

console.log(failures.length ? `\n${failures.length} FAILED: ${failures.join('; ')}` : '\nOK')
process.exit(failures.length ? 1 : 0)
