#!/usr/bin/env python3
"""Smoke: the image routing occasion catalog (app/imagegen/occasions.py).

Usage:  ./.venv/bin/python scripts/smoke_image_routing_catalog.py

Spec: development_instructions/plan-image-routing.md § 1 + the binding review
notes ("Katalog (§1)"). No server, no world, no DB: Part A checks catalog and routing, Parts B/C
scan callers by AST/text, and Part D checks the service with transport doubles.

PART A — THE CATALOG, DERIVED BY HAND FROM THE SPEC
---------------------------------------------------
A1. Exactly these 45 occasions (44 + `cloth_drape` right after `pose_transition`: the optional neural drape of a
    template garment, mesh/cloth_drape, world-only, a configured chain required; 43 + `hair_strands_image` right after `hair_strands`: SAFE-Hair strands from the
    profile picture, mesh/img2strands, world-only; 41 + `mesh_item` right after `mesh_object` for world-placeable items; 40 + `jewellery_mesh`, Ruling A118 J3, last, − `outfit_reference`, A224, + `garment_cut_texture`
    right after garment_view — plan 2026-11-20-template-cut-uv-texture Task 6: the template dialog's "texture from
    cut", image/render, world-only, two reference slots, a configured chain required) (§ 1 table, minus `mesh_low` which the review
    DROPS, plus `frame` which the review ADDS, plus `tpose_view` from
    plan-tier-animationen.md P1, plus `garment_view` and `mesh_garment` from
    the base-body phase-4 plan, R4, plus the five base-body steps of the
    user decision 2026-11-09 — base_front base_view outfit_front
    outfit_back_draft outfit_back — after garment_view, plus `hair_mesh`
    (mesh/img2hair, character-scoped on hair_mesh_workflow) from the HairDeck
    plan 2026-11-09 after mesh_garment, plus the dressed side steps
    outfit_side_draft outfit_side (finding 6, 2026-11-09) after outfit_back, plus
    `hair_source_mesh` (mesh/img2mesh/none, world-only: the haired character
    for the subtract hair method, plan 2026-11-10) after hair_mesh, plus
    `hair_views_mesh` (mesh/img2mesh/none, user decision 2026-11-10: the hair
    views method's mesh, split off mesh_garment) right after mesh_garment, plus
    `mesh_footwear` (mesh/img2mesh/none, world-only) and `footwear_empty`
    (image edit, world-only, needs_ref_slot, use case footwear_source) from the
    footwear plan 2026-11-10, Task 2, right after hair_views_mesh (which stays
    pinned right after mesh_garment); minus `hair_source_mesh` and
    `hair_views_mesh` again — the subtract method and the hair edit chain are
    gone (hair-from-body spec 2026-11-11, Task 2); minus the fit steps
    `outfit_back` and `outfit_side` — the second step of a dressed back/side
    view is the CPU composite (Task 11g, Ruling C1)); plus `hair_strands`
    (mesh/txt2hair, character-scoped on hair_strands_workflow: HAAR strands
    from text, strand-hair plan 2026-11-13 Task 11) right after hair_mesh); plus
    `outfit_back_turn` (image, world-only: the turn step of a dressed back/side
    view, Ruling A175) right before outfit_back_draft):
      photo instagram profile expression tpose tpose_view garment_view
      garment_worn (2026-12-11: the worn view's own chain) garment_cut_texture base_front base_view outfit_front outfit_back_turn outfit_back_draft
      outfit_side_draft scene_view
      location timevariant event prop surface_texture item regenerate frame video
      mesh_humanoid mesh_creature rig_humanoid rig_creature upscale face_retexture
      mesh_object mesh_item mesh_building mesh_garment mesh_footwear
      footwear_empty hair_mesh hair_strands pose_animation
      pose_transition
A2. `mesh_low` is unknown: get_occasion("mesh_low") raises
    UnknownOccasionError, which is a ValueError.
P2 adds upscale (image/upscale), P1 adds face_retexture (mesh/face_retexture).
A3. media: video -> "video"; the five mesh_*, both rigs, face_retexture,
    hair_mesh, hair_strands, mesh_footwear -> "mesh";
    pose_animation -> "animation"; 23 occasions "image" (24 + footwear_empty
    - outfit_back - outfit_side, Task 11g; 26 since earlier additions + outfit_back_turn, A175; 25 after
    outfit_reference left, A224; 26 with garment_cut_texture, cut-texture plan Task 6 — one more category
    "render" occasion, the category set is unchanged).
A4. P1/P2: all mesh_* occasions require img2mesh/none. rig_humanoid
    requires mesh2rig/mixamo; rig_creature mesh2rig/generic.
    pose_animation requires mesh2anim; image/video occasions use category render.
    hair_mesh requires img2hair (HairDeck plan 2026-11-09), so the category
    set gains "img2hair"; hair_strands requires txt2hair (strand-hair plan
    2026-11-13), so it gains "txt2hair" too; hair_strands_image requires img2strands (SAFE-Hair), and the mesh
    categories are face_retexture, img2hair, img2mesh, img2strands, mesh2rig, txt2hair.
A5. character_scoped exactly: photo, instagram, profile, expression, tpose, tpose_view,
    garment_view (same position-0 field as tpose_view), the five base-body
    steps (own fields base_front_workflow …), regenerate (§ 1 column "figurbez." = ja; frame is a product shot without
    a figure — review note), plus the two CHARACTER mesh occasions
    mesh_humanoid + mesh_creature (user request 2026-10-21: a per-character
    mesh match; both read outfit_imagegen.mesh_workflow), plus hair_mesh
    (reads outfit_imagegen.hair_mesh_workflow, HairDeck plan; every model
    override sits on the Image tab), plus hair_strands (reads
    outfit_imagegen.hair_strands_workflow), plus rig_humanoid (reads outfit_imagegen.rig_workflow, user decision
    2026-12-22: body template or hub rigger per character; it replaces the earlier "no per-character rig").
    Objects, buildings and the creature rig stay world-only.
A7. needs_ref_slot only on timevariant (§ 1 "only backends with >= 1 ref slot"),
    garment_view (an edit of the stored base view, R4), footwear_empty
    (an edit of the inventory item image) and the full-body references
    base_reference (Ruling A87: an edit of a reference picture; outfit_reference left with A224), and
    garment_cut_texture (the island template + the item image, so min_ref_slots = 2).
A8. backend_fits, one line each (kind = media/category/rig/ref_slot_count):
      photo    + image/img2img/ref 1          -> True
      photo    + image/inpaint                -> False  (render = all but inpaint)
      photo    + video/txt2img                -> False  (media differs)
      video    + video/txt2img                -> True
      timevariant + image/img2img/ref 0       -> False  (needs a ref slot)
      timevariant + image/img2img/ref 1       -> True
      mesh_object + mesh/img2mesh/rig none    -> True
      mesh_object + mesh/mesh2mesh/rig none   -> False  (a reduction alias)
      mesh_object + mesh/img2mesh/rig mixamo  -> False  (wrong rig)
      mesh_humanoid + mesh/img2mesh/rig ""    -> False  (missing rig = mixamo,
                                                         the backend default)
      mesh_creature + mesh/img2mesh/rig generic -> False
      mesh_humanoid + mesh/img2hair           -> False  (a hair alias never meshes a body)
      hair_mesh + mesh/img2hair               -> True
      hair_mesh + mesh/img2mesh               -> False
      hair_strands + mesh/txt2hair            -> True
      hair_strands + mesh/img2hair            -> False
      hair_mesh + mesh/txt2hair               -> False
      garment_cut_texture + image/img2img/ref 1 -> False (min_ref_slots 2: the template AND the item image)
      garment_cut_texture + image/img2img/ref 2 -> True
      garment_cut_texture + image/img2img/ref 0 -> False
    requires_chain(garment_cut_texture) is True: an empty chain raises NoRouteError whose text points to
    /admin/settings → Media Generation → Routing (never the cheapest, possibly paid backend); it is a no-fold
    occasion (folds_negative False: its prompt says everything positively, nothing to fold).
A9. mesh_occasion_for_rig: mixamo -> mesh_humanoid, generic -> mesh_creature,
    none -> mesh_object, none + building=True -> mesh_building.
    MESH_OCCASIONS_BY_RIG["none"] == ("mesh_object", "mesh_building").
    An empty rig is "mixamo" (the backend default) -> mesh_humanoid; a rig
    the catalog does not know ("bogus") raises UnknownOccasionError (Task 1
    review carry-over: guessing mesh_humanoid for it would mesh with a
    skeleton nobody asked for). Fails on commit 4893221f, which answered
    "mesh_humanoid" for "bogus".
A10. catalog_payload() has one row per occasion (45) in catalog order, each with the keys
    id, label, media, category, rig, character_scoped, needs_ref_slot, min_ref_slots, covers,
    pose_check, hint, default_chain; min_ref_slots is garment_cut_texture 2, every other needs_ref_slot occasion 1,
    the rest 0 (the admin routing page's irFits mirrors backend_fits with it);
    every label is a non-empty English string.

PART B — THE STRING-PATH CALLERS NAME THEIR OCCASION (AST, no import)
---------------------------------------------------------------------
The caller set is derived from the code itself: every tracked .py file under
app/ and plugins/ (`git ls-files`; the symlinked private packs are not
scanned — known limit) is parsed, and a file is a caller when its AST
references the attribute `.generate_from_input` (a call, or the bound method
handed on, e.g. to `asyncio.to_thread`). A mention in a comment or a
docstring does not count. app/imagegen/service.py DEFINES the façade and is
not a caller of it.
B1. Every function of those files whose own body references
    `.generate_from_input` sets an "occasion" payload key (dict literal key
    or `x["occasion"] = …`); a CONSTANT value must be a catalog occasion.
B2. None of those functions writes a "workflow" payload key any more (the
    soft glob is gone, plan-image-routing.md review "Service-Teilung").
B3. The caller files are exactly the keys of EXPECTED_STRING_CALLERS (a new
    caller must be added here consciously, with its occasion):
      plugins/take_photo/skill.py         photo      (TakePhoto)
      plugins/instagram/skill_post.py     instagram  (Instagram post)
      app/core/messaging_frame.py         frame      (set only in the branch
                                                      without an explicit target;
                                                      a target is an explicit pick)
      app/routes/story.py                 photo      (visualised scene)
      app/skills/video_generation_skill.py photo     (the video's still)
      app/core/character_ops.py           profile    (portrait, editor route)
      app/core/npc_assets.py              profile    (temporary-NPC portrait)
      app/core/expression_regen.py        COMPUTED   (expression, or tpose for the
                                                      T-pose use cases / model refs)
B4. Per file, the constant occasions its facade callers write are exactly
    {its occasion} from the table; a COMPUTED file writes no constant and at
    least one computed value (a later constant there would bypass the
    use-case split).

PART C — every direct caller + every meta writer (AST / git grep, no import)
------------------------------------------------------------------------
C1. Every `run_routed(` / `resolve_image_route(` call in app/ + plugins/
    (also `asyncio.to_thread(run_routed, "<occasion>", …)`) names a CATALOG
    occasion as a constant first argument — except the functions that take
    the occasion as a parameter and hand it through (DYNAMIC_OK below).
C2. Nothing in app/, plugins/, frontend/src, static/admin reads a removed key
    any more: "_IMAGEGEN_DEFAULT", "imagegen_default", "messaging_frame.target",
    "imagegen_backend", "imagegen_model", "animate_service" (the migration
    table in app/core/config.py names the old dotted fields as its SOURCES
    and is exempt). The quoted forms are searched where the bare word also
    names something that stays (`imagegen_backend_models`,
    `list_animate_services`); `"type": "imagegen_model"` in
    app/core/config_schema.py is the widget type of a backend's model field,
    not the removed per-character skill field, and is exempt.
C2b. (binding review C1) The four request handlers that used to pass a
    request-body "workflow" on as an image soft glob no longer do:
    app/routes/world.py, app/core/location_gallery.py, app/routes/instagram.py,
    app/routes/characters.py contain no `<data|body|payload>.get("workflow")`,
    no `<data|body|payload>["workflow"]` (read or write), no name
    `workflow_name` and no `resolve_imagegen_target(` call. The character's
    OWN stored glob (`outfit_imagegen.workflow`, edited via
    `override.get("workflow")` in characters.py) is position 0 of the chain
    and stays. Proof the check bites: run on app/routes/world.py of commit
    860a57de^ (before the gallery was routed) it finds
    `data.get("workflow")` and `body["workflow"]` (>= 2 hits).
C3. Every meta writer of the spec's review list either calls route_meta( or
    copies the routing fields (the string literal "fallback_from" or the name
    ROUTE_META_KEYS in its code) — by AST, so a comment or docstring does not
    count:
    service.py, expression_regen.py, location_gallery.py, image_regenerate.py,
    describe_room_skill.py, routes/inventory.py, surface_textures.py,
    props.py, model3d.py, location_model3d.py, video_generation_skill.py,
    routes/instagram.py, scene_render.py, event_images.py.
    DOCUMENTED EXCEPTION: app/core/surface_textures.py is NOT routed yet —
    another session holds an uncommitted change in that file, so its routing
    (plan Task 13) is deferred rather than merged into foreign work. It is
    reported as DEFERRED, not skipped silently, and the check FAILS once the
    file writes the routing record, so the exception is removed with it.
"""
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

FAILS = []


def check(label, got, expected):
    ok = got == expected
    print(f"  {'OK  ' if ok else 'FAIL'} {label}: {got!r}"
          + ("" if ok else f" (expected {expected!r})"))
    if not ok:
        FAILS.append(label)


def part_a():
    print("A) catalog")
    from app.imagegen import occasions as occ

    # Ruling A87: base_reference — the full-body reference the A-pose front is an edit of (A224: no outfit one).
    expected_ids = ["photo", "instagram", "profile", "expression", "tpose", "tpose_view",
                    "garment_view", "garment_worn", "garment_cut_texture", "base_front", "base_reference",
                    "base_view",
                    "outfit_front", "outfit_back_turn", "outfit_back_draft",
                    "outfit_side_draft", "scene_view", "location",
                    "timevariant", "event", "prop",
                    "surface_texture", "item", "regenerate", "frame", "video",
                    "mesh_humanoid", "mesh_creature", "rig_humanoid", "rig_creature", "upscale", "face_retexture", "mesh_object", "mesh_item",
                    "mesh_building", "mesh_garment", "mesh_footwear",
                    "footwear_empty", "hair_mesh", "hair_strands", "hair_strands_image",
                    "pose_animation",
                    "pose_transition", "cloth_drape", "jewellery_mesh"]
    check("A1 the 45 occasions in catalog order", occ.occasion_ids(), expected_ids)

    try:
        occ.get_occasion("mesh_low")
        check("A2 mesh_low raises", "no exception", "UnknownOccasionError")
    except occ.UnknownOccasionError as e:
        check("A2 mesh_low raises a ValueError", isinstance(e, ValueError), True)

    media = {i: occ.get_occasion(i)["media"] for i in expected_ids}
    check("A3 video media", media["video"], "video")
    check("A3 mesh media", sorted(i for i, m in media.items() if m == "mesh"),
          ["cloth_drape", "face_retexture", "hair_mesh", "hair_strands", "hair_strands_image", "jewellery_mesh", "mesh_building", "mesh_creature", "mesh_footwear",
           "mesh_garment", "mesh_humanoid", "mesh_item", "mesh_object", "rig_creature", "rig_humanoid"])
    check("A3 image media count", sum(1 for m in media.values() if m == "image"), 27)  # A224: − outfit_reference; + garment_cut_texture; + garment_worn

    check("A4 rigs", {i: occ.get_occasion(i).get("rig") for i in
                      ("mesh_humanoid", "mesh_creature", "mesh_object", "mesh_building",
                       "mesh_garment")},
          {"mesh_humanoid": "none", "mesh_creature": "none",
           "mesh_object": "none", "mesh_building": "none", "mesh_garment": "none"})
    check("A4 categories",
          sorted({occ.get_occasion(i)["category"] for i in expected_ids}),
          ["cloth_drape", "face_retexture", "img2hair", "img2mesh", "img2strands", "mesh2anim", "mesh2rig",
           "motion2transition", "render", "txt2hair", "upscale"])
    check("A4 mesh category",
          {occ.get_occasion(i)["category"] for i in expected_ids if media[i] == "mesh"},
          {"cloth_drape", "face_retexture", "img2hair", "img2mesh", "img2strands", "mesh2rig", "txt2hair"})

    check("A5 character scoped",
          [i for i in expected_ids if occ.get_occasion(i)["character_scoped"]],
          ["photo", "instagram", "profile", "expression", "tpose", "tpose_view",
           "garment_view", "garment_worn", "base_front", "base_reference", "base_view", "outfit_front",
           "outfit_back_draft", "outfit_side_draft", "regenerate", "mesh_humanoid",
           "mesh_creature", "rig_humanoid", "hair_mesh", "hair_strands"])
    check("A5 mesh spec field",
          {i: occ.get_occasion(i)["char_spec_field"]
           for i in ("mesh_humanoid", "mesh_creature", "rig_humanoid", "hair_mesh", "hair_strands")},
          {"mesh_humanoid": "mesh_workflow", "mesh_creature": "mesh_workflow", "rig_humanoid": "rig_workflow",
           "hair_mesh": "hair_mesh_workflow", "hair_strands": "hair_strands_workflow"})

    check("A7 needs_ref_slot",
          [i for i in expected_ids if occ.get_occasion(i).get("needs_ref_slot")],
          ["garment_view", "garment_worn", "garment_cut_texture", "base_reference", "timevariant",
           "footwear_empty"])

    def k(media_, cat, ref=1):
        return {"media": media_, "category": cat, "ref_slot_count": ref}

    fits = occ.backend_fits
    check("A8 photo img2img", fits("photo", k("image", "img2img")), True)
    check("A8 photo inpaint", fits("photo", k("image", "inpaint")), False)
    check("A8 photo video", fits("photo", k("video", "txt2img")), False)
    check("A8 video video", fits("video", k("video", "txt2img")), True)
    check("A8 timevariant ref 0", fits("timevariant", k("image", "img2img", ref=0)), False)
    check("A8 timevariant ref 1", fits("timevariant", k("image", "img2img", ref=1)), True)
    check("A8 mesh_object none", fits("mesh_object", k("mesh", "img2mesh")), True)
    check("A8 mesh_object mesh2mesh", fits("mesh_object", k("mesh", "mesh2mesh")), False)
    check("A8 mesh_object img2mesh", fits("mesh_object", k("mesh", "img2mesh")), True)
    check("A8 mesh_humanoid img2mesh", fits("mesh_humanoid", k("mesh", "img2mesh")), True)
    check("A8 mesh_creature img2mesh", fits("mesh_creature", k("mesh", "img2mesh")), True)
    check("A8 mesh_humanoid img2hair", fits("mesh_humanoid", k("mesh", "img2hair")), False)
    check("A8 hair_mesh img2hair", fits("hair_mesh", k("mesh", "img2hair")), True)
    check("A8 hair_mesh img2mesh", fits("hair_mesh", k("mesh", "img2mesh")), False)
    check("A8 hair_strands txt2hair", fits("hair_strands", k("mesh", "txt2hair")), True)
    check("A8 hair_strands img2hair", fits("hair_strands", k("mesh", "img2hair")), False)
    check("A8 hair_mesh txt2hair", fits("hair_mesh", k("mesh", "txt2hair")), False)
    check("A8 garment_cut_texture ref 1", fits("garment_cut_texture", k("image", "img2img", ref=1)), False)
    check("A8 garment_cut_texture ref 2", fits("garment_cut_texture", k("image", "img2img", ref=2)), True)
    check("A8 garment_cut_texture ref 0", fits("garment_cut_texture", k("image", "img2img", ref=0)), False)
    check("A8 garment_cut_texture never folds", occ.folds_negative("garment_cut_texture"), False)

    check("A8 animation fits", fits("pose_animation", k("animation", "mesh2anim")), True)
    check("A8 animation wrong category", fits("pose_animation", k("animation", "img2mesh")), False)
    check("A8 animation wrong media", fits("pose_animation", k("mesh", "mesh2anim")), False)
    for oid, expected in (("pose_animation", True), ("rig_humanoid", True),
                          ("rig_creature", True), ("mesh_humanoid", False),
                          ("garment_cut_texture", True)):
        check(f"A8 requires_chain {oid}", occ.requires_chain(oid), expected)

    from unittest.mock import patch
    from types import SimpleNamespace
    from app.imagegen import routing
    from app.imagegen.selection import BackendPool
    available = SimpleNamespace(name="Available animation", MEDIA_TYPE="animation",
                                category="mesh2anim", available=True,
                                instance_enabled=True, effective_cost=0)
    with patch.object(routing, "_rules", return_value={}):
        try:
            routing.resolve_image_route("pose_animation", pool=BackendPool([available]))
            check("A8 empty animation chain raises", False, True)
        except routing.NoRouteError as e:
            check("A8 empty animation chain message", "chain is empty" in str(e), True)
    two_slot = SimpleNamespace(name="Edit2", MEDIA_TYPE="image", category="img2img", ref_slot_count=2,
                               available=True, instance_enabled=True, effective_cost=0)
    with patch.object(routing, "_rules", return_value={}):
        try:
            routing.resolve_image_route("garment_cut_texture", pool=BackendPool([two_slot]))
            check("A8 empty cut-texture chain raises", "routed to Edit2", "NoRouteError")
        except routing.NoRouteError as e:
            check("A8 empty cut-texture chain points to the routing page",
                  "/admin/settings → Media Generation → Routing" in str(e), True)

    check("A9 mixamo", occ.mesh_occasion_for_rig("mixamo"), "mesh_humanoid")
    check("A9 generic", occ.mesh_occasion_for_rig("generic"), "mesh_creature")
    check("A9 none", occ.mesh_occasion_for_rig("none"), "mesh_object")
    check("A9 none building", occ.mesh_occasion_for_rig("none", building=True), "mesh_building")
    check("A9 table", occ.MESH_OCCASIONS_BY_RIG["none"], ("mesh_object", "mesh_building"))
    check("A9 empty rig = mixamo", occ.mesh_occasion_for_rig(""), "mesh_humanoid")
    try:
        got = occ.mesh_occasion_for_rig("bogus")
        check("A9 unknown rig raises", got, "UnknownOccasionError")
    except occ.UnknownOccasionError:
        check("A9 unknown rig raises", "UnknownOccasionError", "UnknownOccasionError")

    rows = occ.catalog_payload()
    check("A10 payload order", [r["id"] for r in rows], expected_ids)
    check("A10 payload keys", {tuple(sorted(r)) for r in rows},
          {tuple(sorted(["id", "label", "media", "category", "rig",
                         "character_scoped", "needs_ref_slot", "min_ref_slots", "covers", "pose_check",
                         "hint", "default_chain"]))})
    check("A10 min_ref_slots", {r["id"]: r["min_ref_slots"] for r in rows if r["min_ref_slots"]},
          {"garment_view": 1, "garment_worn": 1, "garment_cut_texture": 2, "base_reference": 1, "timevariant": 1, "footwear_empty": 1})
    check("A10 labels non-empty", all(isinstance(r["label"], str) and r["label"].strip()
                                      for r in rows), True)


# file -> its constant occasion; None = computed at run time (see B4).
EXPECTED_STRING_CALLERS = {
    "plugins/take_photo/skill.py": "photo",
    "plugins/instagram/skill_post.py": "instagram",
    "app/core/messaging_frame.py": "frame",
    "app/routes/story.py": "photo",
    "app/skills/video_generation_skill.py": "photo",
    "app/core/character_ops.py": "profile",
    "app/core/npc_assets.py": "profile",
    "app/core/expression_regen.py": None,
}

ROOT = Path(__file__).resolve().parent.parent
FACADE = "generate_from_input"


def _tracked_py(*paths):
    """Tracked .py files under *paths* (repo-relative), via git ls-files."""
    out = subprocess.run(["git", "ls-files", "--", *paths], cwd=ROOT,
                         capture_output=True, text=True, check=False).stdout
    return [f for f in out.split() if f.endswith(".py")]


def _own_nodes(fn):
    """Nodes of a function body without the bodies of nested defs."""
    import ast
    stack = list(fn.body)
    while stack:
        node = stack.pop()
        yield node
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            continue
        stack.extend(ast.iter_child_nodes(node))


def _references_facade(nodes):
    import ast
    return any(isinstance(n, ast.Attribute) and n.attr == FACADE for n in nodes)


def _payload_keys(fn, key):
    """Values written to payload key `key` inside fn: dict-literal entries
    and `x[key] = value` assignments. Returns the value nodes."""
    import ast
    vals = []
    for node in _own_nodes(fn):
        if isinstance(node, ast.Dict):
            for k, v in zip(node.keys, node.values):
                if isinstance(k, ast.Constant) and k.value == key:
                    vals.append(v)
        elif isinstance(node, ast.Assign):
            for t in node.targets:
                if (isinstance(t, ast.Subscript) and isinstance(t.slice, ast.Constant)
                        and t.slice.value == key):
                    vals.append(node.value)
    return vals


def part_b():
    import ast
    from app.imagegen.occasions import occasion_ids
    print("B) string-path callers")
    ids = set(occasion_ids())
    trees = {}
    for f in _tracked_py("app", "plugins"):
        if f == "app/imagegen/service.py":
            continue
        tree = ast.parse((ROOT / f).read_text(encoding="utf-8"), filename=f)
        if _references_facade(ast.walk(tree)):
            trees[f] = tree
    files = set(trees)
    check("B3 the caller files", files, set(EXPECTED_STRING_CALLERS))
    for f in sorted(files):
        consts, computed = set(), 0
        for fn in ast.walk(trees[f]):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if not _references_facade(_own_nodes(fn)):
                continue
            occ = _payload_keys(fn, "occasion")
            check(f"B1 {f}:{fn.name} sets an occasion", bool(occ), True)
            bad = [v.value for v in occ if isinstance(v, ast.Constant) and v.value not in ids]
            check(f"B1 {f}:{fn.name} occasions are in the catalog", bad, [])
            check(f"B2 {f}:{fn.name} writes no workflow key",
                  len(_payload_keys(fn, "workflow")), 0)
            for v in occ:
                if isinstance(v, ast.Constant):
                    consts.add(v.value)
                else:
                    computed += 1
        want = EXPECTED_STRING_CALLERS.get(f, "")
        if want is None:
            check(f"B4 {f} computes its occasion", (consts, computed > 0), (set(), True))
        else:
            check(f"B4 {f} occasion", consts, {want})


DYNAMIC_OK = {
    ("app/imagegen/service.py", "generate_from_input"),
    ("app/imagegen/service.py", "generate_video"),
    ("app/imagegen/service.py", "generate_mesh"),
    ("app/imagegen/service.py", "generate_rig"),
    ("app/skills/image_regenerate.py", "regenerate_image"),
    ("app/imagegen/routing.py", "run_routed"),
}
META_WRITERS = [
    "app/imagegen/service.py", "app/core/expression_regen.py", "app/core/location_gallery.py",
    "app/skills/image_regenerate.py", "app/skills/describe_room_skill.py",
    "app/core/item_images.py", "app/core/surface_textures.py", "app/core/props.py",
    "app/core/model3d.py", "app/core/location_model3d.py",
    "app/skills/video_generation_skill.py", "app/routes/instagram.py",
    "app/core/scene_render.py", "app/core/event_images.py",
]
# Meta writers whose routing is deferred, with the reason (C3).
DEFERRED_META_WRITERS = {
    "app/core/surface_textures.py":
        "not routed yet: another session holds an uncommitted change in the "
        "file, so plan Task 13 waits instead of merging into foreign work",
}
# Quoted where the bare word also names something that stays
# (`imagegen_backend_models`, `list_animate_services`).
REMOVED = ["_IMAGEGEN_DEFAULT", "imagegen_default", "messaging_frame.target",
           '"imagegen_backend"', '"imagegen_model"', '"animate_service"']
# (file, line text) pairs that match REMOVED but name something that stays.
REMOVED_EXEMPT = [
    ("app/core/config_schema.py", '"type": "imagegen_model"'),
]
SOFT_GLOB_FILES = ["app/routes/world.py", "app/core/location_gallery.py",
                   "app/routes/instagram.py", "app/routes/characters.py"]
_BODY_NAMES = {"data", "body", "payload"}


def _soft_glob_reads(source):
    """C2b: request-body "workflow" reads/writes and the old resolver in
    *source*. Returns a list of short descriptions (empty = clean)."""
    import ast
    hits = []
    for node in ast.walk(ast.parse(source)):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "get" and isinstance(node.func.value, ast.Name)
                and node.func.value.id in _BODY_NAMES and node.args
                and isinstance(node.args[0], ast.Constant)
                and node.args[0].value == "workflow"):
            hits.append(f'{node.func.value.id}.get("workflow") line {node.lineno}')
        elif (isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name)
              and node.value.id in _BODY_NAMES and isinstance(node.slice, ast.Constant)
              and node.slice.value == "workflow"):
            hits.append(f'{node.value.id}["workflow"] line {node.lineno}')
        elif isinstance(node, ast.Name) and node.id == "workflow_name":
            hits.append(f"workflow_name line {node.lineno}")
        elif isinstance(node, ast.arg) and node.arg == "workflow_name":
            hits.append(f"workflow_name parameter line {node.lineno}")
        elif (isinstance(node, ast.Call)
              and getattr(node.func, "attr", getattr(node.func, "id", ""))
              == "resolve_imagegen_target"):
            hits.append(f"resolve_imagegen_target( line {node.lineno}")
    return hits


def _writes_routing_record(tree):
    """C3 by AST: a call of `route_meta(...)`, the string literal
    "fallback_from" or a use of the name `ROUTE_META_KEYS` in code (a comment
    never counts, and a docstring is never exactly that string)."""
    import ast
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call)
                and getattr(node.func, "id", getattr(node.func, "attr", "")) == "route_meta"):
            return True
        if isinstance(node, ast.Constant) and node.value == "fallback_from":
            return True
        if isinstance(node, ast.Name) and node.id == "ROUTE_META_KEYS":
            return True
    return False


def part_c():
    import ast
    from app.imagegen.occasions import occasion_ids
    print("C) direct callers + meta writers")
    ids = set(occasion_ids())
    n_calls = 0
    for f in _tracked_py("app", "plugins"):
        text = (ROOT / f).read_text(encoding="utf-8")
        if "run_routed" not in text and "resolve_image_route(" not in text:
            continue
        tree = ast.parse(text, filename=f)
        # A module-level string constant (footwear_source.EDIT_OCCASION = "footwear_empty", 94d55a5f1) is a
        # constant occasion too: it is checked against the catalog like a literal.
        consts = {t.id: st.value.value for st in tree.body if isinstance(st, ast.Assign)
                  and isinstance(st.value, ast.Constant) and isinstance(st.value.value, str)
                  for t in st.targets if isinstance(t, ast.Name)}
        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for node in _own_nodes(fn):
                if not isinstance(node, ast.Call):
                    continue
                name = getattr(node.func, "id", getattr(node.func, "attr", ""))
                if name in ("run_routed", "resolve_image_route"):
                    arg = node.args[0] if node.args else None
                elif (node.args and isinstance(node.args[0], ast.Name)
                      and node.args[0].id == "run_routed"):
                    # asyncio.to_thread(run_routed, "<occasion>", render, …)
                    arg = node.args[1] if len(node.args) > 1 else None
                else:
                    continue
                n_calls += 1
                if isinstance(arg, ast.Constant):
                    check(f"C1 {f}:{fn.name} -> {arg.value}", arg.value in ids, True)
                elif isinstance(arg, ast.Name) and arg.id in consts:
                    check(f"C1 {f}:{fn.name} -> {arg.id} = {consts[arg.id]}", consts[arg.id] in ids, True)
                else:
                    check(f"C1 {f}:{fn.name} passes a variable occasion",
                          (f, fn.name) in DYNAMIC_OK, True)
    # Counted by hand at Task 19: 8 constant call sites (event, prop,
    # scene_view, 3x location_gallery, item, describe_room) plus 6 dynamic
    # hand-throughs — the scan must not quietly come back (nearly) empty.
    check("C1 the scan found the routed callers (>= 10)", n_calls >= 10, True)

    cmd = ["git", "grep", "-n", "-F"]
    for r in REMOVED:
        cmd += ["-e", r]
    cmd += ["--", "app", "plugins", "frontend/src", "static/admin",
            ":!app/core/config.py"]
    out = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True).stdout
    left = [ln for ln in out.splitlines()
            if not any(ln.startswith(f + ":") and frag in ln
                       for f, frag in REMOVED_EXEMPT)]
    check("C2 no reader of a removed key", left, [])

    for f in SOFT_GLOB_FILES:
        check(f"C2b {f} reads no request-body workflow glob",
              _soft_glob_reads((ROOT / f).read_text(encoding="utf-8")), [])
    old = subprocess.run(["git", "show", "860a57de^:app/routes/world.py"], cwd=ROOT,
                         capture_output=True, text=True).stdout
    check("C2b proof: the check finds the old gallery soft glob (>= 2)",
          len(_soft_glob_reads(old)) >= 2, True)

    for f in META_WRITERS:
        writes = _writes_routing_record(
            ast.parse((ROOT / f).read_text(encoding="utf-8"), filename=f))
        if f in DEFERRED_META_WRITERS:
            print(f"  DEFERRED {f}: {DEFERRED_META_WRITERS[f]}")
            check(f"C3 {f} still deferred (drop the exception once routed)",
                  writes, False)
            continue
        check(f"C3 {f} writes the routing record", writes, True)


def part_d():
    """Service contract: one execution on the GIVEN route, every variant blob,
    the per-result verdicts, typed cancellation."""
    from types import SimpleNamespace
    from unittest.mock import patch
    from app.imagegen.service import ImageService
    from app.imagegen.selection import BackendPool
    from app.imagegen.base import GenerationCancelled, BackendBusyError, MediaGenerationDisabled
    from app.imagegen import routing

    service = ImageService.__new__(ImageService)
    service._pool = BackendPool([])
    calls = []
    cooled = []
    verdicts = [{"n": 0, "ok": True, "reason": ""}, {"n": 1, "ok": False, "reason": "missing sha256"}]
    backend = SimpleNamespace(name="Animation", cost=0, last_job_id="job-42",
                              last_result_meta=verdicts,
                              mark_unhealthy=lambda *args: cooled.append(args))
    route = routing.Route(occasion="pose_animation", backend=backend, position=1,
                          spec="Animation", intended_spec="Animation", first_position=1)
    cancel = lambda: False
    job_ids = []

    def submitted(job_id, backend_name):
        job_ids.append((job_id, backend_name))

    def generate(prompt, negative, params, log_meta=None):
        calls.append((prompt, negative, params, log_meta))
        params["on_job_id"]("job-42")
        return [b"clip one"]

    backend.generate = generate
    def channel(bb, fn, **kwargs):
        check("D channel handoff", (bb.name, kwargs),
              ("Animation", {"task_type": "pose_animation", "label": "Clip"}))
        return fn()

    def no_resolve(*_a, **_k):
        raise AssertionError("generate_mesh_animation must not resolve the route again")

    with patch.object(routing, "resolve_image_route", side_effect=no_resolve), \
            patch.object(service, "run_on_backend_channel", side_effect=channel):
        result = service.generate_mesh_animation("source.glb", ("walk",), 42, route=route,
                    variants=2, should_cancel=cancel, on_job_id=submitted, label="Clip")
        check("D result blobs", result["blobs"], [b"clip one"])
        check("D per-result verdicts", result["results"], verdicts)
        check("D backend and job", (result["backend"], result["job_id"]), ("Animation", "job-42"))
        check("D routing metadata", result["routing"],
              {"occasion": "pose_animation", "position": 1, "spec": "Animation"})
        check("D one submission", len(calls), 1)
        check("D payload", (calls[0][0], calls[0][1], {k: v for k, v in calls[0][2].items() if k != "on_job_id"}, calls[0][3]), ("", "", {"source_model_path": "source.glb",
              "captions": ["walk"], "seed": 42, "variants": 2, "should_cancel": cancel}, None))
        check("D job callback", job_ids, [("job-42", "Animation")])
        for error in (GenerationCancelled("cancelled"), BackendBusyError("busy"),
                      MediaGenerationDisabled("disabled")):
            backend.generate = lambda *args, **kwargs: (_ for _ in ()).throw(error)
            try:
                service.generate_mesh_animation("source.glb", ["walk"], 42, route=route, label="Clip")
                check("D typed " + type(error).__name__, False, True)
            except type(error):
                check("D typed " + type(error).__name__, True, True)
        check("D cancellation and busy do not cool backend", cooled, [])
        backend.generate = lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("transport failed"))
        failed = service.generate_mesh_animation("source.glb", ["walk"], 42, route=route, label="Clip")
        check("D ordinary failure", (failed["ok"], "transport failed" in failed["error"]), (False, True))
        backend.motion_meta = {"max_variants": 3}
        backend.generate = generate
        cooled.clear()
        submitted_before = len(calls)
        for bad in (0, 4, True, 2.9, "2"):
            try:
                service.generate_mesh_animation("source.glb", ["walk"], 42, route=route,
                                                variants=bad, label="Clip")
                check(f"D variants {bad!r} refused", False, True)
            except ValueError:
                check(f"D variants {bad!r} refused", True, True)
        check("D invalid variants never reach the backend or cool it", (len(calls), cooled),
              (submitted_before, []))
        backend.generate = lambda *args, **kwargs: []
        empty = service.generate_mesh_animation("source.glb", ["walk"], 42, route=route, label="Clip")
        check("D empty result keeps the verdicts",
              (empty["ok"], empty["error"], empty["results"]),
              (False, "animation backend returned no usable variant", verdicts))


def part_e():
    """Model choice: Auto = the routed first chain entry; an explicit name must be
    a usable backend of the pose_animation chain, never a silent Auto fallback.

    Chain ["Kimodo", "UniMate*"]; pool: Kimodo (animation, available),
    UniMate-A (animation, available), UniMate-B (animation, OFFLINE and its
    probe stays offline), Flux (image). Expected by hand:
    E1 animation_backends lists Kimodo, UniMate-A, UniMate-B in chain order
       with available True/True/False and each motion_meta; Flux is absent.
    E2 resolve_animation_backend("") -> Kimodo at position 1.
    E3 "UniMate-A" -> UniMate-A, position 2, spec "UniMate*", no fallback marker.
    E4 "Flux" (image backend, not in the chain) -> ValueError.
    E5 "UniMate-B" (offline) -> ValueError, and NOT Kimodo.
    E6 "Nope" -> ValueError."""
    from types import SimpleNamespace
    from unittest.mock import patch
    from app.imagegen.service import ImageService
    from app.imagegen.selection import BackendPool
    from app.imagegen import routing

    def anim(name, available):
        b = SimpleNamespace(name=name, MEDIA_TYPE="animation", category="mesh2anim",
                            available=available, instance_enabled=True, effective_cost=0,
                            motion_meta={"generator": name.lower()})
        b.in_cooldown = lambda: False
        b.check_availability = lambda: b.available
        return b
    kimodo, uni_a, uni_b = anim("Kimodo", True), anim("UniMate-A", True), anim("UniMate-B", False)
    flux = SimpleNamespace(name="Flux", MEDIA_TYPE="image", category="txt2img", available=True,
                           instance_enabled=True, effective_cost=0, in_cooldown=lambda: False,
                           check_availability=lambda: True)
    service = ImageService.__new__(ImageService)
    service._pool = BackendPool([flux, kimodo, uni_a, uni_b])
    rules = lambda occ: ["Kimodo", "UniMate*"] if occ == "pose_animation" else []
    with patch.object(routing, "_rules", side_effect=rules):
        listed = service.animation_backends()
        check("E1 animation_backends", [(r["name"], r["available"], r["motion_meta"]) for r in listed],
              [("Kimodo", True, {"generator": "kimodo"}), ("UniMate-A", True, {"generator": "unimate-a"}),
               ("UniMate-B", False, {"generator": "unimate-b"})])
        auto = service.resolve_animation_backend("")
        check("E2 auto", (auto.backend.name, auto.position), ("Kimodo", 1))
        pick = service.resolve_animation_backend("UniMate-A")
        check("E3 explicit", (pick.backend.name, pick.position, pick.spec, pick.is_fallback),
              ("UniMate-A", 2, "UniMate*", False))
        for name, label in (("Flux", "E4 image backend"), ("UniMate-B", "E5 offline"),
                            ("Nope", "E6 unknown")):
            try:
                got = service.resolve_animation_backend(name)
                check(label + " refused", got.backend.name, "ValueError")
            except ValueError as e:
                check(label + " refused", name in str(e), True)


if __name__ == "__main__":
    part_a()
    part_d()
    part_e()
    part_b()
    part_c()
    print()
    if FAILS:
        print(f"{len(FAILS)} check(s) failed: {FAILS}")
        sys.exit(1)
    print("all checks passed")
