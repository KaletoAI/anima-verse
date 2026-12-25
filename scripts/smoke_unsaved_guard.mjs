#!/usr/bin/env node
/**
 * Smoke run for the ONE guard of all drafts (frontend/src/lib/unsavedGuard.ts).
 *
 * Usage:  node scripts/smoke_unsaved_guard.mjs
 *
 * Every editor with a draft registers a predicate; the shell asks
 * hasUnsavedWork() before a tab switch, the browser asks on a reload.
 *
 * EXPECTED, DERIVED BY HAND
 *   hasUnsavedWork() is the OR over all registered predicates, a throwing one
 *   counts as false:
 *     nothing registered                         -> false
 *     clean                                      -> false
 *     dirty, clean (either order)                -> true
 *     dirty, after the clean one unregistered    -> true
 *     throwing alone                             -> false
 *     throwing, dirty (either order)             -> true
 *     the same function twice, one unregistered  -> still asked: true
 *     unregistering twice                        -> removes only its own entry
 *   beforeunload: blocked (preventDefault) exactly when hasUnsavedWork() is
 *   true at that moment; ONE window listener for any number of guards, 0 after
 *   the last one is gone.
 *   useDiscardGuard(dirty): the same answers for a mounted hook, false again
 *   after unmount.
 *
 * On the old code (pinned: d2ceaea6e) there was one slot: a clean editor that
 * registered after a dirty one replaced it, so the answer was false.
 */
import { execFileSync } from 'node:child_process';
import { readdirSync, readFileSync } from 'node:fs';
import { mkdtemp, rm, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import { join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = fileURLToPath(new URL('..', import.meta.url));
const SRC = join(ROOT, 'frontend/src');
const require_ = createRequire(import.meta.url);

function esbuildModule() {
  for (const cand of ['esbuild', join(ROOT, 'frontend/node_modules/esbuild')]) {
    try { return require_(cand); } catch { /* next candidate */ }
  }
  console.error('esbuild not found (npm install) — nothing was checked');
  process.exit(1);
}
const esbuild = esbuildModule();
const dir = await mkdtemp(join(tmpdir(), 'unsaved-guard-'));

let failed = 0;
let passed = 0;
function eq(label, actual, expected) {
  if (actual === expected) { passed += 1; return; }
  failed += 1;
  console.error('FAIL ' + label + ': got ' + JSON.stringify(actual) + ', want ' + JSON.stringify(expected));
}

// A window that only counts its beforeunload listeners and can fire the event.
const listeners = new Set();
globalThis.window = {
  addEventListener: (type, fn) => { if (type === 'beforeunload') listeners.add(fn); },
  removeEventListener: (type, fn) => { if (type === 'beforeunload') listeners.delete(fn); },
};
/** Would the browser ask before a reload? */
function reloadAsks() {
  let prevented = false;
  const event = { returnValue: undefined, preventDefault: () => { prevented = true; } };
  for (const fn of [...listeners]) fn(event);
  return prevented;
}

let bundles = 0;
async function load(entry, plugins = []) {
  bundles += 1;
  const outfile = join(dir, 'bundle' + bundles + '.mjs');
  await esbuild.build({
    entryPoints: [entry], outfile, bundle: true, format: 'esm', jsx: 'automatic',
    platform: 'neutral', logLevel: 'silent', absWorkingDir: ROOT, plugins,
  });
  return import('file://' + outfile);
}

try {
  // ── 1. the old code really had the fault ──────────────────────────────────
  const oldFile = join(dir, 'old.ts');
  await writeFile(oldFile, execFileSync('git',
    ['show', 'd2ceaea6e:frontend/src/lib/unsavedGuard.ts'], { cwd: ROOT }));
  const old = await load(oldFile);
  old.setUnsavedGuard(() => true);
  old.setUnsavedGuard(() => false);
  eq('old code: the later clean guard hides the dirty one', old.hasUnsavedWork(), false);

  // ── 2. the predicates ─────────────────────────────────────────────────────
  const { registerUnsavedGuard, hasUnsavedWork } = await load(join(SRC, 'lib/unsavedGuard.ts'));
  const dirty = () => true;
  const clean = () => false;
  const broken = () => { throw new Error('broken guard'); };
  eq('nothing registered', hasUnsavedWork(), false);
  eq('nothing registered: no listener', listeners.size, 0);

  let offClean = registerUnsavedGuard(clean);
  eq('clean only', hasUnsavedWork(), false);
  eq('clean only: a reload does not ask', reloadAsks(), false);
  let offDirty = registerUnsavedGuard(dirty);
  eq('clean, dirty', hasUnsavedWork(), true);
  eq('two guards: one listener', listeners.size, 1);
  eq('clean, dirty: a reload asks', reloadAsks(), true);
  offClean();
  eq('the clean one unregistered', hasUnsavedWork(), true);
  eq('the clean one unregistered: a reload asks', reloadAsks(), true);
  offClean = registerUnsavedGuard(clean);
  eq('dirty, clean', hasUnsavedWork(), true);
  offDirty();
  eq('the dirty one unregistered', hasUnsavedWork(), false);
  offClean();
  eq('all gone: no listener', listeners.size, 0);

  const offBroken = registerUnsavedGuard(broken);
  eq('throwing alone', hasUnsavedWork(), false);
  offDirty = registerUnsavedGuard(dirty);
  eq('throwing, dirty', hasUnsavedWork(), true);
  offBroken();
  const offBroken2 = registerUnsavedGuard(broken);
  eq('dirty, throwing', hasUnsavedWork(), true);
  eq('dirty, throwing: a reload asks', reloadAsks(), true);
  offBroken2();
  offDirty();

  const offA = registerUnsavedGuard(dirty);
  const offB = registerUnsavedGuard(dirty);
  offA();
  offA();
  eq('the same function twice, one unregistered twice', hasUnsavedWork(), true);
  eq('… and the listener stays', listeners.size, 1);
  offB();
  eq('both unregistered', hasUnsavedWork(), false);
  eq('both unregistered: no listener', listeners.size, 0);

  // ── 3. the hook, with a React that runs one render and its effects ────────
  const stubs = {
    react: 'export const useState = (v) => [v, () => {}];'
      + 'export const useRef = (v) => (globalThis.__ref ??= { current: v });'
      + 'export const useMemo = (f) => f(); export const useCallback = (f) => f;'
      + 'export const useEffect = (f) => { if (!globalThis.__off) globalThis.__off = f(); };',
    'react/jsx-runtime': 'export const jsx = () => null; export const jsxs = jsx;',
    '@anima/player-ui': 'export const ConfirmDialog = null;',
    '../i18n/I18nProvider': 'export const useI18n = () => ({ t: (s) => s });',
  };
  const stubPlugin = {
    name: 'stubs',
    setup(build) {
      build.onResolve({ filter: /.*/ }, (a) => (a.path in stubs ? { path: a.path, namespace: 'stub' } : null));
      build.onLoad({ filter: /.*/, namespace: 'stub' }, (a) => ({ contents: stubs[a.path], loader: 'js' }));
    },
  };
  const entry = join(dir, 'hook.ts');
  await writeFile(entry, 'export { useDiscardGuard } from ' + JSON.stringify(join(SRC, 'lib/useDraft.tsx'))
    + ';export { hasUnsavedWork } from ' + JSON.stringify(join(SRC, 'lib/unsavedGuard.ts')) + ';');
  const hook = await load(entry, [stubPlugin]);
  hook.useDiscardGuard(false);
  eq('hook, clean: no question', hook.hasUnsavedWork() || reloadAsks(), false);
  hook.useDiscardGuard(true);
  eq('hook, dirty: the tab switch asks', hook.hasUnsavedWork(), true);
  eq('hook, dirty: a reload asks', reloadAsks(), true);
  hook.useDiscardGuard(false);
  eq('hook, clean again: no question', hook.hasUnsavedWork() || reloadAsks(), false);
  hook.useDiscardGuard(true);
  globalThis.__off();
  eq('hook, unmounted: no question', hook.hasUnsavedWork() || reloadAsks(), false);
  eq('hook, unmounted: no listener', listeners.size, 0);

  // ── 4. the callers ────────────────────────────────────────────────────────
  const files = readdirSync(SRC, { recursive: true, withFileTypes: true })
    .filter((e) => e.isFile() && /\.tsx?$/.test(e.name))
    .map((e) => join(e.parentPath, e.name));
  const using = (needle) => files.filter((f) => readFileSync(f, 'utf8').includes(needle))
    .map((f) => relative(SRC, f)).sort();
  eq('nobody uses the one-slot setter', using('setUnsavedGuard').join(), '');
  for (const f of ['tabs/characters/CharactersTab.tsx', 'tabs/map/MapTab.tsx', 'tabs/poses/PosesTab.tsx',
    'tabs/props/usePropWorkspace.ts', 'tabs/variant/VariantTab.tsx']) {
    const text = readFileSync(join(SRC, f), 'utf8');
    eq(f + ' registers', text.includes('registerUnsavedGuard('), true);
    eq(f + ' has no listener of its own', text.includes('beforeunload'), false);
  }
} finally {
  await rm(dir, { recursive: true, force: true });
}

console.log(passed + ' passed, ' + failed + ' failed');
process.exit(failed ? 1 : 0);
