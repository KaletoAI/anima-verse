#!/usr/bin/env node
/**
 * Smoke: in the Game-Admin no field writes when it changes or when it is left; a field is a draft until Save.
 *
 * Usage:  node scripts/smoke_admin_saving.mjs      (no server; TypeScript from the workspace reads the sources)
 *
 * THE RULE. A WRITE is a call of apiPost / apiPut / apiPatch / apiDelete / apiUpload, of fetch with a method, or of a
 * function of an api.ts that does one. A function that contains a write writes itself, and so on upwards (per file, by
 * name; a function an effect calls is no handler). Such a function bound to onChange or onBlur in frontend/src/tabs is
 * a finding, and so is one handed to a component under a prop that this component binds to ITS onChange or onBlur
 * (followed through any number of components). An <input type="file"> is left out: choosing the file IS the upload.
 *
 * WHAT IT DOES NOT SEE: a write in an effect that watches a state; a write behind a function imported from a file that is
 * no api.ts, or returned by a hook of another file; a component that takes its props as one object (props.x) or passes
 * them on by spreading; other events than onChange and onBlur (a checkbox with onClick, onKeyDown); components of the same
 * name in two files are one to it; the server's pages (static/admin) and packages/player-ui.
 *
 * What may write at once is in ALLOWED, one line with its reason each: a switch for something that is running, or a
 * request that stores nothing. Section 6 of the review's list of the saving rule is the source.
 *
 * EXPECTED, DERIVED BY HAND
 *   snippets:  <input onBlur={() => apiPut(u, b)} />                                     -> 1 finding
 *              const save = …apiPut…; <input onChange={save} />                          -> 1
 *              the same, save called by wrap; <Slider onChange={(v) => { void wrap(v) }} /> -> 1
 *              the same, <button onClick={save} />                                       -> 0
 *              <input onChange={(e) => setDraft(e.target.value)} />                      -> 0
 *              <input type="file" onChange={save} />                                     -> 0
 *              function Row({ onSet }) { <input onChange={onSet} /> }  <Row onSet={save} /> -> 1
 *              the same, Row binds onSet to a button's onClick                           -> 0
 *              the same with a prop that is not named on…: <Home saveHome={save} />      -> 1
 *   this tree: none but ALLOWED, and every line of ALLOWED is still one.
 *   the old code (pinned: d2ceaea6e): the immediate writes the review read are among the findings (OLD below).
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

const WRITE = new Set(['apiPost', 'apiPut', 'apiPatch', 'apiDelete', 'apiUpload']);
const FIELD = new Set(['onChange', 'onBlur']);

const parse = (text) => ts.createSourceFile('x.tsx', text, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
const walk = (node, visit) => { visit(node); ts.forEachChild(node, (child) => walk(child, visit)); };

/** The named functions of a source: name -> body node (declarations, arrows, and arrows inside a hook call). */
function functionsOf(root, src) {
  const out = new Map();
  walk(root, (n) => {
    if (ts.isFunctionDeclaration(n) && n.name && n.body) out.set(n.name.text, n);
    if (ts.isVariableDeclaration(n) && ts.isIdentifier(n.name) && n.initializer) {
      let init = n.initializer;
      if (ts.isCallExpression(init) && /^(React\.)?(useCallback|memo|forwardRef)$/.test(init.expression.getText(src))) init = init.arguments[0];
      if (init && (ts.isArrowFunction(init) || ts.isFunctionExpression(init))) out.set(n.name.text, init);
    }
  });
  return out;
}

const isWrite = (n, src) => ts.isCallExpression(n) && ts.isIdentifier(n.expression)
  && (WRITE.has(n.expression.text) || (n.expression.text === 'fetch' && /method:/.test(n.arguments[1]?.getText(src) ?? '')));

/** Does the node reach a write: one of its own, or a name that writes. The component functions are no steps on the way. */
function reaches(node, src, writing, own = true) {
  let hit = false;
  walk(node, (n) => {
    if (hit) return;
    if (own && isWrite(n, src)) hit = true;
    else if (ts.isIdentifier(n) && writing.has(n.text) && !(ts.isPropertyAccessExpression(n.parent) && n.parent.name === n)
      && !(ts.isPropertyAssignment(n.parent) && n.parent.name === n) && !ts.isJsxAttribute(n.parent)) hit = true;
  });
  return hit;
}

/** The names of a source that write, with the imported ones to start from. */
function writersOf(src, imported) {
  const functions = functionsOf(src, src);
  const writing = new Set(imported);
  for (let grown = true; grown;) {
    grown = false;
    for (const [name, body] of functions) {
      if (writing.has(name) || /^[A-Z]/.test(name)) continue;
      if (reaches(body, src, writing)) { writing.add(name); grown = true; }
    }
  }
  return writing;
}

const tagOf = (attribute, src) => attribute.parent.parent.tagName.getText(src);
const isFile = (attribute, src) => attribute.parent.properties.some((p) => ts.isJsxAttribute(p)
  && p.name.getText(src) === 'type' && /file/.test(p.initializer?.getText(src) ?? ''));

/** The findings of a set of sources ({path: text}): "path · <Tag attribute> code". */
export function immediateWrites(sources) {
  const parsed = Object.entries(sources).map(([path, text]) => ({ path, src: parse(text) }));
  const apiWriters = new Set();
  for (const { path, src } of parsed) {
    if (/(^|\/)\w*[aA]pi\.ts$/.test(path)) for (const name of writersOf(src, [])) if (!WRITE.has(name)) apiWriters.add(name);
  }
  for (const file of parsed) {
    const imported = [];
    walk(file.src, (n) => { if (ts.isImportSpecifier(n) && apiWriters.has(n.name.text)) imported.push(n.name.text); });
    file.writing = writersOf(file.src, imported);
    file.attributes = [];
    walk(file.src, (n) => {
      if (ts.isJsxAttribute(n) && n.initializer && ts.isJsxExpression(n.initializer) && n.initializer.expression) file.attributes.push(n);
    });
  }
  // The props a component hands to a field's onChange / onBlur: "Component.prop", to a fixpoint.
  const fieldProps = new Set();
  const isField = (attribute, src) => FIELD.has(attribute.name.getText(src)) || fieldProps.has(tagOf(attribute, src) + '.' + attribute.name.getText(src));
  for (let grown = true; grown;) {
    grown = false;
    for (const { src, attributes } of parsed) {
      for (const attribute of attributes) {
        if (!isField(attribute, src) || isFile(attribute, src)) continue;
        for (let p = attribute.parent; p; p = p.parent) {
          const isFunction = ts.isFunctionDeclaration(p) || ts.isArrowFunction(p) || ts.isFunctionExpression(p);
          if (!isFunction || !p.parameters[0] || !ts.isObjectBindingPattern(p.parameters[0].name)) continue;
          let owner = p.name?.text;
          for (let q = p.parent; !owner && q && (ts.isCallExpression(q) || ts.isVariableDeclaration(q)); q = q.parent) {
            if (ts.isVariableDeclaration(q)) owner = q.name.getText(src);
          }
          if (!owner || !/^[A-Z]/.test(owner)) continue;
          for (const element of p.parameters[0].name.elements) {
            const local = element.name.getText(src);
            const key = owner + '.' + (element.propertyName?.getText(src) ?? local);
            // A prop called by a function of this component counts as well as one bound directly.
            if (!fieldProps.has(key) && reaches(attribute.initializer, src, callersOf(p, src, local), false)) { fieldProps.add(key); grown = true; }
          }
        }
      }
    }
  }
  const out = [];
  for (const { path, src, attributes, writing } of parsed) {
    for (const attribute of attributes) {
      if (!isField(attribute, src) || isFile(attribute, src) || !reaches(attribute.initializer, src, writing)) continue;
      out.push(path + ' · <' + tagOf(attribute, src) + ' ' + attribute.name.getText(src) + '> '
        + attribute.initializer.expression.getText(src).replace(/\s+/g, ' ').slice(0, 70));
    }
  }
  return out;
}

/** The local name and the inner functions that call it. */
function callersOf(component, src, local) {
  const names = new Set([local]);
  const inner = functionsOf(component, src);
  for (let grown = true; grown;) {
    grown = false;
    for (const [name, body] of inner) if (!names.has(name) && !/^[A-Z]/.test(name) && reachesName(body, names)) { names.add(name); grown = true; }
  }
  return names;
}
function reachesName(node, names) {
  let hit = false;
  walk(node, (n) => { if (!hit && ts.isCallExpression(n) && ts.isIdentifier(n.expression) && names.has(n.expression.text)) hit = true; });
  return hit;
}

const read = (root) => {
  const out = {};
  const scan = (dir) => { for (const e of readdirSync(dir, { withFileTypes: true })) {
    const path = join(dir, e.name);
    if (e.isDirectory()) scan(path);
    else if (/\.tsx?$/.test(e.name)) out[relative(join(root, 'frontend/src'), path)] = readFileSync(path, 'utf8');
  } };
  scan(join(root, 'frontend/src'));
  return out;
};
const inTabs = (findings) => findings.filter((f) => f.startsWith('tabs/'));

/** What acts at once, by "path · <Tag attribute> code" up to the length named here. The number: how many places say so. */
const ALLOWED = [
  ['tabs/characters/FieldFigure.tsx · <FigureHeader onAutoBuild> ', 1, 'the automatic Build of a character, a running switch (B7)'],
  ['tabs/characters/FieldFigure.tsx · <FigureHeader onPause> ', 1, 'pauses the Build that is running, for the Repair settings (B7)'],
  ['tabs/characters/FieldModelRefs.tsx · <input onChange> (e) => setAuto(', 2, 'the automatic making of the reference pictures (B7)'],
  ['tabs/characters/FieldModelRefs.tsx · <input onChange> (e) => setView(', 3, 'which views that automatic makes (B7)'],
  ['tabs/characters/SkillsTab.tsx · <input onChange> (e) => onToggle(', 2, 'skill on or off acts on the play and checks what depends on it (B8)'],
  ['tabs/characters/WardrobeTab.tsx · <input onChange> () => { void toggle() }', 1, 'the outfit lock holds what is worn in the world now (B9)'],
  ['tabs/props/PropAreasPanel.tsx · <select onChange> (e) => setKind(', 1, 'the kind of an area is written into the mesh, as a new model file (B10)'],
  ['tabs/characters/TemplateSelector.tsx · <select onChange> ', 1, 'another template changes the form itself, so it asks first (B16)'],
  ['tabs/improvements/QueueView.tsx · <input onChange> (e) => { void switchEngine(', 1, 'the engine runs or stands (B6)'],
  ['tabs/variant/VariantTab.tsx · <input onChange> (e) => void setAutomatic(', 1, 'the automatic sync runs or stands (B6)'],
  ['tabs/world-dev/FreeModePanel.tsx · <input onChange> (e) => { void switchMedia(', 1, 'the media of the open run, on or off (B6)'],
];

const COUNT = {
  'a write at blur': ['<input onBlur={() => apiPut(u, b)} />', 1],
  'a handler that writes': ['<input onChange={save} />', 1],
  'a writer behind a function': ['<Slider onChange={(v) => { void wrap(v) }} />', 1],
  'a button': ['<button onClick={save} />', 0],
  'a draft': ['<input onChange={(e) => setDraft(e.target.value)} />', 0],
  'a chosen file': ['<input type="file" onChange={save} />', 0],
  'through a component': ['<Row onSet={save} />', 1],
  'through a function of a component': ['<Wrapped onSet={save} />', 1],
  'a component with a button': ['<Bar onSet={save} />', 0],
  'a prop of another name': ['<Home saveHome={save} />', 1],};
for (const [label, [jsx, want]] of Object.entries(COUNT)) {
  const text = 'function Row({ onSet }) { return <input onChange={onSet} /> }\n'
    + 'function Wrapped({ onSet }) { const go = (v) => { onSet(v) }; return <input onBlur={() => go(1)} /> }\n'
    + 'function Bar({ onSet }) { return <button onClick={onSet} /> }\n'
    + 'function Home({ saveHome }) { return <select onChange={(e) => saveHome({ home: e.target.value })} /> }\n'
    + 'function Tab() { const save = useCallback(async () => { await apiPut(u, b) }, []); const wrap = (v) => save(v); return ' + jsx + ' }';
  eq(label, immediateWrites({ 'tabs/a.tsx': text }).length, want);
}
eq('a writer of an api.ts', immediateWrites({ 'tabs/xApi.ts': 'export const put = (b) => apiPut("/x", b)',
  'tabs/a.tsx': 'import { put } from "./xApi"; const A = () => <input onBlur={() => { void put(1) }} />' }).length, 1);

eq('a component that writes itself: its field alone, not every prop handed to it', immediateWrites({ 'tabs/a.tsx':
  'function Own({ id, label }) { return <input title={label} onChange={() => apiPut(id, b)} /> }\n'
  + 'function Tab() { const save = () => apiPut(u, b); return <Own id={1} label={save} /> }' }).length, 1);

const here = inTabs(immediateWrites(read(ROOT)));
const allowedBy = (finding) => ALLOWED.find(([start]) => finding.startsWith(start));
eq('fields that write at once and are not on the list', here.filter((f) => !allowedBy(f)), []);
eq('the lines of the list, each as often as it says', ALLOWED.map(([start]) => here.filter((f) => f.startsWith(start)).length),
  ALLOWED.map(([, count]) => count));

// The code before the review's fixes: what its list A names by file, each written by a field.
const OLD = ['characters/CharactersTab', 'characters/GalleryAccess', 'characters/RelationshipAddresses', 'characters/SkillsTab', 'characters/FaceSettings',
  'characters/FitSettings', 'characters/FieldHairstyles', 'map/MapTab', 'map/SurfaceTexturesTab', 'poses/ClipLibrary',
  'improvements/QueueView', 'world/BuildingModelPanel', 'world/RoomModelAdjust', 'world/RoomItems'];
const tmp = mkdtempSync(join(tmpdir(), 'smoke_admin_saving_'));
try {
  execFileSync('sh', ['-c', 'git archive d2ceaea6e frontend/src | tar x -C "$0"', tmp], { cwd: ROOT });
  const old = inTabs(immediateWrites(read(tmp))).filter((f) => !allowedBy(f));
  eq('the old code: files that are not found', OLD.filter((name) => !old.some((f) => f.startsWith('tabs/' + name + '.tsx'))), []);
  eq('the old code: home and room of the character sheet', old.filter((f) => f.includes('<ActivityHomeTab saveHome>')).length, 1);
  console.log('  the old code has ' + old.length + ' fields that write at once');
} finally {
  rmSync(tmp, { recursive: true, force: true });
}

console.log(failed ? '\nFAILED: ' + failed : '\nOK');
process.exit(failed ? 1 : 0);
