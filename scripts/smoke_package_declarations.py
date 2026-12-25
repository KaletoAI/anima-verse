"""Smoke: what a package declares instead of the core knowing it — part shapes, expressions, template skills, state flags.

Usage:
    PYTHONPATH=. ./.venv/bin/python scripts/smoke_package_declarations.py

Throwaway storage, throwaway packages written below a temp directory; no Blender, no model, no server.

By hand, from the manifest reference (docs/plugins.md):

  [1] part_shapes: a slot names the shape of a rig group. ``good`` (build 2, params) is kept; a value that is no
      mapping is dropped and the slot stays.
      with_part_shape: the shape lies UNDER the group's own params, per key and nested: shape {length .2, pods {down .1,
      back .2}} and group {length .3, pods {back .5}} give {length .3, pods {down .1, back .5}}.
      The fingerprint names the build only from 2 on: build 1 = the fingerprint of a package without the key.
  [2] expressions: the entry stands in the catalog with its set while the package is there, and in no store. The set's
      member list ends with it. A synonym for a shipped entry resolves; one that another member of the set already
      owns is left out. Deleting or renaming the package's entry is refused (409); editing it makes the world's own.
      Saving the shared set with the package's member in the list writes the list WITHOUT it.
      Without the package: entry and synonym are gone, and a world's own version of the set that names the member still
      loads, one member shorter; the stored document keeps it.
  [3] default_for: only a list of names counts.
      The storyteller's skill list: of the loaded b, a, b (one id twice) and one without an id it names a, b once each.
  [4] state flags at a start: a character carries is_wet (its package active), is_intimate (nobody active owns it),
      decency_exempt (the admin's switch) and is_sleeping. Exactly one is cleared: is_intimate, stamp included. A second
      run clears nothing.
"""
import json
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp(prefix="package-declarations-"))
os.environ["STORAGE_DIR"] = os.environ["INSTANCE_DIR"] = str(TMP / "world")
os.environ["ANIMATION_CLIPS_DIR"] = str(TMP / "clips")
from app.core import paths  # noqa: E402

paths.init(TMP / "world")
paths.init_instance(TMP / "world")
from app.core import config, db  # noqa: E402

config.load(TMP / "world" / "config.json")
db.init_schema()
from app.core import expression_sets as es, extension_rig, flag_lifecycle  # noqa: E402
from app.models import character as ch  # noqa: E402
from app.plugins import loader, registry  # noqa: E402

FAILED = []


def check(label, got, want):
    ok = got == want
    print(f"  {'ok  ' if ok else 'FAIL'} {label}" + ("" if ok else f": got {got!r}, want {want!r}"))
    if not ok:
        FAILED.append(label)


def package(text):
    folder = TMP / "plugins" / f"demo{len(list((TMP / 'plugins').glob('*'))) if (TMP / 'plugins').exists() else 0}"
    folder.mkdir(parents=True)
    (folder / "plugin.yaml").write_text(text, encoding="utf-8")
    return loader._parse_package(folder, yaml.safe_load(text))


def active(*packs):
    registry.clear_registry()
    for pack in packs:
        registry.register_package(pack)


SLOT = """
id: demo
name: Demo
version: 1.0.0
body_slots:
  - id: demo_slot
    attributes:
      part: {type: select, options: ["off", "on"]}
    rigs:
      - {id: good, op: appendage_chain, chains: [[{bone: DemoA, parent: Hips}]]}
      - {id: bad, op: appendage_chain, chains: [[{bone: DemoB, parent: Hips}]]}
    mesh_part:
      switch: part
      rigs: {good: {params: {}}, bad: {params: {}}}
    part_shapes:
      good: {build: %d, params: {length: 0.2, pods: {down: 0.1, back: 0.2}}}
      bad: nonsense
"""


def part_shapes():
    print("[1] part shapes")
    pack = package(SLOT % 2)
    slot = pack.body_slots[0]
    check("the good one stays, the malformed one is dropped", sorted(slot.part_shapes), ["good"])
    active(pack)
    group = {"id": "good", "op": "attached_part", "params": {"length": .3, "pods": {"back": .5}}}
    check("the group's own values win per key", extension_rig.with_part_shape(group)["params"],
          {"length": .3, "pods": {"down": .1, "back": .5}})
    check("the group itself is untouched", group["params"], {"length": .3, "pods": {"back": .5}})
    check("build 2 is in the fingerprint", extension_rig._shape_build(group), {"shape_build": 2})
    active(package(SLOT % 1))
    check("build 1 is not", extension_rig._shape_build(group), {})
    active()
    check("no package, no shape", extension_rig.part_shape("good"), None)


EXPRESSIONS = """
id: demo
name: Demo
version: 1.0.0
expressions:
  entries:
    demo_grin: {set: humanoid, label: Demo grin, prompt: a demo grin, synonyms: [Demo-Smirk]}
    demo_nowhere: {set: no_such_set, prompt: x}
    demo_empty: {set: humanoid}
  synonyms:
    neutral: [demo_blank, %s]
"""


def refused(fn):
    try:
        fn()
    except es.ExpressionSetError as e:
        return e.status
    return "accepted"


def expressions():
    print("[2] expressions")
    active()
    plain = es.catalog_snapshot()
    members = plain.sets["humanoid"].members
    other = next(k for k in members if k != "neutral" and plain.entries[k]["synonyms"])
    owned = plain.entries[other]["synonyms"][0]
    pack = package(EXPRESSIONS % json.dumps(owned))
    check("an entry without a prompt is dropped", sorted(pack.expressions["entries"]), ["demo_grin", "demo_nowhere"])
    active(pack)
    cat = es.catalog_snapshot()
    check("the entry stands, of the package", (cat.entries["demo_grin"]["prompt"], cat.entries["demo_grin"]["_store"]),
          ("a demo grin", es.PACKAGE_STORE))
    check("an unknown set brings nothing", "demo_nowhere" in cat.entries, False)
    check("its set ends with it", cat.sets["humanoid"].members, (*members, "demo_grin"))
    check("synonym added, a taken one left out",
          ("demo_blank" in cat.entries["neutral"]["synonyms"], owned in cat.entries["neutral"]["synonyms"]), (True, False))
    check("another revision", cat.revision != plain.revision, True)
    check("delete refused", refused(lambda: es.edit_entry("delete", "demo_grin", {}, set_id="humanoid")), 409)
    check("rename refused", refused(lambda: es.edit_entry("rename", "demo_grin", {"new_key": "x"}, set_id="humanoid")), 409)
    es.edit_entry("update", "demo_grin", {"prompt": "the world's grin"}, set_id="humanoid")
    cat = es.catalog_snapshot()
    check("an edit makes the world's own", (cat.entries["demo_grin"]["prompt"], cat.entries["demo_grin"]["_store"]),
          ("the world's grin", "world"))
    es.edit_entry("delete", "demo_grin", {}, set_id="humanoid")
    check("deleting that brings the package's back", es.catalog_snapshot().entries["demo_grin"]["prompt"], "a demo grin")

    # A write to the shared file never carries anything of the package (the file is caught here, not written).
    written = []
    with patch.object(es.pose_catalog, "write_shared_document", lambda axis, doc: written.append(json.loads(json.dumps(doc)))):
        entry = es.catalog_snapshot().entries["neutral"]
        es.edit_entry("update", "neutral", {"prompt": "calm", "synonyms": [*entry["synonyms"], "demo_new"]}, set_id="humanoid")
        spec = es.catalog_snapshot().sets["humanoid"]
        es.replace_set("humanoid", {"label": "Changed", "default": spec.default, "members": list(spec.members)}, store="shared")
    check("shared entry: the new word, not the package's",
          ("demo_new" in written[0]["entries"]["neutral"]["synonyms"], "demo_blank" in written[0]["entries"]["neutral"]["synonyms"]),
          (True, False))
    check("shared set: without the package's member", tuple(written[1]["groups"]["humanoid"]["members"]), members)

    # The world's own version of a set with the package's member in it, then the package leaves.
    shared, _world = es._documents()
    own = shared["groups"]["humanoid"]
    es.replace_set("humanoid", {**own, "members": [*own["members"], "demo_grin"]}, store="world")
    check("the world's version has it", es.catalog_snapshot().sets["humanoid"].members[-1], "demo_grin")
    active()
    gone = es.catalog_snapshot()
    check("without the package: no entry, no synonym", ("demo_grin" in gone.entries, "demo_blank" in gone.entries["neutral"]["synonyms"]),
          (False, False))
    check("the world's set works without it", gone.sets["humanoid"].members, members)


def skills():
    print("[3] default_for")
    text = "id: demo\nname: Demo\nversion: 1.0.0\nskills:\n  - {skill_id: demo_a, class: A, default_for: [one, ' two ']}\n  - {skill_id: demo_b, class: B, default_for: one}\n"
    active(package(text))
    check("a list of names", (registry.default_skill_ids_for("one"), registry.default_skill_ids_for("two"),
                              registry.default_skill_ids_for("three")), (["demo_a"], ["demo_a"], []))
    from types import SimpleNamespace
    from app.models import storyteller
    loaded = SimpleNamespace(skills=[SimpleNamespace(SKILL_ID=i) for i in ("b", "a", "b", "")])
    with patch("app.core.dependencies.get_skill_manager", return_value=loaded):
        check("storyteller names each skill once", [s.SKILL_ID for s in storyteller._loaded_skills()], ["a", "b"])


def flags():
    print("[4] ownerless state flags")
    ch.save_character_profile("Runa", {"character_name": "Runa", "template": "human-default"}, create_new=True)
    for flag in ch.STATE_FLAG_COLUMNS:
        ch.set_state_flag("Runa", flag, True)
    active(package("id: demo\nname: Demo\nversion: 1.0.0\nstate_flags:\n  - {flag: is_wet, label: Wet, cleared_by: demo_a}\n"))
    check("one cleared", flag_lifecycle.clear_ownerless_flags(), 1)
    check("the one nobody owns", ch.get_state_flags("Runa"),
          {"is_sleeping": True, "is_wet": True, "is_intimate": False, "decency_exempt": True})
    check("its stamp went with it", "is_intimate" in (ch.get_character_profile("Runa").get("state_flag_since") or {}), False)
    check("nothing left to do", flag_lifecycle.clear_ownerless_flags(), 0)


part_shapes()
expressions()
skills()
flags()
print(f"{len(FAILED)} failed" if FAILED else "all checks passed")
sys.exit(1 if FAILED else 0)
