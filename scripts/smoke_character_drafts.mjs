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
} finally {
  await rm(dir, { recursive: true, force: true });
}
if (failed) { console.error('FAILED ' + failed); process.exit(1); }
console.log('PASS smoke_character_drafts (' + passed + ')');
