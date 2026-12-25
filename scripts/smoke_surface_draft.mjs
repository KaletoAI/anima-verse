#!/usr/bin/env node
/**
 * Smoke: the draft of one surface kind and what its one Save sends (frontend/src/tabs/map/surfaceDraft.ts).
 *
 * Usage:  node scripts/smoke_surface_draft.mjs      (no server)
 *
 * EXPECTED, DERIVED BY HAND from CLASS_DEFAULTS / CLASS_DIALS (surfaceTypes.ts)
 *   Stored: name "Lake", no description, water {tint #112233, roughness 0.2}, relief, a.png 4 m, b.png 2 m
 *     -> the draft holds "size:a.png" "4" and "size:b.png" "2".
 *   Class switches of that water:
 *     -> gloss: tint and roughness are in both classes and stay (#112233, 0.2); map_strength 1 and metalness 0.05 are
 *        gloss's own start; wave_m, speed, … do not come along
 *     -> glow, edited nothing, then back to water: the stored material, so nothing is unsaved
 *     -> matte: null. matte -> gloss on a kind stored as matte: gloss's defaults with its tint #ffffff
 *   Off without a choice: water, ice, glow. Not: gloss, matte.
 *   Sizes: "0", "-1", "", "abc", "100.5" -> refused here; "0.5", "100" -> taken (the server's limits).
 *   Save of {name, material: null, a.png "6", b.png "3"}: three requests, in this order: /meta {name, material: {class:
 *     "matte"}} (null would mean "not sent"), /size a.png 6, /size b.png 3. When /size b.png is refused, exactly that
 *     field failed. When /meta is refused, name and material failed and both sizes are stored. A size "0" is not sent.
 */
import { mkdtemp, rm } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = fileURLToPath(new URL('..', import.meta.url));
const esbuild = createRequire(join(ROOT, 'frontend/package.json'))('esbuild');
const dir = await mkdtemp(join(tmpdir(), 'surface-draft-'));
let failed = 0;
let passed = 0;
function eq(label, got, want) {
  const sorted = (v) => JSON.stringify(v, (_, x) => (x && typeof x === 'object' && !Array.isArray(x)
    ? Object.fromEntries(Object.entries(x).sort()) : x));
  if (sorted(got) === sorted(want)) { passed += 1; return; }
  failed += 1;
  console.error('FAIL ' + label + ': got ' + sorted(got) + ', want ' + sorted(want));
}
try {
  const outfile = join(dir, 'draft.mjs');
  await esbuild.build({ entryPoints: [join(ROOT, 'frontend/src/tabs/map/surfaceDraft.ts')], outfile, bundle: true,
    format: 'esm', platform: 'neutral', logLevel: 'silent', absWorkingDir: ROOT });
  const { surfaceDraftOf, materialOfClass, pbrForcedOff, saveSurfaceDraft, sizeOf } = await import('file://' + outfile);

  const water = { class: 'water', tint: '#112233', roughness: 0.2 };
  const version = (filename, size_m) => ({ filename, size_m });
  eq('draft', surfaceDraftOf({ kind: 'lake', name: 'Lake', material: water, versions: [version('a.png', 4), version('b.png', 2)] }),
    { name: 'Lake', description: '', material: water, pbr: 'relief', 'size:a.png': '4', 'size:b.png': '2' });

  eq('water -> gloss', materialOfClass('gloss', water, water),
    { class: 'gloss', tint: '#112233', roughness: 0.2, map_strength: 1, metalness: 0.05 });
  eq('… -> glow -> water', materialOfClass('water', materialOfClass('glow', water, water), water), water);
  eq('water -> matte', materialOfClass('matte', water, water), null);
  eq('matte -> gloss', materialOfClass('gloss', null, null),
    { class: 'gloss', tint: '#ffffff', roughness: 0.25, map_strength: 1, metalness: 0.05 });
  eq('PBR off', ['water', 'ice', 'glow', 'gloss', 'matte'].filter((c) => pbrForcedOff(c === 'matte' ? null : { class: c })),
    ['water', 'ice', 'glow']);
  eq('sizes', ['0', '-1', '', 'abc', '100.5', '0.5', '100'].map(sizeOf), [null, null, null, null, null, 0.5, 100]);

  const save = async (changed, refuse = () => false) => {
    const sent = [];
    const result = await saveSurfaceDraft('old road', changed, async (url, body) => {
      sent.push([url.replace('/world/surface-textures/', ''), body]);
      if (refuse(url, body)) throw new Error('refused');
    }, 'size hint');
    return [sent, result.failed, result.error?.message ?? null];
  };
  const all = { name: 'Pond', material: null, 'size:a.png': '6', 'size:b.png': '3' };
  const requests = [['old%20road/meta', { name: 'Pond', material: { class: 'matte' } }],
    ['old%20road/size', { size_m: 6, file: 'a.png' }], ['old%20road/size', { size_m: 3, file: 'b.png' }]];
  eq('save', await save(all), [requests, [], null]);
  eq('one size refused', await save(all, (_, body) => body.file === 'b.png'), [requests, ['size:b.png'], 'refused']);
  eq('meta refused', await save(all, (url) => url.endsWith('/meta')), [requests, ['name', 'material'], 'refused']);
  eq('size 0 is not sent', await save({ 'size:a.png': '0' }), [[], ['size:a.png'], 'size hint']);
} finally {
  await rm(dir, { recursive: true, force: true });
}
if (failed) { console.error('FAILED ' + failed); process.exit(1); }
console.log('PASS smoke_surface_draft (' + passed + ')');
