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
 *   The draft of a record reloaded under its editor (lib/recordDraft), record a = {n: 1} loaded as r1:
 *     reload r2 = {n: 2}, clean              -> draft 2, loaded r2
 *     edited to 9, reload r2                 -> draft 9 kept, loaded still r1, dirty
 *     … set back to 1 by hand                -> clean (compared with what it was made from)
 *     edited to 9, record b = {n: 5}         -> draft 5, clean
 *     edited to 9, saved(9), reload r9       -> draft 9, loaded r9, clean
 *     edited to 9, saved(9), typed 10, r9    -> draft 10 kept, dirty
 *     edited to 9, Reload asked for, r2      -> draft 2, clean; the reload after that keeps edits again
 *   Item size ("" = default): "" -> null; "0.25", "0,25" -> 0.25; "0", "-1", "abc", "5.01" -> refused.
 *   Every file that keeps a dirty state asks through the hook or hands the state up; an exception is listed with its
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

  // ── 6. a reload under an edited draft ─────────────────────────────────────
  const rec = await load(join(SRC, 'lib/recordDraft.ts'));
  const copy = (s) => ({ ...s });
  const r1 = { n: 1 }, r2 = { n: 2 }, r9 = { n: 9 };
  const edit = (s, n) => ({ ...s, draft: { n } });
  const says = (s) => s.draft.n + (rec.recordDirty(s) ? ' dirty' : ' clean') + ' of ' + s.loaded.n;
  const open = rec.openRecord('a', r1, copy);
  eq('opened', says(open), '1 clean of 1');
  eq('same source: the same state', rec.syncRecord(open, 'a', r1, copy) === open, true);
  eq('clean, reload', says(rec.syncRecord(open, 'a', r2, copy)), '2 clean of 2');
  const kept = rec.syncRecord(edit(open, 9), 'a', r2, copy);
  eq('edited, reload', says(kept), '9 dirty of 1');
  eq('… set back by hand', says(edit(kept, 1)), '1 clean of 1');
  eq('edited, another record', says(rec.syncRecord(edit(open, 9), 'b', { n: 5 }, copy)), '5 clean of 5');
  const sent = rec.savedRecord(edit(open, 9), { n: 9 });
  eq('saved, reload', says(rec.syncRecord(sent, 'a', r9, copy)), '9 clean of 9');
  eq('saved, typed on, reload', says(rec.syncRecord(edit(sent, 10), 'a', r9, copy)), '10 dirty of 1');
  const taken = rec.syncRecord({ ...edit(open, 9), taking: true }, 'a', r2, copy);
  eq('edited, Reload asked for', says(taken), '2 clean of 2');
  eq('… only once', says(rec.syncRecord(edit(taken, 7), 'a', r9, copy)), '7 dirty of 2');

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
  const ASKS = /\b(?:useDiscardGuard|useUnsavedGuard|registerUnsavedGuard)\(|\bon(?:Dirty|Unsaved)\?*\.?\(/;
  /** No draft of their own, each with the reason. */
  const EXEMPT = {
    'tabs/characters/BodyShapePanel.tsx': 'the draft lives in FieldBaseBody, which asks',
    'tabs/characters/BodyShapePreview.tsx': 'a redraw flag of the viewer',
    'tabs/characters/FootwearSteps.tsx': 'the width cap is stored on release',
    'tabs/characters/WardrobeTab.tsx': 'counts mode changes that are already stored',
    'tabs/characters/collisionChannelsModel.ts': 'pure preview function',
    'tabs/characters/freshnessText.ts': 'pure text function',
    'tabs/characters/hairstylesModel.ts': 'pure text function',
    'tabs/map/Flights.tsx': 'MapTab asks for its draft',
    'tabs/map/HardBorders.tsx': 'MapTab asks for its draft',
    'tabs/map/Railways.tsx': 'MapTab asks for its draft',
    'tabs/poses/ContactRelations.tsx': 'the drafts live in ClipLibrary, which hands its state up',
    'tabs/props/PropsTab.tsx': 'usePropWorkspace asks; the tab only shows its count',
    'tabs/props/dims.ts': 'pure size function',
    'tabs/world/RoomLayoutEditor.tsx': 'edits the draft of LocationEditor, which asks',
  };
  const keeping = files.filter((f) => STATE.test(readFileSync(f, 'utf8'))).map((f) => relative(SRC, f)).sort();
  const silent = keeping.filter((f) => !ASKS.test(readFileSync(join(SRC, f), 'utf8')) && !(f in EXEMPT));
  eq('files with a dirty state that never ask', silent.join('\n'), '');
  eq('exceptions without a dirty state', Object.keys(EXEMPT).filter((f) => !keeping.includes(f)).join(), '');
  const FORMS = ['setup/SetupTab', 'terrain/TerrainDetail', 'storyteller/StorytellerTab', 'quests/StoriesView',
    'items/ItemMeshTab', 'characters/DailyScheduleGrid', 'characters/KnownLocationsEditor', 'characters/SecretsEditor',
    'characters/LinkedCharacterPanel', 'characters/PackagePanel', 'characters/MeshRepairPanel',
    'characters/CollisionScales', 'characters/CollisionChannels', 'intents/IntentsTab', 'events/EventsTab',
    'states/ValuesPane', 'world/LocationEditor', 'world/RoomEditor', 'world/LightEditors', 'world/HullStyleEditor'];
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
    .filter((part) => part.includes('ga-modal-backdrop') && /<(?:textarea|input|select)\b/.test(part) && !ASKS.test(part))
    .map((part) => path + '#' + /(?:function|const) (\w+)/.exec(part)[1]);
  const JOB = 'the choices of one request; nothing stored is edited';
  const PICK = 'picks or filters; nothing is typed that could be lost';
  const DIALOGS = {
    'App.tsx#App': PICK,
    'components/AnimateDialog.tsx#AnimateDialog': JOB,
    'components/ImageGenDialog.tsx#ImageGenDialog': JOB,
    'components/MeshBackendDialog.tsx#MeshBackendDialog': JOB,
    'components/PromptDialog.tsx#PromptDialog': 'one line',
    'tabs/characters/GarmentMeshView.tsx#GarmentMeshViewer': PICK,
    'tabs/characters/MeshRegenerateDialog.tsx#MeshRegenerateDialog': JOB,
    'tabs/characters/ModelFaceActions.tsx#ModelFaceActions': JOB,
    'tabs/characters/NewCharacterDialog.tsx#NewCharacterDialog': 'a name and a template',
    'tabs/characters/NewNpcDialog.tsx#NewNpcDialog': JOB,
    'tabs/characters/OutfitBatchDialog.tsx#OutfitBatchDialog': JOB,
    'tabs/characters/PackagePanelFields.tsx#ItemPickerDialog': PICK,
    'tabs/characters/TemplateSelector.tsx#TemplateSelector': PICK,
    'tabs/characters/WardrobeGarment.tsx#GarmentPieceDialog': JOB,
    'tabs/improvements/NewImprovementDialog.tsx#NewImprovementDialog': JOB,
    'tabs/intents/CleanupDialog.tsx#CleanupDialog': PICK,
    'tabs/marketplace/CollectionBuilder.tsx#CollectionBuilder': JOB,
    'tabs/poses/PoseAnimationDialog.tsx#PoseAnimationDialog': JOB,
    'tabs/poses/PoseTransitionChoice.tsx#PoseTransitionChoice': PICK,
    'tabs/poses/PoseTransitionDialog.tsx#PoseTransitionDialog': JOB,
    'tabs/props/PictureVariantDialog.tsx#PictureVariantDialog': JOB,
    'tabs/props/PropImageDialog.tsx#PropImageDialog': JOB,
    'tabs/quests/GenerateDialog.tsx#GenerateDialog': JOB,
    'tabs/quests/StartRunDialog.tsx#StartRunDialog': JOB,
    'tabs/world/FurnishDialog.tsx#FurnishDialog': JOB,
    'tabs/world/ImageSetDialog.tsx#ImageSetDialog': JOB,
    'tabs/world/LocationGallery.tsx#LocationGallery': PICK,
  };
  const mute = files.filter((f) => f.endsWith('.tsx')).flatMap((f) => silentDialogs(relative(SRC, f), readFileSync(f, 'utf8')));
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
      AdminCore: { debounce: (fn) => fn, handleUnauthorized() {}, askDialog: async () => { win.asked += 1; return answers.shift(); } },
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
        return { ok: true, status: 200, json: async () => body(url), text: async () => '' };
      },
    });
    const settle = () => new Promise((r) => { setTimeout(r, 20); });
    await settle();
    return {
      requests, answers, win,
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
  await page.pick('b.md');
  eq('templates, clean: another template opens at once', page.win.asked, 0);
  await page.type();
  eq('templates, typed: a reload asks', page.reloadAsks(), true);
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
  const oldPage = await templatesPage(oldText('static/admin/templates.js'));
  await oldPage.pick('a.md');
  await oldPage.type();
  eq('old templates: a reload does not ask', oldPage.reloadAsks(), false);
  await oldPage.click('btn-delete-override');
  eq('old templates: the first click deleted', oldPage.deletes(), 1);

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
