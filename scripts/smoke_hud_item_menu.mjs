#!/usr/bin/env node
/**
 * Smoke check (source text, [8] rendered) for HUD item menu and Look modal
 * (plan docs/superpowers/plans/2026-11-27-items-in-world.md, Task 9).
 *
 * Usage:  node scripts/smoke_hud_item_menu.mjs
 *
 * Plain Node, no server or world DB.
 *
 * Expected checks (derived by hand from Task 9):
 * [1] hud/src/hud/ItemMenu.tsx and hud/src/hud/ItemLookModal.tsx exist.
 * [2] ItemLookModal.tsx is built from the common Modal, which stands in document.body.
 * [3] Neither file calls native browser dialogs (window.alert / window.confirm /
 *     window.prompt or bare alert( / confirm( / prompt( — expected 0 hits).
 * [4] No bare English text in JSX: />[A-Za-z][^<{]*</ matches 0 times in both files.
 * [5] hud/src/hud/bus.ts declares itemMenu, pickItemAction, closeItemMenu and openItemReader.
 * [6] hud/src/hud/bridge.ts gameNames includes 'pickItemAction' and 'closeItemMenu', and uiNames includes 'openItemReader'.
 * [7] hud/src/hud/Hud.tsx renders <ItemMenu, <ItemLookModal and <ReadingModal.
 * [8] The chips show the ONE offer the game published (bus.ts field `offer`, also what the F key does): OfferChips.tsx,
 *     which Hud.tsx renders, is drawn once per kind while a lift (storeys 0 and 1, avatar on 0) and stairs (up) stand
 *     beside it, so a chip of a kind that is not the offer would show. Texts: talk/enter/item name their target; a lift
 *     with one other storey names the direction (up; from storey 1 down), with storeys 0, 1, 2 it asks to use the lift
 *     and, unfolded, has a button for 1 and 2 but not for 0; stairs are one button. No offer: nothing. A click calls
 *     rideElevator(2) / rideStairs(). The file that decided a second time (hud/src/game/offers.ts) is gone.
 */
import { existsSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { renderToStaticMarkup } from 'react-dom/server';
import { loadHudRealm } from './load_hud_realm.mjs';

const ROOT = fileURLToPath(new URL('..', import.meta.url));
const ITEM_MENU_PATH = join(ROOT, 'hud/src/hud/ItemMenu.tsx');
const LOOK_MODAL_PATH = join(ROOT, 'hud/src/hud/ItemLookModal.tsx');
const BUS_PATH = join(ROOT, 'hud/src/hud/bus.ts');
const BRIDGE_PATH = join(ROOT, 'hud/src/hud/bridge.ts');
const HUD_PATH = join(ROOT, 'hud/src/hud/Hud.tsx');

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

// [1] Both files exist
const menuExists = existsSync(ITEM_MENU_PATH);
const modalExists = existsSync(LOOK_MODAL_PATH);
check('[1] ItemMenu.tsx exists', menuExists);
check('[1] ItemLookModal.tsx exists', modalExists);
if (!menuExists || !modalExists) {
  console.error(`\nFAILED (${failures.length}): ${failures.join('; ')}`);
  process.exit(1);
}

const menuSrc = readFileSync(ITEM_MENU_PATH, 'utf8');
const modalSrc = readFileSync(LOOK_MODAL_PATH, 'utf8');

// [2] ItemLookModal.tsx is built from Modal
check('[2] ItemLookModal.tsx is built from Modal', modalSrc.includes('<Modal '));

// [3] Neither file contains native dialog calls
const forbiddenDialogs = [
  'window.alert',
  'window.confirm',
  'window.prompt',
  'alert(',
  'confirm(',
  'prompt(',
];
for (const [name, src] of [
  ['ItemMenu.tsx', menuSrc],
  ['ItemLookModal.tsx', modalSrc],
]) {
  const hits = forbiddenDialogs.filter((tok) => src.includes(tok));
  check(`[3] ${name} has no native dialog tokens`, hits.length === 0, hits.join(', '));
}

// [4] No bare English text in JSX: />[A-Za-z][^<{]*</ must find nothing
const bareJsxRe = />[A-Za-z][^<{]*</g;
for (const [name, src] of [
  ['ItemMenu.tsx', menuSrc],
  ['ItemLookModal.tsx', modalSrc],
]) {
  const matches = src.match(bareJsxRe) || [];
  check(`[4] ${name} has no bare English JSX text`, matches.length === 0, matches.join(' | '));
}

// [5] bus.ts declares itemMenu and pickItemAction
const busSrc = readFileSync(BUS_PATH, 'utf8');
check('[5] bus.ts declares itemMenu', /\bitemMenu\s*:/.test(busSrc));
check('[5] bus.ts declares pickItemAction', /\bpickItemAction\?\s*:/.test(busSrc));
check('[5] bus.ts declares closeItemMenu', /\bcloseItemMenu\?\s*:/.test(busSrc));
check('[5] bus.ts declares openItemReader', /\bopenItemReader\?\s*:/.test(busSrc));

// [6] bridge.ts gameNames contains 'pickItemAction' and 'closeItemMenu', and uiNames contains 'openItemReader'
const bridgeSrc = readFileSync(BRIDGE_PATH, 'utf8');
const gameNamesMatch = bridgeSrc.match(/const\s+gameNames\s*=\s*\[([\s\S]*?)\]\s*as\s+const/);
const gameNamesBlock = gameNamesMatch ? gameNamesMatch[1] : '';
const uiNamesMatch = bridgeSrc.match(/const\s+uiNames\s*=\s*\[([\s\S]*?)\]\s*as\s+const/);
const uiNamesBlock = uiNamesMatch ? uiNamesMatch[1] : '';
check(
  "[6] bridge.ts gameNames contains 'pickItemAction'",
  /['"]pickItemAction['"]/.test(gameNamesBlock),
);
check(
  "[6] bridge.ts gameNames contains 'closeItemMenu'",
  /['"]closeItemMenu['"]/.test(gameNamesBlock),
);
check(
  "[6] bridge.ts uiNames contains 'openItemReader'",
  /['"]openItemReader['"]/.test(uiNamesBlock),
);

// [7] Hud.tsx renders <ItemMenu, <ItemLookModal and <ReadingModal
const hudSrc = readFileSync(HUD_PATH, 'utf8');
check('[7] Hud.tsx renders <ItemMenu', hudSrc.includes('<ItemMenu'));
check('[7] Hud.tsx renders <ItemLookModal', hudSrc.includes('<ItemLookModal'));
check('[7] Hud.tsx renders <ReadingModal', hudSrc.includes('<ReadingModal'));

// [8] one offer, decided once
check('[8] Hud.tsx renders the chips', hudSrc.includes('<OfferChips game={game}'));
const realm = loadHudRealm();
const { OfferChips } = realm.load('hud/src/hud/OfferChips.tsx');
const lift = (current, ...levels) => ({ levels, current, dist: 1 });
const standing = { elevator: lift(0, 0, 1), elevatorOpen: false, stairs: { dir: 'up', dest: { level: 1, x: 0, y: 3, z: 0 }, dist: 1 } };
const chipsOf = (kind, name = '', extra = {}) => OfferChips({ game: { ...standing, offer: kind && { kind, name }, ...extra }, t: (s) => s });
const drawn = (...args) => renderToStaticMarkup(chipsOf(...args));
const prompt = (text) => `<div class="hud-talk">${text}</div>`;
const button = (text) => `<button class="hud-elevator-floor">${text}</button>`;
const three = { elevator: lift(0, 0, 1, 2) };
for (const [label, got, want] of [
  ['nothing', drawn(null), ''],
  ['talk', drawn('talk', 'Kira'), prompt('Press F to talk to Kira')],
  ['elevator up', drawn('elevator'), prompt('Press F to go up')],
  ['elevator down', drawn('elevator', '', { elevator: lift(1, 0, 1) }), prompt('Press F to go down')],
  ['elevator, a choice', drawn('elevator', '', three), prompt('Press F to use the elevator')],
  ['elevator, unfolded', drawn('elevator', '', { ...three, elevatorOpen: true }),
    `<div class="hud-elevator"><span class="hud-elevator-label">Elevator</span>${button('Floor 1')}${button('Floor 2')}</div>`],
  ['stairs', drawn('stairs'), `<div class="hud-elevator">${button('Take the stairs up')}</div>`],
  ['enter', drawn('enter', 'Inn'), prompt('Press F to enter Inn')],
  ['item', drawn('item', 'Lamp'), prompt('Press F to use Lamp')],
]) check(`[8] chip: ${label}`, got === want, got);
const buttonsOf = (node) => Array.isArray(node) ? node.flatMap(buttonsOf)
  : node && typeof node === 'object' ? [...(node.type === 'button' ? [node] : []), ...buttonsOf(node.props?.children)] : [];
const rides = [];
realm.gameActions.rideElevator = (level) => rides.push(level);
realm.gameActions.rideStairs = () => rides.push('stairs');
buttonsOf(chipsOf('elevator', '', { ...three, elevatorOpen: true })).at(-1)?.props.onClick();
buttonsOf(chipsOf('stairs'))[0]?.props.onClick();
check('[8] the buttons ride', JSON.stringify(rides) === '[2,"stairs"]', JSON.stringify(rides));
check('[8] no second decision', !existsSync(join(ROOT, 'hud/src/game/offers.ts')));

if (failures.length > 0) {
  console.error(`\nFAILED (${failures.length}): ${failures.join('; ')}`);
  process.exit(1);
}
console.log('\nALL OK');
