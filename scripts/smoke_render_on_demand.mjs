#!/usr/bin/env node
/**
 * Smoke: a 3D preview draws only when something changed (frontend/src/lib/renderOnDemand.ts).
 *
 * Usage:  node scripts/smoke_render_on_demand.mjs      (no server, no browser; esbuild from the workspace)
 *
 * Fake animation frames: one frame per 20 ms, none while the document is hidden, `turn(n)` lets n of them pass. By hand:
 * [R1] Nothing asked -> 0 frames in 10. request() three times before the next frame -> 1 frame in 10, with dt 1/60
 *      (a first frame has no previous one).
 * [R2] draw says "still moving" 3 times, then not: 4 frames; dt = 1/60, then 0.02 three times. After 50 idle frames
 *      (1 s) request() -> 1 frame with dt 1/60 again: the rest is not animation time.
 * [R3] draw itself asks for a frame (the damped camera) and also says it moves: still one frame per step -> after 5
 *      steps 5 frames, not more.
 * [R4] Out of view, hidden tab or no size: request() -> 0 frames. Coming back into view, the tab seen again -> 1 frame
 *      each. A moving picture stops at the step it goes out of view and goes on when it is back; the same after a
 *      minute in a hidden tab, where the browser runs no frame: the next dt is 1/60, not 60.
 * [R5] After dispose() neither request() nor coming into view draws, and no visibilitychange listener is left.
 * [R6] Source guard: Model3DViewer, SurfaceMaterialPreview and PlacePreview start no requestAnimationFrame loop of their own beside
 *      renderOnDemand. On the old code (pinned: d2ceaea6e) all did.
 */
import { execFileSync } from 'node:child_process';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = fileURLToPath(new URL('..', import.meta.url));
const require_ = createRequire(join(ROOT, 'frontend/package.json'));
const esbuild = require_('esbuild');
const dir = await mkdtemp(join(tmpdir(), 'smoke-render-on-demand-'));
const out = join(dir, 'module.mjs');
await esbuild.build({ entryPoints: [join(ROOT, 'frontend/src/lib/renderOnDemand.ts')], outfile: out, bundle: true,
  format: 'esm', platform: 'neutral', logLevel: 'silent' });
const { renderOnDemand } = await import(`file://${out}`);
await rm(dir, { recursive: true, force: true });

let failed = 0;
const check = (label, got, want) => {
  const ok = JSON.stringify(got) === JSON.stringify(want);
  if (!ok) failed += 1;
  console.log(`  ${ok ? 'ok  ' : 'FAIL'}  ${label}${ok ? '' : `: got ${JSON.stringify(got)}, want ${JSON.stringify(want)}`}`);
};

let now = 1000, queue = new Map(), nextId = 1, seen = null;
const listeners = new Set();
globalThis.requestAnimationFrame = (fn) => { queue.set(nextId, fn); return nextId++; };
globalThis.cancelAnimationFrame = (id) => { queue.delete(id); };
globalThis.document = { hidden: false, addEventListener: (_k, fn) => listeners.add(fn), removeEventListener: (_k, fn) => listeners.delete(fn) };
globalThis.IntersectionObserver = class { constructor(fn) { seen = (on) => fn([{ isIntersecting: on }]); } observe() {} disconnect() {} };
const turn = (n) => { for (let i = 0; i < n; i++) { now += 20; if (document.hidden) continue; const due = [...queue.values()]; queue = new Map(); for (const fn of due) fn(now); } };
const start = (draw) => {
  const el = { clientWidth: 100, clientHeight: 100, dataset: {} };
  const dts = [];
  const loop = renderOnDemand(el, (dt) => { dts.push(Math.round(dt * 1e4) / 1e4); return draw(dts.length); });
  return { el, dts, loop };
};
const FIRST = 0.0167;

{ const { dts, loop, el } = start(() => false);
  turn(10); check('[R1] nothing asked', dts, []);
  loop.request(); loop.request(); loop.request(); turn(10); check('[R1] asked three times', dts, [FIRST]);
  check('[R1] counted', el.dataset.frames, '1'); loop.dispose(); }
{ const { dts, loop } = start((n) => n < 4);
  loop.request(); turn(54); check('[R2] moves three frames, then rests', dts, [FIRST, 0.02, 0.02, 0.02]);
  loop.request(); turn(5); check('[R2] the rest is no animation time', dts.slice(4), [FIRST]); loop.dispose(); }
{ let loop; const made = start(() => { loop.request(); return true; }); loop = made.loop;
  loop.request(); turn(5); check('[R3] one frame per step', made.dts.length, 5); loop.dispose(); }
{ const { dts, loop, el } = start(() => false);
  seen(false); loop.request(); turn(5); check('[R4] out of view', dts.length, 0);
  seen(true); turn(5); check('[R4] back in view', dts.length, 1);
  document.hidden = true; loop.request(); turn(5); check('[R4] hidden tab', dts.length, 1);
  document.hidden = false; for (const fn of listeners) fn(); turn(5); check('[R4] tab seen again', dts.length, 2);
  el.clientHeight = 0; loop.request(); turn(5); check('[R4] no size', dts.length, 2); loop.dispose(); }
{ const { dts, loop } = start(() => true);
  loop.request(); turn(3); seen(false); turn(20); check('[R4] a moving one stops out of view', dts.length, 3);
  seen(true); turn(2); check('[R4] and goes on', dts.slice(3), [FIRST, 0.02]);
  // One minute in a hidden tab: 3000 steps of 20 ms in which the browser runs no frame.
  document.hidden = true; for (const fn of listeners) fn(); turn(3000); check('[R4] a moving one stops in a hidden tab', dts.length, 5);
  document.hidden = false; for (const fn of listeners) fn(); turn(2); check('[R4] the hidden minute is no animation time', dts.slice(5), [FIRST, 0.02]);
  loop.dispose(); turn(5); loop.request(); seen(true); turn(5); check('[R5] disposed', [dts.length, listeners.size], [7, 0]); }

const files = ['characters/Model3DViewer.tsx', 'map/SurfaceMaterialPreview.tsx', 'poses/PlacePreview.tsx'].map((f) => `frontend/src/tabs/${f}`);
const own = (text) => /requestAnimationFrame\((animate|tick)\)/.test(text);
const old = files.filter((f) => own(execFileSync('git', ['show', `d2ceaea6e:${f}`], { cwd: ROOT, encoding: 'utf8', maxBuffer: 1e8 })));
const texts = await Promise.all(files.map((f) => readFile(join(ROOT, f), 'utf8')));
check('[R6] the old code looped on its own', old, files);
check('[R6] now', files.filter((_f, i) => own(texts[i]) || !texts[i].includes('renderOnDemand(')), []);
if (failed) { console.log(`FAILED ${failed}`); process.exit(1); }
console.log('PASS smoke_render_on_demand');
