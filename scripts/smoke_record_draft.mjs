#!/usr/bin/env node
/**
 * Smoke run for the draft of one stored record and its one Save: the pure rules (frontend/src/lib/recordDraft.ts), the
 * hook on top (useRecordDraft, lib/useDraft) and the same thing for the server pages (AdminCore.recordDraft,
 * static/admin/admin-core.js). ONE table of cases runs against all three.
 *
 * Usage:  node scripts/smoke_record_draft.mjs
 *
 * EXPECTED, DERIVED BY HAND
 *   The rule: a field is unsaved while its value differs from the stored one. Record a = {name: "a", tint: null, size: 1}.
 *   A line reads: name tint size | clean or dirty | the version a save may name (v1, v2, …).
 *     opened                                              a null 1 | clean | v1
 *     name set to "x", then back to "a"                   x: dirty; a: clean
 *     null is a value: tint null -> "" and -> "#fff" dirty, back to null clean; stored "#fff" set to null dirty, and the
 *       save sends {tint: null}. A number field emptied by hand (NaN) over a stored null is dirty
 *     same id, v2 = {b, null, 2}, name edited to "x"      x null 2 | dirty (size was clean: taken; name was edited: kept).
 *       name changed under the edit, so the save still names v1 and is refused where a revision guards the record
 *     same id, v2 = {a, null, 2}, name edited             x null 2 | dirty | v2: nobody touched the edited field
 *     … edited to "b" by hand, which is what v2 holds     clean | v2;  discard: b null 2 | clean | v2
 *     clash with v2, then v3 = {b, null, 3}               x null 3 | dirty | v1: still the version before the clash
 *     another id                                          its own values, clean, whatever was edited
 *     the same object again                               nothing changes, the edit stays
 *     name and size edited, the save fails for size       the save got {name, size}; dirty; the next save gets {size} alone
 *     all fields saved, not read again yet                clean, the sent values stay; discard keeps them (they are stored)
 *     saved "x", read again as " x" trimmed to "X"        X | clean
 *     typed "y" while the save of "x" runs                y | dirty, then the next save gets {name: "y"}
 *     the save throws                                     everything stays unsaved; the message is "Error: …"
 *     another record opened while the save runs           the new record is untouched by its end; a failed or partly
 *       failed save of the one before is still said — the server bar names the record ("a: Error: no"), and a record that
 *       was closed meanwhile says it in a dialog
 *     a second Save while one runs                        one write
 *     saved over a clash (somebody wrote v2, the server took ours) -> the clash is over: the version is v2
 *   What is said: default "Saved"; the save's own message; '' says nothing; a part refused = "Not everything was saved …".
 *   Values: {a: 1, b: undefined} equals {a: 1}; the order of keys does not count, the order of a list does; null, 0, "",
 *   false and a missing key: null equals none of them.
 *   Server bar: Save and Discard changes rest while clean, the mark stands only while dirty; the browser asks before a
 *   reload exactly while one of the open drafts is dirty, and never after close().
 */
import { readFileSync } from 'node:fs';
import { mkdtemp, rm, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import vm from 'node:vm';

const ROOT = fileURLToPath(new URL('..', import.meta.url));
const LIB = join(ROOT, 'frontend/src/lib');
const require_ = createRequire(join(ROOT, 'frontend/package.json'));
const esbuild = require_('esbuild');
const dir = await mkdtemp(join(tmpdir(), 'record-draft-'));

let failed = 0;
let passed = 0;
function eq(label, actual, expected) {
  if (Object.is(actual, expected)) { passed += 1; return; }
  failed += 1;
  console.error('FAIL ' + label + ': got ' + JSON.stringify(actual) + ', want ' + JSON.stringify(expected));
}

let bundles = 0;
async function load(entry, stubs = {}) {
  const outfile = join(dir, 'bundle' + (bundles += 1) + '.mjs');
  await esbuild.build({
    entryPoints: [entry], outfile, bundle: true, format: 'esm', jsx: 'automatic', platform: 'neutral', logLevel: 'silent',
    absWorkingDir: ROOT, plugins: [{ name: 'stubs', setup(build) {
      build.onResolve({ filter: /.*/ }, (a) => (a.path in stubs ? { path: a.path, namespace: 'stub' } : null));
      build.onLoad({ filter: /.*/, namespace: 'stub' }, (a) => ({ contents: stubs[a.path], loader: 'js' }));
    } }],
  });
  return import('file://' + outfile);
}

/** A save the case ends by hand; `writes` holds what each one was given. */
function server() {
  const s = { writes: [], said: [], answer: null };
  s.write = (changed) => new Promise((resolve, reject) => {
    s.writes.push(changed);
    s.answer = (result) => (result instanceof Error ? reject(result) : resolve(result));
  });
  return s;
}

// ── the three forms of the one thing, behind the same handle ────────────────
const rules = await load(join(LIB, 'recordDraft.ts'));
function pure(id, stored, source) {
  const s = server();
  let state = rules.openRecord(id, stored, source);
  return {
    s,
    look: () => [state.draft, rules.recordDirty(state), rules.recordLoaded(state)],
    set: (patch) => { state = rules.setFields(state, patch); },
    read: (...next) => { state = rules.syncRecord(state, ...next); },
    discard: () => { state = rules.discardRecord(state); },
    save: async () => {
      const sent = state;
      const { failed: refused } = await s.write(rules.changedFields(sent));
      state = rules.savedRecord(state, sent, refused);
    },
  };
}

const host = { slots: [], at: 0, again: false, said: [] };
globalThis.__host = host;
globalThis.window = { addEventListener() {}, removeEventListener() {} };
const { useRecordDraft } = await load(join(LIB, 'useDraft.tsx'), {
  react: `const h = globalThis.__host;
    const slot = (make) => { const i = h.at++; if (!(i in h.slots)) h.slots[i] = make(); return h.slots[i]; };
    const same = (a, b) => a && b && a.length === b.length && a.every((x, i) => Object.is(x, b[i]));
    export const useState = (v) => { const s = slot(() => { const c = { value: typeof v === 'function' ? v() : v };
      c.set = (n) => { const next = typeof n === 'function' ? n(c.value) : n; if (!Object.is(next, c.value)) { c.value = next; h.again = true; } };
      return c; }); return [s.value, s.set]; };
    export const useRef = (v) => slot(() => ({ current: v }));
    export const useMemo = (f, d) => { const s = slot(() => ({})); if (!same(s.d, d)) { s.v = f(); s.d = d; } return s.v; };
    export const useCallback = (f, d) => useMemo(() => f, d);
    export const useEffect = () => {}; export const createContext = () => ({}); export const useContext = () => null;`,
  'react/jsx-runtime': 'export const jsx = () => null; export const jsxs = jsx;',
  '@anima/player-ui': 'export const useDiscardQuestion = () => ({});',
  '../i18n/I18nProvider': 'export const useI18n = () => ({ t: (s) => s });',
  './Toast': 'export const useToast = () => ({ toast: (text) => globalThis.__host.said.push(text) });',
});
function hook(id, stored, source) {
  const s = server();
  host.slots = [];
  host.said = s.said;
  let shown = [id, stored, source];
  const render = () => {
    let out;
    do {
      host.again = false;
      host.at = 0;
      out = useRecordDraft({ id: shown[0], stored: shown[1], source: shown[2], save: s.write });
    } while (host.again);
    return out;
  };
  return {
    s,
    look: () => { const r = render(); return [r.draft, r.dirty, r.loaded]; },
    set: (patch) => render().set(patch),
    read: (...next) => { shown = next; render(); },
    discard: () => render().discard(),
    save: () => render().save(),
  };
}

const listeners = new Set();
const records = [];
class Node {
  constructor(tag) { Object.assign(this, { tag, children: [], style: {}, on: {} }); }
  appendChild(node) { this.children.push(node); }
  addEventListener(type, fn) { this.on[type] = fn; }
  setAttribute() {}
}
const page = {
  window: { addEventListener: (type, fn) => listeners.add(fn), removeEventListener: (type, fn) => listeners.delete(fn) },
  document: { createElement: (tag) => new Node(tag), body: new Node('body'), addEventListener() {} },
  setTimeout: () => 0,
};
vm.runInNewContext(readFileSync(join(ROOT, 'static/admin/admin-core.js'), 'utf8'), page);
const reloadAsks = () => {
  let asks = false;
  for (const fn of listeners) fn({ preventDefault: () => { asks = true; } });
  return asks;
};
function serverPage(id, stored, source) {
  const s = server();
  const record = page.window.AdminCore.recordDraft({ id, stored, source, save: s.write });
  records.push(record);
  const text = record.bar.children[3];
  return {
    s,
    record,
    look: () => [record.draft, record.dirty, record.loaded],
    set: (patch) => record.set(patch),
    read: (...next) => record.load(...next),
    discard: () => record.discard(),
    save: async () => { await record.save(); if (text.textContent) s.said.push(text.textContent); },
  };
}

try {
  const rec = (name, tint, size) => ({ name, tint, size });
  const tick = () => new Promise((resolve) => { setTimeout(resolve, 0); });
  for (const [form, make] of [['rules', pure], ['hook', hook], ['server page', serverPage]]) {
    const is = (label, h, want) => {
      const [draft, dirty, version] = h.look();
      eq(form + ': ' + label, [draft.name, draft.tint, draft.size].join(' ').replace('  ', ' null ')
        + (dirty ? ' | dirty | ' : ' | clean | ') + version, want);
    };
    const sent = (label, h, want) => eq(form + ': ' + label, JSON.stringify(h.s.writes.at(-1)), want);
    const open = () => make('a', rec('a', null, 1), 'v1');
    /** One whole save with this answer. */
    const store = async (h, answer = {}) => { const run = h.save(); h.s.answer(answer); await run; };

    let h = open();
    is('opened', h, 'a null 1 | clean | v1');
    h.set({ name: 'x' });
    is('edited', h, 'x null 1 | dirty | v1');
    h.set({ name: 'a' });
    is('set back', h, 'a null 1 | clean | v1');

    // null
    h.set({ tint: '' });
    eq(form + ': null -> ""', h.look()[1], true);
    h.set({ tint: '#fff' });
    is('null -> a colour', h, 'a #fff 1 | dirty | v1');
    h.set({ tint: null });
    is('back to null', h, 'a null 1 | clean | v1');
    h.set({ tint: NaN });
    eq(form + ': null -> NaN', h.look()[1], true);
    h = make('a', rec('a', '#fff', 1), 'v1');
    h.set({ tint: null });
    is('a colour -> null', h, 'a null 1 | dirty | v1');
    await store(h);
    sent('null is sent', h, '{"tint":null}');
    is('null is stored', h, 'a null 1 | clean | v1');

    // read again
    h = open();
    h.read('a', rec('b', '#fff', 2), 'v2');
    is('clean, read again', h, 'b #fff 2 | clean | v2');
    h = open();
    h.set({ name: 'x' });
    const v2 = rec('a', null, 2);
    h.read('a', v2, 'v2');
    is('edited, another field changed', h, 'x null 2 | dirty | v2');
    h.read('a', v2, 'v2');
    is('the same object again', h, 'x null 2 | dirty | v2');
    h = open();
    h.set({ name: 'x' });
    h.read('a', rec('b', null, 2), 'v2');
    is('edited, the same field changed', h, 'x null 2 | dirty | v1');
    h.read('a', rec('b', null, 3), 'v3');
    is('… and read once more', h, 'x null 3 | dirty | v1');
    h.set({ name: 'b' });
    is('… set to the new stored value', h, 'b null 3 | clean | v3');
    h.set({ name: 'x' });
    h.discard();
    is('… discarded', h, 'b null 3 | clean | v3');
    h.set({ name: 'x' });
    h.read('b', rec('n', null, 5), 'w1');
    is('another record', h, 'n null 5 | clean | w1');

    // a save, whole and in part
    h = open();
    h.set({ name: 'x', size: 9 });
    await store(h, { failed: ['size'] });
    sent('both were sent', h, '{"name":"x","size":9}');
    is('size was refused', h, 'x null 9 | dirty | v1');
    await store(h);
    sent('only size is left', h, '{"size":9}');
    is('all stored', h, 'x null 9 | clean | v1');
    h.set({ name: 'y' });
    h.discard();
    is('discard goes back to what was stored', h, 'x null 9 | clean | v1');
    h.read('a', rec('X', null, 9), 'v2');
    is('the server corrected it', h, 'X null 9 | clean | v2');

    h = open();
    h.set({ name: 'x' });
    let run = h.save();
    h.look();
    h.set({ name: 'y' });
    h.s.answer({});
    await run;
    is('typed on while it ran', h, 'y null 1 | dirty | v1');
    await store(h);
    sent('… the next save', h, '{"name":"y"}');

    h = open();
    h.set({ name: 'x' });
    run = h.save();
    h.read('b', rec('n', null, 5), 'w1');
    h.set({ size: 6 });
    h.s.answer({});
    await run;
    is('another record while it ran', h, 'n null 6 | dirty | w1');

    h = open();
    h.set({ name: 'x' });
    h.read('a', rec('b', null, 1), 'v2');
    await store(h);
    h.set({ name: 'z' });
    is('saved over a clash, typed on', h, 'z null 1 | dirty | v2');

    if (form === 'rules') continue;   // what is said and the running save belong to the two forms on top
    h = open();
    await h.save();
    eq(form + ': clean: nothing is written', h.s.writes.length, 0);
    h.set({ name: 'x' });
    run = h.save();
    h.look();
    await h.save();
    eq(form + ': a second Save while one runs', h.s.writes.length, 1);
    h.s.answer(new Error('no'));
    await run;
    is('the save threw', h, 'x null 1 | dirty | v1');
    eq(form + ': … and says so', h.s.said.at(-1), 'Error: no');
    for (const [answer, says] of [[{ failed: ['name'] }, 'Not everything was saved — the rest is still marked as unsaved'],
      [{ failed: ['name'], message: 'name is taken' }, 'name is taken'], [{}, 'Saved'],
      [{ message: 'Saved · fit is due' }, 'Saved · fit is due'], [{ message: '' }, undefined]]) {
      h.set({ name: 'x' + h.s.writes.length });
      h.s.said.length = 0;
      await store(h, answer);
      eq(form + ': says ' + says, h.s.said.at(-1), says);
    }
    await tick();
  }

  // ── a save that fails after its record was left ───────────────────────────
  for (const [answer, says] of [[new Error('no'), 'a: Error: no'], [{ failed: ['name'] }, 'a: Not everything was saved']]) {
    const left = serverPage('a', rec('a', null, 1), 'v1');
    left.set({ name: 'x' });
    const run = left.save();
    left.read('b', rec('n', null, 5), 'w1');
    left.s.answer(answer);
    await run;
    eq('server page: left, ' + says, left.s.said.at(-1), says);
    eq('server page: … the new record', left.look()[1], false);
  }
  const gone = serverPage('a', rec('a', null, 1), 'v1');
  gone.set({ name: 'x' });
  const last = gone.save();
  gone.record.close();
  gone.s.answer(new Error('no'));
  await last;
  eq('server page: closed, says it in a dialog', page.document.body.children.at(-1)?.children[0].children[0].textContent, 'a: Error: no');

  // ── what counts as equal, in both copies of the rule ──────────────────────
  const { sameValue } = rules;
  for (const [name, same] of [['rules', sameValue], ['server page', page.sameValue]]) {
    for (const [a, b, want] of [[{ a: 1, b: undefined }, { a: 1 }, true], [{ a: 1, b: 2 }, { b: 2, a: 1 }, true],
      [[1, 2], [2, 1], false], [[1], [1, undefined], false], [[], {}, false], [{ a: [{ b: null }] }, { a: [{ b: null }] }, true],
      [null, undefined, false], [null, 0, false], [null, '', false], [null, false, false], [null, {}, false], [NaN, NaN, true]]) {
      eq(name + ': ' + JSON.stringify(a) + ' = ' + JSON.stringify(b), same(a, b), want);
      eq(name + ': ' + JSON.stringify(b) + ' = ' + JSON.stringify(a), same(b, a), want);
    }
  }

  // ── the bar of the server pages and the browser's question ────────────────
  const { record } = serverPage('bar', { n: 1 }, 'v1');
  const bar = () => { const [save, mark, discard] = record.bar.children;
    return [save.textContent, save.disabled, mark.textContent, !mark.hidden, discard.textContent, discard.disabled].join(); };
  eq('bar, clean', bar(), 'Save,true,● Unsaved changes,false,Discard changes,true');
  record.set({ n: 2 });
  eq('bar, dirty', bar(), 'Save,false,● Unsaved changes,true,Discard changes,false');
  record.bar.children[2].on.click();
  eq('bar, Discard changes pressed', bar() + record.draft.n, 'Save,true,● Unsaved changes,false,Discard changes,true1');
  eq('clean: guard lets through', await record.guard(), true);

  for (const other of records) other.close();
  eq('all closed: no listener', listeners.size, 0);
  const one = serverPage('one', { n: 1 }, 'v1').record;
  const two = serverPage('two', { n: 1 }, 'v1').record;
  eq('two drafts, one listener', listeners.size, 1);
  eq('both clean: a reload does not ask', reloadAsks(), false);
  one.set({ n: 2 });
  eq('one dirty: it asks', reloadAsks(), true);
  one.close();
  eq('the dirty one closed: it does not', reloadAsks(), false);
  two.close();
  eq('both closed: no listener', listeners.size, 0);
} finally {
  await rm(dir, { recursive: true, force: true });
}
console.log((failed ? 'FAILED' : 'PASS') + ': record draft, ' + passed + ' passed, ' + failed + ' failed');
process.exit(failed ? 1 : 0);
