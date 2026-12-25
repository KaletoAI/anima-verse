// Usage: node packages/player-ui/selfPanel.test.mjs
// The activity field of the real SelfPanel, driven through its own handlers. Leaving it unedited sends nothing, also
// when the poll brought another activity while the player was in it; an edited text is sent once, trimmed.
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import ts from 'typescript';
import React from 'react';

const require = createRequire(import.meta.url);
const root = dirname(fileURLToPath(import.meta.url));
const cache = new Map();
let self = { avatar: 'Ann', mood: '', activity: 'Dancing: at the crowd', status_effects: {}, conditions: [] };
const sent = [];
const stubs = {
  './usePolling': { usePoll: () => ({ data: self, error: null, refresh: async () => {} }) },
  './Toast': { useToast: () => ({ toast() {} }) },
  './I18nProvider': { useI18n: () => ({ lang: 'en', t: source => source }) },
  './ZoomButton': { useEnlarge: () => () => ({}) },
  './PropActionsPanel': { PropActionsPanel: () => null },
};
function load(path) {
  if (cache.has(path)) return cache.get(path).exports;
  const module = { exports: {} };
  cache.set(path, module);
  const code = ts.transpileModule(readFileSync(path, 'utf8'), { fileName: path, compilerOptions: {
    module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX, esModuleInterop: true,
  } }).outputText;
  new Function('require', 'module', 'exports', code)(specifier => {
    if (stubs[specifier]) return stubs[specifier];
    if (specifier.endsWith('.css')) return {};
    if (!specifier.startsWith('.')) return require(specifier);
    const base = resolve(dirname(path), specifier);
    return load([base + '.ts', base + '.tsx'].find(existsSync));
  }, module, module.exports);
  return module.exports;
}
globalThis.window = Object.assign(new EventTarget(), { location: { href: 'http://localhost/?lang=en' },
  localStorage: { getItem: () => null }, navigator: { language: 'en' } });
globalThis.fetch = async (url, options) => {
  sent.push([url, JSON.parse(options.body)]);
  return new Response('{"ok": true}', { status: 200 });
};
const { SelfPanel } = load(resolve(root, 'src/SelfPanel.tsx'));

// Root state and effects without a browser DOM, as in othersActions.test.mjs.
const cells = [], deps = [];
let cursor = 0, pending = [];
const hooks = {
  useState(initial) {
    const i = cursor++;
    if (!(i in cells)) cells[i] = typeof initial === 'function' ? initial() : initial;
    return [cells[i], next => { cells[i] = typeof next === 'function' ? next(cells[i]) : next; }];
  },
  useRef(initial) { return hooks.useState(() => ({ current: initial }))[0]; },
  useCallback: fn => fn, useMemo: fn => fn(),
  useEffect(fn, now) {
    const i = cursor++;
    if (!deps[i] || now.some((dep, k) => dep !== deps[i][k])) { deps[i] = now; pending.push(fn); }
  },
};
const dispatcher = React.__SECRET_INTERNALS_DO_NOT_USE_OR_YOU_WILL_BE_FIRED.ReactCurrentDispatcher;
const elements = node => Array.isArray(node) ? node.flatMap(elements)
  : node && typeof node === 'object' ? [node, ...elements(node.props?.children)] : [];
function field() {
  let tree;
  for (let pass = 0; pass < 3; pass++) {
    const before = dispatcher.current;
    cursor = 0; dispatcher.current = hooks;
    try { tree = SelfPanel({}); } finally { dispatcher.current = before; }
    for (const effect of pending.splice(0)) effect();
  }
  return elements(tree).find(node => node.type === 'input' && node.props.placeholder === 'What are you doing?').props;
}
const settle = () => new Promise(done => setTimeout(done, 5));

assert.equal(field().value, 'Dancing: at the crowd');
field().onFocus();
field().onBlur();
await settle();
assert.deepEqual(sent, [], 'an unedited field sends nothing');

field().onFocus();
self = { ...self, activity: 'Sitting' };
assert.equal(field().value, 'Dancing: at the crowd', 'the poll does not overwrite a field in use');
field().onBlur();
await settle();
assert.deepEqual(sent, [], 'an unedited field does not bring the old activity back');
assert.equal(field().value, 'Sitting');

field().onFocus();
field().onChange({ target: { value: 'Sitting: by the fire ' } });
field().onBlur();
await settle();
assert.deepEqual(sent, [['/play/self/activity', { activity: 'Sitting: by the fire' }]]);
console.log('PASS the own activity field sends only what was edited');
