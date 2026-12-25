"""P3 effective motion in isolated worlds.

Usage: .venv/bin/python scripts/smoke_extension_rig_p3.py

Hand derivation (E4): occupied underwear_top with empty covers (.5) and
outer full coverage (.8) multiply .5*.8=.4; mirrors
count once and hidden layers still count. Partial .6 yields 1-(1-.6)/2=.8.
No pieces and blank text gives factor1; nonblank text with declared free-text
gain .25 gives factor.25, while item pieces still give their product. Package gravity .35 stays .35 with character m=2;
the solver subtracts baked gravity after multiplying current gravity by m.
World gain .6, attribute gain multiplier .5 yield .3; frequency 2.2*2=4.4.
Manual gain .9/frequency 3 replace those; clothing .3*.8=.24 gives final .216,
and the same product scales translate .3 -> .072 and spill .2 -> .048 and
makes frequency 3/sqrt(.24) (docs/plugins.md, clothing product); no lift
default is declared, so gravity .2 and sag 60 stay.
Physics-only declarations and profiles leave geometry fingerprints unchanged.
World gain .6 replaces 1 for its group only. Revisions track inputs even
when a zero gain masks a changed multiplier; identical reads stay stable.
These checks catch omitted layers, visual filtering, duplicate mirrors,
lost item fields, wrong config scope, and hashes of only effective output.
"""
import copy
import json
import os
import sys
import tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.core import paths


def check(ok, label):
    assert ok, label
    print('PASS', label)


def main():
    with tempfile.TemporaryDirectory(prefix='extension-p3-') as tmp:
        root = Path(tmp)
        paths.init(root / 'a')
        paths.init_instance(root / 'instance')
        os.environ['ANIMATION_CLIPS_DIR'] = str(root / 'clips')
        os.environ['ANIMATION_RIG_FILE'] = str(root / 'rig.fbx')
        from app.core import db, config, config_admin, config_scope
        db.init_schema()
        paths.get_config_path().write_text(json.dumps({
            'packages': {'enabled': 'sample'},
        }))
        config.load(paths.get_config_path(), instance_path=root / 'instance/config.json')
        from app.plugins.loader import discover_packages
        from app.plugins import registry
        import yaml
        plugins = root / 'plugins'
        package = plugins / 'sample'
        package.mkdir(parents=True)
        rig = {'id': 'sample_group', 'op': 'pair_protrusion',
               'chains': [[{'bone': 'SampleBone', 'parent': 'Hips'}]],
               'attribute_profiles': {'response': {'fast': {'freq_hz': 2, 'gravity': 3, 'gain': .5}}}}
        (package / 'plugin.yaml').write_text(yaml.safe_dump({
            'name': 'Sample', 'apply_to': '*', 'body_slots': [
                {'id': 'sample_slot', 'attributes': {'response': {'type': 'str'}}, 'covered_by': ['underwear_top', 'underwear_bottom'], 'rigs': [rig]},
                {'id': 'other_slot', 'attributes': {'response': {'type': 'str'}}, 'rigs': [{**rig, 'id': 'other_group',
                    'chains': [[{'bone': 'OtherBone', 'parent': 'Hips'}]]}]}]}))
        discover_packages(plugins, force=True)
        from app.models import inventory
        from app.core.extension_rig import motion_payload
        def item(iid, slots, factor, partial=False):
            return inventory.add_item(iid, category='outfit_piece', item_id=iid,
                outfit_piece={'slots': slots, 'motion_damping': factor,
                              'partially_covers' if partial else 'covers': ['underwear_top']})
        a = item('p3_a', ['top', 'bottom'], .5)
        check(a['outfit_piece'].get('motion_damping') == .5, 'create keeps damping')
        for bad_factor in (-.1, 1.1, float('nan'), True):
            try:
                item('p3_invalid', ['top'], bad_factor)
            except ValueError:
                pass
            else:
                raise AssertionError('invalid item damping accepted')
        check(True, 'item damping ranges')
        b = item('p3_b', ['outer'], .8)
        profile = {'template': 'human-default', 'equipped_pieces': {'top': a['id'], 'bottom': a['id'], 'outer': b['id']}}
        def motion(p=None):
            return motion_payload('sample', profile if p is None else p)
        def gain(p=None):
            return motion(p)['groups']['sample_group']['gain']
        check(abs(gain()-.4) < 1e-12, 'distinct covers .5 x .8; mirror once; hidden layer counts')
        check(gain({**profile, 'equipped_pieces': {'top': a['id'], 'bottom': a['id']}}) == .5, 'mirror once')
        occupied = inventory.add_item('occupied', category='outfit_piece', item_id='p3_occupied',
            outfit_piece={'slots': ['underwear_top'], 'motion_damping': .5,
                          'partially_covers': ['underwear_bottom']})
        check(occupied['outfit_piece']['covers'] == [], 'occupied fixture has empty covers')
        check(abs(gain({**profile, 'equipped_pieces': {
            'underwear_top': occupied['id'], 'outer': b['id']}}) - .4) < 1e-12,
            'occupied full beats partial; .5 x .8 gives .4')
        occupied_profile = {**profile, 'equipped_pieces': {'underwear_top': occupied['id']}}
        check(gain(occupied_profile) == .5, 'occupied snapshot warmed')
        check(inventory.delete_item(occupied['id']), 'delete occupied fixture')
        check(gain(occupied_profile) == 1, 'item deletion invalidates snapshot')
        from app.routes.inventory import _create_item_route_sync, _update_item_route_sync
        from fastapi import HTTPException
        for bad in (2, True, 'x'):
            for adapter in (
                lambda: _create_item_route_sync({'name': 'invalid', 'category': 'outfit_piece',
                    'outfit_piece': {'slots': ['top'], 'motion_damping': bad}}),
                lambda: _update_item_route_sync(a['id'], {
                    'base_revision': inventory.item_revision(inventory.get_item(a['id'])), 'outfit_piece': {
                    **a['outfit_piece'], 'motion_damping': bad}}),
            ):
                try:
                    adapter()
                except HTTPException as exc:
                    check(exc.status_code == 400, 'HTTP adapter rejects invalid damping')
                else:
                    raise AssertionError('HTTP adapter accepted invalid damping')
        c = item('p3_c', ['legs'], .6, True)
        check(gain({**profile, 'equipped_pieces': {'legs': c['id']}}) == .8, 'partial cover .6 gives .8')
        check(gain({'template': 'human-default', 'outfit_description': 'plain outfit'}) == 1, 'free text no damping')
        # With no pieces, nonblank text contributes k=.25; absent/blank text k=1.
        registry.get_package('sample').body_slots[0].rigs[0].freetext_clothing_gain = .25
        bare_text = {'template': 'human-default', 'equipped_pieces': {}}
        for field in ('outfit_description', 'outfit_worn'):
            check(gain({**bare_text, field: 'plain outfit'}) == .25, 'free text gain ' + field)
            check(gain({**bare_text, field: '  '}) == 1, 'blank free text ' + field)
        check(gain({**profile, 'outfit_description': 'plain outfit'}) == .4, 'pieces take precedence over free text')
        check(motion_payload('sample', {**bare_text, 'outfit_worn': 'plain outfit'}, apply_clothing=False)['groups']['sample_group']['gain'] == 1,
              'editor bypasses free text clothing')
        check(gain({**bare_text, 'outfit_worn': 'plain outfit', 'equipped_pieces': {'top': 'missing'}}) == .25, 'missing item is not a worn piece')
        registry.get_package('sample').body_slots[0].rigs[0].freetext_clothing_gain = 1
        from app.models.character import save_character_profile, get_character_profile
        from app.core.character_ops import apply_profile_update
        from fastapi import HTTPException
        check(save_character_profile('sample', profile, create_new=True), 'profile fixture')
        for bad_scale in (-1, 4, float('nan'), True):
            try:
                apply_profile_update('sample', {'fields': {'motion_gravity_scale': bad_scale}})
            except HTTPException as e:
                check(e.status_code == 400, 'character range rejected')
            else:
                raise AssertionError('invalid character scale accepted')
        apply_profile_update('sample', {'fields': {'motion_gravity_scale': 2}})
        check(get_character_profile('sample')['motion_gravity_scale'] == 2, 'character field round trip')
        from unittest.mock import patch
        with patch.object(inventory, '_load_items', wraps=inventory._load_items) as reads, \
                patch.object(inventory, '_load_shared_items', wraps=inventory._load_shared_items) as shared_reads:
            inventory.update_item(a['id'], {'name': 'counted'})
            reads.reset_mock()
            shared_reads.reset_mock()
            motion()
            motion_payload('second', profile)
            first_reads = reads.call_count
            first_shared_reads = shared_reads.call_count
            motion()
            motion_payload('second', profile)
            check(first_reads > 0 and reads.call_count == first_reads
                  and first_shared_reads == 1 and shared_reads.call_count == first_shared_reads,
                  'two unchanged polls: second poll has zero new item reads')
        with patch('app.core.extension_rig.rig_groups_for', return_value=[]), \
                patch.object(inventory, '_load_items', side_effect=AssertionError('unexpected read')):
            check(motion()['groups'] == {}, 'no applicable groups skips item reads')
        shared_file = root / 'shared-items.json'
        shared_file.write_text(json.dumps({'items': [{'id': 'shared_fixture', 'category': 'outfit_piece',
            'outfit_piece': {'slots': ['underwear_top'], 'motion_damping': .5}}]}))
        shared_profile = {**profile, 'equipped_pieces': {'underwear_top': 'shared_fixture'}}
        with patch.object(inventory, '_get_shared_items_file', return_value=shared_file):
            check(gain(shared_profile) == .5, 'shared snapshot resolves item')
            before_shared = motion(shared_profile)
            inventory.update_item('shared_fixture', {'outfit_piece': {
                'slots': ['underwear_top'], 'motion_damping': .4}})
            check(gain(shared_profile) == .4 and motion(shared_profile)['rev'] != before_shared['rev'],
                  'shared item edit invalidates snapshot and revision')
            shared_file.write_text(json.dumps({'items': [{'id': 'shared_fixture', 'category': 'outfit_piece',
                'outfit_piece': {'slots': ['underwear_top'], 'motion_damping': .25}}]}))
            check(gain(shared_profile) == .25, 'shared file reload invalidates snapshot')
        baseline = motion()
        check(motion() == baseline, 'stable reads')
        # Omitted floor inherits effective squash_min; attribute .5 scales .6 to .3.
        from app.plugins.registry import RigSpec
        from dataclasses import asdict
        from unittest.mock import patch
        from app.core import extension_rig
        profiled = asdict(RigSpec.parse({**rig, 'stretch': .4, 'spread': .4,
            'attribute_profiles': {'response': {'fast': {'flatten_floor': .5, 'stretch': 2, 'spread': 2}}}}))
        with patch.object(extension_rig, 'rig_groups_for', return_value=[profiled]):
            resolved = motion_payload('sample', {**profile, 'body_slots': {'sample_slot': {'response': 'fast'}}}, apply_clothing=False, apply_states=False)['groups']['sample_group']
            check(abs(resolved['flatten_floor']-.3)<1e-12 and abs(resolved['stretch']-.8)<1e-12 and abs(resolved['spread']-.8)<1e-12, 'attribute floor .6*.5=.3, stretch .4*2=.8')
            resolved = motion_payload('sample', {**profile, 'model3d_opts': {'extension_motion': {'sample_group': {'squash': [.2,1.45]}}}}, apply_clothing=False, apply_states=False)['groups']['sample_group']
            check(resolved['flatten_floor']==.2, 'omitted floor follows effective squash_min server-side')
        # Raw values beat world/profile layers, then b=1.25 and w=.8:
        # gain=.6*1.25=.75, max=20*1.25=25, freq=4/sqrt(1.25),
        # zeta=.5/sqrt(1.25), gravity=2*.8=1.6, sag=5*.8=4,
        # spill_max=30*.8=24, flatten=.5*.8=.4, translate=.6*.8=.48.
        slider_profile = {**profile, 'body_slots': {'sample_slot': {'response': 'fast'}},
            'model3d_opts': {'extension_motion': {'sample_group': {
                'bounce': 1.25, 'weight': .8, 'gain': .6, 'max_deg': 20,
                'freq_hz': 4, 'zeta': .5, 'gravity': 2, 'sag_max_deg': 5,
                'spill_max_deg': 30, 'spread': .3, 'stretch': .5, 'flatten_floor': .15, 'flatten': .5, 'translate': .6, 'head_sag': .3}}}}
        effective = motion_payload('sample', slider_profile, apply_clothing=False, apply_states=False)['groups']['sample_group']
        expected = {'gain': .75, 'max_deg': 25, 'freq_hz': 4 / 1.25 ** .5,
                    'zeta': .5 / 1.25 ** .5, 'gravity': 1.6, 'sag_max_deg': 4,
                    'spill_max_deg': 24, 'spread': .3, 'stretch': .4, 'flatten_floor': .15, 'flatten': .4, 'translate': .48, 'head_sag': .3}
        check(all(abs(effective[key] - value) < 1e-12 for key, value in expected.items()),
              'raw then bounce/weight: ' + json.dumps(expected, sort_keys=True))
        check(abs(motion(slider_profile)['groups']['sample_group']['gain'] - .75 * .4) < 1e-12,
              'clothing follows bounce: .75*.4=.3')
        from app.core.extension_rig import validate_motion_overrides
        validate_motion_overrides({'groups': slider_profile['model3d_opts']['extension_motion']}, character=True)
        for key, bad in [('bounce', .49), ('weight', 1.51), ('bounce', True), ('weight', float('nan')),
                         ('spill_max_deg', 181), ('head_sag', 1.1), ('stretch', 1.1), ('stretch', True), ('spread', -.1), ('spread', 1.1), ('spread', True), ('spread', float('nan')), ('flatten_floor', -.1), ('flatten_floor', float('nan'))]:
            try:
                validate_motion_overrides({'groups': {'sample_group': {key: bad}}}, character=True)
            except ValueError:
                pass
            else:
                raise AssertionError('invalid slider/new field accepted')
        check(True, 'slider/new field validation rejects bounds, bool and NaN')
        from app.plugins.registry import RigSpec
        fallback = RigSpec.parse({'id': 'fallback', 'op': 'test', 'sag_max_deg': 5,
                                  'chains': [[{'bone': 'FallbackBone', 'parent': 'Hips'}]]})
        check(fallback.spill_max_deg == 5 and fallback.head_sag == 1, 'server defaults spill_max=sag and head_sag=1')

        changed = copy.deepcopy(profile)
        changed['equipped_pieces'].pop('outer')
        check(motion(changed)['rev'] != baseline['rev'], 'equipment changes revision')
        changed['motion_gravity_scale'] = 2
        check(motion(changed)['groups']['sample_group']['gravity'] == .35 and motion(changed)['groups']['sample_group']['gravity_scale'] == 2, 'character multiplier stays separate')
        check(motion(changed)['rev'] != motion({**changed, 'motion_gravity_scale': 1})['rev'], 'character changes revision')
        inventory.update_item(a['id'], {'outfit_piece': {**a['outfit_piece'], 'motion_damping': .3}})
        check(inventory.get_item(a['id'])['outfit_piece']['motion_damping'] == .3, 'update keeps damping')
        check(motion()['rev'] != baseline['rev'], 'item damping changes revision')
        before = motion()
        inventory.update_item(a['id'], {'outfit_piece': {**a['outfit_piece'], 'motion_damping': .3, 'covers': ['underwear_bottom']}})
        check(motion()['rev'] != before['rev'], 'item covers changes revision even equal output')
        from app.core import model3d, worldmap_payload
        from app.models.character import set_character_pos
        from app.routes.world_settings import get_extension_motion
        set_character_pos('sample', 0, 0)
        check(save_character_profile('second', profile, create_new=True), 'second poll character fixture')
        set_character_pos('second', 0, 0)
        def world_row():
            return next(row for row in worldmap_payload.build_worldmap_payload(show_all=True)['characters']
                        if row['name'] == 'sample')
        from scripts.smoke_extension_rig_p0 import glb
        from app.core.rig_contract import BASE_JOINT_NAMES
        # The served mesh is the PLAIN BODY model3d/<base signature>.glb: 'sample' is a humanoid (template
        # human-default), so it is on the base-body pipeline, where (Ruling A119, 0601436ce) only the worn outfit's
        # model built as the figure delivered now is served, else the newest plain body ("base") — never a stored
        # model of some other combination, which the former fixture (p3_example.glb, served as "nearest") was.
        from app.core import base_body, glb_delivery
        glb_delivery.delivery_path = lambda path, source=None: path  # no meshopt (Blender) thread past teardown
        mesh = model3d.get_model3d_dir('sample') / f"{base_body.base_signature('sample')}.glb"
        mesh.parent.mkdir(parents=True, exist_ok=True)
        mesh.write_bytes(glb(['mixamorig:' + name for name in BASE_JOINT_NAMES]))
        mesh.with_suffix('.json').write_text(json.dumps({'rig': 'mixamo', 'base': True}))
        from app.core.motion_item_cache import invalidate
        invalidate()
        with patch.object(inventory, '_load_items', wraps=inventory._load_items) as reads:
            old_row = world_row()
            first_reads = reads.call_count
            world_row()
            check(first_reads > 0 and reads.call_count == first_reads,
                  'worldmap second poll has zero new item reads')
        check(bool(old_row.get('model_sig')) and bool(old_row.get('model_rev')), 'real mesh fixture served')
        check(model3d.find_model3d_serving('sample') == (mesh, 'base'), 'the plain body is the served mesh (A119)')
        old_info = model3d.get_model3d_info('sample')
        check(old_row['motion'] == old_info['motion'], 'worldmap and model metadata parity')
        declared = get_extension_motion()['groups']
        check(next(g for g in declared if g['id'] == 'sample_group')['defaults']['gain'] == 1,
              'Setup read endpoint returns package defaults')
        values = config_admin.layer_part('world')
        values['extension_motion'] = {'groups': {'sample_group': {'gain': .6, 'spill': .5, 'translate': .6, 'axis_gain': [.5, 1, .15], 'straighten_deg': 60, 'freetext_clothing_gain': .25}}}
        config_admin.save_layer('world', values)
        bare = {'template': 'human-default'}
        check(gain(bare) == .6 and motion(bare)['groups']['other_group']['gain'] == 1, 'world override group only')
        check(motion(bare)['groups']['sample_group']['straighten_deg'] == 60 and gain({**bare, 'outfit_worn': 'plain outfit'}) == .15, 'world straightening/free text overrides')
        check(motion(bare)['groups']['sample_group']['spill'] == .5, 'world spill override')
        check(motion(bare)['groups']['sample_group']['translate'] == .6, 'world translation override')
        check(motion(bare)['groups']['sample_group']['axis_gain'] == [.5, 1, .15]
              and motion(bare)['groups']['other_group']['axis_gain'] == [1, 1, 1],
              'world axis_gain round trip and group isolation')
        check(config_admin.layer_part('world')['extension_motion']['groups']['sample_group']['axis_gain'] == [.5, 1, .15],
              'world axis_gain persisted')
        from app.core.extension_rig import extension_metadata, rig_groups_for, extension_rig_fingerprint
        attributed = {**bare, 'body_slots': {'sample_slot': {'response': 'fast'}}}
        profiled = motion(attributed)['groups']['sample_group']
        check(profiled['freq_hz'] == 4.4 and abs(profiled['gravity'] - 1.05) < 1e-12
              and profiled['gain'] == .3 and profiled['axis_gain'] == [.5, 1, .15], 'attribute profiles multiply after world overrides')
        unknown = {**bare, 'body_slots': {'sample_slot': {'response': 'unknown'}}}
        check(motion(unknown)['groups'] == motion(bare)['groups'], 'unknown attribute value ignored')
        declarations = rig_groups_for('sample', bare)
        physics = copy.deepcopy(declarations)
        physics[0].update(axis_gain=[.5, 1, .15], flatten=.7, sag_max_deg=50, spill_max_deg=30, head_sag=.3, attribute_profiles={'response': {'fast': {'gain': .2}}})
        check(extension_rig_fingerprint(physics) == extension_rig_fingerprint(declarations),
              'physics-only declaration keeps mesh fingerprint')
        from app.routes import characters as characters_route

        def motion_groups(overrides):
            """The panel's save that leaves exactly ``overrides``: a stored field it does not name goes back to null."""
            kept = model3d.get_model3d_options('sample')['extension_motion']
            return {group: {'motion': {**dict.fromkeys(kept.get(group, {})), **overrides.get(group, {})}}
                    for group in {**kept, **overrides}}

        def save_motion(overrides):
            return characters_route.save_character_model3d_extension_settings(
                'sample', characters_route.ExtensionSettingsRequest(groups=motion_groups(overrides)), {})
        stored = get_character_profile('sample')
        stored['body_slots'] = attributed['body_slots']
        check(save_character_profile('sample', stored), 'attribute profile stored')
        fp = extension_metadata('sample')['fingerprint']
        rev = motion_payload('sample')['rev']
        overrides = {'sample_group': {'freq_hz': 3, 'gain': .9, 'gravity': .2,
                                      'flatten': .4, 'spill': .2, 'translate': .3, 'sag_max_deg': 60, 'axis_gain': [.2, .8, .3], 'straighten_deg': 30, 'freetext_clothing_gain': .5}}
        from fastapi import FastAPI
        from scripts.smoke_extension_rig_p1 import run_async
        import httpx
        from app.core.auth_dependency import require_admin
        route_app = FastAPI()
        route_app.include_router(characters_route.router)
        route_app.dependency_overrides[require_admin] = lambda: {'role': 'admin'}
        async def post_motion():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=route_app), base_url='http://test') as client:
                return await client.post('/characters/sample/model3d/extension-settings',
                                         json={'groups': motion_groups(overrides)})
        posted = run_async(post_motion())
        check(posted.status_code == 200, 'manual physics async HTTP route')
        response = posted.json()
        check(response['options']['extension_motion'] == overrides, 'manual physics route round trip')
        effective = motion_payload('sample')['groups']['sample_group']
        check(effective['straighten_deg'] == 30 and effective['freetext_clothing_gain'] == .5, 'character new fields round trip')
        check(abs(effective['freq_hz'] - 3 / .24 ** .5) < 1e-12 and effective['gravity'] == .2
              and abs(effective['gain'] - .216) < 1e-12 and effective['flatten'] == .4
              and abs(effective['translate'] - .072) < 1e-12 and abs(effective['spill'] - .048) < 1e-12
              and effective['sag_max_deg'] == 60
              and effective['axis_gain'] == [.2, .8, .3],
              'manual override beats attribute profile; clothing applies last')
        check(motion_payload('sample', apply_clothing=False)['groups']['sample_group']['gain'] == .9,
              'editor reads gain before clothing damping')
        check(motion_payload('sample')['rev'] != rev and extension_metadata('sample')['fingerprint'] == fp,
              'character physics changes revision, not fingerprint')
        masked = copy.deepcopy(get_character_profile('sample'))
        masked['body_slots']['sample_slot']['response'] = 'unknown'
        check(motion_payload('sample', masked)['groups'] == motion_payload('sample')['groups']
              and motion_payload('sample', masked)['rev'] != motion_payload('sample')['rev'],
              'revision tracks attribute changes masked by absolute overrides')
        slider_overrides = slider_profile['model3d_opts']['extension_motion']
        saved_sliders = save_motion(slider_overrides)
        check(saved_sliders['options']['extension_motion'] == slider_overrides,
              'HTTP slider/new field storage round trip')
        check(extension_metadata('sample')['fingerprint'] == fp, 'sliders leave mesh fingerprint unchanged')
        draft_defaults = model3d.get_model3d_info('sample')['motion_defaults']['sample_group']
        check(abs(draft_defaults['gain'] - .3) < 1e-12 and draft_defaults['freq_hz'] == 4.4,
              'editor defaults precede raw overrides and sliders')
        save_motion(overrides)
        for bad in ({'translate': -1}, {'translate': 2}, {'translate': True}, {'translate': float('nan')}, {'axis_gain': [1, 1]}, {'axis_gain': [1, 1, -1]}, {'axis_gain': [False, 1, 1]}, {'gain': True}, {'flatten': -1}, {'flatten': 2}, {'sag_max_deg': 181},
                    {'sag_max_deg': float('nan')}, {'spill_max_deg': 181}, {'head_sag': -1}, {'bounce': .49}, {'weight': 1.51}, {'bounce': True}, {'unknown': 1}):
            try:
                save_motion({'sample_group': bad})
            except HTTPException as exc:
                check(exc.status_code == 400, 'manual physics validation')
            else:
                raise AssertionError('invalid manual physics accepted')
        save_motion({})
        restored = get_character_profile('sample')
        restored.pop('body_slots', None)
        check(save_character_profile('sample', restored), 'reset restores profile fixture')
        check(model3d.get_model3d_options('sample')['extension_motion'] == {}, 'manual Reset removes overrides')

        spill_rev = motion(bare)['rev']
        spill_values = copy.deepcopy(values)
        spill_values['extension_motion']['groups']['sample_group']['spill'] = 0
        config_admin.save_layer('world', spill_values)
        check(motion(bare)['rev'] != spill_rev, 'spill alone changes revision')
        config_admin.save_layer('world', values)
        check(motion()['rev'] != before['rev'], 'world changes revision')
        new_row = world_row()
        new_info = model3d.get_model3d_info('sample')
        check(new_row['motion'] == new_info['motion'] and new_row['motion']['rev'] != old_row['motion']['rev'],
              'effective worldmap and model metadata update together')
        check((new_row.get('model_sig'), new_row.get('model_rev')) ==
              (old_row.get('model_sig'), old_row.get('model_rev')) and new_info['signature'] == old_info['signature'],
              'world motion change keeps mesh identities')
        check(config_scope.scope_of('extension_motion.groups.sample_group.gain') == 'world', 'world scope')
        try:
            config_admin.save_layer('instance', {'extension_motion': values['extension_motion']})
        except config_admin.LayerSaveError:
            check(True, 'instance write rejected')
        else:
            raise AssertionError('instance accepted world settings')
        for bad in ({'translate': -1}, {'translate': 2}, {'translate': True}, {'translate': float('nan')}, {'axis_gain': [1, 1]}, {'axis_gain': [1, True, 1]}, {'axis_gain': [1, 1, 1.1]}, {'axis_gain': [1, float('nan'), 1]}, {'flatten': -0.1}, {'flatten': 1.1}, {'sag_max_deg': 181}, {'spill': -0.1}, {'spill': 1.1}, {'spill': float('nan')}, {'freq_hz': 0}, {'gain': 2}, {'squash': [1.1, 2]}, {'gravity': float('nan')}):
            try:
                invalid_values = copy.deepcopy(values)
                invalid_values['extension_motion']['groups']['sample_group'].update(bad)
                config_admin.save_layer('world', invalid_values)
            except config_admin.LayerSaveError:
                pass
            else:
                raise AssertionError('accepted invalid override')
        check(True, 'override ranges')
        before = motion()
        registry.get_package('sample').body_slots[0].rigs[0].params['version'] = 2
        check(motion()['rev'] != before['rev'], 'package declaration changes revision')
        for connection in db._connections.values():
            connection.close()
        db._connections.clear()
        paths.init(root / 'b')
        db.init_schema()
        config.load(paths.get_config_path(), instance_path=root / 'instance/config.json')
        check(gain(bare) == 1, 'second world isolated')
        check(gain(profile) == 1, 'world switch drops item snapshot')
        for connection in db._connections.values():
            connection.close()
        db._connections.clear()
        paths.init(root / 'a')
        config.load(paths.get_config_path(), instance_path=root / 'instance/config.json')
        check(gain(bare) == .6, 'first world override persists')
        print('P3 smoke passed')


if __name__ == '__main__':
    main()
