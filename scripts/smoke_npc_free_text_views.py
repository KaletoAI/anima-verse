#!/usr/bin/env python3
"""A temporary NPC's dressed body shape is made from a DRESSED picture (user 2026-12-08: "die Form des unbekleideten
Körpers zu nehmen und die Sachen zu projizieren ist keine gute Idee"), never painted onto the plain body's views:
dressed full-body reference (edit of the profile image with the outfit text) -> A-pose front (edit of that
reference) -> back (edit of the front). The plain body is still built as well (undressing needs it).

Usage:
    ./.venv/bin/python scripts/smoke_npc_free_text_views.py

Runs against a THROWAWAY storage + instance directory (paths.init before any world-DB import) — no world, no hub,
no GPU. Stubs: base_body.base_signature -> BSIG, dressed_views -> ("front", "back"), side_views_dressed -> False,
base_body._profile_of -> the NPC profile below, model_refs.current_profile_image -> a temp PNG,
full_body_reference._render and expression_regen.render_character_image record their call and write a 4x4 PNG,
base_body_gates.hand_pose_gate -> {"ok": True}.

Expected, derived by hand from base_body's "Free-text wardrobe" section:

[1] shape_inputs of the dressed NPC carry free_text True and views "dressed_reference" (FREE_TEXT_VIEWS).
[2] render_shape_views(front, back) of the wanted figure: {"ok": True, "error": ""}; ONE reference render
    (occasion/use case of full_body_reference.BASE_OCCASION / BASE_USE_CASE, render profile dressed — outfit_worn
    True —, block ending in the dress text "they now wear " + TEXT); TWO view renders: the front with use case
    "base_front_edit", occasion "base_front", style_character ending in FREE_TEXT_SAME_CLOTHING, extra_negative
    POSE_NEGATIVE, its reference a frozen copy named like the stored reference (fullbody_<shape>.png); the back with
    use case "base_view_back", occasion "base_view", back_view True, extra_negative POSE_NEGATIVE. Both sidecars:
    free_text_views "dressed_reference", base_signature BSIG.
[3] The plain body's views are never read: no base view exists here, yet both views are current
    (shape_view_shas BSIG -> both non-empty; another bsig -> both "").
[4] Again without force: nothing rendered. force=True on the back: 1 view render, 0 reference renders. force=True
    on the front: 1 reference render + 1 view render.
[5] Costs: free_text_view_jobs(front, back) == 3; shape_view_jobs_of front/back free_text == 2 / 1 (item shapes
    1 / 2); dressed_view_jobs(free_text=True) == 3; with the back file gone shape_view_jobs == 1.
"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

TMP = tempfile.mkdtemp(prefix="smoke_npc_ftv_")
os.environ["STORAGE_DIR"] = TMP
os.environ["INSTANCE_DIR"] = os.path.join(TMP, "instance")
os.environ["ANIMATION_CLIPS_DIR"] = os.path.join(TMP, "clips")
from app.core import paths  # noqa: E402
paths.init(TMP)
from app.core import db  # noqa: E402
db.init_schema()

import json  # noqa: E402
from PIL import Image  # noqa: E402
from app.core import base_body, base_body_gates, expression_regen, figure, model_refs  # noqa: E402
from app.core import full_body_reference as fbr  # noqa: E402

FAILS = []
BSIG = "base0123abcd"
TEXT = "a grey wool coat over a linen shirt, dark trousers and leather boots"
NAME = "Npc A"
PROFILE = {"template": "npc-temporary", "outfit_description": TEXT, "outfit_worn": True,
           "equipped_pieces": {}, "equipped_items": [], "hair_appearance": "short grey hair"}


def check(label, got, want):
    ok = got == want
    print(("  OK   " if ok else "  FAIL ") + f"{label}: {got!r}" + ("" if ok else f" — expected {want!r}"))
    if not ok:
        FAILS.append(label)


def png(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGBA", (4, 4), (200, 100, 50, 255)).save(path)
    return path


base_body.base_signature = lambda name, profile=None, **_k: BSIG
base_body.dressed_views = lambda: ("front", "back")
base_body.side_views_dressed = lambda: False
_orig_profile_of = base_body._profile_of
base_body._profile_of = lambda name, profile=None: profile if profile is not None else dict(PROFILE)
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

print("[1] the shape inputs say how the views are made")
fig = figure.wanted_figure(NAME, profile=dict(PROFILE))
sets = figure.worn_sets(NAME, pieces={}, profile=dict(PROFILE))
inputs = figure.shape_inputs(NAME, sets, bsig=BSIG, variant="rigged", profile=dict(PROFILE))
check("free_text", inputs.get("free_text"), True)
check("views", inputs.get("views"), "dressed_reference")
check("constant", base_body.FREE_TEXT_VIEWS, "dressed_reference")
shape = fig.shape
check("meshed shape", shape.startswith("ob"), True)

print("[2] reference -> front -> back")
r = base_body.render_shape_views(NAME, fig, ["front", "back"], force=False)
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
check("front keeps the clothing", front["style_character"].endswith(base_body.FREE_TEXT_SAME_CLOTHING), True)
check("front negative", front["extra_negative"], base_body.POSE_NEGATIVE)
check("front reference name", Path(front["reference_image"]).name, f"fullbody_{shape}.png")
check("back use case", back["image_use_case"], "base_view_back")
check("back occasion", back["occasion"], "base_view")
check("back_view", back["back_view"], True)
check("back negative", back["extra_negative"], base_body.POSE_NEGATIVE)
refs = model_refs.get_model_refs_dir(NAME)
for kind in ("tpose", "tpose_back"):
    meta = json.loads((refs / f"{kind}_{shape}.json").read_text(encoding="utf-8"))
    check(f"{kind} free_text_views", meta.get("free_text_views"), "dressed_reference")
    check(f"{kind} base_signature", meta.get("base_signature"), BSIG)
check("reference stored", base_body.free_text_reference(NAME, shape) is not None, True)

print("[3] the plain body's views are never read")
check("no base front", model_refs.find_ref_image(NAME, "tpose", BSIG), None)
shas = base_body.shape_view_shas(NAME, shape, BSIG)
check("both current", all(shas.get(v) for v in ("front", "back")), True)
check("another bsig: none", base_body.shape_view_shas(NAME, shape, "base99999999"), {"front": "", "back": ""})

print("[4] reuse and forced renders")
REF_CALLS.clear(); VIEW_CALLS.clear()
base_body.render_shape_views(NAME, fig, ["front", "back"], force=False)
check("nothing again", (len(REF_CALLS), len(VIEW_CALLS)), (0, 0))
base_body.render_shape_views(NAME, fig, ["back"], force=True)
check("forced back", (len(REF_CALLS), len(VIEW_CALLS)), (0, 1))
REF_CALLS.clear(); VIEW_CALLS.clear()
base_body.render_shape_views(NAME, fig, ["front"], force=True)
check("forced front", (len(REF_CALLS), len(VIEW_CALLS)), (1, 1))

print("[5] costs")
check("set", base_body.free_text_view_jobs(("front", "back")), 3)
check("jobs_of front/back free text", (base_body.shape_view_jobs_of("front", free_text=True),
                                       base_body.shape_view_jobs_of("back", free_text=True)), (2, 1))
check("jobs_of front/back items", (base_body.shape_view_jobs_of("front"), base_body.shape_view_jobs_of("back")),
      (1, 2))
check("dressed_view_jobs free text", base_body.dressed_view_jobs(free_text=True), 3)
for p in refs.glob(f"tpose_back_{shape}.*"):
    p.unlink()
check("back missing", base_body.shape_view_jobs(NAME, shape, BSIG), 1)

print()
if FAILS:
    print(f"FAILED ({len(FAILS)}): {FAILS}")
    sys.exit(1)
print("ALL OK")
