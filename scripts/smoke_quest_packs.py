#!/usr/bin/env python3
"""Smoke: quest and story packs across two worlds (quest stage 5, task 2).

Two throwaway worlds; world B runs in a child process (paths.init(<tmpdir>) BEFORE importing any world-DB module,
one world per process). No server, no LLM (the suggestion runs against a stub llm_call).

Usage:
    ./.venv/bin/python scripts/smoke_quest_packs.py

FIXTURE
    World A: locations inn (hall) and market (square), character Bram, library prop "crate".
    Template "Stall errand": roles giver (character, pinned to Bram), place (location, "a market", NOT pinned),
    step s1 at_place place, reward place_prop crate near place; repeat cooldown 7200. A story "The fair" with cast
    [Bram, Cora-not-here]... (Cora does not exist in A either: a frame may name anyone).
    World B: locations harbour (pier) and bazaar (stalls); characters Bram and Dina; no props.

WHAT FOLLOWS BY HAND (plan 2026-12-08-quest-stage5.md rulings 3 and 4)
  A (export)
  (a) export_quest -> manifest type "quest", dependencies == [{role giver, kind character, binding {name Bram},
      pack_id "character-bram" (the marketplace id: type + lowercase slug), label "Bram"}], types == ["at_place", "place_prop"], props == ["crate"],
      db/quest.json keeps repeat {"mode": "cooldown", "cooldown_s": 7200}, translations {"de": {"title":
      "Marktbotengang", "summary": "Hilf {giver} bei {place}.", "steps": {"s1": "Geh nach {place}"}}} and both
      dependencies-only role pinned.
  (b) an unkept auto template is refused (ValueError); content_io.export_zip_for("quest", id) is the same pack.
  (c) export_story -> type "story", dependencies pack ids ["character-bram", "character-cora"].
  B (import)
  (d) preview: giver pinned (Bram exists in B), place open, both rebindable False, no issues, prop crate present False.
  (e) import without a binding for place -> ImportRefused, exactly one issue (bindings.place, unbound); no template
      was written (count 0). Binding place to a location "nowhere" -> code unknown_location (the binding check).
  (f) one-click install_without_binding -> ImportRefused code needs_binding.
  (m) malformed packs never crash and never write: manifest dependencies 5 -> preview still works; db/quest.json
      without a title -> ValueError, no template, prop crate NOT installed; a manifest over 1 MiB -> ValueError;
      a story with cast_names 5 -> preview with no roles; a step whose on_done is 7 -> preview works and the import
      stores exactly one template, as a draft (validate_template reports the shape).
  (g) import with place = bazaar (plus a junk key, dropped) -> template origin import, kept, state ready, dependencies giver=Bram and
      place=bazaar, repeat and translations kept; prop crate now in the library.
  (h) a pack whose pinned giver is "Zed" (absent in B) -> preview status missing, rebindable True (open role place has
      rebindable False) + one missing_dependency issue naming "character-zed" and, with a seeded catalog cache offering
      it, "offered by Shop"; import with no binding for giver -> ImportRefused [(roles.giver, missing_dependency)];
      import with an invalid binding giver = "Nobody" -> ImportRefused [(bindings.giver, unknown_character)];
      import with a valid binding giver = "Dina" (and place = "bazaar") -> ready template whose dependencies pin the
      new binding [{role giver, binding {name Dina}}, {role place, binding {location_id bazaar}}].
  (i) a pack with an unknown condition type "moon_phase" -> preview issue unknown_type; import refused.
  (j) story: preview Bram pinned, Cora open; import without Cora -> refused (unbound); Cora -> Bram -> refused
      (duplicate); with Cora -> Dina -> draft
      story with cast [Bram, Dina], chapters as exported.
  (k) suggest_bindings with a stub LLM answering {"place": {"location_id": "bazaar"}, "giver": {...},
      "bogus": {...}} -> bindings {place: bazaar} only (giver is pinned, bogus is no open role).
  (l) parse_suggestion reads a fenced and an unfenced JSON object; garbage -> {}.
"""
from __future__ import annotations

import base64
import io
import json
import os
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

FAILURES: list[str] = []
CHECKS = 0


def check(label: str, cond: bool, detail: str = "") -> None:
    global CHECKS
    CHECKS += 1
    print(f"  {'ok  ' if cond else 'FAIL'} {label}" + (f" ({detail})" if detail and not cond else ""))
    if not cond:
        FAILURES.append(label)


def _init(prefix: str):
    tmp = tempfile.mkdtemp(prefix=prefix)
    os.environ["STORAGE_DIR"] = tmp
    os.environ["ANIMATION_CLIPS_DIR"] = str(Path(tmp) / "clips")
    from app.core import paths
    paths.init(tmp)
    from app.core import db, quest_types
    db.init_schema()
    quest_types.register()
    return tmp


def _loc(world, loc, room, x):
    world.upsert_location({"id": loc, "name": loc.capitalize(), "entry_room": room, "pos_x": x, "pos_z": 0.0,
                           "rooms": [{"id": room, "name": room.capitalize()}]}, sync_world=False)


def _manifest(blob: bytes) -> dict:
    with zipfile.ZipFile(io.BytesIO(blob)) as zf:
        return json.loads(zf.read("manifest.json"))


def _data(blob: bytes, name: str) -> dict:
    with zipfile.ZipFile(io.BytesIO(blob)) as zf:
        return json.loads(zf.read(name))


def _repack_manifest(blob: bytes, edit) -> bytes:
    return _repack(blob, edit, entry="manifest.json")


def _repack(blob: bytes, edit_quest, entry: str = "db/quest.json") -> bytes:
    """The same pack with one JSON entry changed by edit_quest(dict) (a hand-made foreign pack)."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(blob)) as src, zipfile.ZipFile(out, "w") as dst:
        for info in src.infolist():
            raw = src.read(info)
            if info.filename == entry:
                data = json.loads(raw)
                edit_quest(data)
                raw = json.dumps(data).encode()
            dst.writestr(info.filename, raw)
    return out.getvalue()


def phase_a() -> dict:
    _init("quest-packs-a-")
    from app.core import content_io, props, quest_packs
    from app.models import character as chars, quest_stories, quests, world
    for loc, room, x in (("inn", "hall", 0.0), ("market", "square", 30.0)):
        _loc(world, loc, room, x)
    assert chars.save_character_profile("Bram", {"current_location": "inn", "current_room": "hall"},
                                        create_new=True)
    props.create_prop(prop_id="crate", name="Crate", width_m=0.6, depth_m=0.6, height_m=0.6)
    tpl_translations = {
        "de": {
            "title": "Marktbotengang",
            "summary": "Hilf {giver} bei {place}.",
            "steps": {"s1": "Geh nach {place}"},
        },
    }
    tpl = quests.create_template(
        title="Stall errand", summary="Help {giver} at {place}.",
        roles=[{"key": "giver", "kind": "character", "description": "who asks"},
               {"key": "place", "kind": "location", "description": "a market"}],
        giver_role="giver",
        steps=[{"id": "s1", "text": "Go to {place}", "condition": {"type": "at_place", "params": {"place": "place"}}}],
        rewards=[{"key": "r1", "type": "place_prop", "params": {"prop_id": "crate", "near": "place"}}],
        translations=tpl_translations,
        repeat={"mode": "cooldown", "cooldown_s": 7200},
        dependencies=[{"role": "giver", "binding": {"name": "Bram"}}], state="ready")
    print("(a) export quest")
    blob = quest_packs.export_quest(tpl["id"])
    m = _manifest(blob)
    data = _data(blob, "db/quest.json")
    check("type quest", m["type"] == "quest")
    check("dependencies", m["dependencies"] == [{"role": "giver", "kind": "character", "binding": {"name": "Bram"},
                                                 "pack_id": "character-bram", "label": "Bram"}], str(m["dependencies"]))
    check("types", m["types"] == ["at_place", "place_prop"], str(m["types"]))
    check("props", m["props"] == ["crate"], str(m["props"]))
    check("repeat travels", data.get("repeat") == {"mode": "cooldown", "cooldown_s": 7200})
    check("translations travel", data.get("translations") == tpl_translations, str(data.get("translations")))
    print("(b) refusals + dispatcher")
    auto = quests.create_template(title="Gen", roles=[], steps=[], origin="auto", kept=False)
    try:
        quest_packs.export_quest(auto["id"])
        check("unkept auto refused", False)
    except ValueError:
        check("unkept auto refused", True)
    check("dispatcher", _data(content_io.export_zip_for("quest", tpl["id"]), "db/quest.json") == data)
    print("(c) export story")
    st = quest_stories.create_story(title="The fair", premise="A fair comes to town.", cast_names=["Bram", "Cora"],
                                    chapters=[{"goal": "Set up", "quests": 1}, {"goal": "Open", "quests": 2}])
    sblob = quest_packs.export_story(st["id"])
    check("story deps", [d["pack_id"] for d in _manifest(sblob)["dependencies"]]
          == ["character-bram", "character-cora"])
    return {"quest": base64.b64encode(blob).decode(), "story": base64.b64encode(sblob).decode()}


def phase_b(packs: dict) -> None:
    _init("quest-packs-b-")
    from app.core import llm_router, props, quest_packs
    from app.models import character as chars, quests, world
    for loc, room, x in (("harbour", "pier", 0.0), ("bazaar", "stalls", 30.0)):
        _loc(world, loc, room, x)
    for name in ("Bram", "Dina"):
        assert chars.save_character_profile(name, {"current_location": "harbour", "current_room": "pier"},
                                            create_new=True)
    blob = base64.b64decode(packs["quest"])
    sblob = base64.b64decode(packs["story"])
    print("(d) preview")
    pv = quest_packs.preview(blob)
    st = {r["key"]: r["status"] for r in pv["roles"]}
    check("statuses", st == {"giver": "pinned", "place": "open"}, str(st))
    check("non-missing rebindable false", all(r["rebindable"] is False for r in pv["roles"]), str(pv["roles"]))
    check("no issues", pv["issues"] == [], str(pv["issues"]))
    check("prop listed", pv["props"] == [{"prop_id": "crate", "present": False}], str(pv["props"]))
    print("(e) refused until bound")
    try:
        quest_packs.import_pack(blob, {})
        check("unbound refused", False)
    except quest_packs.ImportRefused as e:
        check("unbound refused", [(i["path"], i["code"]) for i in e.issues] == [("bindings.place", "unbound")],
              str(e.issues))
    check("nothing written", quests.count_runs(()) == 0 and quests.list_templates() == [])
    try:
        quest_packs.import_pack(blob, {"place": {"location_id": "nowhere"}})
        check("bad binding refused", False)
    except quest_packs.ImportRefused as e:
        check("bad binding refused", [i["path"] for i in e.issues] == ["bindings.place"], str(e.issues))
    print("(f) one-click")
    try:
        quest_packs.install_without_binding(blob)
        check("needs binding", False)
    except quest_packs.ImportRefused as e:
        check("needs binding", e.issues[0]["code"] == "needs_binding")
    print("(m) malformed packs")
    bad_deps = _repack_manifest(blob, lambda m: m.update(dependencies=5))
    check("manifest deps 5 -> preview ok", [r["key"] for r in quest_packs.preview(bad_deps)["roles"]] == ["giver", "place"])
    untitled = _repack(blob, lambda d: d.pop("title"))
    try:
        quest_packs.import_pack(untitled, {"place": {"location_id": "bazaar"}})
        check("untitled refused", False)
    except ValueError:
        check("untitled refused", True)
    check("untitled wrote nothing", quests.list_templates() == [] and props.get_prop("crate", read_only=True) is None)
    def odd(d):
        d["steps"][0]["on_done"] = 7
    odd_pack = _repack(blob, odd)
    check("on_done 7 -> preview ok", [r["key"] for r in quest_packs.preview(odd_pack)["roles"]] == ["giver", "place"])
    odd_t = quest_packs.import_pack(odd_pack, {"place": {"location_id": "bazaar"}})["template"]
    check("on_done 7 -> one draft", odd_t["state"] == "draft" and len(quests.list_templates()) == 1)
    quests.delete_template(odd_t["id"])
    huge = _repack_manifest(blob, lambda m: m.update(pad="x" * (1024 * 1024 + 10)))
    try:
        quest_packs.preview(huge)
        check("huge manifest refused", False)
    except ValueError:
        check("huge manifest refused", True)
    bad_cast = _repack(sblob, lambda d: d.update(cast_names=5), entry="db/story.json")
    check("cast 5 -> no roles", quest_packs.preview(bad_cast)["roles"] == [])
    print("(g) import")
    res = quest_packs.import_pack(blob, {"place": {"location_id": "bazaar", "junk": "x"}})
    t = res["template"]
    check("imported", t["origin"] == "import" and t["kept"] and t["state"] == "ready", f"{t['origin']} {t['state']}")
    check("deps = bindings", sorted(t["dependencies"], key=lambda d: d["role"]) == [
        {"role": "giver", "binding": {"name": "Bram"}}, {"role": "place", "binding": {"location_id": "bazaar"}}],
        str(t["dependencies"]))
    check("repeat kept", t["repeat"] == {"mode": "cooldown", "cooldown_s": 7200})
    check("translations imported", t["translations"] == {
        "de": {
            "title": "Marktbotengang",
            "summary": "Hilf {giver} bei {place}.",
            "steps": {"s1": "Geh nach {place}"},
        },
    }, str(t.get("translations")))
    check("prop installed", props.get_prop("crate", read_only=True) is not None)
    print("(h) missing entity dependency")
    zed = _repack(blob, lambda d: d.update(dependencies=[{"role": "giver", "binding": {"name": "Zed"}}]))
    from app.core import marketplace_catalog
    with patch.object(marketplace_catalog, "list_catalogs", return_value=[{"_id": "c1", "name": "Shop"}]), \
            patch.object(marketplace_catalog, "read_cache", return_value={"packs": [{"id": "character-zed"}]}):
        pz = quest_packs.preview(zed)
    giver = next(r for r in pz["roles"] if r["key"] == "giver")
    place_row = next(r for r in pz["roles"] if r["key"] == "place")
    check("missing status", giver["status"] == "missing" and giver["rebindable"] is True
          and place_row["rebindable"] is False and giver["pack_id"] == "character-zed"
          and giver["offered_by"] == ["Shop"], str(giver))
    check("missing issue", [i["code"] for i in pz["issues"]] == ["missing_dependency"]
          and "character-zed" in pz["issues"][0]["message"] and "offered by Shop" in pz["issues"][0]["message"],
          str(pz["issues"]))
    try:
        quest_packs.import_pack(zed, {"place": {"location_id": "bazaar"}})
        check("missing without rebind refused", False)
    except quest_packs.ImportRefused as e:
        check("missing without rebind refused",
              [(i["path"], i["code"]) for i in e.issues] == [("roles.giver", "missing_dependency")], str(e.issues))
    try:
        quest_packs.import_pack(zed, {"place": {"location_id": "bazaar"}, "giver": {"name": "Nobody"}})
        check("missing bad rebind refused", False)
    except quest_packs.ImportRefused as e:
        check("missing bad rebind refused",
              [(i["path"], i["code"]) for i in e.issues] == [("bindings.giver", "unknown_character")], str(e.issues))
    rebound = quest_packs.import_pack(zed, {"place": {"location_id": "bazaar"}, "giver": {"name": "Dina"}})["template"]
    check("missing rebound pins new dependency", rebound["state"] == "ready"
          and sorted(rebound["dependencies"], key=lambda d: d["role"]) == [
              {"role": "giver", "binding": {"name": "Dina"}},
              {"role": "place", "binding": {"location_id": "bazaar"}}],
          str(rebound["dependencies"]))
    print("(i) unknown type")

    def moon(d):
        d["steps"][0]["condition"] = {"type": "moon_phase", "params": {}}
    mp = _repack(blob, moon)
    check("unknown type issue", [i["code"] for i in quest_packs.preview(mp)["issues"]] == ["unknown_type"])
    try:
        quest_packs.import_pack(mp, {"place": {"location_id": "bazaar"}})
        check("unknown type refused", False)
    except quest_packs.ImportRefused as e:
        check("unknown type refused", [i["code"] for i in e.issues] == ["unknown_type"], str(e.issues))
    print("(j) story")
    sp = quest_packs.preview(sblob)
    check("story roles", {r["key"]: r["status"] for r in sp["roles"]} == {"Bram": "pinned", "Cora": "open"})
    try:
        quest_packs.import_pack(sblob, {})
        check("story unbound refused", False)
    except quest_packs.ImportRefused as e:
        check("story unbound refused", [i["code"] for i in e.issues] == ["unbound"], str(e.issues))
    try:
        quest_packs.import_pack(sblob, {"Cora": {"name": "Bram"}})
        check("story duplicate refused", False)
    except quest_packs.ImportRefused as e:
        check("story duplicate refused", [i["code"] for i in e.issues] == ["duplicate"], str(e.issues))
    sres = quest_packs.import_pack(sblob, {"Cora": {"name": "Dina"}})
    story = sres["story"]
    check("story imported", story["state"] == "draft" and story["cast_names"] == ["Bram", "Dina"]
          and [c["goal"] for c in story["chapters"]] == ["Set up", "Open"], str(story))
    print("(k) suggestion")

    class _Resp:
        content = ('Sure:\n```json\n{"place": {"location_id": "bazaar"}, "giver": {"name": "Dina"}, '
                   '"bogus": {"name": "X"}}\n```')
    with patch.object(llm_router, "llm_call", return_value=_Resp()) as call:
        sug = quest_packs.suggest_bindings(blob)
    check("suggestion filtered", sug == {"bindings": {"place": {"location_id": "bazaar"}},
                                         "dropped": ["giver", "bogus"]}, str(sug))
    check("task", call.call_args[0][0] == "quest_import_bind")
    print("(l) parse")
    check("unfenced", quest_packs.parse_suggestion('x {"a": {"name": "B"}} y') == {"a": {"name": "B"}})
    check("garbage", quest_packs.parse_suggestion("no json here") == {})


def main() -> int:
    if len(sys.argv) == 3 and sys.argv[1] == "--phase-b":
        phase_b(json.loads(Path(sys.argv[2]).read_text()))
    else:
        packs = phase_a()
        hand = Path(tempfile.mkdtemp(prefix="quest-packs-x-")) / "packs.json"
        hand.write_text(json.dumps(packs))
        proc = subprocess.run([sys.executable, __file__, "--phase-b", str(hand)], capture_output=True, text=True)
        print(proc.stdout, end="")
        if proc.returncode != 0:
            print(proc.stderr[-3000:])
        tail = proc.stdout.strip().splitlines()[-1:] if proc.stdout.strip() else []
        if proc.returncode != 0 or not tail or not tail[0].startswith("PASS"):
            FAILURES.append("phase B")
    print()
    if FAILURES:
        print(f"FAILED {len(FAILURES)} of {CHECKS} checks: {FAILURES}")
        return 1
    print(f"PASS ({CHECKS} checks)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
