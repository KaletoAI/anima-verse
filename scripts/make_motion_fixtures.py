"""Write native/fixtures/motion: a screen, a ticker, a hologram, effects and moving props as the server builds them.

Usage: ./.venv/bin/python scripts/make_motion_fixtures.py

``--check motion`` of the native client reads them. Each prop is one GLB plus its
payload block ``motion`` (motion.json). The three pictures of the screen have a
plain red, green and blue ground, so the check can tell them apart by colour.
"""
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core import paths  # noqa: E402

paths.init(Path(tempfile.mkdtemp(prefix="motion-fixtures-")))
import numpy as np  # noqa: E402
from app.core import motion_mesh, motion_props, small_motion  # noqa: E402

OUT = ROOT / "native" / "fixtures" / "motion"
FRAMES = [{"text": "A", "colors": ["#ffffff"], "back_color": c} for c in ("#ff0000", "#00ff00", "#0000ff")]
SPECS = {
    "screen": ("screen", {"size_m": [2, 1], "frames": FRAMES, "mode": "slideshow", "interval_s": 4, "transition": "fade",
                          "glitch": "often"}),
    "ticker": ("screen", {"size_m": [2, 1], "frames": FRAMES[:1], "mode": "ticker",
                          "ticker": {"text": "RAMEN", "speed_mps": 0.5}}),
    "hologram": ("hologram", {"size_m": [1, 1], "source": {"glyph": "bowl"}, "mode": "turn", "period_s": 8,
                              "color": "#00e5ff", "flicker": True, "scanlines": True}),
    "steam": ("effect", {"effect": "steam", "size_m": 0.6, "height_m": 2.1, "amount": "heavy"}),
    "lanterns": ("effect", {"effect": "lanterns", "length_m": 6, "sag_m": 0.5, "colors": ["#ff4a2a", "#ffb03a"],
                            "amplitude_deg": 10, "period_s": 3}),
}
#: Ordinary props with named parts: (part, low corner, high corner, colour, glows).
BOXES = {
    "fan": [("housing", (-.5, 0, -.1), (.5, 1, .1), "#808080", False), ("blades", (-.4, .45, .11), (.4, .55, .13), "#202020", False)],
    "traffic": [("housing", (-.15, 0, -.1), (.15, 1, .1), "#202020", False), ("red", (-.1, .7, .1), (.1, .9, .12), "#ff0000", True),
                ("green", (-.1, .1, .1), (.1, .3, .12), "#00ff00", True)],
}
MOVES = {"fan": {"kind": "spin", "axis": "z", "rpm": 60, "parts": ["blades"]},
         "traffic": {"kind": "blink", "pattern": "sequence", "parts": ["red", "green"], "seconds": [3, 2]}}


def boxes(parts) -> bytes:
    out = []
    for name, lo, hi, colour, glows in parts:
        rgb = [int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        material = {"name": name, "pbrMetallicRoughness": {"baseColorFactor": [*rgb, 1], "metallicFactor": 0, "roughnessFactor": 0.8}}
        if glows:
            material["emissiveFactor"] = rgb
        p, n, f = [], [], []
        for axis in range(3):
            for side in (0, 1):
                u, v = (axis + 1) % 3, (axis + 2) % 3
                corner = []
                for a, b in ((0, 0), (1, 0), (1, 1), (0, 1)):
                    c = [0.0] * 3
                    c[axis], c[u], c[v] = (lo, hi)[side][axis], (lo, hi)[a][u], (lo, hi)[b][v]
                    corner.append(c)
                at = len(p)
                p += corner
                n += [[(2 * side - 1) if k == axis else 0 for k in range(3)]] * 4
                f += [[at, at + 1, at + 2], [at, at + 2, at + 3]] if side else [[at, at + 2, at + 1], [at, at + 3, at + 2]]
        out.append({"p": np.array(p, float), "n": np.array(n, float), "f": np.array(f), "material": material})
    return motion_mesh._pack("prop", out, [])


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    rows = {}
    for name, (kind, raw) in SPECS.items():
        built = motion_props.build(name, kind, motion_props.CHECK[kind](raw))
        (OUT / f"{name}.glb").write_bytes(built["full"])
        rows[name] = {"motion": small_motion.payload(built["motion"], None, None, name, 0), "light": built["light"], "dims": built["dims"]}
    for name, parts in BOXES.items():
        (OUT / f"{name}.glb").write_bytes(boxes(parts))
        rows[name] = {"motion": small_motion.payload(None, small_motion.check(MOVES[name]), None, name, 1), "light": None,
                      "dims": {"width_m": parts[0][2][0] * 2, "height_m": 1, "depth_m": .23}}
    (OUT / "motion.json").write_text(json.dumps(rows, indent=1) + "\n")
    print(json.dumps(rows, indent=1))


if __name__ == "__main__":
    main()
