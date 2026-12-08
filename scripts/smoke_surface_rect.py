#!/usr/bin/env python3
"""Smoke: storage-surface sub-rectangle schema, reader, placement and anchor repair.

Usage:
    /home/dev/projekte/anima-verse/.venv/bin/python scripts/smoke_surface_rect.py

Runs without the server: STORAGE_DIR and INSTANCE_DIR are pointed at a temp
directory and paths.init(tmp) is called before importing any world-DB module.

Hand-derived expectations:
[a] sanitize_surface:
    - None and {} -> None; {"height_m": 0.75} -> {"height_m": 0.75}.
    - {"height_m": 0.75, "rect": {"x_m": 0.6, "z_m": -0.0, "width_m": 0.6, "depth_m": 0.8}}
      -> {"height_m": 0.75, "rect": {"x_m": 0.6, "z_m": 0.0, "width_m": 0.6, "depth_m": 0.8}}.
    - Extra junk keys on both surface and rect are dropped:
      {"height_m": 0.75, "junk": 1, "rect": {"x_m": 0.1, "z_m": -0.2, "width_m": 0.5,
       "depth_m": 0.4, "extra": "ignored"}}
      -> {"height_m": 0.75, "rect": {"x_m": 0.1, "z_m": -0.2, "width_m": 0.5, "depth_m": 0.4}}.
    - Rejects with ValueError: negative width (-0.2), width <= 0.01 (0.01),
      depth <= 0.01 (0.0), NaN in rect or height_m, missing key in rect ("depth_m"),
      and missing "height_m".
[b] surface_rect clamping and variant scaling:
    - Prop without rect -> surface_rect(prop) is None; prop_surface(prop) == 0.85.
    - Prop with 2.0 x 1.0 footprint and rect sticking out (x_m=0.8, z_m=-0.4,
      width_m=0.8, depth_m=0.6 -> right edge 1.2 > 1.0, top edge -0.7 < -0.5):
      max_x = (2.0 - 0.8) / 2 = 0.6 -> x_m = 0.6;
      max_z = (1.0 - 0.6) / 2 = 0.2 -> z_m = -0.2;
      surface_rect(prop) == {"x_m": 0.6, "z_m": -0.2, "width_m": 0.8, "depth_m": 0.6}.
    - Variant with doubled width (4.0 x 1.0 vs base 2.0 x 1.0) on rect
      (x_m=0.6, z_m=0.0, width_m=0.6, depth_m=0.8):
      sx = 4.0 / 2.0 = 2.0, sz = 1.0 -> {"x_m": 1.2, "z_m": 0.0, "width_m": 1.2, "depth_m": 0.8};
      prop_surface(prop, variant=1) == 0.85 (still height float only).
[c] compute_anchor with one support prop (2.0 x 1.0, at [2.5, 2.0], yaw 0,
    surface height_m=0.85, rect x_m=0.6, z_m=0.0, width_m=0.6, depth_m=0.8):
    - For 6 items of size 0.10 m (radius = 0.05 m), rect half-extents are 0.30 and 0.40
      (with 0.05 m edge inset: hw = 0.20, hd = 0.30).
    - Every item lands on "S" at y == 0.85 with prop-local (lx, lz) satisfying
      |lx - 0.6| <= 0.3 - 0.05 and |lz - 0.0| <= 0.4 - 0.05, and pairwise distance >= 0.10.
[d] Same support rotated by yaw = 90 at [2.5, 2.0]:
    - _to_local(2.5, 2.0, 90.0, x, z) = (-(z - 2.0), x - 2.5).
    - Every item of 6 (size 0.10 m, radius = 0.05 m) lands on "S" at y == 0.85 with
      |lx - 0.6| <= 0.3 - 0.05 and |lz - 0.0| <= 0.4 - 0.05.
[e] repair_anchors on a room where an item's anchor [1.9, 2.0] (local x = -0.6, z = 0.0)
    lies on the 2.0 x 1.0 footprint ([1.5, 3.5] x [1.5, 2.5]) at y = 0.85, on = "S",
    but outside rect (local x in [0.3, 0.9]):
    - repair_anchors / upsert_location moves that anchor into rect
      (on == "S", y == 0.85, |lx - 0.6| <= 0.3 - 0.05, |lz| <= 0.4 - 0.05),
      while a control item already inside rect at [3.1, 2.0] keeps its anchor unchanged.
"""

import math
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

FAILURES = []


def check(label: str, ok: bool, detail: str = "") -> None:
    status = "OK  " if ok else "FAIL"
    suffix = f": {detail}" if detail else ""
    print(f"  {status} {label}{suffix}")
    if not ok:
        FAILURES.append(label)


def expect_raises(label: str, fn) -> None:
    try:
        res = fn()
    except ValueError:
        check(label, True)
        return
    except Exception as exc:
        check(label, False, f"unexpected {type(exc).__name__}: {exc}")
        return
    check(label, False, f"returned {res!r} instead of raising ValueError")


def main() -> int:
    eps = 1e-9

    with tempfile.TemporaryDirectory(prefix="surface-rect-") as tmp:
        os.environ["STORAGE_DIR"] = tmp
        os.environ["INSTANCE_DIR"] = tmp
        os.environ["ANIMATION_CLIPS_DIR"] = str(Path(tmp) / "clips")

        from app.core import paths
        paths.init(tmp)
        paths.init_instance(tmp)

        from app.core.db import init_schema
        init_schema()

        from app.core import props
        from app.core.item_placement import (
            _to_local,
            compute_anchor,
            repair_anchors,
            room_geometry,
        )
        from app.models.inventory import add_item, get_room_items
        from app.models.world import get_location_by_id, upsert_location

        # [a] sanitize_surface accepts and rejects
        print("[a] sanitize_surface accepts valid surfaces, drops junk keys, rejects bad inputs")
        check("[a] None -> None", props.sanitize_surface(None) is None)
        check("[a] {} -> None", props.sanitize_surface({}) is None)
        check(
            "[a] height only",
            props.sanitize_surface({"height_m": 0.75}) == {"height_m": 0.75},
        )
        s_valid = props.sanitize_surface({
            "height_m": 0.75,
            "rect": {"x_m": 0.6, "z_m": -0.0, "width_m": 0.6, "depth_m": 0.8},
        })
        check(
            "[a] valid surface + rect",
            s_valid == {
                "height_m": 0.75,
                "rect": {"x_m": 0.6, "z_m": 0.0, "width_m": 0.6, "depth_m": 0.8},
            },
            repr(s_valid),
        )
        s_junk = props.sanitize_surface({
            "height_m": 0.75,
            "junk": 123,
            "rect": {
                "x_m": 0.1,
                "z_m": -0.2,
                "width_m": 0.5,
                "depth_m": 0.4,
                "extra": "ignored",
            },
        })
        check(
            "[a] extra junk keys dropped",
            s_junk == {
                "height_m": 0.75,
                "rect": {"x_m": 0.1, "z_m": -0.2, "width_m": 0.5, "depth_m": 0.4},
            },
            repr(s_junk),
        )

        expect_raises(
            "[a] reject negative width",
            lambda: props.sanitize_surface({
                "height_m": 0.75,
                "rect": {"x_m": 0.0, "z_m": 0.0, "width_m": -0.2, "depth_m": 0.5},
            }),
        )
        expect_raises(
            "[a] reject width <= 0.01",
            lambda: props.sanitize_surface({
                "height_m": 0.75,
                "rect": {"x_m": 0.0, "z_m": 0.0, "width_m": 0.01, "depth_m": 0.5},
            }),
        )
        expect_raises(
            "[a] reject depth <= 0.01",
            lambda: props.sanitize_surface({
                "height_m": 0.75,
                "rect": {"x_m": 0.0, "z_m": 0.0, "width_m": 0.5, "depth_m": 0.0},
            }),
        )
        expect_raises(
            "[a] reject NaN in rect",
            lambda: props.sanitize_surface({
                "height_m": 0.75,
                "rect": {"x_m": float("nan"), "z_m": 0.0, "width_m": 0.5, "depth_m": 0.5},
            }),
        )
        expect_raises(
            "[a] reject NaN height_m",
            lambda: props.sanitize_surface({"height_m": float("nan")}),
        )
        expect_raises(
            "[a] reject missing key in rect",
            lambda: props.sanitize_surface({
                "height_m": 0.75,
                "rect": {"x_m": 0.0, "z_m": 0.0, "width_m": 0.5},
            }),
        )
        expect_raises(
            "[a] reject missing height_m",
            lambda: props.sanitize_surface({
                "rect": {"x_m": 0.0, "z_m": 0.0, "width_m": 0.5, "depth_m": 0.5},
            }),
        )

        # [b] surface_rect clamping & scaling to variant with doubled width
        print("[b] surface_rect clamping into 2.0 x 1.0 footprint and scaling to doubled-width variant")
        no_rect_prop = {
            "width_m": 2.0,
            "depth_m": 1.0,
            "height_m": 0.9,
            "surface": {"height_m": 0.85},
        }
        check("[b] no rect -> None", props.surface_rect(no_rect_prop) is None)
        check("[b] prop_surface returns height float", props.prop_surface(no_rect_prop) == 0.85)

        sticking_out_prop = {
            "width_m": 2.0,
            "depth_m": 1.0,
            "height_m": 0.9,
            "surface": {
                "height_m": 0.85,
                "rect": {"x_m": 0.8, "z_m": -0.4, "width_m": 0.8, "depth_m": 0.6},
            },
        }
        clamped = props.surface_rect(sticking_out_prop)
        check(
            "[b] rect sticking out clamped to {0.6, -0.2, 0.8, 0.6}",
            clamped == {"x_m": 0.6, "z_m": -0.2, "width_m": 0.8, "depth_m": 0.6},
            repr(clamped),
        )
        if clamped is not None:
            check(
                "[b] clamped rect lies inside [-1, 1] x [-0.5, 0.5]",
                clamped["x_m"] - clamped["width_m"] / 2.0 >= -1.0 - eps
                and clamped["x_m"] + clamped["width_m"] / 2.0 <= 1.0 + eps
                and clamped["z_m"] - clamped["depth_m"] / 2.0 >= -0.5 - eps
                and clamped["z_m"] + clamped["depth_m"] / 2.0 <= 0.5 + eps,
                repr(clamped),
            )

        scaled_prop = {
            "width_m": 2.0,
            "depth_m": 1.0,
            "height_m": 0.9,
            "surface": {
                "height_m": 0.85,
                "rect": {"x_m": 0.6, "z_m": 0.0, "width_m": 0.6, "depth_m": 0.8},
            },
            "variant_tiers": [
                {"variant": 0, "tiers": ["full"], "dims": {"width_m": 2.0, "depth_m": 1.0, "height_m": 0.9}},
                {"variant": 1, "tiers": ["full"], "dims": {"width_m": 4.0, "depth_m": 1.0, "height_m": 0.9}},
            ],
        }
        scaled_v0 = props.surface_rect(scaled_prop, variant=0)
        scaled_v1 = props.surface_rect(scaled_prop, variant=1)
        check(
            "[b] base variant=0 rect unchanged",
            scaled_v0 == {"x_m": 0.6, "z_m": 0.0, "width_m": 0.6, "depth_m": 0.8},
            repr(scaled_v0),
        )
        check(
            "[b] doubled-width variant=1 scales x_m and width_m by 2",
            scaled_v1 == {"x_m": 1.2, "z_m": 0.0, "width_m": 1.2, "depth_m": 0.8},
            repr(scaled_v1),
        )
        check(
            "[b] prop_surface(scaled_prop, 1) still returns height only",
            props.prop_surface(scaled_prop, variant=1) == 0.85,
        )

        # [c] compute_anchor on room with 1 support prop (2.0 x 1.0, yaw 0, rect x=0.6, z=0, w=0.6, d=0.8)
        print("[c] compute_anchor puts all items inside rect at yaw 0")
        stall = props.create_prop(
            name="Market Stall",
            category="counter",
            width_m=2.0,
            depth_m=1.0,
            height_m=0.9,
        )
        stall_id = stall["id"]
        props.update_prop(stall_id, {
            "surface": {
                "height_m": 0.85,
                "rect": {"x_m": 0.6, "z_m": 0.0, "width_m": 0.6, "depth_m": 0.8},
            }
        })

        loc_id = "loc_surface_rect"
        room_id = "hall"
        loc = {
            "id": loc_id,
            "name": "Market Hall",
            "pos_x": 0.0,
            "pos_z": 0.0,
            "yaw_deg": 0.0,
            "rooms": [
                {
                    "id": room_id,
                    "name": "Hall",
                    "items": [],
                    "layout": {
                        "x": 0.0,
                        "y": 0.0,
                        "w": 6.0,
                        "d": 4.0,
                        "props": [
                            {
                                "id": "S",
                                "prop_id": stall_id,
                                "at": [2.5, 2.0],
                                "yaw": 0.0,
                            }
                        ],
                    },
                }
            ],
        }
        assert upsert_location(loc, sync_world=False), "initial upsert_location failed"

        geo_0 = room_geometry(get_location_by_id(loc_id), room_id)
        check("[c] room_geometry not None", geo_0 is not None)
        check(
            "[c] PropGeo carries surface_rect",
            geo_0 is not None
            and geo_0["props"][0].get("surface_rect")
            == {"x_m": 0.6, "z_m": 0.0, "width_m": 0.6, "depth_m": 0.8},
            repr(geo_0["props"][0] if geo_0 else None),
        )

        size_m = 0.10
        radius = size_m / 2.0
        occupied_0 = []
        anchors_0 = []
        for idx in range(6):
            anc = compute_anchor(f"rect_item_{idx}", size_m, geo_0, occupied_0)
            anchors_0.append(anc)
            if anc is not None:
                occupied_0.append({"at": anc["at"], "r": radius})

        check("[c] all 6 items anchored", all(a is not None for a in anchors_0), repr(anchors_0))
        all_in_rect_0 = True
        detail_0 = ""
        for idx, anc in enumerate(anchors_0):
            if anc is None:
                all_in_rect_0 = False
                break
            lx, lz = _to_local(2.5, 2.0, 0.0, anc["at"][0], anc["at"][1])
            if not (
                anc["on"] == "S"
                and anc["y"] == 0.85
                and abs(lx - 0.6) <= (0.3 - radius) + eps
                and abs(lz - 0.0) <= (0.4 - radius) + eps
            ):
                all_in_rect_0 = False
                detail_0 = f"idx={idx} anc={anc} local=({lx:.4f}, {lz:.4f})"
                break
        check("[c] every anchor inside rect (|lx - 0.6| <= 0.25, |lz| <= 0.35)", all_in_rect_0, detail_0)

        min_dist_0 = min(
            math.hypot(a["at"][0] - b["at"][0], a["at"][1] - b["at"][1])
            for i, a in enumerate(anchors_0) if a is not None
            for b in anchors_0[i + 1:] if b is not None
        )
        check("[c] no overlap between placed items", min_dist_0 >= size_m - eps, f"min={min_dist_0:.4f}")

        # [d] Same support rotated by yaw = 90
        print("[d] compute_anchor puts all items inside rotated rect at yaw 90")
        loc_90 = get_location_by_id(loc_id)
        loc_90["rooms"][0]["layout"]["props"][0]["yaw"] = 90.0
        assert upsert_location(loc_90, sync_world=False)
        geo_90 = room_geometry(get_location_by_id(loc_id), room_id)

        occupied_90 = []
        anchors_90 = []
        for idx in range(6):
            anc = compute_anchor(f"rot_item_{idx}", size_m, geo_90, occupied_90)
            anchors_90.append(anc)
            if anc is not None:
                occupied_90.append({"at": anc["at"], "r": radius})

        check("[d] all 6 items anchored at yaw 90", all(a is not None for a in anchors_90), repr(anchors_90))
        all_in_rect_90 = True
        detail_90 = ""
        for idx, anc in enumerate(anchors_90):
            if anc is None:
                all_in_rect_90 = False
                break
            lx, lz = _to_local(2.5, 2.0, 90.0, anc["at"][0], anc["at"][1])
            if not (
                anc["on"] == "S"
                and anc["y"] == 0.85
                and abs(lx - 0.6) <= (0.3 - radius) + eps
                and abs(lz - 0.0) <= (0.4 - radius) + eps
            ):
                all_in_rect_90 = False
                detail_90 = f"idx={idx} anc={anc} local=({lx:.4f}, {lz:.4f})"
                break
        check("[d] every yaw-90 anchor inside rect in prop-local frame", all_in_rect_90, detail_90)

        # [e] repair_anchors moves an anchor lying on the footprint but outside the rect
        print("[e] repair_anchors moves an anchor on the footprint but outside rect")
        apple_id = add_item(
            name="Red Apple",
            description="A ripe apple",
            world_placeable=True,
            world_size_m=0.10,
        )["id"]
        mug_id = add_item(
            name="Clay Mug",
            description="A mug already inside rect",
            world_placeable=True,
            world_size_m=0.10,
        )["id"]

        loc_rep = get_location_by_id(loc_id)
        loc_rep["rooms"][0]["layout"]["props"][0]["yaw"] = 0.0
        inside_anchor = {"at": [3.1, 2.0], "y": 0.85, "yaw": 15.0, "on": "S"}
        outside_rect_on_footprint = {"at": [1.9, 2.0], "y": 0.85, "yaw": 0.0, "on": "S"}
        loc_rep["rooms"][0]["items"] = [
            {"item_id": apple_id, "quantity": 1, "hidden": False, "anchor": dict(outside_rect_on_footprint)},
            {"item_id": mug_id, "quantity": 1, "hidden": False, "anchor": dict(inside_anchor)},
        ]
        repaired_count = repair_anchors(loc_rep)
        check("[e] repair_anchors changed exactly 1 entry", repaired_count == 1, repr(repaired_count))
        assert upsert_location(loc_rep, sync_world=False)

        stored_items = {e["item_id"]: e for e in get_room_items(loc_id, room_id)}
        apple_anc = stored_items[apple_id].get("anchor") or {}
        mug_anc = stored_items[mug_id].get("anchor") or {}
        alx, alz = _to_local(2.5, 2.0, 0.0, apple_anc["at"][0], apple_anc["at"][1])
        check("[e] outside-rect item stayed on S at y=0.85",
              apple_anc.get("on") == "S" and apple_anc.get("y") == 0.85, repr(apple_anc))
        check(
            "[e] outside-rect item moved inside rect",
            abs(alx - 0.6) <= (0.3 - radius) + eps and abs(alz) <= (0.4 - radius) + eps,
            f"anchor={apple_anc} local=({alx:.4f}, {alz:.4f})",
        )
        check(
            "[e] inside-rect item kept its anchor unchanged",
            mug_anc == inside_anchor,
            f"got={mug_anc!r} expected={inside_anchor!r}",
        )

    if FAILURES:
        print(f"\nFAILED ({len(FAILURES)}): {', '.join(FAILURES)}")
        return 1
    print("\nALL OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
