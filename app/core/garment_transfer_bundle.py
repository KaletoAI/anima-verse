"""The source bundle of the garment transfer (plan ``docs/superpowers/plans/2026-12-20-garment-transfer.md``, stage 1).

Every ACCEPTED template drape on a body that carries the template's vertices (a template-fitted base body: its
sidecar names ``template_id`` / ``topology_id`` and ``template_fit.regions.template_vertices`` reads them back) leaves
``{item}_{tsig}.transfer.npz`` beside its GLB (``garment_template.transfer_path``): what a later transfer of the piece to
another body of the same topology needs from the source, and nothing it would have to recompute in Blender.

Contents (``np.savez``, plain numpy arrays; ``BUNDLE_VERSION``):

* ``garment_V`` (n, 3): the garment's rest positions, WELDED (one row per vertex of the builder's mesh; a UV seam's
  copies are one row), read from the delivered drape GLB itself — glTF space (y up, metres, bind pose: the raw
  accessor values, the space of ``glb_mesh.body_arrays`` and so of ``V_tpl``). No pose shape is applied (the rest pose,
  every shape key 0, as exported).
* ``garment_F`` (m, 3): its triangles on the welded rows; ``inv`` (n_glb,): the welded row of every GLB vertex, so
  ``garment_V[inv]`` are the GLB's positions in its own order.
* ``n_single``: the builder's Solidify (rows i and i + n_single are one wall, ``2 * n_single == n``), -1 when not known
  (a bundle read back from a GLB alone: the transfer then finds the walls geometrically).
* ``edges`` (e, 2): the builder's edges on the welded rows; ``rim``: the rows of the single layer's open borders (the poke
  measure leaves skin near them out), ``hem`` / ``hem_up``: the rows of a skirt's hem and each one's upward neighbour (the
  posed hem numbers), all empty when not known. No rest lengths: the builder's only "rest" is the finished
  drape itself (its pose measure compares against the rest-pose drape), and the transfer predicts its edge lengths from
  the body's own deformation (``garment_transfer`` step 5), never from a stored length.
* ``body_V`` (N_tpl, 3): the source body's positions in template order (``template_vertices`` of the GLB the drape ran
  on, after ``bust_shaping.prepare``), NaN for a vertex the body lacks; ``tpl_to_glb`` (N_tpl,): its body-GLB index, -1
  for those.
* ``body_skin_joints`` (N_tpl, 4) / ``body_skin_weights`` (N_tpl, 4): the source body's skin at each template vertex
  (through ``tpl_to_glb``; an all-zero row for a vertex the body lacks), indices into ``body_joint_names`` (the body
  skin's joint names in skin order) whose parents are ``body_joint_parents`` ("" for a root) — what
  ``garment_transfer.transfer_weights`` needs to carry the garment's weights to another body (``body_skin`` reads the
  same from the target).
* ``template_id``, ``topology_id``, ``template_version`` (the base model's sidecar), ``source`` ("blender": the builder's own
  topology file, "glb": read back from the drape GLB alone), ``glb_match_mm`` (largest distance between a GLB vertex
  and its builder vertex, ``MATCH_MAX_M``) and ``unmatched_rows`` (builder rows no GLB vertex lies on, kept at the
  builder's position), ``space_median_mm`` (median distance garment row -> nearest body vertex, ``SPACE_MEDIAN_MAX_M``),
  ``source_note`` (why a builder file was not used, "" when it was or there was none).
* ``glb_sha256`` / ``body_glb_sha256``: the drape GLB and the body GLB the bundle was made from — the body the drape
  ran on, so for a chest-shaping piece the shaped copy (``bust_shaping.prepare``, not stored), not the base model file (a reader that finds another
  GLB under the drape's name knows the bundle is not its own).

Stored compressed (``np.savez_compressed``), floats as float32 and indices as int32 (the GLB's own precision; ``load`` hands
them back as float64 / int64). Only for the kinds a transfer takes as its source (``SOURCE_KINDS``, plan stage 2); a drape
of any other kind writes none.

The builder (``garment_template_build.py``) writes the part only it knows (welding, Solidify columns, edges, rim) as
``transfer_src.npz`` into its out folder, in Blender's world axes turned to glTF (``to_gltf``); this module matches it to
the delivered GLB (nearest vertex, at most ``MATCH_MAX_M`` apart; a builder file that does not match is set aside and the
bundle is read back from the GLB alone, ``source_note``) and adds the body. A bundle is extra output only: a
drape never fails because of it (``garment_template._build_drape`` calls ``write_for_drape`` in a guarded block).
"""
from __future__ import annotations

import hashlib
import os
import tempfile
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Tuple

import numpy as np

from app.core.log import get_logger

logger = get_logger(__name__)

#: Layout of ``{item}_{tsig}.transfer.npz``; a bundle with another version is not used (the next real drape writes one).
BUNDLE_VERSION = 2
#: Layout of the builder's ``transfer_src.npz`` (``garment_template_build.TRANSFER_SRC_VERSION``).
SRC_VERSION = 2
#: A delivered GLB vertex belongs to the builder vertex nearest to it; farther apart than this the two files do not
#: belong together. The export writes float32 (about 1.2e-7 m of rounding at 2 m), so 0.1 mm is three orders above
#: rounding and an order below the Solidify wall (1.5 mm), the closest two different rows normally lie.
MATCH_MAX_M = 1e-4
#: The garment and ``body_V`` must share one space (``build`` checks it): the median distance of a garment row to the
#: nearest body vertex is a few centimetres on a worn piece (measured 2026-12-22: Kai trousers 15 mm, top 10 mm), while
#: the same garment in Blender's z-up axes or in centimetres lies hundreds of millimetres off. 100 mm sits between.
SPACE_MEDIAN_MAX_M = 0.10
#: The kinds a transfer takes as its source; a drape of another kind writes no bundle (``write_for_drape``), and an index
#: entry or bundle of another kind is never used (``garment_transfer_build.source_record``). The skirt alone, by what was
#: measured and rendered on 2026-12-22 / 23 (four bodies, the pairs whose source shows no skin itself):
#: - skirt: 5 of 6 pairs pass at 0.30 m, 9 of 12 at 0.35, 6 of 9 at 0.40, 2 of 3 at 0.50, 5 of 9 at 0.65 (midi), all clean
#:   in the renders; none of a floor-length one (0.95 m) — the checks refuse it, so no length is asked for here.
#: - top: passes every check on 3 of 12 body pairs, but the render of one that passed shows a hole at the armhole. It
#:   comes from the source drape, and no check of ``judge_transfer`` sees a fault the source already has.
#: - dress: 0.6 m long 3 of 9 with sleeves and 2 of 9 without, 0.95 m 0 of 3; the rest lies in folds on the chest or belly
#:   (``squash`` 0.19-0.30) or is stretched (1.5-1.8). One that passed shows a hole at the front hem in the stride.
#: - trousers: 0 of 9, wavy legs (``bend_gain`` 0.034-0.10): the anchor's 48 nearest vertices are a few cm of skin, so the
#:   leg's own relief (knee, calf) is printed into cloth that hangs free of it. A wider kernel smoothed along the leg brings
#:   one pair to 0.009, and still 1 of 9 passes (stretch 1.34-1.84, skin when seated).
SOURCE_KINDS = ("skirt",)


def template_ids(meta: Optional[Mapping[str, Any]]) -> Tuple[str, str, str]:
    """``(template_id, topology_id, template_version)`` of a base model's sidecar; "" for each one it does not name (the
    rig metrics carry them too, ``regions.with_template_outlines``)."""
    meta = meta or {}
    rig = meta.get("rig_metrics") or {}
    return (str(meta.get("template_id") or rig.get("template_id") or ""),
            str(meta.get("topology_id") or rig.get("topology_id") or ""),
            str(meta.get("template_version") or rig.get("template_version") or ""))


def template_faces(template_id: str) -> Optional[np.ndarray]:
    """The template's triangles (int64), None without the template."""
    from app.core import body_templates as bt
    tpl = bt.get_template(template_id)
    if tpl is None:
        return None
    return np.asarray(bt.load_arrays(tpl)["F"], np.int64)


def body_vertices(body_glb: bytes, template_id: str) -> Optional[Tuple[np.ndarray, np.ndarray]]:
    """``(V_tpl, tpl_to_glb)`` of a body GLB (``template_fit.regions.template_vertices``), None when it carries no template
    vertices (a dressed body shape, a body not fitted to the template)."""
    if not template_id:
        return None
    from app.core.template_fit import regions
    return regions.template_vertices(body_glb, template_id)


def _edges_of(F: np.ndarray) -> np.ndarray:
    E = np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]])
    return np.unique(np.sort(E, axis=1), axis=0)


def _from_builder(P: np.ndarray, src: Mapping[str, Any]) -> Dict[str, Any]:
    """The welded garment of the builder's file, its rows moved onto the delivered GLB's positions ``P``."""
    from app.core import fit_kernels
    if int(np.asarray(src["version"])) != SRC_VERSION:
        raise ValueError(f"transfer_src version {int(np.asarray(src['version']))} != {SRC_VERSION}")
    B = np.asarray(src["garment_V"], np.float64)
    d, inv = fit_kernels.kdtree(np.ascontiguousarray(B)).query(np.ascontiguousarray(P), k=1)
    d = np.ravel(np.asarray(d, np.float64))
    inv = np.ravel(np.asarray(inv, np.int64))
    if len(d) and float(d.max()) > MATCH_MAX_M:
        raise ValueError(f"the drape GLB does not match the builder's mesh ({float(d.max()) * 1000:.3f} mm apart)")
    G = B.copy()
    # each row takes the GLB position of its first GLB vertex (its copies at a UV seam lie on the same point)
    first = np.full(len(B), -1, np.int64)
    order = np.argsort(inv, kind="stable")
    head = np.ones(len(order), bool)
    head[1:] = inv[order][1:] != inv[order][:-1]
    first[inv[order][head]] = order[head]
    hit = first >= 0
    G[hit] = P[first[hit]]
    return {"garment_V": G, "garment_F": np.asarray(src["faces"], np.int64), "inv": inv,
            "n_single": np.array(int(np.asarray(src["n_single"])), np.int64),
            "edges": np.asarray(src["edges"], np.int64), "rim": np.asarray(src["rim"], np.int64),
            "hem": np.asarray(src["hem"], np.int64), "hem_up": np.asarray(src["hem_up"], np.int64),
            "source": np.array("blender"),
            "glb_match_mm": np.array(float(d.max(initial=0.0)) * 1000.0),
            "unmatched_rows": np.array(int((~hit).sum()), np.int64)}


def _from_glb(P: np.ndarray, faces: np.ndarray) -> Dict[str, Any]:
    """The welded garment read back from the GLB alone (no builder file): welded on the transfer's grid, the walls
    left to the transfer's geometric search, no rim."""
    from app.core import garment_transfer as gtr
    G, F, inv = gtr._weld(P, np.asarray(faces, np.int64))
    E = _edges_of(F)
    return {"garment_V": G, "garment_F": F, "inv": inv, "n_single": np.array(-1, np.int64), "edges": E,
            "rim": np.zeros(0, np.int64), "hem": np.zeros(0, np.int64), "hem_up": np.zeros(0, np.int64),
            "source": np.array("glb"), "glb_match_mm": np.array(0.0), "unmatched_rows": np.array(0, np.int64)}


def body_skin(body_glb: bytes, tpl_to_glb: np.ndarray) -> Dict[str, Any]:
    """A body GLB's skin in template order (``tpl_to_glb``: the body-GLB index of each template vertex, -1 = none):
    ``joints`` (N_tpl, 4) int64 and ``weights`` (N_tpl, 4) float64, an all-zero row where the index is -1; ``names`` the
    skin's joint names in skin order and ``parents`` each one's parent name ("" for a root) — the form
    ``garment_transfer.transfer_weights`` takes for the source (from the bundle, ``bundle_skin``) and the target."""
    from app.core import glb_mesh
    k = glb_mesh.body_arrays(body_glb)
    t = np.asarray(tpl_to_glb, np.int64)
    ok = t >= 0
    J = np.zeros((len(t), 4), np.int64)
    Wt = np.zeros((len(t), 4), np.float64)
    J[ok] = np.asarray(k.joints, np.int64)[t[ok], :4]
    Wt[ok] = np.asarray(k.weights, np.float64)[t[ok], :4]
    names = [str(n) for n in k.joint_names]
    par = glb_mesh.skin_joint_parents(body_glb)
    return {"joints": J, "weights": Wt, "names": names, "parents": [str(par.get(n, "") or "") for n in names]}


def bundle_skin(bundle: Mapping[str, Any]) -> Dict[str, Any]:
    """The source body's skin stored in a bundle, in ``body_skin``'s form."""
    return {"joints": np.asarray(bundle["body_skin_joints"], np.int64),
            "weights": np.asarray(bundle["body_skin_weights"], np.float64),
            "names": [str(n) for n in np.asarray(bundle["body_joint_names"]).tolist()],
            "parents": [str(n) for n in np.asarray(bundle["body_joint_parents"]).tolist()]}


def build(drape_glb: bytes, body_glb: bytes, base_meta: Optional[Mapping[str, Any]],
          src: Optional[Mapping[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """The bundle of one drape (module docstring), or None when the body carries no template vertices (no
    ``template_id`` / ``topology_id`` in ``base_meta``, or ``template_vertices`` finds none). ``src``: the builder's
    ``transfer_src.npz`` (None: read back from the GLB alone; a builder file of another version or one that does not
    match the GLB is set aside the same way, logged and named in ``source_note``). ValueError when the garment and the
    body do not share one space."""
    from app.core import glb_mesh
    template_id, topology_id, template_version = template_ids(base_meta)
    if not template_id or not topology_id:
        return None
    tv = body_vertices(body_glb, template_id)
    if tv is None:
        return None
    V_tpl, tpl_to_glb = tv
    g = glb_mesh.garment_arrays(drape_glb)
    P = np.asarray(g.positions, np.float64)
    note = ""
    out = None
    if src is not None:
        try:
            out = _from_builder(P, src)
        except ValueError as exc:
            note = str(exc)
            logger.warning("Transfer bundle: builder file set aside (%s) — read back from the GLB", note)
    if out is None:
        out = _from_glb(P, g.indices)
    out["source_note"] = np.array(note)
    from app.core import fit_kernels
    ok = np.isfinite(V_tpl).all(1)
    d, _i = fit_kernels.kdtree(np.ascontiguousarray(V_tpl[ok], np.float64)).query(
        np.ascontiguousarray(out["garment_V"], np.float64), k=1)
    med = float(np.median(np.ravel(np.asarray(d, np.float64)))) if len(out["garment_V"]) else 0.0
    if med > SPACE_MEDIAN_MAX_M:
        raise ValueError(f"the garment does not lie on the body's template vertices (median {med * 1000:.0f} mm off, "
                         f"limit {SPACE_MEDIAN_MAX_M * 1000:.0f} mm): not one space")
    out["space_median_mm"] = np.array(med * 1000.0)
    skin = body_skin(body_glb, tpl_to_glb)
    out.update({"body_skin_joints": skin["joints"], "body_skin_weights": skin["weights"],
                "body_joint_names": np.array(skin["names"], dtype=str),
                "body_joint_parents": np.array(skin["parents"], dtype=str)})
    out.update({"bundle_version": np.array(BUNDLE_VERSION, np.int64), "body_V": np.asarray(V_tpl, np.float64),
                "tpl_to_glb": np.asarray(tpl_to_glb, np.int64), "template_id": np.array(template_id),
                "topology_id": np.array(topology_id), "template_version": np.array(template_version)})
    return out


def _umask() -> int:
    """This process's umask, read without changing it (``os.umask`` would set it for every thread meanwhile)."""
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("Umask:"):
                return int(line.split()[1], 8)
    except (OSError, ValueError, IndexError):
        pass
    return 0o022


def _stored(v: Any) -> np.ndarray:
    """One array as stored: float32 / int32 (the GLB's own precision), every other dtype as it is."""
    a = np.asarray(v)
    if a.dtype.kind == "f":
        return a.astype(np.float32)
    if a.dtype.kind in "iu" and a.dtype.itemsize > 4:
        return a.astype(np.int32)
    return a


def write(path: Path, bundle: Mapping[str, Any]) -> None:
    """``bundle`` as ``path``, compressed (module docstring; written beside it, then renamed: a reader never sees half a
    file), with the mode an ordinary file of this process gets (``mkstemp``'s own 0600 would shut out the group)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            np.savez_compressed(fh, **{k: _stored(v) for k, v in bundle.items()})
        os.chmod(tmp, 0o666 & ~_umask())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def load(path: Path) -> Dict[str, np.ndarray]:
    """A bundle back as a dict of arrays (floats as float64, integers as int64); ValueError for another
    ``BUNDLE_VERSION``."""
    with np.load(str(path), allow_pickle=False) as z:
        out = {}
        for k in z.files:
            a = z[k]
            out[k] = (a.astype(np.float64) if a.dtype.kind == "f" else
                      a.astype(np.int64) if a.dtype.kind in "iu" else a)
    if int(out.get("bundle_version", -1)) != BUNDLE_VERSION:
        raise ValueError(f"transfer bundle version {int(out.get('bundle_version', -1))} != {BUNDLE_VERSION}")
    return out


def write_for_drape(target: Path, *, drape_glb: Path, body_glb: Path, base_meta: Optional[Mapping[str, Any]],
                    src_npz: Optional[str], kind: str) -> Optional[Dict[str, Any]]:
    """Write the bundle of an accepted drape of a ``kind`` to ``target`` (``garment_template.transfer_path``) ->
    ``{file, rows, source}``, or None when the kind is no transfer source (``SOURCE_KINDS``) or the body carries no template
    vertices. An older bundle under that name is removed FIRST, so a failure (raised: the caller logs it and the drape
    stands) never leaves the bundle of an earlier GLB behind."""
    target = Path(target)
    target.unlink(missing_ok=True)
    if str(kind) not in SOURCE_KINDS:
        return None
    src = None
    if src_npz and Path(src_npz).is_file():
        with np.load(str(src_npz), allow_pickle=False) as z:
            src = {k: z[k] for k in z.files}
    drape_raw, body_raw = Path(drape_glb).read_bytes(), Path(body_glb).read_bytes()
    bundle = build(drape_raw, body_raw, base_meta, src)
    if bundle is None:
        return None
    bundle["glb_sha256"] = np.array(hashlib.sha256(drape_raw).hexdigest())
    bundle["body_glb_sha256"] = np.array(hashlib.sha256(body_raw).hexdigest())
    write(target, bundle)
    return {"file": target.name, "rows": int(len(bundle["garment_V"])), "source": str(bundle["source"])}


#: The transfer's smoothing (measured 2026-12-22: Kai <-> Kira, skirt / top / trousers, kernel_smooth, smooth_iters 2 to
#: 12, stage-0 clearance, strain limit, face samples). Chosen by flips and waviness, not by how many transfers pass:
#: the largest flip share falls with the passes (0.060 / 0.049 / 0.042 / 0.033 / 0.031 / 0.031 % at 2 / 4 / 6 / 8 / 10 /
#: 12, the trousers'), and so does ``bend_gain`` of the source kinds (skirt Kai -> Kira 0.027 / 0.027 / 0.024 / 0.022 /
#: 0.017 / 0.015; top Kai -> Kira 0.069 / 0.059 / 0.055 / 0.051 / 0.050 / 0.050). 10 is where the top's waviness stops
#: falling while its flips are still low (0.017 % at 10, 0.020 % at 12, limit 0.1 %); the skirt gains little beyond it.
DEFAULT_MODE = "kernel_smooth"
DEFAULT_SMOOTH_ITERS = 10


def anchor(bundle: Mapping[str, Any], mode: str = DEFAULT_MODE, **kw: Any) -> Dict[str, np.ndarray]:
    """``garment_transfer.compute_anchor`` of the bundle's garment on its source body (the template's faces)."""
    from app.core import garment_transfer as gtr
    F = template_faces(str(bundle["template_id"]))
    if F is None:
        raise ValueError(f"body template {str(bundle['template_id'])!r} is not installed")
    ns = int(bundle["n_single"])
    return gtr.compute_anchor(bundle["garment_V"], bundle["garment_F"], bundle["body_V"], F, mode=mode,
                              n_single=ns if ns >= 0 else None, **kw)


def squash(bundle: Mapping[str, Any], anchor_: Mapping[str, Any], garment: Any, V_glb: np.ndarray) -> Dict[str, float]:
    """``garment_transfer.squash_by_zone`` of the bundle's garment at ``V_glb`` (the drape GLB's order): the pattern is
    the drape GLB's UVs (``garment`` = its ``glb_mesh.garment_arrays``), a triangle's zone the body zone that weighs most
    under its three anchor points on the source body. Only the inner layer of a Solidify is measured."""
    from app.core import garment_transfer as gtr
    F = template_faces(str(bundle["template_id"]))
    inv, ns = np.asarray(bundle["inv"], np.int64), int(bundle["n_single"])
    tri = np.asarray(garment.indices, np.int64).reshape(-1, 3)
    if ns >= 0:
        tri = tri[(inv[tri] < ns).all(1)]
    of = [gtr.body_zone(n) for n in np.asarray(bundle["body_joint_names"]).tolist()]
    zones = sorted(set(of))
    col = np.array([zones.index(z) for z in of], np.int64)
    J, Wt = np.asarray(bundle["body_skin_joints"], np.int64), np.asarray(bundle["body_skin_weights"], np.float64)
    B = np.zeros((len(J), len(zones)))
    for c in range(J.shape[1]):
        np.add.at(B, (np.arange(len(J)), col[J[:, c]]), Wt[:, c])
    at = F[np.asarray(anchor_["tri"], np.int64)]
    G = sum(np.asarray(anchor_[k], np.float64)[:, None] * B[at[:, i]] for i, k in enumerate(("u", "v", "w")))
    zone = np.array(zones)[G[inv[tri]].sum(1).argmax(1)]
    return gtr.squash_by_zone(V_glb, tri, garment.uvs, zone)


def graft_transferred(target_body_glb: bytes, source_drape_glb: bytes, V_glb: np.ndarray, *,
                      skin: Optional[Tuple[np.ndarray, np.ndarray, Any]] = None,
                      shapes: Optional[Tuple[Any, np.ndarray]] = None) -> bytes:
    """The target body GLB with the source drape's garment grafted on at the transferred positions ``V_glb`` (the
    drape GLB's vertex order): its skinning, UVs and material as they are, no normals (stale after the move) and the
    pose shapes ``shapes`` (names, deltas: ``pose_deltas``; None = none, the source's own never). The input of a ``measure`` run. ``skin`` = (joints, weights,
    joint names) replaces the source skinning (``garment_transfer.transfer_weights``' result, names of the target)."""
    import dataclasses
    from app.core import glb_mesh
    g = glb_mesh.garment_arrays(source_drape_glb)
    V_glb = np.asarray(V_glb, np.float64)
    if V_glb.shape != np.asarray(g.positions).shape:
        raise ValueError(f"{V_glb.shape[0]} transferred positions for a garment of {len(g.positions)} vertices")
    moved = dataclasses.replace(g, positions=V_glb.astype(np.float32), normals=None,
                                targets=[np.asarray(d, np.float32) for d in shapes[1]] if shapes else [],
                                target_names=[str(n) for n in shapes[0]] if shapes else [])
    if skin is not None:
        J, Wt, names = skin
        moved = dataclasses.replace(moved, joints=np.asarray(J, np.int64), weights=np.asarray(Wt, np.float32),
                                    joint_names=[str(n) for n in names], joint_parents={})
    return glb_mesh.graft(target_body_glb, moved, name="garment_transfer", extras={"garment_transfer": True})


def measure(target_body_glb: bytes, source_drape_glb: bytes, V_glb: np.ndarray, *, rim_positions=None,
            poses=("rest",), design_pose: str = "rest", out_dir: Path, timeout_s: int = 600,
            skin: Optional[Tuple[np.ndarray, np.ndarray, Any]] = None,
            shapes: Optional[Tuple[Any, np.ndarray]] = None, shape_groups: Any = (), hem_positions=None) -> Dict[str, Any]:
    """``measure_only`` run of the template builder (``garment_template.SCRIPT``): the transferred garment
    (``graft_transferred``) measured on the target body by ``gd.measure_pose`` — the drape's own poke measure, per pose,
    without a drape. ``rim_positions`` (k, 3; glTF axes): the single layer's open border at its transferred place (skin
    near it is left out, as in a drape). Returns the runner's result; its ``data`` carries ``draped`` / ``gate_pose`` for
    ``garment_transfer.judge_transfer`` and, with ``shapes`` (``pose_deltas``) and the drape's ``shape_groups``,
    ``pose_shapes``: the payload with the TARGET armature's driver directions, every pose measured with its shapes.
    ``hem_positions`` = (hem, upward neighbour), each (k, 3): the hem numbers of a skirt. ``skin``: see
    ``graft_transferred``."""
    from app.blender import runner
    from app.core import garment_template
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    body = out_dir / "measure_body.glb"
    body.write_bytes(graft_transferred(target_body_glb, source_drape_glb, V_glb, skin=skin, shapes=shapes))
    inputs = {"body": body}
    marks = {}
    if rim_positions is not None and len(rim_positions):
        marks["rim"] = np.asarray(rim_positions, np.float64)
    if hem_positions is not None and len(hem_positions[0]):
        marks["hem"], marks["hem_up"] = (np.asarray(p, np.float64) for p in hem_positions)
    if marks:
        marks.setdefault("rim", np.zeros((0, 3)))
        rim = out_dir / "measure_rim.npz"
        np.savez(str(rim), **marks)
        inputs["rim"] = rim
    return runner.run(garment_template.SCRIPT, inputs=inputs,
                      params={"measure_only": True, "poses": list(poses), "design_pose": design_pose,
                              "shape_groups": list(shape_groups)},
                      out_dir=out_dir / "run", timeout_s=timeout_s)


def row_positions(bundle: Mapping[str, Any], V_glb: np.ndarray, key: str) -> np.ndarray:
    """The bundle's ``key`` rows (``rim``, ``hem``, ``hem_up``) at the positions ``V_glb`` (the drape GLB's order) ->
    (k, 3)."""
    inv = np.asarray(bundle["inv"], np.int64)
    W = np.zeros((len(bundle["garment_V"]), 3))
    W[inv] = np.asarray(V_glb, np.float64)
    return W[np.asarray(bundle[key], np.int64)]


def pose_deltas(bundle: Mapping[str, Any], anchor_: Mapping[str, Any], garment: Any, dst_V_tpl: np.ndarray
                ) -> Optional[Tuple[list, np.ndarray]]:
    """The source drape's pose shapes on the target body -> (names, deltas (t, n_glb, 3)), None for a drape without any.
    ``garment`` = the drape GLB's ``glb_mesh.garment_arrays``; the carrying is ``garment_transfer.carry_deltas``."""
    from app.core import garment_transfer as gtr
    if not garment.targets:
        return None
    inv = np.asarray(bundle["inv"], np.int64)
    D = np.zeros((len(garment.targets), len(bundle["garment_V"]), 3))
    for t, d in enumerate(garment.targets):
        D[t][inv] = np.asarray(d, np.float64)
    out = gtr.carry_deltas(anchor_, dst_V_tpl, template_faces(str(bundle["template_id"])), D)
    return [str(n) for n in garment.target_names], out[:, inv]


#: ``clear_poses``: how far the cloth of a posed shape is kept off the posed body (less where it lay closer on the source,
#: never under ``garment_transfer.CLEAR_FLOOR_M``), and the rounds that spread the push over the cloth around it.
POSE_CLEAR_M = 0.002
POSE_SPREAD_ITERS = 6
#: A column that would have to travel further stays where the source's shape put it: a row that deep lies in a fold of the
#: posed body (seated: between thigh and belly), where the nearest skin is the wrong side — it was thrown 20 cm out of it.
#: The checks judge what is left.
POSE_PUSH_MAX_M = 0.03
#: A shape with less influence than this in its own pose is not corrected (its share would be blown up).
POSE_MIN_INFLUENCE = 0.5
POSE_PUSH_VERSION = 1


def _shallow(push: np.ndarray) -> np.ndarray:
    """A push without the rows that would travel further than ``POSE_PUSH_MAX_M`` (their neighbours carry them along when
    the push is evened out). They are not cut to that length instead: such a row is mostly pushed out at the wrong side,
    against its neighbours — measured on 36 pairs, neighbouring rows then stood up to 32 mm apart, this way 22."""
    return np.where((push ** 2).sum(1, keepdims=True) <= POSE_PUSH_MAX_M ** 2, push, 0.0)


def clear_poses(bundle: Mapping[str, Any], anchor_: Mapping[str, Any], V_glb: np.ndarray, *,
                skin: Tuple[np.ndarray, np.ndarray, Any], shapes: Tuple[list, np.ndarray], body_glb: bytes,
                body: Mapping[str, Any], dst_V_tpl: np.ndarray, influence: Mapping[str, Mapping[str, float]],
                own_skin: Tuple[np.ndarray, np.ndarray, Any]) -> Tuple[Tuple[list, np.ndarray], Dict[str, float]]:
    """The carried pose shapes fitted to the TARGET body in their own pose -> (shapes, {pose: farthest push in mm}).

    A shape was solved for the source garment's weights (``own_skin``), the piece now wears the transferred ones
    (``skin``): where the two bodies are weighted differently (one's crotch hangs on the hips, the other's on the thighs)
    the same shape puts the cloth elsewhere — a 7 cm spike on a seated lap. So the cloth is posed with its own weights
    and taken back through the new ones. Then it is pushed out: the carried shape follows the source's legs; on other
    legs a few of its rows come to lie under the skin. Per pose that has a shape of its own name (a leg pose; a sided arm
    shape is left as it is) the cloth is posed (``garment_pose``, the
    transferred ``skin`` and every shape at its ``influence`` there — the source drape's measured one), pushed out as the
    rest shape is (``garment_transfer._push_out``), the push evened out over the neighbours, made again and evened
    once more, and taken back through the skinning into the shape. The rest shape is not touched. ``body`` = the target's ``body_skin``."""
    from app.core import garment_pose as gp
    from app.core import garment_transfer as gtr
    from app.core.rig_contract import norm_bone_name
    names, D = [str(n) for n in shapes[0]], np.asarray(shapes[1], np.float64)
    inv = np.asarray(bundle["inv"], np.int64)
    n = len(bundle["garment_V"])
    row = np.zeros(n, np.int64)
    row[inv] = np.arange(len(inv))                        # a GLB vertex of every welded row
    X = np.asarray(V_glb, np.float64)[row]
    Dw = D[:, row].copy()
    inner = np.asarray(anchor_["wall_inner"], np.int64)
    head = np.where(inner >= 0, inner, np.arange(n))      # the outer wall moves and is skinned with its inner row
    F = np.asarray(anchor_["garment_F"], np.int64)
    target = np.minimum(POSE_CLEAR_M, np.maximum(np.asarray(anchor_["h"], np.float64), gtr.CLEAR_FLOOR_M))
    s_idx, s_w = gtr._face_samples(F, head == np.arange(n))
    samples = (s_idx, s_w, np.full(len(s_idx), POSE_CLEAR_M))
    E = _edges_of(F)
    degree = np.maximum(np.bincount(E.ravel(), minlength=n), 1)[:, None]

    def evened(push):
        mean = np.zeros_like(push)
        np.add.at(mean, E[:, 0], push[E[:, 1]])
        np.add.at(mean, E[:, 1], push[E[:, 0]])
        return 0.5 * push + 0.5 * mean / degree

    at = {norm_bone_name(b): i for i, b in enumerate(body["names"])}
    joint = np.array([at.get(norm_bone_name(str(b)), -1) for b in skin[2]], np.int64)
    J, Wt = joint[np.asarray(skin[0], np.int64)[row][head]], np.asarray(skin[1], np.float64)[row][head]
    if (J[Wt > 0] < 0).any():
        raise ValueError("the garment is skinned to a joint the target body lacks")
    own_joint = np.array([at.get(norm_bone_name(str(b)), -1) for b in own_skin[2]], np.int64)
    J0, W0 = own_joint[np.asarray(own_skin[0], np.int64)[row][head]], np.asarray(own_skin[1], np.float64)[row][head]
    if (J0[W0 > 0] < 0).any():
        J0, W0 = J, Wt                                    # a joint this body lacks: only the new weights can be posed
    V_b = np.asarray(dst_V_tpl, np.float64)
    out: Dict[str, float] = {}
    for pose, shares in influence.items():
        own = float(shares.get(pose) or 0.0)
        if pose not in names or pose not in gp.POSES or own < POSE_MIN_INFLUENCE:
            continue
        M = gp.body_matrices(body_glb, body, pose)
        posed = gtr._Body(gp.apply(gp.blended(M, body["joints"], body["weights"]), V_b),
                          template_faces(str(bundle["template_id"])))
        Mg = gp.blended(M, np.maximum(J, 0), Wt)
        shaped = X + sum(float(w) * Dw[names.index(t)] for t, w in shares.items() if t in names)
        carried, P = gp.apply(Mg, shaped), gp.apply(gp.blended(M, np.maximum(J0, 0), W0), shaped)
        push = _shallow(gtr._push_out(P, posed, inner, target, gtr.PUSH_PASSES, samples)[0] - P)
        for _ in range(POSE_SPREAD_ITERS):
            push = evened(push)
        push = evened(_shallow(gtr._push_out(P + push[head], posed, inner, target, gtr.PUSH_PASSES, samples)[0] - P))
        out[pose] = round(float(np.sqrt((push ** 2).sum(1)).max(initial=0.0)) * 1000.0, 1)
        Dw[names.index(pose)] += np.einsum("nij,nj->ni", np.linalg.inv(Mg[:, :3, :3]), P + push - carried) / own
    return (names, Dw[:, inv]), out


def transfer(bundle: Mapping[str, Any], anchor_: Mapping[str, Any], dst_V_tpl: np.ndarray, dst_topology_id: str, *,
             smooth_iters: int = DEFAULT_SMOOTH_ITERS, accelerate: bool = True,
             **kw: Any) -> Tuple[np.ndarray, Dict[str, Any]]:
    """The bundle's garment rebuilt on a target body (template order, NaN rows allowed) -> (V in the drape GLB's
    vertex order, metrics); ``garment_transfer.topology_guard`` first. Defaults: ``DEFAULT_SMOOTH_ITERS`` and the
    accelerated kernels (measured 2026-12-22, trousers 59 474 rows: about 3 s on the GPU against about 29 s numpy, at
    most 0.03 mm apart; the numpy path stays the reference, ``accelerate=False``)."""
    from app.core import garment_transfer as gtr
    gtr.topology_guard(str(bundle["topology_id"]), str(dst_topology_id), len(bundle["body_V"]), len(dst_V_tpl))
    F = template_faces(str(bundle["template_id"]))
    if F is None:
        raise ValueError(f"body template {str(bundle['template_id'])!r} is not installed")
    V, metrics = gtr.transfer(dict(anchor_), dst_V_tpl, F, smooth_iters=smooth_iters, accelerate=accelerate, **kw)
    return V[np.asarray(bundle["inv"], np.int64)], metrics
