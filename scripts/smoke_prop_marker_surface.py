#!/usr/bin/env python3
"""Smoke: a marker names the SURFACE, and what the renderers take off it.

Usage:
    ./.venv/bin/python scripts/smoke_prop_marker_surface.py

Runs WITHOUT the server against a throwaway storage dir.

Until 2026-07-28 a prop marker said where the figure's ROOT goes. The seat
drop existed only in the 3D client and only for ROOM markers, so prop authors
baked one in by hand — every marker in the field carried a negative height.
Now the recipe ships ``root_offset`` with the marker, both renderers subtract
it, and the marker means "here is the seat".

The one-time lift that carried the stored fractions across that change was
deleted in 2026-09: it read a prop-level ``markers`` list against prop-level
dims, and no world has carried that shape since the field migration moved both
onto the variants. What stays here is the arithmetic the composition rests on,
worked through BY HAND for a bench like the Wooden Sauna Bench:

    raw bbox      = [1.0, 0.29406, 0.32149]     (mesh units)
    dims          = 1.73 x 0.56 x 0.51 m
    scale s       = max(dims) / max(bbox) = 1.73 / 1.0        = 1.73
    per fraction  = bbox.y x s = 0.29406 x 1.73               = 0.50872 m
    drop (real)   = 0.234 x 1.70 m                            = 0.3978 m
                    (shipped as 0.398: the payload is millimetres)

    height_m(-0.63)   = -0.63    x 0.50872                    = -0.32048 m
    height_m(0.41933) =  0.41933 x 0.50872                    =  0.21332 m
    height_m(1.0)     =  the box top                          =  0.50872 m

Part 4 pins the COMPOSITION against the renderer's placement law (§ B2), the
three terms that made a seat land beside its prop (finding 2026-08-20). Hand
case: raw box 1 x 1 x 2 (mesh units), dims with max 1.0 m, fix_euler y = 20,
placement yaw 30.

    scale    snap(20) = 0  ->  the box is measured UNROTATED (§ B2 step 2,
             v5.1 Nr. 4), so s = max_m / max(bbox) = 1.0 / 2 = 0.5.
             (The exact fix would have measured 2.22141 and shrunk the marker's
             prop to s = 0.45017 — 10 % below the mesh next to it.)
    seat     the box turned by the REAL fix Ry(20), BEFORE the yaw:
             x' in [0, 1.62373] -> centre 0.811865
             z' in [-0.34202, 1.87939] -> centre 0.768685,  y bottom 0
    marker   at [0.5, 0.45, 0.5] -> the raw point (0.5, 0.45, 1.0), turned:
             x = 0.5*cos20 + 1.0*sin20 = 0.811865   (= the centre)
             z = -0.5*sin20 + 1.0*cos20 = 0.768685  (= the centre)
             -> offset (0, 0) at EVERY yaw, height 0.5 * 0.45 = 0.225 m
    marker   at [1.0, 0.45, 0.5] sits half a raw unit +x of the centre, so it
             is 0.5 * 0.5 = 0.25 m from the anchor — at every yaw, because a
             rotation keeps a length. At yaw 0 that is (0.235, -0.086)
             (the fix has already turned it by 20 degrees), at yaw 30
             (0.161, -0.192); both have length 0.25.

That last invariant is the whole point of the § B2 revision: the object hangs
on its own centre, so turning it turns the seat around the same point instead
of sliding the mesh out from under it.

Part 5 pins the WHOLE VERTICAL CHAIN after E5 ("Ein Boden", § A16.9), from the
storey datum to the y a figure's root lands on — the finding of 2026-08-21,
"the figure sits somewhere else on the prop than the marker says". Hand case:
the bench above, sit marker at fraction 1.135, in a CLOSED room on storey 0,
no ground offset and no placement trim.

    s        = max(dims) / max(bbox) = 1.73 / 1.00000       = 1.73
    height_m = 1.135 x 0.29406 x 1.73                       = 0.577402 -> 0.577
    bottom_y = storey_floor_y(0) 0.00
             + _plate_top(level 0) 0.00                     (E5a: no plate)
             + PROP_CLEARANCE 0.01                          = 0.01
    y_world  = 0.00 + 0.00 + 0.01 + 0.577                   = 0.587
    root_off = groups["seat"].root_drop 0.234 x 1.70 m      = 0.3978
               (the payload rounds it to millimetres: 0.398)
    root y   = 0.587 - 0.398                                = 0.189

    The drop comes from the PLACE TYPE the marker names (Task 4 of
    plan-posen-plaetze.md): the pose catalog's ``groups``, not a table in the
    scene recipe. The marker therefore carries a ``group`` (``seat``), a
    stable ``id`` and finished ``slots`` — capacity 1 ⇒ ``slots == [at_world]``
    — and is addressed as ``"<placement.id>/<marker.id>"`` = ``"p1/s1"`` with
    the placement's label, else the prop's name (``"Bench"``).

Part 2 pins the place types themselves. Since plan-platztypen.md there are
four, and they name a BODY SHAPE, not a piece of furniture: ``stand`` (0),
``ground`` (0), ``seat`` (0.234) and ``lie`` (0.001). ``bed`` and ``floor``
merged into ``lie``; the old ``bed`` drop of 0.631 was calibrated in 2026-08
against a Mixamo ``sleep`` clip that was deleted three days later (c2eb166d),
so it had been describing a clip nobody plays. Everything lying plays
``laying.fbx`` today — one clip, one drop. ``counter`` is gone with it; its
only pose was a sitting one.

Both drops are derived for the CONTACT point since 2026-09-08 (decision of
2026-08-29): the body part that meets the surface — a sitter's buttocks, a
lying body's lowest point — lands ON the marked surface, not the hip joint.
A lying clip is authored on the floor, which is why ``lie`` is all but zero:
0.001 x H = 0.0017 m, shipped as 0.002. Both were re-derived on 2026-09-26
against the reference rig's rest hips as the standing reference (0.243 /
0.003 against the idle clip's hips median before). The derivation lives in
``pose_catalog._load_groups`` and is re-run by hand in
``scripts/smoke_platztypen.py`` part 4 and measured on the real skeleton in
``scripts/smoke_prop_marker_place.mjs`` E5. The hip-joint values of the same
morning (0.320 / 0.075) sat a sitter 0.131 m in the cushion and a lying body
0.122 m in the mattress.

Part 3b runs the PLACES migration (clip kind -> place type, stable ids) on the
legacy layout shape. Its sibling, the one-time SURFACE lift that made a marker
name the seat instead of the figure's root, was deleted in 2026-09 together
with the numbers this header used to derive: it read a prop-level ``markers``
list against prop-level dims, and no world has carried that shape since the
field migration moved both onto the variants.

    The invariant that survives every datum change: y_world - bottom_y is the
    marker's own composed height, 0.577 — the seat belongs to the OBJECT.

Red probes, all three of them numbers that must NOT come out:

    0.11 / 0.687 / 0.289    the same chain on the PRE-E5 datum (room plate top
                            0.10), which is what a leftover plate term would
                            produce;
    -0.3418                 the root the admin prop viewer produced until this
                            round. It anchored the HIPS BONE of the "posed"
                            skeleton minus 0.03 x H — but every clip is played
                            in place (the Mixamo hips POSITION track is
                            dropped), so the hips never move and that reading
                            is ONE constant for every clip alike: 0.9288 m at
                            H = 1.70 m, measured on the reference figure
                            (shared/models/figure). Against the four-group
                            table it puts a sitter 0.9288 - 0.398 = 0.5308 m
                            too low, a lying figure 0.9288 - 0.002 = 0.9268 m
                            too low and a stander the full 0.9288 m too low.
                            The renderer half is pinned in
                            `scripts/smoke_prop_marker_place.mjs` part E.
"""
import math
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

FAILED: list[str] = []


def check(label: str, got, want, tol: float = 5e-4) -> None:
    ok = (abs(got - want) <= tol) if isinstance(want, float) else got == want
    print(f"  {'ok  ' if ok else 'FAIL'} {label}: {got!r}"
          + ("" if ok else f"  (expected {want!r})"))
    if not ok:
        FAILED.append(label)


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="smoke-marker-"))
    from app.core import paths
    paths.init(tmp)
    from app.core import db
    db.init_schema()
    from app.core import props as ps
    from app.core.room_recipe import compose_prop_marker
    from app.core.places_migration import group_for_kind, migrate_places_once
    from app.core.pose_catalog import get_groups
    from app.core.scene_recipe import FIGURE_HEIGHT_M

    BBOX = [1.0, 0.29406, 0.32149]
    DIMS = [1.73, 0.56, 0.51]
    ROT = {"x": 0, "y": 0, "z": 0}

    def height_of(at_y: float) -> float:
        """Composed marker height in real metres, straight from the recipe."""
        return compose_prop_marker(
            bbox=BBOX, rotation=ROT, dims=DIMS, frac=[0.5, at_y, 0.525],
            placement_yaw=0, placement_offset_y=0, facing=None)["height_m"]

    print("1. the composition is linear in the fraction")
    check("height(-0.63)", height_of(-0.63), -0.32048)
    check("height(0.41933)", height_of(0.41933), 0.21332)
    check("height(1.0) = the box top", height_of(1.0), 0.50872)

    print("\n2. the drop the renderers subtract — the catalog's place types")
    groups = get_groups()
    drop_real = groups["seat"]["root_drop"] * FIGURE_HEIGHT_M
    check("seat drop in real metres", drop_real, 0.3978)
    # What a client receives: the server rounds the metre value to millimetres
    # (scene_recipe._root_drop). Checked on the ROUNDED number, because that
    # is the one every renderer subtracts.
    check("…shipped as millimetres", round(drop_real, 3), 0.398)
    check("a standing spot drops by nothing", groups["stand"]["root_drop"], 0.0)
    # ONE lying group since plan-platztypen.md: bed (0.631) and floor (0.051)
    # were never two body shapes, only two clips, and the bed one was
    # calibrated against a Mixamo ``sleep`` clip that was deleted in c2eb166d.
    # Everything lying plays ``laying.fbx`` today, a clip authored on the
    # floor: its own hips height already puts the body on its surface, so the
    # contact-derived drop is all but zero — 0.001 x H = 0.0017 m, shipped as
    # 0.002 (2026-09-26 against the rig rest, pose_catalog._load_groups).
    check("lie drops by the serving clip's contact", groups["lie"]["root_drop"], 0.001)
    check("lie drop in real metres", groups["lie"]["root_drop"] * FIGURE_HEIGHT_M,
          0.0017)
    check("…shipped as millimetres",
          round(groups["lie"]["root_drop"] * FIGURE_HEIGHT_M, 3), 0.002)
    check("a ground spot drops by nothing", groups["ground"]["root_drop"], 0.0)
    check("the furniture-named groups are gone",
          sorted(g for g in ("bed", "floor", "counter") if g in groups), [])
    # The legacy kind → place type rule speaks the CURRENT vocabulary (it still
    # runs in a world that never got the places_v1 flag): sit is a seat,
    # sit-ground is ground, everything sleeping/lying is one lie, the rest
    # stands.
    check("legacy kind sit -> seat", group_for_kind("sit"), "seat")
    check("legacy kind sleep -> lie", group_for_kind("sleep"), "lie")
    check("legacy kind laying -> lie", group_for_kind("laying"), "lie")
    check("legacy kind lie -> lie", group_for_kind("lie"), "lie")
    check("legacy kind sit-ground -> ground", group_for_kind("sit-ground"), "ground")
    check("legacy kind idle -> stand", group_for_kind("idle"), "stand")

    print("\n3. the places migration: kind -> place type, ids everywhere")
    pid = "bench-smoke"
    (paths.get_storage_dir() / "props" / pid).mkdir(parents=True, exist_ok=True)
    ps._write_sidecar(pid, {
        "name": "Bench", "width_m": DIMS[0], "depth_m": DIMS[1],
        "height_m": DIMS[2], "bbox": BBOX, "rotation": ROT,
        "markers": [{"animation": "sit", "at": [0.5, -0.63, 0.525]},
                    {"animation": "idle", "at": [0.2, 0.0, 0.2]}],
    })
    from app.models.world import _load_world_data, upsert_locations
    upsert_locations([{
        "id": "loc1", "name": "Loc", "rooms": [{
            "id": "r1", "name": "Room", "layout": {
                "x": 0.0, "y": 0.0, "w": 4.0, "d": 4.0,
                "markers": [{"at": [1.0, 1.0], "animation": "sleep"},
                            {"at": [2.0, 2.0], "animation": "laying",
                             "id": "keepme"}],
                "props": [{"prop_id": pid, "at": [2.0, 2.0]}]}}]}], sync_world=True)
    stats = migrate_places_once()
    # Room: sleep -> group + id (2), laying -> group only, id kept (1);
    # placement: id (1); sidecar: 2 markers x (group + id) = 4.
    check("room markers changed", stats.get("room_markers"), 3)
    check("placements changed", stats.get("placements"), 1)
    check("prop markers changed", stats.get("prop_markers"), 4)
    lay = _load_world_data()["locations"][0]["rooms"][0]["layout"]
    check("sleep became a lying place", lay["markers"][0]["group"], "lie")
    check("laying became the SAME lying place", lay["markers"][1]["group"], "lie")
    check("an existing id is kept", lay["markers"][1]["id"], "keepme")
    check("no animation key survives in the room",
          any("animation" in m for m in lay["markers"]), False)
    check("the placement got an id", len(lay["props"][0].get("id") or ""), 8)
    markers = ps.read_sidecar(pid)["markers"]
    check("sit became a seat", markers[0]["group"], "seat")
    check("idle became a standing spot", markers[1]["group"], "stand")
    check("no animation key survives in the sidecar",
          any("animation" in m for m in markers), False)
    ids = [m.get("id") for m in markers]
    check("8-char base32 ids, distinct",
          all(len(i) == 8 and set(i) <= set("abcdefghijklmnopqrstuvwxyz234567")
              for i in ids) and len(set(ids)) == 2, True)
    check("...and the sanitizer now reads them (the seat survives)",
          [m["group"] for m in ps.sanitize_markers(markers)],
          ["seat", "stand"])
    check("second places run is a no-op", migrate_places_once(), {})

    print("\n4. the composition follows the placement law (§ B2)")
    FIX20 = {"x": 0, "y": 20, "z": 0}

    def compose(frac, yaw, rotation=FIX20):
        return compose_prop_marker(
            bbox=[1.0, 1.0, 2.0], rotation=rotation, dims=[1.0, 0.6, 0.4],
            frac=frac, facing=None, placement_yaw=yaw, placement_offset_y=0)

    centre = compose([0.5, 0.45, 0.5], 30)
    # Scale at the 90°-ROUNDED fix: 0.5, not the exact fix's 0.45017.
    check("height at the box centre", centre["height_m"], 0.225)
    check("the centre marker stays ON the anchor", centre["offset_m"], [0.0, 0.0])
    check("facing rides the placement yaw", centre["facing"], 30.0)

    off0 = compose([1.0, 0.45, 0.5], 0)
    off30 = compose([1.0, 0.45, 0.5], 30)
    check("half a raw unit out, yaw 0", off0["offset_m"], [0.235, -0.086])
    check("… the same point at yaw 30", off30["offset_m"], [0.161, -0.192])
    for label, m in (("yaw 0", off0), ("yaw 30", off30), ("yaw 217",
                     compose([1.0, 0.45, 0.5], 217))):
        d = math.hypot(m["offset_m"][0], m["offset_m"][1])
        # The yaw turns the seat about the object's own centre, so its DISTANCE
        # from the anchor cannot depend on the angle (§ B2 step 3).
        check(f"distance from the anchor at {label}", d, 0.25, 1e-3)

    # A 90°-step fix is the only one where box and mesh agree exactly, and it
    # must not change the size: snap(90) == 90.
    quarter = compose([0.5, 0.45, 0.5], 0, {"x": 0, "y": 90, "z": 0})
    check("a 90° fix keeps the scale", quarter["height_m"], 0.225)

    print("\n5. the vertical chain from the storey datum to the figure root")
    from app.core.scene_recipe import (PROP_CLEARANCE, ROOM_PLATE_TOP,
                                       _markers, _prop_models, _plate_top,
                                       storey_floor_y)

    STOREY = 2.8
    composed = compose_prop_marker(
        bbox=BBOX, rotation=ROT, dims=DIMS, frac=[0.42, 1.135, 0.68],
        facing=None, placement_yaw=0, placement_offset_y=0)
    composed["group"] = "seat"
    composed["id"] = "s1"
    composed["placement"] = 0
    recipe = {
        "room_id": "a", "level": 0, "floor_offset_y": 0.0,
        "markers": [], "prop_markers": [composed],
        "placements": [{
            "prop_id": pid, "id": "p1", "label": "", "prop_name": "Bench",
            "at": [1.0, 2.0], "yaw": 0, "has_model": False,
            "dims": {"width_m": DIMS[0], "depth_m": DIMS[1],
                     "height_m": DIMS[2]},
        }],
    }
    room = {"layout": {"x": 0.0, "y": 0.0, "w": 4.0, "d": 4.0, "level": 0}}

    check("the composed seat height", composed["height_m"], 0.577)
    check("storey 0 has no floor plate", _plate_top(recipe), 0.0)
    check("storey 0 IS the datum", storey_floor_y(0, STOREY), 0.0)

    spec = _prop_models(recipe, STOREY)[0]
    # The last argument is "this room has a diorama" (v10) — false here: the
    # seat under test is a PROP marker, and a prop marker never carries the key.
    marker = _markers(recipe, room, STOREY, False)[0]
    check("prop bottom_y = the clearance alone", spec["bottom_y"], 0.01)
    check("the marker names the SURFACE", marker["y_world"], 0.587)
    check("root drop rides with the marker", marker["root_offset"], 0.398)
    check("the place is placement/marker", marker["id"], "p1/s1")
    check("its label is the prop's name", marker["label"], "Bench")
    check("group and capacity", (marker["group"], marker["capacity"]), ("seat", 1))
    check("capacity 1: the one slot IS the marker", marker["slots"],
          [marker["at_world"]])
    check("no animation key any more", "animation" in marker, False)
    # THE INVARIANT: whatever the datum does, the seat stays the object's own
    # height over its own underside.
    check("y_world - bottom_y is the composed height",
          marker["y_world"] - spec["bottom_y"], 0.577)
    root_y = marker["y_world"] - marker["root_offset"]
    check("the figure's root lands here", root_y, 0.189)

    # Red probes — the numbers of the abandoned laws.
    check("the pre-E5 room plate is not in bottom_y",
          abs(spec["bottom_y"] - (ROOM_PLATE_TOP + PROP_CLEARANCE)) > 1e-6,
          True)
    check("the pre-E5 room plate is not in y_world",
          abs(marker["y_world"] - 0.687) > 1e-6, True)
    # 0.9288 m is what the prop viewer's deleted hips rule answered for EVERY
    # clip; against the table it sinks a sitter by 0.9288 - 0.398 = 0.5308 m.
    check("the deleted hips-anchor root is 0.5308 m lower",
          root_y - (marker["y_world"] - 0.9288), 0.5308, 1e-3)

    shutil.rmtree(tmp, ignore_errors=True)
    print()
    if FAILED:
        print(f"FAILED ({len(FAILED)}): {', '.join(FAILED)}")
        return 1
    print("all checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
