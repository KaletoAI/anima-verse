#!/usr/bin/env python3
"""Smoke: a world knows that it is a variant (app/core/variant.py), and the build export carries the done-markers.

Usage: PYTHONPATH=$PWD ./.venv/bin/python scripts/smoke_variant_identity.py

Runs on a world in a temp folder, without a server. Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md § 2 and 3.
EXPECTED VALUES, by hand from docs/superpowers/plans/2026-12-23-world-variants-stage2.md Task 1:

  a  source   every world_kv key and schema_meta key a boot migration (engine_stamp.ENGINE_PARTS, *migrat*.py) uses, and every key
              named like a done-marker anywhere, is in world_partition.BUILD_MARKERS or in NOT_BUILD below with its reason. Both
              lists name only keys the code still has. A new marker in a made-up module is reported by name.
              A marker only a package uses is explained by that package's manifest (world_kv, any side), never by a list here. Of
              three made-up markers, own_v1 (package, declared), bare_v1 (package, not declared) and core_v1 (core, declared by a
              package), only own_v1 is explained.
  b  export   BOOTED runs the migrations named there on an empty world. Of their markers these write build data -> in the manifest:
                world_kv     places (rooms, props), ground room, floor rooms, exit doors, entry room, discovery scale, state prompt
                             drops, and the two hair migrations (they delete and make items)                                = 9
                schema_meta  rooms key, map icons, story arcs, expression sets                                              = 4
              Not in it: migrated_height_cm (profiles only), day_cursor:<name> (play).
              The shared expression catalog (a copy) holds an entry in no set whose key names the refused character. The world
              stores it in expression_sets_v1 ["demo-minor smile"]; the manifest has null there, and no name in any marker.
              expression_sets_migration.ungrouped_shared_keys() computes the stored value again. (Commit 671e459a6 exported
              the list: "null for ..." and "no character is named in them" fail there.)
              A marker that is added alone: same signature, tick -> unchanged; written by hand -> a new export with it.
  c  why      the same records without any marker: the migrations run again, the entry room is gone and the hairstyle nobody owns
              is deleted. With the markers of the manifest, null computed, both stay.
  d  FORMAT 1 read_current -> OlderFormat naming "write a new build export"; ticks -> settling, written, unchanged; then format 3
              with markers, the number one higher
  e  identity no variant.json -> link() None, is_variant() False. A good one -> its four values. Damaged: no JSON, a list, empty,
              one of the four keys missing, empty or no text, a base that is no absolute path, a folder -> VariantDamaged naming
              the file, each time it is asked. The answer is kept per storage folder: a second world is asked anew.
              A damaged world: GET of the route -> 500 with a text that names variant.json, with and without an export
  f  variant  write_export -> Refusal "This world is a variant. ...", the route -> 409 in English and German; enabled False,
              tick -> off, a request is dropped, not a file of the export changes
"""
import ast
import json
import logging
import re
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
from smoke_world_partition import Scan, python_sources  # noqa: E402

FAILURES = []
ADULT, MINOR = "demo-adult", "demo-minor"
UNGROUPED = f"{MINOR} smile"        # an admin names an expression as they like

_PROFILES = "changes characters only; a variant starts without any"
_CLOCK = "the clock of this world, no marker"
#: Keys a migration uses that do not travel, with the reason.
NOT_BUILD = {
    "world_kv": {
        **dict.fromkeys((
            "migrated_height_cm", "migrated_dead_appearance_tokens", "migrated_legacy_workflow_specs_v2",
            "migration.stale_templates_v1", "migration.prune_stale_stats_v1", "migration.room_stand_v1",
            "dropped_removed_fit_globs", "dropped_model_pipeline_key", "rekeyed_figure_bodies", "stamped_outfit_model_figures",
            "stamped_base_heads", "stamped_base_pictures", "remade_model_fit_views", "migration:fit_acceptance_voids_recovered"), _PROFILES),
        "migration.storyteller_speaker_v1": "renames the speaker of stored utterances, which are play",
        **dict.fromkeys(("game_time.anchor_game", "game_time.anchor_real"), _CLOCK),
        **dict.fromkeys(("world.temperature", "world.weather"), "read, moved into the config and deleted; no marker"),
    },
    "schema_meta": {
        "version": "init_schema writes it at every boot",
        **dict.fromkeys(("inventory_expires_at_purged", "known_locations_backfill_v1", "outfit_intent_migrated_v1",
                         "pose_catalog_fields_v1", "state_meta_legacy_purged_v1"), _PROFILES),
        "summaries_partner_unique_v2": "rebuilds the table of summaries, which are play",
        "prop_run_members_v1": "running furniture actions are play",
        "improvement_steps_fulfilled_v1": "the work list of this server is play",
    },
}

#: (module, function): the migrations a booted world has run here; only ones that leave the shared library alone.
BOOTED = (
    ("app.core.expression_sets_migration", "migrate_catalog_metadata"),
    ("app.core.places_migration", "migrate_places_once"),
    ("app.core.discovery_scale_migration", "migrate_discovery_scale_once"),
    ("app.core.skill_drop_migration", "migrate_skill_drop_blocks_once"),
    ("app.core.height", "migrate_height_to_profile_once"),
    ("app.models.world", "migrate_ground_rooms_once"),
    ("app.models.world", "migrate_floor_rooms_once"),
    ("app.models.world", "migrate_room_exits_once"),
    ("app.models.world", "migrate_clear_entry_rooms_once"),
    ("app.core.hair_migration", "delete_all_hair_once"),
    ("app.core.figure_migration", "migrate_hairstyles_once"),
)
MARKERS_KV = {
    "migration.places_v1": "1", "migration.ground_room_v1": "done", "migration.floor_rooms_v1": "done",
    "migration.room_exit_doors_v1": "done", "migration.clear_entry_room_v1": "done", "discovery_scale": "stat",
    "migration:skill_drop_blocks_removed": "1", "migrated_hair_from_body": "1", "migrated_hairstyle_items": "1",
}
MARKERS_META = ["expression_sets_v1", "map_icons_removed_v1", "rooms_composite_pk_v1", "story_arcs_dropped_v1"]


def check(label, actual, expected=True):
    ok = actual == expected
    print(f"  {'ok  ' if ok else 'FAIL'} {label}" + ("" if ok else f"\n         got      {actual!r}\n         expected {expected!r}"))
    if not ok:
        FAILURES.append(label)


# --- a) the source -----------------------------------------------------------------------------------------------------

PROBE = '''
from app.core.db import transaction

def migrate_probe_once(conn):
    conn.execute("INSERT INTO world_kv (key, value) VALUES (?, ?)", ("zz_probe_v1", "1"))
    conn.execute("INSERT INTO schema_meta (key, value) VALUES " "('zz_schema_v1', '1')")
    conn.execute("INSERT INTO schema_meta (key, value) VALUES (?, '1')", (conn.name,))
'''


def used_keys(scan, parts):
    """``({"world_kv": keys, "schema_meta": keys}, keys of schema_meta nobody can read off the code)`` of the migrations: a
    module named *migrat*, a function in ``parts``; and every key that is named like a marker, wherever it is used."""
    def migrates(label, function):
        return "migrat" in label.rsplit("/", 1)[-1] or function in parts.get(label, ())

    keys, unknown = {"world_kv": set(), "schema_meta": set()}, []
    for (label, function), names in scan.kv_keys():
        for text, exact in names or ():
            if exact and (migrates(label, function) or re.match(r"migration[.:]|migrated_|world\.migration\.", text)):
                keys["world_kv"].add(text)
    for module in scan.modules.values():
        for node in module.nodes:
            if isinstance(node, ast.Constant) and isinstance(node.value, str) \
                    and re.search(r"INSERT\s+(OR\s+\w+\s+)?INTO\s+schema_meta\b", node.value, re.I):
                key = re.search(r"VALUES\s*\(\s*'([^']+)'", node.value, re.I)
                if key:
                    keys["schema_meta"].add(key.group(1))
                else:
                    unknown.append(module.label)
    return keys, unknown


def by_manifest(scan, declared):
    """The world_kv keys only packages use and a package's manifest declares: ``declared`` is {key prefix: side}."""
    core, package = set(), set()
    for (label, _function), names in scan.kv_keys():
        (package if label.startswith("plugins/") else core).update(text for text, _exact in names or ())
    return {key for key in package - core if any(key.startswith(prefix) for prefix in declared)}


def check_source():
    from app.plugins.loader import package_world_kv
    from app.core import world_partition as partition
    from app.core.engine_stamp import ENGINE_PARTS
    listed = getattr(partition, "BUILD_MARKERS", {"world_kv": (), "schema_meta": ()})
    scan = Scan(python_sources([(ROOT / "app", "app", "app"), (ROOT / "plugins", "plugins", "plugins")]))
    keys, unknown = used_keys(scan, ENGINE_PARTS)
    packages = {"world_kv": by_manifest(scan, package_world_kv()), "schema_meta": set()}
    check("every key written to schema_meta can be read off the code", unknown, [])
    for table in ("world_kv", "schema_meta"):
        explained = set(listed[table]) | set(NOT_BUILD[table]) | packages[table]
        check(f"{table}: every marker travels or has a reason ({len(keys[table])})", sorted(keys[table] - explained), [])
        check(f"{table}: no marker travels and has a reason not to", sorted(set(listed[table]) & set(NOT_BUILD[table])), [])
        check(f"{table}: no reason for a key nobody uses", sorted(set(NOT_BUILD[table]) - keys[table]), [])
    check("every marker that travels exists", [sorted(set(listed[t]) - keys[t]) for t in ("world_kv", "schema_meta")], [[], []])
    check("every marker that travels has a side, and it is play",
          sorted(k for k in listed["world_kv"] if partition.side_of_kv(k) != partition.PLAY), [])
    probe, unknown = used_keys(Scan([("app/core/probe_migration.py", "app.core.probe_migration", PROBE)]), {})
    check("a new marker is reported by name", (probe, unknown),
          ({"world_kv": {"zz_probe_v1"}, "schema_meta": {"zz_schema_v1"}}, ["app/core/probe_migration.py"]))
    write = 'def run(conn):\n    conn.execute("INSERT INTO world_kv (key, value) VALUES (?, ?)", ("migration.{}", "1"))\n'
    made_up = Scan([("plugins/demo/own.py", "plugins.demo.own", write.format("own_v1")),
                    ("plugins/demo/bare.py", "plugins.demo.bare", write.format("bare_v1")),
                    ("app/core/core.py", "app.core.core", write.format("core_v1"))])
    check("a package's marker is explained by its manifest only",
          by_manifest(made_up, {"migration.own_v1": "play", "migration.core_v1": "play"}), {"migration.own_v1"})


# --- the world ---------------------------------------------------------------------------------------------------------

def own_catalog(work):
    """Read the shared expression catalog from a copy with one more entry, which is in no set."""
    from app.core import pose_catalog
    shipped = pose_catalog.catalog_path
    document = json.loads(shipped("expression").read_text(encoding="utf-8"))
    document["entries"][UNGROUPED] = {"prompt": "a quiet smile", "synonyms": []}
    copy = work / "expression.json"
    copy.write_text(json.dumps(document), encoding="utf-8")
    pose_catalog.catalog_path = lambda axis: copy if axis == "expression" else shipped(axis)
    pose_catalog.reload_catalogs()


def boot():
    import importlib
    for module, name in BOOTED:
        getattr(importlib.import_module(module), name)()


def seed():
    from app.core.db import transaction
    from app.models import character, inventory, world
    assert world.upsert_location({"id": "L1", "name": "House", "entry_room": "hall", "rooms": [{"id": "hall", "name": "Hall"}]},
                                 sync_world=False)
    for name, age in ((ADULT, "30"), (MINOR, "16-17")):
        assert character.save_character_profile(name, {"name": name, "template": "human-default", "age": age}, create_new=True)
    inventory.add_item("Short bob", category="garment", item_id="item_bob",
                       garment={"kind": "hair", "slot": "hair", "mesh_mode": "hairdeck"})
    with transaction() as conn:
        conn.execute("INSERT INTO world_kv (key, value) VALUES (?, 'Y0001-D001')", (f"day_cursor:{ADULT}",))


def content(folder):
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


def refusal_of(work):
    try:
        return "no refusal", work()
    except Exception as e:  # noqa: BLE001 — which one it is, is what is checked
        return type(e).__name__, str(e)


def check_markers(root):
    from app.core import build_export
    from app.core.db import get_connection, transaction
    from app.models import inventory, world
    print("b) The markers in the export")
    check("the first export", build_export.write_export()["number"], 1)
    manifest = build_export.read_current(root)
    markers = manifest.get("markers") or {"world_kv": {}, "schema_meta": {}}
    check("format", manifest["format"], 3)
    check("world_kv", markers["world_kv"], MARKERS_KV)
    check("schema_meta", sorted(markers["schema_meta"]), MARKERS_META)
    stored = dict(tuple(row) for row in get_connection().execute("SELECT key, value FROM schema_meta"))
    check("the world stores the ungrouped expression", json.loads(stored["expression_sets_v1"]), [UNGROUPED])
    check("null for the marker whose value is computed, else the stored values", markers["schema_meta"],
          {k: stored[k] if k != "expression_sets_v1" else None for k in MARKERS_META})
    check("no character is named in them", [n for n in (ADULT, MINOR) if n in json.dumps(markers).casefold()], [])
    world.set_world_setting("hull_wall_kinds_cleanup_v1", "done")
    check("a marker alone is no change", [build_export.tick() for _ in range(2)], ["unchanged"] * 2)
    check("... but written by hand it goes in", (build_export.write_export()["written"],
          build_export.read_current(root).get("markers", {}).get("world_kv")),
          (True, {**MARKERS_KV, "hull_wall_kinds_cleanup_v1": "done"}))

    print("c) What a world without them loses")
    markers = build_export.read_current(root).get("markers") or {}

    def computed():
        from app.core.expression_sets_migration import ungrouped_shared_keys
        return json.dumps(ungrouped_shared_keys())

    def booted_again(carried):
        """Boot with the ``carried`` markers and no others -> (entry room, whether the hairstyle is there)."""
        with transaction() as conn:
            conn.execute("DELETE FROM world_kv")
            conn.execute("DELETE FROM schema_meta WHERE key != 'version'")
            for table, values in carried.items():
                conn.executemany(f"INSERT INTO {table} (key, value) VALUES (?, ?)",
                                 [(key, computed() if value is None else value) for key, value in values.items()])
        boot()
        return world.get_location_by_id("L1").get("entry_room"), inventory.get_item("item_bob") is not None

    # the way a new variant starts: the build is there, nobody lives in it
    with transaction() as conn:
        conn.execute("DELETE FROM characters")
    check("with the markers", booted_again(markers), ("hall", True))
    check("... and the computed value is the one the world had", get_connection().execute(
        "SELECT value FROM schema_meta WHERE key='expression_sets_v1'").fetchone()[0], stored["expression_sets_v1"])
    check("without them", booted_again({}), ("", False))


def check_old_format(root):
    from app.core import build_export, build_state
    print("d) An export of FORMAT 1")
    build_export.FORMAT = build_state.FORMAT = 1
    try:
        number = build_export.write_export()["number"]
    finally:
        build_export.FORMAT = build_state.FORMAT = 3
    path = root / "build_export/exports" / str(number) / "manifest.json"
    old = json.loads(path.read_text(encoding="utf-8"))
    old.pop("markers", None)
    path.write_text(json.dumps(old), encoding="utf-8")
    check("the folder is one of FORMAT 1", old["format"], 1)
    kind, text = refusal_of(lambda: build_export.read_current(root))
    check("a reader is told what to do", (kind, "write a new build export" in text), ("OlderFormat", True))
    check("the ticks write it again", [build_export.tick() for _ in range(3)], ["settling", "written", "unchanged"])
    kind, manifest = refusal_of(lambda: build_export.read_current(root))
    check("as FORMAT 3", kind == "no refusal" and (manifest["format"], manifest["number"], sorted(manifest.get("markers", {}))),
          (3, number + 1, ["schema_meta", "world_kv"]))


def check_identity(root, work):
    from app.core import paths, variant
    print("e) Who is a variant")
    check("no variant.json", (variant.link(), variant.is_variant()), (None, False))
    good = {"base": str(work / "base"), "base_id": "0a1b", "name": "Winter", "created_at": "2026-12-23T10:00:00+00:00"}
    damaged = {"no JSON": "{", "empty": "", "a list": "[]", "no absolute path": json.dumps({**good, "base": "worlds/base"})}
    for key in good:
        damaged[f"{key} missing"] = json.dumps({k: v for k, v in good.items() if k != key})
        damaged[f"{key} empty"] = json.dumps({**good, key: " "})
        damaged[f"{key} no text"] = json.dumps({**good, key: 7})
    for number, (label, text) in enumerate(damaged.items()):
        world = work / f"damaged{number}"
        world.mkdir()
        (world / variant.VARIANT_FILE).write_text(text, encoding="utf-8")
        paths.init(world)
        said = [refusal_of(ask) for ask in (variant.link, variant.is_variant)]
        check(label, [(kind, str(world / "variant.json") in text) for kind, text in said], [("VariantDamaged", True)] * 2)
    world = work / "folder"
    (world / variant.VARIANT_FILE).mkdir(parents=True)
    paths.init(world)
    check("a folder of that name", refusal_of(variant.link)[0], "VariantDamaged")
    world = work / "good"
    world.mkdir()
    (world / variant.VARIANT_FILE).write_text(json.dumps(good), encoding="utf-8")
    paths.init(world)
    link = variant.link()
    check("a good one", (link.base, link.base_id, link.name, link.created_at),
          (work / "base", "0a1b", "Winter", "2026-12-23T10:00:00+00:00"))
    check("is_variant", variant.is_variant())
    (world / variant.VARIANT_FILE).unlink()
    check("read once per storage folder", variant.link() is link)
    check_damaged_page(root, work / "damaged0")
    paths.init(root)
    check("the first world still is none", variant.is_variant(), False)
    return good


def check_damaged_page(root, world):
    """What the Setup page gets in a damaged variant, without an export and with one."""
    from fastapi import HTTPException
    from app.core import paths
    from app.core.db import init_schema
    from app.routes import build_export as route
    paths.init(world)
    init_schema()
    for label in ("without an export", "with one"):
        try:
            answer = route.get_build_export()
        except Exception as e:  # noqa: BLE001 — an exception that is no HTTPException is the bare 500
            answer = isinstance(e, HTTPException) and (e.status_code, str(world / "variant.json") in e.detail)
        check(f"the page of a damaged variant, {label}", answer, (500, True))
        shutil.copytree(root / "build_export", world / "build_export", dirs_exist_ok=True)


def check_variant(root, good):
    from fastapi import HTTPException
    from app.core import build_export, variant
    from app.routes import build_export as route
    print("f) A variant writes no export")
    (root / variant.VARIANT_FILE).write_text(json.dumps(good), encoding="utf-8")
    variant._links.clear()          # what a restart does
    before = content(root / "build_export")
    kind, text = refusal_of(build_export.write_export)
    check("write_export", (kind, text.startswith("This world is a variant. ")), ("Refusal", True))
    for lang, start in (("en", "This world is a variant. "), ("de", "Diese Welt ist eine Variante. ")):
        try:
            route.post_build_export(lang)
            answer = None
        except HTTPException as e:
            answer = e.status_code, e.detail.startswith(start)
        check(f"the route, {lang}", answer, (409, True))
    build_export.request()
    check("enabled, tick", (build_export.enabled(), build_export.tick()), (False, "off"))
    check("the request is dropped", build_export._requested.is_set(), False)
    check("nothing was written", content(root / "build_export") == before)


def main():
    work = Path(tempfile.mkdtemp(prefix="variant-identity-"))
    root = work / "world"
    root.mkdir()
    from app.core import paths
    paths.init(root)
    paths.init_instance(work / "instance")
    try:
        print("a) Every marker is accounted for")
        check_source()
        from app.core import db
        logging.disable(logging.INFO)
        db.init_schema()
        for name in ("build_export", "build_export_route", "build_state", "variant_age"):     # what is refused here is refused on purpose
            logging.getLogger(name).propagate = False
        own_catalog(work)
        boot()
        seed()
        check_markers(root)
        check_old_format(root)
        check_variant(root, check_identity(root, work))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    print(f"FAIL smoke_variant_identity: {FAILURES}" if FAILURES else "PASS smoke_variant_identity")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
