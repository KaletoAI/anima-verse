#!/usr/bin/env node
/**
 * Smoke: what the server refuses is shown, and three buttons do what they say.
 *
 * Usage:  node scripts/smoke_admin_refusals.mjs      (no server)
 *
 * [M] static/admin/models.js in a vm, the server answers what the case says. EXPECTED, DERIVED BY HAND:
 *     a toggle showing Yes, clicked -> No, nothing sent, unsaved; Save refused with 400 {detail: "pattern too short"} -> still
 *       No and unsaved, the row's bar reads "Error: pattern too short"; Save accepted -> No, clean, "Saved", 2 requests in all
 *     Add, refused with 422 [{msg: "field required"}] -> message, the typed pattern stays, no reload; accepted -> field
 *       empty, 1 reload
 *     Delete without an answer (fetch throws "offline") -> "… was not deleted: offline", no reload; accepted -> 1 reload
 *     a 500 without JSON -> "HTTP 500"
 * [S] sources: the moon of a gallery image opens the image dialog on the occasion "timevariant"; the Items tab reads
 *     again on the "generation" push instead of after 1.5 s, only while a render of its own is open, and its picture's
 *     address holds no clock; the click on "Reset to default" of the collision values neither saves nor sends.
 * The old code (pinned: d2ceaea6e) fails: the click sends at once and the toggle stays at No when refused, no line is shown, the pattern is gone; [S] all false.
 */
import { execFileSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import vm from 'node:vm';

const ROOT = fileURLToPath(new URL('..', import.meta.url));
let failed = 0;
function eq(label, got, want) {
  const g = JSON.stringify(got);
  if (g === JSON.stringify(want)) { console.log('  [ok] ' + label); return; }
  failed += 1;
  console.log('  [FAIL] ' + label + ': got ' + g + ', want ' + JSON.stringify(want));
}
const old = (path) => execFileSync('git', ['show', 'd2ceaea6e:' + path], { cwd: ROOT }).toString();

async function modelsPage(source) {
  const byId = {};
  const attrs = { 'data-model': 'm1', 'data-field': 'vision', 'data-value': 'true' };
  const place = { appendChild(bar) { bar.parentElement = place; } };
  const row = { classList: { contains: () => false }, querySelector: () => place };
  const toggle = { className: 'cap-toggle cap-yes', textContent: 'Yes', value: '', closest: () => row,
    set outerHTML(html) { this.textContent = />(Yes|No|\?)</.exec(html)[1]; },
    classList: { contains: (c) => toggle.className.split(' ').includes(c) },
    getAttribute: (n) => attrs[n] ?? null, setAttribute: (n, v) => { attrs[n] = v; }, removeAttribute: (n) => { delete attrs[n]; } };
  byId.newPattern = { value: '' };
  let answer;
  let reloads = 0;
  let requests = 0;
  const node = () => ({ children: [], style: {}, setAttribute() {}, addEventListener() {}, appendChild(c) { this.children.push(c); } });
  const ctx = vm.createContext({ console, setInterval() {}, setTimeout() {}, CSS: { escape: (s) => s },
    window: { addEventListener() {}, removeEventListener() {} },
    fetch: async () => { requests += 1; if (answer instanceof Error) throw answer; return answer; },
    document: { addEventListener() {}, getElementById: (id) => byId[id] ?? null, querySelectorAll: () => [toggle],
      createElement: node, querySelector: () => ({ after: (el) => { byId[el.id] = el; } }) } });
  vm.runInContext(readFileSync(join(ROOT, 'static/admin/admin-core.js'), 'utf8'), ctx);
  vm.runInContext(source.replace(/\nloadData\(\);\s*suitInit\(\);\s*$/, ''), ctx);
  ctx.loadData = () => { reloads += 1; };
  vm.runInContext("allModels = [{ name: 'm1', provider: 'P', capabilities: { vision: true } }]", ctx);
  const draft = () => vm.runInContext("typeof capDrafts === 'undefined' ? null : capDrafts.get('m1')", ctx);
  const shown = () => [toggle.textContent, draft()?.dirty, draft()?.bar.children[3].textContent, requests];
  const said = (status, detail) => ({ ok: status < 300, status,
    json: async () => { if (detail === undefined) throw new Error('no JSON'); return { detail }; } });
  const line = () => (byId.capError && !byId.capError.hidden ? byId.capError.textContent : '');
  const out = [];
  const settle = () => new Promise((r) => setImmediate(r));
  const run = async (a, fn) => { answer = a; try { await fn(); } catch { /* the old code lets it escape */ } await settle(); };
  await run(said(400, 'pattern too short'), () => ctx.toggleCap(toggle));
  out.push(shown());
  await run(said(400, 'pattern too short'), () => draft().save());
  out.push(shown());
  await run(said(200, ''), () => draft().save());
  out.push(shown());
  byId.newPattern.value = 'gem';
  await run(said(422, [{ msg: 'field required' }]), () => ctx.addPattern());
  out.push([byId.newPattern.value, reloads, line()]);
  await run(said(200, ''), () => ctx.addPattern());
  out.push([byId.newPattern.value, reloads, line()]);
  await run(new Error('offline'), () => ctx.deletePattern('gem'));
  out.push([reloads, line()]);
  await run(said(500), () => ctx.deletePattern('gem'));
  out.push([reloads, line()]);
  await run(said(200, ''), () => ctx.deletePattern('gem'));
  out.push([reloads, line()]);
  return out;
}
const WANT = [
  ['No', true, '', 0], ['No', true, 'Error: pattern too short', 1], ['No', false, 'Saved', 2],
  ['gem', 0, 'gem was not added: field required'], ['', 1, ''],
  [1, 'gem was not deleted: offline'], [1, 'gem was not deleted: HTTP 500'], [2, ''],
];
const LABELS = ['toggle clicked', 'save refused', 'save stored', 'add refused', 'added', 'delete without an answer', 'delete refused', 'deleted'];
console.log('[M] models.js');
const page = 'static/admin/models.js';
const got = await modelsPage(readFileSync(join(ROOT, page), 'utf8'));
WANT.forEach((want, i) => eq(LABELS[i], got[i], want));
const before = await modelsPage(old(page));
const same = (i) => JSON.stringify(before[i]) === JSON.stringify(WANT[i]);
eq('old code: a click waits for Save', same(0), false);
eq('old code: refusals shown', [1, 3, 5, 6].filter(same), []);

console.log('[S] sources');
const T = 'frontend/src/tabs/';
/** The onClick of the button "Reset to default" ('' without one). */
const resetClick = (s) => {
  const button = s.slice(0, Math.max(0, s.indexOf("{t('Reset to default')}</button>"))).split('<button').pop();
  return (button.match(/onClick=\{([\s\S]*)\}\s*>\s*$/) || ['', ''])[1];
};
const CHECKS = [
  ['the moon opens the image dialog', T + 'world/LocationGallery.tsx',
    (s) => /onGenerateNight=\{setNightTarget\}/.test(s) && /occasion="timevariant"/.test(s) && /variant_of: nightTarget/.test(s)],
  ['the item image comes by the push', T + 'items/ItemsTab.tsx',
    (s) => /onTopics\(\['generation'\], onPush\)/.test(s) && /trackResult\(id\)/.test(s) && !/setTimeout\(reload/.test(s)
      && /if \(!renders\.current\.size\) return/.test(s) && !/Date\.now\(/.test(s)],
  ...['CollisionChannels', 'CollisionScales'].map((n) => ['Reset to default of ' + n + ' fills the fields', T + 'characters/' + n + '.tsx',
    (s) => { const click = resetClick(s); return !!click && !/save|api(?:Post|Put|Delete)/i.test(click); }]),
  ['a channel declared while the draft is open has a value', T + 'characters/CollisionChannels.tsx',
    (s) => s.includes('sameOverride(drafts[d.id] ?? stored[d.id], defaults[d.id])')],
];
for (const [label, path, holds] of CHECKS) {
  eq(label, holds(readFileSync(join(ROOT, path), 'utf8')), true);
  eq(label + ' (old code: no)', holds(old(path)), false);
}
if (failed) { console.log('\nFAILED (' + failed + ')'); process.exit(1); }
console.log('\nOK');
