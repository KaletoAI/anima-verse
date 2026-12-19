#!/usr/bin/env python3
"""Smoke: window_glow reaches the STORED scene of a plan hull (Paket 3, acceptance finding B1).

Usage:  ./.venv/bin/python -m scripts.smoke_window_glow_scene

The path the client really reads: save_hull_model writes the hull sidecar exactly as a build does, then
scene_recipe._compose_stored (the composer behind GET /play/locations/{id}/scene) composes the location with
scene_inputs() -> get_client_meta() — not a hand-made meta. A temp world, no server, no Blender.

Expected, by hand:
(a) location loc_wg_tower (outline 10 x 10 m, map3d.window_glow {fraction 0.4, palette ["#ffd9a0", "#a8d8ff"],
    strength 2}), a hull of style "modern" saved through save_hull_model -> the building spec has
    window_glow with fraction 0.4, strength 2, colours = the palette words resolved by window_glow
    (warm #ffd9a0, cold #a8d8ff), cells true.
(b) without map3d.window_glow and a style without window_glow -> no window_glow key at all
    (window_glow.resolve of nothing is None).
On e4423006a (a) fails: get_client_meta handed no "hull" on, so the spec never had window_glow.
"""
import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["ANIMATION_CLIPS_DIR"] = tempfile.mkdtemp(prefix="smoke_wg_clips_")

from app.core import paths  # noqa: E402

STORAGE = Path(tempfile.mkdtemp(prefix="smoke_wg_"))
paths.init(STORAGE)
atexit.register(shutil.rmtree, STORAGE, ignore_errors=True)

from app.core import config, db  # noqa: E402

config.load(paths.get_config_path())
db.init_schema()

from app.core import hull_styles, scene_recipe, window_glow  # noqa: E402
from app.core.location_model3d import save_hull_model  # noqa: E402
from app.models.world import get_location_by_id, upsert_location  # noqa: E402

failures = []


def check(label, cond, detail=None):
    print(("  ok   " if cond else "  FAIL ") + label
          + ("" if cond or detail is None else f"   -> {detail!r}"))
    if not cond:
        failures.append(label)


SQ = [[-5.0, -5.0], [5.0, -5.0], [5.0, 5.0], [-5.0, 5.0]]
STYLE = "modern" if hull_styles.get_style("modern") else next(iter(hull_styles.load_styles()))


def tower(lid, glow):
    m3 = {"boundary": SQ, "outline": SQ, "floors": 4}
    if glow is not None:
        m3["window_glow"] = glow
    upsert_location({"id": lid, "name": lid, "pos_x": 0.0, "pos_z": 0.0, "yaw_deg": 0.0,
                     "map3d": m3, "rooms": []}, sync_world=False)
    place = {"width_m": 10.0, "offset_x": 0.0, "offset_z": 0.0, "offset_y": 0.0}
    save_hull_model(lid, b"glTF-full", b"glTF-low", placement_full=place, placement_low=place,
                    description={"style": STYLE, "seed": 1, "overrides": {}},
                    fingerprint="fp", style_id=STYLE)
    scene_recipe.invalidate_scene_cache(lid)
    scene = scene_recipe._compose_stored(get_location_by_id(lid), lid) or {}
    return next((m for m in scene.get("models") or [] if m.get("plan_hull")), {})


spec = tower("loc_wg_tower", {"fraction": 0.4, "palette": ["#ffd9a0", "#a8d8ff"], "strength": 2})
glow = spec.get("window_glow") or {}
want = window_glow.resolve((hull_styles.get_style(STYLE) or {}).get("window_glow"),
                           {"fraction": 0.4, "palette": ["#ffd9a0", "#a8d8ff"], "strength": 2},
                           "loc_wg_tower")
check("(a) plan hull spec found", spec.get("plan_hull") is True, sorted(spec))
check("(a) window_glow present", bool(glow), spec)
check("(a) fraction/strength", glow.get("fraction") == 0.4 and glow.get("strength") == 2, glow)
check("(a) colours", [c.lower() for c in glow.get("colors") or []] == ["#ffd9a0", "#a8d8ff"], glow)
check("(a) cells", glow.get("cells") is True, glow)
check("(a) equals window_glow.resolve + cells", {k: v for k, v in glow.items() if k != "cells"} == want,
      (glow, want))

style_glow = (hull_styles.get_style(STYLE) or {}).get("window_glow")
spec = tower("loc_wg_plain", None)
if style_glow:
    check("(b) style glow alone", (spec.get("window_glow") or {}).get("fraction") is not None, spec)
else:
    check("(b) no window_glow", "window_glow" not in spec, spec.get("window_glow"))

print("\nall ok" if not failures else f"\n{len(failures)} FAILED: {failures}")
sys.exit(1 if failures else 0)
