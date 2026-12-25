/**
 * The Library's status rules (Ruling A110 phase 4, frontend/src/tabs/poses/clipStatus.ts), pinned by hand:
 *
 *   lamp per file (D3): has_sidecar false → grey; orientation.checked set → green; else yellow.
 *   lamp per kind: the weakest of its non-B files; no file → grey.
 *     pair  [a: checked, b: no check]        → green  (B follows A, the dials act on A)
 *     solo  [checked, unchecked variant]     → yellow
 *     solo  [checked, no sidecar]            → grey
 *   set letters: '' → n, female → f, male → m, animal → a.
 *   finale kinds (server finale_kinds_of + _finale_files): poses playing "sit" name finales
 *     "sit-up" (own), "sit-climax" (derived, finale_animation empty), "sit" (itself → dropped),
 *     "sit-up" again (deduped); files: sit-up in neutral/free, sit-climax only in male/free
 *     → editing neutral/free gives ["sit-up"]; editing male/free gives ["sit-climax"].
 *   save steps: the order bake, shift, heights, finales, check | clear-check;
 *     finales only when something is written; a stored check is cleared by a bake or shift that
 *     carries no green check (the server clears on every orient write), never by heights alone.
 *     The clip's settings (contacts, bend limits, ranges, marks, files) follow the pivot and touch no finale.
 *   place check: a green readout with "Real heights" on belongs to two characters, not to the clip → none; the check stored
 *     already (same prop and places) is neither written nor announced again, unless a bake, shift or height came with it.
 *   file draft of a kind in one set (loop off, no count, genders A = man, B = woman stored):
 *     loop on + "3" → {loop: true, loop_count: 3}; the same values as stored → nothing; "0", "2.5" → refused;
 *     a count on a clip that is neither looped nor a finale has no field → not sent; a looped clip with 3 emptied → null
 *     (endless); one gender of two, or both the same → refused; both cleared → null.
 *   save writes (review 12#3): the requests run in order and stop at the first failure; `applied`
 *     names those that went through, so the caller clears exactly their drafts. The orient write is a
 *     DELTA (server: the sidecar's angles add up), so after "orient ok, heights PATCH 502" applied must
 *     be ['orient'] — the old Save cleared the dials only after all three succeeded, so a retry baked the
 *     same yaw a second time (30° → 60°). orient failing → [] and the PATCH is never sent;
 *     heights ok, check failing → ['heights']; no writes → [] without an error.
 *
 * Usage: node scripts/smoke_clip_library_status.mjs   (no server, no world; bundles the module with esbuild)
 */
import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const ROOT = resolve(fileURLToPath(new URL('.', import.meta.url)), '..')
let failures = 0
const check = (label, got, want) => {
  const ok = JSON.stringify(got) === JSON.stringify(want)
  console.log(`  ${ok ? 'OK  ' : 'FAIL'} ${label}${ok ? '' : ` — got ${JSON.stringify(got)}, want ${JSON.stringify(want)}`}`)
  if (!ok) failures++
}

const dir = await mkdtemp(join(tmpdir(), 'clip-status-'))
try {
  const esbuild = await import(join(ROOT, 'node_modules/esbuild/lib/main.js'))
  const built = await esbuild.build({
    entryPoints: [join(ROOT, 'frontend/src/tabs/poses/clipStatus.ts')],
    bundle: true, platform: 'node', format: 'esm', write: false, logLevel: 'error',
  })
  const file = join(dir, 'status.mjs')
  await writeFile(file, built.outputFiles[0].text, 'utf8')
  const S = await import(`file://${file}`)

  const CK = { at: '2026-11-16T10:00:00Z', prop: 'bench', place: 'A', dyaw: 1, dpos: 1 }
  console.log('[1] lamp per file')
  check('no sidecar → grey', S.clipLamp({ has_sidecar: false, orientation: { checked: CK } }), 'grey')
  check('checked → green', S.clipLamp({ has_sidecar: true, orientation: { checked: CK } }), 'green')
  check('sidecar, no check → yellow', S.clipLamp({ has_sidecar: true, orientation: {} }), 'yellow')
  check('sidecar, checked null → yellow', S.clipLamp({ has_sidecar: true, orientation: { checked: null } }), 'yellow')

  console.log('[2] lamp per kind')
  check('pair, A checked, B not → green', S.kindLamp([
    { role: 'a', has_sidecar: true, orientation: { checked: CK } }, { role: 'b', has_sidecar: true }]), 'green')
  check('solo, one variant unchecked → yellow', S.kindLamp([
    { has_sidecar: true, orientation: { checked: CK } }, { has_sidecar: true }]), 'yellow')
  check('solo, one without sidecar → grey', S.kindLamp([
    { has_sidecar: true, orientation: { checked: CK } }, { has_sidecar: false }]), 'grey')
  check('no file → grey', S.kindLamp([]), 'grey')

  console.log('[3] set letters')
  check('n f m a', ['', 'female', 'male', 'animal'].map(S.setLetter), ['n', 'f', 'm', 'a'])

  console.log('[4] finale kinds')
  const poses = [
    { animation: 'sit', finale_animation: 'sit-up' },
    { animation: 'sit', finale_animation: '', finale_auto: 'sit-climax' },
    { animation: 'sit', finale_animation: 'sit' },
    { animation: 'sit', finale_animation: 'Sit-Up' },
    { animation: 'lie', finale_animation: 'lie-up' },
  ]
  const clips = [
    { kind: 'sit-up', set: '', library: 'free' },
    { kind: 'sit-climax', set: 'male', library: 'free' },
    { kind: 'lie-up', set: '', library: 'free' },
  ]
  check('neutral/free', S.finaleKinds(poses, 'sit', { set: '', library: 'free' }, clips), ['sit-up'])
  check('male/free', S.finaleKinds(poses, 'sit', { set: 'male', library: 'free' }, clips), ['sit-climax'])
  check('neutral/licensed', S.finaleKinds(poses, 'sit', { set: '', library: 'licensed' }, clips), [])

  console.log('[5] save steps')
  const base = { bake: false, shift: false, heights: false, finales: 0, greenCheck: false, savedCheck: false }
  check('nothing', S.saveSteps(base), [])
  check('check only', S.saveSteps({ ...base, greenCheck: true }), ['check'])
  check('everything, green', S.saveSteps({ bake: true, shift: true, heights: true, finales: 2, greenCheck: true, savedCheck: true }),
    ['bake', 'shift', 'heights', 'finales', 'check'])
  check('bake over a stored check, not green', S.saveSteps({ ...base, bake: true, savedCheck: true }), ['bake', 'clear-check'])
  check('shift over a stored check', S.saveSteps({ ...base, shift: true, savedCheck: true, finales: 1 }), ['shift', 'finales', 'clear-check'])
  check('heights only keep the check', S.saveSteps({ ...base, heights: true, savedCheck: true }), ['heights'])
  check('finales alone write nothing', S.saveSteps({ ...base, finales: 3 }), [])

  check('settings after the pivot, before the check, no finale', S.saveSteps({ ...base, pivot: true, settings: true, finales: 2, greenCheck: true }),
    ['pivot', 'settings', 'check'])

  console.log('[5a] the place check a Save stores')
  const read = { prop: 'bench', places: 'A+B', allGreen: true, worstYaw: 1.234, worstPos: 0.5 }
  const green = { prop: 'bench', place: 'A+B', dyaw: 1.23, dpos: 0.5 }
  check('green → the check', S.placeCheckOf(read, false), green)
  check('green with "Real heights" on, one figure off, no readout → none',
    [S.placeCheckOf(read, true), S.placeCheckOf({ ...read, allGreen: false }, false), S.placeCheckOf(null, false)], [null, null, null])
  check('stored: a new one, another place, after a new measurement; not the same one again, not none',
    [S.storesCheck(green, null, false), S.storesCheck(green, { ...CK, place: 'A' }, false), S.storesCheck(green, { ...CK, place: 'A+B' }, true),
      S.storesCheck(green, { ...CK, place: 'A+B' }, false), S.storesCheck(null, null, true)], [true, true, true, false, false])
  const library = await readFile(join(ROOT, 'frontend/src/tabs/poses/ClipLibrary.tsx'), 'utf8')
  check('the Library takes its check from there, and writes and announces it on one condition',
    [library.includes('placeCheckOf(placeReadout, realHeights)'), library.includes('allGreen'),
      library.includes('greenCheck: unsaved && writesCheck'), library.includes('if (!orientDirty && writesCheck)')], [true, false, true, true])

  console.log('[5b] file drafts')
  const pair = { loop: false, loop_count: null, role_gender: { a: 'male', b: 'female' } }
  const change = (draft, clip = pair, finale = false) => S.fileChange(draft, clip, ['a', 'b'], finale)
  check('loop and repeats', change({ loop: true, loop_count: '3' }), { body: { loop: true, loop_count: 3 }, valid: true })
  check('as stored', change({ loop: false, loop_count: '', role_gender: { a: 'male', b: 'female' } }), { body: null, valid: true })
  check('refused counts', ['0', '2.5'].map((n) => change({ loop: true, loop_count: n }).valid), [false, false])
  check('no field, not sent', change({ loop_count: '3' }), { body: null, valid: true })
  check('plays as a finale', change({ loop_count: '3' }, pair, true).body, { loop_count: 3 })
  check('emptied', change({ loop_count: '' }, { loop: true, loop_count: 3 }).body, { loop_count: null })
  check('genders', [{ a: 'male', b: '' }, { a: 'male', b: 'male' }, {}].map((g) => change({ role_gender: g })),
    [{ body: { role_gender: { a: 'male', b: '' } }, valid: false }, { body: { role_gender: { a: 'male', b: 'male' } }, valid: false },
      { body: { role_gender: null }, valid: true }])

  console.log('[6] save writes (which drafts were applied)')
  const calls = []
  const ok = (name) => async () => { calls.push(name) }
  const bad = (name) => async () => { calls.push(name); throw new Error(`${name} 502`) }
  let r = await S.runSaveWrites([['orient', ok('orient')], ['heights', ok('heights')]])
  check('all through → both applied, no error', [r.applied, r.error], [['orient', 'heights'], null])
  calls.length = 0
  r = await S.runSaveWrites([['orient', ok('orient')], ['heights', bad('heights')], ['check', ok('check')]])
  check('PATCH fails after the bake → orient applied (its draft is cleared), stops there',
    [r.applied, r.error?.message, calls], [['orient'], 'heights 502', ['orient', 'heights']])
  calls.length = 0
  r = await S.runSaveWrites([['orient', bad('orient')], ['heights', ok('heights')]])
  check('bake fails → nothing applied, heights not sent', [r.applied, r.error?.message, calls],
    [[], 'orient 502', ['orient']])
  r = await S.runSaveWrites([['heights', ok('heights')], ['check', bad('check')]])
  check('check alone fails after heights → heights applied', r.applied, ['heights'])
  r = await S.runSaveWrites([])
  check('nothing to write', [r.applied, r.error], [[], null])
} finally {
  await rm(dir, { recursive: true, force: true })
}
console.log(failures ? `FAILED: ${failures}` : 'all OK')
process.exit(failures ? 1 : 0)
