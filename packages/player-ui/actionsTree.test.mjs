// Run from repository root: node packages/player-ui/actionsTree.test.mjs
// The chat's action drawer (ActionsTree.tsx + the pure folding in
// actionsTreeModel.ts) and the chat mount of PropActionsPanel that no longer
// offers anything. Expectations are derived by hand from the fixture below.
//
// Fixture — avatar Ann, present [Mira, Kira, Ann]. Offers:
//   Sofa  (sofa/green,  2.5 m): Cuddle pair, targets Kira ok / Ben slot_occupied / Ann
//                               Sit solo ok; Rest solo blocked (no_path)
//   Chair (chair/oak,   1.0 m): Sit solo blocked (slot_occupied)
//   Bench (bench/pine,  1.0 m): Sit solo ok
//   Table (table/round, no position): Feast group of 3, candidates Kira, Ben
// [1] offerKind: Sit solo, Cuddle pair, Feast group.
// [2] pieceNodes: nearest first, a tie by label, no position last:
//     Bench (1.0), Chair (1.0), Sofa (2.5), Table (null). Sofa's actions:
//     usable first, then by label -> Cuddle, Sit, Rest.
// [3] partnerNodes: present minus the avatar plus every pair target minus the
//     avatar, by name -> Ben, Kira, Mira. Ben: Cuddle blocked
//     (slot_occupied); Kira: Cuddle usable; Mira: nothing (present only).
//     Feast (a group) belongs to nobody. Ann never appears.
// [4] Rendered with the three top levels open (localStorage), nothing
//     fetched (server render runs no effects, so no solo poses and no pair
//     poses): "Independent actions 0" + "No poses available.", "All
//     furniture 4" with closed pieces "Bench · 1.0 m 1", "Chair · 1.0 m 1"
//     (dimmed: nothing usable), "Sofa · 2.5 m 3", "Table 1"; "All potential
//     partners 3" with Ben 1, Kira 1, Mira 0. No piece's action is shown
//     while its piece is closed. Spectator ('' avatar) renders nothing.
// [6] Groups run with fewer people than their clip has roles (2026-11-08).
//     GROUP_MIN_OTHERS 2 (Core's GROUP_MIN_PEOPLE 3 minus the avatar).
//     Feast (participants 3) takes at most 2 others; a "Circle" for 5 on the
//     same table at most 4. groupFit(Feast): 1 too_few, 2 fits, 3 too_many;
//     groupFit(Circle): 2, 3, 4 fit, 5 too_many. groupPickRange over both,
//     candidates Feast [Kira, Ben], Circle [Ben, Mira, Kira]: candidates in
//     first-seen order [Kira, Ben, Mira], fewest 2, most min(3 candidates,
//     4) = 3; Feast alone: most min(2, 2) = 2; a group with one candidate:
//     most 1 (below fewest: the picker never completes). pieceGroups of the
//     table with both: single [], group [Feast, Circle] (the piece's order,
//     both usable -> by label: Circle, Feast); of the sofa: single = its three
//     actions, group [].
// [7] "Invite to party" (2026-11-08), partyInviteVerdict + the person count.
//     state = skill invite_to_party, capabilities [invite_to_party], party
//     {leader Ann, members [Kira]}: Ben -> usable (reason ''), Kira -> '{name}
//     is already in your party.' with name Kira. No skill ('' = no party
//     package) -> null; capabilities without the skill -> null; follower of
//     Zoe (capabilities empty, Core hides the verb) -> the follower sentence
//     with name Zoe; a block {invite_to_party: 'Not now.'} -> 'Not now.'.
//     Rendered with the leader state, every person node counts one more:
//     Ben 2, Kira 2, Mira 1 (the leaf stays even where it is greyed).
// [8] freePoseHint (2026-11-08): busy = the scene's present_busy ['Kira'];
//     Kira -> 'Busy with someone else' (even when the verb is free, and it
//     wins over a verb block 'Not now.'); Ben (not busy) -> the verb's block
//     as it is ('' when free, 'Not now.' when blocked); busy undefined -> ''.
// [9] Open invitation (2026-11-08): the leader state plus sent [{invite_id
//     pinv_1, invitee Ben}] -> Ben {reason '', name Ben, waiting pinv_1}
//     (even with a block 'Not now.' or as a follower: an open question can
//     always be taken back); Mira (no open invitation) -> usable as in [7];
//     no skill -> null all the same. Rendered, the counts stay Ben 2, Kira 2,
//     Mira 1 (the waiting leaf replaces the invite leaf; person nodes are
//     never remembered open, so their leaves are not in a server render).
// [10] The poses for one partner (posesWith): of hug and bow, not_offered
//     {Kira: [bow]} leaves Kira hug alone and Ben both; without the key (an
//     answer that rules nothing out) both. With everything ruled out for Kira
//     she has no pair actions (hasPairActions), Ben has.
// [5] The chat mount `PropActionsPanel showOffers={false}`: offers alone
//     render nothing (they were a section with chips before); with a running
//     row it shows the row and its Stop, but no offer chip ("With Kira").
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
const src = name => moduleUrl(new URL(`./src/${name}`, import.meta.url));
const { offerKind, pieceNodes, partnerNodes, pieceGroups, groupFit, groupPickRange, GROUP_MIN_OTHERS, partyInviteVerdict,
  freePoseHint } =
  await import(src('actionsTreeModel.ts'));
const { I18nProvider } = await import(src('I18nProvider.tsx'));
const { ActionsTree } = await import(src('ActionsTree.tsx'));
const { hasPairActions, posesWith } = await import(src('pairActions.tsx'));
const { PropActionsPanel } = await import(src('PropActionsPanel.tsx'));
const propApi = await import(src('propActions.ts'));

const target = (placement_id, variant_uid) => ({ location_id: 'house', room_id: 'lounge', placement_id, variant_uid });
const base = { definition_revision: 'r1', description: '', effects: [], enabled: true, reason: '',
  required_partner: false, available_targets: [], participants: 1 };
const offer = (fields) => ({ ...base, placement_id: fields.target.placement_id,
  variant_uid: fields.target.variant_uid, ...fields });
const sofa = target('sofa', 'green');
const offers = [
  offer({ action_id: 'sit', label: 'Sit', prop_label: 'Sofa', distance_m: 2.5, target: sofa }),
  offer({ action_id: 'rest', label: 'Rest', prop_label: 'Sofa', distance_m: 2.5, target: sofa, enabled: false, reason: 'no_path' }),
  offer({ action_id: 'cuddle', label: 'Cuddle', prop_label: 'Sofa', distance_m: 2.5, target: sofa,
    required_partner: true, participants: 2, available_targets: [
      { partner: 'Kira', enabled: true, reason: '' },
      { partner: 'Ben', enabled: false, reason: 'slot_occupied' },
      { partner: 'Ann', enabled: false, reason: 'self' }] }),
  offer({ action_id: 'sit', label: 'Sit', prop_label: 'Chair', distance_m: 1.0, target: target('chair', 'oak'),
    enabled: false, reason: 'slot_occupied' }),
  offer({ action_id: 'sit', label: 'Sit', prop_label: 'Bench', distance_m: 1.0, target: target('bench', 'pine') }),
  offer({ action_id: 'feast', label: 'Feast', prop_label: 'Table', distance_m: null, target: target('table', 'round'),
    participants: 3, candidates: ['Kira', 'Ben'] }),
];
const present = ['Mira', 'Kira', 'Ann'];

// [1]
assert.deepEqual(['sit', 'cuddle', 'feast'].map(id => offerKind(offers.find(o => o.action_id === id))),
  ['solo', 'pair', 'group']);

// [2]
const pieces = pieceNodes(offers);
assert.deepEqual(pieces.map(p => [p.label, p.distance_m]),
  [['Bench', 1.0], ['Chair', 1.0], ['Sofa', 2.5], ['Table', null]]);
assert.deepEqual(pieces[2].offers.map(o => o.label), ['Cuddle', 'Sit', 'Rest']);

// [3]
const partners = partnerNodes(offers, present, 'Ann');
assert.deepEqual(partners.map(p => p.name), ['Ben', 'Kira', 'Mira']);
assert.deepEqual(partners.map(p => p.entries.map(e => [e.offer.label, e.enabled, e.reason])),
  [[['Cuddle', false, 'slot_occupied']], [['Cuddle', true, '']], []]);
console.log('PASS action tree folding');

// [4]
const textNodes = html => html.replace(/<[^>]*>/g, '');
const render = (Component, props) => renderToStaticMarkup(React.createElement(I18nProvider, null, React.createElement(Component, props)));
globalThis.localStorage = { getItem: () => JSON.stringify(['solo', 'furniture', 'partners', 'piece:x']), setItem() {} };
propApi.setPropActionHost(true);
propApi.publishHostedPropActions({ offers, state: { incoming: [], outgoing: [], current: [], recent_results: [] } });
const tree = render(ActionsTree, { avatar: 'Ann', present, interaction: null, onChanged() {} });
assert.equal(textNodes(tree), [
  '▸Independent actions0', 'No poses available.',
  '▸All furniture4', '▸Bench · 1.0 m1', '▸Chair · 1.0 m1', '▸Sofa · 2.5 m3', '▸Table1',
  '▸All potential partners3', '▸Ben1', '▸Kira1', '▸Mira0',
].join('').replace(/▸(Independent|All)/g, '▾$1'));
assert.match(tree, /class="player-actions-tree-node off"><button[^>]*aria-expanded="false"[^>]*>[\s\S]*?Chair · 1.0 m/);
assert.doesNotMatch(tree, /Cuddle|Feast|Ask/, 'a closed piece shows none of its actions');
assert.equal(render(ActionsTree, { avatar: '', present, interaction: null, onChanged() {} }), '');
console.log('PASS action tree rendering');

// [10]
const pairs = { blocked: '', poses: ['hug', 'bow'].map(key => ({ key, kind: key, label: key })) };
const keysWith = (options, name) => posesWith(options, name).map(pose => pose.key);
assert.deepEqual([keysWith({ ...pairs, not_offered: { Kira: ['bow'] } }, 'Kira'), keysWith({ ...pairs, not_offered: { Kira: ['bow'] } }, 'Ben'),
  keysWith(pairs, 'Kira')], [['hug'], ['hug', 'bow'], ['hug', 'bow']]);
assert.deepEqual(['Kira', 'Ben'].map(name => hasPairActions({ ...pairs, not_offered: { Kira: ['hug', 'bow'] } }, [{ name }])), [false, true]);
console.log('PASS poses for one partner');

// [6]
const feast = offers.find(o => o.action_id === 'feast');
const circle = offer({ action_id: 'circle', label: 'Circle', prop_label: 'Table', distance_m: null,
  target: target('table', 'round'), participants: 5, candidates: ['Ben', 'Mira', 'Kira'] });
assert.equal(GROUP_MIN_OTHERS, 2);
assert.deepEqual([1, 2, 3].map(n => groupFit(feast, n)), ['too_few', 'fits', 'too_many']);
assert.deepEqual([2, 3, 4, 5].map(n => groupFit(circle, n)), ['fits', 'fits', 'fits', 'too_many']);
assert.deepEqual(groupPickRange([feast, circle]), { fewest: 2, most: 3, candidates: ['Kira', 'Ben', 'Mira'] });
assert.deepEqual(groupPickRange([feast]), { fewest: 2, most: 2, candidates: ['Kira', 'Ben'] });
assert.equal(groupPickRange([{ ...circle, candidates: ['Ben'] }]).most, 1);
const table = pieceNodes([...offers, circle]).find(p => p.label === 'Table');
assert.deepEqual(Object.entries(pieceGroups(table)).map(([k, v]) => [k, v.map(o => o.label)]),
  [['single', []], ['group', ['Circle', 'Feast']]]);
assert.deepEqual(pieceGroups(pieces[2]).single.map(o => o.label), ['Cuddle', 'Sit', 'Rest']);
assert.deepEqual(pieceGroups(pieces[2]).group, []);
console.log('PASS group size and the per-piece group node');

// [7]
const leaderState = { skill: 'invite_to_party', capabilities: ['invite_to_party'],
  party: { role: 'leader', leader: 'Ann', members: ['Kira'] } };
assert.deepEqual(partyInviteVerdict('Ben', leaderState), { reason: '', name: 'Ben' });
assert.deepEqual(partyInviteVerdict('Kira', leaderState), { reason: '{name} is already in your party.', name: 'Kira' });
assert.equal(partyInviteVerdict('Ben', { ...leaderState, skill: '' }), null);
assert.equal(partyInviteVerdict('Ben', null), null);
assert.equal(partyInviteVerdict('Ben', { ...leaderState, capabilities: [] }), null);
assert.deepEqual(partyInviteVerdict('Ben', { skill: 'invite_to_party', capabilities: [],
  party: { role: 'follower', leader: 'Zoe', members: ['Ann'] } }),
  { reason: "You are travelling in {name}'s party and cannot invite anyone.", name: 'Zoe' });
assert.deepEqual(partyInviteVerdict('Ben', { ...leaderState, blocks: { invite_to_party: 'Not now.' } }),
  { reason: 'Not now.', name: 'Ben' });
const invitable = textNodes(render(ActionsTree, { avatar: 'Ann', present, interaction: null,
  partyInvite: leaderState, onChanged() {} }));
assert.ok(invitable.endsWith('All potential partners3▸Ben2▸Kira2▸Mira1'), invitable);
console.log('PASS invite to party verdicts and counts');

// [8]
const ident = s => s;
assert.equal(freePoseHint('Kira', ['Kira'], '', ident), 'Busy with someone else');
assert.equal(freePoseHint('Kira', ['Kira'], 'Not now.', ident), 'Busy with someone else');
assert.equal(freePoseHint('Ben', ['Kira'], '', ident), '');
assert.equal(freePoseHint('Ben', ['Kira'], 'Not now.', ident), 'Not now.');
assert.equal(freePoseHint('Kira', undefined, '', ident), '');
console.log('PASS free pair poses greyed for a busy partner');

// [9]
const waitingState = { ...leaderState, sent: [{ invite_id: 'pinv_1', invitee: 'Ben', created_at: '' }] };
assert.deepEqual(partyInviteVerdict('Ben', waitingState), { reason: '', name: 'Ben', waiting: 'pinv_1' });
assert.deepEqual(partyInviteVerdict('Ben', { ...waitingState, blocks: { invite_to_party: 'Not now.' } }),
  { reason: '', name: 'Ben', waiting: 'pinv_1' });
assert.deepEqual(partyInviteVerdict('Ben', { ...waitingState, capabilities: [],
  party: { role: 'follower', leader: 'Zoe', members: ['Ann'] } }), { reason: '', name: 'Ben', waiting: 'pinv_1' });
assert.deepEqual(partyInviteVerdict('Mira', waitingState), { reason: '', name: 'Mira' });
assert.equal(partyInviteVerdict('Ben', { ...waitingState, skill: '' }), null);
const waiting = textNodes(render(ActionsTree, { avatar: 'Ann', present, interaction: null,
  partyInvite: waitingState, onChanged() {} }));
assert.ok(waiting.endsWith('All potential partners3▸Ben2▸Kira2▸Mira1'), waiting);
console.log('PASS open invitation waits with take back');

// [5]
assert.equal(render(PropActionsPanel, { showOffers: false }), '', 'offers alone: nothing in the chat');
const run = { execution_id: 'run-1', action_id: 'sit', definition_revision: 'r1', target: sofa, actor: 'Ann', members: [],
  viewer: 'Ann', status: 'active', phase: '', phase_label: '', reason: '', label: 'Sit',
  roles: { clip: {}, access: {} }, can_respond: false, can_cancel: true };
propApi.publishHostedPropActions({ offers, state: { incoming: [], outgoing: [], current: [run], recent_results: [] } });
const chat = render(PropActionsPanel, { showOffers: false });
assert.match(chat, /Sit · Active/);
assert.match(chat, />Stop<\/button>/);
assert.doesNotMatch(chat, /With Kira|player-prop-offers/);
propApi.publishHostedPropActions(null);
propApi.setPropActionHost(false);
console.log('PASS chat keeps only the running rows');
