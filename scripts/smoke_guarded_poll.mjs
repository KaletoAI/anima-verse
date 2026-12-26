#!/usr/bin/env node
/**
 * Smoke: the Game-Admin figure polls never stack, the `generation` push is debounced and the open-steps focus
 * read is throttled (frontend/src/lib/guardedPoll.ts; plan 2026-11-24-figure-poll-caches Task 1). Before it, a
 * `setInterval` fired its read every period whether the last one had answered or not, so a slow server collected
 * one more request per period, and a burst of pushes became a burst of reads.
 *
 * Usage:  node scripts/smoke_guarded_poll.mjs      (no server; esbuild from the workspace bundles the module)
 *
 * Fake timers: one virtual clock, timers run in time order, microtasks are flushed after each one.
 *
 * THE CASES, DERIVED BY HAND:
 * [G1] guardedInterval, load takes 12 s, period 5 s, run 30 s. Ticks at 5, 10, 15, 20, 25, 30:
 *      t=5 starts (busy until 17), t=10 and t=15 are skipped, t=20 starts (busy until 32), t=25 and t=30 are
 *      skipped → 2 calls (a plain setInterval: 6).
 * [G2] load rejects at once, period 5 s, run 10 s → ticks 5 and 10 both call (the guard is released on failure) →
 *      2 calls, and no unhandled rejection escapes.
 * [G3] debounced 300 ms, calls at 0, 50, 120, 200 ms → 1 run, at 200 + 300 = 500 ms. Same four calls, then
 *      cancel() at 300 ms → 0 runs by 1000 ms.
 * [G4] throttled 10 s, calls at 0, 3, 9, 11 s → runs at 0 (leading) and 11 (11 - 0 >= 10); 3 and 9 fall within
 *      10 s of the run at 0 → runs [0, 11000].
 * [G5] guardedInterval, load takes 4 s, period 5 s; stop at t=7 (the call started at 5 still runs) → run to 30 s:
 *      exactly 1 call.
 * [G6] Source guard: the six touched files under frontend/src/tabs/characters/ contain no `setInterval(`, and
 *      every `onTopics(['generation'], X)` in them passes an identifier X that the same file assigns from
 *      `debounced(`.
 * [G7] pollGoesOn(answer, running): no answer (null, undefined) → goes on; "running" → goes on; "nothing runs" →
 *      ends. A poll of 1 s whose reads give error, running, error, done, (running) asks 4 times, and shows the
 *      last ANSWER throughout: nothing, running, running, done.
 * [G8] Source guard: the status polls below ask through pollGoesOn, and none of them ends on a missing answer
 *      (`!d?.pending`). On the old code (pinned: d2ceaea6e) none did.
 * [G9] A hidden tab asks nothing. Period 5 s, hidden from 7 s to 22 s, run 30 s: 5 calls; 10, 15 and 20 are missed;
 *      seen again at 22 → one call at once for the three; 25 and 30 call → [5, 22, 25, 30] s. Hidden from 6 s to 9 s
 *      only: no tick was missed, nothing extra → [5, 10] s in 12 s. Stopped while hidden: seen again calls nothing.
 * [G10] Source guard: the polls of review finding 4 stand on guardedInterval, no `setInterval(` of their own beside it
 *      (FieldModel3D keeps one, the preview's, which has both checks). On d2ceaea6e all of them had one.
 * [G11] Source guard: the water panel gives up after ten minutes, which may pass while the tab is hidden, so its tick asks
 *      FIRST and looks at the deadline afterwards. It is the only poll with an end of its own.
 */
import { execFileSync } from 'node:child_process';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = fileURLToPath(new URL('..', import.meta.url));
const require_ = createRequire(import.meta.url);

// esbuild resolves from the workspace (scripts/ has no node_modules of its own; see smoke_cut_build_row_text.mjs)
function esbuildModule() {
  for (const cand of ['esbuild', join(ROOT, 'frontend/node_modules/esbuild'),
                      join(ROOT), join(ROOT, 'node_modules/esbuild')]) {
    try {
      return require_(cand);
    } catch { /* next candidate */ }
  }
  console.error('esbuild not found (npm install) — nothing was checked');
  process.exit(1);
}

async function loadBundled(src) {
  const esbuild = esbuildModule();
  const dir = await mkdtemp(join(tmpdir(), 'smoke-guarded-poll-'));
  try {
    const file = join(dir, 'module.mjs');
    await esbuild.build({ entryPoints: [src], outfile: file, bundle: true, format: 'esm', platform: 'neutral',
      logLevel: 'silent', absWorkingDir: ROOT });
    return await import(`file://${file}`);
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
}

const failures = [];
function check(label, got, want) {
  const g = JSON.stringify(got);
  const w = JSON.stringify(want);
  if (g === w) console.log(`  [ok] ${label}: ${g}`);
  else { console.log(`  [FAIL] ${label}: got ${g}, want ${w}`); failures.push(label); }
}

/** A virtual clock: setTimeout/setInterval queue entries, advance(to) runs them in time order. */
function fakeTimers() {
  let now = 0;
  let seq = 0;
  const timers = new Map();
  let hidden = false;
  const watchers = new Set();
  const flush = async () => { for (let i = 0; i < 20; i++) await Promise.resolve(); };
  const add = (fn, ms, every) => { const id = ++seq; timers.set(id, { at: now + ms, fn, every: every ? ms : 0, seq: id }); return id; };
  return {
    now: () => now,
    timers: {
      setTimeout: (fn, ms) => add(fn, ms, false),
      clearTimeout: (id) => { timers.delete(id); },
      setInterval: (fn, ms) => add(fn, ms, true),
      clearInterval: (id) => { timers.delete(id); },
      hidden: () => hidden,
      onVisible: (fn) => { watchers.add(fn); return () => watchers.delete(fn); },
    },
    hide(on) {
      hidden = on;
      if (!on) for (const fn of [...watchers]) fn();
    },
    async advance(to) {
      await flush();
      for (;;) {
        let next = null;
        let nextId = 0;
        for (const [id, t] of timers) {
          if (t.at <= to && (!next || t.at < next.at || (t.at === next.at && t.seq < next.seq))) { next = t; nextId = id; }
        }
        if (!next) break;
        now = next.at;
        if (next.every) { next.at += next.every; next.seq = ++seq; } else timers.delete(nextId);
        next.fn();
        await flush();
      }
      now = to;
    },
  };
}

const src = join(ROOT, 'frontend/src/lib/guardedPoll.ts');
let mod;
try {
  mod = await loadBundled(src);
} catch (e) {
  console.log(`  [FAIL] bundle ${src}: ${(e && e.message) || e}`);
  process.exit(1);
}
const { guardedInterval, debounced, throttled, pollGoesOn } = mod;

// [G1]
{
  const ft = fakeTimers();
  const starts = [];
  const load = () => { starts.push(ft.now()); return new Promise((res) => ft.timers.setTimeout(res, 12000)); };
  guardedInterval(load, 5000, ft.timers);
  await ft.advance(30000);
  check('[G1] 12 s load, 5 s period, 30 s: call times', starts, [5000, 20000]);
}
// [G2]
{
  const ft = fakeTimers();
  let calls = 0;
  const load = () => { calls += 1; return Promise.reject(new Error('boom')); };
  guardedInterval(load, 5000, ft.timers);
  await ft.advance(10000);
  check('[G2] a rejected load releases the guard: calls in 10 s', calls, 2);
}
// [G3]
{
  const ft = fakeTimers();
  const runs = [];
  const fn = debounced(() => runs.push(ft.now()), 300, ft.timers);
  for (const t of [0, 50, 120, 200]) { await ft.advance(t); fn(); }
  await ft.advance(1000);
  check('[G3] debounced: run times', runs, [500]);
  const ft2 = fakeTimers();
  const runs2 = [];
  const fn2 = debounced(() => runs2.push(ft2.now()), 300, ft2.timers);
  for (const t of [0, 50, 120, 200]) { await ft2.advance(t); fn2(); }
  await ft2.advance(300);
  fn2.cancel();
  await ft2.advance(1000);
  check('[G3] cancel() before it fires: runs', runs2.length, 0);
}
// [G4]
{
  let clock = 0;
  const runs = [];
  const fn = throttled(() => runs.push(clock), 10000, () => clock);
  for (const t of [0, 3000, 9000, 11000]) { clock = t; fn(); }
  check('[G4] throttled 10 s: run times', runs, [0, 11000]);
}
// [G5]
{
  const ft = fakeTimers();
  let calls = 0;
  const load = () => { calls += 1; return new Promise((res) => ft.timers.setTimeout(res, 4000)); };
  const stop = guardedInterval(load, 5000, ft.timers);
  await ft.advance(7000);
  stop();
  await ft.advance(30000);
  check('[G5] stop while a load runs: calls', calls, 1);
}
// [G6]
{
  const dir = join(ROOT, 'frontend/src/tabs/characters');
  const files = ['useOpenSteps.ts', 'TemplateCutTextureBox.tsx', 'TemplateParamsDialog.tsx',
    'BuildAllOpenButton.tsx', 'useFigure.ts', 'useGarment.ts'];
  const bad = [];
  let pushes = 0;
  for (const f of files) {
    const text = await readFile(join(dir, f), 'utf8');
    if (text.includes('setInterval(')) bad.push(`${f}: setInterval(`);
    for (const m of text.matchAll(/onTopics\(\s*\['generation'\]\s*,\s*([^)]*)\)/g)) {
      pushes += 1;
      const arg = m[1].trim();
      const ident = /^[A-Za-z_$][\w$]*$/.test(arg) ? arg : '';
      const assigned = ident && new RegExp(`\\b(?:const|let)\\s+${ident}\\s*=\\s*debounced\\(`).test(text);
      if (!assigned) bad.push(`${f}: onTopics(['generation'], ${arg}) is not a debounced function`);
    }
  }
  check('[G6] no setInterval, every generation push debounced', bad, []);
  check('[G6] generation pushes found (>= 4)', pushes >= 4, true);
}
// [G7]
{
  const running = (a) => a.pending;
  check('[G7] null, undefined, running, done',
    [null, undefined, { pending: true }, { pending: false }].map((a) => pollGoesOn(a, running)), [true, true, true, false]);
  const ft = fakeTimers();
  const answers = [null, { pending: true, n: 1 }, null, { pending: false, n: 2 }, { pending: true, n: 3 }];
  const shown = [];
  let data = null;
  let asked = 0;
  const tick = async () => {
    const a = answers[asked];
    asked += 1;
    if (a) data = a;
    shown.push(data && data.n);
    if (pollGoesOn(a, running)) ft.timers.setTimeout(tick, 1000);
  };
  ft.timers.setTimeout(tick, 1000);
  await ft.advance(30000);
  check('[G7] reads, and what was shown', [asked, shown], [4, [null, 1, 1, 2]]);
}
// [G8]
{
  const POLLS = ['characters/useBaseBody.ts', 'characters/useModel3DStatus.ts', 'characters/useFigure.ts',
    'characters/FieldModelRefs.tsx', 'characters/FieldModel3D.tsx', 'world/BuildingModelPanel.tsx',
    'props/PropsTab.tsx', 'map/SurfaceTexturesTab.tsx'].map((f) => 'frontend/src/tabs/' + f);
  const bad = [];
  const old = [];
  for (const f of POLLS) {
    const text = await readFile(join(ROOT, f), 'utf8');
    if (!text.includes('pollGoesOn(') || /if \(!d\?\.\w*pending/.test(text)) bad.push(f);
    if (execFileSync('git', ['show', 'd2ceaea6e:' + f], { cwd: ROOT }).toString().includes('pollGoesOn(')) old.push(f);
  }
  check('[G8] polls that end on a missing answer', bad, []);
  check('[G8] old code asked on', old, []);
}

// [G9]
{
  const run = async (hideAt, showAt, end) => {
    const ft = fakeTimers();
    const calls = [];
    guardedInterval(async () => { calls.push(ft.now() / 1000); }, 5000, ft.timers);
    await ft.advance(hideAt * 1000);
    ft.hide(true);
    await ft.advance(showAt * 1000);
    ft.hide(false);
    await ft.advance(end * 1000);
    return calls;
  };
  check('[G9] hidden 7-22 s: call times', await run(7, 22, 30), [5, 22, 25, 30]);
  check('[G9] hidden 6-9 s: call times', await run(6, 9, 12), [5, 10]);
  const ft = fakeTimers();
  let calls = 0;
  const stop = guardedInterval(async () => { calls += 1; }, 5000, ft.timers);
  ft.hide(true);
  await ft.advance(12000);
  stop();
  ft.hide(false);
  await ft.advance(30000);
  check('[G9] stopped while hidden: calls', calls, 0);
}
// [G10]
{
  const files = { 'props/PropsTab.tsx': 0, 'map/SurfaceTexturesTab.tsx': 0, 'world/BuildingModelPanel.tsx': 0,
    'characters/FieldModel3D.tsx': 1, 'characters/WardrobeGarment.tsx': 0, 'scheduler/SchedulerTab.tsx': 0,
    'intents/IntentsTab.tsx': 0, 'quests/RunsView.tsx': 0, 'quests/StoriesView.tsx': 0 };
  const count = (text) => (text.match(/\bsetInterval\(/g) || []).length;
  const now = {};
  const old = [];
  for (const f of Object.keys(files)) {
    const text = await readFile(join(ROOT, 'frontend/src/tabs', f), 'utf8');
    now[f] = text.includes('guardedInterval(') ? count(text) : 'no guardedInterval';
    if (!count(execFileSync('git', ['show', 'd2ceaea6e:frontend/src/tabs/' + f], { cwd: ROOT }).toString())) old.push(f);
  }
  check('[G10] own timers beside guardedInterval', now, files);
  check('[G10] old code without one', old, []);
}
// [G11]
{
  const timed = execFileSync('git', ['grep', '-lE', 'guardedInterval\\(', '--', 'frontend/src/*.tsx', 'frontend/src/*.ts'], { cwd: ROOT }).toString().trim().split('\n');
  const found = [];
  for (const f of timed) {
    const text = await readFile(join(ROOT, f), 'utf8');
    for (const part of text.split(/guardedInterval\((?=async \(\) =>|\(\) =>)/).slice(1)) {
      const body = part.slice(0, part.search(/\n    \}, |, \d+\)|, [A-Z_]+\)/));
      if (/Date\.now\(\)/.test(body)) found.push([f.split('/').pop(), body.search(/apiGet/) < body.search(/Date\.now\(\)/)]);
    }
  }
  check('[G11] a poll with a deadline asks before it gives up', found, [['WaterPanel.tsx', true]]);
}

if (failures.length) {
  console.log(`\nFAILED (${failures.length}): ${failures.join(', ')}`);
  process.exit(1);
}
console.log('\nOK');
