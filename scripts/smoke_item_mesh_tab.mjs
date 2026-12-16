#!/usr/bin/env node
/**
 * Source-level smoke check for Game-Admin -> Items -> Mesh tab
 * (plan docs/superpowers/plans/2026-11-27-items-in-world.md, Task 4).
 *
 * Usage:  node scripts/smoke_item_mesh_tab.mjs
 *
 * Plain Node, reads source files as text, no server or world DB.
 *
 * Expected checks (derived by hand from Task 4 + item face count brief):
 * [1] frontend/src/tabs/items/ItemMeshTab.tsx exists and calls /mesh/generate,
 *     /mesh/reduce, /mesh/copy, /mesh/status and /model/meta.
 * [2] No window.confirm, window.alert, window.prompt and no bare confirm(/alert(.
 * [3] Every user-visible string literal in JSX text goes through t( and all
 *     required new strings appear inside t('...').
 * [4] frontend/src/tabs/items/ItemsTab.tsx imports ItemMeshTab.
 * [5] ItemMeshTab has the "Face count" numeric input defaulting to 20000,
 *     sends face_num on /mesh/generate, and has the "Reduce mesh" button posting /mesh/reduce.
 * [6] ItemMeshTab has the "Texture size (px)" numeric input defaulting to 1024
 *     (min 256, max 4096, step 256, width 110), sends texture_px in both
 *     /mesh/generate and /mesh/reduce payloads, shows "{w}×{h} px" in status when
 *     texture_size is known, and enables "Reduce mesh" (with tooltip
 *     "Reduce to {n} faces and a {px} px texture") when tris > faceNum * 1.05
 *     or the longer texture edge > texturePx.
 */
import { existsSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = fileURLToPath(new URL('..', import.meta.url));
const MESH_TAB_PATH = join(ROOT, 'frontend/src/tabs/items/ItemMeshTab.tsx');
const ITEMS_TAB_PATH = join(ROOT, 'frontend/src/tabs/items/ItemsTab.tsx');

const failures = [];
function check(label, ok, detail = '') {
  if (ok) {
    console.log(`OK    ${label}`);
  } else {
    const msg = detail ? `${label} (${detail})` : label;
    console.log(`FAIL  ${msg}`);
    failures.push(msg);
  }
}

function stripCommentsAndStrings(src) {
  return src
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/\/\/[^\n]*/g, '')
    .replace(/'(?:[^'\\\n]|\\.)*'/g, "''")
    .replace(/"(?:[^"\\\n]|\\.)*"/g, '""')
    .replace(/`(?:[^`\\]|\\.)*`/g, '``');
}

// [1] File existence & API routes
const meshExists = existsSync(MESH_TAB_PATH);
check('[1] ItemMeshTab.tsx exists', meshExists);
if (!meshExists) {
  process.exit(1);
}

const meshSrc = readFileSync(MESH_TAB_PATH, 'utf8');
for (const route of ['/mesh/generate', '/mesh/reduce', '/mesh/copy', '/mesh/status', '/model/meta']) {
  check(`[1] ItemMeshTab.tsx mentions ${route}`, meshSrc.includes(route));
}

// [2] No native dialogs
const codeOnly = stripCommentsAndStrings(meshSrc);
check(
  '[2] no window.confirm / window.alert / window.prompt',
  !/\bwindow\.(?:confirm|alert|prompt)\s*\(/.test(codeOnly),
);
check(
  '[2] no bare confirm( / alert( / prompt(',
  !/(?<![\w.$])(?:confirm|alert|prompt)\s*\(/.test(codeOnly),
);

// [3] Required UI strings wrapped in t('...') and no bare JSX text literals
const requiredStrings = [
  'Placeable in the world',
  'Size — longest edge (m)',
  'Default 0.25 m. A key is about 0.08 m, a book 0.25 m, a chair 0.9 m, a person 1.70 m.',
  'Face count',
  'Texture size (px)',
  '{n} faces',
  '{w}×{h} px',
  'Generate mesh',
  'Regenerate mesh',
  'Reduce mesh',
  'Reduce to {n} faces and a {px} px texture',
  'Reduction queued',
  'Already at or below {n} faces',
  'Generate the item image first',
  'Use mesh of another item',
  'Delete mesh',
  'Delete mesh?',
  'Confirm',
  'Cancel',
];
for (const str of requiredStrings) {
  const escaped = str.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const re = new RegExp(`\\bt\\(\\s*['"]${escaped}['"]\\s*\\)`);
  check(`[3] t('${str}') present`, re.test(meshSrc));
}

// Check that no JSX tag directly wraps bare alphabetic text outside { ... }
function stripJsxExpressions(jsx) {
  let out = '';
  let depth = 0;
  let quote = null;
  for (let i = 0; i < jsx.length; i += 1) {
    const ch = jsx[i];
    if (quote) {
      if (ch === '\\') { i += 1; continue; }
      if (ch === quote) quote = null;
      continue;
    }
    if (depth > 0) {
      if (ch === "'" || ch === '"' || ch === '`') { quote = ch; continue; }
      if (ch === '{') depth += 1;
      else if (ch === '}') {
        depth -= 1;
        if (depth === 0) out += '{}';
      }
      continue;
    }
    if (ch === '{') {
      depth = 1;
      continue;
    }
    out += ch;
  }
  return out;
}

const returnIdx = meshSrc.indexOf('\n  return (');
const jsxOnly = returnIdx >= 0 ? stripJsxExpressions(meshSrc.slice(returnIdx)) : '';
const jsxBareText = [];
const jsxTextRe = />([^<>{}]+)</g;
let m;
while ((m = jsxTextRe.exec(jsxOnly)) !== null) {
  const txt = m[1].trim();
  if (/[A-Za-z]/.test(txt)) {
    jsxBareText.push(txt);
  }
}
check(
  '[3] no bare user-visible English text in JSX',
  returnIdx >= 0 && jsxBareText.length === 0,
  jsxBareText.join(' | '),
);

// [4] ItemsTab imports ItemMeshTab
const itemsSrc = existsSync(ITEMS_TAB_PATH) ? readFileSync(ITEMS_TAB_PATH, 'utf8') : '';
check(
  '[4] ItemsTab.tsx imports ItemMeshTab',
  /import\s+\{[^}]*\bItemMeshTab\b[^}]*\}\s+from\s+['"]\.\/ItemMeshTab['"]/.test(itemsSrc),
);

// [5] Face count field (default 20000), face_num sent on generate, reduce button posts /mesh/reduce
check(
  '[5] Face count defaults to 20000',
  /DEFAULT_FACE_NUM\s*=\s*20000\b/.test(meshSrc) &&
    /useState\(\s*(?:String\(\s*DEFAULT_FACE_NUM\s*\)|['"]20000['"]|20000)\s*\)/.test(meshSrc),
);
check(
  '[5] Face count numeric input bounds (500..200000, step 1000)',
  /MIN_FACE_NUM\s*=\s*500\b/.test(meshSrc) &&
    /MAX_FACE_NUM\s*=\s*200000\b/.test(meshSrc) &&
    /step=\{1000\}/.test(meshSrc),
);
check(
  '[5] /mesh/generate sends face_num, texture_px and backend via MeshBackendDialog',
  /\/mesh\/generate[`'"]\s*,\s*\{[\s\S]*?face_num\s*:[\s\S]*?texture_px\s*:[\s\S]*?backend[\s\S]*?\}/.test(meshSrc) &&
    meshSrc.includes('MeshBackendDialog') &&
    meshSrc.includes('/inventory/items/mesh-backends'),
);
check(
  '[5] reduce button posts /mesh/reduce with face_num and texture_px',
  /\/mesh\/reduce[`'"]\s*,\s*\{\s*face_num\s*:\s*faceNum\s*,\s*texture_px\s*:\s*texturePx\s*,?\s*\}/.test(meshSrc) &&
    meshSrc.includes("t('Reduce mesh')"),
);

// [6] Texture size (px) field (default 1024, 256..4096, step 256) and Reduce mesh tooltip/visibility
check(
  '[6] Texture size defaults to 1024',
  /DEFAULT_TEXTURE_PX\s*=\s*1024\b/.test(meshSrc) &&
    /useState\(\s*(?:String\(\s*DEFAULT_TEXTURE_PX\s*\)|['"]1024['"]|1024)\s*\)/.test(meshSrc),
);
check(
  '[6] Texture size numeric input bounds (256..4096, step 256)',
  /MIN_TEXTURE_PX\s*=\s*256\b/.test(meshSrc) &&
    /MAX_TEXTURE_PX\s*=\s*4096\b/.test(meshSrc) &&
    /step=\{256\}/.test(meshSrc),
);
check(
  '[6] Both numeric inputs use 110 px width',
  (meshSrc.match(/width:\s*110\b/g) || []).length >= 2,
);
check(
  '[6] Old key "Reduce to {n} faces" removed from ItemMeshTab',
  !/\bt\(\s*['"]Reduce to \{n\} faces['"]\s*\)/.test(meshSrc),
);
check(
  '[6] Reduce mesh button checks both tris tolerance and texture edge > texturePx',
  /maxTextureEdge\s*>\s*texturePx/.test(meshSrc) &&
    meshSrc.includes("t('Reduce to {n} faces and a {px} px texture')"),
);

if (failures.length > 0) {
  console.error(`\nFAILED (${failures.length}): ${failures.join('; ')}`);
  process.exit(1);
}
console.log('\nALL OK');
