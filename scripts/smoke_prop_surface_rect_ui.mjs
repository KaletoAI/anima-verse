#!/usr/bin/env node
/**
 * Source-level smoke check for Game-Admin -> Props -> Overview -> Storage surface sub-rectangle UI.
 *
 * Usage:  node scripts/smoke_prop_surface_rect_ui.mjs
 *
 * Plain Node, reads source files as text, no server or world DB.
 *
 * Expected checks (hand-derived from the surface-rect brief):
 * [1] propTypes.ts defines PropSurfaceRect {x_m, z_m, width_m, depth_m} and PropSurface {height_m, rect?}.
 * [2] PropOverview.tsx has no window.confirm / window.alert / window.prompt or bare dialog calls.
 * [3] Every required UI string goes through t('...'), no bare alphabetic English text sits in JSX,
 *     and shared/languages/de.json is valid JSON with no duplicate keys and translates all required strings.
 * [4] Below "Surface height (m)", checkbox "Only part of the top" toggles rect (full footprint on,
 *     omitted off) and renders four short numeric fields ("Offset X (m)", "Offset Z (m)",
 *     "Width (m)", "Depth (m)") with step={0.01} inside .prop-overview-short-fields.
 * [5] Top-view SVG (~220 px wide) renders the footprint, 0.5 m grid, filled rect, "Front" marker,
 *     pointer drag handlers (onPointerDown, onPointerMove, onPointerUp, onPointerCancel) clamping
 *     into the footprint, and queues rect via queueGeneral({ surface: { ..., rect: ... } }).
 */
import { existsSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = fileURLToPath(new URL('..', import.meta.url));
const OVERVIEW_PATH = join(ROOT, 'frontend/src/tabs/props/PropOverview.tsx');
const TYPES_PATH = join(ROOT, 'frontend/src/tabs/props/propTypes.ts');
const DE_JSON_PATH = join(ROOT, 'shared/languages/de.json');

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

// [1] Files & TypeScript interfaces
check('[1] PropOverview.tsx exists', existsSync(OVERVIEW_PATH));
check('[1] propTypes.ts exists', existsSync(TYPES_PATH));
if (!existsSync(OVERVIEW_PATH) || !existsSync(TYPES_PATH)) {
  process.exit(1);
}

const overviewSrc = readFileSync(OVERVIEW_PATH, 'utf8');
const typesSrc = readFileSync(TYPES_PATH, 'utf8');

check(
  '[1] propTypes.ts defines PropSurfaceRect and optional rect on PropSurface',
  /interface\s+PropSurfaceRect\s*\{[\s\S]*?\bx_m\s*:\s*number[\s\S]*?\bz_m\s*:\s*number[\s\S]*?\bwidth_m\s*:\s*number[\s\S]*?\bdepth_m\s*:\s*number/.test(typesSrc) &&
    /interface\s+PropSurface\s*\{[\s\S]*?\bheight_m\s*:\s*number[\s\S]*?\brect\?\s*:\s*PropSurfaceRect/.test(typesSrc),
);

// [2] No native dialogs
const codeOnly = stripCommentsAndStrings(overviewSrc);
check(
  '[2] no window.confirm / window.alert / window.prompt',
  !/\bwindow\.(?:confirm|alert|prompt)\s*\(/.test(codeOnly),
);
check(
  '[2] no bare confirm( / alert( / prompt(',
  !/(?<![\w.$])(?:confirm|alert|prompt)\s*\(/.test(codeOnly),
);

// [3] Required UI strings wrapped in t('...'), no bare JSX English text, valid de.json without duplicates
const requiredStrings = [
  'Storage surface',
  'Surface height (m)',
  'Only part of the top',
  'Offset X (m)',
  'Offset Z (m)',
  'Width (m)',
  'Depth (m)',
  'Front',
  'Top view of storage surface',
  'Footprint {w} × {d} m · 0.5 m grid — drag to draw',
];

for (const str of requiredStrings) {
  const escaped = str.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const re = new RegExp(`\\bt\\(\\s*['"]${escaped}['"]\\s*\\)`);
  check(`[3] t('${str}') present in PropOverview.tsx`, re.test(overviewSrc));
}

const returnIdx = overviewSrc.indexOf('\n  return ');
const jsxOnly = returnIdx >= 0 ? stripJsxExpressions(overviewSrc.slice(returnIdx)) : '';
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

const deRaw = readFileSync(DE_JSON_PATH, 'utf8');
let deParsed = null;
try {
  deParsed = JSON.parse(deRaw);
} catch (err) {
  check('[3] shared/languages/de.json is valid JSON', false, String(err));
}
if (deParsed) {
  check('[3] shared/languages/de.json is valid JSON', true);
  const keyMatches = [...deRaw.matchAll(/^\s{4}"((?:[^"\\]|\\.)*)"\s*:/gm)].map((x) => x[1]);
  const seen = new Set();
  const dups = [];
  for (const k of keyMatches) {
    if (seen.has(k)) dups.push(k);
    seen.add(k);
  }
  check('[3] shared/languages/de.json has no duplicate translation keys', dups.length === 0, dups.join(', '));
  const translations = deParsed.translations || {};
  for (const str of requiredStrings) {
    check(`[3] de.json translates '${str}'`, typeof translations[str] === 'string' && translations[str].length > 0);
  }
}

// [4] Checkbox "Only part of the top" below height field + 4 short numeric fields with step 0.01
const heightIdx = overviewSrc.indexOf("t('Surface height (m)')");
const partCheckboxIdx = overviewSrc.indexOf("t('Only part of the top')");
check(
  '[4] "Only part of the top" checkbox sits below "Surface height (m)"',
  heightIdx > 0 && partCheckboxIdx > heightIdx,
);
check(
  '[4] turning checkbox on starts with full footprint (x_m: 0, z_m: 0, width_m, depth_m) and off omits rect',
  /rect\s*:\s*\{\s*x_m\s*:\s*0\s*,\s*z_m\s*:\s*0\s*,\s*width_m\s*:\s*r3\(footW\)\s*,\s*depth_m\s*:\s*r3\(footD\)\s*\}/.test(overviewSrc) &&
    /if\s*\(!event\.target\.checked\)\s*\{\s*queueGeneral\(\{\s*surface\s*:\s*\{\s*height_m\s*:\s*surfaceNow\.height_m\s*\}\s*\}\)/.test(overviewSrc),
);

const rectSection = partCheckboxIdx >= 0 ? overviewSrc.slice(partCheckboxIdx) : '';
check(
  '[4] four rect inputs use prop-overview-short-fields grid and step={0.01}',
  rectSection.includes('className="prop-overview-short-fields"') &&
    (rectSection.match(/type="number"[^>]*step=\{0\.01\}/g) || []).length === 4,
);
for (const propKey of ['x_m', 'z_m', 'width_m', 'depth_m']) {
  const re = new RegExp(`rect\\s*:\\s*\\{\\s*\\.\\.\\.surfaceNow\\.rect\\s*,\\s*${propKey}\\s*:`);
  check(`[4] numeric input updates rect.${propKey} in queued surface`, re.test(rectSection));
}

// [5] Top-view SVG (~220 px wide), 0.5 m grid, filled rect, Front marker, drag handlers & clamping
check(
  '[5] SVG width is 220 px and grid step is 0.5 m',
  /SURFACE_SVG_WIDTH\s*=\s*220\b/.test(overviewSrc) &&
    /SURFACE_GRID_M\s*=\s*0\.5\b/.test(overviewSrc) &&
    /<svg\b[\s\S]*?width=\{SURFACE_SVG_WIDTH\}/.test(rectSection),
);
for (const handler of ['onPointerDown', 'onPointerMove', 'onPointerUp', 'onPointerCancel']) {
  check(`[5] SVG defines ${handler}`, rectSection.includes(`${handler}=`));
}
check(
  '[5] SVG drag clamps into footprint and queues rect via queueGeneral({ surface: { height_m, rect } })',
  /clampSurfaceRect\(/.test(overviewSrc) &&
    /queueGeneral\(\{\s*surface\s*:\s*\{\s*height_m\s*:\s*surfaceNow\.height_m\s*,\s*rect\s*:\s*rectFromDrag\(/.test(rectSection),
);
check(
  '[5] SVG draws filled rect and front-edge marker labelled Front',
  /drawnRect\s*&&\s*<rect[\s\S]*?fill=/.test(rectSection) &&
    /<text[\s\S]*?\{t\('Front'\)\}[\s\S]*?<\/text>/.test(rectSection),
);

if (failures.length > 0) {
  console.error(`\nFAILED (${failures.length}): ${failures.join('; ')}`);
  process.exit(1);
}
console.log('\nALL OK');
