#!/usr/bin/env python3
"""Every character's dressed body shape ("ob<hash>", ``figure.shape_inputs``) gets its views from a DRESSED picture
(user 2026-12-08 for temporary NPCs, 2026-12-09 for normal characters too: "gleiches gilt auch für normale character"),
never painted onto the plain body's views: dressed full-body reference (edit of the profile image with the person
attributes and the shape's dress text) -> A-pose front (edit of that reference) -> back / sides (edits of the front).
The plain body is still built first and kept.

Usage:
    ./.venv/bin/python -m scripts.smoke_shape_picture_views

Runs against a THROWAWAY storage + instance directory (paths.init before any world-DB import) — no world, no hub,
no GPU. Stubs: base_body.base_signature -> BSIG, dressed_views -> ("front", "back"), side_views_dressed -> False,
base_body.is_base_pipeline -> True, base_body._profile_of -> per-character PROFILES below,
inventory.get_item / motion_item_cache.item_snapshot -> COAT (one in-body piece),
model_refs.current_profile_image -> a temp PNG, full_body_reference._render and
expression_regen.render_character_image record their call and write a 4x4 PNG,
base_body_gates.hand_pose_gate -> {"ok": True}.

Expected, derived by hand from base_body's "Body shape views from a dressed picture" section:

[1] Temporary NPC: shape_inputs of the dressed NPC carry free_text True and views "dressed_reference" (PICTURE_VIEWS).
[2] Temporary NPC render_shape_views(front, back): {"ok": True, "error": ""}; ONE reference render
    (occasion/use case of full_body_reference.BASE_OCCASION / BASE_USE_CASE, render profile dressed — outfit_worn
    True —, block ending in the dress text "they now wear " + TEXT); TWO view renders: the front with use case
    "base_front_edit", occasion "base_front", style_character ending in SAME_CLOTHING, extra_negative POSE_NEGATIVE,
    its reference a frozen copy named like the stored reference (fullbody_<shape>.png); the back with use case
    "base_view_back", occasion "base_view", back_view True, extra_negative POSE_NEGATIVE. Both sidecars:
    views_from "dressed_reference", base_signature BSIG.
[3] The plain body's views are never read by render_shape_views: no base view exists here, yet both views are current
    (shape_view_shas BSIG -> both non-empty; another bsig -> both "").
[4] Again without force: nothing rendered. force=True on the back: 1 view render, 0 reference renders. force=True
    on the front: 1 reference render + 1 view render.
[5] Costs: picture_view_jobs(front, back) == 3; shape_view_jobs_of front/back == 2 / 1; dressed_view_jobs() == 3;
    with the back file gone shape_view_jobs == 1.
[6] Normal character ("Demo", human-roleplay, not an NPC; stored profile has equipped_pieces == {}, while the wanted
    figure wears one in_body piece {"outer": "coat"}):
    - shape_inputs carry views == "dressed_reference" and NO "free_text" key;
    - render_shape_views(front, back) takes the picture chain and passes figure._dressed_profile(profile, sets, [])
      for an item shape (not the bare stored profile): 1 reference render whose render_profile["equipped_pieces"] ==
      {"outer": "coat"} and render_profile["equipped_items"] == [] (block containing the coat's fragment "a navy wool
      coat") + 2 view renders (front, back);
    - the front edit's style_character ends with SAME_CLOTHING;
    - both sidecars carry views_from == "dressed_reference" (is_picture_shape_view True), base_signature == BSIG;
    - shape_view_jobs_of("front") == 2, shape_view_jobs_of("back") == 1; shape_view_jobs == 0 when both exist, 1 with
      the back missing, 3 with both missing, and 3 when an old painted front sidecar (without views_from) sits on disk.
"""
import copy
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

TMP = tempfile.mkdtemp(prefix="smoke_shape_pv_")
os.environ["STORAGE_DIR"] = TMP
INSTANCE = os.path.join(TMP, "instance")
os.environ["INSTANCE_DIR"] = INSTANCE
os.environ["ANIMATION_CLIPS_DIR"] = os.path.join(TMP, "clips")
from app.core import paths  # noqa: E402
paths.init(TMP)
paths.init_instance(INSTANCE)
from app.core import db  # noqa: E402
db.init_schema()

import json  # noqa: E402
from PIL import Image  # noqa: E402
from app.core import base_body, base_body_gates, expression_regen, figure, model_refs, motion_item_cache  # noqa: E402
from app.core import full_body_reference as fbr  # noqa: E402
from app.models import inventory  # noqa: E402

FAILS = []
BSIG = "base0123abcd"
TEXT = "a grey wool coat over a linen shirt, dark trousers and leather boots"
NPC = "Npc A"
NORMAL = "Demo"
COAT = {"id": "coat", "name": "Wool Coat", "category": "outfit_piece",
        "prompt_fragment": "a navy wool coat",
        "outfit_piece": {"slots": ["outer"], "mesh_mode": "in_body"}}
ITEMS = {"coat": COAT}
PROFILES = {
    NPC: {"template": "npc-temporary", "outfit_description": TEXT, "outfit_worn": True,
          "equipped_pieces": {}, "equipped_items": [], "hair_appearance": "short grey hair"},
    NORMAL: {"template": "human-roleplay", "model_pipeline": "base_body", "gender": "female", "age": 30,
             "equipped_pieces": {}, "equipped_items": ["lantern"]},
}


def check(label, got, want):
    ok = got == want
    print(("  OK   " if ok else "  FAIL ") + f"{label}: {got!r}" + ("" if ok else f" — expected {want!r}"))
    if not ok:
        FAILS.append(label)


def png(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGBA", (4, 4), (200, 100, 50, 255)).save(path)
    return path


inventory.get_item = lambda item_id, **_k: copy.deepcopy(ITEMS.get(str(item_id)))
motion_item_cache.item_snapshot = lambda **_k: copy.deepcopy(ITEMS)
base_body.is_base_pipeline = lambda *_a, **_k: True
base_body.base_signature = lambda name, profile=None, **_k: BSIG
base_body.dressed_views = lambda: ("front", "back")
base_body.side_views_dressed = lambda: False
base_body._profile_of = lambda name, profile=None: dict(profile) if profile is not None else dict(PROFILES[name])
SOURCE = png(Path(TMP) / "profile.png")
model_refs.current_profile_image = lambda *_a, **_k: SOURCE
base_body_gates.hand_pose_gate = lambda _p: {"ok": True}

REF_CALLS, VIEW_CALLS = [], []


def fake_render(character_name, **kw):
    REF_CALLS.append(kw)
    return png(Path(TMP) / "ref_out.png").read_bytes(), ".png", "PROMPT", "sha-of-source"


def fake_view(character_name, **kw):
    VIEW_CALLS.append(kw)
    out = png(Path(str(kw["output_stem"]) + ".png"))
    out.with_suffix(".json").write_text(json.dumps(dict(kw.get("sidecar_extra") or {})), encoding="utf-8")
    return str(out)


fbr._render = fake_render
expression_regen.render_character_image = fake_view

print("[1] temporary NPC: the shape inputs say how the views are made")
npc_profile = dict(PROFILES[NPC])
fig = figure.wanted_figure(NPC, profile=npc_profile)
sets = figure.worn_sets(NPC, pieces={}, profile=npc_profile)
inputs = figure.shape_inputs(NPC, sets, bsig=BSIG, variant="rigged", profile=npc_profile)
check("free_text", inputs.get("free_text"), True)
check("views", inputs.get("views"), "dressed_reference")
check("constant", base_body.PICTURE_VIEWS, "dressed_reference")
shape = fig.shape
check("meshed shape", shape.startswith("ob"), True)

print("[2] temporary NPC: reference -> front -> back")
r = base_body.render_shape_views(NPC, fig, ["front", "back"], force=False)
check("result", r, {"ok": True, "error": ""})
check("reference renders", len(REF_CALLS), 1)
ref = REF_CALLS[0]
check("ref occasion", ref["occasion"], fbr.BASE_OCCASION)
check("ref use case", ref["use_case"], fbr.BASE_USE_CASE)
check("ref profile dressed", ref["render_profile"].get("outfit_worn"), True)
check("ref block ends with the dress text", ref["block"].endswith("they now wear " + TEXT), True)
check("view renders", len(VIEW_CALLS), 2)
front, back = VIEW_CALLS
check("front use case", front["image_use_case"], "base_front_edit")
check("front occasion", front["occasion"], "base_front")
check("front keeps the clothing", front["style_character"].endswith(base_body.SAME_CLOTHING), True)
check("front negative", front["extra_negative"], base_body.POSE_NEGATIVE)
check("front reference name", Path(front["reference_image"]).name, f"{base_body.DRESSED_REFERENCE_PREFIX}{shape}.png")
check("back use case", back["image_use_case"], "base_view_back")
check("back occasion", back["occasion"], "base_view")
check("back_view", back["back_view"], True)
check("back negative", back["extra_negative"], base_body.POSE_NEGATIVE)
refs = model_refs.get_model_refs_dir(NPC)
for kind in ("tpose", "tpose_back"):
    meta = json.loads((refs / f"{kind}_{shape}.json").read_text(encoding="utf-8"))
    check(f"{kind} views_from", meta.get("views_from"), "dressed_reference")
    check(f"{kind} is_picture_shape_view", base_body.is_picture_shape_view(meta), True)
    check(f"{kind} base_signature", meta.get("base_signature"), BSIG)
check("reference stored", base_body.dressed_reference(NPC, shape) is not None, True)

print("[3] the plain body's views are never read by render_shape_views")
check("no base front", model_refs.find_ref_image(NPC, "tpose", BSIG), None)
shas = base_body.shape_view_shas(NPC, shape, BSIG)
check("both current", all(shas.get(v) for v in ("front", "back")), True)
check("another bsig: none", base_body.shape_view_shas(NPC, shape, "base99999999"), {"front": "", "back": ""})

print("[4] reuse and forced renders")
REF_CALLS.clear()
VIEW_CALLS.clear()
base_body.render_shape_views(NPC, fig, ["front", "back"], force=False)
check("nothing again", (len(REF_CALLS), len(VIEW_CALLS)), (0, 0))
base_body.render_shape_views(NPC, fig, ["back"], force=True)
check("forced back", (len(REF_CALLS), len(VIEW_CALLS)), (0, 1))
REF_CALLS.clear()
VIEW_CALLS.clear()
base_body.render_shape_views(NPC, fig, ["front"], force=True)
check("forced front", (len(REF_CALLS), len(VIEW_CALLS)), (1, 1))

print("[5] costs")
check("set", base_body.picture_view_jobs(("front", "back")), 3)
check("jobs_of front/back", (base_body.shape_view_jobs_of("front"), base_body.shape_view_jobs_of("back")), (2, 1))
check("dressed_view_jobs", base_body.dressed_view_jobs(), 3)
for p in refs.glob(f"tpose_back_{shape}.*"):
    p.unlink()
check("back missing", base_body.shape_view_jobs(NPC, shape, BSIG), 1)

print("[6] normal character (one in-body piece, not an NPC)")
REF_CALLS.clear()
VIEW_CALLS.clear()
normal_profile = dict(PROFILES[NORMAL])
in_body_pieces = {"outer": "coat"}
n_fig = figure.wanted_figure(NORMAL, profile=normal_profile, pieces=in_body_pieces)
n_sets = figure.worn_sets(NORMAL, pieces=in_body_pieces, profile=normal_profile)
n_inputs = figure.shape_inputs(NORMAL, n_sets, bsig=BSIG, variant="rigged", profile=normal_profile)
check("normal views", n_inputs.get("views"), "dressed_reference")
check("normal no free_text", "free_text" in n_inputs, False)
check("normal fig.free_text", n_fig.free_text, False)
check("normal in_body", n_fig.in_body, ("coat",))
n_shape = n_fig.shape
check("normal meshed shape", n_shape.startswith("ob"), True)

nr = base_body.render_shape_views(NORMAL, n_fig, ["front", "back"], force=False)
check("normal result", nr, {"ok": True, "error": ""})
check("normal reference + 2 views", (len(REF_CALLS), len(VIEW_CALLS)), (1, 2))
check("normal ref profile wears shape pieces", REF_CALLS[0]["render_profile"].get("equipped_pieces"), in_body_pieces)
check("normal ref profile drops held items", REF_CALLS[0]["render_profile"].get("equipped_items"), [])
check("normal ref block carries the piece", "a navy wool coat" in REF_CALLS[0]["block"], True)
n_front, n_back = VIEW_CALLS
check("normal front ends with SAME_CLOTHING", n_front["style_character"].endswith(base_body.SAME_CLOTHING), True)
check("normal back occasion", n_back["occasion"], "base_view")
n_refs = model_refs.get_model_refs_dir(NORMAL)
for kind in ("tpose", "tpose_back"):
    meta = json.loads((n_refs / f"{kind}_{n_shape}.json").read_text(encoding="utf-8"))
    check(f"normal {kind} views_from", meta.get("views_from"), "dressed_reference")
    check(f"normal {kind} is_picture_shape_view", base_body.is_picture_shape_view(meta), True)
    check(f"normal {kind} base_signature", meta.get("base_signature"), BSIG)
check("normal reference stored", base_body.dressed_reference(NORMAL, n_shape) is not None, True)
check("normal jobs_of", (base_body.shape_view_jobs_of("front"), base_body.shape_view_jobs_of("back")), (2, 1))
check("normal shape_view_jobs all current", base_body.shape_view_jobs(NORMAL, n_shape, BSIG), 0)
for p in n_refs.glob(f"tpose_back_{n_shape}.*"):
    p.unlink()
check("normal shape_view_jobs back missing", base_body.shape_view_jobs(NORMAL, n_shape, BSIG), 1)
# An old painted shape view (no views_from) is never current.
(n_refs / f"tpose_{n_shape}.json").write_text(
    json.dumps({"dressed": True, "base_signature": BSIG}), encoding="utf-8")
check("painted front not current", base_body.shape_view_shas(NORMAL, n_shape, BSIG), {"front": "", "back": ""})
check("normal shape_view_jobs painted front + missing back", base_body.shape_view_jobs(NORMAL, n_shape, BSIG), 3)

print()
if FAILS:
    print(f"FAILED ({len(FAILS)}): {FAILS}")
    sys.exit(1)
print("ALL OK")
