#!/usr/bin/env python3
"""Smoke: whoever saves an object of the base in a variant without changing it makes no own version of it (app/core/variant_units.py DEFAULTS).

Usage: PYTHONPATH=$PWD ./.venv/bin/python scripts/smoke_variant_saved_unchanged.py

Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md § 4. A writer spells out the defaults of what it stores. So the rows of the base are stored bare here, as an older program
left them: only what an object cannot do without. The variant is made from that, and each kind is saved unchanged, once as its editor saves it (load, send all of it back) and once through World Dev
(one value changed and changed back, so that something is written). By hand: after every single save the lists of the tab Variant are empty - no own version, no conflict, nothing only here, nothing hidden.
Then the other way round: the base saves its rows, spelled out now, and the variant, bare, waits for nothing but takes nothing for a conflict.
A hologram, an effect, a stack and a backdrop building in their rough box are among them (the full hull is a job of Blender, and never one of a save that changes nothing), and what has no tool of
World Dev: poses, place types, transitions of clips, rules of stats, templates. Not saved here: the expressions, the other axis of the poses.
Then what does differ: each default changed to another value is an own version of that one field.
A MODEL THE SERVER BUILT is what it shows, not when it was built: each build gives its files new names. A sign, screen, hologram and effect changed and changed back (above), a run that did so and is discarded, and
one whose turn failed: the lists are empty; and when the base changes these texts afterwards, all four change and none is a conflict. B from before the variant noted what a model was built from, and with each field of a prop's light by itself, as it was stored once: empty as well after a start. By hand,
what does count: the sign turned by 90 degrees, the model of the lamp uploaded anew with the same bytes under another name: two own versions, of the files alone.
"""
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
import smoke_variant_sync as worlds  # noqa: E402
import smoke_world_dev_variant as first  # noqa: E402

check, HALL = worlds.check, worlds.HALL
PLAN = "another plan of a bare place"
NOTHING = {"conflict": [], "own": [], "only_here": [], "hidden": []}


# --- inside a world ----------------------------------------------------------------------------------------------------

def bare(root):
    """The town, and one more place whose rows hold nothing that is a default."""
    from app.core.db import transaction
    from app.core import build_export, paths, pose_catalog, props, template_preview, viaduct
    from app.models import inventory, quests, rules, scenery, terrain, world
    run = first.Run()
    said = [run("add_terrain_type", kind="moss", name="Moss", color="#335533"),
            run("set_building_style", style_id="demo_style", base="modern", changes={"name": "Demo"}),
            run("set_prop_light", prop_id="table", light={"color": "#ffcc88"}),
            run("set_prop_blocking", prop_id="table", blocks=True),
            run("place_world_prop", prop_id="table", x=600, z=60),
            run("place_light", light={"color": "#ffcc88"}, x=600, z=70),
            run("add_terrain_area", kind="grass", polygon=[[600, 0], [610, 0], [610, 10], [600, 10]]),
            run("add_terrain_area", kind="path", stroke={"points": [[620, 0], [640, 0]], "width_m": 2}),
            run("add_height_area", polygon=[[650, 0], [660, 0], [660, 10], [650, 10]], height_m=2),
            run("create_hologram", name="Ghost", source={"text": "HI"}, size_m=[1, 1]),
            run("create_effect", name="Line", effect="cable"),
            run("place_stack", x=600, z=200, columns=2, rows=1, levels=2, module="container20"),
            run("place_building", x=650, z=200, footprint=[8, 8], storeys=3, style="modern")]
    run.close()
    assert all(one[1] for one in said), [one for one in said if not one[1]]
    via = scenery.save_scenery({"kind": "viaduct", "spec": {"path": [[0, 90], [200, 90]], "deck_height_m": 6, "width_m": 5, "pillar_spacing_m": 20, "pillar_size_m": 1, "style": sorted(viaduct.STYLES)[0]}})["id"]
    scenery.save_scenery({"kind": "train_line", "spec": {"viaduct_id": via, "interval_s": 60, "length_cars": 2, "speed_mps": 15, "direction": "forward"}})
    square = [[-8, -8], [8, -8], [8, 8], [-8, 8]]
    window = {"edge": "N", "at": 0.5, "width_m": 1, "height_m": 1, "type": "window"}
    assert worlds.save({"id": "B", "name": "Bare", "pos_x": 700.0, "pos_z": 0.0, "map3d": {
        "facade_signs": [{"id": "fs_1", "prop_id": first.ids()["sign"], "edge": 0, "at": 0.5, "storey": 0}], "boundary": square, "boundary_openings": [{"edge": 0, "at": 0.5, "width_m": 2}], "outline": [[-6, -6], [6, -6], [6, 6], [-6, 6]], "hull_openings": [{**window, "edge": 1}]},
        "npc_slots": [{"role": "keeper"}],
        "rooms": [{"id": "__ground__", "name": "", "layout": {"props": [{"id": "g1", "prop_id": "lamp", "at": [7, 7]}], "lights": [{"id": "gl", "at": [5, 5], "color": "#ffcc88"}]}},
                  {"id": "b-1", "name": "Den", "ambience": {"tint": "#112233"}, "layout": {
                      "x": -5, "y": -5, "w": 6, "d": 4, "openings": [window],
                      "props": [{"id": "p1", "prop_id": "table", "at": [2, 2]}, {"id": "p2", "prop_id": "lamp", "at": [0, 0], "on": "p1"}, {"id": "p3", "prop_id": "table", "at": [4, 3], "cut_keep": 0.5}],
                      "markers": [{"id": "m1", "group": "seat", "at": [1, 1]}, {"id": "m2", "group": "seat", "at": [3, 1], "capacity": 2}],
                      "lights": [{"id": "l1", "at": [1, 1], "color": "#ffcc88"}, {"id": "l2", "at": [2, 1], "color": "#ffcc88", "kind": "spot"}]}}]})
    rules.add_rule({"id": "bare1", "type": "custom", "text": "be kind", "category": "world"})
    inventory.add_item("Bare thing"), quests.create_template(title="Bare quest")
    (paths.get_animation_clips_dir() / "sit_down.fbx").write_bytes(b"a clip")       # a transition needs the clip it plays
    pose_catalog.replace_world_entries("pose", {"demo_rest": {"prompt": "resting", "animation": "idle", "group": "stand"}, "demo_pair": {
        "prompt": "standing together", "animation": "idle", "group": "stand", "participants": 2, "places": 2}})
    pose_catalog.replace_world_groups({"demo_spot": {"label": "Spot"}})
    template_preview.save_template("tasks/consolidation_daily.md", template_preview.read_template("tasks/consolidation_daily.md")["content"] + "\nBe brief.")
    with transaction() as conn:
        conn.execute("INSERT INTO clip_transitions_world (from_pose, to_pose, kind, updated_at) VALUES ('walking', '@seat', 'sit_down', '')")
        conn.execute("INSERT INTO stat_overrides (scope, key, data, updated_at) VALUES ('stat', 'calm', ?, '')", (json.dumps({"key": "calm", "per_hour": 1, "rates": [{"condition": "stamina<10"}], "thresholds": [{"min": 5}]}),))
        for table, column in (("terrain_areas", "meta"), ("height_areas", "meta"), ("world_lights", "light"), ("items", "meta")):
            for ident, text in conn.execute(f"SELECT id, {column} FROM {table}").fetchall():
                kept = {key: value for key, value in json.loads(text or "{}").items() if key in ("color", "stroke", "label")}
                if "stroke" in kept:
                    kept["stroke"]["along"] = [{"model": "/assets/props/lamp/model"}]
                    kept.update(label="Way", npc_slots=[{"role": "guard"}], scatter=[{"model": "/assets/props/lamp/model"}])
                conn.execute(f"UPDATE {table} SET {column}=? WHERE id=?", (json.dumps(kept), ident))
        conn.execute("UPDATE rules SET meta=? WHERE id='bare1'", (json.dumps({"id": "bare1", "type": "custom", "text": "be kind", "category": "world"}),))
        conn.execute("INSERT INTO prompt_filters (id, condition, label) VALUES ('bare', '', 'Bare')")
    path = root / "props/table/sidecar.json"
    sidecar = json.loads(path.read_text())
    for variant in sidecar["model_variants"]:
        if variant.get("light"):
            variant["light"] = {"color": "#ffcc88"}
            variant["markers"] = [{"id": "a", "group": "seat", "at": [0.5, 0.5, 0.5]}, {"id": "b", "group": "seat", "at": [0.2, 0.5, 0.5], "capacity": 2}]
    path.write_text(json.dumps(sidecar))
    return build_export.write_export()["number"]


def apart():
    from app.core import variant_page, variant_sync
    lists = variant_page.to_decide(variant_sync.compare())
    return {change: [[row["kind"], row["id"], [value["field"] for value in row.get("values") or ()]] for row in rows] for change, rows in lists.items()}


def one_by_one(root, steps):
    """[name, what is apart after it and was not before] of each step; the first is None, before any."""
    out, seen = [], apart()
    out.append([None, seen])
    for name, step in steps:
        try:
            step()
        except Exception as e:  # noqa: BLE001 — that is what is asked
            out.append([name, repr(e)])
            continue
        now = apart()
        out.append([name, {change: [row for row in rows if row not in seen.get(change, [])] for change, rows in now.items()}])
        seen = now
    return out


def editor_steps():
    """What each editor sends when nothing was changed: all it loaded."""
    from app.core import (animation_clips, building_props, config_admin, config_scope, hull_styles, motion_props, pose_catalog, props, sign_props, stat_rules, template_preview, terrain_types,
                          walk_blockers, world_ops)
    from app.models import heightfield, inventory, quests, rules, scenery, terrain, world, world_lights, world_props
    from app.routes import admin_settings, poses
    building_props.request_full = lambda *args, **kwargs: []
    plain = lambda value: json.loads(json.dumps(value))  # noqa: E731 — over the wire
    steps = []

    def each(kind, rows, save, name="id"):
        steps.extend((f"{kind} {row[name]}", lambda row=row: save(plain(row))) for row in rows)
    each("place", world.list_locations(), lambda row: world_ops.update_location_with_extras(row["id"], row))
    each("terrain_type", terrain_types._world_types().values(), terrain_types.save_world_type, "kind")
    each("terrain_area", terrain.list_areas(), lambda row: terrain.save_area(row, must_exist=True))
    each("height_area", heightfield.list_height_areas(), lambda row: heightfield.save_height_area(row, must_exist=True))
    steps.append(("areas at once", lambda: (terrain.save_areas_bulk(plain(terrain.list_areas()), []), heightfield.save_height_areas_bulk(plain(heightfield.list_height_areas()), []))))
    each("world_prop", world_props.list_world_props(), lambda row: world_props.save_world_prop(row, must_exist=True))
    steps.append(("world props at once", lambda: world_props.save_world_props_bulk(plain(world_props.list_world_props()), [])))
    each("world_light", world_lights.list_world_lights(), lambda row: world_lights.save_world_light(row, must_exist=True))
    each("scenery", scenery.list_scenery(), lambda row: scenery.save_scenery(row, must_exist=True))
    each("rule", rules._load_world_rules(), lambda row: rules.update_rule(row["id"], row))
    each("item", [row for row in inventory.list_items() if row.get("name") in ("Bare thing", "Key")], lambda row: inventory.update_item(row["id"], row))
    each("quest", quests.list_templates(), lambda row: quests.update_template(row["id"], {key: row[key] for key in quests.EDITABLE_TEMPLATE_KEYS if key in row}, base_revision=row["revision"]))
    steps.append(("building_style", lambda: hull_styles.set_world_style("demo_style", plain(hull_styles.load_styles()["demo_style"]))))
    steps.append(("prompt_filter", lambda: admin_settings._prompt_filters_save_sync(None, {"id": "bare", "label": "Bare"})))
    steps.append(("walk bounds", lambda: walk_blockers.set_walk_bounds(plain(walk_blockers.get_walk_bounds()))))

    def prop(row):
        shown = props.list_variants(row["id"])
        stored = {variant["uid"]: variant for variant in props.read_sidecar(row["id"])["model_variants"]}
        fields = {key: row[key] for key in ("name", "category", "tags", "sway_factor", "mount", "slots") if row.get(key) is not None}
        patches = {uid: {key: (stored[uid] if key == "light" else variant).get(key) for key in ("light", "dims", "description", "ground_offset_m", "markers", "seasons")}
                   for uid, variant in zip(stored, shown)}
        assert props.bulk_update(row["id"], plain(fields), plain(patches), base_revision=props.get_prop(row["id"])["revision"])
    each("prop", props.list_props(read_only=True), prop)
    known = first.ids()
    steps.append(("a sign", lambda: sign_props.store(known["sign"], 0, sign_props.check_spec(plain(sign_props.signs(known["sign"])[0])))))
    for kind in ("screen", "hologram", "effect"):
        ident = next(prop["id"] for prop in props.list_props(read_only=True) if (motion_props.of_prop(prop["id"]) or [""])[0] == kind)
        steps.append((f"a {kind}", lambda kind=kind, ident=ident: motion_props.store(ident, kind, motion_props.CHECK[kind](plain(motion_props.of_prop(ident)[1])))))
    for found in building_props.placed():
        row = found["row"]
        shown = {**{key: row.get(key) for key in ("x", "z", "yaw_deg", "blocks")}, **(row.get("building") or {}), "spec": found["spec"]}
        steps.append((f"building {found['spec']['kind']}", lambda row=row, shown=shown: building_props.save(plain(shown), row["id"])))
    for row in poses.list_entries("pose", {})["entries"]:
        if row["store"] == "world":
            steps.append((f"pose {row['key']}", lambda row=row: poses._update_entry_sync(row["key"], "pose", {}, plain(row))))
    steps.append(("place types", lambda: pose_catalog.replace_world_groups({key: poses._normalize_group(group) for key, group in pose_catalog.world_groups().items()})))
    steps.append(("transitions", lambda: animation_clips.replace_world_transitions(plain(animation_clips.world_transitions()))))
    each("stat", stat_rules.world_stat_overrides().values(), lambda row: stat_rules.save_stat_override(row["key"], row), "key")
    shown = template_preview.read_template("tasks/consolidation_daily.md")["content"]
    steps.append(("template", lambda: template_preview.save_template("tasks/consolidation_daily.md", shown)))

    def settings():
        view = config_admin.layer_view(config_scope.WORLD)
        config_admin.save_layer(config_scope.WORLD, plain(view["values"] if "values" in view else view), base_revision=config_admin.issue_revision(config_scope.WORLD))
    steps.append(("settings", settings))
    return steps


def editors(root):
    return one_by_one(root, editor_steps())


def spelled_out(root):
    """The same in the base itself, and its next export."""
    from app.core import build_export
    for _, step in editor_steps():
        step()
    return build_export.write_export()["number"]


def built_models():
    """[tool, what it is called with now, another value] of each model a tool builds from a description."""
    from app.core import props
    known, named = first.ids(), {prop["name"]: prop["id"] for prop in props.list_props(read_only=True)}
    return [("update_sign", {"prop_id": known["sign"], "text": "OPEN"}, {"text": "SHUT"}), ("update_screen", {"prop_id": known["board"], "frames": [{"text": "OPEN"}]}, {"frames": [{"text": "SHUT"}]}),
            ("update_hologram", {"prop_id": named["Ghost"], "source": {"text": "HI"}}, {"source": {"text": "HO"}}), ("update_effect", {"prop_id": named["Line"], "length_m": 6}, {"length_m": 7})]


def built_again(root, how):
    """All of them built anew by one run: discarded with the ``run``, failed in its ``turn``, or ``there`` and back."""
    from app.core import world_dev_undo
    run = first.Run()
    for name, same, other in built_models():
        for values in ({**same, **other}, same) if how == "there" else ({**same, **other},):
            _, ok, line, _ = run(name, **values)
            assert ok, line
    changed = apart()
    undone = {"run": lambda: world_dev_undo.undo(run.id), "turn": lambda: world_dev_undo.undo(run.id, 1), "there": lambda: {"complete": True}}[how]()
    run.close()
    return [sorted(row[0] for row in changed["own"]), undone["complete"], apart()]


def other_texts(root):
    """The base says something else on all four."""
    from app.core import build_export
    run = first.Run()
    for name, same, other in built_models():
        _, ok, line, _ = run(name, **{**same, **other})
        assert ok, line
    run.close()
    return build_export.write_export()["number"]


def from_before(root):
    """B as it was stored before the facts of a built model were in it."""
    from app.core.db import transaction
    with transaction() as conn:
        for kind, ident, text in conn.execute("SELECT kind, object_id, value FROM variant_base WHERE field='#files'").fetchall():
            said = json.loads(text)
            for entry in said.get("files", {}).values():
                entry.pop("made", None)
            conn.execute("UPDATE variant_base SET value=? WHERE kind=? AND object_id=? AND field='#files'", (json.dumps(said), kind, ident))
        lamps = conn.execute("SELECT object_id, value FROM variant_base WHERE kind='prop_variant' AND field='#lamp'").fetchall()
        assert lamps
        conn.execute("DELETE FROM variant_base WHERE kind='prop_variant' AND field='#lamp'")
        conn.executemany("INSERT INTO variant_base (kind, object_id, field, value) VALUES ('prop_variant', ?, ?, ?)",
                         [(ident, field, json.dumps(value)) for ident, text in lamps for field, value in json.loads(text).items()])
    from app.core import variant_boot
    variant_boot.before_migrations(), variant_boot.after_migrations()
    return apart()


def really_other(root):
    from app.core import props
    assert props.set_rotation(first.ids()["sign"], {"x": 0, "y": 90, "z": 0}, 0)
    assert props.save_uploaded_glb("lamp", (root / "props/lamp/model.glb").read_bytes())
    return apart()


def world_dev(root):
    """The same through the tools: a value is changed and changed back."""
    from app.core import building_props, props, walk_blockers
    from app.models import heightfield, quests, rules, scenery, terrain, world, world_lights, world_props
    run = first.Run()
    known = first.ids()

    def tool(tool_name, **args):
        _, ok, line, _ = run(tool_name, **args)
        assert ok, line
    steps = []

    def there_and_back(what, name, other, **same):
        """``same``: all the tool needs, with the values that are there."""
        steps.append((f"{name} {what}", lambda: (tool(name, **{**same, **other}), tool(name, **same))))

    def patch(what, name, before, after, **ident):
        there_and_back(what, name, {"patch": after}, patch=before, **ident)
    for ident in ("P", "B"):
        place = world.get_location_by_id(ident)
        patch(ident, "update_location", {"name": place["name"]}, {"name": "Other"}, id=ident)
        for room in place["rooms"]:
            for one in ((room.get("layout") or {}).get("props") or []) if room["id"] != "__ground__" else []:
                if one.get("on"):
                    continue
                there_and_back(f"{room['id']}/{one['id']}", "move_room_prop", {"yaw": 90}, location_id=ident, room_id=room["id"], place_id=one["id"], yaw=0)
            for one in (room.get("layout") or {}).get("lights") or []:
                patch(f"{room['id']}/{one['id']}", "update_light", {"at": one["at"], "light": {"color": one["color"]}}, {"at": [3, 3], "light": {"color": "#112233"}}, id=one["id"], location_id=ident)
    def plan(place, room, width):
        den = next(one for one in world.get_location_by_id(place)["rooms"] if one["id"] == room)["layout"]
        return {"rooms": [{"id": room, "x": den["x"], "y": den["y"], "w": width or den["w"], "d": den["d"], **({"openings": den["openings"]} if den.get("openings") else {})}]}
    there_and_back("mill", "set_room_layout", {"layout": plan(known["mill"], known["loft"], 7)}, location_id=known["mill"], layout=plan(known["mill"], known["loft"], 0))
    for one in terrain.list_areas():
        there_and_back(one["id"], "update_terrain_area", {"z_order": 3}, id=one["id"], z_order=one["z_order"])
    for one in heightfield.list_height_areas():
        there_and_back(one["id"], "update_height_area", {"height_m": 5}, id=one["id"], height_m=one["height_m"])
    for one in world_props.list_world_props():
        if one["prop_id"].startswith("bld-"):
            continue
        patch(one["id"], "update_world_prop", {"x": one["x"]}, {"x": one["x"] + 1}, id=one["id"])
    for one in world_lights.list_world_lights():
        patch(one["id"], "update_light", {"x": one["x"], "light": {"color": one["light"]["color"]}}, {"x": one["x"] + 1, "light": {"color": "#112233"}}, id=one["id"])
    by_kind = {one["kind"]: one for one in scenery.list_scenery()}
    there_and_back("", "update_viaduct", {"width_m": 6}, id=by_kind["viaduct"]["id"], width_m=5)
    there_and_back("", "update_train_line", {"speed_mps": 20}, id=by_kind["train_line"]["id"], speed_mps=15)
    there_and_back("", "update_flight_path", {"speed_mps": 6}, id=by_kind["flight_path"]["id"], speed_mps=5)
    there_and_back("moss", "update_terrain_type", {"undergrowth": 0.5}, kind="moss", undergrowth=None)
    there_and_back("table", "set_prop_light", {"light": {"color": "#112233"}}, prop_id="table", light={"color": "#ffcc88"})
    there_and_back("table", "set_prop_blocking", {"blocks": False}, prop_id="table", blocks=True)
    there_and_back("table", "set_prop_shelter", {"shelter": True}, prop_id="table", shelter=False)
    there_and_back("sign", "set_prop_motion", {"kind": "sway"}, prop_id=known["sign"], kind="none")
    for name, same, other in built_models():
        there_and_back("", name, other, **same)
    for found in building_props.placed():
        key, before = ("levels", 2) if found["spec"]["kind"] == "stack" else ("storeys", 3)
        patch(found["spec"]["kind"], "update_building", {key: before}, {key: before + 1}, id=found["row"]["id"])
        name, work = steps.pop()        # the other model stays for an undo until somebody sweeps
        steps.append((name, lambda work=work: (work(), building_props.sweep())))
    there_and_back("mill", "attach_sign", {"at": 0.4}, location_id=known["mill"], id=first.one_sign(known["mill"]), at=0.5)
    there_and_back("", "set_building_style", {"changes": {"name": "Other"}}, style_id="demo_style", changes={"name": "Demo"})
    square = walk_blockers.get_walk_bounds()
    there_and_back("", "set_walk_bounds", {"polygon": [[-800, -900], *square[1:]]}, polygon=square)
    steps.append(("a rule more, and it is gone", lambda: (tool("add_block_rule", name="No entry", message="Closed.", location_id="R", condition="stamina<10"),
                                                          tool("delete_created", kind="rule", id=[row["id"] for row in rules._load_world_rules()][-1]))))
    quest = quests.list_templates()[0]
    patch("", "update_quest_template", {"title": quest["title"]}, {"title": "Other"}, id=quest["id"])
    out = one_by_one(root, steps)
    # A plan is a decision about walls and storeys; what stands and shines in the room is not.
    tool("set_room_layout", location_id="B", layout=plan("B", "b-1", 5))
    out.append([PLAN, apart()])
    run.close()
    return out


def waiting(root):
    """What the variant would take over, and what it lists."""
    from app.core import variant_sync
    return [variant_sync.preview()["counts"], apart()]


def other_values(root):
    """Each default changed to another value."""
    from app.models import inventory, world
    place = world.get_location_by_id("B")
    layout = next(room for room in place["rooms"] if room["id"] == "b-1")["layout"]
    layout["lights"][0].update(flicker="candle", when="night", glow_m=0.5, intensity=2, range_m=5, height_m=3)
    layout["lights"][1].update(kind="omni")
    layout["markers"][1].update(spacing_m=0.7, slot_axis=0)
    layout["props"][2]["cut_side"] = "front"
    layout["openings"][0]["sill_m"] = 0.9
    place["npc_slots"][0]["count_max"] = 2
    assert worlds.save(place)
    assert inventory.update_item("item_bare_thing", {"rarity": "rare"})
    return apart()


ROLES = {f.__name__: f for f in (bare, editors, spelled_out, world_dev, waiting, other_values, built_again, other_texts, from_before, really_other)}


# --- from outside ------------------------------------------------------------------------------------------------------

def main():
    with tempfile.TemporaryDirectory(prefix="variant-unchanged-") as folder:
        os.environ["ANIMATION_CLIPS_DIR"] = str(Path(folder) / "clips")
        (Path(folder) / "clips").mkdir()
        folder = Path(folder)
        go = lambda root, role, *args: worlds.run(root, role, *args, script=__file__)  # noqa: E731
        base = folder / "base"
        base.mkdir()
        worlds.run(base, "town", script=first.__file__)
        go(base, "bare")
        mine = worlds.new_variant(folder, base, "mine", json.loads((base / "build_export/world.json").read_text())["id"])
        go(mine, "fill")
        for path in ("editors", "world_dev"):
            print(path)
            for name, found in go(worlds.copy_world(mine, path), path):
                check(name or "before", found, NOTHING if name != PLAN else {**NOTHING, "own": [["place", "B", ["#plan"]], ["room", "B/b-1", ["#plan"]]]})
        print("other values")
        found = go(worlds.copy_world(mine, "other"), "other_values")
        check("each is an own version of that field", (sorted(found.pop("own")), found), ([
            ["item", "item_bare_thing", ["meta.rarity"]], ["marker", "B/b-1/m2", ["slot_axis", "spacing_m"]], ["npc_slot", "B/keeper", ["count_max"]], ["placement", "B/b-1/p3", ["cut_side"]],
            ["room", "B/b-1", ["#plan"]], ["room_light", "B/b-1/l1", ["flicker", "glow_m", "height_m", "intensity", "range_m", "when"]], ["room_light", "B/b-1/l2", ["kind"]]],
            {"conflict": [], "only_here": [], "hidden": []}))
        print("models built anew")
        for how in ("there", "run", "turn"):
            check(f"nothing is an own version: {how}", go(worlds.copy_world(mine, how), "built_again", how), [[] if how == "there" else ["prop_variant"] * 4, True, NOTHING])
        check("nor with a B from before", go(worlds.copy_world(mine, "before"), "from_before"), NOTHING)
        found = go(worlds.copy_world(mine, "really"), "really_other")
        check("another rotation, an uploaded model", sorted(row[::2] for row in found.pop("own")), [["prop_variant", ["#files"]]] * 2)
        check("... and nothing else", found, {"conflict": [], "only_here": [], "hidden": []})
        texts = worlds.copy_world(base, "texts")
        go(texts, "other_texts")
        for how in ("there", "run"):
            link = folder / how / "variant.json"
            link.write_text(json.dumps({**json.loads(link.read_text()), "base": str(texts)}))
            counts, lists = go(folder / how, "waiting")
            check(f"other texts in the base are no conflict: {how}", ([counts[name] for name in ("changed", "conflicts")], lists), ([4, 0], NOTHING))
        print("the base saves its rows")
        go(base, "spelled_out")
        counts, lists = go(mine, "waiting")
        check("nothing waits, nothing is an own version", ({key: value for key, value in counts.items() if value}, lists), ({}, NOTHING))
    print(f"{len(worlds.FAILURES)} failures" + "".join(f"\n  {label}" for label in worlds.FAILURES))
    return 1 if worlds.FAILURES else 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["--in"]:
        from app.core import paths
        paths.init(Path(sys.argv[2]))      # open_world does it too; said here for smoke_scripts_storage_lint.py
        worlds.open_world(Path(sys.argv[2]))
        print("=> " + json.dumps({**worlds.ROLES, **ROLES}[sys.argv[3]](Path(sys.argv[2]), *sys.argv[4:])))
    else:
        sys.exit(main())
