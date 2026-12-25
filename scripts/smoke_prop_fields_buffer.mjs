/** Behavioral prop draft regression. Run: node scripts/smoke_prop_fields_buffer.mjs */
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
const { build } = createRequire(new URL('../frontend/package.json', import.meta.url))('esbuild');
const dir = await mkdtemp(join(tmpdir(), 'prop-fields-'));
try {
  const file = join(dir, 'buffer.mjs');
  const props = new URL('../frontend/src/tabs/props/', import.meta.url).pathname;
  await build({ bundle: true, format: 'esm', outfile: file, logLevel: 'silent',
    stdin: { resolveDir: props, contents: "export * from './pendingFields'; export * from './waterDraft'" } });
  const { emptyFields, queueFields, variantTarget, GENERAL_TARGET, toBulkFieldBody,
    applyVariantDraft, dropDeletedVariant, pendingFieldCount, draftValue,
    fieldConflicts, dropPendingField, pendingWater, dropGoneWater, withWaitingWater, waterEdit, waterFields, draftRegions } = await import(`file://${file}`);
  let draft = emptyFields();
  draft = queueFields(draft, variantTarget('uid-b'), { description: 'mine' });
  draft = queueFields(draft, variantTarget('uid-b'), { dims: { height_m: 4 }, markers: [{ id: 'seat', exclude_actions: ['rest'] }] });
  draft = queueFields(draft, GENERAL_TARGET, { actions: [], name: 'Bench' });
  assert.equal(pendingFieldCount(draft), 5);
  assert.equal(draftValue(draft, variantTarget('uid-b'), 'description', 'server'), 'mine');
  const row = (uid, index) => ({ uid, index, dims: { width_m: 2, depth_m: 2, height_m: 2 },
    dims_estimated: true, description: 'server', ground_offset_m: 0, markers: [], seasons: [] });
  const shown = applyVariantDraft([row('uid-b', 0), row('uid-c', 1)], draft);
  assert.equal(shown[0].description, 'mine');
  assert.equal(shown[0].dims.height_m, 4);
  assert.equal(shown[0].dims.width_m, 2);
  assert.equal(shown[1].description, 'server');
  draft = dropDeletedVariant(draft, 'uid-a');
  assert.deepEqual(toBulkFieldBody(draft, 'revision-1'), {
    base_revision: 'revision-1', actions: [], general: { name: 'Bench' },
    variants: { 'uid-b': { description: 'mine', dims: { height_m: 4 }, markers: [{ id: 'seat', exclude_actions: ['rest'] }] } },
  });
  draft = dropDeletedVariant(draft, 'uid-b');
  assert.equal(applyVariantDraft([row('uid-new', 0)], draft)[0].description, 'server');
  assert.deepEqual(toBulkFieldBody(emptyFields(), 'revision-2'), { base_revision: 'revision-2' });
  const base = new Map([
    [GENERAL_TARGET, { mount: { value: '', suggested: false }, name: 'Bench', actions: [] }],
    [variantTarget('uid-b'), { dims: row('uid-b', 0).dims, description: 'server', markers: [] }],
  ]);
  const filesOnly = new Map(base);
  draft = queueFields(emptyFields(), GENERAL_TARGET, { mount: 'wall' });
  draft = queueFields(draft, variantTarget('uid-b'), { description: 'mine', markers: [] });
  assert.deepEqual(fieldConflicts(draft, base, filesOnly), []);
  const classified = new Map(filesOnly);
  classified.set(GENERAL_TARGET, { ...base.get(GENERAL_TARGET), mount: { value: 'floor', suggested: true } });
  assert.deepEqual(fieldConflicts(draft, base, classified).map(({ target, field }) => [target, field]),
    [[GENERAL_TARGET, 'mount']]);
  assert.equal(draftValue(draft, GENERAL_TARGET, 'mount', ''), 'wall');
  const changedVariant = new Map(classified);
  changedVariant.set(variantTarget('uid-b'), { ...base.get(variantTarget('uid-b')), description: 'theirs' });
  assert.deepEqual(fieldConflicts(draft, base, changedVariant).map(({ field }) => field), ['mount', 'description']);
  const reordered = new Map([...base].reverse());
  assert.deepEqual(fieldConflicts(draft, base, reordered), []);
  const removed = new Map(base);
  removed.delete(variantTarget('uid-b'));
  assert.deepEqual(fieldConflicts(draft, base, removed).map(({ field, missing }) => [field, missing]),
    [['description', true], ['markers', true]]);
  draft = dropPendingField(draft, variantTarget('uid-b'), 'description');
  assert.deepEqual(toBulkFieldBody(draft, 'new-revision').variants, { 'uid-b': { markers: [] } });
  assert.equal(draftValue(draft, GENERAL_TARGET, 'mount', ''), 'wall');
  draft = dropPendingField(draft, variantTarget('uid-b'), 'markers');
  assert.equal(draft.has(variantTarget('uid-b')), false);
  const resized = new Map(base);
  resized.set(variantTarget('uid-b'), { ...base.get(variantTarget('uid-b')), dims: { width_m: 3, height_m: 3, depth_m: 3 } });
  const descriptionOnly = queueFields(emptyFields(), variantTarget('uid-b'), { description: 'mine' });
  assert.deepEqual(fieldConflicts(descriptionOnly, base, resized), []);
  const actionDraft = queueFields(emptyFields(), GENERAL_TARGET, { actions: [{ id: 'local' }] });
  const remoteActions = new Map(base);
  remoteActions.set(GENERAL_TARGET, { ...base.get(GENERAL_TARGET), actions: [{ id: 'remote' }] });
  assert.deepEqual(fieldConflicts(actionDraft, base, remoteActions).map(({ field, local, server }) => ({ field, local, server })),
    [{ field: 'actions', local: [{ id: 'local' }], server: [{ id: 'remote' }] }]);
  assert.deepEqual(toBulkFieldBody(actionDraft, 'accepted-revision').actions, [{ id: 'local' }]);
  // Active text controls pin their canonical field on the first change,
  // before blur. Even an incomplete numeric string keeps this old baseline.
  let typing = queueFields(emptyFields(), variantTarget('uid-b'), {
    dims: base.get(variantTarget('uid-b')).dims,
    description: 'currently typing',
    face_targets: { target_faces_high: 10000, target_faces_low: null },
  });
  const typingBase = new Map(base);
  typingBase.set(variantTarget('uid-b'), { ...typingBase.get(variantTarget('uid-b')),
    face_targets: { target_faces_high: 10000, target_faces_low: null } });
  const background = new Map(typingBase);
  background.set(variantTarget('uid-b'), { ...background.get(variantTarget('uid-b')),
    dims: { width_m: 4, depth_m: 4, height_m: 4 }, description: 'remote author',
    face_targets: { target_faces_high: 20000, target_faces_low: null } });
  assert.deepEqual(fieldConflicts(typing, typingBase, background).map(({ field }) => field),
    ['dims', 'description', 'face_targets']);
  assert.deepEqual(toBulkFieldBody(typing, 'old-base').variants['uid-b'].dims,
    base.get(variantTarget('uid-b')).dims);
  // Orientation, on/off, pane looks and water wait with the rest. An edit back to the stored value is no edit: counted by
  // hand below. Water r1: level 0.5 over bed 0.2, 2 m per model unit -> depth 0.6 m; at level 0.7 it is (0.7 - 0.2) * 2 = 1.
  const look = { preset: 'pool', tint: '#3aa7c4', clarity: 0.75 };
  const region = { id: 'r1', enabled: true, look, level: 0.5, bed: 0.2, depth_m: 0.6 };
  const b = variantTarget('uid-b');
  const stored = { active: true, area_defaults: {}, rotation: { x: 0, y: 0, z: 0 }, ...waterFields({ regions: [region] }) };
  const put = (buf, patch) => queueFields(buf, b, patch, stored);
  let files = put(emptyFields(), { rotation: { x: 0, y: 90, z: 0 } });
  files = put(files, { active: false });
  files = put(files, { area_defaults: { glass_1: { preset: 'mirror' } } });
  files = put(files, waterEdit('r1', { level: 0.7 }));
  assert.equal(pendingFieldCount(files), 4);
  assert.deepEqual(toBulkFieldBody(files, 'r').variants, { 'uid-b': { rotation: { x: 0, y: 90, z: 0 }, active: false,
    area_defaults: { glass_1: { preset: 'mirror' } }, water: [{ id: 'r1', level: 0.7 }] } });
  const [turned] = applyVariantDraft([{ ...row('uid-b', 0), active: true, rotation: stored.rotation }], files);
  assert.deepEqual([turned.rotation.y, turned.active, Object.keys(turned).some((key) => key.startsWith('water'))], [90, false, false]);
  const [wet] = draftRegions({ regions: [region] }, pendingWater(files, 'uid-b'), 2);
  assert.deepEqual([wet.level, +wet.depth_m.toFixed(6)], [0.7, 1]);
  files = put(files, { rotation: { z: 0, y: 0, x: 0 }, active: true, area_defaults: {} });
  files = put(files, waterEdit('r1', { look: { ...look } }));
  assert.equal(pendingFieldCount(files), 1);
  // Detecting again renumbered the areas: r1 is gone, its edit goes too, any other stays.
  files = put(files, { active: false });
  // While its water file is stale the empty list says nothing: both edits stay (2 fields).
  const before = new Map([[b, stored]]), empty = new Map([[b, { active: true }]]);
  const waiting = withWaitingWater(empty, before, ['uid-b']);
  assert.deepEqual([pendingFieldCount(dropGoneWater(files, waiting)), fieldConflicts(files, before, waiting).length], [2, 0]);
  assert.equal(fieldConflicts(files, before, empty).length, 1);
  files = dropGoneWater(files, new Map([[b, { active: true }]]));
  assert.deepEqual(toBulkFieldBody(files, 'r').variants, { 'uid-b': { active: false } });
  files = put(files, { active: true });
  assert.equal(files.size, 0);
  // The same edit over another mesh is a conflict although the stored values are equal.
  const onMesh = (name) => new Map([[b, { rotation: { file: name, value: stored.rotation } }]]);
  const turn = put(emptyFields(), { rotation: { x: 0, y: 90, z: 0 } });
  assert.equal(fieldConflicts(turn, onMesh('a.glb'), onMesh('a.glb')).length, 0);
  assert.equal(fieldConflicts(turn, onMesh('a.glb'), onMesh('b.glb')).length, 1);
  console.log('PASS: merged fields, actions/exclusions, stable UUIDs, disjoint rebase and explicit overlap resolution');
} finally { await rm(dir, { recursive: true, force: true }); }
