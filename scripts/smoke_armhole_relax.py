"""Smoke: the armhole of a sleeved bodice is evened out over the loop (``garment_template_build.even_armhole``, 2026-12-22).

Usage:
    ./.venv/bin/python scripts/smoke_armhole_relax.py [--body <COPY of a plain base body .glb>]

The yoke and the sleeve's blend used to be evened out separately, each with the armhole loop held fixed, so the loop kept
its corners: a notch at its front and a doubled fold under the arm stood in the cut and stayed in the drape. The rule now:
the loop and the cloth ``ARMHOLE_RELAX_RINGS`` = 3 edges either side of it move together, each vertex half-way to the
mean of its neighbours, ``RELAX_PASSES`` times, laid outside the collider after each pass; held vertices and every open
border stay.

Without Blender (bpy stubbed), on a flat 11 x 11 grid of quads, 1 m apart, ids row * 11 + column, by hand:

[1] Reach. The loop is the one centre vertex (5, 5). A quad grid's edges join 4 neighbours, so 3 edges reach the diamond
    |dr| + |dc| <= 3: 1 + 4 + 8 + 12 = 25 vertices. The border (rows / columns 0 and 10) is 5 away, so all 25 move.
[2] One pass on a checkerboard z = +1 / -1 by (row + column) even / odd: every neighbour of a vertex has the opposite
    sign, so half-way to their mean is 0.5 z + 0.5 (-z) = 0 for each of the 25; every other vertex keeps +-1.
[3] The open border. The loop is (1, 5), one edge from the border row 0. The diamond holds, by row: row 0: 2 * 2 + 1 = 5,
    row 1: 7, row 2: 5, row 3: 3, row 4: 1 = 21 vertices; the 5 of row 0 lie on the open border and stay -> 16 move, and
    after 8 passes over the checkerboard row 0 is still exactly +-1.
[4] A plane is even already: z = 0.3 x + 0.2 y is the mean of its 4 neighbours everywhere, so 8 passes move nothing
    (1e-12).
[5] ``held`` stays: [1] with (5, 6) held -> 24 move and (5, 6) keeps its place.
[6] The collider wins: with ``lay`` = "never under z = 0.5" the 25 of [2] stand at 0.5, not 0.
[7] ``TEMPLATE_VERSIONS``: top, dress and jacket — the three kinds with sleeves (``KIND_FIELDS``) — are due again (at least 14:
    they were 13), the kinds without sleeves keep the version they had at c7fc05671 or a later one of their own.

With ``--body`` (Blender, CPU, 0 hub jobs; everything goes into a temp folder), this checkout's builder beside the one of
commit c7fc05671, the vertices as ``build_bodice`` returns them:

[8] A flat-sewn armhole turns the cloth from yoke to sleeve, it never doubles it: the edges within 3 cm of the loop that
    fold more than 90 degrees measure 0 cm for a long-sleeved and a cap-sleeved top, a long-sleeved dress and an open
    jacket. The old builder fails it on each of the four (the fault that was reported).
[9] Open borders (neck, hem, cuff, the open front) stand where the old builder put them (0 mm).
[10] No sleeve, no loop: a sleeveless top, a dress with straps and a sleeveless jacket come out with the same vertices and the
    same ``islands.json`` bytes.
[11] An off-shoulder top (its armhole is cut away above the band): less fold at the armhole than before, and less in
    the whole piece. The loop itself moves, so an edge on the band's line can change from one side of the 3 cm limit to
    the other; the whole piece is what tells whether folds were only pushed away.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import MagicMock

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
OLD = "c7fc05671"
FAILS = []


def check(label, ok, detail=""):
    print(("OK   " if ok else "FAIL ") + label + (f"  ({detail})" if detail != "" else ""))
    if not ok:
        FAILS.append(label)


def pure():
    for name in ("bpy", "bmesh", "mathutils", "mathutils.bvhtree", "mathutils.kdtree"):
        sys.modules.setdefault(name, MagicMock())
    sys.path.insert(0, str(ROOT / "app/blender/scripts"))
    import garment_template_build as b
    n = 11
    at = lambda r, c: r * n + c  # noqa: E731
    faces = [(at(r, c), at(r, c + 1), at(r + 1, c + 1), at(r + 1, c)) for r in range(n - 1) for c in range(n - 1)]

    def grid(z):
        return [(float(c), float(r), float(z(r, c))) for r in range(n) for c in range(n)]

    def board(r, c):
        return 1.0 if (r + c) % 2 == 0 else -1.0

    def free(p):
        return p
    check("constants 3 rings, 8 passes", (b.ARMHOLE_RELAX_RINGS, b.RELAX_PASSES) == (3, 8))
    diamond = {at(r, c) for r in range(n) for c in range(n) if abs(r - 5) + abs(c - 5) <= 3}
    v = grid(board)
    moved = b.even_armhole(v, faces, {at(5, 5)}, set(), free, passes=1)
    check("[1] the 25 vertices within 3 edges move", set(moved) == diamond and len(moved) == 25, len(moved))
    check("[2] one pass levels them, the rest stays",
          all(abs(v[i][2]) < 1e-12 if i in diamond else v[i] == grid(board)[i] for i in range(n * n)))
    v = grid(board)
    moved = b.even_armhole(v, faces, {at(1, 5)}, set(), free)
    check("[3] 16 move, the open border stays", len(moved) == 16 and v[:n] == grid(board)[:n], len(moved))
    plane = grid(lambda r, c: 0.3 * c + 0.2 * r)
    v = list(plane)
    b.even_armhole(v, faces, {at(5, 5)}, set(), free)
    check("[4] a plane stays", float(np.abs(np.array(v) - np.array(plane)).max()) < 1e-12)
    v = grid(board)
    moved = b.even_armhole(v, faces, {at(5, 5)}, {at(5, 6)}, free)
    check("[5] a held vertex stays", len(moved) == 24 and v[at(5, 6)] == grid(board)[at(5, 6)], len(moved))
    v = grid(board)
    b.even_armhole(v, faces, {at(5, 5)}, set(), lambda p: (p[0], p[1], max(p[2], 0.5)), passes=1)
    check("[6] laid outside the collider", all(abs(v[i][2] - 0.5) < 1e-12 for i in diamond))


def old_versions():
    src = subprocess.run(["git", "show", f"{OLD}:app/core/garment_template.py"], cwd=ROOT, capture_output=True,
                         text=True, check=True).stdout
    return eval(re.search(r"^TEMPLATE_VERSIONS: Dict\[str, int\] = (\{.*?\})", src, re.S | re.M).group(1))  # noqa: S307


def versions():
    from app.core import garment_template as gt
    old = old_versions()
    sleeved = {k for k, fields in gt.KIND_FIELDS.items() if "sleeves" in fields}
    check("[7] top, dress and jacket are the kinds with sleeves", sleeved == {"top", "dress", "jacket"}, sorted(sleeved))
    check("[7] they are due again", all(old[k] == 13 and gt.TEMPLATE_VERSIONS[k] >= 14 for k in sleeved))
    check("[7] no other kind lost its version", all(gt.TEMPLATE_VERSIONS[k] >= old[k] for k in old))


DUMP = '''
_bb = build_bodice


def build_bodice(*a, **k):
    v, f, i = _bb(*a, **k)
    import os
    np.savez(os.environ["ARMHOLE_DUMP"], V=np.array(v), F=np.array([list(x) + [-1] * (4 - len(x)) for x in f]),
             loop=np.array(sorted(i["regions"]["armhole"]), int))
    return v, f, i


if __name__ == "__main__":'''
CUT = r'''
import json, sys
from pathlib import Path
repo, body, out, raw = sys.argv[1:5]
sys.path.insert(0, repo)
from app.core import paths
paths.init(str(Path(out) / "storage"))
from app.blender import runner
from app.core import garment_template as gt
params = gt.validate_params(json.loads(raw))[0]
args = gt.build_args(params, gt.panel_spec(params, gt.measure_body(Path(body).read_bytes())), item_id="cut")
args["cut_only"] = True
res = runner.run(gt.SCRIPT, inputs={"body": Path(body)}, params=args, out_dir=Path(out), timeout_s=600)
if not res.get("ok"):
    sys.exit(str(res.get("error"))[:300])
'''
_TOP = {"kind": "top", "fabric": "medium", "shoulders": "covered", "neckline": "crew", "fit": 0.3, "length_m": 0.5}
_DRESS = {"kind": "dress", "fabric": "medium", "fit": 0.3, "length_m": 0.6}
_JACKET = {"kind": "jacket", "fabric": "medium", "fit": 0.85, "length_m": 0.7, "collar": "lapel", "front": "open"}
SLEEVED = {"top_long": {**_TOP, "sleeves": "long"}, "top_cap": {**_TOP, "sleeves": "cap"},
           "dress_long": {**_DRESS, "shoulders": "covered", "sleeves": "long"},
           "jacket_open": {**_JACKET, "sleeves": "long"}}
SAME = {"top_none": {**_TOP, "sleeves": "none"}, "dress_straps": {**_DRESS, "shoulders": "straps"},
        "jacket_none": {**_JACKET, "sleeves": "none"}}
OFF = {"top_off": {**_TOP, "shoulders": "off_shoulder", "sleeves": "short"}}


def checkout(where: Path, old: bool):
    if old:
        tar = subprocess.run(["git", "archive", OLD, "app", "shared/config", "shared/models/rig"], cwd=ROOT, capture_output=True, check=True).stdout
        where.mkdir(parents=True)
        subprocess.run(["tar", "-x", "-C", str(where)], input=tar, check=True)
    else:
        for part in ("app", "shared/config", "shared/models/rig"):
            shutil.copytree(ROOT / part, where / part, ignore=shutil.ignore_patterns("__pycache__"))
    path = where / "app/blender/scripts/garment_template_build.py"
    head, tail = path.read_text(encoding="utf-8").rsplit('\nif __name__ == "__main__":', 1)
    path.write_text(head + DUMP + tail, encoding="utf-8")
    return where


def cut(repo: Path, body: Path, out: Path, raw: dict):
    out.mkdir(parents=True)
    p = subprocess.run([sys.executable, "-c", CUT, str(repo), str(body), str(out), json.dumps(raw)], cwd=repo,
                       env={**os.environ, "PYTHONPATH": str(repo), "ARMHOLE_DUMP": str(out / "cut.npz"),
                            "INSTANCE_DIR": str(out / "instance")}, capture_output=True, text=True)
    if p.returncode:
        raise RuntimeError(p.stderr[-600:])
    z = np.load(out / "cut.npz")
    return {"V": z["V"], "F": [[int(i) for i in f if i >= 0] for f in z["F"]], "loop": z["loop"],
            "islands": (out / "islands.json").read_bytes()}


def folds(c, near=None):
    """Centimetres of edges between two faces that fold more than 90 degrees, whatever way the faces are wound."""
    v, by = c["V"], {}
    for f in c["F"]:
        for t in ([f[0], f[1], f[2]], [f[0], f[2], f[3]]) if len(f) == 4 else (f,):
            nrm = np.cross(v[t[1]] - v[t[0]], v[t[2]] - v[t[0]])
            size = float(np.linalg.norm(nrm))
            for i, j in zip(t, t[1:] + t[:1]):
                by.setdefault((min(i, j), max(i, j)), []).append((nrm / size if size > 1e-9 else None, i < j))
    total = 0.0
    for (i, j), two in by.items():
        if len(two) != 2 or two[0][0] is None or two[1][0] is None:
            continue
        cos = float(two[0][0] @ two[1][0]) * (-1.0 if two[0][1] == two[1][1] else 1.0)
        if cos < 0 and (near is None or np.linalg.norm(v[near] - (v[i] + v[j]) / 2, axis=1).min() < 0.03):
            total += float(np.linalg.norm(v[i] - v[j])) * 100
    return total


def border(c):
    count = {}
    for f in c["F"]:
        for i, j in zip(f, f[1:] + f[:1]):
            count[(min(i, j), max(i, j))] = count.get((min(i, j), max(i, j)), 0) + 1
    return sorted({i for e, n in count.items() if n == 1 for i in e})


def on_body(body: Path):
    tmp = Path(tempfile.mkdtemp(prefix="smoke-armhole-"))
    try:
        new, old = checkout(tmp / "new", False), checkout(tmp / "old", True)
        cuts = {name: tuple(cut(repo, body, tmp / f"{name}_{tag}", raw) for tag, repo in (("old", old), ("new", new)))
                for name, raw in {**SLEEVED, **SAME, **OFF}.items()}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    for name in SLEEVED:
        a, b = cuts[name]
        fa, fb = folds(a, a["loop"]), folds(b, b["loop"])
        check(f"[8] {name}: no fold over 90 degrees at the armhole", fb == 0, f"{fb:.1f} cm")
        check(f"[8] {name}: {OLD} fails it", fa > 0, f"{fa:.1f} cm")
        off = np.linalg.norm(a["V"][border(a)] - b["V"][border(a)], axis=1).max() * 1000
        check(f"[9] {name}: the open borders stay", off == 0, f"{off:.3f} mm")
    for name in SAME:
        a, b = cuts[name]
        check(f"[10] {name}: the same vertices and islands", np.array_equal(a["V"], b["V"]) and a["islands"] == b["islands"])
    for name in OFF:
        a, b = cuts[name]
        fa, fb, ta, tb = folds(a, a["loop"]), folds(b, b["loop"]), folds(a), folds(b)
        check(f"[11] {name}: less fold at the armhole", fb < fa, f"{fa:.1f} -> {fb:.1f} cm")
        check(f"[11] {name}: less fold in the whole piece", tb < ta, f"{ta:.1f} -> {tb:.1f} cm")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--body")
    a = ap.parse_args()
    pure()
    with tempfile.TemporaryDirectory(prefix="smoke-armhole-store-") as store:
        from app.core import paths
        paths.init(store)
        versions()
    if a.body:
        on_body(Path(a.body).resolve())
    else:
        print("SKIP [8]-[11]: no --body")
    print(f"\n{len(FAILS)} FAILED: {FAILS}" if FAILS else "\nALL OK")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
