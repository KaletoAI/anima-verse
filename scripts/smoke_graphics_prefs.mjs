/**
 * Smoke run for the graphics settings of `hud/src/game/prefs.ts`
 * (Task 26d — the game menu's Graphics tab: anti-aliasing and shadows).
 *
 * Usage:  node scripts/smoke_graphics_prefs.mjs
 *         (transforms the module with esbuild — a Vite dependency, already
 *          installed; no bundler, no DOM, no server)
 *
 * The cases live in `shared/test-vectors/graphics_prefs.json`, which the native
 * client's C# port reads as well. Every expectation is derived BY HAND below
 * from the rules, never recorded from the current output.
 *
 * ---------------------------------------------------------------------------
 * THE RULES
 * ---------------------------------------------------------------------------
 * Shape: `{ antiAliasing: 'off' | '2x' | '4x', shadows: boolean }`, stored as
 * JSON under `av3d.view.graphics.v1`. Default `{ antiAliasing: '2x',
 * shadows: true }`.
 *
 *   load   — no string / unparsable / not a plain JSON object → the defaults.
 *            Otherwise FIELD BY FIELD: a level is taken only if it is exactly
 *            one of the three strings (case-sensitive, no numbers), the switch
 *            only if it is a JSON boolean; anything else falls back to that
 *            field's default and leaves the other field alone.
 *   check  — (level, switch) from outside → ok + prefs, or the FIRST refused
 *            field: the level is checked before the switch.
 *   save   — `{"antiAliasing":<level>,"shadows":<bool>}`, that key order, no
 *            spaces.
 *   msaa   — off → 0, 2x → 2, 4x → 4 samples (Godot `Viewport.msaa_3d`).
 *   browser antialias — WebGL knows on/off only: on unless the level is off.
 *   browser pick — the browser menu's Off/On → the level to store: Off is
 *            'off'; On keeps a level that is already on (2x or 4x — both show
 *            as "On", so clicking the lit pill must not rewrite it) and turns
 *            'off' into the default '2x'.
 *
 * ---------------------------------------------------------------------------
 * [1] NOTHING USABLE STORED → THE DEFAULTS
 * ---------------------------------------------------------------------------
 *   null (nothing stored)          → { '2x', true }
 *   ''   (empty string, falsy)     → { '2x', true }
 *   'not json'  (parse error)      → { '2x', true }
 *   '[]'        (array)            → { '2x', true }
 *   'null'      (JSON null)        → { '2x', true }
 *   '"4x"'      (a bare string)    → { '2x', true } — a level alone is not
 *                                     the object, even a valid one.
 *
 * ---------------------------------------------------------------------------
 * [2] FIELD BY FIELD
 * ---------------------------------------------------------------------------
 *   {"antiAliasing":"4x","shadows":false}      both valid  → { '4x', false }
 *   {"antiAliasing":"off","shadows":true}      both valid  → { 'off', true }
 *   {"antiAliasing":"8x","shadows":false}      8x is no level → '2x'; the
 *                                              switch stays false → { '2x', false }
 *   {"antiAliasing":"off","shadows":"false"}   a STRING "false" is not a
 *                                              boolean → true; level kept
 *                                              → { 'off', true }
 *   {"antiAliasing":4,"shadows":0}             a number is neither → { '2x', true }
 *   {"antiAliasing":"4X"}                      case-sensitive, and the
 *                                              switch is missing → { '2x', true }
 *   {}                                         → { '2x', true }
 *
 * ---------------------------------------------------------------------------
 * [3] CHECK
 * ---------------------------------------------------------------------------
 *   ('4x', false)  → ok, { '4x', false }
 *   ('off', true)  → ok, { 'off', true }
 *   ('8x', true)   → refused: antiAliasing
 *   ('off', 'yes') → refused: shadows
 *   (null, null)   → refused: antiAliasing (the level is checked first)
 *   ('2x', 1)      → refused: shadows (1 is not a boolean)
 *
 * ---------------------------------------------------------------------------
 * [4] SAVE AND THE ROUND TRIP
 * ---------------------------------------------------------------------------
 *   save { '4x', false } → '{"antiAliasing":"4x","shadows":false}'
 *   save { 'off', true } → '{"antiAliasing":"off","shadows":true}'
 *   load of the first string → { '4x', false } — the same prefs back.
 *
 * ---------------------------------------------------------------------------
 * [5] MSAA SAMPLES         off → 0     2x → 2     4x → 4
 * [6] BROWSER ANTIALIAS    off → false 2x → true  4x → true
 * [7] BROWSER PICK         (Off, '4x') → 'off'   (Off, 'off') → 'off'
 *                          (On, 'off') → '2x'    (On, '2x') → '2x'
 *                          (On, '4x')  → '4x'
 *
 * ---------------------------------------------------------------------------
 * [8] THE CONSTANTS BOTH CLIENTS SHARE
 * ---------------------------------------------------------------------------
 *   key      'av3d.view.graphics.v1'
 *   levels   ['off', '2x', '4x'] — the menu order of the native choice
 *   defaults { antiAliasing: '2x', shadows: true }
 *   Task 110: waterMirrors, lampLights and fogHorizon default true, accept only
 *   JSON booleans, and fall back independently on missing/invalid values. Every
 *   off case preserves AA/shadows/scale; each invalid case keeps a different
 *   valid switch off (hand-derived in graphics_prefs.json).
 *   Task 111 (terrain look stage 1): vegetationShadows and ambientShading
 *   follow the same rule — default true, only JSON booleans, each falls back
 *   alone; save writes them after clothPhysics. Cases [111]: each one off
 *   through load/save/check, six invalid values per switch with the OTHER new
 *   switch held off, and both off together with fogHorizon off.
 *   Paket 3 (lights): lightLevel 'low' | 'medium' | 'high', default 'high'.
 *   Only the exact strings count ('High', 16 → 'high', the other fields
 *   untouched); check never refuses for it; save writes it LAST. Every older
 *   stored value reads as 'high' — the cap 32 is above any world budget, so a
 *   world looks as it did. lightBudgetCapOf: low → 6, medium → 16, high → 32
 *   (plan D1: the graphics option caps the world's light_budget).
 *   Paket 4 (rain): rainLevel 'off' | 'simple' | 'full', default 'full', the
 *   same rule as lightLevel (exact strings, falls back alone, never refuses a
 *   check), saved after lightLevel. Every older stored value reads as 'full'
 *   — a world without weather draws nothing of it whatever the level.
 *   Paket 6 (moving scenery): movingScenery — a boolean like groundDetail,
 *   default true, falls back alone, never refuses a check, saved after
 *   rainLevel. Every older stored value reads as on.
 *   Cache size: cacheGb — 4 | 8 | 12 | 20 (GiB of the native client's disk
 *   cache), default 8, only these JSON numbers ('20', 16, 4.5, null, true →
 *   8, the other fields untouched), never refuses a check, saved LAST. Every
 *   older stored value reads as 8.
 *   Task 112 (terrain look stage 3): groundDetail — the same rule, default
 *   true, saved after ambientShading. Cases [112]: off through load/save/check,
 *   six invalid values (ambientShading held off, so a fallback cannot hide
 *   behind a reset), and a stage-1 value without the field: all nine fields
 *   kept, groundDetail on.
 *   renderScale defaults to 'auto'; its JSON fixed values are numbers.
 *   [9] Missing/invalid scale -> auto; [10] auto uses a 1920*1080 budget,
 *   floor(sqrt(budget/pixels)*20)/20, clamped to [.5,1]. Hand derivations
 *   are in the vector file's comment, consumed by both clients.
 *   `graphicsPrefsConstants()` is a smoke adapter returning these three as
 *   `{ key, levels, defaults }` — the C# side mirrors it.
 */
import { readFile, writeFile, mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { loadVectors, runVectors } from '../shared/test-vectors/vectors.mjs';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const SRC = join(ROOT, 'hud', 'src', 'game', 'prefs.ts');

/** The module, transformed and imported — it has no imports of its own, so a
 *  single-file transform is enough. */
async function loadPrefsModule() {
  const esbuild = await import('esbuild');
  const dir = await mkdtemp(join(tmpdir(), 'graphics-prefs-'));
  try {
    const source = await readFile(SRC, 'utf8');
    const out = esbuild.transformSync(source, { loader: 'ts', format: 'esm' });
    const file = join(dir, 'prefs.mjs');
    await writeFile(file, out.code, 'utf8');
    return await import(`file://${file}`);
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
}

const P = await loadPrefsModule();
const vectors = runVectors(loadVectors('graphics_prefs'), {
  autoRenderScale: (...a) => P.autoRenderScale(...a),
  effectiveRenderScale: (...a) => P.effectiveRenderScale(...a),
  loadGraphicsPrefs: P.loadGraphicsPrefs,
  checkGraphicsPrefs: P.checkGraphicsPrefs,
  saveGraphicsPrefs: P.saveGraphicsPrefs,
  msaaSamplesOf: P.msaaSamplesOf,
  browserAntialias: P.browserAntialias,
  pickBrowserAntiAliasing: P.pickBrowserAntiAliasing,
  lightBudgetCapOf: P.lightBudgetCapOf,
  graphicsPrefsConstants: () => ({
    key: P.GRAPHICS_PREFS_KEY,
    levels: [...P.ANTI_ALIASING_LEVELS],
    defaults: { ...P.DEFAULT_GRAPHICS_PREFS },
  }),
});
let passed = vectors.passed;
let failed = vectors.failed;
function check(what, ok) {
  if (ok) { passed += 1; console.log(`  ok   ${what}`); }
  else { failed += 1; console.log(`  FAIL ${what}`); }
}

console.log('\n(inline) relations');
// A loaded default is a COPY: a caller that edits it must not move the default.
const fresh = P.loadGraphicsPrefs(null);
fresh.shadows = false;
check('[1] the defaults come back as a copy', P.DEFAULT_GRAPHICS_PREFS.shadows === true
  && P.loadGraphicsPrefs(null).shadows === true);
// 3 AA × 2 shadows × 6 scales × 2³ feature combinations = 288 round trips.
let roundTrips = 0;
for (const aa of ['off', '2x', '4x']) {
  for (const shadows of [true, false]) for (const renderScale of ['auto', 1, 0.85, 0.75, 0.66, 0.5])
  for (const waterMirrors of [true, false]) for (const lampLights of [true, false])
  for (const fogHorizon of [true, false]) {
    const back = P.loadGraphicsPrefs(P.saveGraphicsPrefs({ antiAliasing: aa, shadows, renderScale, waterMirrors, lampLights, fogHorizon }));
    if (back.antiAliasing === aa && back.shadows === shadows && back.renderScale === renderScale
      && back.waterMirrors === waterMirrors && back.lampLights === lampLights && back.fogHorizon === fogHorizon) roundTrips += 1;
  }
}
check('[4] save → load returns all 288 valid prefs unchanged', roundTrips === 288);
// The browser pick never lands on a level the browser would show differently:
// Off stays off, On stays on.
let picks = 0;
for (const current of ['off', '2x', '4x']) {
  for (const on of [true, false]) {
    const next = P.pickBrowserAntiAliasing(on, current);
    if (P.browserAntialias({ antiAliasing: next, shadows: true }) === on) picks += 1;
  }
}
check('[7] the browser pick always shows what was clicked', picks === 6);

console.log(`\n${passed} ok, ${failed} failed`);
process.exit(failed === 0 ? 0 : 1);
