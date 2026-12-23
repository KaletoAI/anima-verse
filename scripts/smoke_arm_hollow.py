"""Smoke: the cloth under the arm — an armhole without sleeves, and cloth caught between a lowered arm and the torso
(``garment_template_build``, 2026-12-22; docs/garment-templates.md, "The armhole without sleeves" and after it).

Usage:
    ./.venv/bin/python scripts/smoke_arm_hollow.py

Without Blender (bpy stubbed; the BVH is a stand-in for flat walls). By hand:

[1] ``sleeveless_drop``: rows at arc 0 / 2 / 4 / 6 cm stand 10 / 8 / 6 / 4 cm outward, limit 7 cm: reached half-way between
    2 and 4 cm -> 3 cm in each of the three inner columns, 0 in the first and last. Evening out may not go under the need
    and 1-2-1 never exceeds the largest value -> exactly 0, 3, 3, 3, 0.
[2] A longer column (rows every 2 cm down to 10 cm). One of five in need (4 cm), one pass: its neighbours get (0 + 2 * 0 + 4) / 4
    = 1 cm, itself max((0 + 8 + 0) / 4, 4) = 4 cm.
[3] A column that never comes within the limit drops by ``most``; one that starts within it needs nothing. A SHORT piece:
    rows at 0 / 1.5 / 3 / 4.5 cm, never within the limit: half the column is 2.25 cm, three rows 1 cm apart leave
    4.5 - 3 = 1.5 cm -> 1.5; a column of 3 cm has no room at all -> 0. ``sleeveless_armhole`` on such a flat piece leaves no two
    rows of a column closer than 5 mm (without the bound the edge fell onto the hem).
[4] ``arm_side``: more than half the weight on Arm / ForeArm / Hand of a side; the Shoulder bone is the torso's; exactly half
    is not more than half. ``wall_parts``: a face across two parts belongs to none.
[5] ``pinched``, room 19 mm. The torso's wall at x = 0 facing +x, its cloth at 4 mm facing +x, the arm's wall facing it (-x): the
    two distances add up to where the arm's wall stands. At 18 mm -> pinched; at 20 -> 4 and 16 mm to the two,
    each under 19 -> pinched; at 24 -> 20 mm to the arm -> free; at -20 (the arm inside the torso) -> pinched; loose cloth at
    30 mm and the arm's wall at 10: 30 mm off its own, but the walls stand 10 apart -> pinched; at -70 (74 mm from the cloth, beyond the 60 mm reach) -> free. The wall at 18 mm facing the same way as
    the cloth (+x: beside the crease) -> free. A hand (wall at -20 mm, 24 mm past the cloth) in a coat's skirt: no torso behind
    -> free; the hip 50 mm behind the cloth's 0 -> 54 - 24 = 30 mm of room -> free.
[6] Arm cloth 4 mm off its arm (wall at 18 mm) against the torso -> pinched; without its own arm behind it -> free.
[7] ``pinch_fade`` on a chain with 1 cm edges, width 6 cm, the first vertex held: t = d / 6 -> 0 at 0, 3 t^2 - 2 t^3 = 7 / 27 at
    2 cm, 1/2 at 3 cm, 1 from 6 cm on; nothing held -> 1 everywhere. A NaN vertex at the end of the chain: it ends, and the
    others keep their values.
[8] The keys against main 35c0ea396: a sleeveless top, dress and jacket, a strapped dress and every other bodice piece have a new drape key, a
    skirt, trousers and a strapless dress and a strapped top (a corset's shell) keep theirs; ``cut_sig`` does not know either version (no image job), ``tsig`` follows
    SLEEVELESS_VERSION only without sleeves.
[9] ``cloth_keys``: id 1 on three vertices, 30 mm and twice 1 mm from where it was built -> the two on one point are 1, the far
    one (index 1) gets -2; an id outside the plan (index 4) gets -5.
[10] ``sleeveless_runs``, a loop 0..9 with ids 10..15 below: id 0 lost and 9 the nearest left -> the loop is 9, 1..8: 9 once (it
    is cyclic). Lost 4 of 16 = 25 % -> None. A column with two rows left -> None.
[11] A strapped dress, a grid of ids r * 5 + c, 2 cm apart, y pointing down with r. Faces in rows 1.. everywhere but (1, 1), in row 0 only
    under the straps (columns 0 and 3): its free edge from foot to foot is 6, down the step to 11, 12, up to 7, 8. No strap, or a
    start on a strap -> None. No evening out and nothing to lower: the columns' heads 6, 7, 8 stay, the step's corners 11 and 12
    go to 1/3 and 2/3 between 6 (x = 2 cm) and 7 (4 cm). Lowered and evened out for real, the feet and the straps stay to the bit,
    also when a foot was merged with its neighbour on the edge and heads the next column too.
"""
import importlib.util
import math
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import MagicMock

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
MAIN = "35c0ea396"
FAILS = []


def check(label, got, want, tol=None):
    ok = got == want if tol is None else bool(np.max(np.abs(np.asarray(got, float) - np.asarray(want, float))) <= tol)
    print(("OK   " if ok else "FAIL ") + label + ("" if ok else f"  got {got}, want {want}"))
    if not ok:
        FAILS.append(label)


class Walls:
    """Nearest point on flat walls x = const (every face of one tree lies in one plane)."""

    def __init__(self, co, faces):
        a, b, c = (np.array(co[i], float) for i in faces[0][:3])
        n = np.cross(b - a, c - a)
        self.x, self.n = a[0], n / np.linalg.norm(n)

    @classmethod
    def FromPolygons(cls, co, faces):
        return cls(co, faces)

    def find_nearest(self, p, reach):
        d = abs(p[0] - self.x)
        return (np.array([self.x, p[1], p[2]]), self.n, 0, d) if d <= reach else (None, None, None, None)


def builder():
    for name in ("bpy", "bmesh", "mathutils", "mathutils.bvhtree", "mathutils.kdtree"):
        sys.modules.setdefault(name, MagicMock())
    sys.path.insert(0, str(ROOT / "app/blender/scripts"))
    import garment_template_build as b
    b.BVHTree = Walls
    b.Vector = lambda p: np.asarray(p, float)
    b.gd.P = "mixamorig:"
    return b


def wall(x, facing):
    """One square of a wall at ``x`` whose normal points to +x or -x."""
    sq = [(x, 0.0, 0.0), (x, 1.0, 0.0), (x, 1.0, 1.0), (x, 0.0, 1.0)]      # y cross z = +x
    return sq if facing > 0 else sq[::-1]


def main_module():
    src = subprocess.run(["git", "show", f"{MAIN}:app/core/garment_template.py"], cwd=ROOT, capture_output=True,
                         text=True, check=True).stdout
    path = Path(tempfile.mkdtemp(prefix="arm-hollow-")) / "garment_template_main.py"
    path.write_text(src, encoding="utf-8")
    spec = importlib.util.spec_from_file_location("garment_template_main", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def geometry():
    b = builder()
    arc = [0.0, 0.02, 0.04, 0.06]
    far = [0.10, 0.08, 0.06, 0.04]
    check("[1] 3 cm in the inner columns", b.sleeveless_drop([far] * 5, [arc] * 5, 0.07), [0, 0.03, 0.03, 0.03, 0], 1e-12)
    long = [0.0, 0.02, 0.04, 0.06, 0.08, 0.10]
    near = [0.05, 0.04, 0.03, 0.02, 0.01, 0.0]
    one = [near, near, [0.10, 0.09, 0.07, 0.06, 0.05, 0.04], near, near]
    check("[2] one column, one pass", b.sleeveless_drop(one, [long] * 5, 0.07, passes=1), [0, 0.01, 0.04, 0.01, 0], 1e-12)
    never = [near, [0.2] * 6, near]
    check("[3] never within the limit", b.sleeveless_drop(never, [long] * 3, 0.07, most=0.04), [0, 0.04, 0], 1e-12)
    check("[3] within it already", b.sleeveless_drop([near] * 3, [long] * 3, 0.07), [0, 0, 0], 0)
    short = [0.0, 0.015, 0.03, 0.045]
    check("[3] a short column", b.sleeveless_drop([[0.2] * 4] * 3, [short] * 3, 0.07), [0, 0.015, 0], 1e-12)
    check("[3] no room at all", b.sleeveless_drop([[0.2] * 4] * 3, [[0, 0.01, 0.02, 0.03]] * 3, 0.07), [0, 0, 0], 1e-12)
    # seven columns 2 cm apart, five rows of armhole above (open in the middle) and the short column below
    nc, top = 7, 4
    grid = {(r, c): r * nc + c for r in range(top + 4) for c in range(nc)}
    verts = [(0.1 + 0.02 * c, 0.0, -0.015 * r) for r in range(top + 4) for c in range(nc)]
    faces = [(grid[r, c], grid[r + 1, c], grid[r + 1, c + 1], grid[r, c + 1]) for r in range(top + 3) for c in range(nc - 1)
             if r >= top or c in (0, nc - 2)]
    loop = ([grid[0, c] for c in range(1, nc - 1)] + [grid[r, nc - 2] for r in range(1, top + 1)]
            + [grid[top, c] for c in range(nc - 3, 0, -1)] + [grid[r, 1] for r in range(top - 1, 0, -1)])
    columns = [[grid[r, c] for r in range(top, top + 4)] for c in range(1, nc - 1)]
    b.sleeveless_armhole(verts, faces, loop, columns, 0.07, 1.0, [], lambda p: p)
    gap = min(np.linalg.norm(np.subtract(verts[i], verts[j])) for c in columns for i, j in zip(c, c[1:]))
    check(f"[3] rows of a short piece stay apart ({gap * 1000:.1f} mm)", bool(gap >= 0.005), True)

    names = ["mixamorig:Spine2", "mixamorig:LeftShoulder", "mixamorig:LeftArm", "mixamorig:LeftForeArm", "mixamorig:RightArm",
             "mixamorig:RightHandIndex1"]
    W = np.array([[1, 0, 0, 0, 0, 0], [0, 1, 0, 0, 0, 0], [0.4, 0, 0.3, 0.3, 0, 0], [0.5, 0, 0.5, 0, 0, 0],
                  [0, 0, 0, 0, 0.3, 0.7]], float)
    check("[4] arm_side", [int(x) for x in b.arm_side(names, W)], [0, 0, 1, 0, -1])

    parts = b.wall_parts([(0, 1, 2), (2, 3, 4), (3, 4, 5)], np.array([0, 0, 0, -1, -1, -1]))
    check("[4] wall_parts", parts, {0: [(0, 1, 2)], 1: [], -1: [(3, 4, 5)]})

    out_x = np.array([[1.0, 0.0, 0.0]])

    def caught(x_cloth, normal, own, walls):
        """``walls`` = {part: (x, facing)}."""
        co, parts = [], {}
        for part, (x, facing) in walls.items():
            parts[part] = [tuple(range(len(co), len(co) + 4))]
            co += wall(x, facing)
        return bool(b.pinched(np.array([[x_cloth, 0.5, 0.5]]), normal, np.array([own]), co, parts, 0.019)[0])
    for label, x, facing, want in (("18 mm between the walls: pinched", 0.018, -1, True), ("4 mm behind, 16 mm ahead: pinched", 0.020, -1, True),
                                   ("20 mm ahead: free", 0.024, -1, False),
                                   ("the arm 20 mm inside the torso: pinched", -0.02, -1, True),
                                   ("beyond the reach: free", -0.07, -1, False),
                                   ("a wall looking the same way: free", 0.018, 1, False)):
        check("[5] " + label, caught(0.004, out_x, 0, {0: (0.0, 1), 1: (x, facing)}), want)
    check("[5] loose cloth, 10 mm between the walls: pinched", caught(0.030, out_x, 0, {0: (0.0, 1), 1: (0.010, -1)}), True)
    check("[5] a hand, no torso behind: free", caught(0.004, out_x, 0, {1: (-0.02, -1)}), False)
    check("[5] a hand, the hip 54 mm behind: free", caught(0.004, out_x, 0, {0: (-0.05, 1), 1: (-0.02, -1)}), False)
    check("[6] arm cloth against the torso", caught(0.014, -out_x, -1, {0: (0.0, 1), -1: (0.018, -1)}), True)
    check("[6] without its arm behind: free", caught(0.014, -out_x, -1, {0: (0.0, 1)}), False)

    chain = np.array([[0.01 * i, 0.0, 0.0] for i in range(9)])
    edges = [(i, i + 1) for i in range(8)]
    hold = np.zeros(9, bool)
    check("[7] nothing held", b.pinch_fade(chain, edges, hold, 0.06), np.ones(9), 0)
    hold[0] = True
    f = b.pinch_fade(chain, edges, hold, 0.06)
    check("[7] the fade", [f[0], f[2], f[3], f[6], f[8]], [0, 7 / 27, 0.5, 1, 1], 1e-9)
    chain[8] = np.nan
    f = b.pinch_fade(chain, edges, hold, 0.06)
    check("[7] it ends with a NaN vertex", [f[0], f[2], f[3], f[6]], [0, 7 / 27, 0.5, 1], 1e-9)

    built = np.array([[0.0, 0, 0], [0.1, 0, 0]])
    co = np.array([[0.0, 0, 0], [0.13, 0, 0], [0.101, 0, 0], [0.101, 0, 0], [0.5, 0, 0]])
    check("[9] cloth_keys", b.cloth_keys([0, 1, 1, 1, 7], co, built), [0, -2, 1, 1, -5])

    ring = [(math.cos(2 * math.pi * i / 10), math.sin(2 * math.pi * i / 10), 0.0) for i in range(10)]
    ring[9] = (1.0, -0.1, 0.0)          # nearer to 0 than 1 is
    built = np.array(ring + [(x, 0.0, 0.0) for x in (5.0, 6.0, 7.0, 35.0, 36.0, 37.0)])
    side = {"loop": list(range(10)), "columns": [[3, 10, 11, 12], [4, 13, 14, 15]]}
    check("[10] the loop is cyclic", b.sleeveless_runs(side, set(range(1, 16)), built),
          ([9, *range(1, 9)], side["columns"]))
    check("[10] a quarter lost", b.sleeveless_runs(side, set(range(4, 16)), built), None)
    check("[10] two rows left", b.sleeveless_runs(side, set(range(16)) - {10, 11}, built), None)
    check("[10] three rows left", b.sleeveless_runs(side, set(range(16)) - {11}, built)[1][0], [3, 10, 12])

    def grid(rows, cols=5):
        faces = [(5 * r + c, 5 * (r + 1) + c, 5 * (r + 1) + c + 1, 5 * r + c + 1) for r in range(rows) for c in range(cols - 1)
                 if (r > 0 or c in (0, 3)) and (r, c) != (1, 1)]
        return [(0.02 * c, 0.02 * r, 0.0) for r in range(rows + 1) for c in range(cols)], faces
    verts, faces = grid(8)
    straps = {0, 1, 5, 6, 3, 4, 8, 9}
    edge = b.strap_edge(faces, straps, 12)
    check("[11] the edge from foot to foot", min(edge, edge[::-1]), [6, 11, 12, 7, 8])
    check("[11] no strap, a start on one", [b.strap_edge(faces, set(), 12), b.strap_edge(faces, straps, 6)], [None, None])
    columns = [[5 * r + c for r in range(1, 9) if 5 * r + c not in (11, 12)] for c in (1, 2, 3)]
    flat = list(verts)
    b.sleeveless_armhole(flat, faces, [6, 11, 12, 7, 8], columns, 1.0, 1.0, straps, lambda p: p, passes=0, closed=False)
    check("[11] the step's corners between the heads", [flat[i] for i in (6, 11, 12, 7, 8)],
          [(x, 0.02, 0.0) for x in (0.02, 0.02 + 0.02 / 3, 0.02 + 0.04 / 3, 0.04, 0.06)], 1e-12)
    low = list(verts)
    b.sleeveless_armhole(low, faces, [6, 11, 12, 7, 8], columns, 0.0, 1.0, straps, lambda p: p, closed=False)
    check("[11] feet and straps stay", [low[i] for i in sorted(straps)], [verts[i] for i in sorted(straps)])
    check("[11] the edge between them is lower", bool(min(low[i][1] for i in (11, 12, 7)) > 0.02), True)
    merged = list(verts)
    b.sleeveless_armhole(merged, faces, [6, 11, 12, 7, 8], [columns[0], [6, *columns[1][1:]], columns[2]], 0.0, 1.0, straps,
                         lambda p: p, closed=False)
    check("[11] a foot that heads the next column too stays", [merged[i] for i in sorted(straps)],
          [verts[i] for i in sorted(straps)])


def keys():
    from app.core import garment_template as gt
    from app.core import garment_template_cut as gtc
    old = main_module()
    top = {"kind": "top", "shoulders": "covered", "sleeves": "none", "length_m": 0.6, "neckline": "round", "fit": 0.3,
           "sleeve_fit": 0.3, "fabric": "medium"}
    dress = {**top, "kind": "dress", "length_m": 0.95}
    jacket = {**top, "kind": "jacket", "front": "open"}
    kw = dict(base_sha="b" * 64, texture_sha="t" * 12, lower=[])

    def due(p):
        return gt.tsig(p, **kw) != old.tsig(p, **kw)
    bare = {"top": top, "dress": dress, "jacket": jacket}
    long = {k: {**p, "sleeves": "long"} for k, p in bare.items()}
    bare["strapped dress"] = {**dress, "shoulders": "straps"}
    corset = {**top, "shoulders": "straps", "neckline": "straight"}
    check("[8] sleeveless_piece", [gt.sleeveless_piece(p) for p in (*bare.values(), *long.values(), corset)],
          [True] * 4 + [False] * 4)
    check("[8] bodice pieces are due", [due(p) for p in (*bare.values(), *long.values())], [True] * 7)
    # short ones: from ``STRIDE_LENGTH_M`` on the stride shapes move the key (``smoke_garment_template``)
    others = [{"kind": "skirt", "length_m": 0.3, "fabric": "medium"},
              {"kind": "trousers", "trouser_length": "full", "leg_shape": "straight", "seat": "regular",
               "trouser_waist": "belt", "fly": "zip", "hem": "plain", "rise": "mid", "fit": 0.2, "fabric": "stiff"},
              {**dress, "length_m": 0.3, "shoulders": "strapless"}, corset]
    check("[8] the others keep their key", [due(p) for p in others], [False] * 4)

    def cuts():
        return [gtc.cut_sig(p, base_sha="b" * 64, lower=[]) for p in (*bare.values(), *long.values())]

    def drapes():
        return [gt.tsig(p, **kw) for p in (*bare.values(), *long.values())]
    c0, t0 = cuts(), drapes()
    for name, follows in (("SLEEVELESS_VERSION", [True] * 4 + [False] * 3), ("PINCH_VERSION", [True] * 7)):
        keep = getattr(gt, name)
        try:
            setattr(gt, name, 99)
            c1, t1 = cuts(), drapes()
        finally:
            setattr(gt, name, keep)
        check(f"[8] cut key without {name}", c1, c0)
        check(f"[8] drape key with {name}", [a != b for a, b in zip(t0, t1)], follows)


def main() -> int:
    geometry()
    keys()
    print("FAIL" if FAILS else "PASS", len(FAILS), "failed")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
