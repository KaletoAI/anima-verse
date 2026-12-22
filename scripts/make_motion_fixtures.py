"""Write native/fixtures/motion: a screen, a ticker and a hologram as the server builds them.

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
from app.core import motion_props  # noqa: E402

OUT = ROOT / "native" / "fixtures" / "motion"
FRAMES = [{"text": "A", "colors": ["#ffffff"], "back_color": c} for c in ("#ff0000", "#00ff00", "#0000ff")]
SPECS = {
    "screen": ("screen", {"size_m": [2, 1], "frames": FRAMES, "mode": "slideshow", "interval_s": 4, "transition": "fade",
                          "glitch": "often"}),
    "ticker": ("screen", {"size_m": [2, 1], "frames": FRAMES[:1], "mode": "ticker",
                          "ticker": {"text": "RAMEN", "speed_mps": 0.5}}),
    "hologram": ("hologram", {"size_m": [1, 1], "source": {"glyph": "bowl"}, "mode": "turn", "period_s": 8,
                              "color": "#00e5ff", "flicker": True, "scanlines": True}),
}


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    rows = {}
    for name, (kind, raw) in SPECS.items():
        built = motion_props.build(name, kind, motion_props.CHECK[kind](raw))
        (OUT / f"{name}.glb").write_bytes(built["full"])
        rows[name] = {"motion": built["motion"], "light": built["light"], "dims": built["dims"]}
    (OUT / "motion.json").write_text(json.dumps(rows, indent=1) + "\n")
    print(json.dumps(rows, indent=1))


if __name__ == "__main__":
    main()
