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
 *   A scope (drafts inside one container) answers for its own drafts only; what registers there counts for every scope
 *   around it and for the shell:
 *     inner dirty -> inner, outer and shell true, a sibling scope false; unregistered -> all false
 *   Item size ("" = default): "" -> null; "0.25", "0,25" -> 0.25; "0", "-1", "abc", "5.01" -> refused.
 *   The draft of a record that is read again: scripts/smoke_record_draft.mjs. Here only the reload the admin asked for, over
 *   n = 1 edited to 9: it fails or throws, then n = 2 arrives -> 9 kept, dirty (the wish is over); it succeeds -> 2, clean,
 *   and the reload after that keeps edits again.
 *   The key press that opened a question (time stamp 5, opened later) does not answer it, nor does its repeat; the next
 *   Esc closes it, once. The old dialog closed at the first one.
 *   The question itself: clean -> leaves at once; dirty -> asks and stays; the state gone clean (its dialog closed) -> the
 *   question is gone and does not come back with the next edit; confirmed -> leaves once.
 *   Start run, a role: as proposed or left empty -> no change; chosen, a proposal cleared, only the place of a room -> change.
 *   Hair settings of a hairstyle (saved: shift 0.01 m, colour #112233, stiffness 1, no cut): nothing dragged -> clean; each
 *   dragged alone -> dirty; dragged back to the saved value -> clean.
 *   Users dialog and sampler preset (source, note): untouched -> a reload and Cancel / another model do not ask; edited ->
 *   both ask, and staying keeps what was typed.
 *   Every file that keeps a dirty state or a draft asks through the hook or hands the state up; an exception is listed with its
 *   reason. A dialog with fields asks in its own component, or is listed with its reason (three were found that way).
 *   The two server pages ask the browser's question exactly while dirty; Templates also asks before another
 *   template replaces unsaved text (staying puts the select back) and before the override is deleted.
 *
 * On the old code (pinned: d2ceaea6e) there was one slot: a clean editor that
 * registered after a dirty one replaced it, so the answer was false. There no form of
 * FORMS below asked, and Templates deleted at the first click.
 */
import { execFileSync } from 'node:child_process';
import { readdirSync, readFileSync } from 'node:fs';
import { mkdtemp, rm, writeFile } from 'node:fs/promises';
import vm from 'node:vm';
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
      + 'export const createContext = () => ({}); export const useContext = () => null;'
      + 'export const useMemo = (f) => f(); export const useCallback = (f) => f;'
      + 'export const useEffect = (f) => { if (!globalThis.__off) globalThis.__off = f(); };',
    'react/jsx-runtime': 'export const jsx = () => null; export const jsxs = jsx;',
    '@anima/player-ui': 'export const useDiscardQuestion = () => ({});',
    '../i18n/I18nProvider': 'export const useI18n = () => ({ t: (s) => s });',
    './Toast': 'export const useToast = () => ({ toast() {} });',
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

  // ── 5. scopes ─────────────────────────────────────────────────────────────
  const guards = await load(join(SRC, 'lib/unsavedGuard.ts'));
  const outer = guards.createUnsavedScope(null);
  const inner = guards.createUnsavedScope(outer);
  const sibling = guards.createUnsavedScope(outer);
  let innerDirty = true;
  const offInner = inner.register(() => innerDirty);
  sibling.register(clean);
  const all = () => [inner, outer, sibling].map((s) => s.hasUnsaved()).concat(guards.hasUnsavedWork()).join();
  eq('scope: inner dirty', all(), 'true,true,false,true');
  innerDirty = false;
  eq('scope: inner clean', all(), 'false,false,false,false');
  innerDirty = true;
  offInner();
  eq('scope: inner gone', all(), 'false,false,false,false');

  // ── 6. components, with a React that keeps state, reruns and remembers effects ──
  const host = { slots: [], at: 0, again: false, effects: [] };
  globalThis.__host = host;
  const liveReact = `const h = globalThis.__host;
    const slot = (make) => { const i = h.at++; if (!(i in h.slots)) h.slots[i] = make(); return h.slots[i]; };
    const same = (a, b) => a && b && a.length === b.length && a.every((x, i) => Object.is(x, b[i]));
    export const useState = (v) => { const s = slot(() => { const c = { value: typeof v === 'function' ? v() : v };
      c.set = (n) => { const next = typeof n === 'function' ? n(c.value) : n; if (!Object.is(next, c.value)) { c.value = next; h.again = true; } };
      return c; }); return [s.value, s.set]; };
    export const useRef = (v) => slot(() => ({ current: v }));
    export const useMemo = (f, d) => { const s = slot(() => ({})); if (!same(s.d, d)) { s.v = f(); s.d = d; } return s.v; };
    export const useCallback = (f, d) => useMemo(() => f, d);
    export const useEffect = (f, d) => { const s = slot(() => ({})); if (!same(s.d, d)) { s.d = d; h.effects.push(() => { s.off?.(); s.off = f(); }); } };
    export const createContext = () => ({}); export const useContext = () => null;`;
  const livePlugin = {
    name: 'live',
    setup(build) {
      const live = { ...stubs, react: liveReact, 'react-dom': 'export const createPortal = (n) => n;',
        'react/jsx-runtime': 'export const jsx = (type, props) => ({ type, props }); export const jsxs = jsx; export const Fragment = "f";',
        './I18nProvider': stubs['../i18n/I18nProvider'], '../I18nProvider': stubs['../i18n/I18nProvider'], '../../i18n/I18nProvider': stubs['../i18n/I18nProvider'],
        '../../lib/api': 'export const apiPost = async () => {};', '../../lib/Toast': 'export const useToast = () => ({ toast() {} });',
        './HairstyleParts': 'export const Swatch = null;' };
      // The question itself is the real one.
      build.onResolve({ filter: /^@anima\/player-ui$/ }, () => ({ path: join(ROOT, 'packages/player-ui/src/useDiscardQuestion.tsx') }));
      build.onResolve({ filter: /.*/ }, (a) => (a.path in live ? { path: a.path, namespace: 'live' } : null));
      build.onLoad({ filter: /.*/, namespace: 'live' }, (a) => ({ contents: live[a.path], loader: 'js' }));
    },
  };
  /** A fresh component; the one before is unmounted. */
  const mount = () => { host.slots.forEach((s) => s.off?.()); host.slots = []; };
  /** Renders until nothing sets a state any more; the effects run after each render. */
  const render = (fn) => {
    let out;
    do {
      host.again = false; host.at = 0; host.effects = [];
      out = fn();
      host.effects.forEach((f) => f());
    } while (host.again);
    return out;
  };

  globalThis.document = { body: { style: {} }, on: new Set(),
    addEventListener(type, fn) { this.on.add(fn); }, removeEventListener(type, fn) { this.on.delete(fn); } };
  const escAt = (timeStamp, repeat = false) => {
    let stopped = false;
    for (const fn of [...document.on]) fn({ key: 'Escape', timeStamp, repeat, stopPropagation() { stopped = true; } });
    return stopped;
  };
  const DIALOG = 'packages/player-ui/src/character/ConfirmDialog.tsx';
  const oldDialog = join(dir, 'OldConfirmDialog.tsx');
  await writeFile(oldDialog, execFileSync('git', ['show', 'd2ceaea6e:' + DIALOG], { cwd: ROOT }));
  const { modalStack } = await load(join(ROOT, 'packages/player-ui/src/modalStack.ts'));
  // Every dialog is a Modal, and a Modal hands its keys to the stack (the real one: smoke_admin_saving_browser.mjs, dialog).
  const boxStub = { contains: () => true, querySelector: () => null, focus() {} };
  const { ConfirmDialog } = await load(oldDialog, [livePlugin]);
  let closed = 0;
  let off = null;
  const onStack = (open) => { off?.(); off = open ? modalStack.open({ box: boxStub, opener: null, initial: null, close: () => { closed += 1; } }) : null; };
  const inOld = (open) => render(() => ConfirmDialog({ open, title: 't', message: 'm', onConfirm() {}, onClose: () => { closed += 1; } }));
  for (const [name, show, wants] of [['dialog', onStack, '0,0,1'], ['old dialog', inOld, '1,2,3']]) {
    mount();
    closed = 0;
    show(false);
    const pressed = performance.now();
    await new Promise((r) => { setTimeout(r, 5); });
    show(true);
    const after = [];
    escAt(pressed); after.push(closed);
    if (show === inOld) show(true);   // a render of the caller brings a new onClose
    escAt(performance.now() + 1, true); after.push(closed);
    escAt(performance.now() + 1); after.push(closed);
    eq(name + ': closed after the opening press, its repeat, the next press', after.join(), wants);
    if (name === 'dialog') eq('dialog: Esc never reaches what stands behind', escAt(pressed), true);
    show(false);
  }

  const draftHook = join(dir, 'record.ts');
  await writeFile(draftHook, 'export { useRecordDraft } from ' + JSON.stringify(join(SRC, 'lib/useDraft.tsx')) + ';');
  const { useRecordDraft } = await load(draftHook, [livePlugin]);
  for (const [name, ok, want] of [['fails', false, '9 dirty'], ['throws', null, '9 dirty'], ['succeeds', true, '2 clean']]) {
    mount();
    let stored = { n: 1 };
    const look = () => render(() => useRecordDraft({ id: 'a', stored, save: async () => ({}) }));
    look().set({ n: 9 });
    await look().takeNext(async () => { if (ok === null) throw new Error('x'); if (ok) stored = { n: 2 }; look(); return ok; });
    look();
    if (!ok) stored = { n: 2 };   // the poll or the next reload
    const end = look();
    eq('Reload asked for, it ' + name, end.draft.n + (end.dirty ? ' dirty' : ' clean'), want);
    look().set({ n: 7 });
    stored = { n: 3 };
    eq('… and the reload after it', look().draft.n, 7);
  }

  // ── 6b. the question goes with what it was about ──────────────────────────
  const questionEntry = join(dir, 'question.ts');
  await writeFile(questionEntry, 'export { useDiscardGuard } from ' + JSON.stringify(join(SRC, 'lib/useDraft.tsx')) + ';');
  const { useDiscardGuard } = await load(questionEntry, [livePlugin]);
  mount();
  let left = 0;
  const asked = (unsaved) => render(() => useDiscardGuard(unsaved));
  const leave = (unsaved) => asked(unsaved).guard(() => { left += 1; });
  leave(false);
  eq('question, clean: leaves at once', [left, asked(false).asking].join(), '1,false');
  leave(true);
  eq('question, dirty: asks and stays', [left, asked(true).asking].join(), '1,true');
  asked(false);   // the dialog that asked closed, or its save was answered
  eq('question, its dialog closed: gone, also at the next opening', [left, asked(true).asking].join(), '1,false');
  leave(true);
  asked(true).dialog.props.onConfirm();
  eq('question, confirmed: leaves once', [left, asked(true).asking].join(), '2,false');

  mount();
  const hairEntry = join(dir, 'hair.ts');
  await writeFile(hairEntry, [['HairLiveControls', 'tabs/characters/HairLiveControls.tsx'], ['useRecordDraft', 'lib/useDraft.tsx'],
    ['hairstyleDraftOf', 'tabs/characters/hairstyleDraft.ts']]
    .map(([name, path]) => 'export { ' + name + ' } from ' + JSON.stringify(join(SRC, path)) + ';').join('\n'));
  const { HairLiveControls, useRecordDraft: useHairDraft, hairstyleDraftOf } = await load(hairEntry, [livePlugin]);
  const nodes = (n) => (Array.isArray(n) ? n.flatMap(nodes) : n && typeof n === 'object' ? [n, ...nodes(n.props?.children)] : []);
  const hd = { placement: { forward_m: 0.01, tilt_deg: null, width_scale: null, up_m: null, default_forward_m: 0,
    limits: { forward_m: 0.05, up_m: 0.05, tilt_deg: [-15, 30], width_scale: [0.5, 2] }, fitted: null },
    colour: { target: '#112233' }, chains: { stiffness: 1, limits: [0.2, 5], swing: true, count: 1, fitted: true } };
  const cutPanel = { saved: {}, at: [], limits: { max_cm: [3, 150], ends_cm: [0.5, 12] }, auto_ends_cm: 3 };
  const listening = listeners.size;
  const hairAsks = (mode, drags) => {
    mount();
    const stored = hairstyleDraftOf({ method: mode, hairdeck: hd, haar: { cut: cutPanel } });
    const show = () => render(() => {
      const { draft, set } = useHairDraft({ id: 'i', stored, save: async () => ({}) });
      return HairLiveControls({ mode, hd, draft, stored, onChange: set, info: {}, busy: false, previewSwings: 'swings',
        cutPanel: mode === 'haar' ? cutPanel : null, onRuler() {} });
    });
    let tree = show();
    for (const [label, value] of drags) {
      const node = nodes(tree).find((x) => x.props?.label === label || x.props?.['aria-label'] === label);
      node.props.onChange(node.props.label ? value : { target: { value } });
      tree = show();
    }
    return reloadAsks();
  };
  for (const [mode, label, value, saved] of [['hairdeck', 'Forward shift', 20, 10], ['hairdeck', 'Hair colour', '#445566', '#112233'],
    ['hairdeck', 'Stiffness', 2, 1], ['haar', 'Ends', 5, null]]) {
    eq('hair, nothing dragged (' + mode + ')', hairAsks(mode, []), false);
    eq('hair, ' + label + ' dragged', hairAsks(mode, [[label, value]]), true);
    if (saved !== null) eq('hair, ' + label + ' dragged back', hairAsks(mode, [[label, value], [label, saved]]), false);
  }
  mount();
  eq('hair controls gone: their listener too', listeners.size, listening);
  delete globalThis.document;

  // ── 6c. what a list reload may not take away ──────────────────────────────
  const hairList = readFileSync(join(SRC, 'tabs/characters/FieldHairstyles.tsx'), 'utf8');
  eq('Wear pins the shown hairstyle first', /if \(current\) setSelected\(current\.id\)\s+void wear\(h\.id\)/.test(hairList), true);
  const sheet = readFileSync(join(SRC, 'tabs/characters/CharactersTab.tsx'), 'utf8');
  eq('the open character with a draft is not read again', /if \(name === selected\) \{[^}]*if \(dirtyRef\.current === 0 && !panels\.hasUnsaved\(\)\) goTo\(name\)/.test(sheet), true);
  const itemsTab = readFileSync(join(SRC, 'tabs/items/ItemsTab.tsx'), 'utf8');
  const reloadBody = /const reload = useCallback\(async \(\) => \{([\s\S]*?)\n {2}\}, \[/.exec(itemsTab)[1];
  eq('a finished image keeps the draft', /<ItemMeshTab[\s\S]*?onImageMade=\{\(\) => \{ void reload\(\) \}\}/.test(itemsTab)
    && !/loadDraft|setDraft/.test(reloadBody), true);
  eq('Move asks first', /const move = useCallback\(\s*\(target: [^)]*\) => guard\(async/.test(itemsTab), true);

  // ── 6d. Start run: what counts as a change of a role ──────────────────────
  const { pickChanged } = await load(join(SRC, 'tabs/quests/questsModel.ts'));
  for (const [name, kind, pick, opened, want] of [['untouched', 'character', { name: 'Ann' }, { name: 'Ann' }, false],
    ['nothing proposed, nothing chosen', 'character', { name: '' }, undefined, false], ['chosen', 'character', { name: 'Ann' }, undefined, true],
    ['cleared', 'character', { name: '' }, { name: 'Ann' }, true], ['only the place of a room', 'room', { location_id: 'a', room_id: '' }, undefined, true]]) {
    eq('role, ' + name, pickChanged(kind, pick, opened), want);
  }

  // ── 7. the item's size field ──────────────────────────────────────────────
  const { parseItemSize } = await load(join(SRC, 'tabs/items/itemSize.ts'));
  const size = (text) => JSON.stringify(parseItemSize(text));
  for (const [text, want] of [['', '{"ok":true,"value":null}'], [' ', '{"ok":true,"value":null}'],
    ['0.25', '{"ok":true,"value":0.25}'], ['0,25', '{"ok":true,"value":0.25}'], ['0', '{"ok":false}'],
    ['-1', '{"ok":false}'], ['abc', '{"ok":false}'], ['5', '{"ok":true,"value":5}'], ['5.01', '{"ok":false}']]) {
    eq('size "' + text + '"', size(text), want);
  }

  // ── 8. every file with a dirty state ──────────────────────────────────────
  const STATE = /\b(?:const|let) \[?(?:\w*[dD]irty|\w*[cC]hanged|unsaved\w*|edited)\b(?! = (?:async )?(?:useCallback|\())/;
  const DRAFT = /\bconst (?:\[(?:draft|drafts|\w+Drafts?|\w+Edit|spec|form), |\{[^}=]*\bdraft\b[^}=]*\} = use(?:Record)?Draft\b)/;
  const ASKS = /\b(?:useDiscardGuard|useDiscardQuestion|useUnsavedGuard|useRecordDraft|registerUnsavedGuard)(?:<\w+>)?\(|\buseUnsavedScope\((?!\))|\bon(?:Dirty|Unsaved)\?*\.?\(/;
  /** No draft of their own, each with the reason. */
  const EXEMPT = {
    'lib/recordDraft.ts': 'the pure rules; useRecordDraft, which runs them, asks',
    'tabs/characters/BodyShapePanel.tsx': 'the draft lives in FieldBaseBody, which asks',
    'tabs/characters/BodyShapePreview.tsx': 'a redraw flag of the viewer',
    'components/MeshBackendDialog.tsx': 'the face counts of one request',
    'components/SliderInput.tsx': 'the typed number is handed over on blur',
    'tabs/characters/collisionChannelsModel.ts': 'pure preview function',
    'tabs/characters/freshnessText.ts': 'pure text function',
    'tabs/characters/hairstylesModel.ts': 'pure text function',
    'tabs/improvements/NewImprovementDialog.tsx': 'the label of one request',
    'tabs/items/ItemForm.tsx': 'the tag being typed; the item draft lives in ItemsTab, which asks',
    'tabs/map/Flights.tsx': 'MapTab asks for its draft',
    'tabs/map/HardBorders.tsx': 'MapTab asks for its draft',
    'tabs/map/Railways.tsx': 'MapTab asks for its draft',
    'tabs/map/placeDraft.ts': 'the pure rules of the map buffer; MapTab, which holds it, asks',
    'tabs/map/TerrainTools.tsx': 'number fields that hand over on blur; MapTab asks for the area',
    'tabs/props/PropModelPanel.tsx': 'the face budget goes into the change buffer of usePropWorkspace at every key',
    'tabs/props/PropsTab.tsx': 'usePropWorkspace asks; the tab only shows its count',
    'tabs/props/dims.ts': 'pure size function',
    'tabs/setup/AtmosphereZoneMap.tsx': 'the clicks of an outline being drawn; a finished one goes to SetupTab, which asks',
    'tabs/world/RoomLayoutEditor.tsx': 'edits the draft of LocationEditor, which asks',
  };
  const keeps = (text) => STATE.test(text) || DRAFT.test(text);
  for (const [line, want] of [['const [draft, setDraft] = useState(1)', true], ['const [drafts, setDrafts] = useState(1)', true],
    ['const [blendEdit, setBlendEdit] = useState(1)', true], ['const [spec, setSpec] = useState(1)', true],
    ['const [nameDraft, setNameDraft] = useState(1)', true], ['const { draft: spec, load } = useDraft()', true],
    ['const [busy, setBusy] = useState(1)', false], ['const { draft, train } = rail', false]]) eq('draft-like: ' + line, keeps(line), want);
  const keeping = files.filter((f) => keeps(readFileSync(f, 'utf8'))).map((f) => relative(SRC, f)).sort();
  const silent = keeping.filter((f) => !ASKS.test(readFileSync(join(SRC, f), 'utf8')) && !(f in EXEMPT));
  eq('files with a dirty state or a draft that never ask', silent.join('\n'), '');
  eq('exceptions without a dirty state', Object.keys(EXEMPT).filter((f) => !keeping.includes(f)).join(), '');
  const FORMS = ['setup/SetupTab', 'terrain/TerrainDetail', 'storyteller/StorytellerTab', 'quests/StoriesView',
    'characters/DailyScheduleGrid', 'characters/KnownLocationsEditor', 'characters/SecretsEditor',
    'characters/LinkedCharacterPanel', 'characters/PackagePanel', 'characters/MeshRepairPanel',
    'characters/CollisionScales', 'characters/CollisionChannels', 'intents/IntentsTab', 'events/EventsTab',
    'states/ValuesPane', 'world/LocationEditor', 'world/RoomEditor', 'world/LightEditors', 'world/HullStyleEditor',
    'characters/NewCharacterDialog', 'characters/NewNpcDialog', 'map/SurfaceTexturesTab',
    'props/SignBuildPanel', 'props/HouseBuildPanel', 'props/MotionBuildPanel', 'props/PropCreateForm',
    'scheduler/SchedulerTab', 'world/DescriptionSyncPanel'];
  const oldText = (path) => execFileSync('git', ['show', 'd2ceaea6e:' + path], { cwd: ROOT }).toString();
  for (const f of FORMS) {
    const path = 'frontend/src/tabs/' + f + '.tsx';
    const text = readFileSync(join(ROOT, path), 'utf8');
    eq(f + ' asks', ASKS.test(text), true);
    eq(f + ' has no listener of its own', text.includes('beforeunload'), false);
    eq(f + ' did not ask through the shared guard', /UnsavedGuard\(|useDiscardGuard\(/.test(oldText(path)), false);
  }
  /** The components of a source that open a modal with fields and never ask: a dirty state is not needed to be found. */
  const silentDialogs = (path, text) => text.split(/^(?=(?:export )?(?:default )?function |(?:export )?const [A-Z]\w* = )/m)
    .filter((part) => /<Modal\b|ga-modal-backdrop/.test(part) && /<(?:textarea|input|select)\b/.test(part) && !ASKS.test(part))
    .map((part) => path + '#' + /(?:function|const) (\w+)/.exec(part)[1]);
  const JOB = 'the choices of one request; nothing stored is edited';
  const PICK = 'picks or filters; nothing is typed that could be lost';
  const DIALOGS = {
    'tabs/characters/ExpressionsTab.tsx#ExpressionsTab': 'shows a prompt to copy',
    'tabs/props/PropActionsPanel.tsx#PropActionsPanel': PICK,
    'tabs/props/PropAssets.tsx#PropAssets': PICK,
    'tabs/props/PropsTab.tsx#PropsTab': PICK,
    'components/MeshBackendDialog.tsx#MeshBackendDialog': JOB,
    'components/PromptDialog.tsx#PromptDialog': 'one line',
    'tabs/characters/GarmentMeshView.tsx#GarmentMeshViewer': 'edits the draft of the piece dialog under it, which asks',
    'tabs/characters/MeshRegenerateDialog.tsx#MeshRegenerateDialog': JOB,
    'tabs/characters/ModelFaceActions.tsx#ModelFaceActions': JOB,
    'tabs/characters/OutfitBatchDialog.tsx#OutfitBatchDialog': JOB,
    'tabs/intents/CleanupDialog.tsx#CleanupDialog': PICK,
    'tabs/world/FurnishDialog.tsx#FurnishDialog': JOB,
    'tabs/world/ImageSetDialog.tsx#ImageSetDialog': JOB,
    '../../packages/player-ui/src/BelongingsPanel.tsx#ItemDetailModal': PICK,
    '../../packages/player-ui/src/GiftPicker.tsx#GiftPicker': PICK,
  };
  // The dialogs of the game too: a prompt typed there is as lost as one typed here.
  const played = readdirSync(join(ROOT, 'packages/player-ui/src'), { recursive: true }).map((f) => join(ROOT, 'packages/player-ui/src', f));
  const mute = [...files, ...played].filter((f) => f.endsWith('.tsx')).flatMap((f) => silentDialogs(relative(SRC, f), readFileSync(f, 'utf8')));
  eq('dialogs with fields that never ask', mute.filter((k) => !(k in DIALOGS)).join('\n'), '');
  eq('listed dialogs that are none any more', Object.keys(DIALOGS).filter((k) => !mute.includes(k)).join('\n'), '');
  for (const k of ['tabs/characters/TemplateParamsDialog.tsx#TemplateParamsDialog', 'tabs/map/BuildingDialog.tsx#BuildingDialog',
    'tabs/characters/FieldHairstyles.tsx#NewHairstyleDialog']) {
    const f = k.split('#')[0];
    eq(k + ' never asked in the old code', silentDialogs(f, oldText('frontend/src/' + f)).includes(k), true);
  }
  const soul = readFileSync(join(ROOT, 'packages/player-ui/src/character/SoulEditor.tsx'), 'utf8');
  eq('SoulEditor hands its state up', /onDirty\?\.\(dirty\)/.test(soul), true);
  eq('SoulEditor imports nothing of the admin', /from '[^']*frontend/.test(soul), false);

  // ── 9. the server-rendered pages ──────────────────────────────────────────
  /** Runs the page script against the few elements it names; answers what a click and a reload do. */
  async function templatesPage(source) {
    const els = {};
    const requests = [];
    const el = (id) => (els[id] ??= { id, value: '', textContent: '', className: '', hidden: false, disabled: false, options: [],
      on: {}, addEventListener(type, fn) { this.on[type] = fn; }, replaceChildren() { this.options = []; }, focus() {},
      appendChild(c) { this.options.push(...(c.options?.length ? c.options : [c])); }, classList: { add() {} } });
    const unload = [];
    const answers = [];
    const win = {
      addEventListener: (type, fn) => { if (type === 'beforeunload') unload.push(fn); },
      AdminCore: { debounce: (fn) => fn, handleUnauthorized() {}, askDiscard: async () => { win.asked += 1; return answers.shift(); } },
      asked: 0,
    };
    const body = (url) => (url === '/admin/templates/list'
      ? { templates: ['a.md', 'b.md'].map((path) => ({ path, kind: 'k', has_preview: false, override: true })) }
      : url.startsWith('/admin/templates/file') ? { content: 'text', shipped: 'text', origin: 'override', world: 'w' }
        : url === '/characters/list' ? { characters: [] } : { world: 'w' });
    vm.runInNewContext(source, {
      window: win, encodeURIComponent, setTimeout, clearTimeout,
      document: { getElementById: el, createElement: (tag) => el('new' + Math.random() + tag) },
      fetch: async (url, init) => {
        requests.push((init?.method || 'GET') + ' ' + url);
        if (win.fail || (win.failLoad && !init && url.startsWith('/admin/templates/file'))) return { ok: false, status: 500, text: async () => 'refused' };
        return { ok: true, status: 200, json: async () => body(url), text: async () => '' };
      },
    });
    const settle = () => new Promise((r) => { setTimeout(r, 20); });
    await settle();
    return {
      requests, answers, win, el,
      sel: el('sel-template'),
      async type() { el('editor').value = 'typed'; el('editor').on.input(); await settle(); },
      async pick(path) { el('sel-template').value = path; el('sel-template').on.change({ target: el('sel-template') }); await settle(); },
      async click(id) { el(id).on.click(); await settle(); },
      text: () => el('editor').value,
      reloadAsks() {
        let asks = false;
        for (const fn of unload) fn({ preventDefault() { asks = true; } });
        return asks;
      },
      deletes: () => requests.filter((r) => r.startsWith('DELETE')).length,
    };
  }
  const page = await templatesPage(readFileSync(join(ROOT, 'static/admin/templates.js'), 'utf8'));
  eq('templates, clean: a reload does not ask', page.reloadAsks(), false);
  const bar = () => ['btn-save', 'btn-discard'].map((id) => page.el(id).disabled).concat(page.el('unsaved-mark').hidden).join();
  eq('templates, clean: Save and Discard rest', bar(), 'true,true,true');
  await page.pick('b.md');
  eq('templates, clean: another template opens at once', page.win.asked, 0);
  await page.type();
  eq('templates, typed: a reload asks', page.reloadAsks(), true);
  eq('templates, typed: Save and Discard are awake', bar(), 'false,false,false');
  page.answers.push(true);
  page.win.fail = true;
  await page.click('btn-discard');
  eq('templates, discard with the load refused: the text stays, unsaved, and can be saved', [page.text(), page.reloadAsks(), bar()].join(),
    'typed,true,false,false,false');
  page.win.fail = false;
  page.win.asked = 0;
  page.answers.push(true);
  await page.click('btn-discard');
  eq('templates, discarded: asked, the stored text, Save rests', [page.win.asked, page.text(), bar()].join(), '1,text,true,true,true');
  page.win.asked = 0;
  await page.type();
  page.answers.push(false);
  await page.pick('a.md');
  eq('templates, typed, stay: asked, text and select stay',
    [page.win.asked, page.text(), page.sel.value].join(), '1,typed,b.md');
  page.answers.push(true);
  await page.pick('a.md');
  eq('templates, typed, discard: the other one is open', [page.win.asked, page.text(), page.sel.value].join(), '2,text,a.md');
  eq('templates, discarded: a reload does not ask', page.reloadAsks(), false);
  await page.click('btn-delete-override');
  eq('templates: the first click deletes nothing', page.deletes(), 0);
  await page.click('btn-delete-cancel');
  await page.click('btn-delete-override');
  await page.click('btn-delete-confirm');
  eq('templates: the confirmation deletes', page.deletes(), 1);
  // The page loaded anew; from here every load of a file is refused while the writes work.
  const unread = await templatesPage(readFileSync(join(ROOT, 'static/admin/templates.js'), 'utf8'));
  await unread.pick('a.md');
  await unread.type();
  unread.win.failLoad = true;
  await unread.click('btn-save');
  eq('templates, saved, the load after it refused: both are said, nothing is unsaved',
    [unread.el('status').textContent, unread.el('btn-save').disabled].join(), 'saved, but the load failed: refused,true');
  await unread.click('btn-delete-override');
  await unread.click('btn-delete-confirm');
  eq('templates, deleted, the load after it refused: both are said, it is no override any more, its text is unsaved',
    [unread.el('status').textContent, unread.el('origin').textContent, unread.reloadAsks()].join(), 'override deleted, but the load failed: refused,Shipped,true');
  const oldPage = await templatesPage(oldText('static/admin/templates.js'));
  await oldPage.pick('a.md');
  await oldPage.type();
  eq('old templates: a reload does not ask', oldPage.reloadAsks(), false);
  await oldPage.click('btn-delete-override');
  eq('old templates: the first click deleted', oldPage.deletes(), 1);

  // The settings page: the bar itself, cut out of the page script (the rest of it needs the whole schema).
  const settingsSrc = readFileSync(join(ROOT, 'static/admin/settings.js'), 'utf8');
  const barEls = Object.fromEntries(['btn-save', 'btn-discard', 'unsaved-mark'].map((id) => [id, {}]));
  let reloads = 0, listen;
  const settingsAnswers = [false, true];
  const barCtx = vm.createContext({ location: { reload() { reloads += 1; } },
    document: { getElementById: (id) => barEls[id], addEventListener: (_type, fn) => { listen = fn; } },
    window: { AdminCore: { askDiscard: async () => settingsAnswers.shift() } } });
  vm.runInContext('var DIRTY = false, MUTATION_REVISION = 0;'
    + settingsSrc.slice(settingsSrc.indexOf('/** Save · ●'), settingsSrc.indexOf('function touchPath(')), barCtx);
  const settingsBar = () => [barEls['btn-save'].textContent, barEls['btn-save'].disabled, barEls['btn-discard'].disabled,
    barEls['unsaved-mark'].hidden].join();
  barCtx.paintSaveBar();
  eq('settings, clean: Save and Discard rest', settingsBar(), 'Save,true,true,true');
  listen({ target: { matches: () => false } });
  eq('settings, a filter typed: still clean', settingsBar(), 'Save,true,true,true');
  listen({ target: { matches: () => true } });
  eq('settings, a field typed: Save and Discard are awake', settingsBar(), 'Save,false,false,false');
  barCtx.paintSaveBar(true);
  eq('settings, saving: both rest', settingsBar(), 'Saving…,true,true,false');
  await barCtx.discardConfig();
  eq('settings, discard, stay', [reloads, barCtx.DIRTY].join(), '0,true');
  await barCtx.discardConfig();
  eq('settings, discard: read again, without a second question', [reloads, barCtx.DIRTY].join(), '1,false');

  /** The Users page: its dialog, with the question answered from `answers`. */
  const usersPage = (source) => {
    const els = {};
    const el = (id) => (els[id] ??= { id, value: '', style: {}, innerHTML: '', textContent: '', open: false,
      classList: { add() { els[id].open = true; }, remove() { els[id].open = false; }, toggle() {} } });
    const unload = [], answers = [];
    let asked = 0, checked = ['Alpha'];
    const ctx = vm.createContext({ console, setTimeout: () => 0, fetch: () => new Promise(() => {}),
      document: { getElementById: el, querySelectorAll: () => checked.map((value) => ({ value })) },
      window: { location: {}, addEventListener: (type, fn) => { if (type === 'beforeunload') unload.push(fn); },
        AdminCore: { askDiscard: async () => { asked += 1; return answers.shift(); } } } });
    vm.runInContext(source, ctx);
    vm.runInContext("USERS = [{ id: 'u1', username: 'demo', role: 'user', allowed_characters: ['Alpha'] }]; CHARS = ['Alpha'];", ctx);
    return { ctx, el, answers, asked: () => asked, open: () => els['modal-bg'].open, check: (names) => { checked = names; },
      reloadAsks: () => unload.some((fn) => { let asks = false; fn({ preventDefault() { asks = true; } }); return asks; }) };
  };
  const users = usersPage(readFileSync(join(ROOT, 'static/admin/users.js'), 'utf8'));
  eq('users, dialog closed: a reload does not ask', users.reloadAsks(), false);
  users.ctx.openEdit('u1');
  eq('users, untouched: a reload does not ask', users.reloadAsks(), false);
  const userBar = () => [users.el('edit-save').textContent, users.el('edit-save').disabled, users.el('edit-discard').disabled,
    users.el('edit-unsaved').hidden].join();
  eq('users, untouched: Save and Discard rest', userBar(), 'Save,true,true,true');
  await users.ctx.leaveEdit();
  eq('users, untouched: Cancel closes at once', [users.asked(), users.open()].join(), '0,false');
  users.ctx.openEdit('u1');
  users.check([]);
  eq('users, a character unticked: a reload asks', users.reloadAsks(), true);
  users.ctx.paintEditBar();
  eq('users, a character unticked: Save and Discard are awake', userBar(), 'Save,false,false,false');
  users.check(['Alpha']);
  eq('users, ticked again: a reload does not ask', users.reloadAsks(), false);
  users.el('edit-password').value = 'x';
  users.answers.push(false, true);
  await users.ctx.leaveEdit();
  eq('users, a password typed, stay', [users.asked(), users.open(), users.el('edit-password').value].join(), '1,true,x');
  await users.ctx.leaveEdit();
  eq('users, discard', [users.asked(), users.open(), users.reloadAsks()].join(), '2,false,false');
  eq('users: the Cancel button asks', readFileSync(join(ROOT, 'app/routes/admin_settings.py'), 'utf8').includes('onclick="leaveEdit()">Cancel'), true);
  const oldUsers = usersPage(oldText('static/admin/users.js'));
  oldUsers.ctx.openEdit('u1');
  oldUsers.el('edit-password').value = 'x';
  eq('old users: a reload does not ask', oldUsers.reloadAsks(), false);

  /** The Roleplay tab of the models page with two models that have a preset. */
  const presetPage = async (source) => {
    const els = {};
    const el = (id) => (els[id] ??= { id, value: '', innerHTML: '', textContent: '', hidden: false, options: [],
      setAttribute() {}, addEventListener() {}, scrollIntoView() {} });
    const unload = [], answers = [];
    let asked = 0;
    el('rpPresetSource').value = 'card';
    el('rpProvider').value = 'P';
    const settle = () => new Promise((r) => { setTimeout(r, 10); });
    const ctx = vm.createContext({ console, setTimeout: () => 0, clearTimeout() {}, location: { hash: '' }, history: { replaceState() {} },
      localStorage: { getItem: () => null, setItem() {} }, document: { getElementById: el, querySelectorAll: () => [] },
      ModelCombobox: { render: () => '', attach: () => ({ reload() {} }) },
      fetch: async (url, init) => (url === '/admin/settings/llm-sampler-presets'
        ? { ok: true, json: async () => (init ? { preset: JSON.parse(init.body).preset }
          : { presets: { 'p::a': { source: 'own', note: 'note a' }, 'p::b': { source: 'card', note: 'note b' } } }) }
        : { ok: false, json: async () => ({}) }),
      window: { addEventListener: (type, fn) => { if (type === 'beforeunload') unload.push(fn); },
        AdminCore: { askDiscard: async () => { asked += 1; return answers.shift(); } } } });
    vm.runInContext(readFileSync(join(ROOT, 'static/admin/models.js'), 'utf8').replace(/loadData\(\);\s*suitInit\(\);\s*$/, ''), ctx);
    vm.runInContext(source, ctx);
    await settle();
    return { ctx, el, answers, asked: () => asked, note: () => el('rpPresetNote').value,
      async pick(model) { el('rpModel').value = model; ctx.rpApplyModelPreset(); await settle(); },
      reloadAsks: () => unload.some((fn) => { let asks = false; fn({ preventDefault() { asks = true; } }); return asks; }) };
  };
  const preset = await presetPage(readFileSync(join(ROOT, 'static/admin/models-rp.js'), 'utf8'));
  await preset.pick('a');
  eq('preset, loaded: no question', [preset.asked(), preset.note(), preset.reloadAsks()].join(), '0,note a,false');
  preset.el('rpPresetNote').value = 'typed';
  eq('preset, typed: a reload asks', preset.reloadAsks(), true);
  preset.answers.push(false, true);
  await preset.pick('b');
  eq('preset, typed, stay: the note stays', [preset.asked(), preset.note()].join(), '1,typed');
  await preset.pick('b');
  eq('preset, typed, discard: the note of the model', [preset.asked(), preset.note(), preset.reloadAsks()].join(), '2,note b,false');
  preset.el('rpPresetNote').value = 'mine';
  await preset.ctx.rpSavePreset();
  eq('preset, saved: a reload does not ask', preset.reloadAsks(), false);
  const oldPreset = await presetPage(oldText('static/admin/models-rp.js'));
  oldPreset.el('rpPresetNote').value = 'typed';
  await oldPreset.pick('b');
  eq('old preset: the typed note was replaced', oldPreset.note(), 'note b');

  const settingsAsks = (source, dirtyNow) => {
    const m = /window\.addEventListener\('beforeunload', (\w+)\);/.exec(source);
    if (!m) return 'no listener';
    const body = new RegExp('function ' + m[1] + '\\(e\\) \\{[\\s\\S]*?\\n\\}').exec(source)[0];
    let asks = false;
    vm.runInNewContext('let DIRTY = ' + dirtyNow + ';\n' + body + '\n' + m[1] + '(e);',
      { e: { preventDefault() { asks = true; } } });
    return asks;
  };
  const settings = readFileSync(join(ROOT, 'static/admin/settings.js'), 'utf8');
  eq('settings, dirty: a reload asks', settingsAsks(settings, true), true);
  eq('settings, clean: a reload does not ask', settingsAsks(settings, false), false);
  eq('settings: the confirmed Reload does not ask again', /DIRTY = false;\s*location\.reload\(\)/.test(settings), true);
  eq('old settings', settingsAsks(oldText('static/admin/settings.js'), true), 'no listener');
} finally {
  await rm(dir, { recursive: true, force: true });
}

console.log(passed + ' passed, ' + failed + ' failed');
process.exit(failed ? 1 : 0);
