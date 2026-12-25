#!/usr/bin/env node
/**
 * Smoke: the drafts of the character editor's boxes and what the one Save of each sends.
 *
 * Usage:  node scripts/smoke_character_drafts.mjs      (no server)
 *
 * EXPECTED, DERIVED BY HAND
 * FACE (faceDraft.ts). Stored: rigger "", source face, no switches, face values at their defaults.
 *   Skin colour correction edited to 0.4, then the source set to front, then the status is read again (a new object with
 *   the same values, or with the cleanup switched on by somebody else)
 *     -> both edits stand; the cleanup that nobody edited follows. (Before, the source was stored at once and its reload
 *        put the stored slider values back.)
 *   Save -> ONE request {face_source: "front", face_photo: {… skin_recolor 0.4 …}}; the rigger is not sent.
 *   Rigger alone -> its own request alone; refused -> the save throws. Rigger and source, the rigger refused -> the source
 *   is stored, exactly the rigger failed.
 *   Rigger, source and the two switches decide the next run; a face value does not.
 * EXTENSION BOX (extensionDraft.ts). One group P (controls gain, bounce, weight; defaults gain 0.5), stored override gain 0.8.
 *   Enabled off, Bounce 1.2, gain back to its default 0.5 -> {P: {enabled: false, motion: {gain: null, bounce: 1.2}}}; that
 *   needs a rebuild, the motion part alone does not. "0.80" typed over 0.8 -> nothing to send. A field the group does not
 *   declare (zeta) is never sent. Without the sliders (the 3D tab holds them beside the viewer) the draft has no bounce, so
 *   a save cannot put an old one back.
 * HAIRSTYLE (hairstyleDraft.ts). Stored: hairdeck, "a bun", forward +10 mm, tilt automatic (the fit solved 4 deg), colour
 *   #112233, stiffness 1.
 *   Tilt dragged to 6, then the mode set to haar, then the state is read again (a new object, the text changed meanwhile)
 *     -> both edits stand, the text follows. (Before, the mode was stored at once and its reload dropped the drag.)
 *   Save -> {mode: "haar", placement: {tilt_deg: 6}}: the untouched forward shift is not sent.
 *   Every "Automatic" -> the fields only: {placement: {forward_m: null}, colour: "", cut: all null}.
 *   Preview: tilt 6 with the stored forward 0.01, width 1, up 0; an untouched colour, cut and stiffness show nothing.
 *   Automatic colour previews the profile's #5c3b26. The automatic tilt is known (the fit solved it), the one of a fit made
 *   with a manual tilt is not.
 *   What is said: body worn "Build makes it"; no step due "nothing is due"; hairdeck and fit due "Now due: …".
 * SHOE (footwearDraft.ts). Stored: cap 1.10 (the default), width and length auto, not moved.
 *   Cap 1.05, length 4 and forward 3 mm -> ONE body {width_cap: 1.05, allowance: {length: 4}, manual: {… 3 …}}; the width
 *   nobody touched is not sent. The re-fit follows for length or position, not for the cap alone. No item yet -> defaults.
 * SHEET (pendingFields.ts). Stored home: place A, room 2; the skill `ride` has range 5 and night false.
 *   Home B with no room, then range 9, night on and night off again -> "Save (2)": home counts once, night is back at its stored
 *   value. Body: home {B, ''} (always both keys) and skills {ride: {range: 9}}. Home back to A/2 -> nothing of it is pending.
 *   Both sent, range typed to 11 while the save runs, home stored and the skill too -> only range 11 stays pending; the skill
 *   refused -> range stays, home is gone.
 *   A number field left as it was entered keeps its value, an empty one too (before: 0, and the sheet was unsaved); emptied
 *   -> 0; 2.7 in an int field -> 2.
 */
import { mkdtemp, rm, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = fileURLToPath(new URL('..', import.meta.url));
const esbuild = createRequire(join(ROOT, 'frontend/package.json'))('esbuild');
const dir = await mkdtemp(join(tmpdir(), 'character-drafts-'));
let failed = 0;
let passed = 0;
function eq(label, got, want) {
  const sorted = (v) => JSON.stringify(v, (_, x) => (x && typeof x === 'object' && !Array.isArray(x)
    ? Object.fromEntries(Object.entries(x).sort()) : x));
  if (sorted(got) === sorted(want)) { passed += 1; return; }
  failed += 1;
  console.error('FAIL ' + label + ': got ' + sorted(got) + ', want ' + sorted(want));
}
/** What `run(send)` did: the requests, the refused fields, the error it threw. */
async function sentBy(run, refuse = () => false) {
  const sent = [];
  const send = (name) => async (body) => { sent.push([name, body]); if (refuse(name)) throw new Error('refused'); };
  try {
    const result = await run(send);
    return [sent, result.failed ?? [], null];
  } catch (e) {
    return [sent, [], e.message];
  }
}
try {
  const entry = join(dir, 'entry.ts');
  const from = (path) => JSON.stringify(join(ROOT, 'frontend/src', path));
  await writeFile(entry, [
    'export * from ' + from('lib/recordDraft.ts'),
    'export * from ' + from('tabs/characters/faceDraft.ts'),
    'export * from ' + from('tabs/characters/extensionDraft.ts'),
    'export * from ' + from('tabs/characters/hairstyleDraft.ts'),
    'export * from ' + from('tabs/characters/footwearDraft.ts'),
    'export * from ' + from('tabs/characters/pendingFields.ts'),
  ].join('\n'));
  const outfile = join(dir, 'drafts.mjs');
  await esbuild.build({ entryPoints: [entry], outfile, bundle: true, format: 'esm', platform: 'neutral', logLevel: 'silent',
    absWorkingDir: ROOT });
  const m = await import('file://' + outfile);

  // ── face ──────────────────────────────────────────────────────────────────
  const status = (options = {}, pick = '') => ({ options, rigger: { pick } });
  const stored = m.faceDraftOf(status());
  let face = m.openRecord('a', stored, stored);
  const photo = { ...stored.photo, skin_recolor: 0.4 };
  face = m.setFields(face, { photo });
  face = m.setFields(face, { source: 'front' });
  const again = m.faceDraftOf(status({ face_cleanup: true }));
  face = m.syncRecord(face, 'a', again, again);
  eq('face: a reload keeps the sliders and the source', face.draft, { ...stored, photo, source: 'front', cleanup: true });
  const save = (changed) => (send) => m.saveFaceDraft(changed, { options: send('options'), rigger: send('rigger') });
  eq('face: one request', await sentBy(save(m.changedFields(face))),
    [[['options', { face_source: 'front', face_photo: photo }]], [], null]);
  eq('face: the rigger alone', await sentBy(save({ rigger: 'r1' })), [[['rigger', 'r1']], [], null]);
  eq('face: … refused', await sentBy(save({ rigger: 'r1' }), () => true), [[['rigger', 'r1']], [], 'refused']);
  eq('face: rigger refused after the options', await sentBy(save({ rigger: '', source: 'face' }), (name) => name === 'rigger'),
    [[['options', { face_source: 'face' }], ['rigger', '']], ['rigger'], null]);
  eq('face: decides the next run', [{ rigger: 'r1' }, { source: 'front' }, { cleanup: true }, { beforeRig: true }, { photo }]
    .map((patch) => m.decidesRun({ ...stored, ...patch }, stored)), [true, true, true, true, false]);

  // ── extension box ─────────────────────────────────────────────────────────
  const source = { groups: [{ id: 'P', controls: ['gain', 'bounce', 'weight'] }], switches: {}, sliders: true,
    motionDefaults: { P: { gain: 0.5, zeta: 0.3 } }, motionOverrides: { P: { gain: 0.8 } } };
  const box = m.extensionBoxDraft(source);
  eq('box: draft', box, { 'enabled:P': true, 'flip:P': false, 'motion:P': { gain: '0.8', zeta: '0.3', bounce: '1', weight: '1' } });
  const motion = (patch) => ({ 'motion:P': { ...box['motion:P'], ...patch } });
  const changes = m.extensionBoxChanges({ 'enabled:P': false, ...motion({ gain: '0.5', bounce: '1.2' }) }, box, source);
  eq('box: one save', changes, { P: { enabled: false, motion: { gain: null, bounce: 1.2 } } });
  eq('box: needs a rebuild', [m.needsRebuild(changes), m.needsRebuild({ P: { motion: { gain: 1 } } })], [true, false]);
  eq('box: the same number', m.extensionBoxChanges(motion({ gain: '0.80' }), box, source), {});
  eq('box: an undeclared field', m.extensionBoxChanges(motion({ zeta: '0.4' }), box, source), {});
  eq('box: without sliders', Object.keys(m.extensionBoxDraft({ ...source, sliders: false })['motion:P']), ['gain', 'zeta']);

  // ── hairstyle ─────────────────────────────────────────────────────────────
  const hd = { colour: { target: '#112233', auto: '#000000', profile: { name: 'brown', hex: '#5c3b26' } },
    placement: { forward_m: 0.01, tilt_deg: null, width_scale: null, up_m: null, default_forward_m: 0.006,
      fitted: { forward_m: 0.01, forward_source: 'manual', tilt_deg: 4, tilt_source: 'auto', width_scale: 1 } },
    chains: { swing: true, stiffness: 1 } };
  const hair = { method: 'hairdeck', description: 'a bun', hairdeck: hd };
  const worn = m.hairstyleDraftOf(hair);
  let style = m.openRecord('h', worn, worn);
  style = m.setFields(style, { tilt_deg: 6 });
  style = m.setFields(style, { mode: 'haar' });
  const later = m.hairstyleDraftOf({ ...hair, description: 'a braid' });
  style = m.syncRecord(style, 'h', later, later);
  eq('hair: a reload keeps the drag and the mode', style.draft, { ...worn, tilt_deg: 6, mode: 'haar', text: 'a braid' });
  eq('hair: one save', m.hairstyleBody(m.changedFields(style)), { mode: 'haar', placement: { tilt_deg: 6 } });
  eq('hair: automatic', m.hairstyleBody({ forward_m: null, colour: '', cut: {} }),
    { placement: { forward_m: null }, colour: '', cut: { max_cm: null, at: null, ends_cm: null } });
  eq('hair: preview', m.hairDrafts({ ...worn, tilt_deg: 6 }, worn, hd),
    { placement: { forward_m: 0.01, tilt_deg: 6, width_scale: 1, up_m: 0 }, colour: null, stiffness: null, cut: null });
  eq('hair: automatic colour', m.hairDrafts({ ...worn, colour: '' }, worn, hd).colour, '#5c3b26');
  eq('hair: automatic tilt known', [hd.placement, { ...hd.placement, fitted: { tilt_source: 'manual' } }]
    .map((p) => m.automaticKnown('tilt_deg', p)), [true, false]);
  const say = (run, mode, isWorn) => m.hairstyleSavedText(run, mode, isWorn, (s) => s);
  eq('hair: said', [say(null, 'body', true), say({ steps: [], hub_jobs: 0 }, 'hairdeck', true),
    say({ steps: ['hairdeck', 'fit'], hub_jobs: 1 }, 'hairdeck', true).startsWith('Saved — nothing ran. Now due: ')],
    ['Saved — nothing ran; the Figure tab’s Build makes it.', 'Saved — nothing ran, nothing is due.', true]);

  // ── shoe ──────────────────────────────────────────────────────────────────
  const none = { offset_mm: [0, 0, 0], rotate_deg: [0, 0, 0], scale_pct: 0 };
  const shoe = m.footwearDraftOf({ width_cap: 1.1, allowance: { settings: { width: 'auto', length: 'auto' }, manual: none } });
  eq('shoe: draft', [shoe, m.footwearDraftOf(null)], Array(2).fill({ widthCap: 1.1, width: 'auto', length: 'auto', manual: none }));
  const manual = { ...none, offset_mm: [3, 0, 0] };
  const edited = m.changedFields(m.setFields(m.openRecord('s', shoe, shoe), { widthCap: 1.05, length: 4, manual }));
  eq('shoe: one body', m.footwearBody(edited), { width_cap: 1.05, allowance: { length: 4 }, manual });
  eq('shoe: re-fits', [{ widthCap: 1.05 }, { length: 4 }, { manual }].map((c) => m.refitsAfterSave(c)), [false, true, true]);

  // ── sheet ─────────────────────────────────────────────────────────────────
  const at = (home_location, home_room) => ({ home_location, home_room });
  const ride = { range: 5, night: false }, target = m.skillTarget('ride');
  let sheet = m.queueHome(m.emptyFields(), at('B', ''), at('A', '2'));
  sheet = m.queueAgainst(sheet, target, { range: 9 }, ride);
  sheet = m.queueAgainst(sheet, target, { night: true }, ride);
  eq('sheet: three', m.pendingFieldCount(sheet), 3);
  sheet = m.queueAgainst(sheet, target, { night: false }, ride);
  eq('sheet: two', [m.pendingFieldCount(sheet), m.toSaveBody(sheet)], [2, { home: at('B', ''), skills: { ride: { range: 9 } } }]);
  eq('sheet: home back', m.toSaveBody(m.queueHome(sheet, at('A', '2'), at('A', '2'))), { skills: { ride: { range: 9 } } });
  const typed = m.queueAgainst(sheet, target, { range: 11 }, ride);
  eq('sheet: typed during the save', m.toSaveBody(m.dropSaved(typed, sheet, ['home', target])), { skills: { ride: { range: 11 } } });
  const left = (type, text, was, value) => m.numberOnLeave(type, text, { text: was, value });
  eq('sheet: a number field is left', [left('int', '', '', undefined), left('int', '', '5', 5), left('int', '2.7', '5', 5), left('float', '2.7', '', null)],
    [undefined, 0, 2, 2.7]);
  eq('sheet: left untouched and empty, nothing is pending',
    m.pendingFieldCount(m.queueAgainst(m.emptyFields(), target, { limit: left('int', '', '', null) }, { limit: null })), 0);
  eq('sheet: the skill refused', m.toSaveBody(m.dropSaved(sheet, sheet, ['home'])), { skills: { ride: { range: 9 } } });
} finally {
  await rm(dir, { recursive: true, force: true });
}
if (failed) { console.error('FAILED ' + failed); process.exit(1); }
console.log('PASS smoke_character_drafts (' + passed + ')');
