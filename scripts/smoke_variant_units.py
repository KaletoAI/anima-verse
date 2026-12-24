#!/usr/bin/env python3
"""Smoke: a build state as comparable units and back (app/core/variant_units.py).

Usage: PYTHONPATH=$PWD ./.venv/bin/python scripts/smoke_variant_units.py

A temp world without a server. Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md § 4.

a) The world holds one record of every build table, a place L1 with two rooms, two props, pictures, models, an item with
   files, a door model and the messaging frame. Taken apart and put together again it says the same, per table, JSON file and
   file: with the state itself as the stored one, and with none (then only stamps are missing). "The same" means: JSON
   columns parsed, and without keys that hold None, "", [] or {}.
b) The units of a small place, written by hand. P (position 1, 2, yaw 0) has the rooms hall and shed. The hall is 4 x 3 with a
   door to the shed; in it a table at (1, 1) and a lamp prop ON the table, and one light. By the rules:
     place P      presence, name, #position {pos_x 1, pos_z 2, yaw_deg 0}, rooms.#order [hall, shed]
     room hall    presence, name, #plan {x 0, y 0, w 4, d 3, openings [the door]}, layout.props.#order [t1, l1]
     room shed    presence, name
     placement t1 presence, prop_id, #position {at [1, 1]}
     placement l1 presence, prop_id, #position {at [0, 0], on t1}, variant = the uid of the lamp's second variant
     room_light g1 presence, at, height_m, color
   = 4 + 4 + 2 + 3 + 4 + 4 = 21 units. References: hall -> shed (the door), l1 -> t1, l1 -> the variant, t1 and l1 -> their props.
c) The lamp has the variants A, B, C. The placement (position 1), a world prop (2), a sign (1), a sign of a backdrop building (1) and
   a row along a road (1) show B, C, B, B, B. With the order C, B, A they must say 1, 0, 1, 1, 1. A position of 7 stays 7. A variant that is switched off, or
   has no mesh, does not count: with A off, B is position 0. A prop with seasons keeps its numbers.
d) A key nobody knows, on a place, in a room's layout and in a prop variant, is a unit of its own, each exactly one more. A
   placement without an id, and the second one with the same id, are kept together. A place of an old world, whose meta has no
   id, is read from its columns and its room rows.
e) No unit holds origin, play_quantity, found_by, a stamp or prompt_changed. A placement, a room and an item made in play are no
   objects. Of 3 pieces in a room, 1 of play, the unit says 2; join gives 3 back with the mark, the anchors and the made objects.
f) What counts as equal, one line per rule of the module docstring.
g) Two worlds gave the stem model-v2 to different variants: both stay, the one that comes in becomes model-v3 with its files
   and its chosen model, the stored one keeps its files; taken apart again the units are the same as before.
h) Dropped objects are gone after join, what play put beside them stays; a dropped place takes everything in it along.
i) Every build table of world_partition is known, with the columns the schema has.
j) What play put into a built room. The hall has a door and a window to the cellar and a table p1, both of play; a built vase stands
   on p1; a slot and a background picture belong to the cellar. The built state (build_state._drop_play) knows none of that.
   Joined unchanged, everything is as stored. With the hall 5 m wide and the vase at (2, 2) the door, the window's view and the "on"
   are still there; without the cellar and p1 in the world they are not. Of the item "key" 2 pieces are built and 1 is play's, "note"
   is play's alone (1 piece): a base that brings 2 notes makes 3, its anchors first; one that drops the key leaves play's 1 piece.
k) No path is lost: a shared JSON file that is a list, a null, not read or says nothing is there after split and join, for every
   file of a world, with and without a stored state.
l) As g, and the incoming variant's mesh is a copy of the first variant's and remembers its file and signature; its low mesh names
   its full one. After the renaming the sidecars name model-v3, a copy that was up to date still is one, and the units are the same.
m) A pick whose variant is off, has no mesh or is gone: the stored number stays (B was 1), a new placement gets none, and each is
   reported. So is a number out of range that means a variant now.
n) A sidecar without uids: two readers, split and the file written later name its variants the same. A new variant gets another
   uid than a deleted one with its stem had. A stored uid stays.
p) A sign, a screen, a ticker, a hologram, steam and lanterns as their builders make them. Units: presence, stem, the spec, the description and "#files", which holds
   motion, size and light (steam has none) beside the model; joined again the record is the same. The prop's box, 2 m wide, is there too, but not
   compared. A size of 3 x 2 m in the spec beside the model of 2 x 1 m gives the same units again, whoever made the light. A light somebody set or switched off and a width of 5 m are fields of their own and stay with another model. A description made by itself is the
   same as that of any other screen; one somebody wrote is not. Joined with other frames it names those, still with 6 s.
o) Entries without an id lose their marks; a room entry that is a text; plan_width_m without a boundary; an empty key; leftover
   files (source-v2.png) block a stem; with at most 4 active variants the fifth has no position.
"""
import copy
import hashlib
import json
import shutil
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
FAILURES = []
STAMP = "2026-01-01T00:00:00+00:00"
A, B, C = ("00000000-0000-4000-8000-00000000000" + n for n in "abc")


def check(name, got, want=True):
    ok = got == want
    print(("ok    " if ok else "FAIL  ") + name)
    if not ok:
        FAILURES.append(name)
        print(f"      got  {got!r}\n      want {want!r}")


def bare(value):
    """Without keys that say nothing."""
    if isinstance(value, dict):
        out = {k: bare(v) for k, v in value.items()}
        return {k: v for k, v in out.items() if v not in (None, "", [], {})}
    return [bare(v) for v in value] if isinstance(value, list) else value


def parsed(rows, without=()):
    out = []
    for row in rows:
        clean = {}
        for key, value in row.items():
            if key not in without:
                try:
                    clean[key] = json.loads(value) if isinstance(value, str) and value[:1] in "[{" else value
                except ValueError:
                    clean[key] = value
        out.append(bare(clean))
    return sorted(out, key=lambda r: json.dumps(r, sort_keys=True))


def file(name):
    return {"size": len(name), "sha256": "sha-" + name}


def lamp(order=(A, B, C), **changes):
    stems = {A: "model", B: "model-v2", C: "model-v3"}
    return {"name": "Lamp", "slots_auto": True, "sway_factor": 0.0, "model_variants": [
        {"stem": stems[u], "uid": u, "active": True, "width_m": 1.0, "dims_estimated": False, **changes.get(u[-1], {})} for u in order]}


def lamp_files(meshes=("model_1", "model-v2_2", "model-v3_3")):
    names = [f"{m}{end}" for m in meshes for end in (".glb", ".json", ".glb.areas.json")] + ["source.png", "source-v2_back.png", "sidecar.json"]
    return {f"props/lamp/{n}": file(n) for n in names}


def small_place():
    return {"id": "P", "name": "Place", "pos_x": 1.0, "pos_z": 2.0, "yaw_deg": 0.0, "rooms": [
        {"id": "hall", "name": "Hall", "layout": {
            "x": 0, "y": 0, "w": 4, "d": 3,
            "openings": [{"edge": 0, "at": 0.5, "width_m": 1.0, "height_m": 2.0, "type": "door", "to": "shed"}],
            "props": [{"id": "t1", "prop_id": "table", "at": [1, 1]},
                      {"id": "l1", "prop_id": "lamp", "at": [0, 0], "on": "t1", "variant": 1}],
            "lights": [{"id": "g1", "at": [2, 2], "height_m": 2.5, "color": "#ffffff"}]}},
        {"id": "shed", "name": "Shed"}]}


def row_of(place):
    return {"id": place["id"], "meta": json.dumps(place)}


def full_place():
    place = small_place()
    place.update(id="L1", description="", entry_room="hall", terrain="grass", background_images=["1.png"], visible_when=["day AND has_item:key"],
                 decency="", swim_allowed=False, npc_slots=[{"role": "Smith/Cook", "count_min": 1, "room": "hall"}],
                 default_door_prop_id="table", knowledge_item_id="key", event_settings={"stat_effects": {}, "a.b": {"~x#": 1}},
                 map3d={"boundary": [[-5, -5], [5, -5], [5, 3], [-5, 3]], "plan_width_m": 10.0, "floors": 2, "elevator": [1, 1],
                        "level_outlines": {"1": [[0, 0], [1, 0], [1, 1]]}, "storey_height_m": 3, "wall_kind": "brick",
                        "window_glow": {"fraction": 0}, "hull_description": {"style": "brickhouse", "overrides": {"storeys_total": 3}},
                        "facade_signs": [{"id": "fs_1", "prop_id": "lamp", "edge": 0, "at": 0.5, "storey": 0, "variant": 1}]})
    hall = place["rooms"][0]
    hall["layout"].update(markers=[{"id": "m1", "group": "seat", "at": [1, 2]}, {"id": "m2", "group": "seat", "at": [2, 2]}],
                          surfaces={"floor": "parquet"}, outline=[[0, 0], [4, 0], [4, 3], [0, 3]])
    hall["layout"]["props"][1]["motion"] = {"kind": "spin", "speed": 2}
    hall["items"] = [{"item_id": "key", "quantity": 2, "hidden": True, "anchors": [{"at": [1, 1], "y": 0.7, "on": "t1"}]}]
    place["rooms"].append({"id": "__ground__", "name": "Ground", "is_ground": True})
    return place


def world(tmp):
    """(tables as the schema has them, documents, files, and the rest) of the world of section a."""
    from app.core import paths
    paths.init(tmp)
    from app.core.db import get_connection, init_schema, transaction
    from app.core.build_state import read_rows
    from app.models.world import upsert_location
    init_schema()
    place = full_place()
    if not upsert_location(place, sync_world=False):
        raise SystemExit("the place was not written")
    stamps = {"created_at": STAMP, "updated_at": STAMP}
    late = {"updated_at": STAMP}
    sign = {"id": "fs_1", "prop_id": "lamp", "edge": 0, "at": 0.5, "storey": 1, "variant": 1}
    records = [
        ("terrain_types", {"kind": "grass", "name": "Grass", "meta": {"sway_m": 0.1, "nested": {"x": 1}}, **late}),
        ("terrain_areas", {"id": "ta_1", "kind": "grass", "polygon": [[0, 0], [9, 0], [9, 9]], "meta": {
            "label": "Meadow", "npc_slots": [{"role": "herder"}], "scatter": [{"density_per_100m2": 1.0, "model": "/assets/props/table/model"}],
            "stroke": {"points": [[0, 0], [9, 9]], "width_m": 3, "along": [{"spacing_m": 9, "model": "/assets/props/lamp/model", "variant": 1}]}}, **stamps}),
        ("height_areas", {"id": "ha_1", "polygon": [[0, 0], [1, 0], [1, 1]], "height_m": 2.0, "falloff_m": 1.0, "meta": {}, **stamps}),
        ("world_props", {"id": "wp_1", "prop_id": "lamp", "x": 3.0, "z": 4.0, "variant": 2, "blocks": 0,
                         "building": {"signs": [sign], "window_glow": {"fraction": 0.5}}, "motion": {"kind": "none"}, **stamps}),
        ("world_props", {"id": "wp_2", "prop_id": "table", "x": 5.0, "z": 6.0, **stamps}),
        ("world_lights", {"id": "wl_1", "x": 1.0, "z": 2.0, "light": {"color": "#ff0000", "intensity": 2}, **stamps}),
        ("scenery", {"id": "via_1", "kind": "viaduct", "spec": {"path": [[0, 0], [9, 9]], "height_m": 6}, **stamps}),
        ("scenery", {"id": "trn_1", "kind": "train_line", "spec": {"viaduct_id": "via_1", "track": 1}, **stamps}),
        ("building_styles_world", {"id": "brickhouse", "doc": {"name": "Brick", "roof": {"forms": ["flat"]}}, **late}),
        ("rules", {"id": "r1", "text": "Closed", "category": "block", "meta": {
            "id": "r1", "name": "Closed", "type": "block", "enabled": False, "target": {"location_id": "L1", "room_ids": ["shed"]}}}),
        ("prompt_filters", {"id": "tired", "condition": "stamina<20", "drop_blocks": ["mood"], "bone_pose": {"head": [1, 2, 3]}}),
        ("llm_template_overrides", {"path": "chat/a.md", "content": "text", "base_hash": "h", **late}),
        ("items", {"id": "key", "name": "Key", "category": "tool", "slots": ["hand"], "meta": {"world_placeable": True, "flags": {}}, **stamps}),
        ("activities", {"id": "read", "name": "Read", "meta": {"tags": ["quiet"]}}),
        ("pose_catalog_world", {"axis": "pose", "kind": "entry", "key": "sit/low", "doc": {"label": "Sit", "loop": False}, **late}),
        ("clip_transitions_world", {"from_pose": "sit", "to_pose": "stand", "kind": "fade", "accel": 0.5, **late}),
        ("stat_overrides", {"scope": "stat", "key": "calm", "data": {"baseline": 0, "rates": [{"per_hour": 1}]}, **late}),
        ("quest_templates", {"id": "qt_1", "title": "Find", "origin": "admin", "state": "draft", "kept": 1, "revision": 3,
                             "roles": [{"key": "where", "kind": "location", "binding": {"location_id": "L1"}}], "steps": [{"id": "s1"}],
                             "start_condition": {"all": []}, "translations": {"de": {"title": "Finde"}}, **stamps}),
    ]
    with transaction() as conn:
        for table, record in records:
            values = [json.dumps(v) if isinstance(v, (dict, list)) else v for v in record.values()]
            conn.execute(f"INSERT INTO {table} ({', '.join(record)}) VALUES ({', '.join('?' * len(values))})", values)
    tables = read_rows(get_connection())
    tables = {t: [dict(r) for r in rows] for t, rows in tables.items()}
    hull = {"plan_hull": True, "hull": {"description": {"style": "brickhouse"}, "fingerprint": "f1"}, "rotation": 90}
    documents = {
        "props/lamp/sidecar.json": lamp(b={"screen": {"frames": [{"image": {"location_id": "L1", "file": "1.png"}, "stored": "p.webp"}], "mode": "flicker"},
                                           "sign": {"text": "OPEN", "style": "tube", "form": "band", "size_m": [2, 1]}}),
        "props/lamp/selection.json": {"model": {"full": "model_1.glb"}, "model-v2": {"full": "model-v2_2.glb", "low": "__none__"}},
        "props/table/sidecar.json": {"name": "Table", "surface": {"height_m": 0.7}, "model_variants": [{"stem": "model", "active": True}]},
        "world_gallery/L1/prompts.json": {"1.png": "a hall"},
        "world_gallery/L1/gallery_meta.json": {"rooms": {"1.png": "hall"}, "image_types": {"2.png": "day"}, "version": 2},
        "locations/L1/model3d/selection.json": {"building": {"full": "building_1.glb"}, "room_hall": {"full": "__none__"}},
        "locations/L1/model3d/building_1.json": hull,
    }
    names = [*documents, *lamp_files(), "props/lamp/pictures/p.webp", "props/table/model_9.glb", "world_gallery/L1/1.png",
             "world_gallery/L1/2.png", "locations/L1/model3d/building_1.glb", "locations/L1/model3d/building_1.glb.surface.json",
             "locations/L1/model3d/room_hall_2.glb", "locations/L1/model3d/room___ground___3.glb", "locations/L1/other.txt",
             "items/key/image.png", "items/key/model.glb", "footwear/shared_boot/mesh.glb", "door_models/0123456789abcdef/model.glb",
             "ui/messaging_frame.png", "ui/messaging_frame.json"]
    rest = {"config": {"game_seasons": [{"name": "Spring"}], "memory": {"days": 3, "empty": [], "off": False}}, "world_setup": {"description": "A valley"},
            "walk_bounds": '{"min": [0, 0]}', "settings": {"news.title": "Gazette"}}
    return tables, documents, {n: file(n) for n in names}, rest


def screen_says_what_it_shows():
    """docstring p)"""
    from app.core import motion_mesh, motion_props, sign_props
    from app.core import variant_units as vu
    files = {"props/sign/sidecar.json": file("s"), "props/sign/model_1.glb": file("m")}

    def of(kind, raw, colors=None, **changes):
        spec = getattr(motion_props, f"check_{kind}")(raw)
        if kind == "screen":
            from PIL import Image
            made = motion_mesh.build_screen(spec, [Image.new("RGB", (4, 4), c) for c in colors])
            motion = {"kind": kind, "frames": len(spec["frames"]), "colors": made["colors"], "run_m": made["ticker_run_m"]}
        else:
            made = motion_props.build("sign", kind, spec)
            motion = made["motion"]
        entry = {"stem": "model", "uid": A, kind: spec, "motion": motion, **made["dims"], "description": motion_props.describe(kind, spec)}
        light = sign_props.final_light(spec, made["light"])
        entry.update({"light": light} if light else {})
        entry = {k: v for k, v in {**entry, **changes}.items() if v is not None}
        document = {"name": "Sign", "bbox": [spec.get("size_m", [1, 1])[0], 1, 1] if kind != "effect" else [1, 1, 1], "model_variants": [entry]}
        return entry, vu.split({}, {}, {}, None, {}, {"props/sign/sidecar.json": document}, files)

    def back(units):
        return vu.join(units).documents["props/sign/sidecar.json"]
    ident = f"sign/{A}"

    def unit(field):
        return ("prop_variant", ident, field)
    board = {"size_m": [2, 1], "frames": [{"text": "OPEN"}, {"text": "NOW"}]}
    ticker = {"size_m": [2, 1], "frames": [{"text": "OPEN"}], "mode": "ticker", "ticker": {"text": "HELLO"}}
    cases = {"screen": ("screen", board, ["#ff0000", "#00ff00"]), "ticker": ("screen", ticker, ["#ff0000"]),
             "hologram": ("hologram", {"size_m": [1, 1], "source": {"glyph": "bowl"}}, None),
             "steam": ("effect", {"effect": "steam"}, None), "lanterns": ("effect", {"effect": "lanterns", "length_m": 6}, None)}
    for name, (kind, raw, colors) in cases.items():
        entry, units = of(kind, raw, colors)
        fields = {field for _, one, field in units if one == ident and not field.startswith(kind)}
        check(f"{name}: only its spec and one unit with the model", fields - {"#mode"}, {"", "stem", "description", "#files"})
        computed = {"motion", "dims"} | ({"light"} if "light" in entry else set())
        check(f"{name}: what is computed is in that", set(units[unit("#files")]["built"]), computed)
        check(f"{name}: and comes back", back(units), {"name": "Sign", "bbox": back(units)["bbox"], "model_variants": [entry]})
    from app.core import sign_mesh
    spec = sign_props.check_spec({"text": "OPEN", "size_m": [2, 1], "colors": ["#ff0000"]})
    made = sign_mesh.build(spec)
    entry = json.loads(json.dumps({"stem": "model", "uid": A, "sign": spec, **made["dims"], "light": sign_props.final_light(spec, made["light"]),
                                   "description": sign_props.automatic_description(spec)}))
    units = vu.split({}, {}, {}, None, {}, {"props/sign/sidecar.json": {"name": "Sign", "model_variants": [entry]}}, files)
    check("a sign: size and light lie with the model", set(units[unit("#files")].get("built") or ()), {"dims", "light"})
    check("... and come back", back(units)["model_variants"], [entry])
    entry, one = of(*cases["screen"])
    check("the box lies with the model", (one[unit("#files")]["bbox"], ("prop", "sign", "bbox") in one, back(one)["bbox"]), ([2.0, 1, 1], False, [2.0, 1, 1]))
    check("... and is not compared", vu.same(unit("#files"), one[unit("#files")], {**one[unit("#files")], "bbox": [9, 9, 9]}))
    check("motion is", vu.same(unit("#files"), one[unit("#files")], {**one[unit("#files")], "built": {**one[unit("#files")]["built"], "motion": {}}}), False)
    lamp_set = {**entry["light"], "intensity": 1.0}
    for label, light, said in (("a light somebody set", lamp_set, lamp_set), ("one switched off", None, "none")):
        own = of(*cases["screen"], light=light)[1]
        check(f"{label} is a field", (own.get(unit("#light")), "light" in own[unit("#files")]["built"]), (said, False))
        with_model = {**own, unit("#files"): one[unit("#files")]}
        check(f"{label} stays with another model", back(with_model)["model_variants"][0].get("light"), light)
    for label, own in (("computed", one), ("a light somebody set", of(*cases["screen"], light=lamp_set)[1]), ("one switched off", of(*cases["screen"], light=None)[1])):
        larger = {**own, unit("screen.size_m"): [3, 2]}     # the spec is newer than the model
        again = vu.split({}, {}, {}, None, {}, {"props/sign/sidecar.json": back(larger)}, files)
        check(f"a model out of date, {label}: the same units again", {u for u in {**larger, **again} if not vu.same(u, larger.get(u), again.get(u))}, set())
    check("a size somebody set is a field", of(*cases["screen"], width_m=5.0)[1].get(unit("width_m")), 5.0)
    other = of("screen", {**board, "interval_s": 12, "frames": [{"text": "SHUT"}, {"text": "NOW"}]}, ["#0000ff", "#00ff00"])[1]
    said = unit("description")
    check("two automatic texts are the same", vu.same(said, one[said], other[said]))
    check("one somebody wrote is not", vu.same(said, one[said], of(*cases["screen"], description="a big screen")[1][said]), False)
    check("the page shows the text", ("OPEN" in vu.automatic_text(one, ("prop_variant", ident)), "SHUT" in vu.automatic_text(other, ("prop_variant", ident))), (True, True))
    text = back({**one, unit("screen.frames"): other[unit("screen.frames")]})["model_variants"][0]["description"]
    check("it is made from what comes out", ("SHUT" in text, "6 s" in text), (True, True))


def main():
    tmp = Path(tempfile.mkdtemp(prefix="variant-units-"))
    try:
        run(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n{len(FAILURES)} failure(s)" if FAILURES else "\nall checks passed")
    return 1 if FAILURES else 0


def run(tmp):
    tables, documents, files, rest = world(tmp)
    from app.core import props, world_partition
    from app.core import variant_references as vr
    from app.core import variant_units as vu
    derived = props.variant_uid("table", "model", None, set())

    def split(tables=None, documents=None, files=None, **more):
        return vu.split(tables or {}, more.get("config", {}), more.get("world_setup", {}), more.get("walk_bounds"),
                        more.get("settings", {}), documents or {}, files or {})

    def state(tables=None, documents=None, files=None, **more):
        return vu.Joined(rows=tables or {}, documents=documents or {}, files=files or {}, **more)

    def compare(label, got, stamps=()):
        for table in sorted(tables):
            check(f"{label}: table {table}", parsed(got.rows.get(table, []), stamps), parsed(tables[table], stamps))
        shared = {p: d for p, d in copy.deepcopy(documents).items() if vu.is_shared_document(p)}
        shared["props/table/sidecar.json"]["model_variants"][0]["uid"] = derived        # it had none
        check(f"{label}: JSON files", bare(got.documents), bare(shared))
        check(f"{label}: nothing renamed, no pick lost", (got.renames, got.lost_picks), ({}, ()))
        check(f"{label}: files", got.files, {p: e for p, e in files.items() if p not in shared})
        check(f"{label}: config, setup, keys", {"config": got.config, "world_setup": got.world_setup, "walk_bounds": got.walk_bounds,
                                                 "settings": got.settings}, rest)

    print("a) there and back")
    before = copy.deepcopy((tables, documents, files, rest))
    units = split(tables, documents, files, **rest)
    compare("with the stored state", vu.join(units, state(tables, documents, files, **rest)))
    compare("without one", vu.join(units), ("created_at", "updated_at", "origin"))
    check("the state that was read is untouched", (tables, documents, files, rest), before)
    again = vu.join(units)
    check("the units of the result are the units", split(again.rows, {**again.documents, "locations/L1/model3d/building_1.json": documents[
        "locations/L1/model3d/building_1.json"]}, {**again.files, **{p: files[p] for p in again.documents}}, **rest), units)
    check("the units are JSON", json.loads(json.dumps(list(units.values()))), list(units.values()))
    kinds = {kind for kind, _, _ in units}
    check("every kind is there", sorted(kinds), sorted({
        *(r.kind for r in vu.RECORDS.values()), "room", "placement", "marker", "room_light", "room_item", "facade_sign", "npc_slot",
        "gallery_image", "place_model", "prop", "prop_variant", "config", "world_setup", "settings", "ui_file", "door_model"}))
    check("a file of a shared item is there without the item", [u for u in units if u[1] == "shared_boot"], [("item", "shared_boot", "#files")])
    check("the frame is one unit", sorted(units["ui_file", "messaging_frame", "#files"]["files"]), ["ui/messaging_frame.json", "ui/messaging_frame.png"])
    check("the picture, its prompt and its room are one unit", units["gallery_image", "L1/1.png", "#image"],
          {"file": file("world_gallery/L1/1.png"), "prompt": "a hall", "meta": {"rooms": "hall"}})
    check("a variant's files", sorted(units["prop_variant", f"lamp/{B}", "#files"]["files"]),
          ["model_2.glb", "model_2.glb.areas.json", "model_2.json", "source_back.png"])
    check("... and its chosen models", units["prop_variant", f"lamp/{B}", "#files"]["selected"], {"full": "model_2.glb", "low": "__none__"})
    check("a sign's words and letters are one unit", {u[2]: v for u, v in units.items() if u[:2] == ("prop_variant", f"lamp/{B}") and ("sign" in u[2] or u[2] in ("#text", "#form"))},
          {"#text": {"sign.text": "OPEN", "sign.style": "tube"}, "#form": {"sign.form": "band"}, "sign.size_m": [2, 1]})
    screen_says_what_it_shows()
    check("a role with a slash", vu.parts_of("npc_slot", "L1/smith~1cook"), ("L1", "smith/cook"))
    check("... is an object", units.get(("npc_slot", "L1/smith~1cook", "role")), "Smith/Cook")
    check("a key with a dot", units.get(("place", "L1", "event_settings.a~1b.~0x~2")), 1)

    print("b) the units of a small place, by hand")
    shown = {"props/lamp/sidecar.json": lamp(), "props/table/sidecar.json": {"name": "Table", "model_variants": [{"stem": "model", "uid": A}]}}
    small = split({"locations": [row_of(small_place())]}, shown, lamp_files())
    door = small_place()["rooms"][0]["layout"]["openings"]
    here = {u: v for u, v in small.items() if not u[0].startswith("prop")}
    check("21 units", here, {
        ("place", "P", ""): True, ("place", "P", "name"): "Place", ("place", "P", "rooms.#order"): ["hall", "shed"],
        ("place", "P", "#position"): {"pos_x": 1.0, "pos_z": 2.0, "yaw_deg": 0.0},
        ("room", "P/hall", ""): True, ("room", "P/hall", "name"): "Hall", ("room", "P/hall", "layout.props.#order"): ["t1", "l1"],
        ("room", "P/hall", "#plan"): {"layout.x": 0, "layout.y": 0, "layout.w": 4, "layout.d": 3, "layout.openings": door},
        ("room", "P/shed", ""): True, ("room", "P/shed", "name"): "Shed",
        ("placement", "P/hall/t1", ""): True, ("placement", "P/hall/t1", "prop_id"): "table",
        ("placement", "P/hall/t1", "#position"): {"at": [1, 1]},
        ("placement", "P/hall/l1", ""): True, ("placement", "P/hall/l1", "prop_id"): "lamp", ("placement", "P/hall/l1", "variant"): B,
        ("placement", "P/hall/l1", "#position"): {"at": [0, 0], "on": "t1"},
        ("room_light", "P/hall/g1", ""): True, ("room_light", "P/hall/g1", "at"): [2, 2],
        ("room_light", "P/hall/g1", "height_m"): 2.5, ("room_light", "P/hall/g1", "color"): "#ffffff"})
    check("count", len(here), 21)
    check("who points to whom", vr.references(small), {
        ("room", "P/shed"): {("room", "P/hall")}, ("placement", "P/hall/t1"): {("placement", "P/hall/l1")},
        ("prop", "table"): {("placement", "P/hall/t1")}, ("prop", "lamp"): {("placement", "P/hall/l1")},
        ("prop_variant", f"lamp/{B}"): {("placement", "P/hall/l1")}})
    check("what lies in what", [vu.parent_of(*o) for o in (
        ("placement", "P/hall/l1"), ("room", "P/hall"), ("place", "P"), ("prop_variant", f"lamp/{B}"), ("place_model", "P/building"),
        ("place_model", "P/hall"), ("gallery_image", "P/1.png"), ("template_override", "chat/a.md"))],
        [("room", "P/hall"), ("place", "P"), None, ("prop", "lamp"), ("place", "P"), ("room", "P/hall"), ("place", "P"), None])
    refs = vr.references(units)
    check("references of the large world", {o: refs.get(o) for o in (
        ("item", "key"), ("place", "L1"), ("scenery", "via_1"), ("gallery_image", "L1/1.png"), ("terrain_type", "grass"),
        ("building_style", "brickhouse"), ("room", "L1/shed"))}, {
        ("item", "key"): {("place", "L1"), ("room_item", "L1/hall/key")}, ("place", "L1"): {("rule", "r1"), ("quest", "qt_1"), ("prop_variant", f"lamp/{B}")},
        ("scenery", "via_1"): {("scenery", "trn_1")}, ("gallery_image", "L1/1.png"): {("place", "L1"), ("prop_variant", f"lamp/{B}")},
        ("terrain_type", "grass"): {("place", "L1"), ("terrain_area", "ta_1")}, ("building_style", "brickhouse"): {("place", "L1")},
        ("room", "L1/shed"): {("room", "L1/hall"), ("rule", "r1")}})
    check("everything that shows variant B", refs["prop_variant", f"lamp/{B}"], {
        ("placement", "L1/hall/l1"), ("facade_sign", "L1/fs_1"), ("terrain_area", "ta_1"), ("world_prop", "wp_1")})

    print("c) positions are variants")

    def positions(joined):
        place = json.loads(joined.rows["locations"][0]["meta"])
        prop = next(r for r in joined.rows["world_props"] if r["id"] == "wp_1")
        area = json.loads(joined.rows["terrain_areas"][0]["meta"])
        return [place["rooms"][0]["layout"]["props"][1].get("variant"), prop["variant"], place["map3d"]["facade_signs"][0].get("variant"),
                json.loads(prop["building"])["signs"][0].get("variant"), area["stroke"]["along"][0].get("variant")]

    same_world = state(tables, documents, files, **rest)
    check("as they were", positions(vu.join(units, same_world)), [1, 2, 1, 1, 1])
    turned = {**units, ("prop", "lamp", "model_variants.#order"): [C, B, A]}
    check("order C, B, A", positions(vu.join(turned, same_world)), [1, 0, 1, 1, 1])
    off = {**units, ("prop_variant", f"lamp/{A}", "active"): False}
    check("A switched off", positions(vu.join(off, same_world)), [0, 1, 0, 0, 0])

    def variant_of(position, sidecar, meshes=lamp_files()):
        place = small_place()
        place["rooms"][0]["layout"]["props"][1]["variant"] = position
        return split({"locations": [row_of(place)]}, {"props/lamp/sidecar.json": sidecar}, meshes).get(("placement", "P/hall/l1", "variant"))

    check("position 7 stays", variant_of(7, lamp()), 7)
    check("a variant that is off does not count", variant_of(0, lamp(a={"active": False})), B)
    check("one without a mesh neither", variant_of(1, lamp(), lamp_files(("model_1", "model-v3_3"))), C)
    check("seasons keep the number", variant_of(1, lamp(a={"seasons": ["Winter"]})), 1)

    print("d) unknown keys")
    place = small_place()
    place["zz_new"] = {"depth": 1}
    place["rooms"][0]["layout"]["zz_new"] = [1]
    more = split({"locations": [row_of(place)]}, {**shown, "props/lamp/sidecar.json": lamp(b={"zz_new": True})}, lamp_files())
    check("three more units", {u: v for u, v in more.items() if u not in small}, {
        ("place", "P", "zz_new.depth"): 1, ("room", "P/hall", "layout.zz_new"): [1], ("prop_variant", f"lamp/{B}", "zz_new"): True})
    check("nothing else moved", {u: v for u, v in more.items() if u in small}, small)

    place = small_place()
    listed = place["rooms"][0]["layout"]["props"]
    listed += [{"prop_id": "table", "at": [3, 3]}, {"id": "t1", "prop_id": "table", "at": [2, 3]}]
    odd = split({"locations": [row_of(place)]})
    check("entries without an id of their own", odd["room", "P/hall", "layout.props.#unnamed"], listed[2:])
    check("... are there again", json.loads(vu.join(odd).rows["locations"][0]["meta"])["rooms"][0]["layout"]["props"], listed)
    old = split({"locations": [{"id": "O", "name": "Old", "pos_x": 1.0, "visible_when": '["day"]', "meta": '{"indoor": true}'}],
                 "rooms": [{"id": "r", "location_id": "O", "name": "Room", "meta": '{"size": 2}'}]})
    check("a place whose columns are its record", old, {
        ("place", "O", ""): True, ("place", "O", "#position"): {"pos_x": 1.0}, ("place", "O", "name"): "Old", ("place", "O", "visible_when"): ["day"],
        ("place", "O", "indoor"): True, ("room", "O/r", ""): True, ("room", "O/r", "name"): "Room", ("room", "O/r", "size"): 2})

    print("e) what play wrote")
    place = small_place()
    hall = place["rooms"][0]
    place.update(prompt_changed=True, created_at=STAMP)
    hall["prompt_changed"] = True
    hall["layout"]["props"].insert(1, {"id": "q1", "prop_id": "table", "at": [3, 1], "origin": "play"})
    hall["items"] = [{"item_id": "key", "quantity": 3, "play_quantity": 1, "found_by": ["demo"], "anchors": [{"at": [n, 0]} for n in (1, 2, 3)]},
                     {"item_id": "note", "quantity": 1, "play_quantity": 1}]
    place["rooms"].insert(1, {"id": "attic", "name": "Attic", "origin": "play", "layout": {"props": [{"id": "a1", "prop_id": "table", "at": [0, 0]}]}})
    played = state({
        "locations": [{**row_of(place), "created_at": STAMP, "updated_at": STAMP}],
        "items": [{"id": "key", "name": "Key", "meta": "{}", "created_at": STAMP}, {"id": "note", "name": "Note", "meta": '{"origin": "play"}'}],
        "world_props": [{"id": "w1", "prop_id": "table", "x": 1, "z": 1, "origin": ""}, {"id": "w2", "prop_id": "table", "x": 1, "z": 1, "origin": "play"}]},
        shown, lamp_files())
    built = split(played.rows, played.documents, played.files)
    text = json.dumps([[*u, v] for u, v in built.items()])
    check("no mark in any unit", [m for m in ("origin", "play", "found_by", "prompt_changed", "created_at", STAMP, "attic", "q1", "note", "w2", "a1") if f'"{m}' in text
                                  or f"/{m}" in text], [])
    check("2 of 3 pieces are built", [built["room_item", "P/hall/key", f] for f in ("quantity", "anchors")], [2, [{"at": [1, 0]}, {"at": [2, 0]}]])
    back = vu.join(built, played)
    check("join gives everything back", parsed(back.rows["locations"], ("name", "pos_x", "pos_z", "yaw_deg", "decency", "swim_allowed")), parsed(played.rows["locations"]))
    check("... and the items", parsed(back.rows["items"], ("pieces", "slots")), parsed(played.rows["items"]))
    check("... and the world props", parsed(back.rows["world_props"]), parsed(played.rows["world_props"]))
    known = {u: v for u, v in built.items() if u[:2] != ("placement", "P/hall/t1")}
    kept = json.loads(vu.join(known, played, known).rows["locations"][0]["meta"])["rooms"][0]["layout"]["props"]
    check("what is not known is play's, also without a mark", [p["id"] for p in kept], ["t1", "q1", "l1"])

    print("f) what counts as equal")
    files_of = lambda **names: {"files": {k.replace("__", "."): {"size": 1, "sha256": v} for k, v in names.items()}}  # noqa: E731
    hull = lambda mark, turn: {"files": {"b.json": {"size": 1, "sha256": mark, "content": {"hull": {"fingerprint": mark}, "rotation": turn}}}}  # noqa: E731
    for label, unit, one, two, want in (
            ("no text and no key", ("place", "P", "description"), "", None, True), ("an empty list", ("room", "P/h", "activities"), [], None, True),
            ("a default", ("room", "P/h", "swim_allowed"), False, None, True), ("a value against the default", ("room", "P/h", "swim_allowed"), True, None, False),
            ("a default in a group", ("placement", "P/h/t", "#position"), {"at": [1, 1], "yaw": 0}, {"at": [1.0, 1.0]}, True),
            ("another place", ("placement", "P/h/t", "#position"), {"at": [1, 1]}, {"at": [1, 2]}, False),
            ("False where it says something", ("world_prop", "w", "blocks"), 0, None, False), ("active is the default", ("prop_variant", "l/a", "active"), None, True, True),
            ("an empty list in the config", ("config", "", "x"), [], None, False), ("an empty object in the config", ("config", "", "x"), {}, None, True),
            ("an order with one more", ("place", "P", "rooms.#order"), ["a", "b"], ["a", "n", "b"], True), ("another order", ("place", "P", "rooms.#order"), ["a", "b"], ["b", "a"], False),
            ("a quantity", ("room_item", "P/h/k", "quantity"), 1, 5, True), ("a revision", ("quest", "q", "revision"), 1, 2, True),
            ("a new surface bake", ("prop_variant", "l/a", "#files"), files_of(m__glb="1", m__glb__surface__json="1"), files_of(m__glb="1", m__glb__surface__json="2"), True),
            ("a new mesh", ("prop_variant", "l/a", "#files"), files_of(m__glb="1"), files_of(m__glb="2"), False),
            ("a new hull fingerprint", ("place_model", "P/building", "#files"), hull("1", 0), hull("2", 0), True),
            ("a turned hull", ("place_model", "P/building", "#files"), hull("1", 0), hull("2", 90), False),
            ("no model against one", ("place_model", "P/building", "#files"), None, files_of(m__glb="1"), False)):
        check(label, (vu.same(unit, one, two), vu.same(unit, two, one)), (want, want))

    print("g) one stem, two variants")
    other = "00000000-0000-4000-8000-00000000000d"
    base = lamp((A, B))
    base["model_variants"][1]["uid"] = other
    theirs = split(None, {"props/lamp/sidecar.json": base, "props/lamp/selection.json": {"model-v2": {"full": "model-v2_7.glb"}}},
                   {"props/lamp/model_1.glb": file("m1"), "props/lamp/model-v2_7.glb": file("theirs")})
    mine_state = state(None, {"props/lamp/sidecar.json": lamp((A, B))}, {"props/lamp/model_1.glb": file("m1"), "props/lamp/model-v2_2.glb": file("mine")})
    mine = split(None, mine_state.documents, mine_state.files)
    both = {**mine, **{u: v for u, v in theirs.items() if u[1] == f"lamp/{other}"}}
    joined = vu.join(both, mine_state)
    check("stems", {v["uid"]: v["stem"] for v in joined.documents["props/lamp/sidecar.json"]["model_variants"]}, {A: "model", B: "model-v2", other: "model-v3"})
    check("files", {p: e["sha256"] for p, e in joined.files.items()}, {
        "props/lamp/model_1.glb": "sha-m1", "props/lamp/model-v2_2.glb": "sha-mine", "props/lamp/model-v3_7.glb": "sha-theirs"})
    check("the chosen model", joined.documents["props/lamp/selection.json"], {"model-v3": {"full": "model-v3_7.glb"}})
    later = split(None, joined.documents, joined.files)
    check("the same units but for the stem", [u for u in {*both, *later} if not vu.same(u, both.get(u), later.get(u))], [])

    print("h) dropped objects")
    less = {u: v for u, v in units.items() if u[:2] not in (("placement", "L1/hall/l1"), ("gallery_image", "L1/2.png"), ("world_prop", "wp_2"))}
    result = vu.join(less, same_world)
    check("a placement", [p["id"] for p in json.loads(result.rows["locations"][0]["meta"])["rooms"][0]["layout"]["props"]], ["t1"])
    check("a picture and its entries", ("world_gallery/L1/2.png" in result.files, bare(result.documents["world_gallery/L1/gallery_meta.json"])),
          (False, {"rooms": {"1.png": "hall"}, "version": 2}))
    check("a row", [r["id"] for r in result.rows["world_props"]], ["wp_1"])
    empty = vu.join({u: v for u, v in built.items() if u[0] in ("prop", "prop_variant")}, played)
    check("a place takes along what play put into it", (empty.rows["locations"], empty.rows.get("rooms", [])), ([], []))

    repairs(vu, split, state)

    print("i) the tables")
    check("every build table is known", sorted(t for t, side in world_partition.TABLES.items() if side == "build"), sorted([*vu.RECORDS, "rooms"]))
    from app.core.db import get_connection
    for table, record in vu.RECORDS.items():
        columns = {r[1]: r[5] for r in get_connection().execute(f"PRAGMA table_info({table})").fetchall()}
        check(f"key and JSON columns of {table}", ({c for c, pk in columns.items() if pk}, set(record.documents) <= set(columns)), (set(record.keys), True))


def repairs(vu, split, state):
    """Sections j to o."""
    from app.core import build_state, play_origin, props

    def placed(joined, room=0):
        return json.loads(joined.rows["locations"][0]["meta"])["rooms"][room]

    print("j) what play put into a built room")
    door = {"edge": 1, "at": 0.5, "width_m": 1.0, "type": "door", "to": "cellar"}
    window = {"edge": 2, "at": 0.5, "width_m": 1.0, "type": "window", "to": "cellar"}
    place = {"id": "P", "name": "Place", "entry_room": "cellar", "background_images": ["a.png", "c.png"], "npc_slots": [{"role": "cook", "room": "cellar"}],
             "rooms": [{"id": "hall", "name": "Hall", "layout": {
                 "x": 0, "y": 0, "w": 4, "d": 3, "openings": [door, window], "props": [
                     {"id": "p1", "prop_id": "table", "at": [1, 1], "origin": "play"}, {"id": "v1", "prop_id": "vase", "at": [0, 0], "on": "p1"}]},
                 "items": [{"item_id": "key", "quantity": 3, "play_quantity": 1, "anchors": [{"at": [1, 0]}, {"at": [2, 0], "on": "p1"}, {"at": [3, 0]}]},
                           {"item_id": "note", "quantity": 1, "play_quantity": 1, "found_by": ["demo"], "anchors": [{"at": [9, 9]}]}]},
                       {"id": "cellar", "name": "Cellar", "origin": "play", "layout": {"x": 9, "y": 9, "w": 2, "d": 2}}]}
    items = [{"id": "key", "name": "Key"}, {"id": "note", "name": "Note"}]
    shots = {f"world_gallery/P/{n}.png": file(n) for n in "ac"}
    gallery = {"world_gallery/P/gallery_meta.json": {"rooms": {"c.png": "cellar"}}}
    rows = {"locations": [row_of(place)], "rooms": [], "items": items, "rules": [], "world_props": []}
    stored = state(rows, gallery, shots)
    made = play_origin.PlayMade(frozenset(), frozenset(), frozenset(), frozenset({("P", "p1")}),
                                {("P", "hall", "key"): 1, ("P", "hall", "note"): 1}, frozenset({("P", "cellar")}))
    built_rows = copy.deepcopy(rows)
    build_state._drop_play(built_rows, made, {"P": build_state.RoomsMade(frozenset({"cellar"}), frozenset({"c.png"}))})
    known = split(built_rows, {}, {"world_gallery/P/a.png": file("a")})
    same_again = vu.join(known, stored, known)
    check("unchanged: everything as stored", bare(json.loads(same_again.rows["locations"][0]["meta"])), bare(place))
    check("... and the picture of the cellar", (same_again.files, bare(same_again.documents)), (shots, gallery))
    moved = {**known, ("placement", "P/hall/v1", "#position"): {"at": [2, 2]}, ("place", "P", "background_images"): ["b.png"],
             ("room", "P/hall", "#plan"): {**known["room", "P/hall", "#plan"], "layout.w": 5}}
    hall = placed(vu.join(moved, stored, known))
    check("a wider hall keeps the door and the view", (hall["layout"]["w"], hall["layout"]["openings"]), (5, [window, door]))
    check("a moved vase still stands on p1", hall["layout"]["props"][1], {"id": "v1", "prop_id": "vase", "at": [2, 2], "on": "p1"})
    check("the cellar's picture stays in the list", json.loads(vu.join(moved, stored, known).rows["locations"][0]["meta"])["background_images"], ["b.png", "c.png"])

    def said_by(units, before, known):
        said = []
        with patch.object(vu.logger, "warning", lambda text, *values: said.append(text % values)):
            vu.join(units, before, known)
        return said
    check("nothing is dropped, nothing is said", said_by(moved, stored, known), [])
    without = {unit: value for unit, value in known.items() if unit != ("place", "P", "background_images")}
    check("a list that goes takes the cellar's picture along, and that is said", said_by(without, stored, known),
          ['background_images of place P changed, and what play had put there goes: ["c.png"]'])
    bare_place = copy.deepcopy(place)
    del bare_place["rooms"][1], bare_place["rooms"][0]["layout"]["props"][0]
    hall = placed(vu.join(moved, state({**rows, "locations": [row_of(bare_place)]}), known))
    check("without cellar and p1 nothing comes back", (hall["layout"]["openings"], hall["layout"]["props"]),
          ([{k: v for k, v in window.items() if k != "to"}], [{"id": "v1", "prop_id": "vase", "at": [2, 2]}]))
    note = ("room_item", "P/hall/note")
    more = {**known, (*note, ""): True, (*note, "quantity"): 2, (*note, "anchors"): [{"at": [5, 5]}, {"at": [6, 6]}]}
    check("2 built notes beside play's one", placed(vu.join(more, stored, known))["items"][1], {
        "item_id": "note", "quantity": 3, "anchors": [{"at": [5, 5]}, {"at": [6, 6]}, {"at": [9, 9]}], "play_quantity": 1, "found_by": ["demo"]})
    fewer = {u: v for u, v in known.items() if u[:2] != ("room_item", "P/hall/key")}
    check("the built keys go, play's stays", [e for e in placed(vu.join(fewer, stored, known))["items"] if e["item_id"] == "key"],
          [{"item_id": "key", "quantity": 1, "play_quantity": 1, "anchors": [{"at": [3, 0]}]}])

    print("k) no path is lost")
    odd = {"props/lamp/sidecar.json": lamp(), "props/lamp/selection.json": ["x"], "props/bad/sidecar.json": [], "world_gallery/P/prompts.json": None,
           "world_gallery/P/gallery_meta.json": {}, "world_gallery/Q/gallery_meta.json": {"rooms": {"gone.png": "hall"}}, "locations/P/model3d/selection.json": 3}
    paths = {p: file(p) for p in [*odd, *lamp_files(), "world_gallery/P/a.png", "world_gallery/Q/prompts.json", "props/lamp/model-v9_1.glb", "props/lamp/raw/model_1.glb",
                                  "locations/P/x/y.bin", "locations/P/model3d/room_attic_1.glb", "ui/a.png", "loose.txt", "items/key", "door_models/s/meta.json"]}
    for label, base in (("with the stored state", state({"locations": [row_of(small_place())]}, odd, paths)), ("without one", None)):
        result = vu.join(split({"locations": [row_of(small_place())]}, odd, paths), base)
        check(label, sorted(set(paths) - set(result.files) - set(result.documents)), [])
        check(f"{label}: the odd ones are plain files", [p for p, d in odd.items() if not isinstance(d, dict) and p not in result.files], [])
        check(f"{label}: no path twice", sorted(set(result.files) & set(result.documents)), [])
    silent = ("place", "P", "#files.world_gallery/P/gallery_meta~1json")
    check("a file that says nothing is no difference", vu.same(silent, split(None, odd, paths)[silent], None))

    print("l) a new stem inside the sidecars")
    other = "00000000-0000-4000-8000-00000000000d"
    base = lamp((A, B))
    base["model_variants"][1]["uid"] = other
    # the signature props writes: tier, file name and time of the copied mesh
    signature = hashlib.md5(f"full:model_1.glb:{STAMP}".encode()).hexdigest()[:12]
    low = {"source_file": "model-v2_7.glb", "tier": "low", "created_at": STAMP}
    full = {"source_file": "model_1.glb", "copied_from": {"file": "model_1.glb", "signature": signature}, "created_at": STAMP}
    theirs = {"props/lamp/sidecar.json": base, "props/lamp/model_1.json": {"created_at": STAMP}, "props/lamp/model-v2_7.json": full, "props/lamp/model-v2_8.json": low}
    their_files = {p: file("t" + p) for p in [*theirs, "props/lamp/model_1.glb", "props/lamp/model-v2_7.glb", "props/lamp/model-v2_8.glb", "props/lamp/source-v2.png"]}
    incoming = split(None, theirs, their_files)
    mine = {"props/lamp/sidecar.json": lamp((A, B)), "props/lamp/model_1.json": {"created_at": STAMP}}
    mine_state = state(None, mine, {p: file("m" + p) for p in [*mine, "props/lamp/model_1.glb", "props/lamp/model-v2_2.glb"]})
    both = {**split(None, mine_state.documents, mine_state.files), **{u: v for u, v in incoming.items() if u[1] == f"lamp/{other}"}}
    joined = vu.join(both, mine_state)
    check("the low mesh names its full one", joined.documents.get("props/lamp/model-v3_8.json"), {**low, "source_file": "model-v3_7.glb"})
    check("a sidecar that names only the first variant stays a file", "props/lamp/model-v3_7.json" in joined.files)
    check("the renames", joined.renames, {f"props/lamp/model-v2_{n}": f"props/lamp/model-v3_{n}" for n in ("7.json", "8.json", "7.glb", "8.glb")}
          | {"props/lamp/source-v2.png": "props/lamp/source-v3.png"})
    written = {**theirs, **joined.documents, "props/lamp/model-v3_7.json": full}
    again = split(None, written, {**joined.files, **{p: file("new" + p) for p in joined.documents}})
    check("the same units", [u for u in {*both, *again} if u[1].endswith(other) and not vu.same(u, both.get(u), again.get(u))], [])
    # the FIRST variant's stem moves: the base has it as model-v2, here model-v2 is taken
    turned = lamp((A, B))
    turned["model_variants"][0].update(uid=other, stem="model-v2")
    turned["model_variants"][1].update(uid=other[:-1] + "e", stem="model-v3")
    old = hashlib.md5(f"full:model-v2_5.glb:{STAMP}".encode()).hexdigest()[:12]
    copy_of = {"source_file": "model-v2_5.glb", "copied_from": {"file": "model-v2_5.glb", "signature": old}}
    stale = {"source_file": "model-v2_5.glb", "copied_from": {"file": "model-v2_5.glb", "signature": "0ld"}}
    docs = {"props/lamp/sidecar.json": turned, "props/lamp/model-v2_5.json": {"created_at": STAMP}, "props/lamp/model-v3_6.json": copy_of, "props/lamp/model-v3_7.json": stale}
    joined = vu.join({**split(None, mine_state.documents, mine_state.files), **{u: v for u, v in split(None, docs, {
        p: file(p) for p in [*docs, "props/lamp/model-v2_5.glb", "props/lamp/model-v3_6.glb"]}).items() if u[0] == "prop_variant"}}, mine_state)
    stems = {v["uid"][-1]: v["stem"] for v in joined.documents["props/lamp/sidecar.json"]["model_variants"]}
    check("stems", stems, {"a": "model", "b": "model-v2", "d": "model-v4", "e": "model-v3"})
    new = hashlib.md5(f"full:model-v4_5.glb:{STAMP}".encode()).hexdigest()[:12]
    check("a copy that was up to date still is", joined.documents.get("props/lamp/model-v3_6.json"), {
        "source_file": "model-v4_5.glb", "copied_from": {"file": "model-v4_5.glb", "signature": new}})
    check("a stale one stays stale", (joined.documents.get("props/lamp/model-v3_7.json") or {}).get("copied_from"), {"file": "model-v4_5.glb", "signature": "0ld"})

    print("m) picks that cannot be shown")
    library = {"props/lamp/sidecar.json": lamp()}
    stored = state({"locations": [row_of(small_place())]}, library, lamp_files())
    units = split(stored.rows, stored.documents, stored.files)
    pick = ("placement", "P/hall/l1", "variant")
    no_mesh = {**units, ("prop_variant", f"lamp/{B}", "#files"): {"files": {}}}
    gone = {u: v for u, v in units.items() if u[1] != f"lamp/{B}"}
    for label, changed in (("off", {**units, ("prop_variant", f"lamp/{B}", "active"): False}), ("without a mesh", no_mesh), ("gone", gone)):
        result = vu.join(changed, stored)
        check(f"{label}: the number stays, and is reported", (placed(result)["layout"]["props"][1]["variant"], result.lost_picks), (1, ((pick, B),)))
        back = split(result.rows, result.documents, result.files)
        check(f"{label}: nothing else differs", [u for u in {*changed, *back} if not vu.same(u, changed.get(u), back.get(u))], [pick])
    new = {**gone, ("placement", "P/hall/n1", ""): True, ("placement", "P/hall/n1", "prop_id"): "lamp", ("placement", "P/hall/n1", "variant"): B}
    result = vu.join(new, stored)
    check("a new placement gets none", (placed(result)["layout"]["props"][2], (("placement", "P/hall/n1", "variant"), B) in result.lost_picks),
          ({"id": "n1", "prop_id": "lamp"}, True))
    check("a number that means a variant now", vu.join({**units, pick: 2}, stored).lost_picks, ((pick, "2"),))
    check("one that still means none", vu.join({**units, pick: 7}, stored).lost_picks, ())

    print("n) a sidecar without uids")
    raw = {"name": "Lamp", "model_variants": [{"stem": "model"}, {"stem": "model-v2", "uid": B}, {"stem": "model-v3", "uid": "junk"}]}
    folder = props._prop_dir("plain", create=True)
    (folder / "sidecar.json").write_text(json.dumps(raw), encoding="utf-8")
    uids = [e["uid"] for e in props.read_sidecar("plain", read_only=True)["model_variants"]]
    check("two readers", [e["uid"] for e in props.read_sidecar("plain", read_only=True)["model_variants"]], uids)
    named = {f"plain/{u}" for u in uids}
    check("split", {i for k, i, _ in split(None, {"props/plain/sidecar.json": raw}) if k == "prop_variant"}, named)
    props.read_sidecar("plain")
    check("the written file", [e["uid"] for e in json.loads((folder / "sidecar.json").read_text(encoding="utf-8"))["model_variants"]], uids)
    check("a stored uid stays, no two are the same", (uids[1], len(set(uids))), (B, 3))
    props.delete_variant("plain", 2)
    props.add_variant("plain")
    fresh = props.read_sidecar("plain")["model_variants"][2]
    check("a new variant on a freed stem", (fresh["stem"], fresh["uid"] in uids), ("model-v3", False))
    first = props.create_prop(name="Stool")
    check("a created prop's variant is not derived", props.read_sidecar(first["id"])["model_variants"][0]["uid"]
          == props.variant_uid(first["id"], "model", None, set()), False)
    (folder / "sidecar.json").write_text('{"name": "Plain"}', encoding="utf-8")
    only = props.read_sidecar("plain", read_only=True)["model_variants"][0]["uid"]
    check("no list at all", {i for k, i, _ in split(None, {"props/plain/sidecar.json": {"name": "Plain"}}) if k == "prop_variant"}, {f"plain/{only}"})

    print("o) the rest")
    place = small_place()
    place["rooms"][0]["layout"]["props"] += [{"prop_id": "table", "at": [3, 3], "origin": "play"}, {"prop_id": "table", "at": [2, 2]}]
    place["rooms"][0]["items"] = [{"quantity": 2, "play_quantity": 1, "found_by": ["demo"]}]
    place["rooms"] += ["text", {"name": "Nameless", "origin": "play"}, {"name": "Second", "items": [{"item_id": "key", "quantity": 1, "play_quantity": 1}]}]
    place["map3d"] = {"plan_width_m": 12.5}
    place[""] = {"": 1, "a": 2}
    odd_state = state({"locations": [row_of(place)]})
    units = split(odd_state.rows)
    check("no marks in entries without an id", [units["room", "P/hall", "layout.props.#unnamed"], units["room", "P/hall", "items.#unnamed"], units["place", "P", "rooms.#unnamed"]],
          [[{"prop_id": "table", "at": [2, 2]}], [{"quantity": 1}], ["text", {"name": "Second", "items": []}]])
    said = said_by({**units, ("room", "P/hall", "layout.props.#unnamed"): [{"prop_id": "table", "at": [1, 1]}]}, odd_state, units)
    check("play's among them goes when the list changes, and that is said", (len(said), '"at": [3, 3]' in "".join(said), "[2, 2]" in "".join(said)), (1, True, False))
    check("they are all stored again", bare(json.loads(vu.join(units, odd_state).rows["locations"][0]["meta"])), bare(place))
    check("a new place too", bare(json.loads(vu.join(units).rows["locations"][0]["meta"])["map3d"]), {"plan_width_m": 12.5})
    check("an empty key", [units["place", "P", "~3.~3"], units["place", "P", "~3.a"]], [1, 2])
    check("... in the config", vu.join(split(config={"": 1, "a": {"": []}})).config, {"": 1, "a": {"": []}})
    left = state(None, {"props/lamp/sidecar.json": lamp((A,))}, {"props/lamp/model_1.glb": file("m"), "props/lamp/source-v2.png": file("left")})
    joined = vu.join({**split(None, left.documents, left.files), **{u: v for u, v in incoming.items() if u[1] == f"lamp/{other}"}}, left)
    check("a leftover file blocks a stem", (joined.documents["props/lamp/sidecar.json"]["model_variants"][1]["stem"], joined.files["props/lamp/source-v2.png"]),
          ("model-v3", file("left")))
    many = {"name": "Many", "model_variants": [{"stem": "model" + (f"-v{n}" if n > 1 else ""), "uid": A[:-1] + str(n)} for n in range(1, 6)]}
    meshes = {f"props/lamp/{e['stem']}_1.glb": file(e["stem"]) for e in many["model_variants"]}
    shown = []
    for position in (3, 4):
        place = small_place()
        place["rooms"][0]["layout"]["props"][1]["variant"] = position
        shown.append(split({"locations": [row_of(place)]}, {"props/lamp/sidecar.json": many}, meshes)[pick])
    check("the fifth active variant has no position", shown, [A[:-1] + "4", 4])


if __name__ == "__main__":
    sys.exit(main())
