"""Smoke: the garment transfer's source bundle (``app/core/garment_transfer_bundle.py``), without Blender and without a
template body: the GLB readers are replaced by fixed arrays (``glb_mesh.garment_arrays`` / ``body_arrays`` /
``skin_joint_parents`` and the bundle's ``body_vertices``), so every number below follows from those arrays.

Usage:
    ./.venv/bin/python scripts/smoke_garment_transfer_bundle.py

Fixture (glTF space, metres). Builder file (``transfer_src.npz`` layout, version 2): rows B0 (0, 1, 0.05),
B1 (0.1, 1, 0.05), B2 (0, 1.1, 0.05), B3 (0.1, 1.1, 0.05), B4 (5, 5, 5) (a row no GLB vertex lies on), faces (0,1,2),
(1,3,2), n_single 0, edges, rim (0, 1), hem (0, 1) and hem_up (2, 3) given. Drape GLB: 5 vertices P = B0 + (4e-5, 0, 0), B1, B2, B3, B1 (a UV seam copy
of B1), faces (0,1,2), (4,3,2). Body: template vertices T0 (0, 1, 0), T1 (0.1, 1, 0), T2 NaN (the body lacks it),
T3 (0, 1.1, 0), with ``tpl_to_glb`` (0, 1, -1, 2); its skin: GLB vertices 0..2 with joints (0,1,0,0) / (1,0,0,0) /
(2,0,0,0) and weights (.75,.25,0,0) / (1,0,0,0) / (1,0,0,0), joints Hips, Spine, Chest (parents "", Hips, Spine).

[1] build with the builder file: each GLB vertex's nearest builder row, inv = (0, 1, 2, 3, 1); max distance 4e-5 m
    -> glb_match_mm 0.04 (1e-4 mm: the GLB holds float32) (<= MATCH_MAX_M 0.1 mm); B4 is matched by nothing: unmatched_rows 1, kept at (5, 5, 5); rows
    0..3 take the GLB positions (row 0 = P0, moved 4e-5 m); n_single 0, source "blender", source_note "". space_median:
    the garment rows' nearest template vertices lie 0.05 m below rows 0..3 (z 0.05 vs 0) and B4 far off; the median
    of (0.05, 0.05, 0.05, 0.05, 8.06) is 0.05 m -> 50 mm (limit 100 mm).
    Skin per template vertex: T0 = GLB 0, T1 = GLB 1, T2 an all-zero row, T3 = GLB 2; names (Hips, Spine, Chest),
    parents ("", Hips, Spine).
[2] A builder file of version 1 -> set aside (K4): the bundle is read back from the GLB, source "glb", n_single -1, the
    note names the version. Welding the GLB: P4 == P1 -> 4 rows (in the weld's own order), garment_V[inv] == P, inv[4] == inv[1],
    the 2 faces on rows, 5 edges, no rim.
[3] A builder file 1 mm off every GLB vertex -> "does not match" (1 mm > 0.1 mm), read back from the GLB likewise.
[4] The same body moved 1 m away (median 1 m > 100 mm) -> ValueError "not one space".
[5] No template ids in the sidecar -> None; a body without template vertices (body_vertices None) -> None.
[6] write / load: stored as float32 / int32 (the npz's own dtypes), read back as float64 / int64 equal to the
    float32-rounded values; strings as they are; the file mode is 0o666 & ~umask; a bundle of version 1 is refused
    by load (ValueError).
[7] write_for_drape: kinds "shoes" and "top" (no source, ``SOURCE_KINDS``) -> None, and an older bundle under the target name is
    gone; kind "skirt" -> written,
    rows 5 (B4 included), source "blender", glb_sha256 / body_glb_sha256 = the SHA-256 of the two files; bundle_skin of the loaded
    bundle = body_skin of the body (weights to float32 rounding).
[8] row_positions of [1]'s bundle at the GLB positions + (0, 0, 1): hem = rows 0, 1 = P0, P1 moved, hem_up = rows 2, 3 = P2,
    P3 moved. A bundle read back from the GLB ([2]) marks no hem.
"""
import hashlib
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

from app.core import garment_transfer_bundle as gb  # noqa: E402
from app.core import glb_mesh  # noqa: E402

FAILS = []


def check(label, ok, got=None):
    print(("PASS " if ok else "FAIL ") + label + ("" if ok else f"  got: {got!r}"))
    if not ok:
        FAILS.append(label)


B = np.array([[0, 1, 0.05], [0.1, 1, 0.05], [0, 1.1, 0.05], [0.1, 1.1, 0.05], [5, 5, 5]], float)
P = B[[0, 1, 2, 3, 1]].copy()
P[0, 0] += 4e-5
P32 = P.astype(np.float32).astype(np.float64)       # what the GLB holds
GF = np.array([[0, 1, 2], [4, 3, 2]], np.int64)
SRC = {"version": np.array(2), "garment_V": B, "faces": np.array([[0, 1, 2], [1, 3, 2]], np.int64),
       "n_single": np.array(0), "edges": np.array([[0, 1], [1, 2], [0, 2], [1, 3], [2, 3]], np.int64),
       "rim": np.array([0, 1], np.int64), "hem": np.array([0, 1], np.int64), "hem_up": np.array([2, 3], np.int64)}
VT = np.array([[0, 1, 0], [0.1, 1, 0], [np.nan] * 3, [0, 1.1, 0]], float)
T2G = np.array([0, 1, -1, 2], np.int64)
STATE = {"VT": VT}
META = {"template_id": "tpl", "topology_id": "topo", "template_version": "1"}
GARMENT = glb_mesh.GarmentMesh(positions=P.astype(np.float32), normals=None, uvs=np.zeros((5, 2)), indices=GF,
                               joints=np.zeros((5, 4), np.int64), weights=np.tile([1.0, 0, 0, 0], (5, 1)),
                               joint_names=["Hips"])
BODY = glb_mesh.BodyMesh(positions=np.zeros((3, 3)), faces=np.zeros((0, 3), np.int64), uvs=np.zeros((3, 2)),
                         joints=np.array([[0, 1, 0, 0], [1, 0, 0, 0], [2, 0, 0, 0]], np.int64),
                         weights=np.array([[0.75, 0.25, 0, 0], [1, 0, 0, 0], [1, 0, 0, 0]], float),
                         joint_names=["Hips", "Spine", "Chest"])
glb_mesh.garment_arrays = lambda raw, **_k: GARMENT
glb_mesh.body_arrays = lambda raw: BODY
glb_mesh.skin_joint_parents = lambda raw: {"Spine": "Hips", "Chest": "Spine"}
gb.body_vertices = lambda raw, tid: None if STATE["VT"] is None else (STATE["VT"], T2G)

TMP = Path(tempfile.mkdtemp(prefix="smoke-transfer-bundle-"))
try:
    b1 = gb.build(b"drape", b"body", META, SRC)
    check(f"[1] builder: inv {b1['inv'].tolist()}, match {float(b1['glb_match_mm']):.4f} mm, unmatched "
          f"{int(b1['unmatched_rows'])}, source {str(b1['source'])}, space {float(b1['space_median_mm']):.3f} mm",
          b1["inv"].tolist() == [0, 1, 2, 3, 1] and abs(float(b1["glb_match_mm"]) - 0.04) <= 1e-4
          and int(b1["unmatched_rows"]) == 1 and np.array_equal(b1["garment_V"][4], B[4])
          and np.array_equal(b1["garment_V"][:4], P32[:4]) and int(b1["n_single"]) == 0
          and str(b1["source"]) == "blender" and str(b1["source_note"]) == ""
          and abs(float(b1["space_median_mm"]) - 50.0) <= 1e-3, b1)
    want_w = np.array([[0.75, 0.25, 0, 0], [1, 0, 0, 0], [0, 0, 0, 0], [1, 0, 0, 0]])
    want_j = np.array([[0, 1, 0, 0], [1, 0, 0, 0], [0, 0, 0, 0], [2, 0, 0, 0]])
    check(f"[1] body skin per template vertex: names {b1['body_joint_names'].tolist()}, parents "
          f"{b1['body_joint_parents'].tolist()}",
          np.array_equal(b1["body_skin_weights"], want_w) and np.array_equal(b1["body_skin_joints"], want_j)
          and b1["body_joint_names"].tolist() == ["Hips", "Spine", "Chest"]
          and b1["body_joint_parents"].tolist() == ["", "Hips", "Spine"], (b1["body_skin_joints"], b1["body_skin_weights"]))

    b2 = gb.build(b"drape", b"body", META, {**SRC, "version": np.array(1)})
    check(f"[2] builder version 1 set aside: source {str(b2['source'])}, note {str(b2['source_note'])!r}, rows "
          f"{len(b2['garment_V'])}, inv {b2['inv'].tolist()}, edges {len(b2['edges'])}",
          str(b2["source"]) == "glb" and "version" in str(b2["source_note"]) and len(b2["garment_V"]) == 4
          and np.array_equal(b2["garment_V"][b2["inv"]], P32) and b2["inv"][4] == b2["inv"][1]
          and len(set(b2["inv"].tolist())) == 4 and len(b2["edges"]) == 5 and int(b2["n_single"]) == -1
          and len(b2["rim"]) == 0, b2)
    up8 = P32 + [0, 0, 1.0]
    check("[8] hem / hem_up rows at the moved positions; none in a bundle read from the GLB",
          np.array_equal(gb.row_positions(b1, up8, "hem"), up8[[0, 1]])
          and np.array_equal(gb.row_positions(b1, up8, "hem_up"), up8[[2, 3]]) and len(b2["hem"]) == 0
          and len(b2["hem_up"]) == 0)
    b3 = gb.build(b"drape", b"body", META, {**SRC, "garment_V": B + [0, 0, 0.001]})
    check(f"[3] builder 1 mm off: read back from the GLB ({str(b3['source_note'])[:60]!r})",
          str(b3["source"]) == "glb" and "does not match" in str(b3["source_note"]), b3["source_note"])

    STATE["VT"] = VT + [0, 0, 1.0]
    try:
        gb.build(b"drape", b"body", META, SRC)
        check("[4] body 1 m off -> ValueError", False, "no error")
    except ValueError as exc:
        check(f"[4] body 1 m off -> ValueError ({str(exc)[:50]}...)", "not one space" in str(exc), str(exc))
    STATE["VT"] = None
    none_vt = gb.build(b"drape", b"body", META, SRC)
    STATE["VT"] = VT
    check("[5] no template ids -> None; no template vertices -> None",
          gb.build(b"drape", b"body", {}, SRC) is None and none_vt is None)

    path = TMP / "x.transfer.npz"
    gb.write(path, b1)
    with np.load(str(path), allow_pickle=False) as z:
        raw = {k: z[k] for k in z.files}
    back = gb.load(path)
    um = gb._umask()
    check(f"[6] stored float32 / int32, loaded float64 / int64, mode {oct(path.stat().st_mode & 0o777)} == "
          f"{oct(0o666 & ~um)}",
          raw["garment_V"].dtype == np.float32 and raw["inv"].dtype == np.int32
          and raw["body_skin_joints"].dtype == np.int32 and back["garment_V"].dtype == np.float64
          and back["inv"].dtype == np.int64
          and np.array_equal(back["garment_V"], b1["garment_V"].astype(np.float32).astype(np.float64))
          and str(back["source"]) == "blender" and back["body_joint_names"].tolist() == ["Hips", "Spine", "Chest"]
          and (path.stat().st_mode & 0o777) == (0o666 & ~um), {k: v.dtype for k, v in raw.items()})
    gb.write(TMP / "v1.npz", {**b1, "bundle_version": np.array(1)})
    try:
        gb.load(TMP / "v1.npz")
        check("[6] version 1 -> ValueError", False, "no error")
    except ValueError:
        check("[6] version 1 -> ValueError", True)

    drape, body, srcf = TMP / "d.glb", TMP / "b.glb", TMP / "transfer_src.npz"
    drape.write_bytes(b"drape bytes")
    body.write_bytes(b"body bytes")
    np.savez(str(srcf), **SRC)
    target = TMP / "item_x.transfer.npz"
    gb.write(target, b1)
    r_skip = gb.write_for_drape(target, drape_glb=drape, body_glb=body, base_meta=META, src_npz=srcf, kind="shoes")
    check("[7] kind shoes -> None, the old bundle removed", r_skip is None and not target.exists(), r_skip)
    check("[7] kind top -> None", gb.write_for_drape(target, drape_glb=drape, body_glb=body, base_meta=META, src_npz=srcf,
                                                     kind="top") is None and not target.exists())
    r_skirt = gb.write_for_drape(target, drape_glb=drape, body_glb=body, base_meta=META, src_npz=srcf, kind="skirt")
    lt = gb.load(target)
    sk, sb = gb.bundle_skin(lt), gb.body_skin(b"body", T2G)
    check(f"[7] kind skirt -> {r_skirt}; sha256 of both files; bundle_skin == body_skin",
          r_skirt == {"file": target.name, "rows": 5, "source": "blender"}
          and str(lt["glb_sha256"]) == hashlib.sha256(b"drape bytes").hexdigest()
          and str(lt["body_glb_sha256"]) == hashlib.sha256(b"body bytes").hexdigest()
          and np.array_equal(sk["joints"], sb["joints"]) and np.abs(sk["weights"] - sb["weights"]).max() <= 1e-7
          and sk["names"] == sb["names"] and sk["parents"] == sb["parents"], (r_skirt, sk, sb))
finally:
    shutil.rmtree(TMP, ignore_errors=True)

print(f"\n{'ALL PASS' if not FAILS else f'{len(FAILS)} FAILED'}")
sys.exit(1 if FAILS else 0)
