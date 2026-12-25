#!/usr/bin/env node
/**
 * Smoke: in the Game-Admin nothing is deleted at the first click, and every question is the one ConfirmDialog.
 *
 * Usage:  node scripts/smoke_delete_asks.mjs      (no server; TypeScript from the workspace reads the sources)
 *
 * THE RULE. A DELETE is a call of apiDelete(…), of a function of an api.ts that returns one, or an apiPost(…) whose
 * address ends in /delete, /remove, /clear, /cleanup, /wipe, /discard or /purge. A function that contains a delete outside of ask({…}) (lib/useConfirm) is a
 * bare delete itself, and so on upwards. A bare delete may be called from onConfirm (of a ConfirmDialog) only; from
 * an onClick, or handed to another component under any other name, it is a finding. "Bare" is per file and by name.
 *
 * No armed button either: that was the second kind of question. Two signs of one: a label "Really …" / "Sure?", and a
 * state named armed…, confirm…, asking… or …Armed that is not the `open` of a ConfirmDialog in the same file.
 *
 * EXPECTED, DERIVED BY HAND
 *   snippets:  onClick={() => apiDelete(u)}                       -> 1 finding
 *              const del = …apiDelete…; onClick={del}             -> 1
 *              the same, onClick={() => ask({ run: del })}        -> 0
 *              the same, <ConfirmDialog onConfirm={del} />        -> 0
 *              del called by wrap, onClick={() => { void wrap() }} -> 1
 *              <Row onRemove={del} />                             -> 1
 *              [confirmWipe] shown as {confirmWipe ? … : …}       -> 1 state
 *              the same, <ConfirmDialog open={confirmWipe} />     -> 0
 *              the same, open={confirmWipe !== null}              -> 0
 *   this tree: none but the exceptions listed below, each with its reason; every exception is still one.
 *   the old code (pinned: d2ceaea6e): the files read in the review are among the findings (OLD below).
 */
import { execFileSync } from 'node:child_process';
import { mkdtempSync, readdirSync, readFileSync, rmSync } from 'node:fs';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import { join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = fileURLToPath(new URL('..', import.meta.url));
const ts = createRequire(join(ROOT, 'frontend/package.json'))('typescript');

let failed = 0;
function eq(label, got, want) {
  const g = JSON.stringify(got);
  if (g === JSON.stringify(want)) { console.log('  [ok] ' + label); return; }
  failed += 1;
  console.log('  [FAIL] ' + label + ': got ' + g + ', want ' + JSON.stringify(want));
}

const DELETE_URL = /(?:\/|[\x60'"])(?:delete|remove|clear|cleanup|wipe|discard|purge)[\x60'"]/;

/** The unasked deletes of one source: ["line what", …]. wrappers = names imported from an api.ts that delete. */
export function unasked(text, wrappers = new Set()) {
  const src = ts.createSourceFile('x.tsx', text, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  const bare = new Set(wrappers);
  const isDelete = (n) => ts.isCallExpression(n) && ts.isIdentifier(n.expression) && (n.expression.text === 'apiDelete'
    || (n.expression.text === 'apiPost' && n.arguments[0] && DELETE_URL.test(n.arguments[0].getText(src))));
  /** Inside ask({…}), or the run of an onConfirm. */
  const asked = (n) => {
    for (let p = n.parent; p; p = p.parent) {
      if (ts.isCallExpression(p) && ts.isIdentifier(p.expression) && p.expression.text === 'ask') return true;
      if (ts.isJsxAttribute(p) && p.name.getText(src) === 'onConfirm') return true;
    }
    return false;
  };
  /** The named function around a node; none = the component itself. */
  const owner = (n) => {
    for (let p = n.parent; p; p = p.parent) {
      if (ts.isJsxAttribute(p)) return '';
      if (ts.isVariableDeclaration(p) && ts.isIdentifier(p.name) && p.initializer
        && (ts.isArrowFunction(p.initializer) || ts.isCallExpression(p.initializer))) return p.name.text;
      if (ts.isFunctionDeclaration(p)) return /^[a-z]/.test(p.name?.text || 'X') && !/^use[A-Z]/.test(p.name.text) ? p.name.text : '';
    }
    return '';
  };
  const uses = [];     // every delete or mention of a name
  const walk = (n) => {
    if (isDelete(n)) uses.push({ n, name: '' });
    if (ts.isIdentifier(n) && !ts.isPropertyAccessExpression(n.parent) && !ts.isPropertyAssignment(n.parent)
      && !(ts.isVariableDeclaration(n.parent) && n.parent.name === n) && !ts.isBindingElement(n.parent)) uses.push({ n, name: n.text });
    ts.forEachChild(n, walk);
  };
  walk(src);
  /** A dependency list names a function without calling it. */
  const inDeps = (n) => ts.isArrayLiteralExpression(n.parent);
  const live = uses.filter((u) => !asked(u.n) && !inDeps(u.n));
  for (let grew = true; grew;) {
    grew = false;
    for (const u of live) {
      if (u.name && !bare.has(u.name)) continue;
      const o = owner(u.n);
      if (o && !bare.has(o)) { bare.add(o); grew = true; }
    }
  }
  const out = new Set();
  for (const u of live) {
    if (u.name && !bare.has(u.name)) continue;
    for (let p = u.n.parent; p; p = p.parent) {
      if (!ts.isJsxAttribute(p)) continue;
      out.add(src.getLineAndCharacterOfPosition(p.getStart(src)).line + 1 + ' ' + p.name.getText(src) + ' ' + (u.name || 'delete'));
      break;
    }
  }
  return [...out];
}

/** The question states of one source that no ConfirmDialog opens on. */
export function armedStates(text) {
  const src = ts.createSourceFile('x.tsx', text, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  const states = [];
  const opens = new Set();
  const names = (n) => { if (ts.isIdentifier(n)) opens.add(n.text); ts.forEachChild(n, names); };
  const walk = (n) => {
    if (ts.isVariableDeclaration(n) && ts.isArrayBindingPattern(n.name) && n.initializer && ts.isCallExpression(n.initializer)
      && n.initializer.expression.getText(src) === 'useState') {
      const name = n.name.elements[0]?.name?.getText(src) || '';
      if (/^(?:armed|confirm|asking)|Armed$/.test(name)) states.push(name);
    }
    if (ts.isJsxAttribute(n) && n.name.getText(src) === 'open' && n.parent.parent.tagName.getText(src) === 'ConfirmDialog') names(n);
    ts.forEachChild(n, walk);
  };
  walk(src);
  return states.filter((s) => !opens.has(s));
}

const tree = (dir) => readdirSync(dir, { recursive: true, withFileTypes: true })
  .filter((f) => f.isFile() && /\.tsx?$/.test(f.name)).map((f) => join(f.parentPath, f.name));
const states = (srcDir) => tree(srcDir).flatMap((f) => armedStates(readFileSync(f, 'utf8')).map((s) => relative(srcDir, f) + '#' + s));
function findings(srcDir) {
  const files = tree(srcDir);
  const out = {};
  const byDir = {};
  for (const f of files.filter((x) => x.endsWith('/api.ts'))) {
    const names = [...readFileSync(f, 'utf8').matchAll(/export function (\w+)[^{]*\{\s*return apiDelete/g)].map((m) => m[1]);
    byDir[join(f, '..')] = names;
  }
  for (const f of files) {
    const text = readFileSync(f, 'utf8');
    const names = Object.entries(byDir).filter(([d]) => f.startsWith(d + '/') && !f.endsWith('/api.ts'))
      .flatMap(([, n]) => n).filter((n) => text.includes(n));
    const got = unasked(text, new Set(names));
    if (got.length) out[relative(srcDir, f)] = got;
  }
  return out;
}

console.log('snippets');
const SNIPPETS = [
  ['a click deletes', 'function A() { return <b onClick={() => apiDelete(u)} /> }', 1],
  ['a named delete on the click', 'function A() { const del = async () => { await apiDelete(u) }; return <b onClick={del} /> }', 1],
  ['the click asks', 'function A() { const del = async () => { await apiDelete(u) }; return <b onClick={() => ask({ run: del })} /> }', 0],
  ['the dialog deletes', 'function A() { const del = async () => { await apiDelete(u) }; return <ConfirmDialog onConfirm={del} /> }', 0],
  ['through a second function', 'function A() { const del = async () => { await apiDelete(u) }; const wrap = () => del(); return <b onClick={() => { void wrap() }} /> }', 1],
  ['handed on', 'function A() { const del = async () => { await apiDelete(u) }; return <Row onRemove={del} /> }', 1],
];
for (const [label, text, n] of SNIPPETS) eq(label, unasked(text).length, n);
const STATE = 'function A() { const [confirmWipe, setConfirmWipe] = useState(false); return ';
eq('a state that changes the button', armedStates(STATE + '<b>{confirmWipe ? <i /> : <u />}</b> }'), ['confirmWipe']);
eq('a state that opens the dialog', armedStates(STATE + '<ConfirmDialog open={confirmWipe} /> }'), []);
eq('a state compared in open', armedStates(STATE + '<ConfirmDialog open={confirmWipe !== null} /> }'), []);

const now = findings(join(ROOT, 'frontend/src'));
const tmp = mkdtempSync(join(tmpdir(), 'delete-asks-'));
let old;
let oldStates;
try {
  execFileSync('sh', ['-c', 'git archive d2ceaea6e frontend/src | tar -x -C "$1"', 'sh', tmp], { cwd: ROOT });
  old = findings(join(tmp, 'frontend/src'));
  oldStates = states(join(tmp, 'frontend/src'));
} finally { rmSync(tmp, { recursive: true, force: true }); }
if (process.argv.includes('--list')) { console.log(JSON.stringify({ now, states: states(join(ROOT, 'frontend/src')), old: Object.keys(old), oldStates }, null, 1)); process.exit(0); }

/** file#name of a bare delete that is called or handed on without ask(…), each with its reason. */
const EXEMPT = {
  'tabs/characters/FieldBaseBody.tsx#delete': 'FullBodyReferenceTile asks (ClearConfirm) before onClear',
  'tabs/characters/FieldHairstyles.tsx#remove': 'the button of a dialog that lists what goes',
  'tabs/characters/FieldHairstyles.tsx#run': 'the button of a dialog that lists what goes',
  'tabs/characters/FieldHairstyles.tsx#save': 'another function of the same name saves',
  'tabs/characters/StoredDeleteDialog.tsx#remove': 'the button of the dialog that lists every file',
  'tabs/intents/CleanupDialog.tsx#apply': 'the button of a dialog that lists every plan',
  'tabs/poses/ClipLibrary.tsx#run': 'renames and moves; its delete goes through ask',
  'tabs/poses/ClipLibrary.tsx#work': 'the alignment, which calls another run',
  'tabs/poses/ClipLibrary.tsx#runAlignFinales': 'the alignment, which calls another run',
  'tabs/poses/ClipLibrary.tsx#runAlignAll': 'the alignment, which calls another run',
  'tabs/poses/ClipLibrary.tsx#remeasureAll': 'the alignment, which calls another run',
  'tabs/poses/ClipLibrary.tsx#applyAlignAll': 'the alignment, which calls another run',
  'tabs/props/PropModelPanel.tsx#remove': 'ModelGallery asks before onDelete',
  'tabs/props/PropsTab.tsx#remove': 'PropDetail and PropAssets ask before onDelete',
  'tabs/rules/RulesTab.tsx#move': 'the rule is stored in the other layer first',
  'tabs/setup/SchemaNode.tsx#run': 'the schema brings its own question',
  'tabs/setup/UseCaseStyles.tsx#delete': 'a cache of composed prompts',
  'tabs/states/ValuesPane.tsx#write': 'the Save of the same function; its reset goes through ask',
  'tabs/terrain/TerrainTab.tsx#resetType': 'TerrainDetail asks before onReset',
  'tabs/variant/VariantTab.tsx#deleteParked': 'ParkedList asks before onDelete',
  'tabs/variant/VariantTab.tsx#step': 'CharacterList asks before a step that takes a character away',
  'tabs/world/BuildingModelPanel.tsx#deleteModel': 'ModelGallery asks before onDelete',
  'tabs/world/HullStyleEditor.tsx#save': 'the Save of the same function; its reset goes through ask',
};
const keys = (all) => new Set(Object.entries(all).flatMap(([f, list]) => list.map((l) => f + '#' + l.split(' ')[2])));

console.log('this tree');
eq('unasked deletes', [...keys(now)].filter((k) => !(k in EXEMPT)), []);
eq('exceptions that are none any more', Object.keys(EXEMPT).filter((k) => !keys(now).has(k)), []);
/** A question state without a ConfirmDialog in its file, each with its reason. */
const LOCAL = 'throws away or converts a local draft';
const STATES = {
  'tabs/characters/CharactersTab.tsx#discardArmed': LOCAL,
  'tabs/characters/FigureStored.tsx#confirm': 'opens StoredDeleteDialog, which lists every file',
  'tabs/characters/TemplateCutTextureBox.tsx#confirm': 'puts a rejected answer on the figure, deletes nothing',
  'tabs/characters/TemplateCutTextureBox.tsx#confirmBack': 'starts a job and names its cost, deletes nothing',
  'tabs/map/MapTab.tsx#armedProp': 'the prop the next click on the map sets down',
  'tabs/map/MapTab.tsx#discardArmed': LOCAL,
  'tabs/map/TerrainTools.tsx#convArmed': LOCAL,
  'tabs/props/usePropWorkspace.ts#discardArmed': LOCAL,
  'tabs/variant/OwnMedia.tsx#asking': 'the row whose request is under way, no question',
  'tabs/world/FurnishDialog.tsx#confirmClear': LOCAL,
  'tabs/world/PlanPropStrip.tsx#confirmRemove': LOCAL,
  'tabs/world/RoomLayoutEditor.tsx#armedProp': 'the prop the next click on the plan sets down',
  'tabs/world/RoomLayoutEditor.tsx#armedVariant': 'the variant of that prop',
  'tabs/world-dev/FreeModePanel.tsx#confirmDiscard': 'opens a dialog that lists what is undone',
  'tabs/world-dev/FreeModePanel.tsx#confirmEmptyAccept': 'opens a dialog of its own, deletes nothing',
};
const nowStates = states(join(ROOT, 'frontend/src'));
eq('question states without a dialog', nowStates.filter((s) => !(s in STATES)), []);
eq('state exceptions that are none any more', Object.keys(STATES).filter((s) => !nowStates.includes(s)), []);
/** What the reasons above lean on. */
const text = (f) => readFileSync(join(ROOT, 'frontend/src', f), 'utf8');
for (const f of ['components/ModelGallery.tsx', 'tabs/props/PropDetail.tsx', 'tabs/terrain/TerrainDetail.tsx']) {
  eq(f + ' asks', /\bask\(\{/.test(text(f)), true);
}
eq('ParkedList asks', text('tabs/variant/ParkedList.tsx').includes('<ConfirmDialog'), true);

/** A click that changes its own button into a question; the rest throw away or convert a local draft. */
const DRAFTS = ['tabs/characters/CharactersTab.tsx', 'tabs/map/MapTab.tsx', 'tabs/props/PropDetail.tsx', 'tabs/map/TerrainTools.tsx'];
const armed = tree(join(ROOT, 'frontend/src'))
  .filter((f) => /\bt\([^)]*["'](?:Really (?:delete|remove|reset|discard|convert)|Sure\?|Click again to delete)/.test(readFileSync(f, 'utf8')))
  .map((f) => relative(join(ROOT, 'frontend/src'), f)).sort();
eq('armed buttons', armed, [...DRAFTS].sort());

console.log('the old code');
const OLD = ['tabs/characters/CharacterListPanel.tsx', 'tabs/characters/ExpressionsTab.tsx', 'tabs/characters/FieldModel3D.tsx',
  'tabs/characters/GalleryTab.tsx', 'tabs/characters/LinkedCharacterPanel.tsx', 'tabs/characters/WardrobeTab.tsx',
  'tabs/events/EventsTab.tsx', 'tabs/items/ItemsTab.tsx', 'tabs/map/SurfaceTexturesTab.tsx', 'tabs/poses/ClipInbox.tsx',
  'tabs/props/PropAreasPanel.tsx', 'tabs/props/PropVariantStrip.tsx', 'tabs/world/LocationGallery.tsx'];
eq('files that deleted unasked and are clean now', OLD.filter((f) => !(f in old) || f in now), []);

/** The wipe and the two "Discard all" were missed by the first round. */
const OLD_LATE = ['tabs/characters/CharactersTab.tsx#confirmWipe', 'tabs/poses/PoseAnimationChoice.tsx#confirmDiscard',
  'tabs/poses/PoseTransitionChoice.tsx#confirmDiscard'];
eq('states that asked inline and are gone now', OLD_LATE.filter((s) => !oldStates.includes(s) || nowStates.includes(s)), []);
eq('their deletes were unasked', OLD_LATE.map((s) => s.split('#')[0]).filter((f) => !(f in old) || f in now), []);

if (failed) { console.log('\nFAILED (' + failed + ')'); process.exit(1); }
console.log('\nOK');
