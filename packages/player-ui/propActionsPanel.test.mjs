// Run from repository root: node packages/player-ui/propActionsPanel.test.mjs
// Render the actual shared UI: blocked partners must remain visible, general
// enabled offers must not enable a blocked exact partner, and consent/stop/wake
// controls must follow the private DTO rather than an optimistic place field.
// Expectations: 976efe70 groups pairs behind one chip per partner and wraps
// each chip row; a1c5af11 makes pair action chips open consent choices even for
// one piece. The partner card already supplies the name, so its chips name
// only the action. 708a20dc adds finale hints; 270e6eb1 prepends standing chips.
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { fileURLToPath, pathToFileURL } from 'node:url';
const require = createRequire(new URL('../../package.json', import.meta.url));
const ts = require('typescript');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const modules = new Map();
function moduleUrl(file) {
  const key = file.href;
  if (modules.has(key)) return modules.get(key);
  const source = ts.transpileModule(readFileSync(file, 'utf8'), { compilerOptions: {
    module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX,
  }}).outputText.replace(/from (['"])([^'"]+)\1/g, (_, quote, specifier) => {
    if (!specifier.startsWith('.')) return `from '${pathToFileURL(require.resolve(specifier)).href}'`;
    const base = new URL(specifier, file);
    const dependency = ['.ts', '.tsx'].map(extension => new URL(base.href + extension)).find(candidate => existsSync(fileURLToPath(candidate)));
    assert.ok(dependency, `missing source dependency ${specifier}`);
    return `from '${moduleUrl(dependency)}'`;
  });
  const url = 'data:text/javascript;base64,' + Buffer.from(source).toString('base64');
  modules.set(key, url);
  return url;
}
const { I18nProvider } = await import(moduleUrl(new URL('./src/I18nProvider.tsx', import.meta.url)));
const { propActionReason } = await import(moduleUrl(new URL('./src/propActionReasons.ts', import.meta.url)));
const { PropActionsPanel, PropActionOffers, PropActionExecutionRow } = await import(moduleUrl(new URL('./src/PropActionsPanel.tsx', import.meta.url)));
const de = JSON.parse(readFileSync(new URL('../../shared/languages/de.json', import.meta.url), 'utf8')).translations;
const translate = source => de[source] || source;
assert.equal(propActionReason('start_not_walkable', translate), 'Geh zuerst etwas vom Möbelstück weg');
assert.equal(propActionReason('future_code', translate), 'Zurzeit nicht möglich');
assert.equal(propActionReason('constructor', translate), 'Zurzeit nicht möglich');
// Review 13-playerui#2: a refused request/respond/cancel/hold/alt reaches the panel as an ApiError whose detail
// carries the code (the route's HTTPException detail); a known code is shown as its sentence, an unknown one and any
// other error keep their own message.
{
  const { propActionErrorText } = await import(moduleUrl(new URL('./src/propActionReasons.ts', import.meta.url)));
  const { ApiError } = await import(moduleUrl(new URL('./src/api.ts', import.meta.url)));
  const refused = reason => new ApiError(409, { execution_id: '', status: 'refused', reason }, reason);
  assert.equal(propActionErrorText(refused('slot_claim_lost'), translate), 'Der reservierte Platz ist nicht mehr verfügbar');
  assert.equal(propActionErrorText(refused('not_active'), translate), 'Diese Aktion läuft nicht mehr');
  assert.equal(propActionErrorText(refused('unsupported'), translate), 'Diese Aktion unterstützt das nicht');
  // A second click while the actor's first request is still being admitted: the route answers 409
  // request_in_progress (app/routes/prop_actions.py); the player reads a sentence, not the raw code.
  assert.equal(propActionErrorText(refused('request_in_progress'), text => text), 'Your previous action is still being started');
  assert.equal(propActionErrorText(refused('request_in_progress'), translate), 'Deine vorige Aktion wird noch gestartet');
  assert.equal(propActionErrorText(refused('future_code'), translate), 'future_code');
  assert.equal(propActionErrorText(new Error('offline'), translate), 'offline');
}
// The own activity field and the action tree: the refusals of POST /play/self/activity as sentences.
{
  const { activityRefusalText } = await import(moduleUrl(new URL('./src/activityRefusal.ts', import.meta.url)));
  const { ApiError } = await import(moduleUrl(new URL('./src/api.ts', import.meta.url)));
  const inactive = new ApiError(400, { reason: 'pose_inactive', message: "'posing' is not available in this world" }, 'x');
  assert.equal(activityRefusalText(inactive, text => text), 'That pose is not available in this world.');
  assert.equal(activityRefusalText(inactive, translate), 'Diese Pose gibt es in dieser Welt nicht.');
  assert.equal(activityRefusalText(new ApiError(409, 'pair_pose', 'pair_pose'), text => text), 'That takes two — use the action chips on their card.');
  assert.equal(activityRefusalText(new ApiError(409, 'no_free_place', 'no_free_place'), text => text), 'There is no free place for that here.');
  assert.equal(activityRefusalText(new Error('offline'), translate), 'offline');
}
const render = (Component, props) => renderToStaticMarkup(React.createElement(I18nProvider, null, React.createElement(Component, props)));
const target = { location_id: 'house', room_id: 'lounge', placement_id: 'sofa-2', variant_uid: 'green' };
const offer = { action_id: 'rest', definition_revision: 'rev-7', placement_id: 'sofa-2', variant_uid: 'green', target, label: 'Rest', description: 'On the sofa', prop_label: 'Sofa', distance_m: 1.5, enabled: true, reason: '', required_partner: true, available_targets: [{ partner: 'Kira', enabled: false, reason: 'slot_occupied' }, { partner: 'Mira', enabled: true, reason: '' }], effects: [{ when: 'success', target: 'actor', stat: 'energy', amount: 5 }] };
const markup = render(PropActionOffers, { offers: [offer], onPick() {} });
const buttons = [...markup.matchAll(/<button\b[^>]*>[^<]*<\/button>/g)].map(match => match[0]);
assert.equal(buttons.length, 2, 'one chip per exact partner target');
assert.match(buttons[0], /disabled=""[^>]*aria-expanded="false"[^>]*>With Kira ▸ 1<\/button>/);
assert.match(buttons[1], /aria-expanded="false"[^>]*>With Mira ▸ 1<\/button>/);
assert.doesNotMatch(buttons[1], /disabled=/);
assert.match(markup, /flex-wrap:wrap/);
assert.doesNotMatch(markup, /<select/);
assert.doesNotMatch(markup, /2 people|1 person/);
const textNodes = html => html.replace(/<[^>]*>/g, '');
assert.doesNotMatch(textNodes(markup), /On the sofa|success|energy|occupied|Needs a partner/);
assert.match(markup, /data-hint="This place is occupied"/);
assert.doesNotMatch(markup, /title=/);
const filtered = render(PropActionOffers, { offers: [offer], partner: 'Kira', onPick() {} });
assert.equal(textNodes(filtered), 'Rest ▸', 'a partner card names only the action, even when blocked');
assert.doesNotMatch(filtered, /Mira/);
assert.match(filtered, /disabled=""/);
assert.match(filtered, /aria-disabled="true"/);
assert.match(filtered, /aria-expanded="false"/);
assert.match(filtered, /This place is occupied/);
assert.doesNotMatch(textNodes(filtered), /occupied|slot_occupied/);
assert.doesNotMatch(filtered, /<div[^>]*>slot_occupied<\/div>/);
const available = render(PropActionOffers, { offers: [offer], partner: 'Mira', onPick() {} });
assert.equal(textNodes(available), 'Rest ▸');
assert.doesNotMatch(available, /disabled=""/);
assert.doesNotMatch(available, /aria-disabled="true"/);
const retainedOffers = render(PropActionOffers, { offers: [offer], partner: 'Kira', busy: true, onPick() {} });
assert.match(retainedOffers, /disabled=""/);
assert.match(retainedOffers, /This place is occupied/);
const finale = render(PropActionOffers, { offers: [{ ...offer, finale: true }], partner: 'Kira', onPick() {} });
assert.match(finale, /class="player-chip player-chip-finale"/);
assert.match(finale, /data-hint="This place is occupied · With finale"/);
assert.equal(textNodes(finale), 'Rest ▸', 'finale and refusal remain hints, not chip text');
const solo = render(PropActionOffers, { offers: [{ ...offer, required_partner: false, enabled: false, reason: 'fixture_unknown_reason', available_targets: [] }], onPick() {} });
// Plan E3 Task 6: the client's own walk reasons are known sentences.
const noPath = render(PropActionOffers, { offers: [{ ...offer, required_partner: false, enabled: false, reason: 'no_path', available_targets: [] }], onPick() {} });
assert.match(noPath, /data-hint="There is no way to this furniture from here"/);
assert.doesNotMatch(solo, /1 person/);
assert.match(solo, /data-hint="Not possible right now"/);
assert.doesNotMatch(textNodes(solo), /Not possible right now/);
assert.match(solo, /Not possible right now/);
assert.match(solo, /disabled=""/);
const soloEnabled = render(PropActionOffers, { offers: [{ ...offer, required_partner: false, available_targets: [] }], onPick() {} });
assert.match(soloEnabled, />Rest<\/button>/);
const stepOut = render(PropActionOffers, { offers: [{ ...offer, required_partner: false, enabled: false, reason: 'start_not_walkable' }], onPick() {} });
assert.match(stepOut, /Step away from the furniture first/);
const execution = { execution_id: 'run-8', action_id: 'rest', definition_revision: 'rev-7', target, actor: 'Player', members: ['Mira'], viewer: 'Player', status: 'awaiting_consent', phase: '', phase_label: '', reason: '', label: 'Rest', roles: { clip: { a: 'Mira', b: 'Player' }, access: { Player: 'right', Mira: 'left' } }, can_respond: true, can_cancel: true };
const row = (changes, kind) => render(PropActionExecutionRow, { run: { ...execution, ...changes }, kind, busy: false, perform() {} });
const incoming = row({}, 'incoming');
assert.match(incoming, /Accept/);
assert.match(incoming, /Decline/);
assert.doesNotMatch(row({ can_respond: false }, 'current'), /Accept|Decline/);
assert.match(row({}, 'outgoing'), /Withdraw/);
assert.match(row({ status: 'approaching', phase: '' }, 'current'), /Approaching/);
assert.match(row({ status: 'approaching', phase: 'entry' }, 'current'), /Entering/);
assert.match(row({ status: 'active' }, 'current'), /Active/);
const authoredPhaseId = '65d1be74-2221-4c30-a5bf-d409d8297a71';
const combinedPhase = row({ status: 'active', phase: authoredPhaseId, phase_label: 'Brew coffee' }, 'current');
// ad79c128 names the other participant in pair execution rows.
assert.equal(textNodes(combinedPhase), 'Rest with Mira · ActiveStop');
assert.doesNotMatch(combinedPhase, /65d1be74-2221-4c30-a5bf-d409d8297a71/);
assert.doesNotMatch(row({ status: 'active', phase: authoredPhaseId, phase_label: '' }, 'current'), /65d1be74-2221-4c30-a5bf-d409d8297a71/);
const sleep = row({ status: 'sleeping' }, 'current');
assert.match(sleep, /Sleeping/);
assert.match(sleep, /Wake up/);
assert.match(sleep, /Stop/);
const declined = row({ status: 'cancelled', reason: 'consent_declined', can_respond: false, can_cancel: false }, 'result');
assert.equal(textNodes(declined), 'Rest with Mira · Cancelled');
assert.doesNotMatch(declined, /<button/);
const result = row({ status: 'completed', can_respond: false, can_cancel: false, effects: { success: { energy: 5 } } }, 'result');
assert.equal(textNodes(result), 'Rest with Mira · Completed');
assert.doesNotMatch(result, /Results|energy/);
console.log('PASS semantic shared offers and private lifecycle components');

// The embedded panel renders the scene snapshot through the actual hook.
const propApi = await import(moduleUrl(new URL('./src/propActions.ts', import.meta.url)));
propApi.setPropActionHost(true);
propApi.publishHostedPropActions({ offers: [offer], state: { incoming: [], outgoing: [], current: [{ ...execution, status: 'active' }], recent_results: [] } });
const hostedPanel = render(PropActionsPanel, {});
assert.match(hostedPanel, /Furniture actions/);
assert.match(hostedPanel, /Active/);
assert.match(hostedPanel, /Stop/);
assert.match(hostedPanel, /aria-label="Furniture actions"/);
const leading = React.createElement('button', { type: 'button', className: 'player-chip' }, 'Hug');
const withStanding = render(PropActionsPanel, { leading });
assert.match(withStanding, /aria-label="Actions"/);
assert.match(withStanding, /<strong>Actions<\/strong>/);
assert.match(withStanding, />Hug<\/button>[\s\S]*>With Kira ▸ 1<\/button>/);
// Finished runs are not listed (the storyteller narrates them): only results -> no panel at all.
propApi.publishHostedPropActions({ offers: [], state: { incoming: [], outgoing: [], current: [],
  recent_results: [{ ...execution, status: 'completed', can_respond: false, can_cancel: false }] } });
assert.equal(render(PropActionsPanel, {}), '', 'finished runs are not listed');
const standingOnly = render(PropActionsPanel, { leading });
assert.match(standingOnly, /aria-label="Actions"/);
assert.match(standingOnly, />Hug<\/button>/);
assert.doesNotMatch(standingOnly, /Completed/);
// An answer that came too late for the run is an HTTP 200 with status "failed": the panel shows the server's own
// words (`reason_text`), without them the sentence of the code; any other status leaves no note.
{
  const cells = [];
  let cursor = 0;
  const hooks = {
    useState(initial) { const i = cursor++; if (!(i in cells)) cells[i] = initial; return [cells[i], next => { cells[i] = next }]; },
    useContext: () => ({ lang: 'en', t: source => source }), useEffect() {}, useCallback: fn => fn, useMemo: fn => fn(),
    useRef(initial) { return hooks.useState({ current: initial })[0]; },
    useSyncExternalStore: (_subscribe, read) => read(),
  };
  const current = React.__SECRET_INTERNALS_DO_NOT_USE_OR_YOU_WILL_BE_FIRED.ReactCurrentDispatcher;
  const nodes = node => Array.isArray(node) ? node.flatMap(nodes)
    : node && typeof node === 'object' ? [node, ...nodes(node.props?.children)] : [];
  const draw = () => {
    const before = current.current;
    cursor = 0; current.current = hooks;
    try { return nodes(PropActionsPanel({ showOffers: false })); } finally { current.current = before; }
  };
  propApi.publishHostedPropActions({ offers: [], state: { incoming: [execution], outgoing: [], current: [], recent_results: [] } });
  const noteAfter = async answer => {
    draw().find(node => node.type === PropActionExecutionRow).props.perform(async () => answer);
    await new Promise(resolve => setImmediate(resolve));
    return draw().filter(node => node.props?.role === 'alert').map(node => node.props.children);
  };
  assert.deepEqual(await noteAfter({ status: 'failed', reason: 'clothing', reason_text: 'Mira still wears a coat' }), ['Mira still wears a coat']);
  assert.deepEqual(await noteAfter({ status: 'failed', reason: 'no_free_slot' }), ['No free place']);
  assert.deepEqual(await noteAfter({ status: 'approaching', reason: '' }), []);
}
propApi.publishHostedPropActions(null);
assert.equal(render(PropActionsPanel, {}), '', 'reconnecting host clears old private snapshot');
propApi.setPropActionHost(false);
console.log('PASS hosted prop panel snapshot through actual usePropActions hook');

// Reasons a package answers through ``participation.check`` (presence "policy").
for (const code of ['no_capability']) {
  assert.notEqual(propActionReason(code, text => text), 'Not possible right now', `missing player reason: ${code}`);
  assert.notEqual(propActionReason(code, translate), propActionReason(code, text => text), `missing German reason: ${code}`);
}
// Any other code of a package is unknown here: its own words (`reason_text`) are shown, else the general sentence.
assert.equal(propActionReason('package_code', translate, 'Nicht vor anderen'), 'Nicht vor anderen');
assert.equal(propActionReason('package_code', text => text), 'Not possible right now');

// Collect literal runtime reasons, excluding author-validation issue codes.
// Answers of prop_action_engine.py that are no refusal: the ORDER status of _order_status (§ A11b) and the way
// pos_report_mode takes a position report.
const ENGINE_MODES = new Set(['active', 'entering', 'approaching', 'owned', 'quiet'])
for (const file of ['prop_action_paths.py', 'prop_action_engine.py', 'prop_action_access.py']) {
  const source = readFileSync(new URL(`../../app/core/${file}`, import.meta.url), 'utf8');
  // A literal followed by a comma is the route MODE of a (route, mode, reason)
  // tuple, not a reason; that tuple's reason is the third element.
  const patterns = [/_blocked\(["']([^"']+)["']\)/g, /last_reason = ["']([^"']+)["']/g,
    /return (?:None, )?["']([a-z_]+)["'](?!,)/g, /return None, ["'][a-z_]+["'], ["']([a-z_]+)["']/g,
    /_refused\(["']([^"']+)["']\)/g,
    // A plain assignment on its own line: a reason chosen in a branch, or an exception's class
    // attribute (RequestInProgress.reason), which adapters hand to the player as the refusal code.
    /^\s+reason = ["']([a-z_]+)["']\s*$/gm];
  for (const pattern of patterns) for (const [, code] of source.matchAll(pattern)) {
    if (file === 'prop_action_engine.py' && ENGINE_MODES.has(code)) continue
    assert.notEqual(propActionReason(code, text => text), 'Not possible right now', `missing player reason: ${code}`);
    assert.notEqual(propActionReason(code, translate), propActionReason(code, text => text), `missing German reason: ${code}`);
  }
}
