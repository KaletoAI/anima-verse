"""Smoke check for scripts/preview_section_art.py (no server, no world DB).

Usage:
    ./.venv/bin/python scripts/smoke_section_art_preview.py

Checks:
1. A valid neutral ``section_view.art`` drawing passes ``validate_art_doc`` with
   0 warnings/dropped entries or layers.
2. Rendering all three states (apart, half, deep) produces 0 skipped
   triangulations and the expected 420x296 panel geometry.
3. Invalid entries/layers (bad shape, polyline without stroke, bad colour) are
   reported loudly in ``warnings``.
4. CLI ``--compare`` writes a valid comparison image and returns 0 under
   ``--strict`` for valid inputs.
5. A channel's ``"backdrop": "receiver"`` and a part's ``"capture": true`` pass validation
   without a warning and are kept (the preview draws no backdrop and measures no part outline,
   it only must not drop the fields).
6. ``straighten`` lays a bent, offset chain on the axis: links of 30, 30 and 25 mm
   (radius 10 mm) bent 30/50/70 degrees and 20 mm off the axis, tip x = 17 mm ->
   every joint has v = 0; the tip end lies at x = 17 - 10 = 7 mm, the root at
   7 - 85 = -78 mm (lengths kept, in order).
"""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import preview_section_art as psa  # noqa: E402


VALID_DOC = {
    "channels": [
        {
            "ids": ["sleeve"],
            "up": "body_front",
            "rest_lumen": 1.0,
            "stretch_full": 2.0,
            "layers": [
                {
                    "shape": "polygon",
                    "points": [
                        [0.0, 1.0, "fraction"],
                        [-1.0, 1.0, "end"],
                        [-1.0, 2.6, "end"],
                        [0.0, 2.6, "fraction"],
                    ],
                    "gradient": {"axis": "v", "stops": [[1.0, "#b8706a"], [2.6, "#6a4044"]]},
                    "stretch_fill": "#e08a7a",
                    "mirror": True,
                    "sharp": True,
                },
                {
                    "shape": "polygon",
                    "points": [
                        [0.0, 1.0, "fraction"],
                        [1.0, 1.0, "fraction"],
                        [1.0, -1.0, "fraction"],
                        [0.0, -1.0, "fraction"],
                    ],
                    "fill": "#3b1f26",
                    "sharp": True,
                },
                {
                    "shape": "polyline",
                    "points": [[0.1, 1.15, "fraction"], [0.9, 1.15, "fraction"]],
                    "stroke": "#e7a69c",
                    "width": 1.4,
                    "mirror": True,
                    "flatten": True,
                },
                {
                    "shape": "polygon",
                    "points": [
                        [-0.04, 1.0, "open"],
                        [0.04, 1.0, "open"],
                        [0.04, 2.8, "open"],
                        [-0.04, 2.8, "open"],
                    ],
                    "fill": "#8899aa80",
                    "z": "over",
                    "mirror": True,
                    "sharp": True,
                },
            ],
        }
    ],
    "parts": [
        {
            "ops": ["rod"],
            "fill": "#d8dee8",
            "stroke": "#f4f6fa",
            "layers": [
                {
                    "shape": "ellipse",
                    "along": "tip",
                    "center": [0.45, 0.35],
                    "radii": [0.22, 0.14],
                    "fill": "#ffffff44",
                }
            ],
        }
    ],
}

INVALID_DOC = {
    "channels": [
        {
            "ids": ["sleeve"],
            "layers": [
                {"shape": "triangle", "points": [[0, 0], [1, 0], [0, 1]], "fill": "#ff0000"},
                {"shape": "polyline", "points": [[0, 0], [1, 0]]},
                {"shape": "polygon", "points": [[0, 0], [1, 0], [0, 1]], "fill": "not-a-color"},
            ],
        },
        {"layers": []},
    ],
    "parts": [],
}


def main() -> int:
    clean, warnings = psa.validate_art_doc(VALID_DOC)
    assert not warnings, f"unexpected warnings: {warnings}"
    assert len(clean["channels"]) == 1 and len(clean["parts"]) == 1
    assert len(clean["channels"][0]["layers"]) == 4
    assert len(clean["parts"][0]["layers"]) == 1

    ch_art, part_art, ch_id, part_op = psa._pick_entries(clean, None, None)
    states = psa.default_states(ch_id, part_op)
    panels, stats = psa.render_row("Valid", ch_art, part_art, states, ss=1)
    assert len(panels) == 3
    for img, st in zip(panels, stats):
        assert img.size == (psa.WINDOW_W, psa.VIEWPORT_H), img.size
        assert st["skipped"] == 0, f"skipped triangulation in {st}"
        assert st["shapes"] > 0, f"no shapes in {st}"

    bad_clean, bad_warnings = psa.validate_art_doc(INVALID_DOC)
    assert len(bad_clean["channels"]) == 1
    assert len(bad_clean["channels"][0]["layers"]) == 0
    assert len(bad_warnings) == 4, f"expected 4 warnings (3 layers + 1 entry), got {bad_warnings}"

    # Signed v gradient produces distinct top (+v) vs bottom (-v) colours and
    # 4-point sharp channel polygons emit subdivided quads (no long diagonal wedges).
    signed_doc = {
        "channels": [
            {
                "ids": ["sleeve"],
                "layers": [
                    {
                        "shape": "polygon",
                        "points": [
                            [0.0, -2.0, "fraction"],
                            [1.0, -2.0, "fraction"],
                            [1.0, 2.0, "fraction"],
                            [0.0, 2.0, "fraction"],
                        ],
                        "gradient": {
                            "axis": "v",
                            "signed": True,
                            "stops": [[-2.0, "#102030"], [2.0, "#f0d0c0"]],
                        },
                        "sharp": True,
                    }
                ],
            }
        ],
        "parts": [],
    }
    s_clean, s_warn = psa.validate_art_doc(signed_doc)
    assert not s_warn, s_warn
    assert s_clean["channels"][0]["layers"][0]["gradient"].get("signed") is True
    sc_art, sp_art, sc_id, sp_op = psa._pick_entries(s_clean, None, None)
    sc_scene = psa.build_scene(psa.default_states(sc_id, sp_op)[1][1], sc_art, sp_art)
    ch_shapes = [s for s in sc_scene.shapes if s.group == 0 and s.filled]
    assert len(ch_shapes) > 16, f"expected subdivided quads, got {len(ch_shapes)}"
    top_r = max(c.r for s in ch_shapes for c in s.colors)
    bot_r = min(c.r for s in ch_shapes for c in s.colors)
    assert top_r > 0.9 and bot_r < 0.1, (top_r, bot_r)

    bd_doc = {"channels": [{"ids": ["sleeve"], "backdrop": "receiver", "layers": []}],
              "parts": [{"ops": ["rod"], "capture": True, "layers": []}]}
    bd_clean, bd_warn = psa.validate_art_doc(bd_doc)
    assert not bd_warn, bd_warn
    assert bd_clean["channels"][0].get("backdrop") == "receiver", bd_clean["channels"][0]
    assert bd_clean["parts"][0].get("capture") is True, bd_clean["parts"][0]

    import math
    o, u = psa.V3(0.0, 0.0, 0.0), psa.V3(1.0, 0.0, 0.0)
    segs, p = [], psa.V3(-0.06, 0.02, 0.0)
    for length, deg in ((0.030, 30.0), (0.030, 50.0), (0.025, 70.0)):
        q = psa.V3(p.x + length * math.cos(math.radians(deg)), p.y + length * math.sin(math.radians(deg)), 0.0)
        segs.append((p, q, 0.010))
        p = q
    st = psa.straighten(segs, o, u, 0.017)
    for a, b, _r in st:
        assert abs(a.y) < 1e-9 and abs(b.y) < 1e-9 and abs(a.z) < 1e-9 and abs(b.z) < 1e-9, st
    assert abs(st[-1][1].x - 0.007) < 1e-9 and abs(st[0][0].x + 0.078) < 1e-9, st
    assert [round(b.x - a.x, 9) for a, b, _r in st] == [0.030, 0.030, 0.025], st

    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        base_p = t / "base.json"
        cand_p = t / "cand.json"
        out_p = t / "compare.jpg"
        base_p.write_text(json.dumps({"channels": [], "parts": []}), encoding="utf-8")
        cand_p.write_text(json.dumps(VALID_DOC), encoding="utf-8")
        proc = subprocess.run(
            [
                sys.executable,
                str(ROOT / "scripts" / "preview_section_art.py"),
                "--compare", str(base_p), str(cand_p),
                "-o", str(out_p),
                "--ss", "1",
                "--strict",
            ],
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 0, f"CLI failed:\n{proc.stdout}\n{proc.stderr}"
        assert out_p.exists() and out_p.stat().st_size > 1000

    print("OK smoke_section_art_preview: validation, 3-state render (skipped=0), bad-layer warnings, backdrop and capture kept, straight part, --compare CLI")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
